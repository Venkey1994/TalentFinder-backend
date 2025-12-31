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
    Returns local hardcoded plans as fallback when external API unavailable.
    """
    # First try external API
    if ADMIN_API_URL:
        try:
            async with httpx.AsyncClient(timeout=5.0, verify=False) as client:
                response = await client.get(f"{ADMIN_API_URL}/public/plans")

                if response.status_code == 200:
                    data = response.json()
                    return {
                        "status": "success",
                        "data": data.get("data", data)
                    }
        except Exception as e:
            print(f"[PLANS] External API failed, using local fallback: {e}")

    # Local fallback plans
    local_plans = [
        {
            "id": 1,
            "plan_name": "Free Trial",
            "plan_slug": "free-trial",
            "plan_tier": "TRIAL",
            "description": "14-day free trial with limited features",
            "billing_period": "MONTHLY",
            "base_price": 0,
            "monthly_price": 0,
            "currency": "INR",
            "is_active": True,
            "is_public": True,
            "is_featured": False,
            "display_order": 0,
            "trial_period_days": 14,
            "included_seats": 2,
            "features": [
                {"id": "1", "feature_key": "resume_upload", "feature_name": "Resume Upload", "is_enabled": True, "feature_category": "core"},
                {"id": "2", "feature_key": "resume_scoring", "feature_name": "AI Resume Scoring", "is_enabled": True, "feature_category": "core"},
                {"id": "3", "feature_key": "job_posting", "feature_name": "Job Postings", "is_enabled": True, "feature_category": "core"},
            ],
            "quotas": {
                "RU": 100,
                "RS": 100,
                "AS": 10,
                "AIU": 10,
                "max_jobs": 5,
                "max_seats": 2,
                "storage_gb": 5,
                "total_resume_storage": 500,
            }
        },
        {
            "id": 2,
            "plan_name": "Starter",
            "plan_slug": "starter",
            "plan_tier": "STARTER",
            "description": "Perfect for small teams and startups",
            "billing_period": "ANNUAL",
            "base_price": 4999,
            "monthly_price": 4999,
            "currency": "INR",
            "is_active": True,
            "is_public": True,
            "is_featured": False,
            "display_order": 1,
            "trial_period_days": 14,
            "included_seats": 5,
            "features": [
                {"id": "1", "feature_key": "resume_upload", "feature_name": "Resume Upload", "is_enabled": True, "feature_category": "core"},
                {"id": "2", "feature_key": "resume_scoring", "feature_name": "AI Resume Scoring", "is_enabled": True, "feature_category": "core"},
                {"id": "3", "feature_key": "job_posting", "feature_name": "Unlimited Job Postings", "is_enabled": True, "feature_category": "core"},
                {"id": "4", "feature_key": "assessments", "feature_name": "AI Assessments", "is_enabled": True, "feature_category": "ai"},
                {"id": "5", "feature_key": "email_support", "feature_name": "Email Support", "is_enabled": True, "feature_category": "support"},
            ],
            "quotas": {
                "RU": 500,
                "RS": 500,
                "AS": 50,
                "AIU": 25,
                "max_jobs": 25,
                "max_seats": 5,
                "storage_gb": 25,
                "total_resume_storage": 2500,
            }
        },
        {
            "id": 3,
            "plan_name": "Professional",
            "plan_slug": "professional",
            "plan_tier": "PROFESSIONAL",
            "description": "For growing businesses with advanced needs",
            "billing_period": "ANNUAL",
            "base_price": 9999,
            "monthly_price": 9999,
            "currency": "INR",
            "is_active": True,
            "is_public": True,
            "is_featured": True,
            "display_order": 2,
            "trial_period_days": 14,
            "included_seats": 15,
            "features": [
                {"id": "1", "feature_key": "resume_upload", "feature_name": "Unlimited Resume Upload", "is_enabled": True, "feature_category": "core"},
                {"id": "2", "feature_key": "resume_scoring", "feature_name": "AI Resume Scoring", "is_enabled": True, "feature_category": "core"},
                {"id": "3", "feature_key": "job_posting", "feature_name": "Unlimited Job Postings", "is_enabled": True, "feature_category": "core"},
                {"id": "4", "feature_key": "assessments", "feature_name": "AI Assessments", "is_enabled": True, "feature_category": "ai"},
                {"id": "5", "feature_key": "ai_interviews", "feature_name": "AI Video Interviews", "is_enabled": True, "feature_category": "ai"},
                {"id": "6", "feature_key": "analytics", "feature_name": "Advanced Analytics", "is_enabled": True, "feature_category": "analytics"},
                {"id": "7", "feature_key": "priority_support", "feature_name": "Priority Support", "is_enabled": True, "feature_category": "support"},
            ],
            "quotas": {
                "RU": 2000,
                "RS": 2000,
                "AS": 200,
                "AIU": 100,
                "max_jobs": 100,
                "max_seats": 15,
                "storage_gb": 100,
                "total_resume_storage": 10000,
            }
        },
        {
            "id": 4,
            "plan_name": "Enterprise",
            "plan_slug": "enterprise",
            "plan_tier": "ENTERPRISE",
            "description": "Custom solutions for large organizations",
            "billing_period": "ANNUAL",
            "base_price": 0,
            "monthly_price": 0,
            "currency": "INR",
            "is_active": True,
            "is_public": True,
            "is_featured": False,
            "display_order": 3,
            "trial_period_days": 0,
            "included_seats": 50,
            "features": [
                {"id": "1", "feature_key": "unlimited", "feature_name": "Unlimited Everything", "is_enabled": True, "feature_category": "core"},
                {"id": "2", "feature_key": "sso", "feature_name": "SSO & SAML Integration", "is_enabled": True, "feature_category": "security"},
                {"id": "3", "feature_key": "api_access", "feature_name": "Full API Access", "is_enabled": True, "feature_category": "integration"},
                {"id": "4", "feature_key": "custom_integrations", "feature_name": "Custom Integrations", "is_enabled": True, "feature_category": "integration"},
                {"id": "5", "feature_key": "dedicated_support", "feature_name": "Dedicated Account Manager", "is_enabled": True, "feature_category": "support"},
                {"id": "6", "feature_key": "sla", "feature_name": "99.9% SLA Guarantee", "is_enabled": True, "feature_category": "support"},
            ],
            "quotas": {
                "RU": 10000,
                "RS": 10000,
                "AS": 1000,
                "AIU": 500,
                "max_jobs": 500,
                "max_seats": 50,
                "storage_gb": 500,
                "total_resume_storage": 50000,
            }
        }
    ]

    return {
        "status": "success",
        "data": local_plans
    }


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
            SELECT t.plan_id, t.name, t.status, t.trial_start_date, t.trial_end_date,
                   p.plan_name, p.plan_tier, p.base_price, p.currency, p.billing_period
            FROM tenants t
            LEFT JOIN plans p ON t.plan_id = p.id
            WHERE t.id = :tenant_id
        """),
        {"tenant_id": current_user.tenant_id}
    )
    tenant = result.fetchone()

    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    plan_id = tenant[0] or 1
    plan_name = tenant[5] or "Free Trial"
    plan_tier = tenant[6] or "FREE"
    base_price = float(tenant[7]) if tenant[7] else 0
    currency = tenant[8] or "INR"
    billing_period = tenant[9] or "MONTHLY"

    # Get quota summary
    usage_service = UsageTrackingService(db)
    quota_status = await usage_service.get_all_quotas_status(current_user.tenant_id, plan_id)

    return {
        "status": "success",
        "data": {
            "plan_id": plan_id,
            "plan_name": plan_name,
            "plan_tier": plan_tier,
            "price": base_price,
            "currency": currency,
            "billing_interval": billing_period,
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


# ============================================================
# PLAN SELECTION / STRIPE SIMULATION ENDPOINT
# ============================================================

class SelectPlanRequest(BaseModel):
    """Request to select/upgrade a plan"""
    plan_id: int
    schema_per_tenant: bool = True
    database_per_tenant: bool = False
    external_transaction_id: Optional[str] = None
    billing_interval: str = "MONTHLY"  # MONTHLY or ANNUAL


@router.post("/{tenant_id}/select-plan")
async def select_plan(
    tenant_id: str,
    request: SelectPlanRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Select/Upgrade a plan - Simulates Stripe payment flow.

    This endpoint:
    1. Simulates a successful Stripe payment
    2. Updates tenant's plan in the database
    3. Updates company_settings with new plan details
    4. Returns transaction details
    """
    import uuid
    from datetime import datetime, timedelta

    print(f"[SELECT-PLAN] Processing plan selection for tenant {tenant_id}")
    print(f"[SELECT-PLAN] Request: {request}")

    try:
        # Verify tenant matches current user
        if str(current_user.tenant_id) != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot modify another tenant's subscription"
            )

        # Get plan details - try external API first, then local fallback
        plan_data = None

        # Try to fetch from external API
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=5.0, verify=False) as client:
                    response = await client.get(f"{ADMIN_API_URL}/public/plans")
                    if response.status_code == 200:
                        api_data = response.json()
                        plans_list = api_data.get("data", api_data)
                        for plan in plans_list:
                            if plan.get("id") == request.plan_id:
                                raw_quotas = plan.get("quotas", {})
                                plan_data = {
                                    "id": plan["id"],
                                    "plan_name": plan.get("plan_name", "Unknown"),
                                    "plan_tier": plan.get("plan_tier", "STANDARD"),
                                    "base_price": plan.get("base_price") or plan.get("monthly_price") or 0,
                                    "currency": plan.get("currency", "INR"),
                                    "quotas": {
                                        "RU": raw_quotas.get("RU", 100),
                                        "RS": raw_quotas.get("RS", 100),
                                        "AS": raw_quotas.get("AS", 10),
                                        "AIU": raw_quotas.get("AIU", 10),
                                        "max_jobs": raw_quotas.get("max_jobs", 10),
                                        "max_seats": raw_quotas.get("max_seats") or plan.get("included_seats", 5),
                                        "storage_gb": raw_quotas.get("storage_gb", 10),
                                    }
                                }
                                break
            except Exception as e:
                print(f"[SELECT-PLAN] External API error: {e}")

        # Local fallback plans
        if not plan_data:
            local_plans = [
                {"id": 1, "plan_name": "Free Trial", "plan_tier": "TRIAL", "base_price": 0, "currency": "INR",
                 "quotas": {"RU": 100, "RS": 100, "AS": 10, "AIU": 10, "max_jobs": 5, "max_seats": 2, "storage_gb": 5}},
                {"id": 2, "plan_name": "Starter", "plan_tier": "STARTER", "base_price": 4999, "currency": "INR",
                 "quotas": {"RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25}},
                {"id": 3, "plan_name": "Professional", "plan_tier": "PROFESSIONAL", "base_price": 9999, "currency": "INR",
                 "quotas": {"RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100}},
                {"id": 4, "plan_name": "Enterprise", "plan_tier": "ENTERPRISE", "base_price": 24999, "currency": "INR",
                 "quotas": {"RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500}},
                # Additional IDs for external API plans
                {"id": 20, "plan_name": "Starter", "plan_tier": "STARTER", "base_price": 4999, "currency": "INR",
                 "quotas": {"RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25}},
                {"id": 21, "plan_name": "Professional", "plan_tier": "PROFESSIONAL", "base_price": 9999, "currency": "INR",
                 "quotas": {"RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100}},
                {"id": 22, "plan_name": "Enterprise", "plan_tier": "ENTERPRISE", "base_price": 24999, "currency": "INR",
                 "quotas": {"RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500}},
            ]

            for plan in local_plans:
                if plan["id"] == request.plan_id:
                    plan_data = plan
                    break

        if not plan_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {request.plan_id} not found"
            )

        # Calculate pricing
        base_price = plan_data["base_price"]
        if request.billing_interval == "ANNUAL":
            # 20% discount for annual
            total_amount = int(base_price * 12 * 0.8)
        else:
            total_amount = base_price

        # Add database extra charge if selected
        if request.database_per_tenant:
            db_extra = 2000  # ₹2000/month extra for dedicated database
            if request.billing_interval == "ANNUAL":
                total_amount += db_extra * 12
            else:
                total_amount += db_extra

        # Generate Stripe-like transaction IDs
        stripe_payment_intent = f"pi_{uuid.uuid4().hex[:24]}"
        stripe_subscription_id = f"sub_{uuid.uuid4().hex[:24]}"
        invoice_number = f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

        # Calculate dates
        now = datetime.utcnow()
        if request.billing_interval == "ANNUAL":
            plan_end = now + timedelta(days=365)
        else:
            plan_end = now + timedelta(days=30)

        # Update tenant in landlord database
        await db.execute(
            text("""
                UPDATE tenants SET
                    plan_id = :plan_id,
                    status = 'ACTIVE'::tenantstatus,
                    trial_end_date = NULL,
                    user_limit = :user_limit,
                    storage_limit_gb = :storage_gb,
                    updated_at = :now
                WHERE id = :tenant_id
            """),
            {
                "plan_id": request.plan_id,
                "user_limit": plan_data["quotas"]["max_seats"],
                "storage_gb": plan_data["quotas"]["storage_gb"],
                "now": now,
                "tenant_id": current_user.tenant_id,
            }
        )
        await db.commit()
        print(f"[SELECT-PLAN] Updated tenant {tenant_id} to plan {request.plan_id}")

        # Update company_settings in tenant database
        try:
            from app.tenant_db import TenantDatabaseManager

            async with TenantDatabaseManager.get_tenant_session(
                current_user.database_name,
                current_user.database_host,
                current_user.database_port,
            ) as tenant_db:
                # Check if company_settings exists
                result = await tenant_db.execute(
                    text("SELECT id FROM company_settings LIMIT 1")
                )
                existing = result.fetchone()

                if existing:
                    await tenant_db.execute(
                        text("""
                            UPDATE company_settings SET
                                current_plan_id = :plan_id,
                                current_plan_name = :plan_name,
                                subscription_status = 'active',
                                status = 'active',
                                plan_start_date = :plan_start,
                                plan_expiry_date = :plan_end,
                                payment_status = 'success',
                                payment_reference = :payment_ref,
                                payment_method = 'stripe',
                                payment_attempted_at = :now,
                                max_seats = :max_seats,
                                max_jobs = :max_jobs,
                                max_resume_uploads = :max_ru,
                                max_resume_searches = :max_rs,
                                max_assessments = :max_as,
                                max_ai_interviews = :max_aiu,
                                storage_limit_gb = :storage_gb,
                                updated_at = :now
                            WHERE id = :id
                        """),
                        {
                            "plan_id": request.plan_id,
                            "plan_name": plan_data["plan_name"],
                            "plan_start": now,
                            "plan_end": plan_end,
                            "payment_ref": stripe_payment_intent,
                            "now": now,
                            "max_seats": plan_data["quotas"]["max_seats"],
                            "max_jobs": plan_data["quotas"]["max_jobs"],
                            "max_ru": plan_data["quotas"]["RU"],
                            "max_rs": plan_data["quotas"]["RS"],
                            "max_as": plan_data["quotas"]["AS"],
                            "max_aiu": plan_data["quotas"]["AIU"],
                            "storage_gb": plan_data["quotas"]["storage_gb"],
                            "id": existing[0],
                        }
                    )
                else:
                    await tenant_db.execute(
                        text("""
                            INSERT INTO company_settings (
                                tenant_id, current_plan_id, current_plan_name,
                                subscription_status, status, plan_start_date, plan_expiry_date,
                                payment_status, payment_reference, payment_method, payment_attempted_at,
                                max_seats, max_jobs, max_resume_uploads, max_resume_searches,
                                max_assessments, max_ai_interviews, storage_limit_gb,
                                created_at, updated_at
                            ) VALUES (
                                :tenant_id, :plan_id, :plan_name,
                                'active', 'active', :plan_start, :plan_end,
                                'success', :payment_ref, 'stripe', :now,
                                :max_seats, :max_jobs, :max_ru, :max_rs,
                                :max_as, :max_aiu, :storage_gb,
                                :now, :now
                            )
                        """),
                        {
                            "tenant_id": str(current_user.tenant_id),
                            "plan_id": request.plan_id,
                            "plan_name": plan_data["plan_name"],
                            "plan_start": now,
                            "plan_end": plan_end,
                            "payment_ref": stripe_payment_intent,
                            "now": now,
                            "max_seats": plan_data["quotas"]["max_seats"],
                            "max_jobs": plan_data["quotas"]["max_jobs"],
                            "max_ru": plan_data["quotas"]["RU"],
                            "max_rs": plan_data["quotas"]["RS"],
                            "max_as": plan_data["quotas"]["AS"],
                            "max_aiu": plan_data["quotas"]["AIU"],
                            "storage_gb": plan_data["quotas"]["storage_gb"],
                        }
                    )
                await tenant_db.commit()
                print(f"[SELECT-PLAN] Updated company_settings for tenant {tenant_id}")

                # Store billing transaction record
                try:
                    await tenant_db.execute(
                        text("""
                            INSERT INTO billing_transactions (
                                id, tenant_id, invoice_number, transaction_id, external_transaction_id,
                                transaction_type, status, amount, currency, tax_amount, discount_amount,
                                total_amount, plan_id, plan_name, billing_interval,
                                billing_period_start, billing_period_end, payment_method,
                                description, extra_data, transaction_date, created_at, updated_at
                            ) VALUES (
                                uuid_generate_v4(), :tenant_id, :invoice_number, :transaction_id, :external_transaction_id,
                                'subscription', 'paid', :amount, :currency, 0, 0,
                                :total_amount, :plan_id, :plan_name, :billing_interval,
                                :billing_period_start, :billing_period_end, 'card',
                                :description, :extra_data, :transaction_date, :now, :now
                            )
                        """),
                        {
                            "tenant_id": current_user.tenant_id,
                            "invoice_number": invoice_number,
                            "transaction_id": f"txn_{uuid.uuid4().hex[:16]}",
                            "external_transaction_id": stripe_payment_intent,
                            "amount": total_amount,
                            "currency": plan_data["currency"],
                            "total_amount": total_amount,
                            "plan_id": request.plan_id,
                            "plan_name": plan_data["plan_name"],
                            "billing_interval": request.billing_interval,
                            "billing_period_start": now,
                            "billing_period_end": plan_end,
                            "description": f"Subscription to {plan_data['plan_name']} ({request.billing_interval})",
                            "extra_data": {},
                            "transaction_date": now,
                            "now": now,
                        }
                    )
                    await tenant_db.commit()
                    print(f"[SELECT-PLAN] Stored billing transaction: {invoice_number}")
                except Exception as billing_err:
                    print(f"[SELECT-PLAN] Warning: Could not store billing record: {billing_err}")

        except Exception as tenant_err:
            print(f"[SELECT-PLAN] Warning: Could not update tenant DB: {tenant_err}")

        # POST to external admin API to update subscription there too
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                    external_payload = {
                        "plan_id": request.plan_id,
                        "billing_interval": request.billing_interval,
                        "schema_per_tenant": request.schema_per_tenant,
                        "database_per_tenant": request.database_per_tenant,
                        "external_transaction_id": stripe_payment_intent,
                        "total_amount": total_amount,
                        "currency": plan_data["currency"],
                        "plan_start_date": now.isoformat() + "Z",
                        "plan_end_date": plan_end.isoformat() + "Z",
                        "subscription_status": "active",
                    }
                    response = await client.post(
                        f"{ADMIN_API_URL}/subscriptions/{tenant_id}/select-plan",
                        json=external_payload,
                    )
                    if response.status_code in [200, 201]:
                        print(f"[SELECT-PLAN] Successfully updated external API for tenant {tenant_id}")
                    else:
                        print(f"[SELECT-PLAN] External API returned {response.status_code}: {response.text}")
            except Exception as ext_err:
                print(f"[SELECT-PLAN] Warning: Could not update external API: {ext_err}")

        # Return Stripe-like response
        return {
            "status": "success",
            "data": {
                "tenant_id": tenant_id,
                "old_plan_id": 1,
                "new_plan_id": request.plan_id,
                "plan_name": plan_data["plan_name"],
                "plan_tier": plan_data["plan_tier"],
                "isolation_type": "database" if request.database_per_tenant else "schema",
                "schema_per_tenant": request.schema_per_tenant,
                "database_per_tenant": request.database_per_tenant,
                "provisioning": {
                    "isolation_type": "database" if request.database_per_tenant else "schema",
                    "resource_name": f"tenant_{tenant_id[:8]}",
                    "status": "completed"
                },
                "subscription_id": stripe_subscription_id,
                "subscription_status": "active",
                "invoice_id": 1,
                "invoice_number": invoice_number,
                "total_amount": total_amount,
                "currency": plan_data["currency"],
                "transaction_id": 1,
                "external_transaction_id": stripe_payment_intent,
                "billing_interval": request.billing_interval,
                "plan_start_date": now.isoformat() + "Z",
                "plan_end_date": plan_end.isoformat() + "Z",
                "stripe": {
                    "payment_intent_id": stripe_payment_intent,
                    "subscription_id": stripe_subscription_id,
                    "status": "succeeded",
                    "payment_method": "card",
                }
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[SELECT-PLAN] Error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process plan selection: {str(e)}"
        )
