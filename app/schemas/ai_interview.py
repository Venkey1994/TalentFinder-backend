"""
AI Interview Schemas

Interview mode convention (IMPORTANT):
---------------------------------------
`duration_minutes` doubles as the interview *mode* selector:

    duration_minutes == FLEXIBLE_DURATION_SENTINEL (0)
        => Flexible / conversational mode. Session has no hard wall-clock
           limit enforced by the backend timer; the AI engine paces itself
           based on skill coverage. The global timer default (30 min) is
           applied by the engine (see ai_engine/time_control.py) as a soft
           limit only.

    duration_minutes > 0
        => Timed / fixed mode. `duration_minutes` is the hard ceiling
           enforced by the global timer and the per-question timer
           (2 min/question in timed mode).

Do NOT rely on reading an `interview_mode` string from this model — there
is no such field. Use `is_flexible_duration()` below, or check
`duration_minutes == FLEXIBLE_DURATION_SENTINEL` explicitly.
"""
from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal

# Sentinel value meaning "flexible / no hard time limit".
# See module docstring for the convention.
FLEXIBLE_DURATION_SENTINEL: int = 0


def is_flexible_duration(duration_minutes: Optional[int]) -> bool:
    """Return True if the given duration value represents flexible mode.

    Treats None the same as the sentinel (missing value defaults to flexible),
    so callers can pass an Optional column directly without a None check.
    """
    return (duration_minutes or 0) == FLEXIBLE_DURATION_SENTINEL


_VALID_STATUSES = {
    "draft", "published", "scheduled", "invited", "consent_pending",
    "system_check", "in_progress", "completed", "cancelled", "expired",
    "archived",
}

_VALID_ROUND_TYPES = {
    "hr", "technical", "behavioral", "culture_fit", "leadership",
    "problem_solving", "must_have_skills", "nice_to_have_skills",
}


class AIInterviewRoundConfig(BaseModel):
    type: str = Field(..., description="Round type: hr, must_have_skills, nice_to_have_skills, behavioral, culture_fit, leadership, problem_solving (technical kept for backward compat)")
    percentage: int = Field(ge=0, le=100)
    duration_minutes: int = Field(ge=0, le=60)
    topics: List[str] = []
    topic_weights: Optional[dict] = None  # Optional: {topic_name: weight_percentage}
    topic_skills: Optional[dict] = None   # Optional: {topic_name: [skill1, skill2, ...]}
    topic_comments: Optional[dict] = None  # Optional: {topic_name: comment_string}
    enabled: bool = True
    order: int = 1
    # Skills from JD and custom-added skills (stored separately for tracking)
    jd_skills: Optional[List[str]] = None
    custom_skills: Optional[List[str]] = None
    # Timed mode: exact question count for this round (set at config time)
    planned_questions: Optional[int] = None
    # Per-cluster time allocation in minutes {topic_name: minutes}
    topic_time_minutes: Optional[dict] = None
    # HR round: explicit questions to ask (from question bank)
    hr_questions: Optional[List[dict]] = None
    # Deprecated: kept for backward compat with old "technical" round configs only
    must_have_percentage: Optional[int] = Field(None, ge=0, le=100)
    nice_to_have_percentage: Optional[int] = Field(None, ge=0, le=100)

    @field_validator("type")
    @classmethod
    def validate_round_type(cls, v: str) -> str:
        if v not in _VALID_ROUND_TYPES:
            raise ValueError(f"Invalid round type '{v}'. Must be one of: {', '.join(sorted(_VALID_ROUND_TYPES))}")
        return v


class TopicSuggestionRequest(BaseModel):
    jd_id: UUID
    round_type: str

    @field_validator("round_type")
    @classmethod
    def validate_round_type(cls, v: str) -> str:
        if v not in _VALID_ROUND_TYPES:
            raise ValueError(f"Invalid round type '{v}'. Must be one of: {', '.join(sorted(_VALID_ROUND_TYPES))}")
        return v


class TopicSuggestionResponse(BaseModel):
    round_type: str
    suggested_topics: List[str]
    source: str  # "jd_skills", "jd_description", "generic"


class QuestionTimerState(BaseModel):
    """Per-question timer state tracking."""
    question_number: int = 0
    total_seconds: int = 120  # 2 minutes default
    remaining_seconds: int = 120
    linda_spoke_seconds: int = 0
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    is_follow_up: bool = False
    status: str = "not_started"  # not_started, running, paused, completed, expired


class GlobalTimerState(BaseModel):
    """Global interview timer state tracking."""
    total_duration_minutes: int = 30
    elapsed_seconds: int = 0
    remaining_seconds: int = 1800  # 30 minutes in seconds
    started_at: Optional[datetime] = None
    status: str = "not_started"  # not_started, running, paused, completed
    mode: str = "timed"  # timed, flexible


class InterviewTimerState(BaseModel):
    """Complete timer state for an interview session."""
    global_timer: GlobalTimerState = Field(default_factory=GlobalTimerState)
    current_question: Optional[QuestionTimerState] = None
    question_history: List[QuestionTimerState] = Field(default_factory=list)
    last_updated: Optional[datetime] = None


class AIInterviewCreate(BaseModel):
    candidate_name: Optional[str] = Field(default="", max_length=255)
    candidate_email: Optional[EmailStr] = None
    position: str = Field(default="", max_length=255)  # Optional when jd_id is provided
    interview_type: str = Field(default="technical")
    # duration_minutes doubles as the interview mode selector:
    #   0 (FLEXIBLE_DURATION_SENTINEL) => flexible / conversational mode
    #   > 0                             => timed mode with this ceiling
    # See module docstring and is_flexible_duration() helper.
    duration_minutes: int = Field(default=30, ge=0, le=120)
    total_questions: int = Field(default=15, ge=1, le=50)
    scheduled_at: Optional[datetime] = None
    recording_enabled: bool = True
    send_email_reminder: bool = True
    enable_ai_analysis: bool = True
    ai_voice_language: str = Field(default="English (US)")
    available_languages: Optional[List[str]] = Field(default=["English"])
    custom_questions: Optional[List[str]] = None
    special_instructions: Optional[str] = None
    # New fields for JD-linked round-based interviews
    jd_id: Optional[UUID] = None
    rounds_config: Optional[List[AIInterviewRoundConfig]] = None
    title: Optional[str] = None  # defaults to "{JD title} - AI Interview"
    save_as_draft: bool = False  # skip strict validation when saving as draft
    introduction_video_url: Optional[str] = None


class AIInterviewInviteRequest(BaseModel):
    """Request to invite a candidate to a published AI interview config."""
    candidate_name: str = Field(..., min_length=1, max_length=255)
    candidate_email: EmailStr
    scheduled_at: Optional[datetime] = None
    expiry_days: int = Field(default=7, ge=0, le=365)
    custom_message: Optional[str] = None
    base_url: Optional[str] = None
    resume_id: Optional[UUID] = None


class AIInterviewUpdate(BaseModel):
    candidate_name: Optional[str] = Field(None, min_length=1, max_length=255)
    candidate_email: Optional[EmailStr] = None
    position: Optional[str] = Field(None, min_length=1, max_length=255)
    interview_type: Optional[str] = None
    # 0 = flexible mode sentinel; see module docstring.
    duration_minutes: Optional[int] = Field(None, ge=0, le=120)
    total_questions: Optional[int] = Field(None, ge=1, le=50)
    scheduled_at: Optional[datetime] = None
    recording_enabled: Optional[bool] = None
    send_email_reminder: Optional[bool] = None
    enable_ai_analysis: Optional[bool] = None
    ai_voice_language: Optional[str] = None
    available_languages: Optional[List[str]] = None
    custom_questions: Optional[List[str]] = None
    special_instructions: Optional[str] = None
    status: Optional[str] = None
    rounds_config: Optional[list] = None
    introduction_video_url: Optional[str] = None

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _VALID_STATUSES:
            raise ValueError(f"Invalid status '{v}'. Must be one of: {', '.join(sorted(_VALID_STATUSES))}")
        return v


class AIInterviewResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    config_id: Optional[UUID] = None
    candidate_name: Optional[str] = ""
    candidate_email: Optional[str] = ""
    position: Optional[str] = ""
    interview_type: str
    duration_minutes: int
    total_questions: int
    status: str
    expires_at: Optional[datetime] = None
    display_id: Optional[str] = None
    # JD link + rounds config
    jd_id: Optional[UUID] = None
    jd_title: Optional[str] = None
    jd_version: Optional[int] = None
    jd_experience_level: Optional[str] = None
    jd_location: Optional[str] = None
    jd_industry_type: Optional[str] = None
    jd_must_have_skills: Optional[list] = None
    jd_nice_to_have_skills: Optional[list] = None
    rounds_config: Optional[list] = None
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
    available_languages: Optional[list] = ["English"]
    selected_language: Optional[str] = None
    custom_questions: Optional[list] = None
    special_instructions: Optional[str] = None
    score: Optional[Decimal] = None
    ai_evaluation: Optional[dict] = None
    coverage_events: Optional[list] = None
    conversation_transcript: Optional[list] = None
    timer_state: Optional[InterviewTimerState] = None
    recording_file_path: Optional[str] = None
    screen_recording_file_path: Optional[str] = None
    recording_url: Optional[str] = None
    screen_recording_url: Optional[str] = None
    recording_duration_seconds: Optional[int] = None
    introduction_video_url: Optional[str] = None
    # Proctoring
    tab_switch_count: Optional[int] = 0
    copy_paste_count: Optional[int] = 0
    proctoring_violations: Optional[list] = None
    # Computed at completion time (AIU-82)
    proctoring_score: Optional[float] = None
    risk_level: Optional[str] = None  # none | low | medium | high
    # Identity verification
    identity_name: Optional[str] = None
    identity_verified: bool = False
    identity_photo_path: Optional[str] = None
    invitation_sent: bool = False
    invitations_count: Optional[int] = None
    jd_short_id: Optional[str] = None  # JD's short display ID (e.g. "JD-003"), injected at list time
    created_by: UUID
    created_by_name: Optional[str] = None
    scheduled_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    # Global candidate identity — populated by service layer via join with candidates table
    candidate_id: Optional[UUID] = None
    candidate_cid: Optional[str] = None   # e.g. "CID-0001"

    # AIU45: Complexity level derived from experience level at evaluation time
    complexity_level: Optional[str] = None

    # JD freshness — computed on single-config fetch by comparing the snapshotted
    # jd_version against the linked JD's current_version. Also compares the
    # snapshotted must/nice skill sets against the live ones; if either the
    # version or the skill sets differ, jd_stale is True and jd_stale_reason
    # holds a human-readable explanation. Null means "not evaluated" (e.g. list
    # endpoints skip the check to avoid N+1 queries).
    jd_stale: Optional[bool] = None
    jd_stale_reason: Optional[str] = None
    jd_current_version: Optional[int] = None

    class Config:
        from_attributes = True


class AIInterviewListResponse(BaseModel):
    items: List[AIInterviewResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class AIInterviewInvitationListResponse(AIInterviewListResponse):
    completed: int = 0
    in_progress: int = 0
    average_score: Optional[float] = None


class AIInterviewInvitationQuotaStats(BaseModel):
    """Quota stats for AI interview invitation tracking — shown in Share modal"""
    total_quota: int = 0    # Total allocated AIU quota
    consumed: int = 0       # Units permanently deducted (candidate attended)
    pending: int = 0        # Units held by active invitations (sent, not yet attended, not expired)
    available: int = 0      # Slots free to invite new candidates (total_quota - consumed - pending)


class AIInterviewStatsResponse(BaseModel):
    total_interviews: int = 0
    total_configs: int = 0
    published_configs: int = 0
    draft_configs: int = 0
    archived_configs: int = 0
    scheduled: int = 0
    completed: int = 0
    in_progress: int = 0
    cancelled: int = 0
    average_score: Optional[float] = None
    candidates_invited: int = 0


class SendInviteRequest(BaseModel):
    candidates: List[dict] = Field(..., min_length=1)
    message: Optional[str] = None
    expiry_days: Optional[int] = 1  # Link expiry in days (default 1)


class GenerateLinkRequest(BaseModel):
    expiry_days: Optional[int] = 1        # Link expiry in days
    share_method: Optional[str] = "copy"  # "copy" | "whatsapp" | "facebook" | "linkedin" | "twitter" | "telegram" | "sms"


class GenerateLinkResponse(BaseModel):
    session_id: str
    link: str
    expires_at: Optional[str] = None
    share_method: str


class CreateInviteLinkRequest(BaseModel):
    candidate_name: str
    candidate_email: str
    expiry_days: Optional[int] = 1
    base_url: Optional[str] = None  # Frontend origin, e.g. https://xmedia.0sms.com


class CreateInviteLinkResponse(BaseModel):
    session_id: str
    link: str
    expires_at: Optional[str] = None


class SessionSendEmailRequest(BaseModel):
    custom_message: Optional[str] = None
    base_url: Optional[str] = None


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
    lighting: Optional[str] = None
    noise: Optional[str] = None


class CompleteInterviewRequest(BaseModel):
    score: Optional[float] = None
    ai_evaluation: Optional[dict] = None


class AppendCoverageEventsRequest(BaseModel):
    events: list  # List of coverage event dicts to append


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


class AIInterviewVersionHistoryResponse(BaseModel):
    id: UUID
    config_id: UUID
    version: int
    jd_id: Optional[UUID] = None
    jd_title: Optional[str] = None
    position: Optional[str] = None
    interview_type: Optional[str] = None
    duration_minutes: Optional[int] = None
    total_questions: Optional[int] = None
    rounds_config: Optional[list] = None
    recording_enabled: Optional[bool] = None
    ai_voice_language: Optional[str] = None
    custom_questions: Optional[list] = None
    special_instructions: Optional[str] = None
    status: Optional[str] = None
    changed_by: Optional[UUID] = None
    changed_by_name: Optional[str] = None
    change_summary: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class AIInterviewVersionHistoryListResponse(BaseModel):
    items: List[AIInterviewVersionHistoryResponse]
    total: int


class AIInterviewCloneResponse(BaseModel):
    original_id: UUID
    cloned_id: UUID
    cloned_title: str
    message: str


class AIInterviewCombinedAuditActivity(BaseModel):
    id: str
    category: str  # "config_lifecycle" or "candidate_activity"
    activity_type: str
    title: str
    description: str
    config_id: Optional[UUID] = None
    config_title: Optional[str] = None
    jd_title: Optional[str] = None
    actor_name: Optional[str] = None
    candidate_name: Optional[str] = None
    candidate_email: Optional[str] = None
    score: Optional[float] = None
    timestamp: datetime
    details: Optional[dict] = None


class AIInterviewCombinedAuditTrailResponse(BaseModel):
    items: List[AIInterviewCombinedAuditActivity]
    total: int
    page: int
    page_size: int
    total_lifecycle_events: int = 0
    total_candidate_events: int = 0


class LanguageSelectionRequest(BaseModel):
    language: str = Field(..., min_length=1, max_length=50)


class AvailableLanguagesResponse(BaseModel):
    available_languages: List[str]
    selected_language: Optional[str] = None
