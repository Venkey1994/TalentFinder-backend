"""
Plan Downgrade Service (PS06)
Handles plan downgrades with read-only enforcement when usage exceeds new limits.

Key Features:
- Read-only mode enforcement when usage exceeds new plan limits
- Block uploads and feature usage while in read-only mode
- Automatic restoration when usage is reduced
- Notifications and audit logging
"""
from typing import Optional, Tuple, Dict, Any, List
from uuid import UUID, uuid4
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import json
import logging

from app.config import settings
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.notification import notify_plan_downgrade
from app.utils.quota_helpers import sanitize_quota_value, parse_quota_limit, is_unlimited

logger = logging.getLogger(__name__)


# Plan quotas mapping (same as plan_upgrade.py)
# Use "unlimited" string for unlimited values (stored as String(20) in company_settings)
PLAN_QUOTAS = {
    1: {"plan_name": "Free Trial", "RU": 100, "RS": 100, "AS": 10, "AIU": 10, "max_jobs": 5, "max_seats": 2, "storage_gb": 5},
    2: {"plan_name": "Starter", "RU": 500, "RS": 500, "AS": 50, "AIU": 25, "max_jobs": 25, "max_seats": 5, "storage_gb": 25},
    3: {"plan_name": "Professional", "RU": 2000, "RS": 2000, "AS": 200, "AIU": 100, "max_jobs": 100, "max_seats": 15, "storage_gb": 100},
    4: {"plan_name": "Enterprise", "RU": 10000, "RS": 10000, "AS": 1000, "AIU": 500, "max_jobs": 500, "max_seats": 50, "storage_gb": 500},
    5: {"plan_name": "Custom", "RU": "unlimited", "RS": "unlimited", "AS": "unlimited", "AIU": "unlimited", "max_jobs": "unlimited", "max_seats": 100, "storage_gb": "unlimited"},
}


class ReadOnlyModeException(Exception):
    """Exception raised when tenant is in read-only mode (PS06)"""
    def __init__(self, message: str, violations: Dict[str, Any] = None, action_attempted: str = None):
        self.message = message
        self.violations = violations or {}
        self.action_attempted = action_attempted
        super().__init__(self.message)


class PlanDowngradeService:
    """
    Service for handling plan downgrades with read-only enforcement (PS06).
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def downgrade_plan(
        self,
        tenant_id: UUID,
        new_plan_id: int,
        new_plan_quotas: Dict[str, Any],
        billing_interval: str = "ANNUAL",
        downgraded_by: UUID = None,
        tenant_db_session = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Execute plan downgrade with read-only enforcement (PS06 Requirement).

        Returns: (success, message, downgrade_details)
        """
        now = tz_now()
        downgrade_details = {}

        try:
            # Step 1: Get current plan details
            current_plan = await self._get_current_plan(tenant_id)
            if not current_plan:
                return False, "Tenant not found", {}

            previous_plan_id = current_plan.get("plan_id")
            previous_plan_name = current_plan.get("plan_name", "Unknown")
            previous_limits = current_plan.get("limits", {})

            new_plan_name = new_plan_quotas.get("plan_name", PLAN_QUOTAS.get(new_plan_id, {}).get("plan_name", "Unknown"))

            # Step 2: Calculate new limits
            new_limits = {
                "max_seats": new_plan_quotas.get("max_seats", PLAN_QUOTAS.get(new_plan_id, {}).get("max_seats", 5)),
                "storage_gb": new_plan_quotas.get("storage_gb", PLAN_QUOTAS.get(new_plan_id, {}).get("storage_gb", 10)),
                "max_resume_uploads": new_plan_quotas.get("RU", PLAN_QUOTAS.get(new_plan_id, {}).get("RU", 100)),
                "max_resume_searches": new_plan_quotas.get("RS", PLAN_QUOTAS.get(new_plan_id, {}).get("RS", 100)),
                "max_assessments": new_plan_quotas.get("AS", PLAN_QUOTAS.get(new_plan_id, {}).get("AS", 10)),
                "max_ai_interviews": new_plan_quotas.get("AIU", PLAN_QUOTAS.get(new_plan_id, {}).get("AIU", 10)),
                "max_jobs": new_plan_quotas.get("max_jobs", PLAN_QUOTAS.get(new_plan_id, {}).get("max_jobs", 10)),
            }

            # Step 3: Get current usage from tenant database
            current_usage = {}
            if tenant_db_session:
                current_usage = await self._get_current_usage(tenant_db_session)
            else:
                # Estimate from landlord if no tenant session
                current_usage = await self._estimate_usage_from_landlord(tenant_id)

            # Step 4: Check for usage violations
            violations = self._check_usage_violations(current_usage, new_limits)
            read_only_required = len(violations) > 0

            # Calculate plan end date
            if billing_interval == "ANNUAL":
                plan_end = now + timedelta(days=365)
            else:
                plan_end = now + timedelta(days=30)

            # Step 5: Update landlord tenant table
            await self.db.execute(
                text("""
                    UPDATE tenants SET
                        plan_id = :plan_id,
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
            logger.info(f"[PS06] Updated tenant {tenant_id} to plan {new_plan_id}")

            # Step 6: Update tenant database with new limits and read-only mode
            if tenant_db_session:
                await self._update_tenant_company_settings_downgrade(
                    tenant_db=tenant_db_session,
                    tenant_id=tenant_id,
                    new_plan_id=new_plan_id,
                    new_plan_name=new_plan_name,
                    new_limits=new_limits,
                    plan_start=now,
                    plan_end=plan_end,
                    read_only_required=read_only_required,
                    violations=violations,
                    current_usage=current_usage,
                )

            # Step 7: Log downgrade audit
            await self._log_downgrade_audit(
                tenant_id=tenant_id,
                downgraded_by=downgraded_by,
                previous_plan_id=previous_plan_id,
                previous_plan_name=previous_plan_name,
                previous_limits=previous_limits,
                new_plan_id=new_plan_id,
                new_plan_name=new_plan_name,
                new_limits=new_limits,
                read_only_enforced=read_only_required,
                violations=violations,
                db=tenant_db_session,
            )

            # Step 8: If read-only mode enforced, log it separately
            if read_only_required:
                await self._log_read_only_enabled_audit(
                    tenant_id=tenant_id,
                    downgraded_by=downgraded_by,
                    violations=violations,
                    current_usage=current_usage,
                    new_limits=new_limits,
                    db=tenant_db_session,
                )

            # Step 9: Trigger auto-migration for plan change (apply schema updates, RBAC sync)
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

                    logger.info(f"[PS06] Triggering auto-migration for tenant {tenant_id} after downgrade")

                    # Run Alembic migrations (granular permissions, etc.)
                    alembic_result = await run_alembic_migrations_for_tenant(db_name, schema_name)
                    logger.info(f"[PS06] Alembic migrations: {alembic_result['status']}")

                    # Fix company_settings DEFAULT if needed
                    default_fix = await fix_company_settings_default_for_tenant(
                        database_name=db_name,
                        schema_name=schema_name or "public",
                        isolation_type=isolation_type
                    )
                    logger.info(f"[PS06] company_settings DEFAULT: {default_fix['status']}")

                    # Sync RBAC (ensure all roles and permissions are up-to-date)
                    rbac_results = await seed_rbac_data(db_name, schema_name)
                    logger.info(f"[PS06] RBAC sync: {len(rbac_results)} components processed")

                    logger.info(f"[PS06] Auto-migration completed for tenant {tenant_id}")
                else:
                    logger.warning(f"[PS06] Could not find tenant database info for auto-migration")

            except Exception as migration_err:
                logger.error(f"[PS06] Auto-migration failed (non-blocking): {migration_err}")
                # Don't fail the downgrade if auto-migration fails
                # Migrations can be manually triggered later if needed

            # Build downgrade details
            downgrade_details = {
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
                "downgraded_at": now.isoformat() + "Z",
                "downgraded_by": str(downgraded_by) if downgraded_by else None,
                "read_only_mode": read_only_required,
                "usage_violations": violations,
                "current_usage": current_usage,
            }

            message = f"Plan downgraded to {new_plan_name}"
            if read_only_required:
                message += f". READ-ONLY MODE ENFORCED due to {len(violations)} usage violation(s). Please reduce usage to restore full access."

            # Send in-app notification for downgrade
            if tenant_db_session and downgraded_by:
                try:
                    await notify_plan_downgrade(
                        db=tenant_db_session,
                        tenant_id=tenant_id,
                        user_id=downgraded_by,
                        previous_plan=previous_plan_name,
                        new_plan=new_plan_name,
                        read_only_mode=read_only_required,
                    )
                    logger.info(f"[PS06] Sent downgrade notification to user {downgraded_by}")
                except Exception as notif_err:
                    logger.error(f"[PS06] Failed to send downgrade notification: {notif_err}")

            return True, message, downgrade_details

        except Exception as e:
            logger.error(f"[PS06] Plan downgrade failed for tenant {tenant_id}: {e}")
            return False, f"Plan downgrade failed: {str(e)}", {}

    async def check_compliance(
        self,
        tenant_id: UUID,
        tenant_db_session = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        """
        Check if tenant is compliant with current plan limits.
        Returns (is_compliant, compliance_details).
        """
        try:
            # Get current limits from tenant database
            limits = {}
            current_usage = {}
            is_read_only = False

            if tenant_db_session:
                result = await tenant_db_session.execute(
                    text("""
                        SELECT max_resume_uploads, max_seats, max_jobs, storage_limit_gb,
                               current_resume_count, current_seat_count, current_job_count, current_storage_used_gb,
                               is_read_only
                        FROM company_settings LIMIT 1
                    """)
                )
                row = result.fetchone()
                if row:
                    limits = {
                        "max_resume_uploads": parse_quota_limit(row[0], 100),
                        "max_seats": parse_quota_limit(row[1], 5),
                        "max_jobs": parse_quota_limit(row[2], 10),
                        "storage_gb": parse_quota_limit(row[3], 10),
                    }
                    current_usage = {
                        "resume_count": row[4] or 0,
                        "seat_count": row[5] or 0,
                        "job_count": row[6] or 0,
                        "storage_used_gb": float(row[7] or 0),
                    }
                    is_read_only = row[8] == "true"

            # Check violations
            violations = self._check_usage_violations(current_usage, limits)
            is_compliant = len(violations) == 0

            return is_compliant, {
                "is_compliant": is_compliant,
                "is_read_only": is_read_only,
                "current_usage": current_usage,
                "limits": limits,
                "violations": violations,
            }

        except Exception as e:
            logger.error(f"[PS06] Compliance check failed: {e}")
            return False, {"error": str(e)}

    async def restore_full_access(
        self,
        tenant_id: UUID,
        tenant_db_session = None,
        restored_by: UUID = None,
    ) -> Tuple[bool, str]:
        """
        Restore full access after tenant reduces usage to comply with limits.
        Called automatically or manually after compliance is verified.
        """
        try:
            # Verify compliance first
            is_compliant, details = await self.check_compliance(tenant_id, tenant_db_session)

            if not is_compliant:
                return False, f"Cannot restore access. Usage violations: {details.get('violations')}"

            # Update company_settings to disable read-only mode
            if tenant_db_session:
                # First get the company_settings ID
                cs_result = await tenant_db_session.execute(
                    text("SELECT id FROM company_settings LIMIT 1")
                )
                cs_row = cs_result.fetchone()

                if cs_row:
                    await tenant_db_session.execute(
                        text("""
                            UPDATE company_settings SET
                                is_read_only = 'false',
                                read_only_reason = NULL,
                                read_only_since = NULL,
                                read_only_violations = NULL,
                                updated_at = :now
                            WHERE id = :cs_id
                        """),
                        {"now": tz_now(), "cs_id": cs_row[0]}
                    )
                    await tenant_db_session.commit()

            # Log compliance restored audit
            await self._log_compliance_restored_audit(
                tenant_id=tenant_id,
                restored_by=restored_by,
                db=tenant_db_session,
            )

            logger.info(f"[PS06] Full access restored for tenant {tenant_id}")
            return True, "Full access restored. Your account is no longer in read-only mode."

        except Exception as e:
            logger.error(f"[PS06] Failed to restore access: {e}")
            return False, f"Failed to restore access: {str(e)}"

    async def check_and_block_action(
        self,
        tenant_db_session,
        action_type: str,
        user_id: UUID = None,
    ) -> Tuple[bool, Optional[str], Optional[Dict]]:
        """
        Check if an action should be blocked due to read-only mode.
        Returns (is_blocked, reason, violations).
        """
        try:
            result = await tenant_db_session.execute(
                text("""
                    SELECT is_read_only, read_only_reason, read_only_violations
                    FROM company_settings LIMIT 1
                """)
            )
            row = result.fetchone()

            if not row:
                return False, None, None

            is_read_only = row[0] == "true"
            read_only_reason = row[1]
            violations = row[2] if row[2] else {}

            if is_read_only:
                return True, read_only_reason, violations

            return False, None, None

        except Exception as e:
            logger.error(f"[PS06] Error checking read-only status: {e}")
            return False, None, None

    def _check_usage_violations(
        self,
        current_usage: Dict[str, Any],
        new_limits: Dict[str, Any],
    ) -> Dict[str, Dict[str, Any]]:
        """
        Check if current usage exceeds new plan limits.
        Returns dict of violations.
        """
        violations = {}

        # Check resume count (parse limits that may be "unlimited" strings)
        resume_count = current_usage.get("resume_count", 0)
        max_resumes = parse_quota_limit(new_limits.get("max_resume_uploads", 100), 100)
        if max_resumes != -1 and resume_count > max_resumes:
            violations["resumes"] = {
                "current": resume_count,
                "limit": max_resumes,
                "excess": resume_count - max_resumes,
                "action_required": f"Delete {resume_count - max_resumes} resume(s) to comply with the new plan limit.",
            }

        # Check seat count
        seat_count = current_usage.get("seat_count", 0)
        max_seats = parse_quota_limit(new_limits.get("max_seats", 5), 5)
        if max_seats != -1 and seat_count > max_seats:
            violations["seats"] = {
                "current": seat_count,
                "limit": max_seats,
                "excess": seat_count - max_seats,
                "action_required": f"Remove {seat_count - max_seats} user(s) to comply with the new plan limit.",
            }

        # Check job count
        job_count = current_usage.get("job_count", 0)
        max_jobs = parse_quota_limit(new_limits.get("max_jobs", 10), 10)
        if max_jobs != -1 and job_count > max_jobs:
            violations["jobs"] = {
                "current": job_count,
                "limit": max_jobs,
                "excess": job_count - max_jobs,
                "action_required": f"Archive or delete {job_count - max_jobs} job posting(s) to comply with the new plan limit.",
            }

        # Check storage
        storage_used = current_usage.get("storage_used_gb", 0)
        storage_limit = parse_quota_limit(new_limits.get("storage_gb", 10), 10)
        if storage_limit != -1 and storage_used > storage_limit:
            violations["storage"] = {
                "current": storage_used,
                "limit": storage_limit,
                "excess": round(storage_used - storage_limit, 2),
                "action_required": f"Free up {round(storage_used - storage_limit, 2)} GB of storage to comply with the new plan limit.",
            }

        return violations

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
                    "max_jobs": PLAN_QUOTAS.get(plan_id, {}).get("max_jobs", 10),
                }
            }
        except Exception as e:
            logger.error(f"[PS06] Error getting current plan: {e}")
            return None

    async def _get_current_usage(self, tenant_db) -> Dict[str, Any]:
        """Get current usage from tenant database."""
        usage = {
            "resume_count": 0,
            "seat_count": 0,
            "job_count": 0,
            "storage_used_gb": 0,
        }

        try:
            # Count resumes
            result = await tenant_db.execute(text("SELECT COUNT(*) FROM resumes WHERE is_active = TRUE"))
            row = result.fetchone()
            usage["resume_count"] = row[0] if row else 0

            # Count active users
            result = await tenant_db.execute(text("SELECT COUNT(*) FROM users WHERE is_active = TRUE"))
            row = result.fetchone()
            usage["seat_count"] = row[0] if row else 0

            # Count job descriptions
            result = await tenant_db.execute(text("SELECT COUNT(*) FROM job_descriptions WHERE status != 'archived'"))
            row = result.fetchone()
            usage["job_count"] = row[0] if row else 0

            # Calculate storage (sum of file sizes from resumes)
            result = await tenant_db.execute(text("SELECT COALESCE(SUM(file_size), 0) FROM resumes"))
            row = result.fetchone()
            storage_bytes = row[0] if row else 0
            usage["storage_used_gb"] = round(storage_bytes / (1024 * 1024 * 1024), 2)

        except Exception as e:
            logger.error(f"[PS06] Error getting current usage: {e}")

        return usage

    async def _estimate_usage_from_landlord(self, tenant_id: UUID) -> Dict[str, Any]:
        """Estimate usage from landlord database (fallback)."""
        return {
            "resume_count": 0,
            "seat_count": 1,
            "job_count": 0,
            "storage_used_gb": 0,
        }

    async def _update_tenant_company_settings_downgrade(
        self,
        tenant_db,
        tenant_id: UUID,
        new_plan_id: int,
        new_plan_name: str,
        new_limits: Dict[str, int],
        plan_start: datetime,
        plan_end: datetime,
        read_only_required: bool,
        violations: Dict[str, Any],
        current_usage: Dict[str, Any],
    ) -> None:
        """Update company_settings with new limits and read-only status."""
        now = tz_now()

        # Build read-only reason message
        read_only_reason = None
        if read_only_required:
            violation_msgs = []
            for key, val in violations.items():
                violation_msgs.append(f"{key}: {val['current']}/{val['limit']} ({val['action_required']})")
            read_only_reason = "Usage exceeds new plan limits. " + " | ".join(violation_msgs)

        result = await tenant_db.execute(text("SELECT id FROM company_settings LIMIT 1"))
        existing = result.fetchone()

        if existing:
            await tenant_db.execute(
                text("""
                    UPDATE company_settings SET
                        current_plan_id = :plan_id,
                        current_plan_name = :plan_name,
                        plan_start_date = :plan_start,
                        plan_expiry_date = :plan_end,
                        max_seats = :max_seats,
                        max_jobs = :max_jobs,
                        max_resume_uploads = :max_ru,
                        max_resume_searches = :max_rs,
                        max_assessments = :max_as,
                        max_ai_interviews = :max_aiu,
                        storage_limit_gb = :storage_gb,
                        is_read_only = :is_read_only,
                        read_only_reason = :read_only_reason,
                        read_only_since = :read_only_since,
                        read_only_violations = :violations,
                        current_resume_count = :resume_count,
                        current_seat_count = :seat_count,
                        current_job_count = :job_count,
                        current_storage_used_gb = :storage_used,
                        updated_at = :now
                    WHERE id = :id
                """),
                {
                    "plan_id": new_plan_id,
                    "plan_name": new_plan_name,
                    "plan_start": plan_start,
                    "plan_end": plan_end,
                    "max_seats": sanitize_quota_value(new_limits["max_seats"], "5"),
                    "max_jobs": sanitize_quota_value(new_limits["max_jobs"], "10"),
                    "max_ru": sanitize_quota_value(new_limits["max_resume_uploads"], "100"),
                    "max_rs": sanitize_quota_value(new_limits["max_resume_searches"], "100"),
                    "max_as": sanitize_quota_value(new_limits["max_assessments"], "10"),
                    "max_aiu": sanitize_quota_value(new_limits["max_ai_interviews"], "10"),
                    "storage_gb": sanitize_quota_value(new_limits["storage_gb"], "10"),
                    "is_read_only": "true" if read_only_required else "false",
                    "read_only_reason": read_only_reason,
                    "read_only_since": now if read_only_required else None,
                    "violations": json.dumps(violations) if violations else None,
                    "resume_count": current_usage.get("resume_count", 0),
                    "seat_count": current_usage.get("seat_count", 0),
                    "job_count": current_usage.get("job_count", 0),
                    "storage_used": current_usage.get("storage_used_gb", 0),
                    "now": now,
                    "id": existing[0],
                }
            )
        await tenant_db.commit()

    async def _log_downgrade_audit(
        self,
        tenant_id: UUID,
        downgraded_by: UUID,
        previous_plan_id: int,
        previous_plan_name: str,
        previous_limits: Dict[str, int],
        new_plan_id: int,
        new_plan_name: str,
        new_limits: Dict[str, int],
        read_only_enforced: bool,
        violations: Dict[str, Any],
        db = None,
    ) -> None:
        """Log plan downgrade audit."""
        try:
            audit_details = {
                "event": "plan_downgrade",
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
                "read_only_enforced": read_only_enforced,
                "violations": violations,
                "downgrade_timestamp": tz_now().isoformat(),
                "downgraded_by_id": str(downgraded_by) if downgraded_by else None,
            }

            await log_audit(
                db=db or self.db,
                tenant_id=tenant_id,
                user_id=downgraded_by,
                action=AuditAction.PLAN_DOWNGRADE,
                entity_type="subscription",
                entity_id=tenant_id,
                details=audit_details,
                auto_commit=True,
                actor_role="system",
            )
            logger.info(f"[PS06] Logged plan downgrade audit: {previous_plan_name} -> {new_plan_name}")

        except Exception as e:
            logger.error(f"[PS06] Failed to log downgrade audit: {e}")

    async def _log_read_only_enabled_audit(
        self,
        tenant_id: UUID,
        downgraded_by: UUID,
        violations: Dict[str, Any],
        current_usage: Dict[str, Any],
        new_limits: Dict[str, int],
        db = None,
    ) -> None:
        """Log read-only mode enabled audit."""
        try:
            audit_details = {
                "event": "read_only_mode_enabled",
                "reason": "Usage exceeds downgraded plan limits",
                "violations": violations,
                "current_usage": current_usage,
                "new_limits": new_limits,
                "timestamp": tz_now().isoformat(),
            }

            await log_audit(
                db=db or self.db,
                tenant_id=tenant_id,
                user_id=downgraded_by,
                action=AuditAction.READ_ONLY_MODE_ENABLED,
                entity_type="tenant",
                entity_id=tenant_id,
                details=audit_details,
                auto_commit=True,
                actor_role="system",
            )
            logger.warning(f"[PS06] Read-only mode enabled for tenant {tenant_id}")

        except Exception as e:
            logger.error(f"[PS06] Failed to log read-only audit: {e}")

    async def _log_compliance_restored_audit(
        self,
        tenant_id: UUID,
        restored_by: UUID = None,
        db = None,
    ) -> None:
        """Log compliance restored audit."""
        try:
            audit_details = {
                "event": "compliance_restored",
                "message": "Usage is now within plan limits. Read-only mode disabled.",
                "timestamp": tz_now().isoformat(),
                "restored_by_id": str(restored_by) if restored_by else None,
            }

            await log_audit(
                db=db or self.db,
                tenant_id=tenant_id,
                user_id=restored_by,
                action=AuditAction.COMPLIANCE_RESTORED,
                entity_type="tenant",
                entity_id=tenant_id,
                details=audit_details,
                auto_commit=True,
                actor_role="system",
            )
            logger.info(f"[PS06] Compliance restored for tenant {tenant_id}")

        except Exception as e:
            logger.error(f"[PS06] Failed to log compliance restored audit: {e}")


async def log_blocked_action_audit(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    action_attempted: str,
    violations: Dict[str, Any],
    new_limits: Dict[str, int] = None,
) -> None:
    """
    Log blocked action due to read-only mode (PS06 Requirement).
    All blocked actions are captured for audit purposes.
    """
    try:
        audit_details = {
            "event": "action_blocked_read_only",
            "action_attempted": action_attempted,
            "violations": violations,
            "new_limits": new_limits,
            "blocked_at": tz_now().isoformat(),
            "reason": "Account is in read-only mode due to usage exceeding plan limits.",
        }

        await log_audit(
            db=db,
            tenant_id=tenant_id,
            user_id=user_id,
            action=AuditAction.ACTION_BLOCKED_READ_ONLY,
            entity_type="tenant",
            entity_id=tenant_id,
            details=audit_details,
            auto_commit=True,
            actor_role="system",
        )
        logger.warning(f"[PS06] Blocked action logged: tenant={tenant_id}, action={action_attempted}")

    except Exception as e:
        logger.error(f"[PS06] Failed to log blocked action audit: {e}")
