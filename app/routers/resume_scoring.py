"""
Resume Scoring Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel

from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser
from app.services.resume_scoring import ScoringService as ResumeScoringService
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
    **Consumes 1 Resume Scoring Unit (RS)** - UN03

    UN03 Pattern: Validate → Execute → Consume only on success
    - Units are deducted ONLY after successful scoring
    - No consumption on failure (no refund needed)
    - All attempts are logged for audit
    """
    # UN03 AC7: Validate unit availability BEFORE starting scoring
    from app.middleware.unit_validation import (
        validate_unit_availability,
        consume_unit_on_success,
        log_scoring_attempt
    )

    # Pre-validate availability without consuming
    try:
        is_available, available_units, error_msg = await validate_unit_availability(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units_required=1,
            user_id=current_user.id,
            action_description="resume scoring",
        )
    except Exception as validation_error:
        # UN03 AC8: Tenant status enforcement (SUSPENDED/EXPIRED)
        # UN03 AC6: Log failed validation attempt
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=request.resume_id,
            jd_id=request.jd_id,
            scoring_status="BLOCKED",
            unit_consumed=False,
            error_message=str(validation_error),
        )
        raise

    from app.services.job_description import JDService
    from app.models.resume import Resume
    from sqlalchemy import select
    from app.models.resume_score import ResumeScore

    # UN03 AC5: Retry safety and idempotency check
    # Check if a successful score already exists for this resume+JD combination
    existing_score_query = select(ResumeScore).where(
        ResumeScore.job_description_id == request.jd_id,
        ResumeScore.resume_id == request.resume_id,
    )
    existing_score_result = await db.execute(existing_score_query)
    existing_score = existing_score_result.scalar_one_or_none()

    unit_consumed = False
    remaining_units = available_units

    if existing_score:
        # UN03 AC5: Idempotent - return existing score without consuming another unit
        print(f"[UN03] Existing score found for resume {request.resume_id} + JD {request.jd_id}")
        print(f"[UN03] Returning existing score (idempotent) - no additional unit consumed")
        score = existing_score

    else:
        # No existing score, proceed with new scoring
        print(f"[UN03] No existing score found - proceeding with new scoring")

        # Get JD data
        jd_service = JDService(db, isolation_type=current_user.isolation_type)
        jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

        if not jd:
            # UN03 AC3: No consumption on failure
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message="Job description not found",
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Job description not found"
            )

        # Use ResumeScoringService which saves to database
        scoring_service = ResumeScoringService(db, isolation_type=current_user.isolation_type)

        try:
            # UN03 AC2: Execute scoring operation
            score = await scoring_service.score_resume(
                tenant_id=current_user.tenant_id,
                jd_id=request.jd_id,
                resume_id=request.resume_id,
                user_id=current_user.id,
            )

            # UN03 AC1 & AC4: Consume unit ONLY after successful scoring (atomic)
            unit_consumed, remaining_units = await consume_unit_on_success(
                db=main_db,
                tenant_id=current_user.tenant_id,
                unit_type="RS",
                user_id=current_user.id,
                user_email=current_user.email,
                user_name=current_user.name,
                entity_type="resume_score",
                entity_id=score.id,
                entity_name=f"Resume {request.resume_id}",
                job_description_id=request.jd_id,
                scoring_status="SUCCESS",
                score_id=score.id,
                overall_score=float(score.overall_score) if score.overall_score else None,
            )

            # UN03 AC6: Log successful scoring attempt
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="SUCCESS",
                unit_consumed=unit_consumed,
                score_id=score.id,
                overall_score=float(score.overall_score) if score.overall_score else None,
            )

        except ValueError as e:
            # UN03 AC3: No consumption on failure (validation/parsing error)
            # UN03 AC5: Retry is allowed - no unit consumed, can try again
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=f"Validation error: {str(e)}",
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(e)
            )
        except Exception as e:
            # UN03 AC3: No consumption on failure (LLM timeout, system error, etc.)
            # UN03 AC5: Retry is allowed - no unit consumed, can try again
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=f"System error: {str(e)}",
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to score resume: {str(e)}"
            )

    # Get JD and resume for response (common for both paths)
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

    # Get resume details for response
    from sqlalchemy import select
    resume_query = select(Resume).where(Resume.id == request.resume_id)
    resume_result = await db.execute(resume_query)
    resume = resume_result.scalar_one_or_none()

    # Track usage in tenant database for Recent Activity display
    await track_resume_scoring(
        db=db,
        tenant_id=current_user.tenant_id,
        resume_id=str(request.resume_id),
        jd_id=str(request.jd_id),
        user_id=current_user.id,
    )

    # Convert ResumeScore model to response format
    # Build breakdown array from scoring_details (criteria scores)
    breakdown = []
    criteria_scores = score.scoring_details or {}
    for key, data in criteria_scores.items():
        if isinstance(data, dict):
            category_name = key.replace("_", " ").title()
            breakdown.append({
                "category": category_name,
                "score": float(data.get("score", 0)) * 10,  # Convert 0-10 to 0-100
                "reasoning": data.get("reasoning", "")
            })

    # Calculate match status from overall score
    overall = float(score.overall_score) if score.overall_score else 0
    if overall >= 70:
        match_status = "exact_match"
    elif overall >= 50:
        match_status = "partial_match"
    else:
        match_status = "no_match"

    # Calculate essential/non-essential from component scores
    essential_score = 0
    non_essential_score = 0
    if score.skills_score and score.experience_score and score.education_score:
        essential_score = float((score.skills_score + score.experience_score + score.education_score) / 3)
    if score.cultural_fit_score:
        non_essential_score = float(score.cultural_fit_score)

    # Debug: Log resume data being returned
    print(f"[SCORING-API] ========== RETURNING SCORE DATA ==========")
    print(f"[SCORING-API] Resume found: {resume is not None}")
    if resume:
        print(f"[SCORING-API] candidate_name: {resume.candidate_name}")
        print(f"[SCORING-API] candidate_email: {resume.candidate_email}")
        print(f"[SCORING-API] phone: {resume.phone}")
        print(f"[SCORING-API] current_title: {resume.current_title}")
        print(f"[SCORING-API] current_company: {resume.current_company}")
        print(f"[SCORING-API] location: {resume.location}")
        print(f"[SCORING-API] experience_years: {resume.experience_years}")
        print(f"[SCORING-API] education: {resume.education}")
        print(f"[SCORING-API] skills: {resume.skills}")
    print(f"[SCORING-API] ==========================================")

    # UN03 AC1: Return unit consumption info
    return {
        "id": str(score.id),
        "jd_id": str(score.job_description_id),
        "jd_title": jd.title,
        "resume_id": str(score.resume_id),
        "candidate_name": resume.candidate_name if resume else None,
        "candidate_email": resume.candidate_email if resume else None,
        "phone": resume.phone if resume else None,
        # Additional resume details for Personal Info tab
        "current_title": resume.current_title if resume else None,
        "current_company": resume.current_company if resume else None,
        "location": resume.location if resume else None,
        "experience_years": float(resume.experience_years) if resume and resume.experience_years else None,
        "professional_summary": resume.professional_summary if resume else None,
        # Skills
        "skills": resume.skills if resume else [],
        "technical_skills": resume.technical_skills if resume else [],
        "soft_skills": resume.soft_skills if resume else [],
        # Education and experience
        "education": resume.education if resume else None,
        "education_details": resume.education if resume else [],
        "experience": resume.experience if resume else [],
        "experience_details": resume.experience if resume else [],
        "certifications": resume.certifications if resume else [],
        "languages": resume.languages if resume else [],
        # Scoring results
        "scored_by": str(score.scored_by) if score.scored_by else None,
        "overall_score": overall,
        "essential_score": essential_score,
        "non_essential_score": non_essential_score,
        "match_status": match_status,
        "ai_summary": score.ai_summary,
        "strengths": score.strengths or [],
        "gaps": score.weaknesses or [],
        "score_breakdown": breakdown,
        "criteria_scores": score.scoring_details,
        # UN03: Unit consumption tracking
        "unit_consumed": unit_consumed,
        "remaining_units": remaining_units if unit_consumed else available_units,
        "created_at": score.created_at.isoformat() if score.created_at else None,
    }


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

    # Track usage for each scored resume in tenant database
    for resume_id in request.resume_ids:
        await track_resume_scoring(
            db=db,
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
    match_status: Optional[str] = Query(None, description="exact_match, partial_match, no_match"),
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all scored resumes for a specific JD from database.
    """
    scoring_service = ResumeScoringService(db, isolation_type=current_user.isolation_type)
    result = await scoring_service.get_jd_scored_resumes(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        match_status=match_status,
        search=search,
        page=page,
        page_size=page_size,
    )

    # Count by score ranges (match status is computed from score)
    from sqlalchemy import select, func, case
    from app.models.resume_score import ResumeScore

    # Count excellent (>= 70), partial (50-69), no_match (< 50)
    excellent_query = select(func.count(ResumeScore.id)).where(
        ResumeScore.job_description_id == jd_id,
        ResumeScore.overall_score >= 70
    )
    partial_query = select(func.count(ResumeScore.id)).where(
        ResumeScore.job_description_id == jd_id,
        ResumeScore.overall_score >= 50,
        ResumeScore.overall_score < 70
    )
    no_match_query = select(func.count(ResumeScore.id)).where(
        ResumeScore.job_description_id == jd_id,
        ResumeScore.overall_score < 50
    )

    excellent_count = (await db.execute(excellent_query)).scalar() or 0
    partial_count = (await db.execute(partial_query)).scalar() or 0
    no_match_count = (await db.execute(no_match_query)).scalar() or 0

    return {
        "items": result["items"],
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
        "total_pages": result["total_pages"],
        "excellent_count": excellent_count,
        "partial_count": partial_count,
        "no_match_count": no_match_count,
    }


@router.get("/{score_id}")
async def get_score_detail(
    score_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get detailed scoring result including score breakdown from database.
    """
    scoring_service = ResumeScoringService(db, isolation_type=current_user.isolation_type)
    score = await scoring_service.get_score_by_id(score_id, current_user.tenant_id)

    if not score:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Score not found",
        )

    # Get JD and resume details
    from sqlalchemy import select
    from app.models.job_description import JobDescription
    from app.models.resume import Resume

    jd_result = await db.execute(select(JobDescription).where(JobDescription.id == score.job_description_id))
    jd = jd_result.scalar_one_or_none()

    resume_result = await db.execute(select(Resume).where(Resume.id == score.resume_id))
    resume = resume_result.scalar_one_or_none()

    # Build breakdown array from scoring_details (criteria scores)
    breakdown = []
    criteria_scores = score.scoring_details or {}
    for key, data in criteria_scores.items():
        if isinstance(data, dict):
            category_name = key.replace("_", " ").title()
            breakdown.append({
                "category": category_name,
                "score": float(data.get("score", 0)) * 10,
                "reasoning": data.get("reasoning", "")
            })

    # Calculate match status from overall score
    overall = float(score.overall_score) if score.overall_score else 0
    if overall >= 70:
        match_status = "exact_match"
    elif overall >= 50:
        match_status = "partial_match"
    else:
        match_status = "no_match"

    # Calculate essential/non-essential from component scores
    essential_score = 0
    non_essential_score = 0
    if score.skills_score and score.experience_score and score.education_score:
        essential_score = float((score.skills_score + score.experience_score + score.education_score) / 3)
    if score.cultural_fit_score:
        non_essential_score = float(score.cultural_fit_score)

    return {
        "id": str(score.id),
        "jd_id": str(score.job_description_id),
        "jd_title": jd.title if jd else None,
        "resume_id": str(score.resume_id),
        "candidate_name": resume.candidate_name if resume else None,
        "candidate_email": resume.candidate_email if resume else None,
        "scored_by": str(score.scored_by) if score.scored_by else None,
        "overall_score": overall,
        "essential_score": essential_score,
        "non_essential_score": non_essential_score,
        "match_status": match_status,
        "ai_summary": score.ai_summary,
        "strengths": score.strengths or [],
        "gaps": score.weaknesses or [],
        "score_breakdown": breakdown,
        "criteria_scores": score.scoring_details,
        "unit_consumed": True,
        "created_at": score.created_at.isoformat() if score.created_at else None,
    }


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
