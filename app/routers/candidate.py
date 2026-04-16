from __future__ import annotations

"""
Candidate Assessment Router

Public endpoints for candidates taking assessments.
Authentication is token-based (invitation_token), not JWT.
"""
from fastapi import APIRouter, HTTPException, Request, Depends, BackgroundTasks, status
from pydantic import BaseModel, EmailStr, field_validator
from typing import Optional, List, Dict, Any, Tuple
from uuid import UUID
import uuid as uuid_module
from datetime import datetime, timedelta
import hashlib
import json
from app.utils.tz import tz_now
from sqlalchemy import select, update, or_, and_, delete, func
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import DBAPIError
import asyncio

from app.models.assessment import (
    Assessment,
    AssessmentInvitation,
    AssessmentAttempt,
    AssessmentQuizAns,
    AssessmentResult,
    InvitationStatus,
    ProctoringEvent,
    ProctoringSettings,
)
from app.models.job_description import JobDescription
from app.models.tenant import Tenant
from app.tenant_db import TenantDatabaseManager
from app.database import get_db, AsyncSessionLocal
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_client_ip
from app.utils.mcq import mcq_single_choice_is_correct
from app.utils.privacy import mask_email, mask_candidate_name
from app.services.assessment import generate_candidate_display_id

# Import agents
from app.agents.question_generator import (
    QuestionGeneratorAgent,
    build_jd_input,
    build_assessment_config,
)
from app.agents.scoring_agent import (
    ScoringAgent,
    build_scoring_input,
    build_assessment_config_for_scoring,
)

router = APIRouter(tags=["Candidate Assessment"])


SYNTAX_VALIDATION_CACHE_TTL_SECONDS = 20
CODE_RUN_CACHE_TTL_SECONDS = 10
PISTON_MAX_RETRIES = 2
PISTON_RETRY_DELAYS_SECONDS = [1.0, 2.0]
_syntax_validation_cache: Dict[str, Tuple[datetime, Tuple[bool, Optional[str]]]] = {}
_code_run_cache: Dict[str, Tuple[datetime, Dict[str, Any]]] = {}
HEARTBEAT_PAUSE_TIMEOUT_SECONDS = 25
HEARTBEAT_DB_WRITE_INTERVAL_SECONDS = 10
CLIENT_RECONCILE_MAX_DRIFT_SECONDS = 120

# ── Tenant lookup cache ──────────────────────────────────────────────────────
# token → (tenant_db_name, tenant_schema, tenant_host, tenant_port) mapping.
# Invitation tokens are immutable so this never goes stale.  We cap the size
# at 5 000 entries (~400 KB) to avoid unbounded memory growth.
_TENANT_CACHE_MAX = 5_000
_tenant_lookup_cache: Dict[str, Tuple[str, Optional[str], Optional[str], Optional[str]]] = {}


def _apply_generation_variation(assessment_config: Dict[str, Any], variation_key: str) -> Dict[str, Any]:
    """Apply per-attempt topic rotation so candidate attempts do not collapse to the same coding families."""
    assessment_config["variation_key"] = variation_key
    rounds = assessment_config.get("rounds", [])
    if not isinstance(rounds, list):
        return assessment_config

    try:
        rotation_seed = int(hashlib.sha256(variation_key.encode("utf-8")).hexdigest()[:8], 16)
    except Exception:
        rotation_seed = 0

    for round_config in rounds:
        if not isinstance(round_config, dict):
            continue
        if round_config.get("type") != "coding":
            continue
        topics = round_config.get("suggested_topics")
        if not isinstance(topics, list) or len(topics) <= 1:
            continue
        rotation = rotation_seed % len(topics)
        rotated_topics = topics[rotation:] + topics[:rotation]
        round_config["suggested_topics"] = rotated_topics
        round_config["variation_focus_topic"] = rotated_topics[0]

    return assessment_config


def _get_recovery_state(attempt: AssessmentAttempt) -> Dict[str, Any]:
    browser_info = attempt.browser_info if isinstance(attempt.browser_info, dict) else {}
    recovery = browser_info.get("_recovery")
    if not isinstance(recovery, dict):
        recovery = {}
    recovery.setdefault("is_paused", False)
    recovery.setdefault("paused_total_seconds", 0)
    return recovery


def _set_recovery_state(attempt: AssessmentAttempt, **updates: Any) -> Dict[str, Any]:
    browser_info = dict(attempt.browser_info or {})
    recovery = dict(browser_info.get("_recovery") or {})
    recovery.update(updates)
    browser_info["_recovery"] = recovery
    attempt.browser_info = browser_info
    flag_modified(attempt, "browser_info")
    return recovery


def _parse_recovery_timestamp(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _pause_attempt(attempt: AssessmentAttempt, pause_started_at: datetime, reason: str) -> None:
    recovery = _get_recovery_state(attempt)
    if recovery.get("is_paused"):
        return
    _set_recovery_state(
        attempt,
        is_paused=True,
        pause_started_at=pause_started_at.isoformat(),
        pause_reason=reason,
    )


def _resume_attempt(attempt: AssessmentAttempt, resumed_at: datetime, reason: str = "reconnected") -> None:
    recovery = _get_recovery_state(attempt)
    pause_started_at = _parse_recovery_timestamp(recovery.get("pause_started_at"))
    paused_total_seconds = int(recovery.get("paused_total_seconds") or 0)
    if pause_started_at:
        paused_total_seconds += max(0, int((resumed_at - pause_started_at).total_seconds()))
    _set_recovery_state(
        attempt,
        is_paused=False,
        pause_started_at=None,
        pause_reason=reason,
        paused_total_seconds=paused_total_seconds,
    )
    attempt.resumed_count = (attempt.resumed_count or 0) + 1


def _get_effective_elapsed_seconds(attempt: AssessmentAttempt, now: Optional[datetime] = None) -> int:
    if not attempt.started_at:
        return 0
    current_time = now or tz_now()
    recovery = _get_recovery_state(attempt)
    paused_total_seconds = int(recovery.get("paused_total_seconds") or 0)
    if recovery.get("is_paused"):
        pause_started_at = _parse_recovery_timestamp(recovery.get("pause_started_at"))
        if pause_started_at:
            paused_total_seconds += max(0, int((current_time - pause_started_at).total_seconds()))
    raw_elapsed = int((current_time - attempt.started_at).total_seconds())
    return max(0, raw_elapsed - paused_total_seconds)


def _get_time_remaining_seconds(
    attempt: AssessmentAttempt,
    duration_minutes: int,
    now: Optional[datetime] = None,
) -> int:
    total_seconds = max(0, int(duration_minutes or 0) * 60)
    effective_elapsed = _get_effective_elapsed_seconds(attempt, now=now)
    return max(0, total_seconds - effective_elapsed)


async def _get_verified_timed_question_count(db: AsyncSession, attempt_id: uuid_module.UUID) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(AssessmentQuizAns)
        .where(
            AssessmentQuizAns.attempt_id == attempt_id,
            AssessmentQuizAns.round_type.in_(("technical", "coding")),
        )
    )
    return int(result.scalar() or 0)


def _reconcile_client_remaining_seconds(
    attempt: AssessmentAttempt,
    duration_minutes: int,
    client_remaining_seconds: Optional[int],
    *,
    current_time: datetime,
) -> Optional[int]:
    """
    On hard network loss the explicit pause beacon may never reach the server, so the
    backend only pauses after heartbeat timeout. If the reconnecting browser sends the
    last client-side paused timer value for the SAME session, allow a bounded correction
    so the candidate resumes from the exact paused time instead of losing the timeout gap.
    """
    if client_remaining_seconds is None or not attempt.started_at:
        return None

    total_seconds = max(0, int(duration_minutes or 0) * 60)
    client_remaining_seconds = max(0, min(total_seconds, int(client_remaining_seconds)))
    server_remaining_seconds = _get_time_remaining_seconds(attempt, duration_minutes, now=current_time)

    if client_remaining_seconds <= server_remaining_seconds:
        return server_remaining_seconds

    delta_seconds = client_remaining_seconds - server_remaining_seconds
    # Only accept a bounded correction window, but allow materially larger drift
    # than the pure heartbeat-timeout gap because real browser/network recovery can
    # take longer before the first successful resumed heartbeat arrives.
    if delta_seconds > CLIENT_RECONCILE_MAX_DRIFT_SECONDS:
        return server_remaining_seconds

    recovery = _get_recovery_state(attempt)
    paused_total_seconds = int(recovery.get("paused_total_seconds") or 0) + delta_seconds
    _set_recovery_state(
        attempt,
        paused_total_seconds=paused_total_seconds,
        client_reconciled_at=current_time.isoformat(),
        client_reconciled_delta_seconds=delta_seconds,
    )
    return client_remaining_seconds


def _get_incoming_session_token(request: Request) -> Optional[str]:
    token = request.headers.get("X-Session-Token")
    if token is None:
        return None
    token = token.strip()
    return token or None


def _sync_attempt_pause_state(
    attempt: AssessmentAttempt,
    now: Optional[datetime] = None,
    *,
    incoming_session_token: Optional[str] = None,
    auto_resume: bool = False,
    client_resume_hint: bool = False,
) -> Dict[str, Any]:
    current_time = now or tz_now()
    recovery = _get_recovery_state(attempt)

    if attempt.started_at and attempt.status == "in_progress" and not recovery.get("is_paused") and attempt.last_heartbeat:
        pause_started_at = attempt.last_heartbeat + timedelta(seconds=HEARTBEAT_PAUSE_TIMEOUT_SECONDS)
        if current_time > pause_started_at:
            _pause_attempt(attempt, pause_started_at, "heartbeat_timeout")
            recovery = _get_recovery_state(attempt)

    if (
        auto_resume
        and attempt.started_at
        and attempt.status == "in_progress"
        and recovery.get("is_paused")
        and (
            (
                incoming_session_token
                and attempt.session_token
                and incoming_session_token == attempt.session_token
            )
            or client_resume_hint
        )
    ):
        _resume_attempt(attempt, current_time, "reconnected")
        attempt.last_heartbeat = current_time
        recovery = _get_recovery_state(attempt)

    return recovery


# ==================== COMPILER AVAILABILITY ====================
# NOTE: LANGUAGE_VERSIONS is defined later in this file (around line 4915)
# It contains the actual list of languages with Piston compiler support

def get_languages_with_compilers() -> List[str]:
    """
    Returns list of languages that have compilers available.
    Uses the LANGUAGE_VERSIONS dictionary which contains the actual Piston compiler mappings.

    Languages WITHOUT compilers (code review only):
    - agno, langchain, tensorflow, pytorch, react, angular, etc.
    """
    # This will be populated from LANGUAGE_VERSIONS later in the file
    # For now, return the keys that we know exist in LANGUAGE_VERSIONS
    return [
        "python", "python3",
        "javascript", "js",
        "java",
        "typescript", "ts",
        "cpp", "c++", "c",
        "csharp", "cs", "c#",
        "go",
        "rust",
        "ruby",
        "php",
        "kotlin",
        "swift",
        "sql"
    ]


def has_any_compiler_available(coding_languages: List[str]) -> bool:
    """
    Check if ANY of the provided languages have compilers available.
    Returns True if at least one language has a compiler, False otherwise.

    This function checks against the actual LANGUAGE_VERSIONS dictionary
    used by the Piston API executor.
    """
    if not coding_languages:
        return False

    compiler_languages = get_languages_with_compilers()

    # Check if any language (case-insensitive) has a compiler
    for lang in coding_languages:
        lang_lower = lang.lower().strip()
        if lang_lower in compiler_languages:
            print(f"[COMPILER-CHECK] ✅ Language '{lang}' HAS compiler available (Piston API)")
            return True

    print(f"[COMPILER-CHECK] ❌ NO compilers available for languages: {coding_languages}")
    print(f"[COMPILER-CHECK] ℹ️  Available compilers: {', '.join(compiler_languages[:10])}...")
    return False


# ==================== AS-20: SCOPE & PERMISSIONS ENFORCEMENT ====================

async def block_authenticated_admin_recruiter(request: Request) -> None:
    """
    AS-20 Scope & Permissions: Block authenticated Admin/Recruiter from candidate runtime.

    This function checks if the request contains a valid JWT token for an admin or recruiter.
    If so, it blocks access to candidate-only endpoints.

    Candidates access via invitation token (no JWT), so they pass through.
    Admins/Recruiters who try to access candidate URLs with their JWT session are blocked.
    """
    from fastapi.security import OAuth2PasswordBearer
    from jose import jwt, JWTError
    from app.config import settings

    # Check for Authorization header
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        # No JWT token - this is a candidate accessing via invitation token
        return

    try:
        # Extract and validate JWT token
        token = auth_header.split(" ")[1]
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )

        # Check if this is a valid authenticated user
        user_id = payload.get("sub")
        tenant_id = payload.get("tenant_id")

        if user_id and tenant_id:
            # This is an authenticated user (admin/recruiter/etc.)
            # Block access to candidate runtime
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "CANDIDATE_RUNTIME_ACCESS_BLOCKED",
                    "message": "Recruiters and Administrators cannot access candidate assessment runtime.",
                    "reason": "AS-20 Scope & Permissions: Assessment flow applies only to candidates.",
                    "action_required": "Use the Assessment Management interface to view results and manage assessments.",
                    "help_text": "Candidates receive unique invitation links via email to take assessments."
                }
            )
    except JWTError:
        # Invalid JWT - allow through (could be candidate with malformed header)
        pass
    except HTTPException:
        # Re-raise our blocking exception
        raise
    except Exception as e:
        # On unexpected errors, allow through (fail open for candidates)
        print(f"[AS-20] Warning: Error checking auth header: {e}")
        pass


# ==================== PYDANTIC SCHEMAS ====================

class AssessmentInfoResponse(BaseModel):
    """Assessment information returned to candidate - matches frontend AssessmentInfo interface"""
    assessment_id: str
    assessment_title: str  # Changed from 'title' to match frontend
    assessment_description: Optional[str] = None  # Changed from 'description'
    jd_title: Optional[str] = None  # Job description title
    duration_minutes: int

    # Rounds info - renamed to match frontend
    has_hr_round: bool  # Changed from hr_enabled
    has_technical_round: bool  # Changed from technical_enabled
    has_coding_round: bool  # Changed from coding_enabled
    hr_percentage: int
    hr_topics: Optional[list] = []  # Selected HR questions from Question Bank
    technical_percentage: int
    coding_percentage: int

    # Candidate info
    candidate_name: str
    candidate_email: str
    company_name: Optional[str] = None

    # Status - critical fields that were missing!
    invitation_status: str
    consent_accepted: bool  # ADDED - was missing!
    expires_at: Optional[datetime] = None

    # Attempt status - ADDED these missing fields!
    attempt_id: Optional[str] = None
    attempt_status: Optional[str] = None
    attempt_started_at: Optional[datetime] = None  # When attempt started - for timer resume on page refresh
    can_start: bool  # ADDED - was missing!
    can_resume: bool  # ADDED - was missing!
    message: str  # ADDED - was missing!
    session_token: Optional[str] = None  # Return session token for page refresh support
    proctoring_settings: Optional[Dict[str, Any]] = None  # Tenant proctoring settings for resume path
    time_remaining_seconds: Optional[int] = None
    is_paused: bool = False
    pause_reason: Optional[str] = None


class ConsentRequest(BaseModel):
    """Request to accept terms and consent"""
    terms_accepted: bool
    proctoring_consent: bool
    ip_address: Optional[str] = None


class SystemCheckRequest(BaseModel):
    """System check results from candidate browser"""
    camera_available: bool
    microphone_available: bool
    screen_share_available: bool = False
    browser_compatible: bool
    internet_speed_mbps: Optional[float] = None
    browser_info: Optional[Dict[str, Any]] = None


class PauseAssessmentRequest(BaseModel):
    """Explicit client pause signal for reload/error/network recovery."""
    session_token: Optional[str] = None
    reason: str = "client_pause"


class StartAssessmentResponse(BaseModel):
    """Response after starting assessment - matches frontend interface"""
    attempt_id: str
    started_at: datetime
    total_questions: int
    rounds: List[Dict[str, Any]]
    first_question: Optional["QuestionResponse"] = None  # Forward reference
    message: str = "Assessment started successfully"
    session_token: Optional[str] = None  # Unique session token for single-session enforcement
    proctoring_settings: Optional[Dict[str, Any]] = None  # Tenant proctoring feature flags
    time_remaining_seconds: Optional[int] = None
    is_paused: bool = False


class ExitAssessmentResponse(BaseModel):
    """Response after candidate exits/abandons assessment"""
    success: bool
    message: str
    exited_at: Optional[datetime] = None
    time_spent_seconds: Optional[int] = None
    already_completed: bool = False


class RoundProgress(BaseModel):
    """Progress within current round"""
    current: int
    total: int
    round_type: str


class PreviousAnswer(BaseModel):
    """Previous answer if question was already answered"""
    text_response: Optional[str] = None
    selected_options: Optional[List[str]] = None
    code_submission: Optional[str] = None
    language: Optional[str] = None  # Coding language used (python, java, etc.)
    code_input: Optional[str] = None
    code_execution_status: Optional[str] = None
    code_execution_output: Optional[str] = None
    code_execution_error: Optional[str] = None
    is_locked: bool = False  # True = submitted (not editable), False = draft (editable)


class QuestionStatus(BaseModel):
    """Status of a question for progress tracking"""
    question_number: int
    has_answer: bool  # True if any answer (draft or submitted)
    is_locked: bool  # True if submitted (locked)


class QuestionResponse(BaseModel):
    """Current question to display - matches frontend CurrentQuestion interface"""
    question_id: str
    question_number: int  # Overall question number
    total_questions: int  # Total questions in assessment
    round_type: str
    round_name: str  # Human readable round name
    question_type: str
    question_text: str
    points: int
    time_limit_seconds: Optional[int] = None
    difficulty: str

    # MCQ options
    options: Optional[List[Dict[str, str]]] = None

    # Coding specific
    problem_title: Optional[str] = None
    input_format: Optional[str] = None
    output_format: Optional[str] = None
    constraints: Optional[List[str]] = None
    sample_input: Optional[str] = None
    sample_output: Optional[str] = None
    starter_code: Optional[Dict[str, str]] = None

    @field_validator('starter_code', mode='before')
    @classmethod
    def normalize_starter_code(cls, v):
        """Convert string starter_code to dict — LLM sometimes generates a plain string."""
        if isinstance(v, str) and v:
            return {"default": v}
        return v

    # Compiler configuration (for language filtering)
    coding_enabled: Optional[bool] = None  # True if compiler is configured for this assessment
    coding_languages: Optional[List[str]] = None  # Assigned languages for this assessment

    # Tags
    tags: List[str] = []

    # Progress - nested object as frontend expects
    round_progress: RoundProgress

    # Previous answer if resuming
    previous_answer: Optional[PreviousAnswer] = None

    # All question statuses for progress tracking
    all_question_statuses: Optional[List[QuestionStatus]] = None


# Resolve forward reference for StartAssessmentResponse
StartAssessmentResponse.model_rebuild()


class AnswerSubmitRequest(BaseModel):
    """Submit answer for current question"""
    question_id: str
    answer_type: Optional[str] = None  # text, video, mcq, code - auto-detected if not provided
    text_response: Optional[str] = None
    video_url: Optional[str] = None
    video_response_url: Optional[str] = None  # Frontend alternate field name
    selected_options: Optional[List[str]] = None  # For MCQs
    code_submission: Optional[str] = None
    codeSubmission: Optional[str] = None  # Frontend alternate field name (camelCase)
    code: Optional[str] = None  # Another possible frontend field name
    code_input: Optional[str] = None
    code_language: Optional[str] = None
    language: Optional[str] = None  # Frontend alternate field name
    code_execution_status: Optional[str] = None
    code_execution_output: Optional[str] = None
    code_execution_error: Optional[str] = None
    time_taken_seconds: Optional[int] = 0  # Default to 0 if not provided
    is_draft: Optional[bool] = True  # True = draft (auto-save, editable), False = submitted (locked)

    def get_video_url(self) -> Optional[str]:
        """Get video URL from either field"""
        return self.video_url or self.video_response_url

    def get_code_language(self) -> Optional[str]:
        """Get code language from either field"""
        return self.code_language or self.language

    def get_code_submission(self) -> Optional[str]:
        """Get code submission from any of the possible field names"""
        return self.code_submission or self.codeSubmission or self.code

    def get_answer_type(self) -> str:
        """Auto-detect answer type if not provided"""
        if self.answer_type:
            return self.answer_type
        if self.get_code_submission():
            return "code"
        if self.selected_options:
            return "mcq"
        if self.get_video_url():
            return "video"
        return "text"


class HRAnswerItemRequest(BaseModel):
    question_text: str
    answer_type: Optional[str] = "text"
    answer_text: Optional[str] = None


class HRAnswersSubmitRequest(BaseModel):
    answers: List[HRAnswerItemRequest]


class HRAnswersSubmitResponse(BaseModel):
    success: bool
    saved_count: int
    message: str


class ProgressInfo(BaseModel):
    """Progress information for answered questions"""
    answered: int
    total: int
    percent: float


class AnswerSubmitResponse(BaseModel):
    """Response after submitting answer"""
    success: bool
    question_id: str
    saved: bool
    time_taken_seconds: int
    next_question: Optional[QuestionResponse]
    is_last_question: bool
    progress: ProgressInfo
    message: str
    # Additional fields for backwards compatibility
    has_next_question: Optional[bool] = None
    round_completed: Optional[bool] = None
    assessment_completed: Optional[bool] = None


class HeartbeatRequest(BaseModel):
    """Heartbeat to keep session alive"""
    timestamp: Optional[datetime] = None  # Will default to now if not provided
    tab_visible: Optional[bool] = True  # Default to visible
    camera_active: Optional[bool] = None
    screen_share_active: Optional[bool] = None
    client_remaining_seconds: Optional[int] = None


class ProctorEventRequest(BaseModel):
    """Proctoring event from candidate browser"""
    event_type: str  # tab_switch, copy_attempt, paste_attempt, screenshot, camera_snapshot
    timestamp: Optional[datetime] = None  # Will default to now if not provided
    details: Optional[Dict[str, Any]] = None
    event_data: Optional[Dict[str, Any]] = None  # Frontend alternate field name
    snapshot_url: Optional[str] = None

    def get_details(self) -> Optional[Dict[str, Any]]:
        """Get details from either field"""
        return self.details or self.event_data


class QuestionEvaluationResponse(BaseModel):
    """Evaluation details for a single question"""
    question_id: str
    question_text: str
    round_type: str
    question_type: str
    score: float
    points_earned: float
    points_possible: float
    is_correct: bool
    feedback: str  # Summary/main feedback text
    feedback_summary: Optional[str] = None  # One-line assessment
    ideal_answer: Optional[str] = None  # What a correct/good answer should include (for text questions)
    strengths: List[str]
    areas_for_improvement: List[str]
    penalties_applied: List[str] = []  # Any penalties (buzzwords, etc.)
    # Candidate's answer
    candidate_answer_text: Optional[str] = None
    candidate_selected_options: Optional[List[str]] = None
    candidate_code_submission: Optional[str] = None
    candidate_code_input: Optional[str] = None
    candidate_code_execution_status: Optional[str] = None
    candidate_code_execution_output: Optional[str] = None
    candidate_code_execution_error: Optional[str] = None
    candidate_test_results: Optional[Dict[str, Any]] = None
    # Correct answer (for MCQ)
    correct_answer: Optional[List[str]] = None
    # Options (for MCQ - to show option text)
    options: Optional[List[Dict[str, str]]] = None
    # Expected answer points (for text questions)
    expected_answer_points: Optional[List[str]] = None


class RoundScoreResponse(BaseModel):
    """Score breakdown for a round"""
    round_type: str
    raw_score: float
    weighted_score: float
    questions_total: int
    questions_correct: int
    weightage_percent: float


class CandidateInsightsResponse(BaseModel):
    """Insights about candidate performance"""
    strengths: List[str]
    improvement_areas: List[str]
    skill_assessment: Dict[str, str]
    summary: str


class TimeAnalysisResponse(BaseModel):
    """Time analysis for the assessment"""
    total_time_taken_seconds: int
    average_time_per_question: float
    time_management_rating: str


class AssessmentResultResponse(BaseModel):
    """Final results to show candidate"""
    attempt_id: str
    candidate_name: str
    assessment_title: str
    jd_title: str
    completed_at: datetime
    time_spent_seconds: int
    overall_score: float
    pass_status: str
    passing_threshold: float
    hiring_recommendation: str
    recommendation_reason: str
    round_scores: List[RoundScoreResponse]
    question_evaluations: List[QuestionEvaluationResponse]
    candidate_insights: CandidateInsightsResponse
    time_analysis: TimeAnalysisResponse


# ==================== HELPER FUNCTIONS ====================

async def get_invitation_by_token(token: str) -> tuple:
    """
    Validate invitation token and return invitation with tenant context.
    Returns (invitation, tenant_db_session, error_message)
    """
    # Token is the invitation_token UUID
    # We need to find it in the control plane first, then get tenant context

    # For now, we'll query all tenant schemas - in production,
    # you'd have a lookup table in control plane
    # This is a simplified approach

    return None, None, "Token validation requires tenant context"


def parse_invitation_token_or_404(token: str) -> UUID:
    try:
        return UUID(str(token))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=404,
            detail="Invalid or expired invitation token"
        )


async def validate_token_and_get_context(token: str, request: Request):
    """
    Validate the invitation token and return the database context.
    This is a dependency for all candidate endpoints.
    """
    # In a real implementation, you'd look up the token in a central registry
    # For now, we expect the token to be passed with tenant info in headers
    # or we use a token registry

    pass


# ==================== BACKGROUND SCORING ====================

async def run_background_scoring_legacy(scoring_info: dict):
    """
    Run scoring agent in background after assessment completion (legacy version).
    This allows the candidate to see 'Assessment Completed' immediately
    while scoring happens asynchronously.

    NOTE: This is the legacy version that takes a dict. The newer version
    with individual parameters is defined later in this file.
    """
    import traceback

    print(f"[SCORING] Background scoring started for attempt {scoring_info['attempt_id']}")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            scoring_info['tenant_db_name'],
            scoring_info['tenant_schema'],
            scoring_info['tenant_host'],
            int(scoring_info['tenant_port']) if scoring_info['tenant_port'] else None,
            scoring_info['isolation_type'],
        ) as db:
            # Get attempt
            from uuid import UUID
            attempt_id = UUID(scoring_info['attempt_id'])

            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .options(
                    joinedload(AssessmentAttempt.invitation)
                    .joinedload(AssessmentInvitation.assessment)
                    .joinedload(Assessment.job_description)  # Eager load JD for scoring
                )
                .where(AssessmentAttempt.id == attempt_id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                print(f"[SCORING] Attempt not found: {attempt_id}")
                return

            invitation = attempt.invitation
            assessment = invitation.assessment

            # Get all questions with answers
            questions_result = await db.execute(
                select(AssessmentQuizAns)
                .where(AssessmentQuizAns.attempt_id == attempt.id)
                .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
            )
            quiz_answers = questions_result.scalars().all()

            if not quiz_answers:
                print(f"[SCORING] No questions found for attempt {attempt_id}")
                return

            print(f"[SCORING] Found {len(quiz_answers)} questions to score")

            # Log each question and answer for debugging
            for i, q in enumerate(quiz_answers):
                print(f"[SCORING] Q{i+1}: {q.question_text[:80]}...")
                print(f"[SCORING]   Answer: {(q.candidate_answer_text or 'N/A')[:100]}...")
                print(f"[SCORING]   Round: {q.round_type}, Type: {q.question_type}")

            tenant_context = await get_tenant_connection_context_by_tenant_id(attempt.invitation.tenant_id)
            if await ensure_coding_test_results_for_scoring(
                TenantDatabaseManager(),
                attempt.id,
                quiz_answers,
                tenant_context=tenant_context,
            ):
                refreshed_questions = await db.execute(
                    select(AssessmentQuizAns)
                    .where(AssessmentQuizAns.attempt_id == attempt.id)
                    .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
                )
                quiz_answers = refreshed_questions.scalars().all()

            # Build inputs for scoring agent
            scoring_input = build_scoring_input(attempt, quiz_answers)
            assessment_config = build_assessment_config_for_scoring(assessment)

            # Log the built inputs
            import json
            print(f"[SCORING] Assessment config: {json.dumps(assessment_config, indent=2)}")
            print(f"[SCORING] Scoring input questions count: {len(scoring_input.get('questions', []))}")

            # Run scoring agent with retry mechanism (3 attempts)
            import asyncio
            MAX_SCORING_RETRIES = 3
            RETRY_DELAY_SECONDS = 2

            scoring_result = None
            last_error = None

            for retry_attempt in range(1, MAX_SCORING_RETRIES + 1):
                try:
                    print(f"[SCORING] Calling scoring agent (attempt {retry_attempt}/{MAX_SCORING_RETRIES})...")
                    scoring_agent = ScoringAgent()
                    scoring_result = await scoring_agent.evaluate_assessment(
                        assessment_config, scoring_input
                    )

                    # Validate that we got a valid result
                    if scoring_result and isinstance(scoring_result.get("overall_score"), (int, float)):
                        print(f"[SCORING] Scoring agent succeeded on attempt {retry_attempt}")
                        break
                    else:
                        raise ValueError(f"Invalid scoring result: {scoring_result}")

                except Exception as scoring_error:
                    last_error = scoring_error
                    print(f"[SCORING] Attempt {retry_attempt} failed: {scoring_error}")

                    if retry_attempt < MAX_SCORING_RETRIES:
                        print(f"[SCORING] Retrying in {RETRY_DELAY_SECONDS} seconds...")
                        await asyncio.sleep(RETRY_DELAY_SECONDS)
                    else:
                        print(f"[SCORING] All {MAX_SCORING_RETRIES} attempts failed. Raising error.")
                        raise last_error

            deterministic_pass_fail = compute_assessment_pass_fail_from_question_scores(
                quiz_answers,
                scoring_result.get("question_evaluations", []),
            )
            scoring_result["round_scores"] = normalize_round_scores_from_actual_data(
                assessment,
                quiz_answers,
                scoring_result.get("question_evaluations", []),
                scoring_result.get("round_scores", []),
            )
            scoring_result["overall_score"] = deterministic_pass_fail["average_score"]
            scoring_result["pass_status"] = deterministic_pass_fail["pass_status"]
            scoring_result["passing_threshold"] = deterministic_pass_fail["passing_threshold"]
            if deterministic_pass_fail.get("invalid"):
                scoring_result["candidate_insights"] = {
                    "summary": "Assessment marked invalid because no Technical or Coding questions were available for scoring.",
                    "strengths": [],
                    "improvement_areas": [],
                    "review_required": True,
                }
                scoring_result["hiring_recommendation"] = "pending_review"
                scoring_result["recommendation_reason"] = deterministic_pass_fail.get("review_reason")

            overall_score = scoring_result.get("overall_score", 0)
            print(f"[SCORING] Scoring complete! Overall score: {overall_score}%")

            # Check if result already exists for this attempt
            existing_result = await db.execute(
                select(AssessmentResult).where(AssessmentResult.attempt_id == attempt.id)
            )
            existing_result = existing_result.scalar_one_or_none()

            if existing_result:
                # Update existing result
                print(f"[SCORING] Updating existing result for attempt {attempt.id}")
                existing_result.overall_score = overall_score
                existing_result.pass_status = scoring_result.get("pass_status", "failed")
                existing_result.passing_threshold = scoring_result.get("passing_threshold", 70)
                existing_result.round_scores = scoring_result.get("round_scores", [])
                existing_result.candidate_insights = scoring_result.get("candidate_insights")
                existing_result.hiring_recommendation = scoring_result.get("hiring_recommendation")
                existing_result.recommendation_reason = scoring_result.get("recommendation_reason")
                existing_result.summary = scoring_result.get("candidate_insights", {}).get("summary")
                existing_result.total_time_taken_seconds = attempt.time_spent_seconds
            else:
                # Store new results with ON CONFLICT to handle race conditions
                print(f"[SCORING] Creating new result for attempt {attempt.id}")

                from sqlalchemy.dialects.postgresql import insert
                from app.models.assessment import AssessmentResult as AssessmentResultModel

                insert_stmt = insert(AssessmentResultModel).values(
                    attempt_id=attempt.id,
                    overall_score=overall_score,
                    pass_status=scoring_result.get("pass_status", "failed"),
                    passing_threshold=scoring_result.get("passing_threshold", 70),
                    round_scores=scoring_result.get("round_scores", []),
                    candidate_insights=scoring_result.get("candidate_insights"),
                    hiring_recommendation=scoring_result.get("hiring_recommendation"),
                    recommendation_reason=scoring_result.get("recommendation_reason"),
                    summary=scoring_result.get("candidate_insights", {}).get("summary"),
                    total_time_taken_seconds=attempt.time_spent_seconds,
                ).on_conflict_do_update(
                    index_elements=['attempt_id'],
                    set_={
                        'overall_score': overall_score,
                        'pass_status': scoring_result.get("pass_status", "failed"),
                        'passing_threshold': scoring_result.get("passing_threshold", 70),
                        'round_scores': scoring_result.get("round_scores", []),
                        'candidate_insights': scoring_result.get("candidate_insights"),
                        'hiring_recommendation': scoring_result.get("hiring_recommendation"),
                        'recommendation_reason': scoring_result.get("recommendation_reason"),
                        'summary': scoring_result.get("candidate_insights", {}).get("summary"),
                        'total_time_taken_seconds': attempt.time_spent_seconds,
                    }
                )
                await db.execute(insert_stmt)
                print(f"[SCORING] Result inserted/updated with ON CONFLICT handling")

            # Update attempt with score
            attempt.overall_score = overall_score
            pass_status = scoring_result.get("pass_status")
            attempt.passed = True if pass_status == "passed" else (False if pass_status == "failed" else None)

            # Update individual question scores
            for q_eval in scoring_result.get("question_evaluations", []):
                q_id = q_eval.get("question_id")
                if q_id:
                    # Handle feedback - could be string or object
                    feedback_data = q_eval.get("feedback", "")
                    if isinstance(feedback_data, dict):
                        # Store full feedback as JSON string (includes correct_answer for text questions)
                        import json
                        feedback_text = json.dumps(feedback_data)
                        strengths = feedback_data.get("strengths", [])
                        improvements = feedback_data.get("improvements", [])
                    else:
                        feedback_text = str(feedback_data) if feedback_data else ""
                        strengths = q_eval.get("strengths", [])
                        improvements = q_eval.get("improvements", q_eval.get("areas_for_improvement", []))

                    # Fetch question to get its points value
                    q_result = await db.execute(
                        select(AssessmentQuizAns).where(AssessmentQuizAns.id == q_id)
                    )
                    question = q_result.scalar_one_or_none()
                    q_points = float(question.points if question and question.points else 10)

                    # AI may return score as 0-100 (%) or 0-10 (raw). Normalize to 0-100.
                    raw_score = float(q_eval.get("score", 0) or 0)
                    if raw_score <= q_points and q_points > 0:
                        # AI returned raw points (e.g. 10/10), convert to percentage
                        score_percent = (raw_score / q_points) * 100
                    else:
                        score_percent = raw_score  # already 0-100

                    # Use AI's points_earned directly if provided, else derive from score_percent
                    ai_points_earned = q_eval.get("points_earned")
                    if ai_points_earned is not None:
                        points_earned = round(min(float(ai_points_earned), q_points))
                    else:
                        points_earned = round((score_percent / 100) * q_points)

                    round_type = (question.round_type or "").lower() if question else ""
                    if round_type in ("technical", "coding"):
                        is_correct = score_percent >= 70
                    else:
                        is_correct = False

                    await db.execute(
                        update(AssessmentQuizAns)
                        .where(AssessmentQuizAns.id == q_id)
                        .values(
                            score=score_percent,
                            points_earned=points_earned,
                            is_correct=is_correct,
                            feedback=feedback_text,
                            strengths=strengths,
                            improvements=improvements,
                            scored_at=tz_now(),
                            status="scored",
                        )
                    )

            await db.commit()
            print(f"[SCORING] Results stored successfully for attempt {attempt_id}")

            # Generate AI-powered candidate insights (Tech & Coding only)
            try:
                from app.agents.candidate_insights_agent import CandidateInsightsAgent
                from app.config import settings

                if settings.OPENAI_API_KEY:
                    print(f"[INSIGHTS] Generating AI-powered candidate insights...")

                    # Get the result ID
                    result_query = await db.execute(
                        select(AssessmentResult).where(AssessmentResult.attempt_id == attempt.id)
                    )
                    result = result_query.scalar_one_or_none()

                    if result:
                        insights_agent = CandidateInsightsAgent(openai_api_key=settings.OPENAI_API_KEY)
                        insights_agent.tenant_id = str(attempt.invitation.tenant_id)
                        insights = await insights_agent.generate_insights(
                            db=db,
                            attempt_id=str(attempt.id),
                            result_id=str(result.id)
                        )
                        print(f"[INSIGHTS] AI insights generated successfully")
                    else:
                        print(f"[INSIGHTS] Warning: Could not find result to attach insights")
                else:
                    print(f"[INSIGHTS] Skipping - OpenAI API key not configured")
            except Exception as insights_error:
                print(f"[INSIGHTS] Error generating insights: {insights_error}")
                # Don't fail the entire process if insights generation fails

            # UN04 time-based deduction removed — 1 AS unit is deducted upfront at assessment start.

    except Exception as e:
        print(f"[SCORING] AI scoring failed: {e}")
        traceback.print_exc()

        # NO FALLBACK SCORING - Only AI evaluation is used
        # Create an error result so the frontend knows scoring failed
        try:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                scoring_info['tenant_db_name'],
                scoring_info['tenant_schema'],
                scoring_info['tenant_host'],
                int(scoring_info['tenant_port']) if scoring_info['tenant_port'] else None,
                scoring_info['isolation_type'],
            ) as db:
                from uuid import UUID
                attempt_id = UUID(scoring_info['attempt_id'])

                # Check if result already exists
                existing_result = await db.execute(
                    select(AssessmentResult).where(AssessmentResult.attempt_id == attempt_id)
                )
                if existing_result.scalar_one_or_none():
                    print(f"[SCORING] Result already exists for attempt {attempt_id}")
                else:
                    # Create error result - scoring failed, needs retry
                    error_result = AssessmentResult(
                        attempt_id=attempt_id,
                        overall_score=0,
                        pass_status="error",
                        passing_threshold=70,
                        round_scores=[],
                        candidate_insights={
                            "summary": "AI scoring failed. Please retry or contact support.",
                            "strengths": [],
                            "improvement_areas": [],
                        },
                        hiring_recommendation="pending_review",
                        recommendation_reason=f"AI scoring error: {str(e)[:200]}. Retry required.",
                        summary="AI scoring failed. Please retry.",
                        total_time_taken_seconds=0,
                    )
                    db.add(error_result)
                    await db.commit()
                    print(f"[SCORING] Created error result for attempt {attempt_id} - AI scoring required")

                    # Log scoring failure to audit trail
                    try:
                        assessment_for_audit = await db.execute(
                            select(Assessment).where(Assessment.id == scoring_info['assessment_id'])
                        )
                        assessment_obj = assessment_for_audit.scalar_one_or_none()
                        if assessment_obj:
                            await log_audit(
                                db=db,
                                tenant_id=assessment_obj.tenant_id,
                                user_id=assessment_obj.created_by,
                                action=AuditAction.SCORING_FAILED,
                                entity_type="assessment_attempt",
                                entity_id=attempt_id,
                                details={
                                    "status": "failed",
                                    "assessment_id": str(scoring_info['assessment_id']),
                                    "attempt_id": str(attempt_id),
                                    "error": str(e)[:500],
                                    "scoring_status": "error",
                                },
                                auto_commit=True,
                            )
                    except Exception as audit_error:
                        print(f"[SCORING] Warning: failed to write scoring failure audit log: {audit_error}")

        except Exception as error_result_error:
            print(f"[SCORING] CRITICAL: Cannot create error result: {error_result_error}")


# ==================== API ENDPOINTS ====================

# 1x1 transparent GIF bytes — standard tracking pixel
_TRACKING_PIXEL = bytes([
    0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 0x01, 0x00,
    0x01, 0x00, 0x80, 0x00, 0x00, 0x00, 0x00, 0x00,
    0xFF, 0xFF, 0xFF, 0x21, 0xF9, 0x04, 0x01, 0x00,
    0x00, 0x00, 0x00, 0x2C, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x01, 0x00, 0x00, 0x02, 0x01, 0x44,
    0x00, 0x3B,
])


@router.get("/track/email/{token}/open")
async def track_email_open(token: str):
    """
    Email open tracking pixel.
    Embedded as a 1x1 invisible image in invitation emails.
    When the recipient's email client loads the image, this endpoint records
    the first-open timestamp (email_read_at) on the invitation.
    Always returns a transparent GIF — never errors, to avoid broken-image icons.
    """
    from fastapi.responses import Response
    from sqlalchemy import text

    try:
        tenant_info = await find_invitation_tenant(token)
        if tenant_info:
            tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                tenant_db_name,
                tenant_schema,
                tenant_host,
                int(tenant_port) if tenant_port else None,
                "SCHEMA" if tenant_schema else "DATABASE",
            ) as db:
                # Only stamp the first open — ignore repeat pixel loads
                await db.execute(
                    text("""
                        UPDATE assessment_invitations
                        SET email_read_at = :now
                        WHERE invitation_token = :token
                          AND email_read_at IS NULL
                    """),
                    {"now": tz_now(), "token": token},
                )
                await db.commit()
    except Exception as e:
        print(f"[TRACK] Pixel error for token {token}: {e}")

    return Response(content=_TRACKING_PIXEL, media_type="image/gif", headers={
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Pragma": "no-cache",
    })


async def find_invitation_tenant(token: str):
    """
    Find which tenant owns this invitation token by searching all tenant schemas.
    Returns (tenant_db_name, tenant_schema, tenant_host, tenant_port) or None.

    Optimized: Groups tenants by database and queries all schemas via UNION ALL
    instead of opening separate connections per tenant.
    Results are cached in-memory because token→tenant mapping never changes.
    """
    # ── Fast path: return from cache ──
    if token in _tenant_lookup_cache:
        return _tenant_lookup_cache[token]

    from app.database import get_db, AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select, text
    import asyncio
    token_uuid = parse_invitation_token_or_404(token)

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.database_name.isnot(None))
        )
        tenants = result.scalars().all()

    if not tenants:
        return None

    # Group tenants by (database_name, host, port) to minimize connections
    db_groups: dict = {}
    for tenant in tenants:
        key = (tenant.database_name, tenant.database_host, tenant.database_port)
        if key not in db_groups:
            db_groups[key] = []
        db_groups[key].append(tenant)

    async def search_db_group(key, group_tenants):
        """Search all schemas in one database using UNION ALL query"""
        db_name, db_host, db_port = key
        try:
            if not group_tenants:
                return None

            first_tenant = group_tenants[0]
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                first_tenant.database_name,
                first_tenant.schema_name,
                first_tenant.database_host,
                first_tenant.database_port,
                "SCHEMA" if first_tenant.schema_name else "DATABASE",
            ) as tenant_db:
                # Pre-filter to only schemas that have the assessment_invitations table
                all_schemas = [t.schema_name or "public" for t in group_tenants]
                exists_result = await tenant_db.execute(
                    text(
                        "SELECT table_schema FROM information_schema.tables "
                        "WHERE table_name = 'assessment_invitations' "
                        "AND table_schema = ANY(:schemas)"
                    ),
                    {"schemas": all_schemas},
                )
                valid_schemas = {row[0] for row in exists_result.fetchall()}

                schema_queries = []
                for t in group_tenants:
                    schema = t.schema_name or "public"
                    if schema not in valid_schemas:
                        continue
                    schema_queries.append(
                        f"SELECT '{t.database_name}' as db_name, '{t.schema_name or ''}' as schema_name, "
                        f"'{t.database_host or ''}' as db_host, '{t.database_port or ''}' as db_port "
                        f"FROM \"{schema}\".assessment_invitations "
                        f"WHERE invitation_token = CAST(:token AS uuid)"
                    )

                if not schema_queries:
                    return None

                union_sql = " UNION ALL ".join(schema_queries) + " LIMIT 1"
                check_result = await tenant_db.execute(text(union_sql), {"token": str(token_uuid)})
                row = check_result.fetchone()
                if row:
                    return (
                        row[0],
                        row[1] or None,
                        row[2] or None,
                        row[3] or None,
                    )
        except Exception as e:
            print(f"[CANDIDATE] Error searching db group {db_name}: {e}")
            # Fallback: search tenants individually
            for tenant in group_tenants:
                try:
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        tenant.database_name,
                        tenant.schema_name,
                        tenant.database_host,
                        tenant.database_port,
                        "SCHEMA" if tenant.schema_name else "DATABASE",
                    ) as tenant_db:
                        check_result = await tenant_db.execute(
                            text("SELECT id FROM assessment_invitations WHERE invitation_token = CAST(:token AS uuid)"),
                            {"token": str(token_uuid)}
                        )
                        if check_result.fetchone():
                            return (
                                tenant.database_name,
                                tenant.schema_name,
                                tenant.database_host,
                                tenant.database_port,
                            )
                except Exception as e2:
                    print(f"[CANDIDATE] Error checking tenant {tenant.id}: {e2}")
                    continue
        return None

    # Search all database groups concurrently
    tasks = [search_db_group(key, group) for key, group in db_groups.items()]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    for r in results:
        if r and not isinstance(r, Exception):
            # ── Cache the result (evict oldest if at capacity) ──
            if len(_tenant_lookup_cache) >= _TENANT_CACHE_MAX:
                # Drop ~10% of entries to amortise eviction cost
                for _k in list(_tenant_lookup_cache)[:_TENANT_CACHE_MAX // 10]:
                    _tenant_lookup_cache.pop(_k, None)
            _tenant_lookup_cache[token] = r
            return r

    return None


async def get_tenant_connection_context_by_tenant_id(
    tenant_id: UUID,
) -> Optional[Tuple[str, Optional[str], Optional[str], Optional[int], str]]:
    """Resolve tenant DB connection details from the landlord DB."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.id == tenant_id)
        )
        tenant = result.scalar_one_or_none()
        if not tenant or not tenant.database_name:
            return None

        isolation_type = tenant.isolation_type or "DATABASE"
        return (
            tenant.database_name,
            tenant.schema_name,
            tenant.database_host,
            tenant.database_port,
            isolation_type,
        )


# Pydantic models for identity verification
class IdentityVerificationRequest(BaseModel):
    candidate_email: str


class IdentityVerificationResponse(BaseModel):
    verified: bool
    message: str


@router.post("/assessment/{token}/verify-identity", response_model=IdentityVerificationResponse)
async def verify_candidate_identity(
    token: str,
    verification: IdentityVerificationRequest,
    request: Request,
    _: None = Depends(block_authenticated_admin_recruiter)
):
    """
    Verify candidate identity before allowing access to assessment.
    Compares provided email with invitation data.

    Security feature to ensure only the invited candidate can access the assessment link.
    """
    token_uuid = parse_invitation_token_or_404(token)
    # Find tenant for this invitation token
    tenant_info = await find_invitation_tenant(token)
    if not tenant_info:
        raise HTTPException(
            status_code=404,
            detail="Invalid or expired invitation token"
        )

    tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
    isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        incoming_session_token = _get_incoming_session_token(request)
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation by token
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token_uuid)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                return IdentityVerificationResponse(
                    verified=False,
                    message="Invalid or expired invitation token"
                )

            # Normalize inputs for comparison (case-insensitive, trimmed)
            provided_email = verification.candidate_email.strip().lower()
            stored_email = invitation.candidate_email.strip().lower()

            # Verify email matches
            if provided_email == stored_email:
                print(f"[IDENTITY] ✅ Verification successful for {mask_email(invitation.candidate_email)}")
                return IdentityVerificationResponse(
                    verified=True,
                    message="Identity verified successfully"
                )
            else:
                # Log failed attempt (security audit)
                print(f"[IDENTITY] ❌ Verification failed for token {token[:8]}... (email mismatch)")

                return IdentityVerificationResponse(
                    verified=False,
                    message="The email you entered does not match our records. Please check your invitation email and try again."
                )

    except Exception as e:
        print(f"[IDENTITY] Error during verification: {e}")
        raise HTTPException(
            status_code=500,
            detail="An error occurred during identity verification. Please try again."
        )


@router.get("/assessment/{token}", response_model=AssessmentInfoResponse)
async def get_assessment_info(token: str, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Get assessment information for a candidate.
    Token is the invitation_token from the email link.

    AS-20: This endpoint is for candidates only. Authenticated Admin/Recruiter users are blocked.
    """
    token_uuid = parse_invitation_token_or_404(token)
    # First try to get tenant info from query params (if provided)
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    # If no db params provided, search for the token across all tenants
    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(
                status_code=404,
                detail="Invalid or expired invitation token"
            )
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        incoming_session_token = _get_incoming_session_token(request)
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation by token
            result = await db.execute(
                select(AssessmentInvitation)
                .options(
                    joinedload(AssessmentInvitation.assessment)
                    .joinedload(Assessment.job_description)
                )
                .where(AssessmentInvitation.invitation_token == token_uuid)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid or expired invitation")

            assessment = invitation.assessment
            jd = assessment.job_description if assessment else None

            # Validate candidate name and role query params (anti-tampering)
            from urllib.parse import unquote
            param_c = request.query_params.get("c")
            param_r = request.query_params.get("r")
            if param_c is not None:
                decoded_name = unquote(param_c).strip()
                if decoded_name.lower() != (invitation.candidate_name or "").strip().lower():
                    raise HTTPException(status_code=403, detail="Access denied: invalid invitation link")
            if param_r is not None:
                decoded_role = unquote(param_r).strip()
                jd_title = jd.title.strip() if jd and jd.title else ""
                if decoded_role.lower() != jd_title.lower():
                    raise HTTPException(status_code=403, detail="Access denied: invalid invitation link")

            # Check expiration
            is_expired = False
            if invitation.expires_at and invitation.expires_at < tz_now():
                is_expired = True

            # Check for existing attempt (get latest if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()
            now = tz_now()
            recovery = None
            attempt_lock_timed_out = False
            attempt_snapshot = None
            if attempt:
                recovery = _sync_attempt_pause_state(
                    attempt,
                    now,
                    incoming_session_token=incoming_session_token,
                    auto_resume=True,
                )
                # Capture values before commit. After a rollback on lock timeout
                # the ORM object is expired; touching attributes would trigger an
                # async reload from sync context and raise MissingGreenlet.
                attempt_snapshot = {
                    "id": attempt.id,
                    "completed_at": attempt.completed_at,
                    "started_at": attempt.started_at,
                    "session_token": attempt.session_token,
                    "questions_generated_at": attempt.questions_generated_at,
                    "status": attempt.status,
                }
                try:
                    await db.commit()
                except DBAPIError as db_err:
                    error_text = str(db_err)
                    if "LockNotAvailableError" in error_text or "lock timeout" in error_text.lower():
                        await db.rollback()
                        attempt_lock_timed_out = True
                        print(f"[CANDIDATE] Assessment info pause-state sync skipped due to transient lock timeout for attempt {attempt_snapshot['id']}")
                    else:
                        raise

            # Determine attempt status
            safe_attempt_id = attempt_snapshot["id"] if attempt_snapshot else (attempt.id if attempt else None)
            safe_attempt_completed_at = attempt_snapshot["completed_at"] if attempt_snapshot else (attempt.completed_at if attempt else None)
            safe_attempt_started_at = attempt_snapshot["started_at"] if attempt_snapshot else (attempt.started_at if attempt else None)
            safe_attempt_session_token = attempt_snapshot["session_token"] if attempt_snapshot else (attempt.session_token if attempt else None)
            attempt_id = str(safe_attempt_id) if safe_attempt_id else None
            attempt_status = None
            if attempt:
                if safe_attempt_completed_at:
                    attempt_status = "completed"
                    print(f"[DEBUG] Attempt {attempt_id} has completed_at={safe_attempt_completed_at}")
                elif safe_attempt_started_at:
                    attempt_status = "in_progress"
                    print(f"[DEBUG] Attempt {attempt_id} is in_progress, started_at={safe_attempt_started_at}")
                else:
                    attempt_status = "not_started"
                    print(f"[DEBUG] Attempt {attempt_id} not started yet")

            # ========== SINGLE SESSION SUPPORT ==========
            # NOTE: Session enforcement is NOT done here on GET /assessment/{token}
            # because page refresh would lose the session token from browser memory.
            # Instead, we return the existing session_token in the response so the
            # frontend can use it for subsequent state-changing requests.
            # Session enforcement is done on POST/PUT endpoints (answer, submit, etc.)
            existing_session_token = safe_attempt_session_token if attempt_status == "in_progress" else None
            if existing_session_token:
                print(f"[SESSION-INFO] Returning existing session token for in-progress assessment")
            time_remaining_seconds = None
            is_paused = bool(recovery.get("is_paused")) if recovery else False
            pause_reason = recovery.get("pause_reason") if recovery else None
            if attempt and safe_attempt_started_at and not safe_attempt_completed_at:
                time_remaining_seconds = _get_time_remaining_seconds(
                    attempt,
                    assessment.duration_minutes if assessment else 0,
                    now=now,
                )
            # ========== END SINGLE SESSION SUPPORT ==========

            # Check if attempt has questions (for proper resume detection)
            has_questions = False
            if attempt and safe_attempt_id:
                question_check = await db.execute(
                    select(AssessmentQuizAns)
                    .where(AssessmentQuizAns.attempt_id == safe_attempt_id)
                    .limit(1)
                )
                has_questions = question_check.scalar_one_or_none() is not None

            # ========== FALSE COMPLETION DETECTION ==========
            # If attempt is marked completed but candidate never answered any questions,
            # this was a false completion (e.g., from a bug or error during previous flow).
            # Auto-reset so the candidate can actually take the assessment.
            #
            # IMPORTANT: Only reset if questions were NEVER generated (has_questions=False).
            # If questions were generated but none answered, the candidate opened the
            # assessment and the timer expired — that is a LEGITIMATE completion and
            # must NOT be reset.
            if attempt and not attempt_lock_timed_out and safe_attempt_completed_at and attempt_status == "completed":
                answered_check = await db.execute(
                    select(AssessmentQuizAns)
                    .where(
                        AssessmentQuizAns.attempt_id == safe_attempt_id,
                        or_(
                            AssessmentQuizAns.candidate_answer_text.isnot(None),
                            AssessmentQuizAns.candidate_selected_options.isnot(None),
                            AssessmentQuizAns.candidate_code_submission.isnot(None),
                        )
                    )
                    .limit(1)
                )
                has_any_answer = answered_check.scalar_one_or_none() is not None

                if not has_any_answer and not has_questions:
                    print(f"[DEBUG] FALSE COMPLETION DETECTED for attempt {attempt_id} - no answers given and no questions generated, resetting")
                    # Reset the attempt - clear completion and start markers
                    attempt.completed_at = None
                    attempt.time_spent_seconds = None
                    attempt.started_at = None
                    attempt.session_token = None
                    if attempt.questions_generated_at:
                        # Questions already generated - set to ready so startAssessment can use them
                        attempt.status = "ready"
                    else:
                        attempt.status = "not_started"

                    # Reset the invitation status so can_start works
                    invitation.status = InvitationStatus.STARTED if invitation.consent_accepted else InvitationStatus.PENDING
                    invitation.completed_at = None

                    await db.commit()

                    # Re-evaluate attempt_status (started_at is now None)
                    attempt_status = "not_started"
                    print(f"[DEBUG] Attempt reset - new status: {attempt_status}, attempt.status: {attempt.status}, invitation status: {invitation.status}")
            # ========== END FALSE COMPLETION DETECTION ==========

            # ========== DUPLICATE ATTEMPT PREVENTION ==========
            # Check if this email has already completed this assessment (via any invitation)
            # This prevents the same candidate from taking the assessment multiple times
            email_completed_check = await db.execute(
                select(AssessmentInvitation)
                .join(AssessmentAttempt, AssessmentInvitation.id == AssessmentAttempt.invitation_id)
                .where(
                    AssessmentInvitation.candidate_email == invitation.candidate_email,
                    AssessmentInvitation.assessment_id == invitation.assessment_id,
                    AssessmentInvitation.status == InvitationStatus.COMPLETED,
                    AssessmentAttempt.completed_at.isnot(None)
                )
                .limit(1)
            )
            existing_completion = email_completed_check.scalar_one_or_none()

            # If this email has already completed the assessment (and it's a different invitation),
            # block them from using this link
            has_completed_before = existing_completion is not None and existing_completion.id != invitation.id

            # Also check current invitation's completion status with actual answers
            current_invitation_completed = False
            if attempt and safe_attempt_completed_at:
                # Verify there are actual answers to confirm legitimate completion
                answer_verify_check = await db.execute(
                    select(AssessmentQuizAns)
                    .where(
                        AssessmentQuizAns.attempt_id == safe_attempt_id,
                        or_(
                            AssessmentQuizAns.candidate_answer_text.isnot(None),
                            AssessmentQuizAns.candidate_selected_options.isnot(None),
                            AssessmentQuizAns.candidate_code_submission.isnot(None),
                        )
                    )
                    .limit(1)
                )
                has_actual_answers = answer_verify_check.scalar_one_or_none() is not None
                current_invitation_completed = has_actual_answers

                # Ensure invitation status matches the completion state
                if current_invitation_completed and invitation.status != InvitationStatus.COMPLETED:
                    invitation.status = InvitationStatus.COMPLETED
                    await db.commit()
            # ========== END DUPLICATE ATTEMPT PREVENTION ==========

            # Determine can_start and can_resume
            already_completed = invitation.status == InvitationStatus.COMPLETED or has_completed_before or current_invitation_completed
            # Can only resume if attempt exists, started, has questions, and not completed
            can_resume = (
                attempt is not None and
                safe_attempt_started_at is not None and
                has_questions and  # CRITICAL: Must have questions to resume
                not safe_attempt_completed_at
            )
            can_start = (
                not is_expired and
                not already_completed and
                invitation.consent_accepted and
                not can_resume
            )

            # Build message
            if is_expired:
                message = "This invitation has expired."
            elif has_completed_before:
                message = "You have already completed this assessment using a different invitation link. Each candidate can only complete an assessment once."
            elif already_completed:
                message = "You have already completed this assessment. This invitation link can only be used once."
            elif can_resume:
                message = "You have an in-progress assessment. Click to resume."
            elif not invitation.consent_accepted:
                message = "Please accept the terms and conditions to proceed."
            elif can_start:
                message = "You are ready to start the assessment."
            else:
                message = "Assessment is available."

            # ==================== COMPILER AVAILABILITY CHECK ====================
            # Only show coding round if coding_enabled AND at least one language has a compiler
            has_coding_with_compiler = False
            if assessment.coding_enabled and assessment.coding_languages:
                has_coding_with_compiler = has_any_compiler_available(assessment.coding_languages)
                if not has_coding_with_compiler:
                    print(f"[COMPILER-CHECK] ⚠️ coding_enabled=True but NO compilers available for {assessment.coding_languages}")
                    print(f"[COMPILER-CHECK] ⚠️ Coding round will be hidden - only languages with compilers can execute code")

            # Fetch proctoring settings to include in response (needed for resume path)
            proctoring_info_dict = None
            try:
                proctoring_info_result = await db.execute(
                    select(ProctoringSettings).where(ProctoringSettings.tenant_id == invitation.tenant_id)
                )
                proctoring_info_obj = proctoring_info_result.scalar_one_or_none()
                if proctoring_info_obj:
                    proctoring_info_dict = {
                        "proctoring_enabled": proctoring_info_obj.proctoring_enabled,
                        "webcam_monitoring": proctoring_info_obj.webcam_monitoring,
                        "screen_recording": proctoring_info_obj.screen_recording,
                        "tab_switch_detection": proctoring_info_obj.tab_switch_detection,
                        "copy_paste_blocking": proctoring_info_obj.copy_paste_blocking,
                        "browser_lockdown": proctoring_info_obj.browser_lockdown,
                        "ai_cheating_prevention": proctoring_info_obj.ai_cheating_prevention,
                        "max_tab_switches": proctoring_info_obj.max_tab_switches,
                        "max_violations_before_flag": proctoring_info_obj.max_violations_before_flag,
                    }
            except Exception:
                pass  # Non-critical — proctoring settings will default in frontend

            return AssessmentInfoResponse(
                assessment_id=str(assessment.id),
                assessment_title=assessment.title,  # Renamed from 'title'
                assessment_description=assessment.description,  # Renamed
                jd_title=jd.title if jd else None,
                duration_minutes=assessment.duration_minutes,
                has_hr_round=assessment.hr_enabled,  # Renamed from hr_enabled
                has_technical_round=assessment.technical_enabled,  # Renamed
                has_coding_round=has_coding_with_compiler,  # Only True if compiler available
                hr_percentage=assessment.hr_percentage,
                hr_topics=assessment.hr_topics or [],
                technical_percentage=assessment.technical_percentage,
                coding_percentage=assessment.coding_percentage,
                candidate_name=invitation.candidate_name,
                candidate_email=invitation.candidate_email,
                company_name=None,  # Can be fetched from company_settings
                invitation_status=invitation.status.value if invitation.status else "pending",
                consent_accepted=invitation.consent_accepted or False,  # CRITICAL - was missing!
                expires_at=invitation.expires_at,
                attempt_id=attempt_id,
                attempt_status=attempt_status,
                attempt_started_at=safe_attempt_started_at if attempt else None,  # For timer resume on page refresh
                can_start=can_start,  # CRITICAL - was missing!
                can_resume=can_resume,  # CRITICAL - was missing!
                message=message,  # CRITICAL - was missing!
                session_token=existing_session_token,  # Return for page refresh support
                proctoring_settings=proctoring_info_dict,
                time_remaining_seconds=time_remaining_seconds,
                is_paused=is_paused,
                pause_reason=pause_reason,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error getting assessment info: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/hr-answers", response_model=HRAnswersSubmitResponse)
async def save_hr_answers(
    token: str,
    payload: HRAnswersSubmitRequest,
    request: Request,
    _: None = Depends(block_authenticated_admin_recruiter),
):
    """
    Persist HR round questions and candidate answers before the timed assessment starts.
    These answers are stored as AssessmentQuizAns rows so recruiter result review can show them.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        incoming_session_token = _get_incoming_session_token(request)
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            invitation_result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = invitation_result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=400, detail="Assessment attempt not prepared")

            assessment = invitation.assessment
            raw_topics = assessment.hr_topics or []
            normalized_topics: List[Dict[str, Any]] = []
            for idx, topic in enumerate(raw_topics, start=1):
                if isinstance(topic, dict):
                    text = str(topic.get("text") or topic.get("question_text") or "").strip()
                    answer_type = str(topic.get("type") or topic.get("answer_type") or "text").strip().lower()
                else:
                    text = str(topic).strip()
                    answer_type = "text"
                if not text:
                    continue
                normalized_topics.append({
                    "question_text": text,
                    "answer_type": "yes_no" if answer_type in ("yes/no", "yes_no") else "text",
                    "order": idx,
                })

            if not normalized_topics:
                return HRAnswersSubmitResponse(success=True, saved_count=0, message="No HR questions configured")

            answers_by_text: Dict[str, HRAnswerItemRequest] = {
                item.question_text.strip().lower(): item
                for item in payload.answers
                if item.question_text and item.question_text.strip()
            }

            existing_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == "hr",
                )
                .order_by(AssessmentQuizAns.question_order)
            )
            existing_hr_rows = existing_result.scalars().all()
            existing_by_text = {
                (row.question_text or "").strip().lower(): row
                for row in existing_hr_rows
                if row.question_text
            }

            saved_count = 0
            for topic in normalized_topics:
                key = topic["question_text"].strip().lower()
                submitted = answers_by_text.get(key)
                answer_text = (submitted.answer_text or "").strip() if submitted else ""
                answer_type = submitted.answer_type if submitted and submitted.answer_type else topic["answer_type"]
                answer_type = "yes_no" if str(answer_type).lower() in ("yes/no", "yes_no") else "text"

                row = existing_by_text.get(key)
                if not row:
                    row = AssessmentQuizAns(
                        id=uuid_module.uuid4(),
                        assessment_id=assessment.id,
                        attempt_id=attempt.id,
                        round_type="hr",
                        round_order=0,
                        question_order=topic["order"],
                        question_type="text",
                        difficulty="easy",
                        points=0,
                        question_text=topic["question_text"],
                        status="pending",
                    )
                    db.add(row)
                    existing_by_text[key] = row

                row.candidate_answer_text = answer_text or None
                row.candidate_selected_options = [answer_text] if answer_type == "yes_no" and answer_text else None
                row.answered_at = tz_now() if answer_text else None
                row.status = "answered" if answer_text else "pending"
                row.is_locked = False
                row.points_earned = None
                row.is_correct = None
                saved_count += 1

            await db.commit()
            return HRAnswersSubmitResponse(
                success=True,
                saved_count=saved_count,
                message="HR answers saved successfully",
            )
    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error saving HR answers: {e}")
        raise HTTPException(status_code=500, detail="Failed to save HR answers")


@router.post("/assessment/{token}/consent")
async def accept_consent(token: str, consent: ConsentRequest, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Accept terms & conditions and proctoring consent.
    Must be done before starting the assessment.

    Candidate Consent Logging: Creates immutable consent log with all required attributes.
    AS-20: This endpoint is for candidates only. Authenticated Admin/Recruiter users are blocked.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    if not consent.terms_accepted or not consent.proctoring_consent:
        raise HTTPException(
            status_code=400,
            detail="Both terms and proctoring consent must be accepted"
        )

    try:
        incoming_session_token = _get_incoming_session_token(request)
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Check if already completed
            if invitation.status == InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment already completed")

            # Get client info for consent logging
            ip_address = consent.ip_address or (get_client_ip(request))
            user_agent = request.headers.get("User-Agent", "unknown")
            # ==========================================
            # SINGLE SESSION ENFORCEMENT (at consent level)
            # Block if another device/browser already accepted consent
            # ==========================================
            import secrets

            print(f"[CONSENT-SESSION] Invitation ID: {invitation.id}")
            print(f"[CONSENT-SESSION] Consent already accepted: {invitation.consent_accepted}")
            print(f"[CONSENT-SESSION] Existing session_token: {bool(invitation.session_token)}")
            print(f"[CONSENT-SESSION] Incoming X-Session-Token: {bool(incoming_session_token)}")

            if invitation.consent_accepted and invitation.session_token:
                # Consent was already accepted - check if this is the same session
                if incoming_session_token == invitation.session_token:
                    # Same session - allow (browser refresh)
                    print(f"[CONSENT-SESSION] Same session - allowing refresh")
                    return {
                        "success": True,
                        "message": "Consent already accepted",
                        "session_token": invitation.session_token,
                    }
                else:
                    # Different session trying to accept - BLOCK
                    print(f"[CONSENT-SESSION] ========== BLOCKING MULTI-DEVICE ATTEMPT ==========")
                    print(f"[CONSENT-SESSION] Original session: {invitation.session_token[:20]}...")
                    print(f"[CONSENT-SESSION] Blocked session: {incoming_session_token[:20] if incoming_session_token else 'None'}...")
                    raise HTTPException(
                        status_code=403,
                        detail={
                            "error": "SESSION_ALREADY_ACTIVE",
                            "message": "This assessment is already in progress on another device or browser. Only one active session is allowed.",
                            "action_required": "Please continue on your original device/browser."
                        }
                    )

            # First time accepting consent - create session token
            new_session_token = secrets.token_hex(32)
            invitation.session_token = new_session_token
            invitation.session_user_agent = user_agent[:500]
            print(f"[CONSENT-SESSION] New session created: {new_session_token[:20]}...")

            # Update consent on invitation (legacy field)
            invitation.consent_accepted = True
            invitation.consent_accepted_at = tz_now()
            invitation.consent_ip = ip_address

            # Update status to opened if pending or sent
            if invitation.status in (InvitationStatus.PENDING, InvitationStatus.SENT):
                invitation.status = InvitationStatus.OPENED
                invitation.opened_at = tz_now()

            # Commit the core consent changes first (this is the primary record)
            await db.commit()

            # Candidate Consent Logging: Create detailed consent log (optional, non-blocking)
            # This is supplementary - the invitation.consent_accepted is the primary consent record
            consent_log_id = None
            try:
                from app.services.consent import ConsentService
                consent_service = ConsentService(db)

                consent_log_result = await consent_service.log_consent(
                    tenant_id=invitation.tenant_id,
                    candidate_email=invitation.candidate_email,
                    feature_name="ASSESSMENT",
                    consent_status=True,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    candidate_name=invitation.candidate_name,
                    feature_context_id=invitation.assessment_id,
                    feature_context_type="assessment_invitation",
                    invitation_id=invitation.id,
                    proctoring_consent=consent.proctoring_consent,
                    data_processing_consent=True,  # Implied by terms acceptance
                )
                consent_log_id = consent_log_result.get("id")
                await db.commit()
            except Exception as consent_log_err:
                # Log the error but don't fail - consent is already recorded on invitation
                print(f"[CONSENT] Warning: Failed to create detailed consent log (non-critical): {consent_log_err}")
                # No rollback needed - we already committed the core consent changes
                # The detailed consent log table may not exist in all tenant schemas

            return {
                "success": True,
                "message": "Consent accepted",
                "consent_log_id": consent_log_id,
                "session_token": new_session_token,  # Return session token for frontend to store
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error accepting consent: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/system-check")
async def submit_system_check(token: str, check: SystemCheckRequest, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Submit system check results.
    Verifies camera, mic, and browser compatibility.
    AS-20: This endpoint is for candidates only.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Check if consent was given
            if not invitation.consent_accepted:
                raise HTTPException(status_code=400, detail="Consent not accepted yet")

            # Find or create attempt (get latest if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                # Create new attempt
                attempt = AssessmentAttempt(
                    invitation_id=invitation.id,
                    assessment_id=invitation.assessment_id,
                )
                db.add(attempt)
                await db.flush()

            # Update system check results
            all_checks_passed = (
                check.camera_available and
                check.microphone_available and
                check.browser_compatible
            )

            attempt.system_check_passed = all_checks_passed
            attempt.system_check_results = {
                "camera": check.camera_available,
                "microphone": check.microphone_available,
                "screen_share": check.screen_share_available,
                "browser_compatible": check.browser_compatible,
                "internet_speed_mbps": check.internet_speed_mbps,
                "checked_at": tz_now().isoformat(),
            }
            attempt.browser_info = check.browser_info
            attempt.camera_enabled = check.camera_available
            attempt.screen_share_enabled = check.screen_share_available

            await db.commit()

            return {
                "success": True,
                "all_checks_passed": all_checks_passed,
                "attempt_id": str(attempt.id),
                "can_start": all_checks_passed and invitation.consent_accepted,
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error submitting system check: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== PARALLEL QUESTION GENERATION ====================

class PrepareAssessmentResponse(BaseModel):
    """Response after triggering question generation"""
    attempt_id: str
    status: str  # pending_system_check, generating, ready
    message: str


class GenerationStatusResponse(BaseModel):
    """Response for checking generation status"""
    status: str  # generating, ready, failed
    questions_ready: bool
    total_questions: int
    message: str


async def _generate_questions_background(
    attempt_id: str,
    assessment_id: str,
    invitation_id: str,
    tenant_db_name: str,
    tenant_schema: str,
    tenant_host: str,
    tenant_port: str,
    isolation_type: str,
):
    """
    Background task to generate questions with retry logic.
    This runs asynchronously while user completes system check.
    Includes 3 retry attempts with exponential backoff for resilience.
    """
    print(f"[BACKGROUND] ========== BACKGROUND GENERATION STARTED ==========")
    print(f"[BACKGROUND] Attempt ID: {attempt_id}")
    print(f"[BACKGROUND] Assessment ID: {assessment_id}")
    print(f"[BACKGROUND] Tenant DB: {tenant_db_name}")
    print(f"[BACKGROUND] Tenant Schema: {tenant_schema}")
    import traceback

    # Retry configuration
    MAX_RETRIES = 3
    RETRY_DELAYS = [5, 10, 20]  # seconds - exponential backoff

    print(f"[BACKGROUND] Starting question generation for attempt {attempt_id}")

    try:
        # ── Session 1: Read assessment data (short-lived) ─────────────────────
        # We close this session BEFORE calling the OpenAI API so that the DB
        # connection is not held open during the long AI generation + retries.
        jd_input = None
        assessment_config_input = None
        jd_id = None  # extracted string so session can be closed

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Get assessment and JD
            result = await db.execute(
                select(Assessment)
                .options(joinedload(Assessment.job_description))
                .where(Assessment.id == uuid_module.UUID(assessment_id))
            )
            assessment = result.unique().scalar_one_or_none()

            if not assessment:
                print(f"[BACKGROUND] Assessment {assessment_id} not found!")
                return

            jd = assessment.job_description

            # Extract jd_id as string before session closes
            jd_id = str(jd.id) if jd else None

            # 🔍 DEBUG: Log assessment topics from database
            print(f"[BACKGROUND] 📊 Assessment Topics from DB:")
            print(f"  - HR topics: {assessment.hr_topics}")
            print(f"  - Technical topics: {assessment.technical_topics}")
            print(f"  - Coding topics: {assessment.coding_topics}")

            # Build inputs for the agent (plain dicts — no ORM objects escape this block)
            jd_input = build_jd_input(jd)
            assessment_config_input = build_assessment_config(assessment, jd)
            assessment_config_input = _apply_generation_variation(assessment_config_input, str(attempt_id))

            print(f"[BACKGROUND] Generating questions for: {jd.title if jd else 'Unknown'}")
            print(f"[BACKGROUND] JD Input: title={jd_input.get('title')}, has_description={bool(jd_input.get('description'))}, required_skills={len(jd_input.get('required_skills', []))}")
            print(f"[BACKGROUND] Assessment Config: duration={assessment_config_input.get('total_duration_minutes')} min, rounds={len(assessment_config_input.get('rounds', []))}")
            print(f"[BACKGROUND] Rounds config: {[(r.get('type'), r.get('weightage_percent')) for r in assessment_config_input.get('rounds', [])]}")

            # 🔍 DEBUG: Print detailed round configuration with topics
            for round_config in assessment_config_input.get('rounds', []):
                round_type = round_config.get('type', 'unknown')
                topics = round_config.get('suggested_topics', [])
                print(f"[BACKGROUND] 📋 {round_type.upper()} Round: {len(topics)} topics = {topics}")

            # Validate configuration before generation
            if not jd_input.get('title'):
                raise ValueError("JD title is missing")
            if not jd_input.get('description'):
                raise ValueError("JD description is missing")
            if assessment_config_input.get('total_duration_minutes', 0) <= 0:
                raise ValueError(f"Invalid duration: {assessment_config_input.get('total_duration_minutes')} minutes")
            if len(assessment_config_input.get('rounds', [])) == 0:
                raise ValueError("No assessment rounds configured")

            total_weightage = sum(r.get('weightage_percent', 0) for r in assessment_config_input.get('rounds', []))
            if total_weightage == 0:
                raise ValueError("Total weightage is 0 - all rounds have 0% weightage")

            print(f"[BACKGROUND] Validation passed, total weightage: {total_weightage}%")
        # ── Session 1 closed — DB connection released before AI call ──────────

        # ── AI generation (no DB connection held during OpenAI call / retries) ─
        generated_data = None
        last_error = None

        for retry_num in range(MAX_RETRIES):
            try:
                print(f"[BACKGROUND] Generation attempt {retry_num + 1}/{MAX_RETRIES}")

                # Generate questions using autonomous agent
                agent = QuestionGeneratorAgent()
                generated_data = await agent.generate_questions(jd_input, assessment_config_input)

                # Validate we got questions
                rounds_count = len(generated_data.get('rounds', []))
                questions_count = sum(len(r.get("questions", [])) for r in generated_data.get("rounds", []))

                if questions_count == 0:
                    raise ValueError(f"No questions generated (got {rounds_count} rounds with 0 questions)")

                print(f"[BACKGROUND] Agent generated data: {rounds_count} rounds, {questions_count} questions")
                break  # Success - exit retry loop

            except Exception as gen_error:
                last_error = gen_error
                print(f"[BACKGROUND] Generation attempt {retry_num + 1} failed: {type(gen_error).__name__}: {gen_error}")
                import traceback
                print(f"[BACKGROUND] Full traceback:")
                traceback.print_exc()

                if retry_num < MAX_RETRIES - 1:
                    delay = RETRY_DELAYS[retry_num]
                    print(f"[BACKGROUND] Retrying in {delay} seconds...")
                    await asyncio.sleep(delay)
                else:
                    print(f"[BACKGROUND] All {MAX_RETRIES} attempts failed")
                    raise last_error

        # If we get here without generated_data, something went wrong
        if not generated_data:
            raise ValueError("Question generation failed - no data returned")

        # ── Session 2: Write results (fresh connection after AI generation) ───
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # HR questions are handled separately in Step 4 (HR Questions page)
            # Only Technical + Coding questions are stored for the timed assessment

            total_questions = 0

            # Store AI-generated questions (Technical + Coding) in database
            for round_data in generated_data.get("rounds", []):
                round_type = round_data.get("round_type", round_data.get("round_name", "").lower().replace(" round", ""))
                round_order = round_data.get("round_order", 1)

                # HR is handled separately before the timed assessment flow.
                if round_type not in {"technical", "coding"}:
                    continue

                # Track question order within each round
                question_order_counter = 0
                for question in round_data.get("questions", []):
                    question_order_counter += 1

                    # Extract sample_input/sample_output from test_cases if not provided directly
                    import json

                    # Get raw values
                    raw_sample_input = question.get("sample_input")
                    raw_sample_output = question.get("sample_output")

                    # Convert to JSON strings if they're lists/dicts (database expects VARCHAR)
                    sample_input = None
                    if raw_sample_input is not None:
                        if isinstance(raw_sample_input, (list, dict)):
                            sample_input = json.dumps(raw_sample_input)
                        else:
                            sample_input = str(raw_sample_input) if raw_sample_input else None

                    sample_output = None
                    if raw_sample_output is not None:
                        if isinstance(raw_sample_output, (list, dict)):
                            sample_output = json.dumps(raw_sample_output)
                        else:
                            sample_output = str(raw_sample_output) if raw_sample_output else None

                    test_cases = question.get("test_cases")

                    # For coding questions: extract from first visible test case if needed
                    if question.get("question_type") == "coding" and test_cases and isinstance(test_cases, list) and len(test_cases) > 0:
                        try:
                            # Find first non-hidden test case for sample
                            visible_test = next(
                                (tc for tc in test_cases if isinstance(tc, dict) and not tc.get("is_hidden", False)),
                                test_cases[0] if isinstance(test_cases[0], dict) else None
                            )
                            if visible_test and isinstance(visible_test, dict):
                                if not sample_input:
                                    raw_input = visible_test.get("input", "")
                                    # Convert to JSON string if it's a list/dict (database expects VARCHAR)
                                    if isinstance(raw_input, (list, dict)):
                                        sample_input = json.dumps(raw_input)
                                    else:
                                        sample_input = str(raw_input) if raw_input else ""
                                if not sample_output:
                                    raw_output = visible_test.get("expected_output", "")
                                    # Convert to JSON string if it's a list/dict (database expects VARCHAR)
                                    if isinstance(raw_output, (list, dict)):
                                        sample_output = json.dumps(raw_output)
                                    else:
                                        sample_output = str(raw_output) if raw_output else ""
                        except Exception as tc_error:
                            print(f"[BACKGROUND] Warning: Failed to extract test case data: {tc_error}")

                    quiz_ans = AssessmentQuizAns(
                        id=uuid_module.UUID(question.get("question_id")) if question.get("question_id") else uuid_module.uuid4(),
                        assessment_id=uuid_module.UUID(assessment_id),
                        attempt_id=uuid_module.UUID(attempt_id),
                        round_type=round_type,
                        round_order=round_order,
                        question_order=question.get("question_order", question_order_counter),
                        question_type=question.get("question_type", "text"),
                        difficulty=question.get("difficulty", "medium"),
                        points=question.get("points", 10),
                        time_limit_seconds=question.get("time_limit_seconds"),
                        question_text=question.get("question_text") or question.get("problem_statement", ""),
                        options=question.get("options"),
                        correct_answer=question.get("correct_answer"),
                        expected_answer_points=question.get("expected_answer_points"),
                        evaluation_criteria=question.get("evaluation_criteria"),
                        follow_up_questions=question.get("follow_up_questions"),
                        problem_title=question.get("problem_title"),
                        input_format=question.get("input_format"),
                        output_format=question.get("output_format"),
                        constraints=question.get("constraints"),
                        sample_input=sample_input,
                        sample_output=sample_output,
                        test_cases=test_cases,
                        expected_time_complexity=question.get("expected_time_complexity"),
                        expected_space_complexity=question.get("expected_space_complexity"),
                        starter_code=question.get("starter_code") if isinstance(question.get("starter_code"), dict) else ({"default": question.get("starter_code")} if question.get("starter_code") else None),
                        tags=question.get("tags", []),
                        status="pending",
                    )
                    db.add(quiz_ans)
                    total_questions += 1

            # Flush questions to database first
            await db.flush()

            # Validate questions were actually stored in database
            from sqlalchemy import func
            verify_result = await db.execute(
                select(func.count(AssessmentQuizAns.id))
                .where(AssessmentQuizAns.attempt_id == uuid_module.UUID(attempt_id))
            )
            stored_count = verify_result.scalar() or 0

            if stored_count == 0:
                raise ValueError(f"No questions stored in database (expected {total_questions})")

            if stored_count != total_questions:
                print(f"[BACKGROUND] Warning: Expected {total_questions} questions but stored {stored_count}")

            print(f"[BACKGROUND] Verified {stored_count} questions stored in database")

            # Update attempt status to "ready"
            # AS-09/AS-83: Store AI model version and generation params for audit
            await db.execute(
                update(AssessmentAttempt)
                .where(AssessmentAttempt.id == uuid_module.UUID(attempt_id))
                .values(
                    total_questions=stored_count,  # Use verified count
                    status="ready",
                    questions_generated_at=tz_now(),
                    ai_model_version=generated_data.get("ai_model_version"),
                    ai_generation_params={
                        "jd_id": jd_id,
                        "jd_title": jd_input.get("title"),
                        "experience_level": jd_input.get("job_level") or f"{jd_input.get('experience_min', 0)}-{jd_input.get('experience_max', 0)} years",
                        "duration_minutes": assessment_config_input.get("total_duration_minutes"),
                        "total_questions_generated": stored_count,
                        "rounds_config": [
                            {
                                "type": r.get("type"),
                                "weightage": r.get("weightage_percent"),
                                "topics": r.get("suggested_topics", []),
                            }
                            for r in assessment_config_input.get("rounds", [])
                        ],
                        "generation_timestamp": tz_now().isoformat(),
                    }
                )
            )
            await db.commit()

            print(f"[BACKGROUND] Successfully generated {stored_count} questions for attempt {attempt_id} (model: {generated_data.get('ai_model_version')})")

    except Exception as e:
        import traceback
        print(f"[BACKGROUND] Question generation failed: {e}")
        traceback.print_exc()

        # Mark attempt as failed
        try:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                tenant_db_name,
                tenant_schema,
                tenant_host,
                int(tenant_port) if tenant_port else None,
                isolation_type,
            ) as db:
                await db.execute(
                    update(AssessmentAttempt)
                    .where(AssessmentAttempt.id == uuid_module.UUID(attempt_id))
                    .values(status="generation_failed")
                )
                await db.commit()
        except:
            pass


@router.post("/assessment/{token}/prepare")
async def prepare_assessment(token: str, request: Request, background_tasks: BackgroundTasks, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Prepare assessment by creating attempt and triggering question generation in background.
    Called when user clicks "Begin Assessment" - before system check.
    This allows question generation to run in parallel with system check.
    AS-20: This endpoint is for candidates only.
    """
    print(f"[PREPARE] ========== PREPARE ENDPOINT CALLED for token: {token} ==========")
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            if not invitation.consent_accepted:
                raise HTTPException(status_code=400, detail="Consent not accepted")

            if invitation.status == InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment already completed")

            # Check if this email has already completed this assessment (prevent duplicate attempts)
            email_completed_check = await db.execute(
                select(AssessmentInvitation)
                .join(AssessmentAttempt, AssessmentInvitation.id == AssessmentAttempt.invitation_id)
                .where(
                    AssessmentInvitation.candidate_email == invitation.candidate_email,
                    AssessmentInvitation.assessment_id == invitation.assessment_id,
                    AssessmentInvitation.status == InvitationStatus.COMPLETED,
                    AssessmentAttempt.completed_at.isnot(None)
                )
                .limit(1)
            )
            existing_completion = email_completed_check.scalar_one_or_none()
            if existing_completion is not None:
                raise HTTPException(
                    status_code=400,
                    detail="You have already completed this assessment. Each candidate can only complete an assessment once."
                )

            # Check if attempt already exists (get latest if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if attempt:
                # Already has attempt - check status
                print(f"[PREPARE] Existing attempt found: {attempt.id}, status={attempt.status}")

                # If attempt is completed, block access
                if attempt.completed_at is not None:
                    raise HTTPException(
                        status_code=400,
                        detail="You have already completed this assessment. This invitation link can only be used once."
                    )

                # Return existing attempt based on status - NEVER create a new one
                if attempt.status == "ready":
                    print(f"[PREPARE] Returning 'ready' - questions already generated")
                    return PrepareAssessmentResponse(
                        attempt_id=str(attempt.id),
                        status="ready",
                        message="Questions already generated"
                    )
                elif attempt.status in ["pending_system_check", "generating"]:
                    print(f"[PREPARE] Returning 'generating' - generation already in progress")
                    return PrepareAssessmentResponse(
                        attempt_id=str(attempt.id),
                        status="generating",
                        message="Questions are being generated"
                    )
                elif attempt.status == "in_progress":
                    print(f"[PREPARE] Returning 'ready' - assessment already started")
                    return PrepareAssessmentResponse(
                        attempt_id=str(attempt.id),
                        status="ready",
                        message="Assessment already in progress"
                    )
                elif attempt.status == "generation_failed":
                    # Allow retrying generation for failed attempts
                    print(f"[PREPARE] Previous generation failed, retrying...")
                    attempt.status = "generating"
                    attempt_id = attempt.id
                    assessment_id = invitation.assessment_id
                    invitation_id = invitation.id
                    await db.commit()

                    # Trigger background question generation retry
                    background_tasks.add_task(
                        _generate_questions_background,
                        str(attempt_id),
                        str(assessment_id),
                        str(invitation_id),
                        tenant_db_name,
                        tenant_schema,
                        tenant_host,
                        str(tenant_port) if tenant_port else "",
                        isolation_type,
                    )

                    print(f"[PREPARE] ✓ Retrying generation for attempt {attempt_id}")
                    return PrepareAssessmentResponse(
                        attempt_id=str(attempt_id),
                        status="generating",
                        message="Retrying question generation"
                    )
                else:
                    # For any other status, return the existing attempt
                    # This prevents creating duplicate attempts
                    print(f"[PREPARE] Returning existing attempt with status: {attempt.status}")
                    return PrepareAssessmentResponse(
                        attempt_id=str(attempt.id),
                        status=attempt.status if attempt.status in ["ready", "generating"] else "ready",
                        message="Resuming existing assessment attempt"
                    )

            # Only create new attempt if NO attempt exists at all
            if not attempt:
                # Create new attempt
                print(f"[PREPARE] No existing attempt found, creating new one...")
                attempt = AssessmentAttempt(
                    invitation_id=invitation.id,
                    assessment_id=invitation.assessment_id,
                    status="pending_system_check",
                    current_round="hr" if invitation.assessment.hr_enabled else ("technical" if invitation.assessment.technical_enabled else "coding"),
                    current_round_order=1,
                    current_question_index=0,
                )
                db.add(attempt)
                await db.flush()  # Get the ID without committing
                attempt_id = attempt.id  # Save ID before commit
                assessment_id = invitation.assessment_id
                invitation_id = invitation.id
                await db.commit()

                print(f"[PREPARE] ✓ Created attempt {attempt_id} with status 'pending_system_check'")
                print(f"[PREPARE] Triggering background question generation...")

                # Trigger background question generation
                background_tasks.add_task(
                    _generate_questions_background,
                    str(attempt_id),
                    str(assessment_id),
                    str(invitation_id),
                    tenant_db_name,
                    tenant_schema,
                    tenant_host,
                    str(tenant_port) if tenant_port else "",
                    isolation_type,
                )

                print(f"[PREPARE] ✓ Background task added for attempt {attempt_id}")
                print(f"[PREPARE] Returning 'generating' status to frontend")

                return PrepareAssessmentResponse(
                    attempt_id=str(attempt_id),
                    status="generating",
                    message="Question generation started in background"
                )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error preparing assessment: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/assessment/{token}/generation-status")
async def get_generation_status(token: str, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Check the status of question generation.
    Called by frontend to poll for generation completion.
    AS-20: This endpoint is for candidates only.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find attempt (get latest if multiple exist)
            result = await db.execute(
                select(AssessmentAttempt)
                .join(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = result.scalar_one_or_none()

            if not attempt:
                return GenerationStatusResponse(
                    status="not_started",
                    questions_ready=False,
                    total_questions=0,
                    message="Assessment not prepared yet"
                )

            if attempt.status == "ready" or attempt.status == "in_progress":
                # IMPORTANT: Actually verify questions exist in database before saying "ready"
                # This prevents race condition where status is "ready" but questions aren't committed yet
                from sqlalchemy import func
                question_count_result = await db.execute(
                    select(func.count(AssessmentQuizAns.id))
                    .where(AssessmentQuizAns.attempt_id == attempt.id)
                )
                actual_question_count = question_count_result.scalar() or 0

                if actual_question_count > 0:
                    return GenerationStatusResponse(
                        status="ready",
                        questions_ready=True,
                        total_questions=actual_question_count,
                        message="Questions are ready"
                    )
                else:
                    # Status is "ready" but no questions found - still generating or commit pending
                    print(f"[CANDIDATE] Status is ready but 0 questions found for attempt {attempt.id} - waiting for commit")
                    return GenerationStatusResponse(
                        status="generating",
                        questions_ready=False,
                        total_questions=0,
                        message="Questions are being finalized..."
                    )
            elif attempt.status == "generation_failed":
                return GenerationStatusResponse(
                    status="failed",
                    questions_ready=False,
                    total_questions=0,
                    message="Question generation failed. Please try again."
                )
            else:
                return GenerationStatusResponse(
                    status="generating",
                    questions_ready=False,
                    total_questions=0,
                    message="Questions are being generated..."
                )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error checking generation status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/start", response_model=StartAssessmentResponse)
async def start_assessment(token: str, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Start the assessment.
    Now checks if questions are already generated (from prepare step).
    AS-20: This endpoint is for candidates only.
    """
    print(f"[DEBUG] start_assessment called for token: {token[:10]}...")
    incoming_session_token = _get_incoming_session_token(request)
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation with assessment and JD
            result = await db.execute(
                select(AssessmentInvitation)
                .options(
                    joinedload(AssessmentInvitation.assessment)
                    .joinedload(Assessment.job_description)
                )
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Validations
            if not invitation.consent_accepted:
                raise HTTPException(status_code=400, detail="Consent not accepted")

            if invitation.status == InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment already completed")

            # Check if this email has already completed this assessment (prevent duplicate attempts)
            email_completed_check = await db.execute(
                select(AssessmentInvitation)
                .join(AssessmentAttempt, AssessmentInvitation.id == AssessmentAttempt.invitation_id)
                .where(
                    AssessmentInvitation.candidate_email == invitation.candidate_email,
                    AssessmentInvitation.assessment_id == invitation.assessment_id,
                    AssessmentInvitation.status == InvitationStatus.COMPLETED,
                    AssessmentAttempt.completed_at.isnot(None)
                )
                .limit(1)
            )
            existing_completion = email_completed_check.scalar_one_or_none()
            if existing_completion is not None:
                raise HTTPException(
                    status_code=400,
                    detail="You have already completed this assessment. Each candidate can only complete an assessment once."
                )

            if invitation.expires_at and invitation.expires_at < tz_now():
                raise HTTPException(status_code=400, detail="Invitation has expired")

            # Find or get existing attempt (get latest if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()
            now = tz_now()
            if attempt:
                _sync_attempt_pause_state(
                    attempt,
                    now,
                    incoming_session_token=incoming_session_token,
                    auto_resume=True,
                )

            if not attempt:
                raise HTTPException(
                    status_code=400,
                    detail="Assessment not prepared. Please click Begin Assessment first."
                )

            # Check if attempt is already completed
            if attempt.completed_at is not None:
                raise HTTPException(
                    status_code=400,
                    detail="You have already completed this assessment. This invitation link can only be used once."
                )

            # Fetch tenant proctoring settings to include in response
            proctoring_result = await db.execute(
                select(ProctoringSettings).where(ProctoringSettings.tenant_id == invitation.tenant_id)
            )
            proctoring_settings_obj = proctoring_result.scalar_one_or_none()
            proctoring_settings_dict = None
            if proctoring_settings_obj:
                proctoring_settings_dict = {
                    "proctoring_enabled": proctoring_settings_obj.proctoring_enabled,
                    "webcam_monitoring": proctoring_settings_obj.webcam_monitoring,
                    "screen_recording": proctoring_settings_obj.screen_recording,
                    "tab_switch_detection": proctoring_settings_obj.tab_switch_detection,
                    "copy_paste_blocking": proctoring_settings_obj.copy_paste_blocking,
                    "browser_lockdown": proctoring_settings_obj.browser_lockdown,
                    "ai_cheating_prevention": proctoring_settings_obj.ai_cheating_prevention,
                    "max_tab_switches": proctoring_settings_obj.max_tab_switches,
                    "max_violations_before_flag": proctoring_settings_obj.max_violations_before_flag,
                }

            # ==========================================
            # PRE-START: VALIDATE UNIT AVAILABILITY
            # Block if tenant has 0 units, is suspended, or expired.
            # Skip if unit was already consumed (idempotent / resume).
            # ==========================================
            if not invitation.unit_consumed:
                from app.middleware.unit_validation import validate_unit_availability
                from app.database import AsyncSessionLocal
                async with AsyncSessionLocal() as _quota_db:
                    # Raises UnitValidationError (HTTP 402) if insufficient/suspended/expired
                    await validate_unit_availability(
                        db=_quota_db,
                        tenant_id=invitation.tenant_id,
                        unit_type="AS",
                        units_required=1,
                        action_description="assessment start",
                    )

            # ==========================================
            # SINGLE SESSION ENFORCEMENT
            # Prevent same assessment link from being used on multiple devices
            # ==========================================
            import secrets
            current_user_agent = request.headers.get("user-agent", "")[:500]
            current_ip = get_client_ip(request)
            # DEBUG: Log session state for troubleshooting
            print(f"[SESSION-DEBUG] Attempt status: {attempt.status}")
            print(f"[SESSION-DEBUG] Attempt session_token exists: {bool(attempt.session_token)}")
            print(f"[SESSION-DEBUG] Incoming X-Session-Token exists: {bool(incoming_session_token)}")

            # If attempt is already in_progress, enforce single session
            if attempt.status == "in_progress":
                # Handle legacy attempts (in_progress but no session_token) - set token for first device
                if not attempt.session_token:
                    print(f"[SESSION-DEBUG] Legacy attempt detected - setting session token for first request")
                    attempt.session_token = secrets.token_hex(32)
                    attempt.ip_address = current_ip
                    attempt.user_agent = current_user_agent
                    await db.commit()
                    # Continue with assessment - this is the first device claiming this session
                elif incoming_session_token == attempt.session_token:
                    # Same session - allow (browser refresh/resume)
                    print(f"[SESSION-DEBUG] Same session token - allowing resume for invitation {invitation.id}")
                else:
                    # Token mismatch — distinguish between a crash-recovery scenario and a
                    # genuine multi-device attempt before blocking.
                    #
                    # Crash-recovery scenario: the backend committed the session_token and
                    # set status=in_progress, then crashed before the HTTP response reached
                    # the client. The candidate retries with no session token (they never
                    # received one). Indicators:
                    #   1. started_at is recent (within 5 minutes)
                    #   2. last_heartbeat is within 30 s of started_at — no real usage happened
                    #      because the candidate never got past the "Something went wrong" screen
                    is_crash_recovery = False
                    if attempt.started_at:
                        seconds_since_start = (tz_now() - attempt.started_at).total_seconds()
                        heartbeat_lag = (
                            (attempt.last_heartbeat - attempt.started_at).total_seconds()
                            if attempt.last_heartbeat and attempt.started_at
                            else 0
                        )
                        if seconds_since_start <= 300 and heartbeat_lag <= 30:
                            is_crash_recovery = True
                            print(
                                f"[SESSION-RECOVERY] Crash-recovery detected for attempt {attempt.id} "
                                f"(started {seconds_since_start:.0f}s ago, heartbeat lag {heartbeat_lag:.0f}s) "
                                f"— re-issuing session token so candidate can retry"
                            )

                    if is_crash_recovery:
                        # Re-issue a fresh session token. The candidate never got the original
                        # one, so this is not a security risk.
                        attempt.session_token = secrets.token_hex(32)
                        attempt.ip_address = current_ip
                        attempt.user_agent = current_user_agent
                        await db.commit()
                        # Fall through — the resume path below will pick up the in_progress attempt
                    else:
                        # Genuine multi-device attempt — BLOCK
                        print(f"[SECURITY] ========== BLOCKING MULTI-DEVICE ATTEMPT ==========")
                        print(f"[SECURITY] Multi-device attempt detected for invitation {invitation.id}")
                        print(f"[SECURITY] Original session: {attempt.session_token[:20]}..., IP: {attempt.ip_address}")
                        print(f"[SECURITY] Incoming session: {incoming_session_token[:20] if incoming_session_token else 'None'}..., IP: {current_ip}")

                        # Log as proctoring violation
                        proctor_event = ProctoringEvent(
                            attempt_id=attempt.id,
                            tenant_id=invitation.tenant_id,
                            event_type="multi_device_attempt",
                            severity="critical",
                            timestamp=tz_now(),
                            details={
                                "original_ip": attempt.ip_address,
                                "original_user_agent": attempt.user_agent[:100] if attempt.user_agent else None,
                                "blocked_ip": current_ip,
                                "blocked_user_agent": current_user_agent[:100],
                                "message": "Attempt to access assessment from different device/browser"
                            },
                            client_info={"user_agent": current_user_agent, "ip": current_ip}
                        )
                        db.add(proctor_event)

                        violations = attempt.proctoring_violations or []
                        violations.append({
                            "type": "multi_device_attempt",
                            "timestamp": tz_now().isoformat(),
                            "blocked_ip": current_ip,
                            "severity": "critical"
                        })
                        attempt.proctoring_violations = violations

                        await db.commit()

                        raise HTTPException(
                            status_code=403,
                            detail={
                                "error": "SESSION_ALREADY_ACTIVE",
                                "message": "This assessment is already in progress on another device or browser. Only one active session is allowed.",
                                "action_required": "Please continue on your original device/browser, or wait for the session to expire."
                            }
                        )

            # Check if questions are ready (from parallel generation)
            print(f"[DEBUG] Attempt status: {attempt.status}, questions_generated_at: {attempt.questions_generated_at}, completed_at: {attempt.completed_at}")
            if attempt.status == "ready" and attempt.questions_generated_at:
                # Questions already generated in background - just start!
                print(f"[CANDIDATE] Questions already generated, starting assessment immediately")
                verified_total_questions = await _get_verified_timed_question_count(db, attempt.id)
                if verified_total_questions and attempt.total_questions != verified_total_questions:
                    attempt.total_questions = verified_total_questions

                # Generate unique session token for this session
                new_session_token = secrets.token_hex(32)

                # Update attempt to in_progress with session tracking
                attempt.started_at = tz_now()
                attempt.status = "in_progress"
                attempt.last_heartbeat = tz_now()
                attempt.ip_address = current_ip
                attempt.user_agent = current_user_agent
                attempt.session_token = new_session_token
                _set_recovery_state(
                    attempt,
                    is_paused=False,
                    pause_started_at=None,
                    pause_reason=None,
                    paused_total_seconds=int(_get_recovery_state(attempt).get("paused_total_seconds") or 0),
                )
                print(f"[SECURITY] New session created: {new_session_token[:20]}... for invitation {invitation.id}")

                # Determine first timed round. HR is handled separately before timed assessment.
                allowed_rounds = []
                if invitation.assessment.technical_enabled:
                    allowed_rounds.append("technical")
                if invitation.assessment.coding_enabled:
                    allowed_rounds.append("coding")
                first_round = attempt.current_round if attempt.current_round in allowed_rounds else (allowed_rounds[0] if allowed_rounds else None)
                attempt.round_start_times = {first_round: tz_now().isoformat()} if first_round else {}

                # Update invitation status
                invitation.status = InvitationStatus.STARTED
                invitation.started_at = tz_now()

                # Ensure candidate record exists and CID is set (fallback for invitations
                # created before this migration, or if invite flow was bypassed)
                if not invitation.candidate_display_id:
                    from app.services.candidate import get_or_create_candidate
                    _cand, _ = await get_or_create_candidate(
                        db=db,
                        tenant_id=invitation.tenant_id,
                        email=invitation.candidate_email,
                        name=invitation.candidate_name,
                        first_seen_in="assessment_invite",
                    )
                    invitation.candidate_id = _cand.id
                    invitation.candidate_seq_no = _cand.cid_seq_no
                    invitation.candidate_display_id = _cand.cid

                # ==========================================
                # DEDUCT 1 AS UNIT WHEN ASSESSMENT STARTS
                # ==========================================
                if not invitation.unit_consumed:
                    from app.middleware.unit_validation import consume_assessment_units
                    from app.models.user import User
                    from app.database import AsyncSessionLocal

                    # Look up team via tenant DB (Team/TeamMember live in tenant schema)
                    assessment_creator_id = invitation.assessment.created_by
                    team_id = None
                    team_name = None
                    try:
                        from app.models.team import team_members, Team
                        from sqlalchemy import select as sa_select
                        row = (await db.execute(
                            sa_select(team_members.c.team_id).where(
                                team_members.c.user_id == assessment_creator_id
                            ).limit(1)
                        )).first()
                        if row:
                            team_id = row.team_id
                            team_row = (await db.execute(
                                sa_select(Team).where(Team.id == team_id)
                            )).scalar_one_or_none()
                            if team_row:
                                team_name = team_row.name
                    except Exception as team_err:
                        print(f"[UNIT] Warning: Could not look up team: {team_err}")

                    # Consume 1 AS unit using landlord DB (unit pools live there)
                    async with AsyncSessionLocal() as landlord_db:
                        success, remaining = await consume_assessment_units(
                            db=landlord_db,
                            tenant_id=invitation.tenant_id,
                            user_id=assessment_creator_id,
                            assessment_id=invitation.assessment_id,
                            attempt_id=attempt.id,
                            candidate_id=invitation.candidate_id,
                            candidate_email=invitation.candidate_email,
                            team_id=team_id,
                            team_name=team_name,
                            tenant_db=db,
                        )

                    if success:
                        invitation.unit_consumed = True
                        invitation.units_consumed_amount = 1.0
                        print(f"[UNIT] Deducted 1 AS unit. Remaining: {remaining}")
                    else:
                        raise HTTPException(
                            status_code=402,
                            detail={
                                "error": "INSUFFICIENT_UNITS",
                                "message": "Unable to start assessment. Please contact your administrator to add more AS units.",
                                "code": "INSUFFICIENT_UNITS",
                            }
                        )
                else:
                    print(f"[UNIT] Unit already consumed for invitation {invitation.id} — skipping (idempotent)")

                # AS-27: Log audit trail for assessment start (before commit)
                # GDPR/DPDP Compliance: Mask candidate PII in audit logs
                # Unit deduction is final at this point — the audit row records
                # the AS unit consumption and is the permanent ledger entry.
                _units_consumed_audit = 1 if invitation.unit_consumed else 0
                await log_audit(
                    db=db,
                    tenant_id=invitation.tenant_id,
                    user_id=None,  # Candidate has no user_id
                    action=AuditAction.ASSESSMENT_START,
                    entity_type="assessment_attempt",
                    entity_id=attempt.id,
                    details={
                        "status": "completed",
                        "assessment_id": str(invitation.assessment_id),
                        "assessment_title": invitation.assessment.title if invitation.assessment else "Unknown",
                        "candidate_email": mask_email(invitation.candidate_email),  # ✅ GDPR: Masked
                        "candidate_name": mask_candidate_name(invitation.candidate_name),  # ✅ GDPR: Masked
                        "total_questions": attempt.total_questions or verified_total_questions or 0,
                        "units_consumed": _units_consumed_audit,
                        "unit_type": "AS" if _units_consumed_audit else None,
                        "start_time": (attempt.started_at or tz_now()).strftime('%Y-%m-%d %H:%M:%S UTC'),
                    },
                    ip_address=get_client_ip(request),
                    user_agent=request.headers.get("user-agent"),
                    auto_commit=False,  # Don't commit here, will commit below
                    actor_role="candidate",
                    session_start_time=attempt.started_at or tz_now(),
                    candidate_id=invitation.candidate_id,
                    units_consumed=_units_consumed_audit,
                    unit_type="AS" if _units_consumed_audit else None,
                    refund_flag="NO",
                )

                await db.commit()

                # Get first question with retry (handles race condition with background generation)
                first_q = None
                allowed_rounds = []
                if invitation.assessment.technical_enabled:
                    allowed_rounds.append("technical")
                if invitation.assessment.coding_enabled:
                    allowed_rounds.append("coding")
                for retry in range(3):
                    first_q_result = await db.execute(
                        select(AssessmentQuizAns)
                        .where(
                            AssessmentQuizAns.attempt_id == attempt.id,
                            AssessmentQuizAns.round_type.in_(allowed_rounds),
                        )
                        .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
                        .limit(1)
                    )
                    first_q = first_q_result.scalar_one_or_none()

                    if first_q:
                        break

                    if retry < 2:
                        print(f"[CANDIDATE] No questions found on attempt {retry + 1}, waiting 500ms...")
                        await asyncio.sleep(0.5)  # Wait 500ms before retry

                if not first_q:
                    print(f"[CANDIDATE] WARNING: No questions found after 3 retries for attempt {attempt.id}")

                # Build rounds info
                rounds = []
                # HR is handled separately (Question Bank) — only include Technical + Coding rounds
                if invitation.assessment.technical_enabled:
                    rounds.append({"round_type": "technical", "round_name": "Technical Round", "question_count": 0, "weightage": invitation.assessment.technical_percentage, "order": 1})
                if invitation.assessment.coding_enabled:
                    rounds.append({"round_type": "coding", "round_name": "Coding Round", "question_count": 0, "weightage": invitation.assessment.coding_percentage, "order": 2})

                first_question_response = None
                if first_q:
                    count_result = await db.execute(
                        select(AssessmentQuizAns)
                        .where(
                            AssessmentQuizAns.attempt_id == attempt.id,
                            AssessmentQuizAns.round_type == first_q.round_type,
                        )
                    )
                    questions_in_round = len(count_result.scalars().all())

                    round_names = {"hr": "HR Round", "technical": "Technical Round", "coding": "Coding Round"}
                    round_name = round_names.get(first_q.round_type, first_q.round_type.title() + " Round")

                    first_question_response = QuestionResponse(
                        question_id=str(first_q.id),
                        question_number=1,
                        total_questions=attempt.total_questions or verified_total_questions or 0,
                        round_type=first_q.round_type,
                        round_name=round_name,
                        question_type=first_q.question_type,
                        question_text=first_q.question_text,
                        points=first_q.points,
                        time_limit_seconds=first_q.time_limit_seconds,
                        difficulty=first_q.difficulty,
                        options=first_q.options,
                        problem_title=first_q.problem_title,
                        input_format=first_q.input_format,
                        output_format=first_q.output_format,
                        constraints=first_q.constraints,
                        sample_input=first_q.sample_input,
                        sample_output=first_q.sample_output,
                        starter_code=first_q.starter_code,
                        coding_enabled=invitation.assessment.coding_enabled,  # For language filtering
                        coding_languages=invitation.assessment.coding_languages,  # For language filtering
                        tags=first_q.tags or [],
                        round_progress=RoundProgress(
                            current=1,
                            total=questions_in_round,
                            round_type=first_q.round_type,
                        ),
                        previous_answer=None,
                    )

                return StartAssessmentResponse(
                    attempt_id=str(attempt.id),
                    started_at=attempt.started_at,
                    total_questions=attempt.total_questions or verified_total_questions or 0,
                    rounds=rounds,
                    first_question=first_question_response,
                    message="Assessment started successfully (questions pre-generated)",
                    session_token=new_session_token,  # Return session token for single-session enforcement
                    proctoring_settings=proctoring_settings_dict,
                )

            # Check if still generating
            if attempt.status == "pending_system_check":
                raise HTTPException(
                    status_code=400,
                    detail="Questions are still being generated. Please wait a moment."
                )

            if attempt.status == "generation_failed":
                # Reset so we can attempt inline generation below
                print(f"[CANDIDATE] Previous background generation failed for attempt {attempt.id} — will attempt inline generation")
                attempt.started_at = None

            # If already started (in_progress), check if we can resume
            if attempt.started_at:
                # Check if questions exist
                existing_questions = await db.execute(
                    select(AssessmentQuizAns)
                    .where(AssessmentQuizAns.attempt_id == attempt.id)
                    .limit(1)
                )
                has_questions = existing_questions.scalar_one_or_none() is not None

                if has_questions:
                    verified_total_questions = await _get_verified_timed_question_count(db, attempt.id)
                    total_questions_corrected = False
                    if verified_total_questions and attempt.total_questions != verified_total_questions:
                        attempt.total_questions = verified_total_questions
                        total_questions_corrected = True

                    allowed_rounds = []
                    if invitation.assessment.technical_enabled:
                        allowed_rounds.append("technical")
                    if invitation.assessment.coding_enabled:
                        allowed_rounds.append("coding")

                    # Can resume - get current question
                    current_q = None
                    if attempt.current_round and attempt.current_round in allowed_rounds:
                        current_q_result = await db.execute(
                            select(AssessmentQuizAns)
                            .where(
                                AssessmentQuizAns.attempt_id == attempt.id,
                                AssessmentQuizAns.round_type == attempt.current_round,
                                AssessmentQuizAns.question_order == (attempt.current_question_index or 0) + 1,
                            )
                        )
                        current_q = current_q_result.scalar_one_or_none()

                    # If no enabled question at current index, get first enabled timed question
                    if not current_q:
                        first_q_result = await db.execute(
                            select(AssessmentQuizAns)
                            .where(
                                AssessmentQuizAns.attempt_id == attempt.id,
                                AssessmentQuizAns.round_type.in_(allowed_rounds),
                            )
                            .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
                            .limit(1)
                        )
                        current_q = first_q_result.scalar_one_or_none()

                        if current_q:
                            attempt.current_round = current_q.round_type
                            attempt.current_question_index = current_q.question_order - 1
                            total_questions_corrected = False
                            await db.commit()

                    if total_questions_corrected:
                        await db.commit()

                    # Build rounds info for response (HR handled separately via Question Bank)
                    rounds = []
                    if invitation.assessment.technical_enabled:
                        rounds.append({"round_type": "technical", "round_name": "Technical Round", "question_count": 0, "weightage": invitation.assessment.technical_percentage, "order": 1})
                    if invitation.assessment.coding_enabled:
                        rounds.append({"round_type": "coding", "round_name": "Coding Round", "question_count": 0, "weightage": invitation.assessment.coding_percentage, "order": 2})

                    # Build first question response
                    first_question_response = None
                    if current_q:
                        count_result = await db.execute(
                            select(AssessmentQuizAns)
                            .where(
                                AssessmentQuizAns.attempt_id == attempt.id,
                                AssessmentQuizAns.round_type == current_q.round_type,
                            )
                        )
                        questions_in_round = len(count_result.scalars().all())

                        round_names = {"hr": "HR Round", "technical": "Technical Round", "coding": "Coding Round"}
                        round_name = round_names.get(current_q.round_type, current_q.round_type.title() + " Round")

                        first_question_response = QuestionResponse(
                            question_id=str(current_q.id),
                            question_number=(attempt.current_question_index or 0) + 1,
                            total_questions=attempt.total_questions or verified_total_questions or 0,
                            round_type=current_q.round_type,
                            round_name=round_name,
                            question_type=current_q.question_type,
                            question_text=current_q.question_text,
                            points=current_q.points,
                            time_limit_seconds=current_q.time_limit_seconds,
                            difficulty=current_q.difficulty,
                            options=current_q.options,
                            problem_title=current_q.problem_title,
                            input_format=current_q.input_format,
                            output_format=current_q.output_format,
                            constraints=current_q.constraints,
                            sample_input=current_q.sample_input,
                            sample_output=current_q.sample_output,
                            starter_code=current_q.starter_code,
                            coding_enabled=invitation.assessment.coding_enabled,  # For language filtering
                            coding_languages=invitation.assessment.coding_languages,  # For language filtering
                            tags=current_q.tags or [],
                            round_progress=RoundProgress(
                                current=current_q.question_order,
                                total=questions_in_round,
                                round_type=current_q.round_type,
                            ),
                            previous_answer=None,
                        )

                    return StartAssessmentResponse(
                        attempt_id=str(attempt.id),
                        started_at=attempt.started_at,
                        total_questions=attempt.total_questions or verified_total_questions or 0,
                        rounds=rounds,
                        first_question=first_question_response,
                        message="Resuming assessment",
                        session_token=attempt.session_token,  # Return existing session token for resume
                        proctoring_settings=proctoring_settings_dict,
                        time_remaining_seconds=_get_time_remaining_seconds(
                            attempt,
                            invitation.assessment.duration_minutes,
                            now=tz_now(),
                        ),
                        is_paused=bool(_get_recovery_state(attempt).get("is_paused")),
                    )
                else:
                    # Attempt exists but no questions - reset and regenerate
                    print(f"[CANDIDATE] Resetting attempt {attempt.id} - no questions found")
                    attempt.started_at = None
                    attempt.current_round = None
                    attempt.current_question_index = 0
                    attempt.total_questions = 0
                    await db.commit()

            # Start new assessment
            assessment = invitation.assessment
            jd = assessment.job_description

            # 🔍 DEBUG: Log assessment topics from database
            print(f"[CANDIDATE] 📊 Assessment Topics from DB:")
            print(f"  - HR topics: {assessment.hr_topics}")
            print(f"  - Technical topics: {assessment.technical_topics}")
            print(f"  - Coding topics: {assessment.coding_topics}")

            # Build rounds info (HR handled separately via Question Bank)
            rounds = []
            if assessment.technical_enabled:
                rounds.append({"type": "technical", "order": 1, "weightage": assessment.technical_percentage})
            if assessment.coding_enabled:
                rounds.append({"type": "coding", "order": 2, "weightage": assessment.coding_percentage})

            # Determine first timed round. HR is handled separately before timed assessment.
            first_round = rounds[0]["type"] if rounds else None

            # Generate unique session token for this session
            new_session_token = secrets.token_hex(32)

            # Update attempt with session tracking
            attempt.started_at = tz_now()
            attempt.status = "in_progress"
            attempt.current_round = first_round
            attempt.current_round_order = 1
            attempt.current_question_index = 0
            attempt.last_heartbeat = tz_now()
            attempt.ip_address = current_ip
            attempt.user_agent = current_user_agent
            attempt.session_token = new_session_token
            attempt.round_start_times = {first_round: tz_now().isoformat()}
            _set_recovery_state(
                attempt,
                is_paused=False,
                pause_started_at=None,
                pause_reason=None,
                paused_total_seconds=0,
            )
            print(f"[SECURITY] New session created: {new_session_token[:20]}... for invitation {invitation.id}")

            # Update invitation status
            invitation.status = InvitationStatus.STARTED
            invitation.started_at = tz_now()

            # Ensure candidate record exists and CID is set (fallback for invitations
            # created before this migration, or if invite flow was bypassed)
            if not invitation.candidate_display_id:
                from app.services.candidate import get_or_create_candidate
                _cand, _ = await get_or_create_candidate(
                    db=db,
                    tenant_id=invitation.tenant_id,
                    email=invitation.candidate_email,
                    name=invitation.candidate_name,
                    first_seen_in="assessment_invite",
                )
                invitation.candidate_id = _cand.id
                invitation.candidate_seq_no = _cand.cid_seq_no
                invitation.candidate_display_id = _cand.cid

            # ==========================================
            # DEDUCT 1 AS UNIT WHEN ASSESSMENT STARTS
            # ==========================================
            if not invitation.unit_consumed:
                from app.middleware.unit_validation import consume_assessment_units
                from app.models.user import User
                from app.database import AsyncSessionLocal

                assessment_creator_id = invitation.assessment.created_by
                team_id = None
                team_name = None
                try:
                    from app.models.team import team_members, Team
                    from sqlalchemy import select as sa_select
                    row = (await db.execute(
                        sa_select(team_members.c.team_id).where(
                            team_members.c.user_id == assessment_creator_id
                        ).limit(1)
                    )).first()
                    if row:
                        team_id = row.team_id
                        team_row = (await db.execute(
                            sa_select(Team).where(Team.id == team_id)
                        )).scalar_one_or_none()
                        if team_row:
                            team_name = team_row.name
                except Exception as team_err:
                    print(f"[UNIT] Warning: Could not look up team: {team_err}")

                async with AsyncSessionLocal() as landlord_db:
                    success, remaining = await consume_assessment_units(
                        db=landlord_db,
                        tenant_id=invitation.tenant_id,
                        user_id=assessment_creator_id,
                        assessment_id=invitation.assessment_id,
                        attempt_id=attempt.id,
                        candidate_id=invitation.candidate_id,
                        candidate_email=invitation.candidate_email,
                        team_id=team_id,
                        team_name=team_name,
                        tenant_db=db,
                    )

                if success:
                    invitation.unit_consumed = True
                    invitation.units_consumed_amount = 1.0
                    print(f"[UNIT] Deducted 1 AS unit. Remaining: {remaining}")
                else:
                    raise HTTPException(
                        status_code=402,
                        detail={
                            "error": "INSUFFICIENT_UNITS",
                            "message": "Unable to start assessment. Please contact your administrator to add more AS units.",
                            "code": "INSUFFICIENT_UNITS",
                        }
                    )
            else:
                print(f"[UNIT] Unit already consumed for invitation {invitation.id} — skipping (idempotent)")

            await db.commit()

            # Trigger Question Generation Agent
            total_questions = 0
            try:
                print(f"[CANDIDATE] Triggering Question Generation Agent for attempt {attempt.id}")

                # Build inputs for the agent (pass JD for intelligent coding detection)
                jd_input = build_jd_input(jd)
                assessment_config_input = build_assessment_config(assessment, jd)  # Pass JD for auto-detection
                assessment_config_input = _apply_generation_variation(assessment_config_input, str(attempt.id))

                print(f"[CANDIDATE] Assessment config with auto-detection: {assessment_config_input.get('coding_auto_detection', {})}")

                # 🔍 DEBUG: Print detailed round configuration with topics
                for round_config in assessment_config_input.get('rounds', []):
                    round_type = round_config.get('type', 'unknown')
                    topics = round_config.get('suggested_topics', [])
                    print(f"[CANDIDATE] 📋 {round_type.upper()} Round: {len(topics)} topics = {topics}")

                # Generate questions using autonomous agent
                agent = QuestionGeneratorAgent()
                generated_data = await agent.generate_questions(jd_input, assessment_config_input)

                print(f"[CANDIDATE] Agent generated questions: {generated_data.get('assessment_summary', {})}")

                # Store generated questions in database
                for round_data in generated_data.get("rounds", []):
                    round_type = round_data.get("round_type", round_data.get("round_name", "").lower().replace(" round", ""))
                    round_order = round_data.get("round_order", 1)

                    # HR is handled separately before the timed assessment flow.
                    if round_type not in {"technical", "coding"}:
                        continue

                    # Track question order within each round
                    question_order_counter = 0
                    for question in round_data.get("questions", []):
                        question_order_counter += 1

                        # Extract sample_input/sample_output from test_cases if not provided directly
                        import json

                        # Get raw values
                        raw_sample_input = question.get("sample_input")
                        raw_sample_output = question.get("sample_output")

                        # Convert to JSON strings if they're lists/dicts (database expects VARCHAR)
                        sample_input = None
                        if raw_sample_input is not None:
                            if isinstance(raw_sample_input, (list, dict)):
                                sample_input = json.dumps(raw_sample_input)
                            else:
                                sample_input = str(raw_sample_input) if raw_sample_input else None

                        sample_output = None
                        if raw_sample_output is not None:
                            if isinstance(raw_sample_output, (list, dict)):
                                sample_output = json.dumps(raw_sample_output)
                            else:
                                sample_output = str(raw_sample_output) if raw_sample_output else None

                        test_cases = question.get("test_cases")

                        # For coding questions: extract from first visible test case if needed
                        if question.get("question_type") == "coding" and test_cases and isinstance(test_cases, list) and len(test_cases) > 0:
                            try:
                                # Find first non-hidden test case for sample
                                visible_test = next(
                                    (tc for tc in test_cases if isinstance(tc, dict) and not tc.get("is_hidden", False)),
                                    test_cases[0] if isinstance(test_cases[0], dict) else None
                                )
                                if visible_test and isinstance(visible_test, dict):
                                    if not sample_input:
                                        raw_input = visible_test.get("input", "")
                                        # Convert to JSON string if it's a list/dict (database expects VARCHAR)
                                        if isinstance(raw_input, (list, dict)):
                                            sample_input = json.dumps(raw_input)
                                        else:
                                            sample_input = str(raw_input) if raw_input else ""
                                    if not sample_output:
                                        raw_output = visible_test.get("expected_output", "")
                                        # Convert to JSON string if it's a list/dict (database expects VARCHAR)
                                        if isinstance(raw_output, (list, dict)):
                                            sample_output = json.dumps(raw_output)
                                        else:
                                            sample_output = str(raw_output) if raw_output else ""
                            except Exception as tc_error:
                                print(f"[CANDIDATE] Warning: Failed to extract test case data: {tc_error}")

                        quiz_ans = AssessmentQuizAns(
                            id=uuid_module.UUID(question.get("question_id")) if question.get("question_id") else uuid_module.uuid4(),
                            assessment_id=assessment.id,
                            attempt_id=attempt.id,
                            round_type=round_type,
                            round_order=round_order,
                            question_order=question.get("question_order", question_order_counter),
                            question_type=question.get("question_type", "text"),
                            difficulty=question.get("difficulty", "medium"),
                            points=question.get("points", 10),
                            time_limit_seconds=question.get("time_limit_seconds"),
                            question_text=question.get("question_text") or question.get("problem_statement", ""),
                            options=question.get("options"),
                            correct_answer=question.get("correct_answer"),
                            expected_answer_points=question.get("expected_answer_points"),
                            evaluation_criteria=question.get("evaluation_criteria"),
                            follow_up_questions=question.get("follow_up_questions"),
                            # Coding specific
                            problem_title=question.get("problem_title"),
                            input_format=question.get("input_format"),
                            output_format=question.get("output_format"),
                            constraints=question.get("constraints"),
                            sample_input=sample_input,
                            sample_output=sample_output,
                            test_cases=test_cases,
                            expected_time_complexity=question.get("expected_time_complexity"),
                            expected_space_complexity=question.get("expected_space_complexity"),
                            starter_code=question.get("starter_code") if isinstance(question.get("starter_code"), dict) else ({"default": question.get("starter_code")} if question.get("starter_code") else None),
                            tags=question.get("tags", []),
                            status="pending",
                        )
                        db.add(quiz_ans)
                        total_questions += 1

                # Update attempt with total questions and AI audit trail
                attempt_id = attempt.id  # Save ID before any operations
                print(f"[CANDIDATE] Updating attempt {attempt_id} with {total_questions} questions")

                # AS-09/AS-83: Store AI model version and generation params for audit
                await db.execute(
                    update(AssessmentAttempt)
                    .where(AssessmentAttempt.id == attempt_id)
                    .values(
                        total_questions=total_questions,
                        questions_generated_at=tz_now(),
                        ai_model_version=generated_data.get("ai_model_version"),
                        ai_generation_params={
                            "jd_id": str(jd.id) if jd else None,
                            "jd_title": jd_input.get("title"),
                            "experience_level": jd_input.get("job_level") or f"{jd_input.get('experience_min', 0)}-{jd_input.get('experience_max', 0)} years",
                            "duration_minutes": assessment_config_input.get("total_duration_minutes"),
                            "total_questions_generated": total_questions,
                            "rounds_config": [
                                {
                                    "type": r.get("type"),
                                    "weightage": r.get("weightage_percent"),
                                    "topics": r.get("suggested_topics", []),
                                }
                                for r in assessment_config_input.get("rounds", [])
                            ],
                            "generation_timestamp": tz_now().isoformat(),
                        }
                    )
                )
                await db.commit()

                print(f"[CANDIDATE] Successfully stored {total_questions} questions for attempt {attempt_id} (model: {generated_data.get('ai_model_version')})")

            except Exception as agent_error:
                import traceback
                print(f"[CANDIDATE] Question generation failed: {agent_error}")
                print(f"[CANDIDATE] Full error traceback:")
                traceback.print_exc()
                # Fail the request so frontend knows questions weren't generated
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to generate assessment questions: {str(agent_error)}"
                )

            # Get the first question to return
            first_question_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == first_round,
                    AssessmentQuizAns.question_order == 1,
                )
            )
            first_q = first_question_result.scalar_one_or_none()

            first_question_response = None
            if first_q:
                # Get total questions in first round
                count_result = await db.execute(
                    select(AssessmentQuizAns)
                    .where(
                        AssessmentQuizAns.attempt_id == attempt.id,
                        AssessmentQuizAns.round_type == first_round,
                    )
                )
                questions_in_round = len(count_result.scalars().all())

                round_names = {
                    "hr": "HR Round",
                    "technical": "Technical Round",
                    "coding": "Coding Round"
                }
                round_name = round_names.get(first_q.round_type, first_q.round_type.title() + " Round")

                first_question_response = QuestionResponse(
                    question_id=str(first_q.id),
                    question_number=1,
                    total_questions=total_questions,
                    round_type=first_q.round_type,
                    round_name=round_name,
                    question_type=first_q.question_type,
                    question_text=first_q.question_text,
                    points=first_q.points,
                    time_limit_seconds=first_q.time_limit_seconds,
                    difficulty=first_q.difficulty,
                    options=first_q.options,
                    problem_title=first_q.problem_title,
                    input_format=first_q.input_format,
                    output_format=first_q.output_format,
                    constraints=first_q.constraints,
                    sample_input=first_q.sample_input,
                    sample_output=first_q.sample_output,
                    starter_code=first_q.starter_code,
                    coding_enabled=invitation.assessment.coding_enabled,  # For language filtering
                    coding_languages=invitation.assessment.coding_languages,  # For language filtering
                    tags=first_q.tags or [],
                    round_progress=RoundProgress(
                        current=1,
                        total=questions_in_round,
                        round_type=first_q.round_type,
                    ),
                    previous_answer=None,
                )

            # AS-27: Log audit trail for assessment start (fresh-questions path)
            # Unit deduction is final at this point — the audit row records the
            # AS unit consumption and is the permanent ledger entry.
            try:
                _units_consumed_audit = 1 if invitation.unit_consumed else 0
                await log_audit(
                    db=db,
                    tenant_id=invitation.tenant_id,
                    user_id=None,
                    action=AuditAction.ASSESSMENT_START,
                    entity_type="assessment_attempt",
                    entity_id=attempt.id,
                    details={
                        "status": "completed",
                        "assessment_id": str(invitation.assessment_id),
                        "assessment_title": invitation.assessment.title if invitation.assessment else "Unknown",
                        "candidate_email": mask_email(invitation.candidate_email),
                        "candidate_name": mask_candidate_name(invitation.candidate_name),
                        "total_questions": total_questions,
                        "units_consumed": _units_consumed_audit,
                        "unit_type": "AS" if _units_consumed_audit else None,
                        "start_time": (attempt.started_at or tz_now()).strftime('%Y-%m-%d %H:%M:%S UTC'),
                        "generation_path": "fresh",
                    },
                    ip_address=get_client_ip(request),
                    user_agent=request.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role="candidate",
                    session_start_time=attempt.started_at or tz_now(),
                    candidate_id=invitation.candidate_id,
                    units_consumed=_units_consumed_audit,
                    unit_type="AS" if _units_consumed_audit else None,
                    refund_flag="NO",
                )
            except Exception as _audit_err:
                print(f"[AUDIT] ASSESSMENT_START log failed (non-fatal): {_audit_err}")

            return StartAssessmentResponse(
                attempt_id=str(attempt.id),
                started_at=attempt.started_at,
                total_questions=total_questions,
                rounds=rounds,
                first_question=first_question_response,
                message="Assessment started successfully" if first_question_response else "No questions generated",
                session_token=new_session_token,
                proctoring_settings=proctoring_settings_dict,
                time_remaining_seconds=_get_time_remaining_seconds(
                    attempt,
                    assessment.duration_minutes,
                    now=tz_now(),
                ),
                is_paused=False,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error starting assessment: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/assessment/{token}/question")
async def get_current_question(token: str, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Get the current question for the candidate.
    Supports navigation to specific question via question_number query param.
    AS-20: This endpoint is for candidates only.
    """
    incoming_session_token = _get_incoming_session_token(request)
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    # Support navigation to specific question number
    requested_question_number = request.query_params.get("question_number")
    if requested_question_number:
        try:
            requested_question_number = int(requested_question_number)
        except ValueError:
            requested_question_number = None

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation and attempt
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt (get the latest one if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt or not attempt.started_at:
                raise HTTPException(status_code=400, detail="Assessment not started")

            _sync_attempt_pause_state(
                attempt,
                tz_now(),
                incoming_session_token=incoming_session_token,
                auto_resume=True,
            )
            await db.commit()

            # Check if time expired (but allow navigation for review if not completed)
            remaining = _get_time_remaining_seconds(
                attempt,
                invitation.assessment.duration_minutes,
                now=tz_now(),
            )
            if remaining <= 0 and not attempt.completed_at:
                raise HTTPException(status_code=400, detail="Assessment time expired")

            # Build allowed round types based on enabled sections
            allowed_rounds = []
            if invitation.assessment.technical_enabled:
                allowed_rounds.append("technical")
            if invitation.assessment.coding_enabled:
                allowed_rounds.append("coding")
            # HR is handled separately — never include in timed assessment

            # Count only questions from enabled rounds
            enabled_questions_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type.in_(allowed_rounds),
                )
                .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
            )
            enabled_questions = enabled_questions_result.scalars().all()
            total_questions = len(enabled_questions)

            # If specific question number requested, fetch that question for navigation/review
            if requested_question_number and 1 <= requested_question_number <= total_questions:
                all_questions = enabled_questions

                if requested_question_number <= len(all_questions):
                    question = all_questions[requested_question_number - 1]
                    overall_question_number = requested_question_number

                    # Update attempt tracking so page refresh returns to this question
                    attempt.current_question_index = question.question_order - 1
                    attempt.current_round = question.round_type
                    await db.commit()
                else:
                    raise HTTPException(status_code=404, detail="Question not found")
            else:
                # Default behavior — use enabled_questions list
                if len(enabled_questions) == 0:
                    raise HTTPException(
                        status_code=400,
                        detail="Questions not yet generated. Please restart the assessment."
                    )

                # Find current position in enabled questions
                question = None
                overall_question_number = 1

                # Try to find the current question by attempt tracking
                if attempt.current_round and attempt.current_round in allowed_rounds:
                    for idx, q in enumerate(enabled_questions):
                        if q.round_type == attempt.current_round and q.question_order == (attempt.current_question_index or 0) + 1:
                            question = q
                            overall_question_number = idx + 1
                            break

                # Fallback: use first enabled question
                if not question:
                    question = enabled_questions[0]
                    overall_question_number = 1
                    # Reset tracking to first enabled question
                    attempt.current_round = question.round_type
                    attempt.current_question_index = question.question_order - 1
                    await db.commit()

            # Get total questions in current question's round
            count_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == question.round_type,
                )
            )
            questions_in_round = len(count_result.scalars().all())

            # Round name mapping
            round_names = {
                "hr": "HR Round",
                "technical": "Technical Round",
                "coding": "Coding Round"
            }
            round_name = round_names.get(question.round_type, question.round_type.title() + " Round")

            # Build previous answer if exists
            previous_answer = None
            if question.candidate_answer_text or question.candidate_selected_options or question.candidate_code_submission:
                previous_answer = PreviousAnswer(
                    text_response=question.candidate_answer_text,
                    selected_options=question.candidate_selected_options,
                    code_submission=question.candidate_code_submission,
                    language=question.candidate_code_language,
                    code_input=question.candidate_code_input,
                    code_execution_status=question.candidate_code_execution_status,
                    code_execution_output=question.candidate_code_execution_output,
                    code_execution_error=question.candidate_code_execution_error,
                    is_locked=question.is_locked or False,  # Include lock status
                )

            # Build all question statuses for progress tracking (only enabled rounds)
            all_question_statuses = []
            for idx, q in enumerate(enabled_questions):
                has_answer = bool(
                    q.candidate_answer_text or
                    q.candidate_selected_options or
                    q.candidate_code_submission
                )
                all_question_statuses.append(QuestionStatus(
                    question_number=idx + 1,
                    has_answer=has_answer,
                    is_locked=q.is_locked or False
                ))

            return QuestionResponse(
                question_id=str(question.id),
                question_number=overall_question_number,
                total_questions=total_questions,
                round_type=question.round_type,
                round_name=round_name,
                question_type=question.question_type,
                question_text=question.question_text,
                points=question.points,
                time_limit_seconds=question.time_limit_seconds,
                difficulty=question.difficulty,
                options=question.options,
                problem_title=question.problem_title,
                input_format=question.input_format,
                output_format=question.output_format,
                constraints=question.constraints,
                sample_input=question.sample_input,
                sample_output=question.sample_output,
                starter_code=question.starter_code,
                coding_enabled=invitation.assessment.coding_enabled,  # For language filtering
                coding_languages=invitation.assessment.coding_languages,  # For language filtering
                tags=question.tags or [],
                round_progress=RoundProgress(
                    current=question.question_order,
                    total=questions_in_round,
                    round_type=question.round_type,
                ),
                previous_answer=previous_answer,
                all_question_statuses=all_question_statuses,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error getting question: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/answer")
async def submit_answer(token: str, answer: AnswerSubmitRequest, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Submit answer for current question and get next question.
    AS-20: This endpoint is for candidates only.
    """
    incoming_session_token = _get_incoming_session_token(request)
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation and attempt
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt (get the latest one if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt or not attempt.started_at:
                raise HTTPException(status_code=400, detail="Assessment not started")

            _sync_attempt_pause_state(
                attempt,
                tz_now(),
                incoming_session_token=incoming_session_token,
                auto_resume=True,
            )
            await db.commit()

            if _get_time_remaining_seconds(
                attempt,
                invitation.assessment.duration_minutes,
                now=tz_now(),
            ) <= 0 and not attempt.completed_at:
                raise HTTPException(status_code=400, detail="Assessment time expired")

            # Find the question
            question_result = await db.execute(
                select(AssessmentQuizAns)
                .where(AssessmentQuizAns.id == answer.question_id)
            )
            question = question_result.scalar_one_or_none()

            if not question:
                raise HTTPException(status_code=404, detail="Question not found")

            if question.attempt_id != attempt.id:
                raise HTTPException(status_code=403, detail="Question does not belong to this attempt")

            # Check if this is a new answer or editing a previous one
            is_editing_previous = question.status == "answered"

            # Determine if this should be locked (submitted) or draft
            # is_draft=True (default) means draft (editable), is_draft=False means locked (submitted)
            should_lock = not answer.is_draft if answer.is_draft is not None else False

            # If answer is already locked, make this operation idempotent
            # This handles duplicate submissions (double-click, network retry, race conditions)
            # We skip updating the answer content but still return the next question
            answer_was_already_locked = question.is_locked
            attempt_update_values: Dict[str, Any] = {}
            invitation_update_values: Dict[str, Any] = {}

            if not answer_was_already_locked:
                # Only update answer content if not already locked
                # Debug: Log what's being saved for coding questions
                if question.question_type == "coding":
                    code_sub = answer.get_code_submission()
                    print(f"[CANDIDATE] Coding answer for Q{question.id}:")
                    print(f"[CANDIDATE]   code_submission: {answer.code_submission}")
                    print(f"[CANDIDATE]   codeSubmission: {answer.codeSubmission}")
                    print(f"[CANDIDATE]   code: {answer.code}")
                    print(f"[CANDIDATE]   get_code_submission() length: {len(code_sub) if code_sub else 0}")
                    print(f"[CANDIDATE]   code_language: {answer.get_code_language()}")
                    print(f"[CANDIDATE]   is_draft: {answer.is_draft}")
                    print(f"[CANDIDATE]   should_lock: {should_lock}")

                question.candidate_answer_text = answer.text_response
                question.candidate_answer_video_url = answer.get_video_url()
                question.candidate_selected_options = answer.selected_options
                question.candidate_code_submission = answer.get_code_submission()  # Use getter to support multiple field names
                question.candidate_code_language = answer.get_code_language()
                question.candidate_code_input = answer.code_input
                if (
                    answer.code_execution_status is not None
                    or answer.code_execution_output is not None
                    or answer.code_execution_error is not None
                ):
                    question.candidate_code_execution_status = answer.code_execution_status
                    question.candidate_code_execution_output = answer.code_execution_output
                    question.candidate_code_execution_error = answer.code_execution_error
                question.time_taken_seconds = answer.time_taken_seconds or 0
                question.answered_at = tz_now()
                question.status = "answered"
                question.is_locked = should_lock  # Lock answer if is_draft=False

                # IMPORTANT: Do not run expensive coding testcase evaluation on
                # draft/auto-save requests. Those requests happen frequently and
                # can overlap with Next/Previous/Submit, which keeps the current
                # transaction open too long and causes lock timeouts on
                # assessment_attempts. Final scoring still happens on explicit
                # code submit and on assessment completion.
                if question.question_type == "coding" and should_lock:
                    code_sub = answer.get_code_submission()
                    code_lang = answer.get_code_language()
                    test_cases = question.test_cases or []
                    if code_sub and code_lang and test_cases:
                        try:
                            import httpx
                            lang_info = LANGUAGE_VERSIONS.get(code_lang.lower().strip())
                            if lang_info:
                                piston_url = "https://emkc.org/api/v1/piston/execute"
                                tests_passed = 0
                                points_earned = 0
                                points_total = 0
                                syntax_valid = True
                                has_runtime_error = False
                                has_timeout = False
                                test_results: List[TestCaseResult] = []
                                stored_details: List[Dict[str, Any]] = []

                                async with httpx.AsyncClient(timeout=30.0) as client:
                                    syntax_valid, syntax_error = await validate_code_syntax(
                                        client,
                                        piston_url,
                                        lang_info,
                                        code_sub,
                                    )

                                    if not syntax_valid:
                                        for idx, tc in enumerate(test_cases, 1):
                                            if not isinstance(tc, dict):
                                                continue
                                            tc_points = tc.get("points", 10)
                                            points_total += tc_points
                                            is_hidden = tc.get("is_hidden", False)
                                            visible_error = f"Syntax error: {(syntax_error or 'Invalid code syntax')[:200]}"
                                            hint = build_test_case_improvement_hint(status="syntax_error")
                                            test_results.append(build_test_case_result(
                                                test_number=idx,
                                                passed=False,
                                                is_hidden=is_hidden,
                                                points=tc_points,
                                                points_earned=0,
                                                status="syntax_error",
                                                input_value=tc.get("input", ""),
                                                expected_output=tc.get("expected_output", ""),
                                                actual_output=None,
                                                error=visible_error,
                                                improvement_hint=hint,
                                            ))
                                            stored_details.append({
                                                "test_number": idx,
                                                "passed": False,
                                                "is_hidden": is_hidden,
                                                "points": tc_points,
                                                "points_earned": 0,
                                                "status": "syntax_error",
                                                "input": tc.get("input", ""),
                                                "expected_output": tc.get("expected_output", ""),
                                                "actual_output": None,
                                                "error": visible_error,
                                                "improvement_hint": hint,
                                            })

                                    else:
                                        for idx, tc in enumerate(test_cases, 1):
                                            if not isinstance(tc, dict):
                                                continue
                                            tc_points = tc.get("points", 10)
                                            points_total += tc_points
                                            tc_input = tc.get("input", "")
                                            tc_expected = normalize_code_output(tc.get("expected_output", ""))
                                            is_hidden = tc.get("is_hidden", False)

                                            try:
                                                resp = await call_piston_with_retry(client, piston_url, {
                                                    "language": lang_info["language"],
                                                    "source": code_sub,
                                                    "stdin": tc_input,
                                                })
                                                if resp.status_code == 200:
                                                    r = resp.json()
                                                    stdout = normalize_code_output(r.get("stdout", "") or "")
                                                    stderr = (r.get("stderr", "") or "")
                                                    ran = r.get("ran", False)

                                                    if not ran:
                                                        syntax_valid = False
                                                        visible_error = f"Syntax error: {stderr[:200]}"
                                                        hint = build_test_case_improvement_hint(status="syntax_error")
                                                        test_results.append(build_test_case_result(
                                                            test_number=idx,
                                                            passed=False,
                                                            is_hidden=is_hidden,
                                                            points=tc_points,
                                                            points_earned=0,
                                                            status="syntax_error",
                                                            input_value=tc_input,
                                                            expected_output=tc.get("expected_output", ""),
                                                            actual_output=None,
                                                            error=visible_error,
                                                            improvement_hint=hint,
                                                        ))
                                                        stored_details.append({
                                                            "test_number": idx,
                                                            "passed": False,
                                                            "is_hidden": is_hidden,
                                                            "points": tc_points,
                                                            "points_earned": 0,
                                                            "status": "syntax_error",
                                                            "input": tc_input,
                                                            "expected_output": tc.get("expected_output", ""),
                                                            "actual_output": None,
                                                            "error": visible_error,
                                                            "improvement_hint": hint,
                                                        })
                                                    elif stderr:
                                                        has_runtime_error = True
                                                        visible_error = f"Runtime error: {stderr[:200]}"
                                                        actual_output = stdout if stdout else None
                                                        hint = build_test_case_improvement_hint(status="runtime_error")
                                                        test_results.append(build_test_case_result(
                                                            test_number=idx,
                                                            passed=False,
                                                            is_hidden=is_hidden,
                                                            points=tc_points,
                                                            points_earned=0,
                                                            status="runtime_error",
                                                            input_value=tc_input,
                                                            expected_output=tc.get("expected_output", ""),
                                                            actual_output=actual_output,
                                                            error=visible_error,
                                                            improvement_hint=hint,
                                                        ))
                                                        stored_details.append({
                                                            "test_number": idx,
                                                            "passed": False,
                                                            "is_hidden": is_hidden,
                                                            "points": tc_points,
                                                            "points_earned": 0,
                                                            "status": "runtime_error",
                                                            "input": tc_input,
                                                            "expected_output": tc.get("expected_output", ""),
                                                            "actual_output": actual_output,
                                                            "error": visible_error,
                                                            "improvement_hint": hint,
                                                        })
                                                    else:
                                                        passed = (stdout == tc_expected)
                                                        earned = tc_points if passed else 0
                                                        if passed:
                                                            tests_passed += 1
                                                            points_earned += tc_points
                                                        actual_output = stdout if stdout else None
                                                        visible_error = None if passed else "Output mismatch. The output for the test case input did not match the expected output exactly."
                                                        hint = build_test_case_improvement_hint(
                                                            status="passed" if passed else "failed",
                                                            expected_output=tc.get("expected_output", ""),
                                                            actual_output=actual_output,
                                                        )
                                                        test_results.append(build_test_case_result(
                                                            test_number=idx,
                                                            passed=passed,
                                                            is_hidden=is_hidden,
                                                            points=tc_points,
                                                            points_earned=earned,
                                                            status="passed" if passed else "failed",
                                                            input_value=tc_input,
                                                            expected_output=tc.get("expected_output", ""),
                                                            actual_output=actual_output,
                                                            error=visible_error,
                                                            improvement_hint=hint,
                                                        ))
                                                        stored_details.append({
                                                            "test_number": idx,
                                                            "passed": passed,
                                                            "is_hidden": is_hidden,
                                                            "points": tc_points,
                                                            "points_earned": earned,
                                                            "status": "passed" if passed else "failed",
                                                            "input": tc_input,
                                                            "expected_output": tc.get("expected_output", ""),
                                                            "actual_output": actual_output,
                                                            "error": visible_error,
                                                            "improvement_hint": hint,
                                                        })
                                                else:
                                                    visible_error = "Execution service error"
                                                    hint = "Re-run the submission. If this keeps happening, the execution service needs review."
                                                    test_results.append(build_test_case_result(
                                                        test_number=idx,
                                                        passed=False,
                                                        is_hidden=is_hidden,
                                                        points=tc_points,
                                                        points_earned=0,
                                                        status="failed",
                                                        input_value=tc_input,
                                                        expected_output=tc.get("expected_output", ""),
                                                        actual_output=None,
                                                        error=visible_error,
                                                        improvement_hint=hint,
                                                    ))
                                                    stored_details.append({
                                                        "test_number": idx,
                                                        "passed": False,
                                                        "is_hidden": is_hidden,
                                                        "points": tc_points,
                                                        "points_earned": 0,
                                                        "status": "failed",
                                                        "input": tc_input,
                                                        "expected_output": tc.get("expected_output", ""),
                                                        "actual_output": None,
                                                        "error": visible_error,
                                                        "improvement_hint": hint,
                                                    })
                                            except httpx.TimeoutException:
                                                has_timeout = True
                                                visible_error = "Execution timeout - possible infinite loop"
                                                hint = build_test_case_improvement_hint(status="timeout")
                                                test_results.append(build_test_case_result(
                                                    test_number=idx,
                                                    passed=False,
                                                    is_hidden=is_hidden,
                                                    points=tc_points,
                                                    points_earned=0,
                                                    status="timeout",
                                                    input_value=tc_input,
                                                    expected_output=tc.get("expected_output", ""),
                                                    actual_output=None,
                                                    error=visible_error,
                                                    improvement_hint=hint,
                                                ))
                                                stored_details.append({
                                                    "test_number": idx,
                                                    "passed": False,
                                                    "is_hidden": is_hidden,
                                                    "points": tc_points,
                                                    "points_earned": 0,
                                                    "status": "timeout",
                                                    "input": tc_input,
                                                    "expected_output": tc.get("expected_output", ""),
                                                    "actual_output": None,
                                                    "error": visible_error,
                                                    "improvement_hint": hint,
                                                })
                                            except Exception as tc_err:
                                                visible_error = str(tc_err)[:200]
                                                hint = "Review the implementation and rerun the code. The execution failed before the expected output could be produced."
                                                test_results.append(build_test_case_result(
                                                    test_number=idx,
                                                    passed=False,
                                                    is_hidden=is_hidden,
                                                    points=tc_points,
                                                    points_earned=0,
                                                    status="failed",
                                                    input_value=tc_input,
                                                    expected_output=tc.get("expected_output", ""),
                                                    actual_output=None,
                                                    error=visible_error,
                                                    improvement_hint=hint,
                                                ))
                                                stored_details.append({
                                                    "test_number": idx,
                                                    "passed": False,
                                                    "is_hidden": is_hidden,
                                                    "points": tc_points,
                                                    "points_earned": 0,
                                                    "status": "failed",
                                                    "input": tc_input,
                                                    "expected_output": tc.get("expected_output", ""),
                                                    "actual_output": None,
                                                    "error": visible_error,
                                                    "improvement_hint": hint,
                                                })

                                execution_status = derive_execution_status(
                                    syntax_valid=syntax_valid,
                                    has_runtime_error=has_runtime_error,
                                    has_timeout=has_timeout,
                                )
                                score_pct = calculate_coding_score_percentage(
                                    syntax_valid=syntax_valid,
                                    execution_status=execution_status,
                                    tests_passed=tests_passed,
                                    points_earned=points_earned,
                                    points_total=points_total,
                                )
                                apply_coding_judgement_to_question(
                                    question,
                                    code_submission=code_sub,
                                    language=code_lang,
                                    code_input=answer.code_input,
                                    syntax_valid=syntax_valid,
                                    execution_status=execution_status,
                                    test_results=test_results,
                                    stored_test_result_details=stored_details,
                                    tests_passed=tests_passed,
                                    points_earned=points_earned,
                                    points_total=points_total,
                                    lock_answer=should_lock,
                                )
                                print(f"[CANDIDATE] Auto-evaluated coding Q{question.id}: {tests_passed}/{len(test_cases)} tests, {points_earned}/{points_total} pts ({round(score_pct, 1)}%)")
                        except Exception as eval_err:
                            print(f"[CANDIDATE] Error auto-evaluating coding question: {eval_err}")

            attempt_update_values["auto_saved_at"] = tz_now()

            # Get the next question based on the submitted question's position and round
            # This works correctly for both new answers and editing previous answers
            next_question_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == question.round_type,
                    AssessmentQuizAns.question_order == question.question_order + 1,
                )
                .limit(1)
            )
            next_question = next_question_result.scalar_one_or_none()

            # Only update current tracking if submitting (locking) a new answer, NOT on draft saves
            # Draft auto-saves should not advance the tracking index, otherwise
            # refreshing the page would skip to the next question
            if not is_editing_previous and should_lock:
                attempt_update_values["current_question_index"] = question.question_order
                attempt_update_values["current_round"] = question.round_type

            # Check if we've reached the end of this round (for the submitted question's round)
            round_completed = next_question is None
            assessment_completed = False

            if round_completed:
                # Check if there's a next round
                # HR handled separately — only Technical + Coding in timed assessment
                rounds_order = []
                if invitation.assessment.technical_enabled:
                    rounds_order.append("technical")
                if invitation.assessment.coding_enabled:
                    rounds_order.append("coding")

                # Find the index of the submitted question's round (not current_round)
                submitted_round_idx = rounds_order.index(question.round_type) if question.round_type in rounds_order else 0

                if submitted_round_idx < len(rounds_order) - 1:
                    # There's a next round - get its first question for the response
                    next_round = rounds_order[submitted_round_idx + 1]

                    # Get first question of next round
                    next_question_result = await db.execute(
                        select(AssessmentQuizAns)
                        .where(
                            AssessmentQuizAns.attempt_id == attempt.id,
                            AssessmentQuizAns.round_type == next_round,
                            AssessmentQuizAns.question_order == 1,
                        )
                        .limit(1)
                    )
                    next_question = next_question_result.scalar_one_or_none()

                    # Only update tracking if submitting (locking) a new answer, NOT on draft saves
                    if not is_editing_previous and should_lock:
                        # Mark round end time
                        round_end_times = attempt.round_end_times or {}
                        round_end_times[question.round_type] = tz_now().isoformat()
                        attempt_update_values["round_end_times"] = round_end_times

                        # Move to next round
                        attempt_update_values["current_round"] = next_round
                        attempt_update_values["current_round_order"] = (attempt.current_round_order or 0) + 1
                        attempt_update_values["current_question_index"] = 0

                        # Mark round start time
                        round_start_times = attempt.round_start_times or {}
                        round_start_times[next_round] = tz_now().isoformat()
                        attempt_update_values["round_start_times"] = round_start_times
                else:
                    # All rounds completed - only mark as complete if:
                    # 1. Not editing a previous answer
                    # 2. Answer is explicitly submitted (locked), NOT a draft/auto-save
                    # Draft saves (is_draft=True) should never complete the assessment
                    # This prevents browser refresh from showing "completed" when candidate
                    # is still working on the last question
                    if not is_editing_previous and should_lock:
                        assessment_completed = True

                        # Mark round end time
                        round_end_times = attempt.round_end_times or {}
                        round_end_times[question.round_type] = tz_now().isoformat()
                        attempt_update_values["round_end_times"] = round_end_times

                        # Mark attempt and invitation as completed
                        completed_at = tz_now()
                        if attempt.started_at:
                            attempt_update_values["time_spent_seconds"] = int((completed_at - attempt.started_at).total_seconds())
                        attempt_update_values["completed_at"] = completed_at
                        invitation_update_values["status"] = InvitationStatus.COMPLETED
                        invitation_update_values["completed_at"] = completed_at

            if attempt_update_values:
                await db.execute(
                    update(AssessmentAttempt)
                    .where(AssessmentAttempt.id == attempt.id)
                    .values(**attempt_update_values)
                )

            if invitation_update_values:
                await db.execute(
                    update(AssessmentInvitation)
                    .where(AssessmentInvitation.id == invitation.id)
                    .values(**invitation_update_values)
                )

            # Heartbeat and autosave compete for the same assessment_attempts
            # row. On a transient lock timeout, tell the client to retry
            # instead of returning a 500 that loses the answer payload.
            try:
                await db.commit()
            except DBAPIError as db_err:
                error_text = str(db_err)
                if "LockNotAvailableError" in error_text or "lock timeout" in error_text.lower():
                    await db.rollback()
                    print(f"[CANDIDATE] Answer submit transient lock timeout - asking client to retry")
                    raise HTTPException(
                        status_code=503,
                        detail="Temporary database contention, please retry",
                        headers={"Retry-After": "1"},
                    )
                raise

            # If assessment completed, DON'T trigger legacy scoring
            # Candidate must explicitly call /complete-assessment endpoint
            # This prevents duplicate scoring and gives candidate control over completion
            if assessment_completed:
                print(f"[CANDIDATE] Assessment completed!")
                print(f"[CANDIDATE] Candidate should now click 'Submit & Confirm' to finalize assessment")
                print(f"[CANDIDATE] Scoring will be triggered when /complete-assessment endpoint is called")
                # DO NOT trigger scoring here - wait for explicit /complete-assessment call

            # Build response
            next_q_response = None
            if next_question:
                # Get total questions in round using COUNT (not loading all rows)
                count_result = await db.execute(
                    select(func.count(AssessmentQuizAns.id))
                    .where(
                        AssessmentQuizAns.attempt_id == attempt.id,
                        AssessmentQuizAns.round_type == next_question.round_type,
                    )
                )
                questions_in_round = count_result.scalar() or 0

                # Calculate overall question number using COUNT of questions
                # that come before this one (cheaper than loading all rows).
                # Must exclude HR — the timed assessment view only shows
                # technical + coding questions, so overall numbering must match.
                pos_result = await db.execute(
                    select(func.count(AssessmentQuizAns.id))
                    .where(
                        AssessmentQuizAns.attempt_id == attempt.id,
                        AssessmentQuizAns.round_type != "hr",
                        or_(
                            AssessmentQuizAns.round_order < next_question.round_order,
                            and_(
                                AssessmentQuizAns.round_order == next_question.round_order,
                                AssessmentQuizAns.question_order < next_question.question_order,
                            ),
                        ),
                    )
                )
                next_overall_question_number = (pos_result.scalar() or 0) + 1

                # Round name mapping
                round_names = {
                    "hr": "HR Round",
                    "technical": "Technical Round",
                    "coding": "Coding Round"
                }
                round_name = round_names.get(next_question.round_type, next_question.round_type.title() + " Round")

                # Build previous_answer from any draft/locked answer already stored
                # for this next question — otherwise forward navigation would wipe
                # the draft the candidate saved earlier.
                next_previous_answer = None
                if (
                    next_question.candidate_answer_text
                    or next_question.candidate_selected_options
                    or next_question.candidate_code_submission
                ):
                    next_previous_answer = PreviousAnswer(
                        text_response=next_question.candidate_answer_text,
                        selected_options=next_question.candidate_selected_options,
                        code_submission=next_question.candidate_code_submission,
                        language=next_question.candidate_code_language,
                        code_input=next_question.candidate_code_input,
                        code_execution_status=next_question.candidate_code_execution_status,
                        code_execution_output=next_question.candidate_code_execution_output,
                        code_execution_error=next_question.candidate_code_execution_error,
                        is_locked=next_question.is_locked or False,
                    )

                next_q_response = QuestionResponse(
                    question_id=str(next_question.id),
                    question_number=next_overall_question_number,
                    total_questions=attempt.total_questions or 0,
                    round_type=next_question.round_type,
                    round_name=round_name,
                    question_type=next_question.question_type,
                    question_text=next_question.question_text,
                    points=next_question.points,
                    time_limit_seconds=next_question.time_limit_seconds,
                    difficulty=next_question.difficulty,
                    options=next_question.options,
                    problem_title=next_question.problem_title,
                    input_format=next_question.input_format,
                    output_format=next_question.output_format,
                    constraints=next_question.constraints,
                    sample_input=next_question.sample_input,
                    sample_output=next_question.sample_output,
                    starter_code=next_question.starter_code,
                    coding_enabled=invitation.assessment.coding_enabled,  # For language filtering
                    coding_languages=invitation.assessment.coding_languages,  # For language filtering
                    tags=next_question.tags or [],
                    round_progress=RoundProgress(
                        current=next_question.question_order,
                        total=questions_in_round,
                        round_type=next_question.round_type,
                    ),
                    previous_answer=next_previous_answer,
                )

            # Calculate progress
            answered_result = await db.execute(
                select(func.count(AssessmentQuizAns.id))
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.status == "answered",
                    AssessmentQuizAns.round_type != "hr",
                )
            )
            answered_count = answered_result.scalar() or 0
            total_questions = attempt.total_questions or 0
            progress_percent = (answered_count / total_questions * 100) if total_questions > 0 else 0

            is_last = assessment_completed or next_question is None

            return AnswerSubmitResponse(
                success=True,
                question_id=str(question.id),
                saved=True,
                time_taken_seconds=answer.time_taken_seconds or 0,
                next_question=next_q_response,
                is_last_question=is_last,
                progress=ProgressInfo(
                    answered=answered_count,
                    total=total_questions,
                    percent=round(progress_percent, 1)
                ),
                message="Answer saved successfully",
                has_next_question=next_question is not None,
                round_completed=round_completed,
                assessment_completed=assessment_completed,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error submitting answer: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def compute_assessment_pass_fail_from_question_scores(
    quiz_answers: List[AssessmentQuizAns],
    question_evaluations: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Determine pass/fail from Technical + Coding questions only.

    Rules:
    - A question passes if score >= 70% (equivalent to 7/10)
    - PASS if >= 70% of Technical + Coding questions pass
      OR average Technical + Coding question score >= 70%
    - HR is excluded entirely from pass/fail logic
    """
    question_map = {str(q.id): q for q in quiz_answers}
    eligible_scores: List[float] = []
    passed_questions = 0

    for q_eval in question_evaluations or []:
        question_id = str(q_eval.get("question_id") or "")
        question = question_map.get(question_id)
        if not question:
            continue

        round_type = (question.round_type or "").lower()
        if round_type not in ("technical", "coding"):
            continue

        max_points = float(question.points or 10)
        raw_score = q_eval.get("score")
        if isinstance(raw_score, (int, float)):
            score_percent = float(raw_score)
        else:
            points_earned = float(q_eval.get("points_earned", 0) or 0)
            score_percent = (points_earned / max_points * 100) if max_points > 0 else 0.0

        is_pass = score_percent >= 70
        q_eval["is_correct"] = is_pass
        eligible_scores.append(score_percent)
        if is_pass:
            passed_questions += 1

    total_questions = len(eligible_scores)
    if total_questions == 0:
        return {
            "passing_threshold": 70.0,
            "total_questions": 0,
            "passed_questions": 0,
            "pass_ratio": 0.0,
            "average_score": 0.0,
            "pass_status": "invalid",
            "invalid": True,
            "review_required": True,
            "review_reason": "No Technical or Coding questions were available for scoring.",
        }

    pass_ratio = (passed_questions / total_questions * 100) if total_questions > 0 else 0.0
    average_score = (sum(eligible_scores) / total_questions) if total_questions > 0 else 0.0
    pass_status = "passed" if (pass_ratio >= 70 or average_score >= 70) else "failed"

    return {
        "passing_threshold": 70.0,
        "total_questions": total_questions,
        "passed_questions": passed_questions,
        "pass_ratio": round(pass_ratio, 2),
        "average_score": round(average_score, 2),
        "pass_status": pass_status,
        "invalid": False,
        "review_required": False,
        "review_reason": None,
    }


def normalize_round_scores_from_actual_data(
    assessment: Assessment,
    quiz_answers: List[AssessmentQuizAns],
    question_evaluations: List[Dict[str, Any]],
    existing_round_scores: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Build complete per-round aggregates from actual scored question data.

    This keeps stored result summaries consistent without recalculating the final
    overall result or pass/fail outcome.
    """
    eval_map = {
        str(q_eval.get("question_id")): q_eval
        for q_eval in (question_evaluations or [])
        if q_eval.get("question_id")
    }
    existing_map = {
        str(item.get("round_type")): item
        for item in (existing_round_scores or [])
        if isinstance(item, dict) and item.get("round_type")
    }

    normalized: List[Dict[str, Any]] = []

    if "hr" in existing_map:
        hr_item = dict(existing_map["hr"])
        hr_item.setdefault("round_type", "hr")
        hr_item.setdefault("questions_total", 0)
        hr_item.setdefault("questions_correct", 0)
        hr_item.setdefault("raw_score", 0.0)
        hr_item.setdefault("weighted_score", 0.0)
        hr_item.setdefault("weightage_percent", float(getattr(assessment, "hr_percentage", 0) or 0))
        normalized.append(hr_item)

    for round_type, default_weightage in (
        ("technical", float(getattr(assessment, "technical_percentage", 0) or 0)),
        ("coding", float(getattr(assessment, "coding_percentage", 0) or 0)),
    ):
        round_questions = [
            q for q in (quiz_answers or [])
            if (q.round_type or "").lower() == round_type
        ]
        if not round_questions:
            continue

        total_points = 0.0
        earned_points = 0.0
        questions_correct = 0

        for question in round_questions:
            q_eval = eval_map.get(str(question.id), {})
            max_points = float(question.points or 10)
            total_points += max_points

            q_points_earned = q_eval.get("points_earned")
            if q_points_earned is None and question.points_earned is not None:
                q_points_earned = float(question.points_earned)
            if q_points_earned is None:
                raw_score = q_eval.get("score")
                if isinstance(raw_score, (int, float)):
                    raw_score = float(raw_score)
                    q_points_earned = raw_score if raw_score <= max_points else (raw_score / 100.0) * max_points
                else:
                    q_points_earned = 0.0

            q_points_earned = max(0.0, min(float(q_points_earned), max_points))
            earned_points += q_points_earned

            q_is_correct = q_eval.get("is_correct")
            if q_is_correct is None:
                q_is_correct = ((q_points_earned / max_points) * 100.0) >= 70 if max_points > 0 else False
            if bool(q_is_correct):
                questions_correct += 1

        raw_score = round((earned_points / total_points * 100.0), 2) if total_points > 0 else 0.0
        stored_round = existing_map.get(round_type, {})
        weightage_percent = float(stored_round.get("weightage_percent", default_weightage) or default_weightage or 0.0)

        normalized.append({
            "round_type": round_type,
            "questions_total": len(round_questions),
            "questions_correct": questions_correct,
            "raw_score": raw_score,
            "weighted_score": round((raw_score * weightage_percent) / 100.0, 2),
            "weightage_percent": weightage_percent,
        })

    return normalized


async def run_background_scoring(
    attempt_id: UUID,
    invitation_id: UUID,
    assessment_id: UUID,
    tenant_db_name: str,
    tenant_schema: Optional[str],
    tenant_host: Optional[str],
    tenant_port: Optional[int],
    isolation_type: str,
    task_retry: int = 0,
    max_task_retries: int = 3,  # More retries for accurate, complete evaluation
):
    """
    Background task to run scoring agent and save results.
    This runs independently of the HTTP request with its own database session.

    PRIORITY: Accurate evaluation over speed.
    - Agent level: 5 attempts per task attempt
    - Task level: 4 attempts (3 retries)
    - Will take time but ensures accurate, complete scoring
    - NO fallback/partial scoring - only accurate AI evaluation
    """
    import traceback

    print(f"[BACKGROUND_SCORING] Starting background scoring for attempt {attempt_id} (task attempt {task_retry + 1}/{max_task_retries + 1})")

    try:
        # ── PHASE 1: Read all data then release the connection ──────────────
        # We close the DB session BEFORE running AI scoring (which can take 50+ seconds)
        # to prevent "connection is closed" errors from idle connection timeouts.
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            tenant_port,
            isolation_type,
        ) as db:
            # Get attempt with invitation eagerly loaded
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .options(joinedload(AssessmentAttempt.invitation))
                .where(AssessmentAttempt.id == attempt_id)
            )
            attempt = attempt_result.unique().scalar_one_or_none()

            if not attempt:
                print(f"[BACKGROUND_SCORING] Attempt {attempt_id} not found")
                return

            # Get all questions with answers for this attempt
            questions_result = await db.execute(
                select(AssessmentQuizAns)
                .where(AssessmentQuizAns.attempt_id == attempt_id)
                .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
            )
            quiz_answers = questions_result.scalars().all()

            if not quiz_answers:
                print(f"[BACKGROUND_SCORING] No quiz answers found for attempt {attempt_id}")
                return

            # Get assessment for config (eagerly load JD for scoring)
            assessment_result = await db.execute(
                select(Assessment)
                .options(joinedload(Assessment.job_description))
                .where(Assessment.id == assessment_id)
            )
            assessment = assessment_result.unique().scalar_one_or_none()

            if not assessment:
                print(f"[BACKGROUND_SCORING] Assessment {assessment_id} not found")
                return

            tenant_id_for_scoring = str(attempt.invitation.tenant_id)
            needs_coding_eval_sync = any(
                q.question_type == "coding"
                and q.candidate_code_submission
                and q.candidate_code_language
                and q.test_cases
                and not (
                    isinstance(q.candidate_test_results, dict)
                    and isinstance(q.candidate_test_results.get("details"), list)
                    and len(q.candidate_test_results.get("details")) > 0
                )
                for q in quiz_answers
            )

        if needs_coding_eval_sync:
            sync_db_manager = TenantDatabaseManager()
            await ensure_coding_test_results_for_scoring(
                sync_db_manager,
                attempt_id,
                quiz_answers,
                tenant_context=(tenant_db_name, tenant_schema, tenant_host, tenant_port, isolation_type),
            )

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                tenant_db_name,
                tenant_schema,
                tenant_host,
                tenant_port,
                isolation_type,
            ) as db:
                attempt_result = await db.execute(
                    select(AssessmentAttempt)
                    .options(joinedload(AssessmentAttempt.invitation))
                    .where(AssessmentAttempt.id == attempt_id)
                )
                attempt = attempt_result.unique().scalar_one_or_none()

                questions_result = await db.execute(
                    select(AssessmentQuizAns)
                    .where(AssessmentQuizAns.attempt_id == attempt_id)
                    .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
                )
                quiz_answers = questions_result.scalars().all()

                assessment_result = await db.execute(
                    select(Assessment)
                    .options(joinedload(Assessment.job_description))
                    .where(Assessment.id == assessment_id)
                )
                assessment = assessment_result.unique().scalar_one_or_none()

                missing_coding_results = [
                    str(q.id)
                    for q in quiz_answers
                    if q.question_type == "coding"
                    and q.candidate_code_submission
                    and q.candidate_code_language
                    and q.test_cases
                    and not (
                        isinstance(q.candidate_test_results, dict)
                        and isinstance(q.candidate_test_results.get("details"), list)
                        and len(q.candidate_test_results.get("details")) > 0
                    )
                ]
                if missing_coding_results:
                    raise RuntimeError(
                        "Coding testcase evaluation results are still missing after sync "
                        f"for questions: {', '.join(missing_coding_results)}"
                    )

        # Build inputs for scoring agent — capture everything needed before closing session
        scoring_input = build_scoring_input(attempt, quiz_answers)
        assessment_config = build_assessment_config_for_scoring(assessment)
        attempt_invitation_tenant_id = tenant_id_for_scoring

        # ── DB session closed — now run AI scoring (no open connection held) ─
        print(f"[BACKGROUND_SCORING] Calling scoring agent for {len(quiz_answers)} questions...")

        MAX_SCORING_RETRIES = 5
        RETRY_DELAY_SECONDS = 10

        scoring_result = None
        last_error = None

        for retry_attempt in range(1, MAX_SCORING_RETRIES + 1):
            try:
                print(f"[BACKGROUND_SCORING] Scoring agent attempt {retry_attempt}/{MAX_SCORING_RETRIES}...")
                scoring_agent = ScoringAgent()
                scoring_result = await scoring_agent.evaluate_assessment(
                    assessment_config, scoring_input
                )

                if scoring_result and isinstance(scoring_result.get("overall_score"), (int, float)):
                    print(f"[BACKGROUND_SCORING] Scoring agent succeeded on attempt {retry_attempt}")
                    break
                else:
                    raise ValueError(f"Invalid scoring result: {scoring_result}")

            except Exception as scoring_error:
                last_error = scoring_error
                print(f"[BACKGROUND_SCORING] Attempt {retry_attempt} failed: {scoring_error}")

                if retry_attempt < MAX_SCORING_RETRIES:
                    print(f"[BACKGROUND_SCORING] Retrying in {RETRY_DELAY_SECONDS} seconds...")
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                else:
                    print(f"[BACKGROUND_SCORING] All {MAX_SCORING_RETRIES} agent attempts failed. Raising error.")
                    raise last_error

        print(f"[BACKGROUND_SCORING] Scoring complete: {scoring_result.get('overall_score', 'N/A')}%")

        deterministic_pass_fail = compute_assessment_pass_fail_from_question_scores(
            quiz_answers,
            scoring_result.get("question_evaluations", []),
        )
        scoring_result["round_scores"] = normalize_round_scores_from_actual_data(
            assessment,
            quiz_answers,
            scoring_result.get("question_evaluations", []),
            scoring_result.get("round_scores", []),
        )
        scoring_result["overall_score"] = deterministic_pass_fail["average_score"]
        scoring_result["pass_status"] = deterministic_pass_fail["pass_status"]
        scoring_result["passing_threshold"] = deterministic_pass_fail["passing_threshold"]
        scoring_result["pass_rule_summary"] = {
            "rule_a_pass_ratio_percent": deterministic_pass_fail["pass_ratio"],
            "rule_a_required_percent": 70.0,
            "rule_a_passed_questions": deterministic_pass_fail["passed_questions"],
            "rule_a_total_questions": deterministic_pass_fail["total_questions"],
            "rule_b_average_score_percent": deterministic_pass_fail["average_score"],
            "rule_b_required_percent": 70.0,
        }
        if deterministic_pass_fail.get("invalid"):
            scoring_result["candidate_insights"] = {
                "summary": "Assessment marked invalid because no Technical or Coding questions were available for scoring.",
                "strengths": [],
                "improvement_areas": [],
                "review_required": True,
            }
            scoring_result["hiring_recommendation"] = "pending_review"
            scoring_result["recommendation_reason"] = deterministic_pass_fail.get("review_reason")
            print(
                f"[BACKGROUND_SCORING] Final deterministic pass/fail: "
                f"ratio={deterministic_pass_fail['pass_ratio']}%, "
                f"avg={deterministic_pass_fail['average_score']}%, "
                f"status={deterministic_pass_fail['pass_status']}"
        )

        # ── PHASE 2: Fresh session to write results ──────────────────────────
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            tenant_port,
            isolation_type,
        ) as db:
            # Check if result already exists for this attempt
            existing_result = await db.execute(
                select(AssessmentResult).where(AssessmentResult.attempt_id == attempt.id)
            )
            existing_result = existing_result.scalar_one_or_none()

            # Prepare round scores data
            hr_score = None
            hr_weightage = None
            hr_questions_total = None
            hr_questions_correct = None
            technical_score = None
            technical_weightage = None
            technical_questions_total = None
            technical_questions_correct = None
            coding_score = None
            coding_weightage = None
            coding_questions_total = None
            coding_tests_passed = None

            for round_score in scoring_result.get("round_scores", []):
                if round_score.get("round_type") == "hr":
                    hr_score = round_score.get("raw_score")
                    hr_weightage = round_score.get("weightage_percent")
                    hr_questions_total = round_score.get("questions_total")
                    hr_questions_correct = round_score.get("questions_correct")
                elif round_score.get("round_type") == "technical":
                    technical_score = round_score.get("raw_score")
                    technical_weightage = round_score.get("weightage_percent")
                    technical_questions_total = round_score.get("questions_total")
                    technical_questions_correct = round_score.get("questions_correct")
                elif round_score.get("round_type") == "coding":
                    coding_score = round_score.get("raw_score")
                    coding_weightage = round_score.get("weightage_percent")
                    coding_questions_total = round_score.get("questions_total")
                    coding_tests_passed = round_score.get("questions_correct")

            if existing_result:
                # Update existing result
                print(f"[BACKGROUND_SCORING] Updating existing result for attempt {attempt.id}")
                existing_result.overall_score = scoring_result.get("overall_score", 0)
                existing_result.pass_status = scoring_result.get("pass_status", "failed")
                existing_result.passing_threshold = scoring_result.get("passing_threshold", 70)
                existing_result.round_scores = scoring_result.get("round_scores", [])
                existing_result.candidate_insights = scoring_result.get("candidate_insights")
                existing_result.skill_assessment = scoring_result.get("candidate_insights", {}).get("skill_assessment")
                existing_result.hiring_recommendation = scoring_result.get("hiring_recommendation")
                existing_result.recommendation_reason = scoring_result.get("recommendation_reason")
                existing_result.summary = scoring_result.get("candidate_insights", {}).get("summary")
                existing_result.total_time_taken_seconds = scoring_result.get("time_analysis", {}).get("total_time_taken_seconds")
                existing_result.average_time_per_question = scoring_result.get("time_analysis", {}).get("average_time_per_question")
                existing_result.time_management_rating = scoring_result.get("time_analysis", {}).get("time_management_rating")
                existing_result.hr_score = hr_score
                existing_result.hr_weightage = hr_weightage
                existing_result.hr_questions_total = hr_questions_total
                existing_result.hr_questions_correct = hr_questions_correct
                existing_result.technical_score = technical_score
                existing_result.technical_weightage = technical_weightage
                existing_result.technical_questions_total = technical_questions_total
                existing_result.technical_questions_correct = technical_questions_correct
                existing_result.coding_score = coding_score
                existing_result.coding_weightage = coding_weightage
                existing_result.coding_questions_total = coding_questions_total
                existing_result.coding_tests_passed = coding_tests_passed
            else:
                # Create new result
                print(f"[BACKGROUND_SCORING] Creating new result for attempt {attempt.id}")

                # Use INSERT statement with ON CONFLICT to handle race conditions
                # This prevents duplicate key errors if multiple scoring processes run
                from sqlalchemy.dialects.postgresql import insert
                from app.models.assessment import AssessmentResult as AssessmentResultModel

                insert_stmt = insert(AssessmentResultModel).values(
                    attempt_id=attempt.id,
                    overall_score=scoring_result.get("overall_score", 0),
                    pass_status=scoring_result.get("pass_status", "failed"),
                    passing_threshold=scoring_result.get("passing_threshold", 70),
                    round_scores=scoring_result.get("round_scores", []),
                    candidate_insights=scoring_result.get("candidate_insights"),
                    skill_assessment=scoring_result.get("candidate_insights", {}).get("skill_assessment"),
                    hiring_recommendation=scoring_result.get("hiring_recommendation"),
                    recommendation_reason=scoring_result.get("recommendation_reason"),
                    summary=scoring_result.get("candidate_insights", {}).get("summary"),
                    total_time_taken_seconds=scoring_result.get("time_analysis", {}).get("total_time_taken_seconds"),
                    average_time_per_question=scoring_result.get("time_analysis", {}).get("average_time_per_question"),
                    time_management_rating=scoring_result.get("time_analysis", {}).get("time_management_rating"),
                    hr_score=hr_score,
                    hr_weightage=hr_weightage,
                    hr_questions_total=hr_questions_total,
                    hr_questions_correct=hr_questions_correct,
                    technical_score=technical_score,
                    technical_weightage=technical_weightage,
                    technical_questions_total=technical_questions_total,
                    technical_questions_correct=technical_questions_correct,
                    coding_score=coding_score,
                    coding_weightage=coding_weightage,
                    coding_questions_total=coding_questions_total,
                    coding_tests_passed=coding_tests_passed,
                ).on_conflict_do_update(
                    index_elements=['attempt_id'],
                    set_={
                        'overall_score': scoring_result.get("overall_score", 0),
                        'pass_status': scoring_result.get("pass_status", "failed"),
                        'passing_threshold': scoring_result.get("passing_threshold", 70),
                        'round_scores': scoring_result.get("round_scores", []),
                        'candidate_insights': scoring_result.get("candidate_insights"),
                        'skill_assessment': scoring_result.get("candidate_insights", {}).get("skill_assessment"),
                        'hiring_recommendation': scoring_result.get("hiring_recommendation"),
                        'recommendation_reason': scoring_result.get("recommendation_reason"),
                        'summary': scoring_result.get("candidate_insights", {}).get("summary"),
                        'hr_score': hr_score,
                        'hr_weightage': hr_weightage,
                        'hr_questions_total': hr_questions_total,
                        'hr_questions_correct': hr_questions_correct,
                        'technical_score': technical_score,
                        'technical_weightage': technical_weightage,
                        'technical_questions_total': technical_questions_total,
                        'technical_questions_correct': technical_questions_correct,
                        'coding_score': coding_score,
                        'coding_weightage': coding_weightage,
                        'coding_questions_total': coding_questions_total,
                        'coding_tests_passed': coding_tests_passed,
                    }
                )
                await db.execute(insert_stmt)
                print(f"[BACKGROUND_SCORING] Result inserted/updated with ON CONFLICT handling")

            # Update individual question scores
            for q_eval in scoring_result.get("question_evaluations", []):
                # Handle feedback - could be string or object
                feedback_data = q_eval.get("feedback", "")
                if isinstance(feedback_data, dict):
                    # Store full feedback as JSON string to preserve all components
                    # (summary, correct_answer, strengths, improvements, penalties_applied)
                    import json
                    feedback_text = json.dumps(feedback_data)
                    strengths = feedback_data.get("strengths", [])
                    improvements = feedback_data.get("improvements", [])
                else:
                    feedback_text = str(feedback_data) if feedback_data else ""
                    strengths = q_eval.get("strengths", [])
                    improvements = q_eval.get("improvements", q_eval.get("areas_for_improvement", []))

                # Get question_id and handle both UUID string and prefixed formats
                question_id_str = q_eval.get("question_id", "")
                # Remove any prefix like "q" from "q1", "q2" etc if present
                if question_id_str.startswith("q") and not "-" in question_id_str:
                    # This is a prefixed ID like "q1", need to match by index
                    print(f"[BACKGROUND_SCORING] Warning: question_id '{question_id_str}' is not a UUID")
                    continue

                try:
                    from uuid import UUID as UUIDType
                    question_uuid = UUIDType(question_id_str) if isinstance(question_id_str, str) else question_id_str
                except (ValueError, TypeError):
                    print(f"[BACKGROUND_SCORING] Warning: Invalid question_id format: {question_id_str}")
                    continue

                # Find the question to get its points value
                matching_q = next((q for q in quiz_answers if str(q.id) == str(question_uuid)), None)
                q_points = float(matching_q.points if matching_q and matching_q.points else 10)

                # AI may return score as 0-100 (%) or 0-10 (raw points). Normalize to 0-100.
                raw_score = float(q_eval.get("score", 0) or 0)
                if raw_score <= q_points and q_points > 0:
                    # AI returned raw points (e.g. 10 meaning 10/10), convert to percentage
                    score_percent = (raw_score / q_points) * 100
                else:
                    score_percent = raw_score  # already 0-100

                # Check for garbage/non-answers that should get 0 score
                if matching_q:
                    answer_text = (matching_q.candidate_answer_text or "").strip().lower()
                    garbage_answers = [
                        "no idea", "don't know", "dont know", "i don't know", "i dont know",
                        "idk", "no clue", "not sure", "n/a", "na", "none", "nothing",
                        "skip", "skipped", "pass", "no answer", "no response", "?", "..."
                    ]
                    # Force 0 score for garbage answers (text questions only)
                    q_type = (matching_q.question_type or "").lower()
                    if q_type in ("behavioral", "situational", "text") and (
                        len(answer_text) < 10 or  # Very short answers
                        answer_text in garbage_answers or
                        any(answer_text.startswith(g) for g in garbage_answers)
                    ):
                        score_percent = 0
                        print(f"[BACKGROUND_SCORING] Detected garbage answer, forcing score to 0: '{answer_text[:50]}'")

                # Use AI's points_earned directly if provided and valid, else derive from score_percent
                ai_points_earned = q_eval.get("points_earned")
                if ai_points_earned is not None:
                    points_earned = round(min(float(ai_points_earned), q_points))
                else:
                    points_earned = round((score_percent / 100) * q_points)

                round_type = (matching_q.round_type or "").lower() if matching_q else ""
                if round_type in ("technical", "coding"):
                    is_correct = score_percent >= 70
                else:
                    is_correct = False

                await db.execute(
                    update(AssessmentQuizAns)
                    .where(AssessmentQuizAns.id == question_uuid)
                    .values(
                        score=score_percent,
                        points_earned=points_earned,
                        is_correct=is_correct,
                        feedback=feedback_text,
                        strengths=strengths,
                        improvements=improvements,
                        scored_at=tz_now(),
                        status="scored",
                    )
                )
                print(f"[BACKGROUND_SCORING] Updated question {question_uuid}: score={score_percent}%")

            # Update attempt with final scores using explicit update() for reliable commit
            # Direct object modification may not track properly in async sessions
            pass_status = scoring_result.get("pass_status", "failed")
            is_passed = True if pass_status == "passed" else (False if pass_status == "failed" else None)

            await db.execute(
                update(AssessmentAttempt)
                .where(AssessmentAttempt.id == attempt_id)
                .values(
                    overall_score=scoring_result.get("overall_score", 0),
                    passed=is_passed,
                    ai_evaluation=scoring_result,
                )
            )
            print(f"[BACKGROUND_SCORING] Updated attempt: overall_score={scoring_result.get('overall_score', 0)}%, passed={is_passed}")

            await db.commit()
            print(f"[BACKGROUND_SCORING] [OK] Scoring results stored for attempt {attempt_id}")

            # Generate AI-powered candidate insights (Tech & Coding only)
            try:
                from app.agents.candidate_insights_agent import CandidateInsightsAgent
                from app.config import settings

                if settings.OPENAI_API_KEY:
                    print(f"[BACKGROUND_INSIGHTS] Generating AI-powered candidate insights...")

                    # Get the result ID
                    result_query = await db.execute(
                        select(AssessmentResult).where(AssessmentResult.attempt_id == attempt_id)
                    )
                    result = result_query.scalar_one_or_none()

                    if result:
                        insights_agent = CandidateInsightsAgent(openai_api_key=settings.OPENAI_API_KEY)
                        insights_agent.tenant_id = attempt_invitation_tenant_id
                        insights = await insights_agent.generate_insights(
                            db=db,
                            attempt_id=str(attempt_id),
                            result_id=str(result.id)
                        )
                        print(f"[BACKGROUND_INSIGHTS] AI insights generated successfully")
                    else:
                        print(f"[BACKGROUND_INSIGHTS] Warning: Could not find result to attach insights")
                else:
                    print(f"[BACKGROUND_INSIGHTS] Skipping - OpenAI API key not configured")
            except Exception as insights_error:
                print(f"[BACKGROUND_INSIGHTS] Error generating insights: {insights_error}")
                # Don't fail the entire process if insights generation fails

    except Exception as scoring_error:
        print(f"[BACKGROUND_SCORING] [ERROR] Scoring failed: {scoring_error}")
        traceback.print_exc()

        # Retry the entire task if we haven't exceeded max retries
        if task_retry < max_task_retries:
            wait_time = (task_retry + 1) * 30  # Progressive backoff: 30s, 60s, 90s, 120s
            print(f"[BACKGROUND_SCORING] Will retry in {wait_time} seconds (attempt {task_retry + 2}/{max_task_retries + 1})")
            await asyncio.sleep(wait_time)

            # Retry the entire scoring task
            await run_background_scoring(
                attempt_id=attempt_id,
                invitation_id=invitation_id,
                assessment_id=assessment_id,
                tenant_db_name=tenant_db_name,
                tenant_schema=tenant_schema,
                tenant_host=tenant_host,
                tenant_port=tenant_port,
                isolation_type=isolation_type,
                task_retry=task_retry + 1,
                max_task_retries=max_task_retries,
            )
        else:
            # All retries exhausted - mark for MANUAL REVIEW (not fake scores)
            # This does NOT create fake scores - it flags the submission for human review
            print(f"[BACKGROUND_SCORING] [CRITICAL] All {max_task_retries + 1} scoring attempts failed for attempt {attempt_id}")
            print(f"[BACKGROUND_SCORING] Error: {scoring_error}")
            print(f"[BACKGROUND_SCORING] Marking submission for MANUAL REVIEW (no automated scores assigned)...")

            # Create a fallback result so the candidate can see something instead of waiting forever
            try:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    tenant_db_name,
                    tenant_schema,
                    tenant_host,
                    tenant_port,
                    isolation_type,
                ) as db:
                    # Check if result already exists
                    existing_result = await db.execute(
                        select(AssessmentResult).where(AssessmentResult.attempt_id == attempt_id)
                    )
                    if existing_result.scalar_one_or_none():
                        print(f"[BACKGROUND_SCORING] Result already exists for attempt {attempt_id}, skipping fallback")
                        return

                    # Create MANUAL REVIEW marker - NOT fake scores
                    # This flags the submission for human evaluation
                    error_result = AssessmentResult(
                        attempt_id=attempt_id,
                        overall_score=None,  # NULL - no automated score assigned
                        pass_status="error",  # Requires human review; column max length is 10
                        passing_threshold=70,
                        round_scores=[],
                        candidate_insights={
                            "summary": "Automated evaluation could not be completed. This submission requires manual review by a recruiter.",
                            "strengths": [],
                            "improvement_areas": [],
                            "status": "manual_review_required",
                            "error_details": str(scoring_error)[:500],
                        },
                        hiring_recommendation="pending_review",
                        recommendation_reason="Automated scoring could not complete after multiple attempts. Human review is required to evaluate this candidate's submission accurately.",
                        summary="Requires manual review - automated scoring unavailable",
                    )
                    db.add(error_result)

                    # Update attempt - DO NOT set passed=True/False, leave as None for manual review
                    await db.execute(
                        update(AssessmentAttempt)
                        .where(AssessmentAttempt.id == attempt_id)
                        .values(
                            overall_score=None,  # No automated score
                            passed=None,  # Requires manual determination
                            ai_evaluation={"status": "manual_review_required", "error": str(scoring_error)[:500]},
                        )
                    )

                    await db.commit()
                    print(f"[BACKGROUND_SCORING] Created fallback error result for attempt {attempt_id}")

                    # Log scoring failure to audit trail
                    try:
                        assessment_for_audit = await db.execute(
                            select(Assessment).where(Assessment.id == assessment_id)
                        )
                        assessment_obj = assessment_for_audit.scalar_one_or_none()
                        if assessment_obj:
                            await log_audit(
                                db=db,
                                tenant_id=assessment_obj.tenant_id,
                                user_id=assessment_obj.created_by,
                                action=AuditAction.SCORING_FAILED,
                                entity_type="assessment_attempt",
                                entity_id=attempt_id,
                                details={
                                    "status": "failed",
                                    "assessment_id": str(assessment_id),
                                    "attempt_id": str(attempt_id),
                                    "error": str(scoring_error)[:500],
                                    "retries_exhausted": max_task_retries,
                                    "scoring_status": "manual_review_required",
                                },
                                auto_commit=True,
                                actor_role="system",
                            )
                    except Exception as audit_err:
                        print(f"[BACKGROUND_SCORING] Failed to log scoring failure to audit: {audit_err}")

            except Exception as fallback_error:
                print(f"[BACKGROUND_SCORING] Failed to create fallback result: {fallback_error}")


# NOTE: Time-based auto-deduction removed - 1 AS unit deducted upfront when assessment starts


@router.post("/assessment/{token}/exit", response_model=ExitAssessmentResponse)
async def exit_assessment(
    token: str,
    request: Request,
    exit_reason: Optional[str] = None,
    termination_code: Optional[str] = None,
    _: None = Depends(block_authenticated_admin_recruiter)
):
    """
    Track when candidate exits/abandons the assessment before completion.
    Records exit time and logs audit trail.

    This endpoint should be called when:
    - Candidate voluntarily closes the assessment tab
    - Candidate navigates away
    - Connection is lost (via beforeunload event)
    - Session times out
    - A system failure occurs

    termination_code: one of the Section 6 billing codes:
      TENANT_* (browser closed, network disconnect, manual termination, session timeout,
                device failure) → charge 1 AS unit, no refund
      SYSTEM_* (server error, database failure, queue failure, provider API error,
                evaluation failure, unexpected exception) → 0 units / immediate refund

    AS-20: This endpoint is for candidates only.
    """
    from app.models.assessment import (
        AssessmentInvitation, AssessmentAttempt, InvitationStatus,
        TerminationCode, TENANT_SIDE_CODES, SYSTEM_SIDE_CODES,
    )
    from app.services.audit import log_audit
    from app.models.audit import AuditAction
    from datetime import datetime

    # Validate termination_code if provided
    parsed_code: Optional[TerminationCode] = None
    if termination_code:
        try:
            parsed_code = TerminationCode(termination_code.upper())
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid termination_code '{termination_code}'. "
                       f"Valid codes: {[c.value for c in TerminationCode]}"
            )

    is_tenant_side = parsed_code in TENANT_SIDE_CODES if parsed_code else None
    is_system_side = parsed_code in SYSTEM_SIDE_CODES if parsed_code else None

    async with get_tenant_db_context_manager() as db:
        # Get invitation
        result = await db.execute(
            select(AssessmentInvitation)
            .options(
                joinedload(AssessmentInvitation.assessment),
                joinedload(AssessmentInvitation.attempts)
            )
            .filter(AssessmentInvitation.invitation_token == UUID(token))
        )
        invitation = result.scalar_one_or_none()

        if not invitation:
            raise HTTPException(status_code=404, detail="Invalid invitation")

        # Get the active attempt
        attempt = None
        if invitation.attempts:
            for att in sorted(invitation.attempts, key=lambda x: x.created_at, reverse=True):
                if att.started_at and not att.completed_at:
                    attempt = att
                    break

        if not attempt:
            return ExitAssessmentResponse(
                success=True,
                message="No active assessment session to exit",
                already_completed=invitation.status == InvitationStatus.COMPLETED
            )

        if attempt.completed_at:
            return ExitAssessmentResponse(
                success=True,
                message="Assessment already completed",
                already_completed=True
            )

        # Record exit time
        if not attempt.exited_at:
            attempt.exited_at = tz_now()
            if attempt.started_at:
                attempt.time_spent_seconds = _get_effective_elapsed_seconds(
                    attempt,
                    now=attempt.exited_at,
                )

        # Record termination code & side on the attempt row
        if parsed_code:
            attempt.termination_code = parsed_code.value
            attempt.termination_side = "tenant" if is_tenant_side else "system"

        # Update invitation status
        if invitation.status == InvitationStatus.STARTED:
            if is_system_side:
                invitation.status = InvitationStatus.FAILED
            else:
                invitation.status = InvitationStatus.ABANDONED

        await db.commit()

    # -------------------------------------------------------------------------
    # BILLING LOGIC (Section 6)
    # -------------------------------------------------------------------------
    # NOTE: 1 AS unit already deducted when assessment started
    # No additional charge or refund needed
    # -------------------------------------------------------------------------
    billing_action = "none"

    # Unit already consumed at start - no action needed for interruptions
    print(f"[UNIT-TRACKING] Assessment interrupted ({parsed_code.value}) - unit already consumed at start")

    # -------------------------------------------------------------------------
    # Audit log
    # -------------------------------------------------------------------------
    async with get_tenant_db_context_manager() as db_audit:
        exit_details = {
            "status": "abandoned",
            "assessment_id": str(invitation.assessment_id),
            "assessment_title": invitation.assessment.title if invitation.assessment else "Unknown",
            "candidate_email": mask_email(invitation.candidate_email or ''),  # GDPR: Masked
            "candidate_name": mask_candidate_name(invitation.candidate_name or ''),  # GDPR: Masked
            "time_spent_seconds": attempt.time_spent_seconds,
            "current_question": attempt.current_question_index or 0,
            "total_questions": attempt.total_questions or 0,
            "exit_reason": exit_reason or "Candidate exited assessment",
            "termination_code": parsed_code.value if parsed_code else None,
            "termination_side": attempt.termination_side,
            "billing_action": billing_action,
        }
        try:
            _exit_time = tz_now()
            _exit_duration = attempt.time_spent_seconds or (
                int((_exit_time - attempt.started_at).total_seconds()) if attempt.started_at else None
            )
            await log_audit(
                db=db_audit,
                tenant_id=invitation.tenant_id,
                user_id=None,
                action=AuditAction.ASSESSMENT_EXIT,
                entity_type="assessment_attempt",
                entity_id=attempt.id,
                details=exit_details,
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                auto_commit=True,
                actor_role="candidate",
                session_start_time=attempt.started_at,
                session_end_time=_exit_time,
                interruption_time=_exit_time,
                total_session_duration=_exit_duration,
                candidate_id=invitation.candidate_id,
            )
        except Exception as audit_err:
            print(f"[BILLING] Audit log failed: {audit_err}")
        # Log to consumption logs as ABANDONED
        try:
            from app.middleware.unit_validation import log_abandoned_action
            await log_abandoned_action(
                db=db_audit, tenant_id=invitation.tenant_id, user_id=None,
                unit_type="AS", entity_type="assessment_attempt",
                entity_id=attempt.id,
                reason=exit_reason or "Candidate exited assessment",
                candidate_id=getattr(invitation, 'candidate_id', None),
            )
        except Exception:
            pass

    return ExitAssessmentResponse(
        success=True,
        message="Assessment exit recorded",
        exited_at=attempt.exited_at,
        time_spent_seconds=attempt.time_spent_seconds,
    )


@router.post("/assessment/{token}/complete")
async def complete_assessment(token: str, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Complete the assessment and trigger background scoring.
    Returns immediately; scoring happens asynchronously.
    AS-20: This endpoint is for candidates only.

    NOTE: 1 AS unit was already deducted when the candidate started the assessment.
    No unit deduction happens here.
    """
    print(f"[CANDIDATE] ========== COMPLETE_ASSESSMENT CALLED for token: {token} ==========")
    print(f"[CANDIDATE] Unit already consumed at start — no deduction at completion")
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt (get the latest one if multiple exist, eagerly load invitation for scoring)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .options(joinedload(AssessmentAttempt.invitation))
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.unique().scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=400, detail="No attempt found")

            # Load assessment to get duration_minutes for time-based unit calculation
            from app.models.assessment import Assessment
            assessment_result = await db.execute(
                select(Assessment).where(Assessment.id == invitation.assessment_id)
            )
            assessment = assessment_result.scalar_one_or_none()
            _raw_duration = assessment.duration_minutes if assessment else None
            duration_minutes = int(_raw_duration) if _raw_duration and int(_raw_duration) > 0 else 30  # Always a valid positive int

            # ── STEP 1: Commit completion status IMMEDIATELY ──────────────────────
            # This is the most critical write. We do it FIRST, in its own commit,
            # before any secondary queries (counting, unit deduction, etc.) that
            # could abort the transaction and prevent the status from being saved.
            now = tz_now()
            attempt.completed_at = now
            if attempt.started_at:
                attempt.time_spent_seconds = _get_effective_elapsed_seconds(attempt, now=now)
                print(f"[UNIT-TRACKING] Time calculation:")
                print(f"  - Started at: {attempt.started_at}")
                print(f"  - Completed at: {now}")
                print(f"  - Time spent: {attempt.time_spent_seconds} seconds ({attempt.time_spent_seconds / 60:.1f} minutes)")
                print(f"  - Assessment duration: {duration_minutes} minutes ({duration_minutes * 60} seconds)")
            else:
                print(f"[UNIT-TRACKING] WARNING: No start time found - cannot calculate time spent")

            invitation.status = InvitationStatus.COMPLETED
            invitation.completed_at = now

            # Commit status NOW — everything else is secondary
            await db.commit()
            print(f"[CANDIDATE] ✓ Completion status committed (attempt.completed_at saved)")

            # ── STEP 2: Unit already consumed at assessment start (upfront model) ──
            # No deduction at completion — 1 AS unit was charged when candidate clicked Start.
            print(f"[UNIT] Unit deducted at assessment start — no action at completion")
            invitation.unit_consumed = True
            if not invitation.units_consumed_amount:
                invitation.units_consumed_amount = 1.0
            await db.commit()

            # Start background scoring task
            # The HTTP request returns immediately; scoring runs asynchronously
            print(f"[CANDIDATE] Starting background scoring for attempt {attempt.id}")

            asyncio.create_task(
                run_background_scoring(
                    attempt_id=attempt.id,
                    invitation_id=invitation.id,
                    assessment_id=invitation.assessment_id,
                    tenant_db_name=tenant_db_name,
                    tenant_schema=tenant_schema,
                    tenant_host=tenant_host,
                    tenant_port=int(tenant_port) if tenant_port else None,
                    isolation_type=isolation_type,
                )
            )

            # AS-27: Log audit trail for assessment submission
            # GDPR/DPDP Compliance: Mask candidate PII in audit logs
            try:
                total_units_consumed = float(invitation.units_consumed_amount or 0)
                _completion_time = attempt.completed_at or tz_now()
                _session_start = attempt.started_at
                _session_duration = attempt.time_spent_seconds or (
                    int((_completion_time - _session_start).total_seconds()) if _session_start else None
                )
                await log_audit(
                    db=db,
                    tenant_id=invitation.tenant_id,
                    user_id=None,  # Candidate has no user_id
                    action=AuditAction.ASSESSMENT_COMPLETE,
                    entity_type="assessment_attempt",
                    entity_id=attempt.id,
                    details={
                        "status": "completed",
                        "assessment_id": str(invitation.assessment_id),
                        "assessment_title": assessment.title if assessment else "Unknown",
                        "candidate_email": mask_email(invitation.candidate_email),  # ✅ GDPR: Masked
                        "candidate_name": mask_candidate_name(invitation.candidate_name),  # ✅ GDPR: Masked
                        "assessment_status": "completed",
                        "end_time": _completion_time.isoformat(),
                        "time_spent_seconds": attempt.time_spent_seconds,
                        "completion_percentage": round(completion_percentage, 2),
                        "questions_answered": answered_questions,
                        "total_questions": total_questions,
                        "units_deducted": total_units_consumed,
                        "unit_type": "AS",
                        "scores_captured": False,  # Scoring is async — scores not yet available
                    },
                    ip_address=get_client_ip(request),
                    user_agent=request.headers.get("user-agent"),
                    auto_commit=True,  # Must commit — no further db.commit() in this block
                    actor_role="candidate",
                    session_start_time=_session_start,
                    session_end_time=_completion_time,
                    total_session_duration=_session_duration,
                    candidate_id=invitation.candidate_id,
                )
            except Exception as audit_err:
                print(f"[AUDIT] Failed to log assessment submission: {audit_err}")

            print(f"[CANDIDATE] ========== COMPLETE_ASSESSMENT FINISHED SUCCESSFULLY ==========")
            print(f"[UNIT-TRACKING] Assessment completion flow finished (1 AS unit was deducted at start)")

            return {
                "success": True,
                "message": "Assessment completed successfully. Scoring in progress.",
                "attempt_id": str(attempt.id),
                "completed_at": attempt.completed_at.isoformat(),
                "time_spent_minutes": attempt.time_spent_seconds // 60 if attempt.time_spent_seconds else 0,
                "scoring_complete": False,  # Scoring is async, will be ready later
                "overall_score": None,
                "pass_status": None,
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error completing assessment: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/pause")
async def pause_assessment(
    token: str,
    payload: PauseAssessmentRequest,
    request: Request,
    _: None = Depends(block_authenticated_admin_recruiter),
):
    """
    Explicitly pause an in-progress assessment for client-recoverable failures.
    Used by beforeunload/error recovery/offline handlers to preserve server-authoritative time.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()
            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()
            if not attempt or not attempt.started_at or attempt.completed_at:
                return {"success": True, "paused": False, "reason": "no_active_attempt"}

            if attempt.session_token and payload.session_token and payload.session_token != attempt.session_token:
                raise HTTPException(status_code=403, detail="Session token mismatch")

            pause_time = tz_now()
            _pause_attempt(attempt, pause_time, payload.reason or "client_pause")
            attempt.last_heartbeat = pause_time
            await db.commit()

            return {
                "success": True,
                "paused": True,
                "reason": payload.reason or "client_pause",
                "time_remaining_seconds": _get_time_remaining_seconds(
                    attempt,
                    invitation.assessment.duration_minutes if invitation.assessment else 0,
                    now=pause_time,
                ),
            }
    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error pausing assessment: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/assessment/{token}/result")
async def get_result(token: str, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Get assessment results after completion.
    AS-20: This endpoint is for candidates only.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            if invitation.status != InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment not yet completed")

            # Get attempt (get the latest one if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=400, detail="No attempt found")

            # Get result
            result_query = await db.execute(
                select(AssessmentResult)
                .where(AssessmentResult.attempt_id == attempt.id)
            )
            assessment_result = result_query.scalar_one_or_none()

            if not assessment_result:
                # Results not yet generated - check if scoring is stuck and auto-retry
                # AUTO-RETRY LOGIC: If completed > 5 minutes ago and no result, re-trigger scoring
                AUTO_RETRY_THRESHOLD_SECONDS = 300  # 5 minutes
                MAX_AUTO_RETRIES = 3

                should_auto_retry = False
                time_since_completion = None

                if attempt.completed_at:
                    time_since_completion = (tz_now() - attempt.completed_at).total_seconds()

                    # Check retry count (stored in attempt metadata or default to 0)
                    current_retries = attempt.ai_generation_params.get("scoring_auto_retries", 0) if attempt.ai_generation_params else 0

                    if time_since_completion > AUTO_RETRY_THRESHOLD_SECONDS and current_retries < MAX_AUTO_RETRIES:
                        should_auto_retry = True
                        print(f"[AUTO_RETRY] Scoring stuck for attempt {attempt.id}. Time since completion: {time_since_completion:.0f}s. Retry #{current_retries + 1}")

                if should_auto_retry:
                    # Update retry count
                    if not attempt.ai_generation_params:
                        attempt.ai_generation_params = {}
                    attempt.ai_generation_params["scoring_auto_retries"] = current_retries + 1
                    attempt.ai_generation_params["last_auto_retry_at"] = tz_now().isoformat()
                    await db.commit()

                    # Trigger background scoring
                    print(f"[AUTO_RETRY] Auto-triggering background scoring for attempt {attempt.id}")
                    asyncio.create_task(
                        run_background_scoring(
                            attempt_id=attempt.id,
                            invitation_id=invitation.id,
                            assessment_id=invitation.assessment_id,
                            tenant_db_name=tenant_db_name,
                            tenant_schema=tenant_schema,
                            tenant_host=tenant_host,
                            tenant_port=int(tenant_port) if tenant_port else None,
                            isolation_type=isolation_type,
                        )
                    )

                    # Return normal processing status - retry is silent to frontend
                    return {
                        "status": "processing",
                        "message": "Results are being calculated. Please check back shortly.",
                        "overall_score": None,
                        "candidate_name": None,
                    }

                # Results not yet generated - return explicit null values so frontend can detect
                return {
                    "status": "processing",
                    "message": "Results are being calculated. Please check back shortly.",
                    "overall_score": None,  # Explicit null for frontend detection
                    "candidate_name": None,
                }

            # Get assessment info
            assessment_query = await db.execute(
                select(Assessment)
                .where(Assessment.id == invitation.assessment_id)
            )
            assessment = assessment_query.scalar_one_or_none()

            # Get job description
            jd = None
            if assessment and assessment.jd_id:
                jd_result = await db.execute(
                    select(JobDescription)
                    .where(JobDescription.id == assessment.jd_id)
                )
                jd = jd_result.scalar_one_or_none()

            # Get all questions with evaluations
            questions_result = await db.execute(
                select(AssessmentQuizAns)
                .where(AssessmentQuizAns.attempt_id == attempt.id)
                .order_by(AssessmentQuizAns.round_type, AssessmentQuizAns.question_order)
            )
            questions = questions_result.scalars().all()

            # Build question evaluations
            question_evaluations = []
            question_eval_map: Dict[str, Dict[str, Any]] = {}
            for q in questions:
                # Format correct_answer as list
                correct_ans = None
                if q.correct_answer:
                    correct_ans = q.correct_answer if isinstance(q.correct_answer, list) else [q.correct_answer]

                # Parse feedback JSON to extract all components
                feedback_text = ""
                feedback_summary = ""
                ideal_answer = ""
                strengths = q.strengths or []
                improvements = q.improvements or []
                penalties_applied = []

                if q.feedback:
                    try:
                        import json
                        feedback_data = json.loads(q.feedback) if isinstance(q.feedback, str) and q.feedback.startswith('{') else None
                        if feedback_data and isinstance(feedback_data, dict):
                            feedback_summary = feedback_data.get("summary", "")
                            ideal_answer = feedback_data.get("correct_answer", "")
                            # Use from JSON if not already set from columns
                            if not strengths:
                                strengths = feedback_data.get("strengths", [])
                            if not improvements:
                                improvements = feedback_data.get("improvements", [])
                            penalties_applied = feedback_data.get("penalties_applied", [])
                            # Build readable feedback text
                            feedback_text = feedback_summary
                        else:
                            feedback_text = q.feedback
                            feedback_summary = q.feedback
                    except (json.JSONDecodeError, TypeError):
                        feedback_text = q.feedback or ""
                        feedback_summary = q.feedback or ""

                response_score = float(q.score or 0)
                response_points = float(q.points_earned or 0)
                response_is_correct = q.is_correct or False
                q_type = (q.question_type or "").lower()
                q_points = float(q.points or 10)

                if q_type in ("mcq", "single_choice") and q.candidate_selected_options and q.correct_answer:
                    corrected_is_correct = mcq_single_choice_is_correct(
                        q.candidate_selected_options,
                        q.correct_answer,
                        q.options if isinstance(q.options, list) else None,
                    )
                    if corrected_is_correct:
                        response_score = 100.0
                        response_points = q_points
                        response_is_correct = True

                question_eval_map[str(q.id)] = {
                    "score": response_score,
                    "points_earned": response_points,
                    "is_correct": response_is_correct,
                }

                question_evaluations.append(QuestionEvaluationResponse(
                    question_id=str(q.id),
                    question_text=q.question_text or "",
                    round_type=q.round_type,
                    question_type=q.question_type or "text",
                    score=response_score,
                    points_earned=response_points,
                    points_possible=q_points,
                    is_correct=response_is_correct,
                    feedback=feedback_text,
                    feedback_summary=feedback_summary,
                    ideal_answer=ideal_answer,
                    strengths=strengths,
                    areas_for_improvement=improvements,
                    penalties_applied=penalties_applied,
                    # Candidate's answer
                    candidate_answer_text=q.candidate_answer_text,
                    candidate_selected_options=q.candidate_selected_options,
                    candidate_code_submission=q.candidate_code_submission,
                    candidate_code_input=q.candidate_code_input,
                    candidate_code_execution_status=q.candidate_code_execution_status,
                    candidate_code_execution_output=q.candidate_code_execution_output,
                    candidate_code_execution_error=q.candidate_code_execution_error,
                    candidate_test_results=q.candidate_test_results,
                    # Correct answer and options for MCQ
                    correct_answer=correct_ans,
                    options=q.options,
                    # Expected points for text questions
                    expected_answer_points=q.expected_answer_points,
                ))

            # Build round scores
            round_scores = []
            for round_type in ["hr", "technical", "coding"]:
                round_questions = [q for q in questions if q.round_type == round_type]
                if round_questions:
                    total_points = sum(q.points or 10 for q in round_questions)
                    # Use the response-corrected values so legacy bad MCQ rows do not
                    # keep showing false zeroes in result summaries.
                    earned_points = sum(
                        question_eval_map.get(str(q.id), {}).get("points_earned", float(q.points_earned or 0))
                        for q in round_questions
                    )
                    raw_score = (earned_points / total_points * 100) if total_points > 0 else 0
                    # Count correct answers based on question type
                    # MCQ: must be 100% correct (exact match)
                    # Behavioral/Text: must score >= 70% to be considered "correct"
                    # Coding: must score >= 70% (equivalent to 7/10)
                    # Note: q.score is a percentage (0-100)
                    def is_correct(q):
                        score = question_eval_map.get(str(q.id), {}).get("score", q.score or 0)
                        q_type = (q.question_type or "").lower()
                        if q_type in ("mcq", "single_choice", "multiple_choice"):
                            # MCQ must be ~100% (allow tiny float errors)
                            return score >= 99
                        elif q_type in ("behavioral", "situational", "text"):
                            # Text questions need >= 70% to be "correct"
                            return score >= 70
                        elif q_type == "coding":
                            # Coding needs >= 70%
                            return score >= 70
                        else:
                            # Default: 70% threshold
                            return score >= 70
                    correct_count = sum(1 for q in round_questions if is_correct(q))

                    # Get weightage from assessment
                    if round_type == "hr":
                        weightage = assessment.hr_percentage if assessment else 30
                    elif round_type == "technical":
                        weightage = assessment.technical_percentage if assessment else 40
                    else:
                        weightage = assessment.coding_percentage if assessment else 30

                    round_scores.append(RoundScoreResponse(
                        round_type=round_type,
                        raw_score=round(raw_score, 1),
                        weighted_score=round(raw_score * weightage / 100, 1),
                        questions_total=len(round_questions),
                        questions_correct=correct_count,
                        weightage_percent=float(weightage),
                    ))

            # Build candidate insights
            insights_data = assessment_result.candidate_insights or {}
            candidate_insights = CandidateInsightsResponse(
                strengths=insights_data.get("strengths", []),
                improvement_areas=insights_data.get("improvement_areas", insights_data.get("areas_for_improvement", [])),
                skill_assessment=insights_data.get("skill_assessment", {}),
                summary=insights_data.get("summary", assessment_result.summary or ""),
            )

            # Build time analysis
            total_time = assessment_result.total_time_taken_seconds or 0
            avg_time = total_time / len(questions) if questions else 0
            if avg_time < 60:
                time_rating = "Fast"
            elif avg_time < 120:
                time_rating = "Good"
            elif avg_time < 180:
                time_rating = "Average"
            else:
                time_rating = "Slow"

            time_analysis = TimeAnalysisResponse(
                total_time_taken_seconds=total_time,
                average_time_per_question=round(avg_time, 1),
                time_management_rating=time_rating,
            )

            return AssessmentResultResponse(
                attempt_id=str(attempt.id),
                candidate_name=invitation.candidate_name or "Candidate",
                assessment_title=assessment.title if assessment else "Assessment",
                jd_title=jd.title if jd else "Position",
                completed_at=attempt.completed_at,
                time_spent_seconds=total_time,
                overall_score=float(assessment_result.overall_score or 0),
                pass_status=assessment_result.pass_status or "unknown",
                passing_threshold=float(assessment_result.passing_threshold or 70),
                hiring_recommendation=assessment_result.hiring_recommendation or "pending",
                recommendation_reason=assessment_result.recommendation_reason or "",
                round_scores=round_scores,
                question_evaluations=question_evaluations,
                candidate_insights=candidate_insights,
                time_analysis=time_analysis,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error getting result: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/heartbeat")
async def send_heartbeat(token: str, heartbeat: HeartbeatRequest, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Send heartbeat to keep session alive and track proctoring status.
    AS-20: This endpoint is for candidates only.
    """
    import traceback

    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        tenant_info = await find_invitation_tenant(token)
        if not tenant_info:
            raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
        tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
        isolation_type = "SCHEMA" if tenant_schema else "DATABASE"

    # Safely convert port to int
    try:
        port_int = int(tenant_port) if tenant_port and str(tenant_port).strip() else None
    except (ValueError, TypeError):
        port_int = None

    try:
        incoming_session_token = _get_incoming_session_token(request)
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            port_int,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt (get latest if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                return {"success": False, "reason": "No active attempt"}

            current_time = tz_now()
            previous_last_heartbeat = attempt.last_heartbeat
            previous_camera_enabled = attempt.camera_enabled
            previous_screen_share_enabled = attempt.screen_share_enabled

            recovery = _sync_attempt_pause_state(
                attempt,
                current_time,
                incoming_session_token=incoming_session_token,
                auto_resume=True,
                client_resume_hint=heartbeat.client_remaining_seconds is not None,
            )

            # Avoid updating the row on every single ping. Persist heartbeats on
            # a bounded interval or when the request changes server-side state.
            heartbeat_write_due = (
                previous_last_heartbeat is None
                or (current_time - previous_last_heartbeat).total_seconds() >= HEARTBEAT_DB_WRITE_INTERVAL_SECONDS
            )
            should_persist_attempt = db.is_modified(attempt, include_collections=True)

            # Track tab switch if tab not visible
            if heartbeat.tab_visible is False:  # Explicitly false, not just falsy
                attempt.tab_switch_count = (attempt.tab_switch_count or 0) + 1
                # Create a NEW list to avoid JSONB mutation issues on Windows
                existing_violations = attempt.proctoring_violations or []
                event_timestamp = heartbeat.timestamp or current_time
                new_violations = list(existing_violations)  # Create a copy
                new_violations.append({
                    "type": "tab_not_visible",
                    "timestamp": event_timestamp.isoformat() if hasattr(event_timestamp, 'isoformat') else str(event_timestamp),
                })
                attempt.proctoring_violations = new_violations
                # Mark JSONB field as modified for SQLAlchemy dirty tracking
                flag_modified(attempt, "proctoring_violations")
                should_persist_attempt = True

            # Update camera/screen status
            if heartbeat.camera_active is not None and heartbeat.camera_active != previous_camera_enabled:
                attempt.camera_enabled = heartbeat.camera_active
                should_persist_attempt = True
            if heartbeat.screen_share_active is not None and heartbeat.screen_share_active != previous_screen_share_enabled:
                attempt.screen_share_enabled = heartbeat.screen_share_active
                should_persist_attempt = True

            if heartbeat_write_due or should_persist_attempt:
                attempt.last_heartbeat = current_time
                should_persist_attempt = True

            remaining = 0
            if attempt.started_at:
                reconciled_remaining = _reconcile_client_remaining_seconds(
                    attempt,
                    invitation.assessment.duration_minutes,
                    heartbeat.client_remaining_seconds,
                    current_time=current_time,
                )
                remaining = reconciled_remaining if reconciled_remaining is not None else _get_time_remaining_seconds(
                    attempt,
                    invitation.assessment.duration_minutes,
                    now=current_time,
                )

            should_persist_attempt = should_persist_attempt or db.is_modified(
                attempt,
                include_collections=True,
            )
            if should_persist_attempt and attempt.last_heartbeat != current_time:
                attempt.last_heartbeat = current_time

            # Capture attributes BEFORE commit. After a rollback on lock
            # timeout the ORM object's attributes are expired; touching them
            # would trigger a lazy reload in sync context -> MissingGreenlet.
            attempt_id = attempt.id
            tab_switch_count = attempt.tab_switch_count

            if should_persist_attempt:
                try:
                    await db.commit()
                except DBAPIError as db_err:
                    error_text = str(db_err)
                    if "LockNotAvailableError" in error_text or "lock timeout" in error_text.lower():
                        await db.rollback()
                        print(f"[CANDIDATE] Heartbeat skipped due to transient lock timeout for attempt {attempt_id}")
                    else:
                        raise

            return {
                "success": True,
                "time_remaining_seconds": int(remaining),
                "tab_switch_count": tab_switch_count,
                "is_paused": bool(recovery.get("is_paused")),
                "pause_reason": recovery.get("pause_reason"),
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error processing heartbeat: {type(e).__name__}: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/proctor-event")
async def log_proctor_event(token: str, event: ProctorEventRequest, request: Request, _: None = Depends(block_authenticated_admin_recruiter)):
    """
    Log proctoring event (screenshot, camera snapshot, etc.)
    AS-20: This endpoint is for candidates only.
    """
    print(f"[PROCTORING] Received event: {event.event_type}, timestamp: {event.timestamp}")

    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        try:
            tenant_info = await find_invitation_tenant(token)
            if not tenant_info:
                print(f"[PROCTORING] Invalid or expired token: {token}")
                raise HTTPException(status_code=404, detail="Invalid or expired invitation token")
            tenant_db_name, tenant_schema, tenant_host, tenant_port = tenant_info
            isolation_type = "SCHEMA" if tenant_schema else "DATABASE"
        except HTTPException:
            raise
        except Exception as e:
            print(f"[PROCTORING] Error finding tenant: {e}")
            import traceback
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=f"Error finding tenant: {str(e)}")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt (get latest if multiple exist)
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
                .order_by(AssessmentAttempt.created_at.desc())
                .limit(1)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                return {"success": False, "reason": "No active attempt"}

            # Get timestamp (use current time if not provided)
            # Strip timezone info to avoid "can't subtract offset-naive and offset-aware datetimes" error
            event_timestamp = event.timestamp or tz_now()
            if event_timestamp.tzinfo is not None:
                event_timestamp = event_timestamp.replace(tzinfo=None)
            event_details = event.get_details()

            # Determine severity based on event type
            severity = "low"
            if event.event_type in ["copy_attempt", "paste_attempt"]:
                severity = "medium"
            elif event.event_type in ["camera_disabled", "microphone_disabled", "screen_share_stopped"]:
                severity = "high"
            elif event.event_type in ["camera_obstructed", "multiple_voices", "multiple_faces"]:
                severity = "high"
            elif event.event_type in ["screenshot_attempt", "screen_recording_attempt"]:
                severity = "high"
            elif event.event_type in ["face_missing"]:
                severity = "high"
            elif event.event_type in ["voice_detected", "fullscreen_exit", "gaze_away"]:
                severity = "medium"
            elif event.event_type in ["tab_switch", "window_blur"]:
                severity = "low"

            # Save to ProctoringEvent table for detailed tracking
            proctor_event = ProctoringEvent(
                attempt_id=attempt.id,
                tenant_id=invitation.tenant_id,
                event_type=event.event_type,
                severity=severity,
                timestamp=event_timestamp,
                details=event_details,
                screenshot_url=event.snapshot_url if hasattr(event, 'snapshot_url') else None,
                client_info={"user_agent": str(request.headers.get("user-agent", ""))}
            )
            db.add(proctor_event)

            # Use atomic SQL UPDATE to avoid row-level lock contention.
            # Rapid-fire events (e.g. window_blur) from the same attempt can arrive
            # concurrently; ORM read-modify-write requires an exclusive row lock and
            # causes LockNotAvailableError under load.  A single UPDATE ... RETURNING
            # is atomic at the DB level and needs no prior SELECT-for-update.
            import json
            from sqlalchemy import text as sa_text

            new_entry = {
                "type": event.event_type,
                "timestamp": event_timestamp.isoformat(),
                "details": event_details,
            }

            if event.event_type in ["copy_attempt", "paste_attempt"]:
                update_sql = sa_text("""
                    UPDATE assessment_attempts
                    SET copy_paste_count = COALESCE(copy_paste_count, 0) + 1,
                        proctoring_violations = COALESCE(proctoring_violations, '[]'::jsonb)
                                               || CAST(:new_entry AS jsonb),
                        updated_at = :now
                    WHERE id = :id
                    RETURNING tab_switch_count, copy_paste_count, proctoring_violations
                """)
                update_params = {"new_entry": json.dumps([new_entry]), "now": event_timestamp, "id": attempt.id}

            elif event.event_type in ["camera_snapshot", "screen_snapshot"]:
                snapshot_data = {
                    "type": event.event_type,
                    "url": event.snapshot_url if hasattr(event, "snapshot_url") else None,
                    "timestamp": event_timestamp.isoformat(),
                }
                update_sql = sa_text("""
                    UPDATE assessment_attempts
                    SET proctoring_snapshots = COALESCE(proctoring_snapshots, '[]'::jsonb)
                                              || CAST(:new_entry AS jsonb),
                        updated_at = :now
                    WHERE id = :id
                    RETURNING tab_switch_count, copy_paste_count, proctoring_violations
                """)
                update_params = {"new_entry": json.dumps([snapshot_data]), "now": event_timestamp, "id": attempt.id}

            elif event.event_type in ["tab_switch", "window_blur", "fullscreen_exit"]:
                update_sql = sa_text("""
                    UPDATE assessment_attempts
                    SET tab_switch_count = COALESCE(tab_switch_count, 0) + 1,
                        proctoring_violations = COALESCE(proctoring_violations, '[]'::jsonb)
                                               || CAST(:new_entry AS jsonb),
                        updated_at = :now
                    WHERE id = :id
                    RETURNING tab_switch_count, copy_paste_count, proctoring_violations
                """)
                update_params = {"new_entry": json.dumps([new_entry]), "now": event_timestamp, "id": attempt.id}

            else:
                # camera_disabled, screen_share_stopped, voice_detected, multiple_voices,
                # multiple_faces, face_missing, gaze_away, microphone_disabled,
                # camera_obstructed, screenshot_attempt, screen_recording_attempt
                update_sql = sa_text("""
                    UPDATE assessment_attempts
                    SET proctoring_violations = COALESCE(proctoring_violations, '[]'::jsonb)
                                               || CAST(:new_entry AS jsonb),
                        updated_at = :now
                    WHERE id = :id
                    RETURNING tab_switch_count, copy_paste_count, proctoring_violations
                """)
                update_params = {"new_entry": json.dumps([new_entry]), "now": event_timestamp, "id": attempt.id}

            update_result = await db.execute(update_sql, update_params)
            updated_row = update_result.fetchone()
            await db.commit()

            # Count all violation types from the JSONB log (use RETURNING values)
            updated_tab_switch = (updated_row[0] or 0) if updated_row else (attempt.tab_switch_count or 0)
            updated_copy_paste = (updated_row[1] or 0) if updated_row else (attempt.copy_paste_count or 0)
            all_violations = (updated_row[2] if updated_row else None) or []
            face_violation_count = sum(
                1 for v in all_violations if v.get("type") in ("multiple_faces", "face_missing")
            )
            voice_violation_count = sum(
                1 for v in all_violations
                if v.get("type") in ("voice_detected", "multiple_voices")
            )
            tab_copy_count = updated_tab_switch + updated_copy_paste
            total_violations = tab_copy_count + face_violation_count + voice_violation_count

            warning_issued = total_violations >= 3

            return {
                "success": True,
                "event_logged": event.event_type,
                "violation_count": total_violations,
                "face_violation_count": face_violation_count,
                "voice_violation_count": voice_violation_count,
                "tab_copy_count": tab_copy_count,
                "warning_issued": warning_issued,
                "message": "Warning: Multiple violations detected" if warning_issued else "Event logged",
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[PROCTORING] Error logging proctor event: {e}")
        import traceback
        traceback.print_exc()
        # Return a response instead of raising to prevent ERR_EMPTY_RESPONSE
        return {
            "success": False,
            "error": str(e),
            "event_logged": event.event_type,
            "message": "Failed to log event but continuing assessment"
        }


# ==================== CODE EXECUTION ====================

class CodeExecutionRequest(BaseModel):
    """Request to execute code"""
    attempt_id: Optional[str] = None
    question_id: Optional[str] = None
    language: str
    code: str
    stdin: Optional[str] = ""


class CodeExecutionResponse(BaseModel):
    """Response from code execution"""
    success: bool
    output: Optional[str] = None
    error: Optional[str] = None
    compile_error: Optional[str] = None
    exit_code: int = 0


def _make_piston_cache_key(prefix: str, payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return f"{prefix}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"


def _get_cached_value(cache: Dict[str, Tuple[datetime, Any]], key: str) -> Optional[Any]:
    item = cache.get(key)
    if not item:
        return None
    expires_at, value = item
    if expires_at <= tz_now():
        cache.pop(key, None)
        return None
    return value


def _set_cached_value(cache: Dict[str, Tuple[datetime, Any]], key: str, ttl_seconds: int, value: Any) -> None:
    cache[key] = (tz_now() + timedelta(seconds=ttl_seconds), value)


async def call_piston_with_retry(
    client: Any,
    piston_url: str,
    payload: Dict[str, Any],
) -> Any:
    """
    Call the public Piston API with a small retry/backoff window for 429s.

    This keeps syntax validation enabled while reducing failures caused by the
    public shared runner rate-limiting bursty candidate traffic.
    """
    import httpx

    attempts = PISTON_MAX_RETRIES + 1
    last_response = None

    for attempt_index in range(attempts):
        response = await client.post(piston_url, json=payload)
        last_response = response

        if response.status_code != 429:
            return response

        if attempt_index < PISTON_MAX_RETRIES:
            delay = PISTON_RETRY_DELAYS_SECONDS[min(attempt_index, len(PISTON_RETRY_DELAYS_SECONDS) - 1)]
            print(f"[PISTON] 429 received. Retrying in {delay:.1f}s (attempt {attempt_index + 2}/{attempts})")
            await asyncio.sleep(delay)

    return last_response


async def validate_code_syntax(
    client: Any,
    piston_url: str,
    lang_info: Dict[str, str],
    source_code: str,
) -> Tuple[bool, Optional[str]]:
    """
    Validate syntax/compilation once before actual execution.

    Invalid code must be flagged here so later execution paths can stop before
    running the candidate's code against stdin or hidden test cases.
    """
    import httpx

    payload = {
        "language": lang_info["language"],
        "source": source_code,
        "stdin": "",
    }
    cache_key = _make_piston_cache_key("syntax", payload)
    cached_result = _get_cached_value(_syntax_validation_cache, cache_key)
    if cached_result is not None:
        return cached_result

    try:
        response = await call_piston_with_retry(client, piston_url, payload)
    except httpx.TimeoutException:
        return False, "Syntax validation timed out before execution"

    if response.status_code != 200:
        result = (False, f"Syntax validation service error: {response.status_code}")
        _set_cached_value(_syntax_validation_cache, cache_key, SYNTAX_VALIDATION_CACHE_TTL_SECONDS, result)
        return result

    result = response.json()
    stderr = (result.get("stderr") or "").strip()
    ran = result.get("ran", False)

    if not ran:
        syntax_result = (False, stderr or "Syntax/compile error detected")
        _set_cached_value(_syntax_validation_cache, cache_key, SYNTAX_VALIDATION_CACHE_TTL_SECONDS, syntax_result)
        return syntax_result

    syntax_result = (True, None)
    _set_cached_value(_syntax_validation_cache, cache_key, SYNTAX_VALIDATION_CACHE_TTL_SECONDS, syntax_result)
    return syntax_result


def normalize_code_output(output: Any) -> str:
    """
    Normalize program output for fair correctness checks.

    This keeps the comparison strict on actual content while ignoring line-ending
    differences and insignificant trailing spaces on each line.
    """
    if output is None:
        return ""

    text = str(output).replace("\r\n", "\n").replace("\r", "\n")
    normalized_lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(normalized_lines).strip()


def build_test_case_result(
    *,
    test_number: int,
    passed: bool,
    is_hidden: bool,
    points: int,
    points_earned: int,
    status: str,
    input_value: Optional[str] = None,
    expected_output: Optional[str] = None,
    actual_output: Optional[str] = None,
    error: Optional[str] = None,
    improvement_hint: Optional[str] = None,
) -> TestCaseResult:
    """Build a candidate-safe test result, stripping hidden test details."""
    if is_hidden:
        generic_error = error
        if status == "runtime_error":
            generic_error = "Hidden test runtime error"
        elif status == "timeout":
            generic_error = "Hidden test timed out"
        elif status == "syntax_error":
            generic_error = "Hidden test failed due to invalid syntax"
        elif status == "failed":
            generic_error = "Hidden test failed"

        return TestCaseResult(
            test_number=test_number,
            passed=passed,
            input=None,
            expected_output=None,
            actual_output=None,
            error=generic_error,
            improvement_hint=None,
            is_hidden=True,
            points=points,
            points_earned=points_earned,
            status=status,
        )

    return TestCaseResult(
        test_number=test_number,
        passed=passed,
        input=input_value,
        expected_output=expected_output,
        actual_output=actual_output,
        error=error,
        improvement_hint=improvement_hint,
        is_hidden=False,
        points=points,
        points_earned=points_earned,
        status=status,
    )


def build_test_case_improvement_hint(
    *,
    status: str,
    expected_output: Optional[str] = None,
    actual_output: Optional[str] = None,
) -> Optional[str]:
    if status == "passed":
        return None
    if status == "syntax_error":
        return "Fix the syntax or compile errors before submitting again."
    if status == "runtime_error":
        return "Handle the input safely and avoid runtime exceptions for all test cases."
    if status == "timeout":
        return "Optimize the implementation so it finishes within the allowed execution time."
    if status == "failed":
        if expected_output and actual_output:
            return "Make the printed output match the expected output exactly. Remove extra prompts or labels and keep the formatting identical."
        return "Adjust the solution so the output matches the expected result for this test case."
    return None


def build_execution_log_summary(test_results: List[TestCaseResult]) -> Optional[str]:
    summaries: List[str] = []
    for result in test_results:
        if not result.actual_output:
            continue
        label = f"Test Case {result.test_number}"
        if result.is_hidden:
            label += " (Hidden)"
        summaries.append(f"{label} Output:\n{result.actual_output}")

    if not summaries:
        return None
    return "\n\n".join(summaries)


def is_test_case_execution_log(text: Optional[str]) -> bool:
    if not text:
        return False
    normalized = str(text).strip()
    return normalized.startswith("Test Case ") and " Output:" in normalized


def derive_execution_status(
    *,
    syntax_valid: bool,
    has_runtime_error: bool,
    has_timeout: bool,
) -> str:
    if not syntax_valid:
        return "syntax_error"
    if has_runtime_error:
        return "runtime_error"
    if has_timeout:
        return "timeout"
    return "success"


def calculate_coding_score_percentage(
    *,
    syntax_valid: bool,
    execution_status: str,
    tests_passed: int,
    points_earned: float,
    points_total: float,
) -> float:
    """
    Convert the judged coding marks breakdown into a percentage.
    """
    breakdown = build_coding_marks_breakdown(
        syntax_valid=syntax_valid,
        execution_status=execution_status,
        tests_passed=tests_passed,
        points_earned=points_earned,
        points_total=points_total,
    )
    return round((breakdown["total_marks"] / 10) * 100, 2)


def build_coding_marks_breakdown(
    *,
    syntax_valid: bool,
    execution_status: str,
    tests_passed: int,
    points_earned: float,
    points_total: float,
) -> Dict[str, Any]:
    """
    Authoritative judged coding rubric.

    The final score must be driven by question-specific judged test cases.
    Syntax/execution are diagnostic components, but they never award marks on
    their own when the solution fails every judged test case.
    """
    syntax_full = 3.0
    execution_full = 3.0
    output_full = 4.0

    if points_total > 0:
        output_rate = max(0.0, min(float(points_earned) / float(points_total), 1.0))
    else:
        output_rate = 0.0

    has_any_correct_output = output_rate > 0 or tests_passed > 0
    syntax_marks = syntax_full if syntax_valid and has_any_correct_output else 0.0

    if has_any_correct_output and execution_status == "success":
        execution_marks = execution_full
    elif has_any_correct_output and execution_status == "runtime_error":
        execution_marks = 1.0
    else:
        execution_marks = 0.0

    output_marks = round(output_rate * output_full, 2)
    total_marks = round(min(10.0, syntax_marks + execution_marks + output_marks), 2)

    return {
        "syntax": {
            "earned": round(syntax_marks, 2),
            "total": syntax_full,
            "status": "pass" if syntax_valid else "fail",
            "reason": (
                "Code compiled successfully and contributed to a judged solution."
                if syntax_marks > 0
                else ("Code compiled, but it did not pass any judged test case." if syntax_valid else "Code did not compile successfully.")
            ),
        },
        "execution": {
            "earned": round(execution_marks, 2),
            "total": execution_full,
            "status": execution_status,
            "reason": (
                "Code executed successfully for judged test cases."
                if execution_marks == execution_full
                else ("Execution reached some judged test cases but had runtime issues." if execution_marks > 0 else "No execution credit awarded from judged test-case results.")
            ),
        },
        "output": {
            "earned": round(output_marks, 2),
            "total": output_full,
            "status": "pass" if output_rate >= 1 else ("partial" if output_rate > 0 else "fail"),
            "reason": (
                f"{tests_passed} judged test case(s) passed."
                if output_rate > 0
                else "The solution did not match the expected output for any judged test case."
            ),
        },
        "total_marks": total_marks,
    }


def build_coding_feedback_payload(
    *,
    syntax_valid: bool,
    execution_status: str,
    tests_passed: int,
    tests_total: int,
    points_earned: float,
    points_total: float,
    score_percentage: float,
    marks_breakdown: Dict[str, Any],
    test_results: List[TestCaseResult],
) -> Dict[str, Any]:
    visible_failures = [
        tr for tr in (test_results or [])
        if not tr.passed and not tr.is_hidden
    ]
    first_failure = visible_failures[0] if visible_failures else None

    if not syntax_valid:
        summary = "Code did not compile successfully, so no judged test case passed."
    elif tests_passed <= 0:
        summary = "Code compiled and may have produced run output, but it failed all judged test cases, so no marks were awarded."
    elif tests_passed == tests_total and tests_total > 0:
        summary = "Code passed all judged test cases."
    else:
        summary = f"Code passed {tests_passed} of {tests_total} judged test cases."

    strengths: List[str] = []
    improvements: List[str] = []

    if syntax_valid:
        strengths.append("Code compiled successfully.")
    if execution_status == "success":
        strengths.append("Code executed successfully for judged evaluation.")
    if tests_passed > 0:
        strengths.append(f"Passed {tests_passed} judged test case(s).")

    if first_failure and first_failure.error:
        improvements.append(first_failure.error)
    if first_failure and first_failure.improvement_hint:
        improvements.append(first_failure.improvement_hint)
    if tests_passed <= 0 and syntax_valid:
        improvements.append("Review the problem-specific logic against the expected test-case outputs.")
    if not syntax_valid:
        improvements.append("Fix the syntax/compile errors before submitting.")

    unique_improvements: List[str] = []
    for item in improvements:
        if item and item not in unique_improvements:
            unique_improvements.append(item)

    return {
        "summary": summary,
        "marks_breakdown": marks_breakdown,
        "judged_tests": {
            "passed": tests_passed,
            "total": tests_total,
            "testcase_points_earned": round(points_earned, 2),
            "testcase_points_total": round(points_total, 2),
            "score_percentage": round(score_percentage, 2),
        },
        "strengths": strengths,
        "improvements": unique_improvements,
    }


def apply_coding_judgement_to_question(
    question: AssessmentQuizAns,
    *,
    code_submission: str,
    language: str,
    code_input: Optional[str],
    syntax_valid: bool,
    execution_status: str,
    test_results: List[TestCaseResult],
    stored_test_result_details: List[Dict[str, Any]],
    tests_passed: int,
    points_earned: float,
    points_total: float,
    lock_answer: bool,
) -> Dict[str, Any]:
    score_percentage = calculate_coding_score_percentage(
        syntax_valid=syntax_valid,
        execution_status=execution_status,
        tests_passed=tests_passed,
        points_earned=points_earned,
        points_total=points_total,
    )
    marks_breakdown = build_coding_marks_breakdown(
        syntax_valid=syntax_valid,
        execution_status=execution_status,
        tests_passed=tests_passed,
        points_earned=points_earned,
        points_total=points_total,
    )
    question_points_total = float(question.points or 10)
    question_points_earned = round((score_percentage / 100.0) * question_points_total, 2)
    feedback_payload = build_coding_feedback_payload(
        syntax_valid=syntax_valid,
        execution_status=execution_status,
        tests_passed=tests_passed,
        tests_total=len(test_results),
        points_earned=points_earned,
        points_total=points_total,
        score_percentage=score_percentage,
        marks_breakdown=marks_breakdown,
        test_results=test_results,
    )

    question.candidate_code_submission = code_submission
    question.candidate_code_language = language
    question.candidate_code_input = code_input
    # Preserve the candidate's latest run-terminal output/error. Judged hidden-test results
    # belong in candidate_test_results and should not overwrite the visible terminal output.
    if not question.candidate_code_execution_status:
        question.candidate_code_execution_status = execution_status
    question.candidate_test_results = {
        "passed": tests_passed,
        "failed": len(test_results) - tests_passed,
        "total": len(test_results),
        "points_earned": round(points_earned, 2),
        "points_total": round(points_total, 2),
        "testcase_points_earned": round(points_earned, 2),
        "testcase_points_total": round(points_total, 2),
        "question_points_earned": question_points_earned,
        "question_points_total": question_points_total,
        "score_percentage": round(score_percentage, 2),
        "syntax_valid": syntax_valid,
        "execution_status": execution_status,
        "marks_breakdown": marks_breakdown,
        "summary": feedback_payload["summary"],
        "strengths": feedback_payload["strengths"],
        "improvements": feedback_payload["improvements"],
        "details": stored_test_result_details,
    }
    question.score = round(score_percentage, 2)
    question.points_earned = question_points_earned
    question.is_correct = score_percentage >= 70
    question.feedback = json.dumps(feedback_payload)
    question.strengths = feedback_payload["strengths"]
    question.improvements = feedback_payload["improvements"]
    question.scored_at = tz_now()
    question.status = "scored"
    question.is_locked = lock_answer
    if lock_answer:
        question.answered_at = tz_now()

    return {
        "score_percentage": round(score_percentage, 2),
        "question_points_earned": question_points_earned,
        "marks_breakdown": marks_breakdown,
        "feedback_payload": feedback_payload,
    }

    if points_total > 0:
        output_rate = points_earned / points_total
    else:
        output_rate = 0.0

    output_marks = round(output_rate * 4, 2)
    total_marks = syntax_marks + execution_marks + output_marks
    return round((total_marks / 10) * 100, 2)


async def persist_latest_code_run_state(
    db_manager: TenantDatabaseManager,
    *,
    attempt_id: Optional[str],
    question_id: Optional[str],
    code: Optional[str],
    language: Optional[str],
    code_input: Optional[str],
    execution_status: Optional[str],
    execution_output: Optional[str],
    execution_error: Optional[str],
) -> None:
    """Persist the latest coding editor run state on the same question record."""
    if not attempt_id or not question_id:
        return

    try:
        attempt_uuid = UUID(attempt_id)
        question_uuid = UUID(question_id)
    except Exception:
        return

    try:
        tenant_context: Optional[Tuple[str, Optional[str], Optional[str], Optional[int], str]] = None
        async with AsyncSessionLocal() as db:
            attempt = await db.get(AssessmentAttempt, attempt_uuid)
            if not attempt:
                return
            tenant_context = await get_tenant_connection_context_by_tenant_id(attempt.tenant_id)

        if not tenant_context:
            return

        tenant_db_name, tenant_schema, tenant_host, tenant_port, isolation_type = tenant_context

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            tenant_port,
            isolation_type,
        ) as tenant_db:
            question = await tenant_db.get(AssessmentQuizAns, question_uuid)
            if not question or question.attempt_id != attempt_uuid:
                return

            question.candidate_code_submission = code
            question.candidate_code_language = language
            question.candidate_code_input = code_input
            question.candidate_code_execution_status = execution_status
            question.candidate_code_execution_output = execution_output
            question.candidate_code_execution_error = execution_error
            await tenant_db.commit()
    except Exception as e:
        print(f"[CODE_EXEC] Failed to persist latest code run state: {e}")


# Language mapping for Piston API
LANGUAGE_VERSIONS = {
    "python": {"language": "python", "version": "3.10.0"},
    "python3": {"language": "python", "version": "3.10.0"},
    "javascript": {"language": "javascript", "version": "18.15.0"},
    "js": {"language": "javascript", "version": "18.15.0"},
    "java": {"language": "java", "version": "15.0.2"},
    "cpp": {"language": "c++", "version": "10.2.0"},
    "c++": {"language": "c++", "version": "10.2.0"},
    "c": {"language": "c", "version": "10.2.0"},
    "go": {"language": "go", "version": "1.16.2"},
    "rust": {"language": "rust", "version": "1.68.2"},
    "typescript": {"language": "typescript", "version": "5.0.3"},
    "ts": {"language": "typescript", "version": "5.0.3"},
    "ruby": {"language": "ruby", "version": "3.0.1"},
    "php": {"language": "php", "version": "8.2.3"},
    "csharp": {"language": "csharp", "version": "6.12.0"},
    "cs": {"language": "csharp", "version": "6.12.0"},
    "c#": {"language": "csharp", "version": "6.12.0"},
    # Added missing languages
    "kotlin": {"language": "kotlin", "version": "1.8.20"},
    "swift": {"language": "swift", "version": "5.3.3"},
    "sql": {"language": "sqlite3", "version": "3.36.0"},  # SQL uses SQLite for execution
    # Note: agno and langchain are not execution languages, so they won't be in this list
}


@router.post("/assessment/filter-languages")
async def filter_available_languages(request: Request):
    """
    Filter a list of assigned languages against available compilers.
    This is a utility endpoint that doesn't require database access.

    Frontend should pass the assessment's coding_languages array.

    Request body:
    {
        "assigned_languages": ["python", "agno", "langchain", "java"]
    }

    Response:
    {
        "available_languages": [...],
        "unavailable_languages": [...],
        "total_assigned": 4,
        "total_available": 2
    }
    """
    body = await request.json()
    assigned_languages = body.get("assigned_languages", [])

    # Filter to only include languages that exist in LANGUAGE_VERSIONS
    available_languages = []
    unavailable_languages = []

    for lang in assigned_languages:
        lang_lower = lang.lower().strip()
        if lang_lower in LANGUAGE_VERSIONS:
            available_languages.append({
                "code": lang,
                "display_name": lang.capitalize(),
                "compiler_info": LANGUAGE_VERSIONS[lang_lower],
                "available": True
            })
        else:
            unavailable_languages.append({
                "code": lang,
                "display_name": lang.capitalize(),
                "available": False,
                "reason": "No compiler available"
            })

    return {
        "available_languages": available_languages,
        "unavailable_languages": unavailable_languages,
        "total_assigned": len(assigned_languages),
        "total_available": len(available_languages)
    }


@router.get("/assessment/{attempt_id}/available-languages")
async def get_available_languages_for_attempt(attempt_id: str, request: Request):
    """
    Return the available (compiler-supported) and unavailable languages for a
    given assessment attempt.  Called by the MultiLanguageCodeEditor to filter
    the language selector to only show languages that can actually execute.

    Path: GET /candidate/assessment/{attempt_id}/available-languages
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    # Resolve tenant connection from the attempt's invitation token stored in
    # query params, or fall back to finding by attempt_id.
    if not tenant_db_name:
        # Try to resolve tenant via the attempt record using a broad search
        from app.database import AsyncSessionLocal
        try:
            async with AsyncSessionLocal() as landlord_db:
                from app.models.assessment import AssessmentAttempt as _Attempt
                _res = await landlord_db.execute(
                    select(_Attempt).where(_Attempt.id == attempt_id)
                )
                _attempt = _res.scalar_one_or_none()
        except Exception:
            _attempt = None

        if not _attempt:
            # No tenant context and attempt not found in landlord DB —
            # return empty lists so the UI falls back to showing all languages.
            return {
                "available_languages": [],
                "unavailable_languages": [],
                "total_assigned": 0,
                "total_available": 0,
            }

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            from app.models.assessment import AssessmentAttempt, AssessmentInvitation, Assessment

            attempt_result = await db.execute(
                select(AssessmentAttempt).where(AssessmentAttempt.id == attempt_id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=404, detail="Attempt not found")

            invitation_result = await db.execute(
                select(AssessmentInvitation).where(
                    AssessmentInvitation.id == attempt.invitation_id
                )
            )
            invitation = invitation_result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invitation not found")

            assessment_result = await db.execute(
                select(Assessment).where(Assessment.id == invitation.assessment_id)
            )
            assessment = assessment_result.scalar_one_or_none()

            assigned_languages = (assessment.coding_languages or []) if assessment else []

            available_languages = []
            unavailable_languages = []

            for lang in assigned_languages:
                lang_lower = lang.lower().strip()
                if lang_lower in LANGUAGE_VERSIONS:
                    available_languages.append({
                        "code": lang,
                        "display_name": lang.capitalize(),
                        "compiler_info": LANGUAGE_VERSIONS[lang_lower],
                        "available": True,
                    })
                else:
                    unavailable_languages.append({
                        "code": lang,
                        "display_name": lang.capitalize(),
                        "available": False,
                        "reason": "No compiler available",
                    })

            return {
                "available_languages": available_languages,
                "unavailable_languages": unavailable_languages,
                "total_assigned": len(assigned_languages),
                "total_available": len(available_languages),
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error fetching available languages for attempt {attempt_id}: {e}")
        # Graceful fallback — let the UI show all languages rather than breaking
        return {
            "available_languages": [],
            "unavailable_languages": [],
            "total_assigned": 0,
            "total_available": 0,
        }


@router.post("/code/run")
async def execute_code(
    code_request: CodeExecutionRequest,
    db_manager: TenantDatabaseManager = Depends()
):
    """
    Execute code using Piston API (free code execution engine).
    Returns actual output or errors from the code execution.
    """
    import httpx

    # Map language to Piston API format
    lang_lower = code_request.language.lower().strip()
    lang_info = LANGUAGE_VERSIONS.get(lang_lower)

    if not lang_info:
        await persist_latest_code_run_state(
            db_manager,
            attempt_id=code_request.attempt_id,
            question_id=code_request.question_id,
            code=code_request.code,
            language=code_request.language,
            code_input=code_request.stdin or "",
            execution_status="failed",
            execution_output=None,
            execution_error=f"Unsupported language: {code_request.language}",
        )
        return CodeExecutionResponse(
            success=False,
            error=f"Unsupported language: {code_request.language}. Supported: {', '.join(LANGUAGE_VERSIONS.keys())}"
        )

    # Piston API v1 endpoint (public, free, no auth required)
    piston_url = "https://emkc.org/api/v1/piston/execute"

    payload = {
        "language": lang_info["language"],
        "source": code_request.code,
        "stdin": code_request.stdin or "",
    }
    run_cache_key = _make_piston_cache_key("run", payload)

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            syntax_valid, syntax_error = await validate_code_syntax(
                client,
                piston_url,
                lang_info,
                code_request.code,
            )

            if not syntax_valid:
                await persist_latest_code_run_state(
                    db_manager,
                    attempt_id=code_request.attempt_id,
                    question_id=code_request.question_id,
                    code=code_request.code,
                    language=code_request.language,
                    code_input=code_request.stdin or "",
                    execution_status="syntax_error",
                    execution_output=None,
                    execution_error=syntax_error or "Syntax/compile error detected",
                )
                return CodeExecutionResponse(
                    success=False,
                    compile_error=syntax_error or "Syntax/compile error detected",
                    exit_code=1
                )

            cached_run_result = _get_cached_value(_code_run_cache, run_cache_key)
            if cached_run_result is not None:
                stdout = cached_run_result.get("stdout") or ""
                stderr = cached_run_result.get("stderr") or ""
                ran = cached_run_result.get("ran", False)
            else:
                response = await call_piston_with_retry(client, piston_url, payload)

                if response.status_code != 200:
                    error_message = (
                        "Execution service is busy. Please wait a moment and try again."
                        if response.status_code == 429
                        else f"Code execution service error: {response.status_code}"
                    )
                    await persist_latest_code_run_state(
                        db_manager,
                        attempt_id=code_request.attempt_id,
                        question_id=code_request.question_id,
                        code=code_request.code,
                        language=code_request.language,
                        code_input=code_request.stdin or "",
                        execution_status="failed",
                        execution_output=None,
                        execution_error=error_message,
                    )
                    return CodeExecutionResponse(
                        success=False,
                        error=error_message
                    )

                result = response.json()
                _set_cached_value(_code_run_cache, run_cache_key, CODE_RUN_CACHE_TTL_SECONDS, result)

                stdout = (result.get("stdout") or "")
                stderr = (result.get("stderr") or "")
                ran = result.get("ran", False)

            if not ran:
                await persist_latest_code_run_state(
                    db_manager,
                    attempt_id=code_request.attempt_id,
                    question_id=code_request.question_id,
                    code=code_request.code,
                    language=code_request.language,
                    code_input=code_request.stdin or "",
                    execution_status="syntax_error",
                    execution_output=None,
                    execution_error=stderr or "Code could not be executed",
                )
                return CodeExecutionResponse(
                    success=False,
                    compile_error=stderr or "Code could not be executed",
                    exit_code=1
                )

            # If there's stderr, it's a runtime/compile error
            if stderr:
                await persist_latest_code_run_state(
                    db_manager,
                    attempt_id=code_request.attempt_id,
                    question_id=code_request.question_id,
                    code=code_request.code,
                    language=code_request.language,
                    code_input=code_request.stdin or "",
                    execution_status="runtime_error",
                    execution_output=stdout if stdout else None,
                    execution_error=stderr,
                )
                return CodeExecutionResponse(
                    success=False,
                    output=stdout if stdout else None,
                    error=stderr,
                    exit_code=1
                )

            # Success case
            await persist_latest_code_run_state(
                db_manager,
                attempt_id=code_request.attempt_id,
                question_id=code_request.question_id,
                code=code_request.code,
                language=code_request.language,
                code_input=code_request.stdin or "",
                execution_status="success",
                execution_output=stdout,
                execution_error=None,
            )
            return CodeExecutionResponse(
                success=True,
                output=stdout,
                exit_code=0
            )

    except httpx.TimeoutException:
        await persist_latest_code_run_state(
            db_manager,
            attempt_id=code_request.attempt_id,
            question_id=code_request.question_id,
            code=code_request.code,
            language=code_request.language,
            code_input=code_request.stdin or "",
            execution_status="timeout",
            execution_output=None,
            execution_error="Code execution timed out. Please check for infinite loops.",
        )
        return CodeExecutionResponse(
            success=False,
            error="Code execution timed out. Please check for infinite loops."
        )
    except Exception as e:
        print(f"[CODE_EXEC] Error: {e}")
        await persist_latest_code_run_state(
            db_manager,
            attempt_id=code_request.attempt_id,
            question_id=code_request.question_id,
            code=code_request.code,
            language=code_request.language,
            code_input=code_request.stdin or "",
            execution_status="failed",
            execution_output=None,
            execution_error=f"Failed to execute code: {str(e)}",
        )
        return CodeExecutionResponse(
            success=False,
            error=f"Failed to execute code: {str(e)}"
        )


# ==================== CODE SUBMISSION WITH TEST CASE EVALUATION ====================

class CodeSubmissionRequest(BaseModel):
    """Request to submit code for evaluation against all test cases"""
    attempt_id: str
    question_id: str
    language: str
    code: str
    code_input: Optional[str] = None


class TestCaseResult(BaseModel):
    """Result of a single test case"""
    test_number: int
    passed: bool
    input: Optional[str] = None
    expected_output: Optional[str] = None
    actual_output: Optional[str] = None
    error: Optional[str] = None
    improvement_hint: Optional[str] = None
    is_hidden: bool
    points: int = 10
    points_earned: int = 0
    status: str = "passed"  # passed | failed | syntax_error | runtime_error | timeout


class CodeSubmissionResponse(BaseModel):
    """Response from code submission"""
    success: bool
    tests_passed: int
    tests_total: int
    points_earned: int = 0
    points_total: int = 0
    test_results: List[TestCaseResult]
    score_percentage: float
    syntax_valid: bool = True
    execution_status: str = "success"  # success | syntax_error | runtime_error | timeout
    message: str
    error: Optional[str] = None


async def ensure_coding_test_results_for_scoring(
    db_manager: TenantDatabaseManager,
    attempt_id: UUID,
    quiz_answers: List[AssessmentQuizAns],
    tenant_context: Optional[Tuple[str, Optional[str], Optional[str], Optional[int], str]] = None,
) -> bool:
    """
    Ensure coding questions have stored testcase evaluation results before
    assessment-level scoring runs.

    This prevents AI scoring from assigning coding marks without the underlying
    testcase evidence being present for recruiter review.
    """
    evaluated_any = False

    if not tenant_context:
        print(f"[CODE_SCORING_SYNC] Missing tenant DB context for attempt {attempt_id}")
        return False

    for question in quiz_answers:
        if question.question_type != "coding":
            continue
        if not question.candidate_code_submission or not question.candidate_code_language or not question.test_cases:
            continue

        existing_results = question.candidate_test_results if isinstance(question.candidate_test_results, dict) else None
        existing_details = existing_results.get("details") if existing_results else None
        if isinstance(existing_details, list) and len(existing_details) > 0:
            expected_question_points = existing_results.get("question_points_earned")
            expected_score_pct = existing_results.get("score_percentage")
            stored_question_points = float(question.points_earned or 0)
            stored_score_pct = float(question.score or 0)
            if (
                expected_question_points is not None
                and expected_score_pct is not None
                and abs(float(expected_question_points) - stored_question_points) < 0.01
                and abs(float(expected_score_pct) - stored_score_pct) < 0.01
            ):
                continue
            print(f"[CODE_SCORING_SYNC] Re-evaluating inconsistent coding question {question.id}: stored marks do not match judged test results")

        try:
            print(f"[CODE_SCORING_SYNC] Auto-evaluating coding question {question.id} before assessment scoring")
            await submit_code_solution(
                CodeSubmissionRequest(
                    attempt_id=str(attempt_id),
                    question_id=str(question.id),
                    language=question.candidate_code_language,
                    code=question.candidate_code_submission,
                    code_input=question.candidate_code_input,
                ),
                request=None,  # request is unused inside submit_code_solution
                db_manager=db_manager,
                tenant_context=tenant_context,
            )
            evaluated_any = True
        except Exception as e:
            print(f"[CODE_SCORING_SYNC] Failed to auto-evaluate coding question {question.id}: {e}")

    return evaluated_any


@router.post("/code/submit")
async def submit_code_solution(
    submission: CodeSubmissionRequest,
    request: Request,
    db_manager: TenantDatabaseManager = Depends(),
    tenant_context: Optional[Tuple[str, Optional[str], Optional[str], Optional[int], str]] = None,
) -> CodeSubmissionResponse:
    """
    Submit code solution and evaluate against all test cases.

    This endpoint:
    1. Retrieves the question with all test cases
    2. Runs code against each test case
    3. Calculates score based on passed tests
    4. Saves the submission to database
    5. Returns detailed results (hiding inputs/outputs for hidden tests)
    """
    import httpx

    print(f"[CODE_SUBMIT] Received submission for question {submission.question_id}")

    if tenant_context is None:
        # Only resolve attempt -> tenant when the caller did not already supply
        # the tenant connection context.
        async with AsyncSessionLocal() as db:
            try:
                attempt = await db.get(AssessmentAttempt, UUID(submission.attempt_id))
                if not attempt:
                    return CodeSubmissionResponse(
                        success=False,
                        tests_passed=0,
                        tests_total=0,
                        test_results=[],
                        score_percentage=0.0,
                        message="Attempt not found",
                        error="Invalid attempt ID"
                    )

                tenant_context = await get_tenant_connection_context_by_tenant_id(attempt.tenant_id)

            except Exception as e:
                print(f"[CODE_SUBMIT] Error getting attempt: {e}")
                return CodeSubmissionResponse(
                    success=False,
                    tests_passed=0,
                    tests_total=0,
                    test_results=[],
                    score_percentage=0.0,
                    message="Failed to retrieve attempt",
                    error=str(e)
                )

    if not tenant_context:
        return CodeSubmissionResponse(
            success=False,
            tests_passed=0,
            tests_total=0,
            test_results=[],
            score_percentage=0.0,
            message="Failed to resolve tenant database context",
            error="Missing tenant database configuration"
        )

    tenant_db_name, tenant_schema, tenant_host, tenant_port, isolation_type = tenant_context

    # Get question with test cases from tenant database
    async with TenantDatabaseManager.get_tenant_session_with_schema(
        tenant_db_name,
        tenant_schema,
        tenant_host,
        tenant_port,
        isolation_type,
    ) as tenant_db:
        try:
            # Get the question
            question = await tenant_db.get(AssessmentQuizAns, UUID(submission.question_id))
            if not question:
                return CodeSubmissionResponse(
                    success=False,
                    tests_passed=0,
                    tests_total=0,
                    test_results=[],
                    score_percentage=0.0,
                    message="Question not found",
                    error="Invalid question ID"
                )

            # Verify question type is coding
            if question.question_type != "coding":
                return CodeSubmissionResponse(
                    success=False,
                    tests_passed=0,
                    tests_total=0,
                    test_results=[],
                    score_percentage=0.0,
                    message="This is not a coding question",
                    error="Invalid question type"
                )

            # Get test cases
            test_cases = question.test_cases or []
            if not test_cases:
                return CodeSubmissionResponse(
                    success=False,
                    tests_passed=0,
                    tests_total=0,
                    test_results=[],
                    score_percentage=0.0,
                    message="No test cases available for this question",
                    error="Missing test cases"
                )

            print(f"[CODE_SUBMIT] Running code against {len(test_cases)} test cases")

            # --- Coding Evaluation Logic ---
            # 1. Output correctness - compare actual vs expected output
            # 2. Syntax validation  - check if code compiles/parses
            # 3. Execution result   - run code, capture stdout/stderr/timeout

            test_results: List[TestCaseResult] = []
            stored_test_result_details: List[dict] = []
            tests_passed = 0
            points_earned = 0
            points_total = 0
            syntax_valid = True
            has_runtime_error = False
            has_timeout = False

            # Map language to Piston API format
            lang_lower = submission.language.lower().strip()
            lang_info = LANGUAGE_VERSIONS.get(lang_lower)

            if not lang_info:
                return CodeSubmissionResponse(
                    success=False,
                    tests_passed=0,
                    tests_total=len(test_cases),
                    test_results=[],
                    score_percentage=0.0,
                    message=f"Unsupported language: {submission.language}",
                    error=f"Supported languages: {', '.join(LANGUAGE_VERSIONS.keys())}"
                )

            piston_url = "https://emkc.org/api/v1/piston/execute"

            async with httpx.AsyncClient(timeout=30.0) as client:
                syntax_valid, syntax_error = await validate_code_syntax(
                    client,
                    piston_url,
                    lang_info,
                    submission.code,
                )

                if not syntax_valid:
                    test_results = []
                    for idx, test_case in enumerate(test_cases, 1):
                        if not isinstance(test_case, dict):
                            continue

                        is_hidden = test_case.get("is_hidden", False)
                        tc_points = test_case.get("points", 10)
                        points_total += tc_points

                        test_results.append(build_test_case_result(
                            test_number=idx,
                            passed=False,
                            is_hidden=is_hidden,
                            points=tc_points,
                            points_earned=0,
                            status="syntax_error",
                            input_value=test_case.get("input", ""),
                            expected_output=test_case.get("expected_output", ""),
                            actual_output=None,
                            error=f"Syntax/Compile error: {(syntax_error or 'Invalid code syntax')[:200]}",
                            improvement_hint=build_test_case_improvement_hint(status="syntax_error"),
                        ))
                        stored_test_result_details.append({
                            "test_number": idx,
                            "passed": False,
                            "is_hidden": is_hidden,
                            "points": tc_points,
                            "points_earned": 0,
                            "status": "syntax_error",
                            "input": test_case.get("input", ""),
                            "expected_output": test_case.get("expected_output", ""),
                            "actual_output": None,
                            "error": f"Syntax/Compile error: {(syntax_error or 'Invalid code syntax')[:200]}",
                            "improvement_hint": build_test_case_improvement_hint(status="syntax_error"),
                        })

                    execution_status = "syntax_error"
                    score_percentage = 0.0

                    try:
                        apply_coding_judgement_to_question(
                            question,
                            code_submission=submission.code,
                            language=submission.language,
                            code_input=submission.code_input,
                            syntax_valid=False,
                            execution_status=execution_status,
                            test_results=test_results,
                            stored_test_result_details=stored_test_result_details,
                            tests_passed=0,
                            points_earned=0,
                            points_total=points_total,
                            lock_answer=False,
                        )
                        # Keep invalid syntax submissions editable so candidates can fix
                        # them; do not finalize/lock the coding question on a failed precheck.
                        question.status = "pending"
                        question.is_locked = False
                        question.answered_at = None
                        await tenant_db.commit()
                    except Exception as e:
                        print(f"[CODE_SUBMIT] Error saving syntax-invalid submission: {e}")
                        import traceback
                        traceback.print_exc()
                        await tenant_db.rollback()

                    return CodeSubmissionResponse(
                        success=False,
                        tests_passed=0,
                        tests_total=len(test_results),
                        points_earned=0,
                        points_total=points_total,
                        test_results=test_results,
                        score_percentage=score_percentage,
                        syntax_valid=False,
                        execution_status=execution_status,
                        message="Syntax error detected. Code was not executed.",
                        error=syntax_error or "Syntax/compile error detected"
                    )

                for idx, test_case in enumerate(test_cases, 1):
                    if not isinstance(test_case, dict):
                        continue

                    test_input = test_case.get("input", "")
                    expected_output = test_case.get("expected_output", "")
                    is_hidden = test_case.get("is_hidden", False)
                    tc_points = test_case.get("points", 10)
                    points_total += tc_points

                    payload = {
                        "language": lang_info["language"],
                        "source": submission.code,
                        "stdin": test_input,
                    }

                    try:
                        # 3. Execution result - run code via Piston API
                        response = await call_piston_with_retry(client, piston_url, payload)

                        if response.status_code != 200:
                            failure_error = "Code execution service error"
                            improvement_hint = "Re-run the submission. If this keeps happening, the execution service needs review."
                            test_results.append(build_test_case_result(
                                test_number=idx,
                                passed=False,
                                is_hidden=is_hidden,
                                points=tc_points,
                                points_earned=0,
                                status="failed",
                                input_value=test_input,
                                expected_output=expected_output,
                                actual_output=None,
                                error=failure_error,
                                improvement_hint=improvement_hint,
                            ))
                            stored_test_result_details.append({
                                "test_number": idx,
                                "passed": False,
                                "is_hidden": is_hidden,
                                "points": tc_points,
                                "points_earned": 0,
                                "status": "failed",
                                "input": test_input,
                                "expected_output": expected_output,
                                "actual_output": None,
                                "error": failure_error,
                                "improvement_hint": improvement_hint,
                            })
                            continue

                        result = response.json()
                        stdout = normalize_code_output(result.get("stdout", "") or "")
                        stderr = (result.get("stderr", "") or "")
                        ran = result.get("ran", False)

                        # 2. Syntax validation - code didn't compile/parse
                        if not ran:
                            syntax_valid = False
                            failure_error = f"Syntax/Compile error: {stderr[:200]}"
                            improvement_hint = build_test_case_improvement_hint(status="syntax_error")
                            test_results.append(build_test_case_result(
                                test_number=idx,
                                passed=False,
                                is_hidden=is_hidden,
                                points=tc_points,
                                points_earned=0,
                                status="syntax_error",
                                input_value=test_input,
                                expected_output=expected_output,
                                actual_output=None,
                                error=failure_error,
                                improvement_hint=improvement_hint,
                            ))
                            stored_test_result_details.append({
                                "test_number": idx,
                                "passed": False,
                                "is_hidden": is_hidden,
                                "points": tc_points,
                                "points_earned": 0,
                                "status": "syntax_error",
                                "input": test_input,
                                "expected_output": expected_output,
                                "actual_output": None,
                                "error": failure_error,
                                "improvement_hint": improvement_hint,
                            })
                            continue

                        # 3. Execution result - runtime error
                        if stderr:
                            has_runtime_error = True
                            failure_error = f"Runtime error: {stderr[:200]}"
                            improvement_hint = build_test_case_improvement_hint(status="runtime_error")
                            test_results.append(build_test_case_result(
                                test_number=idx,
                                passed=False,
                                is_hidden=is_hidden,
                                points=tc_points,
                                points_earned=0,
                                status="runtime_error",
                                input_value=test_input,
                                expected_output=expected_output,
                                actual_output=stdout if stdout else None,
                                error=failure_error,
                                improvement_hint=improvement_hint,
                            ))
                            stored_test_result_details.append({
                                "test_number": idx,
                                "passed": False,
                                "is_hidden": is_hidden,
                                "points": tc_points,
                                "points_earned": 0,
                                "status": "runtime_error",
                                "input": test_input,
                                "expected_output": expected_output,
                                "actual_output": stdout if stdout else None,
                                "error": failure_error,
                                "improvement_hint": improvement_hint,
                            })
                            continue

                        # 1. Output correctness - compare actual vs expected
                        expected = normalize_code_output(expected_output)
                        actual = stdout
                        passed = (actual == expected)
                        earned = tc_points if passed else 0

                        if passed:
                            tests_passed += 1
                            points_earned += tc_points

                        mismatch_error = None if passed else "Output mismatch. The output for the test case input did not match the expected output exactly."
                        improvement_hint = build_test_case_improvement_hint(
                            status="passed" if passed else "failed",
                            expected_output=expected_output,
                            actual_output=actual if actual else None,
                        )
                        test_results.append(build_test_case_result(
                            test_number=idx,
                            passed=passed,
                            is_hidden=is_hidden,
                            points=tc_points,
                            points_earned=earned,
                            status="passed" if passed else "failed",
                            input_value=test_input,
                            expected_output=expected_output,
                            actual_output=actual if actual else None,
                            error=mismatch_error,
                            improvement_hint=improvement_hint,
                        ))
                        stored_test_result_details.append({
                            "test_number": idx,
                            "passed": passed,
                            "is_hidden": is_hidden,
                            "points": tc_points,
                            "points_earned": earned,
                            "status": "passed" if passed else "failed",
                            "input": test_input,
                            "expected_output": expected_output,
                            "actual_output": actual if actual else None,
                            "error": mismatch_error,
                            "improvement_hint": improvement_hint,
                        })

                    except httpx.TimeoutException:
                        has_timeout = True
                        failure_error = "Execution timeout - possible infinite loop"
                        improvement_hint = build_test_case_improvement_hint(status="timeout")
                        test_results.append(build_test_case_result(
                            test_number=idx,
                            passed=False,
                            is_hidden=is_hidden,
                            points=tc_points,
                            points_earned=0,
                            status="timeout",
                            input_value=test_input,
                            expected_output=expected_output,
                            actual_output=None,
                            error=failure_error,
                            improvement_hint=improvement_hint,
                        ))
                        stored_test_result_details.append({
                            "test_number": idx,
                            "passed": False,
                            "is_hidden": is_hidden,
                            "points": tc_points,
                            "points_earned": 0,
                            "status": "timeout",
                            "input": test_input,
                            "expected_output": expected_output,
                            "actual_output": None,
                            "error": failure_error,
                            "improvement_hint": improvement_hint,
                        })
                    except Exception as e:
                        print(f"[CODE_SUBMIT] Test case {idx} error: {e}")
                        failure_error = f"Execution error: {str(e)[:200]}"
                        improvement_hint = "Review the implementation and rerun the code. The execution failed before the expected output could be produced."
                        test_results.append(build_test_case_result(
                            test_number=idx,
                            passed=False,
                            is_hidden=is_hidden,
                            points=tc_points,
                            points_earned=0,
                            status="failed",
                            input_value=test_input,
                            expected_output=expected_output,
                            actual_output=None,
                            error=failure_error,
                            improvement_hint=improvement_hint,
                        ))
                        stored_test_result_details.append({
                            "test_number": idx,
                            "passed": False,
                            "is_hidden": is_hidden,
                            "points": tc_points,
                            "points_earned": 0,
                            "status": "failed",
                            "input": test_input,
                            "expected_output": expected_output,
                            "actual_output": None,
                            "error": failure_error,
                            "improvement_hint": improvement_hint,
                        })

            # Determine execution status
            execution_status = derive_execution_status(
                syntax_valid=syntax_valid,
                has_runtime_error=has_runtime_error,
                has_timeout=has_timeout,
            )

            # Calculate score using the coding rubric so syntax-valid code gets
            # partial credit even when output is not fully correct.
            score_percentage = calculate_coding_score_percentage(
                syntax_valid=syntax_valid,
                execution_status=execution_status,
                tests_passed=tests_passed,
                points_earned=points_earned,
                points_total=points_total,
            )

            # Save submission to database
            try:
                apply_coding_judgement_to_question(
                    question,
                    code_submission=submission.code,
                    language=submission.language,
                    code_input=submission.code_input,
                    syntax_valid=syntax_valid,
                    execution_status=execution_status,
                    test_results=test_results,
                    stored_test_result_details=stored_test_result_details,
                    tests_passed=tests_passed,
                    points_earned=points_earned,
                    points_total=points_total,
                    lock_answer=True,
                )
                await tenant_db.commit()
                print(f"[CODE_SUBMIT] Question {submission.question_id}: {tests_passed}/{len(test_cases)} tests, {points_earned}/{points_total} pts ({round(score_percentage, 1)}%), syntax={syntax_valid}")
            except Exception as e:
                print(f"[CODE_SUBMIT] Error saving submission: {e}")
                import traceback
                traceback.print_exc()
                await tenant_db.rollback()

            # Return results
            return CodeSubmissionResponse(
                success=True,
                tests_passed=tests_passed,
                tests_total=len(test_cases),
                points_earned=points_earned,
                points_total=points_total,
                test_results=test_results,
                score_percentage=round(score_percentage, 2),
                syntax_valid=syntax_valid,
                execution_status=execution_status,
                message=f"{tests_passed}/{len(test_cases)} tests passed | {points_earned}/{points_total} points ({round(score_percentage, 1)}%)"
            )

        except Exception as e:
            print(f"[CODE_SUBMIT] Error: {e}")
            import traceback
            traceback.print_exc()
            return CodeSubmissionResponse(
                success=False,
                tests_passed=0,
                tests_total=0,
                test_results=[],
                score_percentage=0.0,
                message="Submission failed",
                error=str(e)
            )


def _get_file_extension(language: str) -> str:
    """Get file extension for language"""
    extensions = {
        "python": "py",
        "python3": "py",
        "javascript": "js",
        "js": "js",
        "java": "java",
        "cpp": "cpp",
        "c++": "cpp",
        "c": "c",
        "go": "go",
        "rust": "rs",
        "typescript": "ts",
        "ts": "ts",
        "ruby": "rb",
        "php": "php",
        "csharp": "cs",
        "cs": "cs",
        # Added missing languages
        "kotlin": "kt",
        "swift": "swift",
        "sql": "sql",
    }
    return extensions.get(language, "txt")


# ==================== CLEANUP JOB ====================

@router.post("/admin/cleanup-stale-attempts")
async def cleanup_stale_attempts():
    """
    Cleanup stale attempts that were never started.
    This should be called by a scheduled job (e.g., every 10 minutes).

    Deletes attempts where:
    - status is 'pending_system_check' or 'ready' or 'generation_failed'
    - created more than 15 minutes ago
    - never started (started_at is NULL)
    """
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant

    cleanup_count = 0
    stale_threshold = tz_now() - timedelta(minutes=15)

    print(f"[CLEANUP] Starting cleanup of stale attempts older than {stale_threshold}")

    try:
        async with AsyncSessionLocal() as db:
            # Get all active tenants
            result = await db.execute(
                select(Tenant).where(Tenant.status == "ACTIVE")
            )
            tenants = result.scalars().all()

            for tenant in tenants:
                try:
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        tenant.database_name,
                        tenant.schema_name,
                        tenant.database_host,
                        tenant.database_port,
                        "SCHEMA" if tenant.schema_name else "DATABASE",
                    ) as tenant_db:
                        # Find stale attempts
                        stale_result = await tenant_db.execute(
                            select(AssessmentAttempt)
                            .where(
                                AssessmentAttempt.status.in_(["pending_system_check", "ready", "generation_failed"]),
                                AssessmentAttempt.started_at.is_(None),
                                AssessmentAttempt.created_at < stale_threshold
                            )
                        )
                        stale_attempts = stale_result.scalars().all()

                        for attempt in stale_attempts:
                            # Delete associated questions first (cascade should handle this but being explicit)
                            await tenant_db.execute(
                                select(AssessmentQuizAns)
                                .where(AssessmentQuizAns.attempt_id == attempt.id)
                            )

                            # Mark as abandoned instead of deleting (for audit trail)
                            attempt.status = "abandoned"
                            cleanup_count += 1

                            print(f"[CLEANUP] Marked attempt {attempt.id} as abandoned in tenant {tenant.name}")

                        await tenant_db.commit()

                except Exception as tenant_error:
                    print(f"[CLEANUP] Error processing tenant {tenant.name}: {tenant_error}")
                    continue

        print(f"[CLEANUP] Completed. Cleaned up {cleanup_count} stale attempts.")
        return {"success": True, "cleaned_up": cleanup_count, "message": f"Cleaned up {cleanup_count} stale attempts"}

    except Exception as e:
        print(f"[CLEANUP] Error during cleanup: {e}")
        return {"success": False, "error": str(e)}


@router.post("/admin/retry-scoring/{attempt_id}")
async def retry_scoring(attempt_id: str, request: Request):
    """
    Admin endpoint to manually re-trigger scoring for a failed attempt.
    Use this when scoring has failed and needs to be retried.

    This is for production use when automatic retries have been exhausted.
    """
    print(f"[ADMIN] Manual scoring retry requested for attempt {attempt_id}")

    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Missing tenant database parameters")

    try:
        attempt_uuid = UUID(attempt_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid attempt_id format")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Get attempt with invitation
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .options(joinedload(AssessmentAttempt.invitation))
                .where(AssessmentAttempt.id == attempt_uuid)
            )
            attempt = attempt_result.unique().scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=404, detail="Attempt not found")

            if not attempt.invitation:
                raise HTTPException(status_code=400, detail="Attempt has no associated invitation")

            # Check if results already exist
            result_check = await db.execute(
                select(AssessmentResult)
                .where(AssessmentResult.attempt_id == attempt_uuid)
            )
            existing_result = result_check.scalar_one_or_none()

            # Allow re-scoring if existing result is an error or has pass_status="error"
            if existing_result:
                if existing_result.pass_status == "error" or existing_result.overall_score == 0:
                    # Delete the error result to allow re-scoring
                    print(f"[ADMIN] Deleting error result for attempt {attempt_id} to allow re-scoring")
                    await db.execute(
                        delete(AssessmentResult).where(AssessmentResult.attempt_id == attempt_uuid)
                    )
                    await db.commit()
                else:
                    return {
                        "success": False,
                        "message": "Valid results already exist for this attempt",
                        "overall_score": existing_result.overall_score,
                        "pass_status": existing_result.pass_status,
                    }

            # Start background scoring task
            print(f"[ADMIN] Starting manual scoring retry for attempt {attempt_id}")

            asyncio.create_task(
                run_background_scoring(
                    attempt_id=attempt.id,
                    invitation_id=attempt.invitation.id,
                    assessment_id=attempt.invitation.assessment_id,
                    tenant_db_name=tenant_db_name,
                    tenant_schema=tenant_schema,
                    tenant_host=tenant_host,
                    tenant_port=int(tenant_port) if tenant_port else None,
                    isolation_type=isolation_type,
                    task_retry=0,  # Reset retry counter
                    max_task_retries=1,  # Cost-optimized: 2 task attempts max
                )
            )

            return {
                "success": True,
                "message": "Scoring retry initiated. Check back shortly for results.",
                "attempt_id": str(attempt_id),
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[ADMIN] Error retrying scoring: {e}")
        raise HTTPException(status_code=500, detail=str(e))
