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
)
from app.config import settings

# External Admin API URL
ADMIN_API_URL = "https://talentflowapi.mo.vc/api/v1"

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

    First tries external admin API, then falls back to local tenant data for free trial users.

    Returns comprehensive quota information including:
    - RU: Resume Upload
    - RS: Resume Scoring
    - AS: Assessments
    - AIU: AI Interview
    - ST: Resume Storage (MB)

    Each quota includes: used, limit, remaining, usage_percentage, status
    Status thresholds: normal (<80%), warning (80-95%), critical (95-100%), exceeded (>100%)
    """
    from app.database import get_db
    from sqlalchemy import text

    tenant_id = str(current_user.tenant_id)

    # Helper function to get local trial quota data
    async def get_local_trial_quotas():
        """Get quota data from local tenant record for free trial users"""
        from app.database import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    text("""
                        SELECT
                            trial_credits_ru, trial_credits_rs, trial_credits_as, trial_credits_aiu,
                            trial_start_date, trial_end_date, status, plan_id,
                            user_limit, storage_limit_gb
                        FROM tenants WHERE id = :tenant_id
                    """),
                    {"tenant_id": current_user.tenant_id}
                )
                row = result.fetchone()

                if row:
                    trial_ru = row[0] or 100  # Default trial limits
                    trial_rs = row[1] or 100
                    trial_as = row[2] or 10
                    trial_aiu = row[3] or 10
                    trial_start = row[4]
                    trial_end = row[5]
                    status = row[6] or 'trial'
                    plan_id = row[7] or 1
                    user_limit = row[8] or 5
                    storage_limit = row[9] or 5

                    # Calculate days remaining
                    days_remaining = None
                    if trial_end:
                        from datetime import datetime
                        days_remaining = max(0, (trial_end - datetime.utcnow().date()).days if hasattr(trial_end, 'days') else (trial_end - datetime.utcnow()).days)

                    # For now, assume 0 used (can be enhanced to track actual usage)
                    return {
                        "tenant_id": tenant_id,
                        "plan_name": "Free Trial" if plan_id == 1 else f"Plan {plan_id}",
                        "is_trial": plan_id == 1 or status == 'trial',
                        "trial_days_remaining": days_remaining,
                        "quotas": {
                            "RU": {
                                "subscription": {"limit": trial_ru, "used": 0, "remaining": trial_ru, "percentage": 0},
                                "total_remaining": trial_ru,
                                "status": "OK"
                            },
                            "RS": {
                                "subscription": {"limit": trial_rs, "used": 0, "remaining": trial_rs, "percentage": 0},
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
                            "max_seats": {
                                "subscription": {"limit": user_limit, "used": 1, "remaining": user_limit - 1, "percentage": (1/user_limit)*100 if user_limit > 0 else 0},
                                "total_remaining": user_limit - 1,
                                "status": "OK"
                            },
                            "storage_gb": {
                                "subscription": {"limit": storage_limit, "used": 0, "remaining": storage_limit, "percentage": 0},
                                "total_remaining": storage_limit,
                                "status": "OK"
                            },
                        },
                        "alerts": ["You are on a Free Trial plan."] if plan_id == 1 else [],
                        "billing_period": {
                            "start": trial_start.isoformat() if trial_start else None,
                            "end": trial_end.isoformat() if trial_end else None,
                        }
                    }
        except Exception as e:
            print(f"[USAGE] Error getting local trial quotas: {e}")
        return None

    try:
        # FIRST: Try to get local quota data (works for all users including free trial)
        local_data = await get_local_trial_quotas()
        if local_data:
            print(f"[USAGE] Using local quota data for tenant {tenant_id}")
            return {
                "status": "success",
                "data": local_data,
                "meta": {
                    "timestamp": datetime.utcnow().isoformat() + "Z",
                    "source": "local",
                }
            }

        # FALLBACK: If local data not available, try external admin API
        print(f"[USAGE] Local quota not found, trying external API for tenant {tenant_id}")
        admin_token = getattr(settings, 'ADMIN_API_TOKEN', None)

        headers = {}
        if admin_token:
            headers["Authorization"] = f"Bearer {admin_token}"

        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status",
                headers=headers,
            )

            if response.status_code == 200:
                data = response.json()
                return {
                    "status": "success",
                    "data": data.get("data", data),
                    "meta": {
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                        "source": "admin_api",
                    }
                }
            else:
                print(f"[USAGE] External API returned status {response.status_code}")

                # Return a fallback response with default data
                return {
                    "status": "error",
                    "message": f"External API error: {response.status_code}",
                    "data": {
                        "tenant_id": tenant_id,
                        "quotas": {
                            "RU": {"subscription": {"limit": 100, "used": 0, "remaining": 100, "percentage": 0}, "status": "OK"},
                            "RS": {"subscription": {"limit": 100, "used": 0, "remaining": 100, "percentage": 0}, "status": "OK"},
                            "AS": {"subscription": {"limit": 10, "used": 0, "remaining": 10, "percentage": 0}, "status": "OK"},
                            "AIU": {"subscription": {"limit": 10, "used": 0, "remaining": 10, "percentage": 0}, "status": "OK"},
                        },
                        "overall_status": "unknown",
                        "alerts": ["Unable to fetch quota data from server."],
                    },
                    "meta": {
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                        "source": "fallback",
                    }
                }

    except httpx.RequestError as e:
        print(f"[USAGE] Error calling external API: {e}")

        # Try to get local trial quota data
        local_data = await get_local_trial_quotas()
        if local_data:
            return {
                "status": "success",
                "data": local_data,
                "meta": {
                    "timestamp": datetime.utcnow().isoformat() + "Z",
                    "source": "local_trial",
                }
            }

        # Return fallback data on network errors
        return {
            "status": "error",
            "message": "External API unavailable",
            "data": {
                "tenant_id": tenant_id,
                "quotas": {
                    "RU": {"subscription": {"limit": 100, "used": 0, "remaining": 100, "percentage": 0}, "status": "OK"},
                    "RS": {"subscription": {"limit": 100, "used": 0, "remaining": 100, "percentage": 0}, "status": "OK"},
                    "AS": {"subscription": {"limit": 10, "used": 0, "remaining": 10, "percentage": 0}, "status": "OK"},
                    "AIU": {"subscription": {"limit": 10, "used": 0, "remaining": 10, "percentage": 0}, "status": "OK"},
                },
                "overall_status": "unknown",
                "alerts": ["Unable to connect to quota server."],
            },
            "meta": {
                "timestamp": datetime.utcnow().isoformat() + "Z",
                "source": "fallback",
            }
        }
    except Exception as e:
        print(f"[USAGE] Unexpected error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get quota status: {str(e)}"
        )
