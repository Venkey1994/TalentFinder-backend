"""
AI Interview Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from uuid import UUID
import logging
import math

logger = logging.getLogger(__name__)

from app.schemas.ai_interview import (
    AIInterviewCreate,
    AIInterviewUpdate,
    AIInterviewResponse,
    AIInterviewListResponse,
    AIInterviewStatsResponse,
    SendInviteRequest,
    ConsentRequest,
    SystemCheckRequest,
    CompleteInterviewRequest,
    AIInterviewSettingsResponse,
    AIInterviewSettingsUpdate,
)
from app.services.ai_interview import AIInterviewService
from app.dependencies import require_rbac_permission, get_tenant_db, CurrentUser

router = APIRouter()


# ==========================================
# STATIC ROUTES (must be before /{interview_id})
# ==========================================

@router.get("/stats", response_model=AIInterviewStatsResponse)
async def get_stats(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        stats = await service.get_stats(current_user.tenant_id)
        return stats
    except Exception as e:
        logger.error(f"[AI Interview] get_stats error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/settings", response_model=AIInterviewSettingsResponse)
async def get_settings(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    settings = await service.get_settings(current_user.tenant_id)
    if not settings:
        return AIInterviewSettingsResponse()
    return settings


@router.put("/settings", response_model=AIInterviewSettingsResponse)
async def save_settings(
    data: AIInterviewSettingsUpdate,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        settings = await service.save_settings(
            tenant_id=current_user.tenant_id,
            data=data.model_dump(exclude_none=True),
        )
        return settings
    except Exception as e:
        logger.error(f"[AI Interview] save_settings error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================
# LIST & CREATE
# ==========================================

@router.get("/", response_model=AIInterviewListResponse)
async def list_interviews(
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interviews, total = await service.list_interviews(
            tenant_id=current_user.tenant_id,
            status=status,
            search=search,
            page=page,
            page_size=page_size,
        )
        return AIInterviewListResponse(
            items=interviews,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=max(1, math.ceil(total / page_size)),
        )
    except Exception as e:
        logger.error(f"[AI Interview] list_interviews error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/", response_model=AIInterviewResponse, status_code=status.HTTP_201_CREATED)
async def create_interview(
    data: AIInterviewCreate,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.create(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            data=data.model_dump(),
        )
        return interview
    except Exception as e:
        logger.error(f"[AI Interview] create error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================
# SINGLE INTERVIEW ROUTES
# ==========================================

@router.get("/{interview_id}", response_model=AIInterviewResponse)
async def get_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


@router.put("/{interview_id}", response_model=AIInterviewResponse)
async def update_interview(
    interview_id: UUID,
    data: AIInterviewUpdate,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    interview = await service.update(
        interview_id=interview_id,
        tenant_id=current_user.tenant_id,
        data=data.model_dump(exclude_none=True),
    )
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


@router.delete("/{interview_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    deleted = await service.delete(interview_id, current_user.tenant_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Interview not found")


# ==========================================
# INTERVIEW ACTIONS
# ==========================================

@router.post("/{interview_id}/send-invite")
async def send_invite(
    interview_id: UUID,
    data: SendInviteRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        invitations = await service.send_invite(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            candidates=data.candidates,
            message=data.message,
        )
        if not invitations:
            raise HTTPException(status_code=404, detail="Interview not found")
        return {"message": f"Invitations sent to {len(invitations)} candidate(s)", "count": len(invitations)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[AI Interview] send_invite error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/consent", response_model=AIInterviewResponse)
async def record_consent(
    interview_id: UUID,
    data: ConsentRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.record_consent(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            consent_data=data.model_dump(),
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/system-check", response_model=AIInterviewResponse)
async def record_system_check(
    interview_id: UUID,
    data: SystemCheckRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.record_system_check(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            check_data=data.model_dump(),
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/start", response_model=AIInterviewResponse)
async def start_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.start_interview(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/complete", response_model=AIInterviewResponse)
async def complete_interview(
    interview_id: UUID,
    data: CompleteInterviewRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.complete_interview(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            score=data.score,
            ai_evaluation=data.ai_evaluation,
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/cancel", response_model=AIInterviewResponse)
async def cancel_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interviews:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.cancel_interview(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
