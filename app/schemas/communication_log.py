from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import CommStatus


class ReceiptRequest(BaseModel):
    log_id: str
    status: CommStatus
    timestamp: datetime | None = None


class ReceiptResponse(BaseModel):
    ok: bool
    log_id: str
    status: CommStatus
    detail: str | None = None


class CommLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    campaign_id: str
    customer_id: str
    message: str
    channel: str
    status: CommStatus
    sent_at: datetime | None
    delivered_at: datetime | None
    opened_at: datetime | None
    read_at: datetime | None
    clicked_at: datetime | None
    created_at: datetime
