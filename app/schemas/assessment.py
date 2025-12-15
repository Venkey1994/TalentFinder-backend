"""
Assessment Schemas
"""
from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from app.models.assessment import AssessmentStatus, InvitationStatus, QuestionType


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
