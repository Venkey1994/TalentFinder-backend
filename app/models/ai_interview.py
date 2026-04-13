"""
AI Interview Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase as Base


class AIInterviewStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    SCHEDULED = "scheduled"
    INVITED = "invited"
    CONSENT_PENDING = "consent_pending"
    SYSTEM_CHECK = "system_check"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    ARCHIVED = "archived"


class AIInterviewType(str, enum.Enum):
    TECHNICAL = "technical"
    BEHAVIORAL = "behavioral"
    HR = "hr"
    CULTURE_FIT = "culture_fit"
    LEADERSHIP = "leadership"
    PROBLEM_SOLVING = "problem_solving"
    MUST_HAVE_SKILLS = "must_have_skills"
    NICE_TO_HAVE_SKILLS = "nice_to_have_skills"
    CUSTOM = "custom"


class AIInterviewSession(Base):
    __tablename__ = "ai_interview_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    # JD link (optional for backward compat)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="SET NULL"), nullable=True)

    # Global Candidate ID — FK to candidates table (assigned on invite)
    candidate_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # no ORM FK — candidates table lives in tenant schema

    # Candidate resume link (optional — lookup by email if not set)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True)

    # Human-readable sequential ID (e.g., "AI-001", "AI-002") — assigned on publish
    display_id = Column(String(20), nullable=True, index=True)

    # JD metadata snapshot (captured at creation time)
    jd_title = Column(String(255), nullable=True)
    jd_experience_level = Column(String(50), nullable=True)
    jd_location = Column(String(255), nullable=True)
    jd_must_have_skills = Column(JSONB, nullable=True)
    jd_nice_to_have_skills = Column(JSONB, nullable=True)
    jd_version = Column(Integer, nullable=True)  # JD version at time of config creation
    jd_description = Column(Text, nullable=True)  # Snapshotted at creation — immune to live JD edits

    # Multi-round configuration (JSONB list of round definitions)
    rounds_config = Column(JSONB, nullable=True)

    # Config-first support: configs have no candidate, child sessions reference parent config
    config_id = Column(UUID(as_uuid=True), ForeignKey("ai_interview_sessions.id", ondelete="SET NULL"), nullable=True)

    candidate_name = Column(String(255), nullable=True, default="")
    candidate_email = Column(String(255), nullable=True, default="")
    position = Column(String(255), nullable=True, default="")
    interview_type = Column(Enum(AIInterviewType, native_enum=False), default=AIInterviewType.TECHNICAL)
    duration_minutes = Column(Integer, default=30)
    total_questions = Column(Integer, default=15)
    version = Column(Integer, default=1)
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

    # Language selection
    available_languages = Column(JSONB, default=lambda: ["English"])
    selected_language = Column(String(50), nullable=True)

    # Custom content
    custom_questions = Column(JSONB, default=list)
    special_instructions = Column(Text)

    # Identity verification
    identity_name = Column(String(255), nullable=True)
    identity_verified = Column(Boolean, default=False)
    identity_photo_path = Column(Text, nullable=True)

    # Introduction video (optional)
    introduction_video_url = Column(String(500), nullable=True)

    # Scoring
    score = Column(DECIMAL(5, 2))
    ai_evaluation = Column(JSONB, default=dict)

    # Live coverage activity log — appended in real-time during interview, persisted for post-completion view
    coverage_events = Column(JSONB, default=list)

    # AI Engine results
    conversation_transcript = Column(JSONB, default=list)
    timer_state = Column(JSONB, default=dict)  # Timer state tracking (global + per-question)
    recording_file_path = Column(Text)
    screen_recording_file_path = Column(Text)
    recording_duration_seconds = Column(Integer)

    # Proctoring tracking
    tab_switch_count = Column(Integer, default=0)
    copy_paste_count = Column(Integer, default=0)
    proctoring_violations = Column(JSONB, default=list)
    # Computed at interview completion via compute_proctoring_risk()
    proctoring_score = Column(DECIMAL(5, 2), nullable=True)
    risk_level = Column(String(20), nullable=True)  # none | low | medium | high

    # Unit consumption tracking
    unit_consumed = Column(Boolean, default=False)           # True once 1 AIU has been deducted
    aiu_external_recorded = Column(Boolean, default=False)   # True when admin API confirmed the deduction

    # Invitation tracking
    invitation_sent = Column(Boolean, default=False)
    expires_at = Column(DateTime, nullable=True)
    reminder_sent_at = Column(DateTime)
    share_method = Column(Text, nullable=True)  # "email" | "copy" | "whatsapp" | "facebook" | "linkedin" | "twitter" | "telegram" | "sms"

    # Metadata
    created_by = Column(UUID(as_uuid=True), nullable=False)
    scheduled_at = Column(DateTime)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    job_description = relationship("JobDescription")
    resume = relationship("Resume", foreign_keys=[resume_id])


class AIInterviewInvitation(Base):
    __tablename__ = "ai_interview_invitations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    candidate_name = Column(String(255), nullable=False)
    candidate_email = Column(String(255), nullable=False)

    # Global Candidate ID — FK to candidates table (assigned on invite)
    candidate_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # no ORM FK — candidates table lives in tenant schema

    email_sent = Column(Boolean, default=False)
    email_sent_at = Column(DateTime)
    sent_by = Column(UUID(as_uuid=True))

    created_at = Column(DateTime, default=tz_now)


class AIInterviewVersionHistory(Base):
    __tablename__ = "ai_interview_version_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    config_id = Column(UUID(as_uuid=True), ForeignKey("ai_interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)

    # Snapshot fields
    jd_id = Column(UUID(as_uuid=True), nullable=True)
    jd_title = Column(String(255), nullable=True)
    position = Column(String(255), nullable=True)
    interview_type = Column(String(50), nullable=True)
    duration_minutes = Column(Integer, nullable=True)
    total_questions = Column(Integer, nullable=True)
    rounds_config = Column(JSONB, nullable=True)
    recording_enabled = Column(Boolean, nullable=True)
    ai_voice_language = Column(String(50), nullable=True)
    custom_questions = Column(JSONB, nullable=True)
    special_instructions = Column(Text, nullable=True)
    status = Column(String(50), nullable=True)

    # Metadata
    changed_by = Column(UUID(as_uuid=True), nullable=True)
    changed_by_name = Column(String(255), nullable=True)
    change_summary = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=tz_now)


class AIInterviewSettings(Base):
    __tablename__ = "ai_interview_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)

    default_duration = Column(Integer, default=30)
    ai_voice_language = Column(String(50), default="English (US)")
    auto_record = Column(Boolean, default=True)
    send_reminders = Column(Boolean, default=True)
    ai_sentiment_analysis = Column(Boolean, default=True)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)
