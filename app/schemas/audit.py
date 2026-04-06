"""
Audit Schemas
"""
from datetime import datetime
from typing import Optional, List, Dict, Any
from uuid import UUID
from pydantic import BaseModel, Field
from enum import Enum


class AuditActionFilter(str, Enum):
    """Audit action types for filtering"""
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

    # Tenant Signup & Plan Selection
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
    RESUME_VIEWED = "resume_viewed"
    RESUME_SEARCHED = "resume_searched"
    RESUME_DOWNLOADED = "resume_downloaded"
    RESUME_UPLOAD_FAILED = "resume_upload_failed"
    RESUME_MOVE_FAILED = "resume_move_failed"

    # Embeddings
    EMBEDDING_GENERATED = "embedding_generated"
    EMBEDDING_FAILED = "embedding_failed"
    EMBEDDING_UPDATED = "embedding_updated"

    # Folder
    FOLDER_CREATE = "folder_create"
    FOLDER_UPDATE = "folder_update"
    FOLDER_DELETE = "folder_delete"
    FOLDER_CREATE_FAILED = "folder_create_failed"
    FOLDER_UPDATE_FAILED = "folder_update_failed"
    FOLDER_DELETE_FAILED = "folder_delete_failed"

    # Scoring
    SCORING_SUBMIT = "scoring_submit"
    SCORING_COMPLETE = "scoring_complete"
    SCORING_FAILED = "scoring_failed"
    BULK_SCORE = "bulk_score"

    # Duplicate detection
    DUPLICATE_DETECTED = "duplicate_detected"
    DUPLICATE_RESOLVED = "duplicate_resolved"
    RESUME_BATCH_RETRIED = "resume_batch_retried"
    RESUME_BATCH_CANCELLED = "resume_batch_cancelled"

    # Failed / quota
    SEARCH_FAILED = "search_failed"
    QUOTA_EXHAUSTED = "quota_exhausted"

    # AI Match
    AI_MATCH_RUN = "ai_match_run"
    AI_MATCH_FAILED = "ai_match_failed"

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

    # Assessment
    ASSESSMENT_CREATE = "assessment_create"
    ASSESSMENT_UPDATE = "assessment_update"
    ASSESSMENT_DELETE = "assessment_delete"
    ASSESSMENT_PUBLISH = "assessment_publish"
    ASSESSMENT_INVITE = "assessment_invite"
    ASSESSMENT_START = "assessment_start"
    ASSESSMENT_EXIT = "assessment_exit"
    ASSESSMENT_COMPLETE = "assessment_complete"
    ASSESSMENT_ERROR = "assessment_error"
    ASSESSMENT_EMAIL_BOUNCED = "assessment_email_bounced"
    ASSESSMENT_INVITATION_EMAIL_CHANGED = "assessment_invitation_email_changed"

    # Master Data
    MASTER_CREATE = "master_create"
    MASTER_UPDATE = "master_update"
    MASTER_DELETE = "master_delete"

    # Settings
    SETTINGS_UPDATE = "settings_update"
    COMPANY_SETTINGS_UPDATE = "company_settings_update"

    # Subscription & Billing
    SUBSCRIPTION_UPGRADE = "subscription_upgrade"
    SUBSCRIPTION_DOWNGRADE = "subscription_downgrade"
    SUBSCRIPTION_CANCEL = "subscription_cancel"
    SUBSCRIPTION_ACTIVATION = "subscription_activation"
    SUBSCRIPTION_ACTIVATION_FAILED = "subscription_activation_failed"
    PAYMENT_METHOD_ADD = "payment_method_add"
    PAYMENT_METHOD_REMOVE = "payment_method_remove"
    PAYMENT_ORDER_CREATED = "payment_order_created"
    PAYMENT_CONFIRMED = "payment_confirmed"
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_PROCESSING_ERROR = "payment_processing_error"
    PAYMENT_REFUNDED = "payment_refunded"
    INVOICE_GENERATED = "invoice_generated"
    RESOURCE_PROVISIONING = "resource_provisioning"
    RESOURCE_PROVISIONING_FAILED = "resource_provisioning_failed"
    ACTIVATION_FAILED = "activation_failed"
    ACTIVATION_ALERT_SENT = "activation_alert_sent"

    # Plan
    PLAN_UPGRADE = "plan_upgrade"
    PLAN_UPGRADE_IMMEDIATE = "plan_upgrade_immediate"
    PLAN_UPGRADE_FAILED = "plan_upgrade_failed"
    PLAN_DOWNGRADE = "plan_downgrade"
    PLAN_EXPIRED = "plan_expired"
    PLAN_RENEWED = "plan_renewed"
    RESOURCE_LIMITS_INCREASED = "resource_limits_increased"
    UPGRADE_NOTIFICATION_SENT = "upgrade_notification_sent"
    DOWNGRADE_NOTIFICATION_SENT = "downgrade_notification_sent"

    # Tenant Lifecycle
    TENANT_CREATED = "tenant_created"
    TENANT_ACTIVATED = "tenant_activated"
    TENANT_SUSPENDED = "tenant_suspended"
    TENANT_UNSUSPENDED = "tenant_unsuspended"
    TENANT_EXPIRED = "tenant_expired"
    TENANT_REACTIVATED = "tenant_reactivated"
    TENANT_DELETED = "tenant_deleted"
    EXPIRY_WARNING_SENT = "expiry_warning_sent"
    EXPIRY_NOTIFICATION_SENT = "expiry_notification_sent"

    # Access Blocking (PS04)
    ACCESS_BLOCKED_SUSPENDED = "access_blocked_suspended"
    ACCESS_BLOCKED_EXPIRED = "access_blocked_expired"
    ACCESS_BLOCKED_INACTIVE = "access_blocked_inactive"

    # Read-Only Enforcement (PS06)
    READ_ONLY_MODE_ENABLED = "read_only_mode_enabled"
    READ_ONLY_MODE_DISABLED = "read_only_mode_disabled"
    ACTION_BLOCKED_READ_ONLY = "action_blocked_read_only"
    UPLOAD_BLOCKED_READ_ONLY = "upload_blocked_read_only"
    USAGE_VIOLATION_DETECTED = "usage_violation_detected"
    COMPLIANCE_RESTORED = "compliance_restored"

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

    # RBAC
    TENANT_ADMIN_ASSIGNED = "tenant_admin_assigned"
    TENANT_ADMIN_REVOKED = "tenant_admin_revoked"
    FEATURE_ACCESS_GRANTED = "feature_access_granted"
    FEATURE_ACCESS_REVOKED = "feature_access_revoked"
    FEATURE_ACCESS_BLOCKED_PLAN = "feature_access_blocked_plan"
    FEATURE_ACCESS_DENIED = "feature_access_denied"
    TEAM_CREATED = "team_created"
    TEAM_UPDATED = "team_updated"
    TEAM_DELETED = "team_deleted"
    TEAM_MEMBERS_ADDED = "team_members_added"
    TEAM_MEMBER_REMOVED = "team_member_removed"
    ROLE_ASSIGNMENT_CHANGED = "role_assignment_changed"
    FEATURE_FLAG_ASSIGNED = "feature_flag_assigned"
    FEATURE_FLAG_REVOKED = "feature_flag_revoked"
    FEATURE_FLAG_BULK_UPDATE = "feature_flag_bulk_update"

    # Export
    EXPORT_EXCEL = "export_excel"
    EXPORT_PDF = "export_pdf"
    EXPORT_CSV = "export_csv"

    # Generic
    VIEW = "view"
    SEARCH = "search"


class EntityTypeFilter(str, Enum):
    """Entity types for filtering"""
    # Users & Roles
    USER = "user"
    ROLE = "role"
    USER_ROLE_ASSIGNMENT = "user_role_assignment"
    USER_INVITATION = "user_invitation"
    USER_INVITATION_BULK = "user_invitation_bulk"
    USER_LIMITS = "user_limits"
    USER_SESSION = "user_session"
    USER_COLUMN_PREFERENCE = "user_column_preference"
    PERMISSION = "permission"
    TEAM = "team"
    VIEWER_ACCESS = "viewer_access"
    # Tenant & Signup
    TENANT = "tenant"
    SIGNUP = "signup"
    # JD & Jobs
    JOB_DESCRIPTION = "job_description"
    # Resume
    RESUME = "resume"
    RESUME_BATCH = "resume_batch"
    RESUME_BATCH_ITEM = "resume_batch_item"
    RESUME_SCORE = "resume_score"
    FOLDER = "folder"
    # Assessment
    ASSESSMENT = "assessment"
    ASSESSMENT_ATTEMPT = "assessment_attempt"
    ASSESSMENT_INVITATION = "assessment_invitation"
    ASSESSMENT_INVITATION_BULK = "assessment_invitation_bulk"
    ASSESSMENT_REPORT = "assessment_report"
    ASSESSMENT_REPORT_BULK = "assessment_report_bulk"
    ASSESSMENT_RESULTS_BULK = "assessment_results_bulk"
    # AI Interview
    AI_INTERVIEW = "ai_interview"
    AI_INTERVIEW_SESSION = "ai_interview_session"
    AI_INTERVIEW_SESSION_BULK = "ai_interview_session_bulk"
    # AI Match
    AI_TALENT_MATCH_SESSION = "ai_talent_match_session"
    # Settings & Master
    MASTER_DATA = "master_data"
    SETTINGS = "settings"
    # Subscription & Billing
    SUBSCRIPTION = "subscription"
    SUBSCRIPTION_ORDER = "subscription_order"
    PLAN = "plan"
    PAYMENT = "payment"
    INVOICE = "invoice"
    BILLING = "billing"
    BILLING_INFO = "billing_info"
    # Addon & Usage
    ADDON = "addon"
    ADDON_ORDER = "addon_order"
    ADDON_PURCHASE = "addon_purchase"
    SEATS = "seats"
    QUOTA = "quota"
    UNIT_POOL = "unit_pool"
    CONSUMPTION_METRICS = "consumption_metrics"
    # Other
    EXPORT = "export"
    DISPUTE = "dispute"
    INTERNAL_TICKET = "internal_ticket"
    CHAT_MESSAGE = "chat_message"
    WEBHOOK = "webhook"


class AuditLogResponse(BaseModel):
    """Response model for a single audit log entry"""
    id: str
    tenant_id: Optional[str] = None
    user_id: Optional[str] = None
    user_display_id: Optional[str] = None
    user_name: Optional[str] = None
    user_email: Optional[str] = None
    action: str
    action_label: str
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    units_consumed: int = 0
    unit_type: Optional[str] = None
    # Unit consumption tracking fields (from unit_consumption_logs)
    consumption_status: Optional[str] = None  # SUCCESS, FAILED, INSUFFICIENT_UNITS, etc.
    balance_before: Optional[float] = None    # Available units before action
    balance_after: Optional[float] = None     # Available units after action
    # AL01 AC2 fields
    actor_role: Optional[str] = None
    module_type: Optional[str] = None
    session_start_time: Optional[str] = None
    interruption_time: Optional[str] = None
    session_end_time: Optional[str] = None
    total_session_duration: Optional[int] = None
    error_origin: Optional[str] = "NONE"
    error_code: Optional[str] = None
    refund_flag: Optional[str] = "NO"
    candidate_cid: Optional[str] = None
    created_at: Optional[str] = None

    class Config:
        from_attributes = True


class AuditLogListResponse(BaseModel):
    """Response model for paginated audit logs"""
    items: List[AuditLogResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class AuditStatsResponse(BaseModel):
    """Response model for audit statistics"""
    period_days: int
    total_actions: int
    actions_by_type: Dict[str, int]
    actions_by_entity: Dict[str, int]
    top_active_users: List[Dict[str, Any]]


class AuditLogFilter(BaseModel):
    """Filter parameters for audit logs"""
    action: Optional[AuditActionFilter] = None
    entity_type: Optional[EntityTypeFilter] = None
    entity_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    ip_address: Optional[str] = None
    search: Optional[str] = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=100)


class EntityHistoryRequest(BaseModel):
    """Request for entity history"""
    entity_type: EntityTypeFilter
    entity_id: UUID
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
