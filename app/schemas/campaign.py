from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import CampaignChannel, CampaignStatus


class CampaignCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    segment_id: str
    message_template: str = Field(
        ...,
        min_length=1,
        description="Supports {name}, {city}, {total_spend}, {visit_count} placeholders.",
    )
    channel: CampaignChannel


class CampaignUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    message_template: str | None = None


class CampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    segment_id: str
    message_template: str
    channel: CampaignChannel
    status: CampaignStatus
    total_count: int
    sent_count: int
    delivered_count: int
    failed_count: int
    opened_count: int
    read_count: int
    clicked_count: int
    created_by: str
    launched_at: datetime | None
    created_at: datetime
