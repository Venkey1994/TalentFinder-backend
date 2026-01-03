"""
Audit Log Model
"""
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, Text, Enum
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
import uuid
import enum

from app.database import Base


class AuditAction(str, enum.Enum):
    # Auth
    LOGIN = "login"
    LOGOUT = "logout"
    LOGIN_FAILED = "login_failed"
    PASSWORD_CHANGE = "password_change"
    PASSWORD_RESET = "password_reset"

    # Tenant Signup & Plan Selection (PS01)
    TENANT_SIGNUP = "tenant_signup"
    PLAN_SELECTION = "plan_selection"
    BILLING_CYCLE_SELECTION = "billing_cycle_selection"

    # User Management
    USER_CREATE = "user_create"
    USER_UPDATE = "user_update"
    USER_DELETE = "user_delete"
    USER_ACTIVATE = "user_activate"
    USER_DEACTIVATE = "user_deactivate"
    USER_INVITE = "user_invite"
    USER_ROLE_CHANGE = "user_role_change"

    # Role & Permission
    ROLE_CREATE = "role_create"
    ROLE_UPDATE = "role_update"
    ROLE_DELETE = "role_delete"
    PERMISSION_UPDATE = "permission_update"

    # JD
    JD_CREATE = "jd_create"
    JD_UPDATE = "jd_update"
    JD_DELETE = "jd_delete"
    JD_PUBLISH = "jd_publish"
    JD_ARCHIVE = "jd_archive"

    # Resume
    RESUME_UPLOAD = "resume_upload"
    RESUME_UPDATE = "resume_update"
    RESUME_DELETE = "resume_delete"
    RESUME_VERSION = "resume_version"
    RESUME_MOVE = "resume_move"

    # Folder
    FOLDER_CREATE = "folder_create"
    FOLDER_UPDATE = "folder_update"
    FOLDER_DELETE = "folder_delete"

    # Scoring
    SCORING_SUBMIT = "scoring_submit"
    SCORING_COMPLETE = "scoring_complete"

    # AI Match
    AI_MATCH_RUN = "ai_match_run"

    # Assessment
    ASSESSMENT_CREATE = "assessment_create"
    ASSESSMENT_UPDATE = "assessment_update"
    ASSESSMENT_DELETE = "assessment_delete"
    ASSESSMENT_PUBLISH = "assessment_publish"
    ASSESSMENT_INVITE = "assessment_invite"
    ASSESSMENT_START = "assessment_start"
    ASSESSMENT_COMPLETE = "assessment_complete"

    # Master Data
    MASTER_CREATE = "master_create"
    MASTER_UPDATE = "master_update"
    MASTER_DELETE = "master_delete"

    # Settings
    SETTINGS_UPDATE = "settings_update"
    COMPANY_SETTINGS_UPDATE = "company_settings_update"

    # Subscription
    SUBSCRIPTION_UPGRADE = "subscription_upgrade"
    SUBSCRIPTION_DOWNGRADE = "subscription_downgrade"
    SUBSCRIPTION_CANCEL = "subscription_cancel"
    PAYMENT_METHOD_ADD = "payment_method_add"
    PAYMENT_METHOD_REMOVE = "payment_method_remove"

    # Subscription Activation & Resource Provisioning (PS02)
    SUBSCRIPTION_ACTIVATION = "subscription_activation"
    RESOURCE_PROVISIONING = "resource_provisioning"
    PAYMENT_CONFIRMED = "payment_confirmed"
    PAYMENT_FAILED = "payment_failed"
    ACTIVATION_FAILED = "activation_failed"
    ACTIVATION_ALERT_SENT = "activation_alert_sent"

    # Tenant Lifecycle (PS03)
    TENANT_CREATED = "tenant_created"
    TENANT_ACTIVATED = "tenant_activated"
    TENANT_SUSPENDED = "tenant_suspended"
    TENANT_UNSUSPENDED = "tenant_unsuspended"
    TENANT_EXPIRED = "tenant_expired"
    TENANT_REACTIVATED = "tenant_reactivated"
    TENANT_DELETED = "tenant_deleted"
    PLAN_EXPIRED = "plan_expired"
    PLAN_RENEWED = "plan_renewed"
    EXPIRY_WARNING_SENT = "expiry_warning_sent"
    EXPIRY_NOTIFICATION_SENT = "expiry_notification_sent"

    # Tenant Status Enforcement (PS04)
    ACCESS_BLOCKED_SUSPENDED = "access_blocked_suspended"
    ACCESS_BLOCKED_EXPIRED = "access_blocked_expired"
    ACCESS_BLOCKED_INACTIVE = "access_blocked_inactive"

    # Plan Upgrade Handling (PS05)
    PLAN_UPGRADE = "plan_upgrade"
    PLAN_UPGRADE_IMMEDIATE = "plan_upgrade_immediate"
    PLAN_UPGRADE_FAILED = "plan_upgrade_failed"
    RESOURCE_LIMITS_INCREASED = "resource_limits_increased"
    UPGRADE_NOTIFICATION_SENT = "upgrade_notification_sent"

    # Downgrade Read-Only Enforcement (PS06)
    PLAN_DOWNGRADE = "plan_downgrade"
    READ_ONLY_MODE_ENABLED = "read_only_mode_enabled"
    READ_ONLY_MODE_DISABLED = "read_only_mode_disabled"
    ACTION_BLOCKED_READ_ONLY = "action_blocked_read_only"
    UPLOAD_BLOCKED_READ_ONLY = "upload_blocked_read_only"
    USAGE_COMPLIANCE_CHECK = "usage_compliance_check"
    USAGE_VIOLATION_DETECTED = "usage_violation_detected"
    COMPLIANCE_RESTORED = "compliance_restored"
    DOWNGRADE_NOTIFICATION_SENT = "downgrade_notification_sent"

    # Export
    EXPORT_EXCEL = "export_excel"
    EXPORT_PDF = "export_pdf"
    EXPORT_CSV = "export_csv"

    # Generic
    VIEW = "view"
    SEARCH = "search"


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    action = Column(Enum(AuditAction, native_enum=False), nullable=False)

    # Related entities
    entity_type = Column(String(50))
    entity_id = Column(UUID(as_uuid=True))

    # Details
    details = Column(JSONB, default={})
    ip_address = Column(String(50))
    user_agent = Column(Text)

    # Unit consumption
    units_consumed = Column(Integer, default=0)
    unit_type = Column(String(50))  # resume_scoring, assessment

    created_at = Column(DateTime, default=datetime.utcnow)
