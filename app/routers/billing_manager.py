"""
Billing Manager Router (RBAC03)
Read-only access endpoints for Billing Manager role.
Provides access to:
- Subscription plan details
- Billing cycle and plan expiry
- Invoices and payment history
- Unit usage summaries
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, List, Dict, Any
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
from pydantic import BaseModel

from app.database import get_db
from app.dependencies import get_current_user, get_client_ip, get_tenant_db, require_rbac_permission, CurrentUser
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()


# ============================================
# Response Models
# ============================================

class SubscriptionDetailsResponse(BaseModel):
    """Subscription details visible to Billing Manager"""
    plan_id: Optional[int]
    plan_name: str
    subscription_status: str
    billing_cycle: Optional[str]
    plan_start_date: Optional[str]
    plan_expiry_date: Optional[str]
    trial_start_date: Optional[str]
    trial_end_date: Optional[str]
    is_trial: bool
    days_until_expiry: Optional[int]


class BillingCycleResponse(BaseModel):
    """Billing cycle information"""
    current_period_start: Optional[str]
    current_period_end: Optional[str]
    next_billing_date: Optional[str]
    billing_interval: Optional[str]
    amount: Optional[float]
    currency: str


class InvoiceResponse(BaseModel):
    """Invoice details"""
    id: str
    invoice_number: str
    transaction_date: str
    amount: float
    tax_amount: float
    total_amount: float
    currency: str
    status: str
    plan_name: Optional[str]
    payment_method: Optional[str]
    description: Optional[str]


class UsageSummaryResponse(BaseModel):
    """Usage summary for Billing Manager"""
    resume_uploads: Dict[str, Any]
    resume_scoring: Dict[str, Any]
    assessments: Dict[str, Any]
    ai_interviews: Dict[str, Any]
    storage_gb: Dict[str, Any]
    seats: Dict[str, Any]
    billing_period: Optional[str]


class ResourceLimitsResponse(BaseModel):
    """Resource limits from subscription"""
    max_seats: int
    max_jobs: int
    max_resume_uploads: int
    max_resume_searches: int
    max_assessments: int
    max_ai_interviews: int
    storage_limit_gb: int


# ============================================
# Helper Functions
# ============================================

def require_billing_access(current_user: CurrentUser = Depends(get_current_user)):
    """
    Dependency to check if user has billing access (RBAC03).
    Billing Manager, Tenant Admin, or users with explicit can_view_billing permission.
    """
    role = (current_user.role or "").lower()

    # Tenant Admin always has billing access
    if role in ["admin", "tenant_admin"]:
        return current_user

    # Billing Manager role has billing access
    if role == "billing_manager":
        return current_user

    # Check explicit permission
    if hasattr(current_user, 'can_view_billing') and current_user.can_view_billing:
        return current_user

    # Check permissions dict
    if hasattr(current_user, 'permissions') and isinstance(current_user.permissions, dict):
        if current_user.permissions.get('can_view_billing', False):
            return current_user

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error": "BILLING_ACCESS_DENIED",
            "message": "You do not have permission to access billing information.",
            "required_role": "billing_manager or tenant_admin",
        }
    )


async def log_billing_access(
    main_db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    action: AuditAction,
    data_accessed: str,
    request: Request = None,
    details: dict = None,
):
    """Log billing data access for audit compliance."""
    try:
        await log_audit(
            db=main_db,
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            entity_type="billing",
            entity_id=None,
            details={
                "data_accessed": data_accessed,
                "user_role": "billing_manager",
                **(details or {}),
            },
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent") if request else None,
        )
    except Exception as e:
        print(f"[DEBUG] Failed to log billing access audit: {e}")


# ============================================
# Subscription Details Endpoints
# ============================================

@router.get("/subscription", response_model=SubscriptionDetailsResponse)
async def get_subscription_details(
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("billing:read")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get subscription plan details (RBAC03 - Read Only).
    Accessible by Billing Manager and Tenant Admin.
    """
    subscription = {
        "plan_id": None,
        "plan_name": "Free Trial",
        "subscription_status": "trial",
        "billing_cycle": None,
        "plan_start_date": None,
        "plan_expiry_date": None,
        "trial_start_date": None,
        "trial_end_date": None,
        "is_trial": True,
        "days_until_expiry": None,
    }

    try:
        result = await db.execute(
            text("""
                SELECT current_plan_id, current_plan_name, subscription_status,
                       plan_start_date, plan_expiry_date,
                       trial_start_date, trial_end_date
                FROM company_settings LIMIT 1
            """)
        )
        row = result.fetchone()
        if row:
            expiry_date = row[4]
            days_until = None
            if expiry_date:
                days_until = (expiry_date - tz_now()).days

            subscription = {
                "plan_id": row[0],
                "plan_name": row[1] or "Free Trial",
                "subscription_status": row[2] or "trial",
                "billing_cycle": "monthly",  # Could be enhanced from billing records
                "plan_start_date": row[3].isoformat() if row[3] else None,
                "plan_expiry_date": row[4].isoformat() if row[4] else None,
                "trial_start_date": row[5].isoformat() if row[5] else None,
                "trial_end_date": row[6].isoformat() if row[6] else None,
                "is_trial": (row[2] or "").lower() == "trial",
                "days_until_expiry": days_until,
            }
    except Exception as e:
        print(f"[DEBUG] Error getting subscription details: {e}")

    # Log access
    await log_billing_access(
        main_db, current_user.tenant_id, current_user.id,
        AuditAction.SUBSCRIPTION_DETAILS_VIEWED,
        "subscription_details", req
    )

    return SubscriptionDetailsResponse(**subscription)


@router.get("/resource-limits", response_model=ResourceLimitsResponse)
async def get_resource_limits(
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("billing:read")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get resource limits from subscription plan (RBAC03 - Read Only).
    """
    limits = {
        "max_seats": 5,
        "max_jobs": 5,
        "max_resume_uploads": 100,
        "max_resume_searches": 100,
        "max_assessments": 10,
        "max_ai_interviews": 10,
        "storage_limit_gb": 5,
    }

    try:
        result = await db.execute(
            text("""
                SELECT max_seats, max_jobs, max_resume_uploads,
                       max_resume_searches, max_assessments,
                       max_ai_interviews, storage_limit_gb
                FROM company_settings LIMIT 1
            """)
        )
        row = result.fetchone()
        if row:
            limits = {
                "max_seats": row[0] or "5",
                "max_jobs": row[1] or "5",
                "max_resume_uploads": row[2] or "100",
                "max_resume_searches": row[3] or "100",
                "max_assessments": row[4] or "10",
                "max_ai_interviews": row[5] or "10",
                "storage_limit_gb": row[6] or "5",
            }
    except Exception as e:
        print(f"[DEBUG] Error getting resource limits: {e}")

    await log_billing_access(
        main_db, current_user.tenant_id, current_user.id,
        AuditAction.BILLING_DATA_ACCESSED,
        "resource_limits", req
    )

    return ResourceLimitsResponse(**limits)


# ============================================
# Invoice Endpoints
# ============================================

@router.get("/invoices", response_model=List[InvoiceResponse])
async def list_invoices(
    req: Request,
    page: int = 1,
    page_size: int = 20,
    current_user: CurrentUser = Depends(require_rbac_permission("invoices:read")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    List all invoices and payment history (RBAC03 - Read Only).
    """
    invoices = []
    offset = (page - 1) * page_size

    try:
        result = await db.execute(
            text("""
                SELECT id, invoice_number, transaction_date,
                       amount, tax_amount, total_amount, currency,
                       status, plan_name, payment_method, description
                FROM billing_transactions
                ORDER BY transaction_date DESC
                LIMIT :limit OFFSET :offset
            """),
            {"limit": page_size, "offset": offset}
        )
        rows = result.fetchall()
        invoices = [
            InvoiceResponse(
                id=str(row[0]),
                invoice_number=row[1] or "",
                transaction_date=row[2].isoformat() if row[2] else "",
                amount=float(row[3] or 0),
                tax_amount=float(row[4] or 0),
                total_amount=float(row[5] or 0),
                currency=row[6] or "INR",
                status=row[7] or "unknown",
                plan_name=row[8],
                payment_method=row[9],
                description=row[10],
            )
            for row in rows
        ]
    except Exception as e:
        print(f"[DEBUG] Error listing invoices: {e}")
        # Table may not exist or be empty

    await log_billing_access(
        main_db, current_user.tenant_id, current_user.id,
        AuditAction.INVOICE_VIEWED,
        "invoice_list", req,
        {"page": page, "count": len(invoices)}
    )

    return invoices


@router.get("/invoices/{invoice_id}", response_model=InvoiceResponse)
async def get_invoice(
    invoice_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("invoices:read")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get specific invoice details (RBAC03 - Read Only).
    """
    try:
        result = await db.execute(
            text("""
                SELECT id, invoice_number, transaction_date,
                       amount, tax_amount, total_amount, currency,
                       status, plan_name, payment_method, description
                FROM billing_transactions
                WHERE id = :invoice_id
            """),
            {"invoice_id": invoice_id}
        )
        row = result.fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invoice not found"
            )

        invoice = InvoiceResponse(
            id=str(row[0]),
            invoice_number=row[1] or "",
            transaction_date=row[2].isoformat() if row[2] else "",
            amount=float(row[3] or 0),
            tax_amount=float(row[4] or 0),
            total_amount=float(row[5] or 0),
            currency=row[6] or "INR",
            status=row[7] or "unknown",
            plan_name=row[8],
            payment_method=row[9],
            description=row[10],
        )

        await log_billing_access(
            main_db, current_user.tenant_id, current_user.id,
            AuditAction.INVOICE_VIEWED,
            f"invoice:{invoice_id}", req
        )

        return invoice
    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error getting invoice: {e}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found"
        )


# ============================================
# Usage Summary Endpoints
# ============================================

@router.get("/usage-summary", response_model=UsageSummaryResponse)
async def get_usage_summary(
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("usage:read")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get unit usage summary (RBAC03 - Read Only).
    Shows consumption metrics against plan limits.
    """
    usage = {
        "resume_uploads": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        "resume_scoring": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        "assessments": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        "ai_interviews": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        "storage_gb": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        "seats": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        "billing_period": None,
    }

    try:
        result = await db.execute(
            text("""
                SELECT max_resume_uploads, max_resume_searches, max_assessments,
                       max_ai_interviews, storage_limit_gb, max_seats,
                       current_resume_count, current_seat_count, current_storage_used_gb,
                       plan_start_date, plan_expiry_date
                FROM company_settings LIMIT 1
            """)
        )
        row = result.fetchone()
        if row:
            from app.utils.quota_helpers import parse_quota_limit

            def calc_usage(used, limit_raw):
                limit = parse_quota_limit(limit_raw, 0)
                if limit == -1:  # Unlimited
                    return {"used": used, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                remaining = max(0, limit - used) if limit else 0
                percentage = int((used / limit) * 100) if limit and limit > 0 else 0
                return {"used": used, "limit": limit, "remaining": remaining, "percentage": percentage}

            usage["resume_uploads"] = calc_usage(row[6] or 0, row[0] or "100")
            usage["resume_scoring"] = calc_usage(0, row[1] or "100")  # Need actual usage tracking
            usage["assessments"] = calc_usage(0, row[2] or "10")
            usage["ai_interviews"] = calc_usage(0, row[3] or "10")
            usage["storage_gb"] = calc_usage(float(row[8] or 0), row[4] or "5")
            usage["seats"] = calc_usage(row[7] or 0, row[5] or "5")

            if row[9] and row[10]:
                usage["billing_period"] = f"{row[9].strftime('%Y-%m-%d')} to {row[10].strftime('%Y-%m-%d')}"
    except Exception as e:
        print(f"[DEBUG] Error getting usage summary: {e}")

    await log_billing_access(
        main_db, current_user.tenant_id, current_user.id,
        AuditAction.USAGE_SUMMARY_VIEWED,
        "usage_summary", req
    )

    return UsageSummaryResponse(**usage)


@router.get("/billing-cycle", response_model=BillingCycleResponse)
async def get_billing_cycle(
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("billing:read")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get billing cycle information (RBAC03 - Read Only).
    """
    billing_cycle = {
        "current_period_start": None,
        "current_period_end": None,
        "next_billing_date": None,
        "billing_interval": None,
        "amount": None,
        "currency": "INR",
    }

    try:
        result = await db.execute(
            text("""
                SELECT plan_start_date, plan_expiry_date, selected_plan_price
                FROM company_settings LIMIT 1
            """)
        )
        row = result.fetchone()
        if row:
            billing_cycle = {
                "current_period_start": row[0].isoformat() if row[0] else None,
                "current_period_end": row[1].isoformat() if row[1] else None,
                "next_billing_date": row[1].isoformat() if row[1] else None,
                "billing_interval": "monthly",
                "amount": float(row[2] or 0) / 100 if row[2] else None,  # Convert cents to currency
                "currency": "INR",
            }
    except Exception as e:
        print(f"[DEBUG] Error getting billing cycle: {e}")

    await log_billing_access(
        main_db, current_user.tenant_id, current_user.id,
        AuditAction.BILLING_DATA_ACCESSED,
        "billing_cycle", req
    )

    return BillingCycleResponse(**billing_cycle)


# ============================================
# Billing Manager Info Endpoint
# ============================================

@router.get("/my-permissions")
async def get_billing_manager_permissions(
    current_user: CurrentUser = Depends(require_rbac_permission("billing:read")),
):
    """
    Get current user's billing-related permissions.
    """
    role = (current_user.role or "").lower()
    is_billing_manager = role == "billing_manager"
    is_admin = role in ["admin", "tenant_admin"]

    return {
        "role": current_user.role,
        "is_billing_manager": is_billing_manager,
        "is_admin": is_admin,
        "billing_permissions": {
            "can_view_subscription": True,
            "can_view_invoices": True,
            "can_view_usage": True,
            "can_view_billing_cycle": True,
            "can_modify_billing": is_admin,  # Only admins can modify
            "can_modify_subscription": is_admin,
        },
        "operational_permissions": {
            "can_create_jd": is_admin or role == "recruiter",
            "can_upload_resumes": is_admin or role == "recruiter",
            "can_create_assessments": is_admin or role == "recruiter",
            "can_manage_users": is_admin,
        },
    }


# ============================================
# Operational Action Blocking (for logging)
# ============================================

async def log_blocked_operation(
    main_db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    operation: str,
    request: Request = None,
):
    """Log when a Billing Manager attempts a blocked operation."""
    try:
        await log_audit(
            db=main_db,
            tenant_id=tenant_id,
            user_id=user_id,
            action=AuditAction.OPERATIONAL_ACTION_BLOCKED,
            entity_type="operation",
            entity_id=None,
            details={
                "operation_attempted": operation,
                "user_role": "billing_manager",
                "reason": "Billing Manager does not have operational access",
            },
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent") if request else None,
        )
    except Exception as e:
        print(f"[DEBUG] Failed to log blocked operation audit: {e}")
