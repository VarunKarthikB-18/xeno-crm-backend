from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign
from app.models.communication_log import CommunicationLog
from app.models.enums import COMM_STATUS_TRANSITIONS, CommStatus

# ── Column mappings ──────────────────────────────────────────────────────────

# Which Campaign counter to atomically increment for each delivery status.
COUNTER_COL: dict[CommStatus, str] = {
    CommStatus.sent:      "sent_count",
    CommStatus.delivered: "delivered_count",
    CommStatus.failed:    "failed_count",
    CommStatus.opened:    "opened_count",
    CommStatus.read:      "read_count",
    CommStatus.clicked:   "clicked_count",
}

# Which CommunicationLog timestamp column to stamp for each delivery status.
TIMESTAMP_COL: dict[CommStatus, str] = {
    CommStatus.sent:      "sent_at",
    CommStatus.delivered: "delivered_at",
    CommStatus.opened:    "opened_at",
    CommStatus.read:      "read_at",
    CommStatus.clicked:   "clicked_at",
    # failed has no dedicated timestamp column
}


# ── Pure logic (testable without a DB session) ───────────────────────────────

def validate_transition(current: CommStatus, new: CommStatus) -> bool:
    """Return True if transitioning current → new is allowed by the state machine."""
    return new in COMM_STATUS_TRANSITIONS.get(current, set())


# ── Repository functions ─────────────────────────────────────────────────────

async def create_bulk(session: AsyncSession, rows: list[dict]) -> None:
    """Batch-insert comm log rows. Each dict must have all required column values."""
    if not rows:
        return
    await session.execute(insert(CommunicationLog), rows)


async def get_by_id(session: AsyncSession, log_id: str) -> CommunicationLog | None:
    return await session.get(CommunicationLog, log_id)


async def apply_receipt(
    session: AsyncSession,
    log: CommunicationLog,
    new_status: CommStatus,
    ts: datetime,
) -> bool:
    """
    Apply a status transition to a comm log in-place.
    Returns True if applied, False if the transition is not allowed.
    The caller is responsible for flushing/committing the session.
    """
    if not validate_transition(log.status, new_status):
        return False

    log.status = new_status
    if col := TIMESTAMP_COL.get(new_status):
        setattr(log, col, ts)

    return True


async def increment_campaign_counter(
    session: AsyncSession, campaign_id: str, status: CommStatus
) -> None:
    """
    Atomic: UPDATE campaigns SET <status>_count = <status>_count + 1 WHERE id = ?
    Safe under concurrent receipt callbacks without row-level locking.
    """
    col_name = COUNTER_COL.get(status)
    if col_name is None:
        return

    col_attr = getattr(Campaign, col_name)
    await session.execute(
        update(Campaign)
        .where(Campaign.id == campaign_id)
        .values(**{col_name: col_attr + 1})
    )
