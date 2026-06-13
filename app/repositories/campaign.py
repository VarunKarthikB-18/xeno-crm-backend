from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign
from app.models.enums import CampaignStatus
from app.schemas.campaign import CampaignCreate, CampaignUpdate


def _uid() -> str:
    return str(uuid.uuid4())


async def create(session: AsyncSession, data: CampaignCreate, user_id: str) -> Campaign:
    campaign = Campaign(
        id=_uid(),
        name=data.name,
        segment_id=data.segment_id,
        message_template=data.message_template,
        channel=data.channel,
        status=CampaignStatus.draft,
        created_by=user_id,
    )
    session.add(campaign)
    await session.flush()
    await session.refresh(campaign)
    return campaign


async def get_by_id(session: AsyncSession, campaign_id: str) -> Campaign | None:
    return await session.get(Campaign, campaign_id)


async def list_all(
    session: AsyncSession, skip: int = 0, limit: int = 50
) -> list[Campaign]:
    rows = await session.execute(
        select(Campaign).order_by(Campaign.created_at.desc()).offset(skip).limit(limit)
    )
    return list(rows.scalars())


async def update_campaign(
    session: AsyncSession, campaign: Campaign, data: CampaignUpdate
) -> Campaign:
    if data.name is not None:
        campaign.name = data.name
    if data.message_template is not None:
        campaign.message_template = data.message_template
    await session.flush()
    await session.refresh(campaign)
    return campaign


async def delete_campaign(session: AsyncSession, campaign: Campaign) -> None:
    await session.delete(campaign)
    await session.flush()


async def set_running(
    session: AsyncSession, campaign: Campaign, total_count: int
) -> Campaign:
    campaign.status = CampaignStatus.running
    campaign.total_count = total_count
    campaign.launched_at = datetime.now(timezone.utc)
    await session.flush()
    await session.refresh(campaign)
    return campaign


async def set_completed(session: AsyncSession, campaign_id: str) -> None:
    """Atomic status flip — does not load the full ORM object."""
    await session.execute(
        update(Campaign)
        .where(Campaign.id == campaign_id)
        .values(status=CampaignStatus.completed)
    )
