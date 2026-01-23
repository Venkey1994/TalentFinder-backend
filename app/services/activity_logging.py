"""
Activity Logging Service
Posts activity logs to the control plane API asynchronously (fire-and-forget).
Does NOT write to local database or commit - safe to use without affecting existing flows.
"""
import asyncio
import httpx
from typing import Optional, Dict, Any
from uuid import UUID
from datetime import datetime
from enum import Enum

from app.config import settings


ADMIN_API_URL = settings.ADMIN_API_URL


# =============================================================================
# RESOURCE TYPE CATEGORIES (from control plane)
# =============================================================================

class ResourceType(str, Enum):
    """Resource type categories for activity logging"""
    AUTHENTICATION = "AUTHENTICATION"
    RESUME_MANAGEMENT = "RESUME_MANAGEMENT"
    RESUME_SCORING = "RESUME_SCORING"
    ASSESSMENT = "ASSESSMENT"
    AI_INTERVIEW = "AI_INTERVIEW"
    JOB_MANAGEMENT = "JOB_MANAGEMENT"
    CANDIDATE_MANAGEMENT = "CANDIDATE_MANAGEMENT"
    INTERVIEW_SCHEDULING = "INTERVIEW_SCHEDULING"
    EMAIL_COMMUNICATION = "EMAIL_COMMUNICATION"
    TEAM_MANAGEMENT = "TEAM_MANAGEMENT"
    SETTINGS_CONFIGURATION = "SETTINGS_CONFIGURATION"
    INTEGRATION_API = "INTEGRATION_API"
    REPORTS_EXPORT = "REPORTS_EXPORT"
    BILLING = "BILLING"
    USER_MANAGEMENT = "USER_MANAGEMENT"


# =============================================================================
# ACTIVITY TYPES (mapped to resource categories)
# =============================================================================

class ActivityType(str, Enum):
    """Activity types for activity logging"""
    # AUTHENTICATION (control plane expects USER_ prefix)
    LOGIN = "USER_LOGIN"
    LOGOUT = "USER_LOGOUT"
    LOGIN_FAILED = "USER_LOGIN_FAILED"
    PASSWORD_CHANGED = "PASSWORD_CHANGED"
    PASSWORD_RESET_REQUESTED = "PASSWORD_RESET_REQUESTED"
    PASSWORD_RESET_COMPLETED = "PASSWORD_RESET_COMPLETED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    MFA_ENABLED = "MFA_ENABLED"
    MFA_DISABLED = "MFA_DISABLED"
    MFA_VERIFIED = "MFA_VERIFIED"

    # RESUME_MANAGEMENT
    RESUME_UPLOADED = "RESUME_UPLOADED"
    RESUME_PARSED = "RESUME_PARSED"
    RESUME_UPDATED = "RESUME_UPDATED"
    RESUME_DELETED = "RESUME_DELETED"
    RESUME_MOVED = "RESUME_MOVED"
    RESUME_DOWNLOADED = "RESUME_DOWNLOADED"
    FOLDER_CREATED = "FOLDER_CREATED"
    FOLDER_RENAMED = "FOLDER_RENAMED"
    FOLDER_DELETED = "FOLDER_DELETED"

    # RESUME_SCORING
    RESUME_SCORED = "RESUME_SCORED"
    BULK_SCORING_STARTED = "BULK_SCORING_STARTED"
    BULK_SCORING_COMPLETED = "BULK_SCORING_COMPLETED"
    SCORING_CRITERIA_UPDATED = "SCORING_CRITERIA_UPDATED"

    # ASSESSMENT
    ASSESSMENT_CREATED = "ASSESSMENT_CREATED"
    ASSESSMENT_UPDATED = "ASSESSMENT_UPDATED"
    ASSESSMENT_PUBLISHED = "ASSESSMENT_PUBLISHED"
    ASSESSMENT_DELETED = "ASSESSMENT_DELETED"
    ASSESSMENT_INVITE_SENT = "ASSESSMENT_INVITE_SENT"
    ASSESSMENT_STARTED = "ASSESSMENT_STARTED"
    ASSESSMENT_COMPLETED = "ASSESSMENT_COMPLETED"
    ASSESSMENT_RESULT_VIEWED = "ASSESSMENT_RESULT_VIEWED"
    ASSESSMENT_ARCHIVED = "ASSESSMENT_ARCHIVED"

    # AI_INTERVIEW
    AI_INTERVIEW_CREATED = "AI_INTERVIEW_CREATED"
    AI_INTERVIEW_UPDATED = "AI_INTERVIEW_UPDATED"
    AI_INTERVIEW_PUBLISHED = "AI_INTERVIEW_PUBLISHED"
    AI_INTERVIEW_DELETED = "AI_INTERVIEW_DELETED"
    AI_INTERVIEW_INVITE_SENT = "AI_INTERVIEW_INVITE_SENT"
    AI_INTERVIEW_STARTED = "AI_INTERVIEW_STARTED"
    AI_INTERVIEW_COMPLETED = "AI_INTERVIEW_COMPLETED"
    AI_INTERVIEW_RESULT_VIEWED = "AI_INTERVIEW_RESULT_VIEWED"
    AI_INTERVIEW_ARCHIVED = "AI_INTERVIEW_ARCHIVED"

    # JOB_MANAGEMENT
    JD_CREATED = "JD_CREATED"
    JD_UPDATED = "JD_UPDATED"
    JD_PUBLISHED = "JD_PUBLISHED"
    JD_ARCHIVED = "JD_ARCHIVED"
    JD_DELETED = "JD_DELETED"
    JD_DISABLED = "JD_DISABLED"
    JD_DUPLICATED = "JD_DUPLICATED"
    JD_REPUBLISHED = "JD_REPUBLISHED"

    # CANDIDATE_MANAGEMENT
    CANDIDATE_CREATED = "CANDIDATE_CREATED"
    CANDIDATE_UPDATED = "CANDIDATE_UPDATED"
    CANDIDATE_DELETED = "CANDIDATE_DELETED"
    CANDIDATE_STATUS_CHANGED = "CANDIDATE_STATUS_CHANGED"
    CANDIDATE_NOTE_ADDED = "CANDIDATE_NOTE_ADDED"
    CANDIDATE_TAG_ADDED = "CANDIDATE_TAG_ADDED"
    CANDIDATE_TAG_REMOVED = "CANDIDATE_TAG_REMOVED"
    CANDIDATE_SHORTLISTED = "CANDIDATE_SHORTLISTED"
    CANDIDATE_REJECTED = "CANDIDATE_REJECTED"
    CANDIDATE_HIRED = "CANDIDATE_HIRED"
    CANDIDATE_PROFILE_VIEWED = "CANDIDATE_PROFILE_VIEWED"

    # USER_MANAGEMENT
    USER_CREATED = "USER_CREATED"
    USER_UPDATED = "USER_UPDATED"
    USER_DELETED = "USER_DELETED"
    USER_DEACTIVATED = "USER_DEACTIVATED"
    USER_ACTIVATED = "USER_ACTIVATED"
    USER_ROLE_CHANGED = "USER_ROLE_CHANGED"

    # SETTINGS_CONFIGURATION
    SETTINGS_UPDATED = "SETTINGS_UPDATED"
    COMPANY_INFO_UPDATED = "COMPANY_INFO_UPDATED"
    BRANDING_UPDATED = "BRANDING_UPDATED"
    EMAIL_TEMPLATE_UPDATED = "EMAIL_TEMPLATE_UPDATED"
    NOTIFICATION_SETTINGS_UPDATED = "NOTIFICATION_SETTINGS_UPDATED"

    # BILLING
    PLAN_UPGRADED = "PLAN_UPGRADED"
    PLAN_DOWNGRADED = "PLAN_DOWNGRADED"
    ADDON_PURCHASED = "ADDON_PURCHASED"
    PAYMENT_COMPLETED = "PAYMENT_COMPLETED"
    INVOICE_DOWNLOADED = "INVOICE_DOWNLOADED"


# Mapping activity types to resource categories
ACTIVITY_TO_RESOURCE: Dict[str, str] = {
    # AUTHENTICATION (control plane uses USER_ prefix)
    "USER_LOGIN": "AUTHENTICATION",
    "USER_LOGOUT": "AUTHENTICATION",
    "USER_LOGIN_FAILED": "AUTHENTICATION",
    "LOGIN": "AUTHENTICATION",  # Legacy support
    "LOGOUT": "AUTHENTICATION",  # Legacy support
    "LOGIN_FAILED": "AUTHENTICATION",  # Legacy support
    "PASSWORD_CHANGED": "AUTHENTICATION",
    "PASSWORD_RESET_REQUESTED": "AUTHENTICATION",
    "PASSWORD_RESET_COMPLETED": "AUTHENTICATION",
    "SESSION_EXPIRED": "AUTHENTICATION",
    "MFA_ENABLED": "AUTHENTICATION",
    "MFA_DISABLED": "AUTHENTICATION",
    "MFA_VERIFIED": "AUTHENTICATION",

    # RESUME_MANAGEMENT
    "RESUME_UPLOADED": "RESUME_MANAGEMENT",
    "RESUME_PARSED": "RESUME_MANAGEMENT",
    "RESUME_UPDATED": "RESUME_MANAGEMENT",
    "RESUME_DELETED": "RESUME_MANAGEMENT",
    "RESUME_MOVED": "RESUME_MANAGEMENT",
    "RESUME_DOWNLOADED": "RESUME_MANAGEMENT",
    "FOLDER_CREATED": "RESUME_MANAGEMENT",
    "FOLDER_RENAMED": "RESUME_MANAGEMENT",
    "FOLDER_DELETED": "RESUME_MANAGEMENT",

    # RESUME_SCORING
    "RESUME_SCORED": "RESUME_SCORING",
    "BULK_SCORING_STARTED": "RESUME_SCORING",
    "BULK_SCORING_COMPLETED": "RESUME_SCORING",
    "SCORING_CRITERIA_UPDATED": "RESUME_SCORING",

    # ASSESSMENT
    "ASSESSMENT_CREATED": "ASSESSMENT",
    "ASSESSMENT_UPDATED": "ASSESSMENT",
    "ASSESSMENT_PUBLISHED": "ASSESSMENT",
    "ASSESSMENT_DELETED": "ASSESSMENT",
    "ASSESSMENT_INVITE_SENT": "ASSESSMENT",
    "ASSESSMENT_STARTED": "ASSESSMENT",
    "ASSESSMENT_COMPLETED": "ASSESSMENT",
    "ASSESSMENT_RESULT_VIEWED": "ASSESSMENT",
    "ASSESSMENT_ARCHIVED": "ASSESSMENT",

    # AI_INTERVIEW
    "AI_INTERVIEW_CREATED": "AI_INTERVIEW",
    "AI_INTERVIEW_UPDATED": "AI_INTERVIEW",
    "AI_INTERVIEW_PUBLISHED": "AI_INTERVIEW",
    "AI_INTERVIEW_DELETED": "AI_INTERVIEW",
    "AI_INTERVIEW_INVITE_SENT": "AI_INTERVIEW",
    "AI_INTERVIEW_STARTED": "AI_INTERVIEW",
    "AI_INTERVIEW_COMPLETED": "AI_INTERVIEW",
    "AI_INTERVIEW_RESULT_VIEWED": "AI_INTERVIEW",
    "AI_INTERVIEW_ARCHIVED": "AI_INTERVIEW",

    # JOB_MANAGEMENT
    "JD_CREATED": "JOB_MANAGEMENT",
    "JD_UPDATED": "JOB_MANAGEMENT",
    "JD_PUBLISHED": "JOB_MANAGEMENT",
    "JD_ARCHIVED": "JOB_MANAGEMENT",
    "JD_DELETED": "JOB_MANAGEMENT",
    "JD_DISABLED": "JOB_MANAGEMENT",
    "JD_DUPLICATED": "JOB_MANAGEMENT",
    "JD_REPUBLISHED": "JOB_MANAGEMENT",

    # CANDIDATE_MANAGEMENT
    "CANDIDATE_CREATED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_UPDATED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_DELETED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_STATUS_CHANGED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_NOTE_ADDED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_TAG_ADDED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_TAG_REMOVED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_SHORTLISTED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_REJECTED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_HIRED": "CANDIDATE_MANAGEMENT",
    "CANDIDATE_PROFILE_VIEWED": "CANDIDATE_MANAGEMENT",

    # USER_MANAGEMENT
    "USER_CREATED": "USER_MANAGEMENT",
    "USER_UPDATED": "USER_MANAGEMENT",
    "USER_DELETED": "USER_MANAGEMENT",
    "USER_DEACTIVATED": "USER_MANAGEMENT",
    "USER_ACTIVATED": "USER_MANAGEMENT",
    "USER_ROLE_CHANGED": "USER_MANAGEMENT",

    # SETTINGS_CONFIGURATION
    "SETTINGS_UPDATED": "SETTINGS_CONFIGURATION",
    "COMPANY_INFO_UPDATED": "SETTINGS_CONFIGURATION",
    "BRANDING_UPDATED": "SETTINGS_CONFIGURATION",
    "EMAIL_TEMPLATE_UPDATED": "SETTINGS_CONFIGURATION",
    "NOTIFICATION_SETTINGS_UPDATED": "SETTINGS_CONFIGURATION",

    # BILLING
    "PLAN_UPGRADED": "BILLING",
    "PLAN_DOWNGRADED": "BILLING",
    "ADDON_PURCHASED": "BILLING",
    "PAYMENT_COMPLETED": "BILLING",
    "INVOICE_DOWNLOADED": "BILLING",
}


def _get_resource_type(activity_type: str) -> str:
    """Get resource type for an activity type"""
    return ACTIVITY_TO_RESOURCE.get(activity_type, "INTEGRATION_API")


async def _post_activity_to_api(payload: Dict[str, Any]) -> bool:
    """
    Post activity to the control plane API.
    Returns True if successful, False otherwise.
    """
    if not ADMIN_API_URL:
        print("[ACTIVITY] ADMIN_API_URL not configured, skipping activity log")
        return False

    url = f"{ADMIN_API_URL}/external/activity/log"

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                url,
                json=payload,
                timeout=5.0,  # Short timeout - don't block main flow
                headers={"Content-Type": "application/json"}
            )

            if response.status_code in (200, 201):
                print(f"[ACTIVITY] Logged: {payload.get('activity_type')} for tenant {payload.get('tenant_id')}")
                return True
            else:
                print(f"[ACTIVITY] API error {response.status_code}: {response.text[:200]}")
                return False

    except httpx.TimeoutException:
        print(f"[ACTIVITY] Timeout posting to API")
        return False
    except Exception as e:
        print(f"[ACTIVITY] Error posting to API: {e}")
        return False


def log_activity_async(
    tenant_id: UUID,
    user_id: Optional[UUID],
    user_email: Optional[str],
    activity_type: str,
    resource_id: Optional[str] = None,
    resource_name: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> None:
    """
    Log activity asynchronously to the control plane API.

    This is FIRE-AND-FORGET - it does NOT:
    - Write to local database
    - Commit any transactions
    - Block the main operation
    - Raise exceptions

    Safe to call anywhere without affecting existing workflows.

    Args:
        tenant_id: Tenant UUID
        user_id: User UUID (optional)
        user_email: User email for display
        activity_type: Activity type (e.g., "JD_CREATED", "RESUME_UPLOADED")
        resource_id: ID of the affected resource (optional)
        resource_name: Name of the affected resource for display (optional)
        metadata: Additional metadata as dict (optional)
        ip_address: Client IP address (optional)
        user_agent: Client user agent (optional)
    """
    # Build payload
    payload = {
        "tenant_id": str(tenant_id),
        "user_id": str(user_id) if user_id else None,
        "user_email": user_email,
        "activity_type": activity_type,
        "resource_type": _get_resource_type(activity_type),
        "resource_id": resource_id,
        "resource_name": resource_name,
        "metadata": metadata or {},
        "ip_address": ip_address,
        "user_agent": user_agent,
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }

    # Fire and forget - create background task
    try:
        asyncio.create_task(_post_activity_to_api(payload))
    except RuntimeError:
        # No event loop running (e.g., in sync context) - just skip
        print(f"[ACTIVITY] No event loop, skipping: {activity_type}")


# =============================================================================
# CONVENIENCE FUNCTIONS FOR COMMON ACTIVITIES
# =============================================================================

def log_jd_created(tenant_id: UUID, user_id: UUID, user_email: str, jd_id: str, jd_title: str):
    """Log JD creation activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="JD_CREATED",
        resource_id=jd_id,
        resource_name=jd_title,
        metadata={"title": jd_title}
    )


def log_jd_published(tenant_id: UUID, user_id: UUID, user_email: str, jd_id: str, jd_title: str):
    """Log JD publish activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="JD_PUBLISHED",
        resource_id=jd_id,
        resource_name=jd_title,
        metadata={"title": jd_title}
    )


def log_jd_archived(tenant_id: UUID, user_id: UUID, user_email: str, jd_id: str, jd_title: str):
    """Log JD archive activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="JD_ARCHIVED",
        resource_id=jd_id,
        resource_name=jd_title,
    )


def log_jd_deleted(tenant_id: UUID, user_id: UUID, user_email: str, jd_id: str):
    """Log JD deletion activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="JD_DELETED",
        resource_id=jd_id,
    )


def log_resume_uploaded(tenant_id: UUID, user_id: UUID, user_email: str, resume_id: str, candidate_name: str, file_name: str):
    """Log resume upload activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="RESUME_UPLOADED",
        resource_id=resume_id,
        resource_name=candidate_name,
        metadata={"file_name": file_name, "candidate_name": candidate_name}
    )


def log_resume_deleted(tenant_id: UUID, user_id: UUID, user_email: str, resume_id: str, candidate_name: str):
    """Log resume deletion activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="RESUME_DELETED",
        resource_id=resume_id,
        resource_name=candidate_name,
    )


def log_resume_scored(tenant_id: UUID, user_id: UUID, user_email: str, resume_id: str, jd_id: str, score: float, candidate_name: str = None, jd_title: str = None):
    """Log resume scoring activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="RESUME_SCORED",
        resource_id=resume_id,
        resource_name=candidate_name,
        metadata={
            "jd_id": jd_id,
            "jd_title": jd_title,
            "score": score,
        }
    )


def log_assessment_created(tenant_id: UUID, user_id: UUID, user_email: str, assessment_id: str, title: str):
    """Log assessment creation activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="ASSESSMENT_CREATED",
        resource_id=assessment_id,
        resource_name=title,
    )


def log_assessment_invite_sent(tenant_id: UUID, user_id: UUID, user_email: str, assessment_id: str, candidate_email: str):
    """Log assessment invite activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="ASSESSMENT_INVITE_SENT",
        resource_id=assessment_id,
        metadata={"candidate_email": candidate_email}
    )


def log_user_created(tenant_id: UUID, admin_user_id: UUID, admin_email: str, new_user_id: str, new_user_email: str, role: str):
    """Log user creation activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=admin_user_id,
        user_email=admin_email,
        activity_type="USER_CREATED",
        resource_id=new_user_id,
        resource_name=new_user_email,
        metadata={"role": role}
    )


def log_user_updated(tenant_id: UUID, admin_user_id: UUID, admin_email: str, updated_user_id: str, updated_user_email: str, changes: list):
    """Log user update activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=admin_user_id,
        user_email=admin_email,
        activity_type="USER_UPDATED",
        resource_id=updated_user_id,
        resource_name=updated_user_email,
        metadata={"updated_fields": changes}
    )


def log_login(tenant_id: UUID, user_id: UUID, user_email: str, ip_address: str = None):
    """Log user login activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="USER_LOGIN",
        ip_address=ip_address,
    )


def log_logout(tenant_id: UUID, user_id: UUID, user_email: str):
    """Log user logout activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="USER_LOGOUT",
    )


# =============================================================================
# LEGACY COMPATIBILITY - Keep old interface but redirect to new API
# =============================================================================

class Actions:
    """Legacy action names - mapped to new activity types"""
    LOGIN = "USER_LOGIN"
    LOGOUT = "USER_LOGOUT"
    LOGIN_FAILED = "USER_LOGIN_FAILED"
    PASSWORD_CHANGE = "PASSWORD_CHANGED"
    PASSWORD_RESET = "PASSWORD_RESET_COMPLETED"

    USER_CREATE = "USER_CREATED"
    USER_UPDATE = "USER_UPDATED"
    USER_DELETE = "USER_DELETED"
    USER_INVITE = "USER_CREATED"
    USER_ACTIVATE = "USER_ACTIVATED"
    USER_DEACTIVATE = "USER_DEACTIVATED"

    JD_CREATE = "JD_CREATED"
    JD_UPDATE = "JD_UPDATED"
    JD_DELETE = "JD_DELETED"
    JD_PUBLISH = "JD_PUBLISHED"
    JD_ARCHIVE = "JD_ARCHIVED"
    JD_DUPLICATE = "JD_DUPLICATED"

    RESUME_UPLOAD = "RESUME_UPLOADED"
    RESUME_UPDATE = "RESUME_UPDATED"
    RESUME_DELETE = "RESUME_DELETED"
    RESUME_PARSE = "RESUME_PARSED"
    RESUME_MOVE = "RESUME_MOVED"

    FOLDER_CREATE = "FOLDER_CREATED"
    FOLDER_UPDATE = "FOLDER_RENAMED"
    FOLDER_DELETE = "FOLDER_DELETED"

    SCORING_SUBMIT = "RESUME_SCORED"
    SCORING_COMPLETE = "RESUME_SCORED"

    AI_MATCH_RUN = "AI_INTERVIEW_STARTED"
    AI_INTERVIEW_CREATE = "AI_INTERVIEW_CREATED"
    AI_INTERVIEW_COMPLETE = "AI_INTERVIEW_COMPLETED"

    ASSESSMENT_CREATE = "ASSESSMENT_CREATED"
    ASSESSMENT_UPDATE = "ASSESSMENT_UPDATED"
    ASSESSMENT_DELETE = "ASSESSMENT_DELETED"
    ASSESSMENT_PUBLISH = "ASSESSMENT_PUBLISHED"
    ASSESSMENT_INVITE = "ASSESSMENT_INVITE_SENT"
    ASSESSMENT_COMPLETE = "ASSESSMENT_COMPLETED"

    SETTINGS_UPDATE = "SETTINGS_UPDATED"

    SUBSCRIPTION_UPGRADE = "PLAN_UPGRADED"
    SUBSCRIPTION_DOWNGRADE = "PLAN_DOWNGRADED"
    ADDON_PURCHASE = "ADDON_PURCHASED"


class EntityTypes:
    """Legacy entity types"""
    USER = "user"
    JOB_DESCRIPTION = "job_description"
    RESUME = "resume"
    FOLDER = "folder"
    ASSESSMENT = "assessment"
    AI_INTERVIEW = "ai_interview"
    SCORING = "scoring"
    SUBSCRIPTION = "subscription"
    SETTINGS = "settings"


async def log_activity_safe(
    db,  # Not used anymore but kept for compatibility
    user_id: Optional[UUID],
    action: str,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    tenant_id: Optional[UUID] = None,
    user_email: Optional[str] = None,
) -> None:
    """
    Legacy function for backward compatibility.
    Now posts to external API instead of local database.

    SAFE TO CALL - does not affect existing workflows.
    """
    if not tenant_id:
        print(f"[ACTIVITY] No tenant_id provided for action {action}, skipping")
        return

    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email or (details.get("email") if details else None),
        activity_type=action,
        resource_id=str(entity_id) if entity_id else None,
        resource_name=entity_name,
        metadata=details,
        ip_address=ip_address,
        user_agent=user_agent,
    )
