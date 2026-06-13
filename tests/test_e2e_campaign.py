"""
End-to-end integration test — 100-customer campaign execution.

Requires a live MySQL database (DATABASE_URL configured in .env).
Tests are skipped automatically when the DB is not reachable.

Run:
    pytest tests/test_e2e_campaign.py -v -s
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.campaign import Campaign
from app.models.communication_log import CommunicationLog
from app.models.customer import Customer
from app.models.enums import CampaignChannel, CampaignStatus, CommStatus
from app.models.segment import Segment
from app.models.user import User
from app.repositories import communication_log as log_repo
from app.services import campaign as svc

# ─────────────────────────────────────────────────────────────────────────────
# Simulation plan constants
# ─────────────────────────────────────────────────────────────────────────────

TOTAL = 100

#  Indices  0- 9  →  PENDING → SENT → FAILED              (10 msgs)
#  Indices 10-14  →  PENDING → SENT → DELIVERED → OPENED → READ → CLICKED  (5)
#  Indices 15-36  →  PENDING → SENT → DELIVERED → OPENED → READ            (22)
#  Indices 37-63  →  PENDING → SENT → DELIVERED → OPENED                   (27)
#  Indices 64-99  →  PENDING → SENT → DELIVERED                            (36)

EXPECTED: dict[str, int] = {
    "total":     TOTAL,
    "sent":      TOTAL,   # all 100 get a "sent" callback before failing or continuing
    "delivered": 90,
    "opened":    54,      # indices 10–63
    "read":      27,      # indices 10–36
    "clicked":   5,       # indices 10–14
    "failed":    10,      # indices 0–9
}


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _transitions_for(index: int) -> list[CommStatus]:
    """
    Return the ordered list of CommStatus transitions to apply to log[index].

    Every message receives CommStatus.sent first (mirrors channel service
    behaviour: sent → failed, never pending → failed directly).
    """
    steps: list[CommStatus] = [CommStatus.sent]

    if index < 10:
        steps.append(CommStatus.failed)
        return steps

    steps.append(CommStatus.delivered)

    if index < 64:           # opened: indices 10–63 = 54 messages
        steps.append(CommStatus.opened)
        if index < 37:       # read:   indices 10–36 = 27 messages
            steps.append(CommStatus.read)
            if index < 15:   # clicked: indices 10–14 = 5 messages
                steps.append(CommStatus.clicked)

    return steps


async def _log_counts(session: AsyncSession, campaign_id: str) -> dict[str, int]:
    """Ground-truth aggregation via SQL — one COUNT query per metric."""

    def _count(*conds):
        return (
            select(func.count())
            .select_from(CommunicationLog)
            .where(CommunicationLog.campaign_id == campaign_id, *conds)
        )

    return {
        "total":     (await session.execute(_count())).scalar_one(),
        "sent":      (await session.execute(_count(CommunicationLog.sent_at.is_not(None)))).scalar_one(),
        "delivered": (await session.execute(_count(CommunicationLog.delivered_at.is_not(None)))).scalar_one(),
        "opened":    (await session.execute(_count(CommunicationLog.opened_at.is_not(None)))).scalar_one(),
        "read":      (await session.execute(_count(CommunicationLog.read_at.is_not(None)))).scalar_one(),
        "clicked":   (await session.execute(_count(CommunicationLog.clicked_at.is_not(None)))).scalar_one(),
        "failed":    (await session.execute(_count(CommunicationLog.status == CommStatus.failed))).scalar_one(),
    }


def _print_summary(campaign: Campaign, agg: dict[str, int]) -> None:
    W = 66
    sep  = "═" * W
    thin = "─" * (W - 4)

    print(f"\n{sep}")
    print(f" E2E Campaign Execution Report — {TOTAL} Customers")
    print(sep)

    print("\n Delivery Simulation Plan")
    print(f" {thin}")
    plan = [
        (f"  Indices  0- 9  (10 msgs)", "PENDING → SENT → FAILED"),
        (f"  Indices 10-14   (5 msgs)", "PENDING → SENT → DELIVERED → OPENED → READ → CLICKED"),
        (f"  Indices 15-36  (22 msgs)", "PENDING → SENT → DELIVERED → OPENED → READ"),
        (f"  Indices 37-63  (27 msgs)", "PENDING → SENT → DELIVERED → OPENED"),
        (f"  Indices 64-99  (36 msgs)", "PENDING → SENT → DELIVERED"),
    ]
    for label, desc in plan:
        print(f"{label:<28}  {desc}")

    print(f"\n Final Counter Verification")
    print(f" {thin}")
    header = f"  {'Metric':<16} {'Campaign DB':>12} {'Log Aggregate':>14} {'Expected':>10}  {'':>4}"
    print(header)
    print(f"  {thin}")

    rows = [
        ("Total logs",    campaign.total_count,     agg["total"],     EXPECTED["total"]),
        ("Sent",          campaign.sent_count,      agg["sent"],      EXPECTED["sent"]),
        ("Delivered",     campaign.delivered_count, agg["delivered"], EXPECTED["delivered"]),
        ("Opened",        campaign.opened_count,    agg["opened"],    EXPECTED["opened"]),
        ("Read",          campaign.read_count,      agg["read"],      EXPECTED["read"]),
        ("Clicked",       campaign.clicked_count,   agg["clicked"],   EXPECTED["clicked"]),
        ("Failed",        campaign.failed_count,    agg["failed"],    EXPECTED["failed"]),
    ]

    mismatches = 0
    for label, db_val, agg_val, exp_val in rows:
        ok = (db_val == agg_val == exp_val)
        mark = "OK" if ok else "MISMATCH"
        if not ok:
            mismatches += 1
        print(f"  {label:<16} {db_val:>12} {agg_val:>14} {exp_val:>10}  {mark}")

    print(f"  {thin}")
    if mismatches == 0:
        print(f"\n  All {len(rows)} counters verified: Campaign DB == Log Aggregate == Expected\n")
    else:
        print(f"\n  {mismatches} MISMATCH(ES) detected — see rows above\n")
    print(sep + "\n")


# ─────────────────────────────────────────────────────────────────────────────
# Fixture: create test data, yield IDs, clean up on teardown
# ─────────────────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def campaign_setup():
    # Skip gracefully when MySQL is not running
    try:
        async with AsyncSessionLocal() as s:
            await s.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"MySQL not available — skipping integration test: {exc}")

    ids: dict = {}

    async with AsyncSessionLocal() as session:
        # User
        user_id = str(uuid.uuid4())
        session.add(User(
            id=user_id,
            email=f"e2e_{user_id[:8]}@test.local",
            name="E2E Tester",
            password_hash="test-only-not-a-real-hash",
        ))
        ids["user_id"] = user_id

        # 100 customers — all satisfy total_spend >= 0
        customers = [
            Customer(
                id=str(uuid.uuid4()),
                name=f"Test Customer {i:03d}",
                email=f"cust{i}_{str(uuid.uuid4())[:8]}@test.local",
                city="Mumbai",
                total_spend=Decimal("500.00"),
                visit_count=2,
            )
            for i in range(TOTAL)
        ]
        session.add_all(customers)
        ids["customer_ids"] = [c.id for c in customers]

        await session.flush()

        # Segment with a trivially true condition (all customers match)
        seg_id = str(uuid.uuid4())
        session.add(Segment(
            id=seg_id,
            name="E2E Test Segment",
            conditions={
                "operator": "AND",
                "rules": [{"field": "total_spend", "operator": ">=", "value": 0}],
            },
            preview_count=TOTAL,
            created_by=user_id,
        ))
        ids["segment_id"] = seg_id

        await session.flush()

        # Campaign in DRAFT state
        camp_id = str(uuid.uuid4())
        session.add(Campaign(
            id=camp_id,
            name="E2E Test Campaign",
            segment_id=seg_id,
            message_template="Hi {name}, exclusive offer in {city}!",
            channel=CampaignChannel.email,
            status=CampaignStatus.draft,
            created_by=user_id,
        ))
        ids["campaign_id"] = camp_id

        await session.commit()

    yield ids

    # Teardown — always runs, even when the test assertion fails
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(CommunicationLog).where(CommunicationLog.campaign_id == ids["campaign_id"])
        )
        await session.execute(
            delete(Campaign).where(Campaign.id == ids["campaign_id"])
        )
        await session.execute(
            delete(Segment).where(Segment.id == ids["segment_id"])
        )
        for cid in ids["customer_ids"]:
            await session.execute(delete(Customer).where(Customer.id == cid))
        await session.execute(delete(User).where(User.id == ids["user_id"]))
        await session.commit()


# ─────────────────────────────────────────────────────────────────────────────
# E2E test
# ─────────────────────────────────────────────────────────────────────────────

async def test_e2e_campaign_100_customers(campaign_setup):
    campaign_id: str = campaign_setup["campaign_id"]

    # ── STEP 1: Launch the campaign ──────────────────────────────────────────
    async with AsyncSessionLocal() as session:
        campaign = await svc.launch(session, campaign_id)
        await session.commit()

    assert campaign.status == CampaignStatus.running, (
        f"Expected RUNNING after launch, got {campaign.status}"
    )
    assert campaign.total_count == TOTAL, (
        f"Expected audience of {TOTAL}, got {campaign.total_count}. "
        "Check that all 100 test customers match the segment rule."
    )

    print(f"\n[STEP 1] Campaign launched — status={campaign.status}, total_count={campaign.total_count}")

    # ── STEP 2: Dispatch (bypass HTTP calls to channel service) ──────────────
    with patch(
        "app.services.campaign._dispatch_to_channel_service",
        new=AsyncMock(return_value=None),
    ):
        await svc.dispatch_campaign(campaign_id)

    # Verify 100 comm logs created (all PENDING)
    async with AsyncSessionLocal() as session:
        log_count = (
            await session.execute(
                select(func.count())
                .select_from(CommunicationLog)
                .where(CommunicationLog.campaign_id == campaign_id)
            )
        ).scalar_one()

    assert log_count == TOTAL, (
        f"Expected {TOTAL} communication logs, got {log_count}"
    )

    # Campaign should be COMPLETED once dispatch_campaign returns
    async with AsyncSessionLocal() as session:
        camp = await session.get(Campaign, campaign_id)
    assert camp.status == CampaignStatus.completed, (
        f"Expected COMPLETED after dispatch, got {camp.status}"
    )

    print(f"[STEP 2] Dispatch done — {log_count} comm logs created, campaign={camp.status}")

    # ── STEP 3: Simulate delivery callbacks in-process ───────────────────────
    # Load all logs ordered by ID (deterministic, consistent within this run).
    # Apply transitions based on index position — no randomness.
    base_ts = datetime.now(timezone.utc)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(CommunicationLog)
            .where(CommunicationLog.campaign_id == campaign_id)
            .order_by(CommunicationLog.id)
        )
        logs = list(result.scalars())

        assert len(logs) == TOTAL, (
            f"Re-loaded {len(logs)} logs, expected {TOTAL}"
        )

        for i, log in enumerate(logs):
            for new_status in _transitions_for(i):
                # Spread timestamps by 1 second per step so ordering is unambiguous
                ts = base_ts + timedelta(seconds=i)
                applied = await log_repo.apply_receipt(session, log, new_status, ts)
                if applied:
                    await log_repo.increment_campaign_counter(
                        session, log.campaign_id, new_status
                    )

        await session.commit()

    print(f"[STEP 3] Callbacks simulated for {TOTAL} messages")

    # ── STEP 4: Verify counters ───────────────────────────────────────────────
    # Fresh session guarantees we read committed database state, not any cache.
    async with AsyncSessionLocal() as session:
        campaign = await session.get(Campaign, campaign_id)
        agg = await _log_counts(session, campaign_id)

    _print_summary(campaign, agg)

    # Campaign DB counters must equal SQL aggregation of communication_logs
    assert campaign.total_count     == agg["total"],     \
        f"total_count: campaign={campaign.total_count} vs log_agg={agg['total']}"
    assert campaign.sent_count      == agg["sent"],      \
        f"sent_count: campaign={campaign.sent_count} vs log_agg={agg['sent']}"
    assert campaign.delivered_count == agg["delivered"], \
        f"delivered_count: campaign={campaign.delivered_count} vs log_agg={agg['delivered']}"
    assert campaign.opened_count    == agg["opened"],    \
        f"opened_count: campaign={campaign.opened_count} vs log_agg={agg['opened']}"
    assert campaign.read_count      == agg["read"],      \
        f"read_count: campaign={campaign.read_count} vs log_agg={agg['read']}"
    assert campaign.clicked_count   == agg["clicked"],   \
        f"clicked_count: campaign={campaign.clicked_count} vs log_agg={agg['clicked']}"
    assert campaign.failed_count    == agg["failed"],    \
        f"failed_count: campaign={campaign.failed_count} vs log_agg={agg['failed']}"

    # Campaign DB counters must also match the pre-computed expected values
    assert campaign.total_count     == EXPECTED["total"]
    assert campaign.sent_count      == EXPECTED["sent"]
    assert campaign.delivered_count == EXPECTED["delivered"]
    assert campaign.opened_count    == EXPECTED["opened"]
    assert campaign.read_count      == EXPECTED["read"]
    assert campaign.clicked_count   == EXPECTED["clicked"]
    assert campaign.failed_count    == EXPECTED["failed"]
