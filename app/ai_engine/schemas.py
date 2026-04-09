"""Pydantic models for AI Interview engine — evaluator results and WebSocket messages."""

from typing import Literal, Optional
from pydantic import BaseModel, Field


# ── Evaluator Results ─────────────────────────────────────────────────────────

class EvaluatorResult(BaseModel):
    """Timed/fixed mode per-turn evaluation result."""
    topic: str = "general"
    score: int = Field(default=3, ge=1, le=5)
    strength: Literal["strong", "average", "weak"] = "average"
    one_line_note: str = ""


class EvaluatorResultFlexible(BaseModel):
    """Flexible mode per-turn evaluation result — superset of EvaluatorResult.

    Score is 0–10 (document spec) — conversational mode uses direct 0–10 from the LLM
    so recruiters and internal logic both work on the same scale without conversion.
    Timed/fixed mode (EvaluatorResult) keeps the 1–5 internal scale unchanged.
    """
    topic: str = "general"
    score: float = Field(default=5.0, ge=0.0, le=10.0)
    strength: Literal["strong", "average", "weak"] = "average"
    one_line_note: str = ""
    alignment: int = Field(default=4, ge=1, le=5)
    is_complete: bool = True
    missing_aspects: str = ""


# ── Timed Mode Follow-Up Decision ─────────────────────────────────────────────

class TimedFollowUpDecision(BaseModel):
    """Follow-up decision injected as [SYSTEM] into Linda's context in timed mode.

    Built from EvaluatorResult + remaining slot time after each candidate answer.
    Linda reads this and decides whether to ask a follow-up or move to next question.
    """
    should_follow_up: bool
    focus_aspect: str = ""         # skill/topic to probe ("" when no follow-up)
    reason: Literal["weak_answer", "incomplete", "sufficient", "no_time"]
    remaining_seconds: int         # seconds left in the current 2-min slot


# ── WebSocket Outbound Message Models ─────────────────────────────────────────

class QuestionTimerStartedMessage(BaseModel):
    """Sent to frontend when a question timer (or follow-up continuation) starts."""
    type: Literal["question_timer_started"] = "question_timer_started"
    seconds: int                   # candidate window: full slot for main Q, remaining for follow-up
    total_seconds: int             # always QUESTION_DURATION_SECONDS (120)
    linda_spoke_seconds: int       # how long Linda spoke (deducted from slot for main Q)
    is_follow_up: bool = False     # True → frontend keeps timer running, no restart
    is_clarification: bool = False # True → frontend pauses per-question timer display
    question_number: int
    total_questions: int
    global_remaining_seconds: Optional[int] = None  # snap global timer to this on new question
    timer_state: dict = Field(default_factory=dict)


class QuestionTimerExpiredMessage(BaseModel):
    """Sent to frontend when the backend hard-expires a question timer (Phase 2)."""
    type: Literal["question_timer_expired"] = "question_timer_expired"
    question_number: int
    source: Literal["backend_auto", "frontend_fallback", "silence_skip"] = "backend_auto"


class SilenceDetectedMessage(BaseModel):
    """Sent to frontend when candidate has been silent for NUDGE_SILENCE_SECONDS."""
    type: Literal["silence_detected"] = "silence_detected"
    seconds_elapsed: int


class QuestionTimerNudgeMessage(BaseModel):
    """Sent to frontend at Phase 1 silence nudge."""
    type: Literal["question_timer_nudge"] = "question_timer_nudge"
    seconds_elapsed: int
    seconds_remaining: int


class SkillCoverageUpdateMessage(BaseModel):
    """Sent to frontend after each evaluator run to refresh the coverage panel."""
    type: Literal["skill_coverage_update"] = "skill_coverage_update"
    round: str = ""
    round_name: str = ""
    covered: list[str] = Field(default_factory=list)
    medium_covered: list[str] = Field(default_factory=list)
    low_covered: list[str] = Field(default_factory=list)
    uncovered: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    total_questions: int = 0
    questions_asked: int = 0
    hr_topics: Optional[dict[str, str]] = None
