"""
Assessment Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class AssessmentStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"
    ARCHIVED = "archived"


class InvitationStatus(str, enum.Enum):
    PENDING = "pending"
    SENT = "sent"
    OPENED = "opened"
    STARTED = "started"
    COMPLETED = "completed"
    EXPIRED = "expired"
    ABANDONED = "abandoned"
    FAILED = "failed"


class RefundStatus(str, enum.Enum):
    NONE = "none"
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"


class QuestionType(str, enum.Enum):
    MCQ = "mcq"
    TEXT = "text"
    CODING = "coding"


class Assessment(Base):
    __tablename__ = "assessments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    title = Column(String(255), nullable=False)
    description = Column(Text)

    # Duration is FIXED at 30 minutes
    duration_minutes = Column(Integer, default=30)

    # Section Configuration
    hr_enabled = Column(Boolean, default=True)
    hr_percentage = Column(Integer, default=0)
    hr_topics = Column(JSONB, default=[])

    technical_enabled = Column(Boolean, default=True)
    technical_percentage = Column(Integer, default=0)
    technical_topics = Column(JSONB, default=[])

    coding_enabled = Column(Boolean, default=False)
    coding_percentage = Column(Integer, default=0)
    coding_topics = Column(JSONB, default=[])
    coding_languages = Column(JSONB, default=[])  # Supported: java, python, c, cpp, php

    # Metadata
    status = Column(Enum(AssessmentStatus, native_enum=False), default=AssessmentStatus.DRAFT)
    published_at = Column(DateTime)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    # tenant relationship removed for multi-db
    job_description = relationship("JobDescription", back_populates="assessments")
    invitations = relationship("AssessmentInvitation", back_populates="assessment", cascade="all, delete-orphan")


class AssessmentInvitation(Base):
    __tablename__ = "assessment_invitations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    # Candidate Info
    candidate_name = Column(String(255), nullable=False)
    candidate_email = Column(String(255), nullable=False)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))

    # Invitation
    invitation_token = Column(UUID(as_uuid=True), default=uuid.uuid4)
    invitation_link = Column(Text)
    status = Column(Enum(InvitationStatus, native_enum=False), default=InvitationStatus.PENDING)

    # Timestamps
    sent_at = Column(DateTime)
    opened_at = Column(DateTime)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    expires_at = Column(DateTime)

    # Consent
    consent_accepted = Column(Boolean, default=False)
    consent_accepted_at = Column(DateTime)
    consent_ip = Column(String(50))

    # Refund tracking
    refund_status = Column(Enum(RefundStatus, native_enum=False), default=RefundStatus.NONE)
    refund_reason = Column(Text)
    refund_requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    refund_requested_at = Column(DateTime)
    refund_processed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    refund_processed_at = Column(DateTime)
    refund_rejection_reason = Column(Text)
    unit_consumed = Column(Boolean, default=False)

    # Error tracking
    errors = Column(JSONB, default=[])

    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    assessment = relationship("Assessment", back_populates="invitations")
    attempts = relationship("AssessmentAttempt", back_populates="invitation", cascade="all, delete-orphan")


class AssessmentAttempt(Base):
    __tablename__ = "assessment_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    invitation_id = Column(UUID(as_uuid=True), ForeignKey("assessment_invitations.id", ondelete="CASCADE"), nullable=False)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("assessments.id"), nullable=False)

    # Generated Questions (AI generates at start)
    questions = Column(JSONB, default=[])

    # Answers
    answers = Column(JSONB, default=[])

    # Progress
    current_section = Column(String(20))  # hr, technical, coding
    current_question = Column(Integer, default=0)
    auto_saved_at = Column(DateTime)

    # Timing
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    time_spent_seconds = Column(Integer)

    # Results
    hr_score = Column(DECIMAL(5, 2))
    technical_score = Column(DECIMAL(5, 2))
    coding_score = Column(DECIMAL(5, 2))
    overall_score = Column(DECIMAL(5, 2))
    passed = Column(Boolean)

    # AI Evaluation
    ai_evaluation = Column(JSONB, default={})

    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    invitation = relationship("AssessmentInvitation", back_populates="attempts")
    questions_list = relationship("AssessmentQuestion", back_populates="attempt", cascade="all, delete-orphan")


class AssessmentQuestion(Base):
    __tablename__ = "assessment_questions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    attempt_id = Column(UUID(as_uuid=True), ForeignKey("assessment_attempts.id", ondelete="CASCADE"), nullable=False)
    section = Column(String(20), nullable=False)  # hr, technical, coding
    question_type = Column(Enum(QuestionType, native_enum=False), nullable=False)
    sequence = Column(Integer, nullable=False)

    question_text = Column(Text, nullable=False)
    options = Column(JSONB)  # For MCQ
    correct_answer = Column(Text)  # For MCQ
    coding_language = Column(String(20))  # For coding questions
    coding_starter_code = Column(Text)
    test_cases = Column(JSONB)

    # Candidate Response
    candidate_answer = Column(Text)
    code_output = Column(Text)

    # Scoring
    score = Column(DECIMAL(4, 2))  # 0-10
    ai_feedback = Column(Text)

    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    attempt = relationship("AssessmentAttempt", back_populates="questions_list")
