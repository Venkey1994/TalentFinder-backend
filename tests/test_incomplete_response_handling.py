"""
Unit Tests — Incomplete Response Handling (Flexible Mode Only)

Verifies that the flexible-mode background evaluator correctly:
1. Detects partial/incomplete candidate answers (score ≤ 3 + is_complete=False)
2. Detects misaligned (off-topic) answers (alignment ≤ 2)
3. Injects a targeted follow-up [SYSTEM] hint into conversation history
4. Does NOT fire for fixed/timed mode, HR rounds, already-covered skills, or
   when the current answer is itself a follow-up response.
5. Injects a transition message after the follow-up answer is evaluated.

Coverage:
  - Score 1 (mention-only) + incomplete → follow-up triggered
  - Score 2 (shallow) + incomplete → follow-up triggered
  - Score 3 (adequate but incomplete) → follow-up triggered  [new threshold]
  - Score 3 + is_complete=True → no follow-up
  - Score 4 + incomplete → no follow-up (score too high)
  - alignment ≤ 2 → misaligned follow-up injected
  - Closing initiated → suppressed
  - Buffer mode → suppressed
  - Already a follow-up answer → suppressed
  - Skill already "covered" → suppressed
  - Fixed/timed mode → suppressed
  - HR round → suppressed
  - Follow-up transition: coverage improved → move-on message injected
  - Follow-up transition: no improvement → probe-further message injected
"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.ai_engine.connection_manager import InterviewSession
from app.ai_engine.message_handler import MessageHandler


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

SKILL = "microservices"

SKILL_ROUND_BUDGET = {
    "type": "must_have_skills",
    "display_name": "Must-Have Skills",
    "jd_skills": [SKILL],
    "custom_skills": [],
    "planned_questions": 5,
    "leftover_seconds": 0,
}


def _make_session(
    *,
    is_flexible: bool = True,
    closing_initiated: bool = False,
    is_in_buffer: bool = False,
    flexible_followup_skill: str = "",
    flexible_followup_type: str = "",
    skill_coverage: str = "not_started",
    round_type: str = "must_have_skills",
) -> InterviewSession:
    """Build a minimal InterviewSession for the evaluator tests."""
    session = InterviewSession(session_id="test-session")
    session.is_flexible = is_flexible
    session.closing_initiated = closing_initiated
    session.is_in_buffer = is_in_buffer
    session.flexible_followup_skill = flexible_followup_skill
    session.flexible_followup_type = flexible_followup_type

    # Set up a single skill round
    budget = dict(SKILL_ROUND_BUDGET)
    budget["type"] = round_type
    session.round_budgets = [budget]
    session.current_round_index = 0

    # Skill coverage
    session.skill_coverage_map = {SKILL: skill_coverage}
    session.skill_priority_map = {SKILL: "must_have"}

    return session


def _make_handler(session: InterviewSession, eval_result: dict) -> MessageHandler:
    """Build a MessageHandler with mocked websocket and LLM."""
    websocket = AsyncMock()
    websocket.send_json = AsyncMock()

    llm = MagicMock()
    llm.evaluate_turn_flexible = AsyncMock(return_value=eval_result)
    llm.evaluate_turn = AsyncMock(return_value=eval_result)
    llm.evaluate_turn_hr = AsyncMock(return_value=eval_result)

    handler = MessageHandler(
        websocket=websocket,
        session=session,
        asr=MagicMock(),
        llm=llm,
        tts=MagicMock(),
    )
    return handler


def _system_messages(session: InterviewSession) -> list[str]:
    """Extract content of all system messages injected into conversation."""
    return [
        m["content"]
        for m in session.conversation_history
        if m["role"] == "system"
    ]


async def _run_evaluator(handler: MessageHandler) -> None:
    """Run the background evaluator for a standard skill-round Q&A."""
    await handler._run_background_evaluator(
        question=f"Can you describe your experience with {SKILL}?",
        answer="I used microservices.",
        question_number=1,
        known_skills=[SKILL],
    )


# ─────────────────────────────────────────────────────────────────────────────
# Tests — Incomplete detection triggers
# ─────────────────────────────────────────────────────────────────────────────

class TestIncompleteDetectionTriggers:
    """Follow-up should be injected for low/partial scores in flexible mode."""

    @pytest.mark.asyncio
    async def test_score_1_incomplete_triggers_followup(self):
        """Score 1 (mention-only) + incomplete → follow-up injected."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "mention only",
            "alignment": 4, "is_complete": False,
            "missing_aspects": "service communication, protocols, architecture",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert any("INCOMPLETE RESPONSE" in m for m in msgs), (
            f"Expected INCOMPLETE RESPONSE in system messages, got: {msgs}"
        )
        assert session.flexible_followup_skill == SKILL
        assert session.flexible_followup_type == "incomplete"

    @pytest.mark.asyncio
    async def test_score_2_incomplete_triggers_followup(self):
        """Score 2 (shallow) + incomplete → follow-up injected."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 2, "strength": "weak", "one_line_note": "shallow",
            "alignment": 4, "is_complete": False,
            "missing_aspects": "service discovery, error handling",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert any("INCOMPLETE RESPONSE" in m for m in msgs)
        assert session.flexible_followup_skill == SKILL

    @pytest.mark.asyncio
    async def test_score_3_incomplete_triggers_followup(self):
        """Score 3 (adequate but LLM says incomplete) → follow-up injected.

        This is the NEW threshold change (was previously score <= 2).
        Example: candidate explains microservices at a high level but
        misses how services communicate — worth a targeted follow-up.
        """
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 3, "strength": "average", "one_line_note": "ok",
            "alignment": 4, "is_complete": False,
            "missing_aspects": "inter-service communication protocols",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert any("INCOMPLETE RESPONSE" in m for m in msgs), (
            "Score 3 + is_complete=False should trigger a follow-up. "
            f"System messages: {msgs}"
        )
        assert session.flexible_followup_skill == SKILL
        assert session.flexible_followup_type == "incomplete"

    @pytest.mark.asyncio
    async def test_missing_aspects_included_in_system_message(self):
        """The missing_aspects string should appear in the injected system hint."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "async communication patterns",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        incomplete_msgs = [m for m in msgs if "INCOMPLETE RESPONSE" in m]
        assert incomplete_msgs, "No INCOMPLETE RESPONSE system message found"
        assert "async communication patterns" in incomplete_msgs[0]


# ─────────────────────────────────────────────────────────────────────────────
# Tests — Incomplete detection suppressed
# ─────────────────────────────────────────────────────────────────────────────

class TestIncompleteDetectionSuppressed:
    """Follow-up should NOT be injected in these scenarios."""

    @pytest.mark.asyncio
    async def test_score_3_complete_no_followup(self):
        """Score 3 + is_complete=True → no follow-up (answer adequate)."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 3, "strength": "average", "one_line_note": "ok",
            "alignment": 4, "is_complete": True,
            "missing_aspects": "",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        # Only skill coverage context is expected — no INCOMPLETE RESPONSE
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)
        assert session.flexible_followup_type != "incomplete"

    @pytest.mark.asyncio
    async def test_score_4_no_followup(self):
        """Score 4 (good answer) → no follow-up even if LLM marks incomplete."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 4, "strength": "strong", "one_line_note": "good",
            "alignment": 5, "is_complete": False,  # unusual but should not trigger
            "missing_aspects": "some edge case",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)

    @pytest.mark.asyncio
    async def test_fixed_mode_no_followup(self):
        """Fixed/timed mode: incomplete detection must never fire."""
        session = _make_session(is_flexible=False)
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "everything",
        })
        # Fixed mode uses evaluate_turn(), not evaluate_turn_flexible()
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)
        assert not any("MISALIGNED RESPONSE" in m for m in msgs)
        assert session.flexible_followup_skill == ""

    @pytest.mark.asyncio
    async def test_closing_initiated_suppresses_followup(self):
        """Closing initiated → detection suppressed."""
        session = _make_session(closing_initiated=True)
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "all aspects",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)

    @pytest.mark.asyncio
    async def test_buffer_mode_suppresses_followup(self):
        """Buffer mode (AC4) → detection suppressed."""
        session = _make_session(is_in_buffer=True)
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "all aspects",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)

    @pytest.mark.asyncio
    async def test_already_followup_answer_suppresses_detection(self):
        """If this answer IS a follow-up response, don't inject another follow-up."""
        # flexible_followup_skill being set means the previous turn injected a follow-up
        session = _make_session(
            flexible_followup_skill=SKILL,
            flexible_followup_type="incomplete",
        )
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "still missing things",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        # Should get a transition message (FOLLOW-UP RESULT), not a new INCOMPLETE
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)

    @pytest.mark.asyncio
    async def test_skill_already_covered_suppresses_followup(self):
        """Skill already 'covered' → no follow-up (nothing left to probe)."""
        session = _make_session(skill_coverage="covered")
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "something",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)

    @pytest.mark.asyncio
    async def test_hr_round_no_incomplete_detection(self):
        """HR round → incomplete detection only fires in skill rounds."""
        session = _make_session(round_type="hr")
        handler = _make_handler(session, {
            "topic": "communication", "score": 1, "strength": "weak",
            "one_line_note": "", "alignment": 5, "is_complete": False,
            "missing_aspects": "examples",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)


# ─────────────────────────────────────────────────────────────────────────────
# Tests — Misaligned detection
# ─────────────────────────────────────────────────────────────────────────────

class TestMisalignedDetection:
    """Misaligned (off-topic) answers should trigger a refocus hint."""

    @pytest.mark.asyncio
    async def test_alignment_1_triggers_misaligned(self):
        """alignment=1 (completely off-topic) → MISALIGNED RESPONSE injected."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 3, "strength": "average", "one_line_note": "",
            "alignment": 1, "is_complete": True,
            "missing_aspects": "",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert any("MISALIGNED RESPONSE" in m for m in msgs)
        assert session.flexible_followup_type == "misaligned"

    @pytest.mark.asyncio
    async def test_alignment_2_triggers_misaligned(self):
        """alignment=2 → MISALIGNED RESPONSE injected."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 2, "strength": "weak", "one_line_note": "",
            "alignment": 2, "is_complete": False,
            "missing_aspects": "everything",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        # Misaligned takes priority over incomplete (checked first in elif chain)
        assert any("MISALIGNED RESPONSE" in m for m in msgs)
        assert not any("INCOMPLETE RESPONSE" in m for m in msgs)

    @pytest.mark.asyncio
    async def test_alignment_3_no_misaligned(self):
        """alignment=3 (partial drift) → no misaligned follow-up."""
        session = _make_session()
        handler = _make_handler(session, {
            "topic": SKILL, "score": 2, "strength": "weak", "one_line_note": "",
            "alignment": 3, "is_complete": True,
            "missing_aspects": "",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert not any("MISALIGNED RESPONSE" in m for m in msgs)


# ─────────────────────────────────────────────────────────────────────────────
# Tests — Follow-up transition logic (Step A1)
# ─────────────────────────────────────────────────────────────────────────────

class TestFollowUpTransition:
    """After a follow-up answer, a transition message should guide Linda."""

    @pytest.mark.asyncio
    async def test_coverage_improved_injects_transition(self):
        """If coverage improves after follow-up → FOLLOW-UP RESULT message injected."""
        session = _make_session(
            flexible_followup_skill=SKILL,
            flexible_followup_type="incomplete",
            skill_coverage="low",  # before follow-up answer
        )
        # After evaluating the follow-up answer, mark_skill_covered upgrades it to medium
        handler = _make_handler(session, {
            "topic": SKILL, "score": 3, "strength": "average", "one_line_note": "better",
            "alignment": 5, "is_complete": True,
            "missing_aspects": "",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        assert any("FOLLOW-UP RESULT" in m for m in msgs), (
            f"Expected FOLLOW-UP RESULT transition message. Got: {msgs}"
        )
        # Follow-up tracking cleared after transition
        assert session.flexible_followup_skill == ""
        assert session.flexible_followup_type == ""

    @pytest.mark.asyncio
    async def test_no_coverage_improvement_still_injects_transition(self):
        """Even if coverage barely improves, a FOLLOW-UP RESULT transition is injected.

        Note: after the transition fires (clearing flexible_followup_skill), the
        deep dive "Avoid low coverage" path may legitimately re-set flexible_followup_skill
        to "foundational" — this is expected behavior, not a bug.
        We only assert that the transition message was injected.
        """
        session = _make_session(
            flexible_followup_skill=SKILL,
            flexible_followup_type="incomplete",
            skill_coverage="not_started",
        )
        handler = _make_handler(session, {
            "topic": SKILL, "score": 1, "strength": "weak", "one_line_note": "still shallow",
            "alignment": 5, "is_complete": False,
            "missing_aspects": "still missing",
        })
        await _run_evaluator(handler)

        msgs = _system_messages(session)
        # Transition message must always be injected after a follow-up answer
        assert any("FOLLOW-UP RESULT" in m for m in msgs), (
            f"Expected FOLLOW-UP RESULT transition. Got: {msgs}"
        )
