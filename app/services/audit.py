"""
Audit Service
Handles logging and retrieval of audit trail events
"""
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, desc
from sqlalchemy.orm import selectinload
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, List, Dict, Any
from uuid import UUID
import logging

from app.models.audit import AuditLog, AuditAction
from app.models.user import User
from app.dependencies import normalize_ip
from app.utils.privacy import mask_audit_details

logger = logging.getLogger(__name__)

# Module-level cache: engines where audit_logs.entity_id has been migrated to VARCHAR(100)
_entity_id_migrated: set = set()


async def _ensure_entity_id_varchar(db) -> None:
    """
    Self-healing: ALTER audit_logs.entity_id UUID → VARCHAR(100) if needed.
    Runs at most once per engine+schema (cached in _entity_id_migrated).

    Cache key MUST include the active schema: in SCHEMA-isolation tenancies every
    tenant shares the same engine URL but uses a different search_path, so a
    per-URL key would let tenant A's migration mark all other tenants as done,
    leaving their schemas still UUID-typed.
    """
    from sqlalchemy import text as _text
    try:
        engine = db.sync_session.get_bind()
        url_key = str(engine.url)
    except Exception:
        url_key = "default"
    # Resolve the active schema so each tenant schema is migrated independently
    try:
        _schema_result = await db.execute(_text("SELECT current_schema()"))
        _schema = _schema_result.scalar() or "public"
    except Exception:
        _schema = "unknown"
    key = f"{url_key}#{_schema}"
    if key in _entity_id_migrated:
        return
    try:
        await db.execute(_text(
            "ALTER TABLE audit_logs ALTER COLUMN entity_id TYPE VARCHAR(100) USING entity_id::text"
        ))
        await db.commit()
        logger.info(f"Self-healing: audit_logs.entity_id migrated to VARCHAR(100) in schema '{_schema}'")
    except Exception as e:
        # Column may already be VARCHAR, or DDL not permitted — safe to ignore
        logger.debug(f"_ensure_entity_id_varchar (schema={_schema}): {e}")
    _entity_id_migrated.add(key)


# Map Python enum values to PostgreSQL enum values (landlord DB has uppercase)
PYTHON_TO_PG_ACTION_MAP = {
    # Authentication - map to landlord's uppercase enum values
    "login": "LOGIN_SUCCESS",
    "logout": "LOGOUT",
    "login_failed": "LOGIN_FAILED",
    "activate_login": "LOGIN_SUCCESS",
    "password_change": "PASSWORD_CHANGED",
    "password_reset": "PASSWORD_RESET_COMPLETED",
    "password_reset_requested": "PASSWORD_RESET_REQUESTED",
    "password_reset_otp_sent": "PASSWORD_RESET_REQUESTED",  # Map to closest
    "password_reset_otp_verified": "PASSWORD_RESET_REQUESTED",  # Map to closest
    "password_reset_completed": "PASSWORD_RESET_COMPLETED",
    "password_reset_failed": "LOGIN_FAILED",  # Map to closest
    "password_reset_rate_limited": "LOGIN_FAILED",  # Map to closest
    # User management
    "user_create": "ADMIN_USER_CREATED",
    "user_update": "ADMIN_USER_UPDATED",
    "user_delete": "ADMIN_USER_DELETED",
    "user_activate": "ADMIN_USER_UPDATED",
    "user_deactivate": "ADMIN_USER_UPDATED",
    "user_invite": "ADMIN_USER_CREATED",
    "user_role_change": "ADMIN_ROLE_CHANGED",
    # Roles
    "role_create": "ADMIN_ROLE_CHANGED",
    "role_update": "ADMIN_ROLE_CHANGED",
    "role_delete": "ADMIN_ROLE_CHANGED",
    "permission_update": "USER_PERMISSIONS_UPDATED",
    # Settings
    "settings_update": "SETTINGS_CHANGED",
    "company_settings_update": "CONFIG_UPDATED",
    # Subscription
    "subscription_upgrade": "SUBSCRIPTION_PLAN_CHANGED",
    "subscription_downgrade": "SUBSCRIPTION_PLAN_CHANGED",
    "subscription_cancel": "SUBSCRIPTION_CANCELLED",
    # Resources (JD, Resume, etc.) - map to generic resource actions
    "jd_create": "RESOURCE_CREATED",
    "jd_update": "RESOURCE_UPDATED",
    "jd_delete": "RESOURCE_DELETED",
    "jd_publish": "RESOURCE_UPDATED",
    "jd_archive": "RESOURCE_UPDATED",
    "resume_upload": "RESOURCE_CREATED",
    "resume_update": "RESOURCE_UPDATED",
    "resume_delete": "RESOURCE_DELETED",
    "resume_version": "RESOURCE_CREATED",
    "resume_move": "RESOURCE_UPDATED",
    "folder_create": "RESOURCE_CREATED",
    "folder_update": "RESOURCE_UPDATED",
    "folder_delete": "RESOURCE_DELETED",
    "assessment_create": "RESOURCE_CREATED",
    "assessment_update": "RESOURCE_UPDATED",
    "assessment_delete": "RESOURCE_DELETED",
    "assessment_publish": "RESOURCE_UPDATED",
    "assessment_invite": "RESOURCE_UPDATED",
    "assessment_start": "RESOURCE_VIEWED",
    "assessment_complete": "RESOURCE_UPDATED",
    "scoring_submit": "RESOURCE_CREATED",
    "scoring_complete": "RESOURCE_UPDATED",
    "scoring_failed": "RESOURCE_UPDATED",
    "bulk_score": "RESOURCE_CREATED",
    "duplicate_detected": "RESOURCE_VIEWED",
    "duplicate_resolved": "RESOURCE_UPDATED",
    "resume_upload_failed": "RESOURCE_CREATED",
    "resume_move_failed": "RESOURCE_UPDATED",
    "search_failed": "RESOURCE_VIEWED",
    "folder_create_failed": "RESOURCE_CREATED",
    "folder_update_failed": "RESOURCE_UPDATED",
    "folder_delete_failed": "RESOURCE_DELETED",
    "quota_exhausted": "RESOURCE_VIEWED",
    "ai_match_run": "RESOURCE_CREATED",
    "ai_match_failed": "RESOURCE_CREATED",
    "master_create": "RESOURCE_CREATED",
    "master_update": "RESOURCE_UPDATED",
    "master_delete": "RESOURCE_DELETED",
    # Exports
    "export_excel": "RESOURCE_VIEWED",
    "export_pdf": "RESOURCE_VIEWED",
    "export_csv": "RESOURCE_VIEWED",
    # Generic
    "view": "RESOURCE_VIEWED",
    "search": "RESOURCE_VIEWED",
    # Teams
    "team_created": "TEAM_CREATED",
    "team_updated": "TEAM_UPDATED",
    "team_deleted": "TEAM_DELETED",
    "team_members_added": "TEAM_UPDATED",
    "team_member_removed": "TEAM_UPDATED",
    "team_creation_blocked_plan": "TEAM_CREATION_BLOCKED_PLAN",
    # Tenant & Signup
    "tenant_signup": "TENANT_SIGNUP",
    "tenant_signup_failed": "TENANT_SIGNUP_FAILED",
    "signup_email_verification": "SIGNUP_EMAIL_VERIFICATION",
    "signup_email_verification_failed": "SIGNUP_EMAIL_VERIFICATION_FAILED",
    "signup_registration_completed": "SIGNUP_REGISTRATION_COMPLETED",
    "signup_registration_failed": "SIGNUP_REGISTRATION_FAILED",
    "plan_selection": "PLAN_SELECTION",
    "plan_selection_failed": "PLAN_SELECTION_FAILED",
    "subscription_activation": "SUBSCRIPTION_ACTIVATION",
    "subscription_activation_failed": "SUBSCRIPTION_ACTIVATION_FAILED",
    "resource_provisioning": "RESOURCE_PROVISIONING",
    "resource_provisioning_failed": "RESOURCE_PROVISIONING_FAILED",
    "payment_confirmed": "PAYMENT_CONFIRMED",
    "payment_failed": "PAYMENT_FAILED",
    "payment_processing_error": "PAYMENT_PROCESSING_ERROR",
    "activation_failed": "ACTIVATION_FAILED",
    # Tenant admin
    "tenant_admin_assigned": "TENANT_ADMIN_ASSIGNED",
    "tenant_admin_revoked": "TENANT_ADMIN_REVOKED",
    "tenant_admin_role_configured": "TENANT_ADMIN_ROLE_CONFIGURED",
    "last_admin_revoke_blocked": "LAST_ADMIN_REVOKE_BLOCKED",
    # Billing
    "billing_manager_assigned": "BILLING_MANAGER_ASSIGNED",
    "billing_manager_revoked": "BILLING_MANAGER_REVOKED",
    "billing_data_accessed": "BILLING_DATA_ACCESSED",
    "invoice_viewed": "INVOICE_VIEWED",
    "subscription_details_viewed": "SUBSCRIPTION_DETAILS_VIEWED",
    "usage_summary_viewed": "USAGE_SUMMARY_VIEWED",
    "billing_operation_blocked": "BILLING_OPERATION_BLOCKED",
    "operational_action_blocked": "OPERATIONAL_ACTION_BLOCKED",
    "billing_permission_granted": "BILLING_PERMISSION_GRANTED",
    # Addon & Usage
    "addon_purchase": "ADDON_PURCHASE",
    "addon_purchase_failed": "ADDON_PURCHASE_FAILED",
    "seats_purchase": "SEATS_PURCHASE",
    "seats_purchase_failed": "SEATS_PURCHASE_FAILED",
    "usage_recorded": "USAGE_RECORDED",
    "usage_recording_failed": "USAGE_RECORDING_FAILED",
    # Viewer role
    "viewer_role_assigned": "VIEWER_ROLE_ASSIGNED",
    "viewer_role_revoked": "VIEWER_ROLE_REVOKED",
    "viewer_dashboard_accessed": "RESOURCE_VIEWED",
    "viewer_report_accessed": "RESOURCE_VIEWED",
    "viewer_analytics_viewed": "RESOURCE_VIEWED",
    "viewer_action_blocked": "VIEWER_ACCESS_DENIED",
    "viewer_modification_blocked": "VIEWER_ACCESS_DENIED",
    "viewer_download_blocked": "VIEWER_EXPORT_BLOCKED",
    "viewer_permission_expansion_blocked": "VIEWER_ACCESS_DENIED",
    "viewer_export_blocked": "VIEWER_EXPORT_BLOCKED",
    # Standard user
    "standard_user_created": "STANDARD_USER_CREATED",
    "standard_user_permission_granted": "STANDARD_USER_PERMISSION_GRANTED",
    "standard_user_permission_revoked": "STANDARD_USER_PERMISSION_REVOKED",
    "standard_user_access_denied": "STANDARD_USER_ACCESS_DENIED",
    "standard_user_role_assigned": "STANDARD_USER_ROLE_ASSIGNED",
    "feature_access_denied": "FEATURE_ACCESS_DENIED",
    "explicit_permission_required": "EXPLICIT_PERMISSION_REQUIRED",
    # Feature flags
    "feature_access_granted": "FEATURE_ACCESS_GRANTED",
    "feature_access_revoked": "FEATURE_ACCESS_REVOKED",
    "feature_access_blocked_plan": "FEATURE_ACCESS_BLOCKED_PLAN",
    "feature_flag_assigned": "FEATURE_FLAG_ENABLED",
    "feature_flag_revoked": "FEATURE_FLAG_DISABLED",
    "feature_flag_bulk_update": "FEATURE_FLAGS_BULK_UPDATED",
    "feature_flag_blocked_plan": "FEATURE_BLOCKED_BY_PLAN",
    "feature_flags_viewed": "FEATURE_FLAGS_VIEWED",
    # Dependencies
    "dependency_auto_enabled": "DEPENDENCY_AUTO_ENABLED",
    "dependency_revoke_blocked": "DEPENDENCY_REVOKE_BLOCKED",
    "dependency_validation_failed": "DEPENDENCY_VALIDATION_FAILED",
    "dependency_plan_check_failed": "DEPENDENCY_PLAN_CHECK_FAILED",
    "dependency_matrix_applied": "DEPENDENCY_MATRIX_APPLIED",
    "parent_permission_enabled": "PARENT_PERMISSION_ENABLED",
    "dependent_permissions_enabled": "DEPENDENT_PERMISSIONS_ENABLED",
    "dependency_chain_resolved": "DEPENDENCY_CHAIN_RESOLVED",
    # User limits
    "user_limit_exceeded": "USER_LIMIT_EXCEEDED",
    "user_limit_approaching": "USER_LIMIT_WARNING",
    "user_limit_notification_sent": "USER_LIMIT_WARNING",
    "user_count_check": "USER_COUNT_CHECK",
    # Access blocked
    "access_blocked_suspended": "ACCESS_BLOCKED_SUSPENDED",
    "access_blocked_expired": "ACCESS_BLOCKED_EXPIRED",
    "access_blocked_inactive": "ACCESS_BLOCKED_INACTIVE",
    # Unit visibility
    "unit_visibility_accessed": "UNIT_VISIBILITY_ACCESSED",
    "billing_visibility_accessed": "BILLING_VISIBILITY_ACCESSED",
    "role_assignment_changed": "ROLE_ASSIGNMENT_CHANGED",
}

def get_pg_action(python_action: str) -> str:
    """Convert Python action value to PostgreSQL enum value."""
    return PYTHON_TO_PG_ACTION_MAP.get(python_action, "RESOURCE_VIEWED")

# Map Python category values to PostgreSQL enum values (uppercase)
PYTHON_TO_PG_CATEGORY_MAP = {
    "authentication": "AUTHENTICATION",
    "authorization": "AUTHORIZATION",
    "data_access": "DATA_ACCESS",
    "system": "SYSTEM_OPERATIONS",
    "compliance": "COMPLIANCE",
    "security": "SECURITY",
}

def get_pg_category(python_category: str) -> str:
    """Convert Python category value to PostgreSQL enum value."""
    return PYTHON_TO_PG_CATEGORY_MAP.get(python_category, "DATA_ACCESS")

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
    "bulk_score": "data_access",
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
    "tenant_signup_failed": "compliance",
    "signup_email_verification": "authentication",
    "signup_email_verification_failed": "authentication",
    "signup_registration_completed": "compliance",
    "signup_registration_failed": "compliance",
    "plan_selection": "compliance",
    "plan_selection_failed": "compliance",
    "billing_cycle_selection": "compliance",
    "subscription_upgrade": "compliance",
    "subscription_downgrade": "compliance",
    "subscription_cancel": "compliance",
    "subscription_activation": "compliance",
    "subscription_activation_failed": "compliance",
    "resource_provisioning": "compliance",
    "resource_provisioning_failed": "compliance",
    "payment_confirmed": "compliance",
    "payment_failed": "compliance",
    "payment_processing_error": "compliance",
    "activation_failed": "compliance",
    "downgrade_notification_sent": "compliance",
    # Addon & Usage
    "addon_purchase": "compliance",
    "addon_purchase_failed": "compliance",
    "seats_purchase": "compliance",
    "seats_purchase_failed": "compliance",
    "usage_recorded": "data_access",
    "usage_recording_failed": "data_access",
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


# ─── AL01: Auto-derive module_type from action prefix ───────────────
ACTION_MODULE_MAP = {
    # Authentication
    "login": "authentication", "logout": "authentication", "login_failed": "authentication",
    "activate_login": "authentication",
    "password_change": "authentication", "password_reset": "authentication",
    "password_reset_requested": "authentication", "password_reset_otp_sent": "authentication",
    "password_reset_otp_verified": "authentication", "password_reset_completed": "authentication",
    "password_reset_failed": "authentication", "password_reset_rate_limited": "authentication",
    # Signup
    "tenant_signup": "signup", "tenant_signup_failed": "signup",
    "signup_email_verification": "signup", "signup_email_verification_failed": "signup",
    "signup_registration_completed": "signup", "signup_registration_failed": "signup",
    "plan_selection": "signup", "plan_selection_failed": "signup",
    "billing_cycle_selection": "signup",
    # User management
    "user_create": "user_management", "user_update": "user_management",
    "user_delete": "user_management", "user_activate": "user_management",
    "user_deactivate": "user_management", "user_invite": "user_management",
    "user_role_change": "user_management",
    # RBAC
    "role_create": "rbac", "role_update": "rbac", "role_delete": "rbac",
    "permission_update": "rbac",
    "tenant_admin_assigned": "rbac", "tenant_admin_revoked": "rbac",
    "tenant_admin_role_configured": "rbac", "last_admin_revoke_blocked": "rbac",
    "billing_manager_assigned": "rbac", "billing_manager_revoked": "rbac",
    "viewer_role_assigned": "rbac", "viewer_role_revoked": "rbac",
    "standard_user_created": "rbac", "standard_user_role_assigned": "rbac",
    "role_assignment_changed": "rbac",
    # Feature flags & permissions
    "feature_access_granted": "feature_management", "feature_access_revoked": "feature_management",
    "feature_access_blocked_plan": "feature_management",
    "feature_flag_assigned": "feature_management", "feature_flag_revoked": "feature_management",
    "feature_flag_bulk_update": "feature_management",
    "feature_flag_blocked_plan": "feature_management",
    "feature_flags_viewed": "feature_management",
    "dependency_auto_enabled": "feature_management", "dependency_revoke_blocked": "feature_management",
    # JD
    "jd_create": "job_management", "jd_update": "job_management",
    "jd_delete": "job_management", "jd_publish": "job_management",
    "jd_archive": "job_management",
    "jd_create_failed": "job_management", "jd_publish_failed": "job_management",
    # Resume
    "resume_upload": "resume_management", "resume_bulk_uploaded": "resume_management",
    "resume_update": "resume_management", "resume_delete": "resume_management",
    "resume_version": "resume_management", "resume_move": "resume_management",
    "resume_viewed": "resume_management", "resume_searched": "resume_management",
    "resume_downloaded": "resume_management",
    "resume_upload_failed": "resume_management", "resume_move_failed": "resume_management",
    "resume_batch_retried": "resume_management", "resume_batch_cancelled": "resume_management",
    "duplicate_detected": "resume_management", "duplicate_resolved": "resume_management",
    # Embedding
    "embedding_generated": "ai_processing", "embedding_failed": "ai_processing",
    "embedding_updated": "ai_processing",
    # Folder
    "folder_create": "folder_management", "folder_update": "folder_management",
    "folder_delete": "folder_management",
    "folder_create_failed": "folder_management", "folder_update_failed": "folder_management",
    "folder_delete_failed": "folder_management",
    # Scoring
    "scoring_submit": "resume_scoring", "scoring_complete": "resume_scoring",
    "scoring_failed": "resume_scoring", "bulk_score": "resume_scoring",
    # AI Match
    "ai_match_run": "ai_talent_match", "ai_match_failed": "ai_talent_match",
    # Assessment
    "assessment_create": "assessment", "assessment_update": "assessment",
    "assessment_delete": "assessment", "assessment_publish": "assessment",
    "assessment_invite": "assessment", "assessment_start": "assessment",
    "assessment_exit": "assessment", "assessment_complete": "assessment",
    "assessment_error": "assessment",
    # AI Interview
    "ai_interview_create": "ai_interview", "ai_interview_update": "ai_interview",
    "ai_interview_delete": "ai_interview", "ai_interview_publish": "ai_interview",
    "ai_interview_archive": "ai_interview", "ai_interview_unarchive": "ai_interview",
    "ai_interview_clone": "ai_interview", "ai_interview_invite": "ai_interview",
    "ai_interview_start": "ai_interview", "ai_interview_complete": "ai_interview",
    "ai_interview_exit": "ai_interview", "ai_interview_error": "ai_interview",
    # Subscription & billing
    "subscription_upgrade": "billing", "subscription_downgrade": "billing",
    "subscription_cancel": "billing", "subscription_activation": "billing",
    "subscription_activation_failed": "billing",
    "payment_order_created": "billing", "payment_confirmed": "billing",
    "payment_failed": "billing", "payment_processing_error": "billing",
    "payment_refunded": "billing", "payment_method_add": "billing",
    "payment_method_remove": "billing",
    # Addon & usage
    "addon_purchase": "billing", "addon_purchase_failed": "billing",
    "addon_approve": "billing", "addon_reject": "billing",
    "seats_purchase": "billing", "seats_purchase_failed": "billing",
    "usage_recorded": "usage_tracking", "usage_recording_failed": "usage_tracking",
    "unit_consume": "usage_tracking", "invoice_generated": "billing",
    "quota_exhausted": "usage_tracking",
    # Tenant lifecycle
    "tenant_created": "tenant_lifecycle", "tenant_activated": "tenant_lifecycle",
    "tenant_suspended": "tenant_lifecycle", "tenant_unsuspended": "tenant_lifecycle",
    "tenant_expired": "tenant_lifecycle", "tenant_reactivated": "tenant_lifecycle",
    "tenant_deleted": "tenant_lifecycle",
    "plan_expired": "tenant_lifecycle", "plan_renewed": "tenant_lifecycle",
    "plan_upgrade": "tenant_lifecycle", "plan_downgrade": "tenant_lifecycle",
    # Access blocked
    "access_blocked_suspended": "access_control", "access_blocked_expired": "access_control",
    "access_blocked_inactive": "access_control",
    "action_blocked_read_only": "access_control", "upload_blocked_read_only": "access_control",
    # Settings
    "settings_update": "settings", "company_settings_update": "settings",
    # Teams
    "team_created": "team_management", "team_updated": "team_management",
    "team_deleted": "team_management", "team_members_added": "team_management",
    "team_member_removed": "team_management",
    # Export
    "export_excel": "reports_export", "export_pdf": "reports_export", "export_csv": "reports_export",
    # Master data
    "master_create": "master_data", "master_update": "master_data", "master_delete": "master_data",
    # Assessment (additional)
    "assessment_email_bounced": "assessment",
    "assessment_invitation_email_changed": "assessment",
    # User limits (RBAC01)
    "user_limit_exceeded": "user_management", "user_limit_approaching": "user_management",
    "user_limit_notification_sent": "user_management", "user_count_check": "user_management",
    # RBAC / access control (additional)
    "standard_user_permission_granted": "rbac", "standard_user_permission_revoked": "rbac",
    "standard_user_access_denied": "rbac", "feature_access_denied": "rbac",
    "explicit_permission_required": "rbac",
    "viewer_dashboard_accessed": "rbac", "viewer_report_accessed": "rbac",
    "viewer_analytics_viewed": "rbac", "viewer_action_blocked": "rbac",
    "viewer_modification_blocked": "rbac", "viewer_download_blocked": "rbac",
    "viewer_permission_expansion_blocked": "rbac", "viewer_export_blocked": "rbac",
    "unit_visibility_accessed": "rbac", "billing_visibility_accessed": "rbac",
    "billing_permission_granted": "rbac",
    "billing_operation_blocked": "billing", "operational_action_blocked": "billing",
    # Feature management (additional)
    "feature_flag_blocked_tenant_status": "feature_management",
    "feature_access_check": "feature_management",
    "feature_access_denied_flag": "feature_management", "feature_access_denied_plan": "feature_management",
    "user_feature_permissions_updated": "feature_management",
    "dependency_validation_failed": "feature_management", "dependency_plan_check_failed": "feature_management",
    "dependency_matrix_applied": "feature_management",
    "parent_permission_enabled": "feature_management", "dependent_permissions_enabled": "feature_management",
    "dependency_chain_resolved": "feature_management",
    # Team (additional)
    "team_creation_blocked_plan": "team_management",
    # Billing / access (additional)
    "billing_data_accessed": "billing", "invoice_viewed": "billing",
    "subscription_details_viewed": "billing", "usage_summary_viewed": "billing",
    # Tenant lifecycle (additional)
    "resource_provisioning": "tenant_lifecycle", "resource_provisioning_failed": "tenant_lifecycle",
    "expiry_warning_sent": "tenant_lifecycle", "expiry_notification_sent": "tenant_lifecycle",
    "plan_upgrade_immediate": "tenant_lifecycle", "plan_upgrade_failed": "tenant_lifecycle",
    "resource_limits_increased": "tenant_lifecycle", "upgrade_notification_sent": "tenant_lifecycle",
    "downgrade_notification_sent": "tenant_lifecycle",
    # Billing activation
    "activation_failed": "billing", "activation_alert_sent": "billing",
    # Access / compliance
    "read_only_mode_enabled": "access_control", "read_only_mode_disabled": "access_control",
    "usage_compliance_check": "usage_tracking", "usage_violation_detected": "usage_tracking",
    "compliance_restored": "usage_tracking",
    # Search failures
    "search_failed": "resume_management",
    # Generic
    "view": "general", "search": "general",
}


def get_module_for_action(action_value: str) -> str:
    """Auto-derive module_type from action. Defaults to 'general'."""
    return ACTION_MODULE_MAP.get(action_value, "general")


class AuditService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def log_action(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID],
        action: AuditAction,
        entity_type: Optional[str] = None,
        entity_id: Optional[Any] = None,
        details: Optional[Dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        units_consumed: int = 0,
        unit_type: Optional[str] = None,
        auto_commit: bool = True,
        # AL01 AC2 fields
        actor_role: Optional[str] = None,
        module_type: Optional[str] = None,
        session_start_time: Optional[datetime] = None,
        interruption_time: Optional[datetime] = None,
        session_end_time: Optional[datetime] = None,
        total_session_duration: Optional[int] = None,
        error_origin: Optional[str] = "NONE",
        error_code: Optional[str] = None,
        refund_flag: Optional[str] = "NO",
        candidate_id: Optional[UUID] = None,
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

        # Normalize IPv6-mapped IPv4 addresses (e.g. ::ffff:192.168.1.1 -> 192.168.1.1)
        if ip_address:
            ip_address = normalize_ip(ip_address)

        audit_id = uuid_module.uuid4()
        details_json = json.dumps(details or {})

        # Get action value as lowercase string (all audit_logs.action columns are now varchar)
        action_str = action.value if hasattr(action, 'value') else str(action)
        action_str = action_str.lower()

        # AL01: Auto-derive module_type from action if not provided, then normalize to uppercase
        if not module_type:
            module_type = get_module_for_action(action_str)
        module_type = module_type.upper() if module_type else None

        # AL01: Auto-derive error_origin for failure actions when not explicitly set
        if error_origin == "NONE" and any(
            suffix in action_str for suffix in ("_failed", "_error", "_blocked", "_denied", "_exhausted")
        ):
            error_origin = "SYSTEM"

        # Auto-generate human-readable display ID when entity_id is a raw UUID or None
        entity_id_str: Optional[str] = str(entity_id) if entity_id else None
        if entity_type and tenant_id:
            from app.utils.entity_display_id import build_audit_entity_id as _build_eid, is_uuid as _is_uuid
            _raw_uuid: Optional[str] = None
            if entity_id_str is None:
                # No entity_id — let build_audit_entity_id use its counter fallback
                _raw_uuid = None
                _should_build = True
            elif _is_uuid(entity_id_str):
                # Caller passed a raw UUID — use it as lookup hint
                _raw_uuid = entity_id_str
                _should_build = True
            else:
                # Already a display ID (e.g. "REC-221") — use as-is
                _should_build = False
            if _should_build:
                try:
                    _display_id = await _build_eid(
                        self.db, tenant_id, entity_type,
                        entity_uuid=_raw_uuid,
                    )
                    if _display_id:
                        entity_id_str = _display_id
                except Exception:
                    pass  # Keep original value on any lookup failure

        print(f"[AUDIT-DEBUG] Inserting audit log: action={action_str}, entity_type={entity_type}, entity_id={entity_id_str}, tenant_id={tenant_id}")

        # Skip audit logging if no tenant_id - can't track audit without knowing the tenant
        if tenant_id is None:
            print(f"[AUDIT-DEBUG] Skipping audit log - no tenant_id provided")
            return None

        # Determine category based on action type
        # Valid values: SYSTEM_OPERATIONS, DATA_ACCESS, AUTHENTICATION
        if "usage" in action_str.lower() or unit_type:
            category = "SYSTEM_OPERATIONS"  # Usage tracking is a system operation
        elif "login" in action_str.lower() or "auth" in action_str.lower():
            category = "AUTHENTICATION"
        else:
            category = "DATA_ACCESS"

        from sqlalchemy import text as _text

        # Self-healing: ensure entity_id column is VARCHAR(100), not UUID
        await _ensure_entity_id_varchar(self.db)

        sql = _text("""
            INSERT INTO audit_logs (
                id, tenant_id, user_id, action, entity_type, entity_id,
                details, ip_address, user_agent, units_consumed, unit_type, category,
                actor_role, module_type, session_start_time, interruption_time,
                session_end_time, total_session_duration, error_origin, error_code,
                refund_flag, candidate_id, created_at
            ) VALUES (
                CAST(:audit_id AS uuid),
                CAST(:tenant_id AS uuid),
                CAST(:user_id AS uuid),
                :action,
                :entity_type,
                CAST(:entity_id AS TEXT),
                CAST(:details AS jsonb),
                :ip_address,
                :user_agent,
                :units_consumed,
                :unit_type,
                :category,
                :actor_role,
                :module_type,
                :session_start_time,
                :interruption_time,
                :session_end_time,
                :total_session_duration,
                :error_origin,
                :error_code,
                :refund_flag,
                CAST(:candidate_id AS uuid),
                :created_at
            )
        """)
        sql_params = {
            "audit_id": str(audit_id),
            "tenant_id": str(tenant_id) if tenant_id else None,
            "user_id": str(user_id) if user_id else None,
            "action": action_str,
            "entity_type": entity_type,
            "entity_id": entity_id_str,
            "details": details_json,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "units_consumed": units_consumed or 0,
            "unit_type": unit_type,
            "category": category,
            "actor_role": actor_role,
            "module_type": module_type,
            "session_start_time": session_start_time,
            "interruption_time": interruption_time,
            "session_end_time": session_end_time,
            "total_session_duration": total_session_duration,
            "error_origin": error_origin or "NONE",
            "error_code": error_code,
            "refund_flag": refund_flag or "NO",
            "candidate_id": str(candidate_id) if candidate_id else None,
            "created_at": tz_now(),
        }

        max_retries = 3
        last_error = None
        for attempt_num in range(1, max_retries + 1):
            try:
                print(f"[AUDIT-DEBUG] Inserting audit log into tenant database (attempt {attempt_num}/{max_retries})")
                await self.db.execute(sql, sql_params)
                print(f"[AUDIT-DEBUG] Insert executed for action={action_str}")

                if auto_commit:
                    await self.db.commit()
                    print(f"[AUDIT-DEBUG] Transaction committed")
                last_error = None
                break  # Success
            except Exception as e:
                last_error = e
                print(f"[AUDIT-ERROR] Attempt {attempt_num}/{max_retries} failed to insert audit log: {type(e).__name__}: {e}")
                import traceback
                print(f"[AUDIT-ERROR] Traceback: {traceback.format_exc()}")
                # Rollback to recover the transaction from aborted state
                try:
                    await self.db.rollback()
                    print(f"[AUDIT-ERROR] Transaction rolled back to recover session (attempt {attempt_num})")
                except Exception as rb_err:
                    print(f"[AUDIT-ERROR] Rollback also failed: {rb_err}")
                    break  # Can't recover session, stop retrying
                if attempt_num < max_retries:
                    import asyncio
                    await asyncio.sleep(0.1 * attempt_num)  # Brief backoff before retry

        if last_error is not None:
            print(f"[AUDIT-ALERT] ⚠️ AUDIT LOGGING FAILURE — all {max_retries} retry attempts exhausted for action={action_str}. "
                  f"Audit record DROPPED. Review database connectivity and schema availability. Last error: {last_error}")
            # Don't raise - let the main operation succeed even if audit fails
            return None

        # Create AuditLog object to return
        audit_log = AuditLog(
            id=audit_id,
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id_str,
            details=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
            units_consumed=units_consumed,
            unit_type=unit_type,
            actor_role=actor_role,
            module_type=module_type,
            session_start_time=session_start_time,
            interruption_time=interruption_time,
            session_end_time=session_end_time,
            total_session_duration=total_session_duration,
            error_origin=error_origin or "NONE",
            error_code=error_code,
            refund_flag=refund_flag or "NO",
        )

        logger.info(f"Audit: {action_str} by user {user_id} on {entity_type}/{entity_id}")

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
        candidate_email: Optional[str] = None,
        jd_id: Optional[str] = None,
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
        # Use 'a.' prefix for table alias in joined query
        conditions = ["(a.tenant_id = CAST(:tenant_id AS uuid) OR a.tenant_id IS NULL)"]
        params = {"tenant_id": str(tenant_id)}

        if action:
            conditions.append("a.action = :action")
            params["action"] = action.value

        if entity_type:
            conditions.append("a.entity_type = :entity_type")
            params["entity_type"] = entity_type

        if entity_id:
            conditions.append("a.entity_id = :entity_id")
            params["entity_id"] = str(entity_id)

        if user_id:
            conditions.append("a.user_id = :user_id")
            params["user_id"] = str(user_id)

        if start_date:
            # Cast created_at to timestamp without timezone for comparison with naive datetime
            conditions.append("a.created_at::timestamp >= :start_date")
            # Strip timezone from input date for consistent comparison
            start_date_naive = start_date.replace(tzinfo=None) if start_date.tzinfo else start_date
            params["start_date"] = start_date_naive

        if end_date:
            # Cast created_at to timestamp without timezone for comparison with naive datetime
            conditions.append("a.created_at::timestamp <= :end_date")
            # Strip timezone from input date for consistent comparison
            end_date_naive = end_date.replace(tzinfo=None) if end_date.tzinfo else end_date
            params["end_date"] = end_date_naive

        if ip_address:
            conditions.append("a.ip_address = :ip_address")
            params["ip_address"] = ip_address

        if search:
            conditions.append(
                "(a.action ILIKE :search OR a.entity_type ILIKE :search OR a.details::text ILIKE :search)"
            )
            params["search"] = f"%{search}%"

        if candidate_email:
            conditions.append("a.details->>'candidate_email' ILIKE :candidate_email")
            params["candidate_email"] = f"%{candidate_email}%"

        if jd_id:
            conditions.append("a.details->>'jd_id' = :jd_id")
            params["jd_id"] = str(jd_id)

        where_clause = " AND ".join(conditions)
        # Create a version without table alias for count query
        where_clause_no_alias = where_clause.replace('a.', '')

        # Count total
        count_sql = f"SELECT COUNT(*) FROM audit_logs WHERE {where_clause_no_alias}"
        print(f"[AUDIT-QUERY] Count SQL: {count_sql}")
        print(f"[AUDIT-QUERY] Params: {params}")
        count_result = await self.db.execute(text(count_sql), params)
        total = count_result.scalar() or 0
        print(f"[AUDIT-QUERY] Total count: {total}")

        # Get paginated results
        offset = (page - 1) * page_size
        params["limit"] = page_size
        params["offset"] = offset

        # Check if unit_consumption_logs table exists AND is in current search_path
        # (avoids transaction abort from cross-schema JOIN)
        # NOTE: unit_consumption_logs is in main DB public schema, not accessible from tenant schemas
        ucl_check = await self.db.execute(text("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_name = 'unit_consumption_logs'
                AND table_schema = ANY(current_schemas(false))
            )
        """))
        has_ucl_table = ucl_check.scalar()

        # AL01 AC2 columns to include in SELECT
        ac2_cols = """,
                       a.actor_role, a.module_type, a.session_start_time, a.interruption_time,
                       a.session_end_time, a.total_session_duration, a.error_origin, a.error_code, a.refund_flag"""

        if has_ucl_table:
            # Join with unit_consumption_logs and candidates to get balance/CID data
            query_sql = f"""
                SELECT a.id, a.tenant_id, a.user_id, a.action, a.entity_type, a.entity_id,
                       a.details, a.ip_address, a.user_agent, a.units_consumed, a.unit_type, a.created_at,
                       c.status as consumption_status, c.balance_before, c.balance_after,
                       cand.cid as candidate_cid{ac2_cols}
                FROM audit_logs a
                LEFT JOIN unit_consumption_logs c ON c.audit_log_id = a.id
                LEFT JOIN candidates cand ON cand.id = a.candidate_id
                WHERE {where_clause}
                ORDER BY a.created_at DESC
                LIMIT :limit OFFSET :offset
            """
            result = await self.db.execute(text(query_sql), params)
            audit_logs = result.fetchall()
            print(f"[AUDIT-QUERY] Fetched {len(audit_logs)} rows (with unit consumption data)")
        else:
            # Query without the join - will return None for consumption fields
            query_sql_simple = f"""
                SELECT a.id, a.tenant_id, a.user_id, a.action, a.entity_type, a.entity_id,
                       a.details, a.ip_address, a.user_agent, a.units_consumed, a.unit_type, a.created_at,
                       NULL::text as consumption_status, NULL::numeric as balance_before, NULL::numeric as balance_after,
                       cand.cid as candidate_cid{ac2_cols}
                FROM audit_logs a
                LEFT JOIN candidates cand ON cand.id = a.candidate_id
                WHERE {where_clause}
                ORDER BY a.created_at DESC
                LIMIT :limit OFFSET :offset
            """
            result = await self.db.execute(text(query_sql_simple), params)
            audit_logs = result.fetchall()
            print(f"[AUDIT-QUERY] Fetched {len(audit_logs)} rows (without unit consumption data)")

        # Fetch user information for the logs
        user_ids = [log.user_id for log in audit_logs if log.user_id]
        users_dict = {}

        if user_ids:
            # Use raw SQL for users too since we're in tenant schema
            user_ids_str = [str(uid) for uid in user_ids]
            users_result = await self.db.execute(
                text("SELECT id, full_name, email, user_display_id FROM users WHERE id = ANY(:user_ids)"),
                {"user_ids": user_ids_str}
            )
            for row in users_result.fetchall():
                users_dict[str(row.id)] = {"name": row.full_name, "email": row.email, "user_display_id": getattr(row, 'user_display_id', None)}

        # Build response
        logs_with_users = []
        for log in audit_logs:
            user = users_dict.get(str(log.user_id)) if log.user_id else None
            user_name = "System"
            user_email = None
            is_candidate_actor = (log.actor_role or "").lower() == "candidate"
            if user:
                user_name = user.get("name") or user.get("email") or "Unknown User"
                user_email = user.get("email")
            elif log.details and "candidate_name" in log.details:
                # For candidate actions (assessment, AI interview) — show masked candidate name
                user_name = log.details["candidate_name"]
                user_email = log.details.get("candidate_email")
            elif is_candidate_actor:
                user_name = "Candidate"

            action_value = log.action if isinstance(log.action, str) else str(log.action)
            logs_with_users.append({
                "id": str(log.id),
                "tenant_id": str(log.tenant_id) if log.tenant_id else None,
                "user_id": str(log.user_id) if log.user_id else None,
                "user_display_id": user.get("user_display_id") if user else ("CID" if is_candidate_actor else None),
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
                # Unit consumption tracking fields from joined unit_consumption_logs
                "consumption_status": log.consumption_status if hasattr(log, 'consumption_status') else None,
                "balance_before": float(log.balance_before) if hasattr(log, 'balance_before') and log.balance_before is not None else None,
                "balance_after": float(log.balance_after) if hasattr(log, 'balance_after') and log.balance_after is not None else None,
                # AL01 AC2 fields
                "actor_role": getattr(log, 'actor_role', None),
                "module_type": getattr(log, 'module_type', None),
                "session_start_time": log.session_start_time.isoformat() if getattr(log, 'session_start_time', None) else None,
                "interruption_time": log.interruption_time.isoformat() if getattr(log, 'interruption_time', None) else None,
                "session_end_time": log.session_end_time.isoformat() if getattr(log, 'session_end_time', None) else None,
                "total_session_duration": getattr(log, 'total_session_duration', None),
                "error_origin": getattr(log, 'error_origin', 'NONE'),
                "error_code": getattr(log, 'error_code', None),
                "refund_flag": getattr(log, 'refund_flag', 'NO'),
                "candidate_cid": getattr(log, 'candidate_cid', None),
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
        start_date = tz_now() - timedelta(days=days)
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

        start_date = tz_now() - timedelta(days=days)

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
            AuditAction.RESUME_BULK_UPLOADED: "Resumes bulk uploaded",
            AuditAction.RESUME_UPDATE: "Resume updated",
            AuditAction.RESUME_DELETE: "Resume deleted",
            AuditAction.RESUME_VERSION: "Resume version created",
            AuditAction.RESUME_MOVE: "Resume moved",
            AuditAction.FOLDER_CREATE: "Folder created",
            AuditAction.FOLDER_UPDATE: "Folder updated",
            AuditAction.FOLDER_DELETE: "Folder deleted",
            AuditAction.SCORING_SUBMIT: "Scoring submitted",
            AuditAction.SCORING_COMPLETE: "Scoring completed",
            AuditAction.SCORING_FAILED: "Scoring failed",
            AuditAction.BULK_SCORE: "Bulk resume scoring",
            AuditAction.RESUME_UPLOAD_FAILED: "Resume upload failed",
            AuditAction.QUOTA_EXHAUSTED: "Quota exhausted",
            AuditAction.AI_MATCH_RUN: "AI matching executed",
            AuditAction.ASSESSMENT_CREATE: "Assessment created",
            AuditAction.ASSESSMENT_UPDATE: "Assessment updated",
            AuditAction.ASSESSMENT_DELETE: "Assessment deleted",
            AuditAction.ASSESSMENT_PUBLISH: "Assessment published",
            AuditAction.ASSESSMENT_INVITE: "Assessment invitation sent",
            AuditAction.ASSESSMENT_START: "Assessment started",
            AuditAction.ASSESSMENT_COMPLETE: "Assessment completed",
            AuditAction.ASSESSMENT_ERROR: "Assessment error",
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
            AuditAction.ADDON_PURCHASE: "Addon purchased",
            AuditAction.USAGE_RECORDED: "Usage recorded",
        }
        return labels.get(action, action.value.replace("_", " ").title())

    def _get_action_label_str(self, action_str: str) -> str:
        """
        Get a human-readable label for an action string.
        Used when reading from raw SQL where action is a string, not enum.
        """
        labels = {
            # Auth
            "login": "User logged in",
            "logout": "User logged out",
            "login_failed": "Login attempt failed",
            "activate_login": "Account activated and logged in",
            "password_change": "Password changed",
            "password_reset": "Password reset",
            "password_reset_requested": "Password reset requested",
            "password_reset_otp_sent": "Password reset OTP sent",
            "password_reset_otp_verified": "Password reset OTP verified",
            "password_reset_completed": "Password reset completed",
            "password_reset_failed": "Password reset failed",
            "password_reset_rate_limited": "Password reset rate limited",
            # Tenant Signup & Plan Selection
            "tenant_signup": "Tenant signed up",
            "tenant_signup_failed": "Tenant signup failed",
            "signup_email_verification": "Signup email verification",
            "signup_email_verification_failed": "Signup email verification failed",
            "signup_registration_completed": "Signup registration completed",
            "signup_registration_failed": "Signup registration failed",
            "plan_selection": "Plan selected",
            "plan_selection_failed": "Plan selection failed",
            "billing_cycle_selection": "Billing cycle selected",
            # User Management
            "user_create": "User created",
            "user_update": "User updated",
            "user_delete": "User deleted",
            "user_activate": "User activated",
            "user_deactivate": "User deactivated",
            "user_invite": "User invited",
            "user_role_change": "User role changed",
            # Role & Permission
            "role_create": "Role created",
            "role_update": "Role updated",
            "role_delete": "Role deleted",
            "permission_update": "Permission updated",
            "role_assignment_changed": "Role assignment changed",
            # JD
            "jd_create": "Job description created",
            "jd_update": "Job description updated",
            "jd_delete": "Job description deleted",
            "jd_publish": "Job description published",
            "jd_archive": "Job description archived",
            "jd_create_failed": "Job description creation failed",
            "jd_publish_failed": "Job description publish failed",
            # Resume
            "resume_upload": "Resume uploaded",
            "resume_bulk_uploaded": "Resumes bulk uploaded",
            "resume_update": "Resume updated",
            "resume_delete": "Resume deleted",
            "resume_version": "Resume version created",
            "resume_move": "Resume moved",
            "resume_viewed": "Resume viewed",
            "resume_searched": "Resume searched",
            "resume_downloaded": "Resume downloaded",
            "resume_upload_failed": "Resume upload failed",
            "resume_move_failed": "Resume move failed",
            # Embeddings
            "embedding_generated": "Embedding generated",
            "embedding_failed": "Embedding generation failed",
            "embedding_updated": "Embedding updated",
            # Folder
            "folder_create": "Folder created",
            "folder_update": "Folder updated",
            "folder_delete": "Folder deleted",
            "folder_create_failed": "Folder creation failed",
            "folder_update_failed": "Folder update failed",
            "folder_delete_failed": "Folder deletion failed",
            # Scoring
            "scoring_submit": "Scoring submitted",
            "scoring_complete": "Scoring completed",
            "scoring_failed": "Scoring failed",
            "bulk_score": "Bulk resume scoring",
            # Duplicate detection
            "duplicate_detected": "Duplicate detected",
            "duplicate_resolved": "Duplicate resolved",
            "resume_batch_retried": "Resume batch retried",
            "resume_batch_cancelled": "Resume batch cancelled",
            # Failed / quota
            "search_failed": "Search failed",
            "quota_exhausted": "Quota exhausted",
            # AI Match
            "ai_match_run": "AI matching executed",
            "ai_match_failed": "AI matching failed",
            # AI Interview
            "ai_interview_create": "AI interview created",
            "ai_interview_update": "AI interview updated",
            "ai_interview_delete": "AI interview deleted",
            "ai_interview_publish": "AI interview published",
            "ai_interview_archive": "AI interview archived",
            "ai_interview_unarchive": "AI interview unarchived",
            "ai_interview_clone": "AI interview cloned",
            "ai_interview_invite": "AI interview invitation sent",
            "ai_interview_start": "AI interview started",
            "ai_interview_complete": "AI interview completed",
            "ai_interview_exit": "AI interview exited",
            "ai_interview_error": "AI interview error",
            # Assessment
            "assessment_create": "Assessment created",
            "assessment_update": "Assessment updated",
            "assessment_delete": "Assessment deleted",
            "assessment_publish": "Assessment published",
            "assessment_invite": "Assessment invitation sent",
            "assessment_start": "Assessment started",
            "assessment_exit": "Assessment exited",
            "assessment_complete": "Assessment completed",
            "assessment_error": "Assessment error",
            "assessment_email_bounced": "Assessment invitation email bounced",
            "assessment_invitation_email_changed": "Assessment invitation email changed",
            # Master Data
            "master_create": "Master data created",
            "master_update": "Master data updated",
            "master_delete": "Master data deleted",
            # Settings
            "settings_update": "Settings updated",
            "company_settings_update": "Company settings updated",
            # Subscription & Billing
            "subscription_upgrade": "Subscription upgraded",
            "subscription_downgrade": "Subscription downgraded",
            "subscription_cancel": "Subscription cancelled",
            "subscription_activation": "Subscription activated",
            "subscription_activation_failed": "Subscription activation failed",
            "payment_method_add": "Payment method added",
            "payment_method_remove": "Payment method removed",
            "payment_order_created": "Payment order created",
            "payment_confirmed": "Payment confirmed",
            "payment_failed": "Payment failed",
            "payment_processing_error": "Payment processing error",
            "payment_refunded": "Payment refunded",
            "invoice_generated": "Invoice generated",
            "resource_provisioning": "Resources provisioned",
            "resource_provisioning_failed": "Resource provisioning failed",
            "activation_failed": "Activation failed",
            "activation_alert_sent": "Activation alert sent",
            # Plan
            "plan_upgrade": "Plan upgraded",
            "plan_upgrade_immediate": "Plan upgraded immediately",
            "plan_upgrade_failed": "Plan upgrade failed",
            "plan_downgrade": "Plan downgraded",
            "plan_expired": "Plan expired",
            "plan_renewed": "Plan renewed",
            "resource_limits_increased": "Resource limits increased",
            "upgrade_notification_sent": "Upgrade notification sent",
            "downgrade_notification_sent": "Downgrade notification sent",
            # Tenant Lifecycle
            "tenant_created": "Tenant created",
            "tenant_activated": "Tenant activated",
            "tenant_suspended": "Tenant suspended",
            "tenant_unsuspended": "Tenant unsuspended",
            "tenant_expired": "Tenant expired",
            "tenant_reactivated": "Tenant reactivated",
            "tenant_deleted": "Tenant deleted",
            "expiry_warning_sent": "Expiry warning sent",
            "expiry_notification_sent": "Expiry notification sent",
            # Access Blocking
            "access_blocked_suspended": "Access blocked (suspended)",
            "access_blocked_expired": "Access blocked (expired)",
            "access_blocked_inactive": "Access blocked (inactive)",
            # Read-Only Enforcement
            "read_only_mode_enabled": "Read-only mode enabled",
            "read_only_mode_disabled": "Read-only mode disabled",
            "action_blocked_read_only": "Action blocked (read-only mode)",
            "upload_blocked_read_only": "Upload blocked (read-only mode)",
            "usage_violation_detected": "Usage violation detected",
            "compliance_restored": "Compliance restored",
            # Addon & Usage
            "addon_purchase": "Addon purchased",
            "addon_purchase_failed": "Addon purchase failed",
            "addon_approve": "Addon approved",
            "addon_reject": "Addon rejected",
            "seats_purchase": "Seats purchased",
            "seats_purchase_failed": "Seats purchase failed",
            "usage_recorded": "Usage recorded",
            "usage_recording_failed": "Usage recording failed",
            "unit_consume": "Unit consumed",
            # RBAC
            "tenant_admin_assigned": "Tenant admin assigned",
            "tenant_admin_revoked": "Tenant admin revoked",
            "feature_access_granted": "Feature access granted",
            "feature_access_revoked": "Feature access revoked",
            "feature_access_blocked_plan": "Feature access blocked by plan",
            "feature_access_denied": "Feature access denied",
            "team_created": "Team created",
            "team_updated": "Team updated",
            "team_deleted": "Team deleted",
            "team_members_added": "Team members added",
            "team_member_removed": "Team member removed",
            "feature_flag_assigned": "Feature flag assigned",
            "feature_flag_revoked": "Feature flag revoked",
            "feature_flag_bulk_update": "Feature flags bulk updated",
            # Export
            "export_excel": "Data exported to Excel",
            "export_pdf": "Data exported to PDF",
            "export_csv": "Data exported to CSV",
            # Generic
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
    entity_id: Optional[Any] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    units_consumed: int = 0,
    unit_type: Optional[str] = None,
    auto_commit: bool = False,
    # AL01 AC2 fields
    actor_role: Optional[str] = None,
    module_type: Optional[str] = None,
    session_start_time: Optional[datetime] = None,
    interruption_time: Optional[datetime] = None,
    session_end_time: Optional[datetime] = None,
    total_session_duration: Optional[int] = None,
    error_origin: Optional[str] = "NONE",
    error_code: Optional[str] = None,
    refund_flag: Optional[str] = "NO",
    candidate_id: Optional[UUID] = None,
) -> AuditLog:
    """
    Convenience function to log an audit action.

    Args:
        units_consumed: Number of units consumed (for billing/usage tracking)
        unit_type: Type of unit consumed (RS, AS, AIU, RU, etc.)
        auto_commit: Whether to commit the transaction (default: False for use within existing transactions)
    """
    service = AuditService(db)
    return await service.log_action(
        tenant_id=tenant_id,
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=mask_audit_details(details) if details else details,
        ip_address=ip_address,
        user_agent=user_agent,
        units_consumed=units_consumed,
        unit_type=unit_type,
        auto_commit=auto_commit,
        actor_role=actor_role,
        module_type=module_type,
        session_start_time=session_start_time,
        interruption_time=interruption_time,
        session_end_time=session_end_time,
        total_session_duration=total_session_duration,
        error_origin=error_origin,
        error_code=error_code,
        refund_flag=refund_flag,
        candidate_id=candidate_id,
    )
