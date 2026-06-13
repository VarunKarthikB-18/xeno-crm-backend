from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.lib.rule_engine import build_filter
from app.models.customer import Customer
from app.models.segment import Segment
from app.schemas.segment import RuleGroup, SegmentCreate, SegmentUpdate


def _uid() -> str:
    return str(uuid.uuid4())


async def preview_conditions(
    session: AsyncSession,
    rule_group: RuleGroup,
    sample_limit: int = 10,
) -> tuple[int, list[Customer]]:
    where = build_filter(rule_group)

    total: int = (
        await session.execute(
            select(func.count()).select_from(Customer).where(where)
        )
    ).scalar_one()

    customers = list(
        (
            await session.execute(
                select(Customer)
                .where(where)
                .order_by(Customer.created_at.desc())
                .limit(sample_limit)
            )
        ).scalars()
    )
    return total, customers


async def create(session: AsyncSession, data: SegmentCreate, user_id: str) -> Segment:
    count, _ = await preview_conditions(session, data.conditions)
    seg = Segment(
        id=_uid(),
        name=data.name,
        description=data.description,
        conditions=data.conditions.model_dump(),
        preview_count=count,
        created_by=user_id,
    )
    session.add(seg)
    await session.flush()
    await session.refresh(seg)
    return seg


async def get_by_id(session: AsyncSession, segment_id: str) -> Segment | None:
    return await session.get(Segment, segment_id)


async def list_all(
    session: AsyncSession, skip: int = 0, limit: int = 50
) -> list[Segment]:
    rows = await session.execute(
        select(Segment).order_by(Segment.created_at.desc()).offset(skip).limit(limit)
    )
    return list(rows.scalars())


async def update(session: AsyncSession, seg: Segment, data: SegmentUpdate) -> Segment:
    if data.name is not None:
        seg.name = data.name
    if data.description is not None:
        seg.description = data.description
    if data.conditions is not None:
        count, _ = await preview_conditions(session, data.conditions)
        seg.conditions = data.conditions.model_dump()
        seg.preview_count = count
    await session.flush()
    await session.refresh(seg)
    return seg


async def delete(session: AsyncSession, seg: Segment) -> None:
    await session.delete(seg)
    await session.flush()
