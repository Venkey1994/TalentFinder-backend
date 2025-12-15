"""
Resume Scoring Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID

from app.database import get_db
from app.schemas.resume_score import (
    ScoringRequest,
    ScoringResponse,
    ScoreDetailResponse,
    BulkScoringRequest,
    BulkScoringResponse,
    ScoredResumeListResponse,
    ExportScoredResumesRequest,
    ScorecardExportRequest,
)
from app.services.resume_scoring import ScoringService
from app.services.subscription import SubscriptionService
from app.dependencies import get_current_user, require_permission
from app.models.user import User

router = APIRouter()


@router.post("/score", response_model=ScoringResponse)
async def score_resume(
    request: ScoringRequest,
    current_user: User = Depends(require_permission("can_view_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Score a single resume against a JD.

    **Consumes 1 Resume Scoring Unit**
    """
    # Check unit availability
    subscription_service = SubscriptionService(db)
    has_units = await subscription_service.has_available_units(
        tenant_id=current_user.tenant_id,
        unit_type="resume_scoring",
        count=1,
    )

    if not has_units:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Insufficient Resume Scoring units",
        )

    scoring_service = ScoringService(db)
    return await scoring_service.score_resume(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        jd_id=request.jd_id,
        resume_id=request.resume_id,
    )


@router.post("/bulk", response_model=BulkScoringResponse)
async def bulk_score_resumes(
    request: BulkScoringRequest,
    current_user: User = Depends(require_permission("can_view_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Submit multiple resumes for scoring.
    Returns a job ID to track progress.

    **Consumes 1 Resume Scoring Unit per resume**
    """
    # Check unit availability
    subscription_service = SubscriptionService(db)
    has_units = await subscription_service.has_available_units(
        tenant_id=current_user.tenant_id,
        unit_type="resume_scoring",
        count=len(request.resume_ids),
    )

    if not has_units:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=f"Insufficient Resume Scoring units. Need {len(request.resume_ids)} units.",
        )

    scoring_service = ScoringService(db)
    return await scoring_service.create_bulk_scoring_job(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        jd_id=request.jd_id,
        resume_ids=request.resume_ids,
    )


@router.get("/bulk/{job_id}", response_model=BulkScoringResponse)
async def get_bulk_scoring_status(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get the status of a bulk scoring job.
    """
    scoring_service = ScoringService(db)
    job = await scoring_service.get_bulk_job_status(
        job_id=job_id,
        tenant_id=current_user.tenant_id,
    )

    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Bulk scoring job not found",
        )

    return job


@router.get("/jd/{jd_id}", response_model=ScoredResumeListResponse)
async def list_jd_scored_resumes(
    jd_id: UUID,
    match_status: Optional[str] = Query(None, description="excellent, partial, no_match"),
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List all scored resumes for a specific JD.
    """
    scoring_service = ScoringService(db)
    return await scoring_service.get_jd_scored_resumes(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        match_status=match_status,
        score_min=score_min,
        score_max=score_max,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/{score_id}", response_model=ScoreDetailResponse)
async def get_score_detail(
    score_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get detailed scoring result including score breakdown.
    """
    scoring_service = ScoringService(db)
    score = await scoring_service.get_score_detail(
        score_id=score_id,
        tenant_id=current_user.tenant_id,
    )

    if not score:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Score not found",
        )

    return score


@router.post("/export/excel")
async def export_scored_resumes_excel(
    request: ExportScoredResumesRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Export scored resumes to Excel.
    Returns a file download.
    """
    from fastapi.responses import FileResponse

    scoring_service = ScoringService(db)
    file_path = await scoring_service.export_to_excel(
        jd_id=request.jd_id,
        tenant_id=current_user.tenant_id,
        resume_ids=request.resume_ids,
        columns=request.columns,
    )

    return FileResponse(
        file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="scored_resumes.xlsx",
    )


@router.post("/export/scorecard")
async def export_scorecards_pdf(
    request: ScorecardExportRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Export scorecard(s) as PDF.
    If multiple scorecards, returns a ZIP file.
    """
    from fastapi.responses import FileResponse

    scoring_service = ScoringService(db)
    file_path, is_zip = await scoring_service.export_scorecards(
        score_ids=request.score_ids,
        tenant_id=current_user.tenant_id,
    )

    if is_zip:
        return FileResponse(
            file_path,
            media_type="application/zip",
            filename="scorecards.zip",
        )
    else:
        return FileResponse(
            file_path,
            media_type="application/pdf",
            filename="scorecard.pdf",
        )
