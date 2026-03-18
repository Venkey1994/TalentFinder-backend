"""
AI Talent Match Router
2-stage matching pipeline:
- Stage 1: Cosine similarity retrieval using pgvector
- Stage 2: Min-max normalization (1-10 scale)
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, Field

from app.database import get_db
from app.services.ai_talent_match import AITalentMatchService
from app.dependencies import get_current_user, require_permission, require_rbac_permission, get_tenant_db, CurrentUser, get_client_ip
from app.models.user import User
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()


# Available local embedding models (no OpenAI)
EMBEDDING_MODELS = [
    "bge-small-en-v1.5",      # Default - optimized for retrieval
    "all-MiniLM-L6-v2",       # Fast, good quality
    "all-MiniLM-L12-v2",      # Balanced
    "all-mpnet-base-v2",      # Best quality
    "gte-small",              # Very good quality
]

# Request/Response Models
class AIMatchRunRequest(BaseModel):
    """Request to run AI Talent Match"""
    jd_id: Optional[UUID] = Field(None, description="Job Description ID to match against")
    search_query: Optional[str] = Field(None, description="Custom search query (alternative to JD)")
    min_similarity: float = Field(0.75, ge=0.0, le=1.0, description="Minimum similarity threshold (0.75 recommended)")
    embedding_model: str = Field("bge-small-en-v1.5", description="Local embedding model to use")


class AIMatchResultItem(BaseModel):
    """Individual match result"""
    id: UUID
    resume_id: UUID
    candidate_name: Optional[str]
    candidate_title: Optional[str]
    candidate_skills: Optional[List[str]]
    experience_years: Optional[float]
    similarity_score: float
    dynamic_score: Optional[float] = None  # 1-10 scale score based on rag12
    ai_score: Optional[float]
    final_score: Optional[float]
    match_reasons: List[str] = []
    concerns: List[str] = []
    rank: int
    status: str


class AIMatchSessionResponse(BaseModel):
    """Response for a match session"""
    id: UUID
    jd_id: Optional[UUID]
    search_query: Optional[str]
    total_matches: int
    shortlisted: int
    rejected: int
    status: str
    created_at: str
    completed_at: Optional[str]
    results: List[AIMatchResultItem] = []

    class Config:
        from_attributes = True


class AIMatchSessionListResponse(BaseModel):
    """Paginated list of sessions"""
    items: List[AIMatchSessionResponse]
    total: int
    page: int
    page_size: int


class UpdateResultStatusRequest(BaseModel):
    """Request to update result status"""
    status: str = Field(..., description="New status: pending, shortlisted, rejected, contacted")


@router.post("/run", response_model=AIMatchSessionResponse)
async def run_ai_talent_match(
    request: AIMatchRunRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_match:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    import time as _time

    if not request.jd_id and not request.search_query:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either jd_id or search_query is required",
        )

    ai_match_service = AITalentMatchService(db, embedding_model=request.embedding_model)
    ai_match_service.tenant_id = str(current_user.tenant_id)
    ai_match_service.resource_id = str(request.jd_id) if request.jd_id else None
    _start_time = _time.time()

    try:
        session = await ai_match_service.run_match(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            jd_id=request.jd_id,
            search_query=request.search_query,
            min_similarity=request.min_similarity,
        )

        # Get results from session object (already built before commit)
        results = getattr(session, '_results_data', []) or getattr(session, 'results_data', [])
        print(f"[AI-MATCH] Returning {len(results)} results to client")

        # Log audit
        _execution_time_ms = int((_time.time() - _start_time) * 1000)
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.AI_MATCH_RUN,
                entity_type="ai_talent_match_session",
                entity_id=session.id,
                details={
                    "jd_id": str(request.jd_id) if request.jd_id else None,
                    "search_query": request.search_query,
                    "total_matches": session.total_matches or 0,
                    "execution_time_ms": _execution_time_ms,
                    "embedding_model": request.embedding_model,
                    "min_similarity": request.min_similarity,
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as e:
            print(f"[AUDIT] Failed to log AI match: {e}")

        return AIMatchSessionResponse(
            id=session.id,
            jd_id=session.jd_id,
            search_query=session.search_query,
            total_matches=session.total_matches or 0,
            shortlisted=session.shortlisted or 0,
            rejected=session.rejected or 0,
            status=session.status,
            created_at=session.created_at.isoformat() if session.created_at else None,
            completed_at=session.completed_at.isoformat() if session.completed_at else None,
            results=[AIMatchResultItem(**r) for r in results],
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        import traceback
        print(f"[AI-MATCH ERROR] {str(e)}")
        print(traceback.format_exc())

        # Audit log: AI match failure
        _execution_time_ms = int((_time.time() - _start_time) * 1000)
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.AI_MATCH_FAILED,
                entity_type="ai_talent_match_session",
                details={
                    "jd_id": str(request.jd_id) if request.jd_id else None,
                    "search_query": request.search_query,
                    "error": str(e)[:200],
                    "execution_time_ms": _execution_time_ms,
                    "embedding_model": request.embedding_model,
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Match failed: {str(e)}",
        )


@router.get("/sessions", response_model=AIMatchSessionListResponse)
async def list_match_sessions(
    jd_id: Optional[UUID] = None,
    status: Optional[str] = Query(None, description="Filter by status: processing, completed, error"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all AI Talent Match sessions.
    """
    ai_match_service = AITalentMatchService(db)
    sessions, total = await ai_match_service.list_sessions(
        tenant_id=current_user.tenant_id,
        jd_id=jd_id,
        status=status,
        page=page,
        page_size=page_size,
    )

    return AIMatchSessionListResponse(
        items=[
            AIMatchSessionResponse(
                id=s.id,
                jd_id=s.jd_id,
                search_query=s.search_query,
                total_matches=s.total_matches or 0,
                shortlisted=s.shortlisted or 0,
                rejected=s.rejected or 0,
                status=s.status,
                created_at=s.created_at.isoformat() if s.created_at else None,
                completed_at=s.completed_at.isoformat() if s.completed_at else None,
                results=[],
            )
            for s in sessions
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/sessions/{session_id}", response_model=AIMatchSessionResponse)
async def get_match_session(
    session_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific AI Talent Match session with results.
    """
    ai_match_service = AITalentMatchService(db)
    session = await ai_match_service.get_session_by_id(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    # Get results
    results = await ai_match_service.get_session_results(
        session_id=session.id,
        tenant_id=current_user.tenant_id,
    )

    return AIMatchSessionResponse(
        id=session.id,
        jd_id=session.jd_id,
        search_query=session.search_query,
        total_matches=session.total_matches or 0,
        shortlisted=session.shortlisted or 0,
        rejected=session.rejected or 0,
        status=session.status,
        created_at=session.created_at.isoformat() if session.created_at else None,
        completed_at=session.completed_at.isoformat() if session.completed_at else None,
        results=[AIMatchResultItem(**r) for r in results],
    )


@router.get("/sessions/{session_id}/results")
async def get_session_results(
    session_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get match results for a session.
    """
    ai_match_service = AITalentMatchService(db)

    session = await ai_match_service.get_session_by_id(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    results = await ai_match_service.get_session_results(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    return {"results": results, "total": len(results)}


@router.put("/results/{result_id}/status")
async def update_result_status(
    result_id: UUID,
    request: UpdateResultStatusRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_match:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update the status of a match result (shortlist, reject, etc.)
    """
    valid_statuses = ["pending", "shortlisted", "rejected", "contacted"]
    if request.status not in valid_statuses:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid status. Must be one of: {valid_statuses}",
        )

    ai_match_service = AITalentMatchService(db)
    result = await ai_match_service.update_result_status(
        result_id=result_id,
        tenant_id=current_user.tenant_id,
        status=request.status,
    )

    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Result not found",
        )

    return {"message": "Status updated", "status": result.status}


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_match:run")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a match session and its results.
    """
    ai_match_service = AITalentMatchService(db)
    success = await ai_match_service.delete_session(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )


@router.get("/shortlisted")
async def get_shortlisted_candidates(
    jd_id: Optional[UUID] = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all shortlisted candidates across sessions.
    """
    ai_match_service = AITalentMatchService(db)
    candidates = await ai_match_service.get_shortlisted_candidates(
        tenant_id=current_user.tenant_id,
        jd_id=jd_id,
    )

    return {"candidates": candidates, "total": len(candidates)}


@router.post("/sessions/{session_id}/submit-for-scoring")
async def submit_matches_for_scoring(
    session_id: UUID,
    resume_ids: List[UUID],
    current_user: CurrentUser = Depends(require_rbac_permission("ai_match:run")),
    scoring_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),  # RBAC: Requires scoring permission
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Submit selected AI Talent Match results for Resume Scoring.
    This is a shortcut to start scoring from match results.

    **RBAC**: Requires BOTH permissions:
    - ai_match:run (to access AI match results)
    - scoring:score (to trigger resume scoring)
    """
    from app.services.resume_scoring import ScoringService

    ai_match_service = AITalentMatchService(db)
    session = await ai_match_service.get_session_by_id(
        session_id=session_id,
        tenant_id=current_user.tenant_id,
    )

    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    if not session.jd_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Session has no associated JD for scoring",
        )

    scoring_service = ScoringService(db)
    job = await scoring_service.create_bulk_job(
        tenant_id=current_user.tenant_id,
        jd_id=session.jd_id,
        resume_ids=resume_ids,
    )

    return {"job_id": job.id, "message": "Scoring job created"}
