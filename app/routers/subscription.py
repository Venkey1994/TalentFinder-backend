"""
Subscription & Usage Router
Provides endpoints for subscription management and usage tracking.

Usage is tracked locally in the database based on plan quotas.
Plans data is fetched from external TalentFlow API.

Quota Types:
- RU: Resume Upload
- RS: Resume Scoring
- AS: Assessment
- AIU: AI Interview Unit
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel
import httpx

from app.dependencies import get_current_user, CurrentUser
from app.database import get_db
from app.services.usage_tracking import UsageTrackingService, QuotaType
from app.config import settings

# External API URL (from settings)
ADMIN_API_URL = settings.ADMIN_API_URL


router = APIRouter()


# ============================================================
# PUBLIC ENDPOINTS (No authentication required)
# ============================================================

@router.get("/public/plans")
async def get_public_plans():
    """
    Get list of available plans (public endpoint - no auth required).
    Fetches from external TalentFlow API.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(f"{ADMIN_API_URL}/public/plans")

            if response.status_code == 200:
                data = response.json()
                return {
                    "status": "success",
                    "data": data.get("data", data)
                }
            else:
                print(f"[PLANS] External API returned status {response.status_code}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch plans from external API"
                )
    except httpx.RequestError as e:
        print(f"[PLANS] Error fetching plans from external API: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Plans service temporarily unavailable"
        )


@router.get("/public/free-trial")
async def get_free_trial_settings(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get free trial quota status for current tenant.
    Returns quota data in same format as /usage/quota-status for consistency.
    """
    from sqlalchemy import text

    try:
        # Get tenant's trial quota info from local database
        result = await db.execute(
            text("""
                SELECT
                    trial_credits_ru, trial_credits_rs, trial_credits_as, trial_credits_aiu,
                    trial_start_date, trial_end_date, plan_id, user_limit, storage_limit_gb,
                    name, status
                FROM tenants WHERE id = :tenant_id
            """),
            {"tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if row:
            trial_ru = row[0] or 100
            trial_rs = row[1] or 100
            trial_as = row[2] or 10
            trial_aiu = row[3] or 10
            trial_start = row[4]
            trial_end = row[5]
            plan_id = row[6] or 1
            user_limit = row[7] or 5
            storage_limit = row[8] or 5
            tenant_name = row[9] or "Tenant"
            tenant_status = row[10] or "trial"

            # Calculate days remaining
            from datetime import datetime
            days_remaining = None
            if trial_end:
                try:
                    if hasattr(trial_end, 'date'):
                        trial_end_date = trial_end.date() if hasattr(trial_end, 'date') else trial_end
                    else:
                        trial_end_date = trial_end
                    days_remaining = max(0, (trial_end_date - datetime.utcnow().date()).days)
                except:
                    days_remaining = 14

            return {
                "status": "success",
                "data": {
                    "tenant_id": str(current_user.tenant_id),
                    "tenant_name": tenant_name,
                    "plan_name": "Free Trial",
                    "is_trial": True,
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
                        "max_jobs": {
                            "subscription": {"limit": 10, "used": 0, "remaining": 10, "percentage": 0},
                            "total_remaining": 10,
                            "status": "OK"
                        },
                    },
                    "alerts": [f"You are on a Free Trial. {days_remaining} days remaining." if days_remaining else "You are on a Free Trial."],
                    "billing_period": {
                        "start": trial_start.isoformat() if trial_start else None,
                        "end": trial_end.isoformat() if trial_end else None,
                    }
                }
            }
        else:
            # Fallback to external API if tenant not found locally
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{ADMIN_API_URL}/public/settings/free-trial")

                if response.status_code == 200:
                    data = response.json()
                    return {
                        "status": "success",
                        "data": data.get("data", data)
                    }
                else:
                    raise HTTPException(
                        status_code=response.status_code,
                        detail="Failed to fetch free trial settings"
                    )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[FREE-TRIAL] Error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error fetching free trial quotas: {str(e)}"
        )


# ============================================================
# AUTHENTICATED ENDPOINTS
# ============================================================

class CheckQuotaRequest(BaseModel):
    """Request to check if quota is available"""
    quota_type: str  # RU, RS, AS, AIU
    amount: int = 1


@router.get("/current")
async def get_current_subscription(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current subscription/plan information for the tenant.
    """
    result = await db.execute(
        text("""
            SELECT plan_id, name, status, trial_start_date, trial_end_date
            FROM tenants WHERE id = :tenant_id
        """),
        {"tenant_id": current_user.tenant_id}
    )
    tenant = result.fetchone()

    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    plan_id = tenant[0] or 1

    # Get plan details
    plan_names = {
        1: {"name": "Free Trial", "tier": "FREE", "price": 0},
        2: {"name": "Professional", "tier": "PROFESSIONAL", "price": 599},
        21: {"name": "Intermediate", "tier": "PROFESSIONAL", "price": 6700},
        3: {"name": "Enterprise", "tier": "ENTERPRISE", "price": 2999},
    }
    plan_info = plan_names.get(plan_id, plan_names[1])

    # Get quota summary
    usage_service = UsageTrackingService(db)
    quota_status = await usage_service.get_all_quotas_status(current_user.tenant_id, plan_id)

    return {
        "status": "success",
        "data": {
            "plan_id": plan_id,
            "plan_name": plan_info["name"],
            "plan_tier": plan_info["tier"],
            "price": plan_info["price"],
            "billing_interval": "MONTHLY",
            "subscription_status": tenant[2] or "ACTIVE",
            "trial_start_date": tenant[3].isoformat() if tenant[3] else None,
            "trial_end_date": tenant[4].isoformat() if tenant[4] else None,
            "quotas": quota_status["quotas"],
        }
    }


@router.get("/usage")
async def get_usage_summary(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get usage summary for the current billing period.
    """
    result = await db.execute(
        text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
        {"tenant_id": current_user.tenant_id}
    )
    tenant = result.fetchone()
    plan_id = tenant[0] if tenant else 1

    usage_service = UsageTrackingService(db)

    # Get usage for each quota type
    from datetime import datetime, timedelta
    period_start = datetime.utcnow() - timedelta(days=30)

    ru_count = await usage_service.get_usage_count(current_user.tenant_id, QuotaType.RESUME_UPLOAD, period_start)
    rs_count = await usage_service.get_usage_count(current_user.tenant_id, QuotaType.RESUME_SCORING, period_start)
    as_count = await usage_service.get_usage_count(current_user.tenant_id, QuotaType.ASSESSMENT, period_start)
    aiu_count = await usage_service.get_usage_count(current_user.tenant_id, QuotaType.AI_INTERVIEW, period_start)

    total_units = ru_count + rs_count + as_count + aiu_count

    return {
        "status": "success",
        "data": {
            "period": "Last 30 Days",
            "total_units": total_units,
            "breakdown": {
                "resume_upload": {"units": ru_count, "count": ru_count},
                "resume_scoring": {"units": rs_count, "count": rs_count},
                "assessment": {"units": as_count, "count": as_count},
                "ai_interview": {"units": aiu_count, "count": aiu_count},
            }
        }
    }


@router.get("/quotas")
async def get_quota_status(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current quota status for all quota types.
    Based on tenant's plan and actual usage.
    """
    result = await db.execute(
        text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
        {"tenant_id": current_user.tenant_id}
    )
    tenant = result.fetchone()
    plan_id = tenant[0] if tenant else 1

    usage_service = UsageTrackingService(db)
    quota_status = await usage_service.get_all_quotas_status(current_user.tenant_id, plan_id)

    return {
        "status": "success",
        "data": quota_status
    }


@router.get("/quota-summary")
async def get_quota_summary(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get summary of all quotas with upgrade recommendations.
    Shows remaining points for each quota type based on plan.
    """
    result = await db.execute(
        text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
        {"tenant_id": current_user.tenant_id}
    )
    tenant = result.fetchone()
    plan_id = tenant[0] if tenant else 1

    usage_service = UsageTrackingService(db)
    quota_status = await usage_service.get_all_quotas_status(current_user.tenant_id, plan_id)

    return {
        "status": "success",
        "data": quota_status
    }


@router.post("/check-quota")
async def check_quota_availability(
    request: CheckQuotaRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Check if tenant has sufficient quota for an operation.
    Returns quota status and whether upgrade is needed.

    Quota Types:
    - RU: Resume Upload
    - RS: Resume Scoring
    - AS: Assessment
    - AIU: AI Interview Unit
    """
    result = await db.execute(
        text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
        {"tenant_id": current_user.tenant_id}
    )
    tenant = result.fetchone()
    plan_id = tenant[0] if tenant else 1

    # Map string to QuotaType enum
    quota_type_map = {
        "RU": QuotaType.RESUME_UPLOAD,
        "RS": QuotaType.RESUME_SCORING,
        "AS": QuotaType.ASSESSMENT,
        "AIU": QuotaType.AI_INTERVIEW,
    }

    quota_type = quota_type_map.get(request.quota_type.upper())
    if not quota_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid quota type: {request.quota_type}. Valid types: RU, RS, AS, AIU"
        )

    usage_service = UsageTrackingService(db)
    check_result = await usage_service.check_quota(
        current_user.tenant_id, plan_id, quota_type, request.amount
    )

    # Determine if upgrade is needed (less than 10% remaining or no quota)
    remaining = check_result.get("remaining", 0)
    limit = check_result.get("limit", 0)
    percentage_used = ((limit - remaining) / limit * 100) if limit > 0 else 0
    needs_upgrade = remaining <= (limit * 0.1) if limit > 0 else False

    return {
        "status": "success",
        "data": {
            "has_quota": check_result.get("has_quota", True),
            "remaining": remaining,
            "limit": limit,
            "used": check_result.get("used", 0),
            "percentage_used": round(percentage_used, 1),
            "needs_upgrade": needs_upgrade or not check_result.get("has_quota", True),
            "message": check_result.get("message", "")
        }
    }


@router.get("/plans")
async def get_available_plans(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get list of available plans for upgrade.
    Fetches from external TalentFlow API.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(f"{ADMIN_API_URL}/public/plans")

            if response.status_code == 200:
                data = response.json()
                return {
                    "status": "success",
                    "data": data.get("data", data)
                }
            else:
                print(f"[PLANS] External API returned status {response.status_code}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch plans from external API"
                )
    except httpx.RequestError as e:
        print(f"[PLANS] Error fetching plans from external API: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Plans service temporarily unavailable"
        )


@router.get("/history")
async def get_usage_history(
    limit: int = 50,
    offset: int = 0,
    quota_type: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get detailed usage history.
    """
    usage_service = UsageTrackingService(db)

    qt = None
    if quota_type:
        quota_type_map = {
            "RU": QuotaType.RESUME_UPLOAD,
            "RS": QuotaType.RESUME_SCORING,
            "AS": QuotaType.ASSESSMENT,
            "AIU": QuotaType.AI_INTERVIEW,
        }
        qt = quota_type_map.get(quota_type.upper())

    history = await usage_service.get_usage_history(
        current_user.tenant_id, limit, offset, qt
    )

    return {
        "status": "success",
        "data": history
    }
