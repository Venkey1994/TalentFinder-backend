"""WebSocket message handlers for the interview pipeline."""

import asyncio
import json
import logging
import re
import time
from typing import Any, Dict, Optional
from fastapi import WebSocket

from app.ai_engine.connection_manager import InterviewSession
from app.utils.tz import tz_now
from app.ai_engine.models.deep_agent import DeepInterviewAgent
from app.ai_engine.schemas import EvaluatorResult, EvaluatorResultFlexible, TimedFollowUpDecision
from app.ai_engine.prompts import (
    CLOSING_SYSTEM_PROMPT,
    build_time_message,
    build_skill_coverage_injection,
    build_cross_cluster_follow_up_message,
    build_flexible_misaligned_message,
    build_flexible_incomplete_message,
    build_flexible_followup_transition_message,
    build_flexible_clarification_hint,
    build_flexible_followup_limit_message,
    build_adaptive_next_question_message,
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
from app.ai_engine.response_analyzer import QuestionSkipHandler

logger = logging.getLogger(__name__)


def _extract_year_numbers(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"\b(\d{1,2})\b", text or "")]


def _infer_role_band(experience_level: str, position: str) -> str:
    """Infer a coarse role band for runtime question-depth validation."""
    exp_l = (experience_level or "").lower()
    pos_l = (position or "").lower()
    combined = f"{exp_l} {pos_l}"
    years = _extract_year_numbers(combined)
    max_years = max(years) if years else None

    if any(kw in combined for kw in ("architect", "enterprise architect", "solution architect")):
        return "architect"
    if any(kw in combined for kw in ("senior", "lead", "principal", "staff")):
        return "senior"
    if any(kw in combined for kw in ("mid", "intermediate")):
        return "mid"
    if any(kw in combined for kw in ("junior", "entry", "fresher", "associate", "trainee")):
        return "junior"

    if max_years is not None:
        if max_years >= 10:
            return "architect"
        if max_years >= 7:
            return "senior"
        if max_years >= 3:
            return "mid"
    return "junior"


def _primary_question_text(text: str) -> str:
    """Return the most question-like sentence from a generated response."""
    raw = (text or "").strip()
    if not raw:
        return ""
    sentences = re.split(r"(?<=[?.!])\s+", raw)
    questions = [s.strip() for s in sentences if "?" in s]
    if questions:
        return questions[-1]
    return sentences[-1].strip() if sentences else raw


def _normalize_question_text(text: str) -> str:
    question = _primary_question_text(text).lower()
    question = re.sub(r"^[^a-z0-9]+", "", question)
    question = re.sub(r"^(great|thanks|thank you|right|okay|ok|sure|so|well|alright|that's helpful|that makes sense)[,:\s]+", "", question)
    question = re.sub(r"[^a-z0-9\s]", " ", question)
    question = re.sub(r"\s+", " ", question).strip()
    return question


def _question_token_set(text: str) -> set[str]:
    return {
        tok for tok in _normalize_question_text(text).split()
        if len(tok) >= 3 and tok not in {
            "what", "when", "where", "which", "while", "would", "could", "should",
            "tell", "about", "your", "with", "have", "that", "this", "from", "into",
            "using", "used", "explain", "walk", "through", "share", "give",
        }
    }


def _is_duplicate_question(response: str, asked_questions: list[str]) -> tuple[bool, str]:
    """Detect exact and near-exact repeats against recent question history."""
    candidate = _normalize_question_text(response)
    if not candidate:
        return False, ""

    for prior in reversed(asked_questions[-8:]):
        norm_prior = _normalize_question_text(prior)
        if not norm_prior:
            continue
        if candidate == norm_prior:
            return True, "exact_repeat"

        cand_tokens = _question_token_set(candidate)
        prev_tokens = _question_token_set(norm_prior)
        if cand_tokens and prev_tokens:
            overlap = len(cand_tokens & prev_tokens) / max(1, len(cand_tokens | prev_tokens))
            if overlap >= 0.82:
                return True, "near_repeat"
    return False, ""


def _has_conversational_tone(response: str) -> bool:
    """Heuristic guard against robotic or overly formal generated questions."""
    text = (response or "").strip()
    if not text:
        return False
    primary = _primary_question_text(text).lower()
    formal_markers = (
        "kindly ", "please elaborate in detail", "please describe comprehensively",
        "please provide a detailed explanation", "elucidate", "expound upon",
        "candidate", "interviewee", "question:", "section", "subsection",
    )
    if any(marker in primary for marker in formal_markers):
        return False
    # NOTE: intentionally NOT checking for > 1 question mark — asking two
    # related questions in one turn is natural in conversational interviews.
    return True


def _matches_role_depth(response: str, role_band: str) -> bool:
    """Validate whether a generated question matches the expected role depth."""
    q = _normalize_question_text(response)
    if not q:
        return False

    implementation_markers = (
        "implement", "implemented", "build", "built", "use", "used",
        "integrate", "integrated", "handle", "handled", "project",
        "application", "service", "endpoint", "api", "spring boot",
    )
    design_markers = (
        "design", "designed", "decision", "trade off", "tradeoff",
        "scal", "performance", "maintain", "reliab", "failure", "architecture",
    )
    architecture_markers = (
        "architecture", "architect", "multiple services", "microservice",
        "distributed", "platform", "system wide", "cross service", "governance",
        "trade off", "tradeoff", "organization", "enterprise",
    )
    fundamentals_markers = (
        "what is", "what are", "basics", "fundamental", "walk me through",
        "where have you used", "used it", "understand",
    )

    if role_band == "architect":
        return any(marker in q for marker in architecture_markers)
    if role_band == "senior":
        return any(marker in q for marker in design_markers)
    if role_band == "mid":
        return any(marker in q for marker in implementation_markers)
    return any(marker in q for marker in fundamentals_markers + implementation_markers)


def _is_advanced_deep_dive_question(response: str, role_band: str) -> bool:
    """Validate that a deep-dive question is genuinely advanced, not generic."""
    q = _normalize_question_text(response)
    if not q:
        return False

    generic_shallow = (
        "tell me more",
        "elaborate",
        "explain more",
        "what else",
        "can you share more",
        "could you share more",
    )
    if any(marker in q for marker in generic_shallow):
        return False

    advanced_markers = (
        "trade off", "tradeoff", "design", "architecture", "architect",
        "scale", "scalability", "performance", "latency", "throughput",
        "failure", "recovery", "reliability", "debug", "root cause",
        "bottleneck", "optimiz", "distributed", "microservice", "scenario",
        "how would you", "what would you do", "decision", "constraint",
    )
    if role_band in ("architect", "senior"):
        return any(marker in q for marker in advanced_markers)

    practical_advanced = advanced_markers + (
        "implemented", "handled", "production", "real project",
    )
    return any(marker in q for marker in practical_advanced)


def _build_strict_deep_dive_message(skill: str, intent: str, role_band: str) -> str:
    """Build a hard constraint for advanced deep-dive generation."""
    if role_band == "architect":
        form = (
            "Ask exactly ONE advanced architecture-level question. Make it system-wide and require "
            "trade-offs, scale, failure handling, reliability, or cross-service design decisions."
        )
    elif role_band == "senior":
        form = (
            "Ask exactly ONE advanced senior-level technical question. Require design decisions, "
            "trade-offs, performance, scalability, debugging, or production failure handling."
        )
    else:
        form = (
            "Ask exactly ONE advanced practical technical question. Require real implementation details, "
            "problem-solving, debugging, constraints, or scenario-based decision making."
        )

    return (
        f"[SYSTEM] DEEP DIVE: '{skill}' has enough baseline coverage for an advanced follow-up. "
        f"{form} Keep it anchored to '{skill}'. Primary deep-dive intent: {intent}. "
        f"Do NOT ask generic prompts like 'tell me more' or 'elaborate'. "
        f"The question must be harder than the previous one and clearly technical. "
        f"This is mandatory — ask the deep-dive question now, do not skip it."
    )


def _question_targets_expected_skill(response: str, expected_skill: str) -> bool:
    """Check whether the generated question still targets the intended skill."""
    if not expected_skill:
        return True
    question = _normalize_question_text(response)
    expected_tokens = [
        tok for tok in re.findall(r"[a-z0-9#+._-]+", expected_skill.lower())
        if len(tok) >= 3
    ]
    if not expected_tokens:
        return True
    return any(tok in question for tok in expected_tokens)


def _build_role_calibration_message(session) -> str:
    """Pre-generation hint so Linda calibrates the next question to role depth."""
    role_band = _infer_role_band(session.experience_level, session.position)
    uncovered = session.get_uncovered_skills_for_current_round() if hasattr(session, "get_uncovered_skills_for_current_round") else []
    target_skill = uncovered[0] if uncovered else ""

    if role_band == "architect":
        directive = (
            "Ask an architecture-level question. Make it system-wide, cross-service where relevant, "
            "and include trade-offs, scale, or design choices."
        )
    elif role_band == "senior":
        directive = (
            "Ask a senior-level question. Focus on design decisions, scalability, performance, "
            "maintainability, or why they chose a particular approach."
        )
    elif role_band == "mid":
        directive = (
            "Ask a mid-level practical implementation question. Focus on how they implemented, "
            "used, integrated, or handled this in a real project."
        )
    else:
        directive = (
            "Ask a junior-appropriate question. Focus on fundamentals, understanding, and basic usage."
        )

    skill_note = f" Target skill: {target_skill}." if target_skill else ""
    return f"[SYSTEM] ROLE CALIBRATION: {directive}{skill_note} Keep it natural, open-ended, and interviewer-like."


def _build_role_appropriate_fallback_question(session) -> str:
    """Generate a safe deterministic fallback question when LLM retries fail validation."""
    role_band = _infer_role_band(session.experience_level, session.position)
    current_round_skills: list[str] = []
    if session.current_round_index >= 0 and session.round_budgets:
        cur_round = session.round_budgets[session.current_round_index]
        current_round_skills = (cur_round.get("jd_skills") or []) + (cur_round.get("custom_skills") or [])
    uncovered = session.get_uncovered_skills_for_current_round()
    target_skill = uncovered[0] if uncovered else (current_round_skills[0] if current_round_skills else "this area")
    followup_skill = session.flexible_followup_skill or session.flexible_deepdive_skill
    target = followup_skill or target_skill

    if session.flexible_deepdive_skill:
        if role_band == "architect":
            return f"How would you design a scalable architecture around {target} across multiple services, and what trade-offs would you consider?"
        if role_band == "senior":
            return f"How did you design {target} in your system to handle scalability, performance, or reliability?"
        return f"Can you walk me through how you handled {target} in practice and what decisions mattered most?"

    if session.flexible_followup_skill:
        if role_band in ("senior", "architect"):
            return f"You mentioned {target}. How did you approach the design choices or trade-offs around it in that situation?"
        return f"You mentioned {target}. Can you walk me through how you actually implemented or used it in that situation?"

    if role_band == "architect":
        return f"How would you design a scalable architecture for {target} across multiple services, and what trade-offs would you consider?"
    if role_band == "senior":
        return f"How did you design {target} to handle scalability, performance, or maintainability in your system?"
    if role_band == "mid":
        return f"How did you implement {target} in your project, and what did that look like in practice?"
    return f"Can you explain what {target} is and where you have used it in a project?"


def _validate_flexible_question(response: str, session) -> list[str]:
    """Return validation failure reasons for a generated flexible-mode question."""
    failures: list[str] = []
    if not _flexible_question_is_valid(response, session):
        failures.append("relevance")

    asked_questions = [
        entry.get("question", "")
        for entry in session.question_history
        if entry.get("question")
    ]
    is_dup, dup_reason = _is_duplicate_question(response, asked_questions)
    if is_dup:
        failures.append(dup_reason)

    if not _has_conversational_tone(response):
        failures.append("tone")

    expected_skill = getattr(session, "flexible_adaptive_target_skill", "") or ""
    if expected_skill and not _question_targets_expected_skill(response, expected_skill):
        failures.append("expected_skill")

    if getattr(session, "flexible_deepdive_skill", ""):
        role_band = _infer_role_band(session.experience_level, session.position)
        if not _is_advanced_deep_dive_question(response, role_band):
            failures.append("deepdive_not_advanced")

    current_round_type = ""
    if session.current_round_index >= 0 and session.round_budgets:
        current_round_type = session.round_budgets[session.current_round_index].get("type", "")
    if current_round_type in ("must_have_skills", "nice_to_have_skills"):
        role_band = _infer_role_band(session.experience_level, session.position)
        if not _matches_role_depth(response, role_band):
            failures.append(f"role_depth_{role_band}")

    return failures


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
        return "implementation details and practical experience"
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


# Rule-based clarification pre-filter (unit-testable, no LLM call).
# Production flow supplements this with DeepInterviewAgent.detect_clarification_intent().
def _detect_clarification_flexible(text: str) -> tuple[str, bool]:
    """Detect if a candidate utterance is a clarification request.

    Args:
        text: Candidate utterance, already lowercased and stripped.

    Returns:
        (clarification_type, is_relevant) where clarification_type is one of:
            "question_repetition", "scope", "example", "permission",
            "irrelevant", or "" (not a clarification).
        is_relevant is False only for "irrelevant" type.
    """
    import re
    t = text

    # Long responses are almost certainly real answers, not clarifications
    if len(t.split()) > 40:
        return "", True

    # ── Irrelevant (candidate trying to skip/avoid the question) ──────────────
    if re.search(r'\bcan\s+i\s+skip\b', t):
        return "irrelevant", False
    if re.search(r'\bcan\s+i\s+pass\b', t):
        return "irrelevant", False
    if re.search(r'\bcome\s+back\s+to\s+this\b', t):
        return "irrelevant", False

    # ── Permission (BEFORE scope to prevent misclassification) ────────────────
    # Candidate asking whether they can draw on experience outside current context.
    _has_experience = bool(re.search(r'\bexperience\b', t))
    _has_cross_domain = bool(re.search(r'\b(another|a\s+different|other|related)\s+(domain|project|area|field)\b', t))
    if _has_experience and _has_cross_domain:
        return "permission", True
    if re.search(r'\bdraw\s+from\s+a?\s*related\b', t):
        return "permission", True
    if re.search(r'\bis\s+it\s+okay\s+if\s+i\b', t):
        return "permission", True
    if re.search(r'\bam\s+i\s+allowed\s+to\b', t):
        return "permission", True
    if re.search(r'\b(bring|use)\s+(my\s+)?experience\s+from\b', t):
        return "permission", True

    # ── Question Repetition ───────────────────────────────────────────────────
    if re.search(r'\brepeat\s+(the\s+)?question\b', t):
        return "question_repetition", True
    if re.search(r'\b(say|repeat)\s+(that|it)\s+again\b', t):
        return "question_repetition", True
    if re.search(r'\bnot\s+sure\s+what\s+you\b', t):
        return "question_repetition", True
    if re.search(r"\b(don'?t|do\s+not)\s+understand\b", t):
        return "question_repetition", True
    if re.search(r'\bwhat\s+do\s+you\s+mean\s+by\b', t):
        return "question_repetition", True

    # ── Example ───────────────────────────────────────────────────────────────
    if re.search(r'\bdo\s+you\s+want\s+(a\s+)?(real(-world)?\s+|specific\s+)?example\b', t):
        return "example", True
    if re.search(r'\bcan\s+i\s+give\s+(an?\s+)?example\b', t):
        return "example", True
    if re.search(r'\bshould\s+i\s+provide\s+(an?\s+)?example\b', t):
        return "example", True

    # ── Scope (after permission) ──────────────────────────────────────────────
    if re.search(r'\bshould\s+i\s+include\b', t):
        return "scope", True
    if re.search(r'\bcan\s+i\s+include\b', t):
        return "scope", True
    if re.search(r'\bwhich\s+aspect\b', t):
        return "scope", True
    if re.search(r'\bhow\s+much\s+detail\b', t):
        return "scope", True
    if re.search(r'\bshould\s+i\s+focus\s+on\b', t):
        return "scope", True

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


def _build_jd_token_set(session) -> frozenset:
    """Return a frozenset of normalised JD-specific tokens (skills + position words).

    Used to detect when Whisper echoes JD content into the transcript rather than
    transcribing what the candidate actually said.  Only tokens with 3+ characters
    are included; single-letter tokens and very common English words are excluded
    because they appear in normal speech and would trigger false positives.
    """
    _STOPWORDS = frozenset({
        "and", "the", "for", "with", "are", "can", "use", "you", "will",
        "have", "this", "that", "from", "more", "some", "any", "all",
        "not", "but", "how", "its", "our", "was", "has", "had", "been",
        "also", "into", "over", "such", "they", "their", "than", "then",
    })
    tokens: set = set()
    # Position title words
    if getattr(session, "position", None):
        for w in re.findall(r"[a-z][a-z0-9.#+_-]{2,}", session.position.lower()):
            if w not in _STOPWORDS:
                tokens.add(w)
    # JD skills
    for skill in (getattr(session, "jd_skills", None) or []):
        for w in re.findall(r"[a-z][a-z0-9.#+_-]{2,}", skill.lower()):
            if w not in _STOPWORDS:
                tokens.add(w)
    return frozenset(tokens)


# Words that almost always appear in genuine spoken answers, not in skill-list echoes.
_SPEECH_INDICATOR_TOKENS = frozenset({
    "have", "has", "had", "been", "was", "were", "used", "using",
    "worked", "working", "built", "wrote", "designed", "developed",
    "know", "knowing", "experience", "experienced",
    "about", "like", "think", "year", "years",
    "project", "team", "company", "during", "while",
    "when", "because", "which", "where",
})


def _is_jd_content_echo(transcript: str, jd_tokens: frozenset, asr_prompt: str) -> bool:
    """Return True if the transcript looks like a Whisper echo of JD / ASR-prompt content.

    Two independent checks:
    1. **Exact prompt substring** — transcript text is a verbatim contiguous substring
       of the ASR prompt (catches comma-separated skill lists regurgitated whole).
    2. **Token-set overlap** — ≥ 60 % of the transcript's significant tokens are JD
       terms AND the transcript contains none of the speech-indicator tokens that
       characterise genuine spoken answers.  This catches skill-list dumps that are
       not literal prompt copies but are clearly not real speech.

    Returns False (keep the transcript) when in doubt — false negatives are far less
    harmful than silently discarding a real candidate answer.
    """
    t = transcript.strip()
    if not t or len(t) < 5:
        return False

    t_lower = t.lower().rstrip(".,!? ")

    # Check 1: exact substring of the ASR prompt
    if len(t_lower) > 10 and t_lower in asr_prompt.lower():
        return True

    # Check 2: JD token-overlap (only meaningful when JD data is present)
    if not jd_tokens:
        return False

    sig_tokens = re.findall(r"[a-z][a-z0-9.#+_-]{2,}", t_lower)
    if len(sig_tokens) < 3:
        return False

    # If transcript contains speech indicators, it is real speech — keep it.
    if any(tok in _SPEECH_INDICATOR_TOKENS for tok in sig_tokens):
        return False

    jd_hits = sum(1 for tok in sig_tokens if tok in jd_tokens)
    overlap_ratio = jd_hits / len(sig_tokens)

    # 60 %+ overlap with no speech indicators → skill-list echo
    return overlap_ratio >= 0.60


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

        # AIU39: question skip quota — max 3 skips per session
        self._question_skip_handler = QuestionSkipHandler()

        # Guards for _save_interview_results lifecycle:
        # _save_results_started: set True when the function is entered
        # _save_results_completed: set True only after it writes to DB successfully
        # save_on_disconnect uses both to decide whether to run a full or partial save.
        self._save_results_started: bool = False
        self._save_results_completed: bool = False

        # Track background sentiment tasks so _save_interview_results can await
        # them before reading session.sentiment_results. Without this, a race
        # condition leaves the sentiment tab empty when the interview ends quickly.
        self._pending_sentiment_tasks: list[asyncio.Task] = []

        # Throttle incremental transcript saves to reduce DB row-lock contention
        # with concurrent proctor-event writes on the same ai_interview_sessions row.
        # Save at most once every N seconds; force=True bypasses the throttle
        # (used at interview end / round transitions where the save is critical).
        self._last_transcript_save_ts: float = 0.0
        self._TRANSCRIPT_SAVE_THROTTLE_SEC: float = 5.0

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

    def _is_english_only(self) -> bool:
        """Return True if only English variants are in the allowed languages list."""
        for lang in self.allowed_languages:
            base = lang.split("(")[0].strip()
            if base != "English":
                return False
        return True

    async def _is_english_llm(self, text: str) -> bool:
        """Use LLM to check if text is in English. Fast, accurate, handles code-switching.

        Returns True if the text is English (including technical terms, code snippets,
        and mixed English with tech jargon). Returns False for non-English languages
        (Tamil, Hindi, etc.) even if they contain borrowed English words.
        """
        if len(text.split()) < 3:
            return True  # Too short to judge

        try:
            response = await asyncio.wait_for(
                self.llm.client.chat.completions.create(
                    model="gpt-4o-mini",
                    messages=[{
                        "role": "user",
                        "content": (
                            "Is the following text written in English? "
                            "Technical terms, programming keywords (Python, AWS, API), "
                            "and code snippets count as English. "
                            "Transliterated non-English (e.g. Tamil/Hindi written in Latin script "
                            "like 'naan oru engineer') is NOT English.\n\n"
                            f"Text: \"{text}\"\n\n"
                            "Reply with ONLY 'yes' or 'no'."
                        ),
                    }],
                    max_tokens=3,
                    temperature=0,
                ),
                timeout=5.0,
            )
            answer = response.choices[0].message.content.strip().lower()
            is_english = answer.startswith("yes")
            if not is_english:
                print(f"[LangCheck-LLM] Not English: {text[:80]!r}")
            return is_english
        except Exception as e:
            # On error (timeout, API failure), allow the text through — don't block
            # the interview pipeline for a language check failure
            print(f"[LangCheck-LLM] Error, allowing text: {e}")
            return True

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

    async def _save_transcript_to_db(self, force: bool = False) -> None:
        """Save current conversation transcript to DB incrementally.

        Throttled to at most once every 5 seconds (unless force=True) to
        reduce row-level lock contention on ai_interview_sessions — concurrent
        proctor-event writes and interview-end saves otherwise compete for
        the same row and cause asyncpg.LockNotAvailableError under load.

        Call with force=True at critical points (round transition, interview
        end, disconnect) where the save must land regardless of throttle.
        """
        session = self.session
        if not session.interview_id or not session.tenant_id:
            return

        # Throttle non-critical saves
        if not force:
            now = time.time()
            if now - self._last_transcript_save_ts < self._TRANSCRIPT_SAVE_THROTTLE_SEC:
                return
            self._last_transcript_save_ts = now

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
                # Set a short lock timeout so we fail fast rather than block
                # the event loop when another writer holds the row lock.
                # Transcript save is retry-safe (content is idempotent).
                try:
                    await db.execute(sql_text("SET LOCAL lock_timeout = '2s'"))
                except Exception:
                    pass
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
                self._last_transcript_save_ts = time.time()

            logger.debug(f"[DB] Transcript saved: {len(transcript)} messages")

        except Exception as e:
            logger.warning(f"[DB] Failed to save transcript: {e}")

    async def _save_skill_coverage_to_db(self) -> None:
        """No-op — per-turn DB writes of skill_coverage_map removed.

        Coverage is now computed once at interview end in _save_interview_results()
        (batch model). The in-memory session.skill_coverage_map is still maintained
        for Linda's adaptive questioning via _emit_coverage_transitions().
        """
        return

    # ── Server-authoritative coverage-event emission ─────────────────────
    # Coverage transitions are still tracked in memory for Linda's adaptive
    # questioning. WS broadcasts + per-turn DB writes are removed — the final
    # coverage state is computed once at interview end in _save_interview_results()
    # using the accumulated session.evaluator_results + question_history.

    def _emit_coverage_transitions(
        self,
        pre_state: Dict[str, str],
        question_number: int,
    ) -> None:
        """Diff skill_coverage_map pre/post this turn and emit level events.

        Called just before the skill_coverage_update WS broadcast, after all
        mark_skill_covered() mutations for the turn have run. Emits one event
        per skill whose UI level transitioned to covered / medium / low during
        this turn. (qNum, skill, kind) dedupe prevents double-emit on retries.
        """
        _ORDER = {"not_started": 0, "skipped": 0, "low": 1, "medium": 2, "covered": 3}
        _UI_KIND = {"covered": "covered", "medium": "medium", "low": "low"}
        post = self.session.skill_coverage_map or {}
        for skill, new_level in post.items():
            kind = _UI_KIND.get(new_level)
            if not kind:
                continue
            old_level = pre_state.get(skill, "not_started")
            if _ORDER.get(new_level, 0) > _ORDER.get(old_level, 0):
                self.session.emit_coverage_event(
                    kind,
                    skill=skill,
                    q_num=question_number,
                )

    async def _flush_coverage_events(self) -> None:
        """No-op — per-turn WS broadcast + DB write of coverage_events removed.

        Coverage events are now built once at interview end from accumulated
        session.evaluator_results + question_history and stored in
        ai_evaluation.coverage_trail by _save_interview_results() (batch model).
        """
        return

    # ── Batch evaluation helpers (Phase 2) ─────────────────────────────
    # Called once at interview end inside _save_interview_results() to produce
    # the v2 ai_evaluation keys: coverage_trail, skill_score_cards, scoring_formula.
    # All pure data transforms — no LLM calls, no DB writes, no WS sends.

    @staticmethod
    def _build_coverage_trail(
        evaluator_results: list,
        question_history: list,
        skill_coverage_map: dict,
    ) -> dict:
        """Build per-skill state-transition trail from accumulated session data.

        Returns: {"Python": [{"state": "asked", "q_num": 3, "ts": "...", ...}, ...], ...}
        The trail tells the story of each skill: when it was first asked, what the
        initial score was, and how follow-ups changed the coverage level.

        Display labels: High, Medium, Low, Not Covered (not internal covered/medium/low).
        """
        _LEVEL_ORDER = {"Not Covered": 0, "Low": 1, "Medium": 2, "High": 3}
        _INTERNAL_TO_DISPLAY = {
            "covered": "High", "medium": "Medium", "low": "Low",
            "skipped": "Not Covered", "not_started": "Not Covered",
        }

        def _score_to_level(score) -> str:
            s = float(score) if isinstance(score, (int, float)) else 0.0
            if s >= 4:
                return "High"
            elif s >= 3:
                return "Medium"
            elif s >= 1:
                return "Low"
            return "Not Covered"

        # Index question_history by (question_number, topic) for fast lookup.
        qh_by_skill: dict = {}  # skill_lower → [qh_entry, ...]
        for qh in (question_history or []):
            topic = (qh.get("topic") or "").strip()
            if topic:
                qh_by_skill.setdefault(topic.lower(), []).append(qh)

        # Index evaluator_results by topic.
        er_by_skill: dict = {}  # skill_lower → [er_entry, ...]
        for er in (evaluator_results or []):
            topic = (er.get("topic") or "").strip()
            if topic:
                er_by_skill.setdefault(topic.lower(), []).append(er)

        trail: dict = {}
        for skill, final_level in (skill_coverage_map or {}).items():
            skill_lower = skill.lower()
            entries = []
            best_level_order = 0

            # Walk question_history for this skill (chronological).
            for qh in sorted(qh_by_skill.get(skill_lower, []), key=lambda x: x.get("question_number", 0)):
                q_num = qh.get("question_number", 0)
                ts = qh.get("timestamp", "")
                is_follow_up = qh.get("question_intent") in ("follow_up", "probe", "deep_dive")
                response_type = qh.get("response_type", "answered")

                # "asked" entry — skill entered the trail.
                entries.append({
                    "state": "asked",
                    "q_num": q_num,
                    "ts": ts,
                    "score": None,
                    "is_follow_up": is_follow_up,
                })

                # Find matching evaluator result for this question.
                er_match = next(
                    (er for er in er_by_skill.get(skill_lower, [])
                     if er.get("question_number") == q_num),
                    None,
                )
                if er_match:
                    _raw_s = er_match.get("score")
                    score = float(_raw_s) if isinstance(_raw_s, (int, float)) else 0.0
                    level = _score_to_level(score)
                    level_order = _LEVEL_ORDER.get(level, 0)
                    # Only record forward transitions (never downgrade).
                    if level_order > best_level_order:
                        best_level_order = level_order
                        entries.append({
                            "state": level,
                            "q_num": q_num,
                            "ts": ts,
                            "score": score,
                            "is_follow_up": is_follow_up,
                        })
                elif response_type in ("skipped", "timeout"):
                    entries.append({
                        "state": "Not Covered",
                        "q_num": q_num,
                        "ts": ts,
                        "score": None,
                        "is_follow_up": False,
                    })

            # If no question_history matched (rare edge case — skill was covered
            # via multi-skill text detection, not a direct question), record the
            # final level as a single-entry trail.
            display_final = _INTERNAL_TO_DISPLAY.get(final_level, "Not Covered")
            if not entries and display_final != "Not Covered":
                entries.append({
                    "state": display_final,
                    "q_num": 0,
                    "ts": "",
                    "score": None,
                    "is_follow_up": False,
                })

            trail[skill] = entries

        return trail

    @staticmethod
    def _build_skill_score_cards(
        evaluator_results: list,
        question_history: list,
        skill_coverage_map: dict,
        skill_priority_map: dict,
        skill_cluster_map: dict,
    ) -> list:
        """Build per-skill score cards with formula transparency.

        Returns: [{skill, cluster, priority, base_score, modifiers, final_score, final_pct, formula, questions}, ...]
        """
        # Aggregate best score per skill from evaluator_results.
        best_scores: dict = {}   # skill_lower → best score (0-10 flex, 1-5 timed)
        skill_questions: dict = {}  # skill_lower → [q_nums]
        for er in (evaluator_results or []):
            topic = (er.get("topic") or "").strip()
            if not topic:
                continue
            topic_lower = topic.lower()
            _raw_s = er.get("score")
            score = float(_raw_s) if isinstance(_raw_s, (int, float)) else 0.0
            if topic_lower not in best_scores or score > best_scores[topic_lower]:
                best_scores[topic_lower] = score
            q_num = er.get("question_number", 0)
            if q_num:
                skill_questions.setdefault(topic_lower, []).append(q_num)

        # Check question_history for modifiers.
        has_follow_up: dict = {}   # skill_lower → bool
        has_idk: dict = {}         # skill_lower → bool
        has_deep_dive: dict = {}   # skill_lower → bool
        for qh in (question_history or []):
            topic = (qh.get("topic") or "").strip().lower()
            if not topic:
                continue
            intent = qh.get("question_intent", "")
            rtype = qh.get("response_type", "")
            if intent in ("follow_up", "probe"):
                has_follow_up[topic] = True
            if intent == "deep_dive":
                has_deep_dive[topic] = True
            if rtype in ("skipped", "timeout"):
                has_idk[topic] = True

        cards = []
        for skill, final_level in (skill_coverage_map or {}).items():
            skill_lower = skill.lower()
            base = best_scores.get(skill_lower, 0.0)

            # Modifiers (applied to the 0-10 scale).
            follow_up_bonus = 0.5 if has_follow_up.get(skill_lower) and base >= 3 else 0.0
            depth_bonus = 1.0 if has_deep_dive.get(skill_lower) and base >= 4 else 0.0
            idk_penalty = -1.0 if has_idk.get(skill_lower) else 0.0

            final_score = max(0.0, min(10.0, base + follow_up_bonus + depth_bonus + idk_penalty))
            final_pct = round(final_score * 10, 1)

            # Build human-readable formula string.
            parts = [f"base({base})"]
            if follow_up_bonus:
                parts.append(f"follow_up(+{follow_up_bonus})")
            if depth_bonus:
                parts.append(f"depth(+{depth_bonus})")
            if idk_penalty:
                parts.append(f"idk({idk_penalty})")
            formula = " + ".join(parts) + f" = {final_score}/10 → {final_pct}%"

            _INTERNAL_TO_DISPLAY = {
                "covered": "High", "medium": "Medium", "low": "Low",
                "skipped": "Not Covered", "not_started": "Not Covered",
            }
            cards.append({
                "skill": skill,
                "cluster": skill_cluster_map.get(skill, ""),
                "priority": skill_priority_map.get(skill, "must_have"),
                "base_score": base,
                "modifiers": {
                    "follow_up_bonus": follow_up_bonus,
                    "depth_bonus": depth_bonus,
                    "idk_penalty": idk_penalty,
                },
                "final_score": round(final_score, 1),
                "final_pct": final_pct,
                "formula": formula,
                "questions": sorted(set(skill_questions.get(skill_lower, []))),
                "coverage_level": _INTERNAL_TO_DISPLAY.get(final_level, "Not Covered"),
            })

        # Sort: must_have first, then by final_score descending.
        _priority_order = {"must_have": 0, "nice_to_have": 1}
        cards.sort(key=lambda c: (_priority_order.get(c["priority"], 2), -c["final_score"]))
        return cards

    @staticmethod
    def _build_scoring_formula(
        section_scores: dict,
        cluster_insights: list,
        capability_score: float,
    ) -> dict:
        """Build the overall scoring formula with full transparency.

        Returns: {sections: [...], overall_score, recommendation, recommendation_band, formula_text}
        """
        WEIGHTS = {"mth": 60, "nth": 30, "hr": 10}
        WEIGHT_KEYS = {
            "must_have_skills": "mth",
            "mth": "mth",
            "nice_to_have_skills": "nth",
            "nth": "nth",
            "hr": "hr",
        }
        SECTION_NAMES = {
            "mth": "Must Have Skills",
            "nth": "Nice to Have Skills",
            "hr": "HR / Cultural",
        }
        BANDS = {"STRONG_YES": 80, "YES": 65, "MAYBE": 50, "NO": 0}

        sections = []
        total_contribution = 0.0

        for raw_key, section_data in (section_scores or {}).items():
            key = WEIGHT_KEYS.get(raw_key, raw_key)
            weight = WEIGHTS.get(key, 10)
            score = 0.0
            if isinstance(section_data, dict):
                _raw = section_data.get("score")
                score = float(_raw) if isinstance(_raw, (int, float)) else 0.0
            elif isinstance(section_data, (int, float)):
                score = float(section_data)

            # Normalize: if section_data uses 0-10 scale, convert to 0-100.
            if score <= 10:
                score = score * 10

            contribution = round(score * weight / 100, 1)
            total_contribution += contribution

            # Find clusters for this section from cluster_insights.
            section_clusters = []
            for ci in (cluster_insights or []):
                ci_cat = ci.get("category", "")
                if ci_cat == key or WEIGHT_KEYS.get(ci_cat) == key:
                    _bs = ci.get("band_score")
                    _bs = float(_bs) if isinstance(_bs, (int, float)) else 0.0
                    _ci_pri = ci.get("priority") or 3
                    _PRI_LABEL = {3: "High", 2: "Medium", 1: "Low"}
                    section_clusters.append({
                        "name": ci.get("cluster_name", ""),
                        "score": round(_bs * 10, 1) if _bs <= 10 else _bs,
                        "weight": ci.get("weight") or 0,
                        "priority": _ci_pri,
                        "priority_label": ci.get("priority_label") or _PRI_LABEL.get(_ci_pri, "Medium"),
                    })

            sections.append({
                "name": SECTION_NAMES.get(key, raw_key),
                "key": key,
                "score": round(score, 1),
                "weight": weight,
                "contribution": contribution,
                "clusters": section_clusters,
            })

        _cap = float(capability_score) if isinstance(capability_score, (int, float)) and capability_score else 0.0
        overall = round(total_contribution, 1) if total_contribution > 0 else round(_cap * 10, 1) if _cap > 0 else 0.0
        # Cap at 100.
        overall = min(100.0, overall)

        # Derive recommendation from overall score.
        recommendation = "NO"
        for band, threshold in sorted(BANDS.items(), key=lambda x: -x[1]):
            if overall >= threshold:
                recommendation = band
                break

        # Build formula text.
        formula_parts = [f"{s['name'][:3].upper()}({s['score']}) × {s['weight']}%" for s in sections]
        formula_text = " + ".join(formula_parts) + f" = {overall}/100"

        return {
            "sections": sections,
            "overall_score": overall,
            "recommendation": recommendation,
            "recommendation_band": {b: f">={t}" for b, t in BANDS.items()},
            "formula_text": formula_text,
        }

    @staticmethod
    def _build_question_groups(question_history: list) -> list:
        """Group follow-up questions under their parent main question.

        Returns: [
          {
            "q_num": 3, "skill": "Python", "round_type": "must_have_skills",
            "question": "Tell me about ...", "answer": "I use ...",
            "score": 4, "timestamp": "...", "response_type": "answered",
            "follow_ups": [
              {"q_num": 4, "question": "Can you elaborate ...", "answer": "...",
               "score": 3, "question_intent": "follow_up", ...},
            ]
          }, ...
        ]

        Grouping rule: a question is a follow-up if its question_intent is in
        (follow_up, probe, deep_dive) AND it shares the same topic as the
        preceding main question. Otherwise it starts a new group.
        """
        groups: list = []
        current_group: dict | None = None

        for qh in sorted(question_history or [], key=lambda x: x.get("question_number", 0)):
            intent = qh.get("question_intent", "explore")
            is_followup = intent in ("follow_up", "probe", "deep_dive")
            topic = (qh.get("topic") or "").strip().lower()

            # Attach as follow-up if: flagged as follow-up AND same topic as current group
            if is_followup and current_group and topic == (current_group.get("_topic_lower") or ""):
                current_group.setdefault("follow_ups", []).append({
                    "q_num": qh.get("question_number", 0),
                    "question": qh.get("question", ""),
                    "answer": qh.get("answer", ""),
                    "score": qh.get("score"),
                    "timestamp": qh.get("timestamp", ""),
                    "response_type": qh.get("response_type", ""),
                    "question_intent": intent,
                })
            else:
                # Start a new main-question group
                current_group = {
                    "q_num": qh.get("question_number", 0),
                    "skill": qh.get("topic", ""),
                    "round_type": qh.get("round_type", ""),
                    "question": qh.get("question", ""),
                    "answer": qh.get("answer", ""),
                    "score": qh.get("score"),
                    "timestamp": qh.get("timestamp", ""),
                    "response_type": qh.get("response_type", ""),
                    "follow_ups": [],
                    "_topic_lower": topic,  # internal, stripped before output
                }
                groups.append(current_group)

        # Strip internal keys
        for g in groups:
            g.pop("_topic_lower", None)

        return groups

    async def _save_long_answer_summary_to_db(self, summary_entry: dict) -> None:
        """Append a long answer summary entry into ai_evaluation['long_answer_summaries'] in DB.

        Called fire-and-forget after each long answer is processed in flexible mode.
        Each entry contains: question_number, question, batch_count, total_chars,
        summary, key_points, skills_covered, quality.
        """
        session = self.session
        if not session.interview_id or not session.tenant_id:
            return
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
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET ai_evaluation = jsonb_set("
                        "    COALESCE(ai_evaluation, '{}'::jsonb),"
                        "    '{long_answer_summaries}',"
                        "    COALESCE(ai_evaluation->'long_answer_summaries', '[]'::jsonb) || :entry::jsonb"
                        "), updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {
                        "entry": json.dumps(summary_entry),
                        "id": session.interview_id,
                    },
                )
                await db.commit()
            print(
                f"[FlexibleMode][LongAnswer] Summary saved to DB — "
                f"Q#{summary_entry.get('question_number')}, quality={summary_entry.get('quality')}"
            )
        except Exception as e:
            logger.warning(f"[DB] Failed to save long answer summary: {e}")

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
                _flex_old_coverage = self.session._get_skill_level(_flex_followup_skill)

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

            # Convert Pydantic model to dict for session storage (add question_number)
            if hasattr(result, 'model_dump'):
                result_dict = result.model_dump()
            elif isinstance(result, dict):
                result_dict = dict(result)
            else:
                return
            result_dict["question_number"] = question_number
            self.session.add_evaluator_result(result_dict)

            # Snapshot coverage state BEFORE any mark_skill_covered() calls in
            # this turn so _emit_coverage_transitions can diff post-state and
            # emit covered/medium/low events for newly-transitioned skills.
            _pre_skill_state = dict(self.session.skill_coverage_map or {})

            topic = result_dict.get("topic", "") or ""
            score = result_dict.get("score", 0) or 0
            _adaptive_action = result_dict.get("next_action", "move_next_skill") if isinstance(result_dict, dict) else "move_next_skill"
            _adaptive_depth = result_dict.get("next_depth", "same") if isinstance(result_dict, dict) else "same"
            _adaptive_target_skill = result_dict.get("target_skill", "") if isinstance(result_dict, dict) else ""
            _adaptive_target_cluster = result_dict.get("target_cluster", "") if isinstance(result_dict, dict) else ""

            # Fix: when evaluator returns empty topic, fall back to first uncovered skill
            # so coverage map is always updated even if LLM couldn't identify the topic.
            if not topic and _cur_round_type != "hr":
                _bg_uncovered = self.session.get_uncovered_skills_for_current_round()
                if _bg_uncovered:
                    topic = _bg_uncovered[0]
                    print(f"[BgEval] topic fallback → '{topic}' (evaluator returned empty)")
            if not _adaptive_target_skill and topic:
                _adaptive_target_skill = topic
            if (
                not _adaptive_target_cluster
                and self.session.current_round_index >= 0
                and self.session.round_budgets
            ):
                _adaptive_target_cluster = self.session.round_budgets[self.session.current_round_index].get(
                    "display_name", topic or ""
                )

            # Persist the latest adaptive instruction for the next-question generator.
            self.session.flexible_adaptive_target_skill = _adaptive_target_skill or ""
            self.session.flexible_adaptive_target_cluster = _adaptive_target_cluster or ""
            self.session.flexible_adaptive_next_action = _adaptive_action or "move_next_skill"
            self.session.flexible_adaptive_next_depth = _adaptive_depth or "same"

            # ── Step A (HR round): Update HR topic coverage from LLM score ──────
            # Both flexible and fixed mode use 1–5 scale: ≥2 = any mention, ≥4 = completed.
            # Only upgrades, never downgrades.
            if _cur_round_type == "hr":
                if topic and score >= 2:
                    hr_level = "completed" if score >= 4 else "partially_covered"
                    self.session.mark_hr_topic_covered(topic, hr_level)

            # ── Step A (skill rounds): Update skill coverage from evaluator ──────
            # Both flexible and fixed mode use 1–5 scale for skill coverage:
            #   1–2 = Low (mentioned but shallow understanding)
            #   3   = Medium (adequate knowledge)
            #   4–5 = Covered (thorough understanding)
            # Fixed mode additionally requires score >= 2 to update (score=1 = too weak).
            else:
                if self.session.is_flexible:
                    # Conversational evaluator uses a 0–10 score.
                    # Map it consistently:
                    #   1–4  = low / weak
                    #   5–7  = medium
                    #   8–10 = covered / high
                    if topic and score >= 1:
                        if score >= 8:
                            level = "covered"
                        elif score >= 5:
                            level = "medium"
                        else:
                            level = "low"
                        self.session.mark_skill_covered(topic, level=level)
                else:
                    _min_score = 2
                    if topic and score >= _min_score:
                        if score >= 4:
                            level = "covered"
                        elif score >= 3:
                            level = "medium"
                        else:
                            level = "low"
                        self.session.mark_skill_covered(topic, level=level)

            # ── Step A (multi-skill): LLM-scored additional skills + text fallback ──
            # When a question covers 2-3 skills at once, the LLM evaluator now returns
            # additional_skills with individual scores. Apply those first (authoritative),
            # then fall back to text-mention detection for any remaining un-scored skills.
            _additional_skills = result_dict.get("additional_skills") or []
            _additional_skill_names: set = set()
            if self.session.is_flexible and _additional_skills:
                for entry in _additional_skills:
                    skill_name = (entry.get("skill") or "").strip()
                    add_score = entry.get("score", 0.0) or 0.0
                    if not skill_name or skill_name.lower() == topic.lower():
                        continue  # skip empty / duplicate of primary topic
                    _additional_skill_names.add(skill_name.lower())
                    if add_score >= 1:
                        if add_score >= 8:
                            add_level = "covered"
                        elif add_score >= 5:
                            add_level = "medium"
                        else:
                            add_level = "low"
                        self.session.mark_skill_covered(skill_name, level=add_level)
                        print(f"[Coverage] Multi-skill (LLM-scored): {skill_name} → {add_level} (score={add_score})")

            # Text-based fallback: bump any remaining mentioned skills not already scored
            # above by the LLM. Flexible mode only — timed/fixed mode uses evaluator only.
            if self.session.is_flexible:
                mentioned_skills = self.session.detect_mentioned_skills(answer)
                for skill_name, current_level in mentioned_skills:
                    skill_lower = skill_name.lower()
                    if skill_lower == topic.lower():
                        continue  # already handled above with evaluator score
                    if skill_lower in _additional_skill_names:
                        continue  # already handled by LLM additional_skills above
                    # Text-match bump: upgrade by one level (never downgrade)
                    upgrade_map = {
                        "not_started": "low",
                        "low": "medium",
                        "medium": "covered",
                    }
                    if current_level in upgrade_map:
                        self.session.mark_skill_covered(skill_name, level=upgrade_map[current_level])
                        print(f"[Coverage] Multi-skill (text bump): {skill_name} → {upgrade_map[current_level]}")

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
                _flex_new_coverage = self.session._get_skill_level(_flex_followup_skill)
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
                # If the follow-up improved the skill to covered/high and the skill
                # has not yet had its one compulsory deep dive, force that next.
                if (
                    _flex_new_coverage == "covered"
                    and _flex_followup_skill
                    and _flex_followup_skill not in self.session._deep_dived_skills
                    and float(self.session.get_remaining_minutes()) >= 6
                ):
                    _dd_intent = _derive_deep_dive_intent(
                        _flex_followup_skill,
                        self.session.experience_level,
                        self.session.position,
                    )
                    _dd_role_band = _infer_role_band(
                        self.session.experience_level,
                        self.session.position,
                    )
                    self.session._deep_dived_skills.add(_flex_followup_skill)
                    self.session.flexible_deepdive_skill = _flex_followup_skill
                    self.session.flexible_deepdive_old_coverage = _flex_new_coverage
                    self.session.add_system_message(
                        _build_strict_deep_dive_message(
                            skill=_flex_followup_skill,
                            intent=_dd_intent,
                            role_band=_dd_role_band,
                        )
                    )
                    print(
                        f"[FlexibleMode][DeepDive] Forced after follow-up improvement — "
                        f"skill: {_flex_followup_skill}, coverage: {_flex_new_coverage}"
                    )

                # Clear follow-up tracking — this follow-up cycle is complete
                self.session.flexible_followup_skill = ""
                self.session.flexible_followup_type = ""
                self.session.flexible_followup_missing_aspects = ""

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
                _flex_deepdive_new_coverage = self.session._get_skill_level(_flex_deepdive_skill)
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
                # (alignment/is_complete/missing_aspects already extracted above for flexible mode)

                # Only apply to skill rounds (MHS / NHS), not HR
                _cur_idx = self.session.current_round_index
                _in_skill_round = (
                    _cur_idx >= 0
                    and self.session.round_budgets
                    and self.session.round_budgets[_cur_idx].get("type", "")
                    in ("must_have_skills", "nice_to_have_skills")
                )

                if _in_skill_round:
                    # EvaluatorResultFlexible attributes (alignment, is_complete, missing_aspects)
                    # result_dict is always a dict here (normalised above), regardless of Pydantic or plain dict
                    _alignment = result_dict.get("alignment", 5) if isinstance(result_dict, dict) else 5
                    _is_complete = result_dict.get("is_complete", True) if isinstance(result_dict, dict) else True
                    _missing_aspects = result_dict.get("missing_aspects", "") if isinstance(result_dict, dict) else ""

                    # No follow-up for high coverage: skip detection when skill is already
                    # well covered — there is nothing to probe and it would feel forced.
                    _current_topic_coverage = self.session._get_skill_level(topic)
                    _skip_followup = _current_topic_coverage == "covered"

                    # Max 3 follow-ups per main question in flexible mode.
                    # Exception: if the active skill is still at LOW coverage,
                    # keep probing that same skill until it reaches at least
                    # medium/covered, unless time/buffer logic suppresses it.
                    _followup_limit_reached = (
                        self.session.flexible_followup_count >= 3
                        and _current_topic_coverage != "low"
                    )

                    if _followup_limit_reached and not _skip_followup:
                        self.session.add_system_message(
                            build_flexible_followup_limit_message(topic)
                        )
                        print(f"[FlexibleMode][FollowUp] Limit reached (3) for topic: {topic} — injecting move-on message")
                    elif not _skip_followup and _alignment <= 2:
                        # Misaligned response — candidate answered off-topic
                        _q_hint = topic if topic else ""
                        self.session.add_system_message(
                            build_flexible_misaligned_message(topic, _q_hint)
                        )
                        self.session.flexible_followup_skill = topic
                        self.session.flexible_followup_type = "misaligned"
                        self.session.flexible_followup_count += 1
                        print(f"[FlexibleMode][Misaligned] Detected for topic: {topic} (alignment={_alignment}, followup_count={self.session.flexible_followup_count})")

                    elif not _skip_followup and not _is_complete and _current_topic_coverage in ("low", "medium"):
                        # Incomplete response — candidate gave a partial or shallow answer.
                        # Conversational mode uses normalized coverage states here,
                        # not raw score cutoffs, so 0–10 evaluator scores map
                        # consistently into low/medium/covered follow-up behavior.
                        self.session.add_system_message(
                            build_flexible_incomplete_message(topic, _missing_aspects)
                        )
                        self.session.flexible_followup_skill = topic
                        self.session.flexible_followup_type = "incomplete"
                        self.session.flexible_followup_missing_aspects = _missing_aspects or ""
                        self.session.flexible_followup_count += 1
                        print(
                            f"[FlexibleMode][Incomplete] Detected for topic: {topic} "
                            f"(coverage={_current_topic_coverage}, missing='{_missing_aspects[:60]}', followup_count={self.session.flexible_followup_count})"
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
                            _dd_coverage = self.session._get_skill_level(_dd_matched)
                            _dd_remaining = float(self.session.get_remaining_minutes())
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

                            # Low coverage → ask ONE targeted follow-up question.
                            # Guard: skip if Step A1b already injected a misaligned/incomplete hint
                            # for this same skill — one follow-up hint per turn is enough.
                            elif _dd_coverage == "low" and not self.session.flexible_followup_skill:
                                self.session.add_system_message(
                                    f"[SYSTEM] '{_dd_matched}' coverage is LOW — "
                                    f"the candidate's answer was shallow or brief. "
                                    f"Ask exactly ONE targeted follow-up question on this same skill before moving on. "
                                    f"Ask for a concrete project example, implementation detail, challenge handled, or decision made."
                                )
                                # Track as a follow-up so transition and adaptive logic fire correctly
                                self.session.flexible_followup_skill = _dd_matched
                                self.session.flexible_followup_type = "deeper"
                                self.session.flexible_followup_count += 1
                                print(f"[FlexibleMode][FollowUp] Low coverage → one follow-up: {_dd_matched} (followup_count={self.session.flexible_followup_count})")

                            # Strong/high coverage may receive ONE validation deep dive when time allows,
                            # but never repeated deep dives on the same skill.
                            # Guard: skip if Step A1b already injected a follow-up hint this turn —
                            # one decision per turn prevents Linda from receiving conflicting
                            # INCOMPLETE + DEEP DIVE instructions for the same skill simultaneously.
                            elif _dd_coverage == "covered" and not _dd_already_dived:
                                if _dd_remaining >= 6 and not self.session.flexible_followup_skill:
                                    _dd_intent = _derive_deep_dive_intent(
                                        _dd_matched,
                                        self.session.experience_level,
                                        self.session.position,
                                    )
                                    _dd_role_band = _infer_role_band(
                                        self.session.experience_level,
                                        self.session.position,
                                    )
                                    self.session._deep_dived_skills.add(_dd_matched)
                                    self.session.flexible_deepdive_skill = _dd_matched
                                    self.session.flexible_deepdive_old_coverage = _dd_coverage
                                    self.session.flexible_followup_count += 1
                                    if len((answer or "").strip()) >= 300:
                                        self.session.add_system_message(
                                            "[SYSTEM] The candidate already gave a long and sufficient answer. "
                                            "Before asking anything else, briefly say exactly: "
                                            "'Your response is good enough for the question, so let's move to the next question.' "
                                            "Then ask the required deep-dive question."
                                        )
                                    self.session.add_system_message(
                                        _build_strict_deep_dive_message(
                                            skill=_dd_matched,
                                            intent=_dd_intent,
                                            role_band=_dd_role_band,
                                        )
                                    )
                                    print(
                                        f"[FlexibleMode][DeepDive] Triggered validation dive — skill: {_dd_matched}, "
                                        f"intent: {_dd_intent}, coverage: {_dd_coverage}, "
                                        f"followup_count={self.session.flexible_followup_count}"
                                    )
                                else:
                                    self.session._deep_dived_skills.add(_dd_matched)
                                    print(
                                        f"[FlexibleMode][DeepDive] Skipped validation dive — insufficient time or conflicting follow-up: "
                                        f"{_dd_matched} ({_dd_remaining:.1f} min left)"
                                    )

                            elif _dd_coverage == "medium" and not _dd_already_dived and not self.session.flexible_followup_skill:
                                self.session.add_system_message(
                                    f"[SYSTEM] '{_dd_matched}' coverage is MEDIUM — "
                                    f"the candidate showed partial understanding. "
                                    f"Ask exactly ONE targeted follow-up question on this same skill to validate depth before moving on. "
                                    f"Focus on one concrete implementation detail, design decision, or real project example."
                                )
                                self.session.flexible_followup_skill = _dd_matched
                                self.session.flexible_followup_type = "deeper"
                                self.session.flexible_followup_count += 1
                                print(f"[FlexibleMode][FollowUp] Medium coverage → one follow-up: {_dd_matched} (followup_count={self.session.flexible_followup_count})")

                            # Task 20: Already dived → no repeated deep dive
                            elif _dd_already_dived:
                                print(f"[FlexibleMode][DeepDive] Skipped — already deep-dived: {_dd_matched}")

            # Long, clearly complete answers should get the explicit transition
            # phrase before Linda moves on. Only set this when the answer is
            # genuinely long, already covered, and no forced follow-up/deep-dive
            # action is pending for the same turn.
            if (
                self.session.is_flexible
                and topic
                and len((answer or "").strip()) >= 300
                and self.session._get_skill_level(topic) == "covered"
                and not self.session.flexible_followup_skill
                and not self.session.flexible_deepdive_skill
                and not self.session.closing_initiated
            ):
                self.session.flexible_long_answer_move_on_skill = topic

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
                seen_cross_cluster = set()
                for skill_name, _level in mentioned_skills:
                    if skill_name not in current_round_skills:
                        # It's from a different round — check if it still needs coverage
                        latest_level = self.session._get_skill_level(skill_name)
                        if latest_level in ("not_started", "low", "medium"):
                            cross_cluster_candidates.append((skill_name, latest_level))
                            seen_cross_cluster.add(skill_name)

                    # Related skills from connected clusters also count as cross-cluster signals.
                    for related_skill in self.session.get_related_cross_cluster_skills(
                        skill_name,
                        current_round_skills,
                    ):
                        if related_skill in seen_cross_cluster:
                            continue
                        latest_level = self.session._get_skill_level(related_skill)
                        cross_cluster_candidates.append((related_skill, latest_level))
                        seen_cross_cluster.add(related_skill)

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
                        for deferred_skill in deferred:
                            self.session.mark_deferred_nice_to_have_skill(
                                deferred_skill,
                                reason="mentioned_during_mhs_round",
                            )
                        print(f"[FlexibleMode] Deferred NHS cross-cluster skills (will cover in NHS round): {deferred}")
                elif cur_rnd.get("type") == "nice_to_have_skills":
                    # Once NHS begins, do not pull Linda back into Must-Have topics.
                    # The Must-Have gating already ensured MHS coverage was complete.
                    mhs_skill_set = set()
                    for b in self.session.round_budgets:
                        if b.get("type") == "must_have_skills":
                            mhs_skill_set.update(b.get("jd_skills") or [])
                            mhs_skill_set.update(b.get("custom_skills") or [])
                    before = len(cross_cluster_candidates)
                    cross_cluster_candidates = [
                        (s, l) for s, l in cross_cluster_candidates if s not in mhs_skill_set
                    ]
                    if before != len(cross_cluster_candidates):
                        print("[FlexibleMode] NHS active — suppressing Must-Have cross-cluster return prompts")

            # ── Step C: Optional conditional follow-up hint (Req 11) ─────────
            # Inject a soft [SYSTEM] suggestion if Linda hasn't already done a
            # follow-up this question, and there are cross-cluster skills worth exploring.
            # Flexible mode only — cross_cluster_candidates is always [] in fixed mode
            # (Step B is guarded), so this block naturally never fires for fixed mode.
            if (
                cross_cluster_candidates
                and not self.session.flexible_followup_skill
                and not self.session.follow_up_triggered_this_question
                and not self.session.closing_initiated
            ):
                # Pick the skill with lowest coverage (not_started > low > medium)
                priority_order = {"not_started": 0, "low": 1, "medium": 2}
                cross_cluster_candidates.sort(key=lambda x: priority_order.get(x[1], 3))
                best_skill, best_level = cross_cluster_candidates[0]

                if self.session.flexible_followup_count >= 3:
                    self.session.add_system_message(
                        build_flexible_followup_limit_message(best_skill)
                    )
                    print(f"[Coverage] Cross-cluster follow-up limit reached (3) for: {best_skill} — injecting move-on message")
                else:
                    hint_msg = build_cross_cluster_follow_up_message(best_skill, best_level)
                    self.session.add_system_message(hint_msg)
                    self.session.flexible_followup_count += 1
                    print(f"[Coverage] Cross-cluster follow-up hint injected for: {best_skill} (level={best_level}, followup_count={self.session.flexible_followup_count})")
                self.session.follow_up_triggered_this_question = True

            # ── Flexible mode: strict adaptive next-question orchestration ───────
            # Consolidates evaluator output into one explicit next-step instruction.
            # This gives Linda deterministic guidance on whether to deepen, simplify,
            # refocus, or move on, instead of relying on generic coverage hints alone.
            if (
                self.session.is_flexible
                and not self.session.closing_initiated
                and _cur_round_type in ("must_have_skills", "nice_to_have_skills")
            ):
                _role_band = _infer_role_band(
                    self.session.experience_level,
                    self.session.position,
                )
                _adaptive_action_final = self.session.flexible_adaptive_next_action or "move_next_skill"
                _adaptive_depth_final = self.session.flexible_adaptive_next_depth or "same"
                _adaptive_skill_final = (
                    self.session.flexible_adaptive_target_skill
                    or self.session.flexible_followup_skill
                    or self.session.flexible_deepdive_skill
                    or topic
                )
                _adaptive_cluster_final = (
                    self.session.flexible_adaptive_target_cluster
                    or (_cur_round.get("display_name", "") if _cur_round_type else "")
                )
                _adaptive_missing = result_dict.get("missing_aspects", "") if isinstance(result_dict, dict) else ""

                # Runtime overrides based on stronger local state.
                if self.session.flexible_deepdive_skill:
                    _adaptive_action_final = "deepen"
                    _adaptive_depth_final = "higher"
                    _adaptive_skill_final = self.session.flexible_deepdive_skill
                elif self.session.flexible_followup_skill:
                    _adaptive_skill_final = self.session.flexible_followup_skill
                    if self.session.flexible_followup_type == "misaligned":
                        _adaptive_action_final = "refocus"
                        _adaptive_depth_final = "same"
                    elif self.session.flexible_followup_type == "deeper":
                        # Low coverage detected — probe deeper into the skill
                        _adaptive_action_final = "deepen"
                        _adaptive_depth_final = "higher"
                    elif self.session.flexible_followup_type in ("incomplete",):
                        _adaptive_action_final = "continue_same_skill"
                        _adaptive_depth_final = "same"

                self.session.flexible_adaptive_target_skill = _adaptive_skill_final or ""
                self.session.flexible_adaptive_target_cluster = _adaptive_cluster_final or ""
                self.session.flexible_adaptive_next_action = _adaptive_action_final or "move_next_skill"
                self.session.flexible_adaptive_next_depth = _adaptive_depth_final or "same"

                self.session.add_system_message(
                    build_adaptive_next_question_message(
                        action=self.session.flexible_adaptive_next_action,
                        target_skill=self.session.flexible_adaptive_target_skill,
                        target_cluster=self.session.flexible_adaptive_target_cluster,
                        next_depth=self.session.flexible_adaptive_next_depth,
                        role_band=_role_band,
                        missing_aspects=_adaptive_missing,
                    )
                )

                if _cur_round_type == "must_have_skills":
                    _locked_nhs_skills = []
                    for _budget in (self.session.round_budgets or []):
                        if _budget.get("type") == "nice_to_have_skills":
                            _locked_nhs_skills.extend(
                                [
                                    _skill for _skill in ((_budget.get("jd_skills") or []) + (_budget.get("custom_skills") or []))
                                    if _skill
                                ]
                            )
                    if _locked_nhs_skills:
                        _seen_locked = []
                        for _skill in _locked_nhs_skills:
                            if _skill not in _seen_locked:
                                _seen_locked.append(_skill)
                        self.session.add_system_message(
                            "[SYSTEM] MUST-HAVE SECTION LOCK: Stay inside the Must-Have skills section. "
                            "Do NOT ask Nice-to-Have questions, even if the candidate mentions them, "
                            "until the active Must-Have skills are clearly covered. "
                            f"Blocked Nice-to-Have skills: {', '.join(_seen_locked[:12])}."
                        )

            # Update in-memory coverage transitions (feeds Linda's adaptive context).
            # WS broadcasts + per-turn DB writes removed — coverage is computed
            # once at interview end in _save_interview_results() (batch model).
            self._emit_coverage_transitions(_pre_skill_state, question_number)
            coverage = self.session.get_skill_coverage_for_ws()

            # Inject skill coverage context into Linda's conversation for skill rounds
            uncovered = self.session.get_uncovered_skills_for_current_round()
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                current = self.session.round_budgets[self.session.current_round_index]
                round_type = current.get("type", "")
                if round_type in ("must_have_skills", "nice_to_have_skills"):
                    q_remaining = max(0, current.get("planned_questions", 0) - self.session.round_question_count)
                    all_round_skills = (current.get("jd_skills") or []) + (current.get("custom_skills") or [])
                    nice_to_have = [s for s in all_round_skills if self.session.skill_priority_map.get(s) == "nice_to_have"]
                    # ── AC6: separate coverage buckets so low ≠ "do NOT revisit" ──
                    # covered_skills = medium + covered only (not low)
                    # low_covered_skills = low only → shown as "NEEDS FOLLOW-UP"
                    # Fixed/timed mode: coverage dict has no "low_covered" key → no change
                    _medium_plus = coverage.get("covered", []) + coverage.get("medium_covered", [])
                    _low_covered = coverage.get("low_covered", []) if self.session.is_flexible else []
                    _bg_forbidden: list = []
                    if self.session.timed_mode and round_type == "must_have_skills":
                        for _ob in self.session.round_budgets:
                            if _ob.get("type") == "nice_to_have_skills":
                                _bg_forbidden.extend(
                                    s for s in (_ob.get("jd_skills") or []) + (_ob.get("custom_skills") or [])
                                    if s not in _bg_forbidden
                                )
                    # Build per-skill best scores from evaluator results so the
                    # prompt can rank weakest-covered skills for deeper probing
                    # when all skills are already at medium+ coverage.
                    _skill_best: dict = {}
                    for _er in (self.session.evaluator_results or []):
                        _t = (_er.get("topic") or "").strip()
                        _s = _er.get("score")
                        if _t and isinstance(_s, (int, float)):
                            _t_lower = _t.lower()
                            if _t_lower not in _skill_best or _s > _skill_best[_t_lower]:
                                _skill_best[_t_lower] = _s
                    # Map back to original-case skill names for display
                    _skill_scores_for_prompt: dict = {}
                    for _sk in all_round_skills:
                        _sc = _skill_best.get(_sk.lower())
                        if _sc is not None:
                            _skill_scores_for_prompt[_sk] = _sc

                    coverage_msg = build_skill_coverage_injection(
                        round_name=current.get("display_name", round_type),
                        covered_skills=_medium_plus,
                        uncovered_skills=uncovered,
                        questions_remaining=q_remaining,
                        nice_to_have_skills=nice_to_have,
                        medium_covered_skills=coverage.get("medium_covered", []),
                        low_covered_skills=_low_covered,
                        forbidden_skills=_bg_forbidden[:10] or None,
                        skill_scores=_skill_scores_for_prompt or None,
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

    async def _run_sequential_evaluator_timed(
        self,
        question: str,
        answer: str,
        question_number: int,
        known_skills: list | None = None,
    ) -> TimedFollowUpDecision:
        """Sequential (awaited) evaluator for timed mode — runs BEFORE LLM generation.

        Unlike _run_background_evaluator (fire-and-forget), this method is awaited
        so that the follow-up decision is available in Linda's context when she
        generates her next response.

        Steps:
        1. Detect round type (skill vs HR)
        2. Call evaluate_turn or evaluate_turn_hr
        3. Update skill/HR coverage map
        4. Send WS skill_coverage_update
        5. Inject skill coverage context into conversation
        6. Build TimedFollowUpDecision and inject as [SYSTEM] message
        7. Return the decision (caller uses it for logging)

        Only called in timed mode. Flexible mode still uses _run_background_evaluator.
        """
        if not question.strip() or not answer.strip() or answer.strip() == "[skip]":
            return TimedFollowUpDecision(
                should_follow_up=False,
                focus_aspect="",
                reason="sufficient",
                remaining_seconds=self.session.get_followup_remaining_seconds(),
            )

        try:
            # ── Detect current round type ─────────────────────────────────────
            _cur_round_type = ""
            _hr_topics: list = []
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _cur_round = self.session.round_budgets[self.session.current_round_index]
                _cur_round_type = _cur_round.get("type", "")
                if _cur_round_type == "hr":
                    _hr_topics = _cur_round.get("topics") or []
            elif self.session.current_round_index < 0 and self.session.round_budgets:
                # Pre-first-response (Q1 greeting answer): round hasn't started yet
                # but we need the round type for correct evaluator selection.
                _cur_round_type = self.session.round_budgets[0].get("type", "")

            # ── Call appropriate evaluator ────────────────────────────────────
            if _cur_round_type == "hr":
                result: EvaluatorResult = await self.llm.evaluate_turn_hr(
                    question=question,
                    response=answer,
                    position=self.session.position,
                    experience_level=self.session.experience_level,
                    hr_topics=_hr_topics,
                )
            else:
                result: EvaluatorResult = await self.llm.evaluate_turn(
                    question=question,
                    response=answer,
                    position=self.session.position,
                    experience_level=self.session.experience_level,
                    known_skills=known_skills or [],
                )

            # ── Store result in session ───────────────────────────────────────
            if hasattr(result, 'model_dump'):
                result_dict = result.model_dump()
            elif isinstance(result, dict):
                result_dict = dict(result)
            else:
                return
            result_dict["question_number"] = question_number
            self.session.add_evaluator_result(result_dict)

            # Snapshot coverage state BEFORE any mark_skill_covered() calls in
            # this turn so _emit_coverage_transitions can diff and emit events.
            _pre_skill_state = dict(self.session.skill_coverage_map or {})

            topic = result_dict.get("topic", "") or ""
            score = result_dict.get("score", 0) or 0

            # ── Validate topic belongs to the current round ──────────────────
            # The evaluator LLM can return ANY skill name — including NHS skills
            # during the MHS round or HR topics during a technical round. When
            # this happens, the follow-up decision targets the wrong-round skill
            # and Linda asks an out-of-order question (e.g. HR question mid-MHS).
            # Fix: reject topics not in the current round's skill list and fall
            # back to the first uncovered skill for this round.
            if topic and _cur_round_type not in ("hr",) and known_skills:
                # Case-insensitive match: evaluator may return "python" vs "Python"
                _known_lower = {s.lower().strip(): s for s in known_skills}
                _topic_lower = topic.lower().strip()
                if _topic_lower not in _known_lower:
                    # Check substring match (evaluator returns "Python programming" vs skill "Python")
                    _matched = None
                    for _kl, _kv in _known_lower.items():
                        if _topic_lower in _kl or _kl in _topic_lower:
                            _matched = _kv
                            break
                    if _matched:
                        print(f"[TimedEval] topic fuzzy match: '{topic}' → '{_matched}'")
                        topic = _matched
                    else:
                        _timed_uncovered = self.session.get_uncovered_skills_for_current_round()
                        # When current_round_index is -1 (Q1), fallback to known_skills
                        _fallback = (
                            _timed_uncovered[0] if _timed_uncovered
                            else (known_skills[0] if known_skills else "")
                        )
                        print(
                            f"[TimedEval] topic '{topic}' not in current round skills "
                            f"({_cur_round_type}) — corrected to '{_fallback}'"
                        )
                        topic = _fallback

            # Fix: when evaluator returns empty topic, fall back to first uncovered skill
            if not topic and _cur_round_type != "hr":
                _timed_uncovered = self.session.get_uncovered_skills_for_current_round()
                if _timed_uncovered:
                    topic = _timed_uncovered[0]
                    print(f"[TimedEval] topic fallback → '{topic}' (evaluator returned empty)")
                elif known_skills:
                    topic = known_skills[0]
                    print(f"[TimedEval] topic fallback → '{topic}' (uncovered empty, using known_skills)")

            # ── Build follow-up decision FIRST (needed for coverage deferral below) ──
            remaining = self.session.get_followup_remaining_seconds()
            # already_had_followup: True when this answer is the FOLLOW-UP answer.
            # Can't use question_exchange_count > 1 alone because reset_exchange_count()
            # zeroes it on every end_turn BEFORE the pipeline runs. timed_slot_had_followup
            # survives end_turn and is only cleared on a new main question.
            already_had_followup = (
                self.session.question_exchange_count > 1
                or self.session.timed_slot_had_followup
            )
            _attempt_count = self.session.questions_per_skill.get(topic, 0) if topic else 0

            # Block follow-up if this is the LAST question of the current round.
            # Allowing a follow-up on the final round question causes a conflict:
            # check_round_milestones() fires simultaneously and the round transitions,
            # leaving Linda with contradictory instructions (MHS follow-up + NHS transition).
            # Permanent fix: never follow up on the question that triggers a round boundary.
            _is_last_round_q = False
            if (self.session.timed_mode
                    and self.session.current_round_index >= 0
                    and self.session.round_budgets):
                _cur_b = self.session.round_budgets[self.session.current_round_index]
                _planned = _cur_b.get("planned_questions", 0)
                _is_last_round_q = _planned > 0 and self.session.round_question_count >= _planned

            # No follow-up if: already had one, no time, HR round, or last round question
            if already_had_followup or remaining <= 30 or _cur_round_type == "hr" or _is_last_round_q:
                decision = TimedFollowUpDecision(
                    should_follow_up=False,
                    focus_aspect="",
                    reason="no_time" if remaining <= 30 else "sufficient",
                    remaining_seconds=remaining,
                )
            elif score <= 2:
                decision = TimedFollowUpDecision(
                    should_follow_up=True,
                    focus_aspect=topic,
                    reason="weak_answer",
                    remaining_seconds=remaining,
                )
            elif score == 3:
                decision = TimedFollowUpDecision(
                    should_follow_up=True,
                    focus_aspect=topic,
                    reason="incomplete",
                    remaining_seconds=remaining,
                )
            else:
                decision = TimedFollowUpDecision(
                    should_follow_up=False,
                    focus_aspect="",
                    reason="sufficient",
                    remaining_seconds=remaining,
                )

            # ── Current round info for debug logs ────────────────────────────
            _round_name = ""
            _mth_complete = all(
                self.session._get_skill_level(s) in ("covered", "medium", "low")
                for b in (self.session.round_budgets or []) if b.get("type") == "must_have_skills"
                for s in (b.get("jd_skills") or []) + (b.get("custom_skills") or [])
            ) if self.session.round_budgets else False
            _nth_complete = all(
                self.session._get_skill_level(s) in ("covered", "medium", "low")
                for b in (self.session.round_budgets or []) if b.get("type") == "nice_to_have_skills"
                for s in (b.get("jd_skills") or []) + (b.get("custom_skills") or [])
            ) if self.session.round_budgets else False
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _round_name = self.session.round_budgets[self.session.current_round_index].get("display_name", _cur_round_type)
            _total_skills = len(self.session.skill_coverage_map) if self.session.skill_coverage_map else 1
            _covered_count = sum(
                1 for lvl in (self.session.skill_coverage_map or {}).values()
                if lvl in ("covered", "medium", "low")
            )
            _coverage_pct = round(_covered_count / _total_skills * 100) if _total_skills else 0

            print(
                f"[Coverage] Q#{question_number} skill='{topic}' score={score} "
                f"attempts={_attempt_count + 1} follow_up={decision.should_follow_up} "
                f"remaining={remaining}s round='{_round_name}' coverage={_coverage_pct}%"
            )
            print(f"[Coverage] MTH_complete={_mth_complete} NTH_complete={_nth_complete}")

            # ── Update coverage maps ──────────────────────────────────────────
            # RULE: Do NOT mark skill LOW on first weak answer — wait for 2nd attempt.
            # - Score 1: never update (too weak, no credit)
            # - Score 2 (low): only mark if this is 2nd+ attempt (_attempt_count >= 1)
            #   OR if no follow-up is possible (no time / already had one)
            # - Score 3 (medium): always mark (partial credit is confirmed)
            # - Score 4-5 (covered): always mark
            if _cur_round_type == "hr":
                # HR: any answer (score >= 1) marks the topic, so the panel never stays
                # stuck at "Not Asked" when questions were actually asked.
                if topic and score >= 1:
                    hr_level = "completed" if score >= 4 else "partially_covered"
                    self.session.mark_hr_topic_covered(topic, hr_level)
                    print(f"[Coverage] HR topic='{topic}' → {hr_level} (score={score})")
            else:
                if topic and score >= 2:
                    if score >= 4:
                        level = "covered"
                    elif score >= 3:
                        level = "medium"
                    else:
                        level = "low"  # score == 2

                    # Defer "low" until 2nd attempt so a follow-up can redeem the skill
                    if level == "low" and decision.should_follow_up:
                        print(
                            f"[Coverage] Deferred LOW for '{topic}' (attempt {_attempt_count + 1}, "
                            f"follow-up pending) — keeping current coverage until follow-up answered"
                        )
                    else:
                        self.session.mark_skill_covered(topic, level=level)
                        print(f"[Coverage] skill='{topic}' attempts={_attempt_count + 1} status={level} round='{_round_name}'")

            # ── Multi-skill: evaluator additional_skills (LLM-scored) ────────────
            # When the evaluator detects the candidate addressed multiple skills
            # in one answer, map coverage for each additional skill using the
            # LLM-assigned score (same 1-5 scale as primary topic).
            # This is more reliable than text-match because the LLM understands
            # whether the candidate genuinely demonstrated the skill.
            _additional = result_dict.get("additional_skills") or []
            if _cur_round_type != "hr" and _additional and known_skills:
                _known_lower_set = {s.lower().strip() for s in known_skills}
                for _add in _additional:
                    _add_skill = (_add.get("skill") or "").strip()
                    _add_score = _add.get("score", 0) or 0
                    if not _add_skill or _add_skill.lower() == topic.lower():
                        continue
                    # Validate additional skill is in current round
                    if _add_skill.lower().strip() not in _known_lower_set:
                        # Fuzzy: check substring
                        _add_matched = None
                        for _ks in known_skills:
                            if _add_skill.lower() in _ks.lower() or _ks.lower() in _add_skill.lower():
                                _add_matched = _ks
                                break
                        if not _add_matched:
                            continue
                        _add_skill = _add_matched
                    if _add_score >= 4:
                        _add_level = "covered"
                    elif _add_score >= 3:
                        _add_level = "medium"
                    elif _add_score >= 2:
                        _add_level = "low"
                    else:
                        continue  # score 1: no credit
                    self.session.mark_skill_covered(_add_skill, level=_add_level)
                    print(f"[Coverage] Timed multi-skill (evaluator): '{_add_skill}' → {_add_level} (score={_add_score})")

            # ── Multi-skill: text-match fallback for timed mode ──────────────────
            # When Linda's question covers 2-3 skills at once and the candidate
            # addresses more than just the primary topic, detect and credit them.
            # Uses the same text-mention heuristic as flexible mode (conservative:
            # one-level upgrade only — never jumps straight to "covered").
            # Only runs for skill rounds (not HR) to avoid crediting topic names
            # that appear in behavioural answers by coincidence.
            if _cur_round_type != "hr" and answer:
                _timed_mentioned = self.session.detect_mentioned_skills(answer)
                for _ms_name, _ms_current in _timed_mentioned:
                    if _ms_name.lower() == topic.lower():
                        continue  # primary skill already handled above
                    _ms_upgrade = {"not_started": "low", "low": "medium"}
                    if _ms_current in _ms_upgrade:
                        self.session.mark_skill_covered(_ms_name, level=_ms_upgrade[_ms_current])
                        print(f"[Coverage] Timed multi-skill (text): '{_ms_name}' → {_ms_upgrade[_ms_current]}")

            # Per-skill attempt counter — used for budget enforcement and deferral logic above
            if topic and _cur_round_type != "hr" and not self.session.closing_initiated:
                _count = _attempt_count + 1
                self.session.questions_per_skill[topic] = _count
                if _count >= 2:
                    _next = [s for s in self.session.get_uncovered_skills_for_current_round() if s != topic]
                    if _next:
                        self.session.add_system_message(
                            f"[SYSTEM] SKILL BUDGET: You have asked {_count} question(s) on '{topic}'. "
                            f"Do NOT ask about '{topic}' again. "
                            f"Your NEXT question MUST be about '{_next[0]}' — ask it immediately."
                        )
                        print(f"[PerSkillBudget] '{topic}' × {_count} → next: '{_next[0]}'")

            # Update in-memory coverage transitions (timed mode).
            # WS broadcasts + per-turn DB writes removed (batch model).
            self._emit_coverage_transitions(_pre_skill_state, question_number)
            coverage = self.session.get_skill_coverage_for_ws()

            # Inject skill coverage context for skill rounds
            uncovered = self.session.get_uncovered_skills_for_current_round()
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                current = self.session.round_budgets[self.session.current_round_index]
                round_type = current.get("type", "")
                if round_type in ("must_have_skills", "nice_to_have_skills"):
                    q_remaining = max(0, current.get("planned_questions", 0) - self.session.round_question_count)
                    all_round_skills = (current.get("jd_skills") or []) + (current.get("custom_skills") or [])
                    nice_to_have = [s for s in all_round_skills if self.session.skill_priority_map.get(s) == "nice_to_have"]
                    _medium_plus = coverage.get("covered", []) + coverage.get("medium_covered", [])
                    # In timed mode, include skipped/low skills as "low_covered" ONLY
                    # when uncovered is empty (all skills touched at least once).
                    # This avoids the conflicting "MUST COVER X" + "NEEDS FOLLOW-UP Y"
                    # message that causes Linda to re-ask the same skill instead of
                    # moving to fresh uncovered skills.
                    # When uncovered IS empty and budget remains, passing skipped/low
                    # skills tells Linda to probe them from a different angle rather
                    # than drifting to the next round's topics.
                    _skipped_low = [
                        s for s in all_round_skills
                        if self.session._get_skill_level(s) in ("skipped", "low")
                        and s not in uncovered
                    ] if self.session.timed_mode else []
                    _low_for_injection = _skipped_low if (self.session.timed_mode and not uncovered) else []
                    # Collect skills from OTHER rounds so we can name them as forbidden.
                    # This prevents Linda from drifting to NHS topics during MHS, or asking
                    # HR questions during NHS. Only meaningful in timed mode where sections
                    # are strict. We cap at 10 to keep the message concise.
                    _forbidden_skills: list = []
                    if self.session.timed_mode and round_type == "must_have_skills":
                        for _ob in self.session.round_budgets:
                            if _ob.get("type") == "nice_to_have_skills":
                                _forbidden_skills.extend(
                                    s for s in (_ob.get("jd_skills") or []) + (_ob.get("custom_skills") or [])
                                    if s not in _forbidden_skills
                                )
                    # Build per-skill best scores for weakest-covered probing
                    _skill_best_timed: dict = {}
                    for _er in (self.session.evaluator_results or []):
                        _t = (_er.get("topic") or "").strip()
                        _s = _er.get("score")
                        if _t and isinstance(_s, (int, float)):
                            _t_lower = _t.lower()
                            if _t_lower not in _skill_best_timed or _s > _skill_best_timed[_t_lower]:
                                _skill_best_timed[_t_lower] = _s
                    _skill_scores_timed: dict = {}
                    for _sk in all_round_skills:
                        _sc = _skill_best_timed.get(_sk.lower())
                        if _sc is not None:
                            _skill_scores_timed[_sk] = _sc

                    coverage_msg = build_skill_coverage_injection(
                        round_name=current.get("display_name", round_type),
                        covered_skills=_medium_plus,
                        uncovered_skills=uncovered,
                        questions_remaining=q_remaining,
                        nice_to_have_skills=nice_to_have,
                        medium_covered_skills=coverage.get("medium_covered", []),
                        low_covered_skills=_low_for_injection if self.session.timed_mode else coverage.get("low_covered", []),
                        forbidden_skills=_forbidden_skills[:10] or None,
                        skill_scores=_skill_scores_timed or None,
                    )
                    self.session.add_system_message(coverage_msg)

            # ── Inject [SYSTEM FOLLOW-UP DECISION] into conversation ──────────
            if decision.should_follow_up:
                followup_msg = (
                    f"[SYSTEM FOLLOW-UP DECISION] Score: {score}/5 (reason: {decision.reason}). "
                    f"Skill assessed: '{topic}'. Remaining slot time: {remaining}s. "
                    f"Ask EXACTLY ONE brief follow-up targeting '{decision.focus_aspect}'. "
                    f"Keep it under 1 sentence. After the candidate answers, move directly "
                    f"to your next main question — no further follow-ups on this topic."
                )
            else:
                if decision.reason == 'no_time':
                    followup_msg = (
                        f"[SYSTEM FOLLOW-UP DECISION] Score: {score}/5 (reason: {decision.reason}). "
                        f"No time for a follow-up. Acknowledge their answer warmly in 1 sentence "
                        f"(react to something specific they said — use their words, show you listened), "
                        f"then immediately ask your next main question."
                    )
                else:
                    followup_msg = (
                        f"[SYSTEM FOLLOW-UP DECISION] Score: {score}/5 (reason: {decision.reason}). "
                        f"Answer is sufficient. Acknowledge their answer warmly and naturally "
                        f"(1-2 sentences — react to what they said, reference specific points, "
                        f"show genuine interest), then ask your next planned question."
                    )
            self.session.add_system_message(followup_msg)

            # Flag: Linda's NEXT message is a follow-up — do NOT increment question_count.
            # Cleared in add_assistant_message() after Linda speaks the follow-up.
            if decision.should_follow_up:
                self.session.timed_followup_pending = True
                # end_turn resets question_exchange_count to 0 before the pipeline runs.
                # Restore it to 1 (main question was already asked) so that after
                # on_speaking_done fires increment_exchange_count() → 2, the
                # _start_question_timer follow-up branch (> 1) fires correctly
                # and does NOT restart the 2-min timer from scratch.
                self.session.question_exchange_count = 1
                # Slot-level flag: survives reset_exchange_count() on the follow-up answer
                # so the NEXT evaluator run knows this slot already had one follow-up and
                # won't trigger a second follow-up (infinite loop prevention).
                self.session.timed_slot_had_followup = True

            print(
                f"[TimedEval] Q#{question_number} topic='{topic}' score={score} "
                f"follow_up={decision.should_follow_up} reason={decision.reason} remaining={remaining}s"
            )
            return decision

        except Exception as e:
            logger.warning(f"[TimedEval] Sequential evaluator error: {e}")
            # On error: safe default — no follow-up, move on
            return TimedFollowUpDecision(
                should_follow_up=False,
                focus_aspect="",
                reason="sufficient",
                remaining_seconds=self.session.get_followup_remaining_seconds(),
            )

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
          - Detects intent: answer / clarification (via LLM batch analysis intent field)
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
            # Rule-based: detect question-to-interviewer only; clarification detection
            # is LLM-based and applied in the merge phase below.
            clarif_type: str | None = None  # set by LLM merge phase, not rule-based
            _is_question_to_interviewer = _detect_off_topic_question_to_interviewer(batch_text.lower())
            if _is_question_to_interviewer:
                intent = "question"
            else:
                intent = "answer"

            # Off-topic: no skill mentions in this batch (and not a known intent)
            if not mentioned and intent == "answer":
                off_topic_batch_count += 1
            else:
                off_topic_batch_count = 0

            batch_results.append({
                "batch_num": batch_num,
                "char_count": len(batch_text),
                "skills_detected": batch_skill_updates,
                "intent": intent,
                "clarification_type": "",  # updated by LLM merge phase if detected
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

            # Track batches where LLM detected "question" or "clarification" intent
            if _llm_intent in ("question", "clarification") and batch_results[_b_idx]["intent"] == "answer":
                batch_results[_b_idx]["intent"] = _llm_intent
                if _llm_intent == "question":
                    _llm_question_batches.append(_b_num)
                elif _llm_intent == "clarification":
                    # Record clarification_type in batch result and capture first occurrence
                    batch_results[_b_idx]["clarification_type"] = "question_clarification"
                    if clarification_in_batch is None:
                        clarification_in_batch = (_b_num, "question_clarification")
                print(f"[FlexibleMode][LongAnswer] LLM detected '{_llm_intent}' intent in batch {_b_num}")

        # Store batch results for analytics
        self.session.flexible_long_answer_batch_results = batch_results

        # ── Summarize full answer via LLM and persist to DB (fire-and-forget) ──
        # Runs concurrently — does not block the [SYSTEM] hint injection below.
        async def _summarize_and_save() -> None:
            try:
                llm_summary = await self.llm.summarize_long_answer_batches(
                    full_answer=transcript,
                    question=prev_question,
                    batch_results=batch_results,
                    known_skills=known_skills,
                )
                summary_entry = {
                    "question_number": self.session.question_count,
                    "question": prev_question,
                    "batch_count": len(batches),
                    "total_chars": len(transcript),
                    **llm_summary,
                }
                await self._save_long_answer_summary_to_db(summary_entry)
            except Exception as _e:
                logger.warning(f"[FlexibleMode][LongAnswer] Summary LLM/save error: {_e}")

        asyncio.create_task(_summarize_and_save())

        # ── Inject [SYSTEM] decision messages for Linda ───────────────────────

        # 1. Mid-answer clarification detected → clarification hint takes priority
        if clarification_in_batch:
            _cb_num, _cb_type = clarification_in_batch
            _cb_remaining = float(self.session.get_remaining_minutes())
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

        # 2. Off-topic suspicion is informational only — do not force Linda to
        # move on based on heuristic batch misses while the candidate is still
        # building a long answer.
        if off_topic_batch_count >= 3 and not clarification_in_batch:
            self.session.add_system_message(
                f"[SYSTEM] LONG ANSWER — OFF-TOPIC: The last {off_topic_batch_count} "
                f"segments of the candidate's answer did not address any assessed skills. "
                f"Once the candidate finishes, acknowledge briefly and gently redirect "
                f"to the core topic if needed. Do NOT cut them off mid-sentence."
            )
            print(
                f"[FlexibleMode][LongAnswer] Off-topic warning: "
                f"{off_topic_batch_count} consecutive segments with no skill mentions"
            )

        # 3. AC4: Mid-answer question-to-interviewer detected (LLM-confirmed) ─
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

        # 4. Coverage summary — inject informational context only. The evaluator
        # decides whether to deepen, simplify, or move on after the full answer.
        covered_in_answer = [
            s for s, lv in batch_skills_accumulated.items() if lv in ("medium", "covered")
        ]
        primary_skill_level = (
            self.session._get_skill_level(primary_skill)
            if primary_skill else "not_started"
        )
        if (
            primary_skill
            and primary_skill_level == "covered"
            and not clarification_in_batch
            and not _llm_question_batches
        ):
            self.session.flexible_long_answer_move_on_skill = primary_skill
            self.session.add_system_message(
                build_long_answer_early_completion_message(
                    skill=primary_skill,
                    batch_num=len(batches),
                    total_batches=len(batches),
                )
            )
        if covered_in_answer:
            self.session.add_system_message(
                build_long_answer_coverage_summary(
                    covered_skills=covered_in_answer,
                    batch_count=len(batches),
                    total_chars=len(transcript),
                )
            )

        return True

    async def handle_live_transcript_batch_flexible(
        self,
        batch_text: str,
        trigger: str,
        batch_index: int,
    ) -> Dict[str, Any]:
        """Process one live transcript batch while the candidate is still speaking.

        This is the true incremental path for flexible/conversational mode.
        Each batch is analyzed as soon as the frontend flushes it, without
        waiting for the full answer to finish.
        """
        text = (batch_text or "").strip()
        if not self.session.is_flexible or not text or self.session.closing_initiated:
            return {"action": "continue", "reason": "ignored"}

        known_skills: list[str] = list(dict.fromkeys(
            self.session.get_uncovered_skills_for_current_round()
            + self.session.get_covered_skills_for_current_round()
        )) if self.session.round_budgets else list(dict.fromkeys(
            list(self.session.skill_coverage_map.keys()) if self.session.skill_coverage_map else []
        ))
        prev_question = self.session.current_question or ""
        if not prev_question.strip():
            return {"action": "continue", "reason": "no_current_question"}

        if not self.session.flexible_live_answer_primary_skill:
            self.session.flexible_live_answer_primary_skill = next(
                (s for s in (known_skills or []) if self.session._skills_topic_match(s, prev_question)),
                ""
            )

        self.session.flexible_live_answer_batch_index = max(
            self.session.flexible_live_answer_batch_index,
            int(batch_index or 0),
        )
        self.session.flexible_live_answer_text = (
            (self.session.flexible_live_answer_text + " " + text).strip()
            if self.session.flexible_live_answer_text else text
        )
        self.session.flexible_live_answer_total_chars = len(self.session.flexible_live_answer_text)

        # Live-batch intervention is only for genuine long answers. Short and
        # medium responses should be allowed to finish naturally and be handled
        # by the normal end-turn evaluator so Linda does not interrupt them.
        if self.session.flexible_live_answer_total_chars < 300:
            self.session.flexible_live_answer_decision = "continue"
            self.session.flexible_live_answer_reason = "below_long_answer_threshold"
            return {
                "type": "long_answer_batch_processed",
                "action": "continue",
                "reason": "below_long_answer_threshold",
                "batch_num": self.session.flexible_live_answer_batch_index,
                "trigger": trigger,
                "batch_char_count": len(text),
                "total_chars": self.session.flexible_live_answer_total_chars,
                "intent": "answer",
                "covered_skills": [],
                "primary_skill": self.session.flexible_live_answer_primary_skill,
                "primary_skill_coverage": self.session._get_skill_level(self.session.flexible_live_answer_primary_skill)
                if self.session.flexible_live_answer_primary_skill else "not_started",
            }

        mentioned = self.session.detect_mentioned_skills(text)
        batch_skill_updates: dict[str, str] = {}
        order = {"not_started": 0, "low": 1, "medium": 2, "covered": 3}

        for skill_name, current_level in mentioned:
            bump_map = {"not_started": "low", "low": "medium"}
            new_level = bump_map.get(current_level, current_level)
            if order.get(new_level, 0) > order.get(
                self.session.flexible_live_answer_skill_accumulated.get(skill_name, "not_started"), 0
            ):
                self.session.flexible_live_answer_skill_accumulated[skill_name] = new_level
                batch_skill_updates[skill_name] = new_level
            self.session.mark_skill_covered(skill_name, level=new_level)

        llm_result: dict[str, Any] = {}
        try:
            llm_result = await self.llm.analyze_batch_flexible(
                batch_text=text,
                question=prev_question,
                known_skills=known_skills,
                position=self.session.position,
            )
        except Exception as e:
            logger.warning(f"[FlexibleMode][LiveBatch] LLM batch analysis failed: {e}")

        llm_intent = (llm_result.get("intent") or "answer").strip().lower()
        llm_skills = llm_result.get("skills") or []
        for skill_candidate in llm_skills:
            matched = next(
                (s for s in (known_skills or []) if self.session._skills_topic_match(s, skill_candidate)),
                None,
            )
            if not matched:
                continue
            current = self.session.skill_coverage_map.get(matched, "not_started")
            new_level = {"not_started": "low", "low": "medium"}.get(current, current)
            if order.get(new_level, 0) > order.get(
                self.session.flexible_live_answer_skill_accumulated.get(matched, "not_started"), 0
            ):
                self.session.flexible_live_answer_skill_accumulated[matched] = new_level
                batch_skill_updates[matched] = new_level
            self.session.mark_skill_covered(matched, level=new_level)

        if not batch_skill_updates and llm_intent in ("answer", "off_topic"):
            self.session.flexible_live_answer_off_topic_streak += 1
        else:
            self.session.flexible_live_answer_off_topic_streak = 0

        clarification_type = ""
        if llm_intent == "clarification":
            clarification_type = "question_clarification"
            self.session.flexible_live_answer_has_clarification = True
        elif llm_intent == "question":
            self.session.flexible_live_answer_has_question_to_interviewer = True

        batch_entry = {
            "batch_num": self.session.flexible_live_answer_batch_index,
            "char_count": len(text),
            "skills_detected": batch_skill_updates,
            "intent": llm_intent if llm_intent in ("answer", "question", "clarification", "off_topic") else "answer",
            "clarification_type": clarification_type,
            "off_topic": not bool(batch_skill_updates) and llm_intent in ("answer", "off_topic"),
            "trigger": trigger,
            "live": True,
        }
        self.session.flexible_live_answer_batches.append(batch_entry)
        self.session.flexible_long_answer_batch_results = list(self.session.flexible_live_answer_batches)

        action = "continue"
        reason = "awaiting_more_detail"
        primary_skill = self.session.flexible_live_answer_primary_skill
        primary_coverage = self.session._get_skill_level(primary_skill) if primary_skill else "not_started"
        covered_now = [
            s for s, level in self.session.flexible_live_answer_skill_accumulated.items()
            if level in ("medium", "covered")
        ]

        if self.session.flexible_live_answer_has_clarification:
            action = "intervene"
            reason = "clarification_detected"
            self.session.add_system_message(
                build_flexible_clarification_hint(
                    clarification_type="question_clarification",
                    is_relevant=True,
                    current_question=prev_question,
                    clarification_count=self.session.flexible_clarification_count + 1,
                    remaining_minutes=float(self.session.get_remaining_minutes()),
                )
            )
        elif self.session.flexible_live_answer_has_question_to_interviewer:
            action = "intervene"
            reason = "question_to_interviewer"
            self.session.add_system_message(
                "[SYSTEM] LONG ANSWER — QUESTION TO INTERVIEWER: The candidate asked you "
                "something mid-answer. Do NOT answer it. Say briefly: "
                "'I'm not in a position to share that today — let's keep going.' "
                "Then bring them back to the interview topic."
            )
        elif self.session.flexible_live_answer_off_topic_streak >= 3:
            # Do not cut the candidate off mid-answer based only on heuristic batch
            # coverage gaps. Keep listening and decide after the candidate naturally
            # finishes, otherwise strong long answers get interrupted prematurely.
            action = "continue"
            reason = "off_topic_suspected_keep_listening"
        else:
            batch_count = len(self.session.flexible_live_answer_batches)
            if primary_skill and primary_coverage in ("medium", "covered") and batch_count <= 2:
                action = "continue"
                reason = "coverage_reached_keep_listening"
            elif primary_skill and primary_coverage in ("medium", "covered") and len(covered_now) >= 1:
                action = "continue"
                reason = "sufficient_coverage_keep_listening"

        self.session.flexible_live_answer_decision = action
        self.session.flexible_live_answer_reason = reason

        # Coverage WS broadcast + per-turn DB write removed (batch model).
        # In-memory state still updated above for Linda's adaptive logic.

        payload = {
            "type": "long_answer_batch_processed",
            "action": action,
            "reason": reason,
            "batch_num": self.session.flexible_live_answer_batch_index,
            "trigger": trigger,
            "batch_char_count": len(text),
            "total_chars": self.session.flexible_live_answer_total_chars,
            "intent": batch_entry["intent"],
            "covered_skills": covered_now,
            "primary_skill": primary_skill,
            "primary_skill_coverage": primary_coverage,
        }
        await self.send_json(payload)
        print(
            f"[FlexibleMode][LiveBatch] batch={self.session.flexible_live_answer_batch_index} "
            f"trigger={trigger} intent={batch_entry['intent']} action={action} reason={reason} "
            f"skills={covered_now or 'none'}"
        )
        return payload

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
            print(f"[TTS] Skipping empty text — firing on_speaking_done anyway")
            # Even with empty text, fire the callback so the question timer
            # starts and the interview doesn't get stuck.
            if self.on_speaking_done and not self.session.closing_initiated:
                asyncio.create_task(self.on_speaking_done())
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
        tts_success = False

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
            tts_success = chunk_count > 0  # Success if we got at least one chunk

        except asyncio.TimeoutError:
            print(f"[TTS] Timed out after 30s for text: {text[:60]!r}")
        except Exception as e:
            print(f"[TTS] Error: {e}")

        elapsed = time.time() - start
        print(f"[TTS] {chunk_count} chunks ({total_bytes} bytes) in {elapsed:.2f}s, success={tts_success}")

        # Track TTS usage
        track_interview_tts(
            self.session.session_id, self.session.tenant_id,
            settings.AI_TTS_MODEL, text,
        )

        # Signal end of audio stream. Do NOT send speaking_ended here — the frontend's
        # TalkingHead onAudioEnd callback handles state cleanup and mic-opening after
        # all buffered audio finishes playing. speaking_ended calls streamStop() which
        # kills playback immediately, cutting off audio after only the first chunk.
        await self.send_json({"type": "audio_end"})
        self.session.is_ai_speaking = False

        # Notify WS router that Linda finished speaking — starts question timer
        print(f"[TTS] on_speaking_done callback check: on_speaking_done={'set' if self.on_speaking_done else 'None'}, closing_initiated={self.session.closing_initiated}")
        if self.on_speaking_done and not self.session.closing_initiated:
            print(f"[TTS] Calling on_speaking_done callback")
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
        try:
            await self._speak(greeting_text)
        except Exception as e:
            logger.error(f"[Greeting] TTS error during greeting: {e}")
            # Ensure speaking state is reset even if TTS fails
            if self.session.is_ai_speaking:
                self.session.is_ai_speaking = False
                await self.send_json({"type": "audio_end"})
                await self.send_json({"type": "speaking_ended"})
            # Fire on_speaking_done so the question timer starts for Q1
            # even if TTS fails — prevents the interview from getting stuck.
            if self.on_speaking_done and not self.session.closing_initiated:
                asyncio.create_task(self.on_speaking_done())

        self.session.add_assistant_message(greeting_text)
        await self._save_transcript_to_db(force=True)

    async def send_resume_continuation(self, prior_question_count: int, elapsed_seconds: int = 0) -> None:
        """Resume a previously interrupted session.

        Sends the prior conversation to the frontend so it can render the chat
        history, then has Linda acknowledge the resume and ask the next question.

        Auto-advance rule (background-timer behaviour):
          Timed interviews have a fixed 2-min slot per question. If the
          candidate closed the browser at Q2 and reconnects 10 minutes later,
          10 / 2 = 5 slots were consumed in the background — they should
          return to Q6/15, NOT Q3/15. We compute the expected question index
          from elapsed time, auto-mark the intermediate slots as skipped in
          the transcript + coverage map, and bump the session counters so
          Linda's next speak increments into the correct slot.
        """
        session = self.session
        # Filter out system messages — frontend only shows user/assistant turns
        prior_messages = [
            m for m in session.conversation_history
            if m.get("role") in ("user", "assistant")
        ]

        # Tell the frontend to pre-populate the chat with prior messages + elapsed time
        await self.send_json({
            "type": "session_resumed",
            "prior_messages": prior_messages,
            "prior_question_count": prior_question_count,
            "elapsed_seconds": elapsed_seconds,
        })

        # ── Auto-skip slots that were consumed while the candidate was offline ──
        # Only applies to timed mode (fixed 2-min slots). Flexible mode has no
        # deterministic slot length so it stays as-is.
        auto_skipped = 0
        if session.timed_mode and session.question_duration_seconds > 0 and elapsed_seconds > 0:
            slot = int(session.question_duration_seconds)
            # Floor division — if elapsed is exactly on a slot boundary, the
            # candidate is at the START of the next slot.
            expected_prior_q = min(session.max_questions, elapsed_seconds // slot)
            # Number of slots we need to advance past the actual answered count.
            # Guard against going backwards (expected < actual).
            if expected_prior_q > session.question_count:
                auto_skipped = expected_prior_q - session.question_count
                print(
                    f"[Resume] Auto-advancing question_count from {session.question_count} "
                    f"to {expected_prior_q} (elapsed={elapsed_seconds}s, slot={slot}s, "
                    f"auto_skipped={auto_skipped})"
                )
                for _ in range(auto_skipped):
                    # Mark the next uncovered skill as "low coverage" so the
                    # recruiter's skill matrix reflects an unanswered slot
                    # rather than a "not asked" slot.
                    try:
                        skipped_skill = session.mark_uncovered_skill_as_skipped()
                    except Exception:
                        skipped_skill = ""
                    # Record a synthetic history entry so the post-interview
                    # review shows these as explicitly skipped due to the
                    # candidate being offline.
                    try:
                        _round_type = ""
                        if session.current_round_index >= 0 and session.round_budgets:
                            _round_type = session.round_budgets[session.current_round_index].get("type", "")
                        session.add_question_history_entry(
                            question="(auto-skipped — candidate was offline)",
                            answer="",
                            response_type="auto_skipped_offline",
                            skip_source="resume_auto_advance",
                            score=None,
                            topic=skipped_skill or "",
                            round_type=_round_type,
                        )
                    except Exception as _hist_err:
                        logger.warning(f"[Resume] Could not record auto-skip history: {_hist_err}")
                    session.question_count += 1
                    session.round_question_count += 1

        # Inject a system note so the LLM knows it is resuming mid-interview
        _ask_next_idx = min(session.question_count + 1, session.max_questions)
        session.add_system_message(
            f"[SYSTEM] The candidate refreshed the page and has just reconnected. "
            f"Elapsed time: {elapsed_seconds} seconds. "
            f"Based on the 2-minute-per-question slot budget, "
            f"{auto_skipped} question(s) were auto-skipped while the candidate was offline. "
            f"You have already asked / auto-skipped {session.question_count} question(s). "
            f"Please ask question #{_ask_next_idx} of {session.max_questions} next. "
            "Briefly acknowledge the reconnection in ONE short sentence (e.g. 'Welcome back — let's continue!'), "
            "then immediately ask the next interview question. "
            "Do NOT restart introductions or ask questions you have already asked. "
            "Do NOT backtrack to the auto-skipped questions."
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
        await self._save_transcript_to_db(force=True)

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

        # Timed mode: if the candidate never spoke (all questions being skipped from Q1),
        # on_user_message_received() never fires and the round stays at index -1 forever.
        # Silently start the first round here so skill marking and round transitions work.
        if (self.session.timed_mode
                and self.session.current_round_index < 0
                and self.session._greeting_delivered
                and self.session.round_budgets
                and not self.session._first_user_response_received):
            from app.utils.tz import tz_now as _tz_now
            self.session._first_user_response_received = True
            self.session.current_round_index = 0
            self.session.round_start_time = _tz_now()
            # round_question_count already set to 1 by the greeting Q1 hack — keep it
            print(f"[Skip] Silently started round 0 — no user response received yet")

        # Mark first uncovered skill as low coverage (Req 14c)
        _skip_type = "timeout" if source == "timer_expired" else ("low_coverage" if source == "silence" else "skipped")
        # Snapshot so we can emit a coverage event if mark_uncovered_skill_as_skipped
        # transitions a skill's UI level (e.g. not_started → low).
        _pre_skip_state = dict(self.session.skill_coverage_map or {})
        skipped_skill = self.session.mark_uncovered_skill_as_skipped()
        self._emit_coverage_transitions(_pre_skip_state, self.session.question_count)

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

        # Track consecutive silence skips (informational only — does not affect question count).
        # Every skip, silence or explicit, advances the round counter naturally.
        # This guarantees the interview ends at exactly max_questions (15) regardless
        # of how many questions the candidate skips.
        if source == "silence_skip":
            self.session.consecutive_skips += 1
        else:
            self.session.consecutive_skips = 0
        if source == "silence_skip":
            print(f"[Skip] Silence skip #{self.session.consecutive_skips} — advancing round_question_count={self.session.round_question_count}")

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
        elif self.session.timed_mode and source == "silence_skip":
            # Candidate was silent — do not acknowledge the silence, just continue naturally
            skip_msg = (
                "[SYSTEM] The candidate did not respond — they were silent. "
                "Do NOT say 'no problem', do NOT acknowledge the silence, do NOT mention that they didn't answer. "
                "Just naturally ask your next planned question as if continuing the interview."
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

        # Notify frontend to stop playing any current audio before starting skip pipeline
        await self.send_json({"type": "interrupted"})

        # Reset cancel state — skip pipeline must not inherit stale cancel flag
        self.session.reset_cancel()

        # Go directly to LLM → TTS, bypassing _process_llm's transcript filters
        # (single-word filter, hallucination filter, language check) which would
        # discard the "skip" placeholder and prevent Linda from asking next question.
        full_response = ""
        await self.send_json({"type": "processing", "user_text": "(skipped)"})
        # Use closing system prompt when wrapping up so Linda says a proper farewell
        # instead of asking another question. This mirrors what _process_llm does.
        _skip_system_prompt = (
            self.system_prompt + "\n\n" + CLOSING_SYSTEM_PROMPT
            if self.session.closing_initiated
            else self.system_prompt
        )
        try:
            async for token in self.llm.stream_response(
                conversation_history=self.session.conversation_history,
                system_prompt=_skip_system_prompt,
            ):
                if self.session.is_cancelled():
                    break
                await self.send_json({"type": "llm_token", "token": token})
                full_response += token
        except Exception as e:
            logger.error(f"[Skip] LLM error: {e}")
            full_response = "Let's move on to the next question."

        if full_response.strip():
            self.session.add_assistant_message(full_response)
            await self._save_transcript_to_db(force=True)

        # Coverage WS broadcast + per-turn DB write removed (batch model).
        # Skill marked as low in memory above for Linda's context.

        # TTS — speak Linda's response
        if full_response.strip() and not self.session.is_cancelled():
            await self._speak(full_response)
        else:
            # Fallback: send paired events so frontend state stays consistent
            await self.send_json({"type": "speaking_started"})
            await self.send_json({"type": "audio_end"})
            await self.send_json({"type": "speaking_ended"})
            if self.on_speaking_done and not self.session.closing_initiated:
                asyncio.create_task(self.on_speaking_done())

        # If interview is closing (all questions done), end it properly
        if self.session.closing_initiated:
            print(f"[Skip] Interview closing after skip — {self.session.closing_reason}")
            await self.send_json({
                "type": "interview_ended",
                "reason": self.session.closing_reason,
                "question_count": self.session.question_count,
                "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
            })
            await self.send_json({
                "type": "interview_completion_message",
                "message": (
                    "Thank you for completing the interview. "
                    "Your responses have been recorded successfully."
                ),
            })
            await self._save_interview_results()
            # Evaluation is now persisted — notify monitor views to refresh
            await self._broadcast_evaluation_ready()
            # Signal frontend to close WebSocket — mirrors what _process_tts does
            await self.send_json({"type": "auto_disconnect"})

    async def handle_skip_request(self, question_id: str) -> None:
        """AIU39: Candidate explicitly pressed the skip button.

        Enforces the 3-skip quota:
        - Allowed  → sends skip_accepted, marks skill, delegates to handle_skip_question.
        - Exceeded → sends skip_rejected so the frontend can inform the candidate.
        """
        if self._question_skip_handler.can_skip():
            # Identify which skill is being skipped
            _skipped_skill = ""
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _uncovered = self.session.get_uncovered_skills_for_current_round()
                _skipped_skill = _uncovered[0] if _uncovered else ""

            self._question_skip_handler.record_skip(
                question_id=question_id,
                skill_id=_skipped_skill,
                reason="candidate_requested",
            )
            _state = self._question_skip_handler.get_state()
            _confirmation = self._question_skip_handler.get_skip_confirmation_message()
            await self.send_json({
                "type": "skip_accepted",
                "skip_count": _state["skip_count"],
                "max_skips": _state["max_skips"],
                "remaining_skips": _state["max_skips"] - _state["skip_count"],
                "message": _confirmation,
            })
            print(
                f"[AIU39] Skip accepted — skill='{_skipped_skill}', "
                f"count={_state['skip_count']}/{_state['max_skips']}"
            )
            await self.handle_skip_question(source="candidate")
        else:
            _reject_msg = self._question_skip_handler.get_max_skips_message()
            await self.send_json({
                "type": "skip_rejected",
                "reason": "max_skips_reached",
                "message": _reject_msg,
            })
            print(f"[AIU39] Skip rejected — max skips ({self._question_skip_handler.MAX_SKIPS}) reached")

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
        """No prompt is sent to Whisper — always returns empty string.

        The Whisper prompt parameter primes the decoder context and causes verbatim
        echo of prompt tokens onto ambiguous audio.  Any text here (even a generic
        phrase like "Interview conversation") will occasionally appear as a hallucinated
        transcript.  The language= parameter already constrains output; a prompt adds
        no accuracy benefit for short conversational speech.

        Keeping this method so call sites don't need to change; the returned value
        is intentionally empty and callers must not pass it to the Whisper API.
        """
        return ""

    async def _process_asr(self) -> None:
        """Collect audio chunks → Whisper → transcript."""
        all_audio = bytearray()

        self.session.is_user_speaking = True
        self.session.start_candidate_speaking_timer()
        await self.send_json({"type": "listening_started"})

        while True:
            if self.session.is_cancelled():
                break

            # Use get_nowait + sleep instead of wait_for to avoid Python 3.11
            # recursive-cancel bug: wait_for creates internal helper tasks that
            # form a circular cancel chain when tasks are part of asyncio.gather.
            try:
                chunk = self.audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                await asyncio.sleep(0.05)
                continue

            if chunk is None:
                print(f"[ASR] End of speech, total audio: {len(all_audio)} bytes")
                if all_audio:
                    # No prompt passed to Whisper — see _build_asr_prompt() for why.
                    # Estimate audio duration for usage tracking
                    _asr_duration_secs = len(all_audio) / (settings.AI_ASR_SAMPLE_RATE * 2)  # 16-bit PCM = 2 bytes/sample
                    try:
                        async for result in self.asr.transcribe_final(bytes(all_audio), language=self.whisper_language):
                            print(f"[ASR] FINAL: {result.text}")
                            # Do NOT send transcript to frontend here — _process_llm sends
                            # it after all filters pass (language check, hallucination, etc.)
                            # so only validated text ever appears in the candidate's chat.
                            await self.transcript_queue.put({
                                "text": result.text,
                                "is_final": True,
                            })
                    except Exception as asr_err:
                        logger.error(f"[ASR] Whisper transcription failed: {asr_err}")
                        # Don't leave transcript_queue empty — LLM will handle empty transcript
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
                await self.llm_queue.put(None)  # sentinel — TTS expects two items
                return

            try:
                result = self.transcript_queue.get_nowait()
            except asyncio.QueueEmpty:
                await asyncio.sleep(0.05)
                continue

            if result.get("is_final"):
                final_transcript = result.get("text", "")
            if result.get("done"):
                break

        if not final_transcript.strip():
            # Empty transcript — ASR returned nothing (near-silent audio, too short,
            # or Whisper hallucination that was filtered).  Discard silently: do not
            # ask the candidate to repeat, just let the mic reopen for the next turn.
            print(f"[LLM] Empty transcript — silent discard")
            await self.llm_queue.put("__SILENT_DISCARD__")
            await self.llm_queue.put(None)
            return

        # ── Single-word noise filter — only discard 1-word artifacts ────────
        # 2+ words are valid (e.g. "Hi Linda", "Yes sir", "I do")
        _word_count_raw = len(final_transcript.strip().split())
        if _word_count_raw < 2 and final_transcript.strip().lower() not in ("skip", "pass", "next"):
            print(f"[ASR] Too short ({_word_count_raw} words), discarded: '{final_transcript[:60]}'")
            await self.llm_queue.put("__SILENT_DISCARD__")
            await self.llm_queue.put(None)
            return

        # ── Whisper noise hallucination filter ──────────────────────────────
        # Background noise (cough, tap, ambient sounds) causes Whisper to emit
        # phantom text. These hallucinations must be discarded before they enter
        # the pipeline as "answers" — otherwise noise advances coverage/questions.
        if _is_whisper_noise_hallucination(final_transcript):
            print(f"[ASR] Noise hallucination discarded: '{final_transcript[:60]}'")
            await self.llm_queue.put("__SILENT_DISCARD__")
            await self.llm_queue.put(None)
            return

        # JD / prompt-content echo filter ─────────────────────────────────────
        # Whisper regurgitates ASR prompt tokens or JD skill terms onto ambiguous
        # audio instead of transcribing actual speech.  Discard silently — no TTS
        # retry ("sorry I couldn't hear") — because this is invalid input, not a
        # microphone issue.  Two mechanisms:
        #   1. Exact substring of ASR prompt  (cheap, catches verbatim copies)
        #   2. JD token-overlap ≥ 60 % with no speech indicators  (catches
        #      skill-list dumps that are not literal prompt copies)
        _jd_tokens = _build_jd_token_set(self.session)
        if _is_jd_content_echo(final_transcript, _jd_tokens, self._build_asr_prompt()):
            print(f"[ASR] JD/prompt echo discarded (silent): '{final_transcript[:60]}'")
            await self.llm_queue.put("__SILENT_DISCARD__")
            await self.llm_queue.put(None)
            return

        # Language enforcement — silently discard non-Latin script (Tamil/Hindi/Chinese).
        # NO TTS response, NO error message — just drop and return. This avoids
        # creating a mini pipeline that breaks the question timer and state machine.
        # The silence nudge system handles unresponsive candidates naturally.
        # Whisper with language="en" handles transliterated non-English at the ASR level.
        if not self._is_allowed_language(final_transcript):
            print(f"[LangCheck] Silently discarded non-English script: {final_transcript[:60]!r}")
            await self.llm_queue.put("__SILENT_DISCARD__")
            await self.llm_queue.put(None)
            return

        # All filters passed — transcript is valid.  Now display it to the candidate.
        # Sending here (not in _process_asr) ensures only validated text appears:
        # blocked-language, hallucination, and JD-echo transcripts are never shown.
        await self.send_json({
            "type": "transcript",
            "text": final_transcript,
            "is_final": True,
        })

        # Capture raw ASR output before correction (AIU71: stored alongside enhanced)
        raw_transcript = final_transcript

        # Enhance transcript — context-aware LLM ASR correction.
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

        # ── Detect if this answer is for a follow-up question ──────────────
        # timed_slot_had_followup is set when the evaluator decides a follow-up
        # is needed and survives reset_exchange_count(). At THIS point (before
        # the evaluator runs for the current answer), it reflects the PREVIOUS
        # turn's follow-up decision. If True, the current answer is the
        # candidate's response to a follow-up question (not a main question).
        # Used later to mark question_history entries as follow-ups so they
        # share the parent question's number and don't inflate the total count.
        _is_followup_answer = (
            self.session.timed_mode
            and not self.session.is_flexible
            and self.session.timed_slot_had_followup
        )

        # "I don't know" / skip intent detection (MOM §Candidate Interaction)
        # Only trigger on SHORT responses (≤ 8 words) that are clearly just a skip.
        # Long answers that happen to contain "I don't know" are real responses.
        _SKIP_PHRASES = (
            "i don't know", "i dont know", "i do not know",
            "don't know", "dont know",   # without "i" prefix
            "not sure", "i'm not sure", "im not sure",
            "no idea", "i have no idea",
            "i can't answer", "i cannot answer",
            "i haven't worked", "i have not worked", "never worked",
            "i haven't worked on that", "haven't worked on that",
            "skip", "pass", "next question", "move on",
        )
        _t_lower = final_transcript.lower().strip()
        _word_count = len(_t_lower.split())
        # Only detect skip on short responses (≤ 8 words) — long answers are real
        _is_skip = _t_lower == "[skip]" or _t_lower == "skip" or _t_lower == "skip the question" or (_word_count <= 8 and any(p in _t_lower for p in _SKIP_PHRASES))
        # Clarification flag — set below in flexible mode detection block
        _is_clarification = False

        # ── Flexible mode: override skip if utterance is actually a clarification ──
        # "I'm not sure what you're asking" shares "not sure" with skip phrases but
        # is a clarification request, not a skip. Dynamic LLM detection resolves the ambiguity.
        if _is_skip and self.session.is_flexible and _prev_question_for_eval.strip():
            try:
                _early_clarif_result = await self.llm.detect_clarification_intent(
                    text=final_transcript,
                    question=_prev_question_for_eval,
                )
                if _early_clarif_result["is_clarification"]:
                    _is_skip = False
                    print(f"[FlexibleMode][Clarification] Skip override — LLM classified as clarification (type={_early_clarif_result['type']}): '{_t_lower[:60]}'")
            except Exception as _e:
                print(f"[FlexibleMode][Clarification] Skip override LLM error (keeping skip): {_e}")

        # Track consecutive skips for early round advancement
        if _is_skip:
            self.session.consecutive_skips += 1
        else:
            self.session.consecutive_skips = 0

        if _is_skip and _t_lower != "[skip]":
            # Record the candidate's message for transcript but inject skip signal
            self.session.add_user_message(
                final_transcript,
                raw_content=raw_transcript,
                question_id=f"Q{self.session.question_count}",
                language=self.session_language,
            )
            if self.session.is_flexible:
                self.session.add_system_message(
                    "[SYSTEM] The candidate said they don't know, aren't sure, or haven't worked on this. "
                    "Start with ONE brief supportive phrase (e.g. 'That's okay.' or 'No worries.') "
                    "then ask the SAME question again using simpler, clearer words — "
                    "do NOT move to a new question. Do NOT use the word 'rephrase'."
                )
            else:
                self.session.add_system_message(
                    "[SYSTEM] The candidate said they don't know, aren't sure, or haven't worked on this. "
                    "Start with ONE brief phrase (e.g. 'No problem.' or 'That's alright.') "
                    "then ask the SAME question again using simpler, clearer words — "
                    "do NOT move to a new question. Do NOT use the word 'rephrase'."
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
            # ── Flexible mode: clarification intent detection (dynamic LLM) ──────
            # Dynamically detects if the candidate is asking for clarification
            # rather than answering — no static phrase matching.
            # When detected: skip skill evaluation, inject typed [SYSTEM] hint for Linda,
            # track clarification count, record as "clarification" in question history.
            # Scoring and coverage are NOT affected.
            # Fixed/timed mode: this block never runs.
            if self.session.is_flexible and _prev_question_for_eval.strip():
                _clarif_type = ""
                _clarif_relevant = True
                try:
                    _known_skills_for_clarif: list[str] = list(self.session.skill_coverage_map.keys()) if self.session.skill_coverage_map else []
                    _clarif_result = await self.llm.detect_clarification_intent(
                        text=final_transcript,
                        question=_prev_question_for_eval,
                        known_skills=_known_skills_for_clarif or None,
                    )
                    if _clarif_result["is_clarification"]:
                        _clarif_type = _clarif_result["type"]
                        _clarif_relevant = _clarif_result["is_relevant"]
                except Exception as _e:
                    print(f"[FlexibleMode][Clarification] LLM detection error (treating as answer): {_e}")

                if _clarif_type == "question_to_interviewer":
                    # Candidate asked Linda a question (about process, format, company, etc.)
                    # Treat as off-topic — redirect immediately, skip scoring.
                    _is_clarification = True
                    self.session.add_user_message(
                        final_transcript,
                        raw_content=raw_transcript,
                        question_id=f"Q{self.session.question_count}",
                        language=self.session_language,
                    )
                    self.session.add_system_message(
                        "[SYSTEM] CANDIDATE QUESTION TO INTERVIEWER: The candidate just asked you "
                        "a question (about interview process, format, company, salary, or anything else). "
                        "Do NOT answer it under any circumstances. "
                        "Say EXACTLY: \"I'm not in a position to share that — I'm here to conduct the interview. "
                        "Let's continue.\" Then immediately return to your current interview question. "
                        "Do not explain. Just redirect cleanly."
                    )
                    print(f"[FlexibleMode][QuestionToInterviewer] Detected: '{final_transcript[:80]}'")

                elif _clarif_type:
                    _is_clarification = True
                    self.session.flexible_clarification_count += 1
                    self.session.flexible_total_clarifications += 1

                    # Add to conversation history so Linda sees what the candidate said
                    self.session.add_user_message(
                        final_transcript,
                        raw_content=raw_transcript,
                        question_id=f"Q{self.session.question_count}",
                        language=self.session_language,
                    )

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
                    _clarif_remaining = float(self.session.get_remaining_minutes())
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

            # ── Timed mode: clarification request detection ──────────────────────
            # When the candidate asks to repeat/clarify the question, Linda rephrases it.
            # We set timed_clarification_pending so add_assistant_message() skips the
            # question_count increment — the counter stays at Q5, not Q6.
            # Detection: phrase matching first (zero latency), then LLM fallback for
            # short responses (≤15 words) that the phrase list missed.
            if not _is_clarification and self.session.timed_mode and not self.session.is_flexible:
                _TIMED_CLARIF_PHRASES = (
                    "i don't understand", "i dont understand",
                    "can you repeat", "repeat the question", "repeat that",
                    "what do you mean", "i didn't catch", "i didnt catch",
                    "could you rephrase", "can you rephrase", "rephrase that", "rephrase please", "please rephrase",
                    "say that again", "say it again", "once more", "one more time",
                    "what was the question", "not sure what you're asking", "not sure what you are asking",
                    "i don't get", "i dont get",
                    "what?", "sorry?", "excuse me?", "pardon?", "huh?",
                    "can you clarify", "could you clarify", "please clarify", "need clarification", "i need clarification",
                    "please explain", "could you explain", "can you explain",
                    "i'm confused", "im confused", "i am confused",
                    "i didn't understand", "i didnt understand",
                    "not sure i follow", "i don't follow", "i dont follow", "not following",
                    "could you simplify", "can you simplify",
                    "what does that mean", "what do you mean by",
                    "run that by me again", "not clear", "wasn't clear", "a bit unclear",
                )
                _timed_clarif_system_msg = (
                    "[SYSTEM] The candidate asked for clarification on your question. "
                    "Per timed mode protocol: ask your SAME question again using simpler, clearer words — "
                    "same topic, different phrasing. "
                    "Do NOT move to a new question. Do NOT change the subject. "
                    "Keep the same question number. Start with a brief natural phrase like "
                    "'Let me put it another way —' or 'To put it differently —', then re-ask. "
                    "Do NOT use the word 'rephrase'."
                )
                if any(p in _t_lower for p in _TIMED_CLARIF_PHRASES):
                    _is_clarification = True
                    self.session.timed_clarification_pending = True
                    self.session.add_user_message(
                        final_transcript,
                        raw_content=raw_transcript,
                        question_id=f"Q{self.session.question_count}",
                        language=self.session_language,
                    )
                    self.session.add_system_message(_timed_clarif_system_msg)
                    print(f"[TimedMode][Clarification] Phrase match — Q#{self.session.question_count}: '{_t_lower[:60]}'")
                elif _word_count <= 15 and _prev_question_for_eval.strip():
                    # Short response not caught by phrase list — use LLM to check.
                    # Real interview answers are always longer; clarification requests are short.
                    try:
                        _timed_clarif_llm = await self.llm.detect_clarification_intent(
                            text=final_transcript,
                            question=_prev_question_for_eval,
                        )
                        if _timed_clarif_llm["is_clarification"] and _timed_clarif_llm["type"] not in ("question_to_interviewer", "irrelevant"):
                            _is_clarification = True
                            self.session.timed_clarification_pending = True
                            self.session.add_user_message(
                                final_transcript,
                                raw_content=raw_transcript,
                                question_id=f"Q{self.session.question_count}",
                                language=self.session_language,
                            )
                            self.session.add_system_message(_timed_clarif_system_msg)
                            print(f"[TimedMode][Clarification] LLM detected (type={_timed_clarif_llm['type']}) — Q#{self.session.question_count}: '{_t_lower[:60]}'")
                    except Exception as _clarif_err:
                        print(f"[TimedMode][Clarification] LLM detection error (treating as answer): {_clarif_err}")

            # ── Off-topic question directed at Linda (timed mode fallback) ──────
            # In flexible mode this is already handled by the LLM clarification call above
            # (type="question_to_interviewer"). For timed mode, use static detection as fallback.
            if not _is_clarification and not self.session.is_flexible and _detect_off_topic_question_to_interviewer(_t_lower):
                _is_clarification = True  # reuse flag to skip evaluation + history
                self.session.add_user_message(
                    final_transcript,
                    raw_content=raw_transcript,
                    question_id=f"Q{self.session.question_count}",
                    language=self.session_language,
                )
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
                self.session.add_user_message(
                    final_transcript,
                    raw_content=raw_transcript,
                    question_id=f"Q{self.session.question_count}",
                    language=self.session_language,
                )

        # Timed + flexible modes: evaluate and update skill coverage.
        # Fires when: timed mode, OR rounds configured, OR skill tracking active.
        _should_evaluate = (
            self.session.timed_mode
            or self.session.round_budgets
            or self.session.skill_coverage_map
        )
        # Collect known skill names (used by background evaluator + long answer processor)
        # Pass only the CURRENT round's skills so the evaluator matches topics against
        # the right skill set. Using all skills (MHS+NHS) caused the evaluator to return
        # an MHS skill name during the NHS round, preventing NHS coverage from updating.
        # Special case: before the first user response, current_round_index is -1 and
        # get_uncovered/covered_skills_for_current_round() return empty. Fall back to
        # round 0's skills so Q1's evaluator can still match skills correctly.
        if self.session.round_budgets:
            if self.session.current_round_index >= 0:
                _known_skills = list(dict.fromkeys(
                    self.session.get_uncovered_skills_for_current_round()
                    + self.session.get_covered_skills_for_current_round()
                ))
            else:
                # Pre-first-response: use round 0's skills as fallback
                _fb = self.session.round_budgets[0]
                _known_skills = list(dict.fromkeys(
                    (_fb.get("jd_skills") or []) + (_fb.get("custom_skills") or [])
                ))
        else:
            _known_skills = list(dict.fromkeys(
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

            if self.session.timed_mode and not self.session.is_flexible:
                # ── TIMED MODE: sequential evaluator (awaited before LLM) ──────────
                # Evaluator runs FIRST so Linda gets the score + follow-up decision
                # injected into her context before generating the next response.
                # Trade-off: adds ~0.5-1.5s latency per turn vs blind follow-up guessing.
                await self._run_sequential_evaluator_timed(
                    question=_prev_question_for_eval,
                    answer=_combined_answer,
                    question_number=self.session.question_count + 1,
                    known_skills=_known_skills,
                )
                # Sentiment still fires non-blocking (doesn't affect Linda's response)
                self._pending_sentiment_tasks.append(asyncio.create_task(self._run_background_sentiment(
                    question=_prev_question_for_eval,
                    answer=final_transcript,
                    question_number=self.session.question_count + 1,
                )))
            elif self.session.is_flexible:
                # ── FLEXIBLE MODE: sequential evaluator (awaited before LLM) ────────
                # Same as timed mode — evaluator runs FIRST so that all [SYSTEM] hints
                # (follow-up decisions, skill coverage, deep-dive signals) are injected
                # into Linda's context before she generates her next question.
                # Without awaiting, Linda would respond before the hints arrive, causing
                # her to skip follow-ups and ask questions without coverage context.
                await self._run_background_evaluator(
                    question=_prev_question_for_eval,
                    answer=_combined_answer,
                    question_number=self.session.question_count + 1,
                    known_skills=_known_skills,
                )
                # Sentiment fires non-blocking (doesn't affect Linda's response)
                self._pending_sentiment_tasks.append(asyncio.create_task(self._run_background_sentiment(
                    question=_prev_question_for_eval,
                    answer=final_transcript,
                    question_number=self.session.question_count + 1,
                )))
            else:
                # ── OTHER MODE: background evaluator ────────────────────────────────
                asyncio.create_task(self._run_background_evaluator(
                    question=_prev_question_for_eval,
                    answer=_combined_answer,
                    question_number=self.session.question_count + 1,
                    known_skills=_known_skills,
                ))
                self._pending_sentiment_tasks.append(asyncio.create_task(self._run_background_sentiment(
                    question=_prev_question_for_eval,
                    answer=final_transcript,
                    question_number=self.session.question_count + 1,
                )))

        # Record answered questions in history (skips + clarifications are already recorded above)
        if not _is_skip and not _is_clarification and _prev_question_for_eval.strip():
            _cur_rtype = ""
            if self.session.current_round_index >= 0 and self.session.round_budgets:
                _cur_rtype = self.session.round_budgets[self.session.current_round_index].get("type", "")
            # Pre-fill topic with first uncovered skill — evaluator overwrites if it identifies a better match.
            # Prevents topic='' in question_history when evaluator returns empty.
            _prefill_topic: Optional[str] = None
            if _cur_rtype not in ("hr",):
                _pre_uncovered = self.session.get_uncovered_skills_for_current_round()
                _prefill_topic = _pre_uncovered[0] if _pre_uncovered else None
            self.session.add_question_history_entry(
                question=_prev_question_for_eval,
                answer=final_transcript,
                response_type="answered",
                skip_source=None,
                score=None,
                topic=_prefill_topic,
                round_type=_cur_rtype,
                is_follow_up=_is_followup_answer,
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
            # CRITICAL: inject a wrap-up directive so the LLM generates a
            # farewell, NOT another question. Without this, Linda was
            # continuing to ask additional questions after Q15 was answered —
            # which produced the "I appreciate your time today…" message
            # rendering as Q15 in the UI (because it was actually the 16th/17th
            # assistant message, beyond the real final question). Match the
            # handle_skip_question wrap-up system message exactly.
            self.session.add_system_message(
                "[SYSTEM] All questions have been asked and the interview time is up. "
                "Thank the candidate warmly for their time, give a very brief closing remark "
                "(1–2 sentences maximum), and say goodbye. Do NOT ask any more questions."
            )
            print(f"[EndTurn] Injected closing directive: {closing_reason}")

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
                await self._save_transcript_to_db(force=True)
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
            and not self.session.flexible_live_answer_batches
        ):
            _la_applied = await self._process_long_answer_batches_flexible(
                transcript=final_transcript,
                prev_question=_prev_question_for_eval,
                known_skills=_known_skills,
            )
            # Send updated coverage to frontend if batches updated the skill map
            # Coverage WS broadcast removed (batch model). In-memory state
            # already updated above for Linda's adaptive questioning.

        await self.send_json({"type": "processing", "user_text": final_transcript})

        # Keep full persona prompt; append closing instruction so the model
        # stays in character (Linda) instead of reverting to ChatGPT mode.
        if self.session.closing_initiated:
            active_prompt = self.system_prompt + "\n\n" + CLOSING_SYSTEM_PROMPT
        else:
            active_prompt = self.system_prompt

        # ── Flexible mode: single consolidated next-action message [#22] ──────
        # Inject ONE clear instruction so Linda knows exactly what to do next.
        # Only fires when the evaluator has NOT already injected a specific
        # follow-up or deep-dive instruction this turn — if both fire, the two
        # messages contradict each other (evaluator says "probe Python" but the
        # skill reminder says "target Docker") and Linda produces vague responses
        # or statements without a question.
        # When the evaluator DID inject a specific action, skip this block
        # entirely — Linda already has clear instructions.
        if self.session.is_flexible and not self.session.closing_initiated and not _is_clarification:
            _flex_cur_idx = self.session.current_round_index
            if _flex_cur_idx >= 0 and self.session.round_budgets:
                _flex_round = self.session.round_budgets[_flex_cur_idx]
                _flex_round_type = _flex_round.get("type", "")
                if _flex_round_type in ("must_have_skills", "nice_to_have_skills"):
                    self.session.add_system_message(_build_role_calibration_message(self.session))
                    # Evaluator sets flexible_followup_skill / flexible_deepdive_skill
                    # when it already has a specific action for Linda this turn.
                    _has_specific_action = bool(
                        self.session.flexible_followup_skill
                        or self.session.flexible_deepdive_skill
                    )
                    if not _has_specific_action:
                        _flex_uncovered = self.session.get_uncovered_skills_for_current_round()
                        _flex_cluster = _flex_round.get("display_name", "current topic")
                        _role_band = _infer_role_band(
                            self.session.experience_level, self.session.position
                        )
                        _long_answer_move_on_skill = self.session.flexible_long_answer_move_on_skill
                        _adaptive_action = self.session.flexible_adaptive_next_action or "move_next_skill"
                        _adaptive_target_skill = self.session.flexible_adaptive_target_skill or (_flex_uncovered[0] if _flex_uncovered else "")
                        _adaptive_depth = self.session.flexible_adaptive_next_depth or "same"
                        if _flex_uncovered:
                            _flex_next_skill = _adaptive_target_skill or _flex_uncovered[0]
                            _depth_clause = {
                                "higher": "Increase the depth and difficulty compared to the previous question.",
                                "lower": "Simplify the question and make it more concrete than the previous one.",
                                "same": "Keep the depth appropriate and stable.",
                            }.get(_adaptive_depth, "Keep the depth appropriate and stable.")
                            _action_clause = {
                                "deepen": "Stay on the same skill and ask a deeper follow-up.",
                                "simplify": "Stay on the same skill and ask a simpler foundational question.",
                                "refocus": "Refocus the candidate back to the same skill directly.",
                                "continue_same_skill": "Ask one focused follow-up on the same skill.",
                                "move_next_skill": "Move to the next uncovered skill naturally.",
                            }.get(_adaptive_action, "Move to the next uncovered skill naturally.")
                            if _long_answer_move_on_skill:
                                _flex_next_msg = (
                                    f"[SYSTEM] The candidate's long answer on '{_long_answer_move_on_skill}' was good enough. "
                                    f"Before asking anything else, briefly say: "
                                    f"'Your response is good enough for the question, so let's move to the next question.' "
                                    f"Then ask exactly ONE question targeting '{_flex_next_skill}' "
                                    f"({_flex_cluster} section). {_action_clause} {_depth_clause} "
                                    f"Keep it natural and {_role_band}-level."
                                )
                                self.session.flexible_long_answer_move_on_skill = ""
                            else:
                                _flex_next_msg = (
                                    f"[SYSTEM] Acknowledge their answer briefly, then ask ONE "
                                    f"question targeting '{_flex_next_skill}' "
                                    f"({_flex_cluster} section). {_action_clause} {_depth_clause} "
                                    f"Keep it natural and {_role_band}-level. Ask exactly ONE question."
                                )
                        else:
                            _flex_next_msg = (
                                f"[SYSTEM] All skills in this section are well covered. "
                                f"Acknowledge briefly and move to the next section."
                            )
                        self.session.add_system_message(_flex_next_msg)
                        print(
                            f"[FlexibleMode] Next-action injected — "
                            f"target: {_flex_uncovered[0] if _flex_uncovered else 'none'}, "
                            f"role: {_role_band}"
                        )
                    else:
                        print(
                            f"[FlexibleMode] Skipping next-action reminder — "
                            f"evaluator already set action: "
                            f"followup={self.session.flexible_followup_skill!r}, "
                            f"deepdive={self.session.flexible_deepdive_skill!r}"
                        )
                        if self.session.flexible_followup_type == "incomplete":
                            _gap_note = self.session.flexible_followup_missing_aspects.strip()
                            _gap_text = (
                                f"specifically covering this missing aspect: {_gap_note}. "
                                if _gap_note else
                                "specifically covering the missing aspect from the candidate's last answer. "
                            )
                            self.session.add_system_message(
                                f"[SYSTEM] PRIORITY FOLLOW-UP: Ask exactly ONE focused follow-up for "
                                f"'{self.session.flexible_followup_skill}' {_gap_text}"
                                f"Do NOT switch to another skill yet. Avoid generic prompts."
                            )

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
        # Track the originally streamed text — if flexible-mode validation replaces it,
        # we send a correction event so the frontend displays what Linda actually says.
        _streamed_response = full_response

        # ── Flexible mode: validate question + retry once if off-topic [#25] ──
        # If Linda's response has no question and references no current-round skill,
        # inject a correction and retry once (non-streaming). The retry response
        # replaces full_response before TTS — so the candidate hears the corrected
        # question. Fixed/timed mode: this block never runs.
        if (
            self.session.is_flexible
            and full_response.strip()
            and not self.session.closing_initiated
            and not _is_clarification
        ):
            _retry_idx = self.session.current_round_index
            _retry_round = self.session.round_budgets[_retry_idx] if _retry_idx >= 0 and self.session.round_budgets else {}
            _retry_cluster = _retry_round.get("display_name", "current topic")
            _retry_uncovered = self.session.get_uncovered_skills_for_current_round()
            _failures = _validate_flexible_question(full_response, self.session)

            if _failures:
                print(f"[FlexibleMode] Question failed validation: {_failures}")

            for _attempt in range(2):
                if not _failures:
                    break
                _human_failures = []
                if any(f in _failures for f in ("relevance",)):
                    _human_failures.append("it did not clearly target the required skill or current cluster")
                if "expected_skill" in _failures:
                    _human_failures.append(
                        f"it did not clearly target the required skill '{self.session.flexible_adaptive_target_skill}'"
                    )
                if "deepdive_not_advanced" in _failures:
                    _human_failures.append(
                        "the deep-dive question was not advanced enough and sounded like a generic follow-up"
                    )
                if any(f in _failures for f in ("exact_repeat", "near_repeat")):
                    _human_failures.append("it repeated or closely rephrased an earlier question")
                if "tone" in _failures:
                    _human_failures.append("it sounded too robotic or too formal")
                _role_issue = next((f for f in _failures if f.startswith("role_depth_")), "")
                if _role_issue:
                    _role_name = _role_issue.replace("role_depth_", "")
                    _human_failures.append(f"it was not calibrated to the expected {_role_name}-level depth")

                _correction_msg = (
                    f"[SYSTEM] QUESTION REGENERATION REQUIRED: Your last response is not valid because "
                    f"{'; '.join(_human_failures)}. "
                    f"Ask exactly ONE new, natural, open-ended interview question for the '{_retry_cluster}' round. "
                    f"Target one of these skills: {', '.join(_retry_uncovered[:3]) if _retry_uncovered else _retry_cluster}. "
                    f"Do NOT repeat or rephrase earlier questions. Sound like a human interviewer."
                )
                self.session.add_system_message(_correction_msg)
                try:
                    _retry_response = await self.llm.get_response(
                        self.session.get_messages_for_llm(),
                        system_prompt=active_prompt,
                    )
                    if _retry_response and _retry_response.strip():
                        full_response = _retry_response
                        _failures = _validate_flexible_question(full_response, self.session)
                        print(
                            f"[FlexibleMode] Retry {_attempt + 1} produced "
                            f"{'valid question' if not _failures else f'failures={_failures}'}"
                        )
                    else:
                        _failures = ["empty_retry"]
                except Exception as _retry_err:
                    print(f"[FlexibleMode] Retry {_attempt + 1} failed: {_retry_err}")
                    _failures = ["retry_error"]

            if _failures:
                full_response = _build_role_appropriate_fallback_question(self.session)
                print(f"[FlexibleMode] Using deterministic fallback question due to validation failures: {_failures}")

        # If validation replaced the streamed response, tell the frontend to swap
        # what's displayed — otherwise audio and text are out of sync.
        if full_response.strip() and full_response.strip() != _streamed_response.strip():
            print(f"[FlexibleMode] Sending llm_correction — streamed text replaced by retry/fallback")
            await self.send_json({"type": "llm_correction", "text": full_response})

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
        # Get the full response text (or None if nothing to say).
        # Use timeout as safety net — if LLM task crashes without putting sentinel,
        # we must not hang forever (deadlocks the entire WebSocket loop).
        try:
            text = await asyncio.wait_for(self.llm_queue.get(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.error("[TTS] Timed out waiting for LLM response — pipeline may be stuck")
            text = None
        try:
            await asyncio.wait_for(self.llm_queue.get(), timeout=5.0)  # drain sentinel
        except asyncio.TimeoutError:
            logger.error("[TTS] Timed out waiting for LLM sentinel")

        if text == "__SILENT_DISCARD__":
            # Transcript was silently discarded (noise, non-English, hallucination).
            # Do NOT send speaking events — the existing timer and state must
            # continue undisturbed. Just tell frontend to reopen the mic.
            await self.send_json({"type": "silent_discard"})
            return
        elif text and text.strip() and not self.session.is_cancelled():
            await self._speak(text)
        elif text and text.strip() and self.session.is_cancelled():
            # Session was cancelled (e.g. skip arrived during LLM generation).
            # Still need to fire on_speaking_done so the question timer starts
            # for the next question and the interview doesn't get stuck.
            await self.send_json({"type": "speaking_started"})
            await self.send_json({"type": "audio_end"})
            await self.send_json({"type": "speaking_ended"})
            if self.on_speaking_done and not self.session.closing_initiated:
                asyncio.create_task(self.on_speaking_done())
        elif self.session.closing_initiated:
            # Closing is initiated but the LLM returned empty/null text — which
            # is exactly how the "Q15 ended without any Thank You" bug surfaces.
            # Fall back to a hardcoded farewell so the candidate always hears a
            # proper closing before the WebSocket disconnects. Also add it to
            # the transcript as an interstitial so the saved conversation reads
            # naturally.
            fallback_closing = (
                "Thank you so much for your time and thoughtful answers today. "
                "We appreciate you completing the interview — our team will be "
                "in touch with next steps. All the best!"
            )
            print("[Interview] LLM returned empty closing text — using fallback Thank You")
            await self.send_json({
                "type": "interstitial_prompt",
                "text": fallback_closing,
                "kind": "closing_fallback",
            })
            self.session.add_interstitial_assistant_message(
                fallback_closing, kind="closing_fallback"
            )
            await self._speak(fallback_closing)
        else:
            # No text to speak — send paired events so frontend clears processing state
            await self.send_json({"type": "speaking_started"})
            await self.send_json({"type": "audio_end"})
            await self.send_json({"type": "speaking_ended"})
            if self.on_speaking_done and not self.session.closing_initiated:
                await self.on_speaking_done()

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
            # Evaluation is now persisted — notify monitor views to refresh
            await self._broadcast_evaluation_ready()
            # Signal frontend to close WebSocket
            await self.send_json({"type": "auto_disconnect"})

    # ─────────────────────────────────────────────────────────────
    # END INTERVIEW (candidate-initiated)
    # ─────────────────────────────────────────────────────────────

    async def handle_end_interview(self) -> None:
        """Handle candidate's explicit request to end the interview."""
        print("[Interview] Candidate requested end interview")
        self.session.reset_cancel()

        end_reason = self.session.closing_reason or "candidate_ended"
        if not self.session.closing_initiated:
            self.session.initiate_closing(end_reason)

        await self.send_json({
            "type": "interview_closing",
            "reason": end_reason,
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

    async def _broadcast_evaluation_ready(self) -> None:
        """Notify recruiter monitor WebSockets that the final evaluation has been
        persisted to the DB and is ready to fetch.

        Called AFTER _save_interview_results() completes so that when the monitor
        frontend re-fetches the interview via REST it gets the complete ai_evaluation.
        Without this, the monitor would only get the interim state from the earlier
        interview_ended broadcast (which fires before the DB save).
        """
        if self.connection_manager and self.session.interview_id:
            try:
                await self.connection_manager.broadcast_to_monitors(
                    str(self.session.interview_id),
                    {
                        "type": "evaluation_ready",
                        "interview_id": self.session.interview_id,
                        "question_count": self.session.question_count,
                    },
                )
            except Exception:
                pass

    def _reconcile_skill_coverage(self) -> None:
        """Post-interview reconciliation of skill_coverage_map against evaluator results.

        During the interview, per-turn fuzzy matching can mis-map evaluator topics
        to the wrong JD skill (e.g. "React" updating "React Native" instead of "React.js").
        This method walks ALL evaluator results and re-applies coverage using the
        improved matching logic, ensuring the final coverage map is accurate.

        Called once at interview end, before scoring/saving.
        """
        session = self.session
        if not session.evaluator_results or not session.skill_coverage_map:
            return

        # Collect ALL JD skills from round_budgets (canonical list).
        all_jd_skills: list = []
        _seen_lower: set = set()
        for budget in (session.round_budgets or []):
            for s in (budget.get("jd_skills") or []) + (budget.get("custom_skills") or []):
                s_lower = s.lower().strip() if s else ""
                if s and s_lower not in _seen_lower:
                    all_jd_skills.append(s)
                    _seen_lower.add(s_lower)

        if not all_jd_skills:
            return

        # Build best score per JD skill from evaluator results.
        # For each evaluator result, find the best matching JD skill.
        _ORDER = {"not_started": 0, "skipped": 0, "low": 1, "medium": 2, "covered": 3}
        corrections = 0

        # Flexible mode uses 0-10, fixed/timed uses 1-5
        def _score_to_level_flex(score: float) -> str:
            if score >= 8:
                return "covered"
            elif score >= 5:
                return "medium"
            elif score >= 1:
                return "low"
            return "not_started"

        def _score_to_level_fixed(score: float) -> str:
            if score >= 4:
                return "covered"
            elif score >= 3:
                return "medium"
            elif score >= 2:
                return "low"
            return "not_started"

        score_to_level = _score_to_level_flex if session.is_flexible else _score_to_level_fixed

        # Per-skill: accumulate the BEST level seen across all evaluator results.
        best_level_per_skill: dict = {}  # canonical skill name → best level

        for er in session.evaluator_results:
            topic = (er.get("topic") or "").strip()
            score = er.get("score")
            if not topic or not isinstance(score, (int, float)):
                continue
            level = score_to_level(float(score))
            if _ORDER.get(level, 0) == 0:
                continue  # not_started doesn't upgrade anything

            topic_lower = topic.lower().strip()

            # Find best matching JD skill for this evaluator topic.
            # Priority: exact match > fuzzy match
            matched_skill = None

            # Pass 1: exact case-insensitive
            for jd_skill in all_jd_skills:
                if jd_skill.lower().strip() == topic_lower:
                    matched_skill = jd_skill
                    break

            # Pass 2: fuzzy match via _skills_topic_match
            if not matched_skill:
                for jd_skill in all_jd_skills:
                    if session._skills_topic_match(jd_skill, topic):
                        matched_skill = jd_skill
                        break

            if not matched_skill:
                continue

            # Track best level for this skill
            current_best = best_level_per_skill.get(matched_skill, "not_started")
            if _ORDER.get(level, 0) > _ORDER.get(current_best, 0):
                best_level_per_skill[matched_skill] = level

            # Also handle additional_skills from the evaluator result
            for add_entry in (er.get("additional_skills") or []):
                add_topic = (add_entry.get("skill") or "").strip()
                add_score = add_entry.get("score", 0.0) or 0.0
                if not add_topic or not isinstance(add_score, (int, float)):
                    continue
                add_level = score_to_level(float(add_score))
                if _ORDER.get(add_level, 0) == 0:
                    continue
                add_topic_lower = add_topic.lower().strip()
                add_matched = None
                for jd_skill in all_jd_skills:
                    if jd_skill.lower().strip() == add_topic_lower:
                        add_matched = jd_skill
                        break
                if not add_matched:
                    for jd_skill in all_jd_skills:
                        if session._skills_topic_match(jd_skill, add_topic):
                            add_matched = jd_skill
                            break
                if add_matched:
                    current_best = best_level_per_skill.get(add_matched, "not_started")
                    if _ORDER.get(add_level, 0) > _ORDER.get(current_best, 0):
                        best_level_per_skill[add_matched] = add_level

        # Apply corrections: for each skill with a reconciled level > current map level
        for skill, reconciled_level in best_level_per_skill.items():
            canonical_key = session._resolve_skill_key(skill)
            current_level = session.skill_coverage_map.get(canonical_key, "not_started")
            if _ORDER.get(reconciled_level, 0) > _ORDER.get(current_level, 0):
                session.skill_coverage_map[canonical_key] = reconciled_level
                corrections += 1
                print(
                    f"[Reconcile] Corrected coverage: {canonical_key} "
                    f"{current_level} → {reconciled_level}"
                )

        if corrections > 0:
            print(f"[Reconcile] Fixed {corrections} skill coverage mismatches")
        else:
            print("[Reconcile] Skill coverage map verified — no corrections needed")

    async def _save_interview_results(self) -> None:
        """Evaluate all Q&A pairs and save final results to DB."""
        session = self.session
        if not session.interview_id or not session.tenant_id:
            print("[Save] No interview context, skipping")
            return

        self._save_results_started = True

        # ── Reconcile skill coverage before scoring ─────────────────────
        # Per-turn fuzzy matching can mis-map evaluator topics to wrong JD skills.
        # Re-walk all evaluator results and correct the coverage map so final
        # scores reflect what was actually discussed.
        try:
            self._reconcile_skill_coverage()
        except Exception as _recon_err:
            print(f"[Reconcile] Error (non-fatal): {_recon_err}")

        # ── Drain pending background sentiment tasks ──────────────────
        # Sentiment analysis runs as fire-and-forget per turn. Without waiting,
        # _save_interview_results reads session.sentiment_results before the
        # last few tasks complete → Sentiment tab shows empty/incomplete data.
        # Await all pending tasks with a 10s timeout (typical: 1-3s per call).
        if self._pending_sentiment_tasks:
            pending = [t for t in self._pending_sentiment_tasks if not t.done()]
            if pending:
                print(f"[Save] Waiting for {len(pending)} pending sentiment tasks...")
                try:
                    await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=10.0)
                    print(f"[Save] Sentiment tasks completed — {len(self.session.sentiment_results)} results available")
                except asyncio.TimeoutError:
                    print(f"[Save] Sentiment tasks timed out after 10s — saving with {len(self.session.sentiment_results)} results")
            self._pending_sentiment_tasks.clear()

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
                        evaluation = await asyncio.wait_for(
                            self.llm.evaluate_response(
                                question=question,
                                response=response,
                                position=session.position,
                                experience_level=session.experience_level,
                            ),
                            timeout=30.0,
                        )
                        evaluations.append({
                            "question": question,
                            "response": response,
                            "evaluation": evaluation,
                        })
                        if isinstance(evaluation.get("overall"), (int, float)):
                            overall_scores.append(evaluation["overall"])
                        print(f"[Eval] Pair {pair_idx + 1}/{len(pairs)}: score={evaluation.get('overall', 'N/A')}")
                    except asyncio.TimeoutError:
                        print(f"[Eval] Pair {pair_idx + 1} timed out after 30s — skipping")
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
                # 60s timeout: the OpenAI SDK default is 600s (10 min) which causes
                # status to stay "in_progress" for 10 minutes if the API is slow.
                interview_summary = await asyncio.wait_for(
                    self.llm.generate_interview_summary(
                        position=session.position or "General",
                        experience_level=session.experience_level or "",
                        candidate_name=session.candidate_name or "",
                        round_scores=round_scores if round_scores else [],
                        total_questions=session.question_count,
                        duration_minutes=round(session.get_elapsed_minutes(), 1),
                        jd_skills=session.jd_skills or None,
                        candidate_skills=session.candidate_skills,
                    ),
                    timeout=60.0,
                )
                print(f"[Summary] recommendation={interview_summary.get('hiring_recommendation', 'N/A')}")
            except asyncio.TimeoutError:
                print("[Summary] Timed out after 60s — skipping summary")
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
                    "High" if avg >= 8 else
                    "Medium" if avg >= 5 else
                    "Low" if avg > 0 else "Not Covered"
                )
                del data["total_score"], data["scores"]  # remove working fields
            # Also include skills that were skipped (low coverage from map)
            for skill, cov_level in (session.skill_coverage_map or {}).items():
                if skill not in cluster_evaluations and cov_level in ("low", "not_started"):
                    cluster_evaluations[skill] = {
                        "questions_asked": 0,
                        "avg_score": 0,
                        "coverage": "Not Covered",
                    }

            # ── Build cluster_insights from round_budgets + cluster_evaluations ──
            # Use round_budgets (not rounds_config) — budgets have resolved jd_skills
            # including fallback to session.jd_skills / session.jd_nice_to_have_skills
            # when the round config didn't explicitly list skills.
            def _band_from_score(s: float) -> str:
                if s >= 80: return "High"
                if s >= 50: return "Medium"
                if s > 0: return "Low"
                return "Not Covered"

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
            # Flexible mode: LLM returns 0–10 directly (document spec) — use as-is.
            # Fixed/timed mode: LLM returns 1–5 — convert via discrete map so scores
            # land in the correct bands: Not Covered=0, Low=2-4, Medium=5-7, High=8-10.
            # (Linear formula puts score 4 at 7.5 = Medium band — discrete map fixes this.)
            _TIMED_SCORE_MAP = {1: 0.0, 2: 3.0, 3: 6.0, 4: 8.5, 5: 10.0}

            # _topic_score_notes: topic → list of (score_010, note) tuples
            # Keeps score and note together so explainability note always matches
            # the evaluation that produced the final score.
            _topic_score_notes: dict[str, list] = {}
            for er in (session.evaluator_results or []):
                _t = er.get("topic", "").strip().lower()
                _s_raw = er.get("score")
                if not _t or not isinstance(_s_raw, (int, float)):
                    continue
                if session.is_flexible:
                    # 0–10 from LLM directly — clamp for safety
                    s010 = max(0.0, min(10.0, float(_s_raw)))
                else:
                    # 1–5 from LLM — convert to 0–10
                    s010 = _TIMED_SCORE_MAP.get(int(_s_raw), max(0.0, min(10.0, (float(_s_raw) - 1) / 4 * 10)))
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
                    # Exact match first; then case-insensitive fallback so "Python" in the
                    # cluster config still finds "python" stored in skill_coverage_map.
                    cov_level = session.skill_coverage_map.get(skill)
                    if cov_level is None:
                        _sl_ci = sl  # already skill.lower().strip()
                        for _k, _v in session.skill_coverage_map.items():
                            if _k.lower().strip() == _sl_ci:
                                cov_level = _v
                                break
                    return _cov_score.get(cov_level or "not_started", 0.0)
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

                    Uses unified labels: High (≥80), Medium (≥50), Low (>0), Not Covered (0).
                    Fixed/timed mode: None → "Not Covered" (skill was never evaluated).
                    """
                    if sc is None:
                        return "Not Covered"
                    if sc == 0.0:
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
                        _pri_num = int(c.get("priority", 1))
                        _PRI_LABEL = {3: "High", 2: "Medium", 1: "Low"}
                        entries.append({
                            "cluster_name": c.get("name", ""),
                            "priority": _pri_num,
                            "priority_label": _PRI_LABEL.get(_pri_num, "Low" if _pri_num <= 1 else "High" if _pri_num >= 3 else "Medium"),
                            "band_score": round(c_score * 10, 1) if c_score is not None else None,
                            "band": _to_band(c_score) if c_score is not None else "Not Covered",
                            "skill_scores": rows,
                            "evaluated": eval_count,
                            "total": len(c_skills),
                            "cluster_note": c_note,
                            "_c_score": c_score,
                        })
                    # Document spec: Cluster 1 (highest priority) gets the MOST weight.
                    # For N evaluated clusters, sort by priority ascending and assign
                    # descending ranks: rank 1 → weight N, rank 2 → weight N-1, ..., rank N → weight 1.
                    # Weight_i = (N+1-rank_i) / sum(1..N)
                    # Example (3 clusters): 3/6=50%, 2/6=33%, 1/6=17%  (Cluster 1 → 50%)
                    evaluated = [e for e in entries if e["_c_score"] is not None]
                    n = len(evaluated)
                    for e in entries:
                        e["weight"] = 0.0  # default for unevaluated
                    if n > 0:
                        total_weight = n * (n + 1) // 2  # sum(1..N)
                        # Sort descending by priority so P3 (highest) gets most weight
                        sorted_eval = sorted(evaluated, key=lambda e: e["priority"], reverse=True)
                        for rank, e in enumerate(sorted_eval, 1):
                            inv_rank = n + 1 - rank  # P3 → rank 1 → inv_rank N (most weight)
                            e["weight"] = round(inv_rank / total_weight * 100, 1)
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
                        "priority_label": "Low",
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

            # ── Fallback cluster_insights when the scoring loop produced nothing ──
            # Covers two cases:
            #   (a) interview has no rounds_config → round_budgets is empty → loop never ran
            #   (b) round_budgets exist but all clusters had no skills (empty jd_skills + empty
            #       cluster config) → all sec_score values are None → _section_results is empty
            # In either case, derive a minimal cluster view from evaluator_results (most reliable)
            # or from skill_coverage_map (fallback when LLM evaluations are also missing).
            if not cluster_insights and not _section_results and session.is_flexible:
                _cov_score_map = {"covered": 8.5, "medium": 6.0, "low": 3.0, "not_started": 0.0}
                # Prefer LLM-scored evaluator results (0-10 scale, already in _skill_score_010)
                _fb_source: dict[str, float] = {
                    sk: sc for sk, sc in _skill_score_010.items() if sc > 0
                }
                # Secondary: use skill_coverage_map for skills the LLM never directly scored
                if not _fb_source:
                    for _sk, _cov in (session.skill_coverage_map or {}).items():
                        _sc = _cov_score_map.get(_cov, 0.0)
                        if _sc > 0:
                            _fb_source[_sk.lower().strip()] = _sc
                if _fb_source:
                    _fb_rows = [
                        {
                            "skill": sk,
                            "score": round(sc * 10, 1),
                            "band": _to_band(sc),
                            "note": _skill_best_note.get(sk, ""),
                        }
                        for sk, sc in sorted(_fb_source.items(), key=lambda kv: kv[1], reverse=True)
                    ]
                    _fb_scores_010 = [sc for sc in _fb_source.values()]
                    _fb_c_score = round(sum(_fb_scores_010) / len(_fb_scores_010), 3)
                    cluster_insights = [{
                        "cluster_name": "Overall",
                        "priority": 1,
                        "weight": 100.0,
                        "band_score": round(_fb_c_score * 10, 1),
                        "band": _to_band(_fb_c_score),
                        "skill_scores": _fb_rows,
                        "evaluated": len(_fb_rows),
                        "total": len(_fb_rows),
                        "cluster_note": "",
                        "category": "mth",
                        "section_name": "Technical",
                        "section_pct": 100,
                    }]
                    _section_results["mth"] = {
                        "score_010": _fb_c_score,
                        "pct": 100,
                        "name": "Technical",
                    }
                    print(f"[Save] Fallback cluster_insights built from {len(_fb_rows)} evaluated skills "
                          f"(cluster_score={round(_fb_c_score * 10, 1)})")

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

            # Step 4b: Performance note for highest-priority cluster (document spec).
            # "Clear note: Strong performance on the highest priority cluster"
            # Only for flexible mode — gives recruiter a quick summary insight.
            performance_note = ""
            if session.is_flexible and cluster_insights:
                _mth_top = [c for c in cluster_insights if c.get("category") == "mth" and c.get("priority") is not None]
                if _mth_top:
                    # Highest priority number = highest importance (P3=High, P2=Medium, P1=Low)
                    _top_c = max(_mth_top, key=lambda c: c.get("priority", 0))
                    _top_band = _top_c.get("band", "")
                    _top_name = _top_c.get("cluster_name", "highest priority cluster")
                    if _top_band == "High":
                        performance_note = f"Strong performance on the highest priority cluster ({_top_name})"
                    elif _top_band == "Medium":
                        performance_note = f"Moderate performance on the highest priority cluster ({_top_name})"
                    elif _top_band == "Low":
                        performance_note = f"Low performance on the highest priority cluster ({_top_name}) — key skills need improvement"
                    else:
                        performance_note = f"Skills not covered in the highest priority cluster ({_top_name}) — critical skills not demonstrated"

            # Prefer capability_score (cluster-weighted, spec-aligned) as the primary
            # final score. The old avg_score formula is a per-round raw average that
            # doesn't reflect the cluster/section weighting described in the spec.
            # Fall back to avg_score only when capability_score is unavailable (0).
            # NOTE: avg_score initialises to None, not 0 — `not avg_score` catches both.
            if capability_score > 0:
                avg_score = capability_score
            elif not avg_score:
                avg_score = 0.0

            # Step 4c: Candidate summary, strengths/weaknesses, narrative insight
            # (flexible mode only — spec: Final Evaluation Report Generation)
            candidate_summary = None
            report_strengths: list = []
            report_weaknesses: list = []
            narrative_insight = ""

            if session.is_flexible:
                # Candidate summary — snapshot of who was interviewed
                candidate_summary = {
                    "name": session.candidate_name or "",
                    "role": session.position or "",
                    "mode": "Conversational",
                    "duration_minutes": round(session.get_elapsed_minutes(), 1),
                }

                # Strengths/weaknesses — derived from skill_scores across all cluster_insights
                _seen_skills: set = set()
                for _ci in cluster_insights:
                    for _sk in (_ci.get("skill_scores") or []):
                        _sk_name = _sk.get("skill", "")
                        _sk_band = _sk.get("band", "")
                        _sk_score = _sk.get("score")
                        if not _sk_name or _sk_name in _seen_skills:
                            continue
                        _seen_skills.add(_sk_name)
                        entry = {
                            "skill": _sk_name,
                            "band": _sk_band,
                            "score": _sk_score,
                            "note": _sk.get("note", ""),
                        }
                        if _sk_band in ("Strong", "Proficient"):
                            report_strengths.append(entry)
                        elif _sk_band in ("Developing", "Weak", "Not Covered"):
                            report_weaknesses.append(entry)
                report_strengths.sort(key=lambda x: (x.get("score") or 0), reverse=True)
                report_weaknesses.sort(key=lambda x: (x.get("score") or 0))

                # LLM-generated narrative insight paragraph (60s timeout)
                try:
                    narrative_insight = await asyncio.wait_for(
                        self.llm.generate_narrative_insight(
                            candidate_name=session.candidate_name or "",
                            position=session.position or "",
                            experience_level=session.experience_level or "",
                            capability_score=capability_score,
                            section_scores=section_scores_summary,
                            strengths=report_strengths,
                            weaknesses=report_weaknesses,
                            performance_note=performance_note,
                            duration_minutes=round(session.get_elapsed_minutes(), 1),
                        ),
                        timeout=60.0,
                    )
                    print(f"[Narrative] Generated: {narrative_insight[:80]}...")
                except asyncio.TimeoutError:
                    print("[Narrative] Timed out after 60s — skipping narrative insight")
                except Exception as _ne:
                    print(f"[Narrative] Error generating narrative insight: {_ne}")

            # ── Back-fill question history with scores from evaluator (Req 17) ──
            for qh in session.question_history:
                if qh.get("response_type") == "answered" and qh.get("score") is None:
                    q_num = qh.get("question_number", 0)
                    for er in (session.evaluator_results or []):
                        if er.get("question_number") == q_num:
                            qh["score"] = er.get("score")
                            # Only overwrite pre-filled topic if evaluator returned non-empty
                            qh["topic"] = er.get("topic") or qh.get("topic") or ""
                            break

            # ── Build v2 batch evaluation artifacts ─────────────────────
            # Wrapped in try/except so a v2 helper failure NEVER kills the
            # v1 save — the interview_summary, strengths, weaknesses,
            # cluster_insights, sentiment, etc. must always be persisted.
            _coverage_trail = None
            _skill_score_cards = None
            _scoring_formula = None
            _question_groups = None
            _v2_ok = False
            try:
                _coverage_trail = self._build_coverage_trail(
                    evaluator_results=session.evaluator_results,
                    question_history=session.question_history,
                    skill_coverage_map=session.skill_coverage_map,
                )
                _skill_score_cards = self._build_skill_score_cards(
                    evaluator_results=session.evaluator_results,
                    question_history=session.question_history,
                    skill_coverage_map=session.skill_coverage_map,
                    skill_priority_map=session.skill_priority_map,
                    skill_cluster_map=session.skill_cluster_map,
                )
                _scoring_formula = self._build_scoring_formula(
                    section_scores=section_scores_summary,
                    cluster_insights=cluster_insights,
                    capability_score=capability_score,
                )
                _question_groups = self._build_question_groups(
                    question_history=session.question_history,
                )
                _v2_ok = True
            except Exception as _v2_err:
                print(f"[Save] v2 batch helpers failed (non-fatal, v1 data preserved): {_v2_err}")

            ai_evaluation = {
                "candidate_summary": candidate_summary,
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
                "performance_note": performance_note or None,
                "strengths": report_strengths if report_strengths else None,
                "weaknesses": report_weaknesses if report_weaknesses else None,
                "narrative_insight": narrative_insight or None,
                "question_history": session.question_history if session.question_history else None,
                "proctoring_summary": {
                    "risk_level": _risk_level,
                    "high_severity_count": _high_sev,
                    "total_violations": _total_viol,
                    "auto_terminated": session.closing_reason == "proctor_auto_terminate",
                },
                # ── v2 batch evaluation keys (None if helpers failed) ─────
                "evaluation_version": 2 if _v2_ok else 1,
                "coverage_trail": _coverage_trail,
                "skill_score_cards": _skill_score_cards,
                "scoring_formula": _scoring_formula,
                "question_groups": _question_groups,
            }

            from app.tenant_db import TenantDatabaseManager
            from app.services.ai_interview import AIInterviewService
            from app.services.audit import log_audit, AuditAction
            from app.utils.privacy import mask_candidate_name
            from uuid import UUID
            from sqlalchemy import text as sql_text

            # Retry loop: the transcript UPDATE and complete_interview touch the
            # same ai_interview_sessions row that periodic _save_transcript_to_db
            # and the disconnect handler may also be writing.  A short lock_timeout
            # + retry with backoff avoids blocking the event loop for 30s on the
            # default pool timeout.
            _MAX_SAVE_RETRIES = 3
            for _save_attempt in range(1, _MAX_SAVE_RETRIES + 1):
              try:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    session.db_name,
                    session.schema_name,
                    session.db_host,
                    session.db_port,
                    "SCHEMA" if session.schema_name else "DATABASE",
                ) as db:
                    # Short lock_timeout — fail fast and retry rather than
                    # blocking the event loop behind a concurrent transcript write.
                    try:
                        await db.execute(sql_text("SET LOCAL lock_timeout = '5s'"))
                    except Exception:
                        pass

                    service = AIInterviewService(db)

                    # Final transcript save + complete interview in ONE transaction
                    # (no intermediate commit — prevents search_path loss on pooled connections)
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
                        _cid_row = (await db.execute(
                            sql_text("SELECT candidate_id FROM ai_interview_sessions WHERE id = CAST(:id AS uuid)"),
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

                # Success — break out of retry loop
                break

              except Exception as _lock_err:
                _is_lock = "LockNotAvailable" in type(_lock_err).__name__ or "lock timeout" in str(_lock_err).lower()
                if _is_lock and _save_attempt < _MAX_SAVE_RETRIES:
                    print(f"[Save] Lock timeout on attempt {_save_attempt}/{_MAX_SAVE_RETRIES}, retrying after backoff")
                    import asyncio as _aio
                    await _aio.sleep(1.0 * _save_attempt)
                    continue
                # Not a lock error, or final attempt — re-raise to outer handler
                raise

            print(f"[Save] Done: score={avg_score}, evals={len(evaluations)}, rounds={len(round_scores)}")
            self._save_results_completed = True

            # Flush buffered AI usage records for this interview session
            tracker = get_tracker()
            if tracker:
                await tracker.flush_interview_session(session.session_id)

        except Exception as e:
            import traceback
            print(f"[Save] Error in _save_interview_results: {e}")
            traceback.print_exc()
            # ── Fallback save: mark interview completed even when scoring failed ──
            # Ensures the session never stays stuck in in_progress after the WS closes.
            # We build a minimal ai_evaluation from whatever was accumulated in memory
            # (evaluator_results, skill_coverage_map, question_history) so recruiters
            # still see the transcript, skill coverage, and Q&A data even if cluster
            # scoring or LLM-generated insights failed.
            try:
                from app.tenant_db import TenantDatabaseManager
                from app.services.ai_interview import AIInterviewService
                from uuid import UUID

                # Build minimal evaluation from in-memory session data.
                # Keep it simple — no complex transforms, no variable references that
                # might not exist if the error happened early in the scoring block.
                _fb_er = getattr(session, "evaluator_results", None) or []
                _fallback_eval: Dict[str, Any] = {
                    "skill_coverage_map": getattr(session, "skill_coverage_map", None),
                    "question_history": getattr(session, "question_history", None),
                    "total_questions": getattr(session, "question_count", 0),
                    "closing_reason": getattr(session, "closing_reason", None),
                    "evaluations": [
                        {
                            "question": er.get("question", ""),
                            "response": er.get("response", ""),
                            "evaluation": {
                                "overall": er.get("score", 3),
                                "topic": er.get("topic", "general"),
                                "strength": er.get("strength", "average"),
                                "brief_note": er.get("one_line_note", ""),
                            },
                        }
                        for er in _fb_er
                    ],
                    "_save_error": str(e)[:500],
                }
                # Best-effort cluster_insights from evaluator_results — gives the
                # Evaluation tab something to show even when the main scoring path failed.
                try:
                    _is_flex = getattr(session, "is_flexible", False)
                    if _fb_er and _is_flex:
                        _fb_skill_scores: Dict[str, float] = {}
                        for _er in _fb_er:
                            _t = (_er.get("topic") or "").strip()
                            _s = _er.get("score")
                            if not _t or not isinstance(_s, (int, float)):
                                continue
                            _s010 = max(0.0, min(10.0, float(_s)))
                            if _t not in _fb_skill_scores or _s010 > _fb_skill_scores[_t]:
                                _fb_skill_scores[_t] = _s010
                        if _fb_skill_scores:
                            _BAND = lambda s: (
                                "Strong" if s >= 8 else "Proficient" if s >= 6
                                else "Developing" if s >= 4 else "Weak"
                            )
                            _fb_rows = [
                                {"skill": sk, "score": round(sc * 10, 1), "band": _BAND(sc), "note": ""}
                                for sk, sc in sorted(_fb_skill_scores.items(), key=lambda kv: kv[1], reverse=True)
                            ]
                            _avg010 = sum(_fb_skill_scores.values()) / len(_fb_skill_scores)
                            _fallback_eval["cluster_insights"] = [{
                                "cluster_name": "Overall",
                                "priority": 1,
                                "weight": 100.0,
                                "band_score": round(_avg010 * 10, 1),
                                "band": _BAND(_avg010),
                                "skill_scores": _fb_rows,
                                "evaluated": len(_fb_rows),
                                "total": len(_fb_rows),
                                "cluster_note": "",
                                "category": "mth",
                                "section_name": "Technical",
                                "section_pct": 100,
                            }]
                            _fallback_eval["section_scores"] = {
                                "mth": {
                                    "score": round(_avg010 * 10, 1),
                                    "band": _BAND(_avg010),
                                    "section_pct": 100,
                                    "section_name": "Technical",
                                }
                            }
                            _fallback_score = round(_avg010 * 10, 1)
                            _fallback_eval["capability_score"] = _fallback_score if _fallback_score > 0 else None
                except Exception:
                    pass  # cluster_insights just won't be in the fallback

                _fb_score_final = _fallback_eval.get("capability_score") or 0.0
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    session.db_name,
                    session.schema_name,
                    session.db_host,
                    session.db_port,
                    "SCHEMA" if session.schema_name else "DATABASE",
                ) as _fb_db:
                    _fb_service = AIInterviewService(_fb_db)
                    await _fb_service.complete_interview(
                        interview_id=UUID(session.interview_id),
                        tenant_id=UUID(session.tenant_id),
                        score=_fb_score_final,
                        ai_evaluation=_fallback_eval,
                    )
                    print(f"[Save] Fallback save completed for interview {session.interview_id} "
                          f"(score={_fb_score_final})")
            except Exception as _fb_err:
                print(f"[Save] Fallback save also failed: {_fb_err}")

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
                    # Deliberate end — run the full evaluation pipeline so the report
                    # has cluster_insights, section_scores, capability_score,
                    # interview_summary (key_strengths, key_concerns, training_suggestions).
                    if self._save_results_completed:
                        # Normal TTS path already finished — nothing to do.
                        print("[Disconnect] Full save already completed, skipping")
                        return
                    if self._save_results_started:
                        # _save_interview_results is in-flight (started but not done yet).
                        # It runs in the pipeline task independently of the WS connection,
                        # so it will complete on its own — don't duplicate it.
                        print("[Disconnect] Full save in progress, skipping duplicate")
                        return
                    # _save_interview_results was never started (e.g. WS dropped while
                    # TTS was still speaking, before the pipeline reached the save step).
                    # Run it now so the full evaluation is computed and stored.
                    try:
                        print("[Disconnect] Running full evaluation pipeline on disconnect")
                        await self._save_interview_results()
                        print("[Disconnect] Full save succeeded")
                        # Broadcast completion — full save handles the DB write
                        if self.connection_manager and session.interview_id:
                            try:
                                await self.connection_manager.broadcast_to_monitors(
                                    session.interview_id,
                                    {
                                        "type": "interview_complete",
                                        "reason": session.closing_reason,
                                        "question_count": session.question_count,
                                        "score": None,  # full save sets this in DB
                                    },
                                )
                            except Exception:
                                pass
                        return
                    except Exception as _full_save_err:
                        print(f"[Disconnect] Full save failed, falling back to partial: {_full_save_err}")

                    # Fallback: full save failed — persist partial data so the
                    # interview is at least marked completed with what we have.
                    ai_evaluation["partial"] = False
                    service = AIInterviewService(db)
                    await service.complete_interview(
                        interview_id=UUID(session.interview_id),
                        tenant_id=UUID(session.tenant_id),
                        score=avg_score,
                        ai_evaluation=ai_evaluation,
                    )
                    print(
                        f"[Disconnect] Fallback partial COMPLETED: score={avg_score}, "
                        f"reason={session.closing_reason}, evaluations={len(evaluations)}"
                    )
                    # Notify recruiter monitors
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
