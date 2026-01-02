"""
Assessment Schemas
"""
from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from enum import Enum
from app.models.assessment import AssessmentStatus, InvitationStatus, QuestionType, RefundStatus


class AssessmentCreate(BaseModel):
    jd_id: UUID
    title: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = None

    # Section Configuration
    hr_enabled: bool = True
    hr_percentage: int = Field(default=20, ge=0, le=100)
    hr_topics: List[str] = []

    technical_enabled: bool = True
    technical_percentage: int = Field(default=60, ge=0, le=100)
    technical_topics: List[str] = []

    coding_enabled: bool = False
    coding_percentage: int = Field(default=20, ge=0, le=100)
    coding_topics: List[str] = []
    coding_languages: List[str] = []  # java, python, c, cpp, php


class AssessmentUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=2, max_length=255)
    description: Optional[str] = None

    hr_enabled: Optional[bool] = None
    hr_percentage: Optional[int] = Field(None, ge=0, le=100)
    hr_topics: Optional[List[str]] = None

    technical_enabled: Optional[bool] = None
    technical_percentage: Optional[int] = Field(None, ge=0, le=100)
    technical_topics: Optional[List[str]] = None

    coding_enabled: Optional[bool] = None
    coding_percentage: Optional[int] = Field(None, ge=0, le=100)
    coding_topics: Optional[List[str]] = None
    coding_languages: Optional[List[str]] = None

    status: Optional[AssessmentStatus] = None


class AssessmentResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    jd_id: UUID
    jd_title: str
    created_by: UUID
    created_by_name: Optional[str] = None

    title: str
    description: Optional[str] = None
    duration_minutes: int = 30

    hr_enabled: bool
    hr_percentage: int
    hr_topics: List[str] = []

    technical_enabled: bool
    technical_percentage: int
    technical_topics: List[str] = []

    coding_enabled: bool
    coding_percentage: int
    coding_topics: List[str] = []
    coding_languages: List[str] = []

    status: AssessmentStatus
    published_at: Optional[datetime] = None

    # Stats
    invitations_count: int = 0
    completed_count: int = 0
    passed_count: int = 0

    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class AssessmentListResponse(BaseModel):
    items: List[AssessmentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class InvitationCreate(BaseModel):
    candidate_name: str = Field(..., min_length=1, max_length=255)
    candidate_email: EmailStr
    resume_id: Optional[UUID] = None


class BulkInvitationCreate(BaseModel):
    candidates: List[InvitationCreate]


class InvitationResponse(BaseModel):
    id: UUID
    assessment_id: UUID
    assessment_title: str
    candidate_name: str
    candidate_email: str
    resume_id: Optional[UUID] = None

    invitation_token: UUID
    invitation_link: Optional[str] = None
    status: InvitationStatus

    sent_at: Optional[datetime] = None
    opened_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None

    consent_accepted: bool = False

    created_at: datetime

    class Config:
        from_attributes = True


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
    """Candidate accepts consent and starts"""
    invitation_token: UUID
    consent_accepted: bool = True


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


class AssessmentProgressResponse(BaseModel):
    attempt_id: UUID
    current_section: str
    current_question: int
    total_questions: int
    time_remaining_seconds: int
    questions: List[QuestionResponse]


class AssessmentAttemptResponse(BaseModel):
    id: UUID
    invitation_id: UUID
    candidate_name: str
    candidate_email: str
    assessment_title: str
    jd_title: str

    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    time_spent_seconds: Optional[int] = None

    hr_score: Optional[Decimal] = None
    technical_score: Optional[Decimal] = None
    coding_score: Optional[Decimal] = None
    overall_score: Optional[Decimal] = None
    passed: Optional[bool] = None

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
    average_score: Optional[Decimal] = None


# ==================== NEW API SCHEMAS ====================

# 1. Stats Summary Schema
class AssessmentStatsResponse(BaseModel):
    """Dashboard stats for assessments"""
    total_assessments: int = 0
    active_assessments: int = 0
    draft_assessments: int = 0
    closed_assessments: int = 0
    archived_assessments: int = 0
    total_invitations: int = 0
    total_candidates_tested: int = 0
    total_passed: int = 0
    total_failed: int = 0
    average_pass_rate: Optional[float] = None
    average_score: Optional[float] = None
    units_consumed: int = 0
    units_refunded: int = 0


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
    refund_processed_at: Optional[datetime] = None
    refund_rejection_reason: Optional[str] = None

    class Config:
        from_attributes = True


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
    units_consumed: int = 0
    refunds_pending: int = 0
    refunds_approved: int = 0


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
