"""
Audit Log Model
"""
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, Text, Enum, Boolean
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import Base, TenantBase


class AuditAction(str, enum.Enum):
    # Auth
    LOGIN = "login"
    LOGOUT = "logout"
    LOGIN_FAILED = "login_failed"
    ACTIVATE_LOGIN = "activate_login"
    PASSWORD_CHANGE = "password_change"
    PASSWORD_RESET = "password_reset"
    PASSWORD_RESET_REQUESTED = "password_reset_requested"
    PASSWORD_RESET_OTP_SENT = "password_reset_otp_sent"
    PASSWORD_RESET_OTP_VERIFIED = "password_reset_otp_verified"
    PASSWORD_RESET_COMPLETED = "password_reset_completed"
    PASSWORD_RESET_FAILED = "password_reset_failed"
    PASSWORD_RESET_RATE_LIMITED = "password_reset_rate_limited"

    # Tenant Signup & Plan Selection (PS01)
    TENANT_SIGNUP = "tenant_signup"
    TENANT_SIGNUP_FAILED = "tenant_signup_failed"
    SIGNUP_EMAIL_VERIFICATION = "signup_email_verification"
    SIGNUP_EMAIL_VERIFICATION_FAILED = "signup_email_verification_failed"
    SIGNUP_REGISTRATION_COMPLETED = "signup_registration_completed"
    SIGNUP_REGISTRATION_FAILED = "signup_registration_failed"
    PLAN_SELECTION = "plan_selection"
    PLAN_SELECTION_FAILED = "plan_selection_failed"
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
    JD_CREATE_FAILED = "jd_create_failed"
    JD_PUBLISH_FAILED = "jd_publish_failed"

    # Resume
    RESUME_UPLOAD = "resume_upload"
    RESUME_BULK_UPLOADED = "resume_bulk_uploaded"
    RESUME_UPDATE = "resume_update"
    RESUME_DELETE = "resume_delete"
    RESUME_VERSION = "resume_version"
    RESUME_MOVE = "resume_move"
    RESUME_VIEWED = "resume_viewed"           # User views resume details
    RESUME_SEARCHED = "resume_searched"       # User searches resumes
    RESUME_DOWNLOADED = "resume_downloaded"   # User downloads resume file

    # Embeddings
    EMBEDDING_GENERATED = "embedding_generated"  # Embedding created successfully
    EMBEDDING_FAILED = "embedding_failed"        # Embedding generation failed
    EMBEDDING_UPDATED = "embedding_updated"      # Embedding regenerated

    # Folder
    FOLDER_CREATE = "folder_create"
    FOLDER_UPDATE = "folder_update"
    FOLDER_DELETE = "folder_delete"

    # Scoring
    SCORING_SUBMIT = "scoring_submit"
    SCORING_COMPLETE = "scoring_complete"
    SCORING_FAILED = "scoring_failed"
    BULK_SCORE = "bulk_score"

    # Duplicate detection & resolution
    DUPLICATE_DETECTED = "duplicate_detected"
    DUPLICATE_RESOLVED = "duplicate_resolved"
    RESUME_BATCH_RETRIED = "resume_batch_retried"
    RESUME_BATCH_CANCELLED = "resume_batch_cancelled"

    # Failed operations
    RESUME_UPLOAD_FAILED = "resume_upload_failed"
    RESUME_MOVE_FAILED = "resume_move_failed"
    SEARCH_FAILED = "search_failed"
    FOLDER_CREATE_FAILED = "folder_create_failed"
    FOLDER_UPDATE_FAILED = "folder_update_failed"
    FOLDER_DELETE_FAILED = "folder_delete_failed"
    QUOTA_EXHAUSTED = "quota_exhausted"

    # AI Match
    AI_MATCH_RUN = "ai_match_run"
    AI_MATCH_FAILED = "ai_match_failed"

    # Assessment
    ASSESSMENT_CREATE = "assessment_create"
    ASSESSMENT_UPDATE = "assessment_update"
    ASSESSMENT_DELETE = "assessment_delete"
    ASSESSMENT_PUBLISH = "assessment_publish"
    ASSESSMENT_INVITE = "assessment_invite"
    ASSESSMENT_START = "assessment_start"
    ASSESSMENT_EXIT = "assessment_exit"  # Candidate exited/abandoned mid-assessment
    ASSESSMENT_COMPLETE = "assessment_complete"
    ASSESSMENT_ERROR = "assessment_error"  # Error during assessment (start/submit/complete)
    ASSESSMENT_EMAIL_BOUNCED = "assessment_email_bounced"  # Invitation email bounced (NDR detected)
    ASSESSMENT_INVITATION_EMAIL_CHANGED = "assessment_invitation_email_changed"  # Recruiter changed bounced email

    # AI Interview
    AI_INTERVIEW_CREATE = "ai_interview_create"
    AI_INTERVIEW_UPDATE = "ai_interview_update"
    AI_INTERVIEW_DELETE = "ai_interview_delete"
    AI_INTERVIEW_PUBLISH = "ai_interview_publish"
    AI_INTERVIEW_ARCHIVE = "ai_interview_archive"
    AI_INTERVIEW_UNARCHIVE = "ai_interview_unarchive"
    AI_INTERVIEW_CLONE = "ai_interview_clone"
    AI_INTERVIEW_INVITE = "ai_interview_invite"
    AI_INTERVIEW_START = "ai_interview_start"
    AI_INTERVIEW_COMPLETE = "ai_interview_complete"
    AI_INTERVIEW_EXIT = "ai_interview_exit"
    AI_INTERVIEW_ERROR = "ai_interview_error"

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

    # Addon & Usage
    ADDON_PURCHASE = "addon_purchase"
    ADDON_PURCHASE_FAILED = "addon_purchase_failed"
    ADDON_APPROVE = "addon_approve"
    ADDON_REJECT = "addon_reject"
    SEATS_PURCHASE = "seats_purchase"
    SEATS_PURCHASE_FAILED = "seats_purchase_failed"
    USAGE_RECORDED = "usage_recorded"
    USAGE_RECORDING_FAILED = "usage_recording_failed"
    UNIT_CONSUME = "unit_consume"
    INVOICE_GENERATED = "invoice_generated"

    # Subscription Activation & Resource Provisioning (PS02)
    SUBSCRIPTION_ACTIVATION = "subscription_activation"
    SUBSCRIPTION_ACTIVATION_FAILED = "subscription_activation_failed"
    RESOURCE_PROVISIONING = "resource_provisioning"
    RESOURCE_PROVISIONING_FAILED = "resource_provisioning_failed"
    PAYMENT_ORDER_CREATED = "payment_order_created"
    PAYMENT_CONFIRMED = "payment_confirmed"
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_PROCESSING_ERROR = "payment_processing_error"
    PAYMENT_REFUNDED = "payment_refunded"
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

    # User Limit Enforcement (RBAC01)
    USER_LIMIT_EXCEEDED = "user_limit_exceeded"
    USER_LIMIT_APPROACHING = "user_limit_approaching"
    USER_LIMIT_NOTIFICATION_SENT = "user_limit_notification_sent"
    USER_COUNT_CHECK = "user_count_check"

    # Tenant Admin Role Configuration (RBAC02)
    TENANT_ADMIN_ASSIGNED = "tenant_admin_assigned"
    TENANT_ADMIN_REVOKED = "tenant_admin_revoked"
    TENANT_ADMIN_ROLE_CONFIGURED = "tenant_admin_role_configured"
    LAST_ADMIN_REVOKE_BLOCKED = "last_admin_revoke_blocked"
    FEATURE_ACCESS_GRANTED = "feature_access_granted"
    FEATURE_ACCESS_REVOKED = "feature_access_revoked"
    FEATURE_ACCESS_BLOCKED_PLAN = "feature_access_blocked_plan"
    TEAM_CREATED = "team_created"
    TEAM_UPDATED = "team_updated"
    TEAM_DELETED = "team_deleted"
    TEAM_MEMBERS_ADDED = "team_members_added"
    TEAM_MEMBER_REMOVED = "team_member_removed"
    TEAM_CREATION_BLOCKED_PLAN = "team_creation_blocked_plan"
    UNIT_VISIBILITY_ACCESSED = "unit_visibility_accessed"
    BILLING_VISIBILITY_ACCESSED = "billing_visibility_accessed"
    ROLE_ASSIGNMENT_CHANGED = "role_assignment_changed"

    # Billing Manager Role (RBAC03)
    BILLING_MANAGER_ASSIGNED = "billing_manager_assigned"
    BILLING_MANAGER_REVOKED = "billing_manager_revoked"
    BILLING_DATA_ACCESSED = "billing_data_accessed"
    INVOICE_VIEWED = "invoice_viewed"
    SUBSCRIPTION_DETAILS_VIEWED = "subscription_details_viewed"
    USAGE_SUMMARY_VIEWED = "usage_summary_viewed"
    BILLING_OPERATION_BLOCKED = "billing_operation_blocked"
    OPERATIONAL_ACTION_BLOCKED = "operational_action_blocked"
    BILLING_PERMISSION_GRANTED = "billing_permission_granted"

    # Standard User Role (RBAC04)
    STANDARD_USER_CREATED = "standard_user_created"
    STANDARD_USER_PERMISSION_GRANTED = "standard_user_permission_granted"
    STANDARD_USER_PERMISSION_REVOKED = "standard_user_permission_revoked"
    STANDARD_USER_ACCESS_DENIED = "standard_user_access_denied"
    STANDARD_USER_ROLE_ASSIGNED = "standard_user_role_assigned"
    FEATURE_ACCESS_DENIED = "feature_access_denied"
    EXPLICIT_PERMISSION_REQUIRED = "explicit_permission_required"

    # Viewer Role - Read-Only Access (RBAC05)
    VIEWER_ROLE_ASSIGNED = "viewer_role_assigned"
    VIEWER_ROLE_REVOKED = "viewer_role_revoked"
    VIEWER_DASHBOARD_ACCESSED = "viewer_dashboard_accessed"
    VIEWER_REPORT_ACCESSED = "viewer_report_accessed"
    VIEWER_ANALYTICS_VIEWED = "viewer_analytics_viewed"
    VIEWER_ACTION_BLOCKED = "viewer_action_blocked"
    VIEWER_MODIFICATION_BLOCKED = "viewer_modification_blocked"
    VIEWER_DOWNLOAD_BLOCKED = "viewer_download_blocked"
    VIEWER_PERMISSION_EXPANSION_BLOCKED = "viewer_permission_expansion_blocked"
    VIEWER_EXPORT_BLOCKED = "viewer_export_blocked"

    # User-Level Feature Permission Assignment (RBAC06)
    FEATURE_FLAG_ASSIGNED = "feature_flag_assigned"
    FEATURE_FLAG_REVOKED = "feature_flag_revoked"
    FEATURE_FLAG_BULK_UPDATE = "feature_flag_bulk_update"
    FEATURE_FLAG_BLOCKED_PLAN = "feature_flag_blocked_plan"
    FEATURE_FLAG_BLOCKED_TENANT_STATUS = "feature_flag_blocked_tenant_status"
    FEATURE_ACCESS_CHECK = "feature_access_check"
    FEATURE_ACCESS_DENIED_FLAG = "feature_access_denied_flag"
    FEATURE_ACCESS_DENIED_PLAN = "feature_access_denied_plan"
    FEATURE_FLAGS_VIEWED = "feature_flags_viewed"
    USER_FEATURE_PERMISSIONS_UPDATED = "user_feature_permissions_updated"

    # Mandatory Permission Dependency Enforcement (RBAC07)
    DEPENDENCY_AUTO_ENABLED = "dependency_auto_enabled"
    DEPENDENCY_REVOKE_BLOCKED = "dependency_revoke_blocked"
    DEPENDENCY_VALIDATION_FAILED = "dependency_validation_failed"
    DEPENDENCY_PLAN_CHECK_FAILED = "dependency_plan_check_failed"
    DEPENDENCY_MATRIX_APPLIED = "dependency_matrix_applied"
    PARENT_PERMISSION_ENABLED = "parent_permission_enabled"
    DEPENDENT_PERMISSIONS_ENABLED = "dependent_permissions_enabled"
    DEPENDENCY_CHAIN_RESOLVED = "dependency_chain_resolved"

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
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # No FK - tenants table is in landlord DB
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    action = Column(Enum(AuditAction, native_enum=False), nullable=False)

    # Related entities
    entity_type = Column(String(50))
    entity_id = Column(String(100))  # Human-readable display ID (e.g. REC-221, INV-REC-221, BATCH-9001)
    candidate_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # Global candidate FK (no FK constraint — candidates table lives in tenant schema)

    # Details
    details = Column(JSONB, default={})
    ip_address = Column(String(50))
    user_agent = Column(Text)

    # Unit consumption
    units_consumed = Column(Integer, default=0)
    unit_type = Column(String(50))  # resume_scoring, assessment

    # AL01 — AC2 mandatory fields
    actor_role = Column(String(50), nullable=True)
    module_type = Column(String(50), nullable=True)
    session_start_time = Column(DateTime(timezone=True), nullable=True)
    interruption_time = Column(DateTime(timezone=True), nullable=True)
    session_end_time = Column(DateTime(timezone=True), nullable=True)
    total_session_duration = Column(Integer, nullable=True)  # seconds
    error_origin = Column(String(20), nullable=True, default="NONE")
    error_code = Column(String(100), nullable=True)
    refund_flag = Column(String(3), nullable=True, default="NO")

    created_at = Column(DateTime(timezone=True), default=tz_now)


# =============================================================================
# IMMUTABLE AUDIT RECORD ENFORCEMENT MODELS
# =============================================================================

class CorrectionType(str, enum.Enum):
    """Types of audit record corrections"""
    DATA_ERROR = "DATA_ERROR"           # Incorrect data was recorded
    SYSTEM_ERROR = "SYSTEM_ERROR"       # System malfunction caused error
    COMPLIANCE_UPDATE = "COMPLIANCE_UPDATE"  # Regulatory requirement
    REVERSAL = "REVERSAL"               # Transaction reversal
    ANNOTATION = "ANNOTATION"           # Additional context/notes
    RECLASSIFICATION = "RECLASSIFICATION"  # Category change


class DataSubjectType(str, enum.Enum):
    """Types of data subjects for compliance"""
    CANDIDATE = "CANDIDATE"
    TENANT_USER = "TENANT_USER"
    TENANT_ADMIN = "TENANT_ADMIN"
    BI_STAFF = "BI_STAFF"


class AuditModificationAttempt(TenantBase):
    """
    Logs attempts to modify immutable audit records.
    This table is populated by database triggers.
    Used for security monitoring and compliance reporting.
    """
    __tablename__ = "audit_modification_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # What was attempted
    table_name = Column(String(100), nullable=False)
    operation = Column(String(20), nullable=False)  # UPDATE, DELETE
    record_id = Column(UUID(as_uuid=True))

    # Who attempted (if available from session)
    attempted_by = Column(String(255))
    client_ip = Column(String(50))

    # Details
    details = Column(JSONB, default={})

    # Timestamp (immutable)
    attempted_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)


class AuditCorrection(TenantBase):
    """
    Immutable record of corrections to audit records.

    When a correction is needed:
    1. Original record is NEVER modified
    2. A new AuditCorrection record is created
    3. The correction links to the original record
    4. Full audit trail is maintained
    """
    __tablename__ = "audit_corrections"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Reference to original record
    original_table = Column(String(100), nullable=False)
    original_record_id = Column(UUID(as_uuid=True), nullable=False)

    # Correction details
    correction_type = Column(Enum(CorrectionType, native_enum=False), nullable=False)
    correction_reason = Column(Text, nullable=False)

    # What was corrected
    field_corrected = Column(String(100))
    original_value = Column(Text)
    corrected_value = Column(Text)

    # Full correction data (for complex corrections)
    correction_data = Column(JSONB, default={})

    # Actor information
    corrected_by_id = Column(UUID(as_uuid=True))
    corrected_by_email = Column(String(255), nullable=False)
    corrected_by_name = Column(String(255))
    corrected_by_role = Column(String(50))

    # Context
    ip_address = Column(String(50))
    user_agent = Column(Text)

    # Approval workflow (for sensitive corrections)
    requires_approval = Column(Boolean, default=False)
    approved_by_id = Column(UUID(as_uuid=True))
    approved_by_email = Column(String(255))
    approved_at = Column(DateTime(timezone=True))
    approval_notes = Column(Text)

    # Timestamp (immutable - no updated_at)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)


class ComplianceMetadata(TenantBase):
    """
    Compliance metadata for audit records.

    Tracks regulatory applicability and retention requirements
    for GDPR, DPDP (India), CCPA, HIPAA, and other regulations.
    """
    __tablename__ = "compliance_metadata"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Reference to audit record
    record_table = Column(String(100), nullable=False)
    record_id = Column(UUID(as_uuid=True), nullable=False)

    # Regulatory applicability flags
    gdpr_applicable = Column(Boolean, default=False)  # EU GDPR
    dpdp_applicable = Column(Boolean, default=False)  # India DPDP Act
    ccpa_applicable = Column(Boolean, default=False)  # California CCPA
    hipaa_applicable = Column(Boolean, default=False)  # US HIPAA

    # Data subject information (for access requests)
    data_subject_email = Column(String(255))
    data_subject_type = Column(Enum(DataSubjectType, native_enum=False), nullable=True)

    # Retention policy
    retention_period_days = Column(Integer, default=2555)  # ~7 years
    retention_expires_at = Column(DateTime(timezone=True))
    retention_hold = Column(Boolean, default=False)  # Legal hold
    retention_hold_reason = Column(Text)

    # Export tracking
    last_exported_at = Column(DateTime(timezone=True))
    export_count = Column(Integer, default=0)

    # Timestamp (immutable)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)
