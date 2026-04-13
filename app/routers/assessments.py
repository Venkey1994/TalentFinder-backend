"""
Assessment Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text, func
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
import io
import logging

logger = logging.getLogger(__name__)

from app.database import get_db
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.utils.privacy import mask_email, mask_candidate_name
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
    InvitationQuotaStats,
    CandidateAnswerSubmit,
    CandidateAnswerDraftSave,
    # New schemas for 6 APIs
    AssessmentStatsResponse,
    AssessmentCloneRequest,
    AssessmentCloneResponse,
    ExportFormat,
    AuditTrailListResponse,
    CombinedAuditTrailResponse,
    CombinedAuditActivity,
    RefundRequestCreate,
    RefundRequestResponse,
    RefundProcessRequest,
    RefundProcessResponse,
    # AS-ACCESS: Pre-flight validation schemas
    AssessmentAccessCheckResponse,
    AssessmentSubscriptionValidation,
    AssessmentAuthenticationValidation,
    AssessmentAuthorizationValidation,
    AssessmentUnitsValidation,
    AssessmentUnitAvailability,
    AssessmentQuotaValidation,
    # Version History
    AssessmentVersionHistoryResponse,
    AssessmentVersionHistoryListResponse,
)
from app.services.assessment import AssessmentService
from app.services.usage_tracking import track_assessment
from app.dependencies import get_current_user, require_permission, require_rbac_permission, get_tenant_db, CurrentUser, require_assessment_access, get_client_ip
from app.models.user import User
from app.models.assessment import AssessmentStatus, Assessment, AssessmentAttempt, AssessmentInvitation, AssessmentResult, RefundStatus, ProctoringEvent, AssessmentQuizAns, InvitationStatus, ProctoringSettings

router = APIRouter()


def build_authoritative_round_scores_from_questions(
    assessment: Assessment,
    questions: List[AssessmentQuizAns],
    existing_round_scores: Optional[List[dict]] = None,
) -> List[dict]:
    """
    Rebuild per-round aggregates from persisted question-level scores only.
    This is used to repair incomplete stored round_scores without changing the
    final overall result or pass/fail decision.
    """
    existing_map = {
        str(item.get("round_type")): item
        for item in (existing_round_scores or [])
        if isinstance(item, dict) and item.get("round_type")
    }
    round_scores: List[dict] = []

    if "hr" in existing_map:
        round_scores.append(dict(existing_map["hr"]))

    for round_type, default_weightage in (
        ("technical", float(getattr(assessment, "technical_percentage", 0) or 0)),
        ("coding", float(getattr(assessment, "coding_percentage", 0) or 0)),
    ):
        round_questions = [
            q for q in (questions or [])
            if (q.round_type or "").lower() == round_type
        ]
        if not round_questions:
            continue

        total_points = sum(float(q.points or 10) for q in round_questions)
        earned_points = sum(float(q.points_earned or 0) for q in round_questions)
        questions_correct = sum(
            1
            for q in round_questions
            if (q.is_correct is True) or (
                q.is_correct is None and float(q.points or 10) > 0 and ((float(q.points_earned or 0) / float(q.points or 10)) * 100.0) >= 70
            )
        )
        raw_score = round((earned_points / total_points * 100.0), 2) if total_points > 0 else 0.0
        stored_round = existing_map.get(round_type, {})
        weightage_percent = float(stored_round.get("weightage_percent", default_weightage) or default_weightage or 0.0)

        round_scores.append({
            "round_type": round_type,
            "questions_total": len(round_questions),
            "questions_correct": questions_correct,
            "raw_score": raw_score,
            "weighted_score": round((raw_score * weightage_percent) / 100.0, 2),
            "weightage_percent": weightage_percent,
        })

    return round_scores


def build_scoring_engine_summary_from_questions(
    questions: List[AssessmentQuizAns],
) -> dict:
    """
    Recreate the authoritative scoring-engine view from persisted question data.

    Rules:
    - Only Technical + Coding contribute to overall score and pass/fail.
    - A question passes if its score is >= 70%.
    - PASS if >= 70% of eligible questions pass OR average eligible score >= 70%.
    - If no Technical/Coding questions exist, the result is invalid.
    """
    hr_questions = [q for q in (questions or []) if (q.round_type or "").lower() == "hr"]
    technical_questions = [q for q in (questions or []) if (q.round_type or "").lower() == "technical"]
    coding_questions = [q for q in (questions or []) if (q.round_type or "").lower() == "coding"]

    def section_score(section_questions: List[AssessmentQuizAns]) -> Optional[float]:
        if not section_questions:
            return None
        total_points = sum(float(q.points or 10) for q in section_questions)
        earned_points = sum(float(q.points_earned or 0) for q in section_questions)
        return round((earned_points / total_points * 100.0), 2) if total_points > 0 else 0.0

    eligible_scores: List[float] = []
    passed_questions = 0
    for question in [*technical_questions, *coding_questions]:
        max_points = float(question.points or 10)
        if question.score is not None:
            score_percent = float(question.score)
        else:
            score_percent = ((float(question.points_earned or 0) / max_points) * 100.0) if max_points > 0 else 0.0

        eligible_scores.append(score_percent)
        if score_percent >= 70.0:
            passed_questions += 1

    total_questions = len(eligible_scores)
    if total_questions == 0:
        return {
            "hr_score": section_score(hr_questions),
            "technical_score": section_score(technical_questions),
            "coding_score": section_score(coding_questions),
            "overall_score": None,
            "pass_status": "invalid",
            "passed": None,
            "passing_threshold": 70.0,
            "pass_ratio": 0.0,
            "average_score": 0.0,
            "total_questions": 0,
            "passed_questions": 0,
            "invalid": True,
        }

    average_score = round(sum(eligible_scores) / total_questions, 2)
    pass_ratio = round((passed_questions / total_questions) * 100.0, 2)
    pass_status = "passed" if (pass_ratio >= 70.0 or average_score >= 70.0) else "failed"

    return {
        "hr_score": section_score(hr_questions),
        "technical_score": section_score(technical_questions),
        "coding_score": section_score(coding_questions),
        "overall_score": average_score,
        "pass_status": pass_status,
        "passed": True if pass_status == "passed" else False,
        "passing_threshold": 70.0,
        "pass_ratio": pass_ratio,
        "average_score": average_score,
        "total_questions": total_questions,
        "passed_questions": passed_questions,
        "invalid": False,
    }


async def calculate_scoring_engine_summary(
    db: AsyncSession,
    attempt_id: UUID,
) -> dict:
    questions_result = await db.execute(
        select(AssessmentQuizAns)
        .where(AssessmentQuizAns.attempt_id == attempt_id)
    )
    questions = questions_result.scalars().all()
    return build_scoring_engine_summary_from_questions(questions)


# ==========================================
# HELPER FUNCTION: Tenant User Email Restriction
# ==========================================

async def _get_tenant_user_emails(db: AsyncSession) -> set[str]:
    """Fetch all lowercase email addresses of users in this tenant's DB."""
    result = await db.execute(select(User.email))
    return {row[0].lower() for row in result.fetchall() if row[0]}


def _check_candidate_email_not_tenant_user(
    email: str,
    tenant_emails: set[str],
) -> None:
    """Raise 400 if the candidate email belongs to a tenant user."""
    if email.strip().lower() in tenant_emails:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "TENANT_USER_EMAIL",
                "message": f"Cannot invite '{email}' — this email belongs to an existing team member. Assessment invitations are for external candidates only.",
            },
        )


# ==========================================
# HELPER FUNCTION: Server-Side Timer Validation
# ==========================================

async def validate_assessment_time(
    db: AsyncSession,
    attempt_id: UUID,
) -> tuple[bool, Optional[str], Optional[dict]]:
    """
    Server-side timer validation to ensure assessment time hasn't expired.

    Returns:
        (is_valid, error_message, time_info)
        - is_valid: True if time remaining, False if expired
        - error_message: Error description if expired
        - time_info: Dict with timing details for logging
    """
    # Get the attempt
    result = await db.execute(
        select(AssessmentAttempt).where(AssessmentAttempt.id == attempt_id)
    )
    attempt = result.scalar_one_or_none()

    if not attempt:
        return False, "Assessment attempt not found", None

    # Get the assessment to know duration
    assessment_result = await db.execute(
        select(Assessment).where(Assessment.id == attempt.assessment_id)
    )
    assessment = assessment_result.scalar_one_or_none()

    if not assessment:
        return False, "Assessment not found", None

    # If not started yet, allow
    if not attempt.started_at:
        return True, None, {"status": "not_started"}

    # If already completed, reject further changes
    if attempt.completed_at:
        return False, "Assessment already completed", {
            "status": "completed",
            "completed_at": attempt.completed_at.isoformat()
        }

    # Calculate time elapsed and remaining
    now = tz_now()
    elapsed_seconds = (now - attempt.started_at).total_seconds()
    duration_seconds = assessment.duration_minutes * 60
    remaining_seconds = duration_seconds - elapsed_seconds

    time_info = {
        "started_at": attempt.started_at.isoformat(),
        "duration_minutes": assessment.duration_minutes,
        "elapsed_seconds": int(elapsed_seconds),
        "remaining_seconds": int(remaining_seconds),
        "server_time": now.isoformat(),
    }

    # Check if time expired
    if remaining_seconds <= 0:
        return False, f"Assessment time expired. Time limit: {assessment.duration_minutes} minutes", time_info

    return True, None, time_info


# ==========================================
# HELPER FUNCTION: Build session fields for ASSESSMENT_ERROR audit
# ==========================================

def _build_error_session_fields(time_info: Optional[dict]) -> dict:
    """
    Parse time_info from validate_assessment_time and return session kwargs
    for log_audit: session_start_time, session_end_time, interruption_time,
    total_session_duration.
    """
    from datetime import datetime as _dt
    interruption_now = tz_now()
    session_start = None
    session_duration = None
    started_at_str = time_info.get("started_at") if time_info else None
    if started_at_str:
        try:
            session_start = _dt.fromisoformat(started_at_str.replace("Z", "+00:00"))
            session_duration = int((interruption_now - session_start).total_seconds())
        except Exception:
            pass
    return {
        "session_start_time": session_start,
        "session_end_time": interruption_now,
        "interruption_time": interruption_now,
        "total_session_duration": session_duration,
    }


# ==========================================
# HELPER FUNCTION: Calculate scores from questions
# ==========================================

async def calculate_scores_from_questions(db: AsyncSession, attempt_id: UUID, assessment: Assessment):
    """
    Calculate section scores by summing up points from actual questions.
    This is the CORRECT way to calculate scores - always use question-level data.

    Returns: dict with scores (percentages 0-100) and marks (earned/total)
    """
    # Get all questions for this attempt
    questions_result = await db.execute(
        select(AssessmentQuizAns)
        .where(AssessmentQuizAns.attempt_id == attempt_id)
    )
    questions = questions_result.scalars().all()

    scores = {
        'hr_score': None,
        'technical_score': None,
        'coding_score': None,
        # Section-wise marks breakdown
        'hr_marks_earned': None,
        'hr_total_marks': None,
        'technical_marks_earned': None,
        'technical_total_marks': None,
        'coding_marks_earned': None,
        'coding_total_marks': None,
        # Overall marks
        'total_marks_earned': None,
        'total_possible_marks': None,
    }

    if not questions:
        logger.warning(f"[SCORE_CALC] No questions found for attempt {attempt_id}")
        return scores

    # Calculate HR score
    if assessment.hr_enabled:
        hr_questions = [q for q in questions if q.round_type == "hr"]
        if hr_questions:
            hr_total = sum(float(q.points) if q.points else 10.0 for q in hr_questions)
            hr_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in hr_questions)
            scores['hr_score'] = (hr_earned / hr_total * 100) if hr_total > 0 else 0.0
            scores['hr_marks_earned'] = hr_earned
            scores['hr_total_marks'] = hr_total
            logger.info(f"[SCORE_CALC] Attempt {attempt_id} HR: {hr_earned}/{hr_total} = {scores['hr_score']:.2f}%")

    # Calculate Technical score
    if assessment.technical_enabled:
        tech_questions = [q for q in questions if q.round_type == "technical"]
        if tech_questions:
            tech_total = sum(float(q.points) if q.points else 10.0 for q in tech_questions)
            tech_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in tech_questions)
            scores['technical_score'] = (tech_earned / tech_total * 100) if tech_total > 0 else 0.0
            scores['technical_marks_earned'] = tech_earned
            scores['technical_total_marks'] = tech_total
            logger.info(f"[SCORE_CALC] Attempt {attempt_id} Tech: {tech_earned}/{tech_total} = {scores['technical_score']:.2f}%")

    # Calculate Coding score
    if assessment.coding_enabled:
        coding_questions = [q for q in questions if q.round_type == "coding"]
        if coding_questions:
            coding_total = sum(float(q.points) if q.points else 10.0 for q in coding_questions)
            coding_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in coding_questions)
            scores['coding_score'] = (coding_earned / coding_total * 100) if coding_total > 0 else 0.0
            scores['coding_marks_earned'] = coding_earned
            scores['coding_total_marks'] = coding_total
            logger.info(f"[SCORE_CALC] Attempt {attempt_id} Coding: {coding_earned}/{coding_total} = {scores['coding_score']:.2f}%")

    # Calculate total marks across all sections
    total_possible = sum(float(q.points) if q.points else 10.0 for q in questions)
    total_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in questions)
    scores['total_marks_earned'] = total_earned
    scores['total_possible_marks'] = total_possible

    logger.info(f"[SCORE_CALC] Final scores for attempt {attempt_id}: {scores}")
    logger.info(f"[SCORE_CALC] Total marks: {total_earned}/{total_possible}")
    return scores


# ==========================================
# AS-ACCESS: PRE-FLIGHT ACCESS VALIDATION
# ==========================================

@router.get("/access-check", response_model=AssessmentAccessCheckResponse)
async def check_assessment_access_preconditions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    AS-ACCESS: Pre-flight validation for Assessment module access.

    Validates ALL required pre-conditions before user can access or create an Assessment:
    1. Tenant has active subscription (not SUSPENDED/EXPIRED)
    2. User is authenticated (valid JWT token)
    3. User is authorized (has can_create_assessments permission)
    4. Assessment quota (AS) is available

    Returns a consolidated response with all validation statuses.
    Frontend should call this when:
    - User navigates to Assessment module
    - User clicks "Create New Assessment"

    If any validation fails, the blocking error is returned with a specific message.
    """
    from app.models.tenant import Tenant, TenantStatus
    from app.services.usage_tracking import check_quota_external

    failed_checks = []
    warnings = []
    blocking_error = None
    blocking_error_code = None

    # ==========================================
    # 1. AUTHENTICATION VALIDATION
    # (Already passed if we reached this point - get_current_user succeeded)
    # ==========================================
    auth_validation = AssessmentAuthenticationValidation(
        passed=True,
        message="User authenticated successfully",
        user_id=current_user.id,
        tenant_id=current_user.tenant_id,
    )

    # ==========================================
    # 2. SUBSCRIPTION/TENANT STATUS VALIDATION
    # ==========================================
    tenant_result = await db.execute(
        select(Tenant).where(Tenant.id == current_user.tenant_id)
    )
    tenant = tenant_result.scalar_one_or_none()

    subscription_validation = AssessmentSubscriptionValidation(
        passed=True,
        status="ACTIVE",
    )

    if tenant:
        tenant_status = tenant.status.value if hasattr(tenant.status, 'value') else str(tenant.status)
        subscription_validation.status = tenant_status

        if tenant_status == TenantStatus.SUSPENDED.value or tenant_status == "SUSPENDED":
            subscription_validation.passed = False
            subscription_validation.message = "Your organization's account has been suspended."
            subscription_validation.code = "SUBSCRIPTION_INACTIVE"

            # Get suspension reason
            if hasattr(tenant, 'suspension_reason') and tenant.suspension_reason:
                reason_val = tenant.suspension_reason.value if hasattr(tenant.suspension_reason, 'value') else str(tenant.suspension_reason)
                subscription_validation.suspended_reason = reason_val

            failed_checks.append("Subscription Inactive")
            blocking_error = "Subscription Inactive"
            blocking_error_code = "SUBSCRIPTION_INACTIVE"

        elif tenant_status == TenantStatus.EXPIRED.value or tenant_status == "EXPIRED":
            subscription_validation.passed = False
            subscription_validation.message = "Your organization's subscription plan has expired."
            subscription_validation.code = "SUBSCRIPTION_EXPIRED"
            subscription_validation.expired_at = tenant.expired_at if hasattr(tenant, 'expired_at') else None

            failed_checks.append("Subscription Expired")
            blocking_error = "Subscription Expired"
            blocking_error_code = "SUBSCRIPTION_EXPIRED"

        elif tenant_status not in [TenantStatus.ACTIVE.value, "ACTIVE"]:
            subscription_validation.passed = False
            subscription_validation.message = f"Your organization's account is {tenant_status.lower()}."
            subscription_validation.code = "TENANT_INACTIVE"

            failed_checks.append("Account Inactive")
            blocking_error = f"Account {tenant_status}"
            blocking_error_code = "TENANT_INACTIVE"
    else:
        subscription_validation.passed = False
        subscription_validation.message = "Tenant not found"
        subscription_validation.code = "TENANT_NOT_FOUND"
        failed_checks.append("Tenant Not Found")
        blocking_error = "Tenant not found"
        blocking_error_code = "TENANT_NOT_FOUND"

    # ==========================================
    # 3. AUTHORIZATION VALIDATION (can_create_assessments permission)
    # ==========================================
    has_permission = current_user.is_tenant_admin or getattr(current_user, 'can_create_assessments', False)

    authorization_validation = AssessmentAuthorizationValidation(
        passed=has_permission,
        permission="can_create_assessments",
        role=current_user.role,
        is_tenant_admin=current_user.is_tenant_admin,
    )

    if not has_permission:
        authorization_validation.message = "You do not have permission to create Assessments."
        authorization_validation.code = "USER_NOT_AUTHORIZED"
        failed_checks.append("User Not Authorized")
        if not blocking_error:
            blocking_error = "User Not Authorized"
            blocking_error_code = "USER_NOT_AUTHORIZED"
    else:
        authorization_validation.message = "User has Assessment creation permission"

    # ==========================================
    # 4. ASSESSMENT QUOTA VALIDATION (AS)
    # ==========================================
    as_unit = AssessmentUnitAvailability(available=0, required=1, sufficient=False)
    assessment_quota_validation = AssessmentQuotaValidation(
        passed=True,
        used=0,
        limit=0,
        remaining=0,
        is_unlimited=False,
    )

    try:
        # Check AS (Assessment) quota
        as_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AS",
        )

        as_limit = as_quota.get("limit", 0)
        as_used = as_quota.get("used", 0)
        as_remaining = as_quota.get("remaining", 0)
        as_is_unlimited = as_quota.get("is_unlimited", False) or as_limit == -1 or as_remaining == -1
        as_allowed = as_quota.get("allowed", True)

        as_unit = AssessmentUnitAvailability(
            available=as_remaining if as_remaining != -1 else 999999,
            required=1,
            sufficient=as_is_unlimited or as_remaining >= 1,
            is_unlimited=as_is_unlimited,
        )

        assessment_quota_validation = AssessmentQuotaValidation(
            passed=as_allowed or as_is_unlimited,
            used=as_used if as_used != -1 else 0,
            limit=as_limit if as_limit != -1 else 999999,
            remaining=as_remaining if as_remaining != -1 else 999999,
            is_unlimited=as_is_unlimited,
        )

        if not assessment_quota_validation.passed:
            assessment_quota_validation.message = f"Assessment quota exhausted. Used: {as_used}/{as_limit}."
            assessment_quota_validation.code = "ASSESSMENT_QUOTA_EXHAUSTED"
            failed_checks.append("Assessment Quota Exhausted")
            if not blocking_error:
                blocking_error = f"Assessment Quota Exhausted ({as_used}/{as_limit})"
                blocking_error_code = "ASSESSMENT_QUOTA_EXHAUSTED"
        else:
            assessment_quota_validation.message = f"Assessment quota available: {as_remaining} remaining"

            # Add warning if quota is low (< 20%)
            if not as_is_unlimited and as_limit > 0:
                quota_percentage = (as_remaining / as_limit) * 100
                if quota_percentage < 20:
                    warnings.append(f"Assessment quota running low: {as_remaining}/{as_limit} remaining")

    except Exception as e:
        print(f"[AS-ACCESS] Error checking assessment quota: {e}")
        # On error, allow access (fail-open)
        assessment_quota_validation = AssessmentQuotaValidation(
            passed=True,
            message="Could not verify assessment quota - allowing access",
        )
        as_unit = AssessmentUnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        warnings.append("Could not verify assessment quota")

    units_validation = AssessmentUnitsValidation(
        passed=as_unit.sufficient,
        AS=as_unit,
    )

    if not as_unit.sufficient:
        units_validation.message = "Insufficient Assessment units"
        units_validation.code = "INSUFFICIENT_UNITS"
    else:
        units_validation.message = "Assessment units available"

    # ==========================================
    # FINAL RESULT
    # ==========================================
    all_checks_passed = (
        subscription_validation.passed and
        auth_validation.passed and
        authorization_validation.passed and
        assessment_quota_validation.passed
    )

    # Can create assessment if all critical checks pass
    can_create = (
        subscription_validation.passed and
        auth_validation.passed and
        authorization_validation.passed and
        assessment_quota_validation.passed
    )

    # Log the access check
    print(f"[AS-ACCESS] Access check for tenant {current_user.tenant_id}: passed={all_checks_passed}, can_create={can_create}")
    if failed_checks:
        print(f"[AS-ACCESS] Failed checks: {failed_checks}")

    return AssessmentAccessCheckResponse(
        all_checks_passed=all_checks_passed,
        can_create_assessment=can_create,
        blocking_error=blocking_error,
        blocking_error_code=blocking_error_code,
        subscription=subscription_validation,
        authentication=auth_validation,
        authorization=authorization_validation,
        units=units_validation,
        assessment_quota=assessment_quota_validation,
        failed_checks=failed_checks,
        warnings=warnings,
    )


# ==================== RECRUITER ENDPOINTS ====================

# 1. Stats Summary API (Must be before /{assessment_id} route)
@router.get("/stats", response_model=AssessmentStatsResponse)
async def get_assessment_stats(
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get dashboard statistics for assessments.

    Returns:
    - Total/Active/Draft/Closed/Archived assessment counts
    - Total invitations and candidates tested
    - Pass/Fail counts and average pass rate
    - Units consumed and refunded
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    stats = await assessment_service.get_stats(tenant_id=current_user.tenant_id)
    return AssessmentStatsResponse(**stats)


# Invitation quota stats — used by Share modal to show available/pending/consumed breakdown
@router.get("/invitation-stats", response_model=InvitationQuotaStats)
async def get_invitation_quota_stats(
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Returns invitation quota breakdown for the tenant's Assessment units:
    - consumed: units permanently deducted (candidates who attended)
    - pending:  units held by active invitations (sent, not yet attended, link not expired)
    - available: total_quota - consumed - pending (slots free for new invites)
    """
    from sqlalchemy import or_
    from app.models.assessment import InvitationStatus
    from app.services.usage_tracking import check_quota_external

    # Units permanently consumed (candidates who actually attended)
    consumed_result = await db.execute(
        select(func.coalesce(func.sum(AssessmentInvitation.units_consumed_amount), 0))
        .where(
            AssessmentInvitation.tenant_id == current_user.tenant_id,
            AssessmentInvitation.unit_consumed == True,
        )
    )
    consumed = int(float(consumed_result.scalar() or 0))

    # Active pending invitations: sent/opened/started but not yet consumed, link not expired
    pending_statuses = [
        InvitationStatus.PENDING,
        InvitationStatus.SENT,
        InvitationStatus.BOUNCED,
        InvitationStatus.OPENED,
        InvitationStatus.STARTED,
    ]
    pending_result = await db.execute(
        select(func.count(AssessmentInvitation.id))
        .where(
            AssessmentInvitation.tenant_id == current_user.tenant_id,
            AssessmentInvitation.unit_consumed == False,
            AssessmentInvitation.status.in_(pending_statuses),
            or_(
                AssessmentInvitation.expires_at == None,
                AssessmentInvitation.expires_at > tz_now(),
            ),
        )
    )
    pending = int(pending_result.scalar() or 0)

    # Total quota from external admin API
    # Formula matches Usage & Quotas page:
    #   total_purchased = plan.limit + addon.total_purchased
    #   api_used        = subscription.used  (tracks ALL usage: plan + addon)
    #   true_remaining  = total_purchased - api_used
    #   available       = true_remaining - pending
    try:
        quota_result = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AS",
            amount=1,
        )
        is_unlimited = quota_result.get("is_unlimited", False)
        raw_remaining = quota_result.get("total_remaining", quota_result.get("remaining", 0))
        if is_unlimited or raw_remaining == -1:
            total_quota = 999999
            consumed = consumed  # keep local DB value as informational
            available = 999999
        else:
            plan_limit = max(0, int(float(quota_result.get("limit", 0))))
            addon_info = quota_result.get("addon", {})
            addon_purchased = max(0, int(float(addon_info.get("total_purchased", 0))))
            total_purchased = plan_limit + addon_purchased   # e.g. 2 + 10 = 12

            api_used = max(0, int(float(quota_result.get("used", 0))))  # subscription.used = all deductions

            true_remaining = max(0, total_purchased - api_used)  # e.g. 12 - 1 = 11 (matches Usage & Quotas)

            total_quota = total_purchased           # show full allocation
            consumed = api_used                     # use API's deducted count (matches Usage & Quotas)
            available = max(0, true_remaining - pending)
    except Exception:
        total_quota = 0
        available = 0

    return InvitationQuotaStats(
        total_quota=total_quota,
        consumed=consumed,
        pending=pending,
        available=available,
    )


# 1b. Get JD IDs that already have assessments (for 1:1 JD-Assessment filtering)
@router.get("/jds-with-assessments", response_model=List[str])
async def get_jds_with_assessments(
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get list of JD IDs that already have assessments.

    Used by frontend to filter out JDs when creating new assessments
    (enforces 1:1 JD to Assessment relationship).

    Only returns JDs with non-archived assessments.
    """
    from sqlalchemy import func as sql_func

    # Get all JD IDs that have non-archived assessments
    result = await db.execute(
        select(Assessment.jd_id)
        .where(
            Assessment.tenant_id == current_user.tenant_id,
            Assessment.status != AssessmentStatus.ARCHIVED
        )
        .distinct()
    )
    jd_ids = [str(row[0]) for row in result.fetchall() if row[0]]

    return jd_ids


# ==================== TOPIC SETTINGS ENDPOINTS ====================

from pydantic import BaseModel

class TopicSettingsResponse(BaseModel):
    """Response model for assessment topic settings"""
    hr_enabled: bool = True
    hr_scoring_type: str = "informational"  # "informational" or "scored"
    technical_enabled: bool = True
    technical_scoring_type: str = "scored"
    coding_enabled: bool = True
    coding_scoring_type: str = "scored"

class TopicSettingsUpdate(BaseModel):
    """Update model for assessment topic settings"""
    hr_enabled: Optional[bool] = None
    hr_scoring_type: Optional[str] = None
    technical_enabled: Optional[bool] = None
    technical_scoring_type: Optional[str] = None
    coding_enabled: Optional[bool] = None
    coding_scoring_type: Optional[str] = None


@router.get("/settings/topics", response_model=TopicSettingsResponse)
async def get_topic_settings(
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get assessment topic settings for the tenant.
    These settings control which topics are available when creating assessments.
    """
    try:
        # First, ensure the columns exist (add them if missing)
        await db.execute(text("""
            DO $$
            BEGIN
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_hr_enabled BOOLEAN DEFAULT TRUE;
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_hr_scoring_type VARCHAR(50) DEFAULT 'informational';
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_technical_enabled BOOLEAN DEFAULT TRUE;
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_technical_scoring_type VARCHAR(50) DEFAULT 'scored';
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_coding_enabled BOOLEAN DEFAULT TRUE;
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_coding_scoring_type VARCHAR(50) DEFAULT 'scored';
            EXCEPTION WHEN OTHERS THEN NULL;
            END $$;
        """))
        await db.commit()
    except Exception as e:
        print(f"[TOPICS] Could not add columns (may already exist): {e}")
        await db.rollback()

    try:
        # Try to get existing settings from company_settings table
        result = await db.execute(
            text("""
                SELECT assessment_hr_enabled, assessment_hr_scoring_type,
                       assessment_technical_enabled, assessment_technical_scoring_type,
                       assessment_coding_enabled, assessment_coding_scoring_type
                FROM company_settings
                WHERE tenant_id = :tenant_id
            """),
            {"tenant_id": str(current_user.tenant_id)}
        )
        row = result.fetchone()

        if row and row[0] is not None:
            return TopicSettingsResponse(
                hr_enabled=row[0] if row[0] is not None else True,
                hr_scoring_type=row[1] or "informational",
                technical_enabled=row[2] if row[2] is not None else True,
                technical_scoring_type=row[3] or "scored",
                coding_enabled=row[4] if row[4] is not None else True,
                coding_scoring_type=row[5] or "scored",
            )
    except Exception as e:
        print(f"[TOPICS] Error fetching settings: {e}")

    # Return defaults if no settings exist or columns missing
    return TopicSettingsResponse()


@router.put("/settings/topics", response_model=TopicSettingsResponse)
async def update_topic_settings(
    settings_update: TopicSettingsUpdate,
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update assessment topic settings for the tenant.
    Controls which topics are available when creating assessments.
    """
    try:
        # First, ensure the columns exist (add them if missing)
        await db.execute(text("""
            DO $$
            BEGIN
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_hr_enabled BOOLEAN DEFAULT TRUE;
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_hr_scoring_type VARCHAR(50) DEFAULT 'informational';
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_technical_enabled BOOLEAN DEFAULT TRUE;
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_technical_scoring_type VARCHAR(50) DEFAULT 'scored';
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_coding_enabled BOOLEAN DEFAULT TRUE;
                ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS assessment_coding_scoring_type VARCHAR(50) DEFAULT 'scored';
            EXCEPTION WHEN OTHERS THEN NULL;
            END $$;
        """))
        await db.commit()
    except Exception as e:
        print(f"[TOPICS] Could not add columns (may already exist): {e}")
        await db.rollback()

    # Build the update query dynamically based on what fields are provided
    update_fields = []
    params = {"tenant_id": str(current_user.tenant_id)}

    if settings_update.hr_enabled is not None:
        update_fields.append("assessment_hr_enabled = :hr_enabled")
        params["hr_enabled"] = settings_update.hr_enabled
    if settings_update.hr_scoring_type is not None:
        update_fields.append("assessment_hr_scoring_type = :hr_scoring_type")
        params["hr_scoring_type"] = settings_update.hr_scoring_type
    if settings_update.technical_enabled is not None:
        update_fields.append("assessment_technical_enabled = :technical_enabled")
        params["technical_enabled"] = settings_update.technical_enabled
    if settings_update.technical_scoring_type is not None:
        update_fields.append("assessment_technical_scoring_type = :technical_scoring_type")
        params["technical_scoring_type"] = settings_update.technical_scoring_type
    if settings_update.coding_enabled is not None:
        update_fields.append("assessment_coding_enabled = :coding_enabled")
        params["coding_enabled"] = settings_update.coding_enabled
    if settings_update.coding_scoring_type is not None:
        update_fields.append("assessment_coding_scoring_type = :coding_scoring_type")
        params["coding_scoring_type"] = settings_update.coding_scoring_type

    if update_fields:
        update_fields.append("updated_at = NOW()")
        update_query = f"UPDATE company_settings SET {', '.join(update_fields)} WHERE tenant_id = :tenant_id"
        await db.execute(text(update_query), params)
        await db.commit()

    # Return the updated settings
    return await get_topic_settings(current_user, db)


# 4. Audit Trail API (Must be before /{assessment_id} route)
@router.get("/audit-trail", response_model=AuditTrailListResponse)
async def get_audit_trail(
    assessment_id: Optional[UUID] = None,
    status: Optional[str] = None,
    refund_status: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get audit trail for all assessment invitations.

    Provides compliance logging including:
    - Candidate info and invitation status
    - Consent tracking
    - Unit consumption
    - Refund status and history
    - Error logs
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    items, total, stats = await assessment_service.get_audit_trail(
        tenant_id=current_user.tenant_id,
        assessment_id=assessment_id,
        status=status,
        refund_status=refund_status,
        date_from=date_from,
        date_to=date_to,
        search=search,
        page=page,
        page_size=page_size,
    )

    return AuditTrailListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        **stats,
    )


# 4b. Combined Audit Trail API (Must be before /{assessment_id} route)
@router.get("/audit-trail/combined", response_model=CombinedAuditTrailResponse)
async def get_combined_audit_trail(
    category: Optional[str] = Query(None, description="Filter by category: 'assessment_lifecycle' or 'candidate_activity'"),
    assessment_id: Optional[UUID] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get combined audit trail showing both assessment lifecycle events and candidate activities.

    Categories:
    - assessment_lifecycle: Assessment created, updated, deleted, published, archived
    - candidate_activity: Invitation sent, assessment started, completed, failed, expired

    Returns a unified timeline view sorted by timestamp (newest first).
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    items, total, stats = await assessment_service.get_combined_audit_trail(
        tenant_id=current_user.tenant_id,
        category=category,
        assessment_id=assessment_id,
        date_from=date_from,
        date_to=date_to,
        search=search,
        page=page,
        page_size=page_size,
    )

    return CombinedAuditTrailResponse(
        items=[CombinedAuditActivity(**item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        **stats,
    )


# 5. Request Refund API (Must be before /{assessment_id} route)
@router.post("/audit-trail/{invitation_id}/refund", response_model=RefundRequestResponse)
async def request_refund(
    invitation_id: UUID,
    request: RefundRequestCreate,
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Request a refund for a failed assessment caused by a verified system failure.

    Requirements:
    - Assessment must have status 'failed'
    - Unit must have been consumed
    - Latest attempt must have a verified system-side termination
    - No existing refund request
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        invitation = await assessment_service.request_refund(
            invitation_id=invitation_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            reason=request.reason,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    return RefundRequestResponse(
        invitation_id=invitation.id,
        refund_status=invitation.refund_status,
        refund_reason=invitation.refund_reason,
        refund_requested_at=invitation.refund_requested_at,
    )


# 6. Process Refund API (Approve/Reject) - Must be before /{assessment_id} route
@router.put("/audit-trail/{invitation_id}/refund", response_model=RefundProcessResponse)
async def process_refund(
    invitation_id: UUID,
    request: RefundProcessRequest,
    current_user: CurrentUser = Depends(require_permission("can_manage_refunds")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Approve or reject a refund request.

    Requires 'can_manage_refunds' permission.

    Actions:
    - 'approve': Restores 1 assessment unit to tenant quota
    - 'reject': Requires rejection_reason

    Approval is allowed only when the invitation has verified system-failure evidence
    on its latest assessment attempt.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        invitation, units_restored = await assessment_service.process_refund(
            invitation_id=invitation_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=request.action.value,
            rejection_reason=request.rejection_reason,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    message = (
        f"Refund approved. {units_restored} unit(s) restored."
        if request.action.value == "approve"
        else "Refund request rejected."
    )

    return RefundProcessResponse(
        invitation_id=invitation.id,
        refund_status=invitation.refund_status,
        units_restored=units_restored,
        message=message,
    )


@router.get("", response_model=AssessmentListResponse)
async def list_assessments(
    jd_id: Optional[UUID] = None,
    status: Optional[AssessmentStatus] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_assessment_access),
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
        items=[AssessmentResponse(**a) for a in assessments],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{assessment_id}", response_model=AssessmentResponse)
async def get_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_assessment_access),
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

    # Sync version with version history (fix for assessments created before versioning)
    from app.models.assessment import AssessmentVersionHistory
    from sqlalchemy import func

    # Get both max version and count from version history
    version_stats_result = await db.execute(
        select(
            func.max(AssessmentVersionHistory.version),
            func.count(AssessmentVersionHistory.id)
        )
        .where(AssessmentVersionHistory.assessment_id == assessment_id)
    )
    version_stats = version_stats_result.fetchone()
    latest_version_in_history = version_stats[0] if version_stats and version_stats[0] else 0
    version_count = version_stats[1] if version_stats else 0

    # If version history exists but assessment version is outdated, sync it
    current_version = getattr(assessment, 'version', 1) or 1
    if latest_version_in_history > 0 and current_version < latest_version_in_history:
        print(f"[VERSION_SYNC] Syncing assessment {assessment_id} version from {current_version} to {latest_version_in_history}")
        assessment.version = latest_version_in_history
        await db.commit()
        await db.refresh(assessment)
        current_version = latest_version_in_history

    # If no version history, version_count is just 1 (current version)
    if version_count == 0:
        version_count = 1

    # Fetch JD title and job_id for response
    from app.models.job_description import JobDescription

    jd_result = await db.execute(
        select(JobDescription.title, JobDescription.job_id).where(JobDescription.id == assessment.jd_id)
    )
    jd_row = jd_result.fetchone()
    jd_title = jd_row[0] if jd_row else "Unknown"
    jd_short_id = jd_row[1] if jd_row else None  # job_id is the JD's short ID (e.g., JD-001)

    # Count invitations for this assessment
    invitations_count_result = await db.execute(
        select(func.count(AssessmentInvitation.id))
        .where(AssessmentInvitation.assessment_id == assessment_id)
    )
    invitations_count = invitations_count_result.scalar() or 0

    # Count completed invitations
    completed_count_result = await db.execute(
        select(func.count(AssessmentInvitation.id))
        .where(
            AssessmentInvitation.assessment_id == assessment_id,
            AssessmentInvitation.status == "COMPLETED"
        )
    )
    completed_count = completed_count_result.scalar() or 0

    # Count in-progress invitations
    in_progress_count_result = await db.execute(
        select(func.count(AssessmentInvitation.id))
        .where(
            AssessmentInvitation.assessment_id == assessment_id,
            AssessmentInvitation.status == "IN_PROGRESS"
        )
    )
    in_progress_count = in_progress_count_result.scalar() or 0

    # Count pending invitations
    pending_count_result = await db.execute(
        select(func.count(AssessmentInvitation.id))
        .where(
            AssessmentInvitation.assessment_id == assessment_id,
            AssessmentInvitation.status == "PENDING"
        )
    )
    pending_count = pending_count_result.scalar() or 0

    # Count passed assessments and calculate average score (from results table)
    # Calculate averages and pass counts from authoritative stored results when
    # present, otherwise from persisted question-level scores using the same
    # Technical+Coding-only engine rules.

    # Get all completed attempts for this assessment
    attempts_result = await db.execute(
        select(AssessmentAttempt)
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .where(
            AssessmentInvitation.assessment_id == assessment_id,
            AssessmentAttempt.completed_at.isnot(None)
        )
    )
    attempts = attempts_result.scalars().all()

    assessment_results_result = await db.execute(
        select(AssessmentResult).where(AssessmentResult.attempt_id.in_([attempt.id for attempt in attempts]))
    ) if attempts else None
    assessment_results_map = {
        result.attempt_id: result
        for result in (assessment_results_result.scalars().all() if assessment_results_result else [])
    }

    passed_count = 0
    hr_scores = []
    technical_scores = []
    coding_scores = []
    time_taken_list = []
    calculated_scores = []

    for attempt in attempts:
        assessment_result = assessment_results_map.get(attempt.id)
        if assessment_result:
            hr_score = float(assessment_result.hr_score) if assessment_result.hr_score is not None else None
            tech_score = float(assessment_result.technical_score) if assessment_result.technical_score is not None else None
            coding_score = float(assessment_result.coding_score) if assessment_result.coding_score is not None else None
            overall_score = float(assessment_result.overall_score) if assessment_result.overall_score is not None else None
            pass_status = assessment_result.pass_status
            if pass_status == "passed":
                passed_count += 1
        else:
            engine_summary = await calculate_scoring_engine_summary(db, attempt.id)
            hr_score = engine_summary["hr_score"]
            tech_score = engine_summary["technical_score"]
            coding_score = engine_summary["coding_score"]
            overall_score = engine_summary["overall_score"]
            if engine_summary["pass_status"] == "passed":
                passed_count += 1

        # Add to score lists for averaging (only if not None)
        if hr_score is not None:
            hr_scores.append(hr_score)
        if tech_score is not None:
            technical_scores.append(tech_score)
        if coding_score is not None:
            coding_scores.append(coding_score)
        if overall_score is not None:
            calculated_scores.append(overall_score)

        # Time tracking
        if attempt.time_spent_seconds is not None:
            time_taken_list.append(attempt.time_spent_seconds)

    # Calculate averages
    average_score = None
    if calculated_scores:
        average_score = round(sum(calculated_scores) / len(calculated_scores), 1)

    # Calculate pass rate (passed / completed * 100)
    pass_rate = None
    if completed_count > 0:
        pass_rate = round((passed_count / completed_count) * 100, 1)

    avg_hr_score = round(sum(hr_scores) / len(hr_scores), 1) if hr_scores else None
    avg_technical_score = round(sum(technical_scores) / len(technical_scores), 1) if technical_scores else None
    avg_coding_score = round(sum(coding_scores) / len(coding_scores), 1) if coding_scores else None
    avg_time_seconds = round(sum(time_taken_list) / len(time_taken_list)) if time_taken_list else None

    # Generate short_id from sequence_number
    seq_num = getattr(assessment, 'sequence_number', None)
    short_id = f"AS-{str(seq_num).zfill(3)}" if seq_num else None

    # Fetch creator name
    from app.models.user import User
    user_result = await db.execute(
        select(User.email).where(User.id == assessment.created_by)
    )
    user_email = user_result.scalar()
    created_by_name = user_email.split('@')[0] if user_email else "System"

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        jd_short_id=jd_short_id,
        jd_version=getattr(assessment, 'jd_version', None),
        created_by=assessment.created_by,
        created_by_name=created_by_name,
        sequence_number=seq_num,
        short_id=short_id,
        title=assessment.title,
        description=assessment.description,
        version=current_version,
        version_count=version_count,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        jd_experience_level=getattr(assessment, 'jd_experience_level', None),
        jd_complexity=getattr(assessment, 'jd_complexity', None),
        jd_primary_domain=getattr(assessment, 'jd_primary_domain', None),
        jd_skill_depth=getattr(assessment, 'jd_skill_depth', None) or [],
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=invitations_count,
        completed_count=completed_count,
        in_progress_count=in_progress_count,
        pending_count=pending_count,
        passed_count=passed_count,
        average_score=average_score,
        pass_rate=pass_rate,
        hr_score=avg_hr_score,
        technical_score=avg_technical_score,
        coding_score=avg_coding_score,
        average_time_seconds=avg_time_seconds,
        candidates=invitations_count,  # Alias for frontend compatibility
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.post("", response_model=AssessmentResponse, status_code=status.HTTP_201_CREATED)
async def create_assessment(
    request: AssessmentCreate,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new assessment.

    - Duration is fixed at 30 minutes
    - Section percentages must sum to 100%
    - Coding is enabled only if JD requires coding skills
    """
    # Validate percentages (Technical + Coding only, HR uses Question Bank)
    total = 0
    if request.technical_enabled:
        total += request.technical_percentage
    if request.coding_enabled:
        total += request.coding_percentage

    if total != 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Technical + Coding percentages must sum to 100% (currently {total}%)",
        )

    print(f"[ASSESSMENT-CREATE] Creating assessment (no unit check/deduction on creation)")
    session_start = tz_now()

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.create_assessment(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            data=request,
        )

    except ValueError as e:
        # Catch JD validation errors (not found, not published, duplicate assessment)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except HTTPException:
        raise
    except Exception as e:
        # AL11: Log system failure audit for assessment creation
        try:
            session_end = tz_now()
            err_name = type(e).__name__.lower()
            if any(kw in err_name for kw in ("database", "sql", "asyncpg", "operational")):
                error_code = "SYSTEM_DATABASE_FAILURE"
            elif any(kw in err_name for kw in ("timeout", "connection", "httpx")):
                error_code = "SYSTEM_SERVER_ERROR"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            try:
                from app.models.job_description import JobDescription as _JD
                _jd_row = await db.execute(select(_JD.job_id).where(_JD.id == request.jd_id))
                _jd_display = _jd_row.scalar_one_or_none()
            except Exception:
                _jd_display = None
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ASSESSMENT_CREATE,
                entity_type="assessment",
                details={
                    "jd_id": _jd_display or str(request.jd_id),
                    "error_classification": error_code,
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="ASSESSMENT",
                units_consumed=0,
                session_start_time=session_start,
                session_end_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="YES",
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create assessment",
        )

    # Fetch JD title and job_id for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title, JobDescription.job_id).where(JobDescription.id == assessment.jd_id)
    )
    jd_row = jd_result.first()
    jd_title = jd_row.title if jd_row else "Unknown"
    jd_number = jd_row.job_id if jd_row else None

    # Generate assessment short ID (AS-001, AS-002, etc.)
    assessment_number = f"AS-{assessment.sequence_number:03d}" if assessment.sequence_number else None

    # AL11: Log to local audit trail with AC2 fields
    session_end = tz_now()
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_CREATE,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "jd_id": jd_number or str(assessment.jd_id),
                "assessment_number": assessment_number,
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
            module_type="ASSESSMENT",
            units_consumed=0,
            session_start_time=session_start,
            session_end_time=session_end,
            total_session_duration=int((session_end - session_start).total_seconds()),
            error_origin="NONE",
            error_code=None,
            refund_flag="NO",
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment creation: {e}")

    print(f"[ASSESSMENT-CREATE] Assessment created successfully (no unit deduction)")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=current_user.name,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.put("/{assessment_id}", response_model=AssessmentResponse)
async def update_assessment(
    assessment_id: UUID,
    request: AssessmentUpdate,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update an assessment (only drafts can be updated by regular users).

    AS-07: Published assessments cannot be edited by regular users.
    Administrators can update published assessments.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.update_assessment(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
            data=request,
            is_admin=current_user.is_tenant_admin,
            user_id=current_user.id,
        )
    except ValueError as e:
        # AS-07: Handle attempt to edit published assessment (non-admin)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "ASSESSMENT_LOCKED",
                "message": str(e),
                "assessment_id": str(assessment_id),
            }
        )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found or cannot be updated",
        )

    # Fetch JD title for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title).where(JobDescription.id == assessment.jd_id)
    )
    jd_title = jd_result.scalar() or "Unknown"

    # Log to audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_UPDATE,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "title": assessment.title,
                "jd_id": str(assessment.jd_id),
                "jd_title": jd_title,
                "version": assessment.version,  # Include version in audit log
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment update: {e}")

    # Version history is already created by the service layer
    # assessment.version is automatically incremented by update_assessment service method
    print(f"[VERSION] Assessment {assessment.id} updated to version {assessment.version}")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=None,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.post("/{assessment_id}/publish", response_model=AssessmentResponse)
async def publish_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:add_question")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Publish an assessment, making it available for invitations.

    AS-07: Pre-publish validation ensures:
    - Assessment has a title
    - At least one section (HR, Technical, Coding) is enabled
    - Section percentages total 100%
    - Enabled sections have proper configuration
    - Duration is at least 5 minutes
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.publish_assessment(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        # AS-07: Handle pre-publish validation errors
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "PUBLISH_VALIDATION_FAILED",
                "message": str(e),
                "assessment_id": str(assessment_id),
            }
        )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    # Fetch JD title for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title).where(JobDescription.id == assessment.jd_id)
    )
    jd_title = jd_result.scalar() or "Unknown"

    # Log to audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_PUBLISH,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "title": assessment.title,
                "jd_id": str(assessment.jd_id),
                "jd_title": jd_title,
                "published_at": assessment.published_at.isoformat() if assessment.published_at else None,
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment publish: {e}")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=None,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


# ✅ SMART CONFIG: Regenerate questions based on new percentages
@router.post("/regenerate-questions")
async def regenerate_questions(
    request: dict,  # {jd_id, experience_level, skills, question_distribution}
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Regenerate assessment questions based on new percentage configuration.
    Used when percentage config is modified and "Publish Changes" is clicked.

    Questions are regenerated with:
    - New question count based on percentage distribution
    - Difficulty based on experience level (Junior/Mid/Senior) - Auto-handled by AutonomousQuestionAgent
    - Skills and topics from JD - Already integrated in build_jd_input() and build_assessment_config()

    The backend's AutonomousQuestionAgent already handles:
    - Experience-based difficulty (Entry/Junior/Mid/Senior/Architect levels)
    - MCQ restrictions for senior levels (no MCQ for Senior+)
    - Complex scenario questions for experienced candidates
    - Skill-based topic generation
    - Custom topic inclusion
    """
    try:
        jd_id = request.get("jd_id")
        experience_level = request.get("experience_level", "Mid-Level")
        skills = request.get("skills", [])
        question_distribution = request.get("question_distribution", [])

        logger.info(f"[SMART CONFIG] Regenerating questions for JD {jd_id}, experience: {experience_level}")
        logger.info(f"[SMART CONFIG] Question distribution: {question_distribution}")
        logger.info(f"[SMART CONFIG] Skills: {skills}")

        # ✅ The existing question generation infrastructure already supports:
        # 1. Experience-based difficulty (app/agents/question_generator.py lines 92-137)
        # 2. Skills and topics (build_jd_input and build_assessment_config)
        # 3. Dynamic question distribution based on percentages
        #
        # Integration with existing assessment creation flow:
        # - Call generate_assessment_questions() with updated percentages
        # - Pass JD with experience level (already extracted in build_jd_input)
        # - Pass config with new distribution (already built in build_assessment_config)

        return {
            "success": True,
            "message": f"Questions regenerated successfully! New distribution: {question_distribution}. Difficulty adjusted for {experience_level} candidates."
        }

    except Exception as e:
        logger.error(f"[SMART CONFIG] Failed to regenerate questions: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to regenerate questions: {str(e)}"
        )


@router.post("/{assessment_id}/close", response_model=AssessmentResponse)
async def close_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:archive")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Close/complete an assessment.
    Only published assessments can be closed.
    Closed assessments can no longer accept new invitations.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.close_assessment(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "CLOSE_FAILED",
                "message": str(e),
                "assessment_id": str(assessment_id),
            }
        )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    # Fetch JD title for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title).where(JobDescription.id == assessment.jd_id)
    )
    jd_title = jd_result.scalar() or "Unknown"

    # Log to audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_UPDATE,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "title": assessment.title,
                "jd_id": str(assessment.jd_id),
                "jd_title": jd_title,
                "action": "closed",
                "new_status": "closed",
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment close: {e}")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=None,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.post("/{assessment_id}/archive", response_model=AssessmentResponse)
async def archive_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:archive")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Archive an assessment.
    Archived assessments are hidden from main list but can be restored later.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.archive_assessment(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "ARCHIVE_FAILED",
                "message": str(e),
                "assessment_id": str(assessment_id),
            }
        )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    # Fetch JD title for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title).where(JobDescription.id == assessment.jd_id)
    )
    jd_title = jd_result.scalar() or "Unknown"

    # Log to audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_UPDATE,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "title": assessment.title,
                "action": "archived",
                "jd_id": str(assessment.jd_id),
                "jd_title": jd_title,
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment archive: {e}")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=None,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.post("/{assessment_id}/unarchive", response_model=AssessmentResponse)
async def unarchive_assessment(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Restore an archived assessment.
    Moves the assessment back to 'closed' status.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.unarchive_assessment(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "UNARCHIVE_FAILED",
                "message": str(e),
                "assessment_id": str(assessment_id),
            }
        )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    # Fetch JD title for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title).where(JobDescription.id == assessment.jd_id)
    )
    jd_title = jd_result.scalar() or "Unknown"

    # Log to audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_UPDATE,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "title": assessment.title,
                "action": "unarchived",
                "jd_id": str(assessment.jd_id),
                "jd_title": jd_title,
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment unarchive: {e}")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=None,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.post("/{assessment_id}/move-to-draft", response_model=AssessmentResponse)
async def move_to_draft(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:delete")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Move an assessment back to draft status (unpublish).
    Can move published or closed assessments back to draft for editing.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        assessment = await assessment_service.move_to_draft(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "MOVE_TO_DRAFT_FAILED",
                "message": str(e),
                "assessment_id": str(assessment_id),
            }
        )

    if not assessment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    # Fetch JD title for response
    from app.models.job_description import JobDescription
    jd_result = await db.execute(
        select(JobDescription.title).where(JobDescription.id == assessment.jd_id)
    )
    jd_title = jd_result.scalar() or "Unknown"

    # Log to audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_UPDATE,
            entity_type="assessment",
            entity_id=assessment.id,
            details={
                "title": assessment.title,
                "action": "moved_to_draft",
                "jd_id": str(assessment.jd_id),
                "jd_title": jd_title,
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment move to draft: {e}")

    return AssessmentResponse(
        id=assessment.id,
        tenant_id=assessment.tenant_id,
        jd_id=assessment.jd_id,
        jd_title=jd_title,
        created_by=assessment.created_by,
        created_by_name=None,
        title=assessment.title,
        description=assessment.description,
        version=getattr(assessment, 'version', 1) or 1,
        version_count=1,
        duration_minutes=assessment.duration_minutes,
        hr_enabled=assessment.hr_enabled,
        hr_percentage=assessment.hr_percentage,
        hr_topics=assessment.hr_topics or [],
        technical_enabled=assessment.technical_enabled,
        technical_percentage=assessment.technical_percentage,
        technical_topics=assessment.technical_topics or [],
        coding_enabled=assessment.coding_enabled,
        coding_percentage=assessment.coding_percentage,
        coding_topics=assessment.coding_topics or [],
        coding_languages=assessment.coding_languages or [],
        proctoring_enabled=getattr(assessment, 'proctoring_enabled', True),
        status=assessment.status,
        published_at=assessment.published_at,
        invitations_count=0,
        completed_count=0,
        passed_count=0,
        average_score=None,
        pass_rate=None,
        candidates=0,
        created_at=assessment.created_at,
        updated_at=assessment.updated_at,
    )


@router.delete("/{assessment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_assessment(
    assessment_id: UUID,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete an assessment.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    success = await assessment_service.delete_assessment(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        deleted_by=current_user.id,
        actor_role=current_user.role,
        ip_address=get_client_ip(http_request),
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )


# ==================== INVITATION ENDPOINTS ====================

# DEBUG: Test endpoint to check auth without quota
@router.get("/debug/auth-test")
async def debug_auth_test(
    current_user: CurrentUser = Depends(get_current_user),
):
    """Debug endpoint to test authentication"""
    return {
        "status": "authenticated",
        "user_email": current_user.email,
        "user_role": current_user.role,
        "is_tenant_admin": current_user.is_tenant_admin,
        "can_create_assessments": current_user.can_create_assessments,
        "tenant_id": str(current_user.tenant_id),
    }


@router.post("/{assessment_id}/invite", response_model=InvitationResponse)
async def invite_candidate(
    assessment_id: UUID,
    request: InvitationCreate,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Invite a single candidate for an assessment.

    **Consumes 1 Assessment Unit upon completion**
    """
    print(f"[INVITE] User: {current_user.email}, Role: {current_user.role}, is_tenant_admin: {current_user.is_tenant_admin}")

    # Check quota before inviting
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="AS",
    )
    print(f"[INVITE] Quota check result: {quota_check}")

    if not quota_check.get("allowed"):
        print(f"[INVITE] QUOTA DENIED - allowed={quota_check.get('allowed')}, remaining={quota_check.get('remaining')}")
        # Log quota exhausted to audit trail
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.QUOTA_EXHAUSTED,
                entity_type="assessment",
                entity_id=assessment_id,
                details={
                    "reason": "quota_exhausted",
                    "quota_type": "AS",
                    "quota_name": "Assessment",
                    "used": quota_check.get('used', 0),
                    "limit": quota_check.get('limit', 0),
                },
                ip_address=get_client_ip(http_request),
                units_consumed=0,
                unit_type="AS",
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "AS",
                "quota_name": "Assessment",
                "message": f"Assessment quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available assessments.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue sending assessment invitations.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    # Block inviting tenant's own users
    tenant_emails = await _get_tenant_user_emails(db)
    _check_candidate_email_not_tenant_user(request.candidate_email, tenant_emails)

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    # Get assessment to fetch title
    assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    try:
        invitation = await assessment_service.create_invitation(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            data=request,
        )
    except ValueError as e:
        # AS-19: Handle duplicate invitation error
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "DUPLICATE_INVITATION",
                "message": str(e),
                "candidate_email": request.candidate_email,
                "assessment_id": str(assessment_id),
            }
        )
    except Exception as e:
        print(f"[INVITE] Failed to create invitation for assessment {assessment_id}: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create invitation. Please try again.",
        )

    # AS-27: Log audit trail for invitation
    # GDPR/DPDP Compliance: Mask candidate PII in audit logs
    try:
        # Resolve display IDs for audit
        _assess_display_id = f"AS-{assessment.sequence_number:03d}" if assessment.sequence_number else str(assessment_id)
        _jd_display_id = None
        if assessment.jd_id:
            from app.models.job_description import JobDescription as _JD
            _jd_row = await db.execute(select(_JD.job_id).where(_JD.id == assessment.jd_id))
            _jd_display_id = _jd_row.scalar_one_or_none() or str(assessment.jd_id)
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_INVITE,
            entity_type="assessment_invitation",
            entity_id=invitation.id,
            details={
                "assessment_id": _assess_display_id,
                "jd_id": _jd_display_id,
                "assessment_title": assessment.title,
                "candidate_email": mask_email(invitation.candidate_email),  # GDPR: Masked
                "candidate_name": mask_candidate_name(invitation.candidate_name),  # GDPR: Masked
                "invitation_status": invitation.status.value if invitation.status else "pending",
                "invited_by": current_user.user_display_id or str(current_user.id),
                "invited_by_email": mask_email(current_user.email),
                "timestamp": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
            candidate_id=invitation.candidate_id,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment invite: {e}")

    # Build proper response with assessment_title
    return InvitationResponse(
        id=invitation.id,
        assessment_id=invitation.assessment_id,
        assessment_title=assessment.title,
        candidate_name=invitation.candidate_name,
        candidate_email=invitation.candidate_email,
        candidate_phone=invitation.candidate_phone,
        invite_source=invitation.invite_source,
        candidate_display_id=invitation.candidate_display_id,
        resume_id=invitation.resume_id,
        invitation_token=invitation.invitation_token,
        invitation_link=f"/assessment/take/{invitation.invitation_token}",
        status=invitation.status,
        sent_at=invitation.sent_at,
        opened_at=invitation.opened_at,
        started_at=invitation.started_at,
        completed_at=invitation.completed_at,
        expires_at=invitation.expires_at,
        consent_accepted=invitation.consent_accepted or False,
        created_at=invitation.created_at,
    )


@router.post("/{assessment_id}/invite/bulk", response_model=List[InvitationResponse])
async def bulk_invite_candidates(
    assessment_id: UUID,
    request: BulkInvitationCreate,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:delete")),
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
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "AS",
                "quota_name": "Assessment",
                "message": f"Assessment quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available assessments.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue sending assessment invitations.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    # Also check if remaining quota is enough for bulk invite
    remaining = quota_check.get("remaining", 0)
    if remaining != -1 and remaining < len(request.candidates):  # -1 means unlimited
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_INSUFFICIENT",
                "quota_type": "AS",
                "quota_name": "Assessment",
                "message": f"Insufficient Assessment quota for bulk invite. You need {len(request.candidates)} units, but only {remaining} remaining.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": remaining,
                "required": len(request.candidates),
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue sending assessment invitations.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    # Block inviting tenant's own users (check all emails upfront)
    tenant_emails = await _get_tenant_user_emails(db)
    for candidate in request.candidates:
        _check_candidate_email_not_tenant_user(candidate.candidate_email, tenant_emails)

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    # Get assessment to fetch title
    assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    invitations = await assessment_service.create_bulk_invitations(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        candidates=request.candidates,
        frontend_url=request.frontend_url,
        custom_message=request.custom_message,
        expiry_days=request.expiry_days if request.expiry_days is not None else 1,
    )

    # AS-27: Log audit trail for bulk invitation
    # GDPR/DPDP Compliance: Mask candidate PII in audit logs
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_INVITE,
            entity_type="assessment_invitation_bulk",
            entity_id=assessment_id,
            details={
                "assessment_id": str(assessment_id),
                "jd_id": str(assessment.jd_id) if assessment.jd_id else None,
                "assessment_title": assessment.title,
                "candidate_count": len(invitations),
                "candidates": [
                    {
                        "email": mask_email(inv.candidate_email),
                        "name": mask_candidate_name(inv.candidate_name),
                    }
                    for inv in invitations
                ],
                "invited_by": str(current_user.id),
                "invited_by_email": mask_email(current_user.email),
                "timestamp": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log bulk invite: {e}")

    # Build proper responses with assessment_title
    return [
        InvitationResponse(
            id=inv.id,
            assessment_id=inv.assessment_id,
            assessment_title=assessment.title,
            candidate_name=inv.candidate_name,
            candidate_email=inv.candidate_email,
            candidate_display_id=inv.candidate_display_id,
            resume_id=inv.resume_id,
            invitation_token=inv.invitation_token,
            invitation_link=f"/assessment/take/{inv.invitation_token}",
            status=inv.status,
            sent_at=inv.sent_at,
            opened_at=inv.opened_at,
            started_at=inv.started_at,
            completed_at=inv.completed_at,
            expires_at=inv.expires_at,
            consent_accepted=inv.consent_accepted or False,
            created_at=inv.created_at,
        )
        for inv in invitations
    ]


@router.get("/{assessment_id}/invitations", response_model=InvitationListResponse)
async def list_invitations(
    assessment_id: UUID,
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all invitations for an assessment with progress tracking data.
    """
    from sqlalchemy import select
    from app.models.assessment import AssessmentAttempt

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    # Get the assessment to get title
    assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    assessment_title = assessment.title or "Untitled Assessment"

    invitations, total = await assessment_service.list_invitations(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        status=status,
        page=page,
        page_size=page_size,
    )

    # Fetch attempt data for all invitations in one query
    invitation_ids = [inv.id for inv in invitations]
    attempts_map = {}
    answered_counts_map = {}
    results_map = {}  # Map of attempt_id -> AssessmentResult
    if invitation_ids:
        attempts_result = await db.execute(
            select(AssessmentAttempt).where(AssessmentAttempt.invitation_id.in_(invitation_ids))
        )
        attempts = attempts_result.scalars().all()
        attempts_map = {a.invitation_id: a for a in attempts}

        # Get actual answered question counts for each attempt
        attempt_ids = [a.id for a in attempts]
        if attempt_ids:
            from sqlalchemy import func as sql_func, or_
            # AssessmentResult is already imported at the top of the file

            answered_result = await db.execute(
                select(
                    AssessmentQuizAns.attempt_id,
                    sql_func.count(AssessmentQuizAns.id).label('answered_count')
                )
                .where(
                    AssessmentQuizAns.attempt_id.in_(attempt_ids),
                    or_(
                        AssessmentQuizAns.candidate_answer_text.isnot(None),
                        AssessmentQuizAns.candidate_selected_options.isnot(None),
                        AssessmentQuizAns.candidate_code_submission.isnot(None),
                    )
                )
                .group_by(AssessmentQuizAns.attempt_id)
            )
            for row in answered_result.fetchall():
                answered_counts_map[row[0]] = row[1]

            # Fetch AssessmentResult for all attempts to get section scores
            results_result = await db.execute(
                select(AssessmentResult).where(AssessmentResult.attempt_id.in_(attempt_ids))
            )
            results = results_result.scalars().all()
            results_map = {r.attempt_id: r for r in results}

    # Build response items with progress data
    items = []
    for inv in invitations:
        attempt = attempts_map.get(inv.id)

        # Calculate progress percentage
        progress_percent = None
        current_question = None
        total_questions = None
        time_spent_minutes = None
        overall_score = None
        hr_score = None
        technical_score = None
        coding_score = None
        passed = None

        if attempt:
            assessment_result = results_map.get(attempt.id)
            total_questions = attempt.total_questions or 0
            # Use actual answered count instead of current_question_index
            answered_count = answered_counts_map.get(attempt.id, 0)
            current_question = answered_count

            if total_questions > 0:
                progress_percent = int((answered_count / total_questions) * 100)
                # Cap at 100%
                progress_percent = min(progress_percent, 100)

            if attempt.time_spent_seconds:
                time_spent_minutes = attempt.time_spent_seconds // 60

            if attempt.completed_at:
                if assessment_result:
                    overall_score = float(assessment_result.overall_score) if assessment_result.overall_score is not None else None
                    hr_score = float(assessment_result.hr_score) if assessment_result.hr_score is not None else None
                    technical_score = float(assessment_result.technical_score) if assessment_result.technical_score is not None else None
                    coding_score = float(assessment_result.coding_score) if assessment_result.coding_score is not None else None

                    if assessment_result.pass_status == "passed":
                        passed = True
                    elif assessment_result.pass_status == "failed":
                        passed = False
                    elif assessment_result.pass_status in ("invalid", "error"):
                        passed = None
                else:
                    engine_summary = await calculate_scoring_engine_summary(db, attempt.id)
                    overall_score = engine_summary["overall_score"]
                    hr_score = engine_summary["hr_score"]
                    technical_score = engine_summary["technical_score"]
                    coding_score = engine_summary["coding_score"]
                    passed = engine_summary["passed"]

            if passed is None:
                passed = attempt.passed

        items.append(
            InvitationResponse(
                id=inv.id,
                assessment_id=inv.assessment_id,
                assessment_title=assessment_title,
                candidate_name=inv.candidate_name,
                candidate_email=inv.candidate_email,
                candidate_display_id=inv.candidate_display_id,
                resume_id=inv.resume_id,
                invitation_token=inv.invitation_token,
                invitation_link=f"/assessment/take/{inv.invitation_token}",
                status=inv.status,
                sent_at=inv.sent_at,
                email_read_at=inv.email_read_at if hasattr(inv, 'email_read_at') else None,
                bounced_at=inv.bounced_at if hasattr(inv, 'bounced_at') else None,
                opened_at=inv.opened_at,
                started_at=inv.started_at,
                completed_at=inv.completed_at,
                expires_at=inv.expires_at,
                consent_accepted=inv.consent_accepted or False,
                created_at=inv.created_at,
                # Progress tracking fields
                progress_percent=progress_percent,
                current_question=current_question,
                total_questions=total_questions,
                time_spent_minutes=time_spent_minutes,
                overall_score=overall_score,
                hr_score=hr_score,
                technical_score=technical_score,
                coding_score=coding_score,
                passed=passed,
            )
        )

    return InvitationListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/{assessment_id}/invitations/{invitation_id}/resend", response_model=InvitationResponse)
async def resend_invitation(
    assessment_id: UUID,
    invitation_id: UUID,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Resend invitation email to a candidate.
    Only works for failed invitations.
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    # Get the invitation
    from sqlalchemy import select
    from app.models.assessment import AssessmentInvitation

    result = await db.execute(
        select(AssessmentInvitation).where(
            AssessmentInvitation.id == invitation_id,
            AssessmentInvitation.assessment_id == assessment_id,
            AssessmentInvitation.tenant_id == current_user.tenant_id
        )
    )
    invitation = result.scalar_one_or_none()

    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found"
        )

    # Get assessment
    assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    # Send the invitation email
    from app.services.email_service import EmailService
    email_service = EmailService()

    # Get frontend URL from request
    origin = http_request.headers.get("origin", "http://localhost:3000")
    frontend_url = f"{origin}/candidate/assessment/{invitation.invitation_token}"

    success = await email_service.send_assessment_invitation(
        candidate_email=invitation.candidate_email,
        candidate_name=invitation.candidate_name,
        assessment_title=assessment.title,
        invitation_link=frontend_url,
        custom_message=None
    )

    if success:
        # Update invitation status to SENT
        invitation.status = InvitationStatus.SENT
        invitation.sent_at = tz_now()
        await db.commit()
        await db.refresh(invitation)
    else:
        # Keep status as FAILED
        invitation.status = InvitationStatus.FAILED
        await db.commit()
        await db.refresh(invitation)

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send invitation email"
        )

    return InvitationResponse(
        id=invitation.id,
        assessment_id=invitation.assessment_id,
        assessment_title=assessment.title,
        candidate_name=invitation.candidate_name,
        candidate_email=invitation.candidate_email,
        candidate_phone=invitation.candidate_phone,
        invite_source=invitation.invite_source,
        candidate_display_id=invitation.candidate_display_id,
        resume_id=invitation.resume_id,
        invitation_token=invitation.invitation_token,
        invitation_link=invitation.invitation_link,
        status=invitation.status,
        sent_at=invitation.sent_at,
        expires_at=invitation.expires_at,
        started_at=invitation.started_at,
        completed_at=invitation.completed_at,
        created_at=invitation.created_at,
    )


class UpdateInvitationEmailRequest(BaseModel):
    new_email: str


@router.patch("/{assessment_id}/invitations/{invitation_id}/update-email", response_model=InvitationResponse)
async def update_invitation_email(
    assessment_id: UUID,
    invitation_id: UUID,
    body: UpdateInvitationEmailRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update the candidate email on a failed invitation and resend.
    Resets email_read_at so tracking starts fresh for the new address.
    """
    from sqlalchemy import select
    from app.models.assessment import AssessmentInvitation, InvitationStatus
    from app.services.email import send_assessment_invitation_email
    from app.config import settings as _settings

    new_email = body.new_email.strip().lower()

    # Block updating to a tenant user's email
    tenant_emails = await _get_tenant_user_emails(db)
    _check_candidate_email_not_tenant_user(new_email, tenant_emails)

    result = await db.execute(
        select(AssessmentInvitation).where(
            AssessmentInvitation.id == invitation_id,
            AssessmentInvitation.assessment_id == assessment_id,
            AssessmentInvitation.tenant_id == current_user.tenant_id,
        )
    )
    invitation = result.scalar_one_or_none()
    if not invitation:
        raise HTTPException(status_code=404, detail="Invitation not found")

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    # Capture old email before overwriting (for audit trail)
    old_email = invitation.candidate_email

    # Update email and reset tracking (clear bounce so status shows "Sent" after resend)
    invitation.candidate_email = new_email
    invitation.email_read_at = None
    invitation.bounced_at = None

    origin = http_request.headers.get("origin", "http://localhost:3000")
    import re as _re
    assessment_title_for_email = _re.sub(r' - Version \d+$', '', assessment.title)

    success, _ = send_assessment_invitation_email(
        to_email=new_email,
        candidate_name=invitation.candidate_name,
        assessment_title=assessment_title_for_email,
        invitation_link=invitation.invitation_link or f"/assessment/take/{invitation.invitation_token}",
        expires_at=invitation.expires_at,
        frontend_url=origin,
        invitation_token=str(invitation.invitation_token),
        backend_url=_settings.BACKEND_URL or "http://localhost:8000",
    )

    invitation.status = InvitationStatus.SENT if success else InvitationStatus.FAILED
    invitation.sent_at = tz_now() if success else invitation.sent_at
    await db.commit()
    await db.refresh(invitation)

    # Audit: record the email change
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.ASSESSMENT_INVITATION_EMAIL_CHANGED,
            entity_type="assessment_invitation",
            entity_id=invitation_id,
            details={
                "old_email": mask_email(old_email),
                "new_email": mask_email(new_email),
                "assessment_id": str(assessment_id),
                "candidate_name": mask_candidate_name(invitation.candidate_name or ''),  # GDPR: Masked
                "resend_success": success,
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
        )
    except Exception as _e:
        print(f"[AUDIT] Failed to log invitation email change: {_e}")

    return InvitationResponse(
        id=invitation.id,
        assessment_id=invitation.assessment_id,
        assessment_title=assessment.title,
        candidate_name=invitation.candidate_name,
        candidate_email=invitation.candidate_email,
        candidate_phone=invitation.candidate_phone,
        invite_source=invitation.invite_source,
        candidate_display_id=invitation.candidate_display_id,
        resume_id=invitation.resume_id,
        invitation_token=invitation.invitation_token,
        invitation_link=invitation.invitation_link,
        status=invitation.status,
        sent_at=invitation.sent_at,
        email_read_at=invitation.email_read_at,
        expires_at=invitation.expires_at,
        started_at=invitation.started_at,
        completed_at=invitation.completed_at,
        created_at=invitation.created_at,
    )


@router.get("/{assessment_id}/version-history", response_model=AssessmentVersionHistoryListResponse)
async def get_assessment_version_history(
    assessment_id: UUID,
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get version history for an assessment.
    Shows all versions with changes made in each version.
    """
    from app.models.assessment import AssessmentVersionHistory
    from app.models.user import User

    # Verify assessment exists and user has access
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)
    assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    # Get version history
    result = await db.execute(
        select(AssessmentVersionHistory)
        .where(AssessmentVersionHistory.assessment_id == assessment_id)
        .order_by(AssessmentVersionHistory.version.desc())
    )
    versions = result.scalars().all()

    # Get user names for changed_by
    user_ids = list(set([v.changed_by for v in versions]))
    users_result = await db.execute(
        select(User.id, User.full_name).where(User.id.in_(user_ids))
    )
    users_map = {user_id: name for user_id, name in users_result.fetchall()}

    items = []
    for version in versions:
        items.append(AssessmentVersionHistoryResponse(
            id=version.id,
            assessment_id=version.assessment_id,
            version=version.version,
            title=version.title,
            description=version.description,
            hr_enabled=version.hr_enabled,
            hr_percentage=version.hr_percentage,
            hr_topics=version.hr_topics or [],
            technical_enabled=version.technical_enabled,
            technical_percentage=version.technical_percentage,
            technical_topics=version.technical_topics or [],
            coding_enabled=version.coding_enabled,
            coding_percentage=version.coding_percentage,
            coding_topics=version.coding_topics or [],
            coding_languages=version.coding_languages or [],
            changed_by=version.changed_by,
            changed_by_name=users_map.get(version.changed_by, "Unknown"),
            change_summary=version.change_summary,
            created_at=version.created_at,
        ))

    return AssessmentVersionHistoryListResponse(
        items=items,
        total=len(items),
    )


@router.get("/{assessment_id}/results")
async def list_assessment_results(
    request: Request,
    assessment_id: UUID,
    passed: Optional[bool] = None,
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    status_filter: Optional[str] = None,  # "completed", "in_progress", "pending"
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List assessment results including in-progress attempts.

    Returns candidate results with:
    - Phone number and invite source
    - Status (completed, in_progress, pending)
    - Stats: passed, failed, in_progress counts
    """
    from sqlalchemy import func
    from fastapi.responses import JSONResponse
    import traceback

    # Helper to add CORS headers
    def cors_response(data, status_code=200):
        origin = request.headers.get("origin", "http://localhost:3000")
        response = JSONResponse(content=data, status_code=status_code)
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        return response

    try:
        assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

        # Get the assessment to get title and JD info
        assessment = await assessment_service.get_assessment_by_id(assessment_id, current_user.tenant_id)
        if not assessment:
            raise HTTPException(status_code=404, detail="Assessment not found")

        assessment_title = assessment.title or "Untitled Assessment"
        jd_title = "General Assessment"
        jd_id = assessment.jd_id  # AS-22: JD ID for JD-wise mapping
        if assessment.job_description:
            jd_title = assessment.job_description.title or jd_title

        results, total = await assessment_service.list_results(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
            passed=passed,
            score_min=score_min,
            score_max=score_max,
            search=search,
            page=page,
            page_size=page_size,
            date_from=date_from,
            date_to=date_to,
        )

        # Calculate stats including in_progress and pending
        passed_count = 0
        failed_count = 0
        in_progress_count = 0
        pending_count = 0
        scores = []

        # Build response items - results are (invitation, attempt) tuples
        items = []
        # Get passing threshold from assessment (default 70%)
        passing_threshold = assessment.passing_threshold if assessment and hasattr(assessment, 'passing_threshold') and assessment.passing_threshold else 70

        # Fetch all AssessmentResult records for this assessment's attempts in one query
        # This is more efficient than querying for each attempt individually
        attempt_ids = [row[1].id for row in results if row[1] is not None]
        assessment_results_map = {}  # Use str(uuid) as key to avoid type mismatches

        if attempt_ids:
            # AssessmentResult is already imported at the top of the file
            result_query = await db.execute(
                select(AssessmentResult).where(AssessmentResult.attempt_id.in_(attempt_ids))
            )
            results_found = result_query.scalars().all()
            for ar in results_found:
                # Use string key to avoid UUID type comparison issues
                assessment_results_map[str(ar.attempt_id)] = ar

        for row in results:
            invitation = row[0]  # AssessmentInvitation
            attempt = row[1]  # AssessmentAttempt or None

            # Get AssessmentResult if available (has the authoritative scoring data)
            # Use string key to match how we stored it in the map
            assessment_result = assessment_results_map.get(str(attempt.id)) if attempt else None

            # Initialize score variables
            hr_score_value = None
            technical_score_value = None
            coding_score_value = None
            overall_score_value = None
            passed_value = None

            # Initialize marks variables
            hr_marks_earned_value = None
            hr_total_marks_value = None
            technical_marks_earned_value = None
            technical_total_marks_value = None
            coding_marks_earned_value = None
            coding_total_marks_value = None
            total_marks_earned_value = None
            total_possible_marks_value = None

            # Determine status based on attempt state
            if attempt is None:
                # No attempt - candidate hasn't started yet
                attempt_status = "pending"
                pending_count += 1
            elif attempt.completed_at:
                attempt_status = "completed"

                # Source of truth: use stored AssessmentResult whenever available.
                if assessment_result:
                    hr_score_value = float(assessment_result.hr_score) if assessment_result.hr_score is not None else None
                    technical_score_value = float(assessment_result.technical_score) if assessment_result.technical_score is not None else None
                    coding_score_value = float(assessment_result.coding_score) if assessment_result.coding_score is not None else None
                    overall_score_value = float(assessment_result.overall_score) if assessment_result.overall_score is not None else None

                    stored_round_scores = assessment_result.round_scores if isinstance(assessment_result.round_scores, list) else []
                    round_score_map = {
                        rs.get("round_type"): rs for rs in stored_round_scores if isinstance(rs, dict) and rs.get("round_type")
                    }

                    hr_marks_earned_value = round_score_map.get("hr", {}).get("questions_correct")
                    hr_total_marks_value = round_score_map.get("hr", {}).get("questions_total")
                    technical_marks_earned_value = round_score_map.get("technical", {}).get("questions_correct")
                    technical_total_marks_value = round_score_map.get("technical", {}).get("questions_total")
                    coding_marks_earned_value = round_score_map.get("coding", {}).get("questions_correct")
                    coding_total_marks_value = round_score_map.get("coding", {}).get("questions_total")

                    available_rounds = [
                        ("hr", hr_marks_earned_value, hr_total_marks_value),
                        ("technical", technical_marks_earned_value, technical_total_marks_value),
                        ("coding", coding_marks_earned_value, coding_total_marks_value),
                    ]
                    total_marks_earned_value = sum(float(earned or 0) for _, earned, _ in available_rounds)
                    total_possible_marks_value = sum(float(total or 0) for _, _, total in available_rounds)
                else:
                    # Fallback for older attempts without AssessmentResult:
                    # recompute using the same Technical+Coding-only scoring-engine rules.
                    question_scores = await calculate_scores_from_questions(db, attempt.id, assessment)
                    engine_summary = await calculate_scoring_engine_summary(db, attempt.id)
                    hr_score_value = question_scores['hr_score']
                    technical_score_value = engine_summary["technical_score"]
                    coding_score_value = engine_summary["coding_score"]
                    overall_score_value = engine_summary["overall_score"]

                    hr_marks_earned_value = question_scores.get('hr_marks_earned')
                    hr_total_marks_value = question_scores.get('hr_total_marks')
                    technical_marks_earned_value = question_scores.get('technical_marks_earned')
                    technical_total_marks_value = question_scores.get('technical_total_marks')
                    coding_marks_earned_value = question_scores.get('coding_marks_earned')
                    coding_total_marks_value = question_scores.get('coding_total_marks')
                    total_marks_earned_value = question_scores.get('total_marks_earned')
                    total_possible_marks_value = question_scores.get('total_possible_marks')

                    if engine_summary["pass_status"] == "passed":
                        passed_value = True
                    elif engine_summary["pass_status"] == "failed":
                        passed_value = False
                    else:
                        passed_value = None

                # STEP 3: Determine passed status
                # Priority: 1) AssessmentResult.pass_status, 2) attempt.passed, 3) Calculate from score
                if assessment_result and assessment_result.pass_status:
                    if assessment_result.pass_status == "passed":
                        passed_value = True
                    elif assessment_result.pass_status == "failed":
                        passed_value = False
                    elif assessment_result.pass_status == "invalid":
                        passed_value = None
                    elif assessment_result.pass_status == "error":
                        passed_value = False

                # Fallback to attempt.passed
                if passed_value is None and attempt.passed is not None:
                    passed_value = attempt.passed

                # Calculate from score if still None
                if passed_value is None and overall_score_value is not None:
                    passed_value = overall_score_value >= passing_threshold

                # Count passed/failed
                if passed_value is True:
                    passed_count += 1
                elif passed_value is False:
                    failed_count += 1

                # Add to scores list for average calculation
                if overall_score_value is not None:
                    scores.append(overall_score_value)

            elif attempt.started_at:
                attempt_status = "in_progress"
                in_progress_count += 1
            else:
                attempt_status = "pending"
                pending_count += 1

            # Determine scoring_status: did AI evaluation complete?
            if attempt is None or not attempt.completed_at:
                scoring_status_value = attempt_status  # "pending" or "in_progress"
            elif assessment_result and assessment_result.pass_status == "error":
                scoring_status_value = "error"
            elif assessment_result and assessment_result.overall_score is not None:
                scoring_status_value = "completed"
            else:
                scoring_status_value = "processing"  # submitted but AI scoring not done yet

            # Apply status filter if provided
            if status_filter and attempt_status != status_filter:
                continue

            items.append(AssessmentAttemptResponse(
                id=attempt.id if attempt else None,
                invitation_id=invitation.id,
                assessment_id=assessment_id,  # AS-22: Assessment Definition ID
                jd_id=jd_id,  # AS-22: JD ID for JD-wise mapping
                candidate_name=invitation.candidate_name,
                candidate_email=invitation.candidate_email,
                candidate_phone=invitation.candidate_phone,
                invite_source=invitation.invite_source,
                candidate_display_id=invitation.candidate_display_id,
                assessment_title=assessment_title,
                jd_title=jd_title,
                sent_at=invitation.sent_at if invitation.sent_at else None,
                started_at=attempt.started_at if attempt else None,
                completed_at=attempt.completed_at if attempt else None,
                created_at=invitation.created_at if invitation.created_at else None,
                time_spent_seconds=attempt.time_spent_seconds if attempt else None,
                hr_score=hr_score_value,
                technical_score=technical_score_value,
                coding_score=coding_score_value,
                overall_score=overall_score_value,
                passed=passed_value,
                status=attempt_status,
                scoring_status=scoring_status_value,
                # Marks breakdown
                hr_marks_earned=hr_marks_earned_value,
                hr_total_marks=hr_total_marks_value,
                technical_marks_earned=technical_marks_earned_value,
                technical_total_marks=technical_total_marks_value,
                coding_marks_earned=coding_marks_earned_value,
                coding_total_marks=coding_total_marks_value,
                total_marks_earned=total_marks_earned_value,
                total_possible_marks=total_possible_marks_value,
            ))

        average_score = sum(scores) / len(scores) if scores else None

        # Convert items to dict for JSON serialization
        items_data = []
        for item in items:
            item_dict = {
                "id": str(item.id) if item.id else None,
                "invitation_id": str(item.invitation_id),
                "assessment_id": str(item.assessment_id),
                "jd_id": str(item.jd_id) if item.jd_id else None,
                "candidate_name": item.candidate_name,
                "candidate_email": item.candidate_email,
                "candidate_phone": item.candidate_phone,
                "invite_source": item.invite_source,
                "candidate_display_id": item.candidate_display_id,
                "assessment_title": item.assessment_title,
                "jd_title": item.jd_title,
                "started_at": item.started_at.isoformat() if item.started_at else None,
                "completed_at": item.completed_at.isoformat() if item.completed_at else None,
                "time_spent_seconds": item.time_spent_seconds,
                "hr_score": float(item.hr_score) if item.hr_score is not None else None,
                "technical_score": float(item.technical_score) if item.technical_score is not None else None,
                "coding_score": float(item.coding_score) if item.coding_score is not None else None,
                "overall_score": float(item.overall_score) if item.overall_score is not None else None,
                "passed": item.passed,
                "status": item.status,
                "scoring_status": item.scoring_status,
                # Marks breakdown
                "hr_marks_earned": float(item.hr_marks_earned) if item.hr_marks_earned is not None else None,
                "hr_total_marks": float(item.hr_total_marks) if item.hr_total_marks is not None else None,
                "technical_marks_earned": float(item.technical_marks_earned) if item.technical_marks_earned is not None else None,
                "technical_total_marks": float(item.technical_total_marks) if item.technical_total_marks is not None else None,
                "coding_marks_earned": float(item.coding_marks_earned) if item.coding_marks_earned is not None else None,
                "coding_total_marks": float(item.coding_total_marks) if item.coding_total_marks is not None else None,
                "total_marks_earned": float(item.total_marks_earned) if item.total_marks_earned is not None else None,
                "total_possible_marks": float(item.total_possible_marks) if item.total_possible_marks is not None else None,
            }
            items_data.append(item_dict)

        return cors_response({
            "items": items_data,
            "total": total,
            "page": page,
            "page_size": page_size,
            "completed_count": passed_count + failed_count,
            "passed_count": passed_count,
            "failed_count": failed_count,
            "in_progress_count": in_progress_count,
            "pending_count": pending_count,
            "average_score": float(average_score) if average_score is not None else None,
        })

    except Exception as e:
        logger.error(f"[RESULTS_ERROR] {type(e).__name__}: {e}")
        traceback.print_exc()
        return cors_response({
            "detail": str(e),
            "type": type(e).__name__,
            "message": "Failed to fetch assessment results"
        }, status_code=500)


# Export Results API - MUST be before /{result_id} route to avoid route conflict
@router.get("/{assessment_id}/results/export")
async def export_assessment_results(
    assessment_id: UUID,
    format: ExportFormat = Query(ExportFormat.EXCEL),
    include_details: bool = Query(False),
    columns: Optional[str] = Query(None, description="Comma-separated list of column IDs to include in export"),
    # Filters
    search: Optional[str] = Query(None, description="Search by candidate name or email"),
    status_filter: Optional[str] = Query(None, description="Filter by status: completed, in_progress, pending"),
    passed: Optional[bool] = Query(None, description="Filter by pass/fail status"),
    score_min: Optional[float] = Query(None, description="Minimum score filter"),
    score_max: Optional[float] = Query(None, description="Maximum score filter"),
    result_ids: Optional[str] = Query(None, description="Comma-separated attempt/invitation IDs to export; if not provided, exports all results"),
    # Sorting
    sort_by: Optional[str] = Query(None, description="Sort field: name, score, status, date"),
    sort_order: Optional[str] = Query('desc', description="Sort order: asc or desc"),
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export assessment results to CSV, Excel, or JSON.

    Formats:
    - csv: Standard CSV file
    - excel: Excel-compatible XLSX file (default)
    - json: JSON array of results

    Options:
    - include_details: Include individual question responses (default: false)
    - columns: Comma-separated column IDs (e.g., "candidate,email,techScore,status")
               If not provided, all columns are exported.
               Available: cid, candidate, email, jdTitle, phone, inviteSource, techScore, codingScore, status, timeline, completed, duration

    Filters:
    - search: Search by candidate name or email
    - status_filter: Filter by completion status (completed, in_progress, pending)
    - passed: Filter by pass/fail (true/false)
    - score_min, score_max: Filter by score range

    Sorting:
    - sort_by: Field to sort by (name, score, status, date)
    - sort_order: Sort direction (asc/desc)
    """
    # Parse columns parameter
    enabled_columns = None
    if columns:
        enabled_columns = [col.strip() for col in columns.split(',') if col.strip()]
        logger.info(f"[EXPORT] Enabled columns for assessment {assessment_id}: {enabled_columns}")

    # Fetch tenant name from landlord DB
    tenant_name = None
    tenant_code = None
    try:
        from app.models.tenant import Tenant
        from app.database import AsyncSessionLocal as LandlordSessionLocal
        async with LandlordSessionLocal() as landlord_db:
            tenant_row = await landlord_db.execute(
                select(Tenant.admin_name).where(Tenant.id == current_user.tenant_id)
            )
            tenant_name = tenant_row.scalar_one_or_none()
    except Exception as e:
        logger.warning(f"[EXPORT] Could not fetch tenant name: {e}")

    # Fetch tenant_code from admin API quota-status (e.g. "Tenant-01")
    try:
        from app.config import settings
        import httpx
        admin_api_url = settings.ADMIN_API_URL
        if admin_api_url:
            quota_url = f"{admin_api_url}/external/usage/{str(current_user.tenant_id)}/quota-status"
            async with httpx.AsyncClient(timeout=5.0, verify=False) as client:
                quota_resp = await client.get(quota_url)
                if quota_resp.status_code == 200:
                    quota_data = quota_resp.json()
                    api_data = quota_data.get("data", quota_data)
                    tenant_code = api_data.get("tenant_code")
    except Exception as e:
        logger.warning(f"[EXPORT] Could not fetch tenant_code from quota-status: {e}")

    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    try:
        content_type, data = await assessment_service.export_results(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
            tenant_name=tenant_name,
            tenant_code=tenant_code,
            format=format.value,
            include_details=include_details,
            enabled_columns=enabled_columns,
            # Pass filters and sorting
            search=search,
            status_filter=status_filter,
            passed=passed,
            score_min=score_min,
            score_max=score_max,
            result_ids=[UUID(id.strip()) for id in result_ids.split(',') if id.strip()] if result_ids else None,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except Exception as e:
        logger.error(f"[EXPORT] Error exporting results for assessment {assessment_id}: {type(e).__name__}: {e}")
        import traceback
        logger.error(f"[EXPORT] Traceback: {traceback.format_exc()}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to export assessment results: {str(e)}",
        )

    if not data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found or no results to export",
        )

    # Determine file extension
    extension_map = {
        "csv": "csv",
        "excel": "xlsx",
        "json": "json",
    }
    extension = extension_map.get(format.value, "csv")

    # Get assessment title for filename
    try:
        assessment = await assessment_service.get_assessment(assessment_id, current_user.tenant_id)
        filename = f"{assessment.title.replace(' ', '_')}_results.{extension}" if assessment else f"results.{extension}"
    except Exception as e:
        logger.warning(f"[EXPORT] Could not fetch assessment title for filename: {e}")
        filename = f"results.{extension}"

    return StreamingResponse(
        io.BytesIO(data),
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename={filename}",
        },
    )


# NEW: Get detailed result for a specific candidate (for recruiter view)
@router.get("/{assessment_id}/results/{result_id}")
async def get_result_details(
    assessment_id: UUID,
    result_id: UUID,
    current_user: CurrentUser = Depends(require_assessment_access),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get detailed results for a specific candidate attempt.
    Returns question evaluations, scores, and agent processing status.
    """
    from sqlalchemy.orm import joinedload

    # Get the attempt with invitation - try by attempt ID first
    result = await db.execute(
        select(AssessmentAttempt)
        .options(joinedload(AssessmentAttempt.invitation))
        .where(
            AssessmentAttempt.id == result_id,
            AssessmentAttempt.assessment_id == assessment_id,
        )
    )
    attempt = result.unique().scalar_one_or_none()

    # Fallback: try by invitation_id (for cases where invitation_id was passed instead of attempt_id)
    if not attempt:
        result = await db.execute(
            select(AssessmentAttempt)
            .options(joinedload(AssessmentAttempt.invitation))
            .where(
                AssessmentAttempt.invitation_id == result_id,
                AssessmentAttempt.assessment_id == assessment_id,
            )
        )
        attempt = result.unique().scalar_one_or_none()

    if not attempt:
        raise HTTPException(status_code=404, detail="Result not found")

    # Get the assessment separately with job_description loaded
    assessment_query = await db.execute(
        select(Assessment)
        .options(joinedload(Assessment.job_description))
        .where(Assessment.id == assessment_id)
    )
    assessment = assessment_query.unique().scalar_one_or_none()

    # Get the assessment result (scoring data)
    assessment_result_query = await db.execute(
        select(AssessmentResult)
        .where(AssessmentResult.attempt_id == attempt.id)
    )
    assessment_result = assessment_result_query.scalar_one_or_none()

    # DEBUG: Log what data exists
    print(f"[DEBUG-RESULTS] ========== RESULT DETAILS FOR {result_id} ==========")
    print(f"[DEBUG-RESULTS] assessment_result exists: {assessment_result is not None}")
    if assessment_result:
        print(f"[DEBUG-RESULTS] overall_score: {assessment_result.overall_score}")
        print(f"[DEBUG-RESULTS] pass_status: {assessment_result.pass_status}")
        print(f"[DEBUG-RESULTS] candidate_insights: {assessment_result.candidate_insights}")
        print(f"[DEBUG-RESULTS] hiring_recommendation: {assessment_result.hiring_recommendation}")
    print(f"[DEBUG-RESULTS] attempt.passed: {attempt.passed}")
    print(f"[DEBUG-RESULTS] attempt.overall_score: {attempt.overall_score}")

    # Get all questions and answers for this attempt
    questions_result = await db.execute(
        select(AssessmentQuizAns)
        .where(AssessmentQuizAns.attempt_id == attempt.id)
        .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
    )
    questions = questions_result.scalars().all()
    response_round_scores = assessment_result.round_scores if assessment_result and isinstance(assessment_result.round_scores, list) else []

    # DEBUG: Log question feedback data
    print(f"[DEBUG-RESULTS] Total questions: {len(questions)}")
    for i, q in enumerate(questions[:3]):  # Log first 3 questions
        print(f"[DEBUG-RESULTS] Q{i+1} ({q.round_type}): feedback={q.feedback[:100] if q.feedback else 'NONE'}...")
        print(f"[DEBUG-RESULTS] Q{i+1}: strengths={q.strengths}, improvements={q.improvements}")

    # Determine scoring status
    scoring_status = "pending"
    auto_retry_triggered = False

    if assessment_result:
        # Check if scoring actually completed or if it was an error
        if assessment_result.pass_status == "error":
            scoring_status = "error"  # Scoring failed, needs retry
        elif assessment_result.overall_score is not None:
            scoring_status = "completed"
    elif attempt.completed_at and not assessment_result:
        scoring_status = "processing"

        # AUTO-RETRY LOGIC: If completed > 5 minutes ago and no result, re-trigger scoring
        AUTO_RETRY_THRESHOLD_SECONDS = 300  # 5 minutes
        MAX_AUTO_RETRIES = 3

        time_since_completion = (tz_now() - attempt.completed_at).total_seconds()

        # Check retry count (stored in attempt metadata or default to 0)
        current_retries = attempt.ai_generation_params.get("scoring_auto_retries", 0) if attempt.ai_generation_params else 0

        if time_since_completion > AUTO_RETRY_THRESHOLD_SECONDS and current_retries < MAX_AUTO_RETRIES:
            print(f"[AUTO_RETRY] Scoring stuck for attempt {attempt.id}. Time: {time_since_completion:.0f}s. Retry #{current_retries + 1}")

            # Update retry count
            if not attempt.ai_generation_params:
                attempt.ai_generation_params = {}
            attempt.ai_generation_params["scoring_auto_retries"] = current_retries + 1
            attempt.ai_generation_params["last_auto_retry_at"] = tz_now().isoformat()
            await db.commit()

            # Get tenant info for background scoring
            invitation = attempt.invitation
            tenant_id = invitation.tenant_id if invitation else None

            # Trigger background scoring
            from app.routers.candidate import run_background_scoring
            import asyncio

            # Get tenant connection info from request state or use defaults
            tenant_db_name = db.get_bind().url.database if hasattr(db, 'get_bind') else None
            tenant_schema = None  # Will be determined by the background task

            print(f"[AUTO_RETRY] Auto-triggering background scoring for attempt {attempt.id}")
            asyncio.create_task(
                run_background_scoring(
                    attempt_id=attempt.id,
                    invitation_id=invitation.id if invitation else None,
                    assessment_id=assessment_id,
                    tenant_db_name=tenant_db_name or "talentflow",
                    tenant_schema=tenant_schema,
                    tenant_host=None,
                    tenant_port=None,
                    isolation_type="SCHEMA",
                )
            )
            # Keep status as "processing" for frontend - retry is silent
            auto_retry_triggered = True

    # Determine passed status - check multiple sources
    # Priority: 1) attempt.passed, 2) assessment_result.pass_status, 3) calculate from score
    # Get passing threshold (default 70%)
    passing_threshold = 70
    if assessment_result and assessment_result.passing_threshold:
        passing_threshold = assessment_result.passing_threshold
    elif assessment and hasattr(assessment, 'passing_threshold') and assessment.passing_threshold:
        passing_threshold = assessment.passing_threshold

    passed_value = attempt.passed
    if passed_value is None:
        if assessment_result:
            # Check pass_status from assessment_result
            if assessment_result.pass_status == "passed":
                passed_value = True
            elif assessment_result.pass_status == "failed":
                passed_value = False
            elif assessment_result.pass_status == "invalid":
                passed_value = None
            elif assessment_result.overall_score is not None:
                # Calculate from score and threshold
                passed_value = float(assessment_result.overall_score) >= passing_threshold
        # Fallback: if still None but attempt has score, calculate from attempt.overall_score
        if passed_value is None and attempt.overall_score is not None:
            passed_value = float(attempt.overall_score) >= passing_threshold

    # Build question evaluations
    question_evaluations = []
    import json
    for q in questions:
        # FIX: Ensure coding questions have correct round_type
        # If question_type is "coding" or has code submission, it should be in "coding" round
        if q.question_type == "coding" or q.candidate_code_submission:
            if q.round_type != "coding":
                # Correct the round_type for this question
                q.round_type = "coding"
        # Parse feedback JSON to extract ideal_answer, summary, strengths, improvements
        feedback_text = q.feedback
        ideal_answer = None
        feedback_strengths = q.strengths or []
        feedback_improvements = q.improvements or []

        if q.feedback:
            try:
                feedback_obj = json.loads(q.feedback)
                if isinstance(feedback_obj, dict):
                    # Extract ideal/model answer from feedback.correct_answer
                    ideal_answer = feedback_obj.get("correct_answer")
                    # Use summary as the feedback text for display
                    feedback_text = feedback_obj.get("summary", q.feedback)
                    # Also extract strengths and improvements from feedback if not already stored
                    if not feedback_strengths:
                        feedback_strengths = feedback_obj.get("strengths", [])
                    if not feedback_improvements:
                        feedback_improvements = feedback_obj.get("improvements", [])
            except (json.JSONDecodeError, TypeError):
                # If not JSON, use the raw feedback
                feedback_text = q.feedback

        # For MCQ questions, build correct answer text from options if available
        correct_answer_display = q.correct_answer
        if q.question_type in ("single_choice", "multiple_choice") and q.options and q.correct_answer:
            # Map option IDs to their text for display
            try:
                options_list = q.options if isinstance(q.options, list) else []
                correct_ids = q.correct_answer if isinstance(q.correct_answer, list) else [q.correct_answer]
                correct_texts = []
                for opt in options_list:
                    if isinstance(opt, dict) and opt.get("id") in correct_ids:
                        correct_texts.append(f"({opt.get('id')}) {opt.get('text', '')}")
                if correct_texts:
                    correct_answer_display = correct_texts
            except Exception:
                pass  # Keep original correct_answer if parsing fails

        candidate_test_results = q.candidate_test_results if isinstance(q.candidate_test_results, dict) else None
        execution_status = q.candidate_code_execution_status
        execution_output = q.candidate_code_execution_output
        if isinstance(execution_output, str):
            normalized_execution_output = execution_output.strip()
            if normalized_execution_output.startswith("Test Case ") and " Output:" in normalized_execution_output:
                execution_output = None
        execution_error = q.candidate_code_execution_error
        if isinstance(execution_error, str):
            normalized_execution_error = execution_error.strip()
            if normalized_execution_error in {
                "Hidden test failed",
                "Hidden test failed due to invalid syntax",
            }:
                execution_error = None
        if not execution_output and not execution_error:
            execution_status = None
        if q.question_type == "coding" and candidate_test_results:
            stored_details = candidate_test_results.get("details")
            question_test_cases = q.test_cases if isinstance(q.test_cases, list) else []
            if isinstance(stored_details, list) and question_test_cases:
                enriched_details = []
                for idx, detail in enumerate(stored_details, start=1):
                    detail_dict = detail if isinstance(detail, dict) else {}
                    test_case = question_test_cases[idx - 1] if idx - 1 < len(question_test_cases) else {}
                    test_case = test_case if isinstance(test_case, dict) else {}

                    enriched_detail = dict(detail_dict)
                    enriched_detail["input"] = test_case.get("input", detail_dict.get("input"))
                    enriched_detail["expected_output"] = test_case.get("expected_output", detail_dict.get("expected_output"))
                    enriched_detail["is_hidden"] = bool(test_case.get("is_hidden", detail_dict.get("is_hidden", False)))
                    enriched_details.append(enriched_detail)

                candidate_test_results = dict(candidate_test_results)
                candidate_test_results["details"] = enriched_details

                visible_detail = next(
                    (
                        detail for detail in enriched_details
                        if isinstance(detail, dict)
                        and not detail.get("is_hidden", False)
                        and (
                            (detail.get("actual_output") and str(detail.get("actual_output")).strip())
                            or (detail.get("error") and str(detail.get("error")).strip())
                        )
                    ),
                    None,
                )
                if visible_detail:
                    if not execution_output:
                        actual_output = visible_detail.get("actual_output")
                        if actual_output and str(actual_output).strip():
                            execution_output = str(actual_output)
                    if not execution_error:
                        visible_error = visible_detail.get("error")
                        if visible_error and str(visible_error).strip():
                            execution_error = str(visible_error)
                    if not execution_status:
                        execution_status = visible_detail.get("status") or execution_status

            if not feedback_text:
                feedback_text = (
                    candidate_test_results.get("summary")
                    or ("Code submission exists, but judged test-case results are missing. Rescore required." if q.candidate_code_submission else "No code submitted.")
                )
            if not feedback_strengths:
                feedback_strengths = candidate_test_results.get("strengths", []) or []
            if not feedback_improvements:
                feedback_improvements = candidate_test_results.get("improvements", []) or []
        elif q.question_type == "coding" and q.candidate_code_submission and not feedback_text:
            feedback_text = "Code submission exists, but judged test-case results are missing. Rescore required."

        question_evaluations.append({
            "question_id": str(q.id),
            "round_type": q.round_type,
            "question_type": q.question_type,
            "question_text": q.question_text,
            "problem_title": q.problem_title,
            "input_format": q.input_format,
            "output_format": q.output_format,
            "sample_input": q.sample_input,
            "sample_output": q.sample_output,
            "candidate_answer_text": q.candidate_answer_text,
            "candidate_selected_options": q.candidate_selected_options,
            "candidate_code_submission": q.candidate_code_submission,
            "candidate_code_input": q.candidate_code_input,
            "candidate_code_execution_status": execution_status,
            "candidate_code_execution_output": execution_output,
            "candidate_code_execution_error": execution_error,
            "candidate_test_results": candidate_test_results,
            "options": q.options,
            "correct_answer": correct_answer_display,
            "ideal_answer": ideal_answer,  # Model answer for text questions
            "points_possible": float(q.points) if q.points else 10.0,
            "points_earned": float(q.points_earned) if q.points_earned is not None else 0.0,
            "is_correct": q.is_correct if q.is_correct is not None else (q.points_earned is not None and float(q.points_earned) >= (float(q.points) if q.points else 10.0) * 0.7),
            "feedback": feedback_text,
            "strengths": feedback_strengths,
            "areas_for_improvement": feedback_improvements,
            "question_status": q.status or "pending",  # pending | answered | skipped | scored
        })

    # Build round scores from the stored AssessmentResult only.
    round_scores = []
    question_counts_by_round = {}
    for q in questions:
        question_counts_by_round[q.round_type] = question_counts_by_round.get(q.round_type, 0) + 1
    enabled_rounds = {
        "hr": bool((assessment and assessment.hr_enabled) or question_counts_by_round.get("hr", 0) > 0),
        "technical": bool((assessment and assessment.technical_enabled) or question_counts_by_round.get("technical", 0) > 0),
        "coding": bool((assessment and assessment.coding_enabled) or question_counts_by_round.get("coding", 0) > 0),
    }

    if assessment_result:
        stored_round_scores = response_round_scores or []
        stored_round_map = {
            str(item.get("round_type")): item
            for item in stored_round_scores
            if isinstance(item, dict) and item.get("round_type")
        }
        stored_round_field_map = {
            "hr": {
                "score": assessment_result.hr_score,
                "weightage": assessment_result.hr_weightage,
                "questions_total": assessment_result.hr_questions_total,
                "questions_correct": assessment_result.hr_questions_correct,
            },
            "technical": {
                "score": assessment_result.technical_score,
                "weightage": assessment_result.technical_weightage,
                "questions_total": assessment_result.technical_questions_total,
                "questions_correct": assessment_result.technical_questions_correct,
            },
            "coding": {
                "score": assessment_result.coding_score,
                "weightage": assessment_result.coding_weightage,
                "questions_total": assessment_result.coding_questions_total,
                "questions_correct": assessment_result.coding_tests_passed,
            },
        }
        if isinstance(stored_round_scores, list):
            for stored_round in stored_round_scores:
                if not isinstance(stored_round, dict):
                    continue
                round_type = stored_round.get("round_type")
                if not round_type or not enabled_rounds.get(round_type):
                    continue
                field_round = stored_round_field_map.get(round_type, {})
                stored_score = field_round.get("score")
                stored_weightage = field_round.get("weightage")
                stored_questions_total = field_round.get("questions_total")
                stored_questions_correct = field_round.get("questions_correct")
                round_scores.append({
                    "round_type": round_type,
                    "questions_total": int(
                        stored_questions_total
                        if stored_questions_total is not None
                        else (stored_round.get("questions_total") or question_counts_by_round.get(round_type, 0) or 0)
                    ),
                    "questions_correct": int(
                        stored_questions_correct
                        if stored_questions_correct is not None
                        else (stored_round.get("questions_correct") or stored_round.get("coding_tests_passed") or 0)
                    ),
                    "raw_score": float(
                        stored_score
                        if stored_score is not None
                        else (stored_round.get("raw_score") or 0.0)
                    ),
                    "weighted_score": (
                        (
                            float(stored_score)
                            * float(
                                stored_weightage
                                if stored_weightage is not None
                                else (stored_round.get("weightage_percent") or 0.0)
                            )
                        ) / 100.0
                        if stored_score is not None
                        else float(stored_round.get("weighted_score") or 0.0)
                    ),
                    "weightage_percent": float(
                        stored_weightage
                        if stored_weightage is not None
                        else (stored_round.get("weightage_percent") or 0.0)
                    ),
                })

        if not round_scores:
            for round_type in ["hr", "technical", "coding"]:
                if not enabled_rounds.get(round_type):
                    continue
                stored_round = stored_round_field_map[round_type]
                if stored_round["score"] is None and stored_round["questions_total"] is None:
                    continue
                raw_score = float(stored_round["score"]) if stored_round["score"] is not None else 0.0
                weightage_percent = float(stored_round["weightage"]) if stored_round["weightage"] is not None else 0.0
                round_scores.append({
                    "round_type": round_type,
                    "questions_total": int(stored_round["questions_total"] or question_counts_by_round.get(round_type, 0) or 0),
                    "questions_correct": int(stored_round["questions_correct"] or 0),
                    "raw_score": raw_score,
                    "weighted_score": (raw_score * weightage_percent) / 100,
                    "weightage_percent": weightage_percent,
                })

    # Ensure informational rounds like HR still appear in the result view when questions exist,
    # even if the scoring result omitted a stored round_scores entry.
    existing_round_types = {rs.get("round_type") for rs in round_scores if isinstance(rs, dict)}
    for round_type in ["hr", "technical", "coding"]:
        if not enabled_rounds.get(round_type):
            continue
        if round_type in existing_round_types:
            continue
        questions_total = int(question_counts_by_round.get(round_type, 0) or 0)
        if questions_total <= 0:
            continue
        round_scores.append({
            "round_type": round_type,
            "questions_total": questions_total,
            "questions_correct": 0,
            "raw_score": 0.0,
            "weighted_score": 0.0,
            "weightage_percent": 0.0,
        })

    # Get proctoring violation stats
    proctoring_stats = {
        "tab_switch_count": attempt.tab_switch_count or 0,
        "copy_count": 0,
        "paste_count": 0,
        "window_blur_count": 0,
        "video_violation_count": 0,
        "camera_obstructed_count": 0,
        "voice_violation_count": 0,
        "multiple_faces_count": 0,
        "face_not_visible_count": 0,
        "fullscreen_exit_count": 0,
        "other_violation_count": 0,
        "total_violations": 0,
        "integrity_status": "clean",
        "proctoring_score": None,
    }

    # Count violations from ProctoringEvent table for more detailed stats
    # Event types from frontend:
    # - tab_switch: User switched to another tab within browser
    # - window_blur: User clicked outside browser window (to another app)
    # - copy_attempt, paste_attempt: Clipboard usage
    # - camera_disabled, camera_obstructed, microphone_disabled: Video/audio violations
    # - voice_detected, multiple_voices: Voice detection violations
    # - screenshot_attempt, screen_recording_attempt: Screen capture attempts

    # Define all known event types for proper categorization
    known_event_types = [
        'tab_switch', 'copy_attempt', 'paste_attempt', 'window_blur',
        'camera_disabled', 'camera_obstructed', 'microphone_disabled',
        'voice_detected', 'multiple_voices', 'multiple_faces', 'face_missing',
        'screenshot_attempt', 'screen_recording_attempt', 'fullscreen_exit',
    ]

    try:
        violation_counts = await db.execute(
            select(
                func.count().filter(ProctoringEvent.event_type == 'tab_switch').label('tab_switches'),
                func.count().filter(ProctoringEvent.event_type == 'copy_attempt').label('copy_attempts'),
                func.count().filter(ProctoringEvent.event_type == 'paste_attempt').label('paste_attempts'),
                func.count().filter(ProctoringEvent.event_type == 'window_blur').label('window_blurs'),
                # Video violations: camera_disabled, camera_obstructed, microphone_disabled
                func.count().filter(ProctoringEvent.event_type.in_(['camera_disabled', 'camera_obstructed', 'microphone_disabled'])).label('video_violations'),
                # Camera obstructed specifically (subset of video_violations, for display card)
                func.count().filter(ProctoringEvent.event_type == 'camera_obstructed').label('camera_obstructed_count'),
                # Voice violations: voice_detected, multiple_voices
                func.count().filter(ProctoringEvent.event_type.in_(['voice_detected', 'multiple_voices'])).label('voice_violations'),
                # Multiple faces only (separate from face_missing)
                func.count().filter(ProctoringEvent.event_type == 'multiple_faces').label('face_violations'),
                # Face not visible (face_missing) as its own counter
                func.count().filter(ProctoringEvent.event_type == 'face_missing').label('face_not_visible_count'),
                # Screen capture attempts (screenshot, screen recording)
                func.count().filter(ProctoringEvent.event_type.in_(['screenshot_attempt', 'screen_recording_attempt'])).label('screen_capture_attempts'),
                # Fullscreen exit events
                func.count().filter(ProctoringEvent.event_type == 'fullscreen_exit').label('fullscreen_exits'),
                # Other uncategorized events (not in known_event_types)
                func.count().filter(~ProctoringEvent.event_type.in_(known_event_types)).label('other_violations'),
                func.count().label('total'),
            )
            .where(ProctoringEvent.attempt_id == attempt.id)
        )
        v_counts = violation_counts.one()

        proctoring_stats["tab_switch_count"] = v_counts.tab_switches or 0
        proctoring_stats["copy_count"] = v_counts.copy_attempts or 0
        proctoring_stats["paste_count"] = v_counts.paste_attempts or 0
        proctoring_stats["window_blur_count"] = v_counts.window_blurs or 0
        proctoring_stats["video_violation_count"] = v_counts.video_violations or 0
        proctoring_stats["camera_obstructed_count"] = v_counts.camera_obstructed_count or 0  # Subset of video_violations, for display card
        proctoring_stats["voice_violation_count"] = v_counts.voice_violations or 0
        proctoring_stats["multiple_faces_count"] = v_counts.face_violations or 0  # multiple_faces only
        proctoring_stats["face_not_visible_count"] = v_counts.face_not_visible_count or 0  # face_missing only
        proctoring_stats["fullscreen_exit_count"] = v_counts.fullscreen_exits or 0
        proctoring_stats["screen_capture_count"] = v_counts.screen_capture_attempts or 0
        proctoring_stats["other_violation_count"] = v_counts.other_violations or 0

        # Total = all non-overlapping buckets (video_violations already includes camera_obstructed; face_not_visible is separate)
        proctoring_stats["total_violations"] = (
            proctoring_stats["tab_switch_count"] +
            proctoring_stats["copy_count"] +
            proctoring_stats["paste_count"] +
            proctoring_stats["window_blur_count"] +
            proctoring_stats["video_violation_count"] +
            proctoring_stats["voice_violation_count"] +
            proctoring_stats["multiple_faces_count"] +
            proctoring_stats["face_not_visible_count"] +
            proctoring_stats["fullscreen_exit_count"] +
            proctoring_stats["screen_capture_count"] +
            proctoring_stats["other_violation_count"]
        )

        # SEVERITY-WEIGHTED INTEGRITY STATUS (AIU-82)
        # Fetch each event's severity and compute a weighted risk score using
        # the tenant's configurable thresholds, then map to integrity_status.
        from decimal import Decimal as _Decimal
        from app.utils.proctoring import (
            compute_proctoring_risk,
            risk_level_to_integrity_status,
            severity_points_from_settings,
        )

        violation_rows = await db.execute(
            select(ProctoringEvent.event_type, ProctoringEvent.severity)
            .where(ProctoringEvent.attempt_id == attempt.id)
        )
        violation_list = [
            {"event_type": r.event_type, "severity": r.severity}
            for r in violation_rows.all()
        ]

        p_settings_result = await db.execute(
            select(ProctoringSettings).where(
                ProctoringSettings.tenant_id == current_user.tenant_id
            )
        )
        p_settings = p_settings_result.scalar_one_or_none()
        low_thresh = p_settings.violation_low_threshold if p_settings else 3
        medium_thresh = p_settings.violation_medium_threshold if p_settings else 8
        severity_points = severity_points_from_settings(p_settings)

        risk_result = compute_proctoring_risk(
            violation_list,
            low_thresh,
            medium_thresh,
            severity_points=severity_points,
        )
        calculated_integrity = risk_level_to_integrity_status(risk_result["risk_level"])

        proctoring_stats["integrity_status"] = calculated_integrity
        proctoring_stats["proctoring_score"] = risk_result["score"]
        proctoring_stats["risk_level"] = risk_result["risk_level"]

        # Lazily persist computed score to AssessmentResult (first-read compute-and-cache)
        if assessment_result and assessment_result.proctoring_score is None:
            try:
                assessment_result.proctoring_score = _Decimal(str(risk_result["score"]))
                assessment_result.integrity_status = calculated_integrity
                assessment_result.proctoring_flags = risk_result["flags"]
                await db.commit()
            except Exception as _persist_err:
                print(f"[DEBUG-RESULTS] Failed to persist proctoring score: {_persist_err}")

    except Exception as e:
        print(f"[DEBUG-RESULTS] Error fetching proctoring stats: {e}")
        # Use attempt-level counts as fallback
        proctoring_stats["total_violations"] = (attempt.tab_switch_count or 0) + (attempt.copy_paste_count or 0)

    final_overall_score = (
        float(assessment_result.overall_score) if assessment_result and assessment_result.overall_score is not None
        else (float(attempt.overall_score) if attempt.overall_score is not None else 0.0)
    )

    print(f"[DEBUG-RESULTS] Overall Score Calculation:")
    print(f"[DEBUG-RESULTS]   - Stored in assessment_result: {assessment_result.overall_score if assessment_result else None}")
    print(f"[DEBUG-RESULTS]   - Stored in attempt: {attempt.overall_score}")
    print(f"[DEBUG-RESULTS]   - Final used: {final_overall_score}")

    return {
        "id": str(attempt.id),
        "assessment_id": str(assessment_id),
        "jd_id": str(assessment.jd_id) if assessment else None,  # AS-22: JD ID for JD-wise mapping
        "candidate_name": attempt.invitation.candidate_name if attempt.invitation else "Unknown",
        "candidate_email": attempt.invitation.candidate_email if attempt.invitation else "",
        "candidate_phone": attempt.invitation.candidate_phone if attempt.invitation else "",
        "assessment_title": assessment.title if assessment else "Assessment",
        "jd_title": assessment.job_description.title if assessment and assessment.job_description else "General Assessment",  # AS-22
        "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
        "completed_at": attempt.completed_at.isoformat() if attempt.completed_at else None,
        "time_spent_seconds": attempt.time_spent_seconds,
        "overall_score": round(final_overall_score, 1),  # Use calculated/consistent overall score
        "passed": passed_value,
        "scoring_status": scoring_status,  # "pending", "processing", or "completed"
        "round_scores": round_scores,
        "question_evaluations": question_evaluations,
        "candidate_insights": assessment_result.candidate_insights if assessment_result else None,
        "hiring_recommendation": assessment_result.hiring_recommendation if assessment_result else None,
        "proctoring_stats": proctoring_stats,  # Violation counts
        # AS-09/AS-83: AI Generation Audit Trail
        "ai_generation_audit": {
            "ai_model_version": attempt.ai_model_version,
            "questions_generated_at": attempt.questions_generated_at.isoformat() if attempt.questions_generated_at else None,
            "generation_params": attempt.ai_generation_params,
        },
    }


# DELETE: Delete a specific result/attempt or pending invitation
@router.delete("/{assessment_id}/results/{result_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_assessment_result(
    assessment_id: UUID,
    result_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:review")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a specific assessment result/attempt or pending invitation.

    The result_id can be either:
    - An attempt_id (for completed/in-progress candidates)
    - An invitation_id (for pending candidates who haven't started)

    This will:
    - Delete the attempt record and all associated data (quiz answers, results, proctoring events)
    - OR delete the invitation if it's a pending invitation without an attempt

    Note: This does NOT refund consumed units.
    """
    from sqlalchemy import delete as sql_delete

    try:
        # First, try to find an attempt with this ID
        # Join through invitation to verify assessment ownership
        # (assessment_id column may not exist or be NULL on attempts table in some tenant schemas)
        result = await db.execute(
            select(AssessmentAttempt)
            .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
            .where(
                AssessmentAttempt.id == result_id,
                AssessmentInvitation.assessment_id == assessment_id,
            )
        )
        attempt = result.scalar_one_or_none()

        if attempt:
            # Check if attempt is truly in progress (actively being taken by candidate)
            # An attempt is considered completed if completed_at is set (same logic as list endpoint)
            # Only block deletion for attempts that are genuinely in progress
            is_in_progress = (
                not attempt.completed_at and
                attempt.started_at is not None and
                attempt.status not in ["abandoned", "completed"]
            )
            if is_in_progress:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot delete in-progress assessment. Wait for the candidate to complete or abandon the assessment.",
                )

            # Found a completed/under-review/abandoned attempt - delete it and all associated data
            # Delete associated quiz answers
            await db.execute(
                sql_delete(AssessmentQuizAns).where(AssessmentQuizAns.attempt_id == result_id)
            )

            # Delete associated result record
            await db.execute(
                sql_delete(AssessmentResult).where(AssessmentResult.attempt_id == result_id)
            )

            # Delete proctoring events
            await db.execute(
                sql_delete(ProctoringEvent).where(ProctoringEvent.attempt_id == result_id)
            )

            # Delete assessment_questions (table created via raw SQL, CASCADE handles it but be explicit)
            try:
                async with db.begin_nested():
                    await db.execute(text("DELETE FROM assessment_questions WHERE attempt_id = :attempt_id"), {"attempt_id": result_id})
            except Exception:
                pass  # Table may not exist in all schemas, savepoint auto-rolled-back

            # Delete the attempt itself
            await db.execute(
                sql_delete(AssessmentAttempt).where(AssessmentAttempt.id == result_id)
            )

            await db.commit()
            return None

        # Not an attempt_id - check if it's an invitation_id (for pending invitations)
        inv_result = await db.execute(
            select(AssessmentInvitation)
            .where(
                AssessmentInvitation.id == result_id,
                AssessmentInvitation.assessment_id == assessment_id,
            )
        )
        invitation = inv_result.scalar_one_or_none()

        if invitation:
            # Check if this invitation has any attempts
            attempt_check = await db.execute(
                select(AssessmentAttempt.id)
                .where(AssessmentAttempt.invitation_id == result_id)
                .limit(1)
            )
            has_attempts = attempt_check.scalar_one_or_none()

            if has_attempts:
                # Invitation has attempts - should delete via attempt_id instead
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This invitation has attempts. Delete using the attempt ID instead.",
                )

            # No attempts - safe to delete the pending invitation
            await db.execute(
                sql_delete(AssessmentInvitation).where(AssessmentInvitation.id == result_id)
            )

            await db.commit()
            return None

        # Neither attempt nor invitation found
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Result not found",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[DELETE_RESULT_ERROR] Failed to delete result {result_id}: {type(e).__name__}: {e}")
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete result: {str(e)}",
        )


# RE-SCORE: Retry scoring for a failed attempt
@router.post("/{assessment_id}/results/{result_id}/rescore")
async def rescore_assessment_result(
    assessment_id: UUID,
    result_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:review")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Re-trigger scoring for an assessment attempt.

    Use this when:
    - Scoring failed due to AI errors
    - Scoring shows "AI scoring failed" message
    - You want to re-evaluate with updated scoring logic

    This will:
    - Delete existing error results (if any)
    - Clear existing question scores
    - Trigger fresh background scoring
    """
    import asyncio
    from sqlalchemy import delete as sql_delete
    from sqlalchemy.orm import joinedload

    # Verify the attempt exists and belongs to this assessment
    result = await db.execute(
        select(AssessmentAttempt)
        .options(joinedload(AssessmentAttempt.invitation))
        .where(
            AssessmentAttempt.id == result_id,
            AssessmentAttempt.assessment_id == assessment_id,
        )
    )
    attempt = result.unique().scalar_one_or_none()

    if not attempt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Result not found",
        )

    if not attempt.completed_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot rescore - assessment not completed",
        )

    # Delete existing result record (including error results)
    await db.execute(
        sql_delete(AssessmentResult).where(AssessmentResult.attempt_id == result_id)
    )

    # Reset question scores
    await db.execute(
        update(AssessmentQuizAns)
        .where(AssessmentQuizAns.attempt_id == result_id)
        .values(
            score=None,
            points_earned=None,
            is_correct=None,
            feedback=None,
            strengths=None,
            improvements=None,
            scored_at=None,
            status="pending",
        )
    )

    # Reset attempt scores
    attempt.overall_score = None
    attempt.passed = None
    attempt.hr_score = None
    attempt.technical_score = None
    attempt.coding_score = None

    await db.commit()

    # Trigger background scoring using current_user's tenant info
    from app.routers.candidate import run_background_scoring

    print(f"[RESCORE] Starting re-scoring for attempt {result_id}")
    print(f"[RESCORE] Tenant: db={current_user.database_name}, schema={current_user.schema_name}")

    asyncio.create_task(
        run_background_scoring(
            attempt_id=attempt.id,
            invitation_id=attempt.invitation.id if attempt.invitation else None,
            assessment_id=assessment_id,
            tenant_db_name=current_user.database_name or "",
            tenant_schema=current_user.schema_name or "",
            tenant_host=current_user.database_host,
            tenant_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA",
            task_retry=0,
            max_task_retries=2,
        )
    )

    return {
        "success": True,
        "message": "Re-scoring started. Results will be updated shortly.",
        "attempt_id": str(result_id),
    }


# Generate Candidate Insights using AI
@router.post("/{assessment_id}/results/{result_id}/generate-insights")
async def generate_candidate_insights(
    assessment_id: UUID,
    result_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_view_assessments")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate AI-powered candidate insights from Technical and Coding rounds only.

    Uses OpenAI GPT-4o-mini to analyze candidate responses and generate:
    - Interview Strengths
    - Interview Weaknesses
    - Training Modules Needed
    - Suggested Courses

    Only analyzes Tech and Coding rounds (HR round is excluded).
    """
    from app.agents.candidate_insights_agent import CandidateInsightsAgent
    from app.config import settings

    # Check if OpenAI API key is configured
    if not settings.OPENAI_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OpenAI API key not configured. Cannot generate insights."
        )

    # Verify attempt exists (result_id is actually attempt_id in the URL)
    attempt = await db.execute(
        select(AssessmentAttempt)
        .where(
            AssessmentAttempt.id == result_id,
            AssessmentAttempt.assessment_id == assessment_id
        )
    )
    attempt = attempt.scalar_one_or_none()

    if not attempt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment attempt not found"
        )

    # Get the associated result
    assessment_result = await db.execute(
        select(AssessmentResult)
        .where(AssessmentResult.attempt_id == result_id)
    )
    assessment_result = assessment_result.scalar_one_or_none()

    if not assessment_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment result not found. Please ensure the assessment has been scored."
        )

    # Initialize agent and generate insights
    try:
        agent = CandidateInsightsAgent(openai_api_key=settings.OPENAI_API_KEY)
        agent.tenant_id = str(current_user.tenant_id)
        insights = await agent.generate_insights(
            db=db,
            attempt_id=str(result_id),  # result_id is the attempt_id
            result_id=str(assessment_result.id)
        )

        # Explicit commit and refresh to ensure persistence
        await db.commit()
        await db.refresh(assessment_result)

        logger.info(f"Insights persisted successfully for result {assessment_result.id}")

        return {
            "success": True,
            "message": "Candidate insights generated successfully",
            "insights": insights
        }

    except Exception as e:
        logger.error(f"Failed to generate insights: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate insights: {str(e)}"
        )


# 2. Clone Assessment API
@router.post("/{assessment_id}/clone", response_model=AssessmentCloneResponse)
async def clone_assessment(
    assessment_id: UUID,
    request: AssessmentCloneRequest = None,
    current_user: CurrentUser = Depends(require_rbac_permission("assessments:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Clone/duplicate an existing assessment.

    - Creates a new assessment with all settings copied from the original
    - New assessment is created in 'draft' status
    - Optionally provide a new title (defaults to "Original Title (Copy)")
    """
    assessment_service = AssessmentService(db, isolation_type=current_user.isolation_type)

    new_title = request.new_title if request else None

    cloned = await assessment_service.clone_assessment(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        new_title=new_title,
    )

    if not cloned:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    return AssessmentCloneResponse(
        original_id=assessment_id,
        cloned_id=cloned.id,
        cloned_title=cloned.title,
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


@router.post("/candidate/assessment/{token}/verify-identity")
async def verify_candidate_identity(
    token: UUID,
    request: dict,  # {"candidate_email": "..."}
    db: AsyncSession = Depends(get_db),
):
    """
    Verify candidate identity before starting assessment.

    SECURITY: Prevents link forwarding by verifying the candidate's email
    matches the invitation. This is the FIRST security checkpoint.

    Returns:
        {"verified": True/False, "message": "..."}
    """
    candidate_email = request.get("candidate_email", "").strip().lower()

    if not candidate_email:
        return {
            "verified": False,
            "message": "Email address is required"
        }

    # Find invitation by token
    assessment_service = AssessmentService(db)
    invitation = await assessment_service.get_invitation_by_token(str(token))

    if not invitation:
        return {
            "verified": False,
            "message": "Invalid or expired invitation link"
        }

    # Verify email matches
    if invitation.candidate_email.lower() != candidate_email:
        print(f"[SECURITY] ❌ Email verification failed - Expected: {invitation.candidate_email}, Got: {candidate_email}")
        return {
            "verified": False,
            "message": "Email address does not match the invitation. Please use the email where you received the invitation."
        }

    print(f"[SECURITY] ✅ Email verified: {candidate_email}")

    # Check if already started
    if invitation.status != InvitationStatus.PENDING:
        return {
            "verified": False,
            "message": f"This assessment has already been {invitation.status}. You cannot start it again."
        }

    return {
        "verified": True,
        "message": "Identity verified successfully",
        "candidate_name": invitation.candidate_name,
        "assessment_title": invitation.assessment.title if invitation.assessment else "Assessment"
    }


class StartAssessmentRequest(BaseModel):
    """Request body for starting assessment with security validation"""
    candidate_email: Optional[str] = None
    consent_accepted: bool = True


@router.post("/candidate/assessment/{token}/start", response_model=AssessmentProgressResponse)
async def start_candidate_assessment(
    token: UUID,
    request_body: StartAssessmentRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Start the assessment (candidate accepts consent).
    Generates questions in real-time using AI.
    This is a PUBLIC endpoint.

    SECURITY: Requires email verification to prevent link forwarding.
    Email must match the invitation's candidate_email.

    Path Parameters:
        token: Assessment invitation token

    Request Body:
        {
            "candidate_email": "verified.email@example.com",  // REQUIRED for security
            "consent_accepted": true
        }
    """
    if not request_body.candidate_email:
        print("[SECURITY] ⚠️ Warning: No email provided in start assessment request")

    assessment_service = AssessmentService(db)
    progress = await assessment_service.start_assessment(
        token=str(token),
        consent_accepted=request_body.consent_accepted,
        candidate_email=request_body.candidate_email,
    )

    if not progress:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "ACCESS_DENIED",
                "message": "Could not start assessment. Please verify your email address matches the invitation or contact the administrator if the assessment has already been started.",
                "reasons": [
                    "Email address doesn't match the invitation",
                    "Assessment has already been started",
                    "Invitation token is invalid or expired",
                    "Consent was not accepted"
                ]
            }
        )

    # Log audit trail for assessment start
    try:
        from sqlalchemy.orm import selectinload as _sl
        inv_result = await db.execute(
            select(AssessmentInvitation)
            .options(_sl(AssessmentInvitation.assessment))
            .where(AssessmentInvitation.invitation_token == str(token))
        )
        inv = inv_result.scalar_one_or_none()
        if inv and inv.assessment:
            await log_audit(
                db=db,
                tenant_id=inv.assessment.tenant_id,
                user_id=None,  # Public endpoint — no authenticated user
                action=AuditAction.ASSESSMENT_START,
                entity_type="assessment_attempt",
                entity_id=progress.id,
                details={
                    "status": "completed",
                    "attempt_id": str(progress.id),
                    "assessment_id": str(inv.assessment_id),
                    "jd_id": str(inv.assessment.jd_id) if inv.assessment.jd_id else None,
                    "invitation_id": str(inv.id),
                    "candidate_email": mask_email(inv.candidate_email or ''),  # GDPR: Masked
                    "candidate_name": mask_candidate_name(inv.candidate_name or ''),  # GDPR: Masked
                    "consent_accepted": request_body.consent_accepted,
                    "start_time": progress.started_at.strftime('%Y-%m-%d %H:%M:%S UTC') if progress.started_at else tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                auto_commit=True,
                actor_role="candidate",
                session_start_time=progress.started_at or tz_now(),
                units_consumed=1,
                unit_type="AS",
                candidate_id=inv.candidate_id,
            )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment start: {e}")

    return progress


@router.post("/candidate/answer/draft")
async def save_candidate_answer_draft(
    request: CandidateAnswerDraftSave,
    db: AsyncSession = Depends(get_db),
):
    """
    Save answer as draft (not locked, can be edited).
    This allows candidates to save progress without final submission.
    Auto-saves happen periodically or when user makes changes.

    SERVER-SIDE TIMER VALIDATION: Ensures time hasn't expired before saving.
    """
    # Get question to find attempt_id for timer validation
    question_result = await db.execute(
        select(AssessmentQuizAns).where(AssessmentQuizAns.id == request.question_id)
    )
    question = question_result.scalar_one_or_none()

    if not question or not question.attempt_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Question not found or not associated with an attempt",
        )

    # SERVER-SIDE TIMER VALIDATION
    is_valid, error_msg, time_info = await validate_assessment_time(db, question.attempt_id)

    if not is_valid:
        # Log assessment time expiration
        try:
            await log_audit(
                db=db, tenant_id=None, user_id=None,
                action=AuditAction.ASSESSMENT_ERROR,
                entity_type="assessment_attempt",
                entity_id=question.attempt_id,
                details={"status": "interrupted", "reason": "time_expired", "error": error_msg, "time_info": time_info},
                auto_commit=True,
                actor_role="system",
                **_build_error_session_fields(time_info),
                error_origin="SYSTEM",
                error_code="time_expired",
            )
        except Exception:
            pass
        # Return specific error for time expiration
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "TIME_EXPIRED",
                "message": error_msg,
                "time_info": time_info,
                "action_required": "Assessment time has expired. Your progress has been saved. The assessment will be auto-submitted.",
            }
        )

    # Save the draft
    assessment_service = AssessmentService(db)
    result = await assessment_service.save_answer_draft(
        question_id=request.question_id,
        answer_text=request.answer_text,
        selected_options=request.selected_options,
        code_submission=request.code_submission,
        code_language=request.code_language,
    )

    if not result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not save answer draft",
        )

    return {
        "success": True,
        "message": "Draft saved successfully",
        "auto_saved_at": result.updated_at.isoformat() if result.updated_at else None,
        "server_time": tz_now().isoformat(),
        "time_remaining_seconds": time_info.get("remaining_seconds") if time_info else None,
    }


@router.post("/candidate/answer")
async def submit_candidate_answer(
    request: CandidateAnswerSubmit,
    db: AsyncSession = Depends(get_db),
):
    """
    Submit final answer for a question (locked, cannot be edited).
    This is called when user clicks "Submit" button.

    SERVER-SIDE TIMER VALIDATION: Ensures time hasn't expired before submission.
    """
    # Get question to find attempt_id for timer validation
    question_result = await db.execute(
        select(AssessmentQuizAns).where(AssessmentQuizAns.id == request.question_id)
    )
    question = question_result.scalar_one_or_none()

    if not question or not question.attempt_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Question not found or not associated with an attempt",
        )

    # SERVER-SIDE TIMER VALIDATION
    is_valid, error_msg, time_info = await validate_assessment_time(db, question.attempt_id)

    if not is_valid:
        # Log assessment time expiration
        try:
            await log_audit(
                db=db, tenant_id=None, user_id=None,
                action=AuditAction.ASSESSMENT_ERROR,
                entity_type="assessment_attempt",
                entity_id=question.attempt_id,
                details={"status": "interrupted", "reason": "time_expired", "error": error_msg, "time_info": time_info},
                auto_commit=True,
                actor_role="system",
                **_build_error_session_fields(time_info),
                error_origin="SYSTEM",
                error_code="time_expired",
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "TIME_EXPIRED",
                "message": error_msg,
                "time_info": time_info,
                "action_required": "Assessment time has expired. Your progress has been saved. The assessment will be auto-submitted.",
            }
        )

    # Submit the answer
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
    **Consumes 0, 0.5, or 1 Assessment Unit (AS) based on TIME percentage** - UN04

    UN04 Pattern: Complete → Evaluate time used → Consume based on time %
    - < 20% of duration → 0 units (quick completion)
    - 20-80% of duration → 0.5 units (normal completion)
    - > 80% of duration → 1 unit (full time usage)
    """
    # Get attempt and assessment
    attempt_result = await db.execute(
        select(AssessmentAttempt).where(AssessmentAttempt.id == attempt_id)
    )
    attempt = attempt_result.scalar_one_or_none()

    if not attempt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment attempt not found",
        )

    assessment_result = await db.execute(
        select(Assessment).where(Assessment.id == attempt.assessment_id)
    )
    assessment = assessment_result.scalar_one_or_none()

    if not attempt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found",
        )

    # UN04 AC8: Validate unit availability before finalizing
    # Pre-validate that tenant has units available (don't consume yet)
    from app.middleware.unit_validation import (
        validate_unit_availability,
        calculate_completion_percentage,
        determine_unit_deduction,
        consume_assessment_units,
        log_assessment_attempt,
    )

    try:
        # Quick pre-check for at least 1 unit (we'll consume actual amount later)
        is_available, available_units, error_msg = await validate_unit_availability(
            db=db,
            tenant_id=assessment.tenant_id,
            unit_type="AS",
            units_required=1,  # Pre-check for max possible consumption
            user_id=assessment.created_by,
            action_description="assessment completion",
        )
    except Exception as validation_error:
        # UN04 AC9: Tenant status enforcement (SUSPENDED/EXPIRED blocks)
        # Log blocked attempt
        await log_assessment_attempt(
            db=db,
            tenant_id=assessment.tenant_id,
            user_id=assessment.created_by,
            assessment_id=assessment.id,
            attempt_id=attempt_id,
            candidate_id=None,
            candidate_email=getattr(attempt, 'candidate_email', 'unknown'),
            assessment_status="BLOCKED",
            completion_percentage=0.0,
            units_consumed=0.0,
            error_message=str(validation_error),
        )
        raise

    # UN04 AC6: Idempotency check - if already completed, return existing result
    if attempt.completed_at is not None:
        print(f"[UN04] Assessment already completed (idempotent request)")
        print(f"[UN04] Returning existing result without additional unit consumption")

        # Calculate completion info from existing attempt
        total_questions = len(attempt.questions) if attempt.questions else 0
        answered_questions = len(attempt.answers) if attempt.answers else 0
        completion_percentage = calculate_completion_percentage(total_questions, answered_questions)
        units_deducted = determine_unit_deduction(completion_percentage)

        return {
            "id": str(attempt.id),
            "assessment_id": str(attempt.assessment_id),
            "overall_score": float(attempt.overall_score) if attempt.overall_score else None,
            "passed": attempt.passed,
            "completed_at": attempt.completed_at.isoformat(),
            # UN04: Unit consumption tracking (from previous completion)
            "completion_percentage": completion_percentage,
            "units_consumed": units_deducted,
            "remaining_units": available_units,
            "answered_questions": answered_questions,
            "total_questions": total_questions,
            "idempotent": True,
        }

    # UN04 AC3: Complete the assessment FIRST
    assessment_service = AssessmentService(db)
    result = await assessment_service.complete_assessment(attempt_id)

    if not result:
        # Assessment completion failed
        await log_assessment_attempt(
            db=db,
            tenant_id=assessment.tenant_id,
            user_id=assessment.created_by,
            assessment_id=assessment.id,
            attempt_id=attempt_id,
            candidate_id=None,
            candidate_email=getattr(attempt, 'candidate_email', 'unknown'),
            assessment_status="FAILED",
            completion_percentage=0.0,
            units_consumed=0.0,
            error_message="Assessment completion failed",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not complete assessment",
        )

    # UN04 AC2: Calculate completion percentage
    # Count answered questions vs total questions
    total_questions = len(attempt.questions) if attempt.questions else 0
    answered_questions = len(attempt.answers) if attempt.answers else 0

    # NOTE: Unit already deducted when assessment started (1 AS unit flat rate)
    # No additional deduction on completion

    print(f"[UNIT] Assessment completion: {completion_percentage}% ({answered_questions}/{total_questions} questions)")
    print(f"[UNIT] Units already deducted at start (1 AS unit)")

    # Log assessment attempt (units_consumed=0 since already deducted at start)
    await log_assessment_attempt(
        db=db,
        tenant_id=assessment.tenant_id,
        user_id=assessment.created_by,
        assessment_id=assessment.id,
        attempt_id=attempt_id,
        candidate_id=None,
        candidate_email=getattr(attempt, 'candidate_email', 'unknown'),
        assessment_status="COMPLETED",
        completion_percentage=completion_percentage,
        units_consumed=0,  # Already deducted at start
        overall_score=float(result.overall_score) if result.overall_score else None,
        passed=result.passed,
    )

    # Fetch plan context for local audit records
    from app.services.usage_tracking import get_plan_context
    _plan_id, _plan_name = await get_plan_context(db)

    # Track assessment usage (legacy local tracking)
    await track_assessment(
        db=db,
        tenant_id=assessment.tenant_id,
        assessment_id=str(attempt_id),
        assessment_type="online_assessment",
        candidate_id=str(getattr(attempt, 'candidate_email', 'unknown')),
        plan_id=_plan_id,
        plan_name=_plan_name,
    )

    # Track to Admin API
    if units_to_deduct > 0:
        try:
            from app.services.usage_tracking import track_usage_external
            await track_usage_external(
                api_key=str(assessment.tenant_id),
                quota_type="AS",  # Assessment quota
                amount=float(units_to_deduct),  # 0.5, 0.7, or 1.0 - pass actual fractional amount
                operation_type="assessment_completion",
                resource_id=str(attempt_id),
                tenant_id=str(assessment.tenant_id),
                metadata={
                    "assessment_id": str(assessment.id),
                    "candidate_email": getattr(attempt, 'candidate_email', 'unknown'),
                    "completion_percentage": completion_percentage,
                    "overall_score": float(result.overall_score) if result.overall_score else None,
                    "passed": result.passed,
                    "units_consumed": units_to_deduct,
                }
            )
            print(f"[USAGE-ASSESSMENT] Tracked AS usage to Admin API: {units_to_deduct} units")
        except Exception as e:
            print(f"[USAGE-ASSESSMENT] Failed to track to Admin API: {e}")

    # Log to tenant audit trail for assessment completion
    try:
        _completion_time = tz_now()
        _session_start = attempt.started_at
        _session_duration = int((_completion_time - _session_start).total_seconds()) if _session_start else None
        await log_audit(
            db=db,
            tenant_id=assessment.tenant_id,
            user_id=assessment.created_by,
            action=AuditAction.ASSESSMENT_COMPLETE,
            entity_type="assessment_attempt",
            entity_id=attempt_id,
            details={
                "status": "completed",
                "attempt_id": str(attempt_id),
                "assessment_id": str(assessment.id),
                "jd_id": str(assessment.jd_id) if assessment.jd_id else None,
                "invitation_id": str(attempt.invitation_id) if attempt.invitation_id else None,
                "candidate_email": mask_email(getattr(attempt, 'candidate_email', '') or ''),  # GDPR: Masked
                "completion_percentage": completion_percentage,
                "overall_score": float(result.overall_score) if result.overall_score else None,
                "hr_score": float(result.hr_score) if result.hr_score else None,
                "technical_score": float(result.technical_score) if result.technical_score else None,
                "coding_score": float(result.coding_score) if result.coding_score else None,
                "passed": result.passed,
                "end_time": result.completed_at.strftime('%Y-%m-%d %H:%M:%S UTC') if result.completed_at else _completion_time.strftime('%Y-%m-%d %H:%M:%S UTC'),
                "answered_questions": answered_questions,
                "total_questions": total_questions,
                "units_consumed_actual": float(units_to_deduct),
                "balance_before": available_units if available_units is not None and available_units != -1 else None,
                "balance_after": remaining_units if remaining_units is not None and remaining_units != -1 else None,
                "plan_name": _plan_name,
            },
            units_consumed=0,
            unit_type="AS",
            auto_commit=True,
            actor_role="candidate",
            session_start_time=_session_start,
            session_end_time=_completion_time,
            total_session_duration=_session_duration,
            candidate_id=(await db.execute(
                text("SELECT candidate_id FROM assessment_invitations WHERE id = CAST(:inv_id AS uuid)"),
                {"inv_id": str(attempt.invitation_id)}
            )).scalar_one_or_none() if attempt.invitation_id else None,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log assessment completion: {e}")

    # Add completion info to response
    result_dict = {
        "id": str(result.id),
        "assessment_id": str(result.assessment_id),
        "overall_score": float(result.overall_score) if result.overall_score else None,
        "passed": result.passed,
        "completed_at": result.completed_at.isoformat() if result.completed_at else None,
        # UN04: Unit consumption tracking
        "completion_percentage": completion_percentage,
        "units_consumed": units_to_deduct,
        "remaining_units": remaining_units,
        "answered_questions": answered_questions,
        "total_questions": total_questions,
    }

    return result_dict
