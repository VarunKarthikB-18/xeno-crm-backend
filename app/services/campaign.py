from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.lib.rule_engine import build_filter
from app.models.campaign import Campaign
from app.models.customer import Customer
from app.models.enums import CampaignStatus, CommStatus
from app.models.segment import Segment
from app.repositories import campaign as campaign_repo
from app.repositories import communication_log as log_repo
from app.schemas.segment import RuleGroup


# ── Helpers ──────────────────────────────────────────────────────────────────

def render_message(template: str, customer: Customer) -> str:
    """Substitute known placeholders in a campaign message template."""
    return (
        template
        .replace("{name}", customer.name.split()[0])
        .replace("{city}", customer.city or "")
        .replace("{total_spend}", str(int(customer.total_spend)))
        .replace("{visit_count}", str(customer.visit_count))
    )


async def _get_segment_customers(
    session: AsyncSession, segment_id: str
) -> list[Customer]:
    seg: Segment | None = await session.get(Segment, segment_id)
    if not seg:
        return []
    where = build_filter(RuleGroup.model_validate(seg.conditions))
    rows = await session.execute(select(Customer).where(where))
    return list(rows.scalars())


# ── Synchronous launch (runs inside the request transaction) ─────────────────

async def launch(session: AsyncSession, campaign_id: str) -> Campaign:
    """
    Validate, compute audience size, and mark the campaign RUNNING.
    Raises ValueError if the campaign is not in DRAFT status.
    Background dispatch is added by the router as a BackgroundTask.
    """
    campaign: Campaign | None = await session.get(Campaign, campaign_id)
    if not campaign:
        raise ValueError("Campaign not found.")
    if campaign.status != CampaignStatus.draft:
        raise ValueError(
            f"Cannot launch a campaign with status '{campaign.status}'. "
            "Only draft campaigns can be launched."
        )

    customers = await _get_segment_customers(session, campaign.segment_id)
    campaign = await campaign_repo.set_running(session, campaign, len(customers))
    return campaign


# ── Background dispatch (runs after response is sent) ────────────────────────

async def dispatch_campaign(campaign_id: str) -> None:
    """
    Background task: builds comm logs, dispatches to channel service, marks COMPLETED.
    Creates its own DB session — the request session is already closed.
    """
    async with AsyncSessionLocal() as session:
        campaign: Campaign | None = await session.get(Campaign, campaign_id)
        if not campaign or campaign.status != CampaignStatus.running:
            return

        customers = await _get_segment_customers(session, campaign.segment_id)
        if not customers:
            await campaign_repo.set_completed(session, campaign_id)
            await session.commit()
            return

        now = datetime.now(timezone.utc)
        log_rows = [
            {
                "id": str(uuid.uuid4()),
                "campaign_id": campaign_id,
                "customer_id": c.id,
                "message": render_message(campaign.message_template, c),
                "channel": campaign.channel.value,
                "status": CommStatus.pending,
                "created_at": now,
            }
            for c in customers
        ]

        await log_repo.create_bulk(session, log_rows)
        await session.commit()

    # Dispatch outside the DB session — channel service may be slow
    await _dispatch_to_channel_service(
        log_rows,
        channel=campaign.channel.value,
        channel_service_url=settings.CHANNEL_SERVICE_URL,
    )

    # Mark completed once all dispatches have been handed off
    async with AsyncSessionLocal() as session:
        await campaign_repo.set_completed(session, campaign_id)
        await session.commit()


async def _dispatch_to_channel_service(
    log_rows: list[dict],
    channel: str,
    channel_service_url: str,
    concurrency: int = 20,
) -> None:
    """
    POST each log row to the channel service with bounded concurrency.
    Failures are silently ignored — receipts simply won't arrive.
    """
    sem = asyncio.Semaphore(concurrency)

    async def _send_one(row: dict) -> None:
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    await client.post(
                        f"{channel_service_url}/dispatch",
                        json={
                            "log_id": row["id"],
                            "customer_id": row["customer_id"],
                            "channel": channel,
                            "message": row["message"],
                        },
                    )
            except Exception:
                pass  # Channel service may be unavailable in local dev

    await asyncio.gather(*[_send_one(r) for r in log_rows])
