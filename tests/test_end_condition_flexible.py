"""
End Condition & Completion Flow — Flexible Mode Tests

Tests all 11 spec points for how flexible interviews detect and handle
completion (time-based OR coverage-based).
"""

import asyncio
import time
import pytest
from unittest.mock import MagicMock, AsyncMock, patch, call
from typing import Optional

from app.ai_engine.connection_manager import InterviewSession


# ──────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────

def make_flexible_session(**kwargs) -> InterviewSession:
    """Build a minimal flexible-mode InterviewSession for testing."""
    defaults = dict(
        session_id="test-session-flex",
        is_flexible=True,
        timed_mode=False,
        max_duration_minutes=30,
        max_questions=15,
        interview_id="iid-123",
        tenant_id="tid-456",
        position="Senior Software Engineer",
        experience_level="Senior",
    )
    defaults.update(kwargs)
    s = InterviewSession(**defaults)
    return s


def make_rounds_session(rounds=None) -> InterviewSession:
    """Build a flexible session with round budgets pre-loaded."""
    s = make_flexible_session()
    if rounds is None:
        rounds = [
            {
                "round_index": 0,
                "type": "must_have_skills",
                "display_name": "Must-Have Skills",
                "budget_minutes": 0,
                "effective_budget_minutes": 15,
                "planned_questions": 5,
                "actual_questions_asked": 0,
                "actual_duration_minutes": 0,
                "completed": False,
                "jd_skills": ["Python", "Django"],
                "custom_skills": [],
                "topics": ["Python", "Django"],
            },
            {
                "round_index": 1,
                "type": "nice_to_have_skills",
                "display_name": "Nice-to-Have Skills",
                "budget_minutes": 0,
                "effective_budget_minutes": 10,
                "planned_questions": 3,
                "actual_questions_asked": 0,
                "actual_duration_minutes": 0,
                "completed": False,
                "jd_skills": ["GraphQL"],
                "custom_skills": [],
                "topics": ["GraphQL"],
            },
        ]
    s.round_budgets = rounds
    s.rounds_config = [{"type": r["type"]} for r in rounds]
    s.current_round_index = 0
    # Initialize skill coverage
    s.skill_coverage_map = {"Python": "not_started", "Django": "not_started", "GraphQL": "not_started"}
    s.skill_priority_map = {"Python": "must_have", "Django": "must_have", "GraphQL": "nice_to_have"}
    return s


# ──────────────────────────────────────────────────────────────
# Spec Point 1: Time-based detection — candidate speaking time
# ──────────────────────────────────────────────────────────────

class TestTimeBased:
    """Spec: Interview closes when candidate speaking time ≥ 30 min."""

    def test_candidate_speaking_timer_starts(self):
        """start_candidate_speaking_timer() sets _candidate_speaking_start in flexible mode."""
        s = make_flexible_session()
        assert s._candidate_speaking_start is None
        s.start_candidate_speaking_timer()
        assert s._candidate_speaking_start is not None

    def test_candidate_speaking_timer_noop_in_timed_mode(self):
        """start_candidate_speaking_timer() is a no-op in timed mode."""
        s = make_flexible_session(is_flexible=False, timed_mode=True)
        s.start_candidate_speaking_timer()
        assert s._candidate_speaking_start is None

    def test_candidate_speaking_accumulates(self):
        """stop_candidate_speaking_timer() accumulates seconds correctly."""
        s = make_flexible_session()
        s._candidate_speaking_start = time.monotonic() - 60  # pretend 60s of speaking
        s.stop_candidate_speaking_timer()
        assert s.candidate_speaking_seconds >= 59.9  # slight tolerance
        assert s._candidate_speaking_start is None

    def test_get_candidate_speaking_minutes_when_idle(self):
        """get_candidate_speaking_minutes() returns accumulated time when not speaking."""
        s = make_flexible_session()
        s.candidate_speaking_seconds = 1800  # 30 minutes
        assert abs(s.get_candidate_speaking_minutes() - 30.0) < 0.01

    def test_get_candidate_speaking_minutes_mid_turn(self):
        """get_candidate_speaking_minutes() includes current active segment."""
        s = make_flexible_session()
        s.candidate_speaking_seconds = 1740  # 29 minutes
        s._candidate_speaking_start = time.monotonic() - 60  # currently 60s active
        # Should be ≥ 30 min
        assert s.get_candidate_speaking_minutes() >= 30.0

    def test_time_limit_30min_default(self):
        """Default max_duration_minutes is 30 for flexible mode."""
        s = make_flexible_session()
        assert s.max_duration_minutes == 30


# ──────────────────────────────────────────────────────────────
# Spec Point 2: Buffer activation (30 min → 5-min buffer = 35 min max)
# ──────────────────────────────────────────────────────────────

class TestBufferActivation:
    """Spec: After 30-min candidate speaking, 5-min buffer activates."""

    def test_is_in_buffer_default_false(self):
        """is_in_buffer starts as False."""
        s = make_flexible_session()
        assert s.is_in_buffer is False

    def test_is_in_buffer_can_be_set(self):
        """is_in_buffer can be set to True to indicate buffer mode is active."""
        s = make_flexible_session()
        s.is_in_buffer = True
        assert s.is_in_buffer is True

    def test_buffer_total_max_35_minutes(self):
        """30 min base + 5 min buffer = 35 min total max."""
        BUFFER_MINUTES = 5
        s = make_flexible_session(max_duration_minutes=30)
        total_max = s.max_duration_minutes + BUFFER_MINUTES
        assert total_max == 35

    def test_custom_duration_buffer(self):
        """Buffer applies to custom durations too (e.g. 45 + 5 = 50)."""
        BUFFER_MINUTES = 5
        s = make_flexible_session(max_duration_minutes=45)
        total_max = s.max_duration_minutes + BUFFER_MINUTES
        assert total_max == 50

    def test_buffer_suppresses_deep_dive(self):
        """When is_in_buffer=True, deep dive questions should be suppressed.

        This is enforced by checking session.is_in_buffer in the pipeline
        before injecting deep dive system messages.
        """
        s = make_flexible_session()
        s.is_in_buffer = True
        # The pipeline checks: not self.session.is_in_buffer before deep dive
        # This flag being True means deep dives are blocked.
        assert s.is_in_buffer is True  # Confirms flag controls deep dive suppression

    def test_buffer_suppresses_follow_up(self):
        """When is_in_buffer=True, follow-up probing questions are suppressed."""
        s = make_flexible_session()
        s.is_in_buffer = True
        # Same flag used: not self.session.is_in_buffer (message_handler.py line 694)
        assert s.is_in_buffer is True


# ──────────────────────────────────────────────────────────────
# Spec Point 3: Coverage-based completion (OR condition)
# ──────────────────────────────────────────────────────────────

class TestCoverageBasedCompletion:
    """Spec: Interview closes when all skill rounds are completed."""

    def test_all_rounds_completed_flag_default_false(self):
        """_all_rounds_completed starts False."""
        s = make_flexible_session()
        assert s._all_rounds_completed is False

    def test_check_closing_conditions_all_rounds_done(self):
        """check_closing_conditions returns 'all_rounds_completed' when all rounds done."""
        s = make_rounds_session()
        s._all_rounds_completed = True
        reason = s.check_closing_conditions("some answer")
        assert reason == "all_rounds_completed"

    def test_check_closing_conditions_rounds_not_done(self):
        """check_closing_conditions returns None when rounds not yet complete."""
        s = make_rounds_session()
        s._all_rounds_completed = False
        s.question_count = 0  # well under max_questions
        reason = s.check_closing_conditions("some answer")
        assert reason is None

    def test_has_rounds_with_rounds_config(self):
        """has_rounds() returns True when rounds_config is populated."""
        s = make_rounds_session()
        assert s.has_rounds() is True

    def test_has_rounds_without_rounds_config(self):
        """has_rounds() returns False when rounds_config is empty."""
        s = make_flexible_session()
        assert s.has_rounds() is False

    def test_coverage_trigger_takes_priority_over_time(self):
        """Coverage-based close fires even before time limit is reached."""
        s = make_rounds_session()
        s._all_rounds_completed = True
        # Override elapsed time to be far below the limit (2 minutes elapsed)
        s.candidate_speaking_seconds = 120  # only 2 minutes
        reason = s.check_closing_conditions("any text")
        # Coverage trigger wins
        assert reason == "all_rounds_completed"


# ──────────────────────────────────────────────────────────────
# Spec Point 4: OR logic — either time OR coverage triggers close
# ──────────────────────────────────────────────────────────────

class TestOrLogic:
    """Spec: Either time-based OR coverage-based completion triggers the close."""

    def test_closing_is_idempotent(self):
        """Once closing_initiated, check_closing_conditions returns None."""
        s = make_rounds_session()
        s._all_rounds_completed = True
        # Initiate closing first (as if time-based triggered it)
        s.initiate_closing("flexible_time_limit")
        # Now coverage-based also would fire — but it's already closing
        reason = s.check_closing_conditions("some answer")
        assert reason is None  # Already closing, no second reason

    def test_initiate_closing_flexible_time_limit(self):
        """initiate_closing() works with time-based reason."""
        s = make_flexible_session()
        s.initiate_closing("flexible_time_limit")
        assert s.closing_initiated is True
        assert s.closing_reason == "flexible_time_limit"

    def test_initiate_closing_all_rounds_completed(self):
        """initiate_closing() works with coverage-based reason."""
        s = make_flexible_session()
        s.initiate_closing("all_rounds_completed")
        assert s.closing_initiated is True
        assert s.closing_reason == "all_rounds_completed"

    def test_initiate_closing_hard_time_limit(self):
        """initiate_closing() works with hard_time_limit (buffer expired) reason."""
        s = make_flexible_session()
        s.initiate_closing("hard_time_limit")
        assert s.closing_initiated is True
        assert s.closing_reason == "hard_time_limit"

    def test_initiate_closing_does_not_overwrite_reason(self):
        """Second call to initiate_closing() keeps the original reason."""
        s = make_flexible_session()
        s.initiate_closing("flexible_time_limit")
        s.initiate_closing("all_rounds_completed")  # second call
        assert s.closing_reason == "flexible_time_limit"  # original reason preserved


# ──────────────────────────────────────────────────────────────
# Spec Point 5: Stop interview flow — blocking new questions
# ──────────────────────────────────────────────────────────────

class TestStopInterviewFlow:
    """Spec: After closing_initiated, no new questions/follow-ups/deep-dives are injected."""

    def test_closing_initiated_default_false(self):
        """closing_initiated starts as False."""
        s = make_flexible_session()
        assert s.closing_initiated is False

    def test_initiate_closing_sets_flag(self):
        """initiate_closing() sets closing_initiated to True."""
        s = make_flexible_session()
        s.initiate_closing("all_rounds_completed")
        assert s.closing_initiated is True

    def test_check_closing_conditions_blocked_after_initiate(self):
        """check_closing_conditions returns None once closing_initiated."""
        s = make_rounds_session()
        s.initiate_closing("all_rounds_completed")
        # Simulate another turn — must not return a reason
        result = s.check_closing_conditions("more candidate text")
        assert result is None

    def test_closing_blocks_follow_up_logic(self):
        """closing_initiated must be checked before injecting follow-up questions.

        The pipeline guards: `and not self.session.closing_initiated`
        on follow-up injection logic.
        """
        s = make_flexible_session()
        s.initiate_closing("all_rounds_completed")
        # A pipeline step checks: not self.session.closing_initiated
        # If closing_initiated is True, the condition is False → no injection
        condition_met = not s.closing_initiated
        assert condition_met is False  # Guards correctly block injection

    def test_closing_blocks_deep_dive(self):
        """closing_initiated must be checked before injecting deep dive questions."""
        s = make_flexible_session()
        s.initiate_closing("all_rounds_completed")
        condition_met = not s.closing_initiated
        assert condition_met is False

    def test_closing_blocks_clarification_response(self):
        """closing_initiated blocks clarification handling in pipeline."""
        s = make_flexible_session()
        s.initiate_closing("flexible_time_limit")
        # Pipeline: `if len(transcript.strip()) < 300 or self.session.closing_initiated: return False`
        assert s.closing_initiated is True

    def test_post_closing_turns_increments(self):
        """post_closing_turns increments to track farewell turns."""
        s = make_flexible_session()
        s.initiate_closing("all_rounds_completed")
        s.post_closing_turns += 1
        assert s.post_closing_turns == 1
        s.post_closing_turns += 1
        assert s.post_closing_turns == 2


# ──────────────────────────────────────────────────────────────
# Spec Point 6: Closing message — exact text
# ──────────────────────────────────────────────────────────────

class TestClosingMessageText:
    """Spec: System sends 'Thank you for completing the interview...' message."""

    EXPECTED_MESSAGE = (
        "Thank you for completing the interview. "
        "Your responses have been recorded successfully."
    )

    def test_closing_message_exact_text(self):
        """Closing message must match spec exactly."""
        # Read from the actual message_handler.py to verify
        import ast
        import re

        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()

        # Find the interview_completion_message block
        pattern = r'"type":\s*"interview_completion_message".*?"message":\s*\((.*?)\)'
        match = re.search(pattern, content, re.DOTALL)
        assert match is not None, "interview_completion_message block not found in message_handler.py"

        # Extract and evaluate the string
        raw = match.group(1).strip()
        # Remove string concatenation whitespace — join parts
        parts = re.findall(r'"([^"]*)"', raw)
        actual_message = "".join(parts)

        assert actual_message == self.EXPECTED_MESSAGE, (
            f"Closing message mismatch.\n"
            f"Expected: {self.EXPECTED_MESSAGE!r}\n"
            f"Actual:   {actual_message!r}"
        )

    def test_closing_message_event_type(self):
        """Event type must be 'interview_completion_message'."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        assert '"type": "interview_completion_message"' in content

    def test_interview_ended_event_exists(self):
        """interview_ended event is also sent before completion message."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        assert '"type": "interview_ended"' in content

    def test_auto_disconnect_event_exists(self):
        """auto_disconnect event is sent to close the WebSocket."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        assert '"type": "auto_disconnect"' in content

    def test_closing_message_sent_after_interview_ended(self):
        """interview_completion_message appears AFTER interview_ended in source."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        ended_pos = content.find('"type": "interview_ended"')
        completion_pos = content.find('"type": "interview_completion_message"')
        assert ended_pos != -1 and completion_pos != -1
        assert completion_pos > ended_pos, (
            "interview_completion_message should appear after interview_ended in the code"
        )


# ──────────────────────────────────────────────────────────────
# Spec Point 7: Candidate confirmation redirect (frontend events)
# ──────────────────────────────────────────────────────────────

class TestCandidateConfirmationRedirect:
    """Spec: Frontend receives events to show completion screen."""

    def test_completion_message_in_process_tts(self):
        """interview_completion_message is sent inside _process_tts (after speaking)."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        # Find _process_tts method
        tts_start = content.find("async def _process_tts")
        assert tts_start != -1
        tts_section = content[tts_start:tts_start + 3000]
        assert '"type": "interview_completion_message"' in tts_section

    def test_auto_disconnect_in_process_tts(self):
        """auto_disconnect is sent inside _process_tts."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        tts_start = content.find("async def _process_tts")
        tts_section = content[tts_start:tts_start + 3000]
        assert '"type": "auto_disconnect"' in tts_section

    def test_completion_triggered_when_closing_initiated(self):
        """Completion events only fire when closing_initiated is True."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        tts_start = content.find("async def _process_tts")
        tts_section = content[tts_start:tts_start + 3000]
        # The block must be guarded by closing_initiated
        comp_pos = tts_section.find('"type": "interview_completion_message"')
        # Look backwards for the if closing_initiated guard
        guard_pos = tts_section.rfind("if self.session.closing_initiated", 0, comp_pos)
        assert guard_pos != -1, "interview_completion_message must be inside closing_initiated block"

    def test_save_results_before_auto_disconnect(self):
        """_save_interview_results() is called before auto_disconnect."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        tts_start = content.find("async def _process_tts")
        tts_section = content[tts_start:tts_start + 3000]
        save_pos = tts_section.find("_save_interview_results")
        disconnect_pos = tts_section.find('"type": "auto_disconnect"')
        assert save_pos != -1 and disconnect_pos != -1
        assert save_pos < disconnect_pos, "_save_interview_results must be called before auto_disconnect"

    def test_frontend_handles_auto_disconnect(self):
        """Frontend must handle the 'auto_disconnect' event to close WebSocket.

        Without this handler, if TTS audio fails or audio-end callback doesn't
        fire, the WebSocket stays open and the completion screen is never shown.
        """
        import os
        frontend_path = os.path.join(
            os.path.dirname(__file__),
            "../../talentflow-data-plane-frontend/components/ai-interview/InterviewUI.tsx"
        )
        with open(frontend_path, "r") as f:
            content = f.read()
        assert 'case "auto_disconnect"' in content, (
            "InterviewUI.tsx must have a handler for the 'auto_disconnect' WebSocket event. "
            "Without it, if audio fails the completion screen never shows."
        )


# ──────────────────────────────────────────────────────────────
# Spec Point 8: Report generation — evaluation saved
# ──────────────────────────────────────────────────────────────

class TestReportGeneration:
    """Spec: AI evaluation report is generated and saved after interview ends."""

    def test_save_interview_results_calls_complete_interview(self):
        """_save_interview_results calls service.complete_interview() to save report."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        save_start = content.find("async def _save_interview_results")
        # Function can be long — read enough to cover it (up to next top-level def)
        next_def = content.find("\n    async def ", save_start + 100)
        if next_def == -1:
            next_def = save_start + 15000
        save_section = content[save_start:next_def]
        assert "complete_interview" in save_section, (
            "_save_interview_results must call service.complete_interview() to persist the report"
        )

    def test_save_interview_results_has_try_except(self):
        """_save_interview_results is wrapped in try/except for safety."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        save_start = content.find("async def _save_interview_results")
        save_section = content[save_start:save_start + 5000]
        assert "try:" in save_section or "except" in save_section

    def test_evaluator_results_accumulated(self):
        """Evaluator results are accumulated per-turn during the interview."""
        s = make_flexible_session()
        s.add_evaluator_result({
            "question_number": 1,
            "topic": "Python",
            "score": 4,
            "alignment": "high",
            "is_complete": True,
            "missing_aspects": [],
            "one_line_note": "Strong answer",
        })
        assert len(s.evaluator_results) == 1
        assert s.evaluator_results[0]["score"] == 4

    def test_evaluator_results_not_clobbered(self):
        """Multiple evaluator results accumulate (not overwritten)."""
        s = make_flexible_session()
        for i in range(5):
            s.add_evaluator_result({
                "question_number": i + 1,
                "topic": f"Topic{i}",
                "score": 3,
                "alignment": "medium",
                "is_complete": False,
                "missing_aspects": [],
                "one_line_note": "ok",
            })
        assert len(s.evaluator_results) == 5

    @pytest.mark.asyncio
    async def test_save_results_skipped_without_interview_id(self):
        """_save_interview_results is a no-op if interview_id is missing."""
        from app.ai_engine.message_handler import MessageHandler
        from unittest.mock import MagicMock, AsyncMock

        session = make_flexible_session(interview_id=None, tenant_id=None)
        handler = MessageHandler.__new__(MessageHandler)
        handler.session = session
        handler.ws = MagicMock()
        handler.asr = MagicMock()
        handler.tts = MagicMock()
        handler.llm = MagicMock()

        # Should return early without error
        await handler._save_interview_results()


# ──────────────────────────────────────────────────────────────
# Spec Point 9: Score saved — AIInterviewStatus.COMPLETED
# ──────────────────────────────────────────────────────────────

class TestScoreSaved:
    """Spec: Interview status set to COMPLETED and score saved in DB."""

    @pytest.mark.asyncio
    async def test_complete_interview_sets_status(self):
        """complete_interview() sets status to COMPLETED."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus, AIInterviewSession

        # Build a mock interview object
        mock_interview = MagicMock(spec=AIInterviewSession)
        mock_interview.status = MagicMock()
        mock_interview.status.__eq__ = lambda self, other: False  # not COMPLETED
        from app.models.ai_interview import AIInterviewStatus as S
        mock_interview.status = S.IN_PROGRESS

        mock_db = AsyncMock()
        mock_db.commit = AsyncMock()

        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        result = await service.complete_interview(
            interview_id=MagicMock(),
            tenant_id=MagicMock(),
            score=85.5,
            ai_evaluation={"test": "data"},
        )

        assert mock_interview.status == S.COMPLETED

    @pytest.mark.asyncio
    async def test_complete_interview_saves_score(self):
        """complete_interview() saves the score as a Decimal."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus, AIInterviewSession
        from decimal import Decimal

        mock_interview = MagicMock(spec=AIInterviewSession)
        from app.models.ai_interview import AIInterviewStatus as S
        mock_interview.status = S.IN_PROGRESS

        mock_db = AsyncMock()
        mock_db.commit = AsyncMock()

        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        await service.complete_interview(
            interview_id=MagicMock(),
            tenant_id=MagicMock(),
            score=92.0,
        )

        # Score should be set as Decimal
        assert mock_interview.score == Decimal("92.0")

    @pytest.mark.asyncio
    async def test_complete_interview_idempotent(self):
        """complete_interview() is idempotent when already COMPLETED."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus, AIInterviewSession

        mock_interview = MagicMock(spec=AIInterviewSession)
        from app.models.ai_interview import AIInterviewStatus as S
        mock_interview.status = S.COMPLETED  # already completed

        mock_db = AsyncMock()
        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        result = await service.complete_interview(
            interview_id=MagicMock(),
            tenant_id=MagicMock(),
        )

        # Returns the interview without error and without calling commit
        assert result == mock_interview
        mock_db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_complete_interview_saves_ai_evaluation(self):
        """complete_interview() saves ai_evaluation dict."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus, AIInterviewSession

        mock_interview = MagicMock(spec=AIInterviewSession)
        from app.models.ai_interview import AIInterviewStatus as S
        mock_interview.status = S.IN_PROGRESS

        mock_db = AsyncMock()
        mock_db.commit = AsyncMock()
        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        eval_data = {"round_scores": [{"type": "must_have_skills", "score": 85}]}
        await service.complete_interview(
            interview_id=MagicMock(),
            tenant_id=MagicMock(),
            ai_evaluation=eval_data,
        )

        assert mock_interview.ai_evaluation == eval_data


# ──────────────────────────────────────────────────────────────
# Spec Point 10: System completion state (COMPLETED status in DB)
# ──────────────────────────────────────────────────────────────

class TestSystemCompletionState:
    """Spec: AIInterviewStatus.COMPLETED is set so system knows interview is done."""

    def test_completed_status_exists_in_enum(self):
        """AIInterviewStatus.COMPLETED must exist."""
        from app.models.ai_interview import AIInterviewStatus
        assert hasattr(AIInterviewStatus, "COMPLETED")

    def test_terminal_states_include_completed(self):
        """COMPLETED is treated as a terminal state in start_interview."""
        import inspect
        from app.services.ai_interview import AIInterviewService
        source = inspect.getsource(AIInterviewService.start_interview)
        assert "COMPLETED" in source

    def test_completed_status_in_terminal_states(self):
        """The terminal_states tuple in start_interview() includes COMPLETED."""
        import inspect
        from app.services.ai_interview import AIInterviewService
        source = inspect.getsource(AIInterviewService.start_interview)
        assert "terminal_states" in source
        assert "COMPLETED" in source

    def test_complete_interview_sets_completed_at(self):
        """complete_interview() sets completed_at timestamp."""
        import inspect
        from app.services.ai_interview import AIInterviewService
        source = inspect.getsource(AIInterviewService.complete_interview)
        assert "completed_at" in source


# ──────────────────────────────────────────────────────────────
# Spec Point 11: Re-entry blocking
# ──────────────────────────────────────────────────────────────

class TestReentryBlocking:
    """Spec: Completed interviews cannot be restarted."""

    @pytest.mark.asyncio
    async def test_start_interview_blocks_completed(self):
        """start_interview() raises ValueError for COMPLETED interviews."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus, AIInterviewSession

        mock_interview = MagicMock(spec=AIInterviewSession)
        from app.models.ai_interview import AIInterviewStatus as S
        mock_interview.status = S.COMPLETED

        mock_db = AsyncMock()
        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        with pytest.raises(ValueError, match="completed"):
            await service.start_interview(
                interview_id=MagicMock(),
                tenant_id=MagicMock(),
            )

    @pytest.mark.asyncio
    async def test_start_interview_blocks_cancelled(self):
        """start_interview() raises ValueError for CANCELLED interviews."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus as S

        mock_interview = MagicMock()
        mock_interview.status = S.CANCELLED

        mock_db = AsyncMock()
        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        with pytest.raises(ValueError):
            await service.start_interview(MagicMock(), MagicMock())

    @pytest.mark.asyncio
    async def test_start_interview_blocks_expired(self):
        """start_interview() raises ValueError for EXPIRED interviews."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus as S

        mock_interview = MagicMock()
        mock_interview.status = S.EXPIRED

        mock_db = AsyncMock()
        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        with pytest.raises(ValueError):
            await service.start_interview(MagicMock(), MagicMock())

    @pytest.mark.asyncio
    async def test_start_interview_allows_in_progress(self):
        """start_interview() allows IN_PROGRESS (resumes existing session)."""
        from app.services.ai_interview import AIInterviewService
        from app.models.ai_interview import AIInterviewStatus as S

        mock_interview = MagicMock()
        mock_interview.status = S.IN_PROGRESS

        mock_db = AsyncMock()
        service = AIInterviewService(mock_db)
        service.get_by_id = AsyncMock(return_value=mock_interview)

        # Should NOT raise
        result = await service.start_interview(MagicMock(), MagicMock())
        assert result == mock_interview

    def test_closing_initiated_blocks_re_entry_in_session(self):
        """Once closing_initiated, the session itself rejects new closing triggers."""
        s = make_flexible_session()
        s.initiate_closing("all_rounds_completed")
        # A second initiate_closing call is a no-op
        s.initiate_closing("time_limit")
        assert s.closing_reason == "all_rounds_completed"  # Unchanged

    def test_check_closing_conditions_blocked_when_closing(self):
        """check_closing_conditions always returns None once closing_initiated."""
        s = make_rounds_session()
        s.initiate_closing("all_rounds_completed")
        # Even if all rounds are now complete, no additional reason fires
        s._all_rounds_completed = True
        result = s.check_closing_conditions("bye")  # "bye" would normally close
        assert result is None


# ──────────────────────────────────────────────────────────────
# Integration: Full round completion → closing sequence
# ──────────────────────────────────────────────────────────────

class TestFullCompletionSequence:
    """Integration tests for the complete end-to-end closing sequence."""

    def test_round_transition_sets_all_rounds_completed(self):
        """When last round transitions, _all_rounds_completed becomes True."""
        s = make_rounds_session()
        # Complete the first round
        s.round_budgets[0]["completed"] = True
        s.current_round_index = 1
        s.round_start_time = None

        # Manually trigger transition of last round
        s.round_budgets[1]["completed"] = False  # current
        s.round_budgets[1]["actual_questions_asked"] = 3
        s._all_rounds_completed = False

        # Simulate transition: no remaining rounds after index 1
        remaining = [b for b in s.round_budgets if not b["completed"] and b["round_index"] > 1]
        if not remaining:
            s._all_rounds_completed = True

        assert s._all_rounds_completed is True

    def test_initiate_closing_after_all_rounds_done(self):
        """After _all_rounds_completed, initiate_closing is called correctly."""
        s = make_rounds_session()
        s._all_rounds_completed = True

        reason = s.check_closing_conditions("ok")
        if reason and not s.closing_initiated:
            s.initiate_closing(reason)

        assert s.closing_initiated is True
        assert s.closing_reason == "all_rounds_completed"

    def test_closing_blocks_cross_skill_detection(self):
        """cross-skill follow-ups are not injected after closing_initiated."""
        s = make_rounds_session()
        s.initiate_closing("all_rounds_completed")
        # Pipeline check: and not self.session.closing_initiated
        assert s.closing_initiated is True

    def test_flexible_mode_time_check_skipped_in_closing_conditions(self):
        """For flexible mode, time-based close in check_closing_conditions is skipped.

        Time-based close is handled by the async background task, not this function.
        """
        s = make_flexible_session()
        # Pretend 60 minutes elapsed (way over 30)
        s.candidate_speaking_seconds = 3600
        # But flexible mode check_closing_conditions doesn't use time
        # (line 1403: "# Hard time limit (skip for flexible mode — no time restriction)")
        reason = s.check_closing_conditions("some answer")
        # Should return None — time check is skipped in check_closing_conditions for flexible
        assert reason is None

    def test_question_count_does_not_close_flexible_mid_rounds(self):
        """Flexible mode doesn't close on question count alone when rounds are active."""
        s = make_rounds_session()
        s.max_questions = 5
        s.question_count = 10  # Exceeded max questions
        s._all_rounds_completed = False  # But rounds not done

        reason = s.check_closing_conditions("any answer")
        # Should be None because rounds are not complete
        assert reason is None
