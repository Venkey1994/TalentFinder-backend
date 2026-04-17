"""WebSocket connection and session management for AI interviews."""

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any, Set
from collections import deque
from datetime import datetime
from app.utils.tz import tz_now

from app.ai_engine.prompts import (
    build_time_message,
    build_evaluator_summary_context,
    build_sentiment_summary_context,
    build_round_start_message,
    build_round_transition_message,
    build_round_warning_message,
    build_all_rounds_complete_message,
    ROUND_DISPLAY_NAMES,
    compute_timed_q_distribution,
)


@dataclass
class InterviewSession:
    """
    Maintains state for a single interview session.

    The agent (Linda) is fully autonomous — she manages rounds, questions,
    follow-ups, and pacing herself. The system's only interventions are:
    1. Time milestone messages (injected into conversation)
    2. Hard stop when max_duration is reached
    """

    session_id: str
    created_at: datetime = field(default_factory=tz_now)

    # TalentFlow context
    interview_id: Optional[str] = None
    tenant_id: Optional[str] = None
    db_name: Optional[str] = None
    schema_name: Optional[str] = None
    db_host: Optional[str] = None
    db_port: Optional[int] = None

    # Actual moment the interview began (DB interview.started_at), NOT the WS
    # connection time. On reconnects `created_at` is fresh while this stays
    # pinned — used for all duration math so the 30-min cutoff tracks the
    # original start, not the latest reconnect.
    interview_started_at: Optional[datetime] = None

    # Interview context (kept for scoring/evaluation after interview)
    position: str = ""
    experience_level: str = ""
    jd_skills: List[str] = field(default_factory=list)
    special_instructions: str = ""
    candidate_name: str = ""
    candidate_email: str = ""
    candidate_skills: List[str] = field(default_factory=list)

    # Conversation state
    conversation_history: List[Dict[str, Any]] = field(default_factory=list)
    current_question: str = ""
    question_count: int = 0

    # Audio buffering
    audio_buffer: Any = field(default_factory=lambda: deque(maxlen=100))
    current_transcript: str = ""

    # Speaking state
    is_user_speaking: bool = False
    is_ai_speaking: bool = False
    silence_frames: int = 0

    # Pipeline control
    asr_task: Optional[asyncio.Task] = None
    llm_task: Optional[asyncio.Task] = None
    tts_task: Optional[asyncio.Task] = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)

    # Interview closing state
    closing_initiated: bool = False
    closing_reason: Optional[str] = None
    post_closing_turns: int = 0          # turns after closing initiated
    # Frontend-requested session pause (fullscreen exit). While true, the WS
    # router skips silence clocks and Linda won't auto-progress. The backend
    # wall-clock still ticks via get_elapsed_minutes — the session DOES NOT
    # pause in terms of total duration; this flag is about not firing new
    # silence / auto-skip tasks during the fullscreen-exit blocker.
    session_paused: bool = False
    max_questions: int = 10
    max_duration_minutes: int = 20
    is_flexible: bool = False  # flexible mode = no time limit

    # Consecutive skip tracking — accelerate round if candidate can't answer
    consecutive_skips: int = 0

    # Round config (kept for post-interview scoring, agent manages transitions)
    rounds_config: List[Dict] = field(default_factory=list)

    # Time milestone tracking — system sends these to agent during interview
    _warned_15min: bool = False
    _warned_5min: bool = False
    _warned_3min: bool = False
    _time_up_sent: bool = False
    # Flexible mode: early HR trigger fired once when ≤5 min remain [#13]
    _flex_hr_triggered: bool = False
    # Flexible mode: True once 30-min base time expires and 5-min buffer is active
    is_in_buffer: bool = False
    # Flexible mode: whether the 5-min buffer is enabled (recruiter config toggle)
    buffer_enabled: bool = True

    # Flexible mode only: accumulated candidate speaking time (seconds).
    # Linda's speech, silence between turns, and processing time are NOT counted —
    # only the window from `listening_started` to `listening_ended` per turn.
    # Fixed/timed mode: never incremented — uses wall-clock time instead.
    candidate_speaking_seconds: float = 0.0
    _candidate_speaking_start: Optional[float] = None  # monotonic timestamp, None when idle

    # Round-level time tracking — backend tracks per-round budgets and signals
    _greeting_delivered: bool = False
    _first_user_response_received: bool = False
    current_round_index: int = -1          # -1 = greeting phase
    round_start_time: Optional[datetime] = None
    round_start_speaking_minutes: Optional[float] = None
    round_question_count: int = 0
    round_budgets: List[Dict] = field(default_factory=list)
    _warned_round_2min: bool = False
    _warned_round_low_time_cover: bool = False
    _all_rounds_completed: bool = False
    _over_budget_nudged: bool = False   # one-time urgency nudge when q-budget exhausted mid-rounds

    # Evaluation scores (populated after interview ends)
    evaluations: List[Dict[str, Any]] = field(default_factory=list)

    # Evaluator state (per-turn background evaluator)
    evaluator_results: List[Dict] = field(default_factory=list)
    topics_covered: List[str] = field(default_factory=list)
    topic_coverage: Dict[str, str] = field(default_factory=dict)  # topic → "not_started"|"partially_covered"|"completed"
    _topic_mention_count: Dict[str, int] = field(default_factory=dict)  # topic → count of evaluator mentions
    last_context_injection_at_question: int = 0

    # Sentiment state (per-turn background sentiment analyzer)
    sentiment_results: List[Dict] = field(default_factory=list)
    last_sentiment_injection_at_question: int = 0

    # Proctoring state
    proctoring_alerts: List[Dict] = field(default_factory=list)
    high_severity_count: int = 0
    MAX_HIGH_SEVERITY_VIOLATIONS: int = 5

    # ── Timed mode — 2 min per question ──
    timed_mode: bool = False  # True for fixed-duration (non-flexible) interviews
    question_duration_seconds: int = 120  # 2 min per question

    # Wall-clock monotonic timestamp when current question timer started.
    # None = timer is not running.
    question_start_time: Optional[float] = None

    # ── Skill coverage — tracks per-skill coverage across all rounds ──
    # Maps: skill_name → "not_started" | "medium" | "covered"
    # "medium" = score 3 (average answer — good enough to move on)
    # "covered" = score 4-5 (strong/thorough answer)
    # Populated from round budgets; updated by background evaluator.
    skill_coverage_map: Dict[str, str] = field(default_factory=dict)

    # Maps: skill_name → "must_have" | "nice_to_have"
    # Derived from which round type the skill belongs to.
    skill_priority_map: Dict[str, str] = field(default_factory=dict)

    # Structured conversational skill map used by the evaluation engine,
    # question generation, and runtime flow control.
    # skill_name → {
    #   skill_name, cluster_name, cluster_priority, category, round_type,
    #   legacy_status, coverage_status, related_skills, related_clusters,
    #   transitions[]
    # }
    skill_map: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # Cluster runtime state built from the finalized cluster config.
    # cluster_name → {
    #   cluster_name, category, priority, skill_names[],
    #   status, completion_ratio, completed_skill_count, total_skills,
    #   related_clusters[]
    # }
    cluster_state_map: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # Flexible mode only: maps skill_name → cluster_name (e.g. "Backend Architecture")
    # Built from mth_clusters / nth_clusters in special_instructions at session start.
    # Fixed/timed mode: never populated.
    skill_cluster_map: Dict[str, str] = field(default_factory=dict)

    # Flexible mode only: maps skill_name → cluster priority (1–5, higher = more important)
    # Fixed/timed mode: never populated.
    skill_cluster_priority_map: Dict[str, int] = field(default_factory=dict)

    # skill_name → related skill names inferred from shared keywords / cluster relationships
    related_skill_map: Dict[str, List[str]] = field(default_factory=dict)

    # Nice-to-have skills mentioned during Must-Have rounds are explicitly tracked
    # as deferred so the NHS phase can prioritize them later without deep-diving now.
    deferred_nice_to_have_skills: Set[str] = field(default_factory=set)

    # Flexible mode: tracks which skills have already had a deep dive question
    # triggered — prevents repeating deep dives on the same concept. [Task 20]
    # Fixed/timed mode: never populated.
    _deep_dived_skills: Set[str] = field(default_factory=set)

    # ── Coverage-event log (server-authoritative) ─────────────────────────
    # Buffered activity events (question asked / skill reached covered/medium/low).
    # Appended by emit_coverage_event() and flushed to the DB coverage_events JSONB
    # column by _save_coverage_events_to_db() after every evaluator run.
    # Replaces the previous frontend-driven POST /coverage-events writer so the
    # timeline stays consistent with ai_evaluation.skill_coverage_map.
    _pending_coverage_events: List[Dict[str, Any]] = field(default_factory=list)
    # Dedupe keys of already-emitted events in this session ("<qNum>|<skill>|<kind>").
    # Guarantees a given (qNum, skill, kind) is only emitted once — even across
    # evaluator retries, resumes, or WS reconnects within the same session.
    _emitted_coverage_event_keys: Set[str] = field(default_factory=set)

    # Per-question accumulated candidate answers (main + follow-up combined).
    # Cleared on each new main question; used by background evaluator so that
    # follow-up answers are scored in context of the full exchange, not in isolation.
    current_question_accumulated_answers: List[str] = field(default_factory=list)

    # Silence tracking
    last_audio_end_time: Optional[float] = None
    silence_nudge_sent: bool = False

    # ── Follow-up tracking (Timed Mode) ──
    # Tracks how many times Linda has spoken since the CURRENT main question started.
    # 0 = Linda just asked the main question; 1+ = follow-up exchanges are in progress.
    # Resets to 0 whenever a new main question begins (skip, round transition, or
    # when the evaluator detects a topic change).
    question_exchange_count: int = 0
    # Monotonic timestamp when the current MAIN question was first asked.
    # Used to calculate remaining follow-up time budget.
    question_main_start_time: Optional[float] = None
    # Separate slot-start timestamp that survives reset_exchange_count() so the
    # evaluator can still compute correct remaining follow-up time after end_turn
    # clears question_main_start_time.
    timed_slot_start_time: Optional[float] = None
    # The skill/topic Linda is asking about in the CURRENT 2-min slot.
    # Set when a new main question starts; used to avoid wrongly marking the
    # NEXT skill as skipped when this slot's timer expires.
    current_slot_skill: str = ""

    # Monotonic timestamp when Linda started speaking the CURRENT question.
    # Set in _speak() → used by _start_question_timer to deduct Linda's speech
    # duration from the 2-min candidate window so total slot = exactly 2 min.
    linda_speaking_start_time: Optional[float] = None

    # ── Conditional follow-up gate (Req 11) ──
    # True once a cross-cluster follow-up has been triggered for the current
    # main question.  Resets when start_main_question() / reset_exchange_count()
    # is called so only ONE conditional follow-up fires per question.
    follow_up_triggered_this_question: bool = False

    # ── Flexible mode follow-up state tracking ──
    # Tracks the most recent follow-up hint injected by the evaluator so the
    # next evaluator run can detect it is a follow-up answer and inject a
    # transition message (move on / probe deeper) based on coverage change.
    # Cleared when a follow-up answer is evaluated or a new main question starts.
    # Fixed/timed mode: never populated.
    flexible_followup_skill: str = ""   # exact skill name the follow-up targeted
    flexible_followup_type: str = ""    # "deeper" | "incomplete" | "misaligned" | ""
    flexible_followup_missing_aspects: str = ""  # exact missing gap for incomplete follow-up

    # Flexible mode only: tracks the skill for which a DEEP DIVE was just triggered.
    # Set when Step A2 fires the deep dive [SYSTEM] message; read on the NEXT evaluator
    # run to inject a "DEEP DIVE RESULT" transition message (AC9: outcome-based continuation).
    # Cleared when the result is processed or a new main question starts.
    # Fixed/timed mode: never populated.
    flexible_deepdive_skill: str = ""    # exact skill name the deep dive targeted
    flexible_deepdive_old_coverage: str = ""  # coverage level BEFORE the deep dive answer

    # ── Flexible mode adaptive next-question control ──
    # Explicit runtime instruction derived from the evaluator and consumed by the
    # next-question generation path. This prevents the LLM from inferring depth
    # changes loosely from score bands alone.
    flexible_adaptive_target_skill: str = ""
    flexible_adaptive_target_cluster: str = ""
    flexible_adaptive_next_action: str = ""   # deepen | simplify | refocus | move_next_skill | continue_same_skill
    flexible_adaptive_next_depth: str = ""    # higher | lower | same

    # ── Flexible mode long answer batch processing results ──
    # Stores per-batch analysis results for the most recent long answer (>= 300 chars).
    # Each entry: {batch_num, char_count, skills_detected, intent, clarification_type, off_topic}
    # Overwritten each time a long answer is processed. Used for analytics/debugging.
    # Fixed/timed mode: never populated.
    flexible_long_answer_batch_results: List[Dict] = field(default_factory=list)
    # Live incremental batch state for the CURRENT candidate answer in flexible mode.
    # Populated batch-by-batch while the candidate is still speaking.
    flexible_live_answer_batches: List[Dict[str, Any]] = field(default_factory=list)
    flexible_live_answer_text: str = ""
    flexible_live_answer_total_chars: int = 0
    flexible_live_answer_skill_accumulated: Dict[str, str] = field(default_factory=dict)
    flexible_live_answer_off_topic_streak: int = 0
    flexible_live_answer_batch_index: int = 0
    flexible_live_answer_primary_skill: str = ""
    flexible_live_answer_has_clarification: bool = False
    flexible_live_answer_has_question_to_interviewer: bool = False
    flexible_live_answer_decision: str = ""  # "continue" | "intervene" | "conclude"
    flexible_live_answer_reason: str = ""
    flexible_long_answer_move_on_skill: str = ""

    # ── Flexible mode clarification tracking (AIU93) ──
    # Counts clarification requests from the candidate in flexible mode.
    # Per-question count resets with reset_exchange_count() on each new main question.
    # Total count is interview-wide (never resets) — used for analytics.
    # Fixed/timed mode: never incremented.
    flexible_clarification_count: int = 0    # clarifications on current question
    flexible_total_clarifications: int = 0   # total across entire interview

    # Skill the candidate last asked a clarification for. While this is non-empty,
    # the next-action builder must anchor to this skill — Linda must rephrase the
    # SAME question, not drift to another skill. Cleared when the candidate's
    # answer to the rephrased question comes in.
    pending_clarification_skill: str = ""

    # ── Flexible mode follow-up question count (per main question) ──
    # Tracks how many follow-up questions Linda has asked for the current main question.
    # Resets in start_main_question() when a new main question begins.
    # When this reaches 3, no more follow-up hints are injected — Linda must move on.
    # Fixed/timed mode: never incremented.
    flexible_followup_count: int = 0    # follow-ups asked for current main question

    # ── Candidate response tracking ──
    # Set to True as soon as the candidate starts answering (end_turn received).
    # Used to suppress silence nudges (25s / 45s) once the candidate is actively
    # engaging — the 2-minute hard deadline still fires regardless.
    # Resets at the start of each new main question.
    question_candidate_responded: bool = False

    # Timed mode: set True when the candidate asked for clarification so that
    # add_assistant_message() skips the question_count increment (same question repeats).
    timed_clarification_pending: bool = False
    # Set to True when timed_clarification_pending is cleared (in add_assistant_message)
    # so _start_question_timer can read it AFTER the flag has already been consumed.
    timed_last_was_clarification: bool = False

    # Timed mode: set True when the evaluator decides a follow-up is needed so that
    # add_assistant_message() skips the question_count increment — a follow-up is
    # part of the same 2-min slot, NOT a new question.
    timed_followup_pending: bool = False

    # Timed mode: set True when a follow-up is triggered for the CURRENT 2-min slot.
    # Unlike question_exchange_count (zeroed by reset_exchange_count on every end_turn),
    # this flag persists across the end_turn boundary so the evaluator running on the
    # FOLLOW-UP ANSWER can detect "already had one follow-up" and not trigger another.
    # Cleared only in start_main_question() when a genuine new question begins.
    timed_slot_had_followup: bool = False

    # Count of consecutive empty/invalid transcripts for the current question.
    # After 2 failures Linda skips rather than repeating "sorry I couldn't hear".
    empty_transcript_count: int = 0

    # ── Per-skill question counter (timed mode) ──
    # Tracks how many evaluator-confirmed questions have been asked per skill.
    # When a skill reaches 2 questions, a [SYSTEM] message forces Linda to move on.
    # Resets at round transitions via reset_round_question_count().
    questions_per_skill: Dict[str, int] = field(default_factory=dict)

    # ── Per-question metadata log ──
    # Populated during the interview; stored to DB on finalisation (Req 17).
    question_history: List[Dict[str, Any]] = field(default_factory=list)

    def add_user_message(
        self,
        content: str,
        raw_content: str = None,
        question_id: str = None,
        language: str = None,
    ) -> None:
        """Add a user message to conversation history (AIU71).

        content:     corrected/enhanced transcript (shown to LLM + UI)
        raw_content: original ASR text before enhancement — always stored
        question_id: e.g. "Q3" — links response to the question that prompted it
        language:    language the candidate responded in (e.g. "English (US)")
        """
        entry: Dict[str, Any] = {
            "role": "user",
            "content": content,
            "raw_content": raw_content if raw_content is not None else content,
            "timestamp": tz_now().isoformat(),
        }
        if question_id:
            entry["question_id"] = question_id
        if language:
            entry["language"] = language
        # Fix 5: if the per-question timer already expired when this answer
        # arrives, tag the entry so scoring can make a deterministic choice
        # (accept / discount / flag) instead of silently crediting a late
        # answer. The flag is cleared every new main question.
        if getattr(self, "question_timer_expired_for_answer", False):
            entry["post_expiry"] = True
        self.conversation_history.append(entry)

    def add_assistant_message(self, content: str) -> None:
        """Add an assistant message to conversation history.

        First assistant message = greeting (does not count as a question).
        Subsequent messages increment both question_count and round_question_count.
        """
        self.conversation_history.append({
            "role": "assistant",
            "content": content,
            "timestamp": tz_now().isoformat(),
        })
        self.current_question = content

        if not self._greeting_delivered:
            # First assistant message is the greeting — don't count it
            self._greeting_delivered = True
        elif not self.closing_initiated:
            if self.timed_clarification_pending:
                # Candidate asked for clarification — Linda rephrases the same question.
                # Do NOT increment question_count or round_question_count; the question
                # number stays the same and the frontend shows a fresh 2-min timer.
                self.timed_clarification_pending = False
                self.timed_last_was_clarification = True
            elif self.timed_followup_pending:
                # Evaluator decided a follow-up is needed — this is Linda's follow-up
                # question, still part of the same 2-min slot.
                # Do NOT increment question_count — it is NOT a new question.
                self.timed_followup_pending = False
            else:
                # New main question — count it.
                self.question_count += 1
                self.round_question_count += 1

                # ── Hard cap guard (belt-and-suspenders) ──────────────
                # If this increment pushed us past planned_questions, force
                # a round transition at the NEXT check_round_milestones call.
                # Without this, production saw 17Q in a round with planned=8
                # because check_round_milestones was sometimes not called
                # between consecutive Linda utterances (silence skips, etc).
                if (
                    self.timed_mode
                    and self.current_round_index >= 0
                    and self.round_budgets
                    and self.current_round_index < len(self.round_budgets)
                ):
                    _cur = self.round_budgets[self.current_round_index]
                    _planned = _cur.get("planned_questions", 0)
                    if _planned > 0 and self.round_question_count > _planned:
                        print(
                            f"[Rounds] WARN: round_question_count ({self.round_question_count}) "
                            f"exceeded planned_questions ({_planned}) for {_cur.get('display_name')}. "
                            f"Clamping and forcing transition on next check."
                        )
                        # Clamp so transition trigger fires cleanly
                        self.round_question_count = _planned

    def add_system_message(self, content: str) -> None:
        """Add a system time message to conversation history.

        These are time milestone messages that the agent reads and uses
        to manage pacing. Never mentioned to the candidate.
        """
        self.conversation_history.append({
            "role": "system",
            "content": content,
            "timestamp": tz_now().isoformat(),
        })

    def add_interstitial_assistant_message(self, content: str, kind: str = "silence_nudge") -> None:
        """Append an interstitial utterance Linda spoke outside the LLM pipeline.

        Used for hardcoded strings like the silence-phase "Are you there?" prompt
        — these go through TTS only (not the LLM) so the normal add_assistant_message
        path never fires. That left them missing from:
          * conversation_transcript (DB) — so post-interview review was incomplete
          * the live chat UI — candidate saw nothing in the transcript panel

        This helper appends the utterance with role=assistant (so it renders in
        the chat and persists to DB) plus an ``interstitial: True`` marker and a
        ``kind`` tag (e.g. "silence_nudge", "clarification_ack") so downstream
        consumers can filter them out of "questions asked" counts.

        IMPORTANT: unlike add_assistant_message, this does NOT increment
        ``question_count`` or ``round_question_count``. Interstitials are not
        questions.
        """
        self.conversation_history.append({
            "role": "assistant",
            "content": content,
            "timestamp": tz_now().isoformat(),
            "interstitial": True,
            "kind": kind,
        })

    def get_messages_for_llm(self) -> List[Dict[str, Any]]:
        """Get conversation history formatted for LLM API.

        Includes system time messages so the agent is aware of time.
        """
        return [
            {"role": msg["role"], "content": msg["content"]}
            for msg in self.conversation_history
        ]

    def cancel_generation(self) -> None:
        """Signal cancellation to all running tasks."""
        self.cancel_event.set()

    def reset_cancel(self) -> None:
        """Reset cancellation event for next turn."""
        self.cancel_event.clear()

    def is_cancelled(self) -> bool:
        """Check if generation is cancelled."""
        return self.cancel_event.is_set()

    def get_elapsed_minutes(self) -> float:
        """Get interview duration in minutes, measured from interview_started_at
        when available (survives reconnects), else from WS created_at."""
        anchor = self.interview_started_at or self.created_at
        delta = tz_now() - anchor
        return delta.total_seconds() / 60.0

    def check_time_milestones(self) -> Optional[str]:
        """Check if any time milestone messages should be sent to the agent.

        Returns a time message string or None. Only returns one message
        per call (highest priority first).
        """
        if self.closing_initiated:
            return None

        # Flexible mode: no time limits, skip all milestones
        if self.is_flexible:
            return None

        elapsed = self.get_elapsed_minutes()
        remaining = self.max_duration_minutes - elapsed

        # Priority 1: Time is up — hard stop
        if remaining <= 0 and not self._time_up_sent:
            self._time_up_sent = True
            return build_time_message("time_up")

        # Priority 2: 3-minute warning
        if remaining <= 3 and not self._warned_3min:
            self._warned_3min = True
            return build_time_message("warning_3min")

        # Priority 3: 5-minute warning
        if remaining <= 5 and not self._warned_5min:
            self._warned_5min = True
            return build_time_message("warning_5min")

        # Priority 4: 15-minute warning
        if remaining <= 15 and not self._warned_15min:
            self._warned_15min = True
            return build_time_message("warning_15min")

        return None

    def get_remaining_minutes(self) -> int:
        """Get remaining interview time in whole minutes."""
        if self.is_flexible:
            # Flexible mode: budget is candidate speaking time, not wall-clock
            elapsed = self.get_candidate_speaking_minutes()
            total = self.max_duration_minutes or 30
            return max(0, int(total - elapsed))
        elapsed = self.get_elapsed_minutes()
        return max(0, int(self.max_duration_minutes - elapsed))

    # ── Candidate speaking time tracking (Flexible mode only) ──

    def start_candidate_speaking_timer(self) -> None:
        """Record when candidate starts speaking. Flexible mode only.

        Called when `listening_started` fires (ASR begins collecting audio).
        Fixed/timed mode: no-op — wall-clock time is used there instead.
        """
        if self.is_flexible:
            self._candidate_speaking_start = time.monotonic()

    def stop_candidate_speaking_timer(self) -> None:
        """Accumulate candidate speaking duration. Flexible mode only.

        Called when `listening_ended` fires (ASR collection complete).
        Fixed/timed mode: no-op.
        """
        if self.is_flexible and self._candidate_speaking_start is not None:
            elapsed = time.monotonic() - self._candidate_speaking_start
            self.candidate_speaking_seconds += elapsed
            self._candidate_speaking_start = None
            print(
                f"[FlexibleMode][SpeakTime] +{elapsed:.1f}s — "
                f"total candidate speaking: {self.candidate_speaking_seconds:.1f}s "
                f"({self.candidate_speaking_seconds / 60:.1f} min)"
            )

    def get_candidate_speaking_minutes(self) -> float:
        """Total accumulated candidate speaking time in minutes.

        Includes the currently-active speaking segment (if candidate is speaking now)
        so callers always get the up-to-date value even mid-turn.
        """
        total = self.candidate_speaking_seconds
        if self.is_flexible and self._candidate_speaking_start is not None:
            total += time.monotonic() - self._candidate_speaking_start
        return total / 60.0

    def _get_current_round_elapsed_minutes(self) -> float:
        """Elapsed minutes for the active round.

        Flexible/conversational mode uses candidate speaking time only.
        Timed mode continues to use wall-clock round time.
        """
        if self.is_flexible:
            if self.round_start_speaking_minutes is None:
                return 0.0
            return max(0.0, self.get_candidate_speaking_minutes() - self.round_start_speaking_minutes)

        if self.round_start_time:
            return max(0.0, (tz_now() - self.round_start_time).total_seconds() / 60.0)
        return 0.0

    # ── Structured skill / cluster mapping helpers ──

    @staticmethod
    def _legacy_to_structured_status(status: str) -> str:
        return {
            "not_started": "not_covered",
            "skipped": "skipped",
            "low": "low",
            "medium": "medium",
            "covered": "high",
        }.get(status or "not_started", "not_covered")

    @staticmethod
    def _structured_to_legacy_status(status: str) -> str:
        return {
            "not_covered": "not_started",
            "skipped": "skipped",
            "low": "low",
            "medium": "medium",
            "high": "covered",
        }.get(status or "not_covered", "not_started")

    @staticmethod
    def _coverage_rank(status: str) -> int:
        return {
            "not_started": 0,
            "not_covered": 0,
            "skipped": 1,   # skipped > not_started so it can be upgraded
            "low": 2,
            "medium": 3,
            "covered": 4,
            "high": 4,
        }.get(status or "not_started", 0)

    @staticmethod
    def _tokenize_mapping_text(value: str) -> set[str]:
        if not value:
            return set()
        tokens = set(re.findall(r"[a-z0-9#+.]{2,}", value.lower()))
        stop = {
            "and", "the", "for", "with", "such", "that", "this", "from",
            "into", "using", "use", "able", "ability", "work", "works",
            "skill", "skills", "experience",
        }
        return {t for t in tokens if t not in stop}

    def _ensure_skill_entry(
        self,
        skill: str,
        *,
        category: str,
        round_type: str,
        cluster_name: str = "",
        cluster_priority: int = 3,
    ) -> None:
        if not skill:
            return
        legacy_status = self.skill_coverage_map.get(skill, "not_started")
        entry = self.skill_map.get(skill)
        if not entry:
            entry = {
                "skill_name": skill,
                "cluster_name": cluster_name,
                "cluster_priority": cluster_priority,
                "category": category,
                "round_type": round_type,
                "legacy_status": legacy_status,
                "coverage_status": self._legacy_to_structured_status(legacy_status),
                "related_skills": [],
                "related_clusters": [],
                "transitions": [],
            }
            self.skill_map[skill] = entry
        else:
            entry["category"] = category or entry.get("category") or "must_have"
            entry["round_type"] = round_type or entry.get("round_type") or ""
            if cluster_name:
                entry["cluster_name"] = cluster_name
            if cluster_priority:
                entry["cluster_priority"] = cluster_priority
            entry["legacy_status"] = legacy_status
            entry["coverage_status"] = self._legacy_to_structured_status(legacy_status)

    def _rebuild_cluster_relationships(self) -> None:
        """Infer lightweight cross-cluster relationships from skill and cluster tokens."""
        cluster_tokens: Dict[str, set[str]] = {}
        for cluster_name, state in self.cluster_state_map.items():
            tokens = self._tokenize_mapping_text(cluster_name)
            for skill in state.get("skill_names", []):
                tokens |= self._tokenize_mapping_text(skill)
            cluster_tokens[cluster_name] = tokens

        self.related_skill_map = {skill: [] for skill in self.skill_map}
        for cluster_name, state in self.cluster_state_map.items():
            related_clusters = set()
            current_tokens = cluster_tokens.get(cluster_name, set())
            for other_name, other_state in self.cluster_state_map.items():
                if other_name == cluster_name:
                    continue
                overlap = current_tokens & cluster_tokens.get(other_name, set())
                if overlap:
                    related_clusters.add(other_name)
                    for skill in state.get("skill_names", []):
                        related = set(self.related_skill_map.get(skill, []))
                        related.update(
                            s for s in other_state.get("skill_names", [])
                            if s != skill
                        )
                        self.related_skill_map[skill] = sorted(related)

            state["related_clusters"] = sorted(related_clusters)
            for skill in state.get("skill_names", []):
                entry = self.skill_map.get(skill)
                if entry:
                    entry["related_skills"] = self.related_skill_map.get(skill, [])
                    entry["related_clusters"] = state["related_clusters"]

    def _recalculate_cluster_state(self, cluster_name: str) -> None:
        state = self.cluster_state_map.get(cluster_name)
        if not state:
            return
        skills = state.get("skill_names", [])
        if not skills:
            state["completion_ratio"] = 0.0
            state["completed_skill_count"] = 0
            state["status"] = "not_started"
            return
        medium_or_high = 0
        high_only = 0
        low_started = 0
        for skill in skills:
            legacy = self.skill_coverage_map.get(skill, "not_started")
            if legacy in ("skipped", "low", "medium", "covered"):
                low_started += 1
            if legacy in ("medium", "covered"):
                medium_or_high += 1
            if legacy == "covered":
                high_only += 1
        state["completion_ratio"] = round(medium_or_high / len(skills), 4)
        state["completed_skill_count"] = medium_or_high
        if high_only == len(skills):
            state["status"] = "completed"
        elif low_started > 0:
            state["status"] = "in_progress"
        else:
            state["status"] = "not_started"

    def _sync_skill_maps(
        self,
        skill: str,
        *,
        legacy_status: Optional[str] = None,
        reason: str = "",
    ) -> None:
        if not skill:
            return
        if legacy_status is None:
            legacy_status = self.skill_coverage_map.get(skill, "not_started")
        self.skill_coverage_map[skill] = legacy_status
        entry = self.skill_map.get(skill)
        if not entry:
            self._ensure_skill_entry(
                skill,
                category=self.skill_priority_map.get(skill, "must_have"),
                round_type="",
                cluster_name=self.skill_cluster_map.get(skill, ""),
                cluster_priority=self.skill_cluster_priority_map.get(skill, 3),
            )
            entry = self.skill_map.get(skill)
        if entry is None:
            return
        old_structured = entry.get("coverage_status", "not_covered")
        new_structured = self._legacy_to_structured_status(legacy_status)
        if old_structured != new_structured:
            entry.setdefault("transitions", []).append({
                "from": old_structured,
                "to": new_structured,
                "reason": reason or "runtime_update",
                "timestamp": tz_now().isoformat(),
            })
        entry["legacy_status"] = legacy_status
        entry["coverage_status"] = new_structured
        cluster_name = entry.get("cluster_name") or self.skill_cluster_map.get(skill, "")
        if cluster_name:
            self._recalculate_cluster_state(cluster_name)

    # ── Round tracking methods ──

    def initialize_round_budgets(self) -> None:
        """Initialize per-round budgets from enabled rounds config.

        Called once after session creation. Calculates planned questions
        per round (~1.5 min per Q+A cycle).

        Idempotent: if round_budgets is already populated (session resume,
        WS reconnect), return immediately — re-initializing would:
          1. Append duplicate rounds to the list (broken round progression).
          2. Recompute planned_questions from current remaining time instead
             of original total → question budget changes mid-interview
             (e.g. 8Q → 17Q as observed in production).
          3. Reset round_question_count accounting on the duplicate entries.

        Time boxing (conversational mode):
        Each round's time window is computed from its percentage of the total
        interview duration. Rounds are strictly time-boxed — the AI is only
        allowed to ask that round's questions within its allocated window.

        Buffer (when buffer_enabled=True, conversational mode only):
        The interview still starts with its normal 30-minute base duration.
        The optional 5-minute buffer begins only after the base duration ends.
        Buffer time must NOT be pre-added into per-round budgets, otherwise the
        interview behaves like it started at 35 minutes instead of 30.
        """
        # Idempotency guard — skip if already initialized (e.g. WS reconnect)
        if self.round_budgets:
            print(
                f"[Rounds] Skipping re-initialization — {len(self.round_budgets)} budgets "
                f"already present (session resume detected)"
            )
            return

        enabled_rounds = self.get_enabled_rounds()
        if not enabled_rounds:
            return

        # Static question budget for timed mode — falls back to computed distribution
        # if planned_questions is not set in the round config.
        _enabled_types = [r.get("type", "general") for r in enabled_rounds]
        _timed_q_dist = compute_timed_q_distribution(_enabled_types) if self.timed_mode else {}

        _total_dur = self.max_duration_minutes or 30

        for i, r in enumerate(enabled_rounds):
            raw_type = r.get("type", "general")
            duration = r.get("duration_minutes", 0)
            pct = r.get("percentage", 0)
            # Timed mode: always use the computed distribution (8 MHS + 4 NHS + 3 HR = 15)
            # as the authoritative source. The DB-stored planned_questions may be stale
            # (e.g. saved from an older config version or wrong cluster count), so we
            # NEVER trust it as the primary value — only use it as a last-resort fallback
            # when the round type is not covered by compute_timed_q_distribution().
            if self.timed_mode:
                planned_questions = (
                    _timed_q_dist.get(raw_type)
                    or r.get("planned_questions")
                    or max(1, int(duration / 2) if duration > 0 else 2)
                )
                leftover_seconds = 0
                computed_budget = float(duration)
            elif duration > 0:
                planned_questions = max(2, int(duration / 1.5))
                leftover_seconds = 0
                computed_budget = float(duration)
            else:
                # Percentage-based conversational round: compute actual time budget
                # from percentage × total duration so that round transitions are
                # enforced by wall-clock time (strict time boxing).
                # Also derive question count at 2 min/Q.
                computed_budget = pct / 100.0 * _total_dur
                _total_q = max(10, int(_total_dur / 2))
                planned_questions = max(2, round(pct / 100 * _total_q))
                leftover_seconds = 0

            # Conversational buffer time is activated only after the base interview
            # duration expires. Do not pre-extend per-round budgets with buffer time.
            effective_budget = computed_budget

            display_name = ROUND_DISPLAY_NAMES.get(
                raw_type, raw_type.replace("_", " ").title()
            )

            # Get skills info
            jd_skills = r.get("jd_skills") or []
            custom_skills = r.get("custom_skills") or []

            # jd_skills are injected into rounds_config by the WS router before
            # the session is created — no fallback here, use exactly what's in the config.

            # HR round topics
            topics = r.get("topics") or []
            hr_questions = r.get("hr_questions") or []
            if raw_type == "hr" and not topics:
                topics = [
                    "Self-introduction & background",
                    "Why this role",
                    "Strengths & weaknesses",
                ]

            self.round_budgets.append({
                "round_index": i,
                "type": raw_type,
                "display_name": display_name,
                "budget_minutes": computed_budget,
                "effective_budget_minutes": effective_budget,
                "planned_questions": planned_questions,
                "leftover_seconds": leftover_seconds,
                "percentage": r.get("percentage", 0),
                "jd_skills": jd_skills,
                "custom_skills": custom_skills,
                "topics": topics,
                "hr_questions": hr_questions,
                "completed": False,
                "actual_duration_minutes": 0,
                "actual_questions_asked": 0,
            })

        # Initialize topic coverage tracking for all cluster topics
        for budget in self.round_budgets:
            for topic in budget.get("topics", []):
                if topic not in self.topic_coverage:
                    self.topic_coverage[topic] = "not_started"
                    self._topic_mention_count[topic] = 0

        # Initialize skill coverage for all skills across all rounds.
        # Use case-insensitive dedup to prevent "Python" and "python" being
        # tracked as separate skills with independent coverage.
        _seen_skill_lower: dict = {}  # lower → canonical key already in map
        for budget in self.round_budgets:
            round_type = budget.get("type", "")
            priority = "nice_to_have" if round_type == "nice_to_have_skills" else "must_have"
            for skill in (budget.get("jd_skills") or []) + (budget.get("custom_skills") or []):
                if not skill or not skill.strip():
                    continue
                skill_lower = skill.lower().strip()
                if skill_lower in _seen_skill_lower:
                    # Case variant already tracked — skip to avoid duplicates
                    continue
                if skill not in self.skill_coverage_map:
                    self.skill_coverage_map[skill] = "not_started"
                _seen_skill_lower[skill_lower] = skill
                self.skill_priority_map[skill] = priority
                self._ensure_skill_entry(
                    skill,
                    category=priority,
                    round_type=round_type,
                )
        if self.skill_coverage_map:
            must = sum(1 for p in self.skill_priority_map.values() if p == "must_have")
            nice = sum(1 for p in self.skill_priority_map.values() if p == "nice_to_have")
            print(f"[Rounds] Tracking {len(self.skill_coverage_map)} skills ({must} must-have, {nice} nice-to-have)")

        # ── Flexible mode: post-initialization skill map validation ──
        # Only runs for conversational (flexible) mode. Fixed/timed mode is not affected.
        if self.is_flexible and self.skill_coverage_map:
            _valid_categories = {"must_have", "nice_to_have"}
            # Build full set of skills that are assigned to a cluster
            _clustered_skills: set = set()
            for budget in self.round_budgets:
                _clustered_skills.update(budget.get("jd_skills") or [])
                _clustered_skills.update(budget.get("custom_skills") or [])

            _issues: list = []
            for skill in self.skill_coverage_map:
                # [#20] Orphan skill — exists in map but not in any cluster
                if skill not in _clustered_skills:
                    _issues.append(f"Orphan skill (not in any cluster): '{skill}'")
                # [#21] Category correctness — must be 'must_have' or 'nice_to_have'
                category = self.skill_priority_map.get(skill)
                if category not in _valid_categories:
                    _issues.append(f"Invalid category for '{skill}': {category!r}")
                # [#22] Data completeness — skill name and status must be non-null
                if not skill:
                    _issues.append("Skill entry with empty/null name found in mapping")
                if self.skill_coverage_map.get(skill) is None:
                    _issues.append(f"Missing coverage status for '{skill}'")

            if _issues:
                for issue in _issues:
                    print(f"[FlexibleMode][SkillMap] WARNING: {issue}")
            else:
                print(
                    f"[FlexibleMode][SkillMap] Validation passed — "
                    f"{len(self.skill_coverage_map)} skills, all fields complete, no orphans."
                )

        # ── Conversation mode: initialize skill → cluster association map ───────
        # Only meaningful for flexible/conversational mode where skills are grouped
        # into clusters for adaptive follow-up and deep-dive routing.
        # Timed/fixed mode skips this — cluster maps are not used there.
        if self.is_flexible:
            self.initialize_conversation_skill_map()

        print(
            f"[Rounds] Initialized {len(self.round_budgets)} round budgets: "
            + ", ".join(
                f"{b['display_name']}({b['budget_minutes']}min, ~{b['planned_questions']}Q)"
                for b in self.round_budgets
            )
        )
        if self.topic_coverage:
            print(f"[Rounds] Tracking {len(self.topic_coverage)} cluster topics for coverage")

    def initialize_conversation_skill_map(self) -> None:
        """Initialize skill → cluster associations for Conversation (flexible) mode.

        Parses mth_clusters / nth_clusters from special_instructions and builds:
        - skill_cluster_map: skill_name → cluster_name
        - skill_cluster_priority_map: skill_name → priority (1–5)
        - cluster_state_map: cluster_name → runtime state dict
        - related_skill_map: inferred cross-cluster relationships

        Called from initialize_round_budgets() when is_flexible=True.
        Only used in conversational mode — timed/fixed mode does not use cluster maps.
        """
        if not self.special_instructions:
            print("[ConversationMode][SkillMap] No special_instructions — skipping cluster map init")
            return

        try:
            _si = json.loads(self.special_instructions)
            _all_clusters = (
                (_si.get("mth_clusters") or []) +
                (_si.get("nth_clusters") or [])
            )
            for _cluster in _all_clusters:
                _cluster_name: str = _cluster.get("name", "").strip()
                _cluster_priority: int = int(_cluster.get("priority") or 3)
                _cluster_category = "must_have"
                for _skill in (_cluster.get("skills") or []):
                    if _skill and _skill not in self.skill_cluster_map:
                        self.skill_cluster_map[_skill] = _cluster_name
                        self.skill_cluster_priority_map[_skill] = _cluster_priority
                        _cluster_category = self.skill_priority_map.get(_skill, _cluster_category)
                    self._ensure_skill_entry(
                        _skill,
                        category=self.skill_priority_map.get(_skill, "must_have"),
                        round_type=self.skill_map.get(_skill, {}).get("round_type", ""),
                        cluster_name=_cluster_name,
                        cluster_priority=_cluster_priority,
                    )
                if _cluster_name:
                    existing = self.cluster_state_map.get(_cluster_name)
                    merged_skills = list(dict.fromkeys(
                        (_cluster.get("skills") or []) + (existing or {}).get("skill_names", [])
                    ))
                    self.cluster_state_map[_cluster_name] = {
                        "cluster_name": _cluster_name,
                        "category": _cluster_category,
                        "priority": _cluster_priority,
                        "skill_names": merged_skills,
                        "status": "not_started",
                        "completion_ratio": 0.0,
                        "completed_skill_count": 0,
                        "total_skills": len(merged_skills),
                        "related_clusters": [],
                    }
            if self.skill_cluster_map:
                self._rebuild_cluster_relationships()
                for _cluster_name in list(self.cluster_state_map.keys()):
                    self._recalculate_cluster_state(_cluster_name)
                print(
                    f"[ConversationMode][SkillMap] Initialized — "
                    f"{len(self.skill_cluster_map)} skills mapped across "
                    f"{len(_all_clusters)} clusters."
                )
            else:
                print("[ConversationMode][SkillMap] WARNING: No cluster data found in special_instructions.")
        except Exception as _e:
            print(f"[ConversationMode][SkillMap] WARNING: Failed to initialize cluster map: {_e}")

    def on_user_message_received(self) -> Optional[str]:
        """Handle user message for round tracking.

        On first user response after greeting: starts the HR round
        and returns a round start message.
        All subsequent calls return None.
        """
        if not self._greeting_delivered:
            return None

        if self._first_user_response_received:
            return None

        self._first_user_response_received = True

        if not self.round_budgets:
            return None

        # Start first round
        self.current_round_index = 0
        self.round_start_time = tz_now()
        self.round_start_speaking_minutes = self.get_candidate_speaking_minutes() if self.is_flexible else None
        # Timed mode: Q1 (greeting) already set round_question_count = 1 via the
        # _start_question_timer hack. Resetting to 0 here would uncount Q1 and cause
        # 9 MHS questions instead of 8 (overflowing total to 16 and triggering a hard
        # stop before HR completes). Non-timed mode resets normally.
        if not self.timed_mode:
            self.round_question_count = 0
        self._warned_round_2min = False
        self._warned_round_low_time_cover = False

        budget = self.round_budgets[0]
        # Collect NHS skills to name them as forbidden during MHS
        _start_forbidden: list = []
        if budget.get("type") == "must_have_skills":
            for _ob in self.round_budgets:
                if _ob.get("type") == "nice_to_have_skills":
                    _start_forbidden.extend(
                        s for s in (_ob.get("jd_skills") or []) + (_ob.get("custom_skills") or [])
                        if s not in _start_forbidden
                    )
        msg = build_round_start_message(
            round_name=budget["display_name"],
            budget_minutes=budget["effective_budget_minutes"],
            planned_questions=budget["planned_questions"],
            areas=budget.get("topics") or [],
            jd_skills=budget.get("jd_skills") or [],
            custom_skills=budget.get("custom_skills") or [],
            forbidden_skills=_start_forbidden[:10] or None,
        )
        print(f"[Rounds] Started round 0: {budget['display_name']}")
        return msg

    def _is_cluster_majority_covered(self, budget: dict, threshold: float = 0.6) -> bool:
        """Return True if ≥60% of a round's skills are at full "covered" (High) coverage.

        Used by flexible mode to trigger early cluster transition when the
        majority of skills are fully explored. Only active when is_flexible=True.
        Fixed/timed mode: always returns False.

        NOTE: "medium" (briefly touched, score ≥5) intentionally does NOT count —
        a skill at medium coverage is exactly what conversational mode should probe
        deeper. Only "covered" (fully explored, score ≥8) triggers advancement.
        """
        if not self.is_flexible:
            return False
        all_skills = (budget.get("jd_skills") or []) + (budget.get("custom_skills") or [])
        if not all_skills:
            return False
        covered_count = sum(
            1 for s in all_skills
            if self._get_skill_level(s) == "covered"
        )
        result = (covered_count / len(all_skills)) >= threshold
        if result:
            print(f"[FlexibleMode] Cluster majority covered ({covered_count}/{len(all_skills)} skills fully covered): {budget.get('display_name')}")
        return result

    def _get_round_skills(self, budget: dict) -> List[str]:
        """Return de-duplicated skills configured for a round."""
        seen: Set[str] = set()
        skills: List[str] = []
        for skill in (budget.get("jd_skills") or []) + (budget.get("custom_skills") or []):
            if skill and skill not in seen:
                skills.append(skill)
                seen.add(skill)
        return skills

    def _get_incomplete_skills_for_round(
        self,
        budget: dict,
        accepted_levels: Optional[Set[str]] = None,
    ) -> List[str]:
        """Return skills that are still incomplete for the given round.

        By default only "covered" counts as complete. Callers can widen the accepted
        set when a softer definition is appropriate.
        """
        accepted = accepted_levels or {"covered"}
        return [
            skill for skill in self._get_round_skills(budget)
            if self._get_skill_level(skill) not in accepted
        ]

    def check_round_milestones(self) -> Optional[str]:
        """Check if a round transition or warning should fire.

        Called each turn after the user message. Returns a [SYSTEM]
        message string or None.

        Logic:
        1. If round_question_count >= planned_questions OR round time exhausted
           → transition to next round
        2. Else if <= 2 min remaining and not warned → 2-min warning
        3. Else → None
        """
        if self.current_round_index < 0 or self._all_rounds_completed:
            return None

        if not self.round_budgets or self.current_round_index >= len(self.round_budgets):
            return None

        current = self.round_budgets[self.current_round_index]

        # Calculate elapsed time in this round.
        # Conversational mode uses candidate speaking time only.
        elapsed = self._get_current_round_elapsed_minutes()

        round_remaining = current["effective_budget_minutes"] - elapsed
        is_flexible = current["budget_minutes"] == 0  # flexible mode has no time cap

        # ── Flexible mode: early HR trigger when ≤5 min remain [#13] ──
        # If <5 min left and not yet in HR round, immediately push Linda to HR topics.
        # Only fires once per session. Fixed/timed mode: never fires.
        # IMPORTANT: Uses candidate speaking time (not wall-clock) because the 30-min
        # limit is measured in speaking time — Linda's speech, silence, and processing
        # are excluded. Using wall-clock here caused premature HR trigger (wall-clock
        # can be 2–3× longer than speaking time).
        if self.is_flexible and not self._flex_hr_triggered and not self.closing_initiated:
            elapsed_total = self.get_candidate_speaking_minutes()
            total_dur = self.max_duration_minutes or 30
            remaining_total = total_dur - elapsed_total
            if remaining_total <= 5:
                hr_rounds = [b for b in self.round_budgets if b.get("type") == "hr" and not b.get("completed")]
                if hr_rounds and current.get("type") != "hr":
                    self._flex_hr_triggered = True
                    hr_round = hr_rounds[0]
                    hr_display = hr_round.get("display_name", "HR")
                    hr_questions = hr_round.get("hr_questions") or []
                    if hr_questions:
                        selected_lines = []
                        for idx, q in enumerate(hr_questions[:3], 1):
                            q_text = (q.get("question_text") or "").strip()
                            if q_text:
                                selected_lines.append(f"{idx}. {q_text}")
                        selected_text = " ".join(selected_lines)
                        return (
                            f"[SYSTEM] URGENT: Less than 5 minutes remain. "
                            f"Immediately wrap up the current topic and transition to the {hr_display} section. "
                            f"Ask the selected HR questions now, in order, using short phrasing. "
                            f"Selected HR questions: {selected_text} "
                            f"If time becomes extremely tight, compress them into 1-2 concise questions without skipping their intent. "
                            f"Complete HR and close the interview warmly."
                        )
                    print(f"[FlexibleMode] <5 min left — triggering early HR section: {hr_display}")
                    return (
                        f"[SYSTEM] URGENT: Less than 5 minutes remain. "
                        f"Immediately wrap up the current topic and transition to the {hr_display} section. "
                        f"Combine all HR topics (background, why this role, strengths/weaknesses) "
                        f"into 1-2 focused questions. Complete HR and close the interview warmly."
                    )

        # Check if round should transition:
        # - questions done OR time exhausted
        # NOTE: consecutive skips no longer cause early advance — the interview must
        #       always ask all planned_questions regardless of candidate performance.
        # Flexible mode: transition on question count OR section time exhaustion.
        # Flexible mode also: advance early when majority of cluster skills are covered [#1]
        # Timed mode with explicit planned_questions: only advance on question count.
        # Time-based advancement in timed mode causes early round exits because TTS
        # and processing overhead eats into the budget before the Q target is reached.
        has_fixed_q_budget = self.timed_mode and current.get("planned_questions", 0) > 0
        _majority_covered = self._is_cluster_majority_covered(current)
        _can_use_majority_rule = not (
            self.is_flexible and current.get("type") == "must_have_skills"
        )
        section_time_exhausted = (
            self.is_flexible
            and current.get("effective_budget_minutes", 0) > 0
            and round_remaining <= 0
        )
        should_advance = (
            self.round_question_count >= current["planned_questions"]
            or (not is_flexible and not has_fixed_q_budget and round_remaining <= 0)
            or section_time_exhausted
            or (_can_use_majority_rule and _majority_covered)  # [#1] flexible majority rule
        )
        if should_advance:
            return self._transition_to_next_round(force_timebox=section_time_exhausted)

        if self.is_flexible and not self._warned_round_low_time_cover:
            effective_budget = current.get("effective_budget_minutes", 0) or 0
            low_time_threshold = min(
                3.0,
                max(2.0, effective_budget * 0.15) if effective_budget > 0 else 2.0,
            )
            if effective_budget > 0 and round_remaining <= low_time_threshold:
                urgent_uncovered = self.get_uncovered_skills_for_current_round()
                urgent_low = [
                    skill for skill in self._get_round_skills(current)
                    if self._get_skill_level(skill) == "low"
                ]
                urgent_targets: List[str] = []
                for skill in urgent_uncovered + urgent_low:
                    if skill not in urgent_targets:
                        urgent_targets.append(skill)
                if urgent_targets:
                    self._warned_round_low_time_cover = True
                    top_targets = ", ".join(urgent_targets[:5])
                    print(
                        f"[FlexibleMode] Low-time coverage push for {current['display_name']} "
                        f"({round_remaining:.1f} min left): {top_targets}"
                    )
                    return (
                        f"[SYSTEM] ROUND TIME IS ALMOST OVER for {current['display_name']}. "
                        f"You must cover these remaining skills before leaving this section: {top_targets}. "
                        f"Ask tight, direct questions now. If two skills naturally belong together, combine them "
                        f"into one scenario question; otherwise ask one short question per skill. "
                        f"Do NOT start a new deep dive unless a skill is already the active focus. "
                        f"Do NOT leave this section with untouched skills if they can still be covered now."
                    )

        # If overall question budget is exhausted but this round isn't done yet,
        # inject a one-time urgency nudge so Linda rapidly wraps the current round
        # and transitions to remaining sections before closing.
        # Timed mode: skip this nudge — rounds are pre-configured to sum exactly to
        # max_questions, so the budget never genuinely runs out mid-round. Firing the
        # nudge here would tell Linda to rush through all remaining sections and break
        # the strict MHS → NHS → HR ordering.
        if (
            not self.timed_mode
            and self.max_questions > 0
            and self.question_count >= self.max_questions
            and not self._all_rounds_completed
            and not self._over_budget_nudged
        ):
            self._over_budget_nudged = True
            remaining_rounds = [
                b for b in self.round_budgets
                if not b["completed"] and b["round_index"] >= self.current_round_index
            ]
            remaining_names = ", ".join(b["display_name"] for b in remaining_rounds)
            nudge = (
                f"[SYSTEM — URGENT] The question budget is now exhausted. "
                f"You MUST finish the remaining section(s) ({remaining_names}) as quickly as possible. "
                f"Ask ONE brief, essential question per remaining section, then transition immediately. "
                f"Do NOT skip any section — complete them all before wrapping up."
            )
            print(f"[Rounds] Over-budget nudge injected. Remaining: {remaining_names}")
            return nudge

        # Check 2-minute warning (skip for flexible mode — no time cap)
        if not is_flexible and round_remaining <= 2 and not self._warned_round_2min:
            self._warned_round_2min = True
            print(
                f"[Rounds] 2-min warning for {current['display_name']} "
                f"({round(round_remaining, 1)} min left)"
            )
            return build_round_warning_message(
                round_name=current["display_name"],
                remaining_minutes=round(round_remaining, 1),
            )

        return None

    def _transition_to_next_round(self, force_timebox: bool = False) -> str:
        """Transition from current round to next, redistributing saved time.

        Returns a [SYSTEM] transition or all-rounds-complete message.
        """
        current = self.round_budgets[self.current_round_index]

        # Record actual duration and questions.
        # Conversational mode uses candidate speaking time only.
        actual_duration = self._get_current_round_elapsed_minutes()

        current["completed"] = True
        current["actual_duration_minutes"] = round(actual_duration, 2)
        current["actual_questions_asked"] = self.round_question_count

        # Calculate saved time
        saved_time = max(0, current["effective_budget_minutes"] - actual_duration)

        print(
            f"[Rounds] Completed {current['display_name']}: "
            f"{actual_duration:.1f}min actual vs {current['effective_budget_minutes']:.1f}min budget, "
            f"{self.round_question_count}Q asked, {saved_time:.1f}min saved"
            f"{' [forced by section timebox]' if force_timebox else ''}"
        )

        # Find remaining (uncompleted) rounds after current
        remaining_rounds = [
            b for b in self.round_budgets
            if not b["completed"] and b["round_index"] > self.current_round_index
        ]

        # ── Flexible mode: Must-Have priority enforcement [#11] ──
        # Block transition to NHS if any MHS round still lacks strong coverage.
        # A Must-Have skill is only considered complete here when it reaches full
        # "covered" status or has been explicitly skipped. Low/medium are still
        # incomplete for section transition.
        # Fixed/timed mode: this block never runs.
        # Conversational mode: section timebox must NOT push the interview into
        # Nice-to-Have while Must-Have still has not_started/low skills remaining.
        if self.is_flexible and remaining_rounds:
            next_round = remaining_rounds[0]
            if next_round.get("type") == "nice_to_have_skills":
                mhs_budget = None
                mhs_incomplete: List[str] = []
                for budget in self.round_budgets:
                    if budget.get("type") == "must_have_skills":
                        mhs_budget = mhs_budget or budget
                        mhs_incomplete.extend(
                            self._get_incomplete_skills_for_round(
                                budget,
                                accepted_levels={"covered", "skipped"},
                            )
                        )
                if mhs_incomplete and mhs_budget is not None:
                    print(
                        f"[FlexibleMode] NHS blocked — {len(mhs_incomplete)} MHS skill(s) still incomplete: "
                        f"{mhs_incomplete[:3]}"
                    )
                    # Reopen the MHS round AND reset current_round_index so the
                    # whole session state (get_uncovered_skills_for_current_round,
                    # coverage injections, skill-map targeting) actually moves
                    # back to MHS. Previously only `current.completed` was
                    # flipped, leaving current_round_index on NHS and causing
                    # Linda to bounce between the two sections.
                    current["completed"] = False
                    mhs_budget["completed"] = False
                    self.current_round_index = mhs_budget.get("round_index", self.current_round_index)
                    self.round_question_count = 0
                    return (
                        f"[SYSTEM] Must-Have skills are not sufficiently covered yet. "
                        f"Do NOT move to Nice-to-Have topics. Return to these Must-Have skills now: "
                        f"{', '.join(mhs_incomplete[:5])}. Ask targeted questions until they are properly covered."
                    )
                # MHS is fully covered — lock it so we never bounce back.
                for budget in self.round_budgets:
                    if budget.get("type") == "must_have_skills":
                        budget["finalized"] = True

        if not remaining_rounds:
            # All rounds done
            self._all_rounds_completed = True
            overall_remaining = (
                (self.max_duration_minutes or 30) - self.get_candidate_speaking_minutes()
                if self.is_flexible else
                self.max_duration_minutes - self.get_elapsed_minutes()
            )
            print(f"[Rounds] All rounds complete. {overall_remaining:.1f}min remaining overall")

            # Flexible mode: if significant time remains (>3 min wall clock), don't close yet.
            # Instead let Linda continue with deeper questions on low-coverage must-have skills.
            # check_closing_conditions() enforces the same guard so the interview stays open
            # until the buffer/hard-cutoff fires at the actual time limit.
            if self.is_flexible and overall_remaining > 3:
                uncovered_mhs = [
                    s for s, lvl in self.skill_coverage_map.items()
                    if self.skill_priority_map.get(s) == "must_have"
                    and lvl in ("not_started", "low", "medium")
                ]
                if uncovered_mhs:
                    skills_str = ", ".join(uncovered_mhs[:4])
                    print(f"[Rounds] {overall_remaining:.1f}min left — continuing with uncovered MHS skills: {skills_str}")
                    return (
                        f"[SYSTEM] All formal rounds are complete but {int(overall_remaining)} minutes remain. "
                        f"Continue by exploring these must-have skills in more depth: {skills_str}. "
                        f"Ask focused follow-up questions — do not rush to close yet."
                    )
                else:
                    # All MHS skills covered — probe any nice-to-have still at low/not_started
                    uncovered_nhs = [
                        s for s, lvl in self.skill_coverage_map.items()
                        if self.skill_priority_map.get(s) == "nice_to_have"
                        and lvl in ("not_started", "low")
                    ]
                    if uncovered_nhs:
                        skills_str = ", ".join(uncovered_nhs[:3])
                        print(f"[Rounds] {overall_remaining:.1f}min left — continuing with uncovered NHS skills: {skills_str}")
                        return (
                            f"[SYSTEM] All formal rounds are complete but {int(overall_remaining)} minutes remain. "
                            f"Explore these nice-to-have skills further: {skills_str}. "
                            f"Ask one focused question per skill — do not rush to close yet."
                        )

            return build_all_rounds_complete_message(round(max(0, overall_remaining), 1))

        # Redistribute saved time equally to remaining rounds
        bonus_per_round = 0.0
        if saved_time > 0:
            bonus_per_round = saved_time / len(remaining_rounds)
            slot_min = (self.question_duration_seconds / 60.0) if self.timed_mode else 1.5
            for rb in remaining_rounds:
                rb["effective_budget_minutes"] += bonus_per_round
                # In timed mode, rounds have an explicit question budget set at config time.
                # Do NOT recalculate planned_questions from time — that would shrink the
                # target below the configured value when bonus_per_round is small, and
                # over the whole interview would reduce total questions asked below 15.
                if not self.timed_mode:
                    rb["planned_questions"] = max(1, int(rb["effective_budget_minutes"] / slot_min))

        # Move to next round
        next_budget = remaining_rounds[0]
        self.current_round_index = next_budget["round_index"]
        self.round_start_time = tz_now()
        self.round_start_speaking_minutes = self.get_candidate_speaking_minutes() if self.is_flexible else None
        self.round_question_count = 0
        self.questions_per_skill = {}  # reset per-skill counters for new round
        self.consecutive_skips = 0  # reset skips for new round
        self._warned_round_2min = False
        self._warned_round_low_time_cover = False
        # Discard any follow-up decision that was pending at the round boundary.
        # Prevents a stale MHS follow-up from leaking into NHS and corrupting its
        # round_question_count (the follow-up would not count, but Linda would be
        # confused by conflicting MHS follow-up + NHS transition system messages).
        self.timed_followup_pending = False
        self.timed_slot_had_followup = False
        self.flexible_followup_skill = ""
        self.flexible_followup_type = ""
        self.flexible_followup_missing_aspects = ""
        self.flexible_deepdive_skill = ""
        self.flexible_deepdive_old_coverage = ""
        self.flexible_adaptive_target_skill = ""
        self.flexible_adaptive_target_cluster = ""
        self.flexible_adaptive_next_action = "move_next_skill"
        self.flexible_adaptive_next_depth = "same"
        self.flexible_long_answer_move_on_skill = ""

        print(
            f"[Rounds] Started round {self.current_round_index}: {next_budget['display_name']} "
            f"({next_budget['effective_budget_minutes']:.1f}min, ~{next_budget['planned_questions']}Q"
            f"{f', +{bonus_per_round:.1f}min bonus' if bonus_per_round > 0 else ''})"
        )

        # ── Flexible mode: pass skill coverage so transition message shows follow-up needs ──
        # AC6: When a skill round becomes active, Linda must know which skills were
        # already mentioned with low coverage (need follow-up), partially covered (medium),
        # and fully covered (skip). Fixed/timed mode: skill_coverage stays None.
        _next_skill_coverage: Optional[Dict[str, str]] = None
        if self.is_flexible and next_budget.get("type") in ("must_have_skills", "nice_to_have_skills"):
            _next_skills = (
                list(next_budget.get("jd_skills") or []) +
                list(next_budget.get("custom_skills") or [])
            )
            if _next_skills and self.skill_coverage_map:
                _next_skill_coverage = {
                    s: self._get_skill_level(s)
                    for s in _next_skills
                }
                _low_count = sum(1 for lvl in _next_skill_coverage.values() if lvl == "low")
                if _low_count:
                    print(
                        f"[FlexibleMode][AC6] Transition to {next_budget['display_name']}: "
                        f"{_low_count} skill(s) with low coverage flagged for follow-up."
                    )

        return build_round_transition_message(
            completed_round_name=current["display_name"],
            next_round_name=next_budget["display_name"],
            next_budget_minutes=round(next_budget["effective_budget_minutes"], 1),
            next_planned_questions=next_budget["planned_questions"],
            next_areas=next_budget.get("topics") or [],
            jd_skills=next_budget.get("jd_skills") or [],
            custom_skills=next_budget.get("custom_skills") or [],
            bonus_minutes=round(bonus_per_round, 1) if bonus_per_round > 0 else 0,
            topic_coverage=self.topic_coverage if self.topic_coverage else None,
            skill_coverage=_next_skill_coverage,
        )

    # ── Evaluator helpers ──

    def add_evaluator_result(self, result: Dict) -> None:
        """Add a per-turn evaluator result. Thread-safe via append."""
        self.evaluator_results.append(result)
        topic = result.get("topic", "")
        if topic and topic not in self.topics_covered:
            self.topics_covered.append(topic)

        # Update cluster topic coverage status
        if topic and self.topic_coverage:
            # Find best matching cluster topic (fuzzy: evaluator topic may differ slightly)
            matched = None
            topic_lower = topic.lower()
            for cluster_topic in self.topic_coverage:
                if cluster_topic.lower() in topic_lower or topic_lower in cluster_topic.lower():
                    matched = cluster_topic
                    break
            if matched:
                self._topic_mention_count[matched] = self._topic_mention_count.get(matched, 0) + 1
                if self._topic_mention_count[matched] >= 2:
                    self.topic_coverage[matched] = "completed"
                else:
                    self.topic_coverage[matched] = "partially_covered"

    def should_inject_evaluator_context(self) -> bool:
        """True every 3 questions since last injection."""
        if not self.evaluator_results:
            return False
        questions_since = self.question_count - self.last_context_injection_at_question
        return questions_since >= 3

    def get_evaluator_summary(self) -> str:
        """Build evaluator summary string for injection into Linda's conversation."""
        self.last_context_injection_at_question = self.question_count
        return build_evaluator_summary_context(
            self.evaluator_results,
            self.question_count,
            self.topic_coverage,
        )

    # ── Sentiment helpers ──

    def add_sentiment_result(self, result: Dict) -> None:
        """Add a per-turn sentiment result. Thread-safe via append."""
        result["turn_number"] = self.question_count
        self.sentiment_results.append(result)

    def get_latest_sentiment(self) -> Optional[Dict]:
        """Get the most recent sentiment result, or None."""
        return self.sentiment_results[-1] if self.sentiment_results else None

    def should_inject_sentiment_context(self) -> bool:
        """True every 3 questions since last sentiment injection."""
        if not self.sentiment_results:
            return False
        questions_since = self.question_count - self.last_sentiment_injection_at_question
        return questions_since >= 3

    def get_sentiment_summary(self) -> str:
        """Build sentiment summary string for injection into Linda's conversation."""
        self.last_sentiment_injection_at_question = self.question_count
        return build_sentiment_summary_context(
            self.sentiment_results,
            self.question_count,
        )

    def get_sentiment_timeline(self) -> List[Dict]:
        """Build sentiment timeline for final evaluation storage."""
        return [
            {
                "turn": r.get("turn_number", i + 1),
                "confidence": r.get("confidence", 3),
                "nervousness": r.get("nervousness", 3),
                "engagement": r.get("engagement", 3),
                "dominant_emotion": r.get("dominant_emotion", "neutral"),
                "brief_note": r.get("brief_note", ""),
            }
            for i, r in enumerate(self.sentiment_results)
        ]

    def get_sentiment_averages(self) -> Dict:
        """Calculate average sentiment scores across the interview."""
        if not self.sentiment_results:
            return {}
        n = len(self.sentiment_results)
        return {
            "avg_confidence": round(sum(r.get("confidence", 3) for r in self.sentiment_results) / n, 2),
            "avg_nervousness": round(sum(r.get("nervousness", 3) for r in self.sentiment_results) / n, 2),
            "avg_engagement": round(sum(r.get("engagement", 3) for r in self.sentiment_results) / n, 2),
            "total_turns_analyzed": n,
        }

    # ── Proctoring helpers ──

    def add_proctoring_alert(self, alert: Dict) -> Optional[str]:
        """Record a proctoring alert. Returns [SYSTEM] message for medium/high severity."""
        self.proctoring_alerts.append(alert)
        severity = alert.get("severity", "low")

        if severity == "high":
            self.high_severity_count += 1

        if severity in ("medium", "high"):
            alert_type = alert.get("alert_type", "suspicious activity")
            duration = alert.get("duration_seconds")
            alert_text = f"Proctoring alert: {alert_type} detected"
            if duration:
                alert_text += f" (duration: {duration}s)"
            return build_time_message("proctor_alert", alert_text=alert_text)

        return None

    def should_auto_terminate(self) -> bool:
        """True when high-severity violations exceed threshold."""
        return self.high_severity_count >= self.MAX_HIGH_SEVERITY_VIOLATIONS

    # ── Silence helpers ──

    def reset_silence_state(self) -> None:
        """Clear silence flags for next question."""
        self.last_audio_end_time = None
        self.silence_nudge_sent = False

    # ── Follow-up / exchange tracking methods ──

    def detect_mentioned_skills(self, answer_text: str) -> List[tuple]:
        """Scan the candidate's answer for any tracked skill names (all clusters).

        Returns a list of (skill_name, current_coverage_level) tuples for every
        skill whose name appears in the answer text (case-insensitive).

        Matching rules:
        - Single-word skills: whole-word match (surrounded by non-alphanumeric chars)
        - Multi-word skills (e.g. "Spring Boot"): substring match after normalisation
        - Minimum 3 characters to avoid false positives ("C#", "Go", etc. use
          a relaxed rule since they are short but unambiguous)
        """
        if not answer_text or not self.skill_coverage_map:
            return []

        import re as _re
        text_lower = answer_text.lower()
        answer_tokens = {
            tok for tok in _re.findall(r"[a-z][a-z0-9+#.\-]{2,}", text_lower)
            if tok not in {
                "with", "from", "that", "this", "they", "them", "have", "used",
                "using", "also", "into", "over", "about", "there", "their",
                "were", "when", "where", "which", "while", "built", "system",
            }
        }
        found = []
        found_names = set()

        def _significant_skill_tokens(skill_text: str) -> set[str]:
            return {
                tok for tok in _re.findall(r"[a-z][a-z0-9+#.\-]{2,}", skill_text.lower())
                if tok not in {
                    "and", "the", "for", "with", "such", "like", "using", "use",
                    "based", "system", "platform", "service", "services",
                }
            }

        for skill in self.skill_coverage_map:
            skill_lower = skill.lower().strip()
            if len(skill_lower) < 2:
                continue  # skip single-char skill names

            # Build a pattern: word boundary for alphanumeric skills,
            # looser match for skills containing special chars (C#, C++, .NET)
            has_special = bool(_re.search(r'[^a-z0-9 ]', skill_lower))
            # Pure-uppercase tech acronyms (SQL, CSS, PHP, API …) also do a
            # substring-within-word check so "SQL" matches "MySQL" / "PostgreSQL".
            is_acronym = skill.isupper() and len(skill) >= 2 and ' ' not in skill
            if has_special:
                # Escape and do a simple case-insensitive substring check
                escaped = _re.escape(skill_lower)
                match = bool(_re.search(escaped, text_lower))
            elif ' ' in skill_lower:
                # Multi-word: substring match is fine (already specific enough)
                match = skill_lower in text_lower
            elif is_acronym:
                # All-caps acronym: word-boundary first, then substring fallback.
                # Catches "SQL" in "MySQL", "PostgreSQL"; "CSS" in "CSS3", etc.
                pattern = r'\b' + _re.escape(skill_lower) + r'\b'
                match = bool(_re.search(pattern, text_lower)) or (skill_lower in text_lower)
            else:
                # Single word: require word boundary so "go" doesn't hit "good"
                pattern = r'\b' + _re.escape(skill_lower) + r'\b'
                match = bool(_re.search(pattern, text_lower))

            if match:
                found.append((skill, self.skill_coverage_map.get(skill, "not_started")))
                found_names.add(skill)

        # Second pass: semantic-ish keyword overlap for multi-word skills.
        # This catches strong implicit mentions like "distributed system" for
        # tracked skills such as "Distributed Systems" even when the exact
        # configured label does not appear verbatim.
        for skill in self.skill_coverage_map:
            if skill in found_names:
                continue
            skill_tokens = _significant_skill_tokens(skill)
            if len(skill_tokens) < 2:
                continue
            overlap = skill_tokens & answer_tokens
            if len(overlap) >= 2 or (overlap and len(overlap) / len(skill_tokens) >= 0.67):
                found.append((skill, self.skill_coverage_map.get(skill, "not_started")))
                found_names.add(skill)

        return found

    def mark_deferred_nice_to_have_skill(self, skill: str, reason: str = "") -> None:
        """Track an NHS skill as explicitly deferred for later evaluation."""
        if not skill:
            return
        if self.skill_priority_map.get(skill) != "nice_to_have":
            return
        self.deferred_nice_to_have_skills.add(skill)
        entry = self.skill_map.get(skill)
        if entry is not None:
            entry["deferred"] = True
            entry["deferred_reason"] = reason or entry.get("deferred_reason", "")
        print(f"[Coverage] Deferred NHS skill: {skill}{f' ({reason})' if reason else ''}")

    def start_main_question(self) -> None:
        """Mark the start of a new main question.

        Sets exchange_count = 1 (Linda just spoke the main question = exchange 1).
        Next Linda speak (ack/follow-up) will increment to 2, preventing timer restart.
        """
        self.question_exchange_count = 1  # main question = exchange 1 already counted
        # Fix 5: clear the post-expiry tag so the new question's answer starts
        # from a clean slate. Set by the WS router when it emits
        # QuestionTimerExpiredMessage (see ai_interview_ws.py).
        self.question_timer_expired_for_answer = False
        self.question_main_start_time = time.monotonic()
        self.timed_slot_start_time = self.question_main_start_time  # survives reset_exchange_count
        # Capture the skill being asked NOW — used by mark_uncovered_skill_as_skipped to
        # avoid marking the NEXT skill as skipped when this slot's timer expires after eval.
        # Timed mode: Q1 (greeting) fires before on_user_message_received starts the round,
        # so current_round_index is -1. Fall back to the first round's uncovered skills so
        # Q1 skips are tracked correctly.
        if self.current_round_index < 0 and self.timed_mode and self.round_budgets:
            _fb = self.round_budgets[0]
            _seen_s: set = set()
            _all_s: list = []
            for _sk in (_fb.get("jd_skills") or []) + (_fb.get("custom_skills") or []):
                if _sk not in _seen_s:
                    _all_s.append(_sk)
                    _seen_s.add(_sk)
            _uncov_s = [s for s in _all_s if self._get_skill_level(s) not in ("skipped", "low", "medium", "covered")]
            self.current_slot_skill = (_uncov_s or [""])[0]
        else:
            self.current_slot_skill = (self.get_uncovered_skills_for_current_round() or [""])[0]
        self.follow_up_triggered_this_question = False
        self.question_candidate_responded = False
        self.empty_transcript_count = 0
        self.current_question_accumulated_answers = []
        # New main question — reset the slot-level follow-up flag
        self.timed_slot_had_followup = False
        # Reset per-question clarification count when Linda asks a new main question (AIU93)
        self.flexible_clarification_count = 0
        # Reset per-question follow-up count when Linda asks a new main question
        self.flexible_followup_count = 0
        self.flexible_adaptive_target_skill = ""
        self.flexible_adaptive_target_cluster = ""
        self.flexible_adaptive_next_action = ""
        self.flexible_adaptive_next_depth = ""

    def increment_exchange_count(self) -> None:
        """Increment follow-up counter each time Linda finishes speaking.

        Called via on_speaking_done.  exchange_count == 0 means Linda just
        delivered the main question; 1+ means she's in follow-up territory.
        """
        self.question_exchange_count += 1
        # If this is the first time Linda spoke for this question, also record
        # the main-question start time (in case start_main_question wasn't called).
        if self.question_exchange_count == 1 and self.question_main_start_time is None:
            self.question_main_start_time = time.monotonic()

    def get_followup_remaining_seconds(self) -> int:
        """Remaining seconds from the ORIGINAL main-question clock.

        Used by the follow-up timer so the total exchange (main Q + follow-up)
        cannot exceed question_duration_seconds.
        Returns at least 15 s so the timer is never unreasonably short.
        """
        # Prefer question_main_start_time; fall back to timed_slot_start_time which
        # survives reset_exchange_count() so follow-ups after end_turn still get the
        # correct remaining time (not the full 120s default).
        ref = self.question_main_start_time or self.timed_slot_start_time
        if ref is None:
            return self.question_duration_seconds
        elapsed = time.monotonic() - ref
        remaining = int(self.question_duration_seconds - elapsed)
        return max(15, remaining)

    def reset_exchange_count(self) -> None:
        """Reset follow-up state for the next main question (on skip or round change)."""
        self.question_exchange_count = 0
        self.question_main_start_time = None
        self.follow_up_triggered_this_question = False
        self.question_candidate_responded = False
        self.timed_followup_pending = False  # clear stale follow-up flag on skip/transition
        # Clear flexible follow-up and deep dive state — new main question starts fresh
        self.flexible_followup_skill = ""
        self.flexible_followup_type = ""
        self.flexible_followup_missing_aspects = ""
        self.flexible_deepdive_skill = ""
        self.flexible_deepdive_old_coverage = ""
        self.flexible_adaptive_target_skill = ""
        self.flexible_adaptive_target_cluster = ""
        self.flexible_adaptive_next_action = ""
        self.flexible_adaptive_next_depth = ""
        # NOTE: flexible_clarification_count is NOT reset here — it is reset in
        # start_main_question() only when Linda actually asks a new main question.
        # reset_exchange_count() is called on every end_turn (before run_pipeline),
        # so resetting here would prevent the count from accumulating across
        # multiple clarification turns on the same question. (AIU93)
        # Clear accumulated answer context for the next question
        self.current_question_accumulated_answers = []

    def reset_live_long_answer_state(self) -> None:
        """Clear per-answer live incremental batch state for flexible mode."""
        self.flexible_live_answer_batches = []
        self.flexible_live_answer_text = ""
        self.flexible_live_answer_total_chars = 0
        self.flexible_live_answer_skill_accumulated = {}
        self.flexible_live_answer_off_topic_streak = 0
        self.flexible_live_answer_batch_index = 0
        self.flexible_live_answer_primary_skill = ""
        self.flexible_live_answer_has_clarification = False
        self.flexible_live_answer_has_question_to_interviewer = False
        self.flexible_live_answer_decision = ""
        self.flexible_live_answer_reason = ""
        self.flexible_long_answer_move_on_skill = ""

    def mark_uncovered_skill_as_skipped(self) -> Optional[str]:
        """Mark the skill(s) being asked in the current question as 'skipped'.

        In flexible/conversational mode, `current_slot_skill` is empty (it is a
        timed-mode field) so we fall back to the adaptive target skill — that
        is, the skill Linda was actually asking about. If even that is unknown
        we scan the question text, and only then fall back to the first
        uncovered skill.

        Skips mark the skill as SKIPPED (not low) so it is removed from the
        uncovered list and will not be re-asked. Previously this used 'low',
        which kept the skill in rotation and caused repeated questions after
        a skip.

        Multi-skill questions: also marks every other skill explicitly named
        inside the current question.
        """
        _question = (self.current_question or "").lower()
        _marked_extra = []
        if _question:
            for _sk in list(self.skill_coverage_map.keys()):
                if self.skill_coverage_map.get(_sk) != "not_started":
                    continue
                if _sk == self.current_slot_skill:
                    continue
                _pattern = r'(?:^|[^a-z0-9+#.])' + re.escape(_sk.lower()) + r'(?:$|[^a-z0-9+#.])'
                if re.search(_pattern, _question):
                    self._sync_skill_maps(_sk, legacy_status="skipped", reason="skip_multiskill")
                    _marked_extra.append(_sk)
        if _marked_extra:
            print(f"[Coverage] Marked skipped (multi-skill skip): {_marked_extra}")

        # Timed mode — prefer current_slot_skill
        if self.current_slot_skill and self._get_skill_level(self.current_slot_skill) not in ("skipped", "covered"):
            skill = self._resolve_skill_key(self.current_slot_skill)
            self._sync_skill_maps(skill, legacy_status="skipped", reason="skip")
            print(f"[Coverage] Marked skipped (slot): {skill}")
            return skill

        # Flexible mode — use the adaptive target skill (the one Linda was asking about).
        _target = getattr(self, "flexible_adaptive_target_skill", "") or getattr(self, "flexible_followup_skill", "") or ""
        if _target and self._get_skill_level(_target) not in ("skipped", "covered"):
            skill = self._resolve_skill_key(_target)
            self._sync_skill_maps(skill, legacy_status="skipped", reason="skip_flex_target")
            print(f"[Coverage] Marked skipped (flex target): {skill}")
            return skill

        # Final fallback: first uncovered skill
        uncovered = self.get_uncovered_skills_for_current_round()
        if not uncovered:
            return _marked_extra[0] if _marked_extra else None
        skill = self._resolve_skill_key(uncovered[0])
        if self._get_skill_level(skill) not in ("skipped", "covered"):
            self._sync_skill_maps(skill, legacy_status="skipped", reason="skip_fallback")
            print(f"[Coverage] Marked skipped (fallback): {skill}")
        return skill

    @staticmethod
    def _derive_question_intent(question: str) -> str:
        """Derive question intent type for flexible mode logging.

        Returns one of: 'follow_up' | 'probe' | 'deep_dive' | 'explore'.
        Only called when is_flexible=True — never used in fixed/timed mode.
        """
        q = question.lower()
        if any(kw in q for kw in ("you mentioned", "you said", "earlier you", "going back to", "building on that")):
            return "follow_up"
        if any(kw in q for kw in ("tell me more", "elaborate", "explain that", "in more detail", "expand on", "what do you mean")):
            return "probe"
        if any(kw in q for kw in ("design", "architect", "trade-off", "trade off", "scalab", "at scale", "how would you handle", "performance")):
            return "deep_dive"
        return "explore"

    def _is_duplicate_question(self, candidate: str, threshold: float = 0.65) -> Optional[str]:
        """Return the prior question if ``candidate`` is a near-duplicate.

        Uses Jaccard similarity over lowercased word tokens (ignoring very
        short stop-ish words). Returns the matched prior question string
        or ``None`` when nothing similar is found.
        """
        if not candidate or not self.question_history:
            return None
        import re as _re_dup
        _tok = lambda s: {
            w for w in _re_dup.findall(r"[a-z0-9]+", (s or "").lower())
            if len(w) >= 3
        }
        cand_tokens = _tok(candidate)
        if len(cand_tokens) < 3:
            return None
        for entry in self.question_history:
            prior = entry.get("question") or ""
            if not prior:
                continue
            prior_tokens = _tok(prior)
            if len(prior_tokens) < 3:
                continue
            overlap = len(cand_tokens & prior_tokens)
            union = len(cand_tokens | prior_tokens)
            if union == 0:
                continue
            if overlap / union >= threshold:
                return prior
        return None

    def add_question_history_entry(
        self,
        question: str,
        answer: str,
        response_type: str,          # "answered" | "skipped" | "timeout" | "low_coverage"
        skip_source: Optional[str],  # None | "user" | "timer_expired" | "silence"
        score: Optional[float],
        topic: Optional[str],
        round_type: str,
        is_follow_up: bool = False,
    ) -> None:
        """Append a per-question metadata record for finalization storage.

        is_follow_up: when True the entry shares its parent's question_number
        so follow-up exchanges are not counted as separate questions in reports.
        """
        # Duplicate-question detection (conversational mode only) — if Linda
        # just repeated herself, inject a forceful SYSTEM correction so her
        # NEXT question differs. Timed mode is left untouched per user request.
        if (
            self.is_flexible
            and question
            and not is_follow_up
            and len(question.strip()) >= 20
        ):
            _dup = self._is_duplicate_question(question)
            if _dup:
                self.add_system_message(
                    "[SYSTEM] DUPLICATE QUESTION DETECTED: Your last question was "
                    "substantially the same as an earlier one:\n"
                    f"  Earlier: {_dup}\n"
                    f"  Just asked: {question}\n"
                    "Do NOT repeat this kind of question again. For every future "
                    "turn, pick a DIFFERENT angle, a different skill, or a new "
                    "scenario. Always cross-check your next question against the "
                    "non-repetition list before speaking."
                )
                print(
                    f"[NonRepetition] Duplicate detected — matched prior question. "
                    f"candidate=\"{question[:80]}...\""
                )

        if is_follow_up:
            # Follow-up answers share the parent question's number.
            # Find the last non-follow-up entry's question_number, or fall back
            # to the current question_count (which does NOT increment for follow-ups).
            q_num = self.question_count
        else:
            q_num = self.question_count if self.timed_mode else len(self.question_history) + 1
        entry = {
            "question_number": q_num,
            "question": question,
            "answer": answer,
            "response_type": response_type,
            "skip_source": skip_source,
            "score": score,
            "topic": topic or "",
            "round_type": round_type,
            "timestamp": tz_now().isoformat(),
            "is_follow_up": is_follow_up,
        }
        # ── Flexible mode only: tag question intent [#6 / #29 / #30] ──
        # Derives intent (explore/probe/deep_dive/follow_up) from question text.
        # Fixed/timed mode: field is not added to keep their records unchanged.
        if self.is_flexible:
            entry["question_intent"] = self._derive_question_intent(question)
        self.question_history.append(entry)

    # ── Question timer methods (Timed Mode) ──

    def record_linda_speaking_start(self) -> None:
        """Record when Linda starts speaking so speech time counts against the 2-min slot."""
        self.linda_speaking_start_time = time.monotonic()

    def get_linda_speech_seconds(self) -> int:
        """Seconds Linda spent speaking the current question (0 if not tracked)."""
        if self.linda_speaking_start_time is None:
            return 0
        return max(0, int(time.monotonic() - self.linda_speaking_start_time))

    def start_question_timer(self) -> None:
        """Start the 2-min per-question timer (called after Linda finishes speaking)."""
        self.question_start_time = time.monotonic()

    def stop_question_timer(self) -> None:
        """Cancel the timer when candidate submits answer."""
        self.question_start_time = None

    def get_question_remaining_seconds(self) -> int:
        """Remaining seconds for current question timer."""
        if not self.timed_mode or self.question_start_time is None:
            return self.question_duration_seconds
        elapsed = time.monotonic() - self.question_start_time
        return max(0, int(self.question_duration_seconds - elapsed))

    def is_question_time_expired(self) -> bool:
        """True when candidate's 2-min answer window has elapsed."""
        if not self.timed_mode or self.question_start_time is None:
            return False
        return (time.monotonic() - self.question_start_time) >= self.question_duration_seconds

    # ── Skill coverage methods (Timed Mode) ──

    @staticmethod
    def _skills_topic_match(skill: str, topic: str) -> bool:
        """True if skill and topic refer to the same domain.

        Uses tiered matching:
        0. Exact match (case-insensitive, fast path)
        1. Substring match — only when the shorter string is long enough
           relative to the longer to avoid false positives like
           "Java" matching "JavaScript".
        2. Significant keyword overlap — catches cases where evaluator uses a
           shorter label like "Cloud Platforms Experience" for the full JD skill
           "Familiarity with cloud platforms such as AWS, Azure, or Google Cloud".
        """
        s, t = skill.lower().strip(), topic.lower().strip()
        if not s or not t:
            return False
        # Tier 0: exact match
        if s == t:
            return True
        # Tier 1: substring in either direction, but the shorter string must be
        # at least 60% of the longer OR at least 4 chars and the longer must
        # not be more than 2× the length. This prevents "Java" matching
        # "JavaScript" or "Go" matching "Google Cloud".
        shorter, longer = (s, t) if len(s) <= len(t) else (t, s)
        if shorter in longer:
            ratio = len(shorter) / len(longer) if len(longer) > 0 else 0
            if ratio >= 0.6 or (len(shorter) >= 4 and longer.startswith(shorter + " ")):
                return True
            # Also allow match when shorter is a parenthetical or slash-delimited
            # component, e.g. "AWS" inside "Cloud Infrastructure (AWS/Azure)"
            if len(shorter) >= 2 and (
                f"({shorter}" in longer
                or f"/{shorter}" in longer
                or f"{shorter}/" in longer
                or f"{shorter})" in longer
            ):
                return True
        # Tier 2: keyword overlap (stop-words excluded, min 3 chars)
        _STOP = {
            "a", "an", "the", "and", "or", "in", "of", "to", "for", "with",
            "is", "are", "as", "such", "like", "by", "at", "on", "be", "it",
            "its", "if", "from", "that", "this", "can", "do", "not", "have",
        }
        s_words = {w for w in s.split() if len(w) >= 3 and w not in _STOP}
        t_words = {w for w in t.split() if len(w) >= 3 and w not in _STOP}
        if not s_words or not t_words:
            return False
        overlap = s_words & t_words
        # Match if ≥2 keywords overlap, OR topic words ≥50% covered by skill words
        return len(overlap) >= 2 or (len(overlap) / len(t_words)) >= 0.5

    def _resolve_skill_key(self, skill_name: str) -> str:
        """Find the canonical key in skill_coverage_map for a skill name.

        Tries exact match first, then case-insensitive, then stripped match.
        Returns the original skill_name if no match found.
        """
        if not self.skill_coverage_map:
            return skill_name
        # Exact match
        if skill_name in self.skill_coverage_map:
            return skill_name
        # Case-insensitive match
        name_lower = skill_name.lower().strip()
        for key in self.skill_coverage_map:
            if key.lower().strip() == name_lower:
                return key
        return skill_name

    def _get_skill_level(self, skill_name: str) -> str:
        """Look up a skill's coverage level with case-insensitive fallback."""
        if not self.skill_coverage_map:
            return "not_started"
        # Exact match (fast path)
        level = self.skill_coverage_map.get(skill_name)
        if level is not None:
            return level
        # Case-insensitive fallback
        name_lower = skill_name.lower().strip()
        for key, lvl in self.skill_coverage_map.items():
            if key.lower().strip() == name_lower:
                return lvl
        return "not_started"

    def mark_hr_topic_covered(self, topic: str, level: str) -> None:
        """Update HR topic coverage using LLM-driven score, not hardcoded counts.

        level = 'partially_covered' (score 2-3) or 'completed' (score 4-5).
        Coverage only upgrades: not_started → partially_covered → completed.
        Uses fuzzy match so evaluator topic strings align with configured HR topic names.
        """
        _ORDER = {"not_started": 0, "partially_covered": 1, "completed": 2}
        if not topic or not self.topic_coverage:
            return
        topic_lower = topic.lower()
        for cluster_topic in list(self.topic_coverage.keys()):
            ct_lower = cluster_topic.lower()
            if ct_lower in topic_lower or topic_lower in ct_lower:
                current = self.topic_coverage[cluster_topic]
                if _ORDER.get(level, 0) > _ORDER.get(current, 0):
                    self.topic_coverage[cluster_topic] = level
                    print(f"[HRCoverage] Marked {level}: {cluster_topic} (from evaluator topic: {topic})")
                break

    def emit_coverage_event(
        self,
        kind: str,
        *,
        skill: str = "",
        q_num: int = 0,
        is_follow_up: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Append a coverage event to the pending buffer with (qNum, skill, kind) dedupe.

        Returns the event dict if it was newly emitted, or None if it was a duplicate.
        The flush to DB / WS happens in MessageHandler._save_coverage_events_to_db()
        after each evaluator run (and after each QuestionTimerStarted send).

        kind: 'question' | 'covered' | 'medium' | 'low'
        """
        if kind not in ("question", "covered", "medium", "low"):
            return None
        # Normalize for dedupe key so empty strings still collide uniquely per qNum.
        key = f"{int(q_num or 0)}|{(skill or '').strip().lower()}|{kind}"
        if key in self._emitted_coverage_event_keys:
            return None
        self._emitted_coverage_event_keys.add(key)
        event: Dict[str, Any] = {
            "kind": kind,
            "ts": int(time.time() * 1000),  # ms since epoch, same shape as frontend used
        }
        if skill:
            event["skill"] = skill
        if q_num:
            event["qNum"] = int(q_num)
        if is_follow_up:
            event["isFollowUp"] = True
        self._pending_coverage_events.append(event)
        return event

    def mark_skill_covered(self, topic: str, level: str = "covered") -> None:
        """Mark a skill as covered using fuzzy match on evaluator topic string.

        level = 'low' (score 2), 'medium' (score 3), or 'covered' (score 4-5).
        Coverage only upgrades: not_started → low → medium → covered. Never downgrades.

        Matching strategy:
        1. Exact case-insensitive match (most precise, preferred)
        2. Fuzzy match via _skills_topic_match (substring + keyword overlap)
        If an exact match is found, only that skill is updated.
        If no exact match, all fuzzy-matching skills are updated.
        """
        _ORDER = {"not_started": 0, "skipped": 0, "low": 1, "medium": 2, "covered": 3}
        if not topic or not self.skill_coverage_map:
            return

        topic_lower = topic.lower().strip()

        # Pass 1: exact case-insensitive match
        exact_match = None
        for skill in self.skill_coverage_map:
            if skill.lower().strip() == topic_lower:
                exact_match = skill
                break

        if exact_match:
            current = self.skill_coverage_map[exact_match]
            if _ORDER.get(level, 0) > _ORDER.get(current, 0):
                self._sync_skill_maps(
                    exact_match,
                    legacy_status=level,
                    reason=f"exact_match:{topic}",
                )
                print(f"[Coverage] Marked {level}: {exact_match} (exact match from topic: {topic})")
            return

        # Pass 2: fuzzy match — update all matching skills
        for skill in list(self.skill_coverage_map.keys()):
            if self._skills_topic_match(skill, topic):
                current = self.skill_coverage_map[skill]
                if _ORDER.get(level, 0) > _ORDER.get(current, 0):
                    self._sync_skill_maps(
                        skill,
                        legacy_status=level,
                        reason=f"topic_match:{topic}",
                    )
                    print(f"[Coverage] Marked {level}: {skill} (fuzzy match from topic: {topic})")

    def get_cluster_coverage(self, skill: str) -> tuple[str, float, int]:
        """Return (cluster_name, coverage_ratio, cluster_priority) for a skill.

        coverage_ratio: 0.0–1.0, fraction of the cluster's skills at medium/covered level.
        cluster_priority: 1–5 from skill_cluster_priority_map (higher = more important).
        Returns ("", 0.0, 3) when no cluster info exists for this skill.

        Only meaningful in flexible mode where skill_cluster_map is populated.
        """
        cluster = self.skill_cluster_map.get(skill, "")
        if not cluster:
            return "", 0.0, 3
        state = self.cluster_state_map.get(cluster)
        if not state:
            return cluster, 0.0, self.skill_cluster_priority_map.get(skill, 3)
        ratio = state.get("completion_ratio", 0.0)
        priority = state.get("priority", self.skill_cluster_priority_map.get(skill, 3))
        return cluster, ratio, priority

    def get_related_cross_cluster_skills(self, skill: str, current_round_skills: Set[str]) -> List[str]:
        """Return uncovered related skills from other clusters/rounds."""
        related = []
        for candidate in self.related_skill_map.get(skill, []):
            if candidate in current_round_skills:
                continue
            if self._get_skill_level(candidate) in ("not_started", "skipped", "low", "medium"):
                related.append(candidate)
        return related

    def get_uncovered_skills_for_current_round(self) -> List[str]:
        """Skills not yet covered in the current round."""
        if self.current_round_index < 0 or not self.round_budgets:
            return []
        if self.current_round_index >= len(self.round_budgets):
            return []
        current = self.round_budgets[self.current_round_index]
        _seen: set = set()
        all_skills: list = []
        for _s in (current.get("jd_skills") or []) + (current.get("custom_skills") or []):
            _s_lower = _s.lower().strip() if _s else ""
            if _s and _s_lower not in _seen:
                all_skills.append(_s)
                _seen.add(_s_lower)
        if self.is_flexible:
            # Conversational mode must keep low/medium skills active until they
            # are fully closed out.
            uncovered = [s for s in all_skills if self._get_skill_level(s) not in ("skipped", "covered")]
        else:
            uncovered = [s for s in all_skills if self._get_skill_level(s) not in ("skipped", "low", "medium", "covered")]
        if current.get("type") == "nice_to_have_skills" and self.deferred_nice_to_have_skills:
            deferred_first = [s for s in uncovered if s in self.deferred_nice_to_have_skills]
            remaining = [s for s in uncovered if s not in self.deferred_nice_to_have_skills]
            return deferred_first + remaining
        return uncovered

    def get_covered_skills_for_current_round(self) -> List[str]:
        """Skills already covered in the current round."""
        if self.current_round_index < 0 or not self.round_budgets:
            return []
        if self.current_round_index >= len(self.round_budgets):
            return []
        current = self.round_budgets[self.current_round_index]
        _seen: set = set()
        all_skills: list = []
        for _s in (current.get("jd_skills") or []) + (current.get("custom_skills") or []):
            _s_lower = _s.lower().strip() if _s else ""
            if _s and _s_lower not in _seen:
                all_skills.append(_s)
                _seen.add(_s_lower)
        return [s for s in all_skills if self._get_skill_level(s) in ("skipped", "low", "medium", "covered")]

    def get_skill_coverage_for_ws(self) -> dict:
        """Return ALL clusters with coverage status for the live panel.

        New format includes a 'clusters' list with every round/cluster so the
        frontend can show all clusters simultaneously instead of one at a time.
        Legacy flat lists (covered/medium_covered/low_covered/uncovered) are
        retained for backward compatibility.
        """
        if not self.round_budgets:
            return {}

        clusters = []
        total_questions_all = 0

        for budget in (self.round_budgets or []):
            round_type = budget.get("type", "")
            round_name = budget.get("display_name") or round_type.replace("_", " ").title()

            # Unified display labels for skill proficiency:
            # internal "covered" → "High", "medium" → "Medium", "low" → "Low",
            # "not_started"/"skipped" → "Not Covered"
            _DISPLAY_LEVEL = {
                "covered": "High",
                "medium": "Medium",
                "low": "Low",
                "skipped": "Not Covered",
                "not_started": "Not Covered",
            }

            # HR round: use topics instead of skills
            if round_type == "hr":
                topics = budget.get("topics") or []
                skill_items = []
                _hr_level_map = {"completed": "High", "partially_covered": "Medium", "not_started": "Not Covered"}
                for topic in topics:
                    raw = self.topic_coverage.get(topic, "not_started") if self.topic_coverage else "not_started"
                    level = _hr_level_map.get(raw, "Not Covered")
                    skill_items.append({"skill": topic, "level": level, "is_hr": True})
            else:
                # Collect all skills for this cluster, deduplicated (case-insensitive)
                seen: set = set()
                all_skills: list = []
                for s in (budget.get("jd_skills") or []) + (budget.get("custom_skills") or []):
                    s_lower = s.lower().strip() if s else ""
                    if s and s_lower not in seen:
                        all_skills.append(s)
                        seen.add(s_lower)
                skill_items = []
                for skill in all_skills:
                    raw_level = self._get_skill_level(skill)
                    level = _DISPLAY_LEVEL.get(raw_level, "Not Covered")
                    skill_items.append({"skill": skill, "level": level, "is_hr": False})

            planned_q = budget.get("planned_questions", 0)
            total_questions_all += planned_q

            # Determine if this is the active cluster
            is_active = False
            if self.current_round_index >= 0 and self.round_budgets:
                try:
                    is_active = self.round_budgets.index(budget) == self.current_round_index
                except ValueError:
                    is_active = False

            clusters.append({
                "cluster_id": budget.get("round_id") or budget.get("id") or round_type,
                "cluster_name": round_name,
                "round_type": round_type,
                "skills": skill_items,
                "planned_questions": planned_q,
                "is_active": is_active,
                "order": budget.get("order", 0),
            })

        # Sort: MHS first, then NHS, then HR, then anything else
        type_order = {"must_have_skills": 0, "nice_to_have_skills": 1, "hr": 2}
        clusters.sort(key=lambda c: type_order.get(c["round_type"], 3))

        # Legacy flat lists for backward compatibility.
        # Deduplicate by lowercase to avoid showing case variants separately.
        _cmap = self.skill_coverage_map or {}
        _legacy_seen: set = set()
        all_covered: list = []
        all_medium: list = []
        all_low: list = []
        all_skipped: list = []
        all_uncovered: list = []
        for s, lvl in _cmap.items():
            s_lower = s.lower().strip()
            if s_lower in _legacy_seen:
                continue
            _legacy_seen.add(s_lower)
            if lvl == "covered":
                all_covered.append(s)
            elif lvl == "medium":
                all_medium.append(s)
            elif lvl == "low":
                all_low.append(s)
            elif lvl == "skipped":
                all_skipped.append(s)
            else:
                all_uncovered.append(s)

        # Legacy: nice_to_have_skills from skill_priority_map
        nice_to_have_skills = [s for s, p in (self.skill_priority_map or {}).items() if p == "nice_to_have"]

        # Legacy: HR topics dict (current round only, for backward compat)
        hr_topics: dict = {}
        if (
            self.current_round_index >= 0
            and self.current_round_index < len(self.round_budgets)
            and self.round_budgets[self.current_round_index].get("type") == "hr"
            and self.topic_coverage
        ):
            hr_round = self.round_budgets[self.current_round_index]
            for topic in (hr_round.get("topics") or []):
                hr_topics[topic] = self.topic_coverage.get(topic, "not_started")

        # Legacy round/round_name: use current round info
        round_type_legacy = ""
        round_name_legacy = ""
        leftover_seconds = 0
        if self.current_round_index >= 0 and self.current_round_index < len(self.round_budgets):
            cur = self.round_budgets[self.current_round_index]
            round_type_legacy = cur.get("type", "")
            round_name_legacy = cur.get("display_name", "")
            leftover_seconds = cur.get("leftover_seconds", 0)

        return {
            "clusters": clusters,  # NEW: all clusters for live panel
            "round": round_type_legacy,
            "round_name": round_name_legacy,
            "covered": all_covered,
            "medium_covered": all_medium,
            "low_covered": all_low,
            "skipped": all_skipped,
            "uncovered": all_uncovered,
            "nice_to_have_skills": nice_to_have_skills,
            "total_questions": total_questions_all,
            # Global question count (capped at max) so the results page shows the
            # correct Q number per skill across all rounds, not a per-round count
            # that resets to 1 at each round transition.
            "questions_asked": min(self.question_count, self.max_questions) if self.max_questions else self.question_count,
            "leftover_seconds": leftover_seconds,
            "hr_topics": hr_topics,
        }

    def get_structured_skill_map_snapshot(self) -> Dict[str, Any]:
        """Return the normalized runtime mapping for persistence/debugging."""
        return {
            "skills": {
                skill: {
                    **entry,
                    "related_skills": list(entry.get("related_skills", [])),
                    "related_clusters": list(entry.get("related_clusters", [])),
                    "transitions": list(entry.get("transitions", [])),
                }
                for skill, entry in self.skill_map.items()
            },
            "clusters": {
                cluster: {
                    **state,
                    "skill_names": list(state.get("skill_names", [])),
                    "related_clusters": list(state.get("related_clusters", [])),
                }
                for cluster, state in self.cluster_state_map.items()
            },
        }

    def get_current_uncovered_skill_priority(self) -> str:
        """Return priority of first uncovered skill in current round.

        Returns 'must_have' or 'nice_to_have'. Defaults to 'must_have' if unknown.
        """
        uncovered = self.get_uncovered_skills_for_current_round()
        if not uncovered:
            return "must_have"
        return self.skill_priority_map.get(uncovered[0], "must_have")

    def check_closing_conditions(self, user_message: str) -> Optional[str]:
        """Check if interview should close. Returns reason or None.

        Only checks hard limits — the agent handles natural ending.
        """
        if self.closing_initiated:
            return None

        # All rounds completed → close, but in flexible mode only once time is nearly up.
        # Early round completion (e.g. cluster majority covered) must not end a 30-min
        # interview at 23 min — the hard cutoff and buffer handle the actual time limit.
        if self.has_rounds() and self._all_rounds_completed:
            if self.is_flexible and self.max_duration_minutes:
                remaining_wall = self.max_duration_minutes - self.get_elapsed_minutes()
                if remaining_wall > 3:
                    return None  # let the buffer/hard-cutoff enforce the real time limit
            return "all_rounds_completed"

        # User explicitly wants to end.
        # IMPORTANT: Only include phrases that are unambiguous social/interview
        # farewells. "close", "exit", "terminate" were removed because they are
        # extremely common in technical answers ("close a connection", "exit the
        # loop", "terminate a process") and caused false-positive early closures.
        closing_phrases = [
            "bye", "goodbye", "good bye", "see you", "take care",
            "end interview", "end this interview", "lets end", "let's end",
            "stop the interview", "finish the interview",
        ]
        message_lower = user_message.lower().strip()
        for phrase in closing_phrases:
            pattern = r'\b' + re.escape(phrase) + r'\b'
            if re.search(pattern, message_lower):
                return f"user_phrase: '{phrase}'"

        # Hard question limit
        if self.question_count >= self.max_questions:
            if self.has_rounds() and not self._all_rounds_completed:
                if self.timed_mode:
                    # HARD STOP: timed mode has a fixed question budget (e.g. 15).
                    # Q16 must NEVER happen — close immediately when budget is reached.
                    # Round order (MHS→NHS→HR) was enforced during the interview via
                    # round transition messages; waiting for _all_rounds_completed here
                    # caused the interview to silently overflow to Q16/Q17.
                    print(f"[ClosingCheck] HARD STOP: question_count={self.question_count} >= max_questions={self.max_questions} (timed mode)")
                    return f"max_questions: {self.max_questions}"
                # Flexible/unlimited mode: allow a small grace period (2 extra questions)
                # so round boundaries can align before forcing close.
                grace = 2
                if self.question_count >= self.max_questions + grace:
                    return f"max_questions_hard_limit: {self.question_count} (max {self.max_questions} + {grace} grace)"
                return None
            return f"max_questions: {self.max_questions}"

        # Hard time limit (skip for flexible mode — no time restriction)
        if not self.is_flexible:
            elapsed = self.get_elapsed_minutes()
            if elapsed >= self.max_duration_minutes:
                return f"time_limit: {elapsed:.1f} minutes"

        # Consecutive silence cutoff — if the candidate is silent for 3+
        # questions in a row, close the interview. Prevents the runaway loop
        # where Linda keeps firing questions back-to-back without answers,
        # inflating question_count and producing empty coverage data.
        if self.consecutive_skips >= 3:
            return f"consecutive_silence: {self.consecutive_skips} skipped questions"

        return None

    def has_rounds(self) -> bool:
        """Check if this session uses round-based flow."""
        return bool(self.rounds_config)

    def get_enabled_rounds(self) -> List[Dict]:
        """Get list of enabled rounds sorted by order (HR first per MOM)."""
        if not self.rounds_config:
            return []
        _ORDER_MAP = {"must_have_skills": 1, "nice_to_have_skills": 2, "hr": 3}
        enabled = [r for r in self.rounds_config if r.get("enabled", True)]
        for r in enabled:
            canonical = _ORDER_MAP.get(r.get("type"))
            if canonical is not None:
                r["order"] = canonical
        return sorted(enabled, key=lambda r: r.get("order", 0))

    def initiate_closing(self, reason: str) -> None:
        """Mark interview as closing."""
        if not self.closing_initiated:
            self.closing_initiated = True
            self.closing_reason = reason
            print(f"[Session {self.session_id}] Closing initiated: {reason}")


class ConnectionManager:
    """Manages WebSocket connections and their associated sessions."""

    def __init__(self):
        self._sessions: Dict[str, InterviewSession] = {}
        self._lock = asyncio.Lock()
        # Monitor WebSockets: interview_id → list of recruiter WebSocket connections
        self._monitors: Dict[str, list] = {}
        self._monitor_lock = asyncio.Lock()

    async def register_monitor(self, interview_id: str, ws) -> None:
        """Register a recruiter monitor WebSocket for a given interview."""
        async with self._monitor_lock:
            if interview_id not in self._monitors:
                self._monitors[interview_id] = []
            self._monitors[interview_id].append(ws)

    async def unregister_monitor(self, interview_id: str, ws) -> None:
        """Remove a monitor WebSocket."""
        async with self._monitor_lock:
            monitors = self._monitors.get(interview_id, [])
            if ws in monitors:
                monitors.remove(ws)
            if not monitors:
                self._monitors.pop(interview_id, None)

    async def broadcast_to_monitors(self, interview_id: str, message: dict) -> None:
        """Push a message to all monitor WebSockets watching this interview."""
        async with self._monitor_lock:
            monitors = list(self._monitors.get(interview_id, []))
        dead = []
        for ws in monitors:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        # Clean up dead connections
        if dead:
            async with self._monitor_lock:
                for ws in dead:
                    lst = self._monitors.get(interview_id, [])
                    if ws in lst:
                        lst.remove(ws)

    async def create_session(
        self,
        session_id: str,
        max_questions: int = 10,
        max_duration_minutes: int = 20,
        is_flexible: bool = False,
        interview_id: str = None,
        tenant_id: str = None,
        db_name: str = None,
        schema_name: str = None,
        db_host: str = None,
        db_port: int = None,
        rounds_config: list = None,
        position: str = "",
        experience_level: str = "",
        jd_skills: list = None,
        special_instructions: str = "",
        candidate_name: str = "",
        candidate_email: str = "",
        candidate_skills: list = None,
        prior_conversation: list = None,
        prior_question_count: int = 0,
    ) -> InterviewSession:
        """Create a new interview session, optionally restoring prior conversation state."""
        async with self._lock:
            if session_id in self._sessions:
                await self._cleanup_session(session_id)

            session = InterviewSession(
                session_id=session_id,
                max_questions=max_questions,
                max_duration_minutes=max_duration_minutes,
                is_flexible=is_flexible,
                interview_id=interview_id,
                tenant_id=tenant_id,
                db_name=db_name,
                schema_name=schema_name,
                db_host=db_host,
                db_port=db_port,
                rounds_config=rounds_config or [],
                position=position,
                experience_level=experience_level,
                jd_skills=jd_skills or [],
                special_instructions=special_instructions,
                candidate_name=candidate_name,
                candidate_email=candidate_email,
                candidate_skills=candidate_skills or [],
            )

            # Restore prior conversation history so the LLM has full context
            if prior_conversation:
                session.conversation_history = list(prior_conversation)
                session.question_count = prior_question_count

            self._sessions[session_id] = session
            return session

    async def get_session(self, session_id: str) -> Optional[InterviewSession]:
        """Get an existing session by ID."""
        return self._sessions.get(session_id)

    async def remove_session(self, session_id: str) -> None:
        """Remove and cleanup a session."""
        async with self._lock:
            await self._cleanup_session(session_id)

    async def _cleanup_session(self, session_id: str) -> None:
        """Internal cleanup helper."""
        # Pop session immediately so concurrent re-entrant calls return early
        # (avoids RecursionError when await task yields and another cleanup fires)
        session = self._sessions.pop(session_id, None)
        if session is None:
            return

        session.cancel_generation()

        tasks = [session.asr_task, session.llm_task, session.tts_task]
        for task in tasks:
            if task and not task.done():
                task.cancel()

        for task in tasks:
            if task and not task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass
                except Exception:
                    pass

    def get_active_sessions(self) -> List[str]:
        """Get list of active session IDs."""
        return list(self._sessions.keys())

    def get_session_count(self) -> int:
        """Get number of active sessions."""
        return len(self._sessions)
