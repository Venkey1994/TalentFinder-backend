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
from app.utils.tz import tz_now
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
    SubscriptionType,
    ManualRefundLog,
    RefundAcknowledgementStatus,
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
        now = tz_now()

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
    # UN05: MONTHLY vs ANNUAL ALLOCATION LOGIC
    # =========================================================================

    async def allocate_monthly_units(
        self,
        tenant_id: UUID,
        plan_id: UUID,
        plan_name: str,
        units_config: Dict[str, int],
        billing_cycle_start: datetime,
        billing_cycle_end: datetime,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
        is_renewal: bool = False,
    ) -> Dict[str, TenantUnitPool]:
        """
        UN05 AC2: Allocate units for MONTHLY subscription.

        Monthly Plan Behavior:
        - Units are allocated PER billing cycle
        - Unused units do NOT roll over (reset to 0 at cycle start)
        - Fresh allocation at each billing cycle

        Args:
            tenant_id: The tenant UUID
            plan_id: The plan UUID
            plan_name: Plan name for logging
            units_config: Unit allocation {RS: x, AS: y, AIU: z}
            billing_cycle_start: Start of current billing cycle
            billing_cycle_end: End of current billing cycle
            actor_id: Who initiated (system or admin)
            actor_email: Actor email for logging
            is_renewal: True if this is a billing cycle renewal

        Returns:
            Dict of unit type to TenantUnitPool
        """
        pools = {}
        now = tz_now()

        for unit_type_enum in UnitType:
            unit_type = unit_type_enum.value
            units = units_config.get(unit_type, 0)

            # Get existing pool
            existing = await self._get_pool(tenant_id, unit_type, for_update=True)

            if existing and is_renewal:
                # UN05 AC2: Monthly reset - discard unused units, allocate fresh
                old_balance = existing.available_units
                unused_units = old_balance  # Units that will be lost

                # Reset counters for new cycle
                existing.total_allocated = units
                existing.total_consumed = 0
                existing.total_adjusted = 0
                existing.available_units = units
                existing.subscription_type = SubscriptionType.MONTHLY.value
                existing.allocation_type = UnitActionType.REPLENISH.value
                existing.billing_cycle_start = billing_cycle_start
                existing.billing_cycle_end = billing_cycle_end
                existing.last_reset_at = now
                existing.expiry_date = None  # Monthly plans don't have expiry
                existing.rollover_allowed = False
                existing.updated_at = now

                pools[unit_type] = existing

                # Log the reset (old units discarded, new units allocated)
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type=UnitActionType.REPLENISH.value,
                    units_amount=units,
                    balance_before=old_balance,
                    balance_after=units,
                    actor_type="SYSTEM",
                    actor_id=actor_id,
                    actor_email=actor_email,
                    reason=f"Monthly cycle reset: {plan_name}",
                    notes=f"Unused {unused_units} units from previous cycle discarded. Fresh {units} units allocated.",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

            elif existing:
                # UN05 AC5: Upgrade/add-on (add to existing balance)
                old_balance = existing.available_units
                existing.total_allocated += units
                existing.available_units += units
                existing.subscription_type = SubscriptionType.MONTHLY.value
                existing.billing_cycle_start = billing_cycle_start
                existing.billing_cycle_end = billing_cycle_end
                existing.updated_at = now

                pools[unit_type] = existing

                # Log the upgrade
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type=UnitActionType.UPGRADE.value,
                    units_amount=units,
                    balance_before=old_balance,
                    balance_after=existing.available_units,
                    actor_type="SYSTEM",
                    actor_id=actor_id,
                    actor_email=actor_email,
                    reason=f"Plan upgrade/add-on: {plan_name}",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

            else:
                # UN05 AC1 & AC2: Create new monthly pool
                pool = TenantUnitPool(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    total_allocated=units,
                    total_consumed=0,
                    total_adjusted=0,
                    available_units=units,
                    plan_id=plan_id,
                    subscription_type=SubscriptionType.MONTHLY.value,
                    allocation_type=UnitActionType.INIT.value,
                    billing_cycle_start=billing_cycle_start,
                    billing_cycle_end=billing_cycle_end,
                    last_reset_at=now,
                    rollover_allowed=False,
                    expiry_date=None,  # Monthly plans don't have expiry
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
                    reason=f"Initial monthly allocation: {plan_name}",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

        await self.db.commit()
        return pools

    async def allocate_annual_units(
        self,
        tenant_id: UUID,
        plan_id: UUID,
        plan_name: str,
        units_config: Dict[str, int],
        plan_start_date: datetime,
        plan_end_date: datetime,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
        is_renewal: bool = False,
    ) -> Dict[str, TenantUnitPool]:
        """
        UN05 AC3: Allocate units for ANNUAL subscription.

        Annual Plan Behavior:
        - Full-year unit pool allocated UPFRONT
        - Units are valid for the entire plan duration
        - Unused units EXPIRE at plan end (no rollover)
        - No monthly reset

        Args:
            tenant_id: The tenant UUID
            plan_id: The plan UUID
            plan_name: Plan name for logging
            units_config: FULL-YEAR unit allocation {RS: x, AS: y, AIU: z}
            plan_start_date: Start of annual plan
            plan_end_date: End of annual plan (expiry date)
            actor_id: Who initiated (system or admin)
            actor_email: Actor email for logging
            is_renewal: True if this is a plan renewal

        Returns:
            Dict of unit type to TenantUnitPool
        """
        pools = {}
        now = tz_now()

        for unit_type_enum in UnitType:
            unit_type = unit_type_enum.value
            units = units_config.get(unit_type, 0)

            # Get existing pool
            existing = await self._get_pool(tenant_id, unit_type, for_update=True)

            if existing and is_renewal:
                # UN05 AC4: Annual renewal - expire old units, allocate fresh full-year pool
                old_balance = existing.available_units
                expired_units = old_balance  # Units that will expire

                # Reset with new full-year allocation
                existing.total_allocated = units
                existing.total_consumed = 0
                existing.total_adjusted = 0
                existing.available_units = units
                existing.subscription_type = SubscriptionType.ANNUAL.value
                existing.allocation_type = UnitActionType.REPLENISH.value
                existing.plan_id = plan_id
                existing.billing_cycle_start = plan_start_date
                existing.billing_cycle_end = plan_end_date
                existing.expiry_date = plan_end_date
                existing.last_reset_at = now
                existing.rollover_allowed = False
                existing.updated_at = now

                pools[unit_type] = existing

                # Log the renewal (old units expired, new full-year allocation)
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type=UnitActionType.REPLENISH.value,
                    units_amount=units,
                    balance_before=old_balance,
                    balance_after=units,
                    actor_type="SYSTEM",
                    actor_id=actor_id,
                    actor_email=actor_email,
                    reason=f"Annual renewal: {plan_name}",
                    notes=f"Expired {expired_units} unused units from previous plan. Fresh {units} units allocated for full year.",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

            elif existing:
                # UN05 AC5: Upgrade/add-on (add to existing balance)
                old_balance = existing.available_units
                existing.total_allocated += units
                existing.available_units += units
                existing.subscription_type = SubscriptionType.ANNUAL.value
                existing.expiry_date = plan_end_date
                existing.updated_at = now

                pools[unit_type] = existing

                # Log the upgrade
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type=UnitActionType.UPGRADE.value,
                    units_amount=units,
                    balance_before=old_balance,
                    balance_after=existing.available_units,
                    actor_type="SYSTEM",
                    actor_id=actor_id,
                    actor_email=actor_email,
                    reason=f"Plan upgrade/add-on: {plan_name}",
                    notes=f"Additional units valid until {plan_end_date.date()}",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

            else:
                # UN05 AC1 & AC3: Create new annual pool with full-year allocation
                pool = TenantUnitPool(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    total_allocated=units,
                    total_consumed=0,
                    total_adjusted=0,
                    available_units=units,
                    plan_id=plan_id,
                    subscription_type=SubscriptionType.ANNUAL.value,
                    allocation_type=UnitActionType.INIT.value,
                    billing_cycle_start=plan_start_date,
                    billing_cycle_end=plan_end_date,
                    expiry_date=plan_end_date,
                    last_reset_at=now,
                    rollover_allowed=False,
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
                    reason=f"Initial annual allocation: {plan_name}",
                    notes=f"Full-year {units} units allocated. Valid until {plan_end_date.date()}",
                    reference_type="subscription",
                    reference_id=str(plan_id),
                )

        await self.db.commit()
        return pools

    async def expire_annual_units(
        self,
        tenant_id: UUID,
        plan_end_date: datetime,
    ) -> Dict[str, int]:
        """
        UN05 AC3: Expire unused units at annual plan end.

        This should be called when an annual plan reaches its end date.
        All remaining units are expired (set to 0) with audit logging.

        Args:
            tenant_id: The tenant UUID
            plan_end_date: The plan end date for verification

        Returns:
            Dict of unit type to expired units count
        """
        expired_counts = {}
        now = tz_now()

        # Get all annual pools for this tenant
        result = await self.db.execute(
            select(TenantUnitPool).where(
                and_(
                    TenantUnitPool.tenant_id == tenant_id,
                    TenantUnitPool.subscription_type == SubscriptionType.ANNUAL.value,
                    TenantUnitPool.expiry_date <= now,
                )
            ).with_for_update()
        )
        pools = result.scalars().all()

        for pool in pools:
            if pool.available_units > 0:
                expired_units = pool.available_units
                balance_before = pool.available_units

                # Expire the units
                pool.available_units = 0
                pool.updated_at = now

                expired_counts[pool.unit_type] = int(expired_units)

                # Log the expiry
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=pool.unit_type,
                    action_type=UnitActionType.EXPIRE.value,
                    units_amount=-expired_units,
                    balance_before=balance_before,
                    balance_after=0,
                    actor_type="SYSTEM",
                    reason="Annual plan expiry",
                    notes=f"Plan ended on {plan_end_date.date()}. {expired_units} unused units expired.",
                    reference_type="subscription",
                    reference_id=str(pool.plan_id) if pool.plan_id else None,
                )

        await self.db.commit()
        return expired_counts

    # =========================================================================
    # UN07: MANUAL UNIT ADD-ON PURCHASE FLOW
    # =========================================================================

    async def request_addon_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        requested_units: float,
        requested_by: UUID,
        requested_by_email: str,
        requested_by_name: Optional[str] = None,
        request_reason: Optional[str] = None,
        unit_price: Optional[float] = None,
    ) -> 'UnitAddon':
        """
        UN07 AC1: Request manual add-on purchase of additional units.

        Creates a pending add-on purchase request that requires Super Admin approval.

        Args:
            tenant_id: Tenant UUID
            unit_type: RS, AS, or AIU
            requested_units: Number of units requested
            requested_by: Tenant Admin user ID making the request
            requested_by_email: Requester's email
            requested_by_name: Requester's name
            request_reason: Why additional units are needed
            unit_price: Optional price per unit for billing reference

        Returns:
            UnitAddon request object
        """
        from app.models.unit_pool import UnitAddon, AddonStatus
        from app.models.tenant import Tenant

        # UN07 AC8: Check tenant status
        tenant_result = await self.db.execute(
            select(Tenant.status, Tenant.subscription_end_date).where(Tenant.id == tenant_id)
        )
        tenant_data = tenant_result.first()

        if not tenant_data:
            raise UnitPoolError(f"Tenant {tenant_id} not found")

        tenant_status = tenant_data.status
        if tenant_status in ["SUSPENDED", "EXPIRED"]:
            raise TenantStatusError(tenant_id, tenant_status)

        # Get plan expiry date for add-on validity
        plan_expiry = tenant_data.subscription_end_date
        if not plan_expiry:
            # Default to 30 days from now if no plan end date
            plan_expiry = tz_now() + timedelta(days=30)

        # Calculate total amount if unit price provided
        total_amount = None
        if unit_price:
            total_amount = requested_units * unit_price

        # Create add-on request
        addon_request = UnitAddon(
            tenant_id=tenant_id,
            unit_type=unit_type,
            requested_units=requested_units,
            status=AddonStatus.PENDING.value,
            unit_price=unit_price,
            total_amount=total_amount,
            valid_from=tz_now(),
            valid_until=plan_expiry,  # UN07 AC4: Valid until plan expiry
            requested_by=requested_by,
            requested_by_email=requested_by_email,
            requested_by_name=requested_by_name,
            request_reason=request_reason,
        )

        self.db.add(addon_request)
        await self.db.commit()
        await self.db.refresh(addon_request)

        return addon_request

    async def approve_addon_request(
        self,
        addon_id: UUID,
        approved_by: UUID,
        approved_by_email: str,
        approved_by_name: Optional[str] = None,
        approved_units: Optional[float] = None,  # Can modify quantity
        approval_notes: Optional[str] = None,
    ) -> 'UnitAddon':
        """
        UN07 AC2 & AC3: Approve add-on purchase request and add units to shared pool.

        Super Admin can approve and optionally modify the requested quantity.
        Approved units are added directly to the tenant's shared pool.

        Args:
            addon_id: Add-on request UUID
            approved_by: Super Admin user ID
            approved_by_email: Approver's email
            approved_by_name: Approver's name
            approved_units: Approved quantity (defaults to requested if not provided)
            approval_notes: Super Admin's approval notes

        Returns:
            Updated UnitAddon object
        """
        from app.models.unit_pool import UnitAddon, AddonStatus

        # Get add-on request
        result = await self.db.execute(
            select(UnitAddon).where(UnitAddon.id == addon_id).with_for_update()
        )
        addon = result.scalar_one_or_none()

        if not addon:
            raise UnitPoolError(f"Add-on request {addon_id} not found")

        if addon.status != AddonStatus.PENDING.value:
            raise UnitPoolError(f"Add-on request {addon_id} is not pending (status: {addon.status})")

        # UN07 AC8: Check tenant status
        from app.models.tenant import Tenant
        tenant_result = await self.db.execute(
            select(Tenant.status).where(Tenant.id == addon.tenant_id)
        )
        tenant_status = tenant_result.scalar_one_or_none()

        if tenant_status in ["SUSPENDED", "EXPIRED"]:
            raise TenantStatusError(addon.tenant_id, tenant_status)

        # Use requested units if not modified
        final_units = approved_units if approved_units is not None else addon.requested_units

        # Update add-on request
        addon.status = AddonStatus.APPROVED.value
        addon.approved_units = final_units
        addon.approved_by = approved_by
        addon.approved_by_email = approved_by_email
        addon.approved_by_name = approved_by_name
        addon.approval_notes = approval_notes
        addon.approved_at = tz_now()

        # UN07 AC3: Add units directly to shared pool
        pool = await self._get_pool(addon.tenant_id, addon.unit_type, for_update=True)

        if not pool:
            raise UnitPoolError(f"No pool found for tenant {addon.tenant_id}, type {addon.unit_type}")

        balance_before = pool.available_units

        # UN07 AC5: Track add-on units separately
        pool.addon_units_allocated += final_units
        pool.available_units += final_units
        pool.last_adjustment_at = tz_now()
        pool.updated_at = tz_now()

        # Log the add-on adjustment
        await self._log_adjustment(
            tenant_id=addon.tenant_id,
            unit_type=addon.unit_type,
            action_type="ADD_ON",  # New action type for add-ons
            units_amount=final_units,
            balance_before=balance_before,
            balance_after=pool.available_units,
            actor_type="SUPER_ADMIN",
            actor_id=approved_by,
            actor_email=approved_by_email,
            actor_name=approved_by_name,
            reason=f"Manual add-on purchase approved",
            notes=f"Add-on ID: {addon_id}, Valid until: {addon.valid_until.date()}, Approval notes: {approval_notes or 'None'}",
            reference_type="addon",
            reference_id=str(addon_id),
        )

        # Get the adjustment log ID for tracking
        adjustment_result = await self.db.execute(
            select(UnitAdjustmentLog.id)
            .where(
                and_(
                    UnitAdjustmentLog.reference_type == "addon",
                    UnitAdjustmentLog.reference_id == str(addon_id),
                )
            )
            .order_by(UnitAdjustmentLog.created_at.desc())
            .limit(1)
        )
        adjustment_log_id = adjustment_result.scalar_one_or_none()

        addon.applied_to_pool = True
        addon.applied_at = tz_now()
        addon.adjustment_log_id = adjustment_log_id

        await self.db.commit()
        await self.db.refresh(addon)

        return addon

    async def reject_addon_request(
        self,
        addon_id: UUID,
        rejected_by: UUID,
        rejected_by_email: str,
        rejected_by_name: Optional[str] = None,
        rejection_notes: Optional[str] = None,
    ) -> 'UnitAddon':
        """
        UN07 AC2: Reject add-on purchase request.

        Super Admin can reject an add-on request with notes.

        Args:
            addon_id: Add-on request UUID
            rejected_by: Super Admin user ID
            rejected_by_email: Rejector's email
            rejected_by_name: Rejector's name
            rejection_notes: Reason for rejection

        Returns:
            Updated UnitAddon object
        """
        from app.models.unit_pool import UnitAddon, AddonStatus

        # Get add-on request
        result = await self.db.execute(
            select(UnitAddon).where(UnitAddon.id == addon_id).with_for_update()
        )
        addon = result.scalar_one_or_none()

        if not addon:
            raise UnitPoolError(f"Add-on request {addon_id} not found")

        if addon.status != AddonStatus.PENDING.value:
            raise UnitPoolError(f"Add-on request {addon_id} is not pending (status: {addon.status})")

        # Update add-on request
        addon.status = AddonStatus.REJECTED.value
        addon.approved_by = rejected_by  # Reuse field for rejector
        addon.approved_by_email = rejected_by_email
        addon.approved_by_name = rejected_by_name
        addon.approval_notes = rejection_notes  # Reuse field for rejection notes
        addon.rejected_at = tz_now()

        await self.db.commit()
        await self.db.refresh(addon)

        return addon

    async def expire_addon_units(
        self,
        tenant_id: UUID,
        plan_end_date: datetime,
    ) -> Dict[str, float]:
        """
        UN07 AC4: Expire add-on units at plan end.

        When a plan expires or renews, all add-on units are expired.
        This should be called by the plan expiry/renewal process.

        Args:
            tenant_id: Tenant UUID
            plan_end_date: Plan end date for verification

        Returns:
            Dict of unit type to expired add-on units count
        """
        from app.models.unit_pool import UnitAddon, AddonStatus

        expired_counts = {}
        now = tz_now()

        # Find all approved add-ons that have expired
        result = await self.db.execute(
            select(UnitAddon).where(
                and_(
                    UnitAddon.tenant_id == tenant_id,
                    UnitAddon.status == AddonStatus.APPROVED.value,
                    UnitAddon.valid_until <= now,
                    UnitAddon.expired_at.is_(None),  # Not yet expired
                )
            ).with_for_update()
        )
        expired_addons = result.scalars().all()

        # Track expiry by unit type
        addons_by_type = {}
        for addon in expired_addons:
            if addon.unit_type not in addons_by_type:
                addons_by_type[addon.unit_type] = []
            addons_by_type[addon.unit_type].append(addon)

        # Process expiry for each unit type
        for unit_type, addons in addons_by_type.items():
            # Calculate total expired units for this type
            total_expired = sum(addon.approved_units or 0 for addon in addons)

            # Update pool
            pool = await self._get_pool(tenant_id, unit_type, for_update=True)
            if pool and total_expired > 0:
                balance_before = pool.available_units

                # Calculate remaining addon units (not consumed)
                remaining_addon = pool.addon_units_allocated - pool.addon_units_consumed
                expired_amount = min(remaining_addon, total_expired)

                # Update pool
                pool.addon_units_expired += expired_amount
                pool.available_units -= expired_amount
                pool.updated_at = now

                expired_counts[unit_type] = float(expired_amount)

                # Log the expiry
                await self._log_adjustment(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    action_type="EXPIRE",
                    units_amount=-expired_amount,
                    balance_before=balance_before,
                    balance_after=pool.available_units,
                    actor_type="SYSTEM",
                    reason="Add-on units expired at plan end",
                    notes=f"Plan ended on {plan_end_date.date()}. {expired_amount} add-on units expired from {len(addons)} purchases.",
                    reference_type="addon_expiry",
                )

            # Mark add-ons as expired
            for addon in addons:
                addon.status = AddonStatus.EXPIRED.value
                addon.expired_at = now

        await self.db.commit()
        return expired_counts

    async def get_addon_history(
        self,
        tenant_id: UUID,
        unit_type: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict]:
        """
        UN07 AC7: Get add-on purchase history for a tenant.

        Returns:
            List of add-on purchase records
        """
        from app.models.unit_pool import UnitAddon

        query = select(UnitAddon).where(UnitAddon.tenant_id == tenant_id)

        if unit_type:
            query = query.where(UnitAddon.unit_type == unit_type)
        if status:
            query = query.where(UnitAddon.status == status)

        query = query.order_by(UnitAddon.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        addons = result.scalars().all()

        return [self._addon_to_dict(addon) for addon in addons]

    def _addon_to_dict(self, addon: 'UnitAddon') -> Dict:
        """Convert UnitAddon to dictionary"""
        return {
            "id": str(addon.id),
            "tenant_id": str(addon.tenant_id),
            "unit_type": addon.unit_type,
            "requested_units": float(addon.requested_units) if addon.requested_units else 0,
            "approved_units": float(addon.approved_units) if addon.approved_units else None,
            "status": addon.status,
            "unit_price": float(addon.unit_price) if addon.unit_price else None,
            "total_amount": float(addon.total_amount) if addon.total_amount else None,
            "valid_from": addon.valid_from.isoformat() if addon.valid_from else None,
            "valid_until": addon.valid_until.isoformat() if addon.valid_until else None,
            "expired_at": addon.expired_at.isoformat() if addon.expired_at else None,
            "requested_by": str(addon.requested_by),
            "requested_by_email": addon.requested_by_email,
            "requested_by_name": addon.requested_by_name,
            "request_reason": addon.request_reason,
            "approved_by": str(addon.approved_by) if addon.approved_by else None,
            "approved_by_email": addon.approved_by_email,
            "approved_by_name": addon.approved_by_name,
            "approval_notes": addon.approval_notes,
            "approved_at": addon.approved_at.isoformat() if addon.approved_at else None,
            "rejected_at": addon.rejected_at.isoformat() if addon.rejected_at else None,
            "applied_to_pool": addon.applied_to_pool,
            "applied_at": addon.applied_at.isoformat() if addon.applied_at else None,
            "payment_reference": addon.payment_reference,
            "invoice_id": addon.invoice_id,
            "created_at": addon.created_at.isoformat() if addon.created_at else None,
        }

    # =========================================================================
    # MANUAL REFUND & CORRECTION LOGGING
    # =========================================================================

    async def process_manual_refund(
        self,
        tenant_id: UUID,
        unit_type: str,
        units: float,
        reason: str,
        bi_staff_id: UUID,
        bi_staff_email: str,
        bi_staff_name: Optional[str] = None,
        acknowledgement_reference: Optional[str] = None,
        request_ip: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> Dict:
        """
        Manual Refund & Correction Logging: Process a manual refund from BI Staff.

        This endpoint is called by the Control Plane when BI Staff processes a manual refund.
        The refund is flagged as PENDING_ACKNOWLEDGEMENT until tenant confirms.

        Requirements:
        - Log entry with tenant ID, BI Staff ID, units, reason, timestamp, acknowledgement
        - Refund flagged until tenant acknowledgment confirmed
        - Immutable records (no updates, corrections create new records)
        - Tenant-level isolation

        Args:
            tenant_id: Tenant UUID
            unit_type: RS, AS, or AIU
            units: Number of units to refund
            reason: Mandatory reason for refund
            bi_staff_id: BI Staff user ID from Control Plane
            bi_staff_email: BI Staff email
            bi_staff_name: BI Staff name
            acknowledgement_reference: External reference (ticket ID, etc.)
            request_ip: Request IP from Control Plane
            request_id: Request ID for tracing

        Returns:
            Dict with refund log details
        """
        if unit_type not in ["RS", "AS", "AIU"]:
            raise UnitPoolError(f"Invalid unit type: {unit_type}")

        if not reason or len(reason.strip()) < 5:
            raise UnitPoolError("Reason is required and must be at least 5 characters")

        # Get pool with lock
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            raise UnitPoolError(f"No unit pool found for tenant {tenant_id}, type {unit_type}")

        balance_before = float(pool.available_units)

        # Add units to pool
        pool.available_units += units
        pool.total_adjusted += units
        pool.last_adjustment_at = tz_now()
        pool.updated_at = tz_now()

        balance_after = float(pool.available_units)

        # Log adjustment in UnitAdjustmentLog for audit trail
        await self._log_adjustment(
            tenant_id=tenant_id,
            unit_type=unit_type,
            action_type=UnitActionType.REFUND.value,
            units_amount=units,
            balance_before=balance_before,
            balance_after=balance_after,
            actor_type="BI_STAFF",
            actor_id=bi_staff_id,
            actor_email=bi_staff_email,
            actor_name=bi_staff_name,
            reason=f"Manual refund: {reason}",
            notes=f"Acknowledgement ref: {acknowledgement_reference}" if acknowledgement_reference else None,
            reference_type="manual_refund",
            ip_address=request_ip,
        )

        # Get the adjustment log ID
        adjustment_result = await self.db.execute(
            select(UnitAdjustmentLog.id)
            .where(
                and_(
                    UnitAdjustmentLog.tenant_id == tenant_id,
                    UnitAdjustmentLog.reference_type == "manual_refund",
                )
            )
            .order_by(UnitAdjustmentLog.created_at.desc())
            .limit(1)
        )
        adjustment_log_id = adjustment_result.scalar_one_or_none()

        # Create immutable ManualRefundLog entry
        refund_log = ManualRefundLog(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units_refunded=units,
            reason=reason,
            bi_staff_id=bi_staff_id,
            bi_staff_email=bi_staff_email,
            bi_staff_name=bi_staff_name,
            balance_before=balance_before,
            balance_after=balance_after,
            acknowledgement_status=RefundAcknowledgementStatus.PENDING_ACKNOWLEDGEMENT.value,
            acknowledgement_reference=acknowledgement_reference,
            adjustment_log_id=adjustment_log_id,
            request_ip=request_ip,
            request_id=request_id,
        )
        self.db.add(refund_log)
        await self.db.commit()
        await self.db.refresh(refund_log)

        return self._refund_log_to_dict(refund_log)

    async def acknowledge_refund(
        self,
        refund_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        user_email: str,
        user_name: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict:
        """
        Manual Refund & Correction Logging: Tenant acknowledges a refund.

        Immutability: This doesn't modify the existing record - it only fills in
        the acknowledgement fields which are designed to be write-once.

        Args:
            refund_id: Refund log UUID
            tenant_id: Tenant UUID (for isolation check)
            user_id: Tenant user acknowledging
            user_email: User's email
            user_name: User's name
            notes: Optional acknowledgement notes

        Returns:
            Updated refund log details
        """
        # Get refund log with tenant isolation
        result = await self.db.execute(
            select(ManualRefundLog).where(
                and_(
                    ManualRefundLog.id == refund_id,
                    ManualRefundLog.tenant_id == tenant_id,  # Tenant isolation
                )
            ).with_for_update()
        )
        refund_log = result.scalar_one_or_none()

        if not refund_log:
            raise UnitPoolError(f"Refund log {refund_id} not found or access denied")

        if refund_log.acknowledgement_status == RefundAcknowledgementStatus.ACKNOWLEDGED.value:
            raise UnitPoolError(f"Refund {refund_id} has already been acknowledged")

        # Update acknowledgement (write-once fields)
        refund_log.acknowledgement_status = RefundAcknowledgementStatus.ACKNOWLEDGED.value
        refund_log.acknowledged_at = tz_now()
        refund_log.acknowledged_by_user_id = user_id
        refund_log.acknowledged_by_email = user_email
        refund_log.acknowledged_by_name = user_name
        refund_log.acknowledgement_notes = notes

        await self.db.commit()
        await self.db.refresh(refund_log)

        return self._refund_log_to_dict(refund_log)

    async def get_refund_logs(
        self,
        tenant_id: UUID,
        acknowledgement_status: Optional[str] = None,
        unit_type: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict], int]:
        """
        Manual Refund & Correction Logging: Get refund logs for a tenant.

        This is called by Control Plane to query refund logs. Tenant isolation
        is enforced by filtering on tenant_id.

        Args:
            tenant_id: Tenant UUID
            acknowledgement_status: Filter by status (PENDING_ACKNOWLEDGEMENT, ACKNOWLEDGED)
            unit_type: Filter by unit type
            start_date: Filter from date
            end_date: Filter to date
            limit: Max records
            offset: Pagination offset

        Returns:
            Tuple of (list of refund logs, total count)
        """
        # Build query with filters
        query = select(ManualRefundLog).where(ManualRefundLog.tenant_id == tenant_id)

        if acknowledgement_status:
            query = query.where(ManualRefundLog.acknowledgement_status == acknowledgement_status)
        if unit_type:
            query = query.where(ManualRefundLog.unit_type == unit_type)
        if start_date:
            query = query.where(ManualRefundLog.created_at >= start_date)
        if end_date:
            query = query.where(ManualRefundLog.created_at <= end_date)

        # Get total count
        count_query = select(func.count(ManualRefundLog.id)).where(ManualRefundLog.tenant_id == tenant_id)
        if acknowledgement_status:
            count_query = count_query.where(ManualRefundLog.acknowledgement_status == acknowledgement_status)
        if unit_type:
            count_query = count_query.where(ManualRefundLog.unit_type == unit_type)
        if start_date:
            count_query = count_query.where(ManualRefundLog.created_at >= start_date)
        if end_date:
            count_query = count_query.where(ManualRefundLog.created_at <= end_date)

        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0

        # Get paginated results
        query = query.order_by(ManualRefundLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return [self._refund_log_to_dict(log) for log in logs], total

    async def get_pending_acknowledgements(
        self,
        tenant_id: UUID,
    ) -> List[Dict]:
        """
        Get all refunds pending acknowledgement for a tenant.

        This is used by the tenant dashboard to show pending refunds.

        Args:
            tenant_id: Tenant UUID

        Returns:
            List of pending refund logs
        """
        result = await self.db.execute(
            select(ManualRefundLog).where(
                and_(
                    ManualRefundLog.tenant_id == tenant_id,
                    ManualRefundLog.acknowledgement_status == RefundAcknowledgementStatus.PENDING_ACKNOWLEDGEMENT.value,
                )
            ).order_by(ManualRefundLog.created_at.desc())
        )
        logs = result.scalars().all()

        return [self._refund_log_to_dict(log) for log in logs]

    async def create_refund_correction(
        self,
        original_refund_id: UUID,
        tenant_id: UUID,
        unit_type: str,
        corrected_units: float,
        correction_reason: str,
        bi_staff_id: UUID,
        bi_staff_email: str,
        bi_staff_name: Optional[str] = None,
        acknowledgement_reference: Optional[str] = None,
        request_ip: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> Dict:
        """
        Manual Refund & Correction Logging: Create a correction for an existing refund.

        Immutability: Original records are never modified. Corrections create
        a new record that references the original.

        Args:
            original_refund_id: The refund being corrected
            tenant_id: Tenant UUID
            unit_type: RS, AS, or AIU
            corrected_units: The difference to apply (positive adds, negative deducts)
            correction_reason: Why correction is needed
            bi_staff_id: BI Staff making correction
            bi_staff_email: BI Staff email
            bi_staff_name: BI Staff name
            acknowledgement_reference: External reference
            request_ip: Request IP
            request_id: Request ID

        Returns:
            Correction refund log details
        """
        # Verify original refund exists and belongs to tenant
        result = await self.db.execute(
            select(ManualRefundLog).where(
                and_(
                    ManualRefundLog.id == original_refund_id,
                    ManualRefundLog.tenant_id == tenant_id,
                )
            )
        )
        original = result.scalar_one_or_none()

        if not original:
            raise UnitPoolError(f"Original refund {original_refund_id} not found")

        # Get pool with lock
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            raise UnitPoolError(f"No unit pool found for tenant {tenant_id}, type {unit_type}")

        balance_before = float(pool.available_units)

        # Apply correction to pool
        pool.available_units += corrected_units
        pool.total_adjusted += corrected_units
        pool.last_adjustment_at = tz_now()
        pool.updated_at = tz_now()

        balance_after = float(pool.available_units)

        # Log adjustment
        await self._log_adjustment(
            tenant_id=tenant_id,
            unit_type=unit_type,
            action_type=UnitActionType.REFUND.value,
            units_amount=corrected_units,
            balance_before=balance_before,
            balance_after=balance_after,
            actor_type="BI_STAFF",
            actor_id=bi_staff_id,
            actor_email=bi_staff_email,
            actor_name=bi_staff_name,
            reason=f"Refund correction: {correction_reason}",
            notes=f"Corrects refund {original_refund_id}",
            reference_type="refund_correction",
            reference_id=str(original_refund_id),
            ip_address=request_ip,
        )

        # Get the adjustment log ID
        adjustment_result = await self.db.execute(
            select(UnitAdjustmentLog.id)
            .where(
                and_(
                    UnitAdjustmentLog.tenant_id == tenant_id,
                    UnitAdjustmentLog.reference_type == "refund_correction",
                    UnitAdjustmentLog.reference_id == str(original_refund_id),
                )
            )
            .order_by(UnitAdjustmentLog.created_at.desc())
            .limit(1)
        )
        adjustment_log_id = adjustment_result.scalar_one_or_none()

        # Create correction record (immutable - new record)
        correction_log = ManualRefundLog(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units_refunded=corrected_units,
            reason=f"Correction: {correction_reason}",
            bi_staff_id=bi_staff_id,
            bi_staff_email=bi_staff_email,
            bi_staff_name=bi_staff_name,
            balance_before=balance_before,
            balance_after=balance_after,
            acknowledgement_status=RefundAcknowledgementStatus.PENDING_ACKNOWLEDGEMENT.value,
            acknowledgement_reference=acknowledgement_reference,
            adjustment_log_id=adjustment_log_id,
            is_correction=True,
            corrects_refund_id=original_refund_id,
            correction_reason=correction_reason,
            request_ip=request_ip,
            request_id=request_id,
        )
        self.db.add(correction_log)
        await self.db.commit()
        await self.db.refresh(correction_log)

        return self._refund_log_to_dict(correction_log)

    def _refund_log_to_dict(self, log: ManualRefundLog) -> Dict:
        """Convert ManualRefundLog to dictionary."""
        unit_names = {
            "RS": "Resume Scoring",
            "AS": "Assessment",
            "AIU": "AI Interview",
        }
        return {
            "id": str(log.id),
            "tenant_id": str(log.tenant_id),
            "unit_type": log.unit_type,
            "unit_name": unit_names.get(log.unit_type, log.unit_type),
            "units_refunded": float(log.units_refunded) if log.units_refunded else 0,
            "reason": log.reason,
            "bi_staff_id": str(log.bi_staff_id),
            "bi_staff_email": log.bi_staff_email,
            "bi_staff_name": log.bi_staff_name,
            "balance_before": float(log.balance_before) if log.balance_before else 0,
            "balance_after": float(log.balance_after) if log.balance_after else 0,
            "acknowledgement_status": log.acknowledgement_status,
            "acknowledgement_reference": log.acknowledgement_reference,
            "acknowledged_at": log.acknowledged_at.isoformat() if log.acknowledged_at else None,
            "acknowledged_by_user_id": str(log.acknowledged_by_user_id) if log.acknowledged_by_user_id else None,
            "acknowledged_by_email": log.acknowledged_by_email,
            "acknowledged_by_name": log.acknowledged_by_name,
            "acknowledgement_notes": log.acknowledgement_notes,
            "adjustment_log_id": str(log.adjustment_log_id) if log.adjustment_log_id else None,
            "is_correction": log.is_correction,
            "corrects_refund_id": str(log.corrects_refund_id) if log.corrects_refund_id else None,
            "correction_reason": log.correction_reason,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }

    # =========================================================================
    # UNIT CONSUMPTION
    # =========================================================================

    async def consume_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        units: float,  # UN04: Changed to float to support fractional units (0.5)
        user_id: UUID,
        user_email: Optional[str] = None,
        user_name: Optional[str] = None,
        team_id: Optional[UUID] = None,  # Team-Level Usage Visibility
        team_name: Optional[str] = None,  # Team-Level Usage Visibility
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        entity_name: Optional[str] = None,
        job_description_id: Optional[UUID] = None,
        candidate_id: Optional[UUID] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
        plan_id: Optional[int] = None,
        plan_name: Optional[str] = None,
    ) -> Tuple[bool, float, Optional[str]]:
        """
        Consume units from tenant's shared pool.
        Enforces tenant status and unit availability.

        Team-Level Usage Visibility: Records team_id and team_name at consumption time
        for historical team-based reporting accuracy.

        Args:
            tenant_id: The tenant UUID
            unit_type: RS, AS, or AIU
            units: Number of units to consume (supports fractional units like 0.5)
            user_id: The consuming user's UUID
            team_id: User's team ID at time of consumption (for historical accuracy)
            team_name: User's team name at time of consumption (for historical accuracy)
            ... (additional context for logging)

        Returns:
            Tuple of (success, remaining_units, error_message)
            remaining_units is a float to support fractional units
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
                team_id=team_id,  # Team-Level Usage Visibility
                team_name=team_name,  # Team-Level Usage Visibility
                entity_type=entity_type,
                entity_id=entity_id,
                entity_name=entity_name,
                balance_before=0,
                balance_after=0,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                failure_reason="Tenant is suspended",
                plan_id=plan_id,
                plan_name=plan_name,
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
                team_id=team_id,  # Team-Level Usage Visibility
                team_name=team_name,  # Team-Level Usage Visibility
                entity_type=entity_type,
                entity_id=entity_id,
                entity_name=entity_name,
                balance_before=0,
                balance_after=0,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                failure_reason="Tenant subscription expired",
                plan_id=plan_id,
                plan_name=plan_name,
            )
            return False, 0, "Your organization's subscription has expired. Please renew to continue."

        # Step 2: Get and lock the unit pool
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            # No pool exists - tenant_unit_pools was never initialized for this tenant/unit_type.
            # This means the local pool is out of sync with the control plane.
            # Create a placeholder row with 0 units so the deduction fails gracefully;
            # the caller (resume_scoring.py) will fall through to track_usage_external()
            # which is the authoritative billing source.
            print(f"[UNIT-POOL WARNING] No {unit_type} pool found for tenant {tenant_id}. "
                  f"Local pool uninitialized - deduction will fail and fall back to external API.")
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
                team_id=team_id,  # Team-Level Usage Visibility
                team_name=team_name,  # Team-Level Usage Visibility
                entity_type=entity_type,
                entity_id=entity_id,
                entity_name=entity_name,
                balance_before=balance_before,
                balance_after=balance_before,  # No change
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                failure_reason=f"Insufficient units. Available: {pool.available_units}, Required: {units}",
                plan_id=plan_id,
                plan_name=plan_name,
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
        pool.last_consumption_at = tz_now()
        pool.updated_at = tz_now()

        # Step 5: Log successful consumption
        await self._log_consumption(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units_consumed=units,
            status=ConsumptionStatus.SUCCESS.value,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            team_id=team_id,  # Team-Level Usage Visibility
            team_name=team_name,  # Team-Level Usage Visibility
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
            plan_id=plan_id,
            plan_name=plan_name,
        )

        await self.db.commit()
        return True, pool.available_units, None

    async def refund_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        units: float,  # UN04: Changed to float to support fractional units
        user_id: UUID,
        reason: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        reference_type: Optional[str] = None,
        reference_id: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> float:
        """
        Refund units back to the pool (e.g., for failed operations).

        Returns:
            New available balance
        """
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if not pool:
            raise UnitPoolError(f"No unit pool found for tenant {tenant_id}, type {unit_type}")

        effective_reference_type = reference_type or entity_type
        effective_reference_id = reference_id or (str(entity_id) if entity_id else None)

        # Hard idempotency guard: the same original deduction log must never be refunded twice.
        if effective_reference_type == "unit_consumption_log" and effective_reference_id:
            existing_refund = await self.db.execute(
                select(UnitAdjustmentLog.id).where(
                    and_(
                        UnitAdjustmentLog.tenant_id == tenant_id,
                        UnitAdjustmentLog.unit_type == unit_type,
                        UnitAdjustmentLog.action_type == UnitActionType.REFUND.value,
                        UnitAdjustmentLog.reference_type == effective_reference_type,
                        UnitAdjustmentLog.reference_id == effective_reference_id,
                    )
                ).limit(1)
            )
            if existing_refund.scalar_one_or_none():
                raise UnitPoolError(
                    f"Duplicate refund blocked for original deduction log {effective_reference_id}"
                )

        balance_before = pool.available_units
        pool.available_units += units
        pool.total_consumed -= units  # Reduce consumption count
        pool.updated_at = tz_now()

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
            notes=notes,
            reference_type=effective_reference_type,
            reference_id=effective_reference_id,
        )

        await self.db.commit()
        return pool.available_units

    # =========================================================================
    # PLAN UPGRADE - RESET POOL
    # =========================================================================

    async def reset_pool_for_upgrade(
        self,
        tenant_id: UUID,
        unit_type: str,
        new_allocation: int,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
        reason: str = "Plan upgrade",
        reference_id: Optional[str] = None,
    ) -> Tuple[float, float]:
        """
        Reset a unit pool to a fresh allocation for plan upgrade.

        RS, AS, AIU are consumable credits that RESET on plan change.
        Old consumed units are discarded, new plan gets fresh allocation.

        Returns:
            Tuple of (balance_before, balance_after)
        """
        now = tz_now()
        pool = await self._get_pool(tenant_id, unit_type, for_update=True)

        if pool:
            balance_before = float(pool.available_units)

            # Reset to fresh allocation
            pool.total_allocated = new_allocation
            pool.total_consumed = 0
            pool.total_adjusted = 0
            pool.available_units = new_allocation
            pool.allocation_type = UnitActionType.UPGRADE.value
            pool.last_reset_at = now
            pool.updated_at = now

            # Log the reset
            await self._log_adjustment(
                tenant_id=tenant_id,
                unit_type=unit_type,
                action_type=UnitActionType.UPGRADE.value,
                units_amount=new_allocation,
                balance_before=balance_before,
                balance_after=new_allocation,
                actor_type="SYSTEM",
                actor_id=actor_id,
                actor_email=actor_email,
                reason=reason,
                notes=f"Pool reset for plan upgrade. Previous balance: {balance_before}. Fresh allocation: {new_allocation}.",
                reference_type="plan_upgrade",
                reference_id=reference_id,
            )
        else:
            balance_before = 0
            # Create new pool
            pool = TenantUnitPool(
                tenant_id=tenant_id,
                unit_type=unit_type,
                total_allocated=new_allocation,
                total_consumed=0,
                total_adjusted=0,
                available_units=new_allocation,
                allocation_type=UnitActionType.INIT.value,
                created_at=now,
                updated_at=now,
            )
            self.db.add(pool)

            await self._log_adjustment(
                tenant_id=tenant_id,
                unit_type=unit_type,
                action_type=UnitActionType.INIT.value,
                units_amount=new_allocation,
                balance_before=0,
                balance_after=new_allocation,
                actor_type="SYSTEM",
                actor_id=actor_id,
                actor_email=actor_email,
                reason=reason,
                reference_type="plan_upgrade",
                reference_id=reference_id,
            )

        await self.db.commit()
        return balance_before, float(pool.available_units)

    # =========================================================================
    # SUPER ADMIN ADJUSTMENTS
    # =========================================================================

    async def adjust_units(
        self,
        tenant_id: UUID,
        unit_type: str,
        adjustment: float,  # UN04: Changed to float to support fractional adjustments
        actor_id: UUID,
        actor_email: str,
        actor_name: Optional[str] = None,
        reason: str = "Manual adjustment",
        notes: Optional[str] = None,
        reference_type: Optional[str] = None,
        reference_id: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Tuple[float, float]:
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
        pool.last_adjustment_at = tz_now()
        pool.updated_at = tz_now()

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
        new_balance: float,  # UN04: Changed to float to support fractional balances
        actor_id: UUID,
        actor_email: str,
        actor_name: Optional[str] = None,
        reason: str = "Balance reset",
        notes: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Tuple[float, float]:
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
            pool.last_adjustment_at = tz_now()
            pool.updated_at = tz_now()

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
        units_required: float = 1,  # UN04: Changed to float to support fractional units
    ) -> Tuple[bool, float, Optional[str]]:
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

        await self._hydrate_missing_consumption_user_info(logs)
        return [self._consumption_to_dict(log) for log in logs]

    async def _hydrate_missing_consumption_user_info(self, logs: List[UnitConsumptionLog]) -> None:
        """
        Backfill missing denormalized user identity on historical consumption logs.

        Some older logs, especially from AI interview flows, were written without
        user_name/user_email populated. For history views we enrich those rows from
        the current tenant users table so the UI does not show "Unknown".
        """
        missing_user_ids = {
            log.user_id
            for log in logs
            if log.user_id and (not log.user_name or not log.user_email)
        }

        if not missing_user_ids:
            return

        try:
            from app.models.tenant_user import TenantUser

            result = await self.db.execute(
                select(TenantUser.id, TenantUser.email, TenantUser.full_name).where(
                    TenantUser.id.in_(missing_user_ids)
                )
            )
            user_rows = {
                row[0]: {"email": row[1], "name": row[2]}
                for row in result.fetchall()
            }

            for log in logs:
                if not log.user_id:
                    continue
                user_info = user_rows.get(log.user_id)
                if not user_info:
                    continue
                if not log.user_email and user_info["email"]:
                    log.user_email = user_info["email"]
                if not log.user_name and user_info["name"]:
                    log.user_name = user_info["name"]
        except Exception as e:
            print(f"[UNIT-POOL] Warning: failed to hydrate missing user info: {e}")

    async def get_existing_users_for_usage(self) -> List[Dict]:
        """
        Return tenant users for user-wise usage views.

        Usage History should be user-first: show all existing users, then overlay
        consumption records on top of them. We keep this list lightweight and
        ordered by creation time for deterministic UI behavior.
        """
        try:
            from app.models.tenant_user import TenantUser

            result = await self.db.execute(
                select(
                    TenantUser.id,
                    TenantUser.email,
                    TenantUser.full_name,
                    TenantUser.is_active,
                    TenantUser.last_login,
                    TenantUser.created_at,
                ).order_by(TenantUser.created_at.asc(), TenantUser.email.asc())
            )

            return [
                {
                    "id": str(row[0]),
                    "email": row[1],
                    "name": row[2],
                    "is_active": bool(row[3]),
                    "last_login": row[4].isoformat() if row[4] else None,
                    "created_at": row[5].isoformat() if row[5] else None,
                }
                for row in result.fetchall()
            ]
        except Exception as e:
            print(f"[UNIT-POOL] Warning: failed to load existing users for usage: {e}")
            return []

    async def get_usage_transparency_data(
        self,
        tenant_id: UUID,
        unit_type: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        include_non_deductions: bool = True,
        include_partial_deductions: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict:
        """
        Feature Usage Transparency Enforcement:
        Get comprehensive usage data with full visibility of deductions.

        Returns:
        - Full deductions with units consumed per action
        - Partial deductions (e.g., 0.5 AS) with action details
        - Non-deductions (failed, abandoned) with reason and status
        - Summary statistics by category
        """
        from sqlalchemy import func, case

        # Build base query with tenant isolation
        query = select(UnitConsumptionLog).where(
            UnitConsumptionLog.tenant_id == tenant_id
        )

        if unit_type:
            query = query.where(UnitConsumptionLog.unit_type == unit_type)
        if start_date:
            query = query.where(UnitConsumptionLog.created_at >= start_date)
        if end_date:
            query = query.where(UnitConsumptionLog.created_at <= end_date)

        # Get total count for pagination
        count_query = select(func.count()).select_from(query.subquery())
        count_result = await self.db.execute(count_query)
        total_count = count_result.scalar()

        # Get records with ordering and pagination
        query = query.order_by(UnitConsumptionLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        # Convert to dict with full details
        items = [self._consumption_to_dict(log, include_full_details=True) for log in logs]

        # Filter based on options
        if not include_non_deductions:
            items = [i for i in items if not i['is_non_deduction']]
        if not include_partial_deductions:
            items = [i for i in items if not i['is_partial_deduction']]

        # Calculate summary statistics
        summary_query = select(
            UnitConsumptionLog.unit_type,
            UnitConsumptionLog.status,
            func.count().label('count'),
            func.sum(UnitConsumptionLog.units_consumed).label('total_units'),
        ).where(
            UnitConsumptionLog.tenant_id == tenant_id
        )

        if unit_type:
            summary_query = summary_query.where(UnitConsumptionLog.unit_type == unit_type)
        if start_date:
            summary_query = summary_query.where(UnitConsumptionLog.created_at >= start_date)
        if end_date:
            summary_query = summary_query.where(UnitConsumptionLog.created_at <= end_date)

        summary_query = summary_query.group_by(
            UnitConsumptionLog.unit_type,
            UnitConsumptionLog.status
        )

        summary_result = await self.db.execute(summary_query)
        summary_rows = summary_result.all()

        # Organize summary by unit type
        summary = {
            "RS": {"total_actions": 0, "total_units": 0, "by_status": {}},
            "AS": {"total_actions": 0, "total_units": 0, "by_status": {}},
            "AIU": {"total_actions": 0, "total_units": 0, "by_status": {}},
        }

        for row in summary_rows:
            ut = row.unit_type
            if ut in summary:
                summary[ut]["total_actions"] += row.count
                summary[ut]["total_units"] += float(row.total_units or 0)
                summary[ut]["by_status"][row.status] = {
                    "count": row.count,
                    "units": float(row.total_units or 0),
                }

        return {
            "items": items,
            "total": total_count,
            "limit": limit,
            "offset": offset,
            "summary": summary,
            "tenant_id": str(tenant_id),
            "filters": {
                "unit_type": unit_type,
                "start_date": start_date.isoformat() if start_date else None,
                "end_date": end_date.isoformat() if end_date else None,
                "include_non_deductions": include_non_deductions,
                "include_partial_deductions": include_partial_deductions,
            },
        }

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
            start_date = tz_now() - timedelta(days=30)
        if not end_date:
            end_date = tz_now()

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
        units_consumed: float,  # UN04: Changed to float to support fractional units
        status: str,
        user_id: Optional[UUID],
        user_email: Optional[str] = None,
        user_name: Optional[str] = None,
        team_id: Optional[UUID] = None,  # Team-Level Usage Visibility
        team_name: Optional[str] = None,  # Team-Level Usage Visibility
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        entity_name: Optional[str] = None,
        job_description_id: Optional[UUID] = None,
        candidate_id: Optional[UUID] = None,
        balance_before: Optional[float] = None,  # UN04: Changed to float
        balance_after: Optional[float] = None,    # UN04: Changed to float
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
        failure_reason: Optional[str] = None,
        audit_log_id: Optional[UUID] = None,  # Feature-Level Unit Deduction Recording
        plan_id: Optional[int] = None,
        plan_name: Optional[str] = None,
    ) -> UUID:
        """Log a consumption event with team info for team-level usage visibility.

        Returns the consumption log ID for audit association.
        """
        log = UnitConsumptionLog(
            tenant_id=tenant_id,
            unit_type=unit_type,
            units_consumed=units_consumed,
            status=status,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            team_id=team_id,  # Team-Level Usage Visibility
            team_name=team_name,  # Team-Level Usage Visibility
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
            audit_log_id=audit_log_id,  # Feature-Level Unit Deduction Recording
            plan_id=plan_id,
            plan_name=plan_name,
        )
        self.db.add(log)
        await self.db.flush()
        return log.id  # Return the consumption log ID for audit linkage

    async def _log_adjustment(
        self,
        tenant_id: UUID,
        unit_type: str,
        action_type: str,
        units_amount: float,      # UN04: Changed to float to support fractional adjustments
        balance_before: float,     # UN04: Changed to float
        balance_after: float,      # UN04: Changed to float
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

        # UN07 AC5: Calculate base plan vs add-on breakdown
        base_allocated = float(pool.total_allocated) if pool.total_allocated else 0
        addon_allocated = float(pool.addon_units_allocated) if pool.addon_units_allocated else 0
        addon_consumed = float(pool.addon_units_consumed) if pool.addon_units_consumed else 0
        addon_expired = float(pool.addon_units_expired) if pool.addon_units_expired else 0
        addon_available = addon_allocated - addon_consumed - addon_expired

        return {
            "id": str(pool.id),
            "unit_type": pool.unit_type,
            "unit_name": unit_names.get(pool.unit_type, pool.unit_type),
            "total_allocated": base_allocated,  # Base plan units only
            "total_consumed": float(pool.total_consumed) if pool.total_consumed else 0,
            "total_adjusted": float(pool.total_adjusted) if pool.total_adjusted else 0,
            "available_units": float(pool.available_units) if pool.available_units else 0,
            "usage_percentage": round((float(pool.total_consumed) / (base_allocated + addon_allocated) * 100) if (base_allocated + addon_allocated) > 0 else 0, 1),
            "billing_cycle_start": pool.billing_cycle_start.isoformat() if pool.billing_cycle_start else None,
            "billing_cycle_end": pool.billing_cycle_end.isoformat() if pool.billing_cycle_end else None,
            # UN05: Subscription-type-based allocation fields
            "subscription_type": pool.subscription_type,
            "allocation_type": pool.allocation_type,
            "expiry_date": pool.expiry_date.isoformat() if pool.expiry_date else None,
            "last_reset_at": pool.last_reset_at.isoformat() if pool.last_reset_at else None,
            "rollover_allowed": pool.rollover_allowed,
            # UN07 AC5 & AC7: Add-on unit segregation and tracking
            "addon_units": {
                "allocated": addon_allocated,
                "consumed": addon_consumed,
                "expired": addon_expired,
                "available": addon_available,
            },
            # Timestamps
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

    def _consumption_to_dict(self, log: UnitConsumptionLog, include_full_details: bool = False) -> Dict:
        """
        Convert consumption log to dictionary.

        Feature Usage Transparency: Includes all required fields for visibility:
        - Full deductions with units consumed per action
        - Partial deductions (e.g., 0.5 AS) with action details
        - Non-deductions (failed, abandoned) with reason and status
        """
        result = {
            "id": str(log.id),
            "unit_type": log.unit_type,
            "units_consumed": float(log.units_consumed) if log.units_consumed else 0,
            "status": log.status,
            "user_id": str(log.user_id),
            "user_email": log.user_email,
            "user_name": log.user_name,
            "entity_type": log.entity_type,
            "entity_id": str(log.entity_id) if log.entity_id else None,
            "entity_name": log.entity_name,
            "balance_before": float(log.balance_before) if log.balance_before else 0,
            "balance_after": float(log.balance_after) if log.balance_after else 0,
            "failure_reason": log.failure_reason,
            "created_at": log.created_at.isoformat() if log.created_at else None,
            # Feature Usage Transparency: Additional visibility fields
            "is_partial_deduction": 0 < float(log.units_consumed or 0) < 1,
            "is_non_deduction": log.status in ['FAILED', 'ABANDONED', 'INTERRUPTED', 'INSUFFICIENT_UNITS'],
            "deduction_category": self._get_deduction_category(log),
        }

        # Include full details for transparency dashboard
        if include_full_details:
            result.update({
                "team_id": str(log.team_id) if hasattr(log, 'team_id') and log.team_id else None,
                "team_name": log.team_name if hasattr(log, 'team_name') else None,
                "job_description_id": str(log.job_description_id) if hasattr(log, 'job_description_id') and log.job_description_id else None,
                "candidate_id": str(log.candidate_id) if hasattr(log, 'candidate_id') and log.candidate_id else None,
                "overall_score": float(log.overall_score) if hasattr(log, 'overall_score') and log.overall_score else None,
                "audit_log_id": str(log.audit_log_id) if hasattr(log, 'audit_log_id') and log.audit_log_id else None,
            })

        return result

    def _get_deduction_category(self, log: UnitConsumptionLog) -> str:
        """Categorize the deduction for transparency reporting."""
        units = float(log.units_consumed) if log.units_consumed else 0
        if log.status in ['FAILED', 'ABANDONED', 'INTERRUPTED']:
            return "NO_DEDUCTION_FAILED"
        elif log.status == 'INSUFFICIENT_UNITS':
            return "NO_DEDUCTION_INSUFFICIENT"
        elif log.status in ['TENANT_SUSPENDED', 'TENANT_EXPIRED']:
            return "NO_DEDUCTION_BLOCKED"
        elif units == 0:
            return "NO_DEDUCTION"
        elif 0 < units < 1:
            return "PARTIAL_DEDUCTION"
        else:
            return "FULL_DEDUCTION"

    def _adjustment_to_dict(self, log: UnitAdjustmentLog) -> Dict:
        """Convert adjustment log to dictionary."""
        return {
            "id": str(log.id),
            "unit_type": log.unit_type,
            "action_type": log.action_type,
            "units_amount": float(log.units_amount) if log.units_amount else 0,
            "balance_before": float(log.balance_before) if log.balance_before else 0,
            "balance_after": float(log.balance_after) if log.balance_after else 0,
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
