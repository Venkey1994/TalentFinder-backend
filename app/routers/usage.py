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
        async with TenantDatabaseManager.get_tenant_session(
            current_user.database_name,
            current_user.database_host,
            current_user.database_port,
        ) as tenant_db:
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

            history = await service.get_usage_history(
                tenant_id=current_user.tenant_id,
                limit=limit,
                offset=offset,
                quota_type=qt_enum,
            )

            return UsageResponse(
                status="success",
                data=history,
            )

    except Exception as e:
        print(f"[USAGE] Error getting usage history: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get usage history: {str(e)}"
        )


@router.get("/quota-status")
async def get_quota_status(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get quota status for the current tenant.

    Calls external admin API (talentflowapi.mo.vc/api/v1/external/usage/{tenant_id}/quota-status)
    which automatically detects whether tenant is on Free Trial or Subscription Plan.

    Returns (from external API):
    - is_trial: true/false
    - quota_source: "FREE_TRIAL" or "SUBSCRIPTION_PLAN"
    - plan_name: "Free Trial (STANDARD)" or "Professional" etc.
    - trial_info: Trial details + credits (if trial)
    - plan_info: Plan ID, name, tier (if subscription)
    - quotas: RU, RS, AS, AIU with used/remaining/percentage
    """
    tenant_id = str(current_user.tenant_id)

    # Import here to avoid circular imports
    from sqlalchemy import text
    from app.database import AsyncSessionLocal

    # FIRST: Always try external admin API (handles both trial and subscription)
    try:
        print(f"[USAGE] Calling external API for tenant {tenant_id}")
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
                    print(f"[USAGE] External API success: source={quota_source}, plan={plan_name}, is_trial={api_data.get('is_trial')}")
                    return {
                        "status": "success",
                        "data": api_data,
                        "meta": {
                            "timestamp": datetime.utcnow().isoformat() + "Z",
                            "source": "admin_api",
                        }
                    }
                else:
                    print(f"[USAGE] External API returned incomplete data, trying local fallback")
            else:
                print(f"[USAGE] External API returned {response.status_code}, trying local fallback")

    except httpx.RequestError as e:
        print(f"[USAGE] External API error: {e}, trying local fallback")
    except Exception as e:
        print(f"[USAGE] Unexpected error: {e}, trying local fallback")

    # FALLBACK: Get local trial quota data (for trial tenants or when external API fails)
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("""
                    SELECT
                        trial_credits_ru, trial_credits_rs, trial_credits_as, trial_credits_aiu,
                        trial_start_date, trial_end_date, status, plan_id,
                        user_limit, storage_limit_gb, name
                    FROM tenants WHERE id = :tenant_id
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

                # Determine plan name and base price based on plan_id
                plan_config = {
                    1: {"name": "Free Trial (STANDARD)", "tier": "TRIAL", "base_price": 0.0},
                    2: {"name": "Professional", "tier": "PROFESSIONAL", "base_price": 15000.0},
                    21: {"name": "Intermediate", "tier": "INTERMEDIATE", "base_price": 8000.0},
                    3: {"name": "Enterprise", "tier": "ENTERPRISE", "base_price": 50000.0},
                }
                config = plan_config.get(plan_id, plan_config[1])
                plan_name = config["name"]
                plan_tier = config["tier"]
                base_price = config["base_price"]

                print(f"[USAGE] Using local fallback for tenant {tenant_id}, plan: {plan_name}")

                return {
                    "status": "success",
                    "data": {
                        "tenant_id": tenant_id,
                        "is_trial": plan_id == 1,
                        "quota_source": "FREE_TRIAL" if plan_id == 1 else "SUBSCRIPTION_PLAN",
                        "plan_name": plan_name,
                        "plan_info": {
                            "plan_id": plan_id,
                            "plan_name": plan_name,
                            "plan_tier": plan_tier,
                            "base_price": base_price,
                            "monthly_price": None,
                            "annual_price": None,
                            "billing_period": "MONTHLY",
                        },
                        "billing_period": {
                            "start": trial_start.isoformat() + "Z" if trial_start else None,
                            "end": trial_end.isoformat() + "Z" if trial_end else None,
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
