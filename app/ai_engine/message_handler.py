"""WebSocket message handlers for the interview pipeline."""

import asyncio
import json
import logging
import re
import time
from typing import Any, Dict
from fastapi import WebSocket

from app.ai_engine.connection_manager import InterviewSession
from app.utils.tz import tz_now
from app.ai_engine.models.deep_agent import DeepInterviewAgent
from app.ai_engine.prompts import (
    CLOSING_SYSTEM_PROMPT,
    build_time_message,
    build_skill_coverage_injection,
    build_cross_cluster_follow_up_message,
    build_flexible_misaligned_message,
    build_flexible_incomplete_message,
    build_flexible_followup_transition_message,
    build_flexible_clarification_hint,
    build_long_answer_early_completion_message,
    build_long_answer_coverage_summary,
    build_non_repetition_injection,
    build_deepdive_result_message,
)
from app.services.ai_usage_helpers import (
    track_interview_asr, track_interview_tts, track_interview_llm,
)
from app.services.ai_usage_tracker import get_tracker
from app.config import settings
from app.ai_engine.transcript_enhancer import enhance_transcript

logger = logging.getLogger(__name__)


def _derive_deep_dive_intent(skill: str, experience_level: str, position: str) -> str:
    """Derive the deep dive intent for a skill in flexible/conversational mode.

    Returns a short intent phrase used in the [SYSTEM] deep dive trigger message.
    Intent choices: implementation details, system design and trade-offs,
    performance optimization, architectural decisions and trade-offs,
    problem-solving approach and real-world application.

    Logic:
    - Skill name keywords (architecture/perf/design) take highest priority.
    - Senior/lead/architect experience level → design/trade-offs.
    - Mid-level → problem-solving.
    - Default → implementation details.

    Only called in flexible mode — never used for fixed/timed mode.
    """
    skill_l = (skill or "").lower()
    exp_l = (experience_level or "").lower()
    pos_l = (position or "").lower()

    if any(kw in skill_l for kw in ("architect", "system design", "microservice", "distributed", "infrastructure", "cloud")):
        return "system design and trade-offs"
    if any(kw in skill_l for kw in ("performance", "optim", "cach", "scaling", "latency", "throughput", "index")):
        return "performance optimization"
    if any(kw in exp_l + pos_l for kw in ("senior", "lead", "principal", "architect", "staff")):
        return "architectural decisions and trade-offs"
    if any(kw in exp_l for kw in ("mid", "3 year", "4 year", "5 year")):
        return "problem-solving approach and real-world application"
    return "implementation details and practical experience"


def _flexible_question_is_valid(response: str, session) -> bool:
    """Check if a generated question is relevant for flexible/conversational mode.

    Returns False only when the response has no question mark AND references
    no skill from the current round — indicating Linda may have drifted off-topic.
    Only called in flexible mode; never used for fixed/timed mode.
    """
    text = response.strip()
    if not text or len(text) < 15:
        return False
    # Contains a question mark → it asked something, consider valid
    if "?" in text:
        return True
    # No question mark — check if it references a skill from the current round
    if session.current_round_index >= 0 and session.round_budgets:
        cur_round = session.round_budgets[session.current_round_index]
        all_skills = (cur_round.get("jd_skills") or []) + (cur_round.get("custom_skills") or [])
        text_lower = text.lower()
        if any(skill.lower() in text_lower for skill in all_skills):
            return True
    return False


def _split_long_answer_batches(text: str, batch_size: int = 350) -> list[str]:
    """Split a long answer into batches of ~batch_size chars at sentence boundaries.

    Splits at sentence-ending punctuation (. ! ?) followed by whitespace so each
    batch is a meaningful, coherent unit. Falls back to hard-splitting at batch_size
    if a single sentence exceeds the limit.

    Returns a list of batch strings. If text fits in one batch, returns [text].
    Only used in flexible mode long answer handling — never in fixed/timed mode.
    """
    text = text.strip()
    if len(text) <= batch_size:
        return [text]

    sentences = re.split(r'(?<=[.!?])\s+', text)
    batches: list[str] = []
    current = ""

    for sentence in sentences:
        if current and len(current) + 1 + len(sentence) > batch_size:
            batches.append(current.strip())
            current = sentence
        else:
            current = (current + " " + sentence).strip() if current else sentence
        # Hard-split any single sentence that exceeds the limit
        while len(current) > batch_size * 1.5:
            batches.append(current[:batch_size].strip())
            current = current[batch_size:].strip()

    if current:
        batches.append(current.strip())

    return batches if batches else [text]


def _detect_clarification_flexible(text: str) -> tuple[str, bool]:
    """Detect if a candidate utterance is a clarification request in flexible mode.

    Returns (clarification_type, is_relevant):
    - clarification_type: "question_repetition" | "scope" | "example" | "permission" | "irrelevant" | ""
      Empty string means NOT a clarification — treat as a normal answer.
    - is_relevant: True when the clarification relates to the current question;
      False for off-topic requests like "Can I skip this?" that need a redirect.

    Uses rule-based phrase matching — no LLM call, runs synchronously in the pipeline.
    Only called in flexible mode (AIU93). Never used in fixed/timed mode.
    """
    t = text.lower().strip()
    word_count = len(t.split())

    # Very long utterances are almost certainly real answers, not clarifications
    if word_count > 25:
        return "", True

    # ── Question Repetition ──
    _REPEAT_PHRASES = (
        "can you repeat", "could you repeat", "repeat the question",
        "say that again", "could you say that again", "say it again",
        "what was the question", "didn't catch that", "didn't get that",
        "pardon", "come again", "what did you ask", "i didn't hear",
        "can you say it again", "what was that", "could you rephrase",
        # Common "I don't understand the question" patterns
        "what do you mean by", "what exactly do you mean",
        "could you clarify", "not sure what you mean",
        "not sure what you're asking", "not sure what you are asking",
        "i don't understand", "i dont understand",
        "don't understand the question", "dont understand the question",
        "what exactly are you asking", "not clear on what",
        "i'm not clear", "im not clear",
    )
    if any(p in t for p in _REPEAT_PHRASES):
        return "question_repetition", True

    # ── Permission-Based Clarification ──
    # Checked BEFORE scope because "can i include" appears in both permission and scope
    # contexts. Permission phrases are more specific (mention domain/experience keywords)
    # and must take priority. Example: "Can I include my experience from another domain?"
    # should be permission, not scope. (AIU93)
    _PERMISSION_PHRASES = (
        "can i use my experience", "can i mention", "can i talk about",
        "is it okay if", "am i allowed to", "can i include experience",
        "from another domain", "from a different domain", "can i relate",
        "can i bring in", "can i draw from", "from a related",
        "can i use something", "can i reference", "can i apply",
        "can i use experience from",
    )
    if any(p in t for p in _PERMISSION_PHRASES):
        return "permission", True

    # ── Scope Clarification ──
    # NOTE: keep phrases specific — avoid single common words that appear in real answers
    _SCOPE_PHRASES = (
        "should i include", "can i include", "do i need to include",
        "what should i focus", "should i focus on", "which aspect",
        "how broad", "should i cover", "do you want me to cover",
        "both or just", "frontend or backend",
        "do you want both", "how much detail",
        "how deep should i", "in depth or high level",
        "do you want the full", "cover everything or",
    )
    if any(p in t for p in _SCOPE_PHRASES):
        return "scope", True

    # ── Example Clarification ──
    _EXAMPLE_PHRASES = (
        "can i give an example", "should i give an example",
        "do you want an example", "can i use an example",
        "do you want a real", "should i provide an example",
        "can i share an example", "do you want me to give an example",
        "real world example", "practical example", "want an example",
        "give a specific example", "use a specific",
    )
    if any(p in t for p in _EXAMPLE_PHRASES):
        return "example", True

    # ── Irrelevant / Off-topic Request ──
    _IRRELEVANT_PHRASES = (
        "can i skip", "can we skip", "skip this question",
        "take a break", "can i take a moment", "need a moment",
        "can we move to", "different question", "can i come back to this",
        "can i pass", "i want to pass",
    )
    if any(p in t for p in _IRRELEVANT_PHRASES):
        return "irrelevant", False

    return "", True


def _is_whisper_noise_hallucination(text: str) -> bool:
    """Detect Whisper phantom transcriptions produced from background noise or silence.

    Whisper does not output empty strings for non-speech audio — it hallucinates
    plausible text instead. These well-known patterns must be filtered before they
    corrupt the interview pipeline (advancing coverage, triggering question changes).

    Only flags unambiguous hallucination patterns; never filters real interview answers.
    """
    t = text.strip().lower()

    # Remove trailing punctuation for comparison
    t_stripped = t.rstrip('.,!? ')

    # Known Whisper silent-audio / ambient-noise hallucinations
    _KNOWN_HALLUCINATIONS = frozenset({
        # Most common Whisper silence outputs
        "thank you", "thanks",
        "thank you for watching", "thank you for listening",
        "thank you for your time", "thank you very much",
        "thank you for joining", "thank you for coming",
        "please subscribe", "like and subscribe",
        "you're welcome", "youre welcome",
        # Pure filler (no content)
        ".", "..", "...", "....", ".....",
        # Watermark patterns
        "subtitles by the amara.org community",
        "amara.org", "www.moretv.com",
        # Common Whisper artifacts for very short non-speech audio
        "the", "a", "i",
    })

    if t_stripped in _KNOWN_HALLUCINATIONS:
        return True

    # Square-bracket-only content: [Music], [Applause], [Noise], etc.
    # These are Whisper's notation for non-speech audio events.
    if re.fullmatch(r'(\[[^\]]+\]\s*)+\.?', t):
        return True

    return False


def _detect_off_topic_question_to_interviewer(text: str) -> bool:
    """Detect when a candidate is asking Linda a question about non-interview topics.

    Covers salary/compensation, company/team info, interview process/results,
    job details, and meta-questions about Linda herself.

    Only flags short utterances (≤ 25 words) to avoid false positives on real answers
    that happen to contain question words.

    Returns True when the candidate appears to be asking Linda directly.
    """
    t = text.lower().strip()
    if len(t.split()) > 25:
        return False

    _OTQ_PATTERNS = (
        # Salary / compensation
        "what's the salary", "what is the salary", "what's the pay",
        "how much does this pay", "salary range", "compensation for this",
        "what do i get paid", "what's the package",
        # Benefits / perks
        "what are the benefits", "health insurance", "what perks",
        "stock options", "any equity", "what bonus",
        # Company / team info
        "what does the company do", "tell me about the company",
        "how big is the team", "how many people in the team",
        "who would i report to", "who is the manager",
        "work from home policy", "remote work policy", "is it remote",
        "where is the office", "what's the location",
        # Interview process / results
        "what happens next", "when will i hear back", "what's the next step",
        "when do i find out", "will you give me feedback",
        "how many more rounds", "when will you let me know",
        "how long does the process", "when will i get the results",
        "what are the next steps",
        # Meta-questions about Linda
        "are you an ai", "are you a robot", "are you human",
        "is this a real person", "who are you", "are you real",
        "are you a real interviewer",
        # Job details / responsibilities
        "what will i be doing", "what are my responsibilities",
        "what does the job involve", "what's the job description",
        "what's the role about",
    )

    return any(p in t for p in _OTQ_PATTERNS)


class MessageHandler:
    """
    Handles the interview pipeline for a single WebSocket connection.

    Flow per turn:
      1. ASR  — collect all audio bytes → Whisper → transcript text
      2. LLM  — stream tokens from gpt-4o-mini, collect FULL response
      3. TTS  — ONE single API call for the full response → stream PCM

    Using a single TTS call per response gives natural, continuous speech
    with proper intonation — no choppy gaps between sentence chunks.
    """

    def __init__(
        self,
        websocket: WebSocket,
        session: InterviewSession,
        asr: Any,
        llm: DeepInterviewAgent,
        tts: Any,
        system_prompt: str = "",
        min_sentence_length: int = 10,
        min_tts_length: int = 15,
        session_language: str = "English",
        whisper_language: str = "en",
        allowed_languages: list = None,
    ):
        self.websocket = websocket
        self.session = session
        self.asr = asr
        self.llm = llm
        self.tts = tts
        self.system_prompt = system_prompt
        self.session_language = session_language
        self.whisper_language = whisper_language
        self.allowed_languages = allowed_languages or ["English"]

        # Called right after audio_end is sent — used by WS router to start question timer
        self.on_speaking_done = None
        # Set by the WS router after construction — used to broadcast to monitor connections
        self.connection_manager = None

        # Pipeline queues
        self.audio_queue: asyncio.Queue = asyncio.Queue()
        self.transcript_queue: asyncio.Queue = asyncio.Queue()
        # llm_queue now carries a single full-text string then None sentinel
        self.llm_queue: asyncio.Queue = asyncio.Queue()

    # ─────────────────────────────────────────────────────────────
    # LANGUAGE ENFORCEMENT
    # ─────────────────────────────────────────────────────────────

    # Unicode script ranges for non-Latin languages
    _SCRIPT_RANGES = {
        "Hindi": [(0x0900, 0x097F)],       # Devanagari
        "Marathi": [(0x0900, 0x097F)],      # Devanagari
        "Tamil": [(0x0B80, 0x0BFF)],
        "Telugu": [(0x0C00, 0x0C7F)],
        "Kannada": [(0x0C80, 0x0CFF)],
        "Malayalam": [(0x0D00, 0x0D7F)],
        "Bengali": [(0x0980, 0x09FF)],
        "Gujarati": [(0x0A80, 0x0AFF)],
        "Punjabi": [(0x0A00, 0x0A7F)],      # Gurmukhi
        "Urdu": [(0x0600, 0x06FF), (0xFB50, 0xFDFF)],
        "Arabic": [(0x0600, 0x06FF), (0xFB50, 0xFDFF)],
        "Russian": [(0x0400, 0x04FF)],       # Cyrillic
        "Chinese": [(0x4E00, 0x9FFF), (0x3400, 0x4DBF)],
        "Japanese": [(0x3040, 0x309F), (0x30A0, 0x30FF), (0x4E00, 0x9FFF)],
        "Korean": [(0xAC00, 0xD7AF), (0x1100, 0x11FF)],
        "Thai": [(0x0E00, 0x0E7F)],
    }

    # Languages that use Latin script (always pass ASCII check)
    _LATIN_LANGUAGES = {
        "English", "French", "German", "Spanish", "Portuguese",
        "Italian", "Dutch", "Turkish", "Indonesian", "Malay",
        "Vietnamese", "Polish", "Czech", "Swedish", "Norwegian",
        "Danish", "Finnish", "Romanian",
    }

    def _is_allowed_language(self, text: str) -> bool:
        """Check if text is in one of the allowed languages.

        Logic:
        - ASCII/Latin chars are always allowed (technical terms, numbers, etc.)
        - Non-Latin chars (Tamil, Hindi, Chinese, etc.) must match at least one
          allowed language's script range
        - If ALL chars are ASCII → allowed only if a Latin-script language is configured
        """
        if not text.strip():
            return True

        # Build allowed script ranges from configured languages
        allowed_ranges = []
        has_latin_language = False
        for lang in self.allowed_languages:
            base_lang = lang.split("(")[0].strip()  # "English (US)" → "English"
            if base_lang in self._LATIN_LANGUAGES:
                has_latin_language = True
            if base_lang in self._SCRIPT_RANGES:
                allowed_ranges.extend(self._SCRIPT_RANGES[base_lang])

        # Count character types
        total_alpha = 0
        ascii_alpha = 0
        foreign_chars = 0
        allowed_foreign = 0

        for char in text:
            if not char.isalpha():
                continue
            total_alpha += 1
            cp = ord(char)
            if cp < 128:
                ascii_alpha += 1
                continue
            # Non-ASCII alphabetic character
            foreign_chars += 1
            for start, end in allowed_ranges:
                if start <= cp <= end:
                    allowed_foreign += 1
                    break

        if total_alpha == 0:
            return True  # No alphabetic chars (just numbers/symbols)

        if foreign_chars == 0:
            # All ASCII (Latin, technical terms, code snippets) — always allowed.
            return True

        # Has non-Latin chars: at least 60% should match allowed scripts
        # (some noise is OK from ASR artifacts or mixed punctuation)
        return (allowed_foreign / foreign_chars) >= 0.6

    # ─────────────────────────────────────────────────────────────
    # INCREMENTAL DB SAVE
    # ─────────────────────────────────────────────────────────────

    async def _save_transcript_to_db(self) -> None:
        """Save current conversation transcript to DB incrementally."""
        session = self.session
        if not session.interview_id or not session.tenant_id:
            return

        try:
            from app.tenant_db import TenantDatabaseManager
            from sqlalchemy import text as sql_text

            transcript = [
                msg for msg in session.conversation_history
                if msg["role"] != "system"
            ]

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                session.db_name,
                session.schema_name,
                session.db_host,
                session.db_port,
                "SCHEMA" if session.schema_name else "DATABASE",
            ) as db:
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET conversation_transcript = :transcript, "
                        "    updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {
                        "transcript": json.dumps(transcript),
                        "id": session.interview_id,
                    }
                )
                await db.commit()

            logger.debug(f"[DB] Transcript saved: {len(transcript)} messages")

        except Exception as e:
            logger.warning(f"[DB] Failed to save transcript: {e}")

    async def _run_background_evaluator(
        self,
        question: str,
        answer: str,
        question_number: int,
        known_skills: list | None = None,
    ) -> None:
        """Fire-and-forget per-turn evaluator for timed mode skill coverage.

        Calls evaluate_turn(), updates skill_coverage_map, injects skill
        coverage context into conversation, and sends WS update to frontend.

        In flexible mode: uses evaluate_turn_flexible() which also returns
        alignment and completeness fields — used to detect misaligned/incomplete
        responses and inject targeted follow-up or refocus hints.
        """
        if not question.strip() or not answer.strip() or answer.strip() == "[skip]":
            return
        try:
            # ── Flexible mode: capture pre-update follow-up coverage for transition logic ──
            # If a follow-up hint was injected for a specific skill, capture its current
            # coverage level BEFORE the evaluator updates it so we can detect improvement.
            _flex_followup_skill = ""
            _flex_followup_type = ""
            _flex_old_coverage = None
            if self.session.is_flexible and self.session.flexible_followup_skill:
                _flex_followup_skill = self.session.flexible_followup_skill
                _flex_followup_type = self.session.flexible_followup_type
                _flex_old_coverage = self.session.skill_coverage_map.get(
                    _flex_followup_skill, "not_started"
                )

            # ── Flexible mode: capture pre-update deep dive coverage for AC9 result logic ──
            # If a deep dive was triggered for a skill, capture its coverage BEFORE this
            # answer updates it, so we can report the coverage change after evaluation.
            # Fixed/timed mode: flexible_deepdive_skill is always "" — no-op.
            _flex_deepdive_skill = ""
            _flex_deepdive_old_coverage = ""
            if self.session.is_flexible and self.session.flexible_deepdive_skill:
                _flex_deepdive_skill = self.session.flexible_deepdive_skill
                _flex_deepdive_old_coverage = self.session.flexible_deepdive_old_coverage

            # ── Detect current round type ─────────────────────────────────────
            _cur_round_type = ""
            _hr_topics: list = []
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _cur_round = self.session.round_budgets[self.session.current_round_index]
                _cur_round_type = _cur_round.get("type", "")
                if _cur_round_type == "hr":
                    _hr_topics = _cur_round.get("topics") or []

            # ── Call the appropriate evaluator based on round type and mode ──────
            # HR round: dedicated HR evaluator — scores communication quality,
            #   self-awareness, and motivation using HR-topic-aware prompt.
            # Flexible mode: extended evaluator with alignment + completeness fields.
            # Fixed/timed mode: standard lightweight evaluator.
            if _cur_round_type == "hr":
                result = await self.llm.evaluate_turn_hr(
                    question=question,
                    response=answer,
                    position=self.session.position,
                    experience_level=self.session.experience_level,
                    hr_topics=_hr_topics,
                )
            elif self.session.is_flexible:
                result = await self.llm.evaluate_turn_flexible(
                    question=question,
                    response=answer,
                    position=self.session.position,
                    experience_level=self.session.experience_level,
                    known_skills=known_skills or [],
                )
            else:
                result = await self.llm.evaluate_turn(
                    question=question,
                    response=answer,
                    position=self.session.position,
                    experience_level=self.session.experience_level,
                    known_skills=known_skills or [],
                )
            if not result:
                return

            result["question_number"] = question_number
            self.session.add_evaluator_result(result)

            topic = result.get("topic", "")
            score = result.get("score", 0)

            # ── Step A (HR round): Update HR topic coverage from LLM score ──────
            # Uses score to determine level — no hardcoded count thresholds.
            # score 1 → no update (too weak), score 2-3 → partially_covered,
            # score 4-5 → completed. Only upgrades, never downgrades.
            if _cur_round_type == "hr":
                if topic and score >= 2:
                    hr_level = "completed" if score >= 4 else "partially_covered"
                    self.session.mark_hr_topic_covered(topic, hr_level)

            # ── Step A (skill rounds): Update skill coverage from evaluator ──────
            # score 1 = mention only → Low (flexible only), score 2 = shallow → Low,
            # score 3 = adequate explanation → Medium, score 4-5 = real-world depth → High
            # Fixed mode: score 1 is too weak to warrant any coverage update (threshold = 2).
            # Flexible mode: score 1 = "mention only" explicitly maps to Low (threshold = 1).
            else:
                _min_score = 1 if self.session.is_flexible else 2
                if topic and score >= _min_score:
                    if score >= 4:
                        level = "covered"
                    elif score >= 3:
                        level = "medium"
                    else:
                        level = "low"
                    self.session.mark_skill_covered(topic, level=level)

            # ── Step A (multi-skill): scan answer text for any tracked skills ──
            # Req 9 — bump coverage for every skill mentioned, not just the primary topic.
            # Flexible mode only — fixed/timed mode relies solely on the evaluator score
            # to update coverage; passive mentions must not affect fixed-mode coverage.
            mentioned_skills = []
            if self.session.is_flexible:
                mentioned_skills = self.session.detect_mentioned_skills(answer)
                for skill_name, current_level in mentioned_skills:
                    if skill_name == topic:
                        continue  # already handled above with evaluator score
                    # Only upgrade coverage, never downgrade
                    upgrade_map = {
                        "not_started": "low",
                        "low": "medium",
                    }
                    if current_level in upgrade_map:
                        self.session.mark_skill_covered(skill_name, level=upgrade_map[current_level])
                        print(f"[Coverage] Multi-skill bump: {skill_name} → {upgrade_map[current_level]}")

            # ── Step A1 (flexible only): Follow-up response transition logic ─────
            # When a follow-up hint was previously injected for a specific skill,
            # compare old vs new coverage and tell Linda whether to move on or probe.
            # Clears the follow-up tracking so it only fires once per follow-up cycle.
            if (
                self.session.is_flexible
                and _flex_followup_skill
                and _flex_old_coverage is not None
                and not self.session.closing_initiated
            ):
                _flex_new_coverage = self.session.skill_coverage_map.get(
                    _flex_followup_skill, "not_started"
                )
                if _flex_new_coverage != _flex_old_coverage:
                    # Coverage changed after follow-up → inject transition guidance
                    transition_msg = build_flexible_followup_transition_message(
                        _flex_followup_skill, _flex_old_coverage, _flex_new_coverage
                    )
                    self.session.add_system_message(transition_msg)
                    print(
                        f"[FlexibleMode][FollowUp] Transition: {_flex_followup_skill} "
                        f"{_flex_old_coverage} → {_flex_new_coverage}"
                    )
                else:
                    # Coverage unchanged after follow-up → still struggling, give Linda guidance
                    self.session.add_system_message(
                        build_flexible_followup_transition_message(
                            _flex_followup_skill, _flex_old_coverage, _flex_new_coverage
                        )
                    )
                    print(
                        f"[FlexibleMode][FollowUp] No improvement: {_flex_followup_skill} "
                        f"still {_flex_new_coverage}"
                    )
                # Clear follow-up tracking — this follow-up cycle is complete
                self.session.flexible_followup_skill = ""
                self.session.flexible_followup_type = ""

            # ── Step A1c (flexible only): Deep dive outcome-based continuation ─────
            # After a deep dive response is evaluated, inject a result message telling
            # Linda whether to continue probing, accept the level, or move on.
            # Uses _flex_deepdive_skill captured at the top of this evaluator run
            # (before evaluate_turn_flexible() clears coverage state).
            if (
                self.session.is_flexible
                and _flex_deepdive_skill
                and not self.session.closing_initiated
            ):
                _flex_deepdive_new_coverage = self.session.skill_coverage_map.get(
                    _flex_deepdive_skill, "not_started"
                )
                dd_result_msg = build_deepdive_result_message(
                    _flex_deepdive_skill,
                    _flex_deepdive_old_coverage,
                    _flex_deepdive_new_coverage,
                )
                self.session.add_system_message(dd_result_msg)
                self.session.flexible_deepdive_skill = ""
                self.session.flexible_deepdive_old_coverage = ""
                print(
                    f"[FlexibleMode][DeepDive] Result: {_flex_deepdive_skill} "
                    f"{_flex_deepdive_old_coverage} → {_flex_deepdive_new_coverage}"
                )

            # ── Step A1b (flexible only): Misaligned + Incomplete response detection ──
            # Uses the extra fields from evaluate_turn_flexible() to detect:
            # 1. Misaligned response (answer is off-topic) → inject refocus hint
            # 2. Incomplete response (answer is partial) → inject targeted follow-up hint
            # Only fires in flexible mode when not closing and topic is in a skill round.
            if (
                self.session.is_flexible
                and topic
                and not self.session.closing_initiated
                and not self.session.is_in_buffer   # buffer mode: no new follow-up probing (AC4)
                and not _flex_followup_skill  # skip if this was already a follow-up answer
            ):
                _alignment = result.get("alignment", 5)
                _is_complete = result.get("is_complete", True)
                _missing_aspects = result.get("missing_aspects", "")

                # Only apply to skill rounds (MHS / NHS), not HR
                _cur_idx = self.session.current_round_index
                _in_skill_round = (
                    _cur_idx >= 0
                    and self.session.round_budgets
                    and self.session.round_budgets[_cur_idx].get("type", "")
                    in ("must_have_skills", "nice_to_have_skills")
                )

                if _in_skill_round:
                    # No follow-up for high coverage: skip detection when skill is already
                    # well covered — there is nothing to probe and it would feel forced.
                    _current_topic_coverage = self.session.skill_coverage_map.get(topic, "not_started")
                    _skip_followup = _current_topic_coverage == "covered"

                    if not _skip_followup and _alignment <= 2:
                        # Misaligned response — candidate answered off-topic
                        _q_hint = topic if topic else ""
                        self.session.add_system_message(
                            build_flexible_misaligned_message(topic, _q_hint)
                        )
                        self.session.flexible_followup_skill = topic
                        self.session.flexible_followup_type = "misaligned"
                        print(f"[FlexibleMode][Misaligned] Detected for topic: {topic} (alignment={_alignment})")

                    elif not _skip_followup and not _is_complete and score <= 3:
                        # Incomplete response — candidate gave a partial or shallow answer.
                        # score 1-2: mention-only / shallow → always needs follow-up.
                        # score 3: adequate but LLM flagged missing aspects → targeted follow-up.
                        self.session.add_system_message(
                            build_flexible_incomplete_message(topic, _missing_aspects)
                        )
                        self.session.flexible_followup_skill = topic
                        self.session.flexible_followup_type = "incomplete"
                        print(
                            f"[FlexibleMode][Incomplete] Detected for topic: {topic} "
                            f"(score={score}, missing='{_missing_aspects[:60]}')"
                        )
                    elif _skip_followup:
                        print(f"[FlexibleMode][FollowUp] Skipped — '{topic}' already well covered")

            # ── Step A2: Flexible mode deep dive trigger / avoid logic ──────────
            # Tasks: Trigger Condition (#1), Avoid Trigger (#2), Validate Need (#5),
            #        Deep Dive Intent (#6), Time Awareness (#19), Non-Repetition (#20).
            # Only fires in flexible/conversational mode. Never runs in fixed/timed mode.
            # Buffer mode (AC4): deep dives suppressed — only short targeted questions allowed.
            if self.session.is_flexible and topic and not self.session.closing_initiated and not self.session.is_in_buffer:
                _dd_cur_idx = self.session.current_round_index
                if _dd_cur_idx >= 0 and self.session.round_budgets:
                    _dd_round = self.session.round_budgets[_dd_cur_idx]
                    _dd_round_type = _dd_round.get("type", "")
                    # Only fire for skill rounds (MHS or NHS), not HR
                    if _dd_round_type in ("must_have_skills", "nice_to_have_skills"):
                        _dd_round_skills = set(
                            (_dd_round.get("jd_skills") or []) + (_dd_round.get("custom_skills") or [])
                        )
                        # Find the matched skill in this round (fuzzy match against evaluator topic)
                        _dd_matched = next(
                            (s for s in _dd_round_skills if self.session._skills_topic_match(s, topic)),
                            None,
                        )
                        if _dd_matched:
                            _dd_coverage = self.session.skill_coverage_map.get(_dd_matched, "not_started")
                            _dd_elapsed = self.session.get_elapsed_minutes()
                            _dd_total = self.session.max_duration_minutes or 30
                            _dd_remaining = _dd_total - _dd_elapsed
                            _dd_already_dived = _dd_matched in self.session._deep_dived_skills

                            # Task 19 / Task 5: Time constraint — <5 min → suppress deep dives globally
                            if _dd_remaining <= 5:
                                if _dd_coverage in ("medium", "covered") and not _dd_already_dived:
                                    self.session.add_system_message(
                                        f"[SYSTEM] Less than 5 minutes remain. "
                                        f"Do NOT ask deep dive questions. "
                                        f"Use tight, direct questions to cover any remaining skills quickly."
                                    )
                                    self.session._deep_dived_skills.add(_dd_matched)  # mark to prevent repeat
                                    print(f"[FlexibleMode][DeepDive] Suppressed — <5 min remaining for: {_dd_matched}")

                            # Task 2: Low coverage → ask foundational question, no deep dive
                            # Guard: skip if Step A1b already injected a misaligned/incomplete hint
                            # for this same skill — one follow-up hint per turn is enough.
                            elif _dd_coverage == "low" and not self.session.flexible_followup_skill:
                                self.session.add_system_message(
                                    f"[SYSTEM] '{_dd_matched}' coverage is LOW — "
                                    f"the candidate's answer was shallow or brief. "
                                    f"Ask one foundational or clarifying question to build basic understanding first. "
                                    f"Do not probe for depth yet."
                                )
                                # Track this as a foundational follow-up so transition logic fires
                                self.session.flexible_followup_skill = _dd_matched
                                self.session.flexible_followup_type = "foundational"
                                print(f"[FlexibleMode][DeepDive] Avoid — low coverage: {_dd_matched}")

                            # Task 1 / Task 3 / Task 6 / Task 20: Medium/covered + time ok + not already dived
                            # Guard: skip if Step A1b already injected a follow-up hint this turn —
                            # one decision per turn prevents Linda from receiving conflicting
                            # INCOMPLETE + DEEP DIVE instructions for the same skill simultaneously.
                            elif _dd_coverage in ("medium", "covered") and not _dd_already_dived and not self.session.flexible_followup_skill:
                                # Task 5: validate time — need at least 8 min to do a meaningful deep dive
                                if _dd_remaining >= 8:
                                    # Task 6: generate deep dive intent
                                    _dd_intent = _derive_deep_dive_intent(
                                        _dd_matched,
                                        self.session.experience_level,
                                        self.session.position,
                                    )
                                    # Mark as dived — Task 20 non-repetition guard
                                    self.session._deep_dived_skills.add(_dd_matched)
                                    # AC9: track deep dive state for result message on next evaluator run
                                    self.session.flexible_deepdive_skill = _dd_matched
                                    self.session.flexible_deepdive_old_coverage = _dd_coverage
                                    self.session.add_system_message(
                                        f"[SYSTEM] DEEP DIVE: '{_dd_matched}' is {_dd_coverage}-covered. "
                                        f"Ask one deeper question probing {_dd_intent}. "
                                        f"Keep it focused, contextual to what they just described, "
                                        f"and role-appropriate."
                                    )
                                    print(f"[FlexibleMode][DeepDive] Triggered — skill: {_dd_matched}, intent: {_dd_intent}, coverage: {_dd_coverage}")
                                else:
                                    # Task 5: time insufficient for deep dive — notify Linda
                                    self.session.add_system_message(
                                        f"[SYSTEM] '{_dd_matched}' is {_dd_coverage}-covered but time is limited "
                                        f"({_dd_remaining:.0f} min left). "
                                        f"Skip the deep dive — move to the next uncovered skill."
                                    )
                                    self.session._deep_dived_skills.add(_dd_matched)
                                    print(f"[FlexibleMode][DeepDive] Skipped — insufficient time ({_dd_remaining:.1f} min) for: {_dd_matched}")

                            # Task 20: Already dived → no repeated deep dive
                            elif _dd_already_dived:
                                print(f"[FlexibleMode][DeepDive] Skipped — already deep-dived: {_dd_matched}")

            # ── Step B: Detect cross-cluster skills (Req 10) ─────────────────
            # Skills mentioned that belong to a DIFFERENT round than the current one.
            # Flexible mode only — fixed/timed mode must not inject cross-cluster hints
            # as it would disrupt the structured question schedule.
            cross_cluster_candidates = []
            if self.session.is_flexible and mentioned_skills and self.session.current_round_index >= 0 and self.session.round_budgets:
                current_round = self.session.round_budgets[self.session.current_round_index]
                current_round_skills = set(
                    (current_round.get("jd_skills") or []) + (current_round.get("custom_skills") or [])
                )
                for skill_name, _level in mentioned_skills:
                    if skill_name not in current_round_skills:
                        # It's from a different round — check if it still needs coverage
                        latest_level = self.session.skill_coverage_map.get(skill_name, "not_started")
                        if latest_level in ("not_started", "low", "medium"):
                            cross_cluster_candidates.append((skill_name, latest_level))

            # ── Flexible mode: defer NHS cross-cluster skills during MHS round [#3] ──
            # When in a Must-Have round, NHS skills mentioned by the candidate are
            # tracked for coverage but NOT suggested as immediate follow-ups —
            # they are deferred until the NHS round begins.
            # MHS skills mentioned during any round are always evaluated immediately.
            # Fixed/timed mode: this block never runs.
            if self.session.is_flexible and cross_cluster_candidates and self.session.round_budgets and self.session.current_round_index >= 0:
                cur_rnd = self.session.round_budgets[self.session.current_round_index]
                if cur_rnd.get("type") == "must_have_skills":
                    nhs_skill_set = set()
                    for b in self.session.round_budgets:
                        if b.get("type") == "nice_to_have_skills":
                            nhs_skill_set.update(b.get("jd_skills") or [])
                            nhs_skill_set.update(b.get("custom_skills") or [])
                    deferred = [s for s, _ in cross_cluster_candidates if s in nhs_skill_set]
                    cross_cluster_candidates = [(s, l) for s, l in cross_cluster_candidates if s not in nhs_skill_set]
                    if deferred:
                        print(f"[FlexibleMode] Deferred NHS cross-cluster skills (will cover in NHS round): {deferred}")

            # ── Step C: Optional conditional follow-up hint (Req 11) ─────────
            # Inject a soft [SYSTEM] suggestion if Linda hasn't already done a
            # follow-up this question, and there are cross-cluster skills worth exploring.
            # Flexible mode only — cross_cluster_candidates is always [] in fixed mode
            # (Step B is guarded), so this block naturally never fires for fixed mode.
            if (
                cross_cluster_candidates
                and not self.session.follow_up_triggered_this_question
                and not self.session.closing_initiated
            ):
                # Pick the skill with lowest coverage (not_started > low > medium)
                priority_order = {"not_started": 0, "low": 1, "medium": 2}
                cross_cluster_candidates.sort(key=lambda x: priority_order.get(x[1], 3))
                best_skill, best_level = cross_cluster_candidates[0]

                hint_msg = build_cross_cluster_follow_up_message(best_skill, best_level)
                self.session.add_system_message(hint_msg)
                self.session.follow_up_triggered_this_question = True
                print(f"[Coverage] Cross-cluster follow-up hint injected for: {best_skill} (level={best_level})")

            # Send coverage update to candidate frontend
            coverage = self.session.get_skill_coverage_for_ws()
            if coverage:
                await self.send_json({"type": "skill_coverage_update", **coverage})
                # Broadcast same update to any recruiter monitor WebSockets
                if self.connection_manager and self.session.interview_id:
                    try:
                        await self.connection_manager.broadcast_to_monitors(
                            str(self.session.interview_id),
                            {"type": "skill_coverage_update", **coverage},
                        )
                    except Exception as _e:
                        logger.debug(f"[Monitor] broadcast_to_monitors error: {_e}")

            # Inject skill coverage context into Linda's conversation for skill rounds
            uncovered = self.session.get_uncovered_skills_for_current_round()
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                current = self.session.round_budgets[self.session.current_round_index]
                round_type = current.get("type", "")
                if round_type in ("must_have_skills", "nice_to_have_skills") and (uncovered or coverage.get("low_covered")):
                    q_remaining = max(0, current.get("planned_questions", 0) - self.session.round_question_count)
                    all_round_skills = (current.get("jd_skills") or []) + (current.get("custom_skills") or [])
                    nice_to_have = [s for s in all_round_skills if self.session.skill_priority_map.get(s) == "nice_to_have"]
                    # ── AC6: separate coverage buckets so low ≠ "do NOT revisit" ──
                    # covered_skills = medium + covered only (not low)
                    # low_covered_skills = low only → shown as "NEEDS FOLLOW-UP"
                    # Fixed/timed mode: coverage dict has no "low_covered" key → no change
                    _medium_plus = coverage.get("covered", []) + coverage.get("medium_covered", [])
                    _low_covered = coverage.get("low_covered", []) if self.session.is_flexible else []
                    coverage_msg = build_skill_coverage_injection(
                        round_name=current.get("display_name", round_type),
                        covered_skills=_medium_plus,
                        uncovered_skills=uncovered,
                        questions_remaining=q_remaining,
                        nice_to_have_skills=nice_to_have,
                        medium_covered_skills=coverage.get("medium_covered", []),
                        low_covered_skills=_low_covered,
                    )
                    self.session.add_system_message(coverage_msg)
                    print(
                        f"[Coverage] Injected: covered={len(_medium_plus)}, "
                        f"low={len(_low_covered)}, uncovered={len(uncovered)}"
                    )

                    # ── Flexible mode: non-repetition guard ──────────────────────────
                    # Injects recently asked questions so Linda avoids exact or semantic
                    # repeats. Only fires in flexible mode, only in skill rounds, only
                    # after 2+ questions. Fixed/timed mode: this block never runs.
                    if (
                        self.session.is_flexible
                        and len(self.session.question_history) >= 2
                        and not self.session.closing_initiated
                    ):
                        _asked_qs = [
                            e["question"] for e in self.session.question_history
                            if e.get("question")
                        ]
                        if _asked_qs:
                            non_rep_msg = build_non_repetition_injection(_asked_qs)
                            self.session.add_system_message(non_rep_msg)
                            print(f"[FlexibleMode][NonRepetition] Injected guard — {len(_asked_qs)} prior questions listed.")

        except Exception as e:
            logger.warning(f"[Eval] Background evaluator error: {e}")

    async def _run_background_sentiment(
        self,
        question: str,
        answer: str,
        question_number: int,
    ) -> None:
        """Fire-and-forget per-turn sentiment analyzer (AIU47).

        Calls analyze_sentiment(), stores result in session sentiment_results.
        Runs concurrently with _run_background_evaluator — does not block pipeline.
        """
        if not question.strip() or not answer.strip() or answer.strip() == "[skip]":
            return
        try:
            previous = self.session.get_latest_sentiment()
            result = await self.llm.analyze_sentiment(
                question=question,
                response=answer,
                turn_number=question_number,
                previous_sentiment=previous,
            )
            if result:
                self.session.add_sentiment_result(result)
                print(f"[Sentiment] Q{question_number}: emotion={result.get('dominant_emotion','?')} confidence={result.get('confidence','?')}")
        except Exception as e:
            logger.warning(f"[Sentiment] Background sentiment error: {e}")

    async def _process_long_answer_batches_flexible(
        self,
        transcript: str,
        prev_question: str,
        known_skills: list,
    ) -> bool:
        """Process a long candidate answer in batches for flexible mode (Long Answer Handling).

        Splits the transcript into ~350-char batches at sentence boundaries.
        For each batch:
          - Detects skills mentioned (rule-based via detect_mentioned_skills)
          - Detects intent: answer / clarification (via _detect_clarification_flexible)
          - Updates skill coverage incrementally (one level bump per batch, max "medium")
          - Tracks off-topic segments (no skill mentions)
          - Records batch result for analytics

        After all batches, injects [SYSTEM] messages for Linda:
          - Clarification detected mid-answer → clarification hint
          - Early completion (primary skill covered in first half) → move-on hint
          - Coverage summary → Linda knows which skills this answer addressed
          - Off-topic warning → 2+ consecutive off-topic batches → redirect hint

        Returns True if long answer processing was applied (>= 300 chars, >= 2 batches).
        Only called in flexible mode — never runs in fixed/timed mode.
        """
        if len(transcript.strip()) < 300 or self.session.closing_initiated:
            return False

        batches = _split_long_answer_batches(transcript)
        if len(batches) < 2:
            return False  # single batch — no incremental value

        batch_results = []
        # Track best coverage level seen per skill across all batches
        batch_skills_accumulated: dict[str, str] = {}
        # Batch where primary skill first reached medium+ (for early completion)
        early_completion_batch: int | None = None
        # First clarification detected mid-answer (batch_num, clarif_type)
        clarification_in_batch: tuple[int, str] | None = None
        # Count of consecutive batches with no skill mentions (off-topic detection)
        off_topic_batch_count = 0

        _ORDER = {"not_started": 0, "low": 1, "medium": 2, "covered": 3}

        # Identify the primary skill this question targets (fuzzy match)
        primary_skill = next(
            (s for s in (known_skills or []) if self.session._skills_topic_match(s, prev_question)),
            None,
        )

        # ── AC2: Fire LLM analysis tasks for ALL batches concurrently ─────────
        # Each batch is submitted to the LLM immediately (asyncio.create_task)
        # rather than waiting for the previous batch to finish. The rule-based
        # pass below runs first for speed; LLM results are merged after gather().
        # Only in flexible mode — fixed/timed never reaches this code.
        _llm_tasks = [
            asyncio.create_task(
                self.llm.analyze_batch_flexible(
                    batch_text=b,
                    question=prev_question,
                    known_skills=known_skills,
                    position=self.session.position,
                )
            )
            for b in batches
        ]

        for batch_num, batch_text in enumerate(batches, 1):
            # ── Skill detection for this batch (rule-based, immediate) ────────
            mentioned = self.session.detect_mentioned_skills(batch_text)
            batch_skill_updates: dict[str, str] = {}

            for skill_name, current_level in mentioned:
                # Conservative bump: max one level per batch, never "covered" from batch alone
                bump_map = {"not_started": "low", "low": "medium"}
                new_level = bump_map.get(current_level, current_level)
                # Only upgrade accumulated level, never downgrade
                if _ORDER.get(new_level, 0) > _ORDER.get(
                    batch_skills_accumulated.get(skill_name, "not_started"), 0
                ):
                    batch_skills_accumulated[skill_name] = new_level
                    batch_skill_updates[skill_name] = new_level
                # Apply coverage update to session map immediately
                self.session.mark_skill_covered(skill_name, level=new_level)

            # ── AC4: Intent detection for this batch ──────────────────────────
            # Classify as: clarification | question (to Linda) | answer | off_topic
            clarif_type, _ = _detect_clarification_flexible(batch_text.lower())
            _is_question_to_interviewer = (
                not clarif_type
                and _detect_off_topic_question_to_interviewer(batch_text.lower())
            )
            if clarif_type:
                intent = "clarification"
            elif _is_question_to_interviewer:
                intent = "question"
            else:
                intent = "answer"

            # Off-topic: no skill mentions in this batch (and not a known intent)
            if not mentioned and intent == "answer":
                off_topic_batch_count += 1
            else:
                off_topic_batch_count = 0

            # ── Early completion detection (first half of batches only) ───────
            if early_completion_batch is None and primary_skill:
                primary_coverage = self.session.skill_coverage_map.get(primary_skill, "not_started")
                half = max(2, len(batches) // 2)
                if primary_coverage in ("medium", "covered") and batch_num <= half:
                    early_completion_batch = batch_num

            # ── Clarification mid-answer ───────────────────────────────────────
            if clarif_type and clarification_in_batch is None:
                clarification_in_batch = (batch_num, clarif_type)

            batch_results.append({
                "batch_num": batch_num,
                "char_count": len(batch_text),
                "skills_detected": batch_skill_updates,
                "intent": intent,
                "clarification_type": clarif_type or "",
                "off_topic": not bool(mentioned) and intent == "answer",
            })
            print(
                f"[FlexibleMode][LongAnswer] Batch {batch_num}/{len(batches)} "
                f"({len(batch_text)} chars): intent={intent}, "
                f"skills={list(batch_skill_updates.keys()) or 'none'}"
            )

        # ── AC2: Collect LLM batch analysis results and merge into coverage ──
        # All LLM tasks were already running concurrently above (create_task).
        # Await them now — most will already be done.
        _llm_results = await asyncio.gather(*_llm_tasks, return_exceptions=True)
        _llm_question_batches: list[int] = []  # batch numbers where LLM detected "question" intent

        for _b_idx, _llm_res in enumerate(_llm_results):
            if isinstance(_llm_res, Exception):
                print(f"[FlexibleMode][LongAnswer] LLM batch {_b_idx + 1} error: {_llm_res}")
                continue
            _b_num = _b_idx + 1
            _llm_intent = _llm_res.get("intent", "answer")
            _llm_skills = _llm_res.get("skills", [])

            # Merge LLM-detected skills — LLM may catch skills rule-based missed
            for _ls in _llm_skills:
                _ls_clean = _ls.strip()
                if not _ls_clean:
                    continue
                # Only count skills in our known list
                _matched = next(
                    (s for s in (known_skills or []) if self.session._skills_topic_match(s, _ls_clean)),
                    None,
                )
                if _matched:
                    _current = self.session.skill_coverage_map.get(_matched, "not_started")
                    _bump_map = {"not_started": "low", "low": "medium"}
                    _new = _bump_map.get(_current, _current)
                    if _ORDER.get(_new, 0) > _ORDER.get(
                        batch_skills_accumulated.get(_matched, "not_started"), 0
                    ):
                        batch_skills_accumulated[_matched] = _new
                        self.session.mark_skill_covered(_matched, level=_new)
                        print(f"[FlexibleMode][LongAnswer] LLM skill bump (batch {_b_num}): {_matched} → {_new}")

            # Track batches where LLM detected "question" intent (to Linda) and rule-based missed it
            if _llm_intent == "question" and batch_results[_b_idx]["intent"] == "answer":
                batch_results[_b_idx]["intent"] = "question"
                _llm_question_batches.append(_b_num)
                print(f"[FlexibleMode][LongAnswer] LLM detected 'question' intent in batch {_b_num}")

        # Store batch results for analytics
        self.session.flexible_long_answer_batch_results = batch_results

        # ── Inject [SYSTEM] decision messages for Linda ───────────────────────

        # 1. Mid-answer clarification detected → clarification hint takes priority
        if clarification_in_batch:
            _cb_num, _cb_type = clarification_in_batch
            _cb_remaining = (
                (self.session.max_duration_minutes or 30) - self.session.get_elapsed_minutes()
            )
            self.session.add_system_message(
                build_flexible_clarification_hint(
                    clarification_type=_cb_type,
                    is_relevant=True,
                    current_question=prev_question,
                    clarification_count=self.session.flexible_clarification_count + 1,
                    remaining_minutes=_cb_remaining,
                )
            )
            print(
                f"[FlexibleMode][LongAnswer] Mid-answer clarification — "
                f"batch {_cb_num}/{len(batches)}, type={_cb_type}"
            )

        # 2. Early completion → tell Linda to move on
        elif early_completion_batch is not None and primary_skill:
            self.session.add_system_message(
                build_long_answer_early_completion_message(
                    skill=primary_skill,
                    batch_num=early_completion_batch,
                    total_batches=len(batches),
                )
            )
            print(
                f"[FlexibleMode][LongAnswer] Early completion — "
                f"batch {early_completion_batch}/{len(batches)} for: {primary_skill}"
            )

        # 3. Off-topic warning: 2+ consecutive batches with no skill mentions
        if off_topic_batch_count >= 2 and not clarification_in_batch:
            self.session.add_system_message(
                f"[SYSTEM] LONG ANSWER — OFF-TOPIC: The last {off_topic_batch_count} "
                f"segments of the candidate's answer did not address any assessed skills. "
                f"Acknowledge their answer, then gently redirect to the core topic."
            )
            print(
                f"[FlexibleMode][LongAnswer] Off-topic warning: "
                f"{off_topic_batch_count} consecutive segments with no skill mentions"
            )

        # 4. AC4: Mid-answer question-to-interviewer detected (LLM-confirmed) ─
        # Candidate paused within their answer to ask Linda something (e.g. salary,
        # company info). Inject redirect hint so Linda addresses it briefly and
        # steers back, without disrupting the interview flow.
        if _llm_question_batches and not clarification_in_batch:
            self.session.add_system_message(
                "[SYSTEM] LONG ANSWER — QUESTION TO INTERVIEWER: The candidate asked you "
                "a question mid-answer (e.g. about the role, company, or process). "
                "Do NOT answer it. Say briefly: 'I'm not in a position to share that today — "
                "let's keep going.' Then ask them to continue or move to the next topic."
            )
            print(
                f"[FlexibleMode][LongAnswer] Mid-answer question-to-interviewer: "
                f"batches {_llm_question_batches}"
            )

        # 6. Coverage summary — always inject so Linda knows what this answer covered
        covered_in_answer = [
            s for s, lv in batch_skills_accumulated.items() if lv in ("medium", "covered")
        ]
        if covered_in_answer:
            self.session.add_system_message(
                build_long_answer_coverage_summary(
                    covered_skills=covered_in_answer,
                    batch_count=len(batches),
                    total_chars=len(transcript),
                )
            )

        return True

    # ─────────────────────────────────────────────────────────────
    # WEBSOCKET HELPERS
    # ─────────────────────────────────────────────────────────────

    async def send_json(self, data: dict) -> None:
        try:
            await self.websocket.send_json(data)
        except Exception:
            pass
        # Forward selected events to recruiter monitor WebSockets
        _type = data.get("type", "")
        if _type in ("interview_closing", "interview_complete", "interview_ended",
                     "question_timer_started", "new_question") and self.connection_manager and self.session.interview_id:
            try:
                await self.connection_manager.broadcast_to_monitors(
                    str(self.session.interview_id), data
                )
            except Exception:
                pass

    async def send_bytes(self, data: bytes) -> bool:
        try:
            await self.websocket.send_bytes(data)
            return True
        except Exception as e:
            print(f"[WS] Failed to send bytes: {e}")
            self.session.cancel_generation()
            return False

    # ─────────────────────────────────────────────────────────────
    # TTS HELPER — single call, stream PCM to client
    # ─────────────────────────────────────────────────────────────

    async def _speak(self, text: str) -> None:
        """Synthesize text with ONE TTS call and stream PCM to client.

        A single API call = natural, continuous voice with proper intonation.
        No chunking, no gaps, no robotic breaks between sentences.
        """
        if not text.strip():
            return

        self.session.is_ai_speaking = True
        # Record when Linda starts speaking so _start_question_timer can deduct
        # her speech duration from the 2-min candidate window.
        self.session.record_linda_speaking_start()

        # Lip sync is now driven by real-time amplitude analysis in the browser
        # (Web Audio AnalyserNode → viseme per animation frame). No timeline needed.
        await self.send_json({"type": "speaking_started"})

        chunk_count = 0
        total_bytes = 0
        start = time.time()

        try:
            async def _stream():
                nonlocal chunk_count, total_bytes
                async for audio_chunk in self.tts.synthesize_streaming(text, language=self.session_language):
                    if self.session.is_cancelled():
                        return
                    chunk_count += 1
                    total_bytes += len(audio_chunk)
                    await self.send_bytes(audio_chunk)

            await asyncio.wait_for(_stream(), timeout=30.0)

        except asyncio.TimeoutError:
            print(f"[TTS] Timed out after 30s for text: {text[:60]!r}")
        except Exception as e:
            print(f"[TTS] Error: {e}")

        elapsed = time.time() - start
        print(f"[TTS] {chunk_count} chunks ({total_bytes} bytes) in {elapsed:.2f}s")

        # Track TTS usage
        track_interview_tts(
            self.session.session_id, self.session.tenant_id,
            settings.AI_TTS_MODEL, text,
        )

        await self.send_json({"type": "audio_end"})
        self.session.is_ai_speaking = False
        await self.send_json({"type": "speaking_ended"})

        # Notify WS router that Linda finished speaking — starts question timer
        if self.on_speaking_done and not self.session.closing_initiated:
            asyncio.create_task(self.on_speaking_done())

    # ─────────────────────────────────────────────────────────────
    # GREETING
    # ─────────────────────────────────────────────────────────────

    async def send_greeting(self) -> None:
        """Generate greeting via LLM (stream tokens to UI), then speak it in one TTS call."""
        await self.send_json({"type": "tts_loading", "message": "Starting interview..."})

        # Stream LLM tokens to frontend for display, collect full text
        greeting_text = ""
        try:
            async for token in self.llm.stream_response(
                conversation_history=[],
                system_prompt=self.system_prompt,
            ):
                if self.session.is_cancelled():
                    break
                await self.send_json({"type": "llm_token", "token": token})
                greeting_text += token
        except Exception as e:
            logger.error(f"[Greeting] LLM error during greeting generation: {e}")
            greeting_text = (
                "Hello! Welcome to your interview. I'm Linda, your AI interviewer. "
                "Let's get started — please tell me a bit about yourself."
            )

        if not greeting_text.strip():
            greeting_text = (
                "Hello! Welcome to your interview. I'm Linda, your AI interviewer. "
                "Let's get started — please tell me a bit about yourself."
            )

        # Track LLM greeting usage
        _llm_model = settings.AI_LLM_MODEL_GROQ if settings.AI_LLM_PROVIDER == "groq" else settings.AI_LLM_MODEL_OPENAI
        track_interview_llm(
            self.session.session_id, self.session.tenant_id,
            _llm_model, self.system_prompt, greeting_text,
        )

        # Send greeting text BEFORE speaking so the frontend can set up display state
        # BEFORE audio_end fires. If sent after audio_end the greeting handler resets
        # isAiSpeaking=true / audioEndReceived=false and blocks mic from starting.
        await self.send_json({"type": "greeting", "text": greeting_text})

        # ONE TTS call for the complete greeting — natural, flowing voice
        await self._speak(greeting_text)

        self.session.add_assistant_message(greeting_text)
        await self._save_transcript_to_db()

    async def send_resume_continuation(self, prior_question_count: int) -> None:
        """Resume a previously interrupted session.

        Sends the prior conversation to the frontend so it can render the chat
        history, then has Linda acknowledge the resume and ask the next question.
        """
        session = self.session
        # Filter out system messages — frontend only shows user/assistant turns
        prior_messages = [
            m for m in session.conversation_history
            if m.get("role") in ("user", "assistant")
        ]

        # Tell the frontend to pre-populate the chat with prior messages
        await self.send_json({
            "type": "session_resumed",
            "prior_messages": prior_messages,
            "prior_question_count": prior_question_count,
        })

        # Inject a system note so the LLM knows it is resuming mid-interview
        session.add_system_message(
            f"[SYSTEM] The candidate refreshed the page and has just reconnected. "
            f"You have already asked {prior_question_count} question(s). "
            "Briefly acknowledge the reconnection in ONE short sentence (e.g. 'Welcome back — let's continue!'), "
            "then immediately ask the next interview question. "
            "Do NOT restart introductions or ask questions you have already asked."
        )

        await self.send_json({"type": "tts_loading", "message": "Resuming interview..."})

        # Generate continuation via LLM + TTS (same pipeline as normal questions)
        resume_text = ""
        try:
            async for token in self.llm.stream_response(
                conversation_history=session.conversation_history,
                system_prompt=self.system_prompt,
            ):
                if session.is_cancelled():
                    break
                await self.send_json({"type": "llm_token", "token": token})
                resume_text += token
        except Exception as e:
            logger.error(f"[Resume] LLM error: {e}")
            resume_text = "Welcome back! Let's continue the interview. Where were we? Let me ask you the next question."

        if not resume_text.strip():
            resume_text = "Welcome back! Let's continue."

        await self.send_json({"type": "greeting", "text": resume_text})
        await self._speak(resume_text)
        session.add_assistant_message(resume_text)
        await self._save_transcript_to_db()

    # ─────────────────────────────────────────────────────────────
    # PROCTORING HANDLER
    # ─────────────────────────────────────────────────────────────

    async def handle_audio_chunk(self, audio_bytes: bytes) -> None:
        await self.audio_queue.put(audio_bytes)

    async def handle_end_turn(self) -> None:
        print("[Turn] User ended speaking turn")
        await self.audio_queue.put(None)

    async def run_text_pipeline(self, text: str) -> None:
        """Run LLM -> TTS for manually typed candidate text — skips ASR entirely."""
        print(f"[TextInput] '{text[:80]}'")
        self.session.reset_cancel()
        self.transcript_queue = asyncio.Queue()
        self.llm_queue = asyncio.Queue()

        # Show typed text in frontend transcript (same as ASR result)
        await self.send_json({"type": "transcript", "text": text, "is_final": True})

        # Inject directly as final transcript
        await self.transcript_queue.put({"text": text, "is_final": True})
        await self.transcript_queue.put({"done": True})

        llm_task = asyncio.create_task(self._process_llm())
        tts_task = asyncio.create_task(self._process_tts())

        self.session.llm_task = llm_task
        self.session.tts_task = tts_task

        try:
            await asyncio.gather(llm_task, tts_task)
        except asyncio.CancelledError:
            pass

    async def handle_interrupt(self) -> None:
        self.session.cancel_generation()
        self.session.is_ai_speaking = False
        await self.send_json({"type": "interrupted"})

    async def handle_skip_question(self, source: str = "auto") -> None:
        """Handle a skip-question request (silence, 'I don't know', or candidate-initiated).

        Injects a [SYSTEM] message telling Linda to move on, then runs the LLM+TTS
        pipeline so she transitions naturally to the next question.

        source: "auto" | "timer_expired" | "silence" | "user"
        """
        print(f"[Skip] Question skipped — source: {source}")

        # Mark first uncovered skill as low coverage (Req 14c)
        _skip_type = "timeout" if source == "timer_expired" else ("low_coverage" if source == "silence" else "skipped")
        skipped_skill = self.session.mark_uncovered_skill_as_skipped()

        # Record in question history
        _cur_rtype = ""
        if self.session.current_round_index >= 0 and self.session.round_budgets:
            _cur_rtype = self.session.round_budgets[self.session.current_round_index].get("type", "")
        self.session.add_question_history_entry(
            question=self.session.current_question,
            answer="",
            response_type=_skip_type,
            skip_source=source,
            score=None,
            topic=skipped_skill,
            round_type=_cur_rtype,
        )

        # Reset follow-up state — next question is a fresh main question
        self.session.reset_exchange_count()

        # Check round milestones NOW — before running LLM — so the round transition
        # system message is part of Linda's context when she generates the next question.
        # This is critical in timed mode where the main user-answer path may be bypassed
        # (timer_expired fires before a real end_turn) and check_round_milestones would
        # otherwise never be called for this question slot.
        round_msg = self.session.check_round_milestones()
        _is_round_transition = round_msg is not None and "ROUND TRANSITION" in round_msg
        if round_msg:
            self.session.add_system_message(round_msg)
            print(f"[Skip] Round milestone injected: {round_msg[:80]}...")
            # Timed mode: when a round transition just occurred, cancel any previous
            # auto-skip skill-targeting message so Linda doesn't ask about the OLD
            # round's skills instead of starting the new section.
            if _is_round_transition and self.session.timed_mode:
                self.session.add_system_message(
                    "[SYSTEM] OVERRIDE: Ignore any prior instruction to target a specific skill. "
                    "You have just transitioned to a new round. "
                    "Follow the ROUND TRANSITION instruction above and ask your FIRST question "
                    "for the new section immediately."
                )

        # Check if all questions are exhausted — auto-cut in timed mode
        closing_reason = self.session.check_closing_conditions("[skip]")
        if closing_reason and not self.session.closing_initiated:
            self.session.initiate_closing(closing_reason)
            await self.send_json({
                "type": "interview_closing",
                "reason": closing_reason,
                "question_count": self.session.question_count,
                "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
            })
            print(f"[Skip] Auto-closing interview: {closing_reason}")

        self.session.reset_cancel()
        self.transcript_queue = asyncio.Queue()
        self.llm_queue = asyncio.Queue()

        # If interview is closing, ask Linda to wrap up instead of asking next question
        if self.session.closing_initiated:
            skip_msg = (
                "[SYSTEM] All questions have been asked and the interview time is up. "
                "Thank the candidate warmly for their time, give a very brief closing remark "
                "(1–2 sentences maximum), and say goodbye. Do NOT ask any more questions."
            )
        elif self.session.timed_mode and _is_round_transition:
            # Round just changed — don't acknowledge a skip, go straight into the new section
            skip_msg = (
                "[SYSTEM] New section started. Ask your first question for the new round NOW. "
                "Do NOT mention or acknowledge the previous section. "
                "Do NOT say 'no problem' or refer to the skip. "
                "Start the new section naturally."
            )
        elif self.session.timed_mode and source == "candidate":
            # Candidate pressed Next — go directly to the next question, no preamble
            skip_msg = (
                "[SYSTEM] The candidate chose to move on. "
                "Ask your next question IMMEDIATELY. "
                "Do NOT say 'no problem', 'sure', 'of course', or any transition phrase. "
                "Do NOT re-introduce yourself or greet again. "
                "Just ask the next question directly."
            )
        elif self.session.timed_mode:
            skip_msg = (
                "[SYSTEM] Question skipped (source: {src}). "
                "Acknowledge in ONE brief phrase only ('No problem, let's keep moving.' or similar) "
                "then immediately ask the next question. "
                "Do NOT repeat, rephrase, or add encouragement on the skipped topic."
            ).format(src=source)
        else:
            skip_msg = (
                "[SYSTEM] The candidate has indicated they don't know or cannot answer this question. "
                "Acknowledge briefly and move on to the next question immediately. "
                "Do not repeat or rephrase the same question."
            )
        self.session.add_system_message(skip_msg)

        # Use a neutral placeholder transcript so _process_llm picks it up.
        # NOTE: must NOT use bracket notation like "[skip]" — the Whisper hallucination
        # filter matches r'(\[[^\]]+\])' and silently drops it, causing the pipeline to
        # send audio_end without _speak() and freezing the interview after timer expiry.
        skip_text = "skip"
        await self.transcript_queue.put({"text": skip_text, "is_final": True})
        await self.transcript_queue.put({"done": True})

        llm_task = asyncio.create_task(self._process_llm())
        tts_task = asyncio.create_task(self._process_tts())
        self.session.llm_task = llm_task
        self.session.tts_task = tts_task

        try:
            await asyncio.gather(llm_task, tts_task)
        except asyncio.CancelledError:
            pass

    async def handle_proctor_alert(self, data: dict) -> None:
        """Handle a proctoring alert from the frontend.

        Records the alert, optionally injects a [SYSTEM] message for Linda,
        and auto-terminates the interview if the violation threshold is exceeded.
        """
        system_msg = self.session.add_proctoring_alert(data)
        if system_msg:
            self.session.add_system_message(system_msg)
            print(f"[Proctor] Injected alert: {system_msg[:80]}")

        if self.session.should_auto_terminate():
            print("[Proctor] Auto-terminate threshold reached")
            if not self.session.closing_initiated:
                self.session.initiate_closing("proctor_auto_terminate")
                await self.send_json({
                    "type": "interview_closing",
                    "reason": "proctor_auto_terminate",
                    "question_count": self.session.question_count,
                    "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
                })
                await self.handle_end_interview()

    # ─────────────────────────────────────────────────────────────
    # PIPELINE — ASR -> LLM -> TTS (one turn)
    # ─────────────────────────────────────────────────────────────

    async def run_pipeline(self) -> None:
        """Run full ASR -> LLM -> TTS pipeline for one turn."""
        self.session.reset_cancel()
        self.transcript_queue = asyncio.Queue()
        self.llm_queue = asyncio.Queue()

        asr_task = asyncio.create_task(self._process_asr())
        llm_task = asyncio.create_task(self._process_llm())
        tts_task = asyncio.create_task(self._process_tts())

        self.session.asr_task = asr_task
        self.session.llm_task = llm_task
        self.session.tts_task = tts_task

        try:
            await asyncio.gather(asr_task, llm_task, tts_task)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[Pipeline] Error in ASR/LLM/TTS pipeline: {e}")
            # Ensure TTS sends audio_end so the frontend doesn't hang
            try:
                await self.send_json({"type": "audio_end"})
                self.session.is_ai_speaking = False
            except Exception:
                pass

    def _build_asr_prompt(self) -> str:
        """Build a Whisper vocabulary hint from session context.

        Whisper uses the prompt to bias recognition toward domain-specific terms.
        Keep it under ~150 words so it stays within Whisper's 224-token prompt limit.
        """
        parts = []

        # Role title
        if self.session.position:
            parts.append(f"Interview for {self.session.position} role.")

        # Collect all skills from jd_skills + current round custom_skills (deduped)
        skills: list[str] = list(self.session.jd_skills or [])
        current_budget = next(
            (b for b in self.session.round_budgets if not b.get("completed")),
            None,
        )
        if current_budget:
            for s in current_budget.get("custom_skills") or []:
                if s not in skills:
                    skills.append(s)

        if skills:
            # Limit to first 30 skills to stay within token budget
            skill_str = ", ".join(skills[:30])
            parts.append(f"Key topics: {skill_str}.")

        # Language hint
        if self.whisper_language and self.whisper_language != "en":
            parts.append("The candidate may mix languages.")
        else:
            parts.append("Transcribe in English.")

        return " ".join(parts) if parts else "Technical interview conversation. Transcribe accurately."

    async def _process_asr(self) -> None:
        """Collect audio chunks → Whisper → transcript."""
        all_audio = bytearray()

        self.session.is_user_speaking = True
        self.session.start_candidate_speaking_timer()
        await self.send_json({"type": "listening_started"})

        while True:
            if self.session.is_cancelled():
                break

            try:
                chunk = await asyncio.wait_for(self.audio_queue.get(), timeout=0.1)
            except asyncio.TimeoutError:
                continue

            if chunk is None:
                print(f"[ASR] End of speech, total audio: {len(all_audio)} bytes")
                if all_audio:
                    # Build a domain-specific prompt so Whisper recognises technical terms.
                    # Whisper uses the prompt as a vocabulary/context hint (up to 224 tokens).
                    asr_prompt = self._build_asr_prompt()

                    # Estimate audio duration for usage tracking
                    _asr_duration_secs = len(all_audio) / (settings.AI_ASR_SAMPLE_RATE * 2)  # 16-bit PCM = 2 bytes/sample
                    async for result in self.asr.transcribe_final(bytes(all_audio), language=self.whisper_language, prompt=asr_prompt):
                        print(f"[ASR] FINAL: {result.text}")
                        await self.send_json({
                            "type": "transcript",
                            "text": result.text,
                            "is_final": True,
                        })
                        await self.transcript_queue.put({
                            "text": result.text,
                            "is_final": True,
                        })
                    # Track ASR usage
                    track_interview_asr(
                        self.session.session_id, self.session.tenant_id,
                        settings.AI_ASR_MODEL or "whisper-1", _asr_duration_secs,
                    )
                await self.transcript_queue.put({"done": True})
                break

            all_audio.extend(chunk)

        self.session.is_user_speaking = False
        self.session.stop_candidate_speaking_timer()
        await self.send_json({"type": "listening_ended"})

    async def _process_llm(self) -> None:
        """Wait for transcript → stream LLM → collect FULL response → put in llm_queue."""
        final_transcript = ""
        # Save Linda's last question BEFORE this response updates it
        _prev_question_for_eval = self.session.current_question

        while True:
            if self.session.is_cancelled():
                await self.llm_queue.put(None)
                return

            try:
                result = await asyncio.wait_for(self.transcript_queue.get(), timeout=0.1)
            except asyncio.TimeoutError:
                continue

            if result.get("is_final"):
                final_transcript = result.get("text", "")
            if result.get("done"):
                break

        if not final_transcript.strip():
            print("[LLM] No transcript — prompting candidate to repeat")
            retry_msg = "Sorry, I couldn't hear you clearly. Could you please repeat your answer?"
            await self.llm_queue.put(retry_msg)
            await self.llm_queue.put(None)
            return

        # ── Whisper noise hallucination filter ──────────────────────────────
        # Background noise (cough, tap, ambient sounds) causes Whisper to emit
        # phantom text. These hallucinations must be discarded before they enter
        # the pipeline as "answers" — otherwise noise advances coverage/questions.
        if _is_whisper_noise_hallucination(final_transcript):
            print(f"[ASR] Noise hallucination discarded: '{final_transcript[:60]}'")
            await self.llm_queue.put(None)
            return

        # Capture raw ASR output before correction (AIU71: stored alongside enhanced)
        raw_transcript = final_transcript

        # Enhance transcript — context-aware LLM ASR correction.
        # Passes full conversation context so the enhancer understands WHAT
        # is being discussed right now and can correct accordingly.
        # Last interviewer question = strongest context signal.
        last_interviewer_question = ""
        recent_candidate_answers = []
        for msg in reversed(self.session.conversation_history):
            if msg["role"] == "assistant" and not last_interviewer_question:
                last_interviewer_question = msg["content"]
            elif msg["role"] == "user" and len(recent_candidate_answers) < 2:
                recent_candidate_answers.append(msg["content"])
            if last_interviewer_question and len(recent_candidate_answers) >= 2:
                break

        enhanced_transcript = await enhance_transcript(
            final_transcript,
            position=self.session.position,
            jd_skills=self.session.jd_skills,
            candidate_skills=self.session.candidate_skills,
            last_interviewer_question=last_interviewer_question,
            recent_candidate_answers=recent_candidate_answers,
        )

        # Send the enhanced transcript to frontend so the UI shows the corrected version
        if enhanced_transcript != final_transcript:
            await self.send_json({
                "type": "transcript",
                "text": enhanced_transcript,
                "is_final": True,
                "is_enhanced": True,
            })

        final_transcript = enhanced_transcript
        print(f"[LLM] Transcript: {final_transcript}")

        # Language enforcement — reject responses NOT in any of the allowed languages.
        # E.g. if allowed = [English, Tamil, Hindi], candidate can speak any of those 3
        # but if they speak Chinese/French/etc → block.
        if not self._is_allowed_language(final_transcript):
            allowed_names = ", ".join(self.allowed_languages)
            await self.send_json({
                "type": "language_error",
                "detected_language": "unsupported",
                "message": f"Please respond in one of the allowed languages: {allowed_names}.",
            })
            await self.llm_queue.put(
                f"I noticed your response was not in one of the allowed languages. "
                f"Please respond in {allowed_names}. Take your time."
            )
            await self.llm_queue.put(None)
            return

        # "I don't know" / skip intent detection (MOM §Candidate Interaction)
        # Only trigger on SHORT responses (≤ 8 words) that are clearly just a skip.
        # Long answers that happen to contain "I don't know" are real responses.
        _SKIP_PHRASES = (
            "i don't know", "i dont know", "i do not know",
            "don't know", "dont know",   # without "i" prefix
            "not sure", "i'm not sure", "im not sure",
            "no idea", "i have no idea",
            "i can't answer", "i cannot answer",
            "i haven't worked", "never worked",
            "skip", "pass", "next question", "move on",
        )
        _t_lower = final_transcript.lower().strip()
        _word_count = len(_t_lower.split())
        # Only detect skip on short responses (≤ 8 words) — long answers are real
        _is_skip = _t_lower == "[skip]" or (_word_count <= 8 and any(p in _t_lower for p in _SKIP_PHRASES))
        # Clarification flag — set below in flexible mode detection block
        _is_clarification = False

        # ── Flexible mode: override skip if utterance is actually a clarification ──
        # "I'm not sure what you're asking" shares "not sure" with skip phrases but
        # is a clarification request, not a skip. Check and override skip for flexible mode.
        if _is_skip and self.session.is_flexible:
            _early_clarif_type, _ = _detect_clarification_flexible(_t_lower)
            if _early_clarif_type:
                _is_skip = False
                print(f"[FlexibleMode][Clarification] Skip override — classified as clarification: '{_t_lower[:60]}'")

        # Track consecutive skips for early round advancement
        if _is_skip:
            self.session.consecutive_skips += 1
        else:
            self.session.consecutive_skips = 0

        if _is_skip and _t_lower != "[skip]":
            # Record the candidate's message for transcript but inject skip signal
            self.session.add_user_message(final_transcript, raw_content=raw_transcript)
            if self.session.is_flexible:
                self.session.add_system_message(
                    "[SYSTEM] Candidate indicated they don't know or cannot answer. "
                    "Acknowledge warmly in ONE brief phrase ('That's okay, let's move on.' or similar) "
                    "then immediately ask the next question. Do NOT repeat, rephrase, or encourage on the same topic."
                )
            else:
                self.session.add_system_message(
                    "[SYSTEM] Candidate indicated they don't know or cannot answer. "
                    "Per timed mode protocol, acknowledge in ONE brief phrase only "
                    "('No problem, let's keep moving.' or similar) then immediately "
                    "ask the next question. Do NOT repeat, rephrase, or encourage on the same topic."
                )
            # Mark the first uncovered skill in this round as low coverage (Req 14c)
            skipped_skill = self.session.mark_uncovered_skill_as_skipped()
            if skipped_skill:
                print(f"[Coverage] Skipped skill marked low: {skipped_skill}")
            # Reset follow-up state — next question is a fresh main question
            self.session.reset_exchange_count()
            # Record in question history
            _current_round_type = ""
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _current_round_type = self.session.round_budgets[self.session.current_round_index].get("type", "")
            self.session.add_question_history_entry(
                question=_prev_question_for_eval,
                answer=final_transcript,
                response_type="skipped",
                skip_source="user",
                score=None,
                topic=skipped_skill,
                round_type=_current_round_type,
            )
            print(f"[LLM] Skip intent detected (consecutive: {self.session.consecutive_skips}): '{final_transcript[:60]}'")
        elif _t_lower != "[skip]":
            # ── Flexible mode: clarification intent detection (AIU93) ──────────
            # Detects if the candidate is asking for clarification rather than answering.
            # When detected: skip skill evaluation, inject typed [SYSTEM] hint for Linda,
            # track clarification count, record as "clarification" in question history.
            # Scoring and coverage are NOT affected.
            # Fixed/timed mode: this block never runs.
            if self.session.is_flexible:
                _clarif_type, _clarif_relevant = _detect_clarification_flexible(_t_lower)
                if _clarif_type:
                    _is_clarification = True
                    self.session.flexible_clarification_count += 1
                    self.session.flexible_total_clarifications += 1

                    # Add to conversation history so Linda sees what the candidate said
                    self.session.add_user_message(final_transcript, raw_content=raw_transcript)

                    # Record in question history as "clarification" — no score impact
                    _clarif_rtype = ""
                    if self.session.current_round_index >= 0 and self.session.round_budgets:
                        _clarif_rtype = self.session.round_budgets[self.session.current_round_index].get("type", "")
                    self.session.add_question_history_entry(
                        question=_prev_question_for_eval,
                        answer=final_transcript,
                        response_type="clarification",
                        skip_source=None,
                        score=None,
                        topic=None,
                        round_type=_clarif_rtype,
                    )

                    # Inject typed [SYSTEM] hint for Linda (context-aware, time-aware)
                    _clarif_remaining = (
                        (self.session.max_duration_minutes or 30) - self.session.get_elapsed_minutes()
                    )
                    _clarif_hint = build_flexible_clarification_hint(
                        clarification_type=_clarif_type,
                        is_relevant=_clarif_relevant,
                        current_question=_prev_question_for_eval,
                        clarification_count=self.session.flexible_clarification_count,
                        remaining_minutes=_clarif_remaining,
                    )
                    self.session.add_system_message(_clarif_hint)
                    print(
                        f"[FlexibleMode][Clarification] type={_clarif_type}, "
                        f"relevant={_clarif_relevant}, count={self.session.flexible_clarification_count}"
                    )

            # ── Off-topic question directed at Linda (all modes) ─────────────
            # Detects when the candidate is asking Linda about salary, company,
            # benefits, interview process, or anything outside the interview.
            # When detected: inject [SYSTEM] redirect hint, bypass evaluation.
            if not _is_clarification and _detect_off_topic_question_to_interviewer(_t_lower):
                _is_clarification = True  # reuse flag to skip evaluation + history
                self.session.add_user_message(final_transcript, raw_content=raw_transcript)
                self.session.add_system_message(
                    "[SYSTEM] OFF-TOPIC QUESTION: The candidate just asked you a question "
                    "about the role, salary, company, team, interview process, or something "
                    "outside this interview. Do NOT answer it under any circumstances. "
                    "Say EXACTLY: \"I'm not in a position to share that today — I'm just here "
                    "to conduct the interview. Let's continue.\" Then immediately return to "
                    "your current interview question or ask your next planned question. "
                    "Do not explain why you can't answer. Just redirect cleanly."
                )
                print(f"[OffTopicQ] Candidate asked off-topic question: '{final_transcript[:80]}'")

            if not _is_clarification:
                # Add user message to history (normal answer)
                self.session.add_user_message(final_transcript, raw_content=raw_transcript)

        # Timed + flexible modes: fire background evaluator and sentiment analyzer.
        # Fires when: timed mode, OR rounds configured, OR skill tracking active.
        _should_evaluate = (
            self.session.timed_mode
            or self.session.round_budgets
            or self.session.skill_coverage_map
        )
        # Collect known skill names (used by background evaluator + long answer processor)
        _known_skills: list[str] = list(dict.fromkeys(
            list(self.session.skill_coverage_map.keys()) if self.session.skill_coverage_map else []
        ))

        # Clarifications bypass evaluation and sentiment — skill scoring is unaffected (AIU93)
        if _should_evaluate and not _is_skip and not _is_clarification and _prev_question_for_eval.strip():
            # Accumulate this answer into the per-question buffer so follow-up answers
            # are evaluated with the full exchange context (main + all follow-ups combined).
            # This prevents strong follow-up responses from being scored in isolation and
            # getting an unfairly low coverage level (e.g. medium instead of high).
            self.session.current_question_accumulated_answers.append(final_transcript)
            _combined_answer = "\n\n".join(self.session.current_question_accumulated_answers)

            asyncio.create_task(self._run_background_evaluator(
                question=_prev_question_for_eval,
                answer=_combined_answer,
                question_number=self.session.question_count + 1,
                known_skills=_known_skills,
            ))
            asyncio.create_task(self._run_background_sentiment(
                question=_prev_question_for_eval,
                answer=final_transcript,
                question_number=self.session.question_count + 1,
            ))

        # Record answered questions in history (skips + clarifications are already recorded above)
        if not _is_skip and not _is_clarification and _prev_question_for_eval.strip():
            _cur_rtype = ""
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _cur_rtype = self.session.round_budgets[self.session.current_round_index].get("type", "")
            self.session.add_question_history_entry(
                question=_prev_question_for_eval,
                answer=final_transcript,
                response_type="answered",
                skip_source=None,
                score=None,        # score filled in later by background evaluator
                topic=None,        # topic filled in later by background evaluator
                round_type=_cur_rtype,
            )

        # Check round start (first user response triggers HR round)
        round_start_msg = self.session.on_user_message_received()
        if round_start_msg:
            self.session.add_system_message(round_start_msg)
            print(f"[Round] Injected: {round_start_msg[:80]}...")

        # Check round milestones (transition / 2-min warning)
        round_msg = self.session.check_round_milestones()
        if round_msg:
            self.session.add_system_message(round_msg)
            print(f"[Round] Injected: {round_msg[:80]}...")

        # Inject time milestone if needed
        time_message = self.session.check_time_milestones()
        if time_message:
            self.session.add_system_message(time_message)
            print(f"[Time] Injected: {time_message[:60]}...")

        # Check closing conditions
        closing_reason = self.session.check_closing_conditions(final_transcript)
        if closing_reason and not self.session.closing_initiated:
            self.session.initiate_closing(closing_reason)
            await self.send_json({
                "type": "interview_closing",
                "reason": closing_reason,
                "question_count": self.session.question_count,
                "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
            })

        # Post-closing turn limit: after closing initiated, allow 1 farewell turn
        # then force-end to prevent endless back-and-forth
        if self.session.closing_initiated:
            self.session.post_closing_turns += 1
            if self.session.post_closing_turns > 2:
                print(f"[LLM] Post-closing turn limit reached ({self.session.post_closing_turns}), forcing end")
                await self.send_json({"type": "processing", "user_text": final_transcript})
                await self.send_json({"type": "interview_complete"})
                await self.llm_queue.put(None)
                await self.llm_queue.put(None)
                await self._save_transcript_to_db()
                return

        # ── Flexible mode: long answer batch processing ──────────────────────
        # Process answers >= 300 chars in incremental batches before the LLM call
        # so [SYSTEM] decisions (early completion, coverage summary, off-topic warning)
        # are available in Linda's context when she generates her next question.
        # Runs synchronously (awaited) — uses rule-based skill/intent detection,
        # no extra LLM calls added.
        # Fixed/timed mode: this block never runs.
        if (
            self.session.is_flexible
            and not _is_skip
            and not _is_clarification
            and not self.session.closing_initiated
            and _prev_question_for_eval.strip()
        ):
            _la_applied = await self._process_long_answer_batches_flexible(
                transcript=final_transcript,
                prev_question=_prev_question_for_eval,
                known_skills=_known_skills,
            )
            # Send updated coverage to frontend if batches updated the skill map
            if _la_applied:
                _la_coverage = self.session.get_skill_coverage_for_ws()
                if _la_coverage:
                    await self.send_json({"type": "skill_coverage_update", **_la_coverage})

        await self.send_json({"type": "processing", "user_text": final_transcript})

        # Keep full persona prompt; append closing instruction so the model
        # stays in character (Linda) instead of reverting to ChatGPT mode.
        if self.session.closing_initiated:
            active_prompt = self.system_prompt + "\n\n" + CLOSING_SYSTEM_PROMPT
        else:
            active_prompt = self.system_prompt

        # ── Flexible mode: pre-generation relevance reminder [#22] ──
        # Inject a lightweight [SYSTEM] reminder of the active cluster + uncovered
        # skills so Linda stays on-topic before generating her next question.
        # Only fires in flexible mode, during skill rounds, when skills remain.
        if self.session.is_flexible and not self.session.closing_initiated:
            _flex_cur_idx = self.session.current_round_index
            if _flex_cur_idx >= 0 and self.session.round_budgets:
                _flex_round = self.session.round_budgets[_flex_cur_idx]
                _flex_round_type = _flex_round.get("type", "")
                if _flex_round_type in ("must_have_skills", "nice_to_have_skills"):
                    _flex_uncovered = self.session.get_uncovered_skills_for_current_round()
                    if _flex_uncovered:
                        _flex_cluster = _flex_round.get("display_name", "current topic")
                        _flex_reminder = (
                            f"[SYSTEM] Active cluster: '{_flex_cluster}'. "
                            f"Skills still needing coverage: {', '.join(_flex_uncovered[:3])}. "
                            f"Your next question must target one of these skills."
                        )
                        self.session.add_system_message(_flex_reminder)
                        print(f"[FlexibleMode] Pre-gen reminder injected — cluster: {_flex_cluster}, uncovered: {_flex_uncovered[:3]}")

        # Stream LLM tokens to frontend, collect the FULL response text
        full_response = ""
        async for token in self.llm.stream_response(
            self.session.get_messages_for_llm(),
            system_prompt=active_prompt,
        ):
            if self.session.is_cancelled():
                break
            await self.send_json({"type": "llm_token", "token": token})
            full_response += token

        # ── Flexible mode: validate question + retry once if off-topic [#25] ──
        # If Linda's response has no question and references no current-round skill,
        # inject a correction and retry once (non-streaming). The retry response
        # replaces full_response before TTS — so the candidate hears the corrected
        # question. Fixed/timed mode: this block never runs.
        if self.session.is_flexible and full_response.strip() and not self.session.closing_initiated:
            if not _flexible_question_is_valid(full_response, self.session):
                print(f"[FlexibleMode] Question failed relevance check — retrying once")
                _retry_idx = self.session.current_round_index
                _retry_round = self.session.round_budgets[_retry_idx] if _retry_idx >= 0 and self.session.round_budgets else {}
                _retry_cluster = _retry_round.get("display_name", "current topic")
                _retry_uncovered = self.session.get_uncovered_skills_for_current_round()
                _correction_msg = (
                    f"[SYSTEM] Your last response did not ask a question about the required skills. "
                    f"Please ask a specific, targeted question about one of these skills in the "
                    f"'{_retry_cluster}' round: {', '.join(_retry_uncovered[:3]) if _retry_uncovered else _retry_cluster}."
                )
                self.session.add_system_message(_correction_msg)
                try:
                    _retry_response = await self.llm.get_response(
                        self.session.get_messages_for_llm(),
                        system_prompt=active_prompt,
                    )
                    if _retry_response and _retry_response.strip():
                        full_response = _retry_response
                        print(f"[FlexibleMode] Retry succeeded — regenerated question used for TTS")
                except Exception as _retry_err:
                    print(f"[FlexibleMode] Retry failed ({_retry_err}) — using original response")

        # ── Flexible mode: clarity check [#23] ──
        # Log a warning if Linda's response is excessively long (>5 sentences).
        # Does not block delivery — informational only. Fixed mode: never runs.
        if self.session.is_flexible and full_response.strip():
            _sentences = [s for s in full_response.replace("?", ".").replace("!", ".").split(".") if s.strip()]
            if len(_sentences) > 5:
                print(f"[FlexibleMode] WARNING: Response is long ({len(_sentences)} sentences) — candidate may find it unclear")

        if full_response.strip():
            self.session.add_assistant_message(full_response)

            # Track LLM response usage
            _llm_model = settings.AI_LLM_MODEL_GROQ if settings.AI_LLM_PROVIDER == "groq" else settings.AI_LLM_MODEL_OPENAI
            track_interview_llm(
                self.session.session_id, self.session.tenant_id,
                _llm_model, final_transcript, full_response,
            )

        # Put the COMPLETE text as one item — TTS makes a single API call
        await self.llm_queue.put(full_response if full_response.strip() else None)
        await self.llm_queue.put(None)  # sentinel

        await self._save_transcript_to_db()

        # After the farewell response has been spoken, signal interview complete
        if self.session.closing_initiated and self.session.post_closing_turns >= 2:
            await self.send_json({"type": "interview_complete"})

    async def _process_tts(self) -> None:
        """Read the full response text from llm_queue → ONE TTS call → stream audio."""
        # Get the full response text (or None if nothing to say)
        text = await self.llm_queue.get()
        await self.llm_queue.get()  # drain sentinel

        if text and text.strip() and not self.session.is_cancelled():
            await self._speak(text)
        else:
            await self.send_json({"type": "audio_end"})
            await self.send_json({"type": "speaking_ended"})
            if self.on_speaking_done and not self.session.closing_initiated:
                asyncio.create_task(self.on_speaking_done())

        # If interview is closing, send final event and save results
        if self.session.closing_initiated:
            print(f"[Interview] Ending — {self.session.closing_reason}")
            await self.send_json({
                "type": "interview_ended",
                "reason": self.session.closing_reason,
                "question_count": self.session.question_count,
                "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
            })
            # Show completion message on the frontend (Req 16)
            await self.send_json({
                "type": "interview_completion_message",
                "message": (
                    "Thank you for completing the interview. "
                    "Your responses have been recorded successfully."
                ),
            })
            await self._save_interview_results()
            # Signal frontend to close WebSocket
            await self.send_json({"type": "auto_disconnect"})

    # ─────────────────────────────────────────────────────────────
    # END INTERVIEW (candidate-initiated)
    # ─────────────────────────────────────────────────────────────

    async def handle_end_interview(self) -> None:
        """Handle candidate's explicit request to end the interview."""
        print("[Interview] Candidate requested end interview")
        self.session.reset_cancel()

        if not self.session.closing_initiated:
            self.session.initiate_closing("candidate_ended")

        await self.send_json({
            "type": "interview_closing",
            "reason": "candidate_ended",
            "question_count": self.session.question_count,
            "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
        })

        self.transcript_queue = asyncio.Queue()
        self.llm_queue = asyncio.Queue()

        # Inject synthetic transcript so _process_llm picks it up
        await self.transcript_queue.put({"text": "Please wrap up the interview now.", "is_final": True})
        await self.transcript_queue.put({"done": True})

        llm_task = asyncio.create_task(self._process_llm())
        tts_task = asyncio.create_task(self._process_tts())

        self.session.llm_task = llm_task
        self.session.tts_task = tts_task

        try:
            await asyncio.gather(llm_task, tts_task)
        except asyncio.CancelledError:
            pass

    # ─────────────────────────────────────────────────────────────
    # POST-INTERVIEW — evaluation + scoring + final save
    # ─────────────────────────────────────────────────────────────

    async def _save_interview_results(self) -> None:
        """Evaluate all Q&A pairs and save final results to DB."""
        session = self.session
        if not session.interview_id or not session.tenant_id:
            print("[Save] No interview context, skipping")
            return

        try:
            transcript = [
                msg for msg in session.conversation_history
                if msg["role"] != "system"
            ]

            pairs = []
            for i, msg in enumerate(transcript):
                if msg["role"] == "user":
                    question = ""
                    for j in range(i - 1, -1, -1):
                        if transcript[j]["role"] == "assistant":
                            question = transcript[j]["content"]
                            break
                    if question:
                        pairs.append((question, msg["content"]))

            print(f"[Eval] Found {len(pairs)} Q&A pairs to evaluate")

            # Use accumulated evaluator results if available (saves N LLM calls)
            evaluations = []
            overall_scores = []

            if session.evaluator_results:
                print(f"[Eval] Using {len(session.evaluator_results)} accumulated evaluator results")
                for pair_idx, (question, response) in enumerate(pairs):
                    # Find matching evaluator result by question number
                    eval_result = None
                    for er in session.evaluator_results:
                        if er.get("question_number") == pair_idx + 1:
                            eval_result = er
                            break

                    evaluation = {
                        "overall": eval_result.get("score", 3) if eval_result else 3,
                        "topic": eval_result.get("topic", "general") if eval_result else "general",
                        "strength": eval_result.get("strength", "average") if eval_result else "average",
                        "brief_note": eval_result.get("one_line_note", "") if eval_result else "",
                    }
                    # Attach matching sentiment result
                    sentiment_result = None
                    for sr in (session.sentiment_results or []):
                        if sr.get("turn_number") == pair_idx + 1:
                            sentiment_result = {
                                "confidence": sr.get("confidence", 3),
                                "nervousness": sr.get("nervousness", 3),
                                "engagement": sr.get("engagement", 3),
                                "dominant_emotion": sr.get("dominant_emotion", "neutral"),
                                "brief_note": sr.get("brief_note", ""),
                            }
                            break

                    entry = {
                        "question": question,
                        "response": response,
                        "evaluation": evaluation,
                    }
                    if sentiment_result:
                        entry["sentiment"] = sentiment_result
                    evaluations.append(entry)
                    if isinstance(evaluation.get("overall"), (int, float)):
                        overall_scores.append(evaluation["overall"])
            else:
                # Fallback: evaluate each Q&A pair individually (original flow)
                for pair_idx, (question, response) in enumerate(pairs):
                    try:
                        evaluation = await self.llm.evaluate_response(
                            question=question,
                            response=response,
                            position=session.position,
                            experience_level=session.experience_level,
                        )
                        evaluations.append({
                            "question": question,
                            "response": response,
                            "evaluation": evaluation,
                        })
                        if isinstance(evaluation.get("overall"), (int, float)):
                            overall_scores.append(evaluation["overall"])
                        print(f"[Eval] Pair {pair_idx + 1}/{len(pairs)}: score={evaluation.get('overall', 'N/A')}")
                    except Exception as e:
                        print(f"[Eval] Error evaluating Q&A pair {pair_idx}: {e}")

            avg_score = None
            round_scores = []

            enabled_rounds = session.get_enabled_rounds() if session.has_rounds() else []

            if enabled_rounds and evaluations:
                total_evals = len(evaluations)
                eval_idx = 0
                for round_cfg in enabled_rounds:
                    pct = round_cfg.get("percentage", 0)
                    round_eval_count = max(1, round(total_evals * pct / 100))
                    round_evals = evaluations[eval_idx:eval_idx + round_eval_count]
                    eval_idx += round_eval_count

                    round_overall_scores = [
                        e["evaluation"].get("overall", 0)
                        for e in round_evals
                        if isinstance(e.get("evaluation", {}).get("overall"), (int, float))
                    ]

                    round_avg = (sum(round_overall_scores) / len(round_overall_scores)) if round_overall_scores else 0
                    round_scores.append({
                        "type": round_cfg.get("type", "unknown"),
                        "percentage": pct,
                        "score": round(round_avg, 2),
                        "questions_asked": len(round_evals),
                        "evaluations": round_evals,
                    })

                avg_score = round(sum(
                    (rs["score"] / 5.0 * 100) * rs["percentage"] / 100
                    for rs in round_scores
                    if rs["percentage"] > 0
                ), 1)
            elif overall_scores:
                avg_score = round((sum(overall_scores) / len(overall_scores) / 5.0) * 100, 1)

            interview_summary = None
            try:
                interview_summary = await self.llm.generate_interview_summary(
                    position=session.position or "General",
                    experience_level=session.experience_level or "",
                    candidate_name=session.candidate_name or "",
                    round_scores=round_scores if round_scores else [],
                    total_questions=session.question_count,
                    duration_minutes=round(session.get_elapsed_minutes(), 1),
                    jd_skills=session.jd_skills or None,
                    candidate_skills=session.candidate_skills,
                )
                print(f"[Summary] recommendation={interview_summary.get('hiring_recommendation', 'N/A')}")
            except Exception as e:
                print(f"[Summary] Error: {e}")

            # Build round tracking data for evaluation output
            round_tracking = None
            if session.round_budgets:
                round_tracking = [
                    {
                        "type": rb["type"],
                        "display_name": rb["display_name"],
                        "budget_minutes": rb["budget_minutes"],
                        "effective_budget_minutes": round(rb["effective_budget_minutes"], 1),
                        "actual_duration_minutes": round(rb["actual_duration_minutes"], 1),
                        "planned_questions": rb["planned_questions"],
                        "actual_questions_asked": rb["actual_questions_asked"],
                        "completed": rb["completed"],
                    }
                    for rb in session.round_budgets
                ]

            # Compute proctoring risk level (AIU82)
            _high_sev = session.high_severity_count
            _total_viol = len(session.proctoring_alerts)
            if _high_sev >= 6 or _total_viol >= 10:
                _risk_level = "High"
            elif _high_sev >= 3 or _total_viol >= 5:
                _risk_level = "Medium"
            else:
                _risk_level = "Low"

            # ── Build cluster_evaluations from evaluator_results (Req 17) ──
            # Aggregates per-topic scores from all background evaluator turns.
            cluster_evaluations: Dict[str, Any] = {}
            for er in (session.evaluator_results or []):
                topic = er.get("topic", "").strip()
                score = er.get("score")
                if not topic or not isinstance(score, (int, float)):
                    continue
                if topic not in cluster_evaluations:
                    cluster_evaluations[topic] = {"questions_asked": 0, "total_score": 0.0, "scores": []}
                cluster_evaluations[topic]["questions_asked"] += 1
                cluster_evaluations[topic]["total_score"] += score
                cluster_evaluations[topic]["scores"].append(score)
            # Compute averages and map coverage level
            for topic, data in cluster_evaluations.items():
                n = data["questions_asked"]
                avg = round(data["total_score"] / n, 2) if n else 0
                data["avg_score"] = avg
                data["coverage"] = (
                    "strong" if avg >= 4 else
                    "adequate" if avg >= 3 else
                    "weak" if avg >= 2 else "not_covered"
                )
                del data["total_score"], data["scores"]  # remove working fields
            # Also include skills that were skipped (low coverage from map)
            for skill, cov_level in (session.skill_coverage_map or {}).items():
                if skill not in cluster_evaluations and cov_level in ("low", "not_started"):
                    cluster_evaluations[skill] = {
                        "questions_asked": 0,
                        "avg_score": 0,
                        "coverage": "not_covered",
                    }

            # ── Build cluster_insights from round_budgets + cluster_evaluations ──
            # Use round_budgets (not rounds_config) — budgets have resolved jd_skills
            # including fallback to session.jd_skills / session.jd_nice_to_have_skills
            # when the round config didn't explicitly list skills.
            def _band_from_score(s: float) -> str:
                if s >= 80: return "Strong"
                if s >= 60: return "Proficient"
                if s >= 40: return "Developing"
                return "Weak"

            # Build a lowercase index for fuzzy topic matching.
            # The LLM evaluator freely generates topic strings (e.g. "Python programming")
            # that may not exactly match the JD skill name (e.g. "Python"). We do
            # case-insensitive substring matching to find the best match.
            _eval_lower: dict[str, dict] = {k.lower().strip(): v for k, v in cluster_evaluations.items()}

            def _find_topic_data(skill: str) -> dict:
                sl = skill.lower().strip()
                # 1. Exact match
                if skill in cluster_evaluations:
                    return cluster_evaluations[skill]
                # 2. Case-insensitive exact match
                if sl in _eval_lower:
                    return _eval_lower[sl]
                # 3. Substring: skill is contained in topic or topic is contained in skill
                for kl, v in _eval_lower.items():
                    if sl in kl or kl in sl:
                        return v
                return {}

            # ── NEW SCORING ALGORITHM ──
            # Skills (0-10) → Cluster score (avg of asked skills only)
            # → Section score (priority-weighted clusters) → Final score (0-100)

            # Step 1: Build skill → score (0-10) from per-turn evaluator results.
            # Flexible mode uses spec-aligned discrete mapping so scores fall in
            # the correct bands: Not Covered=0, Low=2-4, Medium=5-7, High=8-10.
            # Fixed/timed mode keeps the original linear formula unchanged.
            _FLEX_SCORE_MAP = {1: 0.0, 2: 3.0, 3: 6.0, 4: 8.5, 5: 10.0}

            # _topic_score_notes: topic → list of (score_010, note) tuples
            # Keeps score and note together so explainability note always matches
            # the evaluation that produced the final score.
            _topic_score_notes: dict[str, list] = {}
            for er in (session.evaluator_results or []):
                _t = er.get("topic", "").strip().lower()
                _s15 = er.get("score")
                if not _t or not isinstance(_s15, (int, float)):
                    continue
                # Both modes use the same discrete map so scores land in the correct
                # bands: Not Covered=0, Low=2-4, Medium=5-7, High=8-10.
                # Linear formula (score-1)/4*10 puts score 4 at 7.5 which falls in
                # the Medium band — discrete map fixes this for both modes.
                s010 = _FLEX_SCORE_MAP.get(int(_s15), max(0.0, min(10.0, (float(_s15) - 1) / 4 * 10)))
                note = er.get("one_line_note", "") if session.is_flexible else ""
                _topic_score_notes.setdefault(_t, []).append((s010, note))

            # Flexible mode: use MAX score per topic — conversational evaluation is
            # progressive (Low→Medium→High), so the best demonstrated answer represents
            # the candidate's true capability (spec: Initial→3, Follow-up→6, Deep Dive→9 → final=9).
            # Fixed/timed mode: average scores (independent questions on the same skill).
            _skill_score_010: dict[str, float] = {}
            _skill_best_note: dict[str, str] = {}  # note from the max-scoring evaluation
            for t, pairs in _topic_score_notes.items():
                if session.is_flexible:
                    best_pair = max(pairs, key=lambda p: p[0])
                    _skill_score_010[t] = round(best_pair[0], 3)
                    _skill_best_note[t] = best_pair[1]
                else:
                    scores = [p[0] for p in pairs]
                    _skill_score_010[t] = round(sum(scores) / len(scores), 3)

            def _lookup_skill_010(skill: str):
                """Return 0-10 score or None if skill was never evaluated.

                Flexible mode only: if the skill was never directly LLM-evaluated but
                has a coverage level from batch processing or cross-skill mentions,
                use a conservative coverage-level score so those skills still
                contribute to the final aggregate (Step 7 / AC Skill Coverage Engine).
                """
                sl = skill.lower().strip()
                if sl in _skill_score_010:
                    return _skill_score_010[sl]
                for kl, v in _skill_score_010.items():
                    if sl in kl or kl in sl:
                        return v
                # Flexible mode: fall back to coverage-level score for unevaluated skills.
                # Values aligned with spec bands: Not Covered=0, Low=2-4, Medium=5-7, High=8-10.
                # not_started → 0.0 so the skill contributes 0 to the cluster average
                # (spec AC3: "Not Covered = 0" must be included in cluster avg, not excluded).
                if session.is_flexible:
                    _cov_score = {"covered": 8.5, "medium": 6.0, "low": 3.0, "not_started": 0.0}
                    cov_level = session.skill_coverage_map.get(skill, "not_started")
                    return _cov_score.get(cov_level, 0.0)
                return None

            def _to_band(s010: float) -> str:
                return _band_from_score(s010 * 10)

            def _find_skill_note(skill: str) -> str:
                """Return the evaluator note from the highest-scoring evaluation for a skill.

                Note is always paired with the max-score evaluation so the recruiter
                explanation matches the final score (AC – Score Explainability).
                Only populated in flexible mode; returns "" for fixed/timed mode.
                """
                if not session.is_flexible:
                    return ""
                sl = skill.lower().strip()
                if sl in _skill_best_note:
                    return _skill_best_note[sl]
                for kl, n in _skill_best_note.items():
                    if (sl in kl or kl in sl) and n:
                        return n
                return ""

            # Step 2: Parse cluster configs from special_instructions.
            # Clusters: [{id, name, priority (1-5), skills}]
            _si_parsed: dict = {}
            try:
                _si_parsed = json.loads(session.special_instructions or "{}")
            except Exception:
                pass
            _mth_clusters_cfg = _si_parsed.get("mth_clusters") or []
            _nth_clusters_cfg = _si_parsed.get("nth_clusters") or []

            def _score_round_clusters(clusters_cfg: list, fallback_skills: list) -> tuple:
                """
                Score a section using its cluster configs.
                Returns (section_score_0_10 or None, cluster_entries list).
                Each entry: {cluster_name, priority, weight (%), band_score (0-100),
                             band, skill_scores, evaluated, total, _c_score (0-10)}
                """
                def _skill_band(sk: str, sc) -> str:
                    """Return display band for a skill.

                    Flexible mode: score=0 from _lookup_skill_010 means the skill
                    was never covered (not_started). Show "Not Covered" instead of
                    "Weak" so recruiters see the correct label (AC spec: Not Covered=0).
                    Fixed/timed mode: None → "Not Evaluated", otherwise standard band.
                    """
                    if sc is None:
                        return "Not Evaluated"
                    if session.is_flexible and sc == 0.0:
                        cov = session.skill_coverage_map.get(sk, "not_started")
                        if cov == "not_started":
                            return "Not Covered"
                    return _to_band(sc)

                def _cluster_note(rows: list, c_name: str) -> str:
                    """Generate a one-line explainability note for the cluster (flexible mode, AC10).

                    Reports how many skills were covered, lists not-covered skills, and
                    shows the top-scored skill so the recruiter understands the cluster score.
                    Fixed/timed mode: returns "" (no per-skill notes in that mode either).
                    """
                    if not session.is_flexible:
                        return ""
                    actually_scored = [r for r in rows if r.get("score") is not None and r["score"] > 0]
                    not_covered = [r["skill"] for r in rows if r.get("band") == "Not Covered"]
                    if not actually_scored:
                        return f"No skills evaluated in '{c_name}'."
                    top = max(actually_scored, key=lambda r: r["score"])
                    note = f"{len(actually_scored)}/{len(rows)} skills covered"
                    note += f"; highest: {top['skill']} ({top['score']}%)"
                    if not_covered:
                        note += f". Not covered: {', '.join(not_covered)}"
                    return note + "."

                if clusters_cfg:
                    entries = []
                    for c in clusters_cfg:
                        c_skills = c.get("skills") or []
                        rows = []
                        for sk in c_skills:
                            sc = _lookup_skill_010(sk)  # 0-10, or 0.0 for not_started (flex), or None (fixed)
                            rows.append({
                                "skill": sk,
                                # store 0-100 for display; None = not evaluated (fixed mode only)
                                "score": round(sc * 10, 1) if sc is not None else None,
                                "band": _skill_band(sk, sc),
                                # score reasoning for recruiter explainability (flexible mode, AC10)
                                "note": _find_skill_note(sk),
                            })
                        # All non-None scores contribute to cluster avg (includes 0 for not_started in flex)
                        asked_010 = [r["score"] / 10 for r in rows if r["score"] is not None]
                        c_score = round(sum(asked_010) / len(asked_010), 3) if asked_010 else None
                        # evaluated = skills with an actual score > 0 (not-covered skills excluded from count)
                        eval_count = sum(
                            1 for r in rows
                            if r["score"] is not None and (r["score"] > 0 or not session.is_flexible)
                        )
                        c_note = _cluster_note(rows, c.get("name", ""))
                        entries.append({
                            "cluster_name": c.get("name", ""),
                            "priority": int(c.get("priority", 1)),
                            "band_score": round(c_score * 10, 1) if c_score is not None else None,
                            "band": _to_band(c_score) if c_score is not None else "Not Covered",
                            "skill_scores": rows,
                            "evaluated": eval_count,
                            "total": len(c_skills),
                            "cluster_note": c_note,
                            "_c_score": c_score,
                        })
                    # Weight = priority / sum(priorities) — evaluated clusters only
                    evaluated = [e for e in entries if e["_c_score"] is not None]
                    p_sum = sum(e["priority"] for e in evaluated) or 1
                    for e in entries:
                        e["weight"] = round(e["priority"] / p_sum * 100, 1) if e["_c_score"] is not None else 0.0
                    # Section score = weighted sum of cluster scores (0-10)
                    sec_score = (
                        round(sum(e["_c_score"] * (e["weight"] / 100) for e in evaluated), 3)
                        if evaluated else None
                    )
                else:
                    # No clusters configured — flat average of all section skills
                    rows = []
                    for sk in fallback_skills:
                        sc = _lookup_skill_010(sk)
                        rows.append({
                            "skill": sk,
                            "score": round(sc * 10, 1) if sc is not None else None,
                            "band": _skill_band(sk, sc),
                            "note": _find_skill_note(sk),
                        })
                    asked_010 = [r["score"] / 10 for r in rows if r["score"] is not None]
                    sec_score = round(sum(asked_010) / len(asked_010), 3) if asked_010 else None
                    eval_count = sum(
                        1 for r in rows
                        if r["score"] is not None and (r["score"] > 0 or not session.is_flexible)
                    )
                    c_note = _cluster_note(rows, "All Skills")
                    entries = [{
                        "cluster_name": "All Skills",
                        "priority": 1,
                        "weight": 100.0,
                        "band_score": round(sec_score * 10, 1) if sec_score is not None else None,
                        "band": _to_band(sec_score) if sec_score is not None else "Not Covered",
                        "skill_scores": rows,
                        "evaluated": eval_count,
                        "total": len(fallback_skills),
                        "cluster_note": c_note,
                        "_c_score": sec_score,
                    }]
                return sec_score, entries

            # Step 3: Compute section scores; flatten into cluster_insights list
            cluster_insights: list = []
            _section_results: dict[str, dict] = {}

            for round_cfg in (session.round_budgets or []):
                rtype = round_cfg.get("type", "")
                pct = round_cfg.get("percentage", 0)
                display = round_cfg.get("display_name") or rtype.replace("_", " ").title()
                fallback = list(dict.fromkeys(
                    (round_cfg.get("jd_skills") or []) + (round_cfg.get("custom_skills") or [])
                ))
                if rtype == "must_have_skills":
                    cat = "mth"
                    sec_score, entries = _score_round_clusters(_mth_clusters_cfg, fallback)
                elif rtype == "nice_to_have_skills":
                    cat = "nth"
                    sec_score, entries = _score_round_clusters(_nth_clusters_cfg, fallback)
                else:
                    cat = "hr"
                    hr_topics = round_cfg.get("topics") or []
                    sec_score, entries = _score_round_clusters([], hr_topics)

                _section_results[cat] = {"score_010": sec_score, "pct": pct, "name": display}
                for e in entries:
                    cluster_insights.append({
                        k: v for k, v in {
                            **e,
                            "category": cat,
                            "section_name": display,
                            "section_pct": pct,
                        }.items() if k != "_c_score"
                    })

            # Step 4: Final capability score (0-100)
            # = (sum of section_score * section_pct) / covered_pct * 10
            _num = sum(
                res["score_010"] * res["pct"]
                for res in _section_results.values()
                if res["score_010"] is not None and res["pct"] > 0
            )
            _denom = sum(
                res["pct"]
                for res in _section_results.values()
                if res["score_010"] is not None and res["pct"] > 0
            )
            capability_score = round(_num / _denom * 10, 1) if _denom > 0 else 0.0

            # Section-level summary stored in ai_evaluation for the report
            section_scores_summary = {
                cat: {
                    "score": round(res["score_010"] * 10, 1) if res["score_010"] is not None else None,
                    "band": _to_band(res["score_010"]) if res["score_010"] is not None else "Not Covered",
                    "section_pct": res["pct"],
                    "section_name": res["name"],
                }
                for cat, res in _section_results.items()
            }

            # Step 4a: Final score reasoning (flexible mode, AC10 — Score Explainability).
            # Generates a human-readable explanation of how capability_score was derived.
            # Fixed/timed mode: omitted (no per-skill notes in that mode either).
            if session.is_flexible:
                _reasoning_parts = []
                for cat, res in _section_results.items():
                    if res["pct"] > 0:
                        s_str = f"{round(res['score_010'] * 10, 1)}" if res["score_010"] is not None else "N/A"
                        _reasoning_parts.append(
                            f"{res['name']} ({res['pct']}% weight) = {s_str}/100"
                        )
                capability_score_reasoning = (
                    "Final score = weighted average: "
                    + "; ".join(_reasoning_parts)
                    + f" → {capability_score}/100"
                ) if _reasoning_parts else ""
            else:
                capability_score_reasoning = ""

            # Prefer capability_score (cluster-weighted, spec-aligned) as the primary
            # final score. The old avg_score formula is a per-round raw average that
            # doesn't reflect the cluster/section weighting described in the spec.
            # Fall back to avg_score only when capability_score is unavailable (0).
            # NOTE: avg_score initialises to None, not 0 — `not avg_score` catches both.
            if capability_score > 0:
                avg_score = capability_score
            elif not avg_score:
                avg_score = 0.0

            # ── Back-fill question history with scores from evaluator (Req 17) ──
            for qh in session.question_history:
                if qh.get("response_type") == "answered" and qh.get("score") is None:
                    q_num = qh.get("question_number", 0)
                    for er in (session.evaluator_results or []):
                        if er.get("question_number") == q_num:
                            qh["score"] = er.get("score")
                            qh["topic"] = er.get("topic", qh.get("topic", ""))
                            break

            ai_evaluation = {
                "evaluations": evaluations,
                "round_scores": round_scores if round_scores else None,
                "round_tracking": round_tracking,
                "interview_summary": interview_summary,
                "sentiment_summary": session.get_sentiment_averages() or None,
                "sentiment_timeline": session.get_sentiment_timeline() or None,
                "total_questions": session.question_count,
                "duration_minutes": round(session.get_elapsed_minutes(), 1),
                "closing_reason": session.closing_reason,
                "skill_coverage_map": session.skill_coverage_map or None,
                "skill_priority_map": session.skill_priority_map or None,
                "cluster_evaluations": cluster_evaluations if cluster_evaluations else None,
                "cluster_insights": cluster_insights if cluster_insights else None,
                "section_scores": section_scores_summary if section_scores_summary else None,
                "capability_score": capability_score if capability_score > 0 else None,
                "capability_score_reasoning": capability_score_reasoning or None,
                "question_history": session.question_history if session.question_history else None,
                "proctoring_summary": {
                    "risk_level": _risk_level,
                    "high_severity_count": _high_sev,
                    "total_violations": _total_viol,
                    "auto_terminated": session.closing_reason == "proctor_auto_terminate",
                },
            }

            from app.tenant_db import TenantDatabaseManager
            from app.services.ai_interview import AIInterviewService
            from app.services.audit import log_audit, AuditAction
            from app.utils.privacy import mask_candidate_name
            from uuid import UUID
            from sqlalchemy import text as sql_text

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                session.db_name,
                session.schema_name,
                session.db_host,
                session.db_port,
                "SCHEMA" if session.schema_name else "DATABASE",
            ) as db:
                service = AIInterviewService(db)

                # Final transcript save + complete interview in ONE transaction
                # (no intermediate commit — prevents search_path loss on pooled connections)
                from sqlalchemy import text as sql_text
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET conversation_transcript = :transcript "
                        "WHERE id = :id"
                    ),
                    {
                        "transcript": json.dumps(transcript),
                        "id": session.interview_id,
                    }
                )

                await service.complete_interview(
                    interview_id=UUID(session.interview_id),
                    tenant_id=UUID(session.tenant_id),
                    score=avg_score,
                    ai_evaluation=ai_evaluation,
                )

                _session_end = tz_now()
                _duration_minutes = round(session.get_elapsed_minutes(), 1)
                try:
                    from sqlalchemy import text as _sql_text
                    _cid_row = (await db.execute(
                        _sql_text("SELECT candidate_id FROM ai_interview_sessions WHERE id = CAST(:id AS uuid)"),
                        {"id": session.interview_id},
                    )).fetchone()
                    _candidate_id = _cid_row[0] if _cid_row else None
                    await log_audit(
                        db=db,
                        tenant_id=UUID(session.tenant_id),
                        user_id=None,
                        action=AuditAction.AI_INTERVIEW_COMPLETE,
                        entity_type="ai_interview_session",
                        entity_id=session.interview_id,
                        details={
                            "candidate_name": mask_candidate_name(session.candidate_name) if session.candidate_name else None,
                            "position": session.position or None,
                            "questions_asked": session.question_count,
                            "duration_minutes": _duration_minutes,
                            "score": avg_score,
                            "end_reason": session.closing_reason or "candidate_ended",
                        },
                        module_type="AI_INTERVIEW",
                        session_start_time=session.created_at,
                        session_end_time=_session_end,
                        total_session_duration=int(_duration_minutes),
                        error_origin="NONE",
                        refund_flag="NO",
                        ip_address=None,
                        auto_commit=True,
                        candidate_id=_candidate_id,
                    )
                except Exception as _audit_err:
                    print(f"[Save] Audit log error (non-fatal): {_audit_err}")

            print(f"[Save] Done: score={avg_score}, evals={len(evaluations)}, rounds={len(round_scores)}")

            # Flush buffered AI usage records for this interview session
            tracker = get_tracker()
            if tracker:
                await tracker.flush_interview_session(session.session_id)

        except Exception as e:
            print(f"[Save] Error: {e}")
            import traceback
            traceback.print_exc()

    # ─────────────────────────────────────────────────────────────
    # DISCONNECT SAVE — partial data on abnormal disconnect
    # ─────────────────────────────────────────────────────────────

    async def save_on_disconnect(self) -> None:
        """Save partial interview data when the client disconnects unexpectedly.

        Handles tab close, network drop, etc. Skips if interview already
        completed normally (results already saved by _save_interview_results).
        """
        session = self.session
        if not session.interview_id or not session.tenant_id:
            return

        # Skip if interview already completed normally
        if session.closing_initiated and session.closing_reason not in (
            None, "client_disconnected"
        ):
            # Check if results were already saved
            try:
                from app.tenant_db import TenantDatabaseManager
                from sqlalchemy import text as sql_text

                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    session.db_name,
                    session.schema_name,
                    session.db_host,
                    session.db_port,
                    "SCHEMA" if session.schema_name else "DATABASE",
                ) as db:
                    result = await db.execute(
                        sql_text(
                            "SELECT status FROM ai_interview_sessions WHERE id = :id"
                        ),
                        {"id": session.interview_id},
                    )
                    row = result.fetchone()
                    if row and str(row[0]) == "completed":
                        logger.debug("[Disconnect] Interview already completed, skipping save")
                        return
            except Exception:
                pass

        try:
            from app.tenant_db import TenantDatabaseManager
            from app.services.ai_interview import AIInterviewService
            from uuid import UUID
            from sqlalchemy import text as sql_text

            # Build clean transcript
            transcript = [
                msg for msg in session.conversation_history
                if msg["role"] != "system"
            ]

            if not transcript:
                logger.debug("[Disconnect] No transcript to save")
                return

            # Build partial evaluation from accumulated results
            evaluations = []
            overall_scores = []
            for er in (session.evaluator_results or []):
                evaluations.append({
                    "question": er.get("question", ""),
                    "response": er.get("response", ""),
                    "evaluation": {
                        "overall": er.get("score", 3),
                        "topic": er.get("topic", "general"),
                        "strength": er.get("strength", "average"),
                        "brief_note": er.get("one_line_note", ""),
                    },
                })
                if isinstance(er.get("score"), (int, float)):
                    overall_scores.append(er["score"])

            avg_score = None
            if overall_scores:
                avg_raw = sum(overall_scores) / len(overall_scores)
                avg_score = round((avg_raw / 5.0) * 100, 1)

            # Build round_scores from accumulated evaluator_results (AIU38)
            partial_round_scores = []
            enabled_rounds = session.get_enabled_rounds() if session.has_rounds() else []
            if enabled_rounds and evaluations:
                total_evals = len(evaluations)
                eval_idx = 0
                for round_cfg in enabled_rounds:
                    pct = round_cfg.get("percentage", 0)
                    round_eval_count = max(1, round(total_evals * pct / 100))
                    round_evals = evaluations[eval_idx:eval_idx + round_eval_count]
                    eval_idx += round_eval_count
                    round_scores_list = [
                        e["evaluation"].get("overall", 0) for e in round_evals
                        if isinstance(e.get("evaluation", {}).get("overall"), (int, float))
                    ]
                    round_avg = (sum(round_scores_list) / len(round_scores_list)) if round_scores_list else 0
                    partial_round_scores.append({
                        "type": round_cfg.get("type", "unknown"),
                        "percentage": pct,
                        "score": round(round_avg, 2),
                        "questions_asked": len(round_evals),
                        "evaluations": round_evals,
                    })

            # Build round_tracking from round_budgets (AIU38)
            partial_round_tracking = None
            if session.round_budgets:
                partial_round_tracking = [
                    {
                        "type": rb["type"],
                        "display_name": rb["display_name"],
                        "budget_minutes": rb["budget_minutes"],
                        "effective_budget_minutes": round(rb["effective_budget_minutes"], 1),
                        "actual_duration_minutes": round(rb["actual_duration_minutes"], 1),
                        "planned_questions": rb["planned_questions"],
                        "actual_questions_asked": rb["actual_questions_asked"],
                        "completed": rb["completed"],
                    }
                    for rb in session.round_budgets
                ]

            ai_evaluation = {
                "evaluations": evaluations,
                "partial": True,
                "disconnect_reason": "client_disconnected",
                "sentiment_summary": session.get_sentiment_averages() or None,
                "sentiment_timeline": session.get_sentiment_timeline() or None,
                "question_history": session.question_history if session.question_history else None,
                "total_questions": session.question_count,
                "duration_minutes": round(session.get_elapsed_minutes(), 1),
                "skill_coverage_map": session.skill_coverage_map or None,
                "round_scores": partial_round_scores if partial_round_scores else None,
                "round_tracking": partial_round_tracking,
            }

            # A deliberate end (candidate clicked "End Interview", time ran out, all rounds
            # completed, etc.) should mark the interview as COMPLETED even if the WS closed
            # before Linda finished her farewell. A bare network drop keeps it in_progress
            # so the candidate can reconnect and resume.
            is_deliberate_end = (
                session.closing_initiated
                and session.closing_reason
                and session.closing_reason != "client_disconnected"
            )

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                session.db_name,
                session.schema_name,
                session.db_host,
                session.db_port,
                "SCHEMA" if session.schema_name else "DATABASE",
            ) as db:
                # Always save the latest transcript
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET conversation_transcript = :transcript, "
                        "    updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {"transcript": json.dumps(transcript), "id": session.interview_id},
                )

                if is_deliberate_end:
                    # Deliberate end — mark as completed with accumulated evaluation.
                    ai_evaluation["partial"] = False
                    service = AIInterviewService(db)
                    await service.complete_interview(
                        interview_id=UUID(session.interview_id),
                        tenant_id=UUID(session.tenant_id),
                        score=avg_score,
                        ai_evaluation=ai_evaluation,
                    )
                    print(
                        f"[Disconnect] Marked COMPLETED: score={avg_score}, "
                        f"reason={session.closing_reason}, evaluations={len(evaluations)}"
                    )
                    # Notify recruiter monitors that the interview is now complete
                    if self.connection_manager and session.interview_id:
                        try:
                            await self.connection_manager.broadcast_to_monitors(
                                session.interview_id,
                                {
                                    "type": "interview_complete",
                                    "reason": session.closing_reason,
                                    "question_count": session.question_count,
                                    "score": avg_score,
                                },
                            )
                        except Exception:
                            pass
                else:
                    # Transient network disconnect — keep in_progress for resume.
                    await db.execute(
                        sql_text(
                            "UPDATE ai_interview_sessions "
                            "SET ai_evaluation = :evaluation "
                            "WHERE id = :id AND status = 'in_progress'"
                        ),
                        {"evaluation": json.dumps(ai_evaluation), "id": session.interview_id},
                    )
                    await db.commit()
                    print(
                        f"[Disconnect] Partial save (in_progress): {len(transcript)} messages, "
                        f"score={avg_score}, evaluations={len(evaluations)}"
                    )

            # Flush buffered AI usage records for this interview session
            tracker = get_tracker()
            if tracker:
                await tracker.flush_interview_session(session.session_id)

        except Exception as e:
            logger.error(f"[Disconnect] Error saving partial data: {e}")
            import traceback
            traceback.print_exc()
