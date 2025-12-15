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

    # JD
    JD_CREATE = "jd_create"
    JD_UPDATE = "jd_update"
    JD_PUBLISH = "jd_publish"
    JD_ARCHIVE = "jd_archive"

    # Resume
    RESUME_UPLOAD = "resume_upload"
    RESUME_DELETE = "resume_delete"
    RESUME_VERSION = "resume_version"

    # Folder
    FOLDER_CREATE = "folder_create"
    FOLDER_DELETE = "folder_delete"

    # Scoring
    SCORING_SUBMIT = "scoring_submit"
    SCORING_COMPLETE = "scoring_complete"

    # AI Match
    AI_MATCH_RUN = "ai_match_run"

    # Assessment
    ASSESSMENT_CREATE = "assessment_create"
    ASSESSMENT_PUBLISH = "assessment_publish"
    ASSESSMENT_INVITE = "assessment_invite"
    ASSESSMENT_START = "assessment_start"
    ASSESSMENT_COMPLETE = "assessment_complete"

    # Export
    EXPORT_EXCEL = "export_excel"
    EXPORT_PDF = "export_pdf"


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    action = Column(Enum(AuditAction), nullable=False)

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
