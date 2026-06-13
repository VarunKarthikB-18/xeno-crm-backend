"""
Tool executor — bridges Gemini function calls to existing repositories and services.

All methods call the same business logic as the HTTP routers:
no validation is bypassed, no direct SQL is written here.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import CampaignChannel
from app.repositories import campaign as camp_repo
from app.repositories import segment as seg_repo
from app.schemas.campaign import CampaignCreate
from app.schemas.segment import RuleGroup, SegmentCreate
from app.services import campaign as svc


class ToolExecutor:
    """
    Executes the five CRM agent tools against the live database.

    The session is shared across all tool calls within a single conversation turn
    so that, e.g., a freshly flushed segment_id is immediately visible to
    draft_campaign without an intermediate commit.

    launch_campaign schedules the dispatch background task through FastAPI's
    BackgroundTasks so it runs after the HTTP response (and DB commit) returns.
    """

    def __init__(self, session: AsyncSession, user_id: str, background_tasks: BackgroundTasks):
        self._session = session
        self._user_id = user_id
        self._background_tasks = background_tasks

    async def run(self, name: str, args: dict) -> dict:
        """Dispatch by tool name. Never raises — wraps errors as {"error": "..."}."""
        handler = {
            "preview_segment":   self._preview_segment,
            "create_segment":    self._create_segment,
            "draft_campaign":    self._draft_campaign,
            "launch_campaign":   self._launch_campaign,
            "get_campaign_stats": self._get_campaign_stats,
        }.get(name)

        if handler is None:
            return {"error": f"Unknown tool '{name}'"}

        try:
            return await handler(**args)
        except Exception as exc:
            return {"error": str(exc)}

    # ── Tool implementations ──────────────────────────────────────────────────

    async def _preview_segment(self, conditions: dict) -> dict:
        rule_group = RuleGroup.model_validate(conditions)
        count, customers = await seg_repo.preview_conditions(self._session, rule_group)

        now = datetime.now(timezone.utc)

        sample = []
        for c in customers:
            days_dormant: int | None = None
            if c.last_order_at:
                lo = c.last_order_at
                if lo.tzinfo is None:
                    lo = lo.replace(tzinfo=timezone.utc)
                days_dormant = (now - lo).days

            sample.append({
                "name":          c.name,
                "city":          c.city,
                "total_spend":   float(c.total_spend),
                "visit_count":   c.visit_count,
                "days_since_last_order": days_dormant,
            })

        return {"total_count": count, "sample": sample}

    async def _create_segment(
        self,
        name: str,
        conditions: dict,
        description: str | None = None,
    ) -> dict:
        data = SegmentCreate(
            name=name,
            description=description,
            conditions=RuleGroup.model_validate(conditions),
        )
        seg = await seg_repo.create(self._session, data, self._user_id)
        return {
            "segment_id":    seg.id,
            "name":          seg.name,
            "preview_count": seg.preview_count,
        }

    async def _draft_campaign(
        self,
        name: str,
        segment_id: str,
        message_template: str,
        channel: str,
    ) -> dict:
        # Validate segment exists before creating
        seg = await seg_repo.get_by_id(self._session, segment_id)
        if not seg:
            return {"error": f"Segment '{segment_id}' not found"}

        data = CampaignCreate(
            name=name,
            segment_id=segment_id,
            message_template=message_template,
            channel=CampaignChannel(channel),
        )
        campaign = await camp_repo.create(self._session, data, self._user_id)
        return {
            "campaign_id":      campaign.id,
            "name":             campaign.name,
            "status":           campaign.status.value,
            "segment_id":       campaign.segment_id,
            "segment_name":     seg.name,
            "audience_count":   seg.preview_count,
            "channel":          campaign.channel.value,
            "message_template": campaign.message_template,
        }

    async def _launch_campaign(self, campaign_id: str) -> dict:
        # svc.launch() validates DRAFT status and computes total_count
        campaign = await svc.launch(self._session, campaign_id)

        # Background task runs after the HTTP response is sent (and session committed)
        self._background_tasks.add_task(svc.dispatch_campaign, campaign_id)

        return {
            "campaign_id": campaign.id,
            "name":        campaign.name,
            "status":      campaign.status.value,
            "total_count": campaign.total_count,
            "launched_at": campaign.launched_at.isoformat() if campaign.launched_at else None,
            "message":     (
                f"Campaign '{campaign.name}' is now RUNNING and will reach "
                f"{campaign.total_count} customer(s). "
                "Messages are being dispatched in the background."
            ),
        }

    async def _get_campaign_stats(self, campaign_id: str) -> dict:
        campaign = await camp_repo.get_by_id(self._session, campaign_id)
        if not campaign:
            return {"error": f"Campaign '{campaign_id}' not found"}

        return {
            "campaign_id":      campaign.id,
            "name":             campaign.name,
            "status":           campaign.status.value,
            "total_count":      campaign.total_count,
            "sent_count":       campaign.sent_count,
            "delivered_count":  campaign.delivered_count,
            "opened_count":     campaign.opened_count,
            "read_count":       campaign.read_count,
            "clicked_count":    campaign.clicked_count,
            "failed_count":     campaign.failed_count,
            "delivery_rate":    (
                round(campaign.delivered_count / campaign.sent_count * 100, 1)
                if campaign.sent_count else 0
            ),
            "open_rate":        (
                round(campaign.opened_count / campaign.delivered_count * 100, 1)
                if campaign.delivered_count else 0
            ),
        }
