from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.lib.auth import get_current_user
from app.models.campaign import Campaign
from app.models.communication_log import CommunicationLog
from app.models.enums import CampaignStatus
from app.models.user import User
from app.repositories import campaign as repo
from app.repositories import communication_log as log_repo
from app.repositories import segment as seg_repo
from app.schemas.campaign import CampaignCreate, CampaignOut, CampaignUpdate
from app.schemas.communication_log import CommLogOut, ReceiptRequest, ReceiptResponse
from app.services import campaign as svc

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


# ── Internal helper ───────────────────────────────────────────────────────────

async def _get_or_404(campaign_id: str, db: AsyncSession) -> Campaign:
    c = await repo.get_by_id(db, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    return c


# ── Receipt callback (no auth — called by the channel service) ────────────────
# Registered before /{campaign_id} routes so "receipts" is never treated as an ID.

@router.post(
    "/receipts",
    response_model=ReceiptResponse,
    summary="Delivery receipt callback from the channel service",
)
async def receipt(
    body: ReceiptRequest,
    db: AsyncSession = Depends(get_db),
):
    ts = body.timestamp or datetime.now(timezone.utc)

    log = await log_repo.get_by_id(db, body.log_id)
    if not log:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Communication log '{body.log_id}' not found",
        )

    applied = await log_repo.apply_receipt(db, log, body.status, ts)
    if not applied:
        # Return 200 so the channel service doesn't retry — idempotency guard
        return ReceiptResponse(
            ok=False,
            log_id=body.log_id,
            status=log.status,
            detail=f"Transition {log.status} → {body.status} not allowed; current status unchanged.",
        )

    await log_repo.increment_campaign_counter(db, log.campaign_id, body.status)
    return ReceiptResponse(ok=True, log_id=body.log_id, status=body.status)


# ── Campaign CRUD ─────────────────────────────────────────────────────────────

@router.post("", response_model=CampaignOut, status_code=status.HTTP_201_CREATED)
async def create_campaign(
    body: CampaignCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    seg = await seg_repo.get_by_id(db, body.segment_id)
    if not seg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Segment '{body.segment_id}' not found",
        )
    campaign = await repo.create(db, body, current_user.id)
    return CampaignOut.model_validate(campaign)


@router.get("", response_model=list[CampaignOut])
async def list_campaigns(
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    campaigns = await repo.list_all(db, skip=skip, limit=limit)
    return [CampaignOut.model_validate(c) for c in campaigns]


@router.get("/{campaign_id}", response_model=CampaignOut)
async def get_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return CampaignOut.model_validate(await _get_or_404(campaign_id, db))


@router.patch("/{campaign_id}", response_model=CampaignOut)
async def update_campaign(
    campaign_id: str,
    body: CampaignUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    campaign = await _get_or_404(campaign_id, db)
    if campaign.status != CampaignStatus.draft:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only draft campaigns are editable. Current status: '{campaign.status}'.",
        )
    campaign = await repo.update_campaign(db, campaign, body)
    return CampaignOut.model_validate(campaign)


@router.delete("/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    campaign = await _get_or_404(campaign_id, db)
    if campaign.status != CampaignStatus.draft:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only draft campaigns can be deleted. Current status: '{campaign.status}'.",
        )
    await repo.delete_campaign(db, campaign)


# ── Launch ────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/launch", response_model=CampaignOut)
async def launch_campaign(
    campaign_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """
    Transition the campaign DRAFT → RUNNING, compute audience, and return immediately.
    Comm log creation and channel-service dispatch happen in the background.
    """
    campaign = await _get_or_404(campaign_id, db)
    if campaign.status != CampaignStatus.draft:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Campaign is already in '{campaign.status}' status.",
        )

    try:
        campaign = await svc.launch(db, campaign_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    background_tasks.add_task(svc.dispatch_campaign, campaign_id)
    return CampaignOut.model_validate(campaign)


# ── Communication logs for a campaign ────────────────────────────────────────

@router.get("/{campaign_id}/logs", response_model=list[CommLogOut])
async def list_campaign_logs(
    campaign_id: str,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    await _get_or_404(campaign_id, db)
    rows = await db.execute(
        select(CommunicationLog)
        .where(CommunicationLog.campaign_id == campaign_id)
        .order_by(CommunicationLog.created_at.asc())
        .offset(skip)
        .limit(limit)
    )
    return [CommLogOut.model_validate(r) for r in rows.scalars()]
