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
