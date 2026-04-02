"""
UN01: Tenant-Level Shared Unit Pool API Endpoints

Endpoints for:
- Tenant Admin: View unit pool status and consumption history
- Super Admin: Adjust unit balances, view audit logs
- Feature Services: Consume units (internal)
"""
from typing import Optional, List
from uuid import UUID
from datetime import datetime, timedelta, date
from app.utils.tz import tz_now
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Body
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field

from app.database import get_db
from app.services.unit_pool import UnitPoolService, UnitPoolError, InsufficientUnitsError
from app.dependencies import get_current_user, get_client_ip, require_tenant_admin, CurrentUser, enforce_read_only_check, get_tenant_db
from app.models.tenant import Tenant
from app.models.unit_pool import UnitType
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.plan_downgrade import ReadOnlyModeException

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


class UsageTransparencyEntry(BaseModel):
    """Single entry in usage transparency data"""
    id: str
    unit_type: str
    units_consumed: float
    status: str
    created_at: str
    user_email: Optional[str]
    user_name: Optional[str]
    entity_type: Optional[str]
    entity_name: Optional[str]
    balance_before: Optional[float]
    balance_after: Optional[float]
    is_partial_deduction: bool
    is_non_deduction: bool
    deduction_category: str
    # Full details (when requested)
    team_id: Optional[str] = None
    team_name: Optional[str] = None
    job_description_id: Optional[str] = None
    candidate_id: Optional[str] = None
    overall_score: Optional[float] = None


class UsageTransparencyResponse(BaseModel):
    """Response for usage transparency data"""
    items: List[dict]
    total: int
    limit: int
    offset: int
    summary: dict


# =============================================================================
# TENANT ADMIN ENDPOINTS (RBAC02)
# =============================================================================

@router.get("/status", tags=["Unit Pool - All Roles"])
async def get_unit_pool_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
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
    service = UnitPoolService(tenant_db)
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
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="pool_status",
        endpoint="/status",
    )
    await tenant_db.commit()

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
    start_date: Optional[date] = Query(None, description="Start date filter (YYYY-MM-DD)"),
    end_date: Optional[date] = Query(None, description="End date filter (YYYY-MM-DD)"),
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: int = Query(100, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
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

    # Convert date → datetime (start of day / end of day)
    start_dt = datetime.combine(start_date, datetime.min.time()) if start_date else None
    end_dt = datetime.combine(end_date, datetime.max.time()) if end_date else None

    service = UnitPoolService(tenant_db)
    existing_users = await service.get_existing_users_for_usage()
    history = await service.get_consumption_history(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        user_id=UUID(user_id) if user_id else None,
        start_date=start_dt,
        end_date=end_dt,
        status=status,
        limit=limit,
        offset=offset,
    )

    # UN06 AC6: Audit log
    await log_data_access(
        db=tenant_db,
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
    await tenant_db.commit()

    # If unit_consumption_logs has no data, fall back to audit_logs in tenant schema
    # This handles the case where TenantUnitPool was never allocated (common for trials/new tenants)
    if not history and current_user.database_name:
        try:
            import asyncpg
            from app.config import settings as app_settings

            # Connect directly via asyncpg (avoids auto-migration issues)
            db_host = current_user.database_host or app_settings.DATABASE_HOST
            db_port = current_user.database_port or app_settings.DATABASE_PORT
            db_name = current_user.database_name
            schema_name = current_user.schema_name

            print(f"[UNIT-POOL] Fallback: querying audit_logs from {db_name}.{schema_name or 'public'}")

            conn = await asyncpg.connect(
                host=db_host,
                port=db_port,
                user=app_settings.DATABASE_USER,
                password=app_settings.DATABASE_PASSWORD,
                database=db_name,
                timeout=10,
            )
            try:
                # Set search_path for schema isolation
                if schema_name:
                    await conn.execute(f'SET search_path TO "{schema_name}", public')

                # Build query
                where_parts = ["a.units_consumed > 0", "a.unit_type IS NOT NULL"]
                query_params = []
                param_idx = 1

                if unit_type:
                    where_parts.append(f"a.unit_type = ${param_idx}")
                    query_params.append(unit_type)
                    param_idx += 1
                if user_id:
                    where_parts.append(f"a.user_id = ${param_idx}::uuid")
                    query_params.append(user_id)
                    param_idx += 1
                if start_dt:
                    where_parts.append(f"a.created_at >= ${param_idx}")
                    query_params.append(start_dt)
                    param_idx += 1
                if end_dt:
                    where_parts.append(f"a.created_at <= ${param_idx}")
                    query_params.append(end_dt)
                    param_idx += 1
                if status and status.upper() == "SUCCESS":
                    where_parts.append("a.action NOT LIKE '%_failed'")
                    where_parts.append("a.action != 'quota_exhausted'")
                    where_parts.append("a.action != 'user_limit_exceeded'")

                where_clause = " AND ".join(where_parts)

                # Count total
                count_sql = f"SELECT COUNT(*) FROM audit_logs a WHERE {where_clause}"
                total_count = await conn.fetchval(count_sql, *query_params)

                # Get records (JOIN users to get name/email)
                data_sql = f"""
                    SELECT a.id, a.action, a.entity_type, a.entity_id, a.user_id,
                           a.units_consumed, a.unit_type, a.details, a.created_at,
                           u.full_name AS user_name, u.email AS user_email
                    FROM audit_logs a
                    LEFT JOIN users u ON a.user_id = u.id
                    WHERE {where_clause}
                    ORDER BY a.created_at DESC
                    LIMIT ${param_idx} OFFSET ${param_idx + 1}
                """
                query_params.extend([limit, offset])
                rows = await conn.fetch(data_sql, *query_params)

                history = []
                for row in rows:
                    import json
                    details = json.loads(row['details']) if row['details'] and isinstance(row['details'], str) else (row['details'] or {})
                    actual_units = details.get("units_consumed_actual", row['units_consumed']) if isinstance(details, dict) else row['units_consumed']
                    entity_name = None
                    if isinstance(details, dict):
                        entity_name = details.get("candidate_name") or details.get("file_name") or details.get("jd_title")
                    history.append({
                        "id": str(row['id']),
                        "unit_type": row['unit_type'],
                        "units_consumed": float(actual_units) if actual_units else float(row['units_consumed']),
                        "status": "SUCCESS",
                        "user_id": str(row['user_id']) if row['user_id'] else None,
                        "user_email": row['user_email'],
                        "user_name": row['user_name'],
                        "entity_type": row['entity_type'],
                        "entity_id": str(row['entity_id']) if row['entity_id'] else None,
                        "entity_name": entity_name,
                        "balance_before": details.get("balance_before") if isinstance(details, dict) else None,
                        "balance_after": details.get("balance_after") if isinstance(details, dict) else None,
                        "created_at": row['created_at'].isoformat() if row['created_at'] else None,
                        "source": "audit_logs",
                    })

                return {
                    "items": history,
                    "total": total_count or 0,
                    "limit": limit,
                    "offset": offset,
                    "users": existing_users,
                    "visibility": visibility,
                    "source": "audit_logs",
                    "note": "Consumption data sourced from audit logs" if history else None,
                }
            finally:
                await conn.close()
        except Exception as fallback_err:
            print(f"[UNIT-POOL] Audit log fallback failed: {fallback_err}")
            import traceback
            traceback.print_exc()

    return {
        "items": history,
        "total": len(history),
        "limit": limit,
        "offset": offset,
        "users": existing_users,
        "visibility": visibility,
        "note": "Standard users see only their own consumption" if visibility == VisibilityLevel.OWN_AND_TEAM else None,
    }


@router.get("/usage-summary", tags=["Unit Pool - Admin & Billing"])
async def get_usage_summary(
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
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

    end_date = tz_now()
    start_date = end_date - timedelta(days=days)

    service = UnitPoolService(tenant_db)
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
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="usage_summary",
        endpoint="/usage-summary",
        filters_applied={"days": days},
    )
    await tenant_db.commit()

    return filtered_summary


@router.get("/usage-transparency", response_model=UsageTransparencyResponse, tags=["Unit Pool - Usage Transparency"])
async def get_usage_transparency(
    request: Request,
    unit_type: Optional[str] = Query(None, description="Filter by unit type (RS, AS, AIU)"),
    start_date: Optional[date] = Query(None, description="Start date filter (YYYY-MM-DD)"),
    end_date: Optional[date] = Query(None, description="End date filter (YYYY-MM-DD)"),
    include_non_deductions: bool = Query(True, description="Include failed/abandoned actions (0 unit)"),
    include_partial_deductions: bool = Query(True, description="Include partial deductions (0.5 AS, etc.)"),
    deduction_category: Optional[str] = Query(None, description="Filter by category: FULL, PARTIAL, NON_DEDUCTION"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Feature Usage Transparency: Visibility of Unit Deductions in Dashboard.

    Provides detailed visibility into unit consumption with categorization:
    - **Full Deductions** (1.0 units): Resume Scoring (RS), Assessment invite sent (AS), AI Interview session (AIU)
    - **Partial Deductions** (0.5 units): Partial assessment completion, session cutoff
    - **Non-Deductions** (0 units): Failed operations, abandoned sessions, insufficient units

    Role-Based Access:
    - Tenant Admin: Full access to all consumption data with details
    - Billing Manager: Summary only (use /usage-summary instead)
    - Standard User: Own consumption only

    Returns comprehensive usage data including:
    - Deduction category classification
    - Team/JD/Candidate associations
    - Score results where applicable
    - Summary statistics by unit type and status
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role-based access check
    from app.middleware.unit_visibility import (
        get_visibility_level,
        log_data_access,
        check_tenant_status_for_visibility,
        VisibilityLevel,
    )
    from sqlalchemy import select

    # Check tenant status
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Billing Manager: No access to detailed transparency data
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.BILLING_ONLY:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Billing managers cannot view detailed usage transparency. Use /usage-summary for aggregated billing data.",
            }
        )

    # Standard User: Only own consumption
    user_filter = None
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        user_filter = current_user.id

    # Validate deduction_category if provided
    if deduction_category and deduction_category not in ["FULL", "PARTIAL", "NON_DEDUCTION"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid deduction_category. Must be FULL, PARTIAL, or NON_DEDUCTION"
        )

    # Convert date → datetime (start of day / end of day)
    start_dt = datetime.combine(start_date, datetime.min.time()) if start_date else None
    end_dt = datetime.combine(end_date, datetime.max.time()) if end_date else None

    # Get transparency data from service
    service = UnitPoolService(tenant_db)
    data = await service.get_usage_transparency_data(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        start_date=start_dt,
        end_date=end_dt,
        include_non_deductions=include_non_deductions,
        include_partial_deductions=include_partial_deductions,
        deduction_category=deduction_category,
        user_id=user_filter,
        limit=limit,
        offset=offset,
    )

    # Audit log
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="usage_transparency",
        endpoint="/usage-transparency",
        filters_applied={
            "unit_type": unit_type,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "include_non_deductions": include_non_deductions,
            "include_partial_deductions": include_partial_deductions,
            "deduction_category": deduction_category,
        },
    )
    await tenant_db.commit()

    return UsageTransparencyResponse(
        items=data["items"],
        total=data["total"],
        limit=limit,
        offset=offset,
        summary=data["summary"],
    )


@router.get("/usage-transparency/summary", tags=["Unit Pool - Usage Transparency"])
async def get_usage_transparency_summary(
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Feature Usage Transparency: Summary statistics for unit deductions.

    Provides aggregated statistics:
    - Total by unit type (RS, AS, AIU)
    - Breakdown by deduction category (Full, Partial, Non-Deduction)
    - Status distribution (SUCCESS, FAILED, ABANDONED, etc.)

    Role-Based Access:
    - Tenant Admin: Full summary
    - Billing Manager: Billing-focused summary
    - Standard User: Own consumption summary only
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    from app.middleware.unit_visibility import (
        get_visibility_level,
        log_data_access,
        check_tenant_status_for_visibility,
        VisibilityLevel,
    )
    from sqlalchemy import select

    # Check tenant status
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    visibility = get_visibility_level(current_user.role)
    user_filter = None
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        user_filter = current_user.id

    end_date = tz_now()
    start_date = end_date - timedelta(days=days)

    service = UnitPoolService(tenant_db)
    data = await service.get_usage_transparency_data(
        tenant_id=UUID(tenant_id),
        start_date=start_date,
        end_date=end_date,
        include_non_deductions=True,
        include_partial_deductions=True,
        user_id=user_filter,
        limit=10000,  # Get all for summary
        offset=0,
    )

    # Audit log
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="usage_transparency_summary",
        endpoint="/usage-transparency/summary",
        filters_applied={"days": days},
    )
    await tenant_db.commit()

    return {
        "tenant_id": tenant_id,
        "period": {
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "days": days,
        },
        "summary": data["summary"],
        "total_records": data["total"],
        "visibility_scope": "own_consumption" if user_filter else "tenant_wide",
    }


# =============================================================================
# EXPORT ENDPOINTS - Tenant Usage History View
# =============================================================================

@router.get("/export/consumption-history", tags=["Unit Pool - Export"])
async def export_consumption_history(
    request: Request,
    format: str = Query("csv", description="Export format: csv or excel"),
    unit_type: Optional[str] = Query(None, description="Filter by unit type (RS, AS, AIU)"),
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    status: Optional[str] = Query(None, description="Filter by status"),
    start_date: Optional[str] = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="End date (YYYY-MM-DD)"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Tenant Usage History View: Export consumption history as CSV or Excel.

    Role-Based Access:
    - Tenant Admin: Can export all users' consumption
    - Standard User: Can only export own consumption

    Returns downloadable file with consumption data.
    """
    from fastapi.responses import StreamingResponse
    from io import StringIO, BytesIO
    import csv
    from datetime import datetime as dt

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role-based filtering
    from app.middleware.unit_visibility import (
        get_visibility_level,
        log_data_access,
        VisibilityLevel,
    )

    visibility = get_visibility_level(current_user.role)

    # Standard users can only export their own data
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        user_id = str(current_user.id)

    # Parse date filters
    parsed_start = None
    parsed_end = None
    if start_date:
        try:
            parsed_start = dt.strptime(start_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
    if end_date:
        try:
            parsed_end = dt.strptime(end_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")

    # Get consumption history (no limit for export)
    service = UnitPoolService(tenant_db)
    history = await service.get_consumption_history(
        tenant_id=UUID(tenant_id),
        unit_type=unit_type,
        user_id=UUID(user_id) if user_id else None,
        start_date=parsed_start,
        end_date=parsed_end,
        status=status,
        limit=10000,  # Maximum export limit
        offset=0,
    )

    # Audit log the export
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="consumption_history_export",
        endpoint="/export/consumption-history",
        filters_applied={
            "format": format,
            "unit_type": unit_type,
            "user_id": user_id,
            "status": status,
            "start_date": start_date,
            "end_date": end_date,
            "record_count": len(history),
        },
    )
    await tenant_db.commit()

    if format.lower() == "csv":
        # Generate CSV
        output = StringIO()
        writer = csv.writer(output)

        # Header row
        writer.writerow([
            "ID", "Date", "Unit Type", "Units Consumed", "Status",
            "User Email", "User Name", "Entity Type", "Entity Name",
            "Balance Before", "Balance After", "Failure Reason", "Score"
        ])

        # Data rows
        for entry in history:
            writer.writerow([
                entry.get("id", ""),
                entry.get("created_at", ""),
                entry.get("unit_type", ""),
                entry.get("units_consumed", 0),
                entry.get("status", ""),
                entry.get("user_email", ""),
                entry.get("user_name", ""),
                entry.get("entity_type", ""),
                entry.get("entity_name", ""),
                entry.get("balance_before", ""),
                entry.get("balance_after", ""),
                entry.get("failure_reason", ""),
                entry.get("overall_score", ""),
            ])

        output.seek(0)
        filename = f"consumption_history_{dt.tz_now().strftime('%Y%m%d_%H%M%S')}.csv"

        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    elif format.lower() == "excel":
        # Generate Excel using openpyxl
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="Excel export requires openpyxl library. Please install it."
            )

        wb = Workbook()
        ws = wb.active
        ws.title = "Consumption History"

        # Header styling
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")

        # Header row
        headers = [
            "ID", "Date", "Unit Type", "Units Consumed", "Status",
            "User Email", "User Name", "Entity Type", "Entity Name",
            "Balance Before", "Balance After", "Failure Reason", "Score"
        ]
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

        # Data rows
        for row_idx, entry in enumerate(history, 2):
            ws.cell(row=row_idx, column=1, value=entry.get("id", ""))
            ws.cell(row=row_idx, column=2, value=entry.get("created_at", ""))
            ws.cell(row=row_idx, column=3, value=entry.get("unit_type", ""))
            ws.cell(row=row_idx, column=4, value=entry.get("units_consumed", 0))
            ws.cell(row=row_idx, column=5, value=entry.get("status", ""))
            ws.cell(row=row_idx, column=6, value=entry.get("user_email", ""))
            ws.cell(row=row_idx, column=7, value=entry.get("user_name", ""))
            ws.cell(row=row_idx, column=8, value=entry.get("entity_type", ""))
            ws.cell(row=row_idx, column=9, value=entry.get("entity_name", ""))
            ws.cell(row=row_idx, column=10, value=entry.get("balance_before", ""))
            ws.cell(row=row_idx, column=11, value=entry.get("balance_after", ""))
            ws.cell(row=row_idx, column=12, value=entry.get("failure_reason", ""))
            ws.cell(row=row_idx, column=13, value=entry.get("overall_score", ""))

        # Auto-adjust column widths
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except:
                    pass
            adjusted_width = min(max_length + 2, 50)
            ws.column_dimensions[column].width = adjusted_width

        # Save to BytesIO
        output = BytesIO()
        wb.save(output)
        output.seek(0)

        filename = f"consumption_history_{dt.tz_now().strftime('%Y%m%d_%H%M%S')}.xlsx"

        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    else:
        raise HTTPException(status_code=400, detail="Invalid format. Use 'csv' or 'excel'")


@router.get("/export/usage-summary", tags=["Unit Pool - Export"])
async def export_usage_summary(
    request: Request,
    format: str = Query("csv", description="Export format: csv or excel"),
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Tenant Usage History View: Export usage summary as CSV or Excel.

    Role-Based Access:
    - Tenant Admin: Full summary export
    - Billing Manager: Billing-focused summary
    - Standard User: Not allowed

    Returns downloadable file with usage summary data.
    """
    from fastapi.responses import StreamingResponse
    from io import StringIO, BytesIO
    import csv
    from datetime import datetime as dt

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role-based access check
    from app.middleware.unit_visibility import (
        get_visibility_level,
        filter_usage_summary,
        log_data_access,
        VisibilityLevel,
    )

    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        raise HTTPException(
            status_code=403,
            detail="Standard users cannot export tenant-wide usage summary."
        )

    end_date = tz_now()
    start_date = end_date - timedelta(days=days)

    service = UnitPoolService(tenant_db)
    summary = await service.get_usage_summary(
        tenant_id=UUID(tenant_id),
        start_date=start_date,
        end_date=end_date,
    )

    # Filter based on role
    filtered_summary = filter_usage_summary(summary, current_user.role, current_user.id)

    # Audit log the export
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="usage_summary_export",
        endpoint="/export/usage-summary",
        filters_applied={"format": format, "days": days},
    )
    await tenant_db.commit()

    if format.lower() == "csv":
        output = StringIO()
        writer = csv.writer(output)

        # Header
        writer.writerow(["Usage Summary Report"])
        writer.writerow([f"Period: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"])
        writer.writerow([])

        # Unit type breakdown
        writer.writerow(["Unit Type", "Consumption Count", "Total Consumed"])
        by_type = filtered_summary.get("by_type", {})
        for unit_type, data in by_type.items():
            writer.writerow([
                unit_type,
                data.get("consumption_count", 0),
                data.get("total_consumed", 0),
            ])

        writer.writerow([])

        # Current balances
        writer.writerow(["Current Balances"])
        writer.writerow(["Unit Type", "Total Allocated", "Total Consumed", "Available Units", "Usage %"])
        balances = filtered_summary.get("current_balances", {})
        for unit_type, data in balances.items():
            writer.writerow([
                unit_type,
                data.get("total_allocated", 0),
                data.get("total_consumed", 0),
                data.get("available_units", 0),
                f"{data.get('usage_percentage', 0):.1f}%",
            ])

        output.seek(0)
        filename = f"usage_summary_{dt.tz_now().strftime('%Y%m%d_%H%M%S')}.csv"

        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    elif format.lower() == "excel":
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
        except ImportError:
            raise HTTPException(status_code=500, detail="Excel export requires openpyxl library.")

        wb = Workbook()
        ws = wb.active
        ws.title = "Usage Summary"

        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        title_font = Font(bold=True, size=14)

        # Title
        ws.cell(row=1, column=1, value="Usage Summary Report").font = title_font
        ws.cell(row=2, column=1, value=f"Period: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}")

        # Unit type breakdown
        row = 4
        headers = ["Unit Type", "Consumption Count", "Total Consumed"]
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=row, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill

        by_type = filtered_summary.get("by_type", {})
        for unit_type, data in by_type.items():
            row += 1
            ws.cell(row=row, column=1, value=unit_type)
            ws.cell(row=row, column=2, value=data.get("consumption_count", 0))
            ws.cell(row=row, column=3, value=data.get("total_consumed", 0))

        # Current balances
        row += 2
        ws.cell(row=row, column=1, value="Current Balances").font = Font(bold=True, size=12)
        row += 1
        headers = ["Unit Type", "Total Allocated", "Total Consumed", "Available Units", "Usage %"]
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=row, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill

        balances = filtered_summary.get("current_balances", {})
        for unit_type, data in balances.items():
            row += 1
            ws.cell(row=row, column=1, value=unit_type)
            ws.cell(row=row, column=2, value=data.get("total_allocated", 0))
            ws.cell(row=row, column=3, value=data.get("total_consumed", 0))
            ws.cell(row=row, column=4, value=data.get("available_units", 0))
            ws.cell(row=row, column=5, value=f"{data.get('usage_percentage', 0):.1f}%")

        # Auto-adjust columns
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except:
                    pass
            ws.column_dimensions[column].width = min(max_length + 2, 50)

        output = BytesIO()
        wb.save(output)
        output.seek(0)

        filename = f"usage_summary_{dt.tz_now().strftime('%Y%m%d_%H%M%S')}.xlsx"

        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    else:
        raise HTTPException(status_code=400, detail="Invalid format. Use 'csv' or 'excel'")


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
            "message": f"Sufficient units available. You can proceed with {action_type}.",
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
            ip_address=get_client_ip(request),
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
            ip_address=get_client_ip(request),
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

    now = tz_now()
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
    now = tz_now()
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
    now = tz_now()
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
    now = tz_now()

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

        # Log audit entry for addon purchase approval (Usage & Billing visibility)
        try:
            await log_audit(
                db=db,
                tenant_id=addon.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ADDON_PURCHASE,
                entity_type="addon",
                entity_id=addon.id,
                details={
                    "addon_type": "unit_topup",
                    "unit_type": addon.unit_type,
                    "requested_units": float(addon.requested_units),
                    "approved_units": float(addon.approved_units) if addon.approved_units else float(addon.requested_units),
                    "status": addon.status,
                    "valid_until": addon.valid_until.isoformat(),
                    "approval_notes": data.approval_notes,
                    "source": "unit_pool_addon",
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=int(addon.approved_units) if addon.approved_units else int(addon.requested_units),
                unit_type=addon.unit_type,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[UNIT_POOL] Addon approval audit log failed (non-blocking): {audit_err}")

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
    now = tz_now()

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
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Consume units from the tenant's pool.
    Called internally by feature services (Resume Scoring, Assessment, AI Interview).
    """
    # PS06: Check if tenant is in read-only mode (downgrade enforcement)
    try:
        await enforce_read_only_check(current_user, f"unit_consumption_{data.unit_type}", db)
    except ReadOnlyModeException as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "READ_ONLY_MODE",
                "message": e.message,
                "violations": e.violations,
                "action_attempted": f"unit_consumption_{data.unit_type}",
            }
        )

    if data.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = UnitPoolService(tenant_db)

    # Team-Level Usage Visibility: Look up user's current team for consumption tracking
    # Must use tenant_db since teams/team_members are in tenant schema
    from app.middleware.unit_visibility import get_user_team
    user_team = await get_user_team(tenant_db, UUID(tenant_id), UUID(str(current_user.id)))
    team_id = user_team["team_id"] if user_team else None
    team_name = user_team["team_name"] if user_team else None

    success, remaining, message = await service.consume_units(
        tenant_id=UUID(tenant_id),
        unit_type=data.unit_type,
        units=data.units,
        user_id=UUID(str(current_user.id)),
        user_email=current_user.email,
        user_name=current_user.name,
        team_id=team_id,
        team_name=team_name,
        entity_type=data.entity_type,
        entity_id=UUID(data.entity_id) if data.entity_id else None,
        entity_name=data.entity_name,
        job_description_id=UUID(data.job_description_id) if data.job_description_id else None,
        candidate_id=UUID(data.candidate_id) if data.candidate_id else None,
        ip_address=get_client_ip(request),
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

    # Log audit entry for Usage & Billing visibility
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USAGE_RECORDED,
            entity_type="quota",
            entity_id=UUID(data.entity_id) if data.entity_id else None,
            details={
                "unit_type": data.unit_type,
                "units_consumed": data.units,
                "entity_type": data.entity_type,
                "entity_name": data.entity_name,
                "remaining_units": remaining,
                "source": "unit_pool",
            },
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            units_consumed=int(data.units),
            unit_type=data.unit_type,
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as audit_err:
        # Don't fail the main operation if audit logging fails
        print(f"[UNIT_POOL] Audit log failed (non-blocking): {audit_err}")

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


# =============================================================================
# FAILED & ABANDONED ACTION LOGGING ENDPOINTS
# =============================================================================

class LogAbandonedActionRequest(BaseModel):
    """Request to log an abandoned action"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    entity_type: str = Field(..., description="Entity type: resume_scoring, assessment_attempt, etc.")
    entity_id: Optional[str] = Field(None, description="Entity UUID")
    entity_name: Optional[str] = Field(None, description="Entity name")
    reason: Optional[str] = Field(None, description="Reason for abandonment")
    job_description_id: Optional[str] = Field(None, description="JD UUID (for RS)")
    candidate_id: Optional[str] = Field(None, description="Candidate UUID (for AS)")


class LogInterruptedActionRequest(BaseModel):
    """Request to log an interrupted action"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    entity_type: str = Field(..., description="Entity type: resume_scoring, assessment_attempt, etc.")
    entity_id: Optional[str] = Field(None, description="Entity UUID")
    entity_name: Optional[str] = Field(None, description="Entity name")
    reason: Optional[str] = Field(None, description="Reason for interruption")
    job_description_id: Optional[str] = Field(None, description="JD UUID (for RS)")
    candidate_id: Optional[str] = Field(None, description="Candidate UUID (for AS)")


@router.post("/log-abandoned", tags=["Unit Pool - Failed & Abandoned"])
async def log_abandoned_action_endpoint(
    request_body: LogAbandonedActionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Failed & Abandoned Action Logging: Log an abandoned action with 0 units.

    Called when a user abandons an action mid-process (e.g., closes browser,
    navigates away, cancels operation).

    No units are deducted. Creates audit trail for reporting.
    """
    from app.middleware.unit_validation import log_abandoned_action

    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    log_id = await log_abandoned_action(
        db=db,
        tenant_id=tenant_id,
        user_id=current_user.id,
        unit_type=request_body.unit_type,
        entity_type=request_body.entity_type,
        entity_id=UUID(request_body.entity_id) if request_body.entity_id else None,
        entity_name=request_body.entity_name,
        reason=request_body.reason,
        job_description_id=UUID(request_body.job_description_id) if request_body.job_description_id else None,
        candidate_id=UUID(request_body.candidate_id) if request_body.candidate_id else None,
    )

    return {
        "success": True,
        "log_id": str(log_id) if log_id else None,
        "status": "ABANDONED",
        "units_consumed": 0,
        "message": "Abandoned action logged successfully",
    }


@router.post("/log-interrupted", tags=["Unit Pool - Failed & Abandoned"])
async def log_interrupted_action_endpoint(
    request_body: LogInterruptedActionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Failed & Abandoned Action Logging: Log an interrupted action with 0 units.

    Called when an action is interrupted due to connection loss, session timeout,
    or system issues that prevent completion.

    No units are deducted. Creates audit trail for reporting.
    """
    from app.middleware.unit_validation import log_interrupted_action

    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    log_id = await log_interrupted_action(
        db=db,
        tenant_id=tenant_id,
        user_id=current_user.id,
        unit_type=request_body.unit_type,
        entity_type=request_body.entity_type,
        entity_id=UUID(request_body.entity_id) if request_body.entity_id else None,
        entity_name=request_body.entity_name,
        reason=request_body.reason,
        job_description_id=UUID(request_body.job_description_id) if request_body.job_description_id else None,
        candidate_id=UUID(request_body.candidate_id) if request_body.candidate_id else None,
    )

    return {
        "success": True,
        "log_id": str(log_id) if log_id else None,
        "status": "INTERRUPTED",
        "units_consumed": 0,
        "message": "Interrupted action logged successfully",
    }


# =============================================================================
# TEAM-LEVEL USAGE VISIBILITY ENDPOINTS
# =============================================================================

class TeamUsageSummaryResponse(BaseModel):
    """Response for team usage summary"""
    team_id: str
    team_name: Optional[str]
    reporting_scope: str
    period: dict
    by_type: dict
    note: str


@router.get("/teams/{team_id}/usage", tags=["Unit Pool - Team Usage"])
async def get_team_usage_summary(
    team_id: str,
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Team-Level Usage Visibility: Get usage summary for a specific team.

    Role-Based Access:
    - Tenant Admin: Can view any team's usage
    - Standard User/Viewer: Can only view their own team's usage
    - Billing Manager: No access to team-level details

    Returns aggregated usage without exposing individual user consumption.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    from app.middleware.unit_visibility import (
        can_user_view_team,
        get_team_consumption_summary,
        log_data_access,
        check_tenant_status_for_visibility,
        get_visibility_level,
        VisibilityLevel,
    )
    from sqlalchemy import select

    # Check tenant status
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Check if Billing Manager (no team-level access)
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.BILLING_ONLY:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Billing managers cannot view team-level usage details. Use /usage-summary for aggregated billing data.",
            }
        )

    # Check if user can view this team's data (teams are in tenant schema)
    can_view = await can_user_view_team(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        target_team_id=UUID(team_id),
    )

    if not can_view:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "TEAM_ACCESS_DENIED",
                "message": "You can only view usage data for teams you belong to.",
            }
        )

    # Get team usage summary
    end_date = tz_now()
    start_date = end_date - timedelta(days=days)

    summary = await get_team_consumption_summary(
        db=db,
        tenant_id=UUID(tenant_id),
        team_id=UUID(team_id),
        start_date=start_date,
        end_date=end_date,
        tenant_db=tenant_db,
    )

    # Audit log
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="team_usage",
        endpoint=f"/teams/{team_id}/usage",
        filters_applied={"days": days, "team_id": team_id},
    )
    await tenant_db.commit()

    return summary


@router.get("/teams/usage", tags=["Unit Pool - Team Usage"])
async def get_all_teams_usage_summary(
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize (ignored if start_date/end_date provided)"),
    start_date: Optional[date] = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[date] = Query(None, description="End date (YYYY-MM-DD)"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Team-Level Usage Visibility: Get usage summary for all teams (Tenant Admin only).

    Returns aggregated usage for all teams in the tenant.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    from app.middleware.unit_visibility import (
        get_all_teams_consumption_summary,
        log_data_access,
        check_tenant_status_for_visibility,
        get_visibility_level,
        VisibilityLevel,
    )
    from sqlalchemy import select

    # Check tenant status
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Only Tenant Admin can view all teams
    visibility = get_visibility_level(current_user.role)
    if visibility != VisibilityLevel.FULL:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Only Tenant Admin can view usage for all teams. Use /teams/{team_id}/usage to view your team's usage.",
            }
        )

    # Get all teams usage
    if start_date and end_date:
        from datetime import datetime as _dt
        end_dt = _dt.combine(end_date, _dt.max.time()).replace(tzinfo=tz_now().tzinfo)
        start_dt = _dt.combine(start_date, _dt.min.time()).replace(tzinfo=tz_now().tzinfo)
    else:
        end_dt = tz_now()
        start_dt = end_dt - timedelta(days=days)

    summaries = await get_all_teams_consumption_summary(
        db=db,
        tenant_id=UUID(tenant_id),
        start_date=start_dt,
        end_date=end_dt,
        tenant_db=tenant_db,
    )

    # Audit log
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="all_teams_usage",
        endpoint="/teams/usage",
        filters_applied={"days": days, "start_date": str(start_date), "end_date": str(end_date)},
    )
    await tenant_db.commit()

    return {
        "tenant_id": tenant_id,
        "reporting_scope": "all_teams",
        "period": {
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
        },
        "teams": summaries,
        "total_teams": len(summaries),
    }


@router.get("/my-teams/usage", tags=["Unit Pool - Team Usage"])
async def get_my_teams_usage_summary(
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize (ignored if start_date/end_date provided)"),
    start_date: Optional[date] = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[date] = Query(None, description="End date (YYYY-MM-DD)"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Team-Level Usage Visibility: Get usage summary for teams the current user belongs to.

    Available for Standard Users and Viewers to see their team's usage.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    from app.middleware.unit_visibility import (
        get_user_teams,
        get_team_consumption_summary,
        log_data_access,
        check_tenant_status_for_visibility,
        get_visibility_level,
        VisibilityLevel,
    )
    from sqlalchemy import select

    # Check tenant status
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Check if Billing Manager (no team-level access)
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.BILLING_ONLY:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Billing managers cannot view team-level usage details.",
            }
        )

    # Get user's teams (teams are in tenant schema)
    user_teams = await get_user_teams(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
    )

    if not user_teams:
        return {
            "tenant_id": tenant_id,
            "reporting_scope": "my_teams",
            "period": {
                "start": None,
                "end": None,
            },
            "teams": [],
            "total_teams": 0,
            "note": "You are not a member of any team.",
        }

    # Get usage for each team
    if start_date and end_date:
        from datetime import datetime as _dt
        end_dt = _dt.combine(end_date, _dt.max.time()).replace(tzinfo=tz_now().tzinfo)
        start_dt = _dt.combine(start_date, _dt.min.time()).replace(tzinfo=tz_now().tzinfo)
    else:
        end_dt = tz_now()
        start_dt = end_dt - timedelta(days=days)

    summaries = []
    for team in user_teams:
        summary = await get_team_consumption_summary(
            db=db,
            tenant_id=UUID(tenant_id),
            team_id=team["team_id"],
            start_date=start_dt,
            end_date=end_dt,
            include_team_name=False,
            tenant_db=tenant_db,  # Must forward so member_ids can be fetched from tenant schema
        )
        summary["team_name"] = team["team_name"]
        summaries.append(summary)

    # Audit log
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="my_teams_usage",
        endpoint="/my-teams/usage",
        filters_applied={"days": days, "start_date": str(start_date), "end_date": str(end_date)},
    )
    await tenant_db.commit()

    return {
        "tenant_id": tenant_id,
        "reporting_scope": "my_teams",
        "period": {
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
        },
        "teams": summaries,
        "total_teams": len(summaries),
    }


@router.get("/teams/{team_id}/members/usage", tags=["Unit Pool - Team Usage"])
async def get_team_members_usage(
    team_id: str,
    request: Request,
    days: int = Query(30, ge=1, le=365, description="Number of days to summarize (ignored if start_date/end_date provided)"),
    start_date: Optional[date] = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[date] = Query(None, description="End date (YYYY-MM-DD)"),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Team Member Individual Usage: Get usage breakdown by individual members within a team.

    Role-Based Access:
    - Tenant Admin: Can view any team's member usage
    - Standard User: Cannot view individual member usage (privacy)

    Returns usage data for ALL team members, including those with zero consumption.
    This provides complete visibility of active and inactive members in the team.
    """
    tenant_id = str(current_user.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    from app.middleware.unit_visibility import (
        check_tenant_status_for_visibility,
        get_visibility_level,
        VisibilityLevel,
        log_data_access,
    )
    from sqlalchemy import select

    # Check tenant status
    result = await db.execute(
        select(Tenant.status).where(Tenant.id == UUID(tenant_id))
    )
    tenant_status = result.scalar_one_or_none()

    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Only Tenant Admin can view member-level usage
    visibility = get_visibility_level(current_user.role)
    if visibility != VisibilityLevel.FULL:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "INSUFFICIENT_PERMISSIONS",
                "message": "Only Tenant Admin can view individual member usage data.",
            }
        )

    # Get team member usage from consumption logs
    if start_date and end_date:
        from datetime import datetime as _dt
        end_dt = _dt.combine(end_date, _dt.max.time()).replace(tzinfo=tz_now().tzinfo)
        start_dt = _dt.combine(start_date, _dt.min.time()).replace(tzinfo=tz_now().tzinfo)
    else:
        end_dt = tz_now()
        start_dt = end_dt - timedelta(days=days)

    from sqlalchemy import text

    # Step 1: Get team members — AC6: use historical membership from team_history for accurate
    # period reporting. Falls back to current team_members if no history exists.
    hist_result = await tenant_db.execute(
        text("""
            SELECT DISTINCT
                th.target_user_id AS user_id,
                u.email AS user_email,
                u.full_name AS user_name
            FROM team_history th
            JOIN users u ON u.id = th.target_user_id
            WHERE th.team_id = :team_id
              AND th.event_type = 'MEMBER_ADDED'
              AND th.event_at <= :end_date
              AND NOT EXISTS (
                SELECT 1 FROM team_history tr
                WHERE tr.team_id = :team_id
                  AND tr.target_user_id = th.target_user_id
                  AND tr.event_type = 'MEMBER_REMOVED'
                  AND tr.event_at < :start_date
              )
        """),
        {"team_id": UUID(team_id), "start_date": start_dt, "end_date": end_dt},
    )
    hist_rows = hist_result.fetchall()

    if hist_rows:
        team_member_rows = hist_rows
        print(f"[TEAM-MEMBERS-USAGE] team={team_id} → {len(team_member_rows)} historical members (AC6)")
    else:
        fallback_result = await tenant_db.execute(
            text("""
                SELECT DISTINCT tm.user_id, u.email as user_email, u.full_name as user_name
                FROM team_members tm
                JOIN users u ON tm.user_id = u.id
                WHERE tm.team_id = :team_id
            """),
            {"team_id": UUID(team_id)},
        )
        team_member_rows = fallback_result.fetchall()
        print(f"[TEAM-MEMBERS-USAGE] team={team_id} → {len(team_member_rows)} members (fallback)")

    # Step 2: Get consumption data from tenant DB (audit_logs) for these members
    member_ids = [row[0] for row in team_member_rows]
    member_info = {str(row[0]): {"email": row[1], "name": row[2]} for row in team_member_rows}

    # Query audit_logs (tenant schema) — unit_consumption_logs (landlord) may be empty.
    # Use user_id::text = ANY(:list) with string UUIDs to avoid asyncpg type-inference issues.
    BILLABLE_UNIT_TYPES = ('RS', 'AS', 'AIU', 'RU')
    if member_ids:
        member_id_strs = [str(uid) for uid in member_ids]
        where_parts = [
            "a.user_id::text = ANY(:member_ids)",
            "a.units_consumed > 0",
            "a.unit_type IS NOT NULL",
            "a.action NOT LIKE '%_failed'",
            "a.action NOT IN ('quota_exhausted', 'user_limit_exceeded')",
        ]
        audit_params: dict = {"member_ids": member_id_strs}
        if start_dt:
            where_parts.append("a.created_at >= :start_date")
            audit_params["start_date"] = start_dt
        if end_dt:
            where_parts.append("a.created_at <= :end_date")
            audit_params["end_date"] = end_dt
        audit_query = text(
            "SELECT a.user_id::text, a.unit_type,"
            " COUNT(a.id) AS consumption_count,"
            " COALESCE(SUM(a.units_consumed), 0) AS total_consumed,"
            " MAX(a.created_at) AS last_activity"
            " FROM audit_logs a"
            f" WHERE {' AND '.join(where_parts)}"
            " GROUP BY a.user_id, a.unit_type"
        )

    # Initialize all members (including zero-usage ones)
    members_usage = {}
    for uid_str, info in member_info.items():
        members_usage[uid_str] = {
            "user_id": uid_str,
            "user_email": info["email"],
            "user_name": info["name"] or "Unknown User",
            "by_type": {},
            "total_consumed": 0,
            "total_actions": 0,
            "last_activity": None,
            "jds_created": 0,
            "assessments_created": 0,
            "seats_used": 0,
        }

    if member_ids:
        result = await tenant_db.execute(audit_query, audit_params)
        rows = result.fetchall()
        print(f"[TEAM-MEMBERS-USAGE] team={team_id} → {len(member_ids)} members, {len(rows)} audit_logs rows")

        for row in rows:
            user_id = str(row[0])
            unit_type = row[1]
            consumption_count = row[2]
            total_consumed = float(row[3])
            last_activity = row[4]

            if user_id not in members_usage or not unit_type:
                continue

            if unit_type == "max_seats":
                # Seat usage tracked separately — not counted in billable totals
                members_usage[user_id]["seats_used"] = consumption_count
            else:
                members_usage[user_id]["by_type"][unit_type] = {
                    "consumption_count": consumption_count,
                    "total_consumed": total_consumed,
                }
                if unit_type in BILLABLE_UNIT_TYPES:
                    members_usage[user_id]["total_consumed"] += total_consumed
                    members_usage[user_id]["total_actions"] += consumption_count

            if last_activity and (
                members_usage[user_id]["last_activity"] is None or
                last_activity > members_usage[user_id]["last_activity"]
            ):
                members_usage[user_id]["last_activity"] = last_activity

    # Step 3: Get per-user JD and Assessment creation counts from tenant DB
    if member_ids:
        try:
            from sqlalchemy import select as _sel2, func as sqlfunc2, and_ as sqland2
            from app.models.job_description import JobDescription
            from app.models.assessment import Assessment as AssessmentModel

            # JDs created per user (ORM — avoids ANY(:list) UUID type issues)
            jd_query = _sel2(
                JobDescription.created_by,
                sqlfunc2.count(JobDescription.id).label("cnt"),
            ).where(
                sqland2(
                    JobDescription.created_by.in_(member_ids),
                    JobDescription.created_at >= start_dt,
                    JobDescription.created_at <= end_dt,
                )
            ).group_by(JobDescription.created_by)
            jd_rows = await tenant_db.execute(jd_query)
            for row in jd_rows.fetchall():
                uid = str(row[0])
                if uid in members_usage:
                    members_usage[uid]["jds_created"] = row[1]

            # Assessments created per user
            as_query = _sel2(
                AssessmentModel.created_by,
                sqlfunc2.count(AssessmentModel.id).label("cnt"),
            ).where(
                sqland2(
                    AssessmentModel.created_by.in_(member_ids),
                    AssessmentModel.created_at >= start_dt,
                    AssessmentModel.created_at <= end_dt,
                )
            ).group_by(AssessmentModel.created_by)
            as_rows = await tenant_db.execute(as_query)
            for row in as_rows.fetchall():
                uid = str(row[0])
                if uid in members_usage:
                    members_usage[uid]["assessments_created"] = row[1]
        except Exception as e:
            print(f"[TEAM-MEMBERS-USAGE] Warning: Failed to count JDs/Assessments: {e}")

    # Convert last_activity to ISO format
    for member in members_usage.values():
        if member["last_activity"]:
            member["last_activity"] = member["last_activity"].isoformat()

    # Get team name (teams are in tenant schema, use tenant_db)
    from app.models.team import Team
    team_name_result = await tenant_db.execute(
        select(Team.name).where(Team.id == UUID(team_id))
    )
    team_name = team_name_result.scalar_one_or_none() or "Unknown Team"

    # Audit log
    await log_data_access(
        db=tenant_db,
        tenant_id=UUID(tenant_id),
        user_id=current_user.id,
        user_role=current_user.role,
        data_scope="team_members_usage",
        endpoint=f"/teams/{team_id}/members/usage",
        filters_applied={"days": days, "team_id": team_id, "start_date": str(start_date), "end_date": str(end_date)},
    )
    await tenant_db.commit()

    return {
        "team_id": team_id,
        "team_name": team_name,
        "reporting_scope": "team_members",
        "period": {
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
        },
        "members": list(members_usage.values()),
        "total_members": len(members_usage),
    }


# =============================================================================
# MANUAL REFUND & CORRECTION LOGGING ENDPOINTS
# =============================================================================

class ManualRefundRequest(BaseModel):
    """Request for processing a manual refund (called by Control Plane)"""
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    units: float = Field(..., gt=0, description="Number of units to refund")
    reason: str = Field(..., min_length=5, description="Mandatory reason for refund")
    bi_staff_id: str = Field(..., description="BI Staff user ID from Control Plane")
    bi_staff_email: str = Field(..., description="BI Staff email")
    bi_staff_name: Optional[str] = Field(None, description="BI Staff name")
    acknowledgement_reference: Optional[str] = Field(None, description="External reference (ticket ID, etc.)")


class RefundCorrectionRequest(BaseModel):
    """Request for creating a refund correction (called by Control Plane)"""
    original_refund_id: str = Field(..., description="The refund being corrected")
    unit_type: str = Field(..., description="Unit type: RS, AS, or AIU")
    corrected_units: float = Field(..., description="Adjustment amount (positive adds, negative deducts)")
    correction_reason: str = Field(..., min_length=5, description="Why correction is needed")
    bi_staff_id: str = Field(..., description="BI Staff user ID from Control Plane")
    bi_staff_email: str = Field(..., description="BI Staff email")
    bi_staff_name: Optional[str] = Field(None, description="BI Staff name")
    acknowledgement_reference: Optional[str] = Field(None, description="External reference")


class AcknowledgeRefundRequest(BaseModel):
    """Request for tenant to acknowledge a refund"""
    notes: Optional[str] = Field(None, description="Optional acknowledgement notes")


@router.post("/admin/tenant/{tenant_id}/manual-refund", tags=["Unit Pool - Manual Refund (Control Plane)"])
async def process_manual_refund(
    tenant_id: str,
    request_body: ManualRefundRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Manual Refund & Correction Logging: Process a manual refund from BI Staff.

    **This endpoint is called by Control Plane when BI Staff processes a manual refund.**

    Requirements fulfilled:
    - Log entry with tenant ID, BI Staff ID, units, reason, timestamp, acknowledgement
    - Refund flagged as PENDING_ACKNOWLEDGEMENT until tenant confirms
    - Immutable records (no updates, corrections create new records)
    - Tenant-level isolation

    Note: This endpoint does NOT require tenant user authentication as it's called
    by Control Plane on behalf of BI Staff. Control Plane must handle BI Staff
    authentication/authorization.
    """
    if request_body.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    service = UnitPoolService(db)

    # Get request metadata
    request_ip = get_client_ip(request)
    request_id = request.headers.get("X-Request-ID")

    try:
        result = await service.process_manual_refund(
            tenant_id=UUID(tenant_id),
            unit_type=request_body.unit_type,
            units=request_body.units,
            reason=request_body.reason,
            bi_staff_id=UUID(request_body.bi_staff_id),
            bi_staff_email=request_body.bi_staff_email,
            bi_staff_name=request_body.bi_staff_name,
            acknowledgement_reference=request_body.acknowledgement_reference,
            request_ip=request_ip,
            request_id=request_id,
        )

        return {
            "success": True,
            "refund_log": result,
            "message": f"Manual refund of {request_body.units} {request_body.unit_type} units processed. Pending tenant acknowledgement.",
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/admin/tenant/{tenant_id}/refund-logs", tags=["Unit Pool - Manual Refund (Control Plane)"])
async def get_refund_logs(
    tenant_id: str,
    request: Request,
    status: Optional[str] = Query(None, description="Filter by acknowledgement status"),
    unit_type: Optional[str] = Query(None, description="Filter by unit type"),
    start_date: Optional[str] = Query(None, description="Filter from date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="Filter to date (YYYY-MM-DD)"),
    limit: int = Query(50, ge=1, le=100, description="Max records to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: AsyncSession = Depends(get_db),
):
    """
    Manual Refund & Correction Logging: Get refund logs for a tenant.

    **This endpoint is called by Control Plane to query refund logs.**

    Access Control: Only Super Admin or BI Staff can view logs (enforced by Control Plane).
    Tenant isolation is enforced by filtering on tenant_id.
    """
    service = UnitPoolService(db)

    # Parse dates
    start_dt = None
    end_dt = None
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")

    logs, total = await service.get_refund_logs(
        tenant_id=UUID(tenant_id),
        acknowledgement_status=status,
        unit_type=unit_type,
        start_date=start_dt,
        end_date=end_dt,
        limit=limit,
        offset=offset,
    )

    return {
        "items": logs,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/admin/tenant/{tenant_id}/refund-correction", tags=["Unit Pool - Manual Refund (Control Plane)"])
async def create_refund_correction(
    tenant_id: str,
    request_body: RefundCorrectionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Manual Refund & Correction Logging: Create a correction for an existing refund.

    **This endpoint is called by Control Plane when BI Staff needs to correct a refund.**

    Immutability: Original records are never modified. Corrections create a new
    record that references the original. This ensures full audit trail.
    """
    if request_body.unit_type not in ["RS", "AS", "AIU"]:
        raise HTTPException(status_code=400, detail="Invalid unit type. Must be RS, AS, or AIU")

    service = UnitPoolService(db)

    # Get request metadata
    request_ip = get_client_ip(request)
    request_id = request.headers.get("X-Request-ID")

    try:
        result = await service.create_refund_correction(
            original_refund_id=UUID(request_body.original_refund_id),
            tenant_id=UUID(tenant_id),
            unit_type=request_body.unit_type,
            corrected_units=request_body.corrected_units,
            correction_reason=request_body.correction_reason,
            bi_staff_id=UUID(request_body.bi_staff_id),
            bi_staff_email=request_body.bi_staff_email,
            bi_staff_name=request_body.bi_staff_name,
            acknowledgement_reference=request_body.acknowledgement_reference,
            request_ip=request_ip,
            request_id=request_id,
        )

        return {
            "success": True,
            "correction_log": result,
            "message": f"Refund correction of {request_body.corrected_units} units created. Pending tenant acknowledgement.",
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/refunds/{refund_id}/acknowledge", tags=["Unit Pool - Manual Refund (Tenant)"])
async def acknowledge_refund(
    refund_id: str,
    request_body: AcknowledgeRefundRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Manual Refund & Correction Logging: Tenant user acknowledges a refund.

    Role-Based Access:
    - Tenant Admin: Can acknowledge any refund
    - Billing Manager: Can acknowledge any refund (billing-related)
    - Standard User: Cannot acknowledge refunds
    - Viewer: Cannot acknowledge refunds

    Tenant Acknowledgement Tracking: This confirms the tenant has reviewed
    and accepted the refund.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role check - only Tenant Admin and Billing Manager can acknowledge
    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can acknowledge refunds"
        )

    service = UnitPoolService(db)

    try:
        result = await service.acknowledge_refund(
            refund_id=UUID(refund_id),
            tenant_id=tenant_id,
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=getattr(current_user, 'full_name', None),
            notes=request_body.notes,
        )

        return {
            "success": True,
            "refund_log": result,
            "message": "Refund acknowledged successfully",
        }
    except UnitPoolError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/refunds/pending", tags=["Unit Pool - Manual Refund (Tenant)"])
async def get_pending_refund_acknowledgements(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Manual Refund & Correction Logging: Get refunds pending acknowledgement.

    Returns all refunds for the tenant that have not yet been acknowledged.
    Displayed on tenant dashboard to notify admins of pending actions.

    Role-Based Access:
    - Tenant Admin: Can view pending refunds
    - Billing Manager: Can view pending refunds
    - Standard User: Limited visibility (own-related only)
    - Viewer: No access
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role check
    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can view pending refunds"
        )

    service = UnitPoolService(db)

    pending = await service.get_pending_acknowledgements(tenant_id=tenant_id)

    return {
        "items": pending,
        "total": len(pending),
        "message": f"{len(pending)} refund(s) pending acknowledgement" if pending else "No pending refunds",
    }


@router.get("/refunds/history", tags=["Unit Pool - Manual Refund (Tenant)"])
async def get_tenant_refund_history(
    request: Request,
    status: Optional[str] = Query(None, description="Filter by acknowledgement status"),
    unit_type: Optional[str] = Query(None, description="Filter by unit type"),
    limit: int = Query(50, ge=1, le=100, description="Max records to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Manual Refund & Correction Logging: Get refund history for the current tenant.

    Role-Based Access:
    - Tenant Admin: Full access to all refund history
    - Billing Manager: Full access to all refund history
    - Standard User: No access
    - Viewer: No access
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role check
    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can view refund history"
        )

    service = UnitPoolService(db)

    logs, total = await service.get_refund_logs(
        tenant_id=tenant_id,
        acknowledgement_status=status,
        unit_type=unit_type,
        limit=limit,
        offset=offset,
    )

    return {
        "items": logs,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
