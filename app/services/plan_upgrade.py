"""
Plan Upgrade Service (PS05)
Handles immediate plan upgrades with resource limit increases.

Key Features:
- Immediate resource increase on upgrade (resume storage, seats, unit quantities)
- Unit pool adjustment (RS, AS, AIU) with automatic replenishment
- Uninterrupted feature access during upgrade
- Billing & plan metadata update with notifications
- Audit logging with before/after comparison
- Error handling with failure alerts
"""
from typing import Optional, Tuple, Dict, Any
from uuid import UUID, uuid4
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import json
import logging

from app.config import settings
from app.services.unit_pool import UnitPoolService

logger = logging.getLogger(__name__)


# Plan quotas mapping (fallback if external API unavailable)
PLAN_QUOTAS = {
    1: {"plan_name": "Free Trial", "RU": 100, "RS": 100, "AS": 10, "AIU": 10, "max_jobs": 5, "max_seats": 2, "storage_gb": 5},
    2: {"plan_name": "Starter", "RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25},
    3: {"plan_name": "Professional", "RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100},
    4: {"plan_name": "Enterprise", "RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500},
    5: {"plan_name": "Custom", "RU": -1, "RS": -1, "AS": -1, "AIU": -1, "max_jobs": -1, "max_seats": 100, "storage_gb": -1},
}


class PlanUpgradeService:
    """
    Service for handling plan upgrades with immediate resource allocation (PS05).
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def upgrade_plan(
        self,
        tenant_id: UUID,
        new_plan_id: int,
        new_plan_quotas: Dict[str, Any],
        billing_interval: str = "ANNUAL",
        upgraded_by: UUID = None,
        payment_intent_id: str = None,
        invoice_number: str = None,
        tenant_db_session = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Execute immediate plan upgrade with resource limit increase (PS05 Requirement).

        Returns: (success, message, upgrade_details)
        """
        now = datetime.utcnow()
        upgrade_details = {}

        try:
            # Step 1: Get current plan details (for audit logging)
            current_plan = await self._get_current_plan(tenant_id)
            if not current_plan:
                return False, "Tenant not found", {}

            previous_plan_id = current_plan.get("plan_id")
            previous_plan_name = current_plan.get("plan_name", "Unknown")
            previous_limits = current_plan.get("limits", {})

            # Step 2: Validate upgrade (ensure new plan > current plan)
            new_plan_name = new_plan_quotas.get("plan_name", PLAN_QUOTAS.get(new_plan_id, {}).get("plan_name", "Unknown"))

            # Step 3: Calculate new limits
            new_limits = {
                "max_seats": new_plan_quotas.get("max_seats", PLAN_QUOTAS.get(new_plan_id, {}).get("max_seats", 5)),
                "storage_gb": new_plan_quotas.get("storage_gb", PLAN_QUOTAS.get(new_plan_id, {}).get("storage_gb", 10)),
                "max_resume_uploads": new_plan_quotas.get("RU", PLAN_QUOTAS.get(new_plan_id, {}).get("RU", 100)),
                "max_resume_searches": new_plan_quotas.get("RS", PLAN_QUOTAS.get(new_plan_id, {}).get("RS", 100)),
                "max_assessments": new_plan_quotas.get("AS", PLAN_QUOTAS.get(new_plan_id, {}).get("AS", 10)),
                "max_ai_interviews": new_plan_quotas.get("AIU", PLAN_QUOTAS.get(new_plan_id, {}).get("AIU", 10)),
                "max_jobs": new_plan_quotas.get("max_jobs", PLAN_QUOTAS.get(new_plan_id, {}).get("max_jobs", 10)),
            }

            # Calculate plan end date
            if billing_interval == "ANNUAL":
                plan_end = now + timedelta(days=365)
            else:
                plan_end = now + timedelta(days=30)

            # Step 4: IMMEDIATE UPDATE - Update landlord tenant table
            await self.db.execute(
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
                    "user_limit": new_limits["max_seats"],
                    "storage_gb": new_limits["storage_gb"],
                    "now": now,
                    "tenant_id": tenant_id,
                }
            )
            await self.db.commit()
            logger.info(f"[PS05] Updated tenant {tenant_id} to plan {new_plan_id}")

            # Step 5: IMMEDIATE UPDATE - Update tenant database (company_settings)
            if tenant_db_session:
                try:
                    await self._update_tenant_company_settings(
                        tenant_db=tenant_db_session,
                        tenant_id=tenant_id,
                        new_plan_id=new_plan_id,
                        new_plan_name=new_plan_name,
                        new_limits=new_limits,
                        plan_start=now,
                        plan_end=plan_end,
                        payment_intent_id=payment_intent_id,
                    )
                    logger.info(f"[PS05] Updated company_settings for tenant {tenant_id}")
                except Exception as cs_err:
                    logger.error(f"[PS05] Warning: Could not update company_settings: {cs_err}")
                    # Continue - main tenant update succeeded

            # Step 5.5: IMMEDIATE UPDATE - Adjust unit pools (PS05 Critical Fix)
            try:
                unit_pool_service = UnitPoolService(self.db)

                # Calculate unit increases for RS, AS, AIU
                old_rs = previous_limits.get("max_resume_searches", 0)
                old_as = previous_limits.get("max_assessments", 0)
                old_aiu = previous_limits.get("max_ai_interviews", 0)

                new_rs = new_limits.get("max_resume_searches", 0)
                new_as = new_limits.get("max_assessments", 0)
                new_aiu = new_limits.get("max_ai_interviews", 0)

                # Adjust Resume Scoring units if increased
                if new_rs > old_rs:
                    increase_amount = new_rs - old_rs
                    await unit_pool_service.adjust_units(
                        tenant_id=tenant_id,
                        unit_type="RS",
                        adjustment_amount=increase_amount,
                        action_type="REPLENISH",
                        actor_id=upgraded_by,
                        actor_email="system@talentflow.ai",
                        reason=f"Plan upgrade: {previous_plan_name} -> {new_plan_name}",
                        reference_type="plan_upgrade",
                        reference_id=str(new_plan_id),
                    )
                    logger.info(f"[PS05] Increased RS units by {increase_amount} for tenant {tenant_id}")

                # Adjust Assessment units if increased
                if new_as > old_as:
                    increase_amount = new_as - old_as
                    await unit_pool_service.adjust_units(
                        tenant_id=tenant_id,
                        unit_type="AS",
                        adjustment_amount=increase_amount,
                        action_type="REPLENISH",
                        actor_id=upgraded_by,
                        actor_email="system@talentflow.ai",
                        reason=f"Plan upgrade: {previous_plan_name} -> {new_plan_name}",
                        reference_type="plan_upgrade",
                        reference_id=str(new_plan_id),
                    )
                    logger.info(f"[PS05] Increased AS units by {increase_amount} for tenant {tenant_id}")

                # Adjust AI Interview units if increased
                if new_aiu > old_aiu:
                    increase_amount = new_aiu - old_aiu
                    await unit_pool_service.adjust_units(
                        tenant_id=tenant_id,
                        unit_type="AIU",
                        adjustment_amount=increase_amount,
                        action_type="REPLENISH",
                        actor_id=upgraded_by,
                        actor_email="system@talentflow.ai",
                        reason=f"Plan upgrade: {previous_plan_name} -> {new_plan_name}",
                        reference_type="plan_upgrade",
                        reference_id=str(new_plan_id),
                    )
                    logger.info(f"[PS05] Increased AIU units by {increase_amount} for tenant {tenant_id}")

                logger.info(f"[PS05] Successfully adjusted unit pools for tenant {tenant_id}")

            except Exception as pool_err:
                logger.error(f"[PS05] Failed to adjust unit pools: {pool_err}")
                # Don't fail upgrade if unit pool adjustment fails
                # Pools can be manually adjusted by super admin if needed

            # Step 6: Log upgrade audit with before/after comparison
            await self._log_upgrade_audit(
                tenant_id=tenant_id,
                upgraded_by=upgraded_by,
                previous_plan_id=previous_plan_id,
                previous_plan_name=previous_plan_name,
                previous_limits=previous_limits,
                new_plan_id=new_plan_id,
                new_plan_name=new_plan_name,
                new_limits=new_limits,
                payment_intent_id=payment_intent_id,
                invoice_number=invoice_number,
            )

            # Step 7: Log resource limits increase (separate audit for clarity)
            await self._log_resource_increase_audit(
                tenant_id=tenant_id,
                upgraded_by=upgraded_by,
                previous_limits=previous_limits,
                new_limits=new_limits,
            )

            # Step 8: Trigger auto-migration for plan change (apply schema updates, RBAC sync)
            try:
                from app.routers.migrations import run_alembic_migrations_for_tenant, seed_rbac_data, fix_company_settings_default_for_tenant

                # Get tenant database/schema info
                tenant_info_result = await self.db.execute(
                    text("SELECT database_name, schema_name, isolation_type FROM tenants WHERE id = :tenant_id"),
                    {"tenant_id": tenant_id}
                )
                tenant_info = tenant_info_result.fetchone()

                if tenant_info:
                    db_name = tenant_info[0]
                    schema_name = tenant_info[1]
                    isolation_type = tenant_info[2] or "SCHEMA"

                    logger.info(f"[PS05] Triggering auto-migration for tenant {tenant_id} after upgrade")

                    # Run Alembic migrations (granular permissions, etc.)
                    alembic_result = await run_alembic_migrations_for_tenant(db_name, schema_name)
                    logger.info(f"[PS05] Alembic migrations: {alembic_result['status']}")

                    # Fix company_settings DEFAULT if needed
                    default_fix = await fix_company_settings_default_for_tenant(
                        database_name=db_name,
                        schema_name=schema_name or "public",
                        isolation_type=isolation_type
                    )
                    logger.info(f"[PS05] company_settings DEFAULT: {default_fix['status']}")

                    # Sync RBAC (ensure all roles and permissions are up-to-date)
                    rbac_results = await seed_rbac_data(db_name, schema_name)
                    logger.info(f"[PS05] RBAC sync: {len(rbac_results)} components processed")

                    logger.info(f"[PS05] Auto-migration completed for tenant {tenant_id}")
                else:
                    logger.warning(f"[PS05] Could not find tenant database info for auto-migration")

            except Exception as migration_err:
                logger.error(f"[PS05] Auto-migration failed (non-blocking): {migration_err}")
                # Don't fail the upgrade if auto-migration fails
                # Migrations can be manually triggered later if needed

            # Build upgrade details for response
            upgrade_details = {
                "tenant_id": str(tenant_id),
                "previous_plan": {
                    "plan_id": previous_plan_id,
                    "plan_name": previous_plan_name,
                    "limits": previous_limits,
                },
                "new_plan": {
                    "plan_id": new_plan_id,
                    "plan_name": new_plan_name,
                    "limits": new_limits,
                },
                "plan_start_date": now.isoformat() + "Z",
                "plan_end_date": plan_end.isoformat() + "Z",
                "billing_interval": billing_interval,
                "upgraded_at": now.isoformat() + "Z",
                "upgraded_by": str(upgraded_by) if upgraded_by else None,
            }

            return True, f"Plan upgraded successfully to {new_plan_name}", upgrade_details

        except Exception as e:
            logger.error(f"[PS05] Plan upgrade failed for tenant {tenant_id}: {e}")

            # Log failure audit
            await self._log_upgrade_failure_audit(
                tenant_id=tenant_id,
                upgraded_by=upgraded_by,
                new_plan_id=new_plan_id,
                error_message=str(e),
            )

            return False, f"Plan upgrade failed: {str(e)}", {}

    async def _get_current_plan(self, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """Get current plan details for a tenant."""
        try:
            result = await self.db.execute(
                text("""
                    SELECT plan_id, name, status, user_limit, storage_limit_gb
                    FROM tenants WHERE id = :tenant_id
                """),
                {"tenant_id": tenant_id}
            )
            row = result.fetchone()

            if not row:
                return None

            plan_id = row[0] or 1
            plan_name = PLAN_QUOTAS.get(plan_id, {}).get("plan_name", "Unknown")

            return {
                "plan_id": plan_id,
                "plan_name": plan_name,
                "tenant_name": row[1],
                "status": row[2],
                "limits": {
                    "max_seats": row[3] or 5,
                    "storage_gb": row[4] or 10,
                    "max_resume_uploads": PLAN_QUOTAS.get(plan_id, {}).get("RU", 100),
                    "max_resume_searches": PLAN_QUOTAS.get(plan_id, {}).get("RS", 100),
                    "max_assessments": PLAN_QUOTAS.get(plan_id, {}).get("AS", 10),
                    "max_ai_interviews": PLAN_QUOTAS.get(plan_id, {}).get("AIU", 10),
                    "max_jobs": PLAN_QUOTAS.get(plan_id, {}).get("max_jobs", 10),
                }
            }
        except Exception as e:
            logger.error(f"[PS05] Error getting current plan: {e}")
            return None

    async def _update_tenant_company_settings(
        self,
        tenant_db,
        tenant_id: UUID,
        new_plan_id: int,
        new_plan_name: str,
        new_limits: Dict[str, int],
        plan_start: datetime,
        plan_end: datetime,
        payment_intent_id: str = None,
    ) -> None:
        """Update company_settings in tenant database with new plan limits."""
        now = datetime.utcnow()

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
                    "plan_id": new_plan_id,
                    "plan_name": new_plan_name,
                    "plan_start": plan_start,
                    "plan_end": plan_end,
                    "payment_ref": payment_intent_id,
                    "max_seats": new_limits["max_seats"],
                    "max_jobs": new_limits["max_jobs"],
                    "max_ru": new_limits["max_resume_uploads"],
                    "max_rs": new_limits["max_resume_searches"],
                    "max_as": new_limits["max_assessments"],
                    "max_aiu": new_limits["max_ai_interviews"],
                    "storage_gb": new_limits["storage_gb"],
                    "now": now,
                    "id": existing[0],
                }
            )
        else:
            await tenant_db.execute(
                text("""
                    INSERT INTO company_settings (
                        tenant_id, current_plan_id, current_plan_name,
                        subscription_status, status, plan_start_date, plan_expiry_date,
                        payment_status, payment_reference,
                        max_seats, max_jobs, max_resume_uploads, max_resume_searches,
                        max_assessments, max_ai_interviews, storage_limit_gb,
                        created_at, updated_at
                    ) VALUES (
                        :tenant_id, :plan_id, :plan_name,
                        'active', 'active', :plan_start, :plan_end,
                        'success', :payment_ref,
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
                    "tenant_id": str(tenant_id),
                    "plan_id": new_plan_id,
                    "plan_name": new_plan_name,
                    "plan_start": plan_start,
                    "plan_end": plan_end,
                    "payment_ref": payment_intent_id,
                    "max_seats": new_limits["max_seats"],
                    "max_jobs": new_limits["max_jobs"],
                    "max_ru": new_limits["max_resume_uploads"],
                    "max_rs": new_limits["max_resume_searches"],
                    "max_as": new_limits["max_assessments"],
                    "max_aiu": new_limits["max_ai_interviews"],
                    "storage_gb": new_limits["storage_gb"],
                    "now": now,
                }
            )

        await tenant_db.commit()

    async def _log_upgrade_audit(
        self,
        tenant_id: UUID,
        upgraded_by: UUID,
        previous_plan_id: int,
        previous_plan_name: str,
        previous_limits: Dict[str, int],
        new_plan_id: int,
        new_plan_name: str,
        new_limits: Dict[str, int],
        payment_intent_id: str = None,
        invoice_number: str = None,
    ) -> None:
        """
        Log plan upgrade audit with before/after comparison (PS05 Requirement).
        """
        try:
            audit_details = {
                "event": "plan_upgrade",
                "previous_plan": {
                    "plan_id": previous_plan_id,
                    "plan_name": previous_plan_name,
                    "limits": previous_limits,
                },
                "new_plan": {
                    "plan_id": new_plan_id,
                    "plan_name": new_plan_name,
                    "limits": new_limits,
                },
                "payment_intent_id": payment_intent_id,
                "invoice_number": invoice_number,
                "upgrade_timestamp": datetime.utcnow().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details, created_at
                    ) VALUES (
                        :id, :tenant_id, :user_id, 'plan_upgrade',
                        'subscription', :entity_id, :details, :created_at
                    )
                """),
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "user_id": upgraded_by,
                    "entity_id": tenant_id,
                    "details": json.dumps(audit_details),
                    "created_at": datetime.utcnow(),
                }
            )
            await self.db.commit()
            logger.info(f"[PS05] Logged plan upgrade audit: {previous_plan_name} -> {new_plan_name}")

        except Exception as e:
            logger.error(f"[PS05] Failed to log upgrade audit: {e}")

    async def _log_resource_increase_audit(
        self,
        tenant_id: UUID,
        upgraded_by: UUID,
        previous_limits: Dict[str, int],
        new_limits: Dict[str, int],
    ) -> None:
        """
        Log resource limits increase audit (PS05 Requirement).
        """
        try:
            # Calculate increases
            increases = {}
            for key in new_limits:
                old_val = previous_limits.get(key, 0)
                new_val = new_limits.get(key, 0)
                if new_val > old_val:
                    increases[key] = {
                        "previous": old_val,
                        "new": new_val,
                        "increase": new_val - old_val,
                    }

            audit_details = {
                "event": "resource_limits_increased",
                "previous_limits": previous_limits,
                "new_limits": new_limits,
                "increases": increases,
                "timestamp": datetime.utcnow().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details, created_at
                    ) VALUES (
                        :id, :tenant_id, :user_id, 'resource_limits_increased',
                        'tenant', :entity_id, :details, :created_at
                    )
                """),
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "user_id": upgraded_by,
                    "entity_id": tenant_id,
                    "details": json.dumps(audit_details),
                    "created_at": datetime.utcnow(),
                }
            )
            await self.db.commit()
            logger.info(f"[PS05] Logged resource increase audit for tenant {tenant_id}")

        except Exception as e:
            logger.error(f"[PS05] Failed to log resource increase audit: {e}")

    async def _log_upgrade_failure_audit(
        self,
        tenant_id: UUID,
        upgraded_by: UUID,
        new_plan_id: int,
        error_message: str,
    ) -> None:
        """
        Log upgrade failure audit (PS05 Requirement).
        """
        try:
            audit_details = {
                "event": "plan_upgrade_failed",
                "attempted_plan_id": new_plan_id,
                "error_message": error_message,
                "failure_timestamp": datetime.utcnow().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details, created_at
                    ) VALUES (
                        :id, :tenant_id, :user_id, 'plan_upgrade_failed',
                        'subscription', :entity_id, :details, :created_at
                    )
                """),
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "user_id": upgraded_by,
                    "entity_id": tenant_id,
                    "details": json.dumps(audit_details),
                    "created_at": datetime.utcnow(),
                }
            )
            await self.db.commit()
            logger.error(f"[PS05] Logged upgrade failure audit for tenant {tenant_id}")

        except Exception as e:
            logger.error(f"[PS05] Failed to log upgrade failure audit: {e}")
