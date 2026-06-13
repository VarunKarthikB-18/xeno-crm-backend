import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.enums import CampaignChannel, CampaignStatus


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255))
    segment_id: Mapped[str] = mapped_column(String(36), ForeignKey("segments.id"), index=True)
    message_template: Mapped[str] = mapped_column(Text)
    channel: Mapped[CampaignChannel] = mapped_column(Enum(CampaignChannel))
    status: Mapped[CampaignStatus] = mapped_column(
        Enum(CampaignStatus), default=CampaignStatus.draft, index=True
    )
    # Audience size at launch time (snapshot)
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    # Counters incremented atomically by receipt endpoint
    sent_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    delivered_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    opened_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    read_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    clicked_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    launched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    segment: Mapped["Segment"] = relationship("Segment", back_populates="campaigns")
    creator: Mapped["User"] = relationship("User", back_populates="campaigns")
    communication_logs: Mapped[list["CommunicationLog"]] = relationship(
        "CommunicationLog", back_populates="campaign"
    )
