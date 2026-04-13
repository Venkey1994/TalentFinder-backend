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
    next_action: Literal["deepen", "simplify", "refocus", "move_next_skill", "continue_same_skill"] = "move_next_skill"
    next_depth: Literal["higher", "lower", "same"] = "same"
    target_skill: str = ""
    target_cluster: str = ""
    # Additional skills assessed in the same answer (when the question covers 2-3 skills).
    # Each entry: {"skill": "<exact skill name>", "score": 0.0-10.0}
    additional_skills: list = Field(default_factory=list)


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
    current_cluster_id: Optional[str] = None  # which cluster is being asked — drives panel highlight
    current_skill: Optional[str] = None        # primary skill being asked — drives per-skill highlight
    current_skills: list[str] = Field(default_factory=list)  # all target skills for this question (multi-skill)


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
    skipped: list[str] = Field(default_factory=list)
    uncovered: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    total_questions: int = 0
    questions_asked: int = 0
    hr_topics: Optional[dict[str, str]] = None
    clusters: list[dict] = Field(default_factory=list)  # all clusters for live panel


class IDKDetectedMessage(BaseModel):
    """Sent to frontend when the detector identifies an IDK (I-don't-know) response."""
    type: Literal["idk_detected"] = "idk_detected"
    skill_name: str = ""
    cluster_id: str = ""
    skill_id: str = ""
    response_excerpt: str = ""   # first 120 chars of the response for context


class SkillStateChangedMessage(BaseModel):
    """Sent to frontend when a skill transitions to a new CoverageState."""
    type: Literal["skill_state_changed"] = "skill_state_changed"
    cluster_id: str = ""
    skill_id: str = ""
    skill_name: str = ""
    previous_state: str = ""
    new_state: str = ""
    score: float = 0.0
    evidence: list[str] = Field(default_factory=list)


class ClusterCompletedMessage(BaseModel):
    """Sent to frontend when a cluster (round) is marked complete."""
    type: Literal["cluster_completed"] = "cluster_completed"
    cluster_id: str = ""
    cluster_name: str = ""
    completion_reason: str = ""
    coverage_percentage: float = 0.0
    next_cluster_id: Optional[str] = None
    next_cluster_name: Optional[str] = None


class SectionTransitionMessage(BaseModel):
    """Sent to frontend when the interview moves from one cluster to the next (AIU40)."""
    type: Literal["section_transition"] = "section_transition"
    message: str
    from_cluster: str
    to_cluster: str
    pause_seconds: int = 3


class MHSOverflowMessage(BaseModel):
    """Sent to frontend when MHS borrows time from NHS or HR (AIU61)."""
    type: Literal["mhs_overflow"] = "mhs_overflow"
    borrowed_seconds: int
    source: Literal["nhs", "hr"]


class CoverageMapUpdateMessage(BaseModel):
    """Full coverage map snapshot — sent after significant state changes."""
    type: Literal["coverage_map_update"] = "coverage_map_update"
    clusters: dict = Field(default_factory=dict)   # serialised SkillCoverageMap.to_dict()["clusters"]
    summary: dict = Field(default_factory=dict)    # {covered, partially_covered, weak, uncovered} counts


# ── Response Analysis + Question Flow Message Models (AIU39, AIU47-51, AIU72) ──

class SkipRequestMessage(BaseModel):
    """Sent by candidate to request skipping the current question (AIU39)."""
    type: Literal["skip_request"] = "skip_request"
    question_id: str


class SkipAcceptedMessage(BaseModel):
    """Sent to frontend when a skip request is accepted (AIU39)."""
    type: Literal["skip_accepted"] = "skip_accepted"
    skip_count: int
    max_skips: int
    remaining_skips: int
    message: str


class SkipRejectedMessage(BaseModel):
    """Sent to frontend when a skip request is rejected (max skips reached) (AIU39)."""
    type: Literal["skip_rejected"] = "skip_rejected"
    reason: str
    message: str


class RepeatRequestMessage(BaseModel):
    """Sent to frontend when unclear speech is detected and a repeat is requested (AIU72)."""
    type: Literal["repeat_request"] = "repeat_request"
    prompt: str


class UnclearSpeechMessage(BaseModel):
    """Sent to frontend when speech is too unclear to process even after a repeat (AIU72)."""
    type: Literal["unclear_speech"] = "unclear_speech"
    acknowledgment: str
