"""
AI Talent Match Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from uuid import UUID

from app.database import get_db
from app.schemas.ai_talent_match import (
    AIMatchRequest,
    AIMatchResponse,
    AIMatchSessionListResponse,
)
from app.services.ai_talent_match import AITalentMatchService
from app.dependencies import get_current_user, require_permission
from app.models.user import User

router = APIRouter()


@router.post("/run", response_model=AIMatchResponse)
async def run_ai_talent_match(
    request: AIMatchRequest,
    current_user: User = Depends(require_permission("can_view_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Run AI Talent Match for a JD.

    Uses vector similarity (cosine) to find top matching resumes.
    This is FREE and does not consume any units.
    """
    # Check internal DB access
    if not current_user.can_access_internal_db:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You need internal database access to run AI Talent Match",
        )

    ai_match_service = AITalentMatchService(db)
    return await ai_match_service.run_match(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        jd_id=request.jd_id,
        limit=request.limit,
    )


@router.get("/sessions", response_model=AIMatchSessionListResponse)
async def list_match_sessions(
    jd_id: Optional[UUID] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List all AI Talent Match sessions.
    """
    ai_match_service = AITalentMatchService(db)
    return await ai_match_service.list_sessions(
        tenant_id=current_user.tenant_id,
        jd_id=jd_id,
        page=page,
        page_size=page_size,
    )


@router.get("/sessions/{session_id}", response_model=AIMatchResponse)
async def get_match_session(
    session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a specific AI Talent Match session with results.
    """
    ai_match_service = AITalentMatchService(db)
    session = await ai_match_service.get_session(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    return session


@router.post("/sessions/{session_id}/submit-for-scoring")
async def submit_matches_for_scoring(
    session_id: UUID,
    resume_ids: list[UUID],
    current_user: User = Depends(require_permission("can_view_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Submit selected AI Talent Match results for Resume Scoring.
    This is a shortcut to start scoring from match results.
    """
    from app.services.resume_scoring import ScoringService

    ai_match_service = AITalentMatchService(db)
    session = await ai_match_service.get_session(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    scoring_service = ScoringService(db)
    return await scoring_service.create_bulk_scoring_job(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        jd_id=session.jd_id,
        resume_ids=resume_ids,
    )
