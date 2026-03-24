"""
Usage Router
Proxies usage tracking to admin API and manages local usage records.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional, Dict, Any
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
import httpx
from sqlalchemy import text

from app.dependencies import get_current_user, CurrentUser, get_tenant_db
from app.tenant_db import TenantDatabaseManager
from app.services.usage_tracking import (
    UsageTrackingService,
    QuotaType,
    track_usage_external,
    check_quota_external,
)
from app.config import settings
from app.services.audit import log_audit
from app.models.audit import AuditAction
from sqlalchemy.ext.asyncio import AsyncSession

# External Admin API URL (from settings)
ADMIN_API_URL = settings.ADMIN_API_URL

router = APIRouter()


class RecordUsageRequest(BaseModel):
    """Request to record usage"""
    quota_type: str  # RU, RS, AS, AIU, storage_gb
    amount: Optional[int] = 1
    operation_type: Optional[str] = None
    resource_id: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class UsageResponse(BaseModel):
    """Response for usage operations"""
    status: str
    message: Optional[str] = None
    data: Optional[Dict[str, Any]] = None


@router.post("/record", response_model=UsageResponse)
async def record_usage(
    request: RecordUsageRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Record usage for the current tenant.
    For free trial users (plan_id == 1), records only locally.
    For paid plans, records both locally and to external API.
    """
    from app.database import AsyncSessionLocal
    from sqlalchemy import text

    try:
        # Check if tenant is on free trial
        is_free_trial = False
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
                    {"tenant_id": current_user.tenant_id}
                )
                row = result.fetchone()
                if row:
                    plan_id = row[0] or 1
                    is_free_trial = plan_id == 1
                    print(f"[USAGE] Tenant plan_id: {plan_id}, is_free_trial: {is_free_trial}")
        except Exception as e:
            print(f"[USAGE] Error checking plan: {e}, defaulting to free trial")
            is_free_trial = True

        # Record locally FIRST (works for all users)
        local_success = False
        try:
            async with TenantDatabaseManager.get_tenant_session(
                current_user.database_name,
                current_user.database_host,
                current_user.database_port,
            ) as tenant_db:
                service = UsageTrackingService(tenant_db)

                # Map string quota_type to enum
                qt_map = {
                    "RU": QuotaType.RESUME_UPLOAD,
                    "RS": QuotaType.RESUME_SCORING,
                    "AS": QuotaType.ASSESSMENT,
                    "AIU": QuotaType.AI_INTERVIEW,
                }
                quota_enum = qt_map.get(request.quota_type)

                if quota_enum:
                    local_result = await service.record_usage(
                        tenant_id=current_user.tenant_id,
                        quota_type=quota_enum,
                        amount=request.amount or 1,
                        operation_type=request.operation_type,
                        resource_id=request.resource_id,
                        user_id=current_user.user_id if hasattr(current_user, 'user_id') else None,
                        metadata=request.metadata,
                    )
                    local_success = local_result.get("status") == "success"
                    print(f"[USAGE] Local record: {local_result}")
        except Exception as local_err:
            print(f"[USAGE] Local recording failed (non-blocking): {local_err}")

        # For FREE TRIAL users, skip external API - just use local recording
        if is_free_trial:
            print(f"[USAGE] Free trial user - skipping external API call")
            # Log audit for usage recording
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.USAGE_RECORDED,
                    entity_type="quota",
                    details={
                        "quota_type": request.quota_type,
                        "amount": request.amount or 1,
                        "operation_type": request.operation_type,
                        "resource_id": request.resource_id,
                        "source": "local",
                    },
                    units_consumed=request.amount or 1,
                    unit_type=request.quota_type,
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception as audit_err:
                print(f"[USAGE] Audit log failed (non-fatal): {audit_err}")

            return UsageResponse(
                status="success",
                message=f"Usage recorded locally: {request.amount or 1} {request.quota_type}",
                data={"local": local_success, "source": "local"},
            )

        # For PAID plans, also call external admin API
        api_key = str(current_user.tenant_id)
        external_result = await track_usage_external(
            api_key=api_key,
            quota_type=request.quota_type,
            amount=request.amount or 1,
            operation_type=request.operation_type,
            resource_id=request.resource_id,
            metadata=request.metadata,
        )

        if external_result.get("status") == "success":
            # Persist consumption_id from CP to local usage_records
            cp_consumption_id = external_result.get("consumption_id")
            if cp_consumption_id and local_success:
                try:
                    async with TenantDatabaseManager.get_tenant_session(
                        current_user.database_name,
                        current_user.database_host,
                        current_user.database_port,
                    ) as tenant_db:
                        from sqlalchemy import text
                        await tenant_db.execute(
                            text("""
                                UPDATE usage_records
                                SET control_plane_consumption_id = :cp_id
                                WHERE id = (
                                    SELECT id FROM usage_records
                                    WHERE tenant_id = :tenant_id
                                    AND resource_id = :resource_id
                                    AND control_plane_consumption_id IS NULL
                                    ORDER BY created_at DESC
                                    LIMIT 1
                                )
                            """),
                            {
                                "cp_id": cp_consumption_id,
                                "tenant_id": str(current_user.tenant_id),
                                "resource_id": request.resource_id,
                            }
                        )
                        await tenant_db.commit()
                        print(f"[USAGE] Saved consumption_id {cp_consumption_id} to local record")
                except Exception as cp_err:
                    print(f"[USAGE] Failed to save consumption_id locally (non-fatal): {cp_err}")

            # Log audit for usage recording
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.USAGE_RECORDED,
                    entity_type="quota",
                    details={
                        "quota_type": request.quota_type,
                        "amount": request.amount or 1,
                        "operation_type": request.operation_type,
                        "resource_id": request.resource_id,
                        "source": "external",
                        "consumption_id": cp_consumption_id,
                    },
                    units_consumed=request.amount or 1,
                    unit_type=request.quota_type,
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception as audit_err:
                print(f"[USAGE] Audit log failed (non-fatal): {audit_err}")

            return UsageResponse(
                status="success",
                message=f"Usage recorded: {request.amount or 1} {request.quota_type}",
                data=external_result.get("data"),
            )
        else:
            # Even if external fails, we recorded locally
            return UsageResponse(
                status="partial",
                message=f"Usage recorded locally. External API: {external_result.get('error', 'Unknown error')}",
                data={"local": local_success, "external": False},
            )

    except Exception as e:
        print(f"[USAGE] Error recording usage: {e}")

        # Log audit for usage recording failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USAGE_RECORDING_FAILED,
                entity_type="quota",
                details={
                    "quota_type": request.quota_type,
                    "amount": request.amount or 1,
                    "operation_type": request.operation_type,
                    "resource_id": request.resource_id,
                    "error_code": "USAGE_RECORDING_ERROR",
                    "error_message": str(e),
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[USAGE] Audit log failed (non-fatal): {audit_err}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record usage: {str(e)}"
        )


class CheckQuotaRequest(BaseModel):
    """Request to check quota availability"""
    quota_type: str  # RU, RS, AS, AIU, max_jobs, max_seats, storage_gb
    amount: int = 1


@router.post("/check-quota")
async def check_quota_availability(
    request: CheckQuotaRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Check if tenant has sufficient quota for an operation.
    Uses external admin API (talentflowapi.mo.vc) with local fallback.

    Returns:
    - available: boolean - whether the requested amount is available
    - remaining: int - total remaining quota
    - can_fulfill: boolean - same as available
    - subscription: dict - subscription quota details
    - addon: dict - addon quota details (if any)

    Use this endpoint before operations like:
    - JD creation (quota_type: max_jobs)
    - Resume upload (quota_type: RU)
    - Resume scoring (quota_type: RS)
    - Assessment (quota_type: AS)
    - AI Interview (quota_type: AIU)
    """
    tenant_id = str(current_user.tenant_id)

    try:
        result = await check_quota_external(
            tenant_id=tenant_id,
            quota_type=request.quota_type,
            amount=request.amount,
        )

        return {
            "status": "success",
            "data": {
                "available": result.get("available", result.get("allowed", True)),
                "quota_type": request.quota_type,
                "amount_requested": request.amount,
                "subscription": result.get("subscription", {"limit": result.get("limit", 0), "used": result.get("used", 0), "remaining": result.get("remaining", 0)}),
                "addon": result.get("addon", {"remaining": 0}),
                "total_remaining": result.get("total_remaining", result.get("remaining", 0)),
                "can_fulfill": result.get("can_fulfill", result.get("allowed", True)),
                "source": result.get("source", "unknown"),
            }
        }

    except Exception as e:
        print(f"[USAGE] Error checking quota: {e}")
        # Fail-open: allow operation if check fails
        return {
            "status": "error",
            "message": str(e),
            "data": {
                "available": True,
                "quota_type": request.quota_type,
                "amount_requested": request.amount,
                "can_fulfill": True,
                "error": "Quota check failed, allowing operation",
            }
        }


@router.get("/check-quota")
async def check_quota_get(
    quota_type: str,
    amount: int = 1,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    GET version of check-quota for simpler frontend usage.
    """
    tenant_id = str(current_user.tenant_id)

    try:
        result = await check_quota_external(
            tenant_id=tenant_id,
            quota_type=quota_type,
            amount=amount,
        )

        return {
            "status": "success",
            "data": {
                "available": result.get("available", result.get("allowed", True)),
                "quota_type": quota_type,
                "amount_requested": amount,
                "subscription": result.get("subscription", {"limit": result.get("limit", 0), "used": result.get("used", 0), "remaining": result.get("remaining", 0)}),
                "addon": result.get("addon", {"remaining": 0}),
                "total_remaining": result.get("total_remaining", result.get("remaining", 0)),
                "can_fulfill": result.get("can_fulfill", result.get("allowed", True)),
                "source": result.get("source", "unknown"),
            }
        }

    except Exception as e:
        print(f"[USAGE] Error checking quota: {e}")
        return {
            "status": "error",
            "message": str(e),
            "data": {
                "available": True,
                "quota_type": quota_type,
                "amount_requested": amount,
                "can_fulfill": True,
                "error": "Quota check failed, allowing operation",
            }
        }


@router.get("/summary", response_model=UsageResponse)
async def get_usage_summary(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get usage summary for the current tenant.
    """
    try:
        async with TenantDatabaseManager.get_tenant_session(
            current_user.database_name,
            current_user.database_host,
            current_user.database_port,
        ) as tenant_db:
            service = UsageTrackingService(tenant_db)

            # Get plan_id from company_settings (default to 0 for trial)
            plan_id = 0  # Default for trial users

            summary = await service.get_all_quotas_status(
                tenant_id=current_user.tenant_id,
                plan_id=plan_id,
            )

            return UsageResponse(
                status="success",
                data=summary,
            )

    except Exception as e:
        print(f"[USAGE] Error getting usage summary: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get usage summary: {str(e)}"
        )


@router.get("/history", response_model=UsageResponse)
async def get_usage_history(
    limit: int = 50,
    offset: int = 0,
    quota_type: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get usage history for the current tenant.
    """
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:

            # Auto-create usage_records table if it doesn't exist
            try:
                # Check if table exists first (check in current schema)
                schema_to_check = current_user.schema_name or 'public'
                check_result = await tenant_db.execute(text("""
                    SELECT EXISTS (
                        SELECT FROM information_schema.tables
                        WHERE table_schema = :schema_name AND table_name = 'usage_records'
                    )
                """), {"schema_name": schema_to_check})
                table_exists = check_result.scalar()

                if not table_exists:
                    print(f"[USAGE] Creating usage_records table in schema {schema_to_check}")
                    await tenant_db.execute(text("""
                        CREATE TABLE IF NOT EXISTS usage_records (
                            id SERIAL PRIMARY KEY,
                            tenant_id UUID NOT NULL,
                            quota_type VARCHAR(50) NOT NULL,
                            amount INTEGER NOT NULL DEFAULT 1,
                            operation_type VARCHAR(100),
                            resource_id VARCHAR(255),
                            user_id UUID,
                            metadata JSONB,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """))
                    await tenant_db.execute(text("CREATE INDEX IF NOT EXISTS idx_usage_records_tenant ON usage_records(tenant_id)"))
                    await tenant_db.execute(text("CREATE INDEX IF NOT EXISTS idx_usage_records_created_at ON usage_records(created_at)"))
                    await tenant_db.commit()
                    print(f"[USAGE] usage_records table created successfully in schema {schema_to_check}")
            except Exception as create_err:
                print(f"[USAGE] Table creation error: {create_err}")
                import traceback
                traceback.print_exc()
                await tenant_db.rollback()
                # Return empty history if table creation failed
                return UsageResponse(
                    status="success",
                    data={"records": [], "total": 0, "limit": limit, "offset": offset},
                )

            service = UsageTrackingService(tenant_db)

            # Map string to enum if provided
            qt_enum = None
            if quota_type:
                qt_map = {
                    "RU": QuotaType.RESUME_UPLOAD,
                    "RS": QuotaType.RESUME_SCORING,
                    "AS": QuotaType.ASSESSMENT,
                    "AIU": QuotaType.AI_INTERVIEW,
                }
                qt_enum = qt_map.get(quota_type)

            try:
                history = await service.get_usage_history(
                    tenant_id=current_user.tenant_id,
                    limit=limit,
                    offset=offset,
                    quota_type=qt_enum,
                )
            except Exception as history_err:
                print(f"[USAGE] Error fetching history: {history_err}")
                # Return empty history on error
                return UsageResponse(
                    status="success",
                    data={"records": [], "total": 0, "limit": limit, "offset": offset},
                )

            return UsageResponse(
                status="success",
                data=history,
            )

    except Exception as e:
        print(f"[USAGE] Error getting usage history: {e}")
        # Return empty instead of error to not break the UI
        return UsageResponse(
            status="success",
            data={"records": [], "total": 0, "limit": limit, "offset": offset},
        )


@router.get("/quota-status")
async def get_quota_status(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get quota status for the current tenant.

    Calls external admin API (talentflowapi.mo.vc/api/v1/external/usage/{tenant_id}/quota-status)
    which is the SINGLE SOURCE OF TRUTH for all quota data including addons.

    Returns (from external API) - TENANT-SPECIFIC DATA ONLY:
    - is_trial: true/false
    - quota_source: "FREE_TRIAL" or "SUBSCRIPTION_PLAN"
    - plan_name: "Free Trial (STANDARD)" or "Professional" etc.
    - trial_info: Trial details + credits (if trial)
    - plan_info: Tenant-specific plan data (if subscription)
        - plan_id, plan_name, plan_tier
        - subscribed_price: What this tenant actually pays (not common plan price)
        - billing_period: MONTHLY/ANNUAL
        - allocated_quotas: Quotas allocated to this specific tenant
        - isolation_type: SCHEMA/DATABASE/DEDICATED
    - quotas: RU, RS, AS, AIU, max_jobs, max_seats with subscription + addon details
    - billing_period: start/end dates for this tenant
    """
    tenant_id = str(current_user.tenant_id)

    # Import here to avoid circular imports
    from sqlalchemy import text
    from app.database import AsyncSessionLocal

    # Call external admin API - SINGLE SOURCE OF TRUTH for all quota/addon data
    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_API_URL is not configured"
        )

    try:
        admin_url = f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status"
        print(f"[USAGE] Calling admin API: {admin_url}")
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(admin_url)

            if response.status_code == 200:
                data = response.json()
                api_data = data.get("data", data)

                # Check if external API returned valid data
                quota_source = api_data.get("quota_source", "")
                plan_name = api_data.get("plan_name", "")

                if quota_source and plan_name:
                    print(f"[USAGE] Admin API success: source={quota_source}, plan={plan_name}, is_trial={api_data.get('is_trial')}")

                    # CRITICAL FIX: Override is_trial based on LOCAL plan_id (landlord DB is source of truth)
                    # BUT preserve suspended/expired status from Admin API OR landlord DB
                    try:
                        async with AsyncSessionLocal() as landlord_db:
                            # Query BOTH plan_id AND status from landlord DB
                            tenant_query = await landlord_db.execute(
                                text("SELECT plan_id, status FROM tenants WHERE id = :tenant_id"),
                                {"tenant_id": current_user.tenant_id}
                            )
                            tenant_row = tenant_query.fetchone()
                            if tenant_row:
                                local_plan_id = tenant_row[0] or 1
                                local_tenant_status = str(tenant_row[1]).upper() if tenant_row[1] else None
                                local_is_trial = local_plan_id == 1

                                # Get subscription status from Admin API
                                admin_subscription_status = api_data.get('subscription_status', '').lower()

                                # CRITICAL: Check landlord DB tenant status (SUSPENDED/EXPIRED takes priority)
                                if local_tenant_status in ['SUSPENDED', 'EXPIRED', 'INACTIVE']:
                                    # Landlord DB says suspended/expired - this is the source of truth
                                    local_subscription_status = local_tenant_status.lower()
                                    print(f"[USAGE] Landlord DB tenant status: {local_tenant_status} - using as subscription_status")
                                elif admin_subscription_status in ['suspended', 'expired', 'inactive']:
                                    # Admin API says suspended/expired
                                    local_subscription_status = admin_subscription_status
                                    print(f"[USAGE] Admin API status: {admin_subscription_status}")
                                else:
                                    # Normal case: trial vs active
                                    local_subscription_status = "trial" if local_is_trial else "active"

                                # Override Admin API values with local truth
                                if api_data.get('is_trial') != local_is_trial or api_data.get('subscription_status', '').lower() != local_subscription_status:
                                    print(f"[USAGE] OVERRIDING: is_trial={local_is_trial}, subscription_status={local_subscription_status}")
                                    api_data['is_trial'] = local_is_trial
                                    api_data['subscription_status'] = local_subscription_status
                                    if local_subscription_status not in ['suspended', 'expired', 'inactive']:
                                        api_data['quota_source'] = "FREE_TRIAL" if local_is_trial else "SUBSCRIPTION_PLAN"
                    except Exception as plan_check_err:
                        print(f"[USAGE] Could not verify local plan_id: {plan_check_err}")

                    # Override with local plan dates AND addon credits from company_settings
                    try:
                        from app.tenant_db import TenantDatabaseManager
                        async with TenantDatabaseManager.get_tenant_session_with_schema(
                            current_user.database_name,
                            current_user.schema_name,
                            current_user.database_host,
                            current_user.database_port,
                            current_user.isolation_type or "DATABASE",
                        ) as tenant_db:
                            # First, ensure addon columns exist (for existing databases)
                            # PostgreSQL requires separate ALTER TABLE statements for each column.
                            # Do NOT commit here — committing releases the connection to the pool and
                            # loses the tenant search_path. All DDL and queries run in one transaction.
                            for col in ["addon_credits_ru", "addon_credits_rs", "addon_credits_as", "addon_credits_aiu", "addon_credits_seats", "addon_credits_jobs"]:
                                try:
                                    await tenant_db.execute(text(f"ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS {col} INTEGER DEFAULT 0"))
                                except Exception:
                                    pass  # Column may already exist

                            # Query plan dates and trial dates from company_settings for billing period display
                            cs_row = None
                            try:
                                cs_result = await tenant_db.execute(
                                    text("""SELECT plan_start_date, plan_expiry_date, subscription_status, current_plan_name,
                                                   trial_start_date, trial_end_date
                                            FROM company_settings LIMIT 1""")
                                )
                                cs_row = cs_result.fetchone()
                            except Exception as cs_err:
                                print(f"[USAGE] company_settings query failed: {cs_err}")

                            if cs_row:
                                local_plan_start = cs_row[0]
                                local_plan_end = cs_row[1]
                                local_status = cs_row[2]
                                local_plan_name = cs_row[3]
                                local_trial_start = cs_row[4]
                                local_trial_end = cs_row[5]

                                # Admin API is single source of truth for ALL data including dates and quotas
                                # EXCEPTION: expired plans — enrich with previous-plan data (plan name + original credits)
                                api_plan_name = api_data.get("plan_name", "") or ""
                                is_generic_name = not api_plan_name or api_plan_name.lower() in ["no plan", "none", "unknown", ""]
                                current_status = api_data.get("subscription_status", "").lower()
                                is_expired_status = current_status in ["expired", "inactive", "suspended"]

                                if is_expired_status:
                                    # Fetch previous-plan to get expired plan name and original quota limits
                                    try:
                                        prev_plan_url = f"{ADMIN_API_URL}/subscriptions/{tenant_id}/previous-plan"
                                        async with httpx.AsyncClient(timeout=5.0, verify=False) as prev_client:
                                            prev_resp = await prev_client.get(prev_plan_url)
                                            if prev_resp.status_code == 200:
                                                prev_data = prev_resp.json().get("data", {})
                                                expired_plan = prev_data.get("expired_plan") or {}
                                                if expired_plan:
                                                    # Override plan_name with actual expired plan name
                                                    if expired_plan.get("plan_name"):
                                                        api_data["plan_name"] = expired_plan["plan_name"]
                                                        print(f"[USAGE] Expired plan name from previous-plan: {expired_plan['plan_name']}")
                                                    # Restore original quota limits from expired plan credits
                                                    credits = expired_plan.get("credits", {})
                                                    if credits and api_data.get("quotas"):
                                                        for quota_key, limit_val in credits.items():
                                                            if quota_key in api_data["quotas"] and isinstance(api_data["quotas"][quota_key], dict):
                                                                sub = api_data["quotas"][quota_key].get("subscription")
                                                                if sub is None:
                                                                    api_data["quotas"][quota_key]["subscription"] = {"limit": limit_val, "used": 0}
                                                                else:
                                                                    sub["limit"] = limit_val
                                                        print(f"[USAGE] Restored quota limits from expired plan credits: {credits}")
                                    except Exception as prev_err:
                                        print(f"[USAGE] Could not fetch previous-plan: {prev_err}")

                                    # Fallback chain if previous-plan call failed or returned no data
                                    if is_generic_name and (api_data.get("plan_name", "") or "").lower() in ["no plan", "none", "unknown", ""]:
                                        if local_plan_name:
                                            api_data["plan_name"] = local_plan_name
                                        elif api_data.get("is_trial"):
                                            api_data["plan_name"] = "Free Trial"
                                else:
                                    print(f"[USAGE] Using Admin API as single source of truth for all data")

                            # CAPACITY-BASED OVERRIDES: RU and max_seats use actual DB counts
                            # Admin API tracks RU/seats as consumption counters that reset on plan change,
                            # but RU (Resume Storage) and max_seats are capacity-based — "used" = items currently in DB
                            quotas = api_data.get("quotas", {})

                            # Override RU "used" with actual resume count
                            try:
                                ru_count_result = await tenant_db.execute(
                                    text("SELECT COUNT(*) FROM resumes WHERE is_active = true")
                                )
                                actual_resume_count = ru_count_result.scalar() or 0
                                ru_quota = quotas.get("RU")
                                if ru_quota and isinstance(ru_quota, dict):
                                    sub = ru_quota.get("subscription", {})
                                    if sub:
                                        limit_val = sub.get("limit", 0)
                                        numeric_limit = int(limit_val) if isinstance(limit_val, (int, float)) else 0
                                        is_unlimited_ru = str(limit_val).lower() == "unlimited"

                                        # Only update sub.used — new API has no sub.remaining or sub.percentage
                                        sub["used"] = actual_resume_count

                                        # Recalculate top-level fields to match new API format
                                        addon_purchased = (ru_quota.get("addon") or {}).get("total_purchased", 0) or 0
                                        addon_consumed = (ru_quota.get("addon") or {}).get("total_consumed", 0) or 0
                                        addon_remaining = max(0, addon_purchased - addon_consumed)
                                        if is_unlimited_ru:
                                            ru_quota["total_remaining"] = "unlimited"
                                            ru_quota["percentage"] = 0
                                            ru_quota["remain_percentage"] = 100
                                        else:
                                            total_capacity = numeric_limit + int(addon_purchased)
                                            total_remaining = max(0, total_capacity - actual_resume_count)
                                            ru_quota["total_remaining"] = total_remaining
                                            ru_quota["percentage"] = round((actual_resume_count / total_capacity) * 100, 2) if total_capacity > 0 else 0
                                            ru_quota["remain_percentage"] = round(100 - ru_quota["percentage"], 2)
                                        print(f"[USAGE] RU override: used={actual_resume_count}, limit={limit_val}, total_remaining={ru_quota['total_remaining']}")
                            except Exception as ru_err:
                                print(f"[USAGE] RU count override failed: {ru_err}")

                            # Override max_seats "used" with actual active user count
                            try:
                                user_count_result = await tenant_db.execute(
                                    text("SELECT COUNT(*) FROM users WHERE is_active = true")
                                )
                                actual_user_count = user_count_result.scalar() or 0
                                seats_quota = quotas.get("max_seats")
                                if seats_quota and isinstance(seats_quota, dict):
                                    sub = seats_quota.get("subscription", {})
                                    if sub:
                                        limit_val = sub.get("limit", 0)
                                        numeric_limit = int(limit_val) if isinstance(limit_val, (int, float)) else 0
                                        is_unlimited_seats = str(limit_val).lower() == "unlimited"

                                        # Only update sub.used — new API has no sub.remaining or sub.percentage
                                        sub["used"] = actual_user_count

                                        # Recalculate top-level fields to match new API format
                                        addon_purchased = (seats_quota.get("addon") or {}).get("total_purchased", 0) or 0
                                        addon_consumed = (seats_quota.get("addon") or {}).get("total_consumed", 0) or 0
                                        addon_remaining = max(0, addon_purchased - addon_consumed)
                                        if is_unlimited_seats:
                                            seats_quota["total_remaining"] = "unlimited"
                                            seats_quota["percentage"] = 0
                                            seats_quota["remain_percentage"] = 100
                                            seats_quota["status"] = "OK"
                                        else:
                                            total_capacity = numeric_limit + int(addon_purchased)
                                            total_remaining = max(0, total_capacity - actual_user_count)
                                            seats_quota["total_remaining"] = total_remaining
                                            seats_quota["percentage"] = round((actual_user_count / total_capacity) * 100, 2) if total_capacity > 0 else 0
                                            seats_quota["remain_percentage"] = round(100 - seats_quota["percentage"], 2)
                                            # Fix status if addon covers the overage
                                            if total_remaining > 0 and seats_quota.get("status") == "EXCEEDED":
                                                seats_quota["status"] = "OK"
                                        print(f"[USAGE] max_seats override: used={actual_user_count}, limit={limit_val}, addon_remaining={addon_remaining}, total_remaining={seats_quota['total_remaining']}")
                            except Exception as seats_err:
                                print(f"[USAGE] max_seats count override failed: {seats_err}")

                            # Commit the ALTER TABLE DDL (addon columns) now that all reads are done
                            try:
                                await tenant_db.commit()
                            except Exception:
                                await tenant_db.rollback()

                    except Exception as local_err:
                        import traceback
                        print(f"[USAGE] Could not fetch local data: {local_err}")
                        traceback.print_exc()

                    # Add isolation_type only if plan_info exists (subscribed users)
                    # For free trial users (plan_info is null), isolation_type stays null
                    plan_info = api_data.get("plan_info")
                    if plan_info:
                        api_data["isolation_type"] = plan_info.get("isolation_type")
                        print(f"[USAGE] isolation_type from plan_info: {api_data.get('isolation_type')}")
                    else:
                        api_data["isolation_type"] = None
                        print(f"[USAGE] Free trial user - isolation_type set to null")

                    return {
                        "status": "success",
                        "data": api_data,
                        "meta": {
                            "timestamp": tz_now().isoformat() + "Z",
                            "source": "admin_api",
                        }
                    }
                else:
                    print(f"[USAGE] Admin API returned incomplete data")
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Admin API returned incomplete quota data"
                    )
            else:
                print(f"[USAGE] Admin API returned {response.status_code}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Admin API returned error: {response.status_code}"
                )

    except HTTPException:
        raise
    except httpx.RequestError as e:
        print(f"[USAGE] Admin API error: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Cannot connect to Admin API: {str(e)}"
        )
    except Exception as e:
        print(f"[USAGE] Unexpected error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unexpected error: {str(e)}"
        )

