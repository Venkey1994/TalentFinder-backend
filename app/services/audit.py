"""
Audit Service
Handles logging and retrieval of audit trail events
"""
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, desc
from sqlalchemy.orm import selectinload
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from uuid import UUID
import logging

from app.models.audit import AuditLog, AuditAction
from app.models.user import User

logger = logging.getLogger(__name__)

# Map audit actions to categories (lowercase for compatibility)
ACTION_CATEGORY_MAP = {
    # Authentication
    "login": "authentication",
    "logout": "authentication",
    "login_failed": "authentication",
    "password_change": "authentication",
    "password_reset": "authentication",
    "password_reset_requested": "authentication",
    "password_reset_otp_sent": "authentication",
    "password_reset_otp_verified": "authentication",
    "password_reset_completed": "authentication",
    "password_reset_failed": "authentication",
    "password_reset_rate_limited": "authentication",
    # User management
    "user_create": "data_access",
    "user_update": "data_access",
    "user_delete": "data_access",
    "user_activate": "data_access",
    "user_deactivate": "data_access",
    "user_invite": "data_access",
    "user_role_change": "authorization",
    # Data operations
    "jd_create": "data_access",
    "jd_update": "data_access",
    "jd_delete": "data_access",
    "jd_publish": "data_access",
    "jd_archive": "data_access",
    "resume_upload": "data_access",
    "resume_update": "data_access",
    "resume_delete": "data_access",
    "resume_version": "data_access",
    "resume_move": "data_access",
    "folder_create": "data_access",
    "folder_update": "data_access",
    "folder_delete": "data_access",
    "assessment_create": "data_access",
    "assessment_update": "data_access",
    "assessment_delete": "data_access",
    "assessment_publish": "data_access",
    "assessment_invite": "data_access",
    "assessment_start": "data_access",
    "assessment_complete": "data_access",
    "scoring_submit": "data_access",
    "scoring_complete": "data_access",
    "ai_match_run": "data_access",
    # Settings & admin
    "settings_update": "system",
    "company_settings_update": "system",
    "role_create": "authorization",
    "role_update": "authorization",
    "role_delete": "authorization",
    "permission_update": "authorization",
    # Tenant & subscription
    "tenant_signup": "compliance",
    "plan_selection": "compliance",
    "billing_cycle_selection": "compliance",
    "subscription_upgrade": "compliance",
    "subscription_downgrade": "compliance",
    "subscription_cancel": "compliance",
    "downgrade_notification_sent": "compliance",
    # User Limit Enforcement (RBAC01)
    "user_limit_exceeded": "authorization",
    "user_limit_approaching": "authorization",
    "user_limit_notification_sent": "authorization",
    "user_count_check": "authorization",
    # Tenant Admin Role (RBAC02)
    "tenant_admin_assigned": "authorization",
    "tenant_admin_revoked": "authorization",
    "tenant_admin_role_configured": "authorization",
    "last_admin_revoke_blocked": "authorization",
    "feature_access_granted": "authorization",
    "feature_access_revoked": "authorization",
    "feature_access_blocked_plan": "authorization",
    "team_created": "data_access",
    "team_updated": "data_access",
    "team_deleted": "data_access",
    "team_members_added": "data_access",
    "team_member_removed": "data_access",
    "team_creation_blocked_plan": "authorization",
    "unit_visibility_accessed": "data_access",
    "billing_visibility_accessed": "data_access",
    "role_assignment_changed": "authorization",
    # Billing Manager Role (RBAC03)
    "billing_manager_assigned": "authorization",
    "billing_manager_revoked": "authorization",
    "billing_data_accessed": "data_access",
    "invoice_viewed": "data_access",
    "subscription_details_viewed": "data_access",
    "usage_summary_viewed": "data_access",
    "billing_operation_blocked": "authorization",
    "operational_action_blocked": "authorization",
    "billing_permission_granted": "authorization",
    # Standard User Role (RBAC04)
    "standard_user_created": "data_access",
    "standard_user_permission_granted": "authorization",
    "standard_user_permission_revoked": "authorization",
    "standard_user_access_denied": "authorization",
    "standard_user_role_assigned": "authorization",
    "feature_access_denied": "authorization",
    "explicit_permission_required": "authorization",
    # Viewer Role (RBAC05)
    "viewer_role_assigned": "authorization",
    "viewer_role_revoked": "authorization",
    "viewer_dashboard_accessed": "data_access",
}

def get_category_for_action(action_value: str) -> str:
    """Get the audit category for an action. Defaults to 'system' if not mapped."""
    return ACTION_CATEGORY_MAP.get(action_value, "system")


class AuditService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def log_action(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID],
        action: AuditAction,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        details: Optional[Dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        units_consumed: int = 0,
        unit_type: Optional[str] = None,
        auto_commit: bool = True,
    ) -> AuditLog:
        """
        Log an audit action using raw SQL for schema isolation compatibility.

        Args:
            tenant_id: The tenant ID
            user_id: The user who performed the action (can be None for system actions)
            action: The type of action performed
            entity_type: The type of entity affected (e.g., "user", "resume", "job_description")
            entity_id: The ID of the entity affected
            details: Additional details about the action (old_value, new_value, etc.)
            ip_address: The IP address of the request
            user_agent: The user agent string
            units_consumed: Number of units consumed (for billing)
            unit_type: Type of unit consumed
            auto_commit: Whether to commit the transaction (default: True)

        Returns:
            The created AuditLog entry
        """
        import json
        import uuid as uuid_module
        from sqlalchemy import text

        audit_id = uuid_module.uuid4()
        details_json = json.dumps(details or {})

        print(f"[AUDIT-DEBUG] Inserting audit log: action={action.value}, entity_type={entity_type}, entity_id={entity_id}, tenant_id={tenant_id}")

        try:
            import asyncpg
            from app.config import settings

            # Derive schema name from tenant_id - this is more reliable than session's search_path
            # which can be corrupted by transaction rollbacks
            tenant_schema = f"tenant_{str(tenant_id).replace('-', '_')}"
            print(f"[AUDIT-DEBUG] Derived tenant schema: {tenant_schema}")

            # Get the database name from the session's connection URL
            # This ensures we use the correct tenant database (could be talentflow_shared, talentflow_trail, etc.)
            bind = self.db.get_bind()
            db_url = str(bind.url)
            # Parse database name from URL like postgresql+asyncpg://user:pass@host:port/dbname
            db_name = db_url.split("/")[-1].split("?")[0] if "/" in db_url else settings.SHARED_DATABASE_NAME
            print(f"[AUDIT-DEBUG] Connecting to database: {db_name}, host: {settings.DATABASE_HOST}, port: {settings.DATABASE_PORT}")

            # Create independent connection for audit log (autocommit mode)
            conn = await asyncpg.connect(
                user=settings.DATABASE_USER,
                password=settings.DATABASE_PASSWORD,
                host=settings.DATABASE_HOST,
                port=int(settings.DATABASE_PORT),
                database=db_name,
            )
            print(f"[AUDIT-DEBUG] asyncpg connection established")

            try:
                # Set search_path to tenant schema derived from tenant_id
                await conn.execute(f'SET search_path TO {tenant_schema}, public')
                print(f"[AUDIT-DEBUG] Set search_path to: {tenant_schema}, public")

                # Get category for this action
                category = get_category_for_action(action.value)

                # Insert audit log - this will auto-commit in asyncpg
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action, category, entity_type, entity_id,
                        details, ip_address, user_agent, units_consumed, unit_type, created_at
                    ) VALUES (
                        $1::uuid, $2::uuid, $3::uuid, $4, $5, $6, $7::uuid,
                        $8::jsonb, $9, $10, $11, $12, CURRENT_TIMESTAMP
                    )
                    """,
                    str(audit_id),
                    str(tenant_id) if tenant_id else None,
                    str(user_id) if user_id else None,
                    action.value,
                    category,
                    entity_type,
                    str(entity_id) if entity_id else None,
                    details_json,
                    ip_address,
                    user_agent,
                    units_consumed or 0,
                    unit_type,
                )
                print(f"[AUDIT-DEBUG] Insert executed for action={action.value}")

                # Verify the insert by querying back
                verify_result = await conn.fetchval(
                    "SELECT COUNT(*) FROM audit_logs WHERE id = $1::uuid",
                    str(audit_id)
                )
                print(f"[AUDIT-DEBUG] Verification: found {verify_result} rows with id={audit_id}")

                if verify_result == 0:
                    print(f"[AUDIT-ERROR] Insert did not persist! Checking table exists...")
                    table_check = await conn.fetchval(
                        "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'audit_logs'"
                    )
                    print(f"[AUDIT-DEBUG] audit_logs table exists: {table_check > 0}")
            finally:
                await conn.close()
                print(f"[AUDIT-DEBUG] asyncpg connection closed")
        except Exception as e:
            print(f"[AUDIT-ERROR] Failed to insert audit log: {type(e).__name__}: {e}")
            import traceback
            print(f"[AUDIT-ERROR] Traceback: {traceback.format_exc()}")
            # Don't raise - let the main operation succeed even if audit fails
            return None

        # Create AuditLog object to return
        audit_log = AuditLog(
            id=audit_id,
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
            units_consumed=units_consumed,
            unit_type=unit_type,
        )

        logger.info(f"Audit: {action.value} by user {user_id} on {entity_type}/{entity_id}")

        return audit_log

    async def get_audit_logs(
        self,
        tenant_id: UUID,
        action: Optional[AuditAction] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        user_id: Optional[UUID] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        ip_address: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[List[Dict[str, Any]], int]:
        """
        Get audit logs with filtering and pagination using raw SQL.
        Uses raw SQL for schema-based multi-tenancy compatibility.

        Returns:
            Tuple of (list of audit logs with user info, total count)
        """
        from sqlalchemy import text

        # Build WHERE conditions - use explicit UUID cast for proper type matching
        conditions = ["(tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)"]
        params = {"tenant_id": str(tenant_id)}

        if action:
            conditions.append("action = :action")
            params["action"] = action.value

        if entity_type:
            conditions.append("entity_type = :entity_type")
            params["entity_type"] = entity_type

        if entity_id:
            conditions.append("entity_id = :entity_id")
            params["entity_id"] = str(entity_id)

        if user_id:
            conditions.append("user_id = :user_id")
            params["user_id"] = str(user_id)

        if start_date:
            # Cast created_at to timestamp without timezone for comparison with naive datetime
            conditions.append("created_at::timestamp >= :start_date")
            # Strip timezone from input date for consistent comparison
            start_date_naive = start_date.replace(tzinfo=None) if start_date.tzinfo else start_date
            params["start_date"] = start_date_naive

        if end_date:
            # Cast created_at to timestamp without timezone for comparison with naive datetime
            conditions.append("created_at::timestamp <= :end_date")
            # Strip timezone from input date for consistent comparison
            end_date_naive = end_date.replace(tzinfo=None) if end_date.tzinfo else end_date
            params["end_date"] = end_date_naive

        if ip_address:
            conditions.append("ip_address = :ip_address")
            params["ip_address"] = ip_address

        where_clause = " AND ".join(conditions)

        # Count total
        count_sql = f"SELECT COUNT(*) FROM audit_logs WHERE {where_clause}"
        print(f"[AUDIT-QUERY] Count SQL: {count_sql}")
        print(f"[AUDIT-QUERY] Params: {params}")
        count_result = await self.db.execute(text(count_sql), params)
        total = count_result.scalar() or 0
        print(f"[AUDIT-QUERY] Total count: {total}")

        # Get paginated results
        offset = (page - 1) * page_size
        params["limit"] = page_size
        params["offset"] = offset

        query_sql = f"""
            SELECT id, tenant_id, user_id, action, entity_type, entity_id,
                   details, ip_address, user_agent, units_consumed, unit_type, created_at
            FROM audit_logs
            WHERE {where_clause}
            ORDER BY created_at DESC
            LIMIT :limit OFFSET :offset
        """

        result = await self.db.execute(text(query_sql), params)
        audit_logs = result.fetchall()
        print(f"[AUDIT-QUERY] Fetched {len(audit_logs)} rows")

        # Fetch user information for the logs
        user_ids = [log.user_id for log in audit_logs if log.user_id]
        users_dict = {}

        if user_ids:
            # Use raw SQL for users too since we're in tenant schema
            user_ids_str = [str(uid) for uid in user_ids]
            users_result = await self.db.execute(
                text("SELECT id, full_name, email FROM users WHERE id = ANY(:user_ids)"),
                {"user_ids": user_ids_str}
            )
            for row in users_result.fetchall():
                users_dict[str(row.id)] = {"name": row.full_name, "email": row.email}

        # Build response
        logs_with_users = []
        for log in audit_logs:
            user = users_dict.get(str(log.user_id)) if log.user_id else None
            user_name = "System"
            user_email = None
            if user:
                user_name = user.get("name") or user.get("email") or "Unknown User"
                user_email = user.get("email")

            action_value = log.action if isinstance(log.action, str) else str(log.action)
            logs_with_users.append({
                "id": str(log.id),
                "tenant_id": str(log.tenant_id) if log.tenant_id else None,
                "user_id": str(log.user_id) if log.user_id else None,
                "user_name": user_name,
                "user_email": user_email,
                "action": action_value,
                "action_label": self._get_action_label_str(action_value),
                "entity_type": log.entity_type,
                "entity_id": str(log.entity_id) if log.entity_id else None,
                "details": log.details,
                "ip_address": log.ip_address,
                "user_agent": log.user_agent,
                "units_consumed": log.units_consumed,
                "unit_type": log.unit_type,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            })

        return logs_with_users, total

    async def get_entity_history(
        self,
        tenant_id: UUID,
        entity_type: str,
        entity_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[List[Dict[str, Any]], int]:
        """
        Get the audit history for a specific entity.
        """
        return await self.get_audit_logs(
            tenant_id=tenant_id,
            entity_type=entity_type,
            entity_id=entity_id,
            page=page,
            page_size=page_size,
        )

    async def get_user_activity(
        self,
        tenant_id: UUID,
        user_id: UUID,
        days: int = 30,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[List[Dict[str, Any]], int]:
        """
        Get all activity for a specific user within the last N days.
        """
        start_date = datetime.utcnow() - timedelta(days=days)
        return await self.get_audit_logs(
            tenant_id=tenant_id,
            user_id=user_id,
            start_date=start_date,
            page=page,
            page_size=page_size,
        )

    async def get_audit_stats(
        self,
        tenant_id: UUID,
        days: int = 30,
    ) -> Dict[str, Any]:
        """
        Get audit statistics for the tenant using raw SQL.
        """
        from sqlalchemy import text

        start_date = datetime.utcnow() - timedelta(days=days)

        # Total actions in period - use explicit UUID cast
        total_result = await self.db.execute(
            text("""
                SELECT COUNT(*) FROM audit_logs
                WHERE (tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)
                AND created_at >= :start_date
            """),
            {"tenant_id": str(tenant_id), "start_date": start_date}
        )
        total = total_result.scalar() or 0

        # Actions by type
        actions_result = await self.db.execute(
            text("""
                SELECT action, COUNT(*) as count FROM audit_logs
                WHERE (tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)
                AND created_at >= :start_date
                GROUP BY action
            """),
            {"tenant_id": str(tenant_id), "start_date": start_date}
        )
        actions_by_type = {row.action: row.count for row in actions_result.fetchall()}

        # Actions by entity type
        entity_result = await self.db.execute(
            text("""
                SELECT entity_type, COUNT(*) as count FROM audit_logs
                WHERE (tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)
                AND created_at >= :start_date
                AND entity_type IS NOT NULL
                GROUP BY entity_type
            """),
            {"tenant_id": str(tenant_id), "start_date": start_date}
        )
        actions_by_entity = {row.entity_type: row.count for row in entity_result.fetchall()}

        # Top active users
        users_result = await self.db.execute(
            text("""
                SELECT user_id, COUNT(*) as count FROM audit_logs
                WHERE (tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)
                AND created_at >= :start_date
                AND user_id IS NOT NULL
                GROUP BY user_id
                ORDER BY count DESC
                LIMIT 10
            """),
            {"tenant_id": str(tenant_id), "start_date": start_date}
        )
        top_users_ids = [(row.user_id, row.count) for row in users_result.fetchall()]

        # Get user names
        top_users = []
        if top_users_ids:
            user_ids_str = [str(uid) for uid, _ in top_users_ids]
            users_info_result = await self.db.execute(
                text("SELECT id, full_name, email FROM users WHERE id = ANY(:user_ids)"),
                {"user_ids": user_ids_str}
            )
            users_dict = {str(row.id): {"name": row.full_name, "email": row.email} for row in users_info_result.fetchall()}

            for uid, count in top_users_ids:
                user = users_dict.get(str(uid))
                top_users.append({
                    "user_id": str(uid),
                    "user_name": user.get("name") if user else "Unknown",
                    "user_email": user.get("email") if user else None,
                    "action_count": count,
                })

        return {
            "period_days": days,
            "total_actions": total,
            "actions_by_type": actions_by_type,
            "actions_by_entity": actions_by_entity,
            "top_active_users": top_users,
        }

    async def get_recent_activity(
        self,
        tenant_id: UUID,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Get the most recent audit activity.
        """
        logs, _ = await self.get_audit_logs(
            tenant_id=tenant_id,
            page=1,
            page_size=limit,
        )
        return logs

    def _get_action_label(self, action: AuditAction) -> str:
        """
        Get a human-readable label for an action.
        """
        labels = {
            AuditAction.LOGIN: "User logged in",
            AuditAction.LOGOUT: "User logged out",
            AuditAction.LOGIN_FAILED: "Login attempt failed",
            AuditAction.PASSWORD_CHANGE: "Password changed",
            AuditAction.PASSWORD_RESET: "Password reset",
            AuditAction.USER_CREATE: "User created",
            AuditAction.USER_UPDATE: "User updated",
            AuditAction.USER_DELETE: "User deleted",
            AuditAction.USER_ACTIVATE: "User activated",
            AuditAction.USER_DEACTIVATE: "User deactivated",
            AuditAction.USER_INVITE: "User invited",
            AuditAction.USER_ROLE_CHANGE: "User role changed",
            AuditAction.ROLE_CREATE: "Role created",
            AuditAction.ROLE_UPDATE: "Role updated",
            AuditAction.ROLE_DELETE: "Role deleted",
            AuditAction.PERMISSION_UPDATE: "Permission updated",
            AuditAction.JD_CREATE: "Job description created",
            AuditAction.JD_UPDATE: "Job description updated",
            AuditAction.JD_DELETE: "Job description deleted",
            AuditAction.JD_PUBLISH: "Job description published",
            AuditAction.JD_ARCHIVE: "Job description archived",
            AuditAction.RESUME_UPLOAD: "Resume uploaded",
            AuditAction.RESUME_UPDATE: "Resume updated",
            AuditAction.RESUME_DELETE: "Resume deleted",
            AuditAction.RESUME_VERSION: "Resume version created",
            AuditAction.RESUME_MOVE: "Resume moved",
            AuditAction.FOLDER_CREATE: "Folder created",
            AuditAction.FOLDER_UPDATE: "Folder updated",
            AuditAction.FOLDER_DELETE: "Folder deleted",
            AuditAction.SCORING_SUBMIT: "Scoring submitted",
            AuditAction.SCORING_COMPLETE: "Scoring completed",
            AuditAction.AI_MATCH_RUN: "AI matching executed",
            AuditAction.ASSESSMENT_CREATE: "Assessment created",
            AuditAction.ASSESSMENT_UPDATE: "Assessment updated",
            AuditAction.ASSESSMENT_DELETE: "Assessment deleted",
            AuditAction.ASSESSMENT_PUBLISH: "Assessment published",
            AuditAction.ASSESSMENT_INVITE: "Assessment invitation sent",
            AuditAction.ASSESSMENT_START: "Assessment started",
            AuditAction.ASSESSMENT_COMPLETE: "Assessment completed",
            AuditAction.MASTER_CREATE: "Master data created",
            AuditAction.MASTER_UPDATE: "Master data updated",
            AuditAction.MASTER_DELETE: "Master data deleted",
            AuditAction.SETTINGS_UPDATE: "Settings updated",
            AuditAction.COMPANY_SETTINGS_UPDATE: "Company settings updated",
            AuditAction.SUBSCRIPTION_UPGRADE: "Subscription upgraded",
            AuditAction.SUBSCRIPTION_DOWNGRADE: "Subscription downgraded",
            AuditAction.SUBSCRIPTION_CANCEL: "Subscription cancelled",
            AuditAction.PAYMENT_METHOD_ADD: "Payment method added",
            AuditAction.PAYMENT_METHOD_REMOVE: "Payment method removed",
            AuditAction.EXPORT_EXCEL: "Data exported to Excel",
            AuditAction.EXPORT_PDF: "Data exported to PDF",
            AuditAction.EXPORT_CSV: "Data exported to CSV",
            AuditAction.VIEW: "Resource viewed",
            AuditAction.SEARCH: "Search performed",
        }
        return labels.get(action, action.value.replace("_", " ").title())

    def _get_action_label_str(self, action_str: str) -> str:
        """
        Get a human-readable label for an action string.
        Used when reading from raw SQL where action is a string, not enum.
        """
        labels = {
            "login": "User logged in",
            "logout": "User logged out",
            "login_failed": "Login attempt failed",
            "password_change": "Password changed",
            "password_reset": "Password reset",
            "user_create": "User created",
            "user_update": "User updated",
            "user_delete": "User deleted",
            "user_activate": "User activated",
            "user_deactivate": "User deactivated",
            "user_invite": "User invited",
            "user_role_change": "User role changed",
            "role_create": "Role created",
            "role_update": "Role updated",
            "role_delete": "Role deleted",
            "permission_update": "Permission updated",
            "jd_create": "Job description created",
            "jd_update": "Job description updated",
            "jd_delete": "Job description deleted",
            "jd_publish": "Job description published",
            "jd_archive": "Job description archived",
            "resume_upload": "Resume uploaded",
            "resume_update": "Resume updated",
            "resume_delete": "Resume deleted",
            "resume_version": "Resume version created",
            "resume_move": "Resume moved",
            "folder_create": "Folder created",
            "folder_update": "Folder updated",
            "folder_delete": "Folder deleted",
            "scoring_submit": "Scoring submitted",
            "scoring_complete": "Scoring completed",
            "ai_match_run": "AI matching executed",
            "assessment_create": "Assessment created",
            "assessment_update": "Assessment updated",
            "assessment_delete": "Assessment deleted",
            "assessment_publish": "Assessment published",
            "assessment_invite": "Assessment invitation sent",
            "assessment_start": "Assessment started",
            "assessment_complete": "Assessment completed",
            "master_create": "Master data created",
            "master_update": "Master data updated",
            "master_delete": "Master data deleted",
            "settings_update": "Settings updated",
            "company_settings_update": "Company settings updated",
            "subscription_upgrade": "Subscription upgraded",
            "subscription_downgrade": "Subscription downgraded",
            "subscription_cancel": "Subscription cancelled",
            "payment_method_add": "Payment method added",
            "payment_method_remove": "Payment method removed",
            "export_excel": "Data exported to Excel",
            "export_pdf": "Data exported to PDF",
            "export_csv": "Data exported to CSV",
            "view": "Resource viewed",
            "search": "Search performed",
        }
        return labels.get(action_str, action_str.replace("_", " ").title())


# Helper function to create audit log easily from request context
async def log_audit(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: Optional[UUID],
    action: AuditAction,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    auto_commit: bool = False,
) -> AuditLog:
    """
    Convenience function to log an audit action.

    Args:
        auto_commit: Whether to commit the transaction (default: False for use within existing transactions)
    """
    service = AuditService(db)
    return await service.log_action(
        tenant_id=tenant_id,
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
        ip_address=ip_address,
        user_agent=user_agent,
        auto_commit=auto_commit,
    )
