"""
Job Description Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID

from app.database import get_db
from app.schemas.job_description import (
    JDCreate,
    JDUpdate,
    JDResponse,
    JDListResponse,
    JDGenerateRequest,
    JDGenerateResponse,
    JDExtractedParams,
)
from app.services.job_description import JDService
from app.dependencies import get_current_user, require_permission
from app.models.user import User
from app.models.job_description import JDStatus

router = APIRouter()


@router.get("", response_model=JDListResponse)
async def list_job_descriptions(
    status: Optional[JDStatus] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List all job descriptions for the tenant.
    Supports filtering by status and search.
    """
    jd_service = JDService(db)
    return await jd_service.list_jds(
        tenant_id=current_user.tenant_id,
        status=status,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/{jd_id}", response_model=JDResponse)
async def get_job_description(
    jd_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a specific job description by ID.
    """
    jd_service = JDService(db)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("", response_model=JDResponse, status_code=status.HTTP_201_CREATED)
async def create_job_description(
    request: JDCreate,
    current_user: User = Depends(require_permission("can_create_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new job description manually.
    """
    jd_service = JDService(db)
    return await jd_service.create_jd(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )


@router.post("/generate", response_model=JDGenerateResponse)
async def generate_job_description(
    request: JDGenerateRequest,
    current_user: User = Depends(require_permission("can_create_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Generate a job description using AI based on a prompt.
    Returns the generated JD and extracted parameters for review.
    """
    jd_service = JDService(db)
    return await jd_service.generate_jd_with_ai(request.prompt)


@router.post("/{jd_id}/extract-params", response_model=JDExtractedParams)
async def extract_jd_parameters(
    jd_id: UUID,
    current_user: User = Depends(require_permission("can_manage_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Extract parameters from an existing JD using LLM.
    """
    jd_service = JDService(db)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return await jd_service.extract_parameters(jd.description)


@router.put("/{jd_id}", response_model=JDResponse)
async def update_job_description(
    jd_id: UUID,
    request: JDUpdate,
    current_user: User = Depends(require_permission("can_manage_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Update a job description.
    """
    jd_service = JDService(db)
    jd = await jd_service.update_jd(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        data=request,
    )

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/publish", response_model=JDResponse)
async def publish_job_description(
    jd_id: UUID,
    current_user: User = Depends(require_permission("can_manage_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Publish a job description, making it available for scoring and assessments.
    """
    jd_service = JDService(db)
    jd = await jd_service.publish_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/archive", response_model=JDResponse)
async def archive_job_description(
    jd_id: UUID,
    current_user: User = Depends(require_permission("can_manage_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Archive a job description.
    """
    jd_service = JDService(db)
    jd = await jd_service.archive_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.delete("/{jd_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job_description(
    jd_id: UUID,
    current_user: User = Depends(require_permission("can_manage_jd")),
    db: AsyncSession = Depends(get_db),
):
    """
    Delete a job description (only drafts can be deleted).
    """
    jd_service = JDService(db)
    success = await jd_service.delete_jd(jd_id, current_user.tenant_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete published job descriptions",
        )


@router.get("/{jd_id}/scored-resumes")
async def get_jd_scored_resumes(
    jd_id: UUID,
    match_status: Optional[str] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get all scored resumes for a specific JD.
    """
    from app.services.resume_scoring import ScoringService

    scoring_service = ScoringService(db)
    return await scoring_service.get_jd_scored_resumes(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        match_status=match_status,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/{jd_id}/assessments")
async def get_jd_assessments(
    jd_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get all assessments linked to a specific JD.
    """
    from app.services.assessment import AssessmentService

    assessment_service = AssessmentService(db)
    return await assessment_service.get_jd_assessments(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
    )
