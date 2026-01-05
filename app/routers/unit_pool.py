"""
UN01: Tenant-Level Shared Unit Pool API Endpoints

Endpoints for:
- Tenant Admin: View unit pool status and consumption history
- Super Admin: Adjust unit balances, view audit logs
- Feature Services: Consume units (internal)
"""
from typing import Optional, List
from uuid import UUID
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Body
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field

from app.database import get_db
from app.services.unit_pool import UnitPoolService, UnitPoolError, InsufficientUnitsError
from app.dependencies import get_current_user, require_tenant_admin, CurrentUser
from app.models.tenant import Tenant
from app.models.unit_pool import UnitType

router = APIRouter()


# =============================================================================
# PYDANTIC SCHEMAS
# =============================================================================

class UnitPoolStatus(BaseModel):
    """Response schema for unit pool status"""
    id: Optional[str]
    unit_type: str
    unit_name: str
    total_allocated: float  # UN04: Changed to float to support fractional units
    total_consumed: float    # UN04: Changed to float
    total_adjusted: float    # UN04: Changed to float
    available_units: float   # UN04: Changed to float
    usage_percentage: float
    billing_cycle_start: Optional[str]
    billing_cycle_end: Optional[str]
    # UN05: Subscription-type-based allocation fields
    subscription_type: Optional[str]
    allocation_type: Optional[str]
    expiry_date: Optional[str]
    last_reset_at: Optional[str]
    rollover_allowed: Optional[bool]
    # Timestamps
    last_consumption_at: Optional[str]
    last_adjustment_at: Optional[str]


class AllPoolsResponse(BaseModel):
    """Response with all unit pool statuses"""
    tenant_id: str
    pools: dict  # {RS: UnitPoolStatus, AS: UnitPoolStatus, AIU: UnitPoolStatus}
    tenant_status: Optional[str]


class ConsumptionLogEntry(BaseModel):
    """Consumption log entry"""
    id: str
    unit_type: str
    units_consumed: float  # UN04: Changed to float
    status: str
    user_id: str
    user_email: Optional[str]
    user_name: Optional[str]
    entity_type: Optional[str]
    entity_id: Optional[str]
    entity_name: Optional[str]
    balance_before: Optional[float]  # UN04: Changed to float
    balance_after: Optional[float]   # UN04: Changed to float
    failure_reason: Optional[str]
    created_at: str


class AdjustmentLogEntry(BaseModel):
    """Adjustment log entry"""
    id: str
    unit_type: str
    action_type: str
    units_amount: float  # UN04: Changed to float
    balance_before: float  # UN04: Changed to float
    balance_after: float   # UN04: Changed to float
    actor_type: str
    actor_id: Optional[str]
    actor_email: Optional[str]
    actor_name: Optional[str]
    reason: str
    notes: Optional[str]
    reference_type: Optional[str]
    reference_id: Optional[str]
    created_at: str


class AdjustUnitsRequest(BaseModel):
    """Request to adjust units"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    adjustment: float = Field(..., description="Positive to add, negative to deduct")  # UN04: Changed to float
    reason: str = Field(..., min_length=3, max_length=100, description="Reason for adjustment")
    notes: Optional[str] = Field(None, max_length=500, description="Additional notes")
    reference_type: Optional[str] = Field(None, description="e.g., ticket, subscription")
    reference_id: Optional[str] = Field(None, description="Reference ID")


class SetUnitsRequest(BaseModel):
    """Request to set absolute unit balance"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    new_balance: float = Field(..., ge=0, description="New unit balance")  # UN04: Changed to float
    reason: str = Field(..., min_length=3, max_length=100, description="Reason for change")
    notes: Optional[str] = Field(None, max_length=500, description="Additional notes")


class InitializePoolRequest(BaseModel):
    """Request to initialize unit pools"""
    plan_name: str = Field(..., description="Plan name for defaults")
    units_config: Optional[dict] = Field(None, description="Custom units {RS: x, AS: y, AIU: z}")
    billing_cycle_days: int = Field(30, description="Billing cycle length in days")
    # UN05: Subscription type
    subscription_type: Optional[str] = Field("MONTHLY", description="MONTHLY or ANNUAL")


class AllocateMonthlyUnitsRequest(BaseModel):
    """UN05: Request to allocate monthly units"""
    plan_name: str = Field(..., description="Plan name for logging")
    units_config: dict = Field(..., description="Unit allocation {RS: x, AS: y, AIU: z}")
    billing_cycle_days: int = Field(30, description="Billing cycle length in days")
    is_renewal: bool = Field(False, description="True if this is a billing cycle renewal")


class AllocateAnnualUnitsRequest(BaseModel):
    """UN05: Request to allocate annual units"""
    plan_name: str = Field(..., description="Plan name for logging")
    units_config: dict = Field(..., description="FULL-YEAR unit allocation {RS: x, AS: y, AIU: z}")
    plan_duration_days: int = Field(365, description="Plan duration in days (default 365)")
    is_renewal: bool = Field(False, description="True if this is a plan renewal")


class RequestAddonUnitsRequest(BaseModel):
    """UN07: Tenant Admin requests additional units"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    requested_units: float = Field(..., gt=0, description="Number of units requested")
    request_reason: Optional[str] = Field(None, max_length=500, description="Why additional units are needed")
    unit_price: Optional[float] = Field(None, description="Optional price per unit for billing reference")


class ApproveAddonRequest(BaseModel):
    """UN07: Super Admin approves add-on purchase"""
    approved_units: Optional[float] = Field(None, gt=0, description="Approved quantity (defaults to requested if not provided)")
    approval_notes: Optional[str] = Field(None, max_length=500, description="Super Admin's approval notes")


class RejectAddonRequest(BaseModel):
    """UN07: Super Admin rejects add-on purchase"""
    rejection_notes: Optional[str] = Field(None, max_length=500, description="Reason for rejection")


class ConsumeUnitsRequest(BaseModel):
    """Internal request to consume units"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    units: float = Field(1, ge=0, description="Number of units to consume (supports fractional like 0.5)")  # UN04: Changed to float
    entity_type: Optional[str] = Field(None, description="e.g., resume, assessment, interview")
    entity_id: Optional[str] = Field(None, description="Entity UUID")
    entity_name: Optional[str] = Field(None, description="Entity name for logging")
    job_description_id: Optional[str] = Field(None, description="Related JD if applicable")
    candidate_id: Optional[str] = Field(None, description="Related candidate if applicable")


class ConsumeUnitsResponse(BaseModel):
    """Response from unit consumption"""
    success: bool
    remaining_units: float  # UN04: Changed to float
    message: Optional[str]


class CheckAvailabilityResponse(BaseModel):
    """Response for availability check"""
    available: bool
    units_available: float  # UN04: Changed to float
    units_required: float   # UN04: Changed to float
    message: Optional[str]


class UsageSummaryResponse(BaseModel):
    """Usage summary response"""
    period: dict
    by_type: dict
    current_balances: dict


# =============================================================================
# TENANT ADMIN ENDPOINTS (RBAC02)
# =============================================================================

@router.get("/status", tags=["Unit Pool - All Roles"])
async def get_unit_pool_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    UN06 AC1: Get current unit pool status for the tenant with role-based filtering.

    Role-Based Visibility:
    - Tenant Admin: Full pool status (all fields)
    - Billing Manager: Billing summary only (limited fields)
    - Standard User: Restricted (redirected to own consumption)
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # UN06 AC7: Check tenant status
    from sqlalchemy import select
    from app.middleware.unit_visibility import (
        filter_pool_status,
        check_tenant_status_for_visibility,
        log_data_access,
    )

    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Get pool status
    service = UnitPoolService(db)
    pools = await service.get_pool_status(UUID(tenant_id))

    # UN06 AC1 & AC4: Filter based on role
    filtered_pools = filter_pool_status(pools, current_user.role)

    # Check if filtering returned an error
    if isinstance(filtered_pools, dict) and "error" in filtered_pools:
        raise HTTPException(
            status_code=403,
            detail=filtered_pools
        )

    # UN06 AC6: Audit log
    await log_data_access(
        db=db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="pool_status",
        endpoint="/status",
    )
    await db.commit()

    return {
        "tenant_id": tenant_id,
        "pools": filtered_pools,
        "tenant_status": tenant_status,
    }


@router.get("/status/{unit_type}", tags=["Unit Pool - Tenant Admin"])
async def get_unit_pool_by_type(
    unit_type: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get unit pool status for a specific unit type.
    """
    if unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)
    pools = await service.get_pool_status(UUID(tenant_id), unit_type)

    return pools.get(unit_type, {})


@router.get("/consumption-history", tags=["Unit Pool - All Roles"])
async def get_consumption_history(
    request: Request,
    unit_type: Optional[str] = Query(None, description="Filter by unit type"),
    user_id: Optional[str] = Query(None, description="Filter by user ID (Tenant Admin only)"),
    start_date: Optional[datetime] = Query(None, description="Start date filter"),
    end_date: Optional[datetime] = Query(None, description="End date filter"),
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    UN06 AC1 & AC4: Get consumption history with role-based filtering.

    Role-Based Visibility:
    - Tenant Admin: All users' consumption
    - Standard User: Only own consumption
    - Billing Manager: No access (use usage-summary instead)
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # UN06 AC7: Check tenant status
    from sqlalchemy import select
    from app.middleware.unit_visibility import (
        can_view_user_level_consumption,
        filter_consumption_logs,
        check_tenant_status_for_visibility,
        log_data_access,
        get_visibility_level,
        VisibilityLevel,
    )

    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # UN06 AC1: Check if Billing Manager (no access to consumption logs)
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.BILLING_ONLY:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Billing managers cannot view detailed consumption logs. Use /usage-summary for aggregated billing data.",
            }
        )

    # UN06 AC1 & AC4: Standard users can only view their own consumption
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        # Override user_id filter to current user
        user_id = str(current_user.id)
    # Tenant Admin: Can filter by any user_id or view all

    service = UnitPoolService(db)
    history = await service.get_consumption_history(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        user_id=UUID(user_id) if user_id else None,
        start_date=start_date,
        end_date=end_date,
        status=status,
        limit=limit,
        offset=offset,
    )

    # UN06 AC6: Audit log
    await log_data_access(
        db=db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="consumption_history",
        endpoint="/consumption-history",
        filters_applied={
            "unit_type": unit_type,
            "user_id": user_id,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        },
    )
    await db.commit()

    return {
        "items": history,
        "total": len(history),
        "limit": limit,
        "offset": offset,
        "visibility": visibility,
        "note": "Standard users see only their own consumption" if visibility == VisibilityLevel.OWN_AND_TEAM else None,
    }


@router.get("/usage-summary", tags=["Unit Pool - Admin & Billing"])
async def get_usage_summary(
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    UN06 AC1: Get aggregated usage summary with role-based filtering.

    Role-Based Visibility:
    - Tenant Admin: Full aggregated summary
    - Billing Manager: Billing-focused summary (no operational details)
    - Standard User: Restricted (use /consumption-history for own data)
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # UN06 AC7: Check tenant status
    from sqlalchemy import select
    from app.middleware.unit_visibility import (
        filter_usage_summary,
        check_tenant_status_for_visibility,
        log_data_access,
        get_visibility_level,
        VisibilityLevel,
    )

    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # UN06 AC1: Check if Standard User (no access to tenant-wide summary)
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Standard users cannot view tenant-wide usage summary. Use /consumption-history to view your own consumption.",
            }
        )

    end_date = datetime.utcnow()
    start_date = end_date - timedelta(days=days)

    service = UnitPoolService(db)
    summary = await service.get_usage_summary(
        tenant_id=UUID(tenant_id),
        start_date=start_date,
        end_date=end_date,
    )

    # UN06 AC1 & AC4: Filter summary based on role
    filtered_summary = filter_usage_summary(summary, current_user.role, current_user.id)

    # Check if filtering returned an error
    if isinstance(filtered_summary, dict) and "error" in filtered_summary:
        raise HTTPException(
            status_code=403,
            detail=filtered_summary
        )

    # UN06 AC6: Audit log
    await log_data_access(
        db=db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="usage_summary",
        endpoint="/usage-summary",
        filters_applied={"days": days},
    )
    await db.commit()

    return filtered_summary


@router.get("/check-availability/{unit_type}", response_model=CheckAvailabilityResponse, tags=["Unit Pool - Tenant Admin"])
async def check_unit_availability(
    unit_type: str,
    units_required: int = Query(1, ge=1),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    UN02: Pre-action validation - Check if units are available before starting an operation.
    Does NOT consume units. Use this before Resume Scoring, Assessment, or AI Interview.
    """
    if unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)
    available, units, message = await service.check_availability(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        units_required=units_required,
    )

    return CheckAvailabilityResponse(
        available=available,
        units_available=units,
        units_required=units_required,
        message=message,
    )


@router.post("/validate-before-action", tags=["Unit Pool - Validation"])
async def validate_before_action(
    unit_type: str = Body(..., description="RS, AS, or AIU"),
    units_required: int = Body(1, ge=1, description="Number of units needed"),
    action_type: str = Body(..., description="resume_scoring, assessment, ai_interview"),
    entity_id: Optional[str] = Body(None, description="ID of entity being processed"),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    UN02 AC1: Pre-action validation endpoint for frontend
    Validates unit availability and tenant status before user starts an operation.
    Returns detailed validation result with clear messaging.

    Use this before:
    - Starting Resume Scoring
    - Sending Assessment Invites
    - Initiating AI Interviews
    """
    if unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # UN02: Use validation helper
    from app.middleware.unit_validation import validate_unit_availability

    try:
        is_available, available_units, error_msg = await validate_unit_availability(
            db=db,
            tenant_id=UUID(tenant_id),
            unit_type=unit_type,
            units_required=units_required,
            user_id=current_user.id,
            action_description=action_type,
        )

        return {
            "valid": True,
            "can_proceed": True,
            "unit_type": unit_type,
            "unit_name": {"RS": "Resume Scoring", "AS": "Assessment", "AIU": "AI Interview"}.get(unit_type),
            "units_required": units_required,
            "units_available": available_units,
            "tenant_status": "ACTIVE",
            "message": f"✓ Sufficient units available. You can proceed with {action_type}.",
        }

    except HTTPException as e:
        # Return validation failure details
        detail = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}

        return {
            "valid": False,
            "can_proceed": False,
            "unit_type": unit_type,
            "unit_name": {"RS": "Resume Scoring", "AS": "Assessment", "AIU": "AI Interview"}.get(unit_type),
            "units_required": units_required,
            "units_available": detail.get("available_units", 0),
            "tenant_status": detail.get("tenant_status", "UNKNOWN"),
            "error": detail.get("error", "VALIDATION_FAILED"),
            "message": detail.get("message", "Cannot proceed with this action"),
            "action_required": detail.get("action_required", "Contact your administrator"),
        }


# =============================================================================
# SUPER ADMIN ENDPOINTS
# =============================================================================

@router.get("/admin/tenant/{tenant_id}/status", tags=["Unit Pool - Super Admin"])
async def admin_get_tenant_pool_status(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get unit pool status for any tenant (Super Admin only).
    """
    service = UnitPoolService(db)
    pools = await service.get_pool_status(UUID(tenant_id))

    # Get tenant info
    from sqlalchemy import select
    result = await db.execute(
        select(Tenant.name, Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant = result.first()

    return {
        "tenant_id": tenant_id,
        "tenant_name": tenant.name if tenant else None,
        "tenant_status": tenant.status if tenant else None,
        "pools": pools,
    }


@router.post("/admin/tenant/{tenant_id}/adjust", tags=["Unit Pool - Super Admin"])
async def admin_adjust_units(
    tenant_id: str,
    data: AdjustUnitsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Adjust unit balance for a tenant (Super Admin only).
    Positive adjustment adds units, negative deducts.
    """
    if data.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    service = UnitPoolService(db)

    try:
        balance_before, balance_after = await service.adjust_units(
            tenant_id=UUID(tenant_id),
            unit_type=data.unit_type,
            adjustment=data.adjustment,
            actor_id=UUID(str(current_user.id)),
            actor_email=current_user.email,
            actor_name=current_user.name,
            reason=data.reason,
            notes=data.notes,
            reference_type=data.reference_type,
            reference_id=data.reference_id,
            ip_address=request.client.host if request.client else None,
        )

        return {
            "success": True,
            "unit_type": data.unit_type,
            "adjustment": data.adjustment,
            "balance_before": balance_before,
            "balance_after": balance_after,
            "message": f"Successfully {'added' if data.adjustment > 0 else 'deducted'} {abs(data.adjustment)} {data.unit_type} units",
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/admin/tenant/{tenant_id}/set", tags=["Unit Pool - Super Admin"])
async def admin_set_units(
    tenant_id: str,
    data: SetUnitsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Set absolute unit balance for a tenant (Super Admin only).
    """
    if data.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    service = UnitPoolService(db)

    try:
        balance_before, balance_after = await service.set_units(
            tenant_id=UUID(tenant_id),
            unit_type=data.unit_type,
            new_balance=data.new_balance,
            actor_id=UUID(str(current_user.id)),
            actor_email=current_user.email,
            actor_name=current_user.name,
            reason=data.reason,
            notes=data.notes,
            ip_address=request.client.host if request.client else None,
        )

        return {
            "success": True,
            "unit_type": data.unit_type,
            "balance_before": balance_before,
            "balance_after": balance_after,
            "message": f"Successfully set {data.unit_type} units to {data.new_balance}",
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/admin/tenant/{tenant_id}/initialize", tags=["Unit Pool - Super Admin"])
async def admin_initialize_pool(
    tenant_id: str,
    data: InitializePoolRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Initialize or reinitialize unit pools for a tenant (Super Admin only).
    """
    from uuid import uuid4

    service = UnitPoolService(db)

    now = datetime.utcnow()
    billing_end = now + timedelta(days=data.billing_cycle_days)

    try:
        pools = await service.initialize_unit_pool(
            tenant_id=UUID(tenant_id),
            plan_id=uuid4(),  # Generate new plan reference
            plan_name=data.plan_name,
            units_config=data.units_config,
            billing_cycle_start=now,
            billing_cycle_end=billing_end,
            actor_id=UUID(str(current_user.id)),
            actor_email=current_user.email,
        )

        return {
            "success": True,
            "tenant_id": tenant_id,
            "pools_initialized": list(pools.keys()),
            "billing_cycle_start": now.isoformat(),
            "billing_cycle_end": billing_end.isoformat(),
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/admin/tenant/{tenant_id}/adjustments", tags=["Unit Pool - Super Admin"])
async def admin_get_adjustment_history(
    tenant_id: str,
    unit_type: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get adjustment history for a tenant (Super Admin only).
    """
    service = UnitPoolService(db)
    history = await service.get_adjustment_history(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        limit=limit,
        offset=offset,
    )

    return {
        "items": history,
        "total": len(history),
        "limit": limit,
        "offset": offset,
    }


@router.post("/admin/tenant/{tenant_id}/allocate-monthly", tags=["Unit Pool - Super Admin"])
async def admin_allocate_monthly_units(
    tenant_id: str,
    data: AllocateMonthlyUnitsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN05 AC2 & AC4: Allocate units for MONTHLY subscription.
    Called by control plane when:
    - Tenant subscribes to monthly plan (is_renewal=False)
    - Monthly billing cycle renews (is_renewal=True)

    Monthly behavior:
    - Units allocated PER billing cycle
    - Unused units do NOT roll over (reset to 0)
    - Fresh allocation at each cycle
    """
    from uuid import uuid4

    service = UnitPoolService(db)
    now = datetime.utcnow()
    billing_end = now + timedelta(days=data.billing_cycle_days)

    try:
        pools = await service.allocate_monthly_units(
            tenant_id=UUID(tenant_id),
            plan_id=uuid4(),
            plan_name=data.plan_name,
            units_config=data.units_config,
            billing_cycle_start=now,
            billing_cycle_end=billing_end,
            actor_id=UUID(str(current_user.id)),
            actor_email=current_user.email,
            is_renewal=data.is_renewal,
        )

        return {
            "success": True,
            "tenant_id": tenant_id,
            "subscription_type": "MONTHLY",
            "allocation_type": "RENEWAL" if data.is_renewal else "INITIAL",
            "pools_allocated": {k: float(v.available_units) for k, v in pools.items()},
            "billing_cycle_start": now.isoformat(),
            "billing_cycle_end": billing_end.isoformat(),
            "message": f"Monthly units {'renewed' if data.is_renewal else 'allocated'} successfully",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/admin/tenant/{tenant_id}/allocate-annual", tags=["Unit Pool - Super Admin"])
async def admin_allocate_annual_units(
    tenant_id: str,
    data: AllocateAnnualUnitsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN05 AC3 & AC4: Allocate units for ANNUAL subscription.
    Called by control plane when:
    - Tenant subscribes to annual plan (is_renewal=False)
    - Annual plan renews (is_renewal=True)

    Annual behavior:
    - Full-year unit pool allocated UPFRONT
    - Units valid for entire plan duration
    - Unused units EXPIRE at plan end
    """
    from uuid import uuid4

    service = UnitPoolService(db)
    now = datetime.utcnow()
    plan_end = now + timedelta(days=data.plan_duration_days)

    try:
        pools = await service.allocate_annual_units(
            tenant_id=UUID(tenant_id),
            plan_id=uuid4(),
            plan_name=data.plan_name,
            units_config=data.units_config,
            plan_start_date=now,
            plan_end_date=plan_end,
            actor_id=UUID(str(current_user.id)),
            actor_email=current_user.email,
            is_renewal=data.is_renewal,
        )

        return {
            "success": True,
            "tenant_id": tenant_id,
            "subscription_type": "ANNUAL",
            "allocation_type": "RENEWAL" if data.is_renewal else "INITIAL",
            "pools_allocated": {k: float(v.available_units) for k, v in pools.items()},
            "plan_start_date": now.isoformat(),
            "plan_end_date": plan_end.isoformat(),
            "expiry_date": plan_end.isoformat(),
            "message": f"Annual units {'renewed' if data.is_renewal else 'allocated'} successfully. Units expire on {plan_end.date()}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/admin/tenant/{tenant_id}/expire-annual", tags=["Unit Pool - Super Admin"])
async def admin_expire_annual_units(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN05 AC3: Expire unused units at annual plan end.
    Called by control plane when annual plan reaches end date.
    Sets all remaining units to 0 with audit logging.
    """
    service = UnitPoolService(db)
    now = datetime.utcnow()

    try:
        expired_counts = await service.expire_annual_units(
            tenant_id=UUID(tenant_id),
            plan_end_date=now,
        )

        return {
            "success": True,
            "tenant_id": tenant_id,
            "expired_at": now.isoformat(),
            "expired_units": expired_counts,
            "message": f"Expired {sum(expired_counts.values())} total units across all types",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# =============================================================================
# UN07: MANUAL UNIT ADD-ON PURCHASE ENDPOINTS
# =============================================================================

@router.post("/addon/request", tags=["Unit Pool - Add-On Purchase"])
async def request_addon_units(
    data: RequestAddonUnitsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN07 AC1: Tenant Admin requests manual add-on unit purchase.

    Creates a pending purchase request that requires Super Admin approval.
    Add-on units are valid only until current plan expiry.
    """
    if data.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)

    try:
        addon = await service.request_addon_units(
            tenant_id=UUID(tenant_id),
            unit_type=data.unit_type,
            requested_units=data.requested_units,
            requested_by=current_user.id,
            requested_by_email=current_user.email,
            requested_by_name=current_user.name,
            request_reason=data.request_reason,
            unit_price=data.unit_price,
        )

        return {
            "success": True,
            "addon_request_id": str(addon.id),
            "tenant_id": tenant_id,
            "unit_type": data.unit_type,
            "requested_units": float(data.requested_units),
            "status": addon.status,
            "valid_until": addon.valid_until.isoformat(),
            "message": f"Add-on purchase request submitted. Awaiting Super Admin approval. Units will be valid until {addon.valid_until.date()}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/addon/history", tags=["Unit Pool - Add-On Purchase"])
async def get_addon_purchase_history(
    request: Request,
    unit_type: Optional[str] = Query(None, description="Filter by unit type"),
    status: Optional[str] = Query(None, description="Filter by status (PENDING, APPROVED, REJECTED, EXPIRED)"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    UN07 AC7: Get add-on purchase history for the tenant.

    Tenant Admin can view all add-on purchases for their tenant.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)
    history = await service.get_addon_history(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        status=status,
        limit=limit,
        offset=offset,
    )

    return {
        "items": history,
        "total": len(history),
        "limit": limit,
        "offset": offset,
    }


@router.post("/admin/addon/{addon_id}/approve", tags=["Unit Pool - Super Admin"])
async def admin_approve_addon_request(
    addon_id: str,
    data: ApproveAddonRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN07 AC2 & AC3: Super Admin approves add-on purchase request.

    Approves the request and immediately adds units to tenant's shared pool.
    Super Admin can modify the requested quantity if needed.
    """
    service = UnitPoolService(db)

    try:
        addon = await service.approve_addon_request(
            addon_id=UUID(addon_id),
            approved_by=current_user.id,
            approved_by_email=current_user.email,
            approved_by_name=current_user.name,
            approved_units=data.approved_units,
            approval_notes=data.approval_notes,
        )

        return {
            "success": True,
            "addon_id": str(addon.id),
            "tenant_id": str(addon.tenant_id),
            "unit_type": addon.unit_type,
            "requested_units": float(addon.requested_units),
            "approved_units": float(addon.approved_units) if addon.approved_units else float(addon.requested_units),
            "status": addon.status,
            "applied_to_pool": addon.applied_to_pool,
            "applied_at": addon.applied_at.isoformat() if addon.applied_at else None,
            "valid_until": addon.valid_until.isoformat(),
            "message": f"Add-on purchase approved. {addon.approved_units} {addon.unit_type} units added to tenant's pool. Valid until {addon.valid_until.date()}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/admin/addon/{addon_id}/reject", tags=["Unit Pool - Super Admin"])
async def admin_reject_addon_request(
    addon_id: str,
    data: RejectAddonRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN07 AC2: Super Admin rejects add-on purchase request.

    Rejects the request with notes explaining the reason.
    """
    service = UnitPoolService(db)

    try:
        addon = await service.reject_addon_request(
            addon_id=UUID(addon_id),
            rejected_by=current_user.id,
            rejected_by_email=current_user.email,
            rejected_by_name=current_user.name,
            rejection_notes=data.rejection_notes,
        )

        return {
            "success": True,
            "addon_id": str(addon.id),
            "tenant_id": str(addon.tenant_id),
            "unit_type": addon.unit_type,
            "requested_units": float(addon.requested_units),
            "status": addon.status,
            "rejected_at": addon.rejected_at.isoformat() if addon.rejected_at else None,
            "rejection_notes": addon.approval_notes,  # Reused field
            "message": f"Add-on purchase request rejected",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/admin/addon/pending", tags=["Unit Pool - Super Admin"])
async def admin_get_pending_addon_requests(
    request: Request,
    unit_type: Optional[str] = Query(None, description="Filter by unit type"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN07: Super Admin views all pending add-on purchase requests across all tenants.

    Use this to see which tenants are requesting additional units.
    """
    from app.models.unit_pool import UnitAddon, AddonStatus

    query = select(UnitAddon).where(UnitAddon.status == AddonStatus.PENDING.value)

    if unit_type:
        query = query.where(UnitAddon.unit_type == unit_type)

    query = query.order_by(UnitAddon.created_at.desc())
    query = query.limit(limit).offset(offset)

    result = await db.execute(query)
    addons = result.scalars().all()

    service = UnitPoolService(db)
    items = [service._addon_to_dict(addon) for addon in addons]

    return {
        "items": items,
        "total": len(items),
        "limit": limit,
        "offset": offset,
    }


@router.post("/admin/tenant/{tenant_id}/expire-addons", tags=["Unit Pool - Super Admin"])
async def admin_expire_addon_units(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    UN07 AC4: Expire add-on units at plan end.

    Called by control plane when tenant's plan expires or renews.
    All unused add-on units are expired and removed from the pool.
    """
    service = UnitPoolService(db)
    now = datetime.utcnow()

    try:
        expired_counts = await service.expire_addon_units(
            tenant_id=UUID(tenant_id),
            plan_end_date=now,
        )

        return {
            "success": True,
            "tenant_id": tenant_id,
            "expired_at": now.isoformat(),
            "expired_addon_units": expired_counts,
            "message": f"Expired {sum(expired_counts.values())} total add-on units across all types",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/admin/tenant/{tenant_id}/consumption", tags=["Unit Pool - Super Admin"])
async def admin_get_consumption_history(
    tenant_id: str,
    unit_type: Optional[str] = Query(None),
    user_id: Optional[str] = Query(None),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get consumption history for any tenant (Super Admin only).
    """
    service = UnitPoolService(db)
    history = await service.get_consumption_history(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        user_id=UUID(user_id) if user_id else None,
        start_date=start_date,
        end_date=end_date,
        status=status,
        limit=limit,
        offset=offset,
    )

    return {
        "items": history,
        "total": len(history),
        "limit": limit,
        "offset": offset,
    }


# =============================================================================
# INTERNAL CONSUMPTION ENDPOINTS (For Feature Services)
# =============================================================================

@router.post("/consume", response_model=ConsumeUnitsResponse, tags=["Unit Pool - Internal"])
async def consume_units(
    data: ConsumeUnitsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Consume units from the tenant's pool.
    Called internally by feature services (Resume Scoring, Assessment, AI Interview).
    """
    if data.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)

    success, remaining, message = await service.consume_units(
        tenant_id=UUID(tenant_id),
        unit_type=data.unit_type,
        units=data.units,
        user_id=UUID(str(current_user.id)),
        user_email=current_user.email,
        user_name=current_user.name,
        entity_type=data.entity_type,
        entity_id=UUID(data.entity_id) if data.entity_id else None,
        entity_name=data.entity_name,
        job_description_id=UUID(data.job_description_id) if data.job_description_id else None,
        candidate_id=UUID(data.candidate_id) if data.candidate_id else None,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=request.headers.get("x-request-id"),
    )

    if not success:
        # Return 402 Payment Required for insufficient units
        raise HTTPException(
            status_code=402,
            detail={
                "success": False,
                "remaining_units": remaining,
                "message": message,
                "code": "INSUFFICIENT_UNITS",
            }
        )

    return ConsumeUnitsResponse(
        success=True,
        remaining_units=remaining,
        message=None,
    )


@router.post("/refund", tags=["Unit Pool - Internal"])
async def refund_units(
    unit_type: str = Body(...),
    units: int = Body(1, ge=1),
    reason: str = Body(...),
    entity_type: Optional[str] = Body(None),
    entity_id: Optional[str] = Body(None),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Refund units back to the pool (for failed operations).
    """
    if unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)

    try:
        new_balance = await service.refund_units(
            tenant_id=UUID(tenant_id),
            unit_type=unit_type,
            units=units,
            user_id=UUID(str(current_user.id)),
            reason=reason,
            entity_type=entity_type,
            entity_id=UUID(entity_id) if entity_id else None,
        )

        return {
            "success": True,
            "units_refunded": units,
            "new_balance": new_balance,
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))
