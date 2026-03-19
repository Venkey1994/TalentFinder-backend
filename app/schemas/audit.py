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
    PASSWORD_CHANGE = "password_change"
    PASSWORD_RESET = "password_reset"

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
    ASSESSMENT_ERROR = "assessment_error"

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
    PAYMENT_METHOD_ADD = "payment_method_add"
    PAYMENT_METHOD_REMOVE = "payment_method_remove"
    PAYMENT_CONFIRMED = "payment_confirmed"
    INVOICE_GENERATED = "invoice_generated"

    # Plan
    PLAN_UPGRADE = "plan_upgrade"
    PLAN_DOWNGRADE = "plan_downgrade"
    PLAN_SELECTION = "plan_selection"
    TENANT_SIGNUP = "tenant_signup"

    # Addon & Usage
    ADDON_PURCHASE = "addon_purchase"
    ADDON_APPROVE = "addon_approve"
    ADDON_REJECT = "addon_reject"
    SEATS_PURCHASE = "seats_purchase"
    USAGE_RECORDED = "usage_recorded"
    UNIT_CONSUME = "unit_consume"

    # Export
    EXPORT_EXCEL = "export_excel"
    EXPORT_PDF = "export_pdf"
    EXPORT_CSV = "export_csv"


class EntityTypeFilter(str, Enum):
    """Entity types for filtering"""
    USER = "user"
    JOB_DESCRIPTION = "job_description"
    RESUME = "resume"
    FOLDER = "folder"
    ASSESSMENT = "assessment"
    ROLE = "role"
    USER_ROLE_ASSIGNMENT = "user_role_assignment"
    USER_INVITATION = "user_invitation"
    PERMISSION = "permission"
    MASTER_DATA = "master_data"
    SETTINGS = "settings"
    SUBSCRIPTION = "subscription"
    # Billing & Usage
    ADDON = "addon"
    BILLING = "billing"
    QUOTA = "quota"
    UNIT_POOL = "unit_pool"
    PAYMENT = "payment"
    INVOICE = "invoice"
    SEATS = "seats"
    PLAN = "plan"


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
