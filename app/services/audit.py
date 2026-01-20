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
        Log an audit action.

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
        audit_log = AuditLog(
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

        self.db.add(audit_log)

        if auto_commit:
            await self.db.commit()
            await self.db.refresh(audit_log)
        else:
            # Just flush to get the ID, but don't commit
            await self.db.flush()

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
        Get audit logs with filtering and pagination.

        Returns:
            Tuple of (list of audit logs with user info, total count)
        """
        # Base query
        query = select(AuditLog).where(AuditLog.tenant_id == tenant_id)

        # Apply filters
        if action:
            query = query.where(AuditLog.action == action)

        if entity_type:
            query = query.where(AuditLog.entity_type == entity_type)

        if entity_id:
            query = query.where(AuditLog.entity_id == entity_id)

        if user_id:
            query = query.where(AuditLog.user_id == user_id)

        if start_date:
            # Strip timezone info if present (database uses TIMESTAMP WITHOUT TIME ZONE)
            start_date_naive = start_date.replace(tzinfo=None) if start_date.tzinfo else start_date
            query = query.where(AuditLog.created_at >= start_date_naive)

        if end_date:
            # Strip timezone info if present (database uses TIMESTAMP WITHOUT TIME ZONE)
            end_date_naive = end_date.replace(tzinfo=None) if end_date.tzinfo else end_date
            query = query.where(AuditLog.created_at <= end_date_naive)

        if ip_address:
            query = query.where(AuditLog.ip_address == ip_address)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar() or 0

        # Apply ordering and pagination
        query = query.order_by(desc(AuditLog.created_at))
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        audit_logs = result.scalars().all()

        # Fetch user information for the logs
        user_ids = [log.user_id for log in audit_logs if log.user_id]
        users_dict = {}

        if user_ids:
            users_query = select(User).where(User.id.in_(user_ids))
            users_result = await self.db.execute(users_query)
            users = users_result.scalars().all()
            users_dict = {user.id: user for user in users}

        # Build response
        logs_with_users = []
        for log in audit_logs:
            user = users_dict.get(log.user_id) if log.user_id else None
            logs_with_users.append({
                "id": str(log.id),
                "tenant_id": str(log.tenant_id),
                "user_id": str(log.user_id) if log.user_id else None,
                "user_name": user.name if user else "System",
                "user_email": user.email if user else None,
                "action": log.action.value,
                "action_label": self._get_action_label(log.action),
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
        Get audit statistics for the tenant.
        """
        start_date = datetime.utcnow() - timedelta(days=days)

        # Total actions in period
        total_query = select(func.count(AuditLog.id)).where(
            and_(
                AuditLog.tenant_id == tenant_id,
                AuditLog.created_at >= start_date,
            )
        )
        total = (await self.db.execute(total_query)).scalar() or 0

        # Actions by type
        actions_query = select(
            AuditLog.action,
            func.count(AuditLog.id).label("count")
        ).where(
            and_(
                AuditLog.tenant_id == tenant_id,
                AuditLog.created_at >= start_date,
            )
        ).group_by(AuditLog.action)

        actions_result = await self.db.execute(actions_query)
        actions_by_type = {row.action.value: row.count for row in actions_result}

        # Actions by entity type
        entity_query = select(
            AuditLog.entity_type,
            func.count(AuditLog.id).label("count")
        ).where(
            and_(
                AuditLog.tenant_id == tenant_id,
                AuditLog.created_at >= start_date,
                AuditLog.entity_type.isnot(None),
            )
        ).group_by(AuditLog.entity_type)

        entity_result = await self.db.execute(entity_query)
        actions_by_entity = {row.entity_type: row.count for row in entity_result}

        # Top active users
        users_query = select(
            AuditLog.user_id,
            func.count(AuditLog.id).label("count")
        ).where(
            and_(
                AuditLog.tenant_id == tenant_id,
                AuditLog.created_at >= start_date,
                AuditLog.user_id.isnot(None),
            )
        ).group_by(AuditLog.user_id).order_by(desc("count")).limit(10)

        users_result = await self.db.execute(users_query)
        top_users_ids = [(row.user_id, row.count) for row in users_result]

        # Get user names
        top_users = []
        if top_users_ids:
            user_ids = [uid for uid, _ in top_users_ids]
            users_info_query = select(User).where(User.id.in_(user_ids))
            users_info_result = await self.db.execute(users_info_query)
            users_dict = {u.id: u for u in users_info_result.scalars().all()}

            for uid, count in top_users_ids:
                user = users_dict.get(uid)
                top_users.append({
                    "user_id": str(uid),
                    "user_name": user.name if user else "Unknown",
                    "user_email": user.email if user else None,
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
