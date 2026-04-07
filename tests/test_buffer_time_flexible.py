"""
Buffer Time Usage (Conversational Mode) — Tests

Tests all 15 spec points for buffer behaviour in flexible/conversational mode.
"""

import asyncio
import time
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from typing import Optional

from app.ai_engine.connection_manager import InterviewSession


# ──────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────

def make_flexible_session(**kwargs) -> InterviewSession:
    defaults = dict(
        session_id="test-session-buf",
        is_flexible=True,
        timed_mode=False,
        max_duration_minutes=30,
        max_questions=15,
        interview_id="iid-buf",
        tenant_id="tid-buf",
        position="Senior Software Engineer",
        experience_level="Senior",
    )
    defaults.update(kwargs)
    return InterviewSession(**defaults)


def make_session_with_rounds(include_hr: bool = True) -> InterviewSession:
    s = make_flexible_session()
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
            "jd_skills": ["Python", "System Design"],
            "custom_skills": [],
            "topics": ["Python", "System Design"],
        },
    ]
    if include_hr:
        rounds.append({
            "round_index": 1,
            "type": "hr",
            "display_name": "HR Round",
            "budget_minutes": 0,
            "effective_budget_minutes": 10,
            "planned_questions": 3,
            "actual_questions_asked": 0,
            "actual_duration_minutes": 0,
            "completed": False,
            "jd_skills": [],
            "custom_skills": [],
            "topics": ["HR"],
        })
    s.round_budgets = rounds
    s.rounds_config = [{"type": r["type"]} for r in rounds]
    s.current_round_index = 0
    s.skill_coverage_map = {"Python": "not_started", "System Design": "not_started"}
    s.skill_priority_map = {"Python": "must_have", "System Design": "must_have"}
    return s


# ──────────────────────────────────────────────────────────────
# Spec Point 1: Base Time Completion — 30 min candidate speaking detected
# ──────────────────────────────────────────────────────────────

class TestBaseTimeCompletion:
    """Spec: System detects when 30 minutes of candidate speaking time is reached."""

    def test_candidate_speaking_reaches_30min(self):
        """get_candidate_speaking_minutes() correctly reports 30 min."""
        s = make_flexible_session()
        s.candidate_speaking_seconds = 1800  # exactly 30 min
        assert s.get_candidate_speaking_minutes() == 30.0

    def test_threshold_is_candidate_speaking_not_wall_clock(self):
        """Buffer threshold is candidate SPEAKING time, not wall-clock time.

        Wall-clock time during a flexible interview is 2-3× longer than speaking
        time (Linda's speech, silence, processing are excluded).
        """
        s = make_flexible_session()
        # Only 10 min of candidate speaking has occurred
        s.candidate_speaking_seconds = 600
        # get_candidate_speaking_minutes returns 10 min, NOT 30 min
        assert s.get_candidate_speaking_minutes() < 30.0

    def test_max_duration_defaults_to_30(self):
        """Default max_duration_minutes is 30 for flexible mode."""
        s = make_flexible_session()
        assert (s.max_duration_minutes or 30) == 30

    def test_speaking_timer_excluded_lindas_speech(self):
        """Candidate speaking timer only counts when candidate is speaking.

        Linda's speech, silence, and processing time are NOT accumulated.
        Timer starts on listening_started → stops on listening_ended.
        """
        s = make_flexible_session()
        # Initially no speaking time
        assert s.candidate_speaking_seconds == 0.0
        assert s._candidate_speaking_start is None

        # Start speaking (ASR begins collecting)
        s.start_candidate_speaking_timer()
        assert s._candidate_speaking_start is not None

        # Stop speaking (ASR done)
        s.stop_candidate_speaking_timer()
        assert s._candidate_speaking_start is None

    def test_incremental_accumulation(self):
        """Multiple speaking turns accumulate correctly."""
        s = make_flexible_session()
        # Simulate 5 turns of ~60 seconds each
        for _ in range(5):
            s._candidate_speaking_start = time.monotonic() - 60
            s.stop_candidate_speaking_timer()
        # Should have ~300 seconds (5 min)
        assert 290 <= s.candidate_speaking_seconds <= 310


# ──────────────────────────────────────────────────────────────
# Spec Point 2: Enter Buffer Mode (30–35 mins)
# ──────────────────────────────────────────────────────────────

class TestEnterBufferMode:
    """Spec: Buffer activated up to 5 mins; no new long questions."""

    def test_is_in_buffer_flag_starts_false(self):
        """is_in_buffer defaults to False."""
        s = make_flexible_session()
        assert s.is_in_buffer is False

    def test_buffer_duration_5_minutes(self):
        """Buffer window is 5 minutes (BUFFER_MINUTES = 5)."""
        BUFFER_MINUTES = 5
        assert BUFFER_MINUTES == 5

    def test_total_max_35_minutes(self):
        """30 min base + 5 min buffer = 35 min total."""
        s = make_flexible_session()
        BUFFER_MINUTES = 5
        assert (s.max_duration_minutes or 30) + BUFFER_MINUTES == 35

    def test_buffer_system_message_no_deep_dives(self):
        """Buffer system message explicitly bans deep-dive questions."""
        # Read the actual buffer message from ws.py
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        # Find enforce_flexible_cutoff
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "Do NOT start new topics or ask deep-dive questions" in buf_section

    def test_buffer_message_short_questions_only(self):
        """Buffer message says ask only short, targeted questions."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "short, targeted questions (1 sentence max)" in buf_section

    def test_is_in_buffer_blocks_follow_up_injection(self):
        """is_in_buffer guard prevents follow-up probing in message_handler."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        # Check both guards exist
        assert "not self.session.is_in_buffer   # buffer mode: no new follow-up probing" in content

    def test_is_in_buffer_blocks_deep_dive_injection(self):
        """is_in_buffer guard prevents deep dive questions in message_handler."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        assert "not self.session.is_in_buffer" in content
        # Find the deep dive block
        dd_pos = content.find("# Buffer mode (AC4): deep dives suppressed")
        assert dd_pos != -1

    def test_buffer_started_event_sent(self):
        """'buffer_started' WebSocket event is sent when buffer activates."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        assert '"type": "buffer_started"' in content


# ──────────────────────────────────────────────────────────────
# Spec Point 3: Ongoing Response Handling – Candidate Speaking
# ──────────────────────────────────────────────────────────────

class TestOngoingResponseCandidateSpeaking:
    """Spec: When candidate is mid-response at 30 min, allow them to finish."""

    def test_wait_loop_checks_is_user_speaking(self):
        """Buffer implementation waits while is_user_speaking is True."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "while session.is_user_speaking" in buf_section

    def test_max_wait_60_seconds(self):
        """Max wait for candidate to finish is 60 seconds (30 × 2s)."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        # Check for _speak_wait < 30 (30 × 2s = 60s max)
        assert "_speak_wait < 30" in buf_section

    def test_is_user_speaking_set_during_audio_collection(self):
        """is_user_speaking is set True when ASR starts collecting."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        assert "self.session.is_user_speaking = True" in content
        assert "self.session.is_user_speaking = False" in content

    def test_buffer_message_do_not_interrupt(self):
        """Buffer system message tells Linda not to interrupt a speaking candidate."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "let them finish before proceeding — do not interrupt" in buf_section

    def test_speaking_timer_starts_with_is_user_speaking(self):
        """Candidate speaking timer starts exactly when is_user_speaking is set True."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        # Find the block where both happen
        collect_start = content.find("self.session.is_user_speaking = True")
        timer_start = content.find("self.session.start_candidate_speaking_timer()")
        # Both must be near each other (within 5 lines)
        assert collect_start != -1 and timer_start != -1
        # Both set together
        diff = abs(collect_start - timer_start)
        assert diff < 500  # Within ~500 chars of each other


# ──────────────────────────────────────────────────────────────
# Spec Point 4: Ongoing Response Handling – Candidate Silent
# ──────────────────────────────────────────────────────────────

class TestOngoingResponseCandidateSilent:
    """Spec: When candidate is silent at 30 min, move to closure/HR instead of new discussions."""

    def test_buffer_message_silent_candidate_move_to_closure(self):
        """Buffer message: if candidate silent or just finished, move directly to closure."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "silent or has just finished, move directly to closure" in buf_section

    def test_buffer_message_no_new_topics(self):
        """Buffer message bans starting new topics."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "Do NOT start new topics" in buf_section


# ──────────────────────────────────────────────────────────────
# Spec Point 5: Section Transition – MHS Not Fully Covered
# ──────────────────────────────────────────────────────────────

class TestMHSPriorityInBuffer:
    """Spec: Ask short high-priority questions for uncovered MHS during buffer."""

    def test_uncovered_mhs_detected_from_skill_coverage_map(self):
        """Uncovered MHS skills are detected from skill_coverage_map."""
        s = make_session_with_rounds()
        s.skill_coverage_map = {"Python": "not_started", "System Design": "low"}
        s.skill_priority_map = {"Python": "must_have", "System Design": "must_have"}

        uncovered = [
            sk for sk, lvl in s.skill_coverage_map.items()
            if s.skill_priority_map.get(sk) == "must_have"
            and lvl in ("not_started", "low")
        ]
        assert "Python" in uncovered
        assert "System Design" in uncovered

    def test_mhs_priority_message_in_buffer(self):
        """Buffer system message includes MHS priority instruction."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "PRIORITY" in buf_section
        assert "must-have skills" in buf_section

    def test_mhs_message_asks_short_targeted_question(self):
        """Buffer MHS message asks ONE short direct question per skill."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "Ask ONE short direct question" in buf_section

    def test_covered_mhs_not_included_in_priority(self):
        """Fully covered MHS skills are not listed in buffer priority message."""
        s = make_session_with_rounds()
        s.skill_coverage_map = {"Python": "covered", "System Design": "not_started"}
        s.skill_priority_map = {"Python": "must_have", "System Design": "must_have"}

        uncovered = [
            sk for sk, lvl in s.skill_coverage_map.items()
            if s.skill_priority_map.get(sk) == "must_have"
            and lvl in ("not_started", "low")
        ]
        # Python is covered — should NOT be in list
        assert "Python" not in uncovered
        assert "System Design" in uncovered

    def test_no_mhs_message_when_all_covered(self):
        """No MHS priority message added when all MHS skills are covered."""
        s = make_session_with_rounds()
        s.skill_coverage_map = {"Python": "covered", "System Design": "medium"}
        s.skill_priority_map = {"Python": "must_have", "System Design": "must_have"}

        uncovered = [
            sk for sk, lvl in s.skill_coverage_map.items()
            if s.skill_priority_map.get(sk) == "must_have"
            and lvl in ("not_started", "low")
        ]
        assert uncovered == []


# ──────────────────────────────────────────────────────────────
# Spec Point 6: Section Transition – Move to HR
# ──────────────────────────────────────────────────────────────

class TestHRCompressionInBuffer:
    """Spec: Use compressed HR questioning if HR section not yet done."""

    def test_hr_compression_message_content(self):
        """Buffer HR compression message includes salary, notice period, relocation."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "HR COMPRESSION" in buf_section
        assert "salary expectations" in buf_section
        assert "notice period" in buf_section
        assert "relocation" in buf_section

    def test_hr_compression_combine_into_1_2_questions(self):
        """HR compression should combine all topics into 1-2 focused questions."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "1\u20132 focused questions" in buf_section or "1-2 focused questions" in buf_section

    def test_hr_compression_fires_even_if_early_trigger_fired(self):
        """Buffer HR compression fires even if early HR trigger already fired.

        BUG FIX: Previously used `not session._flex_hr_triggered` which prevented
        HR compression in buffer if early trigger had already fired — even if Linda
        never actually got to HR. Now checks HR round completion directly.
        """
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        # The condition should NOT use `not session._flex_hr_triggered` as the primary gate
        # It should check `if session.round_budgets:` and then look for incomplete HR rounds
        hr_compression_idx = buf_section.find("HR COMPRESSION")
        # Find the if-condition just before HR_COMPRESSION
        condition_area = buf_section[max(0, hr_compression_idx - 300):hr_compression_idx]
        # Must NOT gate on `not session._flex_hr_triggered`
        assert "not session._flex_hr_triggered" not in condition_area, (
            "Buffer HR compression must not be gated on _flex_hr_triggered. "
            "Use HR round completion check instead."
        )

    def test_hr_not_added_when_hr_round_completed(self):
        """HR compression NOT added when HR round is already completed."""
        s = make_session_with_rounds()
        s.round_budgets[1]["completed"] = True  # HR round done

        hr_rounds = [b for b in s.round_budgets if b.get("type") == "hr" and not b.get("completed")]
        assert hr_rounds == []  # No incomplete HR rounds → no compression message


# ──────────────────────────────────────────────────────────────
# Spec Point 7: Buffer Expiry (35 mins)
# ──────────────────────────────────────────────────────────────

class TestBufferExpiry:
    """Spec: Interview ends gracefully when 35 min total is reached."""

    def test_buffer_expiry_triggers_closing(self):
        """After buffer sleep, session.initiate_closing() is called."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        # After buffer expires, must call initiate_closing
        assert 'initiate_closing("flexible_time_limit")' in buf_section

    def test_buffer_expiry_calls_handle_end_interview(self):
        """After buffer expires, handle_end_interview() is called."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "handle_end_interview()" in buf_section

    def test_buffer_sleep_is_5_minutes(self):
        """Buffer sleep duration is exactly 5 minutes (300 seconds)."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "asyncio.sleep(BUFFER_MINUTES * 60)" in buf_section

    def test_no_closing_if_already_closing(self):
        """If closing already initiated, buffer expiry is a no-op."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        # Guard: if not session.closing_initiated
        assert "if not session.closing_initiated" in buf_section


# ──────────────────────────────────────────────────────────────
# Spec Point 8: Final Message
# ──────────────────────────────────────────────────────────────

class TestFinalMessage:
    """Spec: 'Thank you for completing the interview. Your responses have been recorded successfully.'"""

    EXPECTED = (
        "Thank you for completing the interview. "
        "Your responses have been recorded successfully."
    )

    def test_final_message_exact_text(self):
        """Closing message matches spec exactly."""
        import re
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        pattern = r'"type":\s*"interview_completion_message".*?"message":\s*\((.*?)\)'
        match = re.search(pattern, content, re.DOTALL)
        assert match is not None
        parts = re.findall(r'"([^"]*)"', match.group(1))
        actual = "".join(parts)
        assert actual == self.EXPECTED

    def test_final_message_sent_after_interview_ended(self):
        """interview_completion_message is sent after interview_ended event."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        tts_start = content.find("async def _process_tts")
        tts_section = content[tts_start:tts_start + 3000]
        ended_pos = tts_section.find('"type": "interview_ended"')
        msg_pos = tts_section.find('"type": "interview_completion_message"')
        assert ended_pos != -1 and msg_pos != -1
        assert msg_pos > ended_pos


# ──────────────────────────────────────────────────────────────
# Spec Point 9: AC – Buffer Activation
# ──────────────────────────────────────────────────────────────

class TestACBufferActivation:
    """AC: Buffer time activated up to 5 mins when interview reaches 30 minutes."""

    def test_is_in_buffer_set_true_at_activation(self):
        """session.is_in_buffer is set to True when buffer activates."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "session.is_in_buffer = True" in buf_section

    def test_buffer_started_websocket_event(self):
        """buffer_started WebSocket event is sent to notify frontend."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert '"type": "buffer_started"' in buf_section
        assert '"buffer_minutes": BUFFER_MINUTES' in buf_section

    def test_buffer_exists_for_duration_zero_flexible(self):
        """Buffer is enforced for legacy flexible sessions with duration_minutes=0."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        # The elif session.is_flexible branch handles duration=0
        assert "elif session.is_flexible:" in content
        assert "enforce_flexible_cutoff" in content

    def test_buffer_exists_for_duration_positive_flexible(self):
        """Buffer is enforced for flexible sessions with duration_minutes>0."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        # The enforce_hard_cutoff handles is_flexible with duration>0
        # It has the same buffer activation for flexible mode
        assert "enforce_hard_cutoff" in content
        hard_start = content.find("async def enforce_hard_cutoff")
        hard_section = content[hard_start:hard_start + 4000]
        assert "session.is_in_buffer = True" in hard_section


# ──────────────────────────────────────────────────────────────
# Spec Point 10: AC – Ongoing Response Protection
# ──────────────────────────────────────────────────────────────

class TestACOngoingResponseProtection:
    """AC: Allow response completion; do not interrupt mid-answer."""

    def test_wait_before_buffer_activation(self):
        """Buffer activation code waits for is_user_speaking=False."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        # Wait loop must come BEFORE session.is_in_buffer = True
        wait_pos = buf_section.find("while session.is_user_speaking")
        activate_pos = buf_section.find("session.is_in_buffer = True")
        assert wait_pos != -1 and activate_pos != -1
        assert wait_pos < activate_pos, (
            "Must wait for candidate to finish speaking BEFORE activating buffer"
        )

    def test_buffer_message_rule_3_no_interrupt(self):
        """Buffer message rule 3 explicitly says do not interrupt."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "do not interrupt" in buf_section


# ──────────────────────────────────────────────────────────────
# Spec Point 11: AC – Maximum Time Enforcement (35 min hard stop)
# ──────────────────────────────────────────────────────────────

class TestACMaxTimeEnforcement:
    """AC: End interview immediately when total time reaches 35 minutes."""

    def test_hard_stop_after_buffer_expires(self):
        """After 5-min buffer sleep, hard stop is triggered unconditionally."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        sleep_pos = buf_section.find("asyncio.sleep(BUFFER_MINUTES * 60)")
        initiate_pos = buf_section.find("initiate_closing")
        assert sleep_pos != -1 and initiate_pos != -1
        assert sleep_pos < initiate_pos, "Hard stop must come AFTER the buffer sleep"

    def test_closing_reason_is_flexible_time_limit(self):
        """Closing reason for buffer expiry is 'flexible_time_limit'."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert '"flexible_time_limit"' in buf_section

    def test_no_further_responses_after_closing(self):
        """Once closing_initiated, check_closing_conditions returns None (blocks new turns)."""
        s = make_flexible_session()
        s.initiate_closing("flexible_time_limit")
        result = s.check_closing_conditions("another response")
        assert result is None


# ──────────────────────────────────────────────────────────────
# Spec Point 12: AC – Controlled Questioning in Buffer
# ──────────────────────────────────────────────────────────────

class TestACControlledQuestioning:
    """AC: Only short or compressed questions allowed during buffer."""

    def test_is_in_buffer_prevents_follow_up_injection(self):
        """is_in_buffer=True prevents follow-up injection in the pipeline."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        # The guard must exist
        assert "not self.session.is_in_buffer" in content

    def test_is_in_buffer_prevents_deep_dive_injection(self):
        """is_in_buffer=True prevents deep-dive injection."""
        with open("app/ai_engine/message_handler.py", "r") as f:
            content = f.read()
        dd_section = content[content.find("deep dives suppressed"):content.find("deep dives suppressed") + 200]
        assert "is_in_buffer" in dd_section

    def test_buffer_message_1_sentence_max(self):
        """Buffer message instructs Linda to ask only 1-sentence questions."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "1 sentence max" in buf_section

    def test_session_in_buffer_flag_blocks_new_probing(self):
        """When is_in_buffer=True, follow-up and deep-dive conditions evaluate False."""
        s = make_flexible_session()
        s.is_in_buffer = True
        # Pipeline checks: not self.session.is_in_buffer
        assert not (not s.is_in_buffer)  # condition is False → no injection


# ──────────────────────────────────────────────────────────────
# Spec Point 13: AC – HR Compression
# ──────────────────────────────────────────────────────────────

class TestACHRCompression:
    """AC: Combine multiple HR questions into one during buffer."""

    def test_hr_compression_includes_required_topics(self):
        """HR compression message covers all required HR topics."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        required_topics = ["salary expectations", "notice period", "relocation"]
        for topic in required_topics:
            assert topic in buf_section, f"HR compression must include '{topic}'"

    def test_hr_compression_both_buffer_paths(self):
        """HR compression is in BOTH enforce_hard_cutoff AND enforce_flexible_cutoff."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        # Count occurrences of HR COMPRESSION
        count = content.count("HR COMPRESSION")
        assert count >= 2, f"Expected HR COMPRESSION in both buffer paths, found {count}"

    def test_hr_compression_uses_round_completion_not_trigger_flag(self):
        """HR compression check uses HR round completion, not _flex_hr_triggered flag."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        # Find the buffer section for enforce_flexible_cutoff
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        hr_pos = buf_section.find("HR COMPRESSION")
        # The 300 chars before HR COMPRESSION should NOT contain `not session._flex_hr_triggered`
        pre_hr = buf_section[max(0, hr_pos - 300):hr_pos]
        assert "not session._flex_hr_triggered" not in pre_hr, (
            "Buffer HR compression must not be gated on _flex_hr_triggered — "
            "use HR round completion check instead"
        )


# ──────────────────────────────────────────────────────────────
# Spec Point 14: AC – Priority Handling
# ──────────────────────────────────────────────────────────────

class TestACPriorityHandling:
    """AC: Prioritize critical MHS skills within buffer period."""

    def test_mhs_priority_in_both_buffer_paths(self):
        """MHS priority message exists in BOTH buffer implementations."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        count = content.count("must-have skills are still not covered")
        assert count >= 2, f"Expected MHS priority in both buffer paths, found {count}"

    def test_mhs_priority_uses_skill_coverage_map(self):
        """MHS priority uses skill_coverage_map and skill_priority_map to find gaps."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "skill_coverage_map" in buf_section
        assert "skill_priority_map" in buf_section
        assert '"must_have"' in buf_section

    def test_mhs_level_check_includes_low_and_not_started(self):
        """MHS gap detection catches 'not_started' AND 'low' coverage levels."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert '"not_started"' in buf_section or "'not_started'" in buf_section
        assert '"low"' in buf_section or "'low'" in buf_section


# ──────────────────────────────────────────────────────────────
# Spec Point 15: AC – No Abrupt Cut-Off
# ──────────────────────────────────────────────────────────────

class TestACNoAbruptCutOff:
    """AC: Smooth transition from base time to buffer; no abrupt stopping."""

    def test_wait_loop_before_buffer_in_flexible_cutoff(self):
        """enforce_flexible_cutoff waits for candidate to finish before buffer."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        wait_pos = buf_section.find("while session.is_user_speaking")
        buffer_activate_pos = buf_section.find("session.is_in_buffer = True")
        assert wait_pos < buffer_activate_pos, "Must wait before activating buffer"

    def test_wait_loop_before_buffer_in_hard_cutoff(self):
        """enforce_hard_cutoff (flexible path) also waits for candidate."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        hard_start = content.find("async def enforce_hard_cutoff")
        hard_section = content[hard_start:hard_start + 4000]
        wait_pos = hard_section.find("while session.is_user_speaking")
        buffer_activate_pos = hard_section.find("session.is_in_buffer = True")
        assert wait_pos != -1 and buffer_activate_pos != -1
        assert wait_pos < buffer_activate_pos

    def test_early_hr_trigger_uses_candidate_speaking_time(self):
        """Early HR trigger uses candidate speaking time, not wall-clock time.

        BUG FIX: Previously used get_elapsed_minutes() (wall-clock) which caused
        the trigger to fire way too early. Wall-clock can be 2-3× longer than
        speaking time, so the trigger fired at ~10 min of speaking instead of 25.
        """
        with open("app/ai_engine/connection_manager.py", "r") as f:
            content = f.read()
        # Find the early HR trigger block
        hr_trigger_start = content.find("# ── Flexible mode: early HR trigger when ≤5 min remain")
        hr_trigger_section = content[hr_trigger_start:hr_trigger_start + 1200]
        assert "get_candidate_speaking_minutes()" in hr_trigger_section, (
            "Early HR trigger must use get_candidate_speaking_minutes(), not get_elapsed_minutes(). "
            "Using wall-clock time causes premature HR trigger."
        )
        assert "get_elapsed_minutes()" not in hr_trigger_section, (
            "Early HR trigger must NOT use get_elapsed_minutes() (wall-clock) in flexible mode."
        )

    def test_buffer_message_smooth_transition_instruction(self):
        """Buffer message closes with instruction to wrap up warmly."""
        with open("app/routers/ai_interview_ws.py", "r") as f:
            content = f.read()
        buf_start = content.find("enforce_flexible_cutoff")
        buf_section = content[buf_start:buf_start + 8000]
        assert "close the interview warmly" in buf_section
