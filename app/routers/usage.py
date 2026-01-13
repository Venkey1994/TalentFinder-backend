"""
Usage Router
Proxies usage tracking to admin API and manages local usage records.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional, Dict, Any
from uuid import UUID
from datetime import datetime
import httpx
from sqlalchemy import text

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager
from app.services.usage_tracking import (
    UsageTrackingService,
    QuotaType,
    track_usage_external,
    check_quota_external,
)
from app.config import settings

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

    Returns (from external API):
    - is_trial: true/false
    - quota_source: "FREE_TRIAL" or "SUBSCRIPTION_PLAN"
    - plan_name: "Free Trial (STANDARD)" or "Professional" etc.
    - trial_info: Trial details + credits (if trial)
    - plan_info: Plan ID, name, tier (if subscription)
    - quotas: RU, RS, AS, AIU, max_jobs, max_seats with subscription + addon details
    - billing_period: start/end dates
    """
    tenant_id = str(current_user.tenant_id)

    # Import here to avoid circular imports
    from sqlalchemy import text
    from app.database import AsyncSessionLocal

    # Call external admin API - SINGLE SOURCE OF TRUTH for all quota/addon data
    try:
        print(f"[USAGE] Calling admin API for tenant {tenant_id}")
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status",
            )

            if response.status_code == 200:
                data = response.json()
                api_data = data.get("data", data)

                # Check if external API returned valid data
                quota_source = api_data.get("quota_source", "")
                plan_name = api_data.get("plan_name", "")

                if quota_source and plan_name:
                    print(f"[USAGE] Admin API success: source={quota_source}, plan={plan_name}, is_trial={api_data.get('is_trial')}")

                    # CRITICAL FIX: Override is_trial based on LOCAL plan_id (landlord DB is source of truth)
                    try:
                        async with AsyncSessionLocal() as landlord_db:
                            plan_check = await landlord_db.execute(
                                text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
                                {"tenant_id": current_user.tenant_id}
                            )
                            plan_row = plan_check.fetchone()
                            if plan_row:
                                local_plan_id = plan_row[0] or 1
                                local_is_trial = local_plan_id == 1
                                local_subscription_status = "trial" if local_is_trial else "active"

                                # Override Admin API values with local truth
                                if api_data.get('is_trial') != local_is_trial:
                                    print(f"[USAGE] OVERRIDING is_trial: Admin API said {api_data.get('is_trial')}, local plan_id={local_plan_id} says is_trial={local_is_trial}")
                                    api_data['is_trial'] = local_is_trial
                                    api_data['subscription_status'] = local_subscription_status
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
                            # PostgreSQL requires separate ALTER TABLE statements for each column
                            try:
                                for col in ["addon_credits_ru", "addon_credits_rs", "addon_credits_as", "addon_credits_aiu", "addon_credits_seats", "addon_credits_jobs"]:
                                    try:
                                        await tenant_db.execute(text(f"ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS {col} INTEGER DEFAULT 0"))
                                    except Exception:
                                        pass  # Column may already exist
                                await tenant_db.commit()
                            except Exception as alter_err:
                                print(f"[USAGE] Addon columns check: {alter_err}")
                                await tenant_db.rollback()

                            # Query plan dates AND addon credits (separate from plan limits)
                            # Use try/catch to handle case where addon columns don't exist yet
                            cs_row = None
                            local_max_ru = local_max_rs = local_max_as = local_max_aiu = local_max_seats = local_max_jobs = 0
                            try:
                                cs_result = await tenant_db.execute(
                                    text("""SELECT plan_start_date, plan_expiry_date, subscription_status, current_plan_name,
                                            COALESCE(addon_credits_ru, 0), COALESCE(addon_credits_rs, 0),
                                            COALESCE(addon_credits_as, 0), COALESCE(addon_credits_aiu, 0),
                                            COALESCE(addon_credits_seats, 0), COALESCE(addon_credits_jobs, 0)
                                            FROM company_settings LIMIT 1""")
                                )
                                cs_row = cs_result.fetchone()
                            except Exception as addon_err:
                                # Addon columns don't exist, query without them
                                print(f"[USAGE] Addon columns not found, using basic query: {addon_err}")
                                await tenant_db.rollback()
                                try:
                                    cs_result = await tenant_db.execute(
                                        text("""SELECT plan_start_date, plan_expiry_date, subscription_status, current_plan_name
                                                FROM company_settings LIMIT 1""")
                                    )
                                    basic_row = cs_result.fetchone()
                                    if basic_row:
                                        # Create a tuple with the basic fields + zeros for addon credits
                                        cs_row = (basic_row[0], basic_row[1], basic_row[2], basic_row[3], 0, 0, 0, 0, 0, 0)
                                except Exception as basic_err:
                                    print(f"[USAGE] Basic company_settings query failed: {basic_err}")
                            if cs_row:
                                local_plan_start = cs_row[0]
                                local_plan_end = cs_row[1]
                                local_status = cs_row[2]
                                local_plan_name = cs_row[3]
                                # These are now ADDON credits only, not plan limits
                                local_max_ru = cs_row[4]
                                local_max_rs = cs_row[5]
                                local_max_as = cs_row[6]
                                local_max_aiu = cs_row[7]
                                local_max_seats = cs_row[8]
                                local_max_jobs = cs_row[9]
                                print(f"[USAGE] Addon credits from company_settings: RU={local_max_ru}, RS={local_max_rs}, AS={local_max_as}, AIU={local_max_aiu}, seats={local_max_seats}, jobs={local_max_jobs}")

                                # Override plan dates
                                if local_plan_start and local_plan_end:
                                    print(f"[USAGE] Overriding with local plan dates: start={local_plan_start}, end={local_plan_end}")
                                    api_data["plan_start_date"] = local_plan_start.isoformat() + "Z" if hasattr(local_plan_start, 'isoformat') else str(local_plan_start)
                                    api_data["plan_expiry_date"] = local_plan_end.isoformat() + "Z" if hasattr(local_plan_end, 'isoformat') else str(local_plan_end)
                                    api_data["billing_period"] = {
                                        "start": api_data["plan_start_date"],
                                        "end": api_data["plan_expiry_date"],
                                    }
                                if local_status:
                                    api_data["subscription_status"] = local_status
                                if local_plan_name:
                                    api_data["plan_name"] = local_plan_name

                                # Add addon credits to quotas (merge with external API limits)
                                quotas = api_data.get("quotas", {})

                                # Helper function to safely add addon credits to a quota
                                def add_addon_credits(quota_dict, addon_amount, quota_name):
                                    if not addon_amount or addon_amount <= 0:
                                        return

                                    # Ensure subscription dict exists
                                    if "subscription" not in quota_dict:
                                        quota_dict["subscription"] = {
                                            "limit": quota_dict.get("limit", 0),
                                            "used": quota_dict.get("used", 0),
                                            "remaining": quota_dict.get("remaining", 0),
                                            "percentage": quota_dict.get("percentage", 0)
                                        }

                                    # Ensure addon dict exists
                                    if "addon" not in quota_dict:
                                        quota_dict["addon"] = {"remaining": 0, "total_purchased": 0, "total_consumed": 0}

                                    # Add credits to addon section
                                    quota_dict["addon"]["remaining"] = quota_dict["addon"].get("remaining", 0) + addon_amount
                                    quota_dict["addon"]["total_purchased"] = quota_dict["addon"].get("total_purchased", 0) + addon_amount

                                    # Update total remaining
                                    quota_dict["total_remaining"] = quota_dict.get("total_remaining", 0) + addon_amount

                                    print(f"[USAGE] Added {addon_amount} addon credits to {quota_name} quota (addon remaining: {quota_dict['addon']['remaining']}, total_remaining: {quota_dict['total_remaining']})")

                                # Add addon credits for each quota type
                                # Create quota entry if it doesn't exist (in case external API doesn't return it)
                                for qt in ["RU", "RS", "AS", "AIU", "max_seats", "max_jobs"]:
                                    if qt not in quotas:
                                        quotas[qt] = {
                                            "subscription": {"limit": 0, "used": 0, "remaining": 0, "percentage": 0},
                                            "addon": {"remaining": 0, "total_purchased": 0, "total_consumed": 0},
                                            "total_remaining": 0,
                                            "status": "OK"
                                        }

                                add_addon_credits(quotas["RU"], local_max_ru, "RU")
                                add_addon_credits(quotas["RS"], local_max_rs, "RS")
                                add_addon_credits(quotas["AS"], local_max_as, "AS")
                                add_addon_credits(quotas["AIU"], local_max_aiu, "AIU")
                                add_addon_credits(quotas["max_seats"], local_max_seats, "max_seats")
                                add_addon_credits(quotas["max_jobs"], local_max_jobs, "max_jobs")

                                # FALLBACK: If Admin API returns 0 limits, use local trial credits from landlord DB
                                # This handles the case where Admin API doesn't have correct subscription data
                                try:
                                    async with AsyncSessionLocal() as landlord_db:
                                        landlord_result = await landlord_db.execute(
                                            text("""SELECT trial_credits_ru, trial_credits_rs, trial_credits_as, trial_credits_aiu
                                                    FROM tenants WHERE id = :tenant_id"""),
                                            {"tenant_id": current_user.tenant_id}
                                        )
                                        landlord_row = landlord_result.fetchone()
                                        if landlord_row:
                                            fallback_limits = {
                                                "RU": landlord_row[0] or 100,
                                                "RS": landlord_row[1] or 100,
                                                "AS": landlord_row[2] or 10,  # Default 10 AS units
                                                "AIU": landlord_row[3] or 25,
                                            }

                                            # Also get ACTUAL local consumption from tenant_unit_pools for accurate "used" count
                                            local_used = {}
                                            try:
                                                pool_result = await landlord_db.execute(
                                                    text("""SELECT unit_type, COALESCE(total_consumed, 0) as used
                                                            FROM tenant_unit_pools WHERE tenant_id = :tenant_id"""),
                                                    {"tenant_id": current_user.tenant_id}
                                                )
                                                for pool_row in pool_result.fetchall():
                                                    local_used[pool_row[0]] = float(pool_row[1])
                                                print(f"[USAGE] Local consumption from tenant_unit_pools: {local_used}")
                                            except Exception as pool_err:
                                                print(f"[USAGE] Could not fetch local consumption: {pool_err}")

                                            for qt, fallback_limit in fallback_limits.items():
                                                if qt in quotas:
                                                    sub = quotas[qt].get("subscription", {})
                                                    # If Admin API returned 0 or missing limit, use fallback
                                                    current_limit = sub.get("limit", 0)
                                                    if current_limit == 0 or current_limit is None:
                                                        sub["limit"] = fallback_limit

                                                    # Use local "used" count if available (more accurate than Admin API)
                                                    if qt in local_used:
                                                        sub["used"] = local_used[qt]

                                                    sub["remaining"] = max(0, sub.get("limit", fallback_limit) - sub.get("used", 0))
                                                    quotas[qt]["subscription"] = sub
                                                    quotas[qt]["total_remaining"] = sub["remaining"] + quotas[qt].get("addon", {}).get("remaining", 0)
                                                    print(f"[USAGE] Updated {qt}: limit={sub.get('limit')}, used={sub.get('used')}, remaining={quotas[qt]['total_remaining']}")
                                except Exception as fallback_err:
                                    print(f"[USAGE] Could not fetch fallback limits: {fallback_err}")

                                api_data["quotas"] = quotas
                    except Exception as local_err:
                        import traceback
                        print(f"[USAGE] Could not fetch local data: {local_err}")
                        traceback.print_exc()

                    return {
                        "status": "success",
                        "data": api_data,
                        "meta": {
                            "timestamp": datetime.utcnow().isoformat() + "Z",
                            "source": "admin_api",
                        }
                    }
                else:
                    print(f"[USAGE] Admin API returned incomplete data, trying local fallback")
            else:
                print(f"[USAGE] Admin API returned {response.status_code}, trying local fallback")

    except httpx.RequestError as e:
        print(f"[USAGE] Admin API error: {e}, trying local fallback")
    except Exception as e:
        print(f"[USAGE] Unexpected error: {e}, trying local fallback")

    # FALLBACK: Get local trial quota data (for trial tenants or when external API fails)
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("""
                    SELECT
                        t.trial_credits_ru, t.trial_credits_rs, t.trial_credits_as, t.trial_credits_aiu,
                        t.trial_start_date, t.trial_end_date, t.status, t.plan_id,
                        t.user_limit, t.storage_limit_gb, t.name,
                        p.plan_name, p.plan_tier, p.base_price, p.billing_period,
                        t.created_at
                    FROM tenants t
                    LEFT JOIN plans p ON t.plan_id = p.id
                    WHERE t.id = :tenant_id
                """),
                {"tenant_id": current_user.tenant_id}
            )
            row = result.fetchone()

            if row:
                trial_ru = row[0] or 100
                trial_rs = row[1] or 100
                trial_as = row[2] or 50
                trial_aiu = row[3] or 25
                trial_start = row[4]
                trial_end = row[5]
                tenant_status = row[6] or 'trial'
                plan_id = row[7] or 1
                user_limit = row[8] or 5
                storage_limit = row[9] or 10
                created_at = row[15]  # created_at column

                # Get plan info from joined plans table
                plan_name = row[11] or "Free Trial"
                plan_tier = row[12] or "TRIAL"
                base_price = float(row[13]) if row[13] else 0.0
                billing_period = row[14] or "MONTHLY"

                # Try to get plan dates from tenant database (company_settings)
                plan_start_date = None
                plan_expiry_date = None
                try:
                    from app.tenant_db import TenantDatabaseManager
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        current_user.database_name,
                        current_user.schema_name,
                        current_user.database_host,
                        current_user.database_port,
                        current_user.isolation_type or "DATABASE",
                    ) as tenant_db:
                        cs_result = await tenant_db.execute(
                            text("SELECT plan_start_date, plan_expiry_date FROM company_settings LIMIT 1")
                        )
                        cs_row = cs_result.fetchone()
                        if cs_row:
                            plan_start_date = cs_row[0]
                            plan_expiry_date = cs_row[1]
                            print(f"[USAGE] Got plan dates from company_settings: start={plan_start_date}, end={plan_expiry_date}")
                except Exception as cs_err:
                    print(f"[USAGE] Could not fetch plan dates from tenant DB: {cs_err}")

                # Calculate trial dates if not set (use created_at as fallback)
                from datetime import timedelta
                if not trial_start and created_at:
                    trial_start = created_at
                if not trial_end and trial_start:
                    # Fetch trial days from Admin API
                    trial_days = 14  # Default fallback
                    try:
                        if ADMIN_API_URL:
                            async with httpx.AsyncClient(timeout=5.0, verify=False) as client:
                                response = await client.get(f"{ADMIN_API_URL}/public/settings/free-trial")
                                if response.status_code == 200:
                                    trial_data = response.json()
                                    trial_days = trial_data.get("data", {}).get("trial_days", 14)
                    except Exception as e:
                        print(f"[USAGE] Could not fetch trial days from Admin API: {e}, using default")
                    trial_end = trial_start + timedelta(days=trial_days)

                print(f"[USAGE] Using local fallback for tenant {tenant_id}, plan: {plan_name}")

                # Determine subscription status
                subscription_status = "trial" if plan_id == 1 else "active"
                if tenant_status:
                    subscription_status = tenant_status.lower()

                return {
                    "status": "success",
                    "data": {
                        "tenant_id": tenant_id,
                        "is_trial": plan_id == 1,
                        "quota_source": "FREE_TRIAL" if plan_id == 1 else "SUBSCRIPTION_PLAN",
                        "plan_name": plan_name,
                        "subscription_status": subscription_status,
                        "plan_info": {
                            "plan_id": plan_id,
                            "plan_name": plan_name,
                            "plan_tier": plan_tier,
                            "base_price": base_price,
                            "monthly_price": None,
                            "annual_price": None,
                            "billing_period": billing_period,
                        },
                        "trial_start_date": trial_start.isoformat() + "Z" if trial_start else None,
                        "trial_end_date": trial_end.isoformat() + "Z" if trial_end else None,
                        "plan_start_date": plan_start_date.isoformat() + "Z" if plan_start_date else None,
                        "plan_expiry_date": plan_expiry_date.isoformat() + "Z" if plan_expiry_date else None,
                        "billing_period": {
                            "start": (plan_start_date.isoformat() + "Z" if plan_start_date else trial_start.isoformat() + "Z") if (plan_start_date or trial_start) else None,
                            "end": (plan_expiry_date.isoformat() + "Z" if plan_expiry_date else trial_end.isoformat() + "Z") if (plan_expiry_date or trial_end) else None,
                        },
                        "quotas": {
                            "RU": {
                                "subscription": {"limit": trial_ru, "used": 0, "remaining": trial_ru, "percentage": 0},
                                "addon": {"total_purchased": 0, "total_consumed": 0, "remaining": 0},
                                "total_remaining": trial_ru,
                                "status": "OK"
                            },
                            "RS": {
                                "subscription": {"limit": trial_rs, "used": 0, "remaining": trial_rs, "percentage": 0},
                                "addon": {"remaining": 0},
                                "total_remaining": trial_rs,
                                "status": "OK"
                            },
                            "AS": {
                                "subscription": {"limit": trial_as, "used": 0, "remaining": trial_as, "percentage": 0},
                                "total_remaining": trial_as,
                                "status": "OK"
                            },
                            "AIU": {
                                "subscription": {"limit": trial_aiu, "used": 0, "remaining": trial_aiu, "percentage": 0},
                                "total_remaining": trial_aiu,
                                "status": "OK"
                            },
                            "storage_gb": {
                                "subscription": {"limit": storage_limit, "used": 0, "remaining": storage_limit, "percentage": 0},
                                "total_remaining": storage_limit,
                                "status": "OK"
                            },
                            "max_jobs": {
                                "subscription": {"limit": 10, "used": 0, "remaining": 10, "percentage": 0},
                                "total_remaining": 10,
                                "status": "OK"
                            },
                            "max_seats": {
                                "subscription": {"limit": user_limit, "used": 0, "remaining": user_limit, "percentage": 0},
                                "total_remaining": user_limit,
                                "status": "OK"
                            },
                        },
                        "alerts": []
                    },
                    "meta": {
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                        "source": "local_fallback",
                    }
                }

    except Exception as e:
        print(f"[USAGE] Local fallback error: {e}")

    # Final fallback with defaults
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Unable to fetch quota status"
    )
