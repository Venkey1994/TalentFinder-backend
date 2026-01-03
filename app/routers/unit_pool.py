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
    total_allocated: int
    total_consumed: int
    total_adjusted: int
    available_units: int
    usage_percentage: float
    billing_cycle_start: Optional[str]
    billing_cycle_end: Optional[str]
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
    units_consumed: int
    status: str
    user_id: str
    user_email: Optional[str]
    user_name: Optional[str]
    entity_type: Optional[str]
    entity_id: Optional[str]
    entity_name: Optional[str]
    balance_before: Optional[int]
    balance_after: Optional[int]
    failure_reason: Optional[str]
    created_at: str


class AdjustmentLogEntry(BaseModel):
    """Adjustment log entry"""
    id: str
    unit_type: str
    action_type: str
    units_amount: int
    balance_before: int
    balance_after: int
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
    adjustment: int = Field(..., description="Positive to add, negative to deduct")
    reason: str = Field(..., min_length=3, max_length=100, description="Reason for adjustment")
    notes: Optional[str] = Field(None, max_length=500, description="Additional notes")
    reference_type: Optional[str] = Field(None, description="e.g., ticket, subscription")
    reference_id: Optional[str] = Field(None, description="Reference ID")


class SetUnitsRequest(BaseModel):
    """Request to set absolute unit balance"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    new_balance: int = Field(..., ge=0, description="New unit balance")
    reason: str = Field(..., min_length=3, max_length=100, description="Reason for change")
    notes: Optional[str] = Field(None, max_length=500, description="Additional notes")


class InitializePoolRequest(BaseModel):
    """Request to initialize unit pools"""
    plan_name: str = Field(..., description="Plan name for defaults")
    units_config: Optional[dict] = Field(None, description="Custom units {RS: x, AS: y, AIU: z}")
    billing_cycle_days: int = Field(30, description="Billing cycle length in days")


class ConsumeUnitsRequest(BaseModel):
    """Internal request to consume units"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    units: int = Field(1, ge=1, description="Number of units to consume")
    entity_type: Optional[str] = Field(None, description="e.g., resume, assessment, interview")
    entity_id: Optional[str] = Field(None, description="Entity UUID")
    entity_name: Optional[str] = Field(None, description="Entity name for logging")
    job_description_id: Optional[str] = Field(None, description="Related JD if applicable")
    candidate_id: Optional[str] = Field(None, description="Related candidate if applicable")


class ConsumeUnitsResponse(BaseModel):
    """Response from unit consumption"""
    success: bool
    remaining_units: int
    message: Optional[str]


class CheckAvailabilityResponse(BaseModel):
    """Response for availability check"""
    available: bool
    units_available: int
    units_required: int
    message: Optional[str]


class UsageSummaryResponse(BaseModel):
    """Usage summary response"""
    period: dict
    by_type: dict
    current_balances: dict


# =============================================================================
# TENANT ADMIN ENDPOINTS (RBAC02)
# =============================================================================

@router.get("/status", response_model=AllPoolsResponse, tags=["Unit Pool - Tenant Admin"])
async def get_unit_pool_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get current unit pool status for the tenant.
    Available to all authenticated users (read-only for viewers).
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(db)
    pools = await service.get_pool_status(UUID(tenant_id))

    # Get tenant status
    from sqlalchemy import select
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    return AllPoolsResponse(
        tenant_id=tenant_id,
        pools=pools,
        tenant_status=tenant_status,
    )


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


@router.get("/consumption-history", tags=["Unit Pool - Tenant Admin"])
async def get_consumption_history(
    request: Request,
    unit_type: Optional[str] = Query(None, description="Filter by unit type"),
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    start_date: Optional[datetime] = Query(None, description="Start date filter"),
    end_date: Optional[datetime] = Query(None, description="End date filter"),
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get consumption history for the tenant.
    Tenant Admin can see all consumption, other users see only their own.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Non-admins can only see their own consumption
    role = current_user.role
    if role not in ["tenant_admin", "admin"]:
        user_id = str(current_user.id)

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


@router.get("/usage-summary", tags=["Unit Pool - Tenant Admin"])
async def get_usage_summary(
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get aggregated usage summary for the tenant.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    end_date = datetime.utcnow()
    start_date = end_date - timedelta(days=days)

    service = UnitPoolService(db)
    summary = await service.get_usage_summary(
        tenant_id=UUID(tenant_id),
        start_date=start_date,
        end_date=end_date,
    )

    return summary


@router.get("/check-availability/{unit_type}", response_model=CheckAvailabilityResponse, tags=["Unit Pool - Tenant Admin"])
async def check_unit_availability(
    unit_type: str,
    units_required: int = Query(1, ge=1),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Check if units are available before starting an operation.
    Does not consume units.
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
