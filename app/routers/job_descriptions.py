"""
Job Description Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
import json
import asyncio


def safe_print(message: str):
    """Safely print message, handling Unicode encoding errors on Windows"""
    try:
        print(message)
    except UnicodeEncodeError:
        safe_message = message.encode('ascii', 'replace').decode('ascii')
        print(safe_message)


from app.database import get_db
from app.schemas.job_description import (
    JDCreate,
    JDUpdate,
    JDResponse,
    JDListResponse,
    JDGenerateRequest,
    JDGenerateResponse,
    JDExtractedParams,
    # JD Generation schemas
    JDGeneratedOutput,
    JDGenerateTextRequest,
    JDFormattedResponse,
    # JD01: Pre-flight validation schemas
    JDAccessCheckResponse,
    SubscriptionValidation,
    AuthenticationValidation,
    AuthorizationValidation,
    UnitsValidation,
    UnitAvailability,
    JobQuotaValidation,
)
from app.services.job_description import JDService
from app.dependencies import get_current_user, require_permission, CurrentUser, get_tenant_db
from app.models.job_description import JDStatus

router = APIRouter()


# ==========================================
# JD01: PRE-FLIGHT ACCESS VALIDATION
# ==========================================

@router.get("/access-check", response_model=JDAccessCheckResponse)
async def check_jd_access_preconditions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    JD01: Pre-flight validation for JD module access.

    Validates ALL required pre-conditions before user can access or create a Job Description:
    1. Tenant has active subscription (not SUSPENDED/EXPIRED)
    2. User is authenticated (valid JWT token)
    3. User is authorized (has can_create_jd permission)
    4. Active Units are available for RS/AS/AIU operations
    5. Job quota (max_jobs) is available

    Returns a consolidated response with all validation statuses.
    Frontend should call this when:
    - User navigates to JD module
    - User clicks "Create New JD"

    If any validation fails, the blocking error is returned with a specific message.
    """
    from app.models.tenant import Tenant, TenantStatus
    from app.services.usage_tracking import check_quota_external
    from sqlalchemy import select

    failed_checks = []
    warnings = []
    blocking_error = None
    blocking_error_code = None

    # ==========================================
    # 1. AUTHENTICATION VALIDATION
    # (Already passed if we reached this point - get_current_user succeeded)
    # ==========================================
    auth_validation = AuthenticationValidation(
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

    subscription_validation = SubscriptionValidation(
        passed=True,
        status="ACTIVE",
    )

    if tenant:
        tenant_status = tenant.status.value if hasattr(tenant.status, 'value') else str(tenant.status)
        subscription_validation.status = tenant_status

        if tenant_status == TenantStatus.SUSPENDED.value or tenant_status == "SUSPENDED":
            subscription_validation.passed = False
            subscription_validation.message = "Your organization's account has been suspended by the administrator."
            subscription_validation.code = "ACCOUNT_SUSPENDED"

            # Get suspension reason
            if hasattr(tenant, 'suspension_reason') and tenant.suspension_reason:
                reason_val = tenant.suspension_reason.value if hasattr(tenant.suspension_reason, 'value') else str(tenant.suspension_reason)
                subscription_validation.suspended_reason = reason_val

            failed_checks.append("Account Suspended")
            blocking_error = "Account Suspended"
            blocking_error_code = "ACCOUNT_SUSPENDED"

        elif tenant_status == TenantStatus.EXPIRED.value or tenant_status == "EXPIRED":
            subscription_validation.passed = False
            subscription_validation.message = "Your subscription has expired. Please renew to continue."
            subscription_validation.code = "SUBSCRIPTION_INACTIVE"
            subscription_validation.expired_at = tenant.expired_at if hasattr(tenant, 'expired_at') else None

            failed_checks.append("Subscription Inactive")
            blocking_error = "Subscription Inactive"
            blocking_error_code = "SUBSCRIPTION_INACTIVE"

        elif tenant_status not in [TenantStatus.ACTIVE.value, "ACTIVE"]:
            subscription_validation.passed = False
            subscription_validation.message = f"Your subscription is inactive ({tenant_status.lower()})."
            subscription_validation.code = "SUBSCRIPTION_INACTIVE"

            failed_checks.append("Subscription Inactive")
            blocking_error = "Subscription Inactive"
            blocking_error_code = "SUBSCRIPTION_INACTIVE"
    else:
        subscription_validation.passed = False
        subscription_validation.message = "Tenant not found"
        subscription_validation.code = "TENANT_NOT_FOUND"
        failed_checks.append("Tenant Not Found")
        blocking_error = "Tenant not found"
        blocking_error_code = "TENANT_NOT_FOUND"

    # ==========================================
    # 3. AUTHORIZATION VALIDATION (can_create_jd permission)
    # ==========================================
    has_permission = current_user.is_tenant_admin or getattr(current_user, 'can_create_jd', False)

    authorization_validation = AuthorizationValidation(
        passed=has_permission,
        permission="can_create_jd",
        role=current_user.role,
        is_tenant_admin=current_user.is_tenant_admin,
    )

    if not has_permission:
        authorization_validation.message = "You do not have permission to create Job Descriptions."
        authorization_validation.code = "USER_NOT_AUTHORIZED"
        failed_checks.append("User Not Authorized")
        if not blocking_error:
            blocking_error = "User Not Authorized"
            blocking_error_code = "USER_NOT_AUTHORIZED"
    else:
        authorization_validation.message = "User has JD creation permission"

    # ==========================================
    # 4. ACTIVE UNITS VALIDATION (RU, RS, AS)
    # JD creation blocked if ANY of these mandatory units are missing:
    # - Resume Upload Units (RU)
    # - Resume Scoring Units (RS)
    # - Assessment Units (AS)
    # ==========================================
    # Check unit availability from external API or local unit pool
    ru_unit = UnitAvailability(available=0, required=1, sufficient=False)
    rs_unit = UnitAvailability(available=0, required=1, sufficient=False)
    as_unit = UnitAvailability(available=0, required=1, sufficient=False)
    aiu_unit = UnitAvailability(available=0, required=1, sufficient=False)

    units_all_sufficient = True
    insufficient_units = []

    try:
        # Check RU (Resume Upload) units
        ru_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="RU",
        )
        ru_remaining = ru_quota.get("remaining", 0)
        ru_is_unlimited = ru_quota.get("is_unlimited", False) or ru_remaining == -1
        ru_unit = UnitAvailability(
            available=ru_remaining if ru_remaining != -1 else 999999,
            required=1,
            sufficient=ru_is_unlimited or ru_remaining >= 1,
            is_unlimited=ru_is_unlimited,
        )

        # Check RS (Resume Scoring) units
        rs_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="RS",
        )
        rs_remaining = rs_quota.get("remaining", 0)
        rs_is_unlimited = rs_quota.get("is_unlimited", False) or rs_remaining == -1
        rs_unit = UnitAvailability(
            available=rs_remaining if rs_remaining != -1 else 999999,
            required=1,
            sufficient=rs_is_unlimited or rs_remaining >= 1,
            is_unlimited=rs_is_unlimited,
        )

        # Check AS (Assessment) units
        as_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AS",
        )
        as_remaining = as_quota.get("remaining", 0)
        as_is_unlimited = as_quota.get("is_unlimited", False) or as_remaining == -1
        as_unit = UnitAvailability(
            available=as_remaining if as_remaining != -1 else 999999,
            required=1,
            sufficient=as_is_unlimited or as_remaining >= 1,
            is_unlimited=as_is_unlimited,
        )

        # Check AIU (AI Interview) units - optional, just for display
        aiu_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AIU",
        )
        aiu_remaining = aiu_quota.get("remaining", 0)
        aiu_is_unlimited = aiu_quota.get("is_unlimited", False) or aiu_remaining == -1
        aiu_unit = UnitAvailability(
            available=aiu_remaining if aiu_remaining != -1 else 999999,
            required=1,
            sufficient=aiu_is_unlimited or aiu_remaining >= 1,
            is_unlimited=aiu_is_unlimited,
        )

        # Block JD creation ONLY if ALL THREE mandatory units are insufficient
        # If at least one of RU, RS, AS has units, allow JD creation
        if not ru_unit.sufficient:
            insufficient_units.append("Resume Upload")
        if not rs_unit.sufficient:
            insufficient_units.append("Resume Scoring")
        if not as_unit.sufficient:
            insufficient_units.append("Assessment")

        # Block only if ALL three are insufficient (empty)
        all_three_empty = (not ru_unit.sufficient and not rs_unit.sufficient and not as_unit.sufficient)
        if all_three_empty:
            units_all_sufficient = False
        else:
            units_all_sufficient = True

    except Exception as e:
        safe_print(f"[JD01] Error checking unit availability: {e}")
        # On error, allow access (fail-open for units check)
        ru_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        rs_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        as_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        aiu_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        units_all_sufficient = True
        warnings.append("Could not verify unit availability")

    units_validation = UnitsValidation(
        passed=units_all_sufficient,
        RU=ru_unit,
        RS=rs_unit,
        AS=as_unit,
        AIU=aiu_unit,
    )

    if not units_all_sufficient:
        units_validation.message = f"Insufficient units: {', '.join(insufficient_units)}"
        units_validation.code = "INSUFFICIENT_UNITS"
        failed_checks.append("Insufficient Units")
        if not blocking_error:
            blocking_error = f"Insufficient Units ({', '.join(insufficient_units)})"
            blocking_error_code = "INSUFFICIENT_UNITS"
    else:
        units_validation.message = "All unit types have sufficient availability"

    # ==========================================
    # 5. JOB QUOTA VALIDATION (max_jobs)
    # ==========================================
    job_quota_validation = JobQuotaValidation(
        passed=True,
        used=0,
        limit=0,
        remaining=0,
        is_unlimited=False,
    )

    try:
        job_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="max_jobs",
        )

        job_limit = job_quota.get("limit", 0)
        job_used = job_quota.get("used", 0)
        job_remaining = job_quota.get("remaining", 0)
        job_is_unlimited = job_quota.get("is_unlimited", False) or job_limit == -1 or job_remaining == -1
        job_allowed = job_quota.get("allowed", True)

        job_quota_validation = JobQuotaValidation(
            passed=job_allowed or job_is_unlimited,
            used=job_used if job_used != -1 else 0,
            limit=job_limit if job_limit != -1 else 999999,
            remaining=job_remaining if job_remaining != -1 else 999999,
            is_unlimited=job_is_unlimited,
        )

        if not job_quota_validation.passed:
            job_quota_validation.message = f"Job creation quota exhausted. Used: {job_used}/{job_limit}."
            job_quota_validation.code = "JOB_QUOTA_EXHAUSTED"
            failed_checks.append("Job Quota Exhausted")
            if not blocking_error:
                blocking_error = f"Job Quota Exhausted ({job_used}/{job_limit})"
                blocking_error_code = "JOB_QUOTA_EXHAUSTED"
        else:
            job_quota_validation.message = f"Job quota available: {job_remaining} remaining"

            # Add warning if quota is low (< 20%)
            if not job_is_unlimited and job_limit > 0:
                quota_percentage = (job_remaining / job_limit) * 100
                if quota_percentage < 20:
                    warnings.append(f"Job quota running low: {job_remaining}/{job_limit} remaining")

    except Exception as e:
        safe_print(f"[JD01] Error checking job quota: {e}")
        # On error, allow access (fail-open)
        job_quota_validation = JobQuotaValidation(
            passed=True,
            message="Could not verify job quota - allowing access",
        )
        warnings.append("Could not verify job quota")

    # ==========================================
    # FINAL RESULT
    # ==========================================
    all_checks_passed = (
        subscription_validation.passed and
        auth_validation.passed and
        authorization_validation.passed and
        units_validation.passed and
        job_quota_validation.passed
    )

    # Can create JD if all critical checks pass
    # All of these are BLOCKING conditions:
    # - Subscription active
    # - User authenticated
    # - User authorized
    # - Job quota available
    # - Unit availability (RU, RS, AS) - NOW MANDATORY
    can_create = (
        subscription_validation.passed and
        auth_validation.passed and
        authorization_validation.passed and
        job_quota_validation.passed and
        units_validation.passed  # Units are now MANDATORY for JD creation
    )

    # Log the access check
    safe_print(f"[JD01] Access check for tenant {current_user.tenant_id}: passed={all_checks_passed}, can_create={can_create}")
    if failed_checks:
        safe_print(f"[JD01] Failed checks: {failed_checks}")

    return JDAccessCheckResponse(
        all_checks_passed=all_checks_passed,
        can_create_jd=can_create,
        blocking_error=blocking_error,
        blocking_error_code=blocking_error_code,
        subscription=subscription_validation,
        authentication=auth_validation,
        authorization=authorization_validation,
        units=units_validation,
        job_quota=job_quota_validation,
        failed_checks=failed_checks,
        warnings=warnings,
    )


@router.get("", response_model=JDListResponse)
async def list_job_descriptions(
    status: Optional[JDStatus] = None,
    search: Optional[str] = None,
    source: Optional[str] = Query(None, description="Filter source: 'my-jds' for own JDs, 'all' or empty for all JDs"),
    sort_by: Optional[str] = Query("latest", description="Sort order: 'latest', 'oldest', 'a-z', 'z-a', 'created_latest', 'created_oldest'"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_permission("can_view_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all job descriptions for the tenant.
    Supports filtering by status, search, and sorting.

    JD02B: Added source filter for recruiters:
    - source='my-jds': Shows only JDs created by the current user
    - source='all' or empty: Shows all JDs the user has permission to view

    JD04: Added sort_by parameter:
    - 'latest': Sort by updated_at descending (default)
    - 'oldest': Sort by updated_at ascending
    - 'a-z': Sort by title ascending
    - 'z-a': Sort by title descending
    - 'created_latest': Sort by created_at descending
    - 'created_oldest': Sort by created_at ascending
    """
    from sqlalchemy import text

    # DEBUG: Log tenant info for data isolation investigation
    safe_print(f"[JD-LIST] tenant_id={current_user.tenant_id}, database={current_user.database_name}, schema={current_user.schema_name}, isolation={current_user.isolation_type}")

    # DEBUG: Check what database we're actually connected to
    try:
        db_check = await tenant_db.execute(text("SELECT current_database(), current_schema()"))
        db_info = db_check.fetchone()
        safe_print(f"[JD-LIST] Actually connected to: database={db_info[0]}, schema={db_info[1]}")
    except Exception as e:
        safe_print(f"[JD-LIST] Error checking DB connection: {e}")

    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    # Pass status as lowercase string value
    status_str = status.value.lower() if status else None

    # JD02B: Filter by creator if source='my-jds'
    created_by = current_user.id if source == "my-jds" else None

    items, total = await jd_service.list_jds(
        tenant_id=current_user.tenant_id,
        status=status_str,
        search=search,
        created_by=created_by,  # JD02B: Pass creator filter
        sort_by=sort_by,  # JD04: Pass sort order
        page=page,
        page_size=page_size,
    )

    # DEBUG: Log results
    safe_print(f"[JD-LIST] Found {total} JDs for tenant {current_user.tenant_id}")

    # Get applicants count per JD from resume_scores table
    jd_ids = [str(jd.id) for jd in items]
    applicants_counts = {}
    if jd_ids:
        try:
            result = await tenant_db.execute(
                text("""
                    SELECT job_description_id, COUNT(DISTINCT resume_id) as count
                    FROM resume_scores
                    WHERE job_description_id = ANY(:jd_ids)
                    GROUP BY job_description_id
                """),
                {"jd_ids": jd_ids}
            )
            for row in result.fetchall():
                applicants_counts[str(row[0])] = row[1]
        except Exception as e:
            safe_print(f"[JD] Error getting applicants counts: {e}")

    # Get user names for all JDs
    items_dicts = []
    for jd in items:
        created_by_name = await jd_service._get_user_name(jd.created_by) if jd.created_by else None
        applicants_count = applicants_counts.get(str(jd.id), 0)
        items_dicts.append(jd_service._jd_to_dict(jd, [], applicants_count=applicants_count, created_by_name=created_by_name))

    # Calculate total pages
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return JDListResponse(
        items=items_dicts,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/generate-stream")
async def generate_job_description_stream(
    prompt: str = Query(..., min_length=10, description="Job description generation prompt"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Generate a job description using AI with SSE streaming.
    Returns real-time streaming of generated JD content.

    SSE Event Format:
    - data: {"type": "connected"}\n\n
    - data: {"type": "chunk", "content": "text chunk"}\n\n
    - data: {"type": "complete", "title": "...", "description": "...", "extracted_params": {...}}\n\n
    - data: {"type": "error", "message": "error details"}\n\n

    Query Parameters:
    - prompt: Job description prompt (minimum 10 characters)
    """
    safe_print(f"[DEBUG] /generate-stream endpoint called by {current_user.email} with prompt: {prompt[:50]}...")

    async def event_generator():
        """Generate SSE events from OpenAI stream"""
        accumulated_markdown = ""
        extracted_title = ""

        try:
            from app.services.openai_service import openai_service

            # Send initial connection event
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            safe_print("[DEBUG] SSE connection established, starting markdown stream...")

            # Stream JD description as plain markdown (not JSON)
            # This allows progressive display like ChatGPT
            async for chunk in openai_service.generate_jd_description_stream_only(prompt):
                accumulated_markdown += chunk

                # Extract title from first line if we haven't yet
                # IMPORTANT: Only extract title after we have a complete first line (contains newline)
                # This prevents extracting partial titles like "Senior" instead of "Senior Java Developer"
                if not extracted_title and '\n' in accumulated_markdown and accumulated_markdown.strip().startswith('#'):
                    lines = accumulated_markdown.split('\n', 2)
                    if len(lines) > 0:
                        title_line = lines[0].strip()
                        if title_line.startswith('# '):
                            extracted_title = title_line[2:].strip()
                            safe_print(f"[DEBUG] Extracted title: {extracted_title}")
                            # Send title event
                            yield f"data: {json.dumps({'type': 'title', 'content': extracted_title})}\n\n"

                # Send chunk to client for progressive display
                yield f"data: {json.dumps({'type': 'chunk', 'content': chunk})}\n\n"

                # Small delay to prevent overwhelming client
                await asyncio.sleep(0.01)

            safe_print(f"[DEBUG] Markdown streaming complete, accumulated {len(accumulated_markdown)} characters")

            # Send completion event immediately - don't wait for parameter extraction
            # Parameters are extracted separately when user clicks "Next" button
            # This avoids the 10-second delay from making another OpenAI call
            complete_data = {
                'type': 'complete',
                'title': extracted_title or "Job Description",
                'description': accumulated_markdown,
                'extracted_params': {}  # Empty - will be extracted on "Next" click
            }
            yield f"data: {json.dumps(complete_data)}\n\n"
            safe_print(f"[DEBUG] Stream complete event sent")

        except Exception as e:
            safe_print(f"[ERROR] JD Streaming failed: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()

            # Check for quota/rate limit errors
            error_msg = str(e).lower()
            if "quota" in error_msg or "rate" in error_msg or "insufficient" in error_msg or "429" in error_msg:
                yield f"data: {json.dumps({'type': 'error', 'error_code': 'QUOTA_EXCEEDED', 'message': 'OpenAI API quota exceeded. Please try again later or contact support.'})}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        }
    )


@router.get("/{jd_id}", response_model=JDResponse)
async def get_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific job description by ID.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Get locations and user name, then convert to dict
    locations = await jd_service._get_jd_locations(jd.id)
    created_by_name = await jd_service._get_user_name(jd.created_by) if jd.created_by else None
    return jd_service._jd_to_dict(jd, locations, created_by_name=created_by_name)


@router.post("", response_model=JDResponse, status_code=status.HTTP_201_CREATED)
async def create_job_description(
    request: JDCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new job description as draft.
    Saves to tenant's database.
    Note: Quota is only checked/consumed when publishing, not during draft creation.
    """
    safe_print(f"[DEBUG] Creating JD draft in tenant database: {current_user.database_name}")
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd_data = await jd_service.create_jd(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )

    if not jd_data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create job description"
        )

    # Activity logging temporarily disabled - was causing transaction issues
    # TODO: Re-implement activity logging without separate commit

    return jd_data


@router.post("/generate", response_model=JDGenerateResponse)
async def generate_job_description(
    request: JDGenerateRequest,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a job description using AI based on a prompt.
    Returns the generated JD and extracted parameters for review.
    Note: Quota is only checked/consumed when publishing, not during generation.
    """
    safe_print(f"[DEBUG] /generate endpoint called by user: {current_user.email}")
    try:
        safe_print(f"[DEBUG] Request prompt: {request.prompt[:50]}...")
    except UnicodeEncodeError:
        safe_print(f"[DEBUG] Request prompt contains special characters...")
    try:
        jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
        result = await jd_service.generate_jd_with_ai(request.prompt)
        safe_print(f"[DEBUG] JD Generation result keys: {result.keys() if isinstance(result, dict) else type(result)}")
        # Handle unicode safely for Windows console
        try:
            safe_print(f"[DEBUG] Result: {result}")
        except UnicodeEncodeError:
            safe_print(f"[DEBUG] Result generated successfully (contains special characters)")
        return result
    except OpenAIQuotaError as e:
        safe_print(f"[ERROR] OpenAI quota exceeded: {e}")
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": "QUOTA_EXCEEDED",
                "message": "OpenAI API quota exceeded. Please try again later or contact support."
            }
        )
    except Exception as e:
        import traceback
        try:
            safe_print(f"[ERROR] JD Generation failed: {type(e).__name__}: {e}")
        except UnicodeEncodeError:
            safe_print(f"[ERROR] JD Generation failed: {type(e).__name__}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


from pydantic import BaseModel, Field


class JDExtractTextRequest(BaseModel):
    """Request for extracting params from JD text"""
    description: str = Field(..., min_length=10, description="The JD text to extract parameters from")


@router.post("/extract-params-text", response_model=JDExtractedParams)
async def extract_params_from_text(
    request: JDExtractTextRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Extract parameters from JD text using LLM.
    Used for manual JD creation to analyze the description.
    """
    print(f"[JD EXTRACT] Received extraction request, JD length: {len(request.description)} chars")
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    result = await jd_service.extract_parameters(request.description)
    print(f"[JD EXTRACT] Extraction complete - Skills: {len(result.get('must_have_skills', []))}, Experience: {result.get('experience_min')}-{result.get('experience_max')}, Industry: {result.get('industry_type')}")
    return result


@router.post("/generate-jd-text", response_model=JDGeneratedOutput)
async def generate_jd_text(
    request: JDGenerateTextRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Generate formatted, professional job description from raw text using LLM.
    Matches Odoo's generate_job_description_new() approach.
    """
    print(f"[JD GENERATE] Received generation request for '{request.job_title}', JD length: {len(request.jd_text)} chars")
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    result = await jd_service.generate_formatted_jd(request.job_title, request.jd_text)
    print(f"[JD GENERATE] Generation complete for '{request.job_title}'")
    return result


@router.post("/format-generated-jd", response_model=JDFormattedResponse)
async def format_generated_jd(
    data: JDGeneratedOutput,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Format generated JD data into HTML string.
    Matches Odoo's formatting approach in ai_jd_generated_next_button_function().
    """
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    formatted_html = jd_service.format_generated_jd(data.dict())
    return {"formatted_jd": formatted_html}


@router.post("/{jd_id}/extract-params", response_model=JDExtractedParams)
async def extract_jd_parameters(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Extract parameters from an existing JD using LLM.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return await jd_service.extract_parameters(jd.description)


@router.post("/{jd_id}/reformat-with-params", response_model=JDResponse)
async def reformat_jd_with_parameters(
    jd_id: UUID,
    request: JDUpdate,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Regenerate JD description using current parameters (must-have/nice-to-have skills and comments).
    Matches Odoo's functionality when user edits parameters and regenerates JD.

    This endpoint:
    1. Accepts parameters in request body (must_have_skills, nice_to_have_skills, comments, etc.)
    2. Gets current JD for title and description
    3. Calls AI to reformat the description including ALL must-have and nice-to-have comments
    4. Updates the JD with new description AND all the parameters from request
    5. Returns updated JD
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found"
        )

    # Prepare JD data for reformatting using parameters from request body
    from app.services.openai_service import openai_service

    safe_print(f"[DEBUG] Request received - must_have_comments: {request.must_have_comments}, nice_to_have_comments: {request.nice_to_have_comments}")

    jd_data = {
        "title": request.title if request.title is not None else jd.title,
        "description": jd.description,  # Use current description
        "must_have_skills": request.must_have_skills or [],
        "nice_to_have_skills": request.nice_to_have_skills or [],
        "must_have_comments": request.must_have_comments or [],
        "nice_to_have_comments": request.nice_to_have_comments or [],
        "experience_min": request.experience_min,
        "experience_max": request.experience_max,
        "education_requirements": request.education_requirements,
        "certifications": request.certifications or [],
        "industry_type": request.industry_type,
        "job_level": request.job_level,
    }

    safe_print(f"[DEBUG] Reformatting JD {jd_id} with nice_to_have_comments: {jd_data['nice_to_have_comments']}")
    safe_print(f"[DEBUG] Full jd_data being passed to AI: must_have_skills={len(jd_data['must_have_skills'])}, nice_to_have_skills={len(jd_data['nice_to_have_skills'])}, must_have_comments={len(jd_data['must_have_comments'])}, nice_to_have_comments={len(jd_data['nice_to_have_comments'])}")

    # Reformat with AI
    new_description = await openai_service.reformat_jd_description(jd_data)

    # Update JD with new description AND all parameters from request
    from app.schemas.job_description import JDUpdate
    update_data = JDUpdate(
        description=new_description,
        must_have_skills=request.must_have_skills,
        nice_to_have_skills=request.nice_to_have_skills,
        must_have_comments=request.must_have_comments,
        nice_to_have_comments=request.nice_to_have_comments,
        experience_min=request.experience_min,
        experience_max=request.experience_max,
        education_requirements=request.education_requirements,
        certifications=request.certifications,
        industry_type=request.industry_type,
        job_level=request.job_level,
    )

    updated_jd = await jd_service.update_jd(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        data=update_data,
        check_usage=False  # Allow reformat even if JD is used
    )

    safe_print(f"[DEBUG] Updated JD - nice_to_have_comments in response: {updated_jd.get('nice_to_have_comments') if updated_jd else 'None'}")

    return updated_jd


@router.put("/{jd_id}", response_model=JDResponse)
async def update_job_description(
    jd_id: UUID,
    request: JDUpdate,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update a job description.

    AC3: Edit Restriction for Used JDs
    If JD has been used in any module, update is blocked with error message.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        jd = await jd_service.update_jd(
            jd_id=jd_id,
            tenant_id=current_user.tenant_id,
            data=request,
        )
    except ValueError as e:
        # AC3: JD has been used, cannot edit
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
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
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Publish a job description, making it available for scoring and assessments.
    Creates a version snapshot for audit trail.
    Records usage to external admin API.
    **Requires available max_jobs quota**

    Note: JD description is reformatted by AI in the frontend BEFORE reaching this endpoint,
    so we publish the JD as-is without additional formatting.
    """
    # Check quota before publishing
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="max_jobs",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "max_jobs",
                "quota_name": "Job Creation",
                "message": f"Job creation quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available job slots.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to publish more job descriptions.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.publish_jd(jd_id, current_user.tenant_id, current_user.id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Record usage to external admin API (talentflowapi.mo.vc)
    try:
        from app.services.usage_tracking import track_usage_external

        # Convert datetime to string for JSON serialization
        published_at = jd.get("published_at") if isinstance(jd, dict) else None
        if published_at:
            published_at = str(published_at)

        await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="max_jobs",
            amount=1,
            operation_type="jd_publish",
            resource_id=str(jd_id),
            metadata={
                "jd_title": jd.get("title") if isinstance(jd, dict) else getattr(jd, "title", None),
                "user_id": str(current_user.id),
                "published_at": published_at,
            },
            tenant_id=str(current_user.tenant_id),
        )
    except Exception as e:
        # Log error but don't fail the publish operation
        safe_print(f"[PUBLISH] Failed to record usage to external API: {e}")

    # Activity logging temporarily disabled - was causing transaction issues

    return jd


@router.post("/{jd_id}/archive", response_model=JDResponse)
async def archive_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Archive a job description.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.archive_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Activity logging temporarily disabled - was causing transaction issues

    return jd


@router.post("/{jd_id}/disable", response_model=JDResponse)
async def disable_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Disable a job description.

    AC1: Only Tenant Admin Can Disable
    AC2: JD Status Changes to "Disabled"
    AC3: Disabled JDs Must Be Removed from All Modules

    Disabled JDs will not appear in:
    - Resume Scoring JD selection
    - AI Talent Match JD selection
    - Assessment Generator JD list
    - Reporting filters
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.disable_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/republish", response_model=JDResponse)
async def republish_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Republish an edited JD that hasn't been used yet.

    AC2: Republish Option for Edited JDs
    AC3: Cannot republish if JD has been used in modules

    Creates a new version snapshot upon republish.
    If JD has been used, returns 403 Forbidden.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        jd = await jd_service.republish_jd(jd_id, current_user.tenant_id, current_user.id)
    except ValueError as e:
        # JD has been used, cannot republish
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        )

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.get("/{jd_id}/usage")
async def check_jd_usage(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if a JD has been used in any module.

    Returns:
    - is_used: Whether JD has been used
    - can_edit: Whether JD can be edited
    - usage_details: Count of usage in each module
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # Verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    usage = await jd_service.check_jd_usage(jd_id)
    return {
        "jd_id": jd_id,
        **usage,
    }


@router.delete("/{jd_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a job description (only drafts can be deleted).
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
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
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all scored resumes for a specific JD.
    """
    from app.services.resume_scoring import ScoringService

    scoring_service = ScoringService(tenant_db, isolation_type=current_user.isolation_type)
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
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all assessments linked to a specific JD.
    """
    from app.services.assessment import AssessmentService

    assessment_service = AssessmentService(tenant_db, isolation_type=current_user.isolation_type)
    return await assessment_service.get_jd_assessments(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
    )


@router.get("/{jd_id}/assessment-results")
async def get_jd_assessment_results(
    jd_id: UUID,
    status_filter: Optional[str] = Query(None, description="Filter by status: completed, in_progress, pending"),
    passed: Optional[bool] = Query(None, description="Filter by pass status"),
    search: Optional[str] = Query(None, description="Search by candidate name or email"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all assessment results for all assessments linked to a specific JD.

    Returns aggregated results from all assessments associated with this job description,
    including candidate information, scores, and completion status.
    """
    from sqlalchemy import select, func, and_, or_
    from sqlalchemy.orm import joinedload
    from app.models.assessment import Assessment, AssessmentInvitation, AssessmentAttempt, AssessmentResult
    from app.models.job_description import JobDescription

    # First verify the JD exists
    jd_query = await tenant_db.execute(
        select(JobDescription).where(
            JobDescription.id == jd_id,
            JobDescription.tenant_id == current_user.tenant_id
        )
    )
    jd = jd_query.scalar_one_or_none()
    if not jd:
        raise HTTPException(status_code=404, detail="Job description not found")

    # Get all assessments for this JD
    assessments_query = await tenant_db.execute(
        select(Assessment).where(
            Assessment.jd_id == jd_id,
            Assessment.tenant_id == current_user.tenant_id
        )
    )
    assessments = assessments_query.scalars().all()
    assessment_ids = [a.id for a in assessments]

    if not assessment_ids:
        return {
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "completed_count": 0,
            "passed_count": 0,
            "failed_count": 0,
            "in_progress_count": 0,
            "pending_count": 0,
            "average_score": None,
            "jd_title": jd.title,
            "assessments_count": 0
        }

    # Build query for attempts with invitations
    query = (
        select(AssessmentAttempt)
        .options(joinedload(AssessmentAttempt.invitation))
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .where(AssessmentInvitation.assessment_id.in_(assessment_ids))
    )

    # Apply search filter
    if search:
        search_pattern = f"%{search}%"
        query = query.where(
            or_(
                AssessmentInvitation.candidate_name.ilike(search_pattern),
                AssessmentInvitation.candidate_email.ilike(search_pattern)
            )
        )

    # Apply passed filter
    if passed is not None:
        query = query.where(AssessmentAttempt.passed == passed)

    # Get total count before pagination
    count_query = (
        select(func.count(AssessmentAttempt.id))
        .select_from(AssessmentAttempt)
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .where(AssessmentInvitation.assessment_id.in_(assessment_ids))
    )
    if search:
        count_query = count_query.where(
            or_(
                AssessmentInvitation.candidate_name.ilike(f"%{search}%"),
                AssessmentInvitation.candidate_email.ilike(f"%{search}%")
            )
        )
    if passed is not None:
        count_query = count_query.where(AssessmentAttempt.passed == passed)

    total_result = await tenant_db.execute(count_query)
    total = total_result.scalar() or 0

    # Apply pagination and ordering
    query = query.order_by(AssessmentAttempt.created_at.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)

    result = await tenant_db.execute(query)
    attempts = result.unique().scalars().all()

    # Build response items and calculate stats
    items = []
    passed_count = 0
    failed_count = 0
    in_progress_count = 0
    pending_count = 0
    scores = []

    # Get assessment titles mapping
    assessment_titles = {a.id: a.title for a in assessments}

    for attempt in attempts:
        invitation = attempt.invitation

        # Determine status
        if attempt.completed_at:
            attempt_status = "completed"
            if attempt.passed is True:
                passed_count += 1
            elif attempt.passed is False:
                failed_count += 1
            if attempt.overall_score is not None:
                scores.append(float(attempt.overall_score))
        elif attempt.started_at:
            attempt_status = "in_progress"
            in_progress_count += 1
        else:
            attempt_status = "pending"
            pending_count += 1

        # Apply status filter
        if status_filter and attempt_status != status_filter:
            continue

        items.append({
            "id": str(attempt.id),
            "invitation_id": str(attempt.invitation_id) if attempt.invitation_id else None,
            "assessment_id": str(invitation.assessment_id) if invitation else None,
            "assessment_title": assessment_titles.get(invitation.assessment_id, "Unknown") if invitation else "Unknown",
            "candidate_name": invitation.candidate_name if invitation else "Unknown",
            "candidate_email": invitation.candidate_email if invitation else "",
            "candidate_phone": invitation.candidate_phone if invitation else None,
            "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
            "completed_at": attempt.completed_at.isoformat() if attempt.completed_at else None,
            "time_spent_seconds": attempt.time_spent_seconds,
            "hr_score": float(attempt.hr_score) if attempt.hr_score is not None else None,
            "technical_score": float(attempt.technical_score) if attempt.technical_score is not None else None,
            "coding_score": float(attempt.coding_score) if attempt.coding_score is not None else None,
            "overall_score": float(attempt.overall_score) if attempt.overall_score is not None else None,
            "passed": attempt.passed,
            "status": attempt_status,
        })

    average_score = sum(scores) / len(scores) if scores else None

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "completed_count": passed_count + failed_count,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "in_progress_count": in_progress_count,
        "pending_count": pending_count,
        "average_score": round(average_score, 2) if average_score else None,
        "jd_title": jd.title,
        "assessments_count": len(assessments)
    }


# ==================== JD Availability API for Downstream Modules ====================

@router.get("/published/available")
async def get_published_jds_for_modules(
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all published JDs in standardized format for downstream modules.

    **JD Availability API**

    AC1: API Returns Only Published JDs
    - Only JDs with status='published' are returned
    - Draft, Disabled, and Archived JDs are excluded

    AC2: JD ID as Single Source of Reference
    - Each JD includes jd_id as authoritative identifier
    - Used across Resume Scoring, AI Talent Match, Assessment, Reporting

    AC3: Standardized Output Format
    - Returns normalized JSON structure with all JD parameters
    - Includes skills, experience, education, certifications, etc.

    AC4: Real-Time Availability After Publishing
    - Immediately available after JD is published
    - Latest data reflected instantly

    AC5: Republish Updates Propagate
    - Updated JD replaces previous version with same JD ID
    - Downstream modules receive updated values automatically

    AC6: Disabled/Archived JDs Excluded
    - Disabled/Archived JDs do not appear in response
    - Treated as inactive/unavailable

    This API should be consumed by:
    - Resume Scoring module
    - AI Talent Match module
    - Assessment Generator module
    - Reporting & Analytics module
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jds, total = await jd_service.get_published_jds_for_downstream(
        tenant_id=current_user.tenant_id,
        page=page,
        page_size=page_size,
    )

    # Calculate total pages
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return {
        "published_jds": jds,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "note": "Only Published JDs are returned. Disabled and Archived JDs are excluded."
    }


# ==================== Version History Endpoints ====================

@router.get("/{jd_id}/versions")
async def get_jd_version_history(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get version history for a job description.
    Returns all published versions with metadata.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    versions = await jd_service.get_version_history(jd_id, current_user.tenant_id)
    return {
        "jd_id": jd_id,
        "current_version": await jd_service.get_current_version_number(jd_id),
        "versions": versions,
        "total": len(versions),
    }


@router.get("/{jd_id}/versions/{version_number}")
async def get_jd_version(
    jd_id: UUID,
    version_number: int,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific version of a job description.
    Returns the full content of that version snapshot.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    version = await jd_service.get_version_by_number(jd_id, current_user.tenant_id, version_number)

    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Version {version_number} not found for this job description",
        )

    return version


@router.get("/{jd_id}/current-version")
async def get_jd_current_version(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the current (latest) version number for a job description.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    current_version = await jd_service.get_current_version_number(jd_id)
    return {
        "jd_id": jd_id,
        "current_version": current_version,
    }


# JD13: Usage status endpoint for publish/republish logic
@router.get("/{jd_id}/usage-status")
async def get_jd_usage_status(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    JD13: Get usage status of a job description across all modules.

    Returns:
    - usage counts for Resume Scoring, Assessment, AI Talent Match
    - whether JD can be edited (not used in any module)
    - whether JD can be republished (published but not used)

    Used to determine if a published JD can be edited and republished.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    usage_status = await jd_service.get_usage_status(jd_id, current_user.tenant_id)
    if not usage_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return usage_status


# ==========================================
# JD14: DOWNSTREAM MODULE API
# ==========================================

@router.get("/published")
async def list_published_jds_for_downstream(
    search: Optional[str] = Query(None, description="Search in title and department"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    JD14: Standardized API for Downstream Modules.

    Returns ONLY published JDs in a normalized format for consumption by:
    - Resume Scoring module
    - AI Talent Match module
    - Assessment Generator module
    - Reporting & Analytics engines

    This is the SINGLE SOURCE OF TRUTH for all downstream modules.
    Draft, Disabled, and Archived JDs are excluded.

    Response format is optimized for downstream consumption with:
    - Complete JD metadata (id, title, description, status)
    - Extracted parameters (skills, experience, education, certifications)
    - Scoring configuration (must_have_skills, nice_to_have_skills, domain_keywords)
    - Assessment settings (coding_required, supported_languages, assessment_guidance)

    All downstream modules should consume JDs via this endpoint and use the JD ID
    as the authoritative identifier for cross-module consistency.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # JD14: Only return published JDs
    result = await jd_service.list_jds_for_downstream(
        tenant_id=current_user.tenant_id,
        search=search,
        page=page,
        page_size=page_size,
    )

    return {
        "items": result["items"],
        "total": result["total"],
        "page": page,
        "page_size": page_size,
        "total_pages": (result["total"] + page_size - 1) // page_size,
        "api_version": "1.0",
        "source": "jd-downstream-api",
    }


@router.get("/published/{jd_id}")
async def get_published_jd_for_downstream(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    JD14: Get a single published JD for downstream module consumption.

    Returns the JD in a standardized format ONLY if it is published.
    Draft, Disabled, and Archived JDs will return 404.

    This ensures downstream modules (Resume Scoring, AI Talent Match, Assessment)
    always work with the latest published version of the JD.

    The JD ID returned is the authoritative identifier that should be used
    across all modules for cross-module consistency.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    jd = await jd_service.get_published_jd_for_downstream(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published job description not found. Only published JDs are available through this API.",
        )

    return {
        **jd,
        "api_version": "1.0",
        "source": "jd-downstream-api",
    }
"""
Job Description Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
import json
import asyncio


def safe_print(message: str):
    """Safely print message, handling Unicode encoding errors on Windows"""
    try:
        print(message)
    except UnicodeEncodeError:
        safe_message = message.encode('ascii', 'replace').decode('ascii')
        print(safe_message)


from app.database import get_db
from app.schemas.job_description import (
    JDCreate,
    JDUpdate,
    JDResponse,
    JDListResponse,
    JDGenerateRequest,
    JDGenerateResponse,
    JDExtractedParams,
    # JD Generation schemas
    JDGeneratedOutput,
    JDGenerateTextRequest,
    JDFormattedResponse,
    # JD01: Pre-flight validation schemas
    JDAccessCheckResponse,
    SubscriptionValidation,
    AuthenticationValidation,
    AuthorizationValidation,
    UnitsValidation,
    UnitAvailability,
    JobQuotaValidation,
)
from app.services.job_description import JDService
from app.dependencies import get_current_user, require_permission, CurrentUser, get_tenant_db
from app.models.job_description import JDStatus

router = APIRouter()


# ==========================================
# JD01: PRE-FLIGHT ACCESS VALIDATION
# ==========================================

@router.get("/access-check", response_model=JDAccessCheckResponse)
async def check_jd_access_preconditions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    JD01: Pre-flight validation for JD module access.

    Validates ALL required pre-conditions before user can access or create a Job Description:
    1. Tenant has active subscription (not SUSPENDED/EXPIRED)
    2. User is authenticated (valid JWT token)
    3. User is authorized (has can_create_jd permission)
    4. Active Units are available for RS/AS/AIU operations
    5. Job quota (max_jobs) is available

    Returns a consolidated response with all validation statuses.
    Frontend should call this when:
    - User navigates to JD module
    - User clicks "Create New JD"

    If any validation fails, the blocking error is returned with a specific message.
    """
    from app.models.tenant import Tenant, TenantStatus
    from app.services.usage_tracking import check_quota_external
    from sqlalchemy import select

    failed_checks = []
    warnings = []
    blocking_error = None
    blocking_error_code = None

    # ==========================================
    # 1. AUTHENTICATION VALIDATION
    # (Already passed if we reached this point - get_current_user succeeded)
    # ==========================================
    auth_validation = AuthenticationValidation(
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

    subscription_validation = SubscriptionValidation(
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
    # 3. AUTHORIZATION VALIDATION (can_create_jd permission)
    # ==========================================
    has_permission = current_user.is_tenant_admin or getattr(current_user, 'can_create_jd', False)

    authorization_validation = AuthorizationValidation(
        passed=has_permission,
        permission="can_create_jd",
        role=current_user.role,
        is_tenant_admin=current_user.is_tenant_admin,
    )

    if not has_permission:
        authorization_validation.message = "You do not have permission to create Job Descriptions."
        authorization_validation.code = "USER_NOT_AUTHORIZED"
        failed_checks.append("User Not Authorized")
        if not blocking_error:
            blocking_error = "User Not Authorized"
            blocking_error_code = "USER_NOT_AUTHORIZED"
    else:
        authorization_validation.message = "User has JD creation permission"

    # ==========================================
    # 4. ACTIVE UNITS VALIDATION (RU, RS, AS)
    # JD creation blocked if ANY of these mandatory units are missing:
    # - Resume Upload Units (RU)
    # - Resume Scoring Units (RS)
    # - Assessment Units (AS)
    # ==========================================
    # Check unit availability from external API or local unit pool
    ru_unit = UnitAvailability(available=0, required=1, sufficient=False)
    rs_unit = UnitAvailability(available=0, required=1, sufficient=False)
    as_unit = UnitAvailability(available=0, required=1, sufficient=False)
    aiu_unit = UnitAvailability(available=0, required=1, sufficient=False)

    units_all_sufficient = True
    insufficient_units = []

    try:
        # Check RU (Resume Upload) units
        ru_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="RU",
        )
        ru_remaining = ru_quota.get("remaining", 0)
        ru_is_unlimited = ru_quota.get("is_unlimited", False) or ru_remaining == -1
        ru_unit = UnitAvailability(
            available=ru_remaining if ru_remaining != -1 else 999999,
            required=1,
            sufficient=ru_is_unlimited or ru_remaining >= 1,
            is_unlimited=ru_is_unlimited,
        )

        # Check RS (Resume Scoring) units
        rs_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="RS",
        )
        rs_remaining = rs_quota.get("remaining", 0)
        rs_is_unlimited = rs_quota.get("is_unlimited", False) or rs_remaining == -1
        rs_unit = UnitAvailability(
            available=rs_remaining if rs_remaining != -1 else 999999,
            required=1,
            sufficient=rs_is_unlimited or rs_remaining >= 1,
            is_unlimited=rs_is_unlimited,
        )

        # Check AS (Assessment) units
        as_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AS",
        )
        as_remaining = as_quota.get("remaining", 0)
        as_is_unlimited = as_quota.get("is_unlimited", False) or as_remaining == -1
        as_unit = UnitAvailability(
            available=as_remaining if as_remaining != -1 else 999999,
            required=1,
            sufficient=as_is_unlimited or as_remaining >= 1,
            is_unlimited=as_is_unlimited,
        )

        # Check AIU (AI Interview) units - optional, just for display
        aiu_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AIU",
        )
        aiu_remaining = aiu_quota.get("remaining", 0)
        aiu_is_unlimited = aiu_quota.get("is_unlimited", False) or aiu_remaining == -1
        aiu_unit = UnitAvailability(
            available=aiu_remaining if aiu_remaining != -1 else 999999,
            required=1,
            sufficient=aiu_is_unlimited or aiu_remaining >= 1,
            is_unlimited=aiu_is_unlimited,
        )

        # Block JD creation ONLY if ALL THREE mandatory units are insufficient
        # If at least one of RU, RS, AS has units, allow JD creation
        if not ru_unit.sufficient:
            insufficient_units.append("Resume Upload")
        if not rs_unit.sufficient:
            insufficient_units.append("Resume Scoring")
        if not as_unit.sufficient:
            insufficient_units.append("Assessment")

        # Block only if ALL three are insufficient (empty)
        all_three_empty = (not ru_unit.sufficient and not rs_unit.sufficient and not as_unit.sufficient)
        if all_three_empty:
            units_all_sufficient = False
        else:
            units_all_sufficient = True

    except Exception as e:
        safe_print(f"[JD01] Error checking unit availability: {e}")
        # On error, allow access (fail-open for units check)
        ru_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        rs_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        as_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        aiu_unit = UnitAvailability(available=0, required=1, sufficient=True, is_unlimited=False)
        units_all_sufficient = True
        warnings.append("Could not verify unit availability")

    units_validation = UnitsValidation(
        passed=units_all_sufficient,
        RU=ru_unit,
        RS=rs_unit,
        AS=as_unit,
        AIU=aiu_unit,
    )

    if not units_all_sufficient:
        units_validation.message = f"Insufficient units: {', '.join(insufficient_units)}"
        units_validation.code = "INSUFFICIENT_UNITS"
        failed_checks.append("Insufficient Units")
        if not blocking_error:
            blocking_error = f"Insufficient Units ({', '.join(insufficient_units)})"
            blocking_error_code = "INSUFFICIENT_UNITS"
    else:
        units_validation.message = "All unit types have sufficient availability"

    # ==========================================
    # 5. JOB QUOTA VALIDATION (max_jobs)
    # ==========================================
    job_quota_validation = JobQuotaValidation(
        passed=True,
        used=0,
        limit=0,
        remaining=0,
        is_unlimited=False,
    )

    try:
        job_quota = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="max_jobs",
        )

        job_limit = job_quota.get("limit", 0)
        job_used = job_quota.get("used", 0)
        job_remaining = job_quota.get("remaining", 0)
        job_is_unlimited = job_quota.get("is_unlimited", False) or job_limit == -1 or job_remaining == -1
        job_allowed = job_quota.get("allowed", True)

        job_quota_validation = JobQuotaValidation(
            passed=job_allowed or job_is_unlimited,
            used=job_used if job_used != -1 else 0,
            limit=job_limit if job_limit != -1 else 999999,
            remaining=job_remaining if job_remaining != -1 else 999999,
            is_unlimited=job_is_unlimited,
        )

        if not job_quota_validation.passed:
            job_quota_validation.message = f"Job creation quota exhausted. Used: {job_used}/{job_limit}."
            job_quota_validation.code = "JOB_QUOTA_EXHAUSTED"
            failed_checks.append("Job Quota Exhausted")
            if not blocking_error:
                blocking_error = f"Job Quota Exhausted ({job_used}/{job_limit})"
                blocking_error_code = "JOB_QUOTA_EXHAUSTED"
        else:
            job_quota_validation.message = f"Job quota available: {job_remaining} remaining"

            # Add warning if quota is low (< 20%)
            if not job_is_unlimited and job_limit > 0:
                quota_percentage = (job_remaining / job_limit) * 100
                if quota_percentage < 20:
                    warnings.append(f"Job quota running low: {job_remaining}/{job_limit} remaining")

    except Exception as e:
        safe_print(f"[JD01] Error checking job quota: {e}")
        # On error, allow access (fail-open)
        job_quota_validation = JobQuotaValidation(
            passed=True,
            message="Could not verify job quota - allowing access",
        )
        warnings.append("Could not verify job quota")

    # ==========================================
    # FINAL RESULT
    # ==========================================
    all_checks_passed = (
        subscription_validation.passed and
        auth_validation.passed and
        authorization_validation.passed and
        units_validation.passed and
        job_quota_validation.passed
    )

    # Can create JD if all critical checks pass
    # All of these are BLOCKING conditions:
    # - Subscription active
    # - User authenticated
    # - User authorized
    # - Job quota available
    # - Unit availability (RU, RS, AS) - NOW MANDATORY
    can_create = (
        subscription_validation.passed and
        auth_validation.passed and
        authorization_validation.passed and
        job_quota_validation.passed and
        units_validation.passed  # Units are now MANDATORY for JD creation
    )

    # Log the access check
    safe_print(f"[JD01] Access check for tenant {current_user.tenant_id}: passed={all_checks_passed}, can_create={can_create}")
    if failed_checks:
        safe_print(f"[JD01] Failed checks: {failed_checks}")

    return JDAccessCheckResponse(
        all_checks_passed=all_checks_passed,
        can_create_jd=can_create,
        blocking_error=blocking_error,
        blocking_error_code=blocking_error_code,
        subscription=subscription_validation,
        authentication=auth_validation,
        authorization=authorization_validation,
        units=units_validation,
        job_quota=job_quota_validation,
        failed_checks=failed_checks,
        warnings=warnings,
    )


@router.get("", response_model=JDListResponse)
async def list_job_descriptions(
    status: Optional[JDStatus] = None,
    search: Optional[str] = None,
    source: Optional[str] = Query(None, description="Filter source: 'my-jds' for own JDs, 'all' or empty for all JDs"),
    sort_by: Optional[str] = Query("latest", description="Sort order: 'latest', 'oldest', 'a-z', 'z-a', 'created_latest', 'created_oldest'"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all job descriptions for the tenant.
    Supports filtering by status, search, and sorting.

    JD02B: Added source filter for recruiters:
    - source='my-jds': Shows only JDs created by the current user
    - source='all' or empty: Shows all JDs the user has permission to view

    JD04: Added sort_by parameter:
    - 'latest': Sort by updated_at descending (default)
    - 'oldest': Sort by updated_at ascending
    - 'a-z': Sort by title ascending
    - 'z-a': Sort by title descending
    - 'created_latest': Sort by created_at descending
    - 'created_oldest': Sort by created_at ascending
    """
    from sqlalchemy import text

    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    # Pass status as lowercase string value
    status_str = status.value.lower() if status else None

    # JD02B: Filter by creator if source='my-jds'
    created_by = current_user.id if source == "my-jds" else None

    items, total = await jd_service.list_jds(
        tenant_id=current_user.tenant_id,
        status=status_str,
        search=search,
        created_by=created_by,  # JD02B: Pass creator filter
        sort_by=sort_by,  # JD04: Pass sort order
        page=page,
        page_size=page_size,
    )

    # Get applicants count per JD from resume_scores table
    jd_ids = [str(jd.id) for jd in items]
    applicants_counts = {}
    if jd_ids:
        try:
            result = await tenant_db.execute(
                text("""
                    SELECT job_description_id, COUNT(DISTINCT resume_id) as count
                    FROM resume_scores
                    WHERE job_description_id = ANY(:jd_ids)
                    GROUP BY job_description_id
                """),
                {"jd_ids": jd_ids}
            )
            for row in result.fetchall():
                applicants_counts[str(row[0])] = row[1]
        except Exception as e:
            safe_print(f"[JD] Error getting applicants counts: {e}")

    # Get user names for all JDs
    items_dicts = []
    for jd in items:
        created_by_name = await jd_service._get_user_name(jd.created_by) if jd.created_by else None
        applicants_count = applicants_counts.get(str(jd.id), 0)
        items_dicts.append(jd_service._jd_to_dict(jd, [], applicants_count=applicants_count, created_by_name=created_by_name))

    # Calculate total pages
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return JDListResponse(
        items=items_dicts,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/generate-stream")
async def generate_job_description_stream(
    prompt: str = Query(..., min_length=10, description="Job description generation prompt"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Generate a job description using AI with SSE streaming.
    Returns real-time streaming of generated JD content.

    SSE Event Format:
    - data: {"type": "connected"}\n\n
    - data: {"type": "chunk", "content": "text chunk"}\n\n
    - data: {"type": "complete", "title": "...", "description": "...", "extracted_params": {...}}\n\n
    - data: {"type": "error", "message": "error details"}\n\n

    Query Parameters:
    - prompt: Job description prompt (minimum 10 characters)
    """
    safe_print(f"[DEBUG] /generate-stream endpoint called by {current_user.email} with prompt: {prompt[:50]}...")

    async def event_generator():
        """Generate SSE events from OpenAI stream"""
        accumulated_markdown = ""
        extracted_title = ""

        try:
            from app.services.openai_service import openai_service

            # Send initial connection event
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            safe_print("[DEBUG] SSE connection established, starting markdown stream...")

            # Stream JD description as plain markdown (not JSON)
            # This allows progressive display like ChatGPT
            async for chunk in openai_service.generate_jd_description_stream_only(prompt):
                accumulated_markdown += chunk

                # Extract title from first line if we haven't yet
                # IMPORTANT: Only extract title after we have a complete first line (contains newline)
                # This prevents extracting partial titles like "Senior" instead of "Senior Java Developer"
                if not extracted_title and '\n' in accumulated_markdown and accumulated_markdown.strip().startswith('#'):
                    lines = accumulated_markdown.split('\n', 2)
                    if len(lines) > 0:
                        title_line = lines[0].strip()
                        if title_line.startswith('# '):
                            extracted_title = title_line[2:].strip()
                            safe_print(f"[DEBUG] Extracted title: {extracted_title}")
                            # Send title event
                            yield f"data: {json.dumps({'type': 'title', 'content': extracted_title})}\n\n"

                # Send chunk to client for progressive display
                yield f"data: {json.dumps({'type': 'chunk', 'content': chunk})}\n\n"

                # Small delay to prevent overwhelming client
                await asyncio.sleep(0.01)

            safe_print(f"[DEBUG] Markdown streaming complete, accumulated {len(accumulated_markdown)} characters")

            # Now extract parameters using the non-streaming method
            # This runs the full prompt to get extracted_params
            safe_print("[DEBUG] Extracting parameters from generated JD...")
            try:
                full_result = await openai_service.generate_jd_from_prompt(prompt)
                extracted_params = full_result.get("extracted_params", {})
                safe_print(f"[DEBUG] Parameter extraction complete")

                # Send completion event with full data
                complete_data = {
                    'type': 'complete',
                    'title': extracted_title or full_result.get("title", ""),
                    'description': accumulated_markdown,
                    'extracted_params': extracted_params
                }
                yield f"data: {json.dumps(complete_data)}\n\n"

            except Exception as param_error:
                safe_print(f"[ERROR] Parameter extraction failed: {param_error}")
                # Still send complete event, but with empty params
                complete_data = {
                    'type': 'complete',
                    'title': extracted_title or "Job Description",
                    'description': accumulated_markdown,
                    'extracted_params': {}
                }
                yield f"data: {json.dumps(complete_data)}\n\n"

        except Exception as e:
            safe_print(f"[ERROR] JD Streaming failed: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        }
    )


@router.get("/{jd_id}", response_model=JDResponse)
async def get_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_view_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific job description by ID.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Get locations and user name, then convert to dict
    locations = await jd_service._get_jd_locations(jd.id)
    created_by_name = await jd_service._get_user_name(jd.created_by) if jd.created_by else None
    return jd_service._jd_to_dict(jd, locations, created_by_name=created_by_name)


@router.post("", response_model=JDResponse, status_code=status.HTTP_201_CREATED)
async def create_job_description(
    request: JDCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new job description as draft.
    Saves to tenant's database.
    Note: Quota is only checked/consumed when publishing, not during draft creation.
    """
    safe_print(f"[DEBUG] Creating JD draft in tenant database: {current_user.database_name}")
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd_data = await jd_service.create_jd(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )

    if not jd_data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create job description"
        )

    return jd_data


@router.post("/generate", response_model=JDGenerateResponse)
async def generate_job_description(
    request: JDGenerateRequest,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a job description using AI based on a prompt.
    Returns the generated JD and extracted parameters for review.
    Note: Quota is only checked/consumed when publishing, not during generation.
    """
    safe_print(f"[DEBUG] /generate endpoint called by user: {current_user.email}")
    try:
        safe_print(f"[DEBUG] Request prompt: {request.prompt[:50]}...")
    except UnicodeEncodeError:
        safe_print(f"[DEBUG] Request prompt contains special characters...")
    try:
        jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
        result = await jd_service.generate_jd_with_ai(request.prompt)
        safe_print(f"[DEBUG] JD Generation result keys: {result.keys() if isinstance(result, dict) else type(result)}")
        # Handle unicode safely for Windows console
        try:
            safe_print(f"[DEBUG] Result: {result}")
        except UnicodeEncodeError:
            safe_print(f"[DEBUG] Result generated successfully (contains special characters)")
        return result
    except Exception as e:
        import traceback
        try:
            safe_print(f"[ERROR] JD Generation failed: {type(e).__name__}: {e}")
        except UnicodeEncodeError:
            safe_print(f"[ERROR] JD Generation failed: {type(e).__name__}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


from pydantic import BaseModel, Field


class JDExtractTextRequest(BaseModel):
    """Request for extracting params from JD text"""
    description: str = Field(..., min_length=10, description="The JD text to extract parameters from")


@router.post("/extract-params-text", response_model=JDExtractedParams)
async def extract_params_from_text(
    request: JDExtractTextRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Extract parameters from JD text using LLM.
    Used for manual JD creation to analyze the description.
    """
    print(f"[JD EXTRACT] Received extraction request, JD length: {len(request.description)} chars")
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    result = await jd_service.extract_parameters(request.description)
    print(f"[JD EXTRACT] Extraction complete - Skills: {len(result.get('must_have_skills', []))}, Experience: {result.get('experience_min')}-{result.get('experience_max')}, Industry: {result.get('industry_type')}")
    return result


@router.post("/generate-jd-text", response_model=JDGeneratedOutput)
async def generate_jd_text(
    request: JDGenerateTextRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Generate formatted, professional job description from raw text using LLM.
    Matches Odoo's generate_job_description_new() approach.
    """
    print(f"[JD GENERATE] Received generation request for '{request.job_title}', JD length: {len(request.jd_text)} chars")
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    result = await jd_service.generate_formatted_jd(request.job_title, request.jd_text)
    print(f"[JD GENERATE] Generation complete for '{request.job_title}'")
    return result


@router.post("/format-generated-jd", response_model=JDFormattedResponse)
async def format_generated_jd(
    data: JDGeneratedOutput,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Format generated JD data into HTML string.
    Matches Odoo's formatting approach in ai_jd_generated_next_button_function().
    """
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    formatted_html = jd_service.format_generated_jd(data.dict())
    return {"formatted_jd": formatted_html}


@router.post("/{jd_id}/extract-params", response_model=JDExtractedParams)
async def extract_jd_parameters(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_view_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Extract parameters from an existing JD using LLM.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return await jd_service.extract_parameters(jd.description)


@router.post("/{jd_id}/reformat-with-params", response_model=JDResponse)
async def reformat_jd_with_parameters(
    jd_id: UUID,
    request: JDUpdate,
    current_user: CurrentUser = Depends(require_permission("can_update_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Regenerate JD description using current parameters (must-have/nice-to-have skills and comments).
    Matches Odoo's functionality when user edits parameters and regenerates JD.

    This endpoint:
    1. Accepts parameters in request body (must_have_skills, nice_to_have_skills, comments, etc.)
    2. Gets current JD for title and description
    3. Calls AI to reformat the description including ALL must-have and nice-to-have comments
    4. Updates the JD with new description AND all the parameters from request
    5. Returns updated JD
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found"
        )

    # Prepare JD data for reformatting using parameters from request body
    from app.services.openai_service import openai_service

    safe_print(f"[DEBUG] Request received - must_have_comments: {request.must_have_comments}, nice_to_have_comments: {request.nice_to_have_comments}")

    jd_data = {
        "title": request.title if request.title is not None else jd.title,
        "description": jd.description,  # Use current description
        "must_have_skills": request.must_have_skills or [],
        "nice_to_have_skills": request.nice_to_have_skills or [],
        "must_have_comments": request.must_have_comments or [],
        "nice_to_have_comments": request.nice_to_have_comments or [],
        "experience_min": request.experience_min,
        "experience_max": request.experience_max,
        "education_requirements": request.education_requirements,
        "certifications": request.certifications or [],
        "industry_type": request.industry_type,
        "job_level": request.job_level,
    }

    safe_print(f"[DEBUG] Reformatting JD {jd_id} with nice_to_have_comments: {jd_data['nice_to_have_comments']}")
    safe_print(f"[DEBUG] Full jd_data being passed to AI: must_have_skills={len(jd_data['must_have_skills'])}, nice_to_have_skills={len(jd_data['nice_to_have_skills'])}, must_have_comments={len(jd_data['must_have_comments'])}, nice_to_have_comments={len(jd_data['nice_to_have_comments'])}")

    # Reformat with AI
    new_description = await openai_service.reformat_jd_description(jd_data)

    # Update JD with new description AND all parameters from request
    from app.schemas.job_description import JDUpdate
    update_data = JDUpdate(
        description=new_description,
        must_have_skills=request.must_have_skills,
        nice_to_have_skills=request.nice_to_have_skills,
        must_have_comments=request.must_have_comments,
        nice_to_have_comments=request.nice_to_have_comments,
        experience_min=request.experience_min,
        experience_max=request.experience_max,
        education_requirements=request.education_requirements,
        certifications=request.certifications,
        industry_type=request.industry_type,
        job_level=request.job_level,
    )

    updated_jd = await jd_service.update_jd(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        data=update_data,
        check_usage=False  # Allow reformat even if JD is used
    )

    safe_print(f"[DEBUG] Updated JD - nice_to_have_comments in response: {updated_jd.get('nice_to_have_comments') if updated_jd else 'None'}")

    return updated_jd


@router.put("/{jd_id}", response_model=JDResponse)
async def update_job_description(
    jd_id: UUID,
    request: JDUpdate,
    current_user: CurrentUser = Depends(require_permission("can_update_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update a job description.

    AC3: Edit Restriction for Used JDs
    If JD has been used in any module, update is blocked with error message.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        jd = await jd_service.update_jd(
            jd_id=jd_id,
            tenant_id=current_user.tenant_id,
            data=request,
        )
    except ValueError as e:
        # AC3: JD has been used, cannot edit
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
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
    current_user: CurrentUser = Depends(require_permission("can_update_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Publish a job description, making it available for scoring and assessments.
    Creates a version snapshot for audit trail.
    Records usage to external admin API.
    **Requires available max_jobs quota**

    Note: JD description is reformatted by AI in the frontend BEFORE reaching this endpoint,
    so we publish the JD as-is without additional formatting.
    """
    # Check quota before publishing
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="max_jobs",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "max_jobs",
                "quota_name": "Job Creation",
                "message": f"Job creation quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available job slots.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to publish more job descriptions.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.publish_jd(jd_id, current_user.tenant_id, current_user.id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Record usage to external admin API (talentflowapi.mo.vc)
    try:
        from app.services.usage_tracking import track_usage_external

        # Convert datetime to string for JSON serialization
        published_at = jd.get("published_at") if isinstance(jd, dict) else None
        if published_at:
            published_at = str(published_at)

        await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="max_jobs",
            amount=1,
            operation_type="jd_publish",
            resource_id=str(jd_id),
            metadata={
                "jd_title": jd.get("title") if isinstance(jd, dict) else getattr(jd, "title", None),
                "user_id": str(current_user.id),
                "published_at": published_at,
            },
            tenant_id=str(current_user.tenant_id),
        )
    except Exception as e:
        # Log error but don't fail the publish operation
        safe_print(f"[PUBLISH] Failed to record usage to external API: {e}")

    return jd


@router.post("/{jd_id}/archive", response_model=JDResponse)
async def archive_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_update_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Archive a job description.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.archive_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/disable", response_model=JDResponse)
async def disable_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_update_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Disable a job description.

    AC1: Only Tenant Admin Can Disable
    AC2: JD Status Changes to "Disabled"
    AC3: Disabled JDs Must Be Removed from All Modules

    Disabled JDs will not appear in:
    - Resume Scoring JD selection
    - AI Talent Match JD selection
    - Assessment Generator JD list
    - Reporting filters
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.disable_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/republish", response_model=JDResponse)
async def republish_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_update_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Republish an edited JD that hasn't been used yet.

    AC2: Republish Option for Edited JDs
    AC3: Cannot republish if JD has been used in modules

    Creates a new version snapshot upon republish.
    If JD has been used, returns 403 Forbidden.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        jd = await jd_service.republish_jd(jd_id, current_user.tenant_id, current_user.id)
    except ValueError as e:
        # JD has been used, cannot republish
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        )

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.get("/{jd_id}/usage")
async def check_jd_usage(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if a JD has been used in any module.

    Returns:
    - is_used: Whether JD has been used
    - can_edit: Whether JD can be edited
    - usage_details: Count of usage in each module
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # Verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    usage = await jd_service.check_jd_usage(jd_id)
    return {
        "jd_id": jd_id,
        **usage,
    }


@router.delete("/{jd_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_delete_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a job description (only drafts can be deleted).
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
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
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all scored resumes for a specific JD.
    """
    from app.services.resume_scoring import ScoringService

    scoring_service = ScoringService(tenant_db, isolation_type=current_user.isolation_type)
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
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all assessments linked to a specific JD.
    """
    from app.services.assessment import AssessmentService

    assessment_service = AssessmentService(tenant_db, isolation_type=current_user.isolation_type)
    return await assessment_service.get_jd_assessments(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
    )


@router.get("/{jd_id}/assessment-results")
async def get_jd_assessment_results(
    jd_id: UUID,
    status_filter: Optional[str] = Query(None, description="Filter by status: completed, in_progress, pending"),
    passed: Optional[bool] = Query(None, description="Filter by pass status"),
    search: Optional[str] = Query(None, description="Search by candidate name or email"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all assessment results for all assessments linked to a specific JD.

    Returns aggregated results from all assessments associated with this job description,
    including candidate information, scores, and completion status.
    """
    from sqlalchemy import select, func, and_, or_
    from sqlalchemy.orm import joinedload
    from app.models.assessment import Assessment, AssessmentInvitation, AssessmentAttempt, AssessmentResult
    from app.models.job_description import JobDescription

    # First verify the JD exists
    jd_query = await tenant_db.execute(
        select(JobDescription).where(
            JobDescription.id == jd_id,
            JobDescription.tenant_id == current_user.tenant_id
        )
    )
    jd = jd_query.scalar_one_or_none()
    if not jd:
        raise HTTPException(status_code=404, detail="Job description not found")

    # Get all assessments for this JD
    assessments_query = await tenant_db.execute(
        select(Assessment).where(
            Assessment.jd_id == jd_id,
            Assessment.tenant_id == current_user.tenant_id
        )
    )
    assessments = assessments_query.scalars().all()
    assessment_ids = [a.id for a in assessments]

    if not assessment_ids:
        return {
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "completed_count": 0,
            "passed_count": 0,
            "failed_count": 0,
            "in_progress_count": 0,
            "pending_count": 0,
            "average_score": None,
            "jd_title": jd.title,
            "assessments_count": 0
        }

    # Build query for attempts with invitations
    query = (
        select(AssessmentAttempt)
        .options(joinedload(AssessmentAttempt.invitation))
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .where(AssessmentInvitation.assessment_id.in_(assessment_ids))
    )

    # Apply search filter
    if search:
        search_pattern = f"%{search}%"
        query = query.where(
            or_(
                AssessmentInvitation.candidate_name.ilike(search_pattern),
                AssessmentInvitation.candidate_email.ilike(search_pattern)
            )
        )

    # Apply passed filter
    if passed is not None:
        query = query.where(AssessmentAttempt.passed == passed)

    # Get total count before pagination
    count_query = (
        select(func.count(AssessmentAttempt.id))
        .select_from(AssessmentAttempt)
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .where(AssessmentInvitation.assessment_id.in_(assessment_ids))
    )
    if search:
        count_query = count_query.where(
            or_(
                AssessmentInvitation.candidate_name.ilike(f"%{search}%"),
                AssessmentInvitation.candidate_email.ilike(f"%{search}%")
            )
        )
    if passed is not None:
        count_query = count_query.where(AssessmentAttempt.passed == passed)

    total_result = await tenant_db.execute(count_query)
    total = total_result.scalar() or 0

    # Apply pagination and ordering
    query = query.order_by(AssessmentAttempt.created_at.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)

    result = await tenant_db.execute(query)
    attempts = result.unique().scalars().all()

    # Build response items and calculate stats
    items = []
    passed_count = 0
    failed_count = 0
    in_progress_count = 0
    pending_count = 0
    scores = []

    # Get assessment titles mapping
    assessment_titles = {a.id: a.title for a in assessments}

    for attempt in attempts:
        invitation = attempt.invitation

        # Determine status
        if attempt.completed_at:
            attempt_status = "completed"
            if attempt.passed is True:
                passed_count += 1
            elif attempt.passed is False:
                failed_count += 1
            if attempt.overall_score is not None:
                scores.append(float(attempt.overall_score))
        elif attempt.started_at:
            attempt_status = "in_progress"
            in_progress_count += 1
        else:
            attempt_status = "pending"
            pending_count += 1

        # Apply status filter
        if status_filter and attempt_status != status_filter:
            continue

        items.append({
            "id": str(attempt.id),
            "invitation_id": str(attempt.invitation_id) if attempt.invitation_id else None,
            "assessment_id": str(invitation.assessment_id) if invitation else None,
            "assessment_title": assessment_titles.get(invitation.assessment_id, "Unknown") if invitation else "Unknown",
            "candidate_name": invitation.candidate_name if invitation else "Unknown",
            "candidate_email": invitation.candidate_email if invitation else "",
            "candidate_phone": invitation.candidate_phone if invitation else None,
            "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
            "completed_at": attempt.completed_at.isoformat() if attempt.completed_at else None,
            "time_spent_seconds": attempt.time_spent_seconds,
            "hr_score": float(attempt.hr_score) if attempt.hr_score is not None else None,
            "technical_score": float(attempt.technical_score) if attempt.technical_score is not None else None,
            "coding_score": float(attempt.coding_score) if attempt.coding_score is not None else None,
            "overall_score": float(attempt.overall_score) if attempt.overall_score is not None else None,
            "passed": attempt.passed,
            "status": attempt_status,
        })

    average_score = sum(scores) / len(scores) if scores else None

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "completed_count": passed_count + failed_count,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "in_progress_count": in_progress_count,
        "pending_count": pending_count,
        "average_score": round(average_score, 2) if average_score else None,
        "jd_title": jd.title,
        "assessments_count": len(assessments)
    }


# ==================== JD Availability API for Downstream Modules ====================

@router.get("/published/available")
async def get_published_jds_for_modules(
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all published JDs in standardized format for downstream modules.

    **JD Availability API**

    AC1: API Returns Only Published JDs
    - Only JDs with status='published' are returned
    - Draft, Disabled, and Archived JDs are excluded

    AC2: JD ID as Single Source of Reference
    - Each JD includes jd_id as authoritative identifier
    - Used across Resume Scoring, AI Talent Match, Assessment, Reporting

    AC3: Standardized Output Format
    - Returns normalized JSON structure with all JD parameters
    - Includes skills, experience, education, certifications, etc.

    AC4: Real-Time Availability After Publishing
    - Immediately available after JD is published
    - Latest data reflected instantly

    AC5: Republish Updates Propagate
    - Updated JD replaces previous version with same JD ID
    - Downstream modules receive updated values automatically

    AC6: Disabled/Archived JDs Excluded
    - Disabled/Archived JDs do not appear in response
    - Treated as inactive/unavailable

    This API should be consumed by:
    - Resume Scoring module
    - AI Talent Match module
    - Assessment Generator module
    - Reporting & Analytics module
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jds, total = await jd_service.get_published_jds_for_downstream(
        tenant_id=current_user.tenant_id,
        page=page,
        page_size=page_size,
    )

    # Calculate total pages
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return {
        "published_jds": jds,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "note": "Only Published JDs are returned. Disabled and Archived JDs are excluded."
    }


# ==================== Version History Endpoints ====================

@router.get("/{jd_id}/versions")
async def get_jd_version_history(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get version history for a job description.
    Returns all published versions with metadata.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    versions = await jd_service.get_version_history(jd_id, current_user.tenant_id)
    return {
        "jd_id": jd_id,
        "current_version": await jd_service.get_current_version_number(jd_id),
        "versions": versions,
        "total": len(versions),
    }


@router.get("/{jd_id}/versions/{version_number}")
async def get_jd_version(
    jd_id: UUID,
    version_number: int,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific version of a job description.
    Returns the full content of that version snapshot.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    version = await jd_service.get_version_by_number(jd_id, current_user.tenant_id, version_number)

    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Version {version_number} not found for this job description",
        )

    return version


@router.get("/{jd_id}/current-version")
async def get_jd_current_version(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the current (latest) version number for a job description.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    current_version = await jd_service.get_current_version_number(jd_id)
    return {
        "jd_id": jd_id,
        "current_version": current_version,
    }


# JD13: Usage status endpoint for publish/republish logic
@router.get("/{jd_id}/usage-status")
async def get_jd_usage_status(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    JD13: Get usage status of a job description across all modules.

    Returns:
    - usage counts for Resume Scoring, Assessment, AI Talent Match
    - whether JD can be edited (not used in any module)
    - whether JD can be republished (published but not used)

    Used to determine if a published JD can be edited and republished.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    usage_status = await jd_service.get_usage_status(jd_id, current_user.tenant_id)
    if not usage_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return usage_status


# ==========================================
# JD14: DOWNSTREAM MODULE API
# ==========================================

@router.get("/published")
async def list_published_jds_for_downstream(
    search: Optional[str] = Query(None, description="Search in title and department"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    JD14: Standardized API for Downstream Modules.

    Returns ONLY published JDs in a normalized format for consumption by:
    - Resume Scoring module
    - AI Talent Match module
    - Assessment Generator module
    - Reporting & Analytics engines

    This is the SINGLE SOURCE OF TRUTH for all downstream modules.
    Draft, Disabled, and Archived JDs are excluded.

    Response format is optimized for downstream consumption with:
    - Complete JD metadata (id, title, description, status)
    - Extracted parameters (skills, experience, education, certifications)
    - Scoring configuration (must_have_skills, nice_to_have_skills, domain_keywords)
    - Assessment settings (coding_required, supported_languages, assessment_guidance)

    All downstream modules should consume JDs via this endpoint and use the JD ID
    as the authoritative identifier for cross-module consistency.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # JD14: Only return published JDs
    result = await jd_service.list_jds_for_downstream(
        tenant_id=current_user.tenant_id,
        search=search,
        page=page,
        page_size=page_size,
    )

    return {
        "items": result["items"],
        "total": result["total"],
        "page": page,
        "page_size": page_size,
        "total_pages": (result["total"] + page_size - 1) // page_size,
        "api_version": "1.0",
        "source": "jd-downstream-api",
    }


@router.get("/published/{jd_id}")
async def get_published_jd_for_downstream(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    JD14: Get a single published JD for downstream module consumption.

    Returns the JD in a standardized format ONLY if it is published.
    Draft, Disabled, and Archived JDs will return 404.

    This ensures downstream modules (Resume Scoring, AI Talent Match, Assessment)
    always work with the latest published version of the JD.

    The JD ID returned is the authoritative identifier that should be used
    across all modules for cross-module consistency.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    jd = await jd_service.get_published_jd_for_downstream(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published job description not found. Only published JDs are available through this API.",
        )

    return {
        **jd,
        "api_version": "1.0",
        "source": "jd-downstream-api",
    }
