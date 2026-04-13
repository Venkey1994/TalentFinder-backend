"""
Assessment Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL, Numeric
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase as Base


class AssessmentStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"
    ARCHIVED = "archived"


class InvitationStatus(str, enum.Enum):
    PENDING = "pending"
    SENT = "sent"
    BOUNCED = "bounced"   # SMTP accepted but receiving server returned NDR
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


class TerminationCode(str, enum.Enum):
    """
    Structured termination codes for interrupted/failed assessment sessions.

    TENANT-SIDE codes (billing rule: deduct 1 AS unit, no refund):
        The interruption was caused by the candidate or their environment.
    SYSTEM-SIDE codes (billing rule: 0 units / immediate refund):
        The interruption was caused by platform infrastructure.
    """
    # Tenant-side — charge 1 unit
    TENANT_BROWSER_CLOSED       = "TENANT_BROWSER_CLOSED"
    TENANT_NETWORK_DISCONNECT   = "TENANT_NETWORK_DISCONNECT"
    TENANT_MANUAL_TERMINATION   = "TENANT_MANUAL_TERMINATION"
    TENANT_SESSION_TIMEOUT      = "TENANT_SESSION_TIMEOUT"
    TENANT_DEVICE_FAILURE       = "TENANT_DEVICE_FAILURE"

    # System-side — refund / no charge
    SYSTEM_PLATFORM_CRASH               = "SYSTEM_PLATFORM_CRASH"
    SYSTEM_SESSION_INITIALIZATION_FAILURE = "SYSTEM_SESSION_INITIALIZATION_FAILURE"
    SYSTEM_INFRASTRUCTURE_FAILURE       = "SYSTEM_INFRASTRUCTURE_FAILURE"
    SYSTEM_INTERNAL_TIMEOUT             = "SYSTEM_INTERNAL_TIMEOUT"
    SYSTEM_SERVER_ERROR         = "SYSTEM_SERVER_ERROR"
    SYSTEM_DATABASE_FAILURE     = "SYSTEM_DATABASE_FAILURE"
    SYSTEM_QUEUE_FAILURE        = "SYSTEM_QUEUE_FAILURE"
    SYSTEM_PROVIDER_API_ERROR   = "SYSTEM_PROVIDER_API_ERROR"
    SYSTEM_EVALUATION_FAILURE   = "SYSTEM_EVALUATION_FAILURE"
    SYSTEM_UNEXPECTED_EXCEPTION = "SYSTEM_UNEXPECTED_EXCEPTION"


# Codes that belong to the tenant side (candidate/environment caused)
TENANT_SIDE_CODES = {
    TerminationCode.TENANT_BROWSER_CLOSED,
    TerminationCode.TENANT_NETWORK_DISCONNECT,
    TerminationCode.TENANT_MANUAL_TERMINATION,
    TerminationCode.TENANT_SESSION_TIMEOUT,
    TerminationCode.TENANT_DEVICE_FAILURE,
}

# Codes that belong to the system side (platform infrastructure caused)
SYSTEM_SIDE_CODES = {
    TerminationCode.SYSTEM_PLATFORM_CRASH,
    TerminationCode.SYSTEM_SESSION_INITIALIZATION_FAILURE,
    TerminationCode.SYSTEM_INFRASTRUCTURE_FAILURE,
    TerminationCode.SYSTEM_INTERNAL_TIMEOUT,
    TerminationCode.SYSTEM_SERVER_ERROR,
    TerminationCode.SYSTEM_DATABASE_FAILURE,
    TerminationCode.SYSTEM_QUEUE_FAILURE,
    TerminationCode.SYSTEM_PROVIDER_API_ERROR,
    TerminationCode.SYSTEM_EVALUATION_FAILURE,
    TerminationCode.SYSTEM_UNEXPECTED_EXCEPTION,
}

# Strict unit-reversal policy: only these verified failure classes may restore AS units.
# Legacy infra-related codes are kept for backward compatibility with already-recorded attempts.
UNIT_REVERSAL_ELIGIBLE_SYSTEM_CODES = {
    TerminationCode.SYSTEM_PLATFORM_CRASH,
    TerminationCode.SYSTEM_SESSION_INITIALIZATION_FAILURE,
    TerminationCode.SYSTEM_INFRASTRUCTURE_FAILURE,
    TerminationCode.SYSTEM_INTERNAL_TIMEOUT,
    TerminationCode.SYSTEM_SERVER_ERROR,
    TerminationCode.SYSTEM_DATABASE_FAILURE,
    TerminationCode.SYSTEM_QUEUE_FAILURE,
}


class QuestionType(str, enum.Enum):
    MCQ = "mcq"
    TEXT = "text"
    CODING = "coding"
    # New types for detailed assessment
    BEHAVIORAL = "behavioral"
    SITUATIONAL = "situational"
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    VIDEO = "video"


class QuestionDifficulty(str, enum.Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class QuizStatus(str, enum.Enum):
    PENDING = "pending"
    ANSWERED = "answered"
    SKIPPED = "skipped"
    SCORED = "scored"


class RoundType(str, enum.Enum):
    HR = "hr"
    TECHNICAL = "technical"
    CODING = "coding"


class HiringRecommendation(str, enum.Enum):
    STRONG_YES = "strong_yes"
    YES = "yes"
    MAYBE = "maybe"
    NO = "no"
    STRONG_NO = "strong_no"


class ProctoringSettings(Base):
    """
    Tenant-level proctoring settings.
    Controls which proctoring features are enabled for all assessments.
    """
    __tablename__ = "proctoring_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Note: No ForeignKey to tenants.id because in schema-based multi-tenancy,
    # the tenants table is in the landlord DB, not the tenant schema
    tenant_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)

    # Master toggle
    proctoring_enabled = Column(Boolean, default=True)

    # Individual features
    webcam_monitoring = Column(Boolean, default=True)
    screen_recording = Column(Boolean, default=True)
    tab_switch_detection = Column(Boolean, default=True)
    copy_paste_blocking = Column(Boolean, default=True)
    browser_lockdown = Column(Boolean, default=False)
    ai_cheating_prevention = Column(Boolean, default=True)

    # Thresholds
    max_tab_switches = Column(Integer, default=3)  # Max allowed before warning
    max_violations_before_flag = Column(Integer, default=5)  # Max before flagging attempt

    # Violation risk score thresholds (used in Violations tab severity bucketing)
    violation_low_threshold = Column(Integer, default=3)    # score <= this → Low Risk
    violation_medium_threshold = Column(Integer, default=8) # score <= this → Medium Risk, else High Risk

    # Severity → point weights. Previously hardcoded as 1/2/3 in
    # app/utils/proctoring.py; exposed here so security-conscious tenants can
    # tighten (e.g. 2/4/6) and lenient programs can loosen (e.g. 0/1/2)
    # without redeploying the backend.
    # Backfill defaults match the historical hardcoded values.
    severity_minor_points = Column(Integer, default=1)     # "minor" / "low"
    severity_moderate_points = Column(Integer, default=2)  # "moderate" / "medium"
    severity_severe_points = Column(Integer, default=3)    # "severe" / "high" / "critical"

    # Recording retention (days)
    recording_retention_days = Column(Integer, default=90)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)


class ProctoringEvent(Base):
    """
    Individual proctoring events/violations during an assessment attempt.
    """
    __tablename__ = "proctoring_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # attempt_id: set for assessment proctoring events (nullable to allow AI interview events)
    attempt_id = Column(UUID(as_uuid=True), ForeignKey("assessment_attempts.id", ondelete="CASCADE"), nullable=True)
    # ai_interview_session_id: set for AI interview proctoring events (no FK — cross-tenant table)
    ai_interview_session_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    # Note: No ForeignKey to tenants.id because in schema-based multi-tenancy,
    # the tenants table is in the landlord DB, not the tenant schema
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Event details
    event_type = Column(String(50), nullable=False)  # tab_switch, copy_attempt, paste_attempt, window_blur, camera_disabled, screen_share_stopped, fullscreen_exit
    severity = Column(String(20), default="low")  # low, medium, high
    timestamp = Column(DateTime, default=tz_now)

    # Context
    details = Column(JSONB, default={})  # Additional event-specific data
    screenshot_url = Column(Text)  # Screenshot if captured
    client_info = Column(JSONB)  # Browser, IP, etc.

    # Review status
    reviewed = Column(Boolean, default=False)
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    reviewed_at = Column(DateTime)
    review_notes = Column(Text)

    created_at = Column(DateTime, default=tz_now)


class Assessment(Base):
    __tablename__ = "assessments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # No FK - tenants table is in landlord DB
    sequence_number = Column(Integer, nullable=True)  # Per-tenant sequence number for short_id (AS-001, AS-002, etc.)
    # DATA RETENTION: JD and Assessment are independent - SET NULL instead of CASCADE
    # This preserves assessments even when JD is deleted (compliance requirement)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="SET NULL"), nullable=True)
    jd_version = Column(Integer, default=1)  # Tracks which JD version was used when assessment was created
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    # JD Metadata Snapshot - captured at assessment creation time
    # These fields store the JD's metadata at the time of assessment creation
    # so even if JD is modified later, assessment retains original context
    jd_experience_level = Column(String(50))  # junior, mid, senior, lead, expert
    jd_complexity = Column(String(50))  # low, medium, high, expert
    jd_primary_domain = Column(String(100))  # Primary industry/domain
    jd_skill_depth = Column(JSONB, default=[])  # Snapshot of must-have skills
    jd_coding_required = Column(Boolean, default=False)  # Whether coding was required
    jd_supported_languages = Column(JSONB, default=[])  # Snapshot of supported languages

    title = Column(String(255), nullable=False)
    description = Column(Text)
    version = Column(Integer, default=1)  # Assessment version - increments on each edit/publish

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

    # Proctoring Configuration (per-assessment override)
    proctoring_enabled = Column(Boolean, default=True)  # Enable/disable proctoring for this assessment

    # Metadata
    status = Column(Enum(AssessmentStatus, native_enum=False), default=AssessmentStatus.DRAFT)
    published_at = Column(DateTime)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    # tenant relationship removed for multi-db
    job_description = relationship("JobDescription", back_populates="assessments")
    # DATA RETENTION: Preserve historical data (invitations, attempts, results) when assessment is deleted
    # This ensures compliance with data retention policies and audit trail requirements
    invitations = relationship("AssessmentInvitation", back_populates="assessment")
    version_history = relationship("AssessmentVersionHistory", back_populates="assessment", cascade="all, delete-orphan")


class AssessmentVersionHistory(Base):
    """
    Track version history for assessments.
    Each edit creates a new version record with snapshot of changes.
    """
    __tablename__ = "assessment_version_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)

    # Snapshot of changed data
    title = Column(String(255))
    description = Column(Text)
    hr_enabled = Column(Boolean)
    hr_percentage = Column(Integer)
    hr_topics = Column(JSONB)
    technical_enabled = Column(Boolean)
    technical_percentage = Column(Integer)
    technical_topics = Column(JSONB)
    coding_enabled = Column(Boolean)
    coding_percentage = Column(Integer)
    coding_topics = Column(JSONB)
    coding_languages = Column(JSONB)

    # Metadata
    changed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    changed_by_name = Column(String(255))  # Cached for display
    change_summary = Column(Text)  # Summary of what changed
    created_at = Column(DateTime, default=tz_now)

    # Relationships
    assessment = relationship("Assessment", back_populates="version_history")


class AssessmentInvitation(Base):
    __tablename__ = "assessment_invitations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # DATA RETENTION: Preserve invitations even when assessment is deleted (SET NULL)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("assessments.id", ondelete="SET NULL"), nullable=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # No FK - tenants table is in landlord DB
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    # Candidate Info
    candidate_name = Column(String(255), nullable=False)
    candidate_email = Column(String(255), nullable=False)
    candidate_phone = Column(String(50))  # Optional phone number
    invite_source = Column(String(100))  # Source of invitation (JD, Internal Database, Manual, etc.)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))

    # Invitation
    invitation_token = Column(UUID(as_uuid=True), default=uuid.uuid4)
    invitation_link = Column(Text)
    status = Column(Enum(InvitationStatus, native_enum=False), default=InvitationStatus.PENDING)

    # Timestamps
    sent_at = Column(DateTime)
    email_read_at = Column(DateTime)  # Set when tracking pixel fires (email opened in client)
    bounced_at = Column(DateTime)     # Set when NDR/bounce detected via IMAP
    opened_at = Column(DateTime)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    expires_at = Column(DateTime)

    # Consent
    consent_accepted = Column(Boolean, default=False)
    consent_accepted_at = Column(DateTime)
    consent_ip = Column(String(50))

    # Session enforcement - prevent multi-device/tab access
    session_token = Column(String(64))  # Set when consent is accepted
    session_user_agent = Column(String(500))  # Browser info for the session

    # Refund tracking
    refund_status = Column(Enum(RefundStatus, native_enum=False), default=RefundStatus.NONE)
    refund_reason = Column(Text)
    refund_requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    refund_requested_at = Column(DateTime)
    refund_processed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    refund_processed_at = Column(DateTime)
    refund_rejection_reason = Column(Text)
    unit_consumed = Column(Boolean, default=False)
    units_consumed_amount = Column(Numeric(3, 1), default=0)  # Actual units consumed: 0, 0.5, or 1

    # Error tracking
    errors = Column(JSONB, default=[])

    # Global Candidate ID — FK to candidates table (assigned on invite)
    candidate_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # no ORM FK — candidates table lives in tenant schema

    # Candidate Display ID — now stores the global CID (e.g. "CID-0001") from candidates.cid
    # candidate_seq_no mirrors candidates.cid_seq_no (kept for backward compat queries)
    candidate_seq_no = Column(Integer, nullable=True)
    candidate_display_id = Column(String(20), nullable=True)

    created_at = Column(DateTime, default=tz_now)

    # Relationships
    assessment = relationship("Assessment", back_populates="invitations")
    # DATA RETENTION: Preserve attempts (historical results) even when invitation is deleted
    attempts = relationship("AssessmentAttempt", back_populates="invitation")


class AssessmentAttempt(Base):
    __tablename__ = "assessment_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # DATA RETENTION: Preserve attempts even when invitation/assessment is deleted (SET NULL)
    invitation_id = Column(UUID(as_uuid=True), ForeignKey("assessment_invitations.id", ondelete="SET NULL"), nullable=True)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("assessments.id", ondelete="SET NULL"), nullable=True)

    # Generated Questions (AI generates at start) - Legacy, now using assessment_quiz_ans
    questions = Column(JSONB, default=[])

    # Answers - Legacy
    answers = Column(JSONB, default=[])

    # Progress
    current_round = Column(String(20))  # hr, technical, coding
    current_round_order = Column(Integer, default=1)
    current_question_index = Column(Integer, default=0)
    total_questions = Column(Integer, default=0)
    auto_saved_at = Column(DateTime)

    # Round timing
    round_start_times = Column(JSONB, default={})  # {"hr": "2024-01-01T10:00:00Z", ...}
    round_end_times = Column(JSONB, default={})

    # Timing
    started_at = Column(DateTime)
    exited_at = Column(DateTime)  # When candidate exited/abandoned (before completion)
    completed_at = Column(DateTime)
    time_spent_seconds = Column(Integer)

    # Results
    hr_score = Column(DECIMAL(5, 2))
    technical_score = Column(DECIMAL(5, 2))
    coding_score = Column(DECIMAL(5, 2))
    overall_score = Column(DECIMAL(5, 2))
    passed = Column(Boolean)

    # Marks Breakdown (added for detailed scoring transparency)
    hr_marks_earned = Column(DECIMAL(10, 2))
    hr_total_marks = Column(DECIMAL(10, 2))
    technical_marks_earned = Column(DECIMAL(10, 2))
    technical_total_marks = Column(DECIMAL(10, 2))
    coding_marks_earned = Column(DECIMAL(10, 2))
    coding_total_marks = Column(DECIMAL(10, 2))
    total_marks_earned = Column(DECIMAL(10, 2))
    total_possible_marks = Column(DECIMAL(10, 2))

    # AI Evaluation
    ai_evaluation = Column(JSONB, default={})

    # Proctoring Data
    proctoring_enabled = Column(Boolean, default=True)
    camera_enabled = Column(Boolean, default=False)
    screen_share_enabled = Column(Boolean, default=False)
    proctoring_snapshots = Column(JSONB, default=[])  # [{"type": "camera/screen", "url": "...", "timestamp": "..."}]
    tab_switch_count = Column(Integer, default=0)
    copy_paste_count = Column(Integer, default=0)
    proctoring_violations = Column(JSONB, default=[])  # [{"type": "tab_switch", "timestamp": "...", "details": "..."}]

    # Session Recovery
    last_heartbeat = Column(DateTime)
    browser_info = Column(JSONB)  # {"userAgent": "...", "platform": "...", "screenResolution": "..."}
    ip_address = Column(String(50))
    user_agent = Column(String(500))  # Browser user agent string
    session_token = Column(String(64))  # Unique session identifier to prevent multi-device access
    resumed_count = Column(Integer, default=0)

    # System Check Results
    system_check_passed = Column(Boolean, default=False)
    system_check_results = Column(JSONB, default={})  # {"camera": true, "mic": true, "screen": true, "speed": 50}

    # Attempt Status (for parallel question generation flow)
    # pending_system_check: Created when "Begin Assessment" clicked, questions generating
    # ready: Questions generated, waiting for user to start
    # in_progress: User started the assessment
    # completed: User finished the assessment
    # abandoned: User left without completing (cleanup target)
    status = Column(String(30), default="pending_system_check")
    questions_generated_at = Column(DateTime)  # When AI finished generating questions

    # Billing termination tracking (Section 6 billing logic)
    # termination_code: why the session ended (TENANT_* or SYSTEM_* codes)
    termination_code = Column(String(50), nullable=True)
    # termination_side: 'tenant' → charge 1 unit; 'system' → 0 units / refund
    termination_side = Column(String(10), nullable=True)

    # AS-09/AS-83: AI model traceability
    ai_model_version = Column(String(50))  # e.g., "gpt-4o-mini", "gpt-4-turbo"
    ai_generation_params = Column(JSONB)  # Input params snapshot for audit

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    invitation = relationship("AssessmentInvitation", back_populates="attempts")
    # DATA RETENTION: Preserve quiz answers (historical results) even when attempt is deleted
    quiz_answers = relationship("AssessmentQuizAns", back_populates="attempt")
    result = relationship("AssessmentResult", back_populates="attempt", uselist=False)


class AssessmentQuizAns(Base):
    """
    Combined table for assessment questions and candidate answers.
    Questions are generated by AI agent, answers are added when candidate responds.
    """
    __tablename__ = "assessment_quiz_ans"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # DATA RETENTION: Preserve quiz answers even when assessment/attempt is deleted (SET NULL)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("assessments.id", ondelete="SET NULL"), nullable=True)
    attempt_id = Column(UUID(as_uuid=True), ForeignKey("assessment_attempts.id", ondelete="SET NULL"), nullable=True)

    # ========== QUESTION INFO (Populated by Question Generation Agent) ==========
    round_type = Column(String(20), nullable=False)  # hr, technical, coding
    round_order = Column(Integer, nullable=False)  # 1, 2, 3
    question_order = Column(Integer, nullable=False)  # Order within round
    question_type = Column(String(30), nullable=False)  # behavioral, situational, single_choice, multiple_choice, coding, video
    difficulty = Column(String(10), nullable=False, default="medium")  # easy, medium, hard
    points = Column(Integer, nullable=False, default=10)
    time_limit_seconds = Column(Integer)  # Per-question time limit (NULL = no limit)

    # Question Content
    question_text = Column(Text, nullable=False)
    options = Column(JSONB)  # MCQ: [{"id": "a", "text": "Option A"}, ...]
    correct_answer = Column(JSONB)  # "a" or ["a", "c"] or solution approach
    expected_answer_points = Column(JSONB)  # ["point1", "point2"] for HR evaluation
    evaluation_criteria = Column(Text)  # What to look for when scoring
    follow_up_questions = Column(JSONB)  # For technical probing

    # Coding Specific
    problem_title = Column(String(255))
    input_format = Column(Text)
    output_format = Column(Text)
    constraints = Column(JSONB)  # ["constraint1", "constraint2"]
    sample_input = Column(Text)
    sample_output = Column(Text)
    test_cases = Column(JSONB)  # [{"input": "...", "expected_output": "...", "is_hidden": bool, "points": 10}]
    expected_time_complexity = Column(String(50))
    expected_space_complexity = Column(String(50))
    starter_code = Column(JSONB)  # {"python": "def solve():", "java": "class Solution {...}"}

    tags = Column(JSONB, default=[])  # ["arrays", "loops", "python"]

    # ========== ANSWER INFO (Populated when candidate answers) ==========
    candidate_answer_text = Column(Text)  # Text response (HR/Technical)
    candidate_answer_video_url = Column(Text)  # Video response URL
    candidate_selected_options = Column(JSONB)  # MCQ: ["a"] or ["a", "c"]
    candidate_code_submission = Column(Text)  # Code submission
    candidate_code_language = Column(String(30))  # Language used (python, java, etc.)
    candidate_code_input = Column(Text)  # Latest candidate-provided stdin/custom input
    candidate_code_execution_status = Column(String(30))  # Latest run/submit status
    candidate_code_execution_output = Column(Text)  # Latest run stdout/output
    candidate_code_execution_error = Column(Text)  # Latest run/submit execution or compile error
    candidate_test_results = Column(JSONB)  # {"passed": 5, "failed": 1, "total": 6, "details": [...]}
    time_taken_seconds = Column(Integer)  # How long candidate took
    answered_at = Column(DateTime)  # When answered

    # ========== SCORING INFO (Populated by Scoring Agent) ==========
    score = Column(DECIMAL(5, 2))  # 0-100
    points_earned = Column(DECIMAL(5, 2))
    is_correct = Column(Boolean)
    feedback = Column(Text)  # Agent feedback on answer
    strengths = Column(JSONB)  # ["strength1", "strength2"]
    improvements = Column(JSONB)  # ["area1", "area2"]
    scored_at = Column(DateTime)

    # ========== STATUS & FLAGS ==========
    status = Column(String(20), default="pending")  # pending, answered, skipped, scored
    is_locked = Column(Boolean, default=False)  # True = answer submitted (not editable), False = draft (editable)
    is_flagged = Column(Boolean, default=False)
    flag_reason = Column(Text)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    attempt = relationship("AssessmentAttempt", back_populates="quiz_answers")
    assessment = relationship("Assessment")


class AssessmentResult(Base):
    """
    Summary results from the Scoring Agent.
    One result per attempt.
    """
    __tablename__ = "assessment_results"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # DATA RETENTION: Preserve results even when attempt is deleted (SET NULL)
    attempt_id = Column(UUID(as_uuid=True), ForeignKey("assessment_attempts.id", ondelete="SET NULL"), nullable=True, unique=True)

    # ========== SCORES ==========
    overall_score = Column(DECIMAL(5, 2), nullable=False)
    pass_status = Column(String(10), nullable=False)  # passed, failed
    passing_threshold = Column(DECIMAL(5, 2))

    # Round Breakdown
    hr_score = Column(DECIMAL(5, 2))
    hr_weightage = Column(Integer)
    hr_questions_total = Column(Integer)
    hr_questions_correct = Column(Integer)

    technical_score = Column(DECIMAL(5, 2))
    technical_weightage = Column(Integer)
    technical_questions_total = Column(Integer)
    technical_questions_correct = Column(Integer)

    coding_score = Column(DECIMAL(5, 2))
    coding_weightage = Column(Integer)
    coding_questions_total = Column(Integer)
    coding_tests_passed = Column(Integer)

    # ========== DETAILED ANALYSIS ==========
    round_scores = Column(JSONB, nullable=False)  # Detailed per-round breakdown
    candidate_insights = Column(JSONB)  # {"strengths": [...], "weaknesses": [...], "summary": "..."}
    skill_assessment = Column(JSONB)  # {"Python": "advanced", "SQL": "intermediate"}
    hiring_recommendation = Column(String(20))  # strong_yes, yes, maybe, no, strong_no
    recommendation_reason = Column(Text)
    summary = Column(Text)  # 2-3 sentence assessment

    # ========== TIME ANALYSIS ==========
    total_time_taken_seconds = Column(Integer)
    average_time_per_question = Column(Integer)
    time_management_rating = Column(String(20))  # excellent, good, average, poor

    # ========== PROCTORING SUMMARY ==========
    proctoring_score = Column(DECIMAL(5, 2))  # Overall integrity score
    proctoring_flags = Column(JSONB)  # [{"type": "tab_switch", "count": 3, "severity": "medium"}]
    integrity_status = Column(String(20), default="clean")  # clean, flagged, suspicious

    evaluated_at = Column(DateTime, default=tz_now)
    evaluated_by = Column(String(50), default="scoring_agent")  # Agent identifier

    # Relationships
    attempt = relationship("AssessmentAttempt", back_populates="result")
