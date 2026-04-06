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
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, List
from uuid import UUID, uuid4
from pydantic import BaseModel
import httpx

from app.dependencies import get_current_user, CurrentUser, block_billing_manager_write, get_client_ip
from app.database import get_db
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.usage_tracking import UsageTrackingService, QuotaType
from app.services.provisioning import ProvisioningService
from app.services.unit_pool import UnitPoolService
from app.services.email import send_subscription_activation_email, send_activation_failure_alert
from app.services.notification import NotificationService
from app.services.websocket_manager import ws_manager
from app.config import settings
import logging
from app.utils.tz import tz_now

logger = logging.getLogger(__name__)

# External API URL (from settings)
ADMIN_API_URL = settings.ADMIN_API_URL


from app.utils.quota_helpers import sanitize_quota_value, parse_quota_limit, is_unlimited  # noqa: E402


router = APIRouter()

# Tier ordering — matches frontend comparePlanTiers()
_TIER_ORDER = {"starter": 1, "professional": 2, "enterprise": 3}


async def _reconcile_ru_on_plan_change(
    tenant_id: str,
    database_name: str,
    schema_name: str,
    isolation_type: str,
    database_host: str,
    database_port: int,
    reason: str = "plan_change_sync",
) -> None:
    """
    Called after a plan change is applied (both immediate and queued).
    Fetches actual resume count from tenant DB and sends it to CP's reconcile
    endpoint so CP's ru_used reflects reality rather than drifting.
    Non-fatal — any failure is logged and ignored.
    CP endpoint: POST /external/usage/reconcile
    """
    if not ADMIN_API_URL:
        return
    try:
        from app.tenant_db import TenantDatabaseManager
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name, schema_name, database_host, database_port,
            isolation_type or "DATABASE",
        ) as tenant_db:
            row = await tenant_db.execute(
                text("SELECT COUNT(*) FROM resumes WHERE is_active = true AND is_archived = false")
            )
            actual_count = row.scalar() or 0

            # Include in-flight bulk-upload items whose RU unit was pre-consumed but whose
            # Celery task has not yet finished (no resume row exists yet).  Without this, a
            # plan-change reconcile that races with an active bulk upload overwrites the
            # pre-consumed units, causing CP's ru_used to drift below the true figure and
            # effectively granting free uploads.
            in_flight_row = await tenant_db.execute(
                text(
                    "SELECT COUNT(*) FROM resume_upload_items "
                    "WHERE pre_consumed = true AND status IN ('pending', 'processing')"
                )
            )
            in_flight_count = in_flight_row.scalar() or 0

        reconcile_count = actual_count + in_flight_count
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            resp = await client.post(
                f"{ADMIN_API_URL}/external/usage/reconcile",
                json={
                    "tenant_id": tenant_id,
                    "quota_type": "RU",
                    "actual_count": reconcile_count,
                    "reason": reason,
                },
            )
            if resp.status_code == 200:
                print(
                    f"[RU-RECONCILE] tenant={tenant_id} actual={actual_count} "
                    f"in_flight={in_flight_count} reconcile_count={reconcile_count} synced to CP"
                )
            else:
                print(f"[RU-RECONCILE] CP returned {resp.status_code}: {resp.text[:200]}")
    except Exception as e:
        print(f"[RU-RECONCILE] Non-fatal error for tenant={tenant_id}: {e}")


def _detect_change_type(
    new_tier: str, new_interval: str,
    current_tier: str, current_interval: str,
    new_price: int, current_price: int,
) -> str:
    """
    Detect plan change direction using tier → billing interval → price (in priority order).
    Returns: 'upgrade' | 'downgrade' | 'same'
    """
    new_level = _TIER_ORDER.get((new_tier or "").lower(), 0)
    cur_level = _TIER_ORDER.get((current_tier or "").lower(), 0)

    if new_level > cur_level:
        return "upgrade"
    if new_level < cur_level:
        return "downgrade"

    # Same tier — check billing interval (ANNUAL → MONTHLY = downgrade)
    if current_interval and new_interval:
        cur = current_interval.upper()
        tgt = new_interval.upper()
        if cur == "ANNUAL" and tgt == "MONTHLY":
            return "downgrade"
        if cur == "MONTHLY" and tgt == "ANNUAL":
            return "upgrade"

    # Fallback to price comparison
    if current_price is not None and new_price is not None:
        if new_price > current_price:
            return "upgrade"
        if new_price < current_price:
            return "downgrade"

    return "same"


# ============================================================
# PUBLIC ENDPOINTS (No authentication required)
# ============================================================

@router.get("/public/plans")
async def get_public_plans():
    """
    Get list of available plans (public endpoint - no auth required).
    Fetches data only from Admin API - no fallback.
    """
    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=503,
            detail="Admin API URL not configured"
        )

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
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"Admin API returned error: {response.status_code}"
                )
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="Admin API request timed out"
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=503,
            detail=f"Failed to connect to Admin API: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch plans: {str(e)}"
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
                    days_remaining = max(0, (trial_end_date - tz_now().date()).days)
                except Exception as e:
                    print(f"[QUOTA-STATUS] Error calculating trial days remaining: {e}")
                    days_remaining = 0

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
    period_start = tz_now() - timedelta(days=30)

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
# PLAN SELECTION / RAZORPAY PAYMENT ENDPOINT
# ============================================================

class CreateSubscriptionOrderRequest(BaseModel):
    """Request to create a Razorpay order for plan upgrade"""
    plan_id: int
    billing_interval: str = "MONTHLY"  # MONTHLY or ANNUAL
    database_per_tenant: bool = False
    schema_per_tenant: bool = True


@router.post("/{tenant_id}/create-order")
async def create_subscription_order(
    tenant_id: str,
    request: CreateSubscriptionOrderRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a Razorpay order for plan upgrade.
    Requires authentication — user must own the tenant.
    """
    import uuid as uuid_module

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

    # Verify tenant matches current user
    if str(current_user.tenant_id) != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify another tenant's subscription"
        )

    # Get plan details from Admin API
    plan_data = None
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(f"{ADMIN_API_URL}/public/plans")
            if response.status_code == 200:
                api_data = response.json()
                data = api_data.get("data", api_data)
                plans_list = data.get("plans", []) if isinstance(data, dict) else data

                for grouped_plan in plans_list:
                    if not isinstance(grouped_plan, dict):
                        continue
                    billing_options = grouped_plan.get("billing_options", {})
                    monthly_plan = billing_options.get("monthly")
                    annual_plan = billing_options.get("annual")

                    matched = None
                    if monthly_plan and monthly_plan.get("id") == request.plan_id:
                        matched = monthly_plan
                    elif annual_plan and annual_plan.get("id") == request.plan_id:
                        matched = annual_plan
                    elif grouped_plan.get("id") == request.plan_id:
                        matched = grouped_plan

                    if matched:
                        plan_data = {
                            "id": matched["id"],
                            "plan_name": matched.get("plan_name") or grouped_plan.get("plan_name", "Unknown"),
                            "base_price": matched.get("base_price") or matched.get("monthly_price") or 0,
                            "currency": matched.get("currency", "INR"),
                        }
                        break
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Failed to fetch plans: {str(e)}")

    if not plan_data:
        raise HTTPException(status_code=404, detail=f"Plan with ID {request.plan_id} not found")

    GST_RATE = 0.18
    base_amount = int(plan_data["base_price"])
    if base_amount <= 0:
        raise HTTPException(status_code=400, detail="Plan has no price set")

    # Add database isolation fee if applicable
    db_isolation_fee = 0
    if request.database_per_tenant:
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                settings_resp = await client.get(f"{ADMIN_API_URL}/admin/settings/plan-settings")
                if settings_resp.status_code == 200:
                    settings_data = settings_resp.json()
                    settings = settings_data.get("data", settings_data)
                    db_monthly_price = settings.get("databasePerTenantMonthlyPrice", 0)
                    if request.billing_interval.upper() == "ANNUAL":
                        db_isolation_fee = db_monthly_price * 12
                    else:
                        db_isolation_fee = db_monthly_price
        except Exception as e:
            print(f"[SUBSCRIPTION-ORDER] Failed to fetch plan-settings for DB isolation fee: {e}")

    subtotal = base_amount + db_isolation_fee
    gst_amount = round(subtotal * GST_RATE, 2)
    total_amount = round(subtotal + gst_amount, 2)
    amount_paise = int(total_amount * 100)
    currency = plan_data.get("currency", "INR")
    receipt = f"upgrade_{tenant_id[:8]}_{uuid_module.uuid4().hex[:6]}"

    from app.services.razorpay_service import get_razorpay_service
    rz = get_razorpay_service()
    try:
        order = rz.create_order(
            amount_paise=amount_paise,
            currency=currency,
            receipt=receipt,
            notes={
                "tenant_id": tenant_id,
                "plan_id": str(request.plan_id),
                "billing_interval": request.billing_interval,
                "flow": "upgrade",
            },
        )
    except HTTPException as e:
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.PAYMENT_FAILED,
                entity_type="subscription_order",
                details={
                    "error_code": "ORDER_CREATION_FAILED",
                    "error_message": e.detail,
                    "plan_id": request.plan_id,
                    "billing_interval": request.billing_interval,
                    "amount_paise": amount_paise,
                    "currency": currency,
                    "flow": "upgrade",
                },
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise

    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.PAYMENT_ORDER_CREATED,
            entity_type="subscription_order",
            details={
                "razorpay_order_id": order["id"],
                "plan_id": request.plan_id,
                "billing_interval": request.billing_interval,
                "amount_paise": amount_paise,
                "total_amount_inr": total_amount,
                "base_amount": base_amount,
                "db_isolation_fee": db_isolation_fee,
                "database_per_tenant": request.database_per_tenant,
                "currency": currency,
                "flow": "upgrade",
            },
            ip_address=client_ip,
            user_agent=user_agent,
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception:
        pass

    print(f"[SUBSCRIPTION-ORDER] Created order {order['id']} for {amount_paise} paise")

    return {
        "order_id": order["id"],
        "amount": amount_paise,
        "currency": currency,
        "key_id": rz.key_id,
        "plan_name": plan_data.get("plan_name"),
        "plan_id": request.plan_id,
        "base_amount": base_amount,
        "db_isolation_fee": db_isolation_fee,
        "subtotal": subtotal,
        "gst_amount": gst_amount,
        "total_amount": total_amount,
        "gst_rate": 18,
    }


class SelectPlanRequest(BaseModel):
    """Request to select/upgrade a plan"""
    plan_id: int
    schema_per_tenant: bool = True
    database_per_tenant: bool = False
    external_transaction_id: Optional[str] = None
    billing_interval: str = "MONTHLY"  # MONTHLY or ANNUAL
    force_immediate: bool = False  # If true with T&C acceptance, apply immediately
    # Razorpay payment fields
    razorpay_payment_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


class ApplyQueuedUpgradeRequest(BaseModel):
    """Request to apply a queued upgrade immediately"""
    queued_upgrade_id: str
    terms_accepted: bool = False  # Must be True to proceed


@router.post("/{tenant_id}/select-plan")
async def select_plan(
    tenant_id: str,
    request: SelectPlanRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(block_billing_manager_write),  # RBAC03: Block Billing Manager
):
    """
    Select/Upgrade a plan - Razorpay payment flow.

    This endpoint:
    1. Verifies Razorpay payment signature (if provided)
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

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

    print(f"[SELECT-PLAN] Processing plan selection for tenant {tenant_id}")
    print(f"[SELECT-PLAN] Request: {request}")

    try:
        # AL02: Capture session start for audit timing
        session_start = tz_now()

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
                               plan_expiry_date, plan_start_date, billing_interval
                        FROM company_settings LIMIT 1
                    """)
                )
                cs_row = cs_result.fetchone()

                if cs_row:
                    current_plan_id = cs_row[0] or current_plan_id
                    current_plan_name = cs_row[1]
                    subscription_status = cs_row[2]
                    plan_expiry_date = cs_row[3]
                    # cs_row[4] = plan_start_date (unused here)
                    current_plan_billing_period = (cs_row[5] or "").upper() or None

                    # Has active paid plan if: plan_id > 1 (not trial), status is active, and not expired
                    if current_plan_id and current_plan_id > 1 and subscription_status == 'active':
                        if plan_expiry_date and plan_expiry_date > tz_now():
                            has_active_paid_plan = True
                            print(f"[SELECT-PLAN] Tenant has active plan: {current_plan_name} (ID: {current_plan_id}), expires: {plan_expiry_date}")
        except Exception as e:
            print(f"[SELECT-PLAN] Could not check company_settings: {e}")

        # Get plan details from Admin API only - no fallback
        plan_data = None
        current_plan_price = None
        current_plan_tier = None
        current_plan_billing_period = None

        if not ADMIN_API_URL:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Admin API URL not configured"
            )

        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{ADMIN_API_URL}/public/plans")
                if response.status_code == 200:
                    api_data = response.json()

                    # Handle new API structure: {data: {plans: [{billing_options: {monthly: {...}, annual: {...}}}]}}
                    data = api_data.get("data", api_data)
                    plans_list = data.get("plans", []) if isinstance(data, dict) else data

                    # Search for plan in billing_options (new format) or directly (old format)
                    for grouped_plan in plans_list:
                        if not isinstance(grouped_plan, dict):
                            continue

                        # Check billing_options for monthly/annual variants (new format)
                        billing_options = grouped_plan.get("billing_options", {})
                        monthly_plan = billing_options.get("monthly")
                        annual_plan = billing_options.get("annual")

                        # Check if requested plan_id matches monthly or annual variant
                        matched_plan = None
                        if monthly_plan and monthly_plan.get("id") == request.plan_id:
                            matched_plan = monthly_plan
                        elif annual_plan and annual_plan.get("id") == request.plan_id:
                            matched_plan = annual_plan
                        # Fallback: check old format where plan is directly in list
                        elif grouped_plan.get("id") == request.plan_id:
                            matched_plan = grouped_plan

                        if matched_plan:
                            raw_quotas = matched_plan.get("quotas", {})
                            plan_data = {
                                "id": matched_plan["id"],
                                "plan_name": matched_plan.get("plan_name") or grouped_plan.get("plan_name", "Unknown"),
                                "plan_tier": matched_plan.get("plan_tier") or grouped_plan.get("plan_tier", "STANDARD"),
                                "base_price": matched_plan.get("base_price") or matched_plan.get("monthly_price") or 0,
                                "currency": matched_plan.get("currency", "INR"),
                                "billing_period": matched_plan.get("billing_period", "MONTHLY"),
                                "quotas": {
                                    "RU": raw_quotas.get("RU", 100),
                                    "RS": raw_quotas.get("RS", 100),
                                    "AS": raw_quotas.get("AS", 10),
                                    "AIU": raw_quotas.get("AIU", 10),
                                    "max_jobs": raw_quotas.get("max_jobs", 10),
                                    "max_seats": raw_quotas.get("max_seats") or matched_plan.get("included_seats", 5),
                                    "storage_gb": raw_quotas.get("storage_gb", 10),
                                }
                            }
                            print(f"[SELECT-PLAN] Found plan: {plan_data['plan_name']} (ID: {plan_data['id']}, Period: {plan_data.get('billing_period')})")
                            break

                    # Look up current plan's price from the same plans list for upgrade/downgrade comparison
                    if current_plan_id and plan_data:
                        for gp in plans_list:
                            if not isinstance(gp, dict):
                                continue
                            bo = gp.get("billing_options", {})
                            for variant in [bo.get("monthly"), bo.get("annual"), gp]:
                                if variant and isinstance(variant, dict) and variant.get("id") == current_plan_id:
                                    current_plan_price = int(variant.get("base_price") or variant.get("monthly_price") or 0)
                                    current_plan_tier = variant.get("plan_tier") or gp.get("plan_tier", "")
                                    # Only use API billing_period as fallback if company_settings didn't have it
                                    if not current_plan_billing_period:
                                        current_plan_billing_period = variant.get("billing_period", "")
                                    print(f"[SELECT-PLAN] Current plan price: {current_plan_price} (ID: {current_plan_id}), billing_period: {current_plan_billing_period}")
                                    break
                            if current_plan_price is not None:
                                break
                else:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Admin API returned error: {response.status_code}"
                    )
        except httpx.TimeoutException:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Admin API request timed out"
            )
        except httpx.RequestError as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to connect to Admin API: {str(e)}"
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to fetch plan data: {str(e)}"
            )

        if not plan_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {request.plan_id} not found"
            )

        # Use price from Admin API + add 18% GST
        base_amount_raw = int(plan_data["base_price"])
        gst_amount_raw = round(base_amount_raw * 0.18, 2)
        total_amount = round(base_amount_raw + gst_amount_raw, 2)
        print(f"[SELECT-PLAN] Price from Admin API: {base_amount_raw} + GST {gst_amount_raw} = {total_amount} {plan_data.get('currency', 'INR')}")

        # Razorpay payment verification
        razorpay_payment_id = request.razorpay_payment_id
        razorpay_order_id = request.razorpay_order_id
        razorpay_signature = request.razorpay_signature

        if razorpay_payment_id and razorpay_order_id and razorpay_signature:
            from app.services.razorpay_service import get_razorpay_service
            rz = get_razorpay_service()
            is_valid = rz.verify_payment_signature(
                order_id=razorpay_order_id,
                payment_id=razorpay_payment_id,
                signature=razorpay_signature,
            )
            if not is_valid:
                # Store payment_failed record
                try:
                    from app.tenant_db import TenantDatabaseManager
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        current_user.database_name, current_user.schema_name,
                        current_user.database_host, current_user.database_port,
                        current_user.isolation_type or "DATABASE",
                    ) as _fail_db:
                        await _fail_db.execute(
                            text("""INSERT INTO billing_transactions
                                (id, tenant_id, invoice_number, external_transaction_id, razorpay_order_id,
                                 transaction_type, status, amount, total_amount, currency, description, transaction_date, created_at, updated_at)
                                VALUES (:id, :tid, :inv, :ext, :oid, 'subscription', 'payment_failed', 0, 0, 'INR', :desc, :now, :now, :now)"""),
                            {"id": uuid4(), "tid": current_user.tenant_id, "inv": f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}",
                             "ext": razorpay_payment_id, "oid": razorpay_order_id,
                             "desc": "Payment signature verification failed", "now": tz_now()}
                        )
                        await _fail_db.commit()
                except Exception:
                    pass
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.PAYMENT_FAILED,
                        entity_type="subscription",
                        details={
                            "error_code": "SIGNATURE_VERIFICATION_FAILED",
                            "razorpay_order_id": razorpay_order_id,
                            "razorpay_payment_id": razorpay_payment_id,
                            "plan_id": request.plan_id,
                            "flow": "select_plan",
                        },
                        ip_address=client_ip,
                        user_agent=user_agent,
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception:
                    pass
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Payment verification failed. Signature is invalid."
                )
            payment_ref = razorpay_payment_id
            print(f"[SELECT-PLAN] Razorpay signature verified: {razorpay_payment_id}")

            # ── IDEMPOTENCY CHECK ──────────────────────────────────────────────
            _select_plan_billing_id = None
            _select_plan_skip_to_activation = False
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    current_user.database_name, current_user.schema_name,
                    current_user.database_host, current_user.database_port,
                    current_user.isolation_type or "DATABASE",
                ) as _idem_tenant_db:
                    _idem_row = await _idem_tenant_db.execute(
                        text("SELECT id, external_transaction_id, status FROM billing_transactions WHERE razorpay_order_id = :oid LIMIT 1"),
                        {"oid": razorpay_order_id}
                    )
                    _idem_existing = _idem_row.fetchone()
                    if _idem_existing:
                        if _idem_existing[2] == "paid":
                            print(f"[SELECT-PLAN] IDEMPOTENT: Order {razorpay_order_id} already paid & activated.")
                            return {
                                "status": "success",
                                "message": "Payment already processed. Your plan was previously activated.",
                                "already_processed": True,
                                "payment_reference": _idem_existing[1],
                            }
                        elif _idem_existing[2] in ("payment_completed", "activation_failed"):
                            _select_plan_billing_id = _idem_existing[0]
                            _select_plan_skip_to_activation = True
                            print(f"[SELECT-PLAN] Payment captured, retrying activation for order {razorpay_order_id} (status={_idem_existing[2]})")
            except Exception as _idem_err:
                print(f"[SELECT-PLAN] Idempotency check failed (proceeding): {_idem_err}")

            # ── STORE payment_completed ────────────────────────────────────────
            if not _select_plan_skip_to_activation:
                try:
                    from app.tenant_db import TenantDatabaseManager
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        current_user.database_name, current_user.schema_name,
                        current_user.database_host, current_user.database_port,
                        current_user.isolation_type or "DATABASE",
                    ) as _pc_db:
                        _pc_result = await _pc_db.execute(
                            text("""INSERT INTO billing_transactions
                                (id, tenant_id, invoice_number, external_transaction_id, razorpay_order_id,
                                 transaction_type, status, amount, total_amount, currency,
                                 plan_id, plan_name, billing_interval, description, transaction_date, created_at, updated_at)
                                VALUES (:id, :tid, :inv, :ext, :oid, 'subscription', 'payment_completed',
                                        :amount, :amount, :currency, :plan_id, :plan_name, :interval, :desc, :now, :now, :now)
                                RETURNING id"""),
                            {"id": uuid4(), "tid": current_user.tenant_id,
                             "inv": f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}",
                             "ext": razorpay_payment_id, "oid": razorpay_order_id,
                             "amount": total_amount, "currency": plan_data.get("currency", "INR"),
                             "plan_id": request.plan_id, "plan_name": plan_data.get("plan_name"),
                             "interval": request.billing_interval,
                             "desc": f"Plan purchase: {plan_data.get('plan_name')} ({request.billing_interval})",
                             "now": tz_now()}
                        )
                        _pc_row = _pc_result.fetchone()
                        if _pc_row:
                            _select_plan_billing_id = _pc_row[0]
                        await _pc_db.commit()
                        print(f"[SELECT-PLAN] Stored payment_completed for order {razorpay_order_id}")
                        # ── Audit: payment_completed ───────────────────────────
                        try:
                            from app.services.audit import log_audit as _log_audit
                            from app.models.audit import AuditAction as _AuditAction
                            await _log_audit(
                                db=_pc_db,
                                tenant_id=current_user.tenant_id,
                                user_id=current_user.id,
                                action=_AuditAction.PAYMENT_CONFIRMED,
                                entity_type="subscription",
                                details={
                                    "razorpay_order_id": razorpay_order_id,
                                    "razorpay_payment_id": razorpay_payment_id,
                                    "plan_id": request.plan_id,
                                    "plan_name": plan_data.get("plan_name"),
                                    "billing_interval": request.billing_interval,
                                    "total_amount": total_amount,
                                    "currency": plan_data.get("currency", "INR"),
                                    "status": "payment_completed",
                                    "note": "Payment captured by Razorpay. Subscription activation pending.",
                                },
                                ip_address=client_ip,
                                user_agent=user_agent,
                                auto_commit=True,
                                actor_role=current_user.role,
                            )
                        except Exception as _audit_err:
                            print(f"[SELECT-PLAN] payment_confirmed audit failed (non-fatal): {_audit_err}")
                except Exception as _pc_err:
                    print(f"[SELECT-PLAN] Could not store payment_completed record: {_pc_err}")

            # Fetch full payment details from Razorpay (method, card info, upi vpa, bank, etc.)
            try:
                razorpay_payment_details = rz.fetch_payment(razorpay_payment_id)
                print(f"[SELECT-PLAN] Payment method: {razorpay_payment_details.get('method')}")
            except Exception as fetch_err:
                print(f"[SELECT-PLAN] Could not fetch payment details: {fetch_err}")
                razorpay_payment_details = None
        else:
            # Free plan, trial, or backward compatibility
            payment_ref = f"pay_{uuid.uuid4().hex[:24]}"
            razorpay_order_id = None
            razorpay_payment_details = None
            print(f"[SELECT-PLAN] No Razorpay fields, using generated ref: {payment_ref}")

        # Generate transaction IDs
        subscription_ref = f"sub_{uuid.uuid4().hex[:24]}"
        invoice_number = f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        now = tz_now()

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
                            "external_payment_id": payment_ref,
                            "billing_interval": request.billing_interval,
                            "isolation_type": "DATABASE" if request.database_per_tenant else "SCHEMA",
                            "auto_apply_date": plan_expiry_date,
                            "plan_quotas": json.dumps(plan_data["quotas"]),
                            "extra_data": json.dumps({
                                "schema_per_tenant": request.schema_per_tenant,
                                "database_per_tenant": request.database_per_tenant,
                                "subscription_ref": subscription_ref,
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
                                    "notes": f"Payment: {payment_ref}, Billing: {request.billing_interval}",
                                    "acknowledged_features": list(plan_data.get("quotas", {}).keys()) if plan_data.get("quotas") else None,
                                    # Payment details for the queued upgrade
                                    "payment_method": "razorpay",
                                    "payment_status": "captured",
                                    "razorpay_payment_details": razorpay_payment_details,
                                    "payment_amount": total_amount,
                                    "payment_currency": plan_data.get("currency", "INR"),
                                    "razorpay_payment_id": payment_ref,
                                    "razorpay_order_id": razorpay_order_id,
                                    "billing_interval": request.billing_interval,
                                    "invoice_number": invoice_number,
                                    # Isolation type details
                                    "isolation_type": "DATABASE" if request.database_per_tenant else "SCHEMA",
                                    "database_per_tenant": request.database_per_tenant,
                                    "schema_per_tenant": request.schema_per_tenant,
                                }
                                print(f"[SELECT-PLAN] Sending queue_payload to admin API: {queue_payload}")
                                queue_response = await client.post(
                                    f"{ADMIN_API_URL}/plan-queue/upgrade",
                                    json=queue_payload,
                                )
                                if queue_response.status_code < 400:
                                    print(f"[SELECT-PLAN] Synced queued upgrade to admin API: {queue_response.json()}")
                                elif queue_response.status_code == 400:
                                    # Handle validation errors (e.g., DATABASE_TO_SCHEMA blocked)
                                    error_detail = "Plan upgrade validation failed"
                                    try:
                                        error_data = queue_response.json()
                                        error_detail = error_data.get("detail", error_detail)
                                    except Exception:
                                        error_detail = queue_response.text or error_detail
                                    print(f"[SELECT-PLAN] Admin API queue validation error: {error_detail}")
                                    # If error looks like an internal SQLAlchemy/async error from the
                                    # admin API, treat it as a non-fatal sync failure — the local
                                    # queue was already committed and is sufficient.
                                    # Also treat "cannot upgrade to the same plan" as non-fatal:
                                    # this happens on renewals where the tenant selects the same plan
                                    # (e.g. EXPIRED tenant re-subscribing). The admin API's upgrade
                                    # endpoint doesn't support same-plan renewals, but the local queue
                                    # handles it correctly.
                                    _internal_error_signals = (
                                        "greenlet_spawn", "await_only", "sqlalchemy",
                                        "internal server error", "unexpected place",
                                        "cannot upgrade to the same plan",
                                    )
                                    _detail_lower = (error_detail or "").lower()
                                    if any(sig in _detail_lower for sig in _internal_error_signals):
                                        print(f"[SELECT-PLAN] Warning: Admin API sync skipped (non-fatal): {error_detail}")
                                    else:
                                        raise HTTPException(
                                            status_code=status.HTTP_400_BAD_REQUEST,
                                            detail=error_detail
                                        )
                                else:
                                    print(f"[SELECT-PLAN] Warning: Admin API queue sync failed: {queue_response.text}")
                        except HTTPException:
                            # Re-raise HTTP exceptions (validation errors)
                            raise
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
                                :id, :tenant_id, :invoice_number, :transaction_id, :external_transaction_id,
                                'subscription', 'paid', :amount, :currency, 0, 0,
                                :total_amount, :plan_id, :plan_name, :billing_interval,
                                :billing_period_start, :billing_period_end, 'card',
                                :description, :extra_data, :transaction_date, :now, :now
                            )
                        """),
                        {
                            "id": uuid4(),
                            "tenant_id": current_user.tenant_id,
                            "invoice_number": invoice_number,
                            "transaction_id": f"txn_{uuid4().hex[:16]}",
                            "external_transaction_id": payment_ref,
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

            except HTTPException:
                raise
            except Exception as queue_err:
                print(f"[SELECT-PLAN] Error queueing upgrade: {queue_err}")
                import traceback
                traceback.print_exc()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to queue plan upgrade: {str(queue_err)}"
                )

            # Send notification for queued upgrade purchase
            try:
                new_plan_price_queued = int(plan_data.get("base_price") or 0)
                _queued_direction = _detect_change_type(
                    new_tier=plan_data.get("plan_tier", ""),
                    new_interval=request.billing_interval or "",
                    current_tier=current_plan_tier or "",
                    current_interval=current_plan_billing_period or "",
                    new_price=new_plan_price_queued,
                    current_price=current_plan_price,
                )
                queued_change_type = "downgrade" if _queued_direction == "downgrade" else "upgrade"
                queued_notif_message = (
                    f"Your {queued_change_type} to {plan_data['plan_name']} ({request.billing_interval}) has been purchased and queued. "
                    f"It will activate when your current {current_plan_name} plan expires."
                )
                from app.tenant_db import TenantDatabaseManager as _TDB
                async with _TDB.get_tenant_session_with_schema(
                    current_user.database_name,
                    current_user.schema_name,
                    current_user.database_host,
                    current_user.database_port,
                    current_user.isolation_type or "DATABASE",
                ) as notif_db:
                    notif_service = NotificationService(notif_db)
                    notif_id = await notif_service.create_notification(
                        tenant_id=UUID(tenant_id),
                        user_id=current_user.id,
                        title="Plan Purchase Queued",
                        message=queued_notif_message,
                        type="success",
                        category="billing",
                        action_label="View Subscription",
                        action_url="/subscription/current-plan",
                    )
                await ws_manager.broadcast_notification(
                    user_id=str(current_user.id),
                    notification_data={
                        "id": str(notif_id),
                        "title": "Plan Purchase Queued",
                        "message": f"Your {queued_change_type} to {plan_data['plan_name']} ({request.billing_interval}) has been purchased and queued.",
                        "type": "success",
                        "category": "billing",
                    }
                )
                print(f"[SELECT-PLAN] Sent queued upgrade notification for tenant {tenant_id}")
            except Exception as notif_err:
                print(f"[SELECT-PLAN] Warning: Could not send queued upgrade notification: {notif_err}")

            # Log audit entry for queued plan upgrade (tenant DB)
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    current_user.database_name,
                    current_user.schema_name,
                    current_user.database_host,
                    current_user.database_port,
                    current_user.isolation_type or "DATABASE",
                ) as audit_db:
                    import uuid as audit_uuid
                    audit_details = {
                        "event": "plan_purchase_queued",
                        "current_plan_id": current_plan_id,
                        "current_plan_name": current_plan_name,
                        "new_plan_id": request.plan_id,
                        "new_plan_name": plan_data["plan_name"],
                        "billing_interval": request.billing_interval,
                        "total_amount": total_amount,
                        "currency": plan_data["currency"],
                        "invoice_number": invoice_number,
                        "payment_intent_id": payment_ref,
                        "queued_upgrade_id": str(queued_id),
                        "auto_apply_date": plan_expiry_date.isoformat() if plan_expiry_date else None,
                        "source": "select_plan",
                    }
                    _queued_audit_action = "subscription_downgrade" if queued_change_type == "downgrade" else "subscription_upgrade"
                    await audit_db.execute(
                        text("""
                            INSERT INTO audit_logs (
                                id, tenant_id, user_id, action, entity_type, entity_id,
                                details, units_consumed, unit_type,
                                actor_role, module_type, error_origin, refund_flag,
                                ip_address, created_at
                            ) VALUES (
                                CAST(:id AS uuid), CAST(:tenant_id AS uuid), CAST(:user_id AS uuid),
                                :action, 'subscription', CAST(:entity_id AS uuid),
                                CAST(:details AS jsonb), 0, NULL,
                                :actor_role, :module_type, :error_origin, :refund_flag,
                                :ip_address, CURRENT_TIMESTAMP
                            )
                        """),
                        {
                            "id": str(audit_uuid.uuid4()),
                            "tenant_id": str(current_user.tenant_id),
                            "user_id": str(current_user.id),
                            "action": _queued_audit_action,
                            "entity_id": str(current_user.tenant_id),
                            "details": json.dumps(audit_details),
                            "actor_role": current_user.role,
                            "module_type": "BILLING",
                            "error_origin": "NONE",
                            "refund_flag": "NO",
                            "ip_address": get_client_ip(http_request),
                        }
                    )
                    await audit_db.commit()
                    print(f"[SELECT-PLAN] Logged queued {queued_change_type} audit to tenant DB")
            except Exception as audit_err:
                print(f"[SELECT-PLAN] Audit log to tenant DB failed (non-fatal): {audit_err}")
                import traceback
                traceback.print_exc()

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
                    "plan_name": plan_data["plan_name"],
                    "plan_tier": plan_data["plan_tier"],
                    "total_amount": total_amount,
                    "currency": plan_data["currency"],
                    "billing_interval": request.billing_interval,
                    "auto_apply_date": plan_expiry_date.isoformat() + "Z" if plan_expiry_date else None,
                    "current_plan_expires": plan_expiry_date.isoformat() + "Z" if plan_expiry_date else None,
                    "message": f"Your {queued_change_type} to {plan_data['plan_name']} has been queued. It will automatically apply when your current plan expires on {plan_expiry_date.strftime('%B %d, %Y') if plan_expiry_date else 'expiry date'}. You can also apply it immediately by accepting the terms and conditions.",
                    "invoice_number": invoice_number,
                    "external_transaction_id": payment_ref,
                    "razorpay": {
                        "payment_id": payment_ref,
                        "order_id": razorpay_order_id,
                        "status": "captured",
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
                                payment_method = 'razorpay',
                                payment_attempted_at = :now,
                                billing_interval = :billing_interval,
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
                            "payment_ref": payment_ref,
                            "now": now,
                            "billing_interval": (request.billing_interval or "MONTHLY").upper(),
                            "max_seats": sanitize_quota_value(plan_data["quotas"]["max_seats"], "5"),
                            "max_jobs": sanitize_quota_value(plan_data["quotas"]["max_jobs"], "10"),
                            "max_ru": sanitize_quota_value(plan_data["quotas"]["RU"], "0"),
                            "max_rs": sanitize_quota_value(plan_data["quotas"]["RS"], "0"),
                            "max_as": sanitize_quota_value(plan_data["quotas"]["AS"], "0"),
                            "max_aiu": sanitize_quota_value(plan_data["quotas"]["AIU"], "0"),
                            "storage_gb": sanitize_quota_value(plan_data["quotas"]["storage_gb"], "10"),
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
                                billing_interval,
                                max_seats, max_jobs, max_resume_uploads, max_resume_searches,
                                max_assessments, max_ai_interviews, storage_limit_gb,
                                created_at, updated_at
                            ) VALUES (
                                :tenant_id, :plan_id, :plan_name,
                                'active', 'active', :plan_start, :plan_end,
                                'success', :payment_ref, 'razorpay', :now,
                                :billing_interval,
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
                                billing_interval = EXCLUDED.billing_interval,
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
                            "payment_ref": payment_ref,
                            "now": now,
                            "billing_interval": (request.billing_interval or "MONTHLY").upper(),
                            "max_seats": sanitize_quota_value(plan_data["quotas"]["max_seats"], "5"),
                            "max_jobs": sanitize_quota_value(plan_data["quotas"]["max_jobs"], "10"),
                            "max_ru": sanitize_quota_value(plan_data["quotas"]["RU"], "0"),
                            "max_rs": sanitize_quota_value(plan_data["quotas"]["RS"], "0"),
                            "max_as": sanitize_quota_value(plan_data["quotas"]["AS"], "0"),
                            "max_aiu": sanitize_quota_value(plan_data["quotas"]["AIU"], "0"),
                            "storage_gb": sanitize_quota_value(plan_data["quotas"]["storage_gb"], "10"),
                        }
                    )
                await tenant_db.commit()
                print(f"[SELECT-PLAN] Updated company_settings for tenant {tenant_id}")

                # ── UPDATE billing record to paid ──────────────────────────────
                try:
                    if _select_plan_billing_id:
                        await tenant_db.execute(
                            text("UPDATE billing_transactions SET status = 'paid', billing_period_start = :start, billing_period_end = :end, updated_at = :now WHERE id = :id"),
                            {"start": now, "end": plan_end, "now": now, "id": _select_plan_billing_id}
                        )
                    else:
                        # Fallback: insert if billing record was never created
                        await tenant_db.execute(
                            text("""INSERT INTO billing_transactions
                                (id, tenant_id, invoice_number, transaction_id, external_transaction_id,
                                 transaction_type, status, amount, currency, tax_amount, discount_amount,
                                 total_amount, plan_id, plan_name, billing_interval,
                                 billing_period_start, billing_period_end, payment_method,
                                 description, extra_data, transaction_date, created_at, updated_at)
                                VALUES (:id, :tenant_id, :invoice_number, :transaction_id, :external_transaction_id,
                                 'subscription', 'paid', :amount, :currency, 0, 0,
                                 :total_amount, :plan_id, :plan_name, :billing_interval,
                                 :billing_period_start, :billing_period_end, 'card',
                                 :description, :extra_data, :transaction_date, :now, :now)"""),
                            {"id": uuid4(), "tenant_id": current_user.tenant_id, "invoice_number": invoice_number,
                             "transaction_id": f"txn_{uuid4().hex[:16]}", "external_transaction_id": payment_ref,
                             "amount": total_amount, "currency": plan_data["currency"], "total_amount": total_amount,
                             "plan_id": request.plan_id, "plan_name": plan_data["plan_name"],
                             "billing_interval": request.billing_interval, "billing_period_start": now,
                             "billing_period_end": plan_end, "description": f"Subscription to {plan_data['plan_name']} ({request.billing_interval})",
                             "extra_data": json.dumps({}), "transaction_date": now, "now": now}
                        )
                    await tenant_db.commit()
                    print(f"[SELECT-PLAN] Billing record updated to paid for order {razorpay_order_id}")
                except Exception as billing_err:
                    print(f"[SELECT-PLAN] Warning: Could not update billing to paid: {billing_err}")

        except Exception as tenant_err:
            print(f"[SELECT-PLAN] Warning: Could not update tenant DB: {tenant_err}")

        # PS02: Send dashboard activation notification EARLY (before external API calls)
        # This must happen before admin API sync which can raise HTTPException on 400
        # Determine notification context based on price comparison
        new_plan_name = plan_data['plan_name']
        new_plan_price = total_amount  # Price of the new plan from Admin API

        if not current_plan_name or not current_plan_id:
            # Truly first activation (no prior plan record at all)
            notif_title = "Subscription Activated"
            notif_message = f"Your {new_plan_name} plan is now active. Welcome to TalentFlow!"
        elif not has_active_paid_plan and not request.force_immediate:
            # Trial or expired user selecting a paid plan - always an upgrade
            notif_title = "Plan Upgraded successfully!"
            notif_message = f"Successfully upgraded to {new_plan_name}. Enjoy your new plan features!"
        elif current_plan_id == request.plan_id and (request.billing_interval or "").upper() == (current_plan_billing_period or "").upper():
            # Renewing the exact same plan and billing interval
            notif_title = "Subscription Renewed"
            notif_message = f"Your {new_plan_name} plan has been successfully renewed."
        else:
            _change = _detect_change_type(
                new_tier=plan_data.get("plan_tier", ""),
                new_interval=request.billing_interval or "",
                current_tier=current_plan_tier or "",
                current_interval=current_plan_billing_period or "",
                new_price=new_plan_price,
                current_price=current_plan_price,
            )
            if _change == "upgrade":
                notif_title = "Plan Upgraded successfully!"
                notif_message = f"Successfully upgraded from {current_plan_name} to {new_plan_name}. Enjoy your enhanced features!"
            elif _change == "downgrade":
                notif_title = "Plan Downgraded successfully!"
                notif_message = (
                    f"Your plan has been downgraded from {current_plan_name} to {new_plan_name}. "
                    f"Some features may enter read-only mode based on your new plan limits, "
                    f"as per the terms accepted during the downgrade."
                )
            else:
                notif_title = "Plan Changed"
                notif_message = f"Your plan has been changed from {current_plan_name} to {new_plan_name}."

        print(f"[SELECT-PLAN] Creating notification '{notif_title}' for tenant {tenant_id}...")
        try:
            from app.tenant_db import TenantDatabaseManager as _NotifTDB

            async with _NotifTDB.get_tenant_session_with_schema(
                current_user.database_name,
                current_user.schema_name,
                current_user.database_host,
                current_user.database_port,
                current_user.isolation_type or "DATABASE",
            ) as notif_db:
                notification_service = NotificationService(notif_db)
                activation_notification_id = await notification_service.create_notification(
                    tenant_id=UUID(tenant_id),
                    user_id=current_user.id,
                    title=notif_title,
                    message=notif_message,
                    type="success",
                    category="billing",
                    action_label="View Subscription",
                    action_url="/subscription/current-plan",
                )
                logger.info(f"[PS02] Created '{notif_title}' notification for tenant {tenant_id}")
                print(f"[PS02] Created notification {activation_notification_id} in {current_user.database_name}.{current_user.schema_name}")

            # Broadcast via WebSocket for real-time update
            await ws_manager.broadcast_notification(
                user_id=str(current_user.id),
                notification_data={
                    "id": str(activation_notification_id),
                    "title": notif_title,
                    "message": notif_message,
                    "type": "success",
                    "category": "billing",
                }
            )
        except Exception as notif_err:
            logger.error(f"[PS02] Failed to create activation notification: {notif_err}")
            print(f"[PS02] Failed to create activation notification: {notif_err}")
            import traceback
            traceback.print_exc()

        # POST to external admin API to update subscription there too
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                    external_payload = {
                        "plan_id": request.plan_id,
                        "plan_name": plan_data["plan_name"],
                        "plan_tier": plan_data.get("plan_tier", "STANDARD"),
                        "billing_interval": request.billing_interval,
                        "billing_period": plan_data.get("billing_period", request.billing_interval),
                        "schema_per_tenant": request.schema_per_tenant,
                        "database_per_tenant": request.database_per_tenant,
                        "isolation_type": "DATABASE" if request.database_per_tenant else "SCHEMA",
                        "payment_method": "razorpay",
                        "payment_status": "captured",
                        "razorpay_payment_id": payment_ref,
                        "razorpay_order_id": razorpay_order_id,
                        "razorpay_payment_details": razorpay_payment_details,
                        "total_amount": total_amount,
                        "currency": plan_data["currency"],
                        "invoice_number": invoice_number,
                        "plan_start_date": now.isoformat() + "Z",
                        "plan_end_date": plan_end.isoformat() + "Z",
                        "subscription_status": "active",
                        # Include quotas from the control plane API
                        "quotas": plan_data.get("quotas", {}),
                    }
                    print(f"[SELECT-PLAN] Sending to admin API /subscriptions/{tenant_id}/select-plan: isolation_type={'DATABASE' if request.database_per_tenant else 'SCHEMA'}")
                    response = await client.post(
                        f"{ADMIN_API_URL}/subscriptions/{tenant_id}/select-plan",
                        json=external_payload,
                    )
                    if response.status_code in [200, 201]:
                        print(f"[SELECT-PLAN] Successfully updated external API for tenant {tenant_id}")
                    elif response.status_code == 400:
                        # Local activation already succeeded — treat admin sync as non-fatal
                        error_detail = "Plan selection failed"
                        try:
                            error_data = response.json()
                            error_detail = error_data.get("detail", error_detail)
                        except Exception:
                            error_detail = response.text or error_detail
                        print(f"[SELECT-PLAN] Admin API sync returned 400 (non-fatal, local activation succeeded): {error_detail}")
                    else:
                        print(f"[SELECT-PLAN] External API returned {response.status_code}: {response.text}")
            except HTTPException:
                raise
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
                    "subscription_id": subscription_ref,
                    "payment_invoice_id": invoice_number,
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
                payment_intent_id=payment_ref,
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
                actor_role=current_user.role,
                session_start_time=session_start,
                session_end_time=tz_now(),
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

        # Log audit entry for plan purchase to tenant DB (the ProvisioningService logs go to landlord DB)
        try:
            from app.tenant_db import TenantDatabaseManager
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                current_user.database_name,
                current_user.schema_name,
                current_user.database_host,
                current_user.database_port,
                current_user.isolation_type or "DATABASE",
            ) as audit_db:
                import uuid as audit_uuid
                audit_details = {
                    "event": "plan_purchase",
                    "plan_id": request.plan_id,
                    "plan_name": plan_data["plan_name"],
                    "plan_tier": plan_data["plan_tier"],
                    "billing_interval": request.billing_interval,
                    "total_amount": total_amount,
                    "currency": plan_data["currency"],
                    "invoice_number": invoice_number,
                    "payment_intent_id": payment_ref,
                    "provisioned_resources": provisioned_resources,
                    "source": "select_plan",
                }
                _tenant_audit_end = tz_now()
                _tenant_audit_duration = int((_tenant_audit_end - session_start).total_seconds())
                _immediate_audit_action = "subscription_downgrade" if _change == "downgrade" else "subscription_upgrade"
                await audit_db.execute(
                    text("""
                        INSERT INTO audit_logs (
                            id, tenant_id, user_id, action, entity_type, entity_id,
                            details, units_consumed, unit_type,
                            actor_role, module_type, error_origin, error_code,
                            refund_flag, session_start_time, session_end_time,
                            total_session_duration, ip_address, created_at
                        ) VALUES (
                            CAST(:id AS uuid), CAST(:tenant_id AS uuid), CAST(:user_id AS uuid),
                            :action, 'subscription', CAST(:entity_id AS uuid),
                            CAST(:details AS jsonb), 0, NULL,
                            :actor_role, :module_type, :error_origin, :error_code,
                            :refund_flag, :session_start_time, :session_end_time,
                            :total_session_duration, :ip_address, CURRENT_TIMESTAMP
                        )
                    """),
                    {
                        "id": str(audit_uuid.uuid4()),
                        "tenant_id": str(current_user.tenant_id),
                        "user_id": str(current_user.id),
                        "action": _immediate_audit_action,
                        "entity_id": str(current_user.tenant_id),
                        "details": json.dumps(audit_details),
                        "actor_role": current_user.role,
                        "module_type": "BILLING",
                        "error_origin": "NONE",
                        "error_code": None,
                        "refund_flag": "NO",
                        "session_start_time": session_start,
                        "session_end_time": _tenant_audit_end,
                        "total_session_duration": _tenant_audit_duration,
                        "ip_address": get_client_ip(http_request),
                    }
                )
                await audit_db.commit()
                print(f"[SELECT-PLAN] Logged plan purchase audit to tenant DB")
        except Exception as audit_err:
            print(f"[SELECT-PLAN] Audit log to tenant DB failed (non-fatal): {audit_err}")
            import traceback
            traceback.print_exc()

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

        # (Activation notification already created earlier, before external API calls)

        # PS02: Initialize shared unit pools (RS, AS, AIU)
        try:
            unit_pool_service = UnitPoolService(db)

            # Prepare unit allocation config from plan quotas
            units_config = {
                "RS": plan_data["quotas"]["RS"],  # Resume Scoring units
                "AS": plan_data["quotas"]["AS"],  # Assessment units
                "AIU": plan_data["quotas"]["AIU"],  # AI Interview units
            }

            # Call appropriate allocation method based on billing interval
            if request.billing_interval == "MONTHLY":
                pools = await unit_pool_service.allocate_monthly_units(
                    tenant_id=UUID(tenant_id),
                    plan_id=UUID(str(plan_id)) if hasattr(plan_id, '__str__') else UUID(str(request.plan_id)),
                    plan_name=plan_data["plan_name"],
                    units_config=units_config,
                    billing_cycle_start=now,
                    billing_cycle_end=plan_end,
                    actor_id=None,  # System-initiated
                    actor_email="system@talentflow.ai",
                    is_renewal=False,
                )
                logger.info(f"[PS02] Initialized MONTHLY unit pools for tenant {tenant_id}: RS={units_config['RS']}, AS={units_config['AS']}, AIU={units_config['AIU']}")
            else:  # ANNUAL
                pools = await unit_pool_service.allocate_annual_units(
                    tenant_id=UUID(tenant_id),
                    plan_id=UUID(str(plan_id)) if hasattr(plan_id, '__str__') else UUID(str(request.plan_id)),
                    plan_name=plan_data["plan_name"],
                    units_config=units_config,
                    billing_cycle_start=now,
                    billing_cycle_end=plan_end,
                    actor_id=None,  # System-initiated
                    actor_email="system@talentflow.ai",
                )
                logger.info(f"[PS02] Initialized ANNUAL unit pools for tenant {tenant_id}: RS={units_config['RS']}, AS={units_config['AS']}, AIU={units_config['AIU']}")

            logger.info(f"[PS02] Successfully initialized {len(pools)} unit pools for tenant {tenant_id}")
        except Exception as pool_err:
            logger.error(f"[PS02] Failed to initialize unit pools: {pool_err}")
            # Don't fail the subscription activation if unit pool init fails
            # This can be retried manually by super admin

        # Sync actual resume count to CP so ru_used reflects reality after plan change
        try:
            await _reconcile_ru_on_plan_change(
                tenant_id=tenant_id,
                database_name=current_user.database_name,
                schema_name=current_user.schema_name,
                isolation_type=current_user.isolation_type,
                database_host=current_user.database_host,
                database_port=current_user.database_port,
                reason="plan_change_sync",
            )
        except Exception:
            pass

        # Return response with Razorpay details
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
                "subscription_id": subscription_ref,
                "subscription_status": "active",
                "invoice_id": 1,
                "invoice_number": invoice_number,
                "total_amount": total_amount,
                "currency": plan_data["currency"],
                "transaction_id": 1,
                "external_transaction_id": payment_ref,
                "billing_interval": request.billing_interval,
                "plan_start_date": now.isoformat() + "Z",
                "plan_end_date": plan_end.isoformat() + "Z",
                "razorpay": {
                    "payment_id": payment_ref,
                    "order_id": razorpay_order_id,
                    "status": "captured",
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
            # AL02: Classify error code from exception type
            if isinstance(e, (ConnectionError,)) or "httpx" in type(e).__module__ if hasattr(type(e), '__module__') else False:
                _error_code = "SYSTEM_SERVER_ERROR"
            elif any(kw in str(type(e).__name__).lower() for kw in ("database", "sql", "asyncpg", "operational")):
                _error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                _error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            session_end = tz_now()

            provisioning_service = ProvisioningService(db)
            await provisioning_service.log_activation_failure_audit(
                tenant_id=UUID(tenant_id),
                plan_name=plan_data.get("plan_name", "Unknown") if plan_data else "Unknown",
                failed_step="plan_selection",
                error_message=str(e),
                error_code=_error_code,
                session_start_time=session_start,
                session_end_time=session_end,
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
                    # Payment and billing details
                    "payment_amount": pending.get("payment_amount") or pending.get("amount") or pending.get("total_amount"),
                    "payment_currency": pending.get("payment_currency") or pending.get("currency", "INR"),
                    "billing_interval": pending.get("billing_interval") or pending.get("billing_period"),
                    "billing_invoice_number": pending.get("invoice_number") or pending.get("billing_invoice_number"),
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
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(block_billing_manager_write),  # RBAC03: Block Billing Manager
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

    now = tz_now()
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
    # Get isolation_type from queued upgrade (DATABASE or SCHEMA)
    isolation_type = pending_upgrade.get("isolation_type") or pending_upgrade.get("extra_data", {}).get("isolation_type") or "SCHEMA"
    database_per_tenant = isolation_type.upper() == "DATABASE"
    print(f"[APPLY-UPGRADE] Upgrade details: plan_id={new_plan_id}, plan_name={new_plan_name}, isolation_type={isolation_type}")

    # STEP 2: Get plan quotas from plans API
    plan_quotas = {}
    billing_interval = "ANNUAL"  # Default
    new_plan_price_applied = None
    from_plan_price_applied = None
    new_plan_tier_applied = ""
    from_plan_tier_applied = ""
    new_plan_interval_applied = ""
    from_plan_interval_applied = ""
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            plans_response = await client.get(f"{ADMIN_API_URL}/public/plans")
            if plans_response.status_code == 200:
                plans_data = plans_response.json()
                # Handle new API structure: {data: {plans: [{billing_options: {...}}]}}
                data = plans_data.get("data", plans_data)
                plans_list = data.get("plans", []) if isinstance(data, dict) else data

                for grouped_plan in plans_list:
                    if not isinstance(grouped_plan, dict):
                        continue
                    billing_options = grouped_plan.get("billing_options", {})
                    monthly_plan = billing_options.get("monthly")
                    annual_plan = billing_options.get("annual")

                    for variant in [monthly_plan, annual_plan, grouped_plan]:
                        if not variant or not isinstance(variant, dict):
                            continue
                        price = int(variant.get("base_price") or variant.get("monthly_price") or 0)
                        tier = variant.get("plan_tier") or grouped_plan.get("plan_tier", "")
                        interval = variant.get("billing_period", "")
                        if variant.get("id") == new_plan_id:
                            plan_quotas = variant.get("quotas", {})
                            billing_interval = interval or "ANNUAL"
                            new_plan_price_applied = price
                            new_plan_tier_applied = tier
                            new_plan_interval_applied = interval
                        if variant.get("id") == from_plan_id:
                            from_plan_price_applied = price
                            from_plan_tier_applied = tier
                            from_plan_interval_applied = interval
    except Exception as e:
        print(f"[APPLY-UPGRADE] Warning: Could not fetch plan quotas: {e}")

    _applied_direction = _detect_change_type(
        new_tier=new_plan_tier_applied,
        new_interval=new_plan_interval_applied,
        current_tier=from_plan_tier_applied,
        current_interval=from_plan_interval_applied,
        new_price=new_plan_price_applied,
        current_price=from_plan_price_applied,
    )
    applied_change_type = "downgraded" if _applied_direction == "downgrade" else "upgraded"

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
                            billing_interval = :billing_interval,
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
                        "billing_interval": (billing_interval or "MONTHLY").upper(),
                        "max_seats": sanitize_quota_value(plan_quotas.get("max_seats"), "5"),
                        "max_jobs": sanitize_quota_value(plan_quotas.get("max_jobs"), "10"),
                        "max_ru": sanitize_quota_value(plan_quotas.get("RU"), "100"),
                        "max_rs": sanitize_quota_value(plan_quotas.get("RS"), "100"),
                        "max_as": sanitize_quota_value(plan_quotas.get("AS"), "10"),
                        "max_aiu": sanitize_quota_value(plan_quotas.get("AIU"), "10"),
                        "storage_gb": sanitize_quota_value(plan_quotas.get("storage_gb"), "10"),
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
    # Also send isolation_type and database details for admin to update tenant record
    admin_api_error = None
    admin_api_synced = False
    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            apply_payload = {
                "tenant_id": tenant_id,
                "applied_by": current_user.email if hasattr(current_user, 'email') else "system",
                "notes": "Applied immediately via data-plane UI",
                "skip_activation": True,  # We already handled activation locally
                # Include isolation type for admin API to update tenant record
                "isolation_type": isolation_type,
                "database_per_tenant": database_per_tenant,
                "schema_per_tenant": not database_per_tenant,
                "new_plan_id": new_plan_id,
                "new_plan_name": new_plan_name,
                "billing_interval": billing_interval,
            }
            print(f"[APPLY-UPGRADE] Sending to admin API: {apply_payload}")
            apply_response = await client.post(
                f"{ADMIN_API_URL}/plan-queue/{upgrade_id}/apply",
                json=apply_payload,
            )

            if apply_response.status_code == 404:
                # Upgrade not found in admin API - but we already updated locally
                print(f"[APPLY-UPGRADE] Warning: Upgrade {upgrade_id} not found in admin API (may have been applied already)")
                admin_api_error = "Upgrade record not found in admin system (may have been applied already)"
            elif apply_response.status_code >= 400:
                error_detail = "Admin API sync failed"
                try:
                    error_data = apply_response.json()
                    error_detail = error_data.get("detail", str(error_data))
                except:
                    error_detail = apply_response.text or "Admin API error"
                print(f"[APPLY-UPGRADE] Warning: Admin API returned error: {error_detail}")
                admin_api_error = error_detail
            else:
                print(f"[APPLY-UPGRADE] Admin API marked upgrade as COMPLETED")
                admin_api_synced = True

    except Exception as e:
        print(f"[APPLY-UPGRADE] Warning: Could not sync to admin API: {e}")
        admin_api_error = f"Could not connect to admin system: {str(e)}"

    # Send notification for applied upgrade
    try:
        from app.tenant_db import TenantDatabaseManager as _TDB2
        async with _TDB2.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as notif_db:
            notif_service = NotificationService(notif_db)
            applied_notif_title = f"Plan {'Upgraded' if applied_change_type == 'upgraded' else 'Downgraded'} successfully!"
            notif_id = await notif_service.create_notification(
                tenant_id=UUID(tenant_id),
                user_id=current_user.id,
                title=applied_notif_title,
                message=f"Your plan has been {applied_change_type} to {new_plan_name}. All new features and quotas are available immediately.",
                type="success",
                category="billing",
                action_label="View Subscription",
                action_url="/subscription/current-plan",
            )
        await ws_manager.broadcast_notification(
            user_id=str(current_user.id),
            notification_data={
                "id": str(notif_id),
                "title": applied_notif_title,
                "message": f"Your plan has been {applied_change_type} to {new_plan_name}.",
                "type": "success",
                "category": "billing",
            }
        )
        print(f"[APPLY-UPGRADE] Sent upgrade applied notification for tenant {tenant_id}")
    except Exception as notif_err:
        print(f"[APPLY-UPGRADE] Warning: Could not send upgrade notification: {notif_err}")

    # Log audit entry for applied upgrade to tenant DB
    try:
        from app.tenant_db import TenantDatabaseManager as _TDB3
        async with _TDB3.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as audit_db:
            import uuid as audit_uuid
            import json
            audit_details = {
                "event": "plan_upgrade_applied",
                "upgrade_id": upgrade_id,
                "from_plan_id": from_plan_id,
                "from_plan_name": pending_upgrade.get("from_plan_name"),
                "new_plan_id": new_plan_id,
                "new_plan_name": new_plan_name,
                "billing_interval": billing_interval,
                "payment_amount": pending_upgrade.get("payment_amount"),
                "currency": pending_upgrade.get("currency"),
                "plan_quotas": plan_quotas,
                "admin_synced": admin_api_synced,
                "source": "apply_queued_upgrade",
            }
            _applied_audit_action = "subscription_downgrade" if applied_change_type == "downgraded" else "subscription_upgrade"
            await audit_db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action, entity_type, entity_id,
                        details, units_consumed, unit_type,
                        actor_role, module_type, error_origin, refund_flag,
                        ip_address, created_at
                    ) VALUES (
                        CAST(:id AS uuid), CAST(:tenant_id AS uuid), CAST(:user_id AS uuid),
                        :action, 'subscription', CAST(:entity_id AS uuid),
                        CAST(:details AS jsonb), 0, NULL,
                        :actor_role, :module_type, :error_origin, :refund_flag,
                        :ip_address, CURRENT_TIMESTAMP
                    )
                """),
                {
                    "id": str(audit_uuid.uuid4()),
                    "tenant_id": str(current_user.tenant_id),
                    "user_id": str(current_user.id),
                    "action": _applied_audit_action,
                    "entity_id": str(current_user.tenant_id),
                    "details": json.dumps(audit_details),
                    "actor_role": current_user.role,
                    "module_type": "BILLING",
                    "error_origin": "NONE",
                    "refund_flag": "NO",
                    "ip_address": get_client_ip(http_request),
                }
            )
            await audit_db.commit()
            print(f"[APPLY-UPGRADE] Logged {applied_change_type} applied audit to tenant DB")
    except Exception as audit_err:
        print(f"[APPLY-UPGRADE] Audit log to tenant DB failed (non-fatal): {audit_err}")
        import traceback
        traceback.print_exc()

    # Return appropriate status based on admin API sync result
    if admin_api_error:
        # Local update succeeded but admin API sync failed
        return {
            "status": "partial",
            "data": {
                "applied": True,
                "upgrade_id": upgrade_id,
                "new_plan_id": new_plan_id,
                "new_plan_name": new_plan_name,
                "plan_start_date": now.isoformat() + "Z",
                "plan_end_date": plan_end.isoformat() + "Z",
                "admin_synced": False,
                "admin_error": admin_api_error,
                "message": f"Plan upgraded locally to {new_plan_name}, but admin system sync failed. Please contact support if issues persist.",
            }
        }

    try:
        await _reconcile_ru_on_plan_change(
            tenant_id=tenant_id,
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            isolation_type=current_user.isolation_type,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            reason="queued_plan_apply_sync",
        )
    except Exception:
        pass

    return {
        "status": "success",
        "data": {
            "applied": True,
            "upgrade_id": upgrade_id,
            "new_plan_id": new_plan_id,
            "new_plan_name": new_plan_name,
            "plan_start_date": now.isoformat() + "Z",
            "plan_end_date": plan_end.isoformat() + "Z",
            "admin_synced": True,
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

    now = tz_now()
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
    razorpay_order_id: Optional[str] = None


@router.post("/{tenant_id}/upgrade")
async def upgrade_plan(
    tenant_id: str,
    request: UpgradePlanRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(block_billing_manager_write),  # RBAC03: Block Billing Manager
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

        # Get plan details from Admin API only - no fallback
        plan_data = None
        new_plan_id = request.new_plan_id

        if not ADMIN_API_URL:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Admin API URL not configured"
            )

        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{ADMIN_API_URL}/public/plans")
                if response.status_code == 200:
                    api_data = response.json()
                    # Handle new API structure: {data: {plans: [{billing_options: {...}}]}}
                    data = api_data.get("data", api_data)
                    plans_list = data.get("plans", []) if isinstance(data, dict) else data

                    for grouped_plan in plans_list:
                        if not isinstance(grouped_plan, dict):
                            continue
                        # Check billing_options for monthly/annual variants
                        billing_options = grouped_plan.get("billing_options", {})
                        monthly_plan = billing_options.get("monthly")
                        annual_plan = billing_options.get("annual")

                        matched_plan = None
                        if monthly_plan and monthly_plan.get("id") == new_plan_id:
                            matched_plan = monthly_plan
                        elif annual_plan and annual_plan.get("id") == new_plan_id:
                            matched_plan = annual_plan
                        elif grouped_plan.get("id") == new_plan_id:
                            matched_plan = grouped_plan

                        if matched_plan:
                            raw_quotas = matched_plan.get("quotas", {})
                            plan_data = {
                                "id": matched_plan["id"],
                                "plan_name": matched_plan.get("plan_name") or grouped_plan.get("plan_name", "Unknown"),
                                "plan_tier": matched_plan.get("plan_tier") or grouped_plan.get("plan_tier", "STANDARD"),
                                "base_price": matched_plan.get("base_price") or matched_plan.get("monthly_price") or 0,
                                "currency": matched_plan.get("currency", "INR"),
                                "billing_period": matched_plan.get("billing_period", "MONTHLY"),
                                "RU": raw_quotas.get("RU", 100),
                                "RS": raw_quotas.get("RS", 100),
                                "AS": raw_quotas.get("AS", 10),
                                "AIU": raw_quotas.get("AIU", 10),
                                "max_jobs": raw_quotas.get("max_jobs", 10),
                                "max_seats": raw_quotas.get("max_seats") or matched_plan.get("included_seats", 5),
                                "storage_gb": raw_quotas.get("storage_gb", 10),
                            }
                            break
                else:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Admin API returned error: {response.status_code}"
                    )
        except httpx.TimeoutException:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Admin API request timed out"
            )
        except httpx.RequestError as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to connect to Admin API: {str(e)}"
            )
        except HTTPException:
            raise
        except Exception as e:
            print(f"[PS05] External API error: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to fetch plan data: {str(e)}"
            )

        if not plan_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {new_plan_id} not found"
            )

        # Generate transaction IDs
        payment_ref = request.external_transaction_id or f"pi_{uuid_module.uuid4().hex[:24]}"
        invoice_number = f"INV-{datetime.now().strftime('%Y%m%d')}-{uuid_module.uuid4().hex[:6].upper()}"
        now = tz_now()

        # Fetch full payment details from Razorpay if payment_ref is a real Razorpay ID
        razorpay_payment_details = None
        if payment_ref and payment_ref.startswith("pay_"):
            try:
                from app.services.razorpay_service import get_razorpay_service
                rz = get_razorpay_service()
                razorpay_payment_details = rz.fetch_payment(payment_ref)
                print(f"[PS05] Payment method: {razorpay_payment_details.get('method')}")
            except Exception as fetch_err:
                print(f"[PS05] Could not fetch payment details: {fetch_err}")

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
                payment_intent_id=payment_ref,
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

        # Migrate trial data to paid database if tenant is upgrading from trial
        # This copies all data (users, resumes, JDs, audit_logs, etc.) from talentflow_trail to talentflow_shared
        try:
            # Check if tenant is currently in trial database
            db_check = await db.execute(
                text("SELECT database_name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            db_row = db_check.fetchone()
            if db_row and db_row[0] == "talentflow_trail":
                print(f"[PS05] Tenant {tenant_id} is in trial database, migrating to talentflow_shared...")

                # Import and call the migration function
                import asyncpg
                from app.routers.migrations import migrate_trial_to_paid

                # Call migration endpoint logic directly
                migration_result = await migrate_trial_to_paid(
                    tenant_id=tenant_id,
                    target_database="talentflow_shared",
                    db=db
                )

                if migration_result.get("success"):
                    print(f"[PS05] Successfully migrated tenant data from trial to paid database")
                    logger.info(f"[PS05] Migrated tenant {tenant_id} from talentflow_trail to talentflow_shared")
                else:
                    print(f"[PS05] Warning: Migration had issues: {migration_result.get('error')}")
                    logger.warning(f"[PS05] Migration issues for tenant {tenant_id}: {migration_result.get('error')}")
            else:
                print(f"[PS05] Tenant already in paid database ({db_row[0] if db_row else 'unknown'}), no migration needed")
        except Exception as migration_err:
            # Don't fail the upgrade if migration fails - log and continue
            print(f"[PS05] Warning: Trial-to-paid migration error (upgrade still successful): {migration_err}")
            logger.warning(f"[PS05] Migration error for tenant {tenant_id}: {migration_err}")

        # Sync to external admin API
        if ADMIN_API_URL:
            try:
                async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                    external_payload = {
                        "plan_id": new_plan_id,
                        "billing_interval": request.billing_interval,
                        "external_transaction_id": payment_ref,
                        "subscription_status": "active",
                        "upgrade_type": "immediate",
                        "payment_method": "razorpay",
                        "payment_status": "captured",
                        "razorpay_payment_id": payment_ref,
                        "razorpay_order_id": request.razorpay_order_id,
                        "razorpay_payment_details": razorpay_payment_details,
                        "payment_amount": plan_data.get("base_price", 0),
                        "payment_currency": plan_data.get("currency", "INR"),
                        "invoice_number": invoice_number,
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
                "external_transaction_id": payment_ref,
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
    _: CurrentUser = Depends(block_billing_manager_write),  # RBAC03: Block Billing Manager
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

        # Get plan details from Admin API only - no fallback
        plan_data = None
        new_plan_id = request.new_plan_id

        if not ADMIN_API_URL:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Admin API URL not configured"
            )

        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{ADMIN_API_URL}/public/plans")
                if response.status_code == 200:
                    api_data = response.json()
                    # Handle new API structure: {data: {plans: [{billing_options: {...}}]}}
                    data = api_data.get("data", api_data)
                    plans_list = data.get("plans", []) if isinstance(data, dict) else data

                    for grouped_plan in plans_list:
                        if not isinstance(grouped_plan, dict):
                            continue
                        # Check billing_options for monthly/annual variants
                        billing_options = grouped_plan.get("billing_options", {})
                        monthly_plan = billing_options.get("monthly")
                        annual_plan = billing_options.get("annual")

                        matched_plan = None
                        if monthly_plan and monthly_plan.get("id") == new_plan_id:
                            matched_plan = monthly_plan
                        elif annual_plan and annual_plan.get("id") == new_plan_id:
                            matched_plan = annual_plan
                        elif grouped_plan.get("id") == new_plan_id:
                            matched_plan = grouped_plan

                        if matched_plan:
                            raw_quotas = matched_plan.get("quotas", {})
                            plan_data = {
                                "id": matched_plan["id"],
                                "plan_name": matched_plan.get("plan_name") or grouped_plan.get("plan_name", "Unknown"),
                                "billing_period": matched_plan.get("billing_period", "MONTHLY"),
                                "RU": raw_quotas.get("RU", 100),
                                "RS": raw_quotas.get("RS", 100),
                                "AS": raw_quotas.get("AS", 10),
                                "AIU": raw_quotas.get("AIU", 10),
                                "max_jobs": raw_quotas.get("max_jobs", 10),
                                "max_seats": raw_quotas.get("max_seats") or matched_plan.get("included_seats", 5),
                                "storage_gb": raw_quotas.get("storage_gb", 10),
                            }
                            break
                else:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Admin API returned error: {response.status_code}"
                    )
        except httpx.TimeoutException:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Admin API request timed out"
            )
        except httpx.RequestError as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to connect to Admin API: {str(e)}"
            )
        except HTTPException:
            raise
        except Exception as e:
            print(f"[PS06] External API error: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to fetch plan data: {str(e)}"
            )

        if not plan_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plan with ID {new_plan_id} not found"
            )

        # Execute downgrade with PlanDowngradeService
        # Seat overages are handled by PlanDowngradeService via read-only mode — not blocked here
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


@router.get("/{tenant_id}/previous-plan")
async def get_previous_plan(
    tenant_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get previous plan details for expired users.
    Fetches from Control Plane admin API - single source of truth.
    This endpoint returns the last active plan (trial or paid) for users whose subscription has expired.
    """
    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=503,
            detail="Admin API URL not configured"
        )

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(f"{ADMIN_API_URL}/subscriptions/{tenant_id}/previous-plan")

            if response.status_code == 200:
                data = response.json()
                logger.info(f"[PREVIOUS-PLAN] Successfully fetched previous plan for tenant {tenant_id}")
                return {
                    "status": "success",
                    "data": data.get("data", data)
                }
            elif response.status_code == 404:
                logger.warning(f"[PREVIOUS-PLAN] No previous plan found for tenant {tenant_id}")
                raise HTTPException(
                    status_code=404,
                    detail="No previous plan found for this tenant"
                )
            else:
                logger.error(f"[PREVIOUS-PLAN] Admin API returned status {response.status_code} for tenant {tenant_id}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"Failed to fetch previous plan: {response.text}"
                )
    except httpx.HTTPError as e:
        logger.error(f"[PREVIOUS-PLAN] HTTP error for tenant {tenant_id}: {e}")
        raise HTTPException(
            status_code=503,
            detail="Failed to connect to Admin API"
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[PREVIOUS-PLAN] Unexpected error for tenant {tenant_id}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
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
