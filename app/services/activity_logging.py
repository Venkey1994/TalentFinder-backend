"""
Activity Logging Service
Provides reusable functions for logging user activities
"""
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, Dict, Any
from uuid import UUID
from datetime import datetime

from app.models.activity_log import ActivityLog


async def log_activity(
    db: AsyncSession,
    user_id: Optional[UUID],
    action: str,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    tenant_id: Optional[UUID] = None,
) -> ActivityLog:
    """
    Log an activity to the activity_logs table.

    Args:
        db: Database session (tenant-specific)
        user_id: ID of the user performing the action
        action: Action type (e.g., 'login', 'jd_create', 'resume_upload')
        entity_type: Type of entity affected (e.g., 'user', 'job_description', 'resume')
        entity_id: ID of the entity affected
        entity_name: Name/title of the entity (for display purposes)
        details: Additional details as JSON
        ip_address: Client IP address
        user_agent: Client user agent string
        tenant_id: Tenant ID (usually set automatically from the session)

    Returns:
        The created ActivityLog entry
    """
    activity_log = ActivityLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_name=entity_name,
        details=details or {},
        ip_address=ip_address,
        user_agent=user_agent,
        created_at=datetime.utcnow(),
    )

    # Set tenant_id if provided (for models that support it)
    if tenant_id and hasattr(activity_log, 'tenant_id'):
        activity_log.tenant_id = tenant_id

    db.add(activity_log)

    try:
        await db.commit()
        await db.refresh(activity_log)
    except Exception as e:
        await db.rollback()
        # Log error but don't fail the main operation
        print(f"[ActivityLog] Error logging activity: {e}")
        raise

    return activity_log


async def log_activity_safe(
    db: AsyncSession,
    user_id: Optional[UUID],
    action: str,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    tenant_id: Optional[UUID] = None,
) -> Optional[ActivityLog]:
    """
    Log an activity safely (won't raise exceptions).
    Use this when activity logging should not interrupt the main operation.

    Returns None if logging fails.
    """
    try:
        return await log_activity(
            db=db,
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_name=entity_name,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
            tenant_id=tenant_id,
        )
    except Exception as e:
        print(f"[ActivityLog] Safe logging failed for action '{action}': {e}")
        return None


# Action constants for consistency
class Actions:
    """Standard action names for activity logging"""
    # Auth actions
    LOGIN = "login"
    LOGOUT = "logout"
    PASSWORD_CHANGE = "password_change"
    PASSWORD_RESET = "password_reset"

    # User management actions
    USER_CREATE = "user_create"
    USER_UPDATE = "user_update"
    USER_DELETE = "user_delete"
    USER_INVITE = "user_invite"
    USER_ACTIVATE = "user_activate"
    USER_DEACTIVATE = "user_deactivate"

    # Job description actions
    JD_CREATE = "jd_create"
    JD_UPDATE = "jd_update"
    JD_DELETE = "jd_delete"
    JD_PUBLISH = "jd_publish"
    JD_ARCHIVE = "jd_archive"
    JD_DUPLICATE = "jd_duplicate"

    # Resume actions
    RESUME_UPLOAD = "resume_upload"
    RESUME_UPDATE = "resume_update"
    RESUME_DELETE = "resume_delete"
    RESUME_PARSE = "resume_parse"
    RESUME_MOVE = "resume_move"

    # Folder actions
    FOLDER_CREATE = "folder_create"
    FOLDER_UPDATE = "folder_update"
    FOLDER_DELETE = "folder_delete"

    # Scoring actions
    SCORING_SUBMIT = "scoring_submit"
    SCORING_COMPLETE = "scoring_complete"

    # AI actions
    AI_MATCH_RUN = "ai_match_run"
    AI_INTERVIEW_CREATE = "ai_interview_create"
    AI_INTERVIEW_COMPLETE = "ai_interview_complete"

    # Assessment actions
    ASSESSMENT_CREATE = "assessment_create"
    ASSESSMENT_UPDATE = "assessment_update"
    ASSESSMENT_DELETE = "assessment_delete"
    ASSESSMENT_PUBLISH = "assessment_publish"
    ASSESSMENT_INVITE = "assessment_invite"
    ASSESSMENT_COMPLETE = "assessment_complete"

    # Settings actions
    SETTINGS_UPDATE = "settings_update"

    # Subscription actions
    SUBSCRIPTION_UPGRADE = "subscription_upgrade"
    SUBSCRIPTION_DOWNGRADE = "subscription_downgrade"
    ADDON_PURCHASE = "addon_purchase"


# Entity type constants
class EntityTypes:
    """Standard entity types for activity logging"""
    USER = "user"
    JOB_DESCRIPTION = "job_description"
    RESUME = "resume"
    FOLDER = "folder"
    ASSESSMENT = "assessment"
    AI_INTERVIEW = "ai_interview"
    SCORING = "scoring"
    SUBSCRIPTION = "subscription"
    SETTINGS = "settings"
