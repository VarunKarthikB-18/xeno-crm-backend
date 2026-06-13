from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.lib.auth import get_current_user
from app.models.segment import Segment
from app.models.user import User
from app.repositories import segment as repo
from app.schemas.segment import (
    CustomerSample,
    PreviewRequest,
    PreviewResponse,
    RuleGroup,
    SegmentCreate,
    SegmentOut,
    SegmentUpdate,
)

router = APIRouter(prefix="/segments", tags=["segments"])


async def _get_or_404(segment_id: str, db: AsyncSession) -> Segment:
    seg = await repo.get_by_id(db, segment_id)
    if not seg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Segment not found")
    return seg


# POST /segments/preview must be registered before GET /segments/{segment_id}
# so FastAPI does not mistake the literal "preview" for a segment_id.
@router.post("/preview", response_model=PreviewResponse)
async def preview_conditions(
    body: PreviewRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Preview audience size and sample for an unsaved condition tree."""
    count, customers = await repo.preview_conditions(db, body.conditions)
    return PreviewResponse(
        total_count=count,
        sample=[CustomerSample.model_validate(c) for c in customers],
    )


@router.post("", response_model=SegmentOut, status_code=status.HTTP_201_CREATED)
async def create_segment(
    body: SegmentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    seg = await repo.create(db, body, current_user.id)
    return SegmentOut.model_validate(seg)


@router.get("", response_model=list[SegmentOut])
async def list_segments(
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    segs = await repo.list_all(db, skip=skip, limit=limit)
    return [SegmentOut.model_validate(s) for s in segs]


@router.get("/{segment_id}", response_model=SegmentOut)
async def get_segment(
    segment_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    seg = await _get_or_404(segment_id, db)
    return SegmentOut.model_validate(seg)


@router.patch("/{segment_id}", response_model=SegmentOut)
async def update_segment(
    segment_id: str,
    body: SegmentUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    seg = await _get_or_404(segment_id, db)
    seg = await repo.update(db, seg, body)
    return SegmentOut.model_validate(seg)


@router.delete("/{segment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_segment(
    segment_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    seg = await _get_or_404(segment_id, db)
    await repo.delete(db, seg)


@router.get("/{segment_id}/preview", response_model=PreviewResponse)
async def preview_segment(
    segment_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Refresh audience count and sample for an existing saved segment."""
    seg = await _get_or_404(segment_id, db)
    rule_group = RuleGroup.model_validate(seg.conditions)
    count, customers = await repo.preview_conditions(db, rule_group)
    seg.preview_count = count  # refreshed; committed by get_db dependency
    return PreviewResponse(
        total_count=count,
        sample=[CustomerSample.model_validate(c) for c in customers],
    )
