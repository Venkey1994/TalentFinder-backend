"""
Real-bug tests for Cross-Skill Detection.
Tests scenarios the testing team would actually hit in the app.
"""
import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock
from app.ai_engine.connection_manager import InterviewSession
from app.ai_engine.message_handler import MessageHandler


def _make_session_two_rounds(is_flexible=True):
    """Two-round session: MHS (Spring Boot + SQL), NHS (Docker)."""
    session = InterviewSession(session_id="test")
    session.is_flexible = is_flexible
    session.closing_initiated = False
    session.is_in_buffer = False
    session.flexible_followup_skill = ""
    session.flexible_followup_type = ""
    session.round_budgets = [
        {
            "type": "must_have_skills",
            "display_name": "Must-Have Skills",
            "jd_skills": ["Spring Boot", "SQL"],
            "custom_skills": [],
            "planned_questions": 4,
            "leftover_seconds": 0,
        },
        {
            "type": "nice_to_have_skills",
            "display_name": "Nice-to-Have Skills",
            "jd_skills": ["Docker"],
            "custom_skills": [],
            "planned_questions": 2,
            "leftover_seconds": 0,
        },
    ]
    session.current_round_index = 0
    session.skill_coverage_map = {
        "Spring Boot": "not_started",
        "SQL": "not_started",
        "Docker": "not_started",
    }
    session.skill_priority_map = {
        "Spring Boot": "must_have",
        "SQL": "must_have",
        "Docker": "nice_to_have",
    }
    return session


def _make_handler(session, eval_result):
    ws = AsyncMock()
    ws.send_json = AsyncMock()
    llm = MagicMock()
    llm.evaluate_turn_flexible = AsyncMock(return_value=eval_result)
    llm.evaluate_turn = AsyncMock(return_value=eval_result)
    return MessageHandler(websocket=ws, session=session, asr=MagicMock(), llm=llm, tts=MagicMock())


def _system_messages(session):
    return [m["content"] for m in session.conversation_history if m["role"] == "system"]


# ─────────────────────────────────────────────────────────────────────
# BUG 1: Steps B & C run in FIXED mode (no is_flexible guard)
# ─────────────────────────────────────────────────────────────────────

class TestBug1_FixedModeGetsFollowUpHints:
    """Steps B and C should NEVER fire in fixed/timed mode."""

    @pytest.mark.asyncio
    async def test_fixed_mode_should_not_inject_cross_cluster_hint(self):
        """In FIXED mode, cross-skill follow-up hints must NOT be injected.
        
        BUG: Currently Steps B+C have no is_flexible guard so they fire 
        in fixed mode too, causing the timed AI to ask unexpected follow-ups.
        """
        session = _make_session_two_rounds(is_flexible=False)
        session.current_round_index = 0  # in MHS round
        
        # Candidate mentions Docker (NHS) while answering Spring Boot question
        handler = _make_handler(session, {
            "topic": "Spring Boot", "score": 3, "strength": "average",
            "one_line_note": "", "alignment": 5, "is_complete": True, "missing_aspects": "",
        })
        await handler._run_background_evaluator(
            question="Tell me about Spring Boot",
            answer="I built REST APIs with Spring Boot and we also deployed using Docker",
            question_number=1,
            known_skills=["Spring Boot", "SQL", "Docker"],
        )
        
        msgs = _system_messages(session)
        cross_cluster_msgs = [m for m in msgs if "MAY ask" in m or "cross" in m.lower()]
        assert len(cross_cluster_msgs) == 0, (
            f"BUG CONFIRMED: Fixed mode got cross-cluster follow-up hint. Messages: {msgs}"
        )

    @pytest.mark.asyncio
    async def test_fixed_mode_should_not_bump_coverage_from_mentions(self):
        """In FIXED mode, multi-skill coverage bumps should also NOT happen.
        
        Coverage is managed purely by the evaluator in fixed mode.
        Passive mentions should not affect coverage.
        """
        session = _make_session_two_rounds(is_flexible=False)
        
        handler = _make_handler(session, {
            "topic": "Spring Boot", "score": 4, "strength": "strong",
            "one_line_note": "", "alignment": 5, "is_complete": True, "missing_aspects": "",
        })
        await handler._run_background_evaluator(
            question="Tell me about Spring Boot",
            answer="I built REST APIs with Spring Boot. We also used SQL for data storage.",
            question_number=1,
            known_skills=["Spring Boot", "SQL", "Docker"],
        )
        
        # SQL was only mentioned in passing — in fixed mode, it should stay not_started
        sql_coverage = session.skill_coverage_map.get("SQL", "not_started")
        assert sql_coverage == "not_started", (
            f"BUG CONFIRMED: Fixed mode bumped SQL coverage to '{sql_coverage}' from a passing mention. "
            f"Only the evaluator should update coverage in fixed mode."
        )


# ─────────────────────────────────────────────────────────────────────
# BUG 2: Spring Boot + SQL both in SAME MHS round → no cross-cluster detection
# The spec says: "Spring Boot → Backend; SQL → Database cluster"
# But the code only does cross-ROUND detection, not cross-CLUSTER (within same round)
# ─────────────────────────────────────────────────────────────────────

class TestBug2_SameRoundDifferentCluster:
    """When two skills are in the same ROUND but different CLUSTERS,
    the current code doesn't treat them as cross-cluster."""

    @pytest.mark.asyncio
    async def test_sql_mentioned_while_in_spring_boot_question_same_mhs_round(self):
        """Spring Boot (MHS/Backend cluster) and SQL (MHS/Database cluster) are BOTH 
        in the MHS round. Candidate mentions SQL while answering Spring Boot question.
        
        EXPECTED: SQL cross-cluster follow-up hint injected.
        ACTUAL: No hint because SQL is in the same MHS round as Spring Boot.
        
        This is the core gap — the code does cross-ROUND, not cross-CLUSTER detection.
        """
        session = _make_session_two_rounds(is_flexible=True)
        # Both Spring Boot and SQL are in MHS round
        session.current_round_index = 0
        
        handler = _make_handler(session, {
            "topic": "Spring Boot", "score": 3, "strength": "average",
            "one_line_note": "", "alignment": 5, "is_complete": True, "missing_aspects": "",
        })
        await handler._run_background_evaluator(
            question="Tell me about your Spring Boot experience",
            answer="I built microservices with Spring Boot and optimized MySQL queries",
            question_number=1,
            known_skills=["Spring Boot", "SQL", "Docker"],
        )
        
        msgs = _system_messages(session)
        cross_skill_msgs = [m for m in msgs if "SQL" in m and ("MAY ask" in m or "INCOMPLETE" in m or "follow" in m.lower())]
        
        # This test documents the gap:
        # SQL is in the SAME round as Spring Boot, so no cross-cluster hint fires.
        # The testing team expects a hint because SQL is in a different CLUSTER.
        print(f"\n[BUG2] System messages after Spring Boot answer mentioning SQL: {msgs}")
        print(f"[BUG2] SQL coverage after: {session.skill_coverage_map.get('SQL')}")
        
        # SQL should at least get a coverage bump (not_started → low)
        sql_coverage = session.skill_coverage_map.get("SQL", "not_started")
        assert sql_coverage == "low", (
            f"SQL mentioned in answer but coverage is '{sql_coverage}', expected 'low'"
        )


# ─────────────────────────────────────────────────────────────────────
# BUG 3: follow_up_triggered_this_question is never reset between evaluator runs
# if start_main_question() is not called
# ─────────────────────────────────────────────────────────────────────

class TestBug3_FollowUpFlagReset:
    """follow_up_triggered_this_question must reset on new question."""

    def test_start_main_question_resets_followup_flag(self):
        """start_main_question() should reset the cross-cluster follow-up gate."""
        session = _make_session_two_rounds()
        session.follow_up_triggered_this_question = True  # simulate it was triggered
        
        session.start_main_question()
        
        assert session.follow_up_triggered_this_question == False, (
            "follow_up_triggered_this_question was not reset by start_main_question()"
        )

    @pytest.mark.asyncio
    async def test_followup_fires_on_second_question_after_reset(self):
        """After start_main_question(), cross-cluster hint should fire again."""
        session = _make_session_two_rounds(is_flexible=True)
        # Simulate: follow-up was triggered for Q1 and then reset
        session.follow_up_triggered_this_question = False  # reset for Q2
        session.current_round_index = 1  # now in NHS round
        # SQL is in MHS round (different from current NHS round) with low coverage
        session.skill_coverage_map["SQL"] = "low"
        
        handler = _make_handler(session, {
            "topic": "Docker", "score": 3, "strength": "average",
            "one_line_note": "", "alignment": 5, "is_complete": True, "missing_aspects": "",
        })
        await handler._run_background_evaluator(
            question="Tell me about Docker",
            answer="I used Docker for containerization and we also used SQL for the DB",
            question_number=2,
            known_skills=["Spring Boot", "SQL", "Docker"],
        )
        
        msgs = _system_messages(session)
        assert any("MAY ask" in m for m in msgs), (
            f"Expected cross-cluster follow-up hint after flag reset. Messages: {msgs}"
        )


# ─────────────────────────────────────────────────────────────────────
# VERIFY: Correct behaviors still work
# ─────────────────────────────────────────────────────────────────────

class TestCorrectBehaviors:
    """Verify the working cross-round cross-cluster detection."""

    @pytest.mark.asyncio
    async def test_docker_nhs_mentioned_in_mhs_round_gets_deferred(self):
        """Docker (NHS) mentioned while in MHS round → deferred, no immediate hint."""
        session = _make_session_two_rounds(is_flexible=True)
        session.current_round_index = 0  # MHS round
        
        handler = _make_handler(session, {
            "topic": "Spring Boot", "score": 3, "strength": "average",
            "one_line_note": "", "alignment": 5, "is_complete": True, "missing_aspects": "",
        })
        await handler._run_background_evaluator(
            question="Tell me about Spring Boot",
            answer="I built REST APIs with Spring Boot and deployed using Docker",
            question_number=1,
            known_skills=["Spring Boot", "SQL", "Docker"],
        )
        
        msgs = _system_messages(session)
        # Docker should NOT get a cross-cluster hint (it's NHS, deferred)
        docker_cross_msgs = [m for m in msgs if "Docker" in m and "MAY ask" in m]
        assert len(docker_cross_msgs) == 0, (
            f"Docker (NHS) should be deferred, not hinted during MHS round. Got: {msgs}"
        )
        # But Docker coverage should be bumped
        assert session.skill_coverage_map.get("Docker") == "low"

    @pytest.mark.asyncio
    async def test_docker_gets_hint_in_nhs_round(self):
        """Docker (NHS) mentioned in NHS round → cross-cluster hint fires."""
        session = _make_session_two_rounds(is_flexible=True)
        session.current_round_index = 1  # NHS round
        session.skill_coverage_map["Docker"] = "not_started"
        
        handler = _make_handler(session, {
            "topic": "Docker", "score": 3, "strength": "average",
            "one_line_note": "", "alignment": 5, "is_complete": True, "missing_aspects": "",
        })
        await handler._run_background_evaluator(
            question="Tell me about Docker",
            answer="I used Docker for containerization and also worked with SQL for data",
            question_number=2,
            known_skills=["Spring Boot", "SQL", "Docker"],
        )
        
        msgs = _system_messages(session)
        # SQL (MHS) mentioned in NHS round → cross-cluster hint should fire
        sql_hints = [m for m in msgs if "SQL" in m and "MAY ask" in m]
        assert len(sql_hints) > 0, (
            f"Expected cross-cluster hint for SQL (MHS) in NHS round. Messages: {msgs}"
        )

