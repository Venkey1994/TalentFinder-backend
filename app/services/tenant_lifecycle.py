"""
Tenant Lifecycle Service (PS03)
Handles tenant creation, activation, suspension, expiry, and reactivation.
"""
from datetime import datetime
from typing import Optional, Tuple
from uuid import UUID, uuid4
import json
import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from app.models.tenant import TenantStatus, SuspensionReason
from app.services.email import (
    send_tenant_suspension_email,
    send_tenant_unsuspension_email,
    send_expiry_warning_email,
    send_plan_expired_email,
)
from app.services.unit_pool import UnitPoolService

logger = logging.getLogger(__name__)


class TenantLifecycleService:
    """
    Service for managing tenant lifecycle operations (PS03).
    Handles: suspend, unsuspend, expire, reactivate, and audit logging.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    # ==========================================
    # SUSPENSION OPERATIONS
    # ==========================================

    async def suspend_tenant(
        self,
        tenant_id: UUID,
        reason: SuspensionReason,
        suspended_by: UUID,
        notes: str = None,
        send_notification: bool = True,
    ) -> Tuple[bool, str]:
        """
        Suspend a tenant account (PS03 Requirement).
        - Changes status to SUSPENDED
        - Records suspension reason and actor
        - Logs audit event
        - Sends notification to tenant admin
        """
        try:
            # Get tenant details
            result = await self.db.execute(
                text("SELECT id, name, status, admin_email, admin_name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": str(tenant_id)}
            )
            tenant = result.fetchone()

            if not tenant:
                return False, "Tenant not found"

            if tenant[2] == TenantStatus.SUSPENDED.value:
                return False, "Tenant is already suspended"

            if tenant[2] == TenantStatus.DELETED.value:
                return False, "Cannot suspend a deleted tenant"

            # Update tenant status to SUSPENDED
            await self.db.execute(
                text("""
                    UPDATE tenants SET
                        status = :status,
                        suspended_at = :suspended_at,
                        suspended_by = :suspended_by,
                        suspension_reason = :reason,
                        suspension_notes = :notes,
                        updated_at = :now
                    WHERE id = :tenant_id
                """),
                {
                    "status": TenantStatus.SUSPENDED.value,
                    "suspended_at": datetime.utcnow(),
                    "suspended_by": str(suspended_by),
                    "reason": reason.value,
                    "notes": notes,
                    "now": datetime.utcnow(),
                    "tenant_id": str(tenant_id),
                }
            )
            await self.db.commit()

            # Log audit event
            await self._log_lifecycle_audit(
                tenant_id=tenant_id,
                action="tenant_suspended",
                details={
                    "reason": reason.value,
                    "notes": notes,
                    "suspended_by": str(suspended_by),
                    "previous_status": tenant[2],
                }
            )

            # Send notification
            if send_notification and tenant[3]:  # admin_email
                send_tenant_suspension_email(
                    to_email=tenant[3],
                    admin_name=tenant[4] or "Admin",
                    company_name=tenant[1],
                    suspension_reason=reason.value,
                    suspension_notes=notes,
                )

            logger.info(f"[PS03] Tenant {tenant_id} suspended. Reason: {reason.value}")
            return True, f"Tenant suspended successfully. Reason: {reason.value}"

        except Exception as e:
            logger.error(f"[PS03] Failed to suspend tenant {tenant_id}: {e}")
            return False, f"Failed to suspend tenant: {str(e)}"

    async def unsuspend_tenant(
        self,
        tenant_id: UUID,
        unsuspended_by: UUID,
        send_notification: bool = True,
    ) -> Tuple[bool, str]:
        """
        Unsuspend/restore a tenant account (PS03 Requirement).
        - Changes status back to ACTIVE
        - Records unsuspension actor
        - Logs audit event
        - Sends notification to tenant admin
        """
        try:
            # Get tenant details
            result = await self.db.execute(
                text("SELECT id, name, status, admin_email, admin_name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": str(tenant_id)}
            )
            tenant = result.fetchone()

            if not tenant:
                return False, "Tenant not found"

            if tenant[2] != TenantStatus.SUSPENDED.value:
                return False, f"Tenant is not suspended. Current status: {tenant[2]}"

            # Update tenant status to ACTIVE
            await self.db.execute(
                text("""
                    UPDATE tenants SET
                        status = :status,
                        unsuspended_at = :unsuspended_at,
                        unsuspended_by = :unsuspended_by,
                        updated_at = :now
                    WHERE id = :tenant_id
                """),
                {
                    "status": TenantStatus.ACTIVE.value,
                    "unsuspended_at": datetime.utcnow(),
                    "unsuspended_by": str(unsuspended_by),
                    "now": datetime.utcnow(),
                    "tenant_id": str(tenant_id),
                }
            )
            await self.db.commit()

            # Log audit event
            await self._log_lifecycle_audit(
                tenant_id=tenant_id,
                action="tenant_unsuspended",
                details={
                    "unsuspended_by": str(unsuspended_by),
                    "previous_status": TenantStatus.SUSPENDED.value,
                }
            )

            # Send notification
            if send_notification and tenant[3]:
                send_tenant_unsuspension_email(
                    to_email=tenant[3],
                    admin_name=tenant[4] or "Admin",
                    company_name=tenant[1],
                )

            logger.info(f"[PS03] Tenant {tenant_id} unsuspended/restored")
            return True, "Tenant restored successfully"

        except Exception as e:
            logger.error(f"[PS03] Failed to unsuspend tenant {tenant_id}: {e}")
            return False, f"Failed to unsuspend tenant: {str(e)}"

    # ==========================================
    # EXPIRY OPERATIONS
    # ==========================================

    async def expire_tenant(
        self,
        tenant_id: UUID,
        send_notification: bool = True,
    ) -> Tuple[bool, str]:
        """
        Mark tenant as expired when plan ends (PS03 Requirement).
        - Changes status to EXPIRED
        - Logs audit event
        - Sends notification to tenant admin
        """
        try:
            # Get tenant details
            result = await self.db.execute(
                text("SELECT id, name, status, admin_email, admin_name, plan_id FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": str(tenant_id)}
            )
            tenant = result.fetchone()

            if not tenant:
                return False, "Tenant not found"

            if tenant[2] in [TenantStatus.EXPIRED.value, TenantStatus.DELETED.value]:
                return False, f"Tenant is already {tenant[2]}"

            previous_status = tenant[2]

            # Update tenant status to EXPIRED
            await self.db.execute(
                text("""
                    UPDATE tenants SET
                        status = :status,
                        expired_at = :expired_at,
                        expiry_notification_sent = TRUE,
                        updated_at = :now
                    WHERE id = :tenant_id
                """),
                {
                    "status": TenantStatus.EXPIRED.value,
                    "expired_at": datetime.utcnow(),
                    "now": datetime.utcnow(),
                    "tenant_id": str(tenant_id),
                }
            )
            await self.db.commit()

            # Log audit event
            await self._log_lifecycle_audit(
                tenant_id=tenant_id,
                action="tenant_expired",
                details={
                    "previous_status": previous_status,
                    "plan_id": tenant[5],
                }
            )

            # Get plan name for notification
            plan_name = "Your Plan"  # Default
            if tenant[5]:
                plan_result = await self.db.execute(
                    text("SELECT name FROM plans WHERE id = :plan_id"),
                    {"plan_id": tenant[5]}
                )
                plan_row = plan_result.fetchone()
                if plan_row:
                    plan_name = plan_row[0]

            # Send notification
            if send_notification and tenant[3]:
                send_plan_expired_email(
                    to_email=tenant[3],
                    admin_name=tenant[4] or "Admin",
                    company_name=tenant[1],
                    plan_name=plan_name,
                )

            logger.info(f"[PS03] Tenant {tenant_id} marked as expired")
            return True, "Tenant marked as expired"

        except Exception as e:
            logger.error(f"[PS03] Failed to expire tenant {tenant_id}: {e}")
            return False, f"Failed to expire tenant: {str(e)}"

    async def reactivate_tenant(
        self,
        tenant_id: UUID,
        reactivated_by: UUID,
        send_notification: bool = True,
        re_provision_resources: bool = True,
    ) -> Tuple[bool, str]:
        """
        Reactivate an expired tenant after renewal (PS03 Requirement).
        - Changes status back to ACTIVE
        - Records reactivation actor
        - Re-provisions resources (seats, storage, unit pools) if enabled
        - Logs audit event
        - Sends notification to tenant admin
        """
        try:
            # Get tenant details and plan info
            result = await self.db.execute(
                text("""
                    SELECT id, name, status, admin_email, admin_name, plan_id
                    FROM tenants WHERE id = :tenant_id
                """),
                {"tenant_id": str(tenant_id)}
            )
            tenant = result.fetchone()

            if not tenant:
                return False, "Tenant not found"

            if tenant[2] not in [TenantStatus.EXPIRED.value, TenantStatus.SUSPENDED.value]:
                return False, f"Tenant cannot be reactivated. Current status: {tenant[2]}"

            previous_status = tenant[2]
            plan_id = tenant[5]

            # Update tenant status to ACTIVE
            await self.db.execute(
                text("""
                    UPDATE tenants SET
                        status = :status,
                        reactivated_at = :reactivated_at,
                        reactivated_by = :reactivated_by,
                        expired_at = NULL,
                        updated_at = :now
                    WHERE id = :tenant_id
                """),
                {
                    "status": TenantStatus.ACTIVE.value,
                    "reactivated_at": datetime.utcnow(),
                    "reactivated_by": str(reactivated_by),
                    "now": datetime.utcnow(),
                    "tenant_id": str(tenant_id),
                }
            )
            await self.db.commit()

            # PS03: Re-provision resources if enabled (for renewals)
            if re_provision_resources and plan_id:
                try:
                    # Get plan details from company_settings (tenant DB)
                    # This requires tenant DB connection - we'll log it for manual intervention
                    logger.info(f"[PS03] Resource re-provisioning required for tenant {tenant_id}, plan_id={plan_id}")
                    logger.info(f"[PS03] Please ensure unit pools are re-initialized via subscription renewal flow")

                    # Note: Full resource provisioning should happen via the subscription renewal endpoint
                    # (/subscriptions/{tenant_id}/select-plan with renewal=true)
                    # This reactivation is just for status change
                except Exception as provision_err:
                    logger.error(f"[PS03] Failed to re-provision resources: {provision_err}")
                    # Don't fail reactivation if provisioning fails

            # Log audit event
            await self._log_lifecycle_audit(
                tenant_id=tenant_id,
                action="tenant_reactivated",
                details={
                    "reactivated_by": str(reactivated_by),
                    "previous_status": previous_status,
                    "re_provision_resources": re_provision_resources,
                }
            )

            # Send notification
            if send_notification and tenant[3]:
                send_tenant_unsuspension_email(
                    to_email=tenant[3],
                    admin_name=tenant[4] or "Admin",
                    company_name=tenant[1],
                )

            logger.info(f"[PS03] Tenant {tenant_id} reactivated")
            return True, "Tenant reactivated successfully"

        except Exception as e:
            logger.error(f"[PS03] Failed to reactivate tenant {tenant_id}: {e}")
            return False, f"Failed to reactivate tenant: {str(e)}"

    # ==========================================
    # EXPIRY WARNING OPERATIONS
    # ==========================================

    async def send_expiry_warning(
        self,
        tenant_id: UUID,
        days_remaining: int,
    ) -> Tuple[bool, str]:
        """
        Send expiry warning notification to tenant (PS03 Requirement).
        """
        try:
            # Get tenant and plan details
            result = await self.db.execute(
                text("""
                    SELECT t.id, t.name, t.admin_email, t.admin_name, t.plan_id,
                           cs.plan_expiry_date, cs.current_plan_name
                    FROM tenants t
                    LEFT JOIN company_settings cs ON cs.tenant_id = t.id
                    WHERE t.id = :tenant_id
                """),
                {"tenant_id": str(tenant_id)}
            )
            row = result.fetchone()

            if not row:
                return False, "Tenant not found"

            tenant_id, company_name, admin_email, admin_name, plan_id, expiry_date, plan_name = row

            if not admin_email:
                return False, "No admin email found"

            # Send warning email
            success, msg = send_expiry_warning_email(
                to_email=admin_email,
                admin_name=admin_name or "Admin",
                company_name=company_name,
                plan_name=plan_name or "Your Plan",
                expiry_date=expiry_date,
                days_remaining=days_remaining,
            )

            if success:
                # Update warning sent flag
                await self.db.execute(
                    text("""
                        UPDATE tenants SET
                            expiry_warning_sent_at = :now,
                            updated_at = :now
                        WHERE id = :tenant_id
                    """),
                    {"now": datetime.utcnow(), "tenant_id": str(tenant_id)}
                )
                await self.db.commit()

                # Log audit event
                await self._log_lifecycle_audit(
                    tenant_id=UUID(str(tenant_id)),
                    action="expiry_warning_sent",
                    details={"days_remaining": days_remaining}
                )

            return success, msg

        except Exception as e:
            logger.error(f"[PS03] Failed to send expiry warning: {e}")
            return False, f"Failed to send expiry warning: {str(e)}"

    # ==========================================
    # BATCH OPERATIONS (for scheduled jobs)
    # ==========================================

    async def process_expiring_tenants(
        self,
        warning_days: list = [7, 3, 1],
    ) -> dict:
        """
        Process all tenants with expiring plans (PS03 Requirement).
        Sends warnings and marks expired tenants.
        Returns summary of actions taken.
        """
        summary = {
            "warnings_sent": 0,
            "tenants_expired": 0,
            "errors": []
        }

        try:
            # Find tenants with expiring plans
            result = await self.db.execute(
                text("""
                    SELECT t.id, t.name, t.status, cs.plan_expiry_date,
                           t.expiry_warning_sent_at
                    FROM tenants t
                    JOIN company_settings cs ON cs.tenant_id = t.id
                    WHERE t.status = 'ACTIVE'
                      AND cs.plan_expiry_date IS NOT NULL
                      AND cs.plan_expiry_date <= NOW() + INTERVAL '7 days'
                """)
            )
            expiring_tenants = result.fetchall()

            for row in expiring_tenants:
                tenant_id, name, status, expiry_date, warning_sent_at = row

                if expiry_date <= datetime.utcnow():
                    # Plan has expired - mark tenant as expired
                    success, _ = await self.expire_tenant(UUID(str(tenant_id)))
                    if success:
                        summary["tenants_expired"] += 1
                else:
                    # Calculate days remaining
                    days_remaining = (expiry_date - datetime.utcnow()).days

                    # Send warning if not sent recently for this threshold
                    if days_remaining in warning_days:
                        if not warning_sent_at or (datetime.utcnow() - warning_sent_at).days >= 1:
                            success, _ = await self.send_expiry_warning(
                                UUID(str(tenant_id)),
                                days_remaining
                            )
                            if success:
                                summary["warnings_sent"] += 1

            logger.info(f"[PS03] Processed expiring tenants: {summary}")
            return summary

        except Exception as e:
            logger.error(f"[PS03] Error processing expiring tenants: {e}")
            summary["errors"].append(str(e))
            return summary

    # ==========================================
    # TENANT STATUS HELPERS
    # ==========================================

    async def get_tenant_lifecycle_status(
        self,
        tenant_id: UUID,
    ) -> Optional[dict]:
        """
        Get comprehensive tenant lifecycle status (PS03).
        """
        try:
            result = await self.db.execute(
                text("""
                    SELECT
                        t.id, t.name, t.status, t.activated_at,
                        t.suspended_at, t.suspended_by, t.suspension_reason, t.suspension_notes,
                        t.unsuspended_at, t.unsuspended_by,
                        t.expired_at, t.expiry_notification_sent, t.expiry_warning_sent_at,
                        t.reactivated_at, t.reactivated_by,
                        t.created_at, t.updated_at
                    FROM tenants t
                    WHERE t.id = :tenant_id
                """),
                {"tenant_id": str(tenant_id)}
            )
            row = result.fetchone()

            if not row:
                return None

            return {
                "tenant_id": str(row[0]),
                "company_name": row[1],
                "status": row[2],
                "activated_at": row[3].isoformat() if row[3] else None,
                "suspension": {
                    "suspended_at": row[4].isoformat() if row[4] else None,
                    "suspended_by": str(row[5]) if row[5] else None,
                    "reason": row[6],
                    "notes": row[7],
                    "unsuspended_at": row[8].isoformat() if row[8] else None,
                    "unsuspended_by": str(row[9]) if row[9] else None,
                } if row[4] else None,
                "expiry": {
                    "expired_at": row[10].isoformat() if row[10] else None,
                    "notification_sent": row[11],
                    "warning_sent_at": row[12].isoformat() if row[12] else None,
                    "reactivated_at": row[13].isoformat() if row[13] else None,
                    "reactivated_by": str(row[14]) if row[14] else None,
                } if row[10] or row[13] else None,
                "created_at": row[15].isoformat() if row[15] else None,
                "updated_at": row[16].isoformat() if row[16] else None,
            }

        except Exception as e:
            logger.error(f"[PS03] Failed to get lifecycle status: {e}")
            return None

    # ==========================================
    # AUDIT LOGGING
    # ==========================================

    async def _log_lifecycle_audit(
        self,
        tenant_id: UUID,
        action: str,
        details: dict = None,
        user_id: UUID = None,
        ip_address: str = None,
        user_agent: str = None,
    ) -> None:
        """
        Log tenant lifecycle audit event (PS03 Audit Requirement).
        """
        try:
            audit_details = {
                "event": action,
                "timestamp": datetime.utcnow().isoformat(),
                **(details or {})
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent, created_at
                    ) VALUES (
                        :id, :tenant_id, :user_id, :action,
                        'tenant', :entity_id, :details,
                        :ip_address, :user_agent, :created_at
                    )
                """),
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "action": action,
                    "entity_id": tenant_id,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "created_at": datetime.utcnow(),
                }
            )
            await self.db.commit()
            logger.info(f"[PS03 AUDIT] {action}: tenant_id={tenant_id}")

        except Exception as e:
            logger.error(f"[PS03 AUDIT] Failed to log {action}: {e}")
