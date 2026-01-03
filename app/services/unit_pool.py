"""
UN01: Tenant-Level Shared Unit Pool Service
Centralized unit management for Resume Scoring, Assessment, and AI Interview

This service handles:
- Unit pool initialization from plan
- Unit consumption with tenant status enforcement
- Super admin adjustments
- Audit logging for compliance
"""
from typing import Optional, Dict, List, Tuple
from uuid import UUID
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, and_, func, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.unit_pool import (
    TenantUnitPool,
    UnitConsumptionLog,
    UnitAdjustmentLog,
    UnitPoolSummary,
    UnitType,
    UnitActionType,
    ConsumptionStatus,
)
from app.models.tenant import Tenant, TenantStatus


class UnitPoolError(Exception):
    """Base exception for unit pool operations"""
    pass


class InsufficientUnitsError(UnitPoolError):
    """Raised when tenant doesn't have enough units"""
    def __init__(self, unit_type: str, required: int, available: int):
        self.unit_type = unit_type
        self.required = required
        self.available = available
        super().__init__(f"Insufficient {unit_type} units. Required: {required}, Available: {available}")


class TenantStatusError(UnitPoolError):
    """Raised when tenant status blocks consumption"""
    def __init__(self, tenant_id: UUID, status: str):
        self.tenant_id = tenant_id
        self.status = status
        super().__init__(f"Tenant {tenant_id} is {status}. Unit consumption blocked.")


class UnitPoolService:
    """
    UN01: Service for managing tenant-level shared unit pools
    """

    # Default unit allocations per plan type (can be overridden)
    DEFAULT_PLAN_UNITS = {
        "free": {"RS": 10, "AS": 5, "AIU": 2},
        "starter": {"RS": 100, "AS": 50, "AIU": 20},
        "professional": {"RS": 500, "AS": 200, "AIU": 100},
        "enterprise": {"RS": 2000, "AS": 1000, "AIU": 500},
        "unlimited": {"RS": 999999, "AS": 999999, "AIU": 999999},
    }

    def __init__(self, db: AsyncSession):
        self.db = db

    # =========================================================================
    # UNIT POOL INITIALIZATION
    # =========================================================================

    async def initialize_unit_pool(
        self,
        tenant_id: UUID,
        plan_id: UUID,
        plan_name: str,
        units_config: Optional[Dict[str, int]] = None,
        billing_cycle_start: Optional[datetime] = None,
        billing_cycle_end: Optional[datetime] = None,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
    ) -> Dict[str, TenantUnitPool]:
        """
        Initialize unit pools for a tenant based on their plan.
        Called when tenant subscribes to a plan or plan is renewed.

        Args:
            tenant_id: The tenant UUID
            plan_id: The plan UUID
            plan_name: Plan name for default lookup
            units_config: Custom unit allocation {RS: x, AS: y, AIU: z}
            billing_cycle_start: Start of billing cycle
            billing_cycle_end: End of billing cycle
            actor_id: Who initiated (system or admin)
            actor_email: Actor email for logging

        Returns:
            Dict of unit type to TenantUnitPool
        """
        # Get unit allocation from config or defaults
        if units_config:
            allocation = units_config
        else:
            plan_key = plan_name.lower().replace(" ", "_")
            allocation = self.DEFAULT_PLAN_UNITS.get(plan_key, self.DEFAULT_PLAN_UNITS["starter"])

        pools = {}
        now = datetime.utcnow()

        for unit_type_enum in UnitType:
            unit_type = unit_type_enum.value
            units = allocation.get(unit_type, 0)

            # Check if pool already exists
            existing = await self._get_pool(tenant_id, unit_type)

            if existing:
                # Update existing pool (for renewals/upgrades)
                old_balance = existing.available_units
                existing.total_allocated += units
                existing.available_units += units
                existing.plan_id = plan_id
                existing.billing_cycle_start = billing_cycle_start or now
                existing.billing_cycle_end = billing_cycle_end
                existing.updated_at = now

                pools[unit_type] = existing

                # Log the adjustment
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type=UnitActionType.REPLENISH.value,
                    units_amount=units,
                    balance_before=old_balance,
                    balance_after=existing.available_units,
                    actor_type="SYSTEM",
                    actor_id=actor_id,
                    actor_email=actor_email,
                    reason=f"Plan renewal: {plan_name}",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )
            else:
                # Create new pool
                pool = TenantUnitPool(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    total_allocated=units,
                    total_consumed=0,
                    total_adjusted=0,
                    available_units=units,
                    plan_id=plan_id,
                    billing_cycle_start=billing_cycle_start or now,
                    billing_cycle_end=billing_cycle_end,
                    created_at=now,
                    updated_at=now,
                )
                self.db.add(pool)
                pools[unit_type] = pool

                # Log the initialization
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type=UnitActionType.INIT.value,
                    units_amount=units,
                    balance_before=0,
                    balance_after=units,
                    actor_type="SYSTEM",
                    actor_id=actor_id,
                    actor_email=actor_email,
                    reason=f"Initial allocation: {plan_name}",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

        await self.db.commit()
        return pools

    # =========================================================================
    # UNIT CONSUMPTION
    # =========================================================================

    async def consume_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        units: int,
        user_id: UUID,
        user_email: Optional[str] = None,
        user_name: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        entity_name: Optional[str] = None,
        job_description_id: Optional[UUID] = None,
        candidate_id: Optional[UUID] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> Tuple[bool, int, Optional[str]]:
        """
        Consume units from tenant's shared pool.
        Enforces tenant status and unit availability.

        Args:
            tenant_id: The tenant UUID
            unit_type: RS, AS, or AIU
            units: Number of units to consume
            user_id: The consuming user's UUID
            ... (additional context for logging)

        Returns:
            Tuple of (success, remaining_units, error_message)
        """
        # Step 1: Check tenant status
        tenant_status = await self._get_tenant_status(tenant_id)

        if tenant_status in [TenantStatus.SUSPENDED.value, "SUSPENDED"]:
            await self._log_consumption(
                tenant_id=tenant_id,
                unit_type=unit_type,
                units_consumed=units,
                status=ConsumptionStatus.TENANT_SUSPENDED.value,
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
                entity_type=entity_type,
                entity_id=entity_id,
                entity_name=entity_name,
                balance_before=0,
                balance_after=0,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                failure_reason="Tenant is suspended",
            )
            return False, 0, "Your organization's account is suspended. Please contact support."

        if tenant_status in [TenantStatus.EXPIRED.value, "EXPIRED"]:
            await self._log_consumption(
                tenant_id=tenant_id,
                unit_type=unit_type,
                units_consumed=units,
                status=ConsumptionStatus.TENANT_EXPIRED.value,
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
                entity_type=entity_type,
                entity_id=entity_id,
                entity_name=entity_name,
                balance_before=0,
                balance_after=0,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                failure_reason="Tenant subscription expired",
            )
            return False, 0, "Your organization's subscription has expired. Please renew to continue."

        # Step 2: Get and lock the unit pool
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            # No pool exists - create one with 0 units
            pool = TenantUnitPool(
                tenant_id=tenant_id,
                unit_type=unit_type,
                total_allocated=0,
                total_consumed=0,
                total_adjusted=0,
                available_units=0,
            )
            self.db.add(pool)
            await self.db.flush()

        balance_before = pool.available_units

        # Step 3: Check availability
        if pool.available_units < units:
            await self._log_consumption(
                tenant_id=tenant_id,
                unit_type=unit_type,
                units_consumed=units,
                status=ConsumptionStatus.INSUFFICIENT_UNITS.value,
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
                entity_type=entity_type,
                entity_id=entity_id,
                entity_name=entity_name,
                balance_before=balance_before,
                balance_after=balance_before,  # No change
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                failure_reason=f"Insufficient units. Available: {pool.available_units}, Required: {units}",
            )

            unit_names = {
                "RS": "Resume Scoring",
                "AS": "Assessment",
                "AIU": "AI Interview",
            }
            unit_name = unit_names.get(unit_type, unit_type)
            return False, pool.available_units, f"Insufficient {unit_name} units. Available: {pool.available_units}"

        # Step 4: Consume the units
        pool.available_units -= units
        pool.total_consumed += units
        pool.last_consumption_at = datetime.utcnow()
        pool.updated_at = datetime.utcnow()

        # Step 5: Log successful consumption
        await self._log_consumption(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units_consumed=units,
            status=ConsumptionStatus.SUCCESS.value,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_name=entity_name,
            job_description_id=job_description_id,
            candidate_id=candidate_id,
            balance_before=balance_before,
            balance_after=pool.available_units,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        await self.db.commit()
        return True, pool.available_units, None

    async def refund_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        units: int,
        user_id: UUID,
        reason: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
    ) -> int:
        """
        Refund units back to the pool (e.g., for failed operations).

        Returns:
            New available balance
        """
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            raise UnitPoolError(f"No unit pool found for tenant {tenant_id}, type {unit_type}")

        balance_before = pool.available_units
        pool.available_units += units
        pool.total_consumed -= units  # Reduce consumption count
        pool.updated_at = datetime.utcnow()

        # Log the refund
        await self._log_adjustment(
            tenant_id=tenant_id,
            unit_type=unit_type,
            action_type=UnitActionType.REFUND.value,
            units_amount=units,
            balance_before=balance_before,
            balance_after=pool.available_units,
            actor_type="SYSTEM",
            actor_id=user_id,
            reason=reason,
            reference_type=entity_type,
            reference_id=str(entity_id) if entity_id else None,
        )

        await self.db.commit()
        return pool.available_units

    # =========================================================================
    # SUPER ADMIN ADJUSTMENTS
    # =========================================================================

    async def adjust_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        adjustment: int,
        actor_id: UUID,
        actor_email: str,
        actor_name: Optional[str] = None,
        reason: str = "Manual adjustment",
        notes: Optional[str] = None,
        reference_type: Optional[str] = None,
        reference_id: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Tuple[int, int]:
        """
        Adjust units for a tenant (Super Admin only).

        Args:
            tenant_id: The tenant UUID
            unit_type: RS, AS, or AIU
            adjustment: Positive to add, negative to deduct
            actor_id: Super Admin user ID
            actor_email: Super Admin email
            reason: Reason for adjustment
            notes: Additional notes
            reference_type: e.g., "ticket", "subscription"
            reference_id: Reference ID

        Returns:
            Tuple of (balance_before, balance_after)
        """
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            # Create pool with 0 units if it doesn't exist
            pool = TenantUnitPool(
                tenant_id=tenant_id,
                unit_type=unit_type,
                total_allocated=0,
                total_consumed=0,
                total_adjusted=0,
                available_units=0,
            )
            self.db.add(pool)
            await self.db.flush()

        balance_before = pool.available_units

        # Apply adjustment
        pool.available_units += adjustment
        pool.total_adjusted += adjustment
        pool.last_adjustment_at = datetime.utcnow()
        pool.updated_at = datetime.utcnow()

        # Ensure non-negative (soft constraint)
        if pool.available_units < 0:
            pool.available_units = 0

        action_type = UnitActionType.ADJUST_ADD.value if adjustment > 0 else UnitActionType.ADJUST_DEDUCT.value

        # Log the adjustment
        await self._log_adjustment(
            tenant_id=tenant_id,
            unit_type=unit_type,
            action_type=action_type,
            units_amount=adjustment,
            balance_before=balance_before,
            balance_after=pool.available_units,
            actor_type="SUPER_ADMIN",
            actor_id=actor_id,
            actor_email=actor_email,
            actor_name=actor_name,
            reason=reason,
            notes=notes,
            reference_type=reference_type,
            reference_id=reference_id,
            ip_address=ip_address,
        )

        await self.db.commit()
        return balance_before, pool.available_units

    async def set_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        new_balance: int,
        actor_id: UUID,
        actor_email: str,
        actor_name: Optional[str] = None,
        reason: str = "Balance reset",
        notes: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Tuple[int, int]:
        """
        Set absolute unit balance for a tenant (Super Admin only).

        Returns:
            Tuple of (balance_before, balance_after)
        """
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            pool = TenantUnitPool(
                tenant_id=tenant_id,
                unit_type=unit_type,
                total_allocated=new_balance,
                total_consumed=0,
                total_adjusted=0,
                available_units=new_balance,
            )
            self.db.add(pool)
            await self.db.flush()
            balance_before = 0
        else:
            balance_before = pool.available_units
            adjustment = new_balance - balance_before
            pool.available_units = new_balance
            pool.total_adjusted += adjustment
            pool.last_adjustment_at = datetime.utcnow()
            pool.updated_at = datetime.utcnow()

        await self._log_adjustment(
            tenant_id=tenant_id,
            unit_type=unit_type,
            action_type=UnitActionType.ADJUST_ADD.value if new_balance > balance_before else UnitActionType.ADJUST_DEDUCT.value,
            units_amount=new_balance - balance_before,
            balance_before=balance_before,
            balance_after=new_balance,
            actor_type="SUPER_ADMIN",
            actor_id=actor_id,
            actor_email=actor_email,
            actor_name=actor_name,
            reason=reason,
            notes=notes,
            ip_address=ip_address,
        )

        await self.db.commit()
        return balance_before, new_balance

    # =========================================================================
    # POOL STATUS & QUERIES
    # =========================================================================

    async def get_pool_status(
        self,
        tenant_id: UUID,
        unit_type: Optional[str] = None,
    ) -> Dict:
        """
        Get current unit pool status for a tenant.

        Args:
            tenant_id: The tenant UUID
            unit_type: Optional specific unit type (RS, AS, AIU)

        Returns:
            Dict with pool status for each unit type
        """
        if unit_type:
            pool = await self._get_pool(tenant_id, unit_type)
            if pool:
                return {
                    unit_type: self._pool_to_dict(pool)
                }
            return {unit_type: self._empty_pool_dict(unit_type)}

        # Get all pools
        result = await self.db.execute(
            select(TenantUnitPool).where(TenantUnitPool.tenant_id == tenant_id)
        )
        pools = result.scalars().all()

        status = {}
        pool_map = {p.unit_type: p for p in pools}

        for unit_type_enum in UnitType:
            ut = unit_type_enum.value
            if ut in pool_map:
                status[ut] = self._pool_to_dict(pool_map[ut])
            else:
                status[ut] = self._empty_pool_dict(ut)

        return status

    async def check_availability(
        self,
        tenant_id: UUID,
        unit_type: str,
        units_required: int = 1,
    ) -> Tuple[bool, int, Optional[str]]:
        """
        Check if tenant has enough units without consuming.

        Returns:
            Tuple of (has_units, available, error_message)
        """
        # Check tenant status first
        tenant_status = await self._get_tenant_status(tenant_id)

        if tenant_status in [TenantStatus.SUSPENDED.value, "SUSPENDED"]:
            return False, 0, "Organization account is suspended"

        if tenant_status in [TenantStatus.EXPIRED.value, "EXPIRED"]:
            return False, 0, "Organization subscription has expired"

        pool = await self._get_pool(tenant_id, unit_type)

        if not pool:
            return False, 0, "No unit allocation found"

        if pool.available_units >= units_required:
            return True, pool.available_units, None

        return False, pool.available_units, f"Insufficient units. Need {units_required}, have {pool.available_units}"

    async def get_consumption_history(
        self,
        tenant_id: UUID,
        unit_type: Optional[str] = None,
        user_id: Optional[UUID] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict]:
        """
        Get consumption history with filters.
        """
        query = select(UnitConsumptionLog).where(
            UnitConsumptionLog.tenant_id == tenant_id
        )

        if unit_type:
            query = query.where(UnitConsumptionLog.unit_type == unit_type)
        if user_id:
            query = query.where(UnitConsumptionLog.user_id == user_id)
        if start_date:
            query = query.where(UnitConsumptionLog.created_at >= start_date)
        if end_date:
            query = query.where(UnitConsumptionLog.created_at <= end_date)
        if status:
            query = query.where(UnitConsumptionLog.status == status)

        query = query.order_by(UnitConsumptionLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return [self._consumption_to_dict(log) for log in logs]

    async def get_adjustment_history(
        self,
        tenant_id: UUID,
        unit_type: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict]:
        """
        Get adjustment history for a tenant.
        """
        query = select(UnitAdjustmentLog).where(
            UnitAdjustmentLog.tenant_id == tenant_id
        )

        if unit_type:
            query = query.where(UnitAdjustmentLog.unit_type == unit_type)

        query = query.order_by(UnitAdjustmentLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return [self._adjustment_to_dict(log) for log in logs]

    async def get_usage_summary(
        self,
        tenant_id: UUID,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> Dict:
        """
        Get aggregated usage summary.
        """
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()

        # Aggregate consumption by unit type
        query = select(
            UnitConsumptionLog.unit_type,
            func.count(UnitConsumptionLog.id).label('consumption_count'),
            func.sum(UnitConsumptionLog.units_consumed).label('total_consumed'),
        ).where(
            and_(
                UnitConsumptionLog.tenant_id == tenant_id,
                UnitConsumptionLog.status == ConsumptionStatus.SUCCESS.value,
                UnitConsumptionLog.created_at >= start_date,
                UnitConsumptionLog.created_at <= end_date,
            )
        ).group_by(UnitConsumptionLog.unit_type)

        result = await self.db.execute(query)
        rows = result.all()

        summary = {
            "period": {
                "start": start_date.isoformat(),
                "end": end_date.isoformat(),
            },
            "by_type": {}
        }

        for row in rows:
            summary["by_type"][row.unit_type] = {
                "consumption_count": row.consumption_count,
                "total_consumed": row.total_consumed or 0,
            }

        # Add current balances
        pool_status = await self.get_pool_status(tenant_id)
        summary["current_balances"] = pool_status

        return summary

    # =========================================================================
    # PRIVATE HELPERS
    # =========================================================================

    async def _get_pool(
        self,
        tenant_id: UUID,
        unit_type: str,
        for_update: bool = False,
    ) -> Optional[TenantUnitPool]:
        """Get a specific unit pool, optionally with row lock."""
        query = select(TenantUnitPool).where(
            and_(
                TenantUnitPool.tenant_id == tenant_id,
                TenantUnitPool.unit_type == unit_type,
            )
        )

        if for_update:
            query = query.with_for_update()

        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def _get_tenant_status(self, tenant_id: UUID) -> Optional[str]:
        """Get tenant's current status."""
        result = await self.db.execute(
            select(Tenant.status).where(Tenant.id == tenant_id)
        )
        status = result.scalar_one_or_none()
        return status

    async def _log_consumption(
        self,
        tenant_id: UUID,
        unit_type: str,
        units_consumed: int,
        status: str,
        user_id: UUID,
        user_email: Optional[str] = None,
        user_name: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        entity_name: Optional[str] = None,
        job_description_id: Optional[UUID] = None,
        candidate_id: Optional[UUID] = None,
        balance_before: Optional[int] = None,
        balance_after: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
        failure_reason: Optional[str] = None,
    ):
        """Log a consumption event."""
        log = UnitConsumptionLog(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units_consumed=units_consumed,
            status=status,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_name=entity_name,
            job_description_id=job_description_id,
            candidate_id=candidate_id,
            balance_before=balance_before,
            balance_after=balance_after,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            failure_reason=failure_reason,
        )
        self.db.add(log)
        await self.db.flush()

    async def _log_adjustment(
        self,
        tenant_id: UUID,
        unit_type: str,
        action_type: str,
        units_amount: int,
        balance_before: int,
        balance_after: int,
        actor_type: str,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
        actor_name: Optional[str] = None,
        reason: str = "",
        notes: Optional[str] = None,
        reference_type: Optional[str] = None,
        reference_id: Optional[str] = None,
        ip_address: Optional[str] = None,
    ):
        """Log an adjustment event."""
        log = UnitAdjustmentLog(
            tenant_id=tenant_id,
            unit_type=unit_type,
            action_type=action_type,
            units_amount=units_amount,
            balance_before=balance_before,
            balance_after=balance_after,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_name=actor_name,
            reason=reason,
            notes=notes,
            reference_type=reference_type,
            reference_id=reference_id,
            ip_address=ip_address,
        )
        self.db.add(log)
        await self.db.flush()

    def _pool_to_dict(self, pool: TenantUnitPool) -> Dict:
        """Convert pool to dictionary."""
        unit_names = {
            "RS": "Resume Scoring",
            "AS": "Assessment",
            "AIU": "AI Interview",
        }
        return {
            "id": str(pool.id),
            "unit_type": pool.unit_type,
            "unit_name": unit_names.get(pool.unit_type, pool.unit_type),
            "total_allocated": pool.total_allocated,
            "total_consumed": pool.total_consumed,
            "total_adjusted": pool.total_adjusted,
            "available_units": pool.available_units,
            "usage_percentage": round((pool.total_consumed / pool.total_allocated * 100) if pool.total_allocated > 0 else 0, 1),
            "billing_cycle_start": pool.billing_cycle_start.isoformat() if pool.billing_cycle_start else None,
            "billing_cycle_end": pool.billing_cycle_end.isoformat() if pool.billing_cycle_end else None,
            "last_consumption_at": pool.last_consumption_at.isoformat() if pool.last_consumption_at else None,
            "last_adjustment_at": pool.last_adjustment_at.isoformat() if pool.last_adjustment_at else None,
        }

    def _empty_pool_dict(self, unit_type: str) -> Dict:
        """Return empty pool dict for unit type with no allocation."""
        unit_names = {
            "RS": "Resume Scoring",
            "AS": "Assessment",
            "AIU": "AI Interview",
        }
        return {
            "id": None,
            "unit_type": unit_type,
            "unit_name": unit_names.get(unit_type, unit_type),
            "total_allocated": 0,
            "total_consumed": 0,
            "total_adjusted": 0,
            "available_units": 0,
            "usage_percentage": 0,
            "billing_cycle_start": None,
            "billing_cycle_end": None,
            "last_consumption_at": None,
            "last_adjustment_at": None,
        }

    def _consumption_to_dict(self, log: UnitConsumptionLog) -> Dict:
        """Convert consumption log to dictionary."""
        return {
            "id": str(log.id),
            "unit_type": log.unit_type,
            "units_consumed": log.units_consumed,
            "status": log.status,
            "user_id": str(log.user_id),
            "user_email": log.user_email,
            "user_name": log.user_name,
            "entity_type": log.entity_type,
            "entity_id": str(log.entity_id) if log.entity_id else None,
            "entity_name": log.entity_name,
            "balance_before": log.balance_before,
            "balance_after": log.balance_after,
            "failure_reason": log.failure_reason,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }

    def _adjustment_to_dict(self, log: UnitAdjustmentLog) -> Dict:
        """Convert adjustment log to dictionary."""
        return {
            "id": str(log.id),
            "unit_type": log.unit_type,
            "action_type": log.action_type,
            "units_amount": log.units_amount,
            "balance_before": log.balance_before,
            "balance_after": log.balance_after,
            "actor_type": log.actor_type,
            "actor_id": str(log.actor_id) if log.actor_id else None,
            "actor_email": log.actor_email,
            "actor_name": log.actor_name,
            "reason": log.reason,
            "notes": log.notes,
            "reference_type": log.reference_type,
            "reference_id": log.reference_id,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }


# Convenience function for dependency injection
def get_unit_pool_service(db: AsyncSession) -> UnitPoolService:
    return UnitPoolService(db)
