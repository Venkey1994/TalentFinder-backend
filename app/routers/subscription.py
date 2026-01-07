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
from app.services.provisioning import ProvisioningService
from app.services.email import send_subscription_activation_email, send_activation_failure_alert
from app.config import settings
import logging

logger = logging.getLogger(__name__)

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
        },
        {
            "id": 5,
            "plan_name": "Custom",
            "plan_slug": "custom",
            "plan_tier": "CUSTOM",
            "description": "Tailored solutions with custom quotas and pricing for unique requirements",
            "billing_period": "ANNUAL",
            "base_price": 0,
            "monthly_price": 0,
            "currency": "INR",
            "is_active": True,
            "is_public": True,
            "is_featured": False,
            "display_order": 4,
            "trial_period_days": 0,
            "included_seats": 100,
            "contact_sales": True,
            "features": [
                {"id": "1", "feature_key": "unlimited", "feature_name": "Unlimited Everything", "is_enabled": True, "feature_category": "core"},
                {"id": "2", "feature_key": "sso", "feature_name": "SSO & SAML Integration", "is_enabled": True, "feature_category": "security"},
                {"id": "3", "feature_key": "api_access", "feature_name": "Full API Access", "is_enabled": True, "feature_category": "integration"},
                {"id": "4", "feature_key": "custom_integrations", "feature_name": "Custom Integrations", "is_enabled": True, "feature_category": "integration"},
                {"id": "5", "feature_key": "dedicated_support", "feature_name": "Dedicated Account Manager", "is_enabled": True, "feature_category": "support"},
                {"id": "6", "feature_key": "sla", "feature_name": "99.9% SLA Guarantee", "is_enabled": True, "feature_category": "support"},
                {"id": "7", "feature_key": "custom_quotas", "feature_name": "Custom Quotas & Limits", "is_enabled": True, "feature_category": "core"},
                {"id": "8", "feature_key": "white_label", "feature_name": "White Label Options", "is_enabled": True, "feature_category": "branding"},
                {"id": "9", "feature_key": "on_premise", "feature_name": "On-Premise Deployment Option", "is_enabled": True, "feature_category": "deployment"},
            ],
            "quotas": {
                "RU": -1,
                "RS": -1,
                "AS": -1,
                "AIU": -1,
                "max_jobs": -1,
                "max_seats": 100,
                "storage_gb": -1,
                "total_resume_storage": -1,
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
    force_immediate: bool = False  # If true with T&C acceptance, apply immediately


class ApplyQueuedUpgradeRequest(BaseModel):
    """Request to apply a queued upgrade immediately"""
    queued_upgrade_id: str
    terms_accepted: bool = False  # Must be True to proceed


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
    2. If tenant has active paid plan:
       - Queues the upgrade for when current plan expires
       - Returns queued upgrade details
    3. If no active plan or trial:
       - Updates tenant's plan immediately
       - Updates company_settings with new plan details
    4. Returns transaction details
    """
    import uuid
    import json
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

        # Check if tenant has an active paid plan
        result = await db.execute(
            text("""
                SELECT plan_id, status, trial_end_date, name
                FROM tenants WHERE id = :tenant_id
            """),
            {"tenant_id": current_user.tenant_id}
        )
        tenant_row = result.fetchone()

        current_plan_id = tenant_row[0] if tenant_row else None
        tenant_status = tenant_row[1] if tenant_row else None

        # Check company_settings for plan expiry date
        has_active_paid_plan = False
        plan_expiry_date = None
        current_plan_name = None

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
                    text("""
                        SELECT current_plan_id, current_plan_name, subscription_status,
                               plan_expiry_date, plan_start_date
                        FROM company_settings LIMIT 1
                    """)
                )
                cs_row = cs_result.fetchone()

                if cs_row:
                    current_plan_id = cs_row[0] or current_plan_id
                    current_plan_name = cs_row[1]
                    subscription_status = cs_row[2]
                    plan_expiry_date = cs_row[3]

                    # Has active paid plan if: plan_id > 1 (not trial), status is active, and not expired
                    if current_plan_id and current_plan_id > 1 and subscription_status == 'active':
                        if plan_expiry_date and plan_expiry_date > datetime.utcnow():
                            has_active_paid_plan = True
                            print(f"[SELECT-PLAN] Tenant has active plan: {current_plan_name} (ID: {current_plan_id}), expires: {plan_expiry_date}")
        except Exception as e:
            print(f"[SELECT-PLAN] Could not check company_settings: {e}")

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
                # Custom plan
                {"id": 5, "plan_name": "Custom", "plan_tier": "CUSTOM", "base_price": 0, "currency": "INR",
                 "quotas": {"RU": -1, "RS": -1, "AS": -1, "AIU": -1, "max_jobs": -1, "max_seats": 100, "storage_gb": -1}},
                {"id": 23, "plan_name": "Custom", "plan_tier": "CUSTOM", "base_price": 0, "currency": "INR",
                 "quotas": {"RU": -1, "RS": -1, "AS": -1, "AIU": -1, "max_jobs": -1, "max_seats": 100, "storage_gb": -1}},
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
            total_amount = int(base_price * 12 * 0.8)  # 20% discount
        else:
            total_amount = base_price

        # Add database extra charge if selected
        if request.database_per_tenant:
            db_extra = 2000
            if request.billing_interval == "ANNUAL":
                total_amount += db_extra * 12
            else:
                total_amount += db_extra

        # Generate transaction IDs
        stripe_payment_intent = f"pi_{uuid.uuid4().hex[:24]}"
        stripe_subscription_id = f"sub_{uuid.uuid4().hex[:24]}"
        invoice_number = f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        now = datetime.utcnow()

        # ================================================================
        # QUEUE LOGIC: If tenant has active paid plan, queue the upgrade
        # ================================================================
        if has_active_paid_plan and not request.force_immediate:
            print(f"[SELECT-PLAN] Queueing upgrade for tenant {tenant_id} (has active plan)")

            # CHECK: Verify no existing pending upgrade in queue
            if ADMIN_API_URL:
                try:
                    async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                        pending_response = await client.get(
                            f"{ADMIN_API_URL}/plan-queue/pending/{tenant_id}"
                        )
                        if pending_response.status_code == 200:
                            pending_data = pending_response.json()
                            existing_upgrade = pending_data.get("data")
                            if existing_upgrade and existing_upgrade.get("status") in ["SCHEDULED", "PENDING"]:
                                existing_plan = existing_upgrade.get("to_plan_name", "another plan")
                                raise HTTPException(
                                    status_code=status.HTTP_409_CONFLICT,
                                    detail=f"You already have a pending upgrade to {existing_plan}. Please cancel it first before selecting a different plan."
                                )
                except HTTPException:
                    raise
                except Exception as check_err:
                    print(f"[SELECT-PLAN] Warning: Could not check existing queue: {check_err}")
                    # Continue anyway - admin API will reject if duplicate

            # Store queued upgrade in tenant database
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    current_user.database_name,
                    current_user.schema_name,
                    current_user.database_host,
                    current_user.database_port,
                    current_user.isolation_type or "DATABASE",
                ) as tenant_db:
                    queued_id = uuid.uuid4()

                    await tenant_db.execute(
                        text("""
                            INSERT INTO queued_plan_upgrades (
                                id, tenant_id, current_plan_id, current_plan_name,
                                new_plan_id, new_plan_name, payment_amount, payment_currency,
                                payment_id, external_payment_id, billing_interval, isolation_type,
                                status, auto_apply_date, plan_quotas, extra_data,
                                created_at, updated_at
                            ) VALUES (
                                :id, :tenant_id, :current_plan_id, :current_plan_name,
                                :new_plan_id, :new_plan_name, :payment_amount, :payment_currency,
                                :payment_id, :external_payment_id, :billing_interval, :isolation_type,
                                'PENDING', :auto_apply_date, :plan_quotas, :extra_data,
                                :now, :now
                            )
                        """),
                        {
                            "id": queued_id,
                            "tenant_id": current_user.tenant_id,
                            "current_plan_id": current_plan_id,
                            "current_plan_name": current_plan_name,
                            "new_plan_id": request.plan_id,
                            "new_plan_name": plan_data["plan_name"],
                            "payment_amount": total_amount,
                            "payment_currency": plan_data["currency"],
                            "payment_id": f"txn_{uuid.uuid4().hex[:16]}",
                            "external_payment_id": stripe_payment_intent,
                            "billing_interval": request.billing_interval,
                            "isolation_type": "DATABASE" if request.database_per_tenant else "SCHEMA",
                            "auto_apply_date": plan_expiry_date,
                            "plan_quotas": json.dumps(plan_data["quotas"]),
                            "extra_data": json.dumps({
                                "schema_per_tenant": request.schema_per_tenant,
                                "database_per_tenant": request.database_per_tenant,
                                "stripe_subscription_id": stripe_subscription_id,
                                "invoice_number": invoice_number,
                            }),
                            "now": now,
                        }
                    )
                    await tenant_db.commit()
                    print(f"[SELECT-PLAN] Queued upgrade {queued_id} for tenant {tenant_id}")

                    # POST to external admin API to sync the queued upgrade
                    if ADMIN_API_URL:
                        try:
                            async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
                                queue_payload = {
                                    "tenant_id": str(tenant_id),
                                    "new_plan_id": request.plan_id,
                                    "reason": f"User upgrade from {current_plan_name} to {plan_data['plan_name']}",
                                    "notes": f"Payment: {stripe_payment_intent}, Billing: {request.billing_interval}",
                                    "acknowledged_features": list(plan_data.get("quotas", {}).keys()) if plan_data.get("quotas") else None,
                                }
                                queue_response = await client.post(
                                    f"{ADMIN_API_URL}/plan-queue/upgrade",
                                    json=queue_payload,
                                )
                                if queue_response.status_code < 400:
                                    print(f"[SELECT-PLAN] Synced queued upgrade to admin API: {queue_response.json()}")
                                else:
                                    print(f"[SELECT-PLAN] Warning: Admin API queue sync failed: {queue_response.text}")
                        except Exception as admin_err:
                            print(f"[SELECT-PLAN] Warning: Could not sync queue to admin API: {admin_err}")
                            # Don't fail the request if admin sync fails - local queue is enough

                    # Also store a billing transaction for the payment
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
                            "billing_period_start": plan_expiry_date,  # Starts when current plan ends
                            "billing_period_end": (plan_expiry_date + timedelta(days=365 if request.billing_interval == "ANNUAL" else 30)) if plan_expiry_date else None,
                            "description": f"Queued upgrade to {plan_data['plan_name']} ({request.billing_interval}) - will apply on {plan_expiry_date.strftime('%Y-%m-%d') if plan_expiry_date else 'plan expiry'}",
                            "extra_data": json.dumps({"queued": True, "queued_upgrade_id": str(queued_id)}),
                            "transaction_date": now,
                            "now": now,
                        }
                    )
                    await tenant_db.commit()

            except Exception as queue_err:
                print(f"[SELECT-PLAN] Error queueing upgrade: {queue_err}")
                import traceback
                traceback.print_exc()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to queue plan upgrade: {str(queue_err)}"
                )

            # Return queued response
            return {
                "status": "success",
                "data": {
                    "queued": True,
                    "queued_upgrade_id": str(queued_id),
                    "tenant_id": tenant_id,
                    "current_plan_id": current_plan_id,
                    "current_plan_name": current_plan_name,
                    "new_plan_id": request.plan_id,
                    "new_plan_name": plan_data["plan_name"],
                    "plan_tier": plan_data["plan_tier"],
                    "total_amount": total_amount,
                    "currency": plan_data["currency"],
                    "billing_interval": request.billing_interval,
                    "auto_apply_date": plan_expiry_date.isoformat() + "Z" if plan_expiry_date else None,
                    "current_plan_expires": plan_expiry_date.isoformat() + "Z" if plan_expiry_date else None,
                    "message": f"Your upgrade to {plan_data['plan_name']} has been queued. It will automatically apply when your current plan expires on {plan_expiry_date.strftime('%B %d, %Y') if plan_expiry_date else 'expiry date'}. You can also apply it immediately by accepting the terms and conditions.",
                    "invoice_number": invoice_number,
                    "external_transaction_id": stripe_payment_intent,
                    "stripe": {
                        "payment_intent_id": stripe_payment_intent,
                        "subscription_id": stripe_subscription_id,
                        "status": "succeeded",
                        "payment_method": "card",
                    }
                }
            }

        # ================================================================
        # IMMEDIATE APPLICATION: No active plan or force_immediate
        # ================================================================
        # Calculate dates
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

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                current_user.database_name,
                current_user.schema_name,
                current_user.database_host,
                current_user.database_port,
                current_user.isolation_type or "DATABASE",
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
                            ON CONFLICT (tenant_id) DO UPDATE SET
                                current_plan_id = EXCLUDED.current_plan_id,
                                current_plan_name = EXCLUDED.current_plan_name,
                                subscription_status = EXCLUDED.subscription_status,
                                status = EXCLUDED.status,
                                plan_start_date = EXCLUDED.plan_start_date,
                                plan_expiry_date = EXCLUDED.plan_expiry_date,
                                payment_status = EXCLUDED.payment_status,
                                payment_reference = EXCLUDED.payment_reference,
                                payment_method = EXCLUDED.payment_method,
                                payment_attempted_at = EXCLUDED.payment_attempted_at,
                                max_seats = EXCLUDED.max_seats,
                                max_jobs = EXCLUDED.max_jobs,
                                max_resume_uploads = EXCLUDED.max_resume_uploads,
                                max_resume_searches = EXCLUDED.max_resume_searches,
                                max_assessments = EXCLUDED.max_assessments,
                                max_ai_interviews = EXCLUDED.max_ai_interviews,
                                storage_limit_gb = EXCLUDED.storage_limit_gb,
                                updated_at = EXCLUDED.updated_at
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
                            "extra_data": json.dumps({}),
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

        # POST billing invoice to external invoices API (INR)
        # Prices are tax-inclusive, so we reverse-calculate the base amount
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                # Tax is inclusive in the total amount (18% GST)
                base_amount = round(float(total_amount) / 1.18, 2)
                tax_amount = round(float(total_amount) - base_amount, 2)
                invoice_payload = {
                    "tenant_id": tenant_id,
                    "reason": "NEW_SUBSCRIPTION",
                    "amount_inr": base_amount,
                    "tax_amount_inr": tax_amount,
                    "discount_amount_inr": 0.0,
                    "due_date": (now + timedelta(days=30)).strftime("%Y-%m-%d"),
                    "line_items": [
                        {
                            "description": f"Subscription to {plan_data['plan_name']} ({request.billing_interval})",
                            "quantity": 1,
                            "unit_price": base_amount
                        }
                    ],
                    "previous_plan_id": 1,  # From trial/free
                    "new_plan_id": request.plan_id,
                    "subscription_id": stripe_subscription_id,
                    "stripe_invoice_id": invoice_number,
                    "metadata": {
                        "billing_interval": request.billing_interval,
                        "plan_name": plan_data["plan_name"],
                        "upgrade_source": "data_plane"
                    }
                }
                invoice_response = await client.post(
                    f"{ADMIN_API_URL}/external/invoices/billing",
                    json=invoice_payload,
                )
                if invoice_response.status_code in [200, 201]:
                    print(f"[SELECT-PLAN] Successfully created billing invoice for tenant {tenant_id}")
                else:
                    print(f"[SELECT-PLAN] Invoice API returned {invoice_response.status_code}: {invoice_response.text}")
        except Exception as inv_err:
            print(f"[SELECT-PLAN] Warning: Could not create external invoice: {inv_err}")

        # PS02: Log subscription activation audit
        provisioned_resources = {
            "max_seats": plan_data["quotas"]["max_seats"],
            "max_jobs": plan_data["quotas"]["max_jobs"],
            "max_resume_uploads": plan_data["quotas"]["RU"],
            "max_resume_searches": plan_data["quotas"]["RS"],
            "max_assessments": plan_data["quotas"]["AS"],
            "max_ai_interviews": plan_data["quotas"]["AIU"],
            "storage_limit_gb": plan_data["quotas"]["storage_gb"],
        }

        try:
            provisioning_service = ProvisioningService(db)

            # Log payment confirmation (PS02)
            await provisioning_service.log_payment_confirmation_audit(
                tenant_id=UUID(tenant_id),
                plan_id=request.plan_id,
                plan_name=plan_data["plan_name"],
                amount=float(total_amount),
                currency=plan_data["currency"],
                payment_intent_id=stripe_payment_intent,
                invoice_number=invoice_number,
                status="confirmed",
            )

            # Log subscription activation (PS02)
            await provisioning_service.log_subscription_activation_audit(
                tenant_id=UUID(tenant_id),
                plan_id=request.plan_id,
                plan_name=plan_data["plan_name"],
                billing_cycle=request.billing_interval,
                resources=provisioned_resources,
                payment_status="confirmed",
                invoice_number=invoice_number,
            )

            # Log resource provisioning (PS02)
            await provisioning_service.log_resource_provisioning_audit(
                tenant_id=UUID(tenant_id),
                plan_name=plan_data["plan_name"],
                resources=provisioned_resources,
            )

            logger.info(f"[PS02] Logged subscription activation for tenant {tenant_id}")
        except Exception as audit_err:
            logger.error(f"[PS02] Failed to log audit events: {audit_err}")

        # PS02: Send activation email notification
        try:
            # Get tenant admin details
            admin_result = await db.execute(
                text("SELECT admin_email, admin_name, name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            admin_row = admin_result.fetchone()
            if admin_row:
                admin_email, admin_name, company_name = admin_row
                send_subscription_activation_email(
                    to_email=admin_email,
                    admin_name=admin_name or "Admin",
                    company_name=company_name or "Your Company",
                    plan_name=plan_data["plan_name"],
                    billing_cycle=request.billing_interval,
                    resources=provisioned_resources,
                )
                logger.info(f"[PS02] Sent activation email to {admin_email}")
        except Exception as email_err:
            logger.error(f"[PS02] Failed to send activation email: {email_err}")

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

        # PS02: Log activation failure and send alert
        try:
            provisioning_service = ProvisioningService(db)
            await provisioning_service.log_activation_failure_audit(
                tenant_id=UUID(tenant_id),
                plan_name=plan_data.get("plan_name", "Unknown") if plan_data else "Unknown",
                failed_step="plan_selection",
                error_message=str(e),
            )

            # Get tenant admin email for failure alert
            admin_result = await db.execute(
                text("SELECT admin_email, name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            admin_row = admin_result.fetchone()
            if admin_row:
                admin_email, company_name = admin_row
                # Send failure alert to tenant admin and system admin
                alert_emails = [admin_email]
                if hasattr(settings, 'SYSTEM_ADMIN_EMAIL') and settings.SYSTEM_ADMIN_EMAIL:
                    alert_emails.append(settings.SYSTEM_ADMIN_EMAIL)
                send_activation_failure_alert(
                    to_emails=alert_emails,
                    tenant_id=tenant_id,
                    company_name=company_name or "Unknown",
                    error_message=str(e),
                    failed_step="Plan Selection / Payment Processing",
                )
                logger.error(f"[PS02] Sent failure alert for tenant {tenant_id}")
        except Exception as alert_err:
            logger.error(f"[PS02] Failed to send failure alert: {alert_err}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process plan selection: {str(e)}"
        )


# ============================================================
# QUEUED UPGRADES ENDPOINTS
# ============================================================

@router.get("/queued-upgrades")
async def list_queued_upgrades(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    List all queued plan upgrades for the current tenant.
    Returns pending upgrades that will auto-apply when current plan expires.
    Always fetches from external admin API only (local DB is for backup reference only).
    """
    tenant_id = str(current_user.tenant_id)

    # Always fetch from external admin API only
    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin API not configured"
        )

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            # Get pending upgrade for this tenant
            response = await client.get(
                f"{ADMIN_API_URL}/plan-queue/pending/{tenant_id}"
            )

            if response.status_code == 404:
                # No pending upgrades - this is normal
                return {
                    "status": "success",
                    "data": {
                        "queued_upgrades": [],
                        "all_upgrades": [],
                        "total_pending": 0,
                        "total": 0,
                        "queue_status": None,
                        "source": "admin_api",
                    }
                }

            if response.status_code != 200:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"Admin API error: {response.text}"
                )

            api_data = response.json()
            pending = api_data.get("data")

            # Also get queue status for more details
            status_response = await client.get(
                f"{ADMIN_API_URL}/plan-queue/status/{tenant_id}"
            )
            status_data = status_response.json() if status_response.status_code == 200 else {}

            queued_upgrades = []
            if pending:
                queued_upgrades.append({
                    "id": pending.get("id"),
                    "current_plan_id": pending.get("from_plan_id"),
                    "current_plan_name": pending.get("from_plan_name"),
                    "new_plan_id": pending.get("to_plan_id"),
                    "new_plan_name": pending.get("to_plan_name"),
                    "status": pending.get("status", "SCHEDULED"),
                    "auto_apply_date": pending.get("scheduled_date"),
                    "days_until_activation": pending.get("days_until_activation"),
                    "reason": pending.get("reason"),
                    "notes": pending.get("notes"),
                    "can_cancel": pending.get("can_cancel", True),
                    "created_at": pending.get("created_at"),
                })

            return {
                "status": "success",
                "data": {
                    "queued_upgrades": queued_upgrades,
                    "all_upgrades": queued_upgrades,
                    "total_pending": len(queued_upgrades),
                    "total": len(queued_upgrades),
                    "queue_status": status_data.get("data"),
                    "source": "admin_api",
                }
            }
    except HTTPException:
        raise
    except Exception as api_err:
        print(f"[QUEUED-UPGRADES] Admin API error: {api_err}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Admin API unavailable: {str(api_err)}"
        )


@router.post("/queued-upgrades/{upgrade_id}/apply")
async def apply_queued_upgrade(
    upgrade_id: str,
    request: ApplyQueuedUpgradeRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Apply a queued upgrade immediately.
    Fetches upgrade from admin API (source of truth), applies locally, then syncs back.
    Requires terms acceptance to forfeit remaining credits on current plan.
    """
    from datetime import datetime, timedelta
    from app.tenant_db import TenantDatabaseManager

    if not request.terms_accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You must accept the terms and conditions to apply this upgrade immediately. Remaining credits on your current plan will be forfeited."
        )

    now = datetime.utcnow()
    tenant_id = str(current_user.tenant_id)

    # STEP 1: Get pending upgrade from admin API (source of truth)
    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin API not configured"
        )

    pending_upgrade = None
    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/plan-queue/pending/{tenant_id}"
            )

            if response.status_code == 404:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No pending upgrade found"
                )

            if response.status_code != 200:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"Admin API error: {response.text}"
                )

            api_data = response.json()
            pending_upgrade = api_data.get("data")

            if not pending_upgrade:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No pending upgrade found"
                )

            # Verify the upgrade_id matches
            if pending_upgrade.get("id") != upgrade_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Upgrade {upgrade_id} not found. Current pending upgrade is {pending_upgrade.get('id')}"
                )

            if pending_upgrade.get("status") not in ["SCHEDULED", "PENDING"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Upgrade cannot be applied - status is {pending_upgrade.get('status')}"
                )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[APPLY-UPGRADE] Error fetching from admin API: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Admin API unavailable: {str(e)}"
        )

    # Extract upgrade details from admin API response
    new_plan_id = pending_upgrade.get("to_plan_id")
    new_plan_name = pending_upgrade.get("to_plan_name", "Unknown Plan")
    from_plan_id = pending_upgrade.get("from_plan_id")

    # STEP 2: Get plan quotas from plans API
    plan_quotas = {}
    billing_interval = "ANNUAL"  # Default
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            plans_response = await client.get(f"{ADMIN_API_URL}/public/plans")
            if plans_response.status_code == 200:
                plans_data = plans_response.json()
                plans_list = plans_data.get("data", plans_data) if isinstance(plans_data, dict) else plans_data
                for plan in plans_list:
                    if plan.get("id") == new_plan_id:
                        plan_quotas = plan.get("quotas", {})
                        billing_interval = plan.get("billing_period", "ANNUAL")
                        break
    except Exception as e:
        print(f"[APPLY-UPGRADE] Warning: Could not fetch plan quotas: {e}")

    # Calculate plan end date
    if billing_interval == "ANNUAL":
        plan_end = now + timedelta(days=365)
    else:
        plan_end = now + timedelta(days=30)

    # STEP 3: Update local databases FIRST (per admin team flow)
    # Data-plane updates tenant.plan_id first, then tells admin API to mark as COMPLETED
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            # Update company_settings with new plan
            # First get the company_settings ID to update
            cs_result = await tenant_db.execute(
                text("SELECT id FROM company_settings LIMIT 1")
            )
            cs_row = cs_result.fetchone()

            if cs_row:
                await tenant_db.execute(
                    text("""
                        UPDATE company_settings SET
                            current_plan_id = :plan_id,
                            current_plan_name = :plan_name,
                            subscription_status = 'active',
                            status = 'active',
                            plan_start_date = :plan_start,
                            plan_expiry_date = :plan_end,
                            max_seats = :max_seats,
                            max_jobs = :max_jobs,
                            max_resume_uploads = :max_ru,
                            max_resume_searches = :max_rs,
                            max_assessments = :max_as,
                            max_ai_interviews = :max_aiu,
                            storage_limit_gb = :storage_gb,
                            updated_at = :now
                        WHERE id = :cs_id
                    """),
                    {
                        "plan_id": new_plan_id,
                        "plan_name": new_plan_name,
                        "plan_start": now,
                        "plan_end": plan_end,
                        "max_seats": plan_quotas.get("max_seats", 5),
                        "max_jobs": plan_quotas.get("max_jobs", 10),
                        "max_ru": plan_quotas.get("RU", 100),
                        "max_rs": plan_quotas.get("RS", 100),
                        "max_as": plan_quotas.get("AS", 10),
                        "max_aiu": plan_quotas.get("AIU", 10),
                        "storage_gb": plan_quotas.get("storage_gb", 10),
                        "now": now,
                        "cs_id": cs_row[0],
                    }
                )
            else:
                print(f"[APPLY-UPGRADE] Warning: No company_settings found for tenant {tenant_id}")

            # Try to update local queued_plan_upgrades if exists
            try:
                await tenant_db.execute(
                    text("""
                        UPDATE queued_plan_upgrades SET
                            status = 'APPLIED',
                            terms_accepted = TRUE,
                            terms_accepted_at = :now,
                            applied_at = :now,
                            updated_at = :now
                        WHERE id = :upgrade_id
                    """),
                    {"upgrade_id": upgrade_id, "now": now}
                )
            except Exception:
                pass  # Local record may not exist

            await tenant_db.commit()

        # Update tenant in landlord database
        await db.execute(
            text("""
                UPDATE tenants SET
                    plan_id = :plan_id,
                    status = 'ACTIVE'::tenantstatus,
                    user_limit = :user_limit,
                    storage_limit_gb = :storage_gb,
                    updated_at = :now
                WHERE id = :tenant_id
            """),
            {
                "plan_id": new_plan_id,
                "user_limit": plan_quotas.get("max_seats", 5),
                "storage_gb": plan_quotas.get("storage_gb", 10),
                "now": now,
                "tenant_id": current_user.tenant_id,
            }
        )
        await db.commit()

        print(f"[APPLY-UPGRADE] Updated local databases for tenant {tenant_id}")

    except Exception as e:
        print(f"[APPLY-UPGRADE] Error updating local DB: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update local database: {str(e)}"
        )

    # STEP 4: Now tell admin API to mark the upgrade as COMPLETED
    # We send skip_activation=true since we already activated locally
    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            apply_payload = {
                "tenant_id": tenant_id,
                "applied_by": current_user.email if hasattr(current_user, 'email') else "system",
                "notes": "Applied immediately via data-plane UI",
                "skip_activation": True  # We already handled activation locally
            }
            apply_response = await client.post(
                f"{ADMIN_API_URL}/plan-queue/{upgrade_id}/apply",
                json=apply_payload,
            )

            if apply_response.status_code == 404:
                # Upgrade not found in admin API - but we already updated locally
                print(f"[APPLY-UPGRADE] Warning: Upgrade {upgrade_id} not found in admin API (may have been applied already)")
            elif apply_response.status_code >= 400:
                error_detail = "Admin API sync failed"
                try:
                    error_data = apply_response.json()
                    error_detail = error_data.get("detail", str(error_data))
                except:
                    error_detail = apply_response.text or "Admin API error"
                print(f"[APPLY-UPGRADE] Warning: Admin API returned error: {error_detail}")
                # Don't fail - local update succeeded
            else:
                print(f"[APPLY-UPGRADE] Admin API marked upgrade as COMPLETED")

    except Exception as e:
        print(f"[APPLY-UPGRADE] Warning: Could not sync to admin API: {e}")
        # Don't fail - local update succeeded

    return {
        "status": "success",
        "data": {
            "applied": True,
            "upgrade_id": upgrade_id,
            "new_plan_id": new_plan_id,
            "new_plan_name": new_plan_name,
            "plan_start_date": now.isoformat() + "Z",
            "plan_end_date": plan_end.isoformat() + "Z",
            "message": f"Successfully upgraded to {new_plan_name}. Your new plan is now active.",
        }
    }


@router.delete("/queued-upgrades/{upgrade_id}")
async def cancel_queued_upgrade(
    upgrade_id: str,
    reason: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Cancel a queued upgrade.
    Cancels in admin API first (source of truth), then updates local DB if exists.
    Note: Refunds should be handled separately through the billing system.
    """
    from datetime import datetime
    from app.tenant_db import TenantDatabaseManager

    now = datetime.utcnow()
    cancellation_reason = reason or "Cancelled by user"

    # FIRST: Cancel in admin API (source of truth)
    admin_result = None
    if ADMIN_API_URL:
        try:
            import json as json_lib
            async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
                cancel_payload = {
                    "cancellation_reason": cancellation_reason
                }
                # httpx delete() doesn't support json param, use content instead
                admin_response = await client.request(
                    method="DELETE",
                    url=f"{ADMIN_API_URL}/plan-queue/{upgrade_id}",
                    content=json_lib.dumps(cancel_payload),
                    headers={"Content-Type": "application/json"},
                )

                if admin_response.status_code == 404:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Queued upgrade not found"
                    )

                if admin_response.status_code >= 400:
                    error_detail = "Failed to cancel upgrade"
                    try:
                        error_data = admin_response.json()
                        error_detail = error_data.get("detail", str(error_data))
                    except:
                        error_detail = admin_response.text or "Admin API error"
                    raise HTTPException(
                        status_code=admin_response.status_code,
                        detail=error_detail
                    )

                admin_result = admin_response.json()
                print(f"[CANCEL-UPGRADE] Cancelled in admin API: {admin_result}")

        except HTTPException:
            raise
        except Exception as admin_err:
            print(f"[CANCEL-UPGRADE] Admin API error: {admin_err}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Admin API unavailable: {str(admin_err)}"
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin API not configured"
        )

    # SECOND: Update local DB if record exists (for backup)
    local_updated = False
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            # Try to update local record if it exists
            result = await tenant_db.execute(
                text("""
                    UPDATE queued_plan_upgrades SET
                        status = 'CANCELLED',
                        cancelled_at = :now,
                        cancelled_reason = :reason,
                        updated_at = :now
                    WHERE id = :upgrade_id AND tenant_id = :tenant_id
                    RETURNING id
                """),
                {
                    "upgrade_id": upgrade_id,
                    "tenant_id": current_user.tenant_id,
                    "now": now,
                    "reason": cancellation_reason
                }
            )
            updated_row = result.fetchone()
            if updated_row:
                local_updated = True
                print(f"[CANCEL-UPGRADE] Also updated local DB record")
            await tenant_db.commit()
    except Exception as local_err:
        print(f"[CANCEL-UPGRADE] Local DB update skipped (may not exist): {local_err}")
        # Don't fail - admin API cancellation succeeded

    # Extract details from admin response
    admin_data = admin_result.get("data", {}) if admin_result else {}
    plan_name = admin_data.get("to_plan_name", "Unknown Plan")
    refund_invoice_number = admin_data.get("refund_invoice_number")

    return {
        "status": "success",
        "data": {
            "cancelled": True,
            "upgrade_id": upgrade_id,
            "plan_name": plan_name,
            "refund_invoice_number": refund_invoice_number,
            "message": f"Queued upgrade to {plan_name} has been cancelled." + (
                f" Refund invoice: {refund_invoice_number}" if refund_invoice_number else ""
            ),
            "admin_sync": True,
            "local_updated": local_updated,
        }
    }


# ============================================================
# PLAN UPGRADE ENDPOINT (PS05)
# ============================================================

class UpgradePlanRequest(BaseModel):
    """Request to upgrade a plan with immediate resource increase (PS05)"""
    new_plan_id: int
    billing_interval: str = "ANNUAL"  # MONTHLY or ANNUAL
    external_transaction_id: Optional[str] = None


@router.post("/{tenant_id}/upgrade")
async def upgrade_plan(
    tenant_id: str,
    request: UpgradePlanRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Upgrade a tenant's plan with immediate resource allocation (PS05 Requirement).

    This endpoint:
    1. Immediately increases resume storage limits
    2. Immediately increases seat limits
    3. Immediately increases unit quantities (RU, RS, AS, AIU)
    4. Updates billing & plan metadata
    5. Sends upgrade confirmation notification
    6. Logs audit with before/after comparison
    7. Handles failures with alerts

    No interruption to ongoing workflows - all changes are immediate.
    """
    import uuid as uuid_module
    from datetime import datetime, timedelta
    from app.services.plan_upgrade import PlanUpgradeService
    from app.services.email import send_plan_upgrade_confirmation, send_upgrade_failure_alert
    from app.tenant_db import TenantDatabaseManager

    print(f"[PS05] Processing plan upgrade for tenant {tenant_id}")
    print(f"[PS05] Request: {request}")

    try:
        # Verify tenant matches current user
        if str(current_user.tenant_id) != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot modify another tenant's subscription"
            )

        # Get plan details from local fallback or external API
        plan_data = None
        new_plan_id = request.new_plan_id

        # Try external API first
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=5.0, verify=False) as client:
                    response = await client.get(f"{ADMIN_API_URL}/public/plans")
                    if response.status_code == 200:
                        api_data = response.json()
                        plans_list = api_data.get("data", api_data)
                        for plan in plans_list:
                            if plan.get("id") == new_plan_id:
                                raw_quotas = plan.get("quotas", {})
                                plan_data = {
                                    "id": plan["id"],
                                    "plan_name": plan.get("plan_name", "Unknown"),
                                    "plan_tier": plan.get("plan_tier", "STANDARD"),
                                    "base_price": plan.get("base_price") or plan.get("monthly_price") or 0,
                                    "currency": plan.get("currency", "INR"),
                                    "RU": raw_quotas.get("RU", 100),
                                    "RS": raw_quotas.get("RS", 100),
                                    "AS": raw_quotas.get("AS", 10),
                                    "AIU": raw_quotas.get("AIU", 10),
                                    "max_jobs": raw_quotas.get("max_jobs", 10),
                                    "max_seats": raw_quotas.get("max_seats") or plan.get("included_seats", 5),
                                    "storage_gb": raw_quotas.get("storage_gb", 10),
                                }
                                break
            except Exception as e:
                print(f"[PS05] External API error: {e}")

        # Local fallback
        if not plan_data:
            local_plans = {
                1: {"plan_name": "Free Trial", "RU": 100, "RS": 100, "AS": 10, "AIU": 10, "max_jobs": 5, "max_seats": 2, "storage_gb": 5, "base_price": 0},
                2: {"plan_name": "Starter", "RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25, "base_price": 4999},
                3: {"plan_name": "Professional", "RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100, "base_price": 9999},
                4: {"plan_name": "Enterprise", "RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500, "base_price": 24999},
                5: {"plan_name": "Custom", "RU": -1, "RS": -1, "AS": -1, "AIU": -1, "max_jobs": -1, "max_seats": 100, "storage_gb": -1, "base_price": 0},
            }
            plan_data = local_plans.get(new_plan_id)

        if not plan_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {new_plan_id} not found"
            )

        # Generate transaction IDs
        stripe_payment_intent = request.external_transaction_id or f"pi_{uuid_module.uuid4().hex[:24]}"
        invoice_number = f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid_module.uuid4().hex[:6].upper()}"
        now = datetime.utcnow()

        # Get tenant DB session for updating company_settings
        tenant_db_session = None
        try:
            tenant_db_session = TenantDatabaseManager.get_tenant_session_with_schema(
                current_user.database_name,
                current_user.schema_name,
                current_user.database_host,
                current_user.database_port,
                current_user.isolation_type or "DATABASE",
            )
        except Exception as e:
            print(f"[PS05] Warning: Could not get tenant DB session: {e}")

        # Execute upgrade with PlanUpgradeService
        upgrade_service = PlanUpgradeService(db)

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            success, message, upgrade_details = await upgrade_service.upgrade_plan(
                tenant_id=current_user.tenant_id,
                new_plan_id=new_plan_id,
                new_plan_quotas=plan_data,
                billing_interval=request.billing_interval,
                upgraded_by=current_user.user_id,
                payment_intent_id=stripe_payment_intent,
                invoice_number=invoice_number,
                tenant_db_session=tenant_db,
            )

        if not success:
            # Log failure and send alerts
            try:
                admin_result = await db.execute(
                    text("SELECT admin_email, name FROM tenants WHERE id = :tenant_id"),
                    {"tenant_id": tenant_id}
                )
                admin_row = admin_result.fetchone()
                if admin_row:
                    admin_email, company_name = admin_row
                    alert_emails = [admin_email]
                    if hasattr(settings, 'SYSTEM_ADMIN_EMAIL') and settings.SYSTEM_ADMIN_EMAIL:
                        alert_emails.append(settings.SYSTEM_ADMIN_EMAIL)
                    send_upgrade_failure_alert(
                        to_emails=alert_emails,
                        tenant_id=tenant_id,
                        company_name=company_name or "Unknown",
                        attempted_plan=plan_data.get("plan_name", "Unknown"),
                        error_message=message,
                    )
                    logger.error(f"[PS05] Sent upgrade failure alert for tenant {tenant_id}")
            except Exception as alert_err:
                logger.error(f"[PS05] Failed to send failure alert: {alert_err}")

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=message
            )

        # Send upgrade confirmation email
        try:
            admin_result = await db.execute(
                text("SELECT admin_email, admin_name, name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            admin_row = admin_result.fetchone()
            if admin_row:
                admin_email, admin_name, company_name = admin_row
                previous_plan = upgrade_details.get("previous_plan", {})
                new_plan = upgrade_details.get("new_plan", {})

                send_plan_upgrade_confirmation(
                    to_email=admin_email,
                    admin_name=admin_name or "Admin",
                    company_name=company_name or "Your Company",
                    previous_plan=previous_plan.get("plan_name", "Unknown"),
                    new_plan=new_plan.get("plan_name", plan_data.get("plan_name")),
                    previous_limits=previous_plan.get("limits", {}),
                    new_limits=new_plan.get("limits", {}),
                    billing_interval=request.billing_interval,
                )
                logger.info(f"[PS05] Sent upgrade confirmation to {admin_email}")
        except Exception as email_err:
            logger.error(f"[PS05] Failed to send upgrade email: {email_err}")

        # Sync to external admin API
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                    external_payload = {
                        "plan_id": new_plan_id,
                        "billing_interval": request.billing_interval,
                        "external_transaction_id": stripe_payment_intent,
                        "subscription_status": "active",
                        "upgrade_type": "immediate",
                    }
                    response = await client.post(
                        f"{ADMIN_API_URL}/subscriptions/{tenant_id}/upgrade",
                        json=external_payload,
                    )
                    if response.status_code in [200, 201]:
                        print(f"[PS05] Synced upgrade to admin API for tenant {tenant_id}")
                    else:
                        print(f"[PS05] Admin API returned {response.status_code}: {response.text}")
            except Exception as ext_err:
                print(f"[PS05] Warning: Could not sync to admin API: {ext_err}")

        return {
            "status": "success",
            "message": message,
            "data": {
                "tenant_id": tenant_id,
                "upgrade_applied": True,
                "immediate_effect": True,
                "previous_plan": upgrade_details.get("previous_plan"),
                "new_plan": upgrade_details.get("new_plan"),
                "plan_start_date": upgrade_details.get("plan_start_date"),
                "plan_end_date": upgrade_details.get("plan_end_date"),
                "billing_interval": request.billing_interval,
                "invoice_number": invoice_number,
                "external_transaction_id": stripe_payment_intent,
                "workflows_interrupted": False,
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[PS05] Error: {e}")
        import traceback
        traceback.print_exc()

        # Send failure alert
        try:
            admin_result = await db.execute(
                text("SELECT admin_email, name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            admin_row = admin_result.fetchone()
            if admin_row:
                admin_email, company_name = admin_row
                alert_emails = [admin_email]
                if hasattr(settings, 'SYSTEM_ADMIN_EMAIL') and settings.SYSTEM_ADMIN_EMAIL:
                    alert_emails.append(settings.SYSTEM_ADMIN_EMAIL)
                send_upgrade_failure_alert(
                    to_emails=alert_emails,
                    tenant_id=tenant_id,
                    company_name=company_name or "Unknown",
                    attempted_plan=str(request.new_plan_id),
                    error_message=str(e),
                )
        except Exception as alert_err:
            logger.error(f"[PS05] Failed to send failure alert: {alert_err}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process plan upgrade: {str(e)}"
        )


# ============================================================
# PLAN DOWNGRADE ENDPOINT (PS06)
# ============================================================

class DowngradePlanRequest(BaseModel):
    """Request to downgrade a plan with read-only enforcement (PS06)"""
    new_plan_id: int
    billing_interval: str = "ANNUAL"  # MONTHLY or ANNUAL


@router.post("/{tenant_id}/downgrade")
async def downgrade_plan(
    tenant_id: str,
    request: DowngradePlanRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Downgrade a tenant's plan with read-only enforcement (PS06 Requirement).

    This endpoint:
    1. Checks current usage against new plan limits
    2. If usage exceeds limits, enforces read-only mode immediately
    3. Blocks uploads and new content creation until compliant
    4. Sends notification with instructions to restore access
    5. Logs audit with before/after comparison and violations
    6. Auto-restores access when usage is reduced

    Read-only mode is enforced immediately after the downgrade.
    """
    import uuid as uuid_module
    from datetime import datetime, timedelta
    from app.services.plan_downgrade import PlanDowngradeService
    from app.services.email import send_downgrade_read_only_notification
    from app.tenant_db import TenantDatabaseManager

    print(f"[PS06] Processing plan downgrade for tenant {tenant_id}")
    print(f"[PS06] Request: {request}")

    try:
        # Verify tenant matches current user
        if str(current_user.tenant_id) != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot modify another tenant's subscription"
            )

        # Get plan details
        plan_data = None
        new_plan_id = request.new_plan_id

        # Try external API first
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=5.0, verify=False) as client:
                    response = await client.get(f"{ADMIN_API_URL}/public/plans")
                    if response.status_code == 200:
                        api_data = response.json()
                        plans_list = api_data.get("data", api_data)
                        for plan in plans_list:
                            if plan.get("id") == new_plan_id:
                                raw_quotas = plan.get("quotas", {})
                                plan_data = {
                                    "id": plan["id"],
                                    "plan_name": plan.get("plan_name", "Unknown"),
                                    "RU": raw_quotas.get("RU", 100),
                                    "RS": raw_quotas.get("RS", 100),
                                    "AS": raw_quotas.get("AS", 10),
                                    "AIU": raw_quotas.get("AIU", 10),
                                    "max_jobs": raw_quotas.get("max_jobs", 10),
                                    "max_seats": raw_quotas.get("max_seats") or plan.get("included_seats", 5),
                                    "storage_gb": raw_quotas.get("storage_gb", 10),
                                }
                                break
            except Exception as e:
                print(f"[PS06] External API error: {e}")

        # Local fallback
        if not plan_data:
            local_plans = {
                1: {"plan_name": "Free Trial", "RU": 100, "RS": 100, "AS": 10, "AIU": 10, "max_jobs": 5, "max_seats": 2, "storage_gb": 5},
                2: {"plan_name": "Starter", "RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25},
                3: {"plan_name": "Professional", "RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100},
                4: {"plan_name": "Enterprise", "RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500},
                5: {"plan_name": "Custom", "RU": -1, "RS": -1, "AS": -1, "AIU": -1, "max_jobs": -1, "max_seats": 100, "storage_gb": -1},
            }
            plan_data = local_plans.get(new_plan_id)

        if not plan_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {new_plan_id} not found"
            )

        # Execute downgrade with PlanDowngradeService
        downgrade_service = PlanDowngradeService(db)

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            success, message, downgrade_details = await downgrade_service.downgrade_plan(
                tenant_id=current_user.tenant_id,
                new_plan_id=new_plan_id,
                new_plan_quotas=plan_data,
                billing_interval=request.billing_interval,
                downgraded_by=current_user.user_id,
                tenant_db_session=tenant_db,
            )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=message
            )

        # Send notification if read-only mode was enabled
        if downgrade_details.get("read_only_mode"):
            try:
                admin_result = await db.execute(
                    text("SELECT admin_email, admin_name, name FROM tenants WHERE id = :tenant_id"),
                    {"tenant_id": tenant_id}
                )
                admin_row = admin_result.fetchone()
                if admin_row:
                    admin_email, admin_name, company_name = admin_row
                    previous_plan = downgrade_details.get("previous_plan", {})
                    new_plan = downgrade_details.get("new_plan", {})

                    send_downgrade_read_only_notification(
                        to_email=admin_email,
                        admin_name=admin_name or "Admin",
                        company_name=company_name or "Your Company",
                        previous_plan=previous_plan.get("plan_name", "Unknown"),
                        new_plan=new_plan.get("plan_name", plan_data.get("plan_name")),
                        violations=downgrade_details.get("usage_violations", {}),
                        current_usage=downgrade_details.get("current_usage", {}),
                        new_limits=new_plan.get("limits", {}),
                    )
                    logger.info(f"[PS06] Sent downgrade notification to {admin_email}")
            except Exception as email_err:
                logger.error(f"[PS06] Failed to send downgrade email: {email_err}")

        return {
            "status": "success",
            "message": message,
            "data": {
                "tenant_id": tenant_id,
                "downgrade_applied": True,
                "previous_plan": downgrade_details.get("previous_plan"),
                "new_plan": downgrade_details.get("new_plan"),
                "plan_start_date": downgrade_details.get("plan_start_date"),
                "plan_end_date": downgrade_details.get("plan_end_date"),
                "billing_interval": request.billing_interval,
                "read_only_mode": downgrade_details.get("read_only_mode", False),
                "usage_violations": downgrade_details.get("usage_violations", {}),
                "current_usage": downgrade_details.get("current_usage", {}),
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[PS06] Error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process plan downgrade: {str(e)}"
        )


@router.get("/{tenant_id}/compliance-status")
async def get_compliance_status(
    tenant_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current compliance status for a tenant (PS06 Requirement).
    Returns whether tenant is in read-only mode and any usage violations.
    """
    from app.services.plan_downgrade import PlanDowngradeService
    from app.tenant_db import TenantDatabaseManager

    try:
        # Verify tenant matches current user
        if str(current_user.tenant_id) != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot access another tenant's compliance status"
            )

        downgrade_service = PlanDowngradeService(db)

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            is_compliant, details = await downgrade_service.check_compliance(
                tenant_id=current_user.tenant_id,
                tenant_db_session=tenant_db,
            )

        return {
            "status": "success",
            "data": details
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to check compliance status: {str(e)}"
        )


@router.post("/{tenant_id}/restore-access")
async def restore_access(
    tenant_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Attempt to restore full access after reducing usage (PS06 Requirement).
    Verifies compliance and disables read-only mode if successful.
    """
    from app.services.plan_downgrade import PlanDowngradeService
    from app.services.email import send_access_restored_notification
    from app.tenant_db import TenantDatabaseManager

    try:
        # Verify tenant matches current user
        if str(current_user.tenant_id) != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot modify another tenant's access"
            )

        downgrade_service = PlanDowngradeService(db)

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            success, message = await downgrade_service.restore_full_access(
                tenant_id=current_user.tenant_id,
                tenant_db_session=tenant_db,
                restored_by=current_user.user_id,
            )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=message
            )

        # Send access restored notification
        try:
            admin_result = await db.execute(
                text("SELECT admin_email, admin_name, name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            admin_row = admin_result.fetchone()
            if admin_row:
                admin_email, admin_name, company_name = admin_row
                send_access_restored_notification(
                    to_email=admin_email,
                    admin_name=admin_name or "Admin",
                    company_name=company_name or "Your Company",
                )
                logger.info(f"[PS06] Sent access restored notification to {admin_email}")
        except Exception as email_err:
            logger.error(f"[PS06] Failed to send access restored email: {email_err}")

        return {
            "status": "success",
            "message": message,
            "data": {
                "tenant_id": tenant_id,
                "access_restored": True,
                "read_only_mode": False,
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to restore access: {str(e)}"
        )
