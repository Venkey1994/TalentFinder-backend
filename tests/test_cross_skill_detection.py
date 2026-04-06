"""
Unit Tests — Cross-Skill Detection (Flexible AI Interview Backend)

Tests all cross-skill detection scenarios:
1. Skill extraction from candidate answers
2. Multi-skill coverage bumping
3. Cross-cluster detection (skills from different rounds)
4. NHS deferral during MHS rounds
5. Redundancy prevention (already-covered skills excluded)
6. Follow-up trigger logic and priority selection
7. Irrelevant skills (not in JD) returning nothing
8. Coverage scoring from evaluator (score → level mapping)

Bugs found are documented alongside each failing test.
"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock

from app.ai_engine.connection_manager import InterviewSession
from app.ai_engine.message_handler import MessageHandler


# ─────────────────────────────────────────────────────────────────────────────
# Test fixtures / helpers
# ─────────────────────────────────────────────────────────────────────────────

MHS_ROUND = {
    "type": "must_have_skills",
    "display_name": "Must-Have Skills",
    "jd_skills": ["Spring Boot", "SQL"],
    "custom_skills": [],
    "planned_questions": 5,
    "leftover_seconds": 0,
}

NHS_ROUND = {
    "type": "nice_to_have_skills",
    "display_name": "Nice-To-Have Skills",
    "jd_skills": ["Docker"],
    "custom_skills": [],
    "planned_questions": 3,
    "leftover_seconds": 0,
}

MHS_ROUND_SINGLE = {
    "type": "must_have_skills",
    "display_name": "Must-Have Skills",
    "jd_skills": ["Spring Boot"],
    "custom_skills": [],
    "planned_questions": 5,
    "leftover_seconds": 0,
}

MHS_ROUND_SQL_ONLY = {
    "type": "must_have_skills",
    "display_name": "Must-Have Skills",
    "jd_skills": ["SQL"],
    "custom_skills": [],
    "planned_questions": 4,
    "leftover_seconds": 0,
}


def _make_session_with_rounds(round_budgets, current_round_index=0, is_flexible=True):
    """Build an InterviewSession with the given round structure."""
    session = InterviewSession(session_id="test-session")
    session.is_flexible = is_flexible
    session.round_budgets = round_budgets
    session.current_round_index = current_round_index

    # Build skill_coverage_map from all rounds
    for budget in round_budgets:
        rtype = budget.get("type", "")
        priority = "nice_to_have" if rtype == "nice_to_have_skills" else "must_have"
        for skill in (budget.get("jd_skills") or []) + (budget.get("custom_skills") or []):
            if skill not in session.skill_coverage_map:
                session.skill_coverage_map[skill] = "not_started"
            session.skill_priority_map[skill] = priority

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


def _system_messages(session: InterviewSession) -> list:
    """Extract content of all system messages from conversation history."""
    return [
        m["content"]
        for m in session.conversation_history
        if m["role"] == "system"
    ]


async def _run_evaluator(handler: MessageHandler, question: str, answer: str,
                         known_skills: list = None) -> None:
    """Run the background evaluator."""
    await handler._run_background_evaluator(
        question=question,
        answer=answer,
        question_number=1,
        known_skills=known_skills or [],
    )


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 1: Skill Extraction
# ─────────────────────────────────────────────────────────────────────────────

class TestSkillExtraction:
    """Tests for detect_mentioned_skills() scanning candidate answers."""

    def test_spring_boot_and_mysql_detected(self):
        """'I used Spring Boot and optimized MySQL queries' → detects Spring Boot AND MySQL/SQL."""
        session = _make_session_with_rounds([MHS_ROUND])
        # Add MySQL as a tracked skill to test MySQL detection
        session.skill_coverage_map["MySQL"] = "not_started"
        session.skill_priority_map["MySQL"] = "must_have"

        answer = "I used Spring Boot and optimized MySQL queries for better performance."
        found_skills = {name for name, _ in session.detect_mentioned_skills(answer)}

        assert "Spring Boot" in found_skills, (
            f"Expected 'Spring Boot' in found skills, got: {found_skills}"
        )
        assert "MySQL" in found_skills, (
            f"Expected 'MySQL' in found skills, got: {found_skills}"
        )

    def test_sql_detected_in_answer(self):
        """'I used Spring Boot and optimized SQL queries' → detects Spring Boot AND SQL."""
        session = _make_session_with_rounds([MHS_ROUND])

        answer = "I used Spring Boot and optimized SQL queries for better performance."
        found_skills = {name for name, _ in session.detect_mentioned_skills(answer)}

        assert "Spring Boot" in found_skills, (
            f"Expected 'Spring Boot' in found skills, got: {found_skills}"
        )
        assert "SQL" in found_skills, (
            f"Expected 'SQL' in found skills, got: {found_skills}"
        )

    def test_photoshop_not_detected_because_not_in_jd(self):
        """'Worked on Photoshop designs' → should NOT detect Photoshop (not in JD skills)."""
        session = _make_session_with_rounds([MHS_ROUND])
        # Photoshop is NOT in skill_coverage_map

        answer = "Worked on Photoshop designs for the frontend."
        found_skills = {name for name, _ in session.detect_mentioned_skills(answer)}

        assert "Photoshop" not in found_skills, (
            f"Photoshop should NOT be detected (not in JD), got: {found_skills}"
        )

    def test_spring_boot_docker_sql_all_detected(self):
        """'Spring Boot, Docker, SQL' → should detect all 3."""
        session = _make_session_with_rounds([MHS_ROUND, NHS_ROUND])

        answer = "My stack includes Spring Boot, Docker, and SQL."
        found_skills = {name for name, _ in session.detect_mentioned_skills(answer)}

        assert "Spring Boot" in found_skills, (
            f"Expected 'Spring Boot' in found skills, got: {found_skills}"
        )
        assert "Docker" in found_skills, (
            f"Expected 'Docker' in found skills, got: {found_skills}"
        )
        assert "SQL" in found_skills, (
            f"Expected 'SQL' in found skills, got: {found_skills}"
        )

    def test_empty_answer_returns_empty(self):
        """Empty answer → detect_mentioned_skills returns []."""
        session = _make_session_with_rounds([MHS_ROUND])
        result = session.detect_mentioned_skills("")
        assert result == [], f"Expected [], got: {result}"

    def test_empty_skill_map_returns_empty(self):
        """No skill_coverage_map → detect_mentioned_skills returns []."""
        session = InterviewSession(session_id="test-session")
        session.skill_coverage_map = {}
        result = session.detect_mentioned_skills("I used Spring Boot and SQL.")
        assert result == [], f"Expected [], got: {result}"


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 2: Multi-skill coverage bump
# ─────────────────────────────────────────────────────────────────────────────

class TestMultiSkillCoverageBump:
    """Tests for the coverage bump logic when candidate mentions multiple skills."""

    @pytest.mark.asyncio
    async def test_not_started_bumped_to_low(self):
        """not_started skill mentioned → bumped to low."""
        # Current round is Spring Boot (evaluated by LLM), SQL is also mentioned
        session = _make_session_with_rounds([MHS_ROUND])
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,  # primary topic gets covered
            "strength": "strong",
            "one_line_note": "good answer",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        # Answer mentions SQL (side-skill) alongside Spring Boot (primary topic)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built microservices with Spring Boot and optimized SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # Spring Boot should be covered from evaluator score 4
        assert session.skill_coverage_map["Spring Boot"] == "covered", (
            f"Spring Boot should be 'covered', got: {session.skill_coverage_map['Spring Boot']}"
        )
        # SQL should be bumped from not_started → low
        assert session.skill_coverage_map["SQL"] == "low", (
            f"SQL should be 'low' (bumped from not_started), got: {session.skill_coverage_map['SQL']}"
        )

    @pytest.mark.asyncio
    async def test_low_bumped_to_medium(self):
        """low skill mentioned → bumped to medium."""
        session = _make_session_with_rounds([MHS_ROUND])
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "low"  # already low

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good answer",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built microservices with Spring Boot and optimized SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # SQL should be bumped from low → medium
        assert session.skill_coverage_map["SQL"] == "medium", (
            f"SQL should be 'medium' (bumped from low), got: {session.skill_coverage_map['SQL']}"
        )

    @pytest.mark.asyncio
    async def test_medium_not_bumped_to_covered(self):
        """medium skill mentioned → cannot jump to covered from bump (medium stays medium)."""
        session = _make_session_with_rounds([MHS_ROUND])
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "medium"  # already medium

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good answer",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built microservices with Spring Boot and optimized SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # SQL should NOT be bumped beyond medium — stays at medium
        assert session.skill_coverage_map["SQL"] == "medium", (
            f"SQL should stay 'medium' (bump can't reach covered), got: {session.skill_coverage_map['SQL']}"
        )

    @pytest.mark.asyncio
    async def test_covered_not_downgraded_by_bump(self):
        """covered skill mentioned → cannot downgrade (stays covered)."""
        session = _make_session_with_rounds([MHS_ROUND])
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "covered"  # already fully covered

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good answer",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built microservices with Spring Boot and optimized SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # SQL should remain covered — bump never downgrades
        assert session.skill_coverage_map["SQL"] == "covered", (
            f"SQL should stay 'covered' (no downgrade), got: {session.skill_coverage_map['SQL']}"
        )

    @pytest.mark.asyncio
    async def test_three_skills_mentioned_primary_evaluated_others_bumped(self):
        """3 skills mentioned: primary gets evaluator score, others get bumped."""
        # Set up two rounds: MHS with Spring Boot+SQL, NHS with Docker
        session = _make_session_with_rounds([MHS_ROUND, NHS_ROUND])
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"
        session.skill_coverage_map["Docker"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 3,  # primary gets medium
            "strength": "average",
            "one_line_note": "adequate",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I used Spring Boot for REST APIs, set up Docker containers, and wrote SQL queries.",
            known_skills=["Spring Boot", "SQL", "Docker"],
        )

        # Spring Boot: evaluator score 3 → medium
        assert session.skill_coverage_map["Spring Boot"] == "medium", (
            f"Spring Boot should be 'medium' from evaluator score 3, got: {session.skill_coverage_map['Spring Boot']}"
        )
        # SQL: bumped not_started → low
        assert session.skill_coverage_map["SQL"] == "low", (
            f"SQL should be 'low' (bump), got: {session.skill_coverage_map['SQL']}"
        )
        # Docker: bumped not_started → low
        assert session.skill_coverage_map["Docker"] == "low", (
            f"Docker should be 'low' (bump), got: {session.skill_coverage_map['Docker']}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 3: Cross-cluster detection
# ─────────────────────────────────────────────────────────────────────────────

class TestCrossClusterDetection:
    """Tests for Step B — detecting skills from different rounds."""

    @pytest.mark.asyncio
    async def test_sql_from_different_round_is_cross_cluster(self):
        """Spring Boot in current round (MHS), SQL in different round → SQL should be in cross_cluster_candidates."""
        # Round 0: Spring Boot only (current round)
        # Round 1: SQL only (different round)
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, MHS_ROUND_SQL_ONLY])
        session.current_round_index = 0  # In Spring Boot round
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot and optimized SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # A cross-cluster follow-up hint should be injected for SQL
        msgs = _system_messages(session)
        sql_hints = [m for m in msgs if "SQL" in m]
        assert sql_hints, (
            f"Expected a cross-cluster hint for SQL, system messages: {msgs}"
        )

    @pytest.mark.asyncio
    async def test_spring_boot_in_current_round_not_cross_cluster(self):
        """Spring Boot in current round, Spring Boot mentioned → NOT cross-cluster (it's current round skill)."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, MHS_ROUND_SQL_ONLY])
        session.current_round_index = 0  # In Spring Boot round
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot.",  # Only Spring Boot mentioned
            known_skills=["Spring Boot"],
        )

        # No cross-cluster hint should be injected for Spring Boot since it's current round
        msgs = _system_messages(session)
        spring_boot_cross_hints = [
            m for m in msgs
            if "Spring Boot" in m and "just mentioned" in m
        ]
        assert not spring_boot_cross_hints, (
            f"Spring Boot should NOT generate cross-cluster hint (it's current round), got: {spring_boot_cross_hints}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 4: NHS deferral during MHS round
# ─────────────────────────────────────────────────────────────────────────────

class TestNHSDeferralDuringMHSRound:
    """Tests for the NHS deferral logic — NHS skills are deferred during MHS rounds."""

    @pytest.mark.asyncio
    async def test_docker_nhs_skill_deferred_during_mhs_round(self):
        """In MHS round, Docker (NHS skill) mentioned → should be deferred (not in cross_cluster_candidates)."""
        # MHS round (Spring Boot), NHS round (Docker)
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, NHS_ROUND])
        session.current_round_index = 0  # In MHS round
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["Docker"] = "not_started"
        session.is_flexible = True

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot and also used Docker for containers.",
            known_skills=["Spring Boot", "Docker"],
        )

        # Docker (NHS) hint should NOT be injected during MHS round (deferred)
        msgs = _system_messages(session)
        docker_hints = [m for m in msgs if "Docker" in m and "just mentioned" in m]
        assert not docker_hints, (
            f"Docker (NHS) should be deferred during MHS round, but got hint: {docker_hints}"
        )

    @pytest.mark.asyncio
    async def test_sql_mhs_skill_from_other_cluster_not_deferred_during_mhs(self):
        """In MHS round (Spring Boot), SQL (MHS skill from other cluster) mentioned → NOT deferred."""
        # MHS round 0 (Spring Boot), MHS round 1 (SQL) — both are must_have
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, MHS_ROUND_SQL_ONLY])
        session.current_round_index = 0  # In Spring Boot MHS round
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"
        session.is_flexible = True

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot and wrote SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # SQL (from another MHS round) should generate a cross-cluster hint (NOT deferred)
        msgs = _system_messages(session)
        sql_hints = [m for m in msgs if "SQL" in m and "just mentioned" in m]
        assert sql_hints, (
            f"SQL (MHS) from other cluster should NOT be deferred, expected hint but got: {msgs}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 5: Redundancy prevention
# ─────────────────────────────────────────────────────────────────────────────

class TestRedundancyPrevention:
    """Tests that already-covered skills are excluded from cross_cluster_candidates."""

    @pytest.mark.asyncio
    async def test_already_covered_sql_excluded_from_cross_cluster(self):
        """SQL already 'covered' → cross_cluster_candidates should NOT include it."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, MHS_ROUND_SQL_ONLY])
        session.current_round_index = 0
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "covered"  # Already fully covered

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot and wrote SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # SQL is already covered — no cross-cluster hint should be injected for it
        msgs = _system_messages(session)
        sql_hints = [m for m in msgs if "SQL" in m and "just mentioned" in m]
        assert not sql_hints, (
            f"SQL is already covered, should NOT get cross-cluster hint, got: {sql_hints}"
        )

    @pytest.mark.asyncio
    async def test_covered_current_round_skill_skips_followup_hint(self):
        """SQL already 'covered' in current round → _skip_followup = True (no misaligned/incomplete hint)."""
        session = _make_session_with_rounds([MHS_ROUND])
        session.current_round_index = 0
        session.skill_coverage_map["Spring Boot"] = "covered"  # already covered
        session.skill_coverage_map["SQL"] = "covered"

        eval_result = {
            "topic": "Spring Boot",
            "score": 2,  # low score but skill already covered
            "strength": "weak",
            "one_line_note": "shallow",
            "alignment": 4,
            "is_complete": False,
            "missing_aspects": "deployment details",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I used Spring Boot.",
            known_skills=["Spring Boot"],
        )

        # No INCOMPLETE or MISALIGNED hint should be injected for an already-covered skill
        msgs = _system_messages(session)
        followup_hints = [m for m in msgs if "INCOMPLETE RESPONSE" in m or "MISALIGNED" in m]
        assert not followup_hints, (
            f"Already-covered skill should suppress follow-up hints, got: {followup_hints}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 6: Follow-up trigger logic
# ─────────────────────────────────────────────────────────────────────────────

class TestFollowUpTrigger:
    """Tests for Step C — follow-up hint injection and priority selection."""

    @pytest.mark.asyncio
    async def test_not_started_prioritized_over_low(self):
        """SQL (not_started) and Docker (low) → SQL should be chosen (lower coverage = higher priority)."""
        # Round 0: Spring Boot (current)
        # Round 1: SQL (not_started) — cross-cluster candidate
        # Round 2: Docker (low) — also cross-cluster candidate (NHS)
        MHS_ROUND_SQL = {
            "type": "must_have_skills",
            "display_name": "Must-Have Skills",
            "jd_skills": ["SQL"],
            "custom_skills": [],
            "planned_questions": 3,
            "leftover_seconds": 0,
        }
        DOCKER_ROUND = {
            "type": "must_have_skills",  # Using MHS for Docker here to avoid deferral
            "display_name": "Must-Have Skills 2",
            "jd_skills": ["Docker"],
            "custom_skills": [],
            "planned_questions": 3,
            "leftover_seconds": 0,
        }
        rounds = [MHS_ROUND_SINGLE, MHS_ROUND_SQL, DOCKER_ROUND]
        session = _make_session_with_rounds(rounds)
        session.current_round_index = 0  # In Spring Boot round
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"
        session.skill_coverage_map["Docker"] = "low"

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot, wrote SQL queries, and used Docker.",
            known_skills=["Spring Boot", "SQL", "Docker"],
        )

        msgs = _system_messages(session)
        # There should be exactly one cross-cluster follow-up hint
        cross_hints = [m for m in msgs if "just mentioned" in m]
        assert len(cross_hints) >= 1, f"Expected at least one cross-cluster hint, got: {msgs}"
        # The hint should be for SQL (not_started = priority 0) not Docker (low = priority 1)
        assert "SQL" in cross_hints[0], (
            f"SQL (not_started) should have higher priority than Docker (low). Got: {cross_hints[0]}"
        )
        assert "Docker" not in cross_hints[0], (
            f"Docker (low) should NOT be chosen over SQL (not_started). Got: {cross_hints[0]}"
        )

    @pytest.mark.asyncio
    async def test_follow_up_already_triggered_no_additional_hint(self):
        """follow_up_triggered_this_question = True → no additional hint injected."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, MHS_ROUND_SQL_ONLY])
        session.current_round_index = 0
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"
        session.follow_up_triggered_this_question = True  # Already triggered

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot and wrote SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        # Since follow_up_triggered_this_question was already True, no new cross-cluster hint
        msgs = _system_messages(session)
        cross_hints = [m for m in msgs if "just mentioned" in m]
        assert not cross_hints, (
            f"No cross-cluster hint should be injected when follow_up already triggered, got: {cross_hints}"
        )

    @pytest.mark.asyncio
    async def test_follow_up_triggered_sets_flag(self):
        """Cross-cluster follow-up injected → follow_up_triggered_this_question becomes True."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE, MHS_ROUND_SQL_ONLY])
        session.current_round_index = 0
        session.skill_coverage_map["Spring Boot"] = "not_started"
        session.skill_coverage_map["SQL"] = "not_started"
        session.follow_up_triggered_this_question = False

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST services with Spring Boot and wrote SQL queries.",
            known_skills=["Spring Boot", "SQL"],
        )

        assert session.follow_up_triggered_this_question is True, (
            "follow_up_triggered_this_question should be True after cross-cluster hint is injected"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 7: Irrelevant skill (not in JD)
# ─────────────────────────────────────────────────────────────────────────────

class TestIrrelevantSkill:
    """Tests that skills not tracked in skill_coverage_map are not detected."""

    def test_photoshop_not_in_skill_coverage_map(self):
        """Photoshop not in skill_coverage_map → detect_mentioned_skills returns nothing for it."""
        session = _make_session_with_rounds([MHS_ROUND])
        # Confirm Photoshop is NOT in the map
        assert "Photoshop" not in session.skill_coverage_map

        answer = "I designed the UI in Photoshop and wrote backend code."
        found_skills = {name for name, _ in session.detect_mentioned_skills(answer)}

        assert "Photoshop" not in found_skills, (
            f"Photoshop (not in JD) should not be detected, got: {found_skills}"
        )

    def test_irrelevant_skills_dont_pollute_detected_set(self):
        """Multiple irrelevant skills mentioned → none detected, JD skills still detected correctly."""
        session = _make_session_with_rounds([MHS_ROUND])

        answer = "I used Photoshop, Figma, and Illustrator for design, but also Spring Boot for backend."
        found_skills = {name for name, _ in session.detect_mentioned_skills(answer)}

        # JD skill should be detected
        assert "Spring Boot" in found_skills, f"Spring Boot should be detected, got: {found_skills}"
        # Non-JD skills should not appear
        assert "Photoshop" not in found_skills
        assert "Figma" not in found_skills
        assert "Illustrator" not in found_skills


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 8: Coverage scoring from evaluator
# ─────────────────────────────────────────────────────────────────────────────

class TestCoverageScoringFromEvaluator:
    """Tests that evaluator scores correctly map to coverage levels."""

    @pytest.mark.asyncio
    async def test_score_1_maps_to_low_flexible(self):
        """Score 1 → low (flexible mode: score 1 = mention only → low)."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = True
        session.skill_coverage_map["Spring Boot"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 1,
            "strength": "weak",
            "one_line_note": "mention only",
            "alignment": 4,
            "is_complete": False,
            "missing_aspects": "everything",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I know Spring Boot.",
            known_skills=["Spring Boot"],
        )

        assert session.skill_coverage_map["Spring Boot"] == "low", (
            f"Score 1 in flexible mode should → low, got: {session.skill_coverage_map['Spring Boot']}"
        )

    @pytest.mark.asyncio
    async def test_score_2_maps_to_low(self):
        """Score 2 → low."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = True
        session.skill_coverage_map["Spring Boot"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 2,
            "strength": "weak",
            "one_line_note": "shallow",
            "alignment": 4,
            "is_complete": False,
            "missing_aspects": "details",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built some Spring Boot services.",
            known_skills=["Spring Boot"],
        )

        assert session.skill_coverage_map["Spring Boot"] == "low", (
            f"Score 2 should → low, got: {session.skill_coverage_map['Spring Boot']}"
        )

    @pytest.mark.asyncio
    async def test_score_3_maps_to_medium(self):
        """Score 3 → medium."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = True
        session.skill_coverage_map["Spring Boot"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 3,
            "strength": "average",
            "one_line_note": "adequate",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built REST APIs with Spring Boot, handling dependency injection and MVC patterns.",
            known_skills=["Spring Boot"],
        )

        assert session.skill_coverage_map["Spring Boot"] == "medium", (
            f"Score 3 should → medium, got: {session.skill_coverage_map['Spring Boot']}"
        )

    @pytest.mark.asyncio
    async def test_score_4_maps_to_covered(self):
        """Score 4 → covered."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = True
        session.skill_coverage_map["Spring Boot"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 4,
            "strength": "strong",
            "one_line_note": "good depth",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I built and deployed Spring Boot microservices using Docker and Kubernetes.",
            known_skills=["Spring Boot"],
        )

        assert session.skill_coverage_map["Spring Boot"] == "covered", (
            f"Score 4 should → covered, got: {session.skill_coverage_map['Spring Boot']}"
        )

    @pytest.mark.asyncio
    async def test_score_5_maps_to_covered(self):
        """Score 5 → covered."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = True
        session.skill_coverage_map["Spring Boot"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 5,
            "strength": "exceptional",
            "one_line_note": "excellent depth with real-world examples",
            "alignment": 5,
            "is_complete": True,
            "missing_aspects": "",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I architected and led the migration of a monolith to Spring Boot microservices.",
            known_skills=["Spring Boot"],
        )

        assert session.skill_coverage_map["Spring Boot"] == "covered", (
            f"Score 5 should → covered, got: {session.skill_coverage_map['Spring Boot']}"
        )

    @pytest.mark.asyncio
    async def test_coverage_never_downgrades(self):
        """Coverage only upgrades — covered skill stays covered even with score 1."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = True
        session.skill_coverage_map["Spring Boot"] = "covered"  # Already covered

        eval_result = {
            "topic": "Spring Boot",
            "score": 1,  # Very low score
            "strength": "weak",
            "one_line_note": "mention only",
            "alignment": 4,
            "is_complete": False,
            "missing_aspects": "everything",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I know Spring Boot.",
            known_skills=["Spring Boot"],
        )

        assert session.skill_coverage_map["Spring Boot"] == "covered", (
            f"Coverage should never downgrade, but 'covered' became: {session.skill_coverage_map['Spring Boot']}"
        )

    @pytest.mark.asyncio
    async def test_score_1_no_update_in_fixed_mode(self):
        """Score 1 in fixed/timed mode → no coverage update (min score = 2 for fixed mode)."""
        session = _make_session_with_rounds([MHS_ROUND_SINGLE])
        session.is_flexible = False  # Fixed/timed mode
        session.skill_coverage_map["Spring Boot"] = "not_started"

        eval_result = {
            "topic": "Spring Boot",
            "score": 1,
            "strength": "weak",
            "one_line_note": "mention only",
        }
        handler = _make_handler(session, eval_result)
        await _run_evaluator(
            handler,
            question="Tell me about Spring Boot.",
            answer="I know Spring Boot.",
            known_skills=["Spring Boot"],
        )

        # In fixed mode, score 1 should NOT update coverage
        assert session.skill_coverage_map["Spring Boot"] == "not_started", (
            f"Score 1 in fixed mode should NOT update coverage, got: {session.skill_coverage_map['Spring Boot']}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Additional unit tests for detect_mentioned_skills() and mark_skill_covered()
# ─────────────────────────────────────────────────────────────────────────────

class TestDetectMentionedSkillsUnit:
    """Direct unit tests for the detect_mentioned_skills() method."""

    def test_case_insensitive_detection(self):
        """Skills should be detected case-insensitively."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Spring Boot": "not_started"}

        # Different casing in candidate answer
        found = {s for s, _ in session.detect_mentioned_skills("I used spring boot extensively.")}
        assert "Spring Boot" in found, f"Case-insensitive match failed, got: {found}"

    def test_word_boundary_prevents_false_positives(self):
        """Single-word skills use word boundary matching to avoid false positives."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Go": "not_started"}

        # "good" contains "go" but should NOT match the "Go" skill
        found = {s for s, _ in session.detect_mentioned_skills("I wrote good code.")}
        # "Go" skill should NOT match "good"
        assert "Go" not in found, (
            f"'Go' should not match inside 'good' (word boundary), got: {found}"
        )

    def test_word_boundary_matches_standalone_word(self):
        """Single-word skill 'Go' matches as standalone word."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Go": "not_started"}

        found = {s for s, _ in session.detect_mentioned_skills("I wrote microservices in Go.")}
        assert "Go" in found, f"'Go' as standalone word should match, got: {found}"

    def test_multiword_skill_substring_match(self):
        """Multi-word skills use substring matching."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Spring Boot": "not_started"}

        found = {s for s, _ in session.detect_mentioned_skills("I built apps with spring boot framework.")}
        assert "Spring Boot" in found, f"Multi-word skill should match via substring, got: {found}"

    def test_returns_current_coverage_level(self):
        """detect_mentioned_skills returns the current coverage level of matched skills."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {
            "Spring Boot": "medium",
            "SQL": "covered",
            "Docker": "not_started",
        }

        found_dict = {s: lvl for s, lvl in session.detect_mentioned_skills(
            "I used Spring Boot, SQL, and Docker."
        )}

        assert found_dict.get("Spring Boot") == "medium", f"Spring Boot level wrong: {found_dict}"
        assert found_dict.get("SQL") == "covered", f"SQL level wrong: {found_dict}"
        assert found_dict.get("Docker") == "not_started", f"Docker level wrong: {found_dict}"


class TestMarkSkillCoveredUnit:
    """Direct unit tests for mark_skill_covered() method."""

    def test_exact_match_updates_coverage(self):
        """Exact skill name as topic → marks coverage correctly."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Spring Boot": "not_started"}

        session.mark_skill_covered("Spring Boot", level="medium")
        assert session.skill_coverage_map["Spring Boot"] == "medium"

    def test_substring_match_updates_coverage(self):
        """Topic contains skill name → marks coverage via substring match."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"SQL": "not_started"}

        session.mark_skill_covered("SQL database optimization", level="low")
        assert session.skill_coverage_map["SQL"] == "low"

    def test_coverage_never_downgrades(self):
        """Coverage only upgrades — lower level does not downgrade."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Spring Boot": "covered"}

        session.mark_skill_covered("Spring Boot", level="low")
        assert session.skill_coverage_map["Spring Boot"] == "covered", (
            "mark_skill_covered should never downgrade coverage"
        )

    def test_coverage_upgrades_correctly(self):
        """not_started → low → medium → covered upgrade chain."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"SQL": "not_started"}

        session.mark_skill_covered("SQL", level="low")
        assert session.skill_coverage_map["SQL"] == "low"

        session.mark_skill_covered("SQL", level="medium")
        assert session.skill_coverage_map["SQL"] == "medium"

        session.mark_skill_covered("SQL", level="covered")
        assert session.skill_coverage_map["SQL"] == "covered"

    def test_unknown_topic_does_nothing(self):
        """Topic that doesn't match any skill → no changes."""
        session = InterviewSession(session_id="test")
        session.skill_coverage_map = {"Spring Boot": "not_started"}

        session.mark_skill_covered("Photoshop", level="covered")
        assert session.skill_coverage_map["Spring Boot"] == "not_started", (
            "Unknown topic should not affect any skill coverage"
        )


class TestSkillsTopicMatchUnit:
    """Direct unit tests for the _skills_topic_match() static method."""

    def test_exact_substring_match_forward(self):
        """Skill is substring of topic."""
        assert InterviewSession._skills_topic_match("SQL", "SQL query optimization") is True

    def test_exact_substring_match_reverse(self):
        """Topic is substring of skill."""
        assert InterviewSession._skills_topic_match("SQL query optimization", "SQL") is True

    def test_keyword_overlap_match(self):
        """Keyword overlap (≥2 keywords) triggers match."""
        # Both contain "cloud" and "platforms"
        assert InterviewSession._skills_topic_match(
            "cloud platforms experience",
            "familiarity with cloud platforms such as AWS"
        ) is True

    def test_no_match_for_unrelated(self):
        """Unrelated skill and topic → no match."""
        assert InterviewSession._skills_topic_match("Spring Boot", "Photoshop design") is False

    def test_empty_inputs_return_false(self):
        """Empty skill or topic → False."""
        assert InterviewSession._skills_topic_match("", "SQL") is False
        assert InterviewSession._skills_topic_match("SQL", "") is False
        assert InterviewSession._skills_topic_match("", "") is False
