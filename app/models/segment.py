import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # RuleGroup JSON: { operator: "AND"|"OR", rules: [Condition | RuleGroup, ...] }
    conditions: Mapped[dict] = mapped_column(JSON)
    preview_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    creator: Mapped["User"] = relationship("User", back_populates="segments")
    campaigns: Mapped[list["Campaign"]] = relationship("Campaign", back_populates="segment")
