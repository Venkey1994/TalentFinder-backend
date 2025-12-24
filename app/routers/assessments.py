"""
Assessment Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional, List
from uuid import UUID

from app.database import get_db
from app.schemas.assessment import (
    AssessmentCreate,
    AssessmentUpdate,
    AssessmentResponse,
    AssessmentListResponse,
    InvitationCreate,
    BulkInvitationCreate,
    InvitationResponse,
    InvitationListResponse,
    AssessmentAttemptResponse,
    AssessmentResultsListResponse,
    CandidateAssessmentInfo,
    CandidateAssessmentStart,
    AssessmentProgressResponse,
    CandidateAnswerSubmit,
)
from app.services.assessment import AssessmentService
from app.services.usage_tracking import track_assessment
from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser
from app.models.user import User
from app.models.assessment import AssessmentStatus, Assessment, AssessmentAttempt

router = APIRouter()


# ==================== RECRUITER ENDPOINTS ====================

@router.get("", response_model=AssessmentListResponse)
async def list_assessments(
    jd_id: Optional[UUID] = None,
    status: Optional[AssessmentStatus] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all assessments for the tenant.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    assessments, total = await assessment_service.list_assessments(
        tenant_id=current_user.tenant_id,
        jd_id=jd_id,
        status=status,
        search=search,
        page=page,
        page_size=page_size,
    )

    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return AssessmentListResponse(
        items=[AssessmentResponse.model_validate(a) for a in assessments],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{assessment_id}", response_model=AssessmentResponse)
async def get_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific assessment by ID.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    assessment = await assessment_service.get_assessment(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
    )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    return assessment


@router.post("", response_model=AssessmentResponse, status_code=status.HTTP_201_CREATED)
async def create_assessment(
    request: AssessmentCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new assessment.

    - Duration is fixed at 30 minutes
    - Section percentages must sum to 100%
    - Coding is enabled only if JD requires coding skills
    """
    # Validate percentages
    total = 0
    if request.hr_enabled:
        total += request.hr_percentage
    if request.technical_enabled:
        total += request.technical_percentage
    if request.coding_enabled:
        total += request.coding_percentage

    if total != 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Section percentages must sum to 100%",
        )

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    return await assessment_service.create_assessment(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )


@router.put("/{assessment_id}", response_model=AssessmentResponse)
async def update_assessment(
    assessment_id: UUID,
    request: AssessmentUpdate,
    current_user: CurrentUser = Depends(require_permission("can_create_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update an assessment (only drafts can be updated).
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    assessment = await assessment_service.update_assessment(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        data=request,
    )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found or cannot be updated",
        )

    return assessment


@router.post("/{assessment_id}/publish", response_model=AssessmentResponse)
async def publish_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_create_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Publish an assessment, making it available for invitations.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    assessment = await assessment_service.publish_assessment(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
    )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    return assessment


@router.delete("/{assessment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_create_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete an assessment (only drafts can be deleted).
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    success = await assessment_service.delete_assessment(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete published assessments",
        )


# ==================== INVITATION ENDPOINTS ====================

@router.post("/{assessment_id}/invite", response_model=InvitationResponse)
async def invite_candidate(
    assessment_id: UUID,
    request: InvitationCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Invite a single candidate for an assessment.

    **Consumes 1 Assessment Unit upon completion**
    """
    # Check quota before inviting
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="AS",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Assessment quota exhausted. Used: {quota_check.get('used', 0)}/{quota_check.get('limit', 0)}. Please upgrade your plan."
        )

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    return await assessment_service.create_invitation(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )


@router.post("/{assessment_id}/invite/bulk", response_model=List[InvitationResponse])
async def bulk_invite_candidates(
    assessment_id: UUID,
    request: BulkInvitationCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Invite multiple candidates for an assessment.
    **Consumes 1 Assessment Unit per candidate**
    """
    # Check quota before inviting
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="AS",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Assessment quota exhausted. Used: {quota_check.get('used', 0)}/{quota_check.get('limit', 0)}. Please upgrade your plan."
        )

    # Also check if remaining quota is enough for bulk invite
    remaining = quota_check.get("remaining", 0)
    if remaining < len(request.candidates):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Insufficient Assessment quota. Need {len(request.candidates)} units, only {remaining} remaining."
        )

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    return await assessment_service.create_bulk_invitations(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        candidates=request.candidates,
    )


@router.get("/{assessment_id}/invitations", response_model=InvitationListResponse)
async def list_invitations(
    assessment_id: UUID,
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all invitations for an assessment.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    return await assessment_service.list_invitations(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.get("/{assessment_id}/results", response_model=AssessmentResultsListResponse)
async def list_assessment_results(
    assessment_id: UUID,
    passed: Optional[bool] = None,
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List completed assessment results.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    return await assessment_service.list_results(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        passed=passed,
        score_min=score_min,
        score_max=score_max,
        search=search,
        page=page,
        page_size=page_size,
    )


# ==================== CANDIDATE ENDPOINTS (PUBLIC) ====================

@router.get("/candidate/{token}", response_model=CandidateAssessmentInfo)
async def get_candidate_assessment_info(
    token: UUID,
    db: AsyncSession = Depends(get_db),
):
    """
    Get assessment info for candidate (before starting).
    This is a PUBLIC endpoint - no auth required.
    """
    assessment_service = AssessmentService(db)
    info = await assessment_service.get_candidate_assessment_info(token)

    if not info:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found or expired",
        )

    return info


@router.post("/candidate/start", response_model=AssessmentProgressResponse)
async def start_candidate_assessment(
    request: CandidateAssessmentStart,
    db: AsyncSession = Depends(get_db),
):
    """
    Start the assessment (candidate accepts consent).
    Generates questions in real-time using AI.
    This is a PUBLIC endpoint.
    """
    assessment_service = AssessmentService(db)
    progress = await assessment_service.start_assessment(
        token=request.invitation_token,
        consent_accepted=request.consent_accepted,
    )

    if not progress:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not start assessment",
        )

    return progress


@router.post("/candidate/answer")
async def submit_candidate_answer(
    request: CandidateAnswerSubmit,
    db: AsyncSession = Depends(get_db),
):
    """
    Submit answer for a question.
    Auto-saves progress.
    """
    assessment_service = AssessmentService(db)
    result = await assessment_service.submit_answer(
        question_id=request.question_id,
        answer=request.answer,
    )

    if not result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not submit answer",
        )

    return result


@router.post("/candidate/{attempt_id}/complete")
async def complete_candidate_assessment(
    attempt_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    """
    Complete the assessment (manual submit or auto-submit at 30 min).
    **Consumes 1 Assessment Unit**
    """
    assessment_service = AssessmentService(db)
    result = await assessment_service.complete_assessment(attempt_id)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not complete assessment",
        )

    # Track assessment usage
    # Get attempt with assessment to find tenant_id
    attempt_result = await db.execute(
        select(AssessmentAttempt).where(AssessmentAttempt.id == attempt_id)
    )
    attempt = attempt_result.scalar_one_or_none()

    if attempt:
        # Get the assessment to find tenant_id
        assessment_result = await db.execute(
            select(Assessment).where(Assessment.id == attempt.assessment_id)
        )
        assessment = assessment_result.scalar_one_or_none()

        if assessment:
            # Track assessment usage (based on plan)
            await track_assessment(
                db=db,
                tenant_id=assessment.tenant_id,
                assessment_id=str(attempt_id),
                assessment_type="online_assessment",
                candidate_id=str(attempt.candidate_email) if hasattr(attempt, 'candidate_email') else None,
            )

    return result
