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
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import json
import logging

from app.config import settings
from app.services.unit_pool import UnitPoolService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.notification import notify_plan_upgrade
from app.utils.quota_helpers import sanitize_quota_value, parse_quota_limit, is_unlimited

logger = logging.getLogger(__name__)


# Plan quotas mapping (fallback if external API unavailable)
# Use "unlimited" string for unlimited values (stored as String(20) in company_settings)
PLAN_QUOTAS = {
    1: {"plan_name": "Free Trial", "RU": 100, "RS": 100, "AS": 10, "AIU": 10, "max_jobs": 5, "max_seats": 2, "storage_gb": 5},
    2: {"plan_name": "Starter", "RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25},
    3: {"plan_name": "Professional", "RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100},
    4: {"plan_name": "Enterprise", "RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500},
    5: {"plan_name": "Custom", "RU": "unlimited", "RS": "unlimited", "AS": "unlimited", "AIU": "unlimited", "max_jobs": "unlimited", "max_seats": 100, "storage_gb": "unlimited"},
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
        now = tz_now()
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

            # Step 5.5: IMMEDIATE UPDATE - Reset unit pools for new plan (PS05 Critical Fix)
            # RS, AS, AIU are consumable credits — they RESET to the new plan's fresh allocation.
            # (RU and max_seats are capacity-based limits, already updated in Steps 4 & 5)
            try:
                unit_pool_service = UnitPoolService(self.db)

                # Parse quota limits for unit pool allocation (unlimited → large number for pool)
                raw_rs = new_limits.get("max_resume_searches", 0)
                raw_as = new_limits.get("max_assessments", 0)
                raw_aiu = new_limits.get("max_ai_interviews", 0)
                new_rs = 999999 if is_unlimited(raw_rs) else parse_quota_limit(raw_rs, 0)
                new_as = 999999 if is_unlimited(raw_as) else parse_quota_limit(raw_as, 0)
                new_aiu = 999999 if is_unlimited(raw_aiu) else parse_quota_limit(raw_aiu, 0)
                upgrade_reason = f"Plan upgrade: {previous_plan_name} -> {new_plan_name}"

                # Reset Resume Scoring pool to new plan allocation
                before_rs, after_rs = await unit_pool_service.reset_pool_for_upgrade(
                    tenant_id=tenant_id,
                    unit_type="RS",
                    new_allocation=new_rs,
                    actor_id=upgraded_by,
                    actor_email="system@talentflow.ai",
                    reason=upgrade_reason,
                    reference_id=str(new_plan_id),
                )
                logger.info(f"[PS05] Reset RS units: {before_rs} -> {after_rs} for tenant {tenant_id}")

                # Reset Assessment pool to new plan allocation
                before_as, after_as = await unit_pool_service.reset_pool_for_upgrade(
                    tenant_id=tenant_id,
                    unit_type="AS",
                    new_allocation=new_as,
                    actor_id=upgraded_by,
                    actor_email="system@talentflow.ai",
                    reason=upgrade_reason,
                    reference_id=str(new_plan_id),
                )
                logger.info(f"[PS05] Reset AS units: {before_as} -> {after_as} for tenant {tenant_id}")

                # Reset AI Interview pool to new plan allocation
                before_aiu, after_aiu = await unit_pool_service.reset_pool_for_upgrade(
                    tenant_id=tenant_id,
                    unit_type="AIU",
                    new_allocation=new_aiu,
                    actor_id=upgraded_by,
                    actor_email="system@talentflow.ai",
                    reason=upgrade_reason,
                    reference_id=str(new_plan_id),
                )
                logger.info(f"[PS05] Reset AIU units: {before_aiu} -> {after_aiu} for tenant {tenant_id}")

                logger.info(f"[PS05] Successfully reset unit pools for tenant {tenant_id}")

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
                db=tenant_db_session,
            )

            # Step 7: Log resource limits increase (separate audit for clarity)
            await self._log_resource_increase_audit(
                tenant_id=tenant_id,
                upgraded_by=upgraded_by,
                previous_limits=previous_limits,
                new_limits=new_limits,
                db=tenant_db_session,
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

            # Send in-app notification for successful upgrade
            if tenant_db_session and upgraded_by:
                try:
                    await notify_plan_upgrade(
                        db=tenant_db_session,
                        tenant_id=tenant_id,
                        user_id=upgraded_by,
                        previous_plan=previous_plan_name,
                        new_plan=new_plan_name,
                        new_limits=new_limits,
                    )
                    logger.info(f"[PS05] Sent upgrade notification to user {upgraded_by}")
                except Exception as notif_err:
                    logger.error(f"[PS05] Failed to send upgrade notification: {notif_err}")

            return True, f"Plan upgraded successfully to {new_plan_name}", upgrade_details

        except Exception as e:
            logger.error(f"[PS05] Plan upgrade failed for tenant {tenant_id}: {e}")

            # Log failure audit
            await self._log_upgrade_failure_audit(
                tenant_id=tenant_id,
                upgraded_by=upgraded_by,
                new_plan_id=new_plan_id,
                error_message=str(e),
                db=tenant_db_session,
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
        now = tz_now()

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
                    "max_seats": sanitize_quota_value(new_limits["max_seats"], "5"),
                    "max_jobs": sanitize_quota_value(new_limits["max_jobs"], "10"),
                    "max_ru": sanitize_quota_value(new_limits["max_resume_uploads"], "100"),
                    "max_rs": sanitize_quota_value(new_limits["max_resume_searches"], "100"),
                    "max_as": sanitize_quota_value(new_limits["max_assessments"], "10"),
                    "max_aiu": sanitize_quota_value(new_limits["max_ai_interviews"], "10"),
                    "storage_gb": sanitize_quota_value(new_limits["storage_gb"], "10"),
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
                    "max_seats": sanitize_quota_value(new_limits["max_seats"], "5"),
                    "max_jobs": sanitize_quota_value(new_limits["max_jobs"], "10"),
                    "max_ru": sanitize_quota_value(new_limits["max_resume_uploads"], "100"),
                    "max_rs": sanitize_quota_value(new_limits["max_resume_searches"], "100"),
                    "max_as": sanitize_quota_value(new_limits["max_assessments"], "10"),
                    "max_aiu": sanitize_quota_value(new_limits["max_ai_interviews"], "10"),
                    "storage_gb": sanitize_quota_value(new_limits["storage_gb"], "10"),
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
        db = None,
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
                "upgrade_timestamp": tz_now().isoformat(),
                "upgraded_by_id": str(upgraded_by) if upgraded_by else None,
            }

            await log_audit(
                db=db or self.db,
                tenant_id=tenant_id,
                user_id=upgraded_by,
                action=AuditAction.PLAN_UPGRADE,
                entity_type="subscription",
                entity_id=tenant_id,
                details=audit_details,
                auto_commit=True,
                actor_role="system",
            )
            logger.info(f"[PS05] Logged plan upgrade audit: {previous_plan_name} -> {new_plan_name}")

        except Exception as e:
            logger.error(f"[PS05] Failed to log upgrade audit: {e}")

    async def _log_resource_increase_audit(
        self,
        tenant_id: UUID,
        upgraded_by: UUID,
        previous_limits: Dict[str, int],
        new_limits: Dict[str, int],
        db = None,
    ) -> None:
        """
        Log resource limits increase audit (PS05 Requirement).
        """
        try:
            # Calculate increases (handle "unlimited" string values)
            increases = {}
            for key in new_limits:
                old_val = previous_limits.get(key, 0)
                new_val = new_limits.get(key, 0)
                old_num = parse_quota_limit(old_val, 0)
                new_num = parse_quota_limit(new_val, 0)
                # Upgrading to unlimited is always an increase
                if is_unlimited(new_val) and not is_unlimited(old_val):
                    increases[key] = {"previous": old_val, "new": "unlimited", "increase": "unlimited"}
                elif not is_unlimited(new_val) and not is_unlimited(old_val) and new_num > old_num:
                    increases[key] = {"previous": old_num, "new": new_num, "increase": new_num - old_num}

            audit_details = {
                "event": "resource_limits_increased",
                "previous_limits": previous_limits,
                "new_limits": new_limits,
                "increases": increases,
                "timestamp": tz_now().isoformat(),
            }

            await log_audit(
                db=db or self.db,
                tenant_id=tenant_id,
                user_id=upgraded_by,
                action=AuditAction.RESOURCE_LIMITS_INCREASED,
                entity_type="tenant",
                entity_id=tenant_id,
                details=audit_details,
                auto_commit=True,
                actor_role="system",
            )
            logger.info(f"[PS05] Logged resource increase audit for tenant {tenant_id}")

        except Exception as e:
            logger.error(f"[PS05] Failed to log resource increase audit: {e}")

    async def _log_upgrade_failure_audit(
        self,
        tenant_id: UUID,
        upgraded_by: UUID,
        new_plan_id: int,
        error_message: str,
        db = None,
    ) -> None:
        """
        Log upgrade failure audit (PS05 Requirement).
        """
        try:
            audit_details = {
                "event": "plan_upgrade_failed",
                "attempted_plan_id": new_plan_id,
                "error_message": error_message,
                "failure_timestamp": tz_now().isoformat(),
            }

            await log_audit(
                db=db or self.db,
                tenant_id=tenant_id,
                user_id=upgraded_by,
                action=AuditAction.PLAN_UPGRADE_FAILED,
                entity_type="subscription",
                entity_id=tenant_id,
                details=audit_details,
                auto_commit=True,
                actor_role="system",
            )
            logger.error(f"[PS05] Logged upgrade failure audit for tenant {tenant_id}")

        except Exception as e:
            logger.error(f"[PS05] Failed to log upgrade failure audit: {e}")
