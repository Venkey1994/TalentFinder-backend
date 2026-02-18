"""
AI Interview Models
"""
from sqlalchemy import Column, String, Boolean, Integer, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
import uuid
import enum

from app.database import Base


class AIInterviewStatus(str, enum.Enum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    INVITED = "invited"
    CONSENT_PENDING = "consent_pending"
    SYSTEM_CHECK = "system_check"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class AIInterviewType(str, enum.Enum):
    TECHNICAL = "technical"
    BEHAVIORAL = "behavioral"
    HR = "hr"
    CULTURE_FIT = "culture_fit"
    LEADERSHIP = "leadership"
    PROBLEM_SOLVING = "problem_solving"
    CUSTOM = "custom"


class AIInterviewSession(Base):
    __tablename__ = "ai_interview_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    candidate_name = Column(String(255), nullable=False)
    candidate_email = Column(String(255), nullable=False)
    position = Column(String(255), nullable=False)
    interview_type = Column(Enum(AIInterviewType, native_enum=False), default=AIInterviewType.TECHNICAL)
    duration_minutes = Column(Integer, default=30)
    total_questions = Column(Integer, default=15)
    status = Column(Enum(AIInterviewStatus, native_enum=False), default=AIInterviewStatus.DRAFT)

    # Interview link
    interview_token = Column(UUID(as_uuid=True), default=uuid.uuid4)
    interview_link = Column(Text)

    # Consent fields
    consent_video = Column(Boolean, default=False)
    consent_audio = Column(Boolean, default=False)
    consent_biometric = Column(Boolean, default=False)
    consent_ai_analysis = Column(Boolean, default=False)
    consent_terms = Column(Boolean, default=False)
    consent_accepted_at = Column(DateTime)
    consent_ip = Column(String(50))

    # System check
    system_check_passed = Column(Boolean, default=False)
    system_check_results = Column(JSONB, default=dict)

    # Recording & Options
    recording_enabled = Column(Boolean, default=True)
    send_email_reminder = Column(Boolean, default=True)
    enable_ai_analysis = Column(Boolean, default=True)
    ai_voice_language = Column(String(50), default="English (US)")

    # Custom content
    custom_questions = Column(JSONB, default=list)
    special_instructions = Column(Text)

    # Scoring
    score = Column(DECIMAL(5, 2))
    ai_evaluation = Column(JSONB, default=dict)

    # Invitation tracking
    invitation_sent = Column(Boolean, default=False)
    reminder_sent_at = Column(DateTime)

    # Metadata
    created_by = Column(UUID(as_uuid=True), nullable=False)
    scheduled_at = Column(DateTime)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AIInterviewInvitation(Base):
    __tablename__ = "ai_interview_invitations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    candidate_name = Column(String(255), nullable=False)
    candidate_email = Column(String(255), nullable=False)

    email_sent = Column(Boolean, default=False)
    email_sent_at = Column(DateTime)
    sent_by = Column(UUID(as_uuid=True))

    created_at = Column(DateTime, default=datetime.utcnow)


class AIInterviewSettings(Base):
    __tablename__ = "ai_interview_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)

    default_duration = Column(Integer, default=30)
    ai_voice_language = Column(String(50), default="English (US)")
    auto_record = Column(Boolean, default=True)
    send_reminders = Column(Boolean, default=True)
    ai_sentiment_analysis = Column(Boolean, default=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
