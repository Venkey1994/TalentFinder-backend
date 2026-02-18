"""
AI Interview Schemas
"""
from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal

_VALID_STATUSES = {
    "draft", "scheduled", "invited", "consent_pending",
    "system_check", "in_progress", "completed", "cancelled", "expired",
}


class AIInterviewCreate(BaseModel):
    candidate_name: str = Field(..., min_length=1, max_length=255)
    candidate_email: EmailStr
    position: str = Field(..., min_length=1, max_length=255)
    interview_type: str = Field(default="technical")
    duration_minutes: int = Field(default=30, ge=10, le=120)
    total_questions: int = Field(default=15, ge=1, le=50)
    scheduled_at: Optional[datetime] = None
    recording_enabled: bool = True
    send_email_reminder: bool = True
    enable_ai_analysis: bool = True
    ai_voice_language: str = Field(default="English (US)")
    custom_questions: Optional[List[str]] = None
    special_instructions: Optional[str] = None


class AIInterviewUpdate(BaseModel):
    candidate_name: Optional[str] = Field(None, min_length=1, max_length=255)
    candidate_email: Optional[EmailStr] = None
    position: Optional[str] = Field(None, min_length=1, max_length=255)
    interview_type: Optional[str] = None
    duration_minutes: Optional[int] = Field(None, ge=10, le=120)
    total_questions: Optional[int] = Field(None, ge=1, le=50)
    scheduled_at: Optional[datetime] = None
    recording_enabled: Optional[bool] = None
    send_email_reminder: Optional[bool] = None
    enable_ai_analysis: Optional[bool] = None
    ai_voice_language: Optional[str] = None
    custom_questions: Optional[List[str]] = None
    special_instructions: Optional[str] = None
    status: Optional[str] = None

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _VALID_STATUSES:
            raise ValueError(f"Invalid status '{v}'. Must be one of: {', '.join(sorted(_VALID_STATUSES))}")
        return v


class AIInterviewResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    candidate_name: str
    candidate_email: str
    position: str
    interview_type: str
    duration_minutes: int
    total_questions: int
    status: str
    interview_token: Optional[UUID] = None
    interview_link: Optional[str] = None
    consent_video: bool = False
    consent_audio: bool = False
    consent_biometric: bool = False
    consent_ai_analysis: bool = False
    consent_terms: bool = False
    consent_accepted_at: Optional[datetime] = None
    system_check_passed: bool = False
    system_check_results: Optional[dict] = None
    recording_enabled: bool = True
    send_email_reminder: bool = True
    enable_ai_analysis: bool = True
    ai_voice_language: str = "English (US)"
    custom_questions: Optional[list] = None
    special_instructions: Optional[str] = None
    score: Optional[Decimal] = None
    ai_evaluation: Optional[dict] = None
    invitation_sent: bool = False
    created_by: UUID
    scheduled_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class AIInterviewListResponse(BaseModel):
    items: List[AIInterviewResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class AIInterviewStatsResponse(BaseModel):
    total_interviews: int = 0
    scheduled: int = 0
    completed: int = 0
    in_progress: int = 0
    cancelled: int = 0
    average_score: Optional[float] = None


class SendInviteRequest(BaseModel):
    candidates: List[dict] = Field(..., min_length=1)
    message: Optional[str] = None


class ConsentRequest(BaseModel):
    consent_video: bool
    consent_audio: bool
    consent_biometric: bool
    consent_ai_analysis: bool
    consent_terms: bool
    consent_ip: Optional[str] = None


class SystemCheckRequest(BaseModel):
    camera: str
    microphone: str
    network: str
    ai_engine: str


class CompleteInterviewRequest(BaseModel):
    score: Optional[float] = None
    ai_evaluation: Optional[dict] = None


class AIInterviewSettingsResponse(BaseModel):
    id: Optional[UUID] = None
    tenant_id: Optional[UUID] = None
    default_duration: int = 30
    ai_voice_language: str = "English (US)"
    auto_record: bool = True
    send_reminders: bool = True
    ai_sentiment_analysis: bool = True

    class Config:
        from_attributes = True


class AIInterviewSettingsUpdate(BaseModel):
    default_duration: Optional[int] = Field(None, ge=10, le=120)
    ai_voice_language: Optional[str] = None
    auto_record: Optional[bool] = None
    send_reminders: Optional[bool] = None
    ai_sentiment_analysis: Optional[bool] = None
