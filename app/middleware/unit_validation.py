"""
UN02: Unit Availability Validation Middleware
Pre-action validation decorator and helpers for unit-consuming operations
"""
from functools import wraps
from typing import Callable, Optional
from uuid import UUID, uuid4
from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.unit_pool import UnitPoolService
from app.models.unit_pool import UnitType
from app.utils.privacy import mask_email


class UnitValidationError(HTTPException):
    """
    Exception raised when unit validation fails
    UN02: Provides clear user-facing messages
    """
    def __init__(
        self,
        unit_type: str,
        available: int,
        required: int = 1,
        reason: str = "INSUFFICIENT_UNITS",
        tenant_status: Optional[str] = None,
    ):
        unit_names = {
            "RS": "Resume Scoring",
            "AS": "Assessment",
            "AIU": "AI Interview",
        }
        unit_name = unit_names.get(unit_type, unit_type)

        if reason == "TENANT_SUSPENDED":
            message = "Your organization's account is suspended. Unit-consuming operations are blocked."
            action = "Contact support to resolve the suspension."
            error_code = "TENANT_SUSPENDED"
        elif reason == "TENANT_EXPIRED":
            message = "Your organization's subscription has expired. Please renew to continue."
            action = "Contact your Tenant Admin to renew your subscription."
            error_code = "TENANT_EXPIRED"
        else:  # INSUFFICIENT_UNITS
            message = f"You have run out of {unit_name} credits. Please contact your administrator to add more credits."
            action = "Contact your Tenant Admin to add more units or upgrade your plan."
            error_code = "INSUFFICIENT_UNITS"

        # Format response for frontend compatibility - message at top level
        detail = {
            "error": error_code,
            "code": error_code,
            "message": message,
            "user_message": message,  # Alternative key for frontend
            "unit_type": unit_type,
            "unit_name": unit_name,
            "available_units": available,
            "required_units": required,
            "shortfall": max(0, required - available),
            "tenant_status": tenant_status,
            "action_required": action,
        }

        super().__init__(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=detail,
        )


async def validate_unit_availability(
    db: AsyncSession,
    tenant_id: UUID,
    unit_type: str,
    units_required: int = 1,
    user_id: Optional[UUID] = None,
    action_description: str = "operation",
) -> tuple[bool, int, Optional[str]]:
    """
    UN02: Pre-action validation - Check unit availability before proceeding

    Args:
        db: Database session
        tenant_id: Tenant UUID
        unit_type: RS, AS, or AIU
        units_required: Number of units needed
        user_id: User attempting the action (for audit logging)
        action_description: Description of action for audit log

    Returns:
        Tuple of (is_available, available_units, error_message)

    Raises:
        UnitValidationError: If validation fails
    """
    # Use external Admin API for quota check (primary source of truth)
    from app.services.usage_tracking import check_quota_external

    quota_result = await check_quota_external(
        tenant_id=str(tenant_id),
        quota_type=unit_type,
        amount=units_required,
    )

    # Check if quota is available from external API
    available = quota_result.get("allowed", False) or quota_result.get("available", False)
    units = quota_result.get("remaining", 0) or quota_result.get("total_remaining", 0)

    # Handle unlimited quota (-1)
    if units == -1:
        return True, units, None

    if not available:
        # Determine the reason for failure from quota result
        error_type = quota_result.get("error", "")
        message = quota_result.get("message", "")

        if "suspended" in (message or "").lower() or "SUSPENDED" in error_type:
            raise UnitValidationError(
                unit_type=unit_type,
                available=units,
                required=units_required,
                reason="TENANT_SUSPENDED",
            )
        elif "expired" in (message or "").lower() or "EXPIRED" in error_type:
            raise UnitValidationError(
                unit_type=unit_type,
                available=units,
                required=units_required,
                reason="TENANT_EXPIRED",
            )
        else:
            # Insufficient units
            raise UnitValidationError(
                unit_type=unit_type,
                available=units,
                required=units_required,
                reason="INSUFFICIENT_UNITS",
            )

    return True, units, None


async def validate_and_consume_units(
    db: AsyncSession,
    tenant_id: UUID,
    unit_type: str,
    user_id: UUID,
    units: int = 1,
    user_email: Optional[str] = None,
    user_name: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    job_description_id: Optional[UUID] = None,
    candidate_id: Optional[UUID] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    request_id: Optional[str] = None,
    team_id: Optional[UUID] = None,
    team_name: Optional[str] = None,
    plan_id: Optional[int] = None,
    plan_name: Optional[str] = None,
) -> tuple[bool, int]:
    """
    UN02: Atomic validation and consumption
    Validates availability and consumes units in a single transaction

    Returns:
        Tuple of (success, remaining_units)

    Raises:
        UnitValidationError: If validation/consumption fails
    """
    service = UnitPoolService(db)

    # UN02 AC5: Atomic validation & deduction with row locking
    # Note: team_id/team_name must be passed by the caller (looked up from tenant DB)
    success, remaining, error_msg = await service.consume_units(
        tenant_id=tenant_id,
        unit_type=unit_type,
        units=units,
        user_id=user_id,
        user_email=user_email,
        user_name=user_name,
        team_id=team_id,
        team_name=team_name,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_name=entity_name,
        job_description_id=job_description_id,
        candidate_id=candidate_id,
        ip_address=ip_address,
        user_agent=user_agent,
        request_id=request_id,
        plan_id=plan_id,
        plan_name=plan_name,
    )

    if not success:
        # Determine failure reason from error message
        if error_msg and "suspended" in error_msg.lower():
            raise UnitValidationError(
                unit_type=unit_type,
                available=remaining,
                required=units,
                reason="TENANT_SUSPENDED",
            )
        elif error_msg and "expired" in error_msg.lower():
            raise UnitValidationError(
                unit_type=unit_type,
                available=remaining,
                required=units,
                reason="TENANT_EXPIRED",
            )
        else:
            raise UnitValidationError(
                unit_type=unit_type,
                available=remaining,
                required=units,
                reason="INSUFFICIENT_UNITS",
            )

    return success, remaining


async def consume_unit_on_success(
    db: AsyncSession,
    tenant_id: UUID,
    unit_type: str,
    user_id: UUID,
    units: int = 1,
    user_email: Optional[str] = None,
    user_name: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    job_description_id: Optional[UUID] = None,
    candidate_id: Optional[UUID] = None,
    scoring_status: str = "SUCCESS",
    score_id: Optional[UUID] = None,
    overall_score: Optional[float] = None,
    team_id: Optional[UUID] = None,
    team_name: Optional[str] = None,
    plan_id: Optional[int] = None,
    plan_name: Optional[str] = None,
    tenant_db: Optional[AsyncSession] = None,
) -> tuple[bool, int]:
    """
    UN03: Consume units ONLY on successful operation completion

    This function should be called AFTER the operation (e.g., scoring) completes successfully.
    Unlike UN02's validate_and_consume_units which consumes upfront,
    this only consumes after confirming success.

    Key Differences from UN02:
    - UN02: Pre-consume → Execute → Refund on failure
    - UN03: Validate → Execute → Consume only on success (no refund needed)

    Args:
        db: Database session
        tenant_id: Tenant UUID
        unit_type: RS, AS, or AIU
        user_id: User who performed the operation
        units: Number of units to consume (default 1)
        user_email: User email for audit
        user_name: User name for audit
        entity_type: Type of entity (e.g., "resume_score")
        entity_id: Entity UUID (e.g., resume_id)
        entity_name: Human-readable entity name
        job_description_id: Optional JD UUID for resume scoring
        candidate_id: Optional candidate UUID
        scoring_status: Status of the scoring operation ("SUCCESS" or "FAILED")
        score_id: ID of the created score record
        overall_score: Overall score value for audit

    Returns:
        Tuple of (success, remaining_units)

    Raises:
        UnitValidationError: Should not raise since operation already succeeded
                             Logs error but doesn't block if consumption fails
    """
    service = UnitPoolService(db)

    try:
        # UN03 AC4: Atomic deduction - consume unit after successful operation
        # Note: team_id/team_name must be passed by the caller (looked up from tenant DB)
        success, remaining, error_msg = await service.consume_units(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units=units,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            team_id=team_id,
            team_name=team_name,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_name=entity_name,
            job_description_id=job_description_id,
            candidate_id=candidate_id,
            plan_id=plan_id,
            plan_name=plan_name,
        )

        if not success:
            # Log error but don't fail the request since operation already succeeded
            print(f"[UN03 WARNING] Failed to consume unit after successful operation: {error_msg}")
            print(f"[UN03 WARNING] Tenant: {tenant_id}, Unit Type: {unit_type}, Entity: {entity_id}")
            # Return False to indicate consumption failed, but don't raise exception
            return False, remaining

        # UN03 AC6: Audit logging for successful consumption
        print(f"[UN03] Unit consumed successfully: {unit_type} - Remaining: {remaining}")
        print(f"[UN03] Tenant: {tenant_id}, User: {user_id}, Entity: {entity_type}/{entity_id}")
        print(f"[UN03] Score ID: {score_id}, Overall Score: {overall_score}, Status: {scoring_status}")

        # Mirror to tenant UnitConsumptionLog so usage-history page shows consumption
        if tenant_db is not None:
            try:
                from app.services.unit_pool import UnitPoolService as _UPS
                _pool = _UPS(tenant_db)
                await _pool._log_consumption(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    units_consumed=units,
                    status="SUCCESS",
                    user_id=user_id,
                    user_email=user_email,
                    user_name=user_name,
                    team_id=team_id,
                    team_name=team_name,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    entity_name=entity_name,
                    job_description_id=job_description_id,
                    candidate_id=candidate_id,
                    plan_id=plan_id,
                    plan_name=plan_name,
                )
            except Exception as _log_err:
                print(f"[UN03 WARNING] Failed to mirror {unit_type} consumption to tenant log: {_log_err}")

        return True, remaining

    except Exception as e:
        # Log error but don't fail the request since scoring already succeeded
        print(f"[UN03 ERROR] Exception during unit consumption: {str(e)}")
        print(f"[UN03 ERROR] Tenant: {tenant_id}, Unit Type: {unit_type}, Entity: {entity_id}")
        return False, 0


async def log_scoring_attempt(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    resume_id: UUID,
    jd_id: UUID,
    scoring_status: str,
    unit_consumed: bool,
    error_message: Optional[str] = None,
    score_id: Optional[UUID] = None,
    overall_score: Optional[float] = None,
    audit_log_id: Optional[UUID] = None,
    match_result: Optional[str] = None,
    resume_version: Optional[str] = None,
) -> Optional[UUID]:
    """
    UN03 AC6: Audit logging for all resume scoring attempts

    Logs every scoring attempt with:
    - Tenant ID
    - User ID
    - Resume ID
    - JD ID
    - Match Result (High/Medium/Low Match)
    - Score % (overall_score)
    - Resume Version
    - Scoring status (SUCCESS / FAILED)
    - RS unit deducted (Yes / No)
    - Timestamp (auto-added by database)
    - Failure reason (if any)
    - Audit Log ID (Feature-Level Unit Deduction Recording)

    Args:
        db: Database session
        tenant_id: Tenant UUID
        user_id: User UUID
        resume_id: Resume UUID
        jd_id: Job Description UUID
        scoring_status: "SUCCESS" or "FAILED" or "BLOCKED"
        unit_consumed: True if RS unit was consumed, False otherwise
        error_message: Optional error message if failed
        score_id: Optional score record ID
        overall_score: Optional overall score value
        audit_log_id: Optional audit log entry ID for linkage
        match_result: Optional match result (High Match/Medium Match/Low Match)
        resume_version: Optional resume version identifier

    Returns:
        The consumption log ID for audit association, or None if logging failed
    """
    try:
        from datetime import datetime
        from sqlalchemy import text
        import uuid

        consumption_log_id = uuid.uuid4()

        # Insert audit log entry with all fields including match_result and resume_version
        await db.execute(
            text("""
                INSERT INTO unit_consumption_logs (
                    id, tenant_id, unit_type, units_consumed, status,
                    user_id, entity_type, entity_id, entity_name,
                    job_description_id,
                    failure_reason, overall_score, audit_log_id,
                    match_result, resume_version, created_at
                ) VALUES (
                    :id, :tenant_id, 'RS', :units_consumed, :status,
                    :user_id, 'resume_scoring', :entity_id, :entity_name,
                    :job_description_id,
                    :failure_reason, :overall_score, :audit_log_id,
                    :match_result, :resume_version, :created_at
                )
            """),
            {
                "id": consumption_log_id,
                "tenant_id": tenant_id,
                "units_consumed": 1 if unit_consumed else 0,
                "status": scoring_status,
                "user_id": user_id,
                "entity_id": resume_id,
                "entity_name": f"Resume {resume_id}",
                "job_description_id": jd_id,
                "failure_reason": error_message,
                "overall_score": overall_score,
                "audit_log_id": audit_log_id,
                "match_result": match_result,
                "resume_version": resume_version,
                "created_at": tz_now(),
            }
        )
        await db.commit()

        print(f"[UN03 AUDIT] Logged scoring attempt: {scoring_status}, Unit consumed: {unit_consumed}, Score: {overall_score}, LogID: {consumption_log_id}")
        return consumption_log_id

    except Exception as e:
        print(f"[UN03 AUDIT ERROR] Failed to log scoring attempt: {str(e)}")
        # Don't fail the request if audit logging fails
        return None


# ==========================================
# FAILED & ABANDONED ACTION LOGGING
# ==========================================

async def log_abandoned_action(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    unit_type: str,
    entity_type: str,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    reason: Optional[str] = None,
    job_description_id: Optional[UUID] = None,
    candidate_id: Optional[UUID] = None,
) -> Optional[UUID]:
    """
    Failed & Abandoned Action Logging: Log abandoned actions with 0 units.

    Called when a user abandons an action mid-process (e.g., closes browser,
    navigates away, cancels operation).

    Args:
        db: Database session
        tenant_id: Tenant UUID
        user_id: User UUID
        unit_type: Unit type (RS, AS, AIU)
        entity_type: Entity type (resume_scoring, assessment_attempt, etc.)
        entity_id: Optional entity UUID
        entity_name: Optional entity name
        reason: Optional reason for abandonment
        job_description_id: Optional JD UUID (for RS)
        candidate_id: Optional candidate UUID (for AS)

    Returns:
        The consumption log ID, or None if logging failed
    """
    try:
        from datetime import datetime
        from sqlalchemy import text
        import uuid

        consumption_log_id = uuid.uuid4()

        await db.execute(
            text("""
                INSERT INTO unit_consumption_logs (
                    id, tenant_id, unit_type, units_consumed, status,
                    user_id, entity_type, entity_id, entity_name,
                    job_description_id, candidate_id,
                    failure_reason, created_at
                ) VALUES (
                    :id, :tenant_id, :unit_type, 0, 'ABANDONED',
                    :user_id, :entity_type, :entity_id, :entity_name,
                    :job_description_id, :candidate_id,
                    :failure_reason, :created_at
                )
            """),
            {
                "id": consumption_log_id,
                "tenant_id": tenant_id,
                "unit_type": unit_type,
                "user_id": user_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "entity_name": entity_name or f"{entity_type} {entity_id}",
                "job_description_id": job_description_id,
                "candidate_id": candidate_id,
                "failure_reason": reason or "User abandoned action",
                "created_at": tz_now(),
            }
        )
        await db.commit()

        print(f"[ABANDONED] Logged abandoned action: {unit_type}, Entity: {entity_type}, LogID: {consumption_log_id}")
        return consumption_log_id

    except Exception as e:
        print(f"[ABANDONED ERROR] Failed to log abandoned action: {str(e)}")
        return None


async def log_interrupted_action(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    unit_type: str,
    entity_type: str,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    reason: Optional[str] = None,
    job_description_id: Optional[UUID] = None,
    candidate_id: Optional[UUID] = None,
) -> Optional[UUID]:
    """
    Failed & Abandoned Action Logging: Log interrupted actions with 0 units.

    Called when an action is interrupted due to connection loss, session timeout,
    or system issues that prevent completion.

    Args:
        db: Database session
        tenant_id: Tenant UUID
        user_id: User UUID
        unit_type: Unit type (RS, AS, AIU)
        entity_type: Entity type (resume_scoring, assessment_attempt, etc.)
        entity_id: Optional entity UUID
        entity_name: Optional entity name
        reason: Optional reason for interruption
        job_description_id: Optional JD UUID (for RS)
        candidate_id: Optional candidate UUID (for AS)

    Returns:
        The consumption log ID, or None if logging failed
    """
    try:
        from datetime import datetime
        from sqlalchemy import text
        import uuid

        consumption_log_id = uuid.uuid4()

        await db.execute(
            text("""
                INSERT INTO unit_consumption_logs (
                    id, tenant_id, unit_type, units_consumed, status,
                    user_id, entity_type, entity_id, entity_name,
                    job_description_id, candidate_id,
                    failure_reason, created_at
                ) VALUES (
                    :id, :tenant_id, :unit_type, 0, 'INTERRUPTED',
                    :user_id, :entity_type, :entity_id, :entity_name,
                    :job_description_id, :candidate_id,
                    :failure_reason, :created_at
                )
            """),
            {
                "id": consumption_log_id,
                "tenant_id": tenant_id,
                "unit_type": unit_type,
                "user_id": user_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "entity_name": entity_name or f"{entity_type} {entity_id}",
                "job_description_id": job_description_id,
                "candidate_id": candidate_id,
                "failure_reason": reason or "Action interrupted",
                "created_at": tz_now(),
            }
        )
        await db.commit()

        print(f"[INTERRUPTED] Logged interrupted action: {unit_type}, Entity: {entity_type}, LogID: {consumption_log_id}")
        return consumption_log_id

    except Exception as e:
        print(f"[INTERRUPTED ERROR] Failed to log interrupted action: {str(e)}")
        return None


# ==========================================
# ASSESSMENT UNIT CONSUMPTION (SIMPLIFIED)
# ==========================================
# 1 Assessment = 1 AS Unit (deducted when assessment starts / first question shown)
# ==========================================

async def consume_assessment_units(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    assessment_id: UUID,
    attempt_id: UUID,
    candidate_id: Optional[UUID],
    candidate_email: str,
    team_id: Optional[UUID] = None,
    team_name: Optional[str] = None,
    tenant_db: Optional[AsyncSession] = None,
) -> tuple[bool, float]:
    """
    Consume 1 AS unit when assessment starts (first question shown).
    
    Simple flat-rate model: 1 assessment = 1 unit
    Deducted upfront when candidate starts the assessment.

    Args:
        db: Database session (landlord DB)
        tenant_id: Tenant UUID
        user_id: User who created the assessment (invitation created_by)
        assessment_id: Assessment UUID
        attempt_id: AssessmentAttempt UUID
        candidate_id: Candidate UUID (if available)
        candidate_email: Candidate email
        team_id: User's team ID for team-level usage tracking
        team_name: User's team name for team-level usage tracking

    Returns:
        (success, remaining_units)
    """
    # Assessment units are deducted exclusively via the external API (authoritative billing source).
    # The local pool is NOT used for AS units — external API is the single source of truth.
    try:
        from sqlalchemy import select
        from app.models.user import User
        from app.services.unit_pool import UnitPoolService
        from app.services.usage_tracking import track_usage_external, check_quota_external

        async def _mirror_local_consumption(remaining: float) -> None:
            if tenant_db is None:
                return
            try:
                user_email = None
                user_name = None
                if user_id is not None:
                    user_row = await tenant_db.execute(select(User.email, User.full_name).where(User.id == user_id))
                    user_row = user_row.first()
                    if user_row:
                        user_email = user_row.email
                        user_name = user_row.full_name

                pool_service = UnitPoolService(tenant_db)
                await pool_service._log_consumption(
                    tenant_id=tenant_id,
                    unit_type="AS",
                    units_consumed=1,
                    status="SUCCESS",
                    user_id=user_id,
                    user_email=user_email,
                    user_name=user_name,
                    team_id=team_id,
                    team_name=team_name,
                    entity_type="assessment_attempt",
                    entity_id=attempt_id,
                    entity_name=f"Assessment {assessment_id} attempt {attempt_id}",
                    candidate_id=candidate_id,
                    balance_before=remaining + 1,
                    balance_after=remaining,
                )
            except Exception as log_err:
                print(f"[UNIT WARNING] Failed to mirror AS consumption to local log: {log_err}")

        async def _record_external_usage():
            return await track_usage_external(
                api_key=str(tenant_id),
                quota_type="AS",
                amount=1,
                operation_type="assessment_start",
                resource_id=str(attempt_id),
                metadata={"candidate_email": mask_email(candidate_email)},
                tenant_id=str(tenant_id),
            )

        ext_result = await _record_external_usage()

        if ext_result.get("recorded") or ext_result.get("status") == "success":
            remaining_units = ext_result.get("remaining_units", {})
            remaining = remaining_units.get("AS", 0) if isinstance(remaining_units, dict) else 0
            print(f"[UNIT] External API deducted 1 AS unit for tenant {tenant_id}. Remaining: {remaining}")
            await _mirror_local_consumption(float(remaining or 0))
            return True, remaining
        else:
            print(f"[UNIT WARNING] External API rejected AS deduction for tenant {tenant_id}: {ext_result}")

            # If the error is an empty string, track_usage_external() caught a network
            # exception (ConnectError, timeout, etc.) and returned str(e) == ''.
            # Treat this the same as the outer except: fail open so a transient
            # external-API outage never blocks a candidate from starting.
            error_val = ext_result.get("error", "")
            if not error_val:
                print(
                    f"[UNIT WARNING] External API call raised a network exception (empty error) "
                    f"for tenant {tenant_id} — failing open to avoid blocking candidate."
                )
                await _mirror_local_consumption(0.0)
                return True, 0.0

            # Guard against quota-source mismatch:
            # start already passed quota validation, so if record returns QUOTA_EXHAUSTED
            # re-check live quota once and retry before blocking the candidate.
            if ext_result.get("error") == "QUOTA_EXHAUSTED":
                fresh_quota = await check_quota_external(
                    tenant_id=str(tenant_id),
                    quota_type="AS",
                    amount=1,
                )
                fresh_remaining = fresh_quota.get("total_remaining", fresh_quota.get("remaining", 0)) or 0
                if fresh_quota.get("allowed") or fresh_quota.get("available") or fresh_quota.get("can_fulfill"):
                    print(
                        f"[UNIT WARNING] Quota mismatch detected for tenant {tenant_id}: "
                        f"record endpoint rejected but quota check still allows start. Retrying deduction once."
                    )
                    retry_result = await _record_external_usage()
                    if retry_result.get("recorded") or retry_result.get("status") == "success":
                        remaining_units = retry_result.get("remaining_units", {})
                        remaining = remaining_units.get("AS", fresh_remaining) if isinstance(remaining_units, dict) else fresh_remaining
                        await _mirror_local_consumption(float(remaining or 0))
                        return True, remaining

                    print(
                        f"[UNIT WARNING] External deduction retry still failed for tenant {tenant_id}, "
                        f"but quota check allows the start. Failing open to avoid blocking the candidate."
                    )
                    await _mirror_local_consumption(float(fresh_remaining or 0))
                    return True, float(fresh_remaining or 0)

            return False, 0

    except Exception as e:
        print(f"[UNIT ERROR] External API call failed for tenant {tenant_id}: {str(e)}")
        # Fail open: don't block assessment if external API is unreachable
        return True, 0.0


# ==========================================
# AI Interview Unit Consumption
# 1 AI Interview = 1 AIU Unit (deducted when candidate starts the interview)
# ==========================================

async def consume_ai_interview_units(
    tenant_id: UUID,
    interview_id: UUID,
    candidate_email: str,
    db: Optional[AsyncSession] = None,
    user_id: Optional[UUID] = None,
) -> tuple[bool, float, bool]:
    """
    Consume 1 AIU unit when an AI Interview starts.

    Simple flat-rate model: 1 interview session = 1 unit.
    Deducted upfront when candidate clicks Start Interview.

    Returns:
        (success, remaining_units, external_recorded)
        - success:           whether the interview is allowed to proceed
        - remaining_units:   AIU balance after deduction (0 if unknown)
        - external_recorded: True only when the admin API confirmed the deduction;
                             False on network failure / fail-open path — caller should
                             set aiu_external_recorded=False and schedule reconciliation.
    """
    from app.services.usage_tracking import track_usage_external, check_quota_external

    async def _mirror_local_consumption(remaining: float) -> None:
        if db is None:
            return
        try:
            from app.services.unit_pool import UnitPoolService
            from app.models.unit_pool import TenantUnitPool
            from sqlalchemy import select
            from app.models.user import User
            from app.utils.tz import tz_now
            user_email = None
            user_name = None
            if user_id is not None:
                user_row = await db.execute(select(User.email, User.full_name).where(User.id == user_id))
                user_row = user_row.first()
                if user_row:
                    user_email = user_row.email
                    user_name = user_row.full_name
            pool_service = UnitPoolService(db)

            # Deduct 1 AIU from the local pool to mirror what the external API already
            # deducted. We bypass consume_units() availability checks because the external
            # API is authoritative — it already approved and recorded the deduction.
            pool_result = await db.execute(
                select(TenantUnitPool)
                .where(
                    TenantUnitPool.tenant_id == tenant_id,
                    TenantUnitPool.unit_type == "AIU",
                )
                .with_for_update()
            )
            pool = pool_result.scalar_one_or_none()

            if pool is not None:
                balance_before = float(pool.available_units)
                pool.available_units = max(0, pool.available_units - 1)
                pool.total_consumed = (pool.total_consumed or 0) + 1
                pool.last_consumption_at = tz_now()
                pool.updated_at = tz_now()
                balance_after = float(pool.available_units)
            else:
                # Pool row not yet synced locally; use external-reported values.
                balance_before = remaining + 1
                balance_after = remaining

            await pool_service._log_consumption(
                tenant_id=tenant_id,
                unit_type="AIU",
                units_consumed=1,
                status="SUCCESS",
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
                entity_type="ai_interview",
                entity_id=interview_id,
                balance_before=balance_before,
                balance_after=balance_after,
            )
            await db.commit()
        except Exception as log_err:
            print(f"[UNIT WARNING] Failed to mirror AIU consumption to local pool: {log_err}")
            try:
                await db.rollback()
            except Exception:
                pass

    async def _record_external_usage():
        return await track_usage_external(
            api_key=str(tenant_id),
            quota_type="AIU",
            amount=1,
            operation_type="ai_interview_start",
            resource_id=str(interview_id),
            metadata={"candidate_email": mask_email(candidate_email)},
            tenant_id=str(tenant_id),
        )

    try:
        ext_result = await _record_external_usage()

        if ext_result.get("recorded") or ext_result.get("status") == "success":
            remaining_units = ext_result.get("remaining_units", {})
            remaining = remaining_units.get("AIU", 0) if isinstance(remaining_units, dict) else 0
            print(f"[UNIT] External API deducted 1 AIU unit for tenant {tenant_id}. Remaining: {remaining}")
            await _mirror_local_consumption(float(remaining or 0))
            return True, remaining, True   # external_recorded=True

        else:
            print(f"[UNIT WARNING] External API rejected AIU deduction for tenant {tenant_id}: {ext_result}")

            # Empty error string means track_usage_external caught a network exception.
            # Fail open so transient outages never block a candidate; mark unrecorded for reconciliation.
            error_val = ext_result.get("error", "")
            if not error_val:
                print(
                    f"[UNIT WARNING] External API network exception (empty error) for tenant {tenant_id} "
                    f"— failing open, will need reconciliation."
                )
                await _mirror_local_consumption(0.0)
                return True, 0.0, False   # external_recorded=False

            # Quota-source mismatch guard: quota check passed but record returned QUOTA_EXHAUSTED.
            # Re-check live quota and retry once before blocking.
            if ext_result.get("error") == "QUOTA_EXHAUSTED":
                fresh_quota = await check_quota_external(
                    tenant_id=str(tenant_id),
                    quota_type="AIU",
                    amount=1,
                )
                fresh_remaining = fresh_quota.get("total_remaining", fresh_quota.get("remaining", 0)) or 0
                if fresh_quota.get("allowed") or fresh_quota.get("available") or fresh_quota.get("can_fulfill"):
                    print(
                        f"[UNIT WARNING] Quota mismatch for tenant {tenant_id}: record rejected but "
                        f"quota check allows start. Retrying deduction once."
                    )
                    retry_result = await _record_external_usage()
                    if retry_result.get("recorded") or retry_result.get("status") == "success":
                        remaining_units = retry_result.get("remaining_units", {})
                        remaining = remaining_units.get("AIU", fresh_remaining) if isinstance(remaining_units, dict) else fresh_remaining
                        await _mirror_local_consumption(float(remaining or 0))
                        return True, remaining, True   # external_recorded=True after retry

                    print(
                        f"[UNIT WARNING] Retry deduction still failed for tenant {tenant_id}, "
                        f"but quota check allows start. Failing open, will need reconciliation."
                    )
                    await _mirror_local_consumption(float(fresh_remaining or 0))
                    return True, float(fresh_remaining or 0), False   # external_recorded=False

            return False, 0, False   # explicitly rejected, don't allow interview

    except Exception as e:
        print(f"[UNIT ERROR] External API call failed for tenant {tenant_id}: {str(e)}")
        # Fail open: don't block interview if external API is unreachable
        return True, 0.0, False   # external_recorded=False


async def log_assessment_attempt(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    assessment_id: UUID,
    attempt_id: UUID,
    candidate_id: Optional[UUID],
    candidate_email: str,
    assessment_status: str,
    completion_percentage: float,
    units_consumed: float,
    error_message: Optional[str] = None,
    overall_score: Optional[float] = None,
    passed: Optional[bool] = None,
):
    """
    UN04 AC7: Audit logging for all assessment attempts

    Logs:
    - Tenant ID
    - Candidate ID
    - Assessment ID
    - Completion percentage
    - AS units deducted (0 / 0.5 / 1)
    - Timestamp

    Args:
        db: Database session
        tenant_id: Tenant UUID
        user_id: User UUID (assessment creator)
        assessment_id: Assessment UUID
        attempt_id: AssessmentAttempt UUID
        candidate_id: Candidate UUID
        candidate_email: Candidate email
        assessment_status: "COMPLETED" or "FAILED"
        completion_percentage: Completion percentage (0-100)
        units_consumed: Units consumed (0, 0.5, or 1)
        error_message: Optional error message
        overall_score: Optional overall score
        passed: Optional pass/fail status
    """
    try:
        from datetime import datetime
        from sqlalchemy import text

        # Insert audit log entry
        await db.execute(
            text("""
                INSERT INTO unit_consumption_logs (
                    id, tenant_id, unit_type, units_consumed, status,
                    user_id, candidate_id, entity_type, entity_id, entity_name,
                    failure_reason, created_at
                ) VALUES (
                    :id, :tenant_id, 'AS', :units_consumed, :status,
                    :user_id, :candidate_id, 'assessment_attempt', :entity_id, :entity_name,
                    :failure_reason, :created_at
                )
            """),
            {
                "id": uuid4(),
                "tenant_id": tenant_id,
                "units_consumed": units_consumed,
                "status": assessment_status,
                "user_id": user_id,
                "candidate_id": candidate_id,
                "entity_id": attempt_id,
                "entity_name": f"Assessment {assessment_id} - {mask_email(candidate_email)} ({completion_percentage}% complete)",  # ✅ GDPR: Masked
                "failure_reason": error_message,
                "created_at": tz_now(),
            }
        )
        await db.commit()

        print(f"[UN04 AUDIT] Logged assessment: {assessment_status}, {units_consumed} units, {completion_percentage}% complete")

    except Exception as e:
        print(f"[UN04 AUDIT ERROR] Failed to log assessment attempt: {str(e)}")
        # Don't fail the request if audit logging fails


async def log_scoring_log_access(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    action: str,
    score_ids: list[UUID] = None,
    filters: Optional[dict] = None,
):
    """
    Resume Scoring Usage Logging: Audit logging for access to scoring logs.

    Logs access to resume scoring logs including:
    - Tenant ID
    - User ID
    - Action (VIEW, EXPORT, DOWNLOAD_PDF, BULK_DOWNLOAD)
    - Score IDs accessed
    - Timestamp

    Args:
        db: Database session
        tenant_id: Tenant UUID
        user_id: User UUID
        action: Type of access (VIEW, EXPORT, DOWNLOAD_PDF, BULK_DOWNLOAD)
        score_ids: List of score IDs being accessed
        filters: Optional filters applied to the query
    """
    try:
        from datetime import datetime
        from app.utils.tz import tz_now
        from sqlalchemy import text
        import json

        # Build details JSON
        details = {
            "action": action,
            "score_ids": [str(sid) for sid in (score_ids or [])],
            "score_count": len(score_ids) if score_ids else 0,
            "filters": filters,
        }

        await db.execute(
            text("""
                INSERT INTO unit_adjustment_logs (
                    id, tenant_id, unit_type, action_type, units_amount,
                    balance_before, balance_after, actor_type, actor_id,
                    reason, notes, reference_type, created_at
                ) VALUES (
                    :id, :tenant_id, 'RS', 'DATA_ACCESS', 0,
                    0, 0, 'USER', :user_id,
                    :reason, :notes, 'scoring_log_access', :created_at
                )
            """),
            {
                "id": uuid4(),
                "tenant_id": tenant_id,
                "user_id": user_id,
                "reason": f"Scoring log {action}",
                "notes": json.dumps(details),
                "created_at": tz_now(),
            }
        )
        await db.commit()

        print(f"[AUDIT] Logged scoring log access: {action}, User: {user_id}, Scores: {len(score_ids or [])}")

    except Exception as e:
        print(f"[AUDIT ERROR] Failed to log scoring log access: {str(e)}")
        # Don't fail the request if audit logging fails


def require_units(unit_type: str, units: int = 1):
    """
    UN02: Decorator for endpoints that require units

    Usage:
        @router.post("/score")
        @require_units("RS", 1)
        async def score_resume(...):
            ...

    Note: This is a placeholder for future implementation
    Currently validation is done explicitly in endpoints
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Extract db, tenant_id, user_id from kwargs
            db = kwargs.get('db')
            current_user = kwargs.get('current_user')

            if db and current_user:
                # Pre-validate units
                await validate_unit_availability(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    unit_type=unit_type,
                    units_required=units,
                    user_id=current_user.id,
                )

            # Execute the endpoint
            return await func(*args, **kwargs)

        return wrapper
    return decorator
