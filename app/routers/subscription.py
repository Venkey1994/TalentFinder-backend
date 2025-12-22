"""
Subscription & Usage Router
Provides endpoints for subscription management and usage tracking.

Usage is tracked locally in the database based on plan quotas.
No external API calls - everything is plan-based.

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

from app.dependencies import get_current_user, CurrentUser
from app.database import get_db
from app.services.usage_tracking import UsageTrackingService, QuotaType


router = APIRouter()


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
    db: AsyncSession = Depends(get_db),
):
    """
    Get list of available plans for upgrade.
    """
    # Get all plan quotas
    result = await db.execute(
        text("""
            SELECT plan_id, quota_type, quota_name, quota_limit
            FROM plan_quotas
            ORDER BY plan_id, quota_type
        """)
    )
    rows = result.fetchall()

    # Group by plan
    plans_data = {}
    for row in rows:
        plan_id = row[0]
        if plan_id not in plans_data:
            plans_data[plan_id] = {"features": {}}
        plans_data[plan_id]["features"][row[1]] = {
            "name": row[2],
            "limit": row[3]
        }

    # Build plans list
    plan_info = {
        1: {"name": "Free Trial", "tier": "FREE", "price": 0},
        2: {"name": "Professional", "tier": "PROFESSIONAL", "price": 599},
        21: {"name": "Intermediate", "tier": "PROFESSIONAL", "price": 6700},
        3: {"name": "Enterprise", "tier": "ENTERPRISE", "price": 2999},
    }

    plans = []
    for plan_id, info in plan_info.items():
        plan = {
            "id": plan_id,
            "name": info["name"],
            "tier": info["tier"],
            "price": info["price"],
            "billing_interval": "MONTHLY",
            "features": plans_data.get(plan_id, {}).get("features", {})
        }
        plans.append(plan)

    return {
        "status": "success",
        "data": {
            "plans": plans
        }
    }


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
