"""
Assessment Schemas
"""
from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List, Any
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from enum import Enum
from app.models.assessment import AssessmentStatus, InvitationStatus, QuestionType, RefundStatus


class AssessmentCreate(BaseModel):
    jd_id: UUID
    title: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = None
    duration_minutes: int = Field(default=30, ge=15, le=180)  # Assessment duration in minutes

    # Section Configuration
    hr_enabled: bool = True
    hr_percentage: int = Field(default=0, ge=0, le=100)
    hr_topics: List[Any] = []  # Can be list of strings or list of question objects {text, type, time}

    technical_enabled: bool = True
    technical_percentage: int = Field(default=60, ge=0, le=100)
    technical_topics: List[str] = []

    coding_enabled: bool = False
    coding_percentage: int = Field(default=20, ge=0, le=100)
    coding_topics: List[str] = []
    coding_languages: List[str] = []  # java, python, c, cpp, php

    # Proctoring
    proctoring_enabled: bool = True  # Enable/disable proctoring for this assessment

    # Status - allows users to create as draft or published
    status: Optional[AssessmentStatus] = AssessmentStatus.DRAFT  # Default to draft


class AssessmentUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=2, max_length=255)
    description: Optional[str] = None
    duration_minutes: Optional[int] = Field(None, ge=15, le=180)

    hr_enabled: Optional[bool] = None
    hr_percentage: Optional[int] = Field(None, ge=0, le=100)
    hr_topics: Optional[List[Any]] = None  # Can be list of strings or list of question objects

    technical_enabled: Optional[bool] = None
    technical_percentage: Optional[int] = Field(None, ge=0, le=100)
    technical_topics: Optional[List[str]] = None

    coding_enabled: Optional[bool] = None
    coding_percentage: Optional[int] = Field(None, ge=0, le=100)
    coding_topics: Optional[List[str]] = None
    coding_languages: Optional[List[str]] = None

    proctoring_enabled: Optional[bool] = None

    status: Optional[AssessmentStatus] = None


class AssessmentResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    jd_id: Optional[UUID] = None  # Can be None if the linked JD was deleted (FK uses SET NULL)
    jd_title: str
    jd_short_id: Optional[str] = None  # JD's short ID like "JD-001"
    jd_version: Optional[int] = None  # JD version number when assessment was created
    created_by: UUID
    created_by_name: Optional[str] = None
    sequence_number: Optional[int] = None  # Per-tenant sequence number
    short_id: Optional[str] = None  # Formatted ID like "AS-001"

    title: str
    description: Optional[str] = None
    version: int = 1  # Assessment version - increments on each edit/publish
    version_count: Optional[int] = 1  # Total number of versions in history
    duration_minutes: int = 30

    hr_enabled: bool
    hr_percentage: int
    hr_topics: List[Any] = []

    technical_enabled: bool
    technical_percentage: int
    technical_topics: List[str] = []

    coding_enabled: bool
    coding_percentage: int
    coding_topics: List[str] = []
    coding_languages: List[str] = []

    proctoring_enabled: bool = True

    # JD-extracted metadata
    jd_experience_level: Optional[str] = None  # junior, mid, senior, lead, expert
    jd_complexity: Optional[str] = None         # low, medium, high, expert
    jd_primary_domain: Optional[str] = None     # Primary industry/domain
    jd_skill_depth: Optional[List[Any]] = None  # Must-have skills snapshot

    status: AssessmentStatus
    published_at: Optional[datetime] = None

    # Stats
    invitations_count: int = 0
    completed_count: int = 0
    in_progress_count: int = 0
    pending_count: int = 0
    passed_count: int = 0
    average_score: Optional[float] = None  # Average score of completed assessments
    pass_rate: Optional[float] = None  # Percentage of candidates who passed

    # Section average scores
    hr_score: Optional[float] = None  # Average HR score across all attempts
    technical_score: Optional[float] = None  # Average Technical score across all attempts
    coding_score: Optional[float] = None  # Average Coding score across all attempts
    average_time_seconds: Optional[int] = None  # Average time taken across all attempts

    # Alias for frontend compatibility
    candidates: int = 0  # Same as invitations_count

    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
        use_enum_values = True  # Serialize enums as their values (strings)


class AssessmentListResponse(BaseModel):
    items: List[AssessmentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class InvitationCreate(BaseModel):
    candidate_name: str = Field(..., min_length=1, max_length=255)
    candidate_email: EmailStr
    candidate_phone: Optional[str] = None  # Optional phone number
    invite_source: Optional[str] = None  # Source of invitation: "Resume Scoring", "JD", "Assessment", "Internal DB", "Manual"
    resume_id: Optional[UUID] = None
    custom_message: Optional[str] = None  # Custom email message from user
    expiry_days: Optional[int] = Field(default=1, ge=0, le=365)  # Link expiry in days (0 = no expiry)
    frontend_url: Optional[str] = None  # Dynamic frontend URL (auto-detected from request)


class BulkInvitationCreate(BaseModel):
    candidates: List[InvitationCreate]
    frontend_url: Optional[str] = None  # Dynamic frontend URL based on current environment
    custom_message: Optional[str] = None  # Custom email message for all candidates
    expiry_days: Optional[int] = Field(default=1, ge=0, le=365)  # Link expiry in days


class InvitationResponse(BaseModel):
    id: UUID
    assessment_id: UUID
    assessment_title: str
    candidate_name: str
    candidate_email: str
    candidate_phone: Optional[str] = None  # Phone number
    invite_source: Optional[str] = None  # Source of invitation
    candidate_display_id: Optional[str] = None  # Per-tenant candidate ID (CID-01, CID-02, ...)
    resume_id: Optional[UUID] = None

    invitation_token: UUID
    invitation_link: Optional[str] = None
    status: InvitationStatus

    sent_at: Optional[datetime] = None
    email_read_at: Optional[datetime] = None  # When tracking pixel fired (email opened in client)
    bounced_at: Optional[datetime] = None     # When NDR bounce detected via IMAP
    opened_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None

    consent_accepted: bool = False

    # Progress tracking (from attempt data)
    progress_percent: Optional[int] = None  # 0-100 percentage
    current_question: Optional[int] = None  # Current question number
    total_questions: Optional[int] = None  # Total questions in assessment
    time_spent_minutes: Optional[int] = None  # Time spent in minutes
    # Section Scores (Percentages 0-100)
    overall_score: Optional[float] = None  # Final score (if completed)
    hr_score: Optional[float] = None  # HR section score (if completed)
    technical_score: Optional[float] = None  # Technical section score (if completed)
    coding_score: Optional[float] = None  # Coding section score (if completed)
    passed: Optional[bool] = None  # Pass/fail status (if completed)

    # Marks Breakdown (NEW - for detailed scoring info)
    hr_marks_earned: Optional[float] = None
    hr_total_marks: Optional[float] = None
    technical_marks_earned: Optional[float] = None
    technical_total_marks: Optional[float] = None
    coding_marks_earned: Optional[float] = None
    coding_total_marks: Optional[float] = None
    total_marks_earned: Optional[float] = None
    total_possible_marks: Optional[float] = None

    created_at: datetime

    class Config:
        from_attributes = True
        use_enum_values = True  # Serialize enums as their values (strings)


class InvitationListResponse(BaseModel):
    items: List[InvitationResponse]
    total: int
    page: int
    page_size: int


# Candidate-facing schemas
class CandidateAssessmentInfo(BaseModel):
    """Info shown to candidate before starting"""
    assessment_title: str
    jd_title: str
    duration_minutes: int = 30
    sections: List[str]  # e.g., ["HR", "Technical", "Coding"]
    consent_required: bool = True


class CandidateAssessmentStart(BaseModel):
    """
    Candidate accepts consent and starts assessment.

    SECURITY: Requires email verification to prevent link forwarding.
    The email must match the invitation's candidate_email.
    """
    invitation_token: UUID
    consent_accepted: bool = True
    candidate_email: EmailStr  # SECURITY: Email verification to prevent unauthorized access


class QuestionResponse(BaseModel):
    id: UUID
    section: str
    question_type: QuestionType
    sequence: int
    question_text: str
    options: Optional[List[dict]] = None  # For MCQ: [{id, text}]
    coding_language: Optional[str] = None
    coding_starter_code: Optional[str] = None


class CandidateAnswerSubmit(BaseModel):
    question_id: UUID
    answer: str  # Text answer or MCQ option ID or code


class CandidateAnswerDraftSave(BaseModel):
    """Save answer as draft (not locked, can be edited)"""
    question_id: UUID
    answer_text: Optional[str] = None  # Text answer for HR/Technical questions
    selected_options: Optional[List[str]] = None  # Selected options for MCQ: ["a"] or ["a", "c"]
    code_submission: Optional[str] = None  # Code for coding questions
    code_language: Optional[str] = None  # Language used: python, java, etc.


class AssessmentProgressResponse(BaseModel):
    attempt_id: UUID
    current_section: str
    current_question: int
    total_questions: int
    time_remaining_seconds: int
    questions: List[QuestionResponse]


class AssessmentAttemptResponse(BaseModel):
    id: Optional[UUID] = None  # None for pending candidates (no attempt yet)
    invitation_id: UUID
    assessment_id: UUID  # AS-22: Assessment Definition ID
    jd_id: Optional[UUID] = None  # AS-22: JD ID for JD-wise mapping (optional if no JD linked)
    candidate_name: str
    candidate_email: str
    candidate_phone: Optional[str] = None
    invite_source: Optional[str] = None
    candidate_display_id: Optional[str] = None  # Per-tenant candidate ID (CID-01, CID-02, ...)
    assessment_title: str
    jd_title: str

    sent_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    time_spent_seconds: Optional[int] = None

    # Section Scores (Percentages 0-100)
    hr_score: Optional[Decimal] = None
    technical_score: Optional[Decimal] = None
    coding_score: Optional[Decimal] = None
    overall_score: Optional[Decimal] = None
    passed: Optional[bool] = None

    # Marks Breakdown (NEW - for detailed scoring info)
    hr_marks_earned: Optional[float] = None
    hr_total_marks: Optional[float] = None
    technical_marks_earned: Optional[float] = None
    technical_total_marks: Optional[float] = None
    coding_marks_earned: Optional[float] = None
    coding_total_marks: Optional[float] = None
    total_marks_earned: Optional[float] = None
    total_possible_marks: Optional[float] = None
    status: Optional[str] = None  # "in_progress", "completed", "pending"
    scoring_status: Optional[str] = None  # "pending", "processing", "completed", "error"

    ai_evaluation: Optional[dict] = None

    class Config:
        from_attributes = True


class AssessmentResultsListResponse(BaseModel):
    items: List[AssessmentAttemptResponse]
    total: int
    page: int
    page_size: int
    # Stats
    completed_count: int = 0
    passed_count: int = 0
    failed_count: int = 0
    in_progress_count: int = 0  # Added for "Progressing" stat
    pending_count: int = 0  # Invited but not started
    average_score: Optional[Decimal] = None


# ==================== NEW API SCHEMAS ====================

class InvitationQuotaStats(BaseModel):
    """Quota stats for invitation tracking — shown in Share modal"""
    total_quota: int = 0    # Total allocated quota units
    consumed: int = 0       # Units permanently deducted (candidate attended)
    pending: int = 0        # Units held by active invitations (sent, not yet attended, not expired)
    available: int = 0      # Slots free to invite new candidates (total_quota - consumed - pending)


# 1. Stats Summary Schema
class AssessmentStatsResponse(BaseModel):
    """Dashboard stats for assessments"""
    total_assessments: int = 0
    total_ever_created: int = 0  # Total ever created (from audit logs, never decreases)
    total_deleted: int = 0  # Total deleted (from audit logs, increases on delete)
    active_assessments: int = 0
    draft_assessments: int = 0
    closed_assessments: int = 0
    archived_assessments: int = 0
    total_invitations: int = 0
    total_candidates_completed: int = 0
    total_passed: int = 0
    total_failed: int = 0
    average_pass_rate: Optional[float] = None
    average_score: Optional[float] = None
    units_consumed: float = 0  # Can be fractional (0.5 per completion)
    units_refunded: float = 0


# 2. Clone Assessment Schema
class AssessmentCloneRequest(BaseModel):
    new_title: Optional[str] = None  # If not provided, will append "(Copy)" to original title


class AssessmentCloneResponse(BaseModel):
    original_id: UUID
    cloned_id: UUID
    cloned_title: str
    message: str = "Assessment cloned successfully"


# 3. Export Results Schema
class ExportFormat(str, Enum):
    CSV = "csv"
    EXCEL = "excel"
    JSON = "json"


class ExportResultsRequest(BaseModel):
    format: ExportFormat = ExportFormat.CSV
    include_details: bool = False  # Include individual question responses


# 4. Audit Trail Schemas
class AuditLogResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    tenant_name: Optional[str] = None

    # Assessment info
    assessment_id: UUID
    assessment_title: str
    jd_id: UUID
    jd_title: str

    # Candidate info
    candidate_name: str
    candidate_email: str

    # Invited by
    invited_by: UUID
    invited_by_name: Optional[str] = None
    invited_by_email: Optional[str] = None

    # Timeline
    invited_date: datetime
    expires_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    # Status
    completion_status: InvitationStatus
    unit_consumed: bool = False

    # Consent
    consent_accepted: bool = False
    consent_accepted_at: Optional[datetime] = None
    consent_ip: Optional[str] = None

    # Errors
    errors: List[str] = []

    # Refund
    refund_status: RefundStatus = RefundStatus.NONE
    refund_reason: Optional[str] = None
    refund_requested_by: Optional[UUID] = None
    refund_requested_by_name: Optional[str] = None
    refund_requested_at: Optional[datetime] = None
    refund_processed_by: Optional[UUID] = None
    refund_processed_by_name: Optional[str] = None
    refund_processed_at: Optional[datetime] = None
    refund_rejection_reason: Optional[str] = None

    class Config:
        from_attributes = True
        use_enum_values = True  # Serialize enums as their values (strings)


class AuditTrailListResponse(BaseModel):
    items: List[AuditLogResponse]
    total: int
    page: int
    page_size: int
    # Summary stats
    total_completed: int = 0
    total_failed: int = 0
    total_in_progress: int = 0
    total_not_started: int = 0
    total_expired: int = 0
    units_consumed: float = 0  # Can be fractional (0.5 per completion)
    refunds_pending: int = 0
    refunds_approved: int = 0


# Combined Audit Activity Schema (for unified audit trail view)
class AuditActivityCategory(str, Enum):
    ASSESSMENT_LIFECYCLE = "assessment_lifecycle"  # Create, update, delete, archive, publish
    CANDIDATE_ACTIVITY = "candidate_activity"  # Invite, start, complete, fail

class AuditActivityType(str, Enum):
    # Assessment Lifecycle
    ASSESSMENT_CREATED = "assessment_created"
    ASSESSMENT_UPDATED = "assessment_updated"
    ASSESSMENT_DELETED = "assessment_deleted"
    ASSESSMENT_PUBLISHED = "assessment_published"
    ASSESSMENT_ARCHIVED = "assessment_archived"
    # Candidate Activities
    CANDIDATE_INVITED = "candidate_invited"
    CANDIDATE_STARTED = "candidate_started"
    CANDIDATE_COMPLETED = "candidate_completed"
    CANDIDATE_FAILED = "candidate_failed"
    CANDIDATE_EXPIRED = "candidate_expired"

class CombinedAuditActivity(BaseModel):
    id: UUID
    category: AuditActivityCategory
    activity_type: AuditActivityType
    title: str  # Human-readable title
    description: str  # Detailed description

    # Assessment info
    assessment_id: Optional[UUID] = None
    assessment_title: Optional[str] = None
    jd_title: Optional[str] = None

    # Actor (who performed the action)
    actor_id: Optional[UUID] = None
    actor_name: Optional[str] = None
    actor_email: Optional[str] = None

    # Target (for candidate activities)
    candidate_name: Optional[str] = None
    candidate_email: Optional[str] = None

    # Result info (for completed assessments)
    score: Optional[float] = None
    passed: Optional[bool] = None

    # Metadata
    timestamp: datetime
    details: Optional[dict] = None

    class Config:
        from_attributes = True
        use_enum_values = True

class CombinedAuditTrailResponse(BaseModel):
    items: List[CombinedAuditActivity]
    total: int
    page: int
    page_size: int
    # Summary stats
    total_lifecycle_events: int = 0
    total_candidate_events: int = 0
    assessments_created: int = 0
    assessments_deleted: int = 0
    assessments_archived: int = 0
    candidates_invited: int = 0
    candidates_completed: int = 0
    candidates_in_progress: int = 0
    candidates_not_started: int = 0


# 5. Refund Request Schema
class RefundRequestCreate(BaseModel):
    reason: str = Field(..., min_length=10, max_length=1000)


class RefundRequestResponse(BaseModel):
    invitation_id: UUID
    refund_status: RefundStatus
    refund_reason: str
    refund_requested_at: datetime
    message: str = "Refund request submitted successfully"


# 6. Refund Process Schema
class RefundProcessAction(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"


class RefundProcessRequest(BaseModel):
    action: RefundProcessAction
    rejection_reason: Optional[str] = None  # Required if action is REJECT


class RefundProcessResponse(BaseModel):
    invitation_id: UUID
    refund_status: RefundStatus
    units_restored: int = 0  # 1 if approved, 0 if rejected
    message: str


# ===================== PROCTORING SCHEMAS =====================

class ProctoringSettingsUpdate(BaseModel):
    """Update proctoring settings for tenant"""
    proctoring_enabled: Optional[bool] = None
    webcam_monitoring: Optional[bool] = None
    screen_recording: Optional[bool] = None
    tab_switch_detection: Optional[bool] = None
    copy_paste_blocking: Optional[bool] = None
    browser_lockdown: Optional[bool] = None
    ai_cheating_prevention: Optional[bool] = None
    max_tab_switches: Optional[int] = Field(None, ge=1, le=20)
    max_violations_before_flag: Optional[int] = Field(None, ge=1, le=50)
    violation_low_threshold: Optional[int] = Field(None, ge=1, le=100)
    violation_medium_threshold: Optional[int] = Field(None, ge=1, le=500)
    # Severity → point weights (override the 1/2/3 defaults).
    # See app/utils/proctoring.py for how these feed into the risk score.
    severity_minor_points: Optional[int] = Field(None, ge=0, le=100)
    severity_moderate_points: Optional[int] = Field(None, ge=0, le=100)
    severity_severe_points: Optional[int] = Field(None, ge=0, le=100)
    recording_retention_days: Optional[int] = Field(None, ge=7, le=365)


class ProctoringSettingsResponse(BaseModel):
    """Response for proctoring settings"""
    id: UUID
    tenant_id: UUID
    proctoring_enabled: bool
    webcam_monitoring: bool
    screen_recording: bool
    tab_switch_detection: bool
    copy_paste_blocking: bool
    browser_lockdown: bool
    ai_cheating_prevention: bool
    max_tab_switches: int
    max_violations_before_flag: int
    violation_low_threshold: int = 3
    violation_medium_threshold: int = 8
    # Severity → point weights surfaced to the UI so the settings page can
    # render the currently-active values. Defaults match the hardcoded
    # historical weights in app/utils/proctoring.py.
    severity_minor_points: int = 1
    severity_moderate_points: int = 2
    severity_severe_points: int = 3
    recording_retention_days: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ProctoringEventCreate(BaseModel):
    """Create a proctoring event (from candidate)"""
    event_type: str  # tab_switch, copy_attempt, paste_attempt, window_blur, etc.
    details: Optional[dict] = None
    client_info: Optional[dict] = None


class ProctoringEventResponse(BaseModel):
    """Response for a single proctoring event"""
    id: UUID
    attempt_id: Optional[UUID] = None
    ai_interview_session_id: Optional[UUID] = None
    event_type: str
    severity: str
    timestamp: datetime
    details: Optional[dict] = None
    screenshot_url: Optional[str] = None
    client_info: Optional[dict] = None
    reviewed: bool
    reviewed_by: Optional[UUID] = None
    reviewed_at: Optional[datetime] = None
    review_notes: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class ProctoringEventWithContext(ProctoringEventResponse):
    """Proctoring event with candidate/assessment context"""
    candidate_name: Optional[str] = None
    candidate_email: Optional[str] = None
    assessment_title: Optional[str] = None
    attempt_status: Optional[str] = None
    # Populated for AI interview events (attempt_id is None for these)
    source: Optional[str] = None  # "assessment" | "ai_interview"


class ProctoringEventsListResponse(BaseModel):
    """List of proctoring events"""
    items: List[ProctoringEventWithContext]
    total: int
    page: int
    page_size: int
    # Summary stats
    total_tab_switches: int = 0
    total_copy_attempts: int = 0
    total_paste_attempts: int = 0
    total_window_blurs: int = 0
    total_other: int = 0
    flagged_attempts: int = 0


class ProctoringEventReview(BaseModel):
    """Review a proctoring event"""
    review_notes: Optional[str] = None


class AttemptProctoringStats(BaseModel):
    """Proctoring statistics for a single attempt"""
    attempt_id: UUID
    candidate_name: str
    candidate_email: str
    assessment_title: str
    total_events: int
    tab_switches: int
    copy_attempts: int
    paste_attempts: int
    window_blurs: int
    other_events: int
    integrity_status: str  # clean, flagged, suspicious
    proctoring_score: Optional[float] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


# ==========================================
# AS-ACCESS: PRE-FLIGHT VALIDATION SCHEMAS
# ==========================================

class AssessmentValidationStatus(BaseModel):
    """Individual validation check result"""
    passed: bool
    message: Optional[str] = None
    code: Optional[str] = None  # Error code if failed


class AssessmentSubscriptionValidation(AssessmentValidationStatus):
    """Subscription/tenant status validation"""
    status: Optional[str] = None  # ACTIVE, SUSPENDED, EXPIRED, etc.
    suspended_reason: Optional[str] = None
    expired_at: Optional[datetime] = None


class AssessmentAuthenticationValidation(AssessmentValidationStatus):
    """Authentication validation"""
    user_id: Optional[UUID] = None
    tenant_id: Optional[UUID] = None


class AssessmentAuthorizationValidation(AssessmentValidationStatus):
    """Authorization/permission validation"""
    permission: str = "can_create_assessments"
    role: Optional[str] = None
    is_tenant_admin: bool = False


class AssessmentUnitAvailability(BaseModel):
    """Unit availability for a specific type"""
    available: int = 0
    required: int = 1
    sufficient: bool = False
    is_unlimited: bool = False


class AssessmentUnitsValidation(AssessmentValidationStatus):
    """Active units validation for AS"""
    AS: AssessmentUnitAvailability = AssessmentUnitAvailability()  # Assessment units


class AssessmentQuotaValidation(AssessmentValidationStatus):
    """Assessment quota (AS) validation"""
    used: int = 0
    limit: int = 0
    remaining: int = 0
    is_unlimited: bool = False


class AssessmentAccessCheckResponse(BaseModel):
    """
    AS-ACCESS: Pre-flight validation response for Assessment module access.
    Returns consolidated validation status for all pre-conditions.
    """
    all_checks_passed: bool = False
    can_create_assessment: bool = False
    blocking_error: Optional[str] = None
    blocking_error_code: Optional[str] = None

    # Individual validations
    subscription: AssessmentSubscriptionValidation
    authentication: AssessmentAuthenticationValidation
    authorization: AssessmentAuthorizationValidation
    units: AssessmentUnitsValidation
    assessment_quota: AssessmentQuotaValidation

    # Summary for frontend
    failed_checks: List[str] = []
    warnings: List[str] = []

    class Config:
        from_attributes = True

class AssessmentVersionHistoryResponse(BaseModel):
    """Response model for assessment version history"""
    id: UUID
    assessment_id: UUID
    version: int
    title: str
    description: Optional[str] = None
    hr_enabled: bool
    hr_percentage: int
    hr_topics: List[Any] = []
    technical_enabled: bool
    technical_percentage: int
    technical_topics: List[str] = []
    coding_enabled: bool
    coding_percentage: int
    coding_topics: List[str] = []
    coding_languages: List[str] = []
    changed_by: UUID
    changed_by_name: Optional[str] = None
    change_summary: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class AssessmentVersionHistoryListResponse(BaseModel):
    """List response for version history"""
    items: List[AssessmentVersionHistoryResponse]
    total: int
