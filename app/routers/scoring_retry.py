"""
Scoring Retry Router
Dedicated endpoints for retrying failed resume scoring attempts.
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from typing import List, Optional
from uuid import UUID
from datetime import datetime

from app.database import get_db as get_main_db
from app.dependencies import get_tenant_db, require_permission, require_rbac_permission, get_current_user, CurrentUser
from app.models.user import User
from app.models.resume_score import ResumeScore
from app.models.audit import AuditAction
from app.services.audit import log_audit
from app.utils.scoring_errors import (
    ScoringErrorCode,
    ScoringError,
    categorize_exception,
    create_timeout_error,
)
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1/scoring/retry", tags=["Resume Scoring - Retry"])


class RetryScoreRequest(BaseModel):
    """Request schema for retrying a score"""
    score_id: UUID
    force: bool = False  # Force retry even if successful


class BulkRetryRequest(BaseModel):
    """Request schema for bulk retry"""
    score_ids: Optional[List[UUID]] = None  # Specific scores to retry
    jd_id: Optional[UUID] = None  # OR retry all failed for this JD
    status_filter: str = "FAILED"  # Only retry FAILED ones by default
    force: bool = False  # Force retry successful ones too


class RetryResponse(BaseModel):
    """Response schema for retry operations"""
    score_id: UUID
    resume_id: UUID
    jd_id: UUID
    status: str  # SUCCESS, FAILED, SKIPPED
    message: str
    overall_score: Optional[float] = None
    match_status: Optional[str] = None
    unit_consumed: bool = False


class BulkRetryResponse(BaseModel):
    """Response schema for bulk retry"""
    total: int
    succeeded: int
    failed: int
    skipped: int
    unit_consumed: int
    results: List[RetryResponse]


@router.post("/single", response_model=RetryResponse)
async def retry_single_failed_scoring(
    request: RetryScoreRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),  # RBAC: Requires scoring permission
    tenant_db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Retry a failed scoring attempt OR force re-score a successful one.

    **Retry Logic**:
    - If score status is FAILED → Retry allowed, unit validated
    - If score status is SUCCESS and force=False → Reject with error
    - If score status is SUCCESS and force=True → Re-score and log as RESCORE
    - Previous logs retained
    - New attempt logged separately

    **Unit Deduction**:
    - FAILED retry → Validates units, consumes on success
    - SUCCESS force retry → Validates units, consumes on success (new score)

    **Audit Trail**:
    - All retry attempts logged separately
    - Original logs retained for traceability
    """
    from app.middleware.unit_validation import (
        validate_unit_availability,
        consume_unit_on_success,
        log_scoring_attempt,
    )
    from app.services.resume_scoring import ResumeScoringService
    from app.middleware.unit_visibility import get_user_team

    # Look up user's team for consumption tracking (teams are in tenant schema)
    user_team = await get_user_team(tenant_db, current_user.tenant_id, current_user.id)
    _team_id = user_team["team_id"] if user_team else None
    _team_name = user_team["team_name"] if user_team else None

    # Fetch the score to retry
    score_query = select(ResumeScore).where(
        ResumeScore.id == request.score_id,
        ResumeScore.tenant_id == current_user.tenant_id,
    )
    score_result = await tenant_db.execute(score_query)
    score = score_result.scalar_one_or_none()

    if not score:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ScoringError.create_error_response(
                error_code=ScoringErrorCode.SYSTEM_ERROR,
                user_message="Score not found or you don't have permission to retry it.",
                retry_allowed=False,
            )
        )

    # Check if retry is allowed
    # If score is successful and force=False, reject
    if score.overall_score is not None and not request.force:
        return RetryResponse(
            score_id=score.id,
            resume_id=score.resume_id,
            jd_id=score.job_description_id,
            status="SKIPPED",
            message="Score already exists and is successful. Use force=true to re-score.",
            overall_score=float(score.overall_score) if score.overall_score else None,
            match_status=score.match_status,
            unit_consumed=False,
        )

    # Validate unit availability
    try:
        is_available, available_units, error_msg = await validate_unit_availability(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units_required=1,
            user_id=current_user.id,
            action_description="retry resume scoring",
        )
    except Exception as validation_error:
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=score.resume_id,
            jd_id=score.job_description_id,
            scoring_status="BLOCKED",
            unit_consumed=False,
            error_message=str(validation_error),
        )
        raise

    # Retry the scoring
    scoring_service = ResumeScoringService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        import asyncio
        from app.agents.scoring_agent import SCORING_TIMEOUT_SECONDS

        # Wrap scoring with timeout
        new_score = await asyncio.wait_for(
            scoring_service.score_resume(
                tenant_id=current_user.tenant_id,
                jd_id=score.job_description_id,
                resume_id=score.resume_id,
                user_id=current_user.id,
            ),
            timeout=SCORING_TIMEOUT_SECONDS
        )

        # Consume unit on success
        unit_consumed, remaining_units = await consume_unit_on_success(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=current_user.name,
            entity_type="resume_score",
            entity_id=new_score.id,
            entity_name=f"Resume {score.resume_id}",
            job_description_id=score.job_description_id,
            scoring_status="SUCCESS",
            score_id=new_score.id,
            overall_score=float(new_score.overall_score) if new_score.overall_score else None,
            team_id=_team_id,
            team_name=_team_name,
        )

        # Log successful retry
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=score.resume_id,
            jd_id=score.job_description_id,
            scoring_status="SUCCESS" if not request.force else "RESCORE",
            unit_consumed=unit_consumed,
            score_id=new_score.id,
            overall_score=float(new_score.overall_score) if new_score.overall_score else None,
            match_result=new_score.match_status,
        )

        # Log to tenant audit trail
        try:
            await log_audit(
                db=tenant_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SCORING_COMPLETE,
                entity_type="resume_score",
                entity_id=new_score.id,
                details={
                    "status": "completed",
                    "resume_id": str(score.resume_id),
                    "jd_id": str(score.job_description_id),
                    "overall_score": float(new_score.overall_score) if new_score.overall_score else 0,
                    "scoring_type": "retry" if not request.force else "rescore",
                },
                units_consumed=1 if unit_consumed else 0,
                unit_type="RS",
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[AUDIT] Failed to log retry scoring: {audit_err}")

        return RetryResponse(
            score_id=new_score.id,
            resume_id=score.resume_id,
            jd_id=score.job_description_id,
            status="SUCCESS",
            message="Retry successful" if not request.force else "Re-scored successfully",
            overall_score=float(new_score.overall_score) if new_score.overall_score else None,
            match_status=new_score.match_status,
            unit_consumed=unit_consumed,
        )

    except asyncio.TimeoutError:
        # Log timeout failure
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=score.resume_id,
            jd_id=score.job_description_id,
            scoring_status="FAILED",
            unit_consumed=False,
            error_message=f"Retry timeout: Scoring took longer than {SCORING_TIMEOUT_SECONDS}s",
        )
        # Log to tenant audit trail
        try:
            await log_audit(
                db=tenant_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SCORING_FAILED,
                entity_type="resume_score",
                details={
                    "status": "interrupted",
                    "resume_id": str(score.resume_id),
                    "jd_id": str(score.job_description_id),
                    "error": f"Retry timeout: {SCORING_TIMEOUT_SECONDS}s exceeded",
                    "scoring_type": "retry",
                },
                units_consumed=0,
                unit_type="RS",
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise create_timeout_error(SCORING_TIMEOUT_SECONDS)

    except Exception as e:
        # Log retry failure
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=score.resume_id,
            jd_id=score.job_description_id,
            scoring_status="FAILED",
            unit_consumed=False,
            error_message=f"Retry failed: {str(e)}",
        )
        # Log to tenant audit trail
        try:
            await log_audit(
                db=tenant_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SCORING_FAILED,
                entity_type="resume_score",
                details={
                    "status": "failed",
                    "resume_id": str(score.resume_id),
                    "jd_id": str(score.job_description_id),
                    "error": str(e)[:500],
                    "scoring_type": "retry",
                },
                units_consumed=0,
                unit_type="RS",
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise categorize_exception(e)


@router.post("/bulk", response_model=BulkRetryResponse)
async def bulk_retry_failed_scoring(
    request: BulkRetryRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),  # RBAC: Requires scoring permission
    tenant_db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Retry multiple failed scoring attempts.

    **Two Modes**:
    1. **Specific scores**: Provide score_ids list
    2. **All failed for JD**: Provide jd_id and status_filter

    **Batch Processing**:
    - Validates total units needed upfront
    - Processes each resume individually
    - Continues on failure (doesn't fail entire batch)
    - Logs each attempt separately

    **Returns**:
    - Summary: total, succeeded, failed, skipped, unit_consumed
    - Detailed results per resume
    """
    from app.middleware.unit_validation import (
        validate_unit_availability,
        consume_unit_on_success,
        log_scoring_attempt,
    )
    from app.services.resume_scoring import ResumeScoringService
    from app.middleware.unit_visibility import get_user_team
    import asyncio
    from app.agents.scoring_agent import SCORING_TIMEOUT_SECONDS

    # Look up user's team for consumption tracking (teams are in tenant schema)
    _bulk_user_team = await get_user_team(tenant_db, current_user.tenant_id, current_user.id)
    _bulk_team_id = _bulk_user_team["team_id"] if _bulk_user_team else None
    _bulk_team_name = _bulk_user_team["team_name"] if _bulk_user_team else None

    # Fetch scores to retry
    if request.score_ids:
        # Mode 1: Specific scores
        query = select(ResumeScore).where(
            ResumeScore.id.in_(request.score_ids),
            ResumeScore.tenant_id == current_user.tenant_id,
        )
    elif request.jd_id:
        # Mode 2: All failed for JD
        query = select(ResumeScore).where(
            ResumeScore.job_description_id == request.jd_id,
            ResumeScore.tenant_id == current_user.tenant_id,
        )
        # Filter by status if not force
        if not request.force:
            query = query.where(ResumeScore.overall_score.is_(None))  # Failed ones have NULL score
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either score_ids or jd_id must be provided"
        )

    result = await tenant_db.execute(query)
    scores = result.scalars().all()

    if not scores:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No scores found to retry"
        )

    # Validate total units needed
    units_needed = len(scores)
    try:
        is_available, available_units, error_msg = await validate_unit_availability(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units_required=units_needed,
            user_id=current_user.id,
            action_description=f"bulk retry {units_needed} resumes",
        )
    except Exception as validation_error:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=str(validation_error)
        )

    # Process each score
    results = []
    succeeded = 0
    failed = 0
    skipped = 0
    total_units_consumed = 0

    scoring_service = ResumeScoringService(tenant_db, isolation_type=current_user.isolation_type)

    for score in scores:
        # Check if should skip
        if score.overall_score is not None and not request.force:
            results.append(RetryResponse(
                score_id=score.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                status="SKIPPED",
                message="Already successful. Use force=true to re-score.",
                overall_score=float(score.overall_score),
                match_status=score.match_status,
                unit_consumed=False,
            ))
            skipped += 1
            continue

        # Retry scoring
        try:
            new_score = await asyncio.wait_for(
                scoring_service.score_resume(
                    tenant_id=current_user.tenant_id,
                    jd_id=score.job_description_id,
                    resume_id=score.resume_id,
                    user_id=current_user.id,
                ),
                timeout=SCORING_TIMEOUT_SECONDS
            )

            # Consume unit
            unit_consumed, _ = await consume_unit_on_success(
                db=main_db,
                tenant_id=current_user.tenant_id,
                unit_type="RS",
                user_id=current_user.id,
                user_email=current_user.email,
                user_name=current_user.name,
                entity_type="resume_score",
                entity_id=new_score.id,
                entity_name=f"Resume {score.resume_id}",
                job_description_id=score.job_description_id,
                scoring_status="SUCCESS",
                score_id=new_score.id,
                overall_score=float(new_score.overall_score) if new_score.overall_score else None,
                team_id=_bulk_team_id,
                team_name=_bulk_team_name,
            )

            # Log success
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                scoring_status="SUCCESS",
                unit_consumed=unit_consumed,
                score_id=new_score.id,
                overall_score=float(new_score.overall_score) if new_score.overall_score else None,
                match_result=new_score.match_status,
            )

            # Log to tenant audit trail
            try:
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_COMPLETE,
                    entity_type="resume_score",
                    entity_id=new_score.id,
                    details={
                        "status": "completed",
                        "resume_id": str(score.resume_id),
                        "jd_id": str(score.job_description_id),
                        "overall_score": float(new_score.overall_score) if new_score.overall_score else 0,
                        "scoring_type": "bulk_retry",
                    },
                    units_consumed=1 if unit_consumed else 0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception as audit_err:
                print(f"[AUDIT] Failed to log bulk retry scoring: {audit_err}")

            results.append(RetryResponse(
                score_id=new_score.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                status="SUCCESS",
                message="Retry successful",
                overall_score=float(new_score.overall_score) if new_score.overall_score else None,
                match_status=new_score.match_status,
                unit_consumed=unit_consumed,
            ))
            succeeded += 1
            if unit_consumed:
                total_units_consumed += 1

        except asyncio.TimeoutError:
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=f"Timeout: {SCORING_TIMEOUT_SECONDS}s exceeded",
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "interrupted",
                        "resume_id": str(score.resume_id),
                        "jd_id": str(score.job_description_id),
                        "error": f"Timeout: {SCORING_TIMEOUT_SECONDS}s exceeded",
                        "scoring_type": "bulk_retry",
                    },
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass
            results.append(RetryResponse(
                score_id=score.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                status="FAILED",
                message=f"Timeout: Scoring took longer than {SCORING_TIMEOUT_SECONDS}s",
                unit_consumed=False,
            ))
            failed += 1

        except Exception as e:
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=str(e),
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "failed",
                        "resume_id": str(score.resume_id),
                        "jd_id": str(score.job_description_id),
                        "error": str(e)[:500],
                        "scoring_type": "bulk_retry",
                    },
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass
            results.append(RetryResponse(
                score_id=score.id,
                resume_id=score.resume_id,
                jd_id=score.job_description_id,
                status="FAILED",
                message=f"Error: {str(e)}",
                unit_consumed=False,
            ))
            failed += 1

    return BulkRetryResponse(
        total=len(scores),
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        unit_consumed=total_units_consumed,
        results=results,
    )
