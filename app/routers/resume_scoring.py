"""
Resume Scoring Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel

from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser
from app.services.scoring import ScoringService
from app.services.usage_tracking import track_resume_scoring
from app.database import get_db as get_main_db

router = APIRouter()


# Simplified schemas for scoring
class ScoringRequest(BaseModel):
    jd_id: UUID
    resume_id: UUID


class BulkScoringRequest(BaseModel):
    jd_id: UUID
    resume_ids: List[UUID]


@router.post("/score")
async def score_resume(
    request: ScoringRequest,
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Score a single resume against a JD.
    **Consumes 1 Resume Scoring Unit (RS)**
    """
    # Check quota before scoring
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="RS",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Resume scoring quota exhausted. Used: {quota_check.get('used', 0)}/{quota_check.get('limit', 0)}. Please upgrade your plan."
        )

    from app.services.job_description import JDService

    # Get JD data
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found"
        )

    jd_data = {
        "id": str(jd.id),
        "title": jd.title,
        "department": jd.department or "",
        "location": jd.location or "",
        "description": jd.description or "",
        "skills_required": jd.must_have_skills or [],
        "nice_to_have_skills": jd.nice_to_have_skills or [],
        "experience_required": f"{jd.experience_min or 0}-{jd.experience_max or 0} years",
        "experience_min": jd.experience_min or 0,
        "experience_max": jd.experience_max or 0,
        "education_requirements": jd.education_requirements or {},
        "industry_type": jd.industry_type or "",
    }

    scoring_service = ScoringService(db, isolation_type=current_user.isolation_type)
    result = await scoring_service.score_resume(
        jd_id=request.jd_id,
        resume_id=request.resume_id,
        jd_data=jd_data,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )

    # Track usage in main database (based on plan)
    await track_resume_scoring(
        db=main_db,
        tenant_id=current_user.tenant_id,
        resume_id=str(request.resume_id),
        jd_id=str(request.jd_id),
        user_id=current_user.id,
    )

    return result


@router.post("/bulk")
async def bulk_score_resumes(
    request: BulkScoringRequest,
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Submit multiple resumes for scoring.
    Returns results with scores.
    **Consumes 1 Resume Scoring Unit per resume**
    """
    from app.services.job_description import JDService
    from app.services.usage_tracking import check_quota_external

    if not request.resume_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one resume ID is required"
        )

    # Check quota before bulk scoring
    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="RS",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Resume scoring quota exhausted. Used: {quota_check.get('used', 0)}/{quota_check.get('limit', 0)}. Please upgrade your plan."
        )

    # Check if remaining quota is enough for bulk scoring
    remaining = quota_check.get("remaining", 0)
    if remaining < len(request.resume_ids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Insufficient Resume Scoring quota. Need {len(request.resume_ids)} units, only {remaining} remaining."
        )

    # Get JD data
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found"
        )

    jd_data = {
        "id": str(jd.id),
        "title": jd.title,
        "department": jd.department or "",
        "location": jd.location or "",
        "description": jd.description or "",
        "skills_required": jd.must_have_skills or [],
        "nice_to_have_skills": jd.nice_to_have_skills or [],
        "experience_required": f"{jd.experience_min or 0}-{jd.experience_max or 0} years",
        "experience_min": jd.experience_min or 0,
        "experience_max": jd.experience_max or 0,
        "education_requirements": jd.education_requirements or {},
        "industry_type": jd.industry_type or "",
    }

    scoring_service = ScoringService(db, isolation_type=current_user.isolation_type)
    result = await scoring_service.bulk_score(
        jd_id=request.jd_id,
        resume_ids=request.resume_ids,
        jd_data=jd_data,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )

    # Track usage for each scored resume (based on plan)
    for resume_id in request.resume_ids:
        await track_resume_scoring(
            db=main_db,
            tenant_id=current_user.tenant_id,
            resume_id=str(resume_id),
            jd_id=str(request.jd_id),
            user_id=current_user.id,
        )

    return result


@router.get("/bulk/{job_id}")
async def get_bulk_scoring_status(
    job_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the status of a bulk scoring job.
    """
    # Return completed since we process synchronously for now
    return {
        "job_id": job_id,
        "status": "completed",
        "message": "Bulk scoring completed",
    }


@router.get("/jd/{jd_id}")
async def list_jd_scored_resumes(
    jd_id: UUID,
    match_status: Optional[str] = Query(None, description="excellent, partial, no_match"),
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all scored resumes for a specific JD.
    """
    # TODO: Implement when we have a scores table
    return {
        "items": [],
        "total": 0,
        "page": page,
        "page_size": page_size,
        "total_pages": 0,
        "excellent_count": 0,
        "partial_count": 0,
        "no_match_count": 0,
    }


@router.get("/{score_id}")
async def get_score_detail(
    score_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get detailed scoring result including score breakdown.
    """
    # TODO: Implement when we have a scores table
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Score not found",
    )


@router.post("/export/excel")
async def export_scored_resumes_excel(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export scored resumes to Excel.
    """
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Excel export not yet implemented"
    )


@router.post("/export/scorecard")
async def export_scorecards_pdf(
    score_ids: List[UUID],
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export scorecard(s) as PDF.
    """
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Scorecard export not yet implemented"
    )
