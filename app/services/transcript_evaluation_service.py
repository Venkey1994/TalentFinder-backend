"""
Transcript-Based Multi-Agent Evaluation Service

At interview completion, uses the SAVED transcript to run multiple parallel
GPT-4o-mini agents that compute fresh, accurate evaluation data:

  Agent 1: Per-Question Evaluation — scores each Q&A pair (0-10)
  Agent 2: Sentiment Analysis — emotional state per turn
  Agent 3: Interview Summary — recommendation + narrative

Deterministic scoring (no LLM) then computes:
  - Skill coverage map
  - Cluster evaluations & insights
  - Section scores (priority-weighted)
  - Capability score (0-100)
  - Strengths / weaknesses
"""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from openai import AsyncOpenAI

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════
# PROMPTS
# ═══════════════════════════════════════════════════════════════════════════

BATCH_EVALUATION_PROMPT_FLEXIBLE = """You are a senior technical interviewer evaluating a CONVERSATIONAL interview.

Role: {position}
Experience Level: {experience_level}
Interview Mode: Conversational (no time limit, adaptive depth)

Skills being assessed: {skills_list}

Below is the COMPLETE interview transcript. Evaluate EACH question-answer pair.

TRANSCRIPT:
{transcript_text}

For EACH Q&A pair, determine:
- "question_number": sequential number starting from 1
- "question": the interviewer's question (abbreviated if long, max 200 chars)
- "response": the candidate's answer (abbreviated if long, max 200 chars)
- "topic": MUST be one of the skills listed above, copied VERBATIM (character-for-character, including any typos or unusual spellings). The JSON schema enforces this as an enum — returning a different string will fail validation. Pick the closest skill from the list even if the question covers something slightly different.
- "score": 0-10 decimal score:
  0: not addressed at all (no response / candidate didn't answer at all)
  1-4 (Low): weak or surface-level understanding — ALSO USE THIS for skipped questions and "I don't know" responses (score 2)
  5-7 (Medium): reasonable knowledge, main concepts addressed
  8-10 (High): strong understanding with depth and real-world experience
- "strength": "strong" (score >= 8), "average" (score 5-7), or "weak" (score < 5)
- "one_line_note": one sentence explaining the score
- "response_type": "answered" if candidate gave a substantive response, "skipped" if they said skip/pass or skipped the question, "idk" if they said "I don't know" or similar ("not sure", "no idea", "I'm not familiar with this")
- "question_intent": classify the PURPOSE of each question:
  * "explore" — a main/initial question introducing a NEW skill topic for the first time
  * "follow_up" — a follow-up on the SAME skill, asking for more detail, clarification, or a related aspect. Detected by references like "you mentioned", "earlier you said", "going back to", "building on that", or continuing the same topic
  * "probe" — asking the candidate to elaborate, expand, or explain further on the same skill. Detected by phrases like "tell me more", "elaborate", "explain that", "in more detail", "expand on", "can you give an example"
  * "deep_dive" — an advanced/architectural question on the same skill testing deep understanding. Detected by topics like system design, architecture, trade-offs, scalability, edge cases, performance optimization, or "how would you handle X at scale"

Question Intent Rules (Conversational Mode):
1. The FIRST question about any skill is always "explore" (main question)
2. Subsequent questions on the SAME skill should be classified as "follow_up", "probe", or "deep_dive" based on the question content
3. When the topic CHANGES to a different skill, it becomes "explore" again
4. A skill can have this typical progression: explore → follow_up → probe → deep_dive
5. Multiple follow-ups and probes are common in conversational mode

SKIP / I-DON'T-KNOW SCORING RULES (IMPORTANT — applies to ALL experience levels):
- If the candidate's response is the literal marker "[SKIPPED]" → they clicked "Next Q" / skipped without speaking. Set response_type="skipped", score in 1-3 range (Low band). NEVER score > 4. NEVER score 0 — "[SKIPPED]" is always Low, not Not-Covered.
- If the candidate said "skip", "pass", "next question", "move on" → set response_type="skipped", score in 1-3 range (Low band). NEVER score > 4.
- If the candidate said "I don't know", "not sure", "no idea", "never used", "I'm not familiar" → set response_type="idk", score in 1-3 range (Low band). NEVER score > 4.
- These responses mean the candidate could NOT demonstrate the skill → coverage for that skill is LOW, not "not_started" (they were asked, they just couldn't answer).
- Only use score=0 if the candidate gave NO response at all (silence, disconnected, no transcript entry).

Calibration for {experience_level} level:
- Junior/Entry: Score generously for correct direction. 7+ for solid fundamental understanding.
- Mid-level: Expect applied knowledge. 7+ for practical depth and real-world context.
- Senior/Lead: Expect deep expertise and trade-off awareness. 7+ only for strong depth.

Return ONLY a valid JSON object:
{{"evaluations": [
  {{"question_number": 1, "question": "...", "response": "...", "topic": "exact skill name", "score": 0.0, "strength": "strong|average|weak", "one_line_note": "...", "response_type": "answered|skipped|idk", "question_intent": "explore|follow_up|probe|deep_dive"}},
  ...
]}}"""


BATCH_EVALUATION_PROMPT_TIMED = """You are a senior technical interviewer evaluating a TIMED interview.

Role: {position}
Experience Level: {experience_level}
Interview Mode: Timed (fixed time per question, structured rounds)

Skills being assessed: {skills_list}

Below is the COMPLETE interview transcript. Evaluate EACH question-answer pair.

TRANSCRIPT:
{transcript_text}

For EACH Q&A pair, determine:
- "question_number": sequential number starting from 1
- "question": the interviewer's question (abbreviated if long, max 200 chars)
- "response": the candidate's answer (abbreviated if long, max 200 chars)
- "topic": MUST be one of the skills listed above, copied VERBATIM (character-for-character, including any typos or unusual spellings). The JSON schema enforces this as an enum — returning a different string will fail validation. Pick the closest skill from the list even if the question covers something slightly different.
- "score": 0-10 decimal score:
  0: not addressed at all (no response / candidate didn't answer at all)
  1-4 (Low): weak or surface-level understanding — ALSO USE THIS for skipped questions and "I don't know" responses (score 2)
  5-7 (Medium): reasonable knowledge, main concepts addressed
  8-10 (High): strong understanding with depth and real-world experience
- "strength": "strong" (score >= 8), "average" (score 5-7), or "weak" (score < 5)
- "one_line_note": one sentence explaining the score
- "response_type": "answered" if candidate gave a substantive response, "skipped" if they said skip/pass or skipped the question, "idk" if they said "I don't know" or similar ("not sure", "no idea", "I'm not familiar with this")
- "question_intent": classify the PURPOSE of each question:
  * "main_question" — an independent question testing a specific skill. In timed mode, most questions are main questions targeting different skills across rounds.
  * "follow_up" — a brief follow-up on the SAME skill immediately after a main question. In timed mode, follow-ups only occur when the candidate's initial answer was weak (score <= 3) or incomplete. There is at most ONE follow-up per main question. Detected by: same skill as previous question AND references to the previous answer.

Question Intent Rules (Timed Mode):
1. Most questions are "main_question" — independent questions testing different skills
2. A "follow_up" ONLY occurs immediately after a "main_question" on the SAME skill when the previous answer was weak or incomplete
3. There is NEVER more than 1 follow-up per main question
4. There are NO "probe" or "deep_dive" questions in timed mode
5. When the topic changes, it is always a new "main_question"

SKIP / I-DON'T-KNOW SCORING RULES (IMPORTANT — applies to ALL experience levels):
- If the candidate's response is the literal marker "[SKIPPED]" → they clicked "Next Q" / skipped without speaking. Set response_type="skipped", score in 1-3 range (Low band). NEVER score > 4. NEVER score 0 — "[SKIPPED]" is always Low, not Not-Covered.
- If the candidate said "skip", "pass", "next question", "move on" → set response_type="skipped", score in 1-3 range (Low band). NEVER score > 4.
- If the candidate said "I don't know", "not sure", "no idea", "never used", "I'm not familiar" → set response_type="idk", score in 1-3 range (Low band). NEVER score > 4.
- These responses mean the candidate could NOT demonstrate the skill → coverage for that skill is LOW, not "not_started" (they were asked, they just couldn't answer).
- Only use score=0 if the candidate gave NO response at all (silence, disconnected, no transcript entry).

Calibration for {experience_level} level:
- Junior/Entry: Score generously for correct direction. 7+ for solid fundamental understanding.
- Mid-level: Expect applied knowledge. 7+ for practical depth and real-world context.
- Senior/Lead: Expect deep expertise and trade-off awareness. 7+ only for strong depth.

Return ONLY a valid JSON object:
{{"evaluations": [
  {{"question_number": 1, "question": "...", "response": "...", "topic": "exact skill name", "score": 0.0, "strength": "strong|average|weak", "one_line_note": "...", "response_type": "answered|skipped|idk", "question_intent": "main_question|follow_up"}},
  ...
]}}"""

BATCH_SENTIMENT_PROMPT = """You are an expert in behavioral psychology analyzing a candidate's emotional state during a technical interview.

Below is the COMPLETE interview transcript. For EACH candidate response, analyze their emotional state based on HOW they answered (not correctness).

TRANSCRIPT:
{transcript_text}

Signals to look for:
- Confidence: Direct answers, assertive language, specific details vs hedging ("I think maybe")
- Nervousness: Filler words ("um", "uh"), short/rushed answers, topic avoidance
- Engagement: Elaboration, enthusiasm, connecting to experience
- Frustration: Defensive tone, dismissive responses
- Hesitation: Incomplete thoughts, backtracking

For EACH candidate response, return:
- "turn": sequential turn number (1, 2, 3...)
- "confidence": 1-5 (1=very uncertain, 5=very confident)
- "nervousness": 1-5 (1=calm, 5=very nervous)
- "engagement": 1-5 (1=disengaged, 5=highly engaged)
- "dominant_emotion": one of "confident", "nervous", "engaged", "hesitant", "frustrated", "calm", "enthusiastic"
- "brief_note": one sentence about emotional state

Return ONLY valid JSON:
{{"sentiment_timeline": [
  {{"turn": 1, "confidence": 3, "nervousness": 2, "engagement": 4, "dominant_emotion": "confident", "brief_note": "..."}},
  ...
],
"sentiment_summary": {{
  "avg_confidence": 0.0,
  "avg_nervousness": 0.0,
  "avg_engagement": 0.0,
  "total_turns_analyzed": 0,
  "overall_emotional_arc": "one sentence describing the emotional journey"
}}
}}"""

INTERVIEW_SUMMARY_PROMPT = """You are a senior hiring panel member reviewing a completed technical interview.

Role: {position}
Experience Level: {experience_level}
Duration: {duration_minutes} minutes
Total Questions: {total_questions}

Per-skill performance:
{skill_scores_text}

Overall Score: {overall_score}/100

Write a comprehensive evaluation:

1. hiring_recommendation: STRONG_YES (score>=80), YES (>=65), MAYBE (>=50), NO (<50)
2. confidence: your confidence in the recommendation (high/medium/low)
3. summary: 2-3 paragraph evaluation covering technical competency, strengths, and concerns
4. key_strengths: list of 3-5 specific strengths demonstrated
5. key_concerns: list of 2-3 areas of concern or gaps
6. narrative_insight: 2-3 sentence professional summary suitable for a recruiter report

Return ONLY valid JSON:
{{
  "hiring_recommendation": "STRONG_YES|YES|MAYBE|NO",
  "confidence": "high|medium|low",
  "summary": "evaluation paragraph",
  "key_strengths": ["strength1", "strength2", "strength3"],
  "key_concerns": ["concern1", "concern2"],
  "narrative_insight": "2-3 sentence summary"
}}"""


VERIFICATION_PROMPT = """You are a senior QA auditor re-verifying an AI-generated interview evaluation against the raw transcript.

Your job: detect errors in scoring, skill attribution, coverage, and summary. If you find discrepancies, return corrections. If everything looks right, return empty corrections.

=== RAW TRANSCRIPT ===
{transcript_text}

=== CURRENT EVALUATION ===
Skills being assessed: {skills_list}
Overall Capability Score: {capability_score}/100
Hiring Recommendation: {hiring_recommendation}

Per-skill scores (0-10):
{skill_scores_text}

Per-question evaluations:
{evaluations_text}

Cluster insights:
{cluster_insights_text}

=== VERIFICATION CRITERIA ===
1. **Score accuracy**: Are the per-question scores consistent with the quality of the responses shown in the transcript? A vague one-liner should not get 8+; a detailed, accurate, demonstrated-experience answer should not get <4.
2. **Skill attribution**: Is each Q&A correctly attributed to the skill it actually tests? (e.g., a REST API question should not be tagged as "Python framework")
3. **Coverage accuracy**: Apply these rules STRICTLY:
   - If the candidate gave a substantive answer demonstrating the skill → coverage is "covered" (high), "medium", or "low" depending on depth
   - If the candidate SKIPPED the question (said "skip", "pass", "next") → coverage is "low" (NOT "not_started"). They were asked, they declined.
   - If the candidate said "I don't know" / "not sure" / "never used" / "I'm not familiar" → coverage is "low" (NOT "not_started"). They were asked, they couldn't answer.
   - Only mark "not_started" if the skill was NEVER asked about in the transcript.
   - A skill never shown in the transcript but in the config → "not_started".
4. **Skip/IDK score ceiling**: A skipped question or "I don't know" response must have score ≤ 3. If the initial evaluator scored it higher, flag it as an error.
5. **Capability score**: Does the final capability score match the weighted average of clusters? If skills were discussed and scored but the cluster shows 0, there is a matching bug and the capability score is wrong.
6. **Hiring recommendation**: Does it align with the actual evidence? (STRONG_YES ≥80, YES ≥65, MAYBE ≥50, NO <50)
7. **Summary/strengths/concerns**: Are they fact-based from the transcript, not hallucinated? Do NOT list a skill as a strength if the candidate skipped or said "I don't know" for it.

Return ONLY valid JSON with this structure. Include keys ONLY if you found errors to correct:

{{
  "verified": true | false,
  "issues_found": ["short description of each issue, or empty if none"],
  "corrections": {{
    "capability_score": <number 0-100 if incorrect>,
    "capability_score_reasoning": "<corrected reasoning if changed>",
    "hiring_recommendation": "STRONG_YES|YES|MAYBE|NO if incorrect",
    "skill_score_overrides": {{ "<skill name>": <0-10 corrected score>, ... }},
    "coverage_overrides": {{ "<skill name>": "covered|medium|low|not_started", ... }},
    "cluster_score_overrides": {{ "<cluster name>": <0-100 corrected band_score>, ... }},
    "key_strengths_override": ["corrected strength 1", ...],
    "key_concerns_override": ["corrected concern 1", ...],
    "summary_override": "corrected narrative summary if needed"
  }},
  "notes": "brief explanation of what was corrected and why"
}}

If verification passes with no errors, return: {{ "verified": true, "issues_found": [], "corrections": {{}}, "notes": "Evaluation is accurate." }}
"""


# ═══════════════════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def _is_silence_or_closing_prompt(content: str) -> bool:
    """Non-question assistant utterances: silence prompts and closing
    thank-yous. These are emitted by Linda as meta-messages and must NOT
    be treated as questions by the evaluator."""
    c = (content or "").lower().strip()
    if not c:
        return True
    if c.startswith("are you there"):
        return True
    if c.startswith("thank you for taking the time") or c.startswith("thanks for taking the time"):
        return True
    # Closing wrap-up variants
    if c.startswith("thank you for speaking") or c.startswith("it was great chatting"):
        return True
    return False


def _extract_qa_pairs(transcript: List[Dict]) -> List[Dict]:
    """Extract sequential Q&A pairs from raw transcript.

    When a candidate clicks "Next Q" / skip, no user message is written to
    the transcript — just the next assistant question. Previously this
    caused skipped questions to be silently dropped from evaluation, so
    the corresponding skills were reported as "not_started" (Not Covered)
    instead of "low" (Low coverage — asked but not answered).

    Fix: whenever an assistant question is followed by another assistant
    question (with only meta-messages like "Are you there?" in between),
    emit a synthetic pair with response "[SKIPPED]". The LLM evaluation
    prompt recognizes "[SKIPPED]" as a skip signal and scores it in the
    1-3 (Low) band per SKIP SCORING RULES.
    """
    pairs = []
    current_question = None
    current_topic = None

    for entry in transcript:
        role = entry.get("role", "")
        speaker = entry.get("speaker", "")
        content = entry.get("content", entry.get("text", ""))

        if role == "assistant" or speaker == "AI":
            # Silence prompts and closing thank-yous aren't real questions —
            # don't rotate current_question on them (otherwise a genuine
            # question would lose its chance to be marked skipped).
            if _is_silence_or_closing_prompt(content):
                continue
            # If we still have an unanswered question pending, it was skipped.
            if current_question is not None:
                pairs.append({
                    "question": current_question,
                    "response": "[SKIPPED]",
                    "topic_hint": current_topic,
                })
            current_question = content
            current_topic = entry.get("topic", None)
        elif role == "user" or speaker == "CANDIDATE":
            response = content
            if current_question and response:
                pairs.append({
                    "question": current_question,
                    "response": response,
                    "topic_hint": current_topic,
                })
            current_question = None
            current_topic = None

    # Trailing unanswered question at end of transcript → skipped.
    if current_question is not None:
        pairs.append({
            "question": current_question,
            "response": "[SKIPPED]",
            "topic_hint": current_topic,
        })

    return pairs


def _format_transcript_for_prompt(qa_pairs: List[Dict]) -> str:
    """Format Q&A pairs into readable text for LLM prompts."""
    lines = []
    for i, pair in enumerate(qa_pairs, 1):
        lines.append(f"Q{i}: {pair['question']}")
        lines.append(f"A{i}: {pair['response']}")
        lines.append("")
    return "\n".join(lines)


def _collect_all_skills(
    rounds_config: List[Dict],
    round_budgets: List[Dict],
    special_instructions: str,
    jd_skills: List[str],
    skill_priority_map: Dict[str, str],
) -> Dict[str, str]:
    """Collect all skills with their priority from ALL config sources.

    Critical: Must include skills from special_instructions cluster configs,
    not just round_budgets/rounds_config. Cluster configs can have skills
    that aren't listed in jd_skills (e.g., sub-skills within a cluster).

    Returns: {skill_name: "must_have" | "nice_to_have" | "hr"}
    """
    skills: Dict[str, str] = {}

    # From skill_priority_map (most reliable)
    for skill, priority in (skill_priority_map or {}).items():
        skills[skill] = priority

    # From round_budgets (has resolved jd_skills)
    for rb in (round_budgets or []):
        rtype = rb.get("type", "")
        priority = (
            "must_have" if rtype == "must_have_skills" else
            "nice_to_have" if rtype == "nice_to_have_skills" else
            "hr"
        )
        for sk in (rb.get("jd_skills") or []) + (rb.get("custom_skills") or []):
            if sk not in skills:
                skills[sk] = priority
        for sk in (rb.get("topics") or []):
            if sk not in skills:
                skills[sk] = priority

    # From special_instructions cluster configs (mth_clusters / nth_clusters)
    # These can contain skills not in round_budgets — must be included so the
    # LLM evaluation agent knows about them AND cluster scoring can find matches.
    try:
        si_parsed = json.loads(special_instructions or "{}")
        for cluster in (si_parsed.get("mth_clusters") or []):
            for sk in (cluster.get("skills") or []):
                if sk not in skills:
                    skills[sk] = "must_have"
        for cluster in (si_parsed.get("nth_clusters") or []):
            for sk in (cluster.get("skills") or []):
                if sk not in skills:
                    skills[sk] = "nice_to_have"
    except (json.JSONDecodeError, TypeError, AttributeError):
        pass  # special_instructions is plain text or invalid — skip gracefully

    # From rounds_config
    for rc in (rounds_config or []):
        rtype = rc.get("type", "")
        priority = (
            "must_have" if rtype == "must_have_skills" else
            "nice_to_have" if rtype == "nice_to_have_skills" else
            "hr"
        )
        for sk in (rc.get("topics") or []):
            if sk not in skills:
                skills[sk] = priority

    # From jd_skills (fallback)
    for sk in (jd_skills or []):
        if sk not in skills:
            skills[sk] = "must_have"

    return skills


def _band_from_score_100(s: float) -> str:
    if s >= 80:
        return "High"
    if s >= 50:
        return "Medium"
    if s > 0:
        return "Low"
    return "Not Covered"


def _band_from_score_010(s: float) -> str:
    return _band_from_score_100(s * 10)


def _strength_band(score_100: Optional[float]) -> str:
    if score_100 is None or score_100 == 0:
        return "Not Covered"
    if score_100 >= 80:
        return "Strong"
    if score_100 >= 60:
        return "Proficient"
    if score_100 >= 40:
        return "Developing"
    return "Weak"


# ═══════════════════════════════════════════════════════════════════════════
# MAIN SERVICE
# ═══════════════════════════════════════════════════════════════════════════

class TranscriptEvaluationService:
    """Runs multiple GPT-4o-mini agents on the saved transcript to produce
    accurate, consistent evaluation data."""

    def __init__(self, openai_api_key: str, model: str = "gpt-4o-mini"):
        self.client = AsyncOpenAI(api_key=openai_api_key)
        self.model = model

    async def evaluate_transcript(
        self,
        transcript: List[Dict],
        position: str,
        experience_level: str,
        rounds_config: List[Dict],
        round_budgets: List[Dict],
        special_instructions: str,
        jd_skills: List[str],
        skill_priority_map: Dict[str, str],
        candidate_name: str = "",
        duration_minutes: float = 0.0,
        closing_reason: str = "",
        question_history: Optional[List[Dict]] = None,
        proctoring_alerts: Optional[List[Dict]] = None,
        high_severity_count: int = 0,
        is_flexible: bool = True,
    ) -> Dict[str, Any]:
        """Run the full multi-agent evaluation pipeline.

        Returns: Complete ai_evaluation dict ready for DB storage.
        """
        # Extract Q&A pairs from transcript
        qa_pairs = _extract_qa_pairs(transcript)
        if not qa_pairs:
            logger.warning("No Q&A pairs found in transcript — returning minimal evaluation")
            return self._build_empty_evaluation(
                closing_reason=closing_reason,
                duration_minutes=duration_minutes,
            )

        transcript_text = _format_transcript_for_prompt(qa_pairs)

        # Collect all skills from config
        all_skills = _collect_all_skills(
            rounds_config, round_budgets, special_instructions,
            jd_skills, skill_priority_map,
        )
        skills_list = list(all_skills.keys())

        # ─── Run LLM agents in parallel ───────────────────────────────
        logger.info(
            f"[TranscriptEval] Starting multi-agent evaluation: "
            f"{len(qa_pairs)} Q&A pairs, {len(skills_list)} skills"
        )

        eval_result, sentiment_result = await asyncio.gather(
            self._agent_evaluate_questions(
                transcript_text=transcript_text,
                position=position,
                experience_level=experience_level,
                skills_list=skills_list,
                num_pairs=len(qa_pairs),
                is_flexible=is_flexible,
            ),
            self._agent_analyze_sentiment(
                transcript_text=transcript_text,
                num_pairs=len(qa_pairs),
            ),
            return_exceptions=True,
        )

        # Handle agent failures gracefully
        if isinstance(eval_result, Exception):
            logger.error(f"[TranscriptEval] Evaluation agent failed: {eval_result}")
            eval_result = {"evaluations": []}
        if isinstance(sentiment_result, Exception):
            logger.error(f"[TranscriptEval] Sentiment agent failed: {sentiment_result}")
            sentiment_result = {"sentiment_timeline": [], "sentiment_summary": None}

        evaluations = eval_result.get("evaluations", [])
        sentiment_timeline = sentiment_result.get("sentiment_timeline", [])
        sentiment_summary = sentiment_result.get("sentiment_summary", None)

        # ─── Deterministic scoring from evaluation results ─────────────
        # Step 1: Build per-skill score (0-10)
        skill_scores_010 = self._compute_skill_scores(
            evaluations, is_flexible=is_flexible,
        )

        # Step 2: Build skill coverage map
        skill_coverage_map = self._build_skill_coverage_map(
            skill_scores_010, all_skills,
        )

        # Step 3: Build cluster evaluations
        cluster_evaluations = self._build_cluster_evaluations(
            skill_scores_010, all_skills, evaluations,
        )

        # Step 4: Build cluster insights + section scores + capability score
        cluster_insights, section_scores, capability_score = self._build_cluster_insights(
            skill_scores_010=skill_scores_010,
            all_skills=all_skills,
            round_budgets=round_budgets,
            special_instructions=special_instructions,
            evaluations=evaluations,
            is_flexible=is_flexible,
        )

        # Step 5: Derive strengths & weaknesses
        strengths, weaknesses = self._extract_strengths_weaknesses(
            cluster_insights, skill_scores_010,
        )

        # Step 6: Build question history from evaluation results
        eval_question_history = self._build_question_history(
            evaluations, qa_pairs, question_history,
        )

        # Step 6b: Build question groups (main + follow-up/deep-dive hierarchy)
        question_groups = self._build_question_groups(eval_question_history)

        # Step 7: Compute proctoring summary
        _total_viol = len(proctoring_alerts or [])
        if high_severity_count >= 6 or _total_viol >= 10:
            _risk_level = "High"
        elif high_severity_count >= 3 or _total_viol >= 5:
            _risk_level = "Medium"
        else:
            _risk_level = "Low"

        # ─── Run summary agent (needs skill scores) ───────────────────
        skill_scores_text = "\n".join(
            f"- {sk}: {round(sc * 10, 1)}/100 ({_band_from_score_010(sc)})"
            for sk, sc in sorted(skill_scores_010.items(), key=lambda kv: kv[1], reverse=True)
        )

        summary_result = await self._agent_generate_summary(
            position=position,
            experience_level=experience_level,
            duration_minutes=duration_minutes,
            total_questions=len(qa_pairs),
            skill_scores_text=skill_scores_text,
            overall_score=capability_score,
        )

        interview_summary = None
        narrative_insight = None
        if not isinstance(summary_result, Exception) and summary_result:
            interview_summary = {
                "hiring_recommendation": summary_result.get("hiring_recommendation", "MAYBE"),
                "confidence": summary_result.get("confidence", "medium"),
                "summary": summary_result.get("summary", ""),
                "key_strengths": summary_result.get("key_strengths", []),
                "key_concerns": summary_result.get("key_concerns", []),
            }
            narrative_insight = summary_result.get("narrative_insight", "")

        # ─── Capability score reasoning ────────────────────────────────
        capability_score_reasoning = ""
        performance_note = ""
        if is_flexible and section_scores:
            parts = []
            for cat, info in section_scores.items():
                if info.get("section_pct", 0) > 0:
                    s_str = f"{info['score']}" if info.get("score") is not None else "N/A"
                    parts.append(f"{info['section_name']} ({info['section_pct']}% weight) = {s_str}/100")
            if parts:
                capability_score_reasoning = (
                    "Final score = weighted average: "
                    + "; ".join(parts)
                    + f" → {capability_score}/100"
                )

            # Performance note for highest-priority MHS cluster
            mth_clusters = [c for c in cluster_insights if c.get("category") == "mth" and c.get("priority")]
            if mth_clusters:
                top_c = max(mth_clusters, key=lambda c: c.get("priority", 0))
                top_band = top_c.get("band", "")
                top_name = top_c.get("cluster_name", "highest priority cluster")
                perf_map = {
                    "High": f"Strong performance on the highest priority cluster ({top_name})",
                    "Medium": f"Moderate performance on the highest priority cluster ({top_name})",
                    "Low": f"Low performance on the highest priority cluster ({top_name}) — key skills need improvement",
                }
                performance_note = perf_map.get(
                    top_band,
                    f"Skills not covered in the highest priority cluster ({top_name}) — critical skills not demonstrated",
                )

        # ─── Build round tracking ──────────────────────────────────────
        round_tracking = None
        if round_budgets:
            round_tracking = [
                {
                    "type": rb["type"],
                    "display_name": rb.get("display_name", rb["type"]),
                    "budget_minutes": rb.get("budget_minutes", 0),
                    "effective_budget_minutes": round(rb.get("effective_budget_minutes", 0), 1),
                    "actual_duration_minutes": round(rb.get("actual_duration_minutes", 0), 1),
                    "planned_questions": rb.get("planned_questions", 0),
                    "actual_questions_asked": rb.get("actual_questions_asked", 0),
                    "completed": rb.get("completed", False),
                }
                for rb in round_budgets
            ]

        # ─── Build round scores from evaluations ──────────────────────
        round_scores = self._compute_round_scores(evaluations, rounds_config, round_budgets)

        # ─── Candidate summary ─────────────────────────────────────────
        candidate_summary = None
        if is_flexible:
            candidate_summary = {
                "name": candidate_name or "",
                "role": position or "",
                "mode": "Conversational",
                "duration_minutes": round(duration_minutes, 1),
            }

        # ─── Format evaluations for ai_evaluation output ──────────────
        formatted_evaluations = []
        for i, ev in enumerate(evaluations):
            intent = ev.get("question_intent", "explore")
            entry = {
                "question": ev.get("question", qa_pairs[i]["question"] if i < len(qa_pairs) else ""),
                "response": ev.get("response", qa_pairs[i]["response"] if i < len(qa_pairs) else ""),
                "evaluation": {
                    "overall": ev.get("score", 0),
                    "topic": ev.get("topic", "general"),
                    "strength": ev.get("strength", "average"),
                    "brief_note": ev.get("one_line_note", ""),
                },
                "question_intent": intent,
                "is_follow_up": intent in ("follow_up", "probe", "deep_dive"),
            }
            # Attach sentiment if available
            if i < len(sentiment_timeline):
                entry["sentiment"] = sentiment_timeline[i]
            formatted_evaluations.append(entry)

        # ─── Build final ai_evaluation dict ────────────────────────────
        avg_score = capability_score if capability_score > 0 else 0.0

        ai_evaluation = {
            "candidate_summary": candidate_summary,
            "evaluations": formatted_evaluations,
            "round_scores": round_scores if round_scores else None,
            "round_tracking": round_tracking,
            "interview_summary": interview_summary,
            "sentiment_summary": sentiment_summary,
            "sentiment_timeline": sentiment_timeline if sentiment_timeline else None,
            "total_questions": len(qa_pairs),
            "duration_minutes": round(duration_minutes, 1),
            "closing_reason": closing_reason,
            "skill_coverage_map": skill_coverage_map if skill_coverage_map else None,
            "skill_priority_map": dict(all_skills) if all_skills else None,
            "cluster_evaluations": cluster_evaluations if cluster_evaluations else None,
            "cluster_insights": cluster_insights if cluster_insights else None,
            "section_scores": section_scores if section_scores else None,
            "capability_score": capability_score if capability_score > 0 else None,
            "capability_score_reasoning": capability_score_reasoning or None,
            "performance_note": performance_note or None,
            "strengths": strengths if strengths else None,
            "weaknesses": weaknesses if weaknesses else None,
            "narrative_insight": narrative_insight or None,
            "question_history": eval_question_history if eval_question_history else None,
            "proctoring_summary": {
                "risk_level": _risk_level,
                "high_severity_count": high_severity_count,
                "total_violations": _total_viol,
                "auto_terminated": closing_reason == "proctor_auto_terminate",
            },
            "evaluation_version": 3,
            "evaluation_method": "transcript_multi_agent",
            "question_groups": question_groups if question_groups else None,
        }

        logger.info(
            f"[TranscriptEval] Complete: capability_score={capability_score}, "
            f"skills_evaluated={len(skill_scores_010)}, "
            f"questions={len(qa_pairs)}"
        )

        # ─── Agent 4: Post-evaluation verification (cross-check vs transcript) ───
        # A dedicated LLM auditor re-reads the raw transcript alongside our
        # scored evaluation and flags scoring/attribution/coverage errors. If
        # discrepancies are found, its corrections are merged on top of the
        # evaluation before we ship. This is a REQUIRED step — if it fails,
        # the whole evaluation fails (no silent degradation).
        verification = await self._agent_verify_evaluation(
            transcript_text=transcript_text,
            skills_list=jd_skills,
            ai_evaluation=ai_evaluation,
        )
        if verification.get("corrections"):
            self._apply_verification_corrections(ai_evaluation, verification)
            # Refresh avg_score if capability_score was corrected
            new_cs = ai_evaluation.get("capability_score")
            if isinstance(new_cs, (int, float)):
                avg_score = float(new_cs)
            logger.info(
                f"[TranscriptEval] Verification applied corrections: "
                f"new capability_score={avg_score}"
            )
        else:
            # No corrections — record that verification ran and passed
            ai_evaluation["verification_audit"] = {
                "verified": verification.get("verified", True),
                "issues_found": verification.get("issues_found", []),
                "notes": verification.get("notes", "Evaluation is accurate."),
                "corrections_applied": [],
            }

        return ai_evaluation, avg_score

    # ═══════════════════════════════════════════════════════════════════
    # LLM AGENTS
    # ═══════════════════════════════════════════════════════════════════

    async def _agent_evaluate_questions(
        self,
        transcript_text: str,
        position: str,
        experience_level: str,
        skills_list: List[str],
        num_pairs: int,
        is_flexible: bool = True,
    ) -> Dict:
        """Agent 1: Evaluate all Q&A pairs from the transcript.

        Uses OpenAI structured output (json_schema + strict mode) with an `enum`
        constraint on the `topic` field. This FORCES the LLM to pick each
        evaluation's topic from the exact cluster-config skill names — no fuzzy
        matching needed downstream. Config typos (e.g. "selinieum") are
        preserved verbatim so the cluster aggregator's exact-match lookup works.
        """
        prompt_template = BATCH_EVALUATION_PROMPT_FLEXIBLE if is_flexible else BATCH_EVALUATION_PROMPT_TIMED
        prompt = prompt_template.format(
            position=position or "General",
            experience_level=experience_level or "Mid-level",
            skills_list=", ".join(f'"{s}"' for s in skills_list) if skills_list else "General topics",
            transcript_text=transcript_text,
        )

        # Scale max_tokens based on number of questions
        max_tokens = min(4096, max(800, num_pairs * 150))

        # Build strict JSON schema with enum-constrained topic. The LLM cannot
        # invent topic values — it must pick from the exact config skills.
        intent_enum = (
            ["explore", "follow_up", "probe", "deep_dive"] if is_flexible
            else ["main_question", "follow_up"]
        )
        schema = {
            "type": "object",
            "properties": {
                "evaluations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "question_number": {"type": "integer"},
                            "question": {"type": "string"},
                            "response": {"type": "string"},
                            "topic": (
                                {"type": "string", "enum": skills_list}
                                if skills_list else {"type": "string"}
                            ),
                            "score": {"type": "number", "minimum": 0, "maximum": 10},
                            "strength": {"type": "string", "enum": ["strong", "average", "weak"]},
                            "one_line_note": {"type": "string"},
                            "response_type": {"type": "string", "enum": ["answered", "skipped", "idk"]},
                            "question_intent": {"type": "string", "enum": intent_enum},
                        },
                        "required": [
                            "question_number", "question", "response", "topic",
                            "score", "strength", "one_line_note",
                            "response_type", "question_intent",
                        ],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["evaluations"],
            "additionalProperties": False,
        }

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=max_tokens,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "interview_evaluation",
                        "schema": schema,
                        "strict": True,
                    },
                },
            )
            result = json.loads(response.choices[0].message.content)
            logger.info(
                f"[TranscriptEval:Eval] Scored {len(result.get('evaluations', []))} Q&A pairs "
                f"(topic constrained to {len(skills_list)} config skills)"
            )
            return result
        except Exception as e:
            # Strict schema is the ONLY path. If it fails, raise — we fix the
            # root cause (model choice, schema definition, or skill list) rather
            # than silently degrading to loose JSON that breaks downstream binding.
            logger.error(f"[TranscriptEval:Eval] Strict schema failed: {e}")
            raise

    async def _agent_analyze_sentiment(
        self,
        transcript_text: str,
        num_pairs: int,
    ) -> Dict:
        """Agent 2: Analyze sentiment for all candidate responses — strict schema."""
        prompt = BATCH_SENTIMENT_PROMPT.format(
            transcript_text=transcript_text,
        )

        max_tokens = min(4096, max(600, num_pairs * 100))

        # Strict schema: turn#, 0-5 scores, dominant_emotion enum
        EMOTION_ENUM = [
            "confident", "engaged", "neutral", "nervous", "uncertain",
            "disengaged", "frustrated", "calm", "excited",
        ]
        schema = {
            "type": "object",
            "properties": {
                "sentiment_timeline": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "turn": {"type": "integer", "minimum": 1},
                            "confidence": {"type": "number", "minimum": 0, "maximum": 5},
                            "nervousness": {"type": "number", "minimum": 0, "maximum": 5},
                            "engagement": {"type": "number", "minimum": 0, "maximum": 5},
                            "dominant_emotion": {"type": "string", "enum": EMOTION_ENUM},
                            "brief_note": {"type": "string"},
                        },
                        "required": ["turn", "confidence", "nervousness", "engagement", "dominant_emotion", "brief_note"],
                        "additionalProperties": False,
                    },
                },
                "sentiment_summary": {
                    "type": "object",
                    "properties": {
                        "avg_confidence": {"type": "number", "minimum": 0, "maximum": 5},
                        "avg_nervousness": {"type": "number", "minimum": 0, "maximum": 5},
                        "avg_engagement": {"type": "number", "minimum": 0, "maximum": 5},
                        "total_turns_analyzed": {"type": "integer", "minimum": 0},
                    },
                    "required": ["avg_confidence", "avg_nervousness", "avg_engagement", "total_turns_analyzed"],
                    "additionalProperties": False,
                },
            },
            "required": ["sentiment_timeline", "sentiment_summary"],
            "additionalProperties": False,
        }

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=max_tokens,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "sentiment_analysis", "schema": schema, "strict": True},
                },
            )
            result = json.loads(response.choices[0].message.content)
            logger.info(f"[TranscriptEval:Sentiment] Analyzed {len(result.get('sentiment_timeline', []))} turns")
            return result
        except Exception as e:
            logger.error(f"[TranscriptEval:Sentiment] Strict schema failed: {e}")
            raise

    async def _agent_generate_summary(
        self,
        position: str,
        experience_level: str,
        duration_minutes: float,
        total_questions: int,
        skill_scores_text: str,
        overall_score: float,
    ) -> Dict:
        """Agent 3: Generate interview summary and recommendation — strict schema only."""
        prompt = INTERVIEW_SUMMARY_PROMPT.format(
            position=position or "General",
            experience_level=experience_level or "Mid-level",
            duration_minutes=round(duration_minutes, 1),
            total_questions=total_questions,
            skill_scores_text=skill_scores_text,
            overall_score=round(overall_score, 1),
        )

        # Strict schema: hiring_recommendation enum, strengths/concerns arrays
        schema = {
            "type": "object",
            "properties": {
                "hiring_recommendation": {
                    "type": "string",
                    "enum": ["STRONG_YES", "YES", "MAYBE", "NO"],
                },
                "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                "summary": {"type": "string"},
                "key_strengths": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "key_concerns": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "narrative_insight": {"type": "string"},
            },
            "required": ["hiring_recommendation", "confidence", "summary", "key_strengths", "key_concerns", "narrative_insight"],
            "additionalProperties": False,
        }

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=800,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "interview_summary", "schema": schema, "strict": True},
                },
            )
            result = json.loads(response.choices[0].message.content)
            logger.info(f"[TranscriptEval:Summary] recommendation={result.get('hiring_recommendation')}")
            return result
        except Exception as e:
            logger.error(f"[TranscriptEval:Summary] Strict schema failed: {e}")
            raise

    async def _agent_verify_evaluation(
        self,
        transcript_text: str,
        skills_list: List[str],
        ai_evaluation: Dict,
    ) -> Dict:
        """Agent 4: Cross-verify the generated evaluation against the raw transcript.

        Detects scoring inaccuracies, skill-attribution errors, coverage mismatches,
        and hallucinated strengths/concerns. Returns corrections that the caller
        applies on top of the existing evaluation.

        Strict schema only — raises on failure. The caller is expected to let
        this propagate so issues surface immediately.
        """
        # Build compact per-skill score summary
        cluster_insights = ai_evaluation.get("cluster_insights") or []
        skill_scores_text_lines = []
        for ci in cluster_insights:
            cname = ci.get("cluster_name", "?")
            for ss in (ci.get("skill_scores") or []):
                skill_scores_text_lines.append(
                    f"  - [{cname}] {ss.get('skill')}: {ss.get('score')}/100 ({ss.get('band')})"
                )
        skill_scores_text = "\n".join(skill_scores_text_lines) or "  (none)"

        # Build compact evaluations list
        evaluations = ai_evaluation.get("evaluations") or []
        eval_lines = []
        for i, ev in enumerate(evaluations[:20], 1):  # cap for prompt size
            q = (ev.get("question") or "")[:140]
            r = (ev.get("response") or "")[:140]
            sc = ev.get("evaluation", {}).get("overall", "?")
            tp = ev.get("evaluation", {}).get("topic", "?")
            eval_lines.append(f"  Q{i} [{tp}] score={sc}: {q!r} → {r!r}")
        evaluations_text = "\n".join(eval_lines) or "  (none)"

        # Build compact cluster insights
        ci_lines = []
        for ci in cluster_insights:
            ci_lines.append(
                f"  - {ci.get('cluster_name','?')} [{ci.get('category','?')}]: "
                f"band_score={ci.get('band_score')}, band={ci.get('band')}, "
                f"evaluated={ci.get('evaluated')}/{ci.get('total')}"
            )
        cluster_insights_text = "\n".join(ci_lines) or "  (none)"

        prompt = VERIFICATION_PROMPT.format(
            transcript_text=transcript_text,
            skills_list=", ".join(f'"{s}"' for s in skills_list) if skills_list else "General topics",
            capability_score=ai_evaluation.get("capability_score"),
            hiring_recommendation=(ai_evaluation.get("interview_summary") or {}).get("hiring_recommendation", "?"),
            skill_scores_text=skill_scores_text,
            evaluations_text=evaluations_text,
            cluster_insights_text=cluster_insights_text,
        )

        # Strict schema: enum-constrained overrides prevent invalid skill names / bands
        COVERAGE_ENUM = ["covered", "medium", "low", "not_started"]
        HIRING_ENUM = ["STRONG_YES", "YES", "MAYBE", "NO"]
        skill_enum = skills_list if skills_list else None

        # Per-skill override properties — one entry per config skill.
        # Values are nullable so the model can opt out of overriding individual
        # skills — required under OpenAI strict mode, since strict requires every
        # property in `properties` to also be listed in `required`.
        skill_override_props: Dict[str, Any] = {}
        coverage_override_props: Dict[str, Any] = {}
        if skill_enum:
            for s in skill_enum:
                skill_override_props[s] = {"type": ["number", "null"], "minimum": 0, "maximum": 10}
                coverage_override_props[s] = {"type": ["string", "null"], "enum": COVERAGE_ENUM + [None]}

        # Per-cluster override properties — one entry per config cluster
        cluster_names = list({(ci.get("cluster_name") or "").strip() for ci in cluster_insights if ci.get("cluster_name")})
        cluster_override_props: Dict[str, Any] = {
            cn: {"type": ["number", "null"], "minimum": 0, "maximum": 100} for cn in cluster_names
        }

        def _strict_object(props: Dict[str, Any]) -> Dict[str, Any]:
            # Strict JSON-schema mode requires `required` to list every key in `properties`.
            return {
                "type": "object",
                "properties": props,
                "required": list(props.keys()),
                "additionalProperties": False,
            }

        corrections_props: Dict[str, Any] = {
            "capability_score": {"type": ["number", "null"], "minimum": 0, "maximum": 100},
            "capability_score_reasoning": {"type": ["string", "null"]},
            "hiring_recommendation": {"type": ["string", "null"], "enum": HIRING_ENUM + [None]},
            "skill_score_overrides": _strict_object(skill_override_props),
            "coverage_overrides": _strict_object(coverage_override_props),
            "cluster_score_overrides": _strict_object(cluster_override_props),
            "key_strengths_override": {"type": "array", "items": {"type": "string"}},
            "key_concerns_override": {"type": "array", "items": {"type": "string"}},
            "summary_override": {"type": ["string", "null"]},
        }
        corrections_schema = _strict_object(corrections_props)
        schema = {
            "type": "object",
            "properties": {
                "verified": {"type": "boolean"},
                "issues_found": {"type": "array", "items": {"type": "string"}},
                "corrections": corrections_schema,
                "notes": {"type": "string"},
            },
            "required": ["verified", "issues_found", "corrections", "notes"],
            "additionalProperties": False,
        }

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,  # low temp — auditor should be deterministic
                max_tokens=2000,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "verification", "schema": schema, "strict": True},
                },
            )
            result = json.loads(response.choices[0].message.content)
            issues = result.get("issues_found", []) or []
            logger.info(
                f"[TranscriptEval:Verify] verified={result.get('verified')}, "
                f"issues={len(issues)}, has_corrections={bool(result.get('corrections'))}"
            )
            if issues:
                for i in issues[:5]:
                    logger.info(f"[TranscriptEval:Verify] issue: {i}")
            return result
        except Exception as e:
            logger.error(f"[TranscriptEval:Verify] Strict schema failed: {e}")
            raise

    def _apply_verification_corrections(
        self,
        ai_evaluation: Dict,
        verification: Dict,
    ) -> Dict:
        """Apply the verifier's corrections on top of the evaluation, in place.

        Only non-null correction fields override — unchanged values remain.
        Returns the updated ai_evaluation (same dict).
        """
        corrections = (verification or {}).get("corrections") or {}
        if not corrections:
            return ai_evaluation

        # 1. Capability score + reasoning
        if isinstance(corrections.get("capability_score"), (int, float)):
            ai_evaluation["capability_score"] = round(float(corrections["capability_score"]), 1)
        if corrections.get("capability_score_reasoning"):
            ai_evaluation["capability_score_reasoning"] = corrections["capability_score_reasoning"]

        # 2. Hiring recommendation
        if corrections.get("hiring_recommendation"):
            summary = ai_evaluation.get("interview_summary") or {}
            summary["hiring_recommendation"] = corrections["hiring_recommendation"]
            ai_evaluation["interview_summary"] = summary

        # 3. Per-skill coverage overrides
        cov_overrides = corrections.get("coverage_overrides") or {}
        if cov_overrides:
            cov_map = dict(ai_evaluation.get("skill_coverage_map") or {})
            for sk, lvl in cov_overrides.items():
                if lvl in ("covered", "medium", "low", "not_started"):
                    cov_map[sk] = lvl
            ai_evaluation["skill_coverage_map"] = cov_map

        # 4. Per-cluster band_score overrides — also recompute band label
        cluster_overrides = corrections.get("cluster_score_overrides") or {}
        if cluster_overrides:
            for ci in (ai_evaluation.get("cluster_insights") or []):
                cname = ci.get("cluster_name")
                if cname in cluster_overrides:
                    new_score = float(cluster_overrides[cname])
                    ci["band_score"] = round(new_score, 1)
                    ci["band"] = (
                        "High" if new_score >= 70 else
                        "Medium" if new_score >= 40 else
                        "Low" if new_score > 0 else
                        "Not Covered"
                    )

        # 5. Strengths / concerns / narrative overrides
        if isinstance(corrections.get("key_strengths_override"), list):
            summary = ai_evaluation.get("interview_summary") or {}
            summary["key_strengths"] = corrections["key_strengths_override"]
            ai_evaluation["interview_summary"] = summary
            ai_evaluation["strengths"] = corrections["key_strengths_override"]
        if isinstance(corrections.get("key_concerns_override"), list):
            summary = ai_evaluation.get("interview_summary") or {}
            summary["key_concerns"] = corrections["key_concerns_override"]
            ai_evaluation["interview_summary"] = summary
            ai_evaluation["weaknesses"] = corrections["key_concerns_override"]
        if corrections.get("summary_override"):
            summary = ai_evaluation.get("interview_summary") or {}
            summary["summary"] = corrections["summary_override"]
            ai_evaluation["interview_summary"] = summary
            ai_evaluation["narrative_insight"] = corrections["summary_override"]

        # Flag that this evaluation was audited
        ai_evaluation["verification_audit"] = {
            "verified": verification.get("verified", False),
            "issues_found": verification.get("issues_found", []),
            "notes": verification.get("notes", ""),
            "corrections_applied": list(corrections.keys()),
        }
        return ai_evaluation

    # ═══════════════════════════════════════════════════════════════════
    # DETERMINISTIC SCORING
    # ═══════════════════════════════════════════════════════════════════

    def _compute_skill_scores(
        self,
        evaluations: List[Dict],
        is_flexible: bool = True,
    ) -> Dict[str, float]:
        """Aggregate per-question scores into per-skill scores (0-10).

        Flexible mode: MAX score per skill (progressive evaluation) + bonuses
          - Follow-up bonus: +0.5 if skill has a follow_up/probe AND base >= 3
          - Deep dive bonus: +1.0 if skill has a deep_dive AND base >= 4
          - IDK penalty: -1.0 if any answer was "idk"
        Timed mode: AVERAGE score per skill (no bonuses)
        """
        skill_scores_raw: Dict[str, List[float]] = {}
        # Track question intents per skill for bonuses
        skill_has_followup: Dict[str, bool] = {}
        skill_has_deepdive: Dict[str, bool] = {}
        skill_has_idk: Dict[str, bool] = {}

        for ev in evaluations:
            topic = (ev.get("topic") or "").strip()
            score = ev.get("score")
            if not topic or not isinstance(score, (int, float)):
                continue
            score = max(0.0, min(10.0, float(score)))
            skill_scores_raw.setdefault(topic, []).append(score)

            # Track intents for bonus calculation
            intent = (ev.get("question_intent") or "").lower()
            if intent in ("follow_up", "probe"):
                skill_has_followup[topic] = True
            elif intent == "deep_dive":
                skill_has_deepdive[topic] = True

            resp_type = (ev.get("response_type") or "").lower()
            if resp_type == "idk":
                skill_has_idk[topic] = True

        skill_scores: Dict[str, float] = {}
        for topic, scores in skill_scores_raw.items():
            if is_flexible:
                base = max(scores)
                # Progressive scoring bonuses for conversational mode
                followup_bonus = 0.5 if skill_has_followup.get(topic) and base >= 3 else 0.0
                depth_bonus = 1.0 if skill_has_deepdive.get(topic) and base >= 4 else 0.0
                idk_penalty = -1.0 if skill_has_idk.get(topic) else 0.0
                final = max(0.0, min(10.0, base + followup_bonus + depth_bonus + idk_penalty))
                skill_scores[topic] = round(final, 3)
            else:
                skill_scores[topic] = round(sum(scores) / len(scores), 3)

        return skill_scores

    def _build_skill_coverage_map(
        self,
        skill_scores_010: Dict[str, float],
        all_skills: Dict[str, str],
    ) -> Dict[str, str]:
        """Build skill → coverage level map from computed scores."""
        coverage_map: Dict[str, str] = {}

        # Lowercase index for fuzzy matching
        scores_lower = {k.lower().strip(): v for k, v in skill_scores_010.items()}

        for skill in all_skills:
            sl = skill.lower().strip()
            score = scores_lower.get(sl)
            if score is None:
                # Substring match
                for kl, v in scores_lower.items():
                    if sl in kl or kl in sl:
                        score = v
                        break

            if score is None or score == 0:
                coverage_map[skill] = "not_started"
            elif score < 5:
                coverage_map[skill] = "low"
            elif score < 8:
                coverage_map[skill] = "medium"
            else:
                coverage_map[skill] = "covered"

        return coverage_map

    def _build_cluster_evaluations(
        self,
        skill_scores_010: Dict[str, float],
        all_skills: Dict[str, str],
        evaluations: Optional[List[Dict]] = None,
    ) -> Dict[str, Dict]:
        """Build per-skill cluster evaluations."""
        cluster_evals: Dict[str, Dict] = {}
        scores_lower = {k.lower().strip(): v for k, v in skill_scores_010.items()}

        # Count actual questions asked per topic from raw evaluations
        topic_question_counts: Dict[str, int] = {}
        for ev in (evaluations or []):
            topic = (ev.get("topic") or "").strip().lower()
            if topic:
                topic_question_counts[topic] = topic_question_counts.get(topic, 0) + 1

        for skill in all_skills:
            sl = skill.lower().strip()
            score = scores_lower.get(sl)
            if score is None:
                for kl, v in scores_lower.items():
                    if sl in kl or kl in sl:
                        score = v
                        break

            # Count questions for this skill (fuzzy match)
            q_count = topic_question_counts.get(sl, 0)
            if q_count == 0:
                for kl, cnt in topic_question_counts.items():
                    if sl in kl or kl in sl:
                        q_count = cnt
                        break

            if score is not None and score > 0:
                cluster_evals[skill] = {
                    "questions_asked": q_count,
                    "avg_score": round(score, 2),
                    "coverage": (
                        "High" if score >= 8 else
                        "Medium" if score >= 5 else
                        "Low"
                    ),
                }
            else:
                cluster_evals[skill] = {
                    "questions_asked": 0,
                    "avg_score": 0,
                    "coverage": "Not Covered",
                }

        return cluster_evals

    def _lookup_skill_score(
        self,
        skill: str,
        skill_scores_010: Dict[str, float],
        is_flexible: bool = True,
    ) -> Optional[float]:
        """Look up a skill's 0-10 score with fuzzy + typo-tolerant matching.

        Matching layers (first hit wins):
          1. Exact case-insensitive match
          2. Substring match (either direction)
          3. Token-overlap match (catches 'selenium' vs 'Selenium Testing Expertise')
          4. Difflib close-match (catches typos like 'selinieum' vs 'selenium')
        """
        sl = skill.lower().strip()
        scores_lower = {k.lower().strip(): v for k, v in skill_scores_010.items()}

        if sl in scores_lower:
            return scores_lower[sl]
        for kl, v in scores_lower.items():
            if sl in kl or kl in sl:
                return v

        # Token-overlap: catches multi-word skills that share a core token.
        sl_tokens = set(t for t in sl.replace("(", " ").replace(")", " ").split() if len(t) > 2)
        if sl_tokens:
            for kl, v in scores_lower.items():
                kl_tokens = set(t for t in kl.replace("(", " ").replace(")", " ").split() if len(t) > 2)
                if sl_tokens & kl_tokens:
                    return v

        # Difflib typo tolerance — cutoff 0.75 catches 'selinieum' → 'selenium'.
        try:
            import difflib
            matches = difflib.get_close_matches(sl, list(scores_lower.keys()), n=1, cutoff=0.75)
            if matches:
                return scores_lower[matches[0]]
        except Exception:
            pass

        # Flexible mode: unevaluated skills get 0.0
        if is_flexible:
            return 0.0
        return None

    def _find_best_note(self, skill: str, evaluations: List[Dict]) -> str:
        """Find the evaluator note from the highest-scoring evaluation for a skill.

        Matches via exact / substring / token-overlap / difflib fuzzy so that
        misspelled config skills (e.g. 'selinieum') still pick up the correct
        evaluator topic ('Selenium').
        """
        sl = skill.lower().strip()
        sl_tokens = set(t for t in sl.replace("(", " ").replace(")", " ").split() if len(t) > 2)
        best_score = -1
        best_note = ""
        # Pre-compute all lowered topics for difflib fallback
        topic_list = [(ev, (ev.get("topic") or "").strip().lower()) for ev in evaluations]
        for ev, topic in topic_list:
            if not topic:
                continue
            matched = (topic == sl or sl in topic or topic in sl)
            if not matched and sl_tokens:
                t_tokens = set(t for t in topic.replace("(", " ").replace(")", " ").split() if len(t) > 2)
                matched = bool(sl_tokens & t_tokens)
            if not matched:
                try:
                    import difflib
                    if difflib.get_close_matches(sl, [topic], n=1, cutoff=0.75):
                        matched = True
                except Exception:
                    pass
            if matched:
                score = ev.get("score", 0)
                if isinstance(score, (int, float)) and score > best_score:
                    best_score = score
                    best_note = ev.get("one_line_note", "")
        return best_note

    def _build_cluster_insights(
        self,
        skill_scores_010: Dict[str, float],
        all_skills: Dict[str, str],
        round_budgets: List[Dict],
        special_instructions: str,
        evaluations: List[Dict],
        is_flexible: bool = True,
    ) -> tuple:
        """Build cluster insights, section scores, and capability score.

        Returns: (cluster_insights list, section_scores dict, capability_score float)
        """
        # Parse cluster configs
        si_parsed: Dict = {}
        try:
            si_parsed = json.loads(special_instructions or "{}")
        except Exception:
            pass
        mth_clusters_cfg = si_parsed.get("mth_clusters") or []
        nth_clusters_cfg = si_parsed.get("nth_clusters") or []

        def _score_clusters(clusters_cfg: list, fallback_skills: list):
            """Score a section using cluster configs."""
            if clusters_cfg:
                entries = []
                for c in clusters_cfg:
                    c_skills = c.get("skills") or []
                    rows = []
                    for sk in c_skills:
                        sc = self._lookup_skill_score(sk, skill_scores_010, is_flexible)
                        rows.append({
                            "skill": sk,
                            "score": round(sc * 10, 1) if sc is not None else None,
                            "band": _band_from_score_010(sc) if sc is not None and sc > 0 else "Not Covered" if sc is not None else "Not Covered",
                            "note": self._find_best_note(sk, evaluations) if is_flexible else "",
                        })

                    asked_010 = [r["score"] / 10 for r in rows if r["score"] is not None]
                    c_score = round(sum(asked_010) / len(asked_010), 3) if asked_010 else None
                    eval_count = sum(
                        1 for r in rows
                        if r["score"] is not None and (r["score"] > 0 or not is_flexible)
                    )

                    # Cluster note
                    c_note = ""
                    if is_flexible:
                        actually_scored = [r for r in rows if r.get("score") is not None and r["score"] > 0]
                        not_covered = [r["skill"] for r in rows if r.get("band") == "Not Covered"]
                        if actually_scored:
                            top = max(actually_scored, key=lambda r: r["score"])
                            c_note = f"{len(actually_scored)}/{len(rows)} skills covered; highest: {top['skill']} ({top['score']}%)"
                            if not_covered:
                                c_note += f". Not covered: {', '.join(not_covered)}"
                            c_note += "."

                    pri_num = int(c.get("priority", 1))
                    PRI_LABEL = {3: "High", 2: "Medium", 1: "Low"}
                    entries.append({
                        "cluster_name": c.get("name", ""),
                        "priority": pri_num,
                        "priority_label": PRI_LABEL.get(pri_num, "Low" if pri_num <= 1 else "High" if pri_num >= 3 else "Medium"),
                        "band_score": round(c_score * 10, 1) if c_score is not None else None,
                        "band": _band_from_score_010(c_score) if c_score is not None else "Not Covered",
                        "skill_scores": rows,
                        "evaluated": eval_count,
                        "total": len(c_skills),
                        "cluster_note": c_note,
                        "_c_score": c_score,
                    })

                # Priority-weighted scoring
                evaluated = [e for e in entries if e["_c_score"] is not None]
                n = len(evaluated)
                for e in entries:
                    e["weight"] = 0.0
                if n > 0:
                    total_weight = n * (n + 1) // 2
                    sorted_eval = sorted(evaluated, key=lambda e: e["priority"], reverse=True)
                    for rank, e in enumerate(sorted_eval, 1):
                        inv_rank = n + 1 - rank
                        e["weight"] = round(inv_rank / total_weight * 100, 1)

                sec_score = (
                    round(sum(e["_c_score"] * (e["weight"] / 100) for e in evaluated), 3)
                    if evaluated else None
                )
            else:
                # No clusters — flat average
                rows = []
                for sk in fallback_skills:
                    sc = self._lookup_skill_score(sk, skill_scores_010, is_flexible)
                    rows.append({
                        "skill": sk,
                        "score": round(sc * 10, 1) if sc is not None else None,
                        "band": _band_from_score_010(sc) if sc is not None and sc > 0 else "Not Covered",
                        "note": self._find_best_note(sk, evaluations) if is_flexible else "",
                    })
                asked_010 = [r["score"] / 10 for r in rows if r["score"] is not None]
                sec_score = round(sum(asked_010) / len(asked_010), 3) if asked_010 else None
                eval_count = sum(
                    1 for r in rows
                    if r["score"] is not None and (r["score"] > 0 or not is_flexible)
                )
                entries = [{
                    "cluster_name": "All Skills",
                    "priority": 1,
                    "priority_label": "Low",
                    "weight": 100.0,
                    "band_score": round(sec_score * 10, 1) if sec_score is not None else None,
                    "band": _band_from_score_010(sec_score) if sec_score is not None else "Not Covered",
                    "skill_scores": rows,
                    "evaluated": eval_count,
                    "total": len(fallback_skills),
                    "cluster_note": "",
                    "_c_score": sec_score,
                }]

            return sec_score, entries

        # ── Single source of truth: compute section scores from round config ──
        # If round_budgets exist → use them to separate MHS / NHS / HR sections
        # If no round_budgets → treat all evaluated skills as a single "Technical" section
        # Same code path, same _score_clusters function — no separate fallback logic.
        cluster_insights: List[Dict] = []
        section_results: Dict[str, Dict] = {}

        if round_budgets:
            for round_cfg in round_budgets:
                rtype = round_cfg.get("type", "")
                pct = round_cfg.get("percentage", 0)
                display = round_cfg.get("display_name") or rtype.replace("_", " ").title()
                section_skills = list(dict.fromkeys(
                    (round_cfg.get("jd_skills") or []) + (round_cfg.get("custom_skills") or [])
                ))

                if rtype == "must_have_skills":
                    cat = "mth"
                    sec_score, entries = _score_clusters(mth_clusters_cfg, section_skills)
                elif rtype == "nice_to_have_skills":
                    cat = "nth"
                    sec_score, entries = _score_clusters(nth_clusters_cfg, section_skills)
                else:
                    cat = "hr"
                    hr_topics = round_cfg.get("topics") or []
                    sec_score, entries = _score_clusters([], hr_topics)

                section_results[cat] = {"score_010": sec_score, "pct": pct, "name": display}
                for e in entries:
                    cluster_insights.append({
                        k: v for k, v in {
                            **e,
                            "category": cat,
                            "section_name": display,
                            "section_pct": pct,
                        }.items() if k != "_c_score"
                    })
        else:
            # No round config — single section from all evaluated skills
            all_evaluated = list(skill_scores_010.keys())
            sec_score, entries = _score_clusters([], all_evaluated)
            section_results["mth"] = {"score_010": sec_score, "pct": 100, "name": "Technical"}
            for e in entries:
                cluster_insights.append({
                    k: v for k, v in {
                        **e,
                        "category": "mth",
                        "section_name": "Technical",
                        "section_pct": 100,
                    }.items() if k != "_c_score"
                })

        # Capability score
        num = sum(
            res["score_010"] * res["pct"]
            for res in section_results.values()
            if res["score_010"] is not None and res["pct"] > 0
        )
        denom = sum(
            res["pct"]
            for res in section_results.values()
            if res["score_010"] is not None and res["pct"] > 0
        )
        capability_score = round(num / denom * 10, 1) if denom > 0 else 0.0

        # Section scores summary
        section_scores_summary = {
            cat: {
                "score": round(res["score_010"] * 10, 1) if res["score_010"] is not None else None,
                "band": _band_from_score_010(res["score_010"]) if res["score_010"] is not None else "Not Covered",
                "section_pct": res["pct"],
                "section_name": res["name"],
            }
            for cat, res in section_results.items()
        }

        return cluster_insights, section_scores_summary, capability_score

    def _extract_strengths_weaknesses(
        self,
        cluster_insights: List[Dict],
        skill_scores_010: Dict[str, float],
    ) -> tuple:
        """Derive strengths and weaknesses from cluster insight skill scores."""
        strengths = []
        weaknesses = []
        seen: set = set()

        for ci in cluster_insights:
            for sk in (ci.get("skill_scores") or []):
                name = sk.get("skill", "")
                if not name or name in seen:
                    continue
                seen.add(name)
                band = sk.get("band", "")
                score = sk.get("score")
                entry = {
                    "skill": name,
                    "band": band,
                    "score": score,
                    "note": sk.get("note", ""),
                }
                if band in ("High", "Strong", "Proficient"):
                    strengths.append(entry)
                elif band in ("Low", "Weak", "Developing", "Not Covered"):
                    weaknesses.append(entry)

        strengths.sort(key=lambda x: (x.get("score") or 0), reverse=True)
        weaknesses.sort(key=lambda x: (x.get("score") or 0))

        return strengths, weaknesses

    def _build_question_history(
        self,
        evaluations: List[Dict],
        qa_pairs: List[Dict],
        existing_history: Optional[List[Dict]],
    ) -> List[Dict]:
        """Build question history from fresh evaluation results.

        Shape uses `question` / `answer` keys (not `question_text` /
        `response_text`) to match the live connection-manager shape and
        what the frontend's Q/A tab + transcript views read. The raw
        qa_pair text is preferred over the LLM-returned field because
        the LLM often abbreviates — the transcript-tab follow-up detector
        fuzzy-matches assistant messages against this text, so storing
        the full utterance keeps that match reliable.
        """
        history = []
        for i, ev in enumerate(evaluations):
            intent = ev.get("question_intent", "explore")
            qa_question = qa_pairs[i]["question"] if i < len(qa_pairs) else ""
            qa_response = qa_pairs[i]["response"] if i < len(qa_pairs) else ""
            qh = {
                "question_number": ev.get("question_number", i + 1),
                "question": qa_question or ev.get("question", ""),
                "answer": qa_response or ev.get("response", ""),
                "response_type": ev.get("response_type", "answered"),
                "topic": ev.get("topic", ""),
                "score": ev.get("score", None),
                "question_intent": intent,
                "is_follow_up": intent in ("follow_up", "probe", "deep_dive"),
            }
            # Copy duration from existing history if available
            if existing_history and i < len(existing_history):
                qh["duration_seconds"] = existing_history[i].get("duration_seconds")
            history.append(qh)
        return history

    @staticmethod
    def _build_question_groups(question_history: List[Dict]) -> List[Dict]:
        """Group follow-up/probe/deep_dive questions under their parent main question.

        Works for BOTH modes:
        - Conversational: explore → follow_up/probe/deep_dive chains (multiple per skill)
        - Timed: main_question → optional 1 follow_up (max 1 per slot)

        Example output (Conversational):
        [
            {
                "q_num": 1, "skill": "Python", "question_intent": "explore",
                "question": "Tell me about your Python experience",
                "answer": "I have 5 years...", "score": 6.0,
                "follow_ups": [
                    {"q_num": 2, "question_intent": "follow_up", "score": 7.5, ...},
                    {"q_num": 3, "question_intent": "deep_dive", "score": 8.0, ...}
                ]
            },
        ]

        Example output (Timed):
        [
            {
                "q_num": 1, "skill": "Python", "question_intent": "main_question",
                "question": "Explain list comprehensions...",
                "answer": "...", "score": 5.0,
                "follow_ups": [
                    {"q_num": 2, "question_intent": "follow_up", "score": 6.0, ...}
                ]
            },
            {
                "q_num": 3, "skill": "React", "question_intent": "main_question",
                "question": "How does useState work?",
                "answer": "...", "score": 7.0,
                "follow_ups": []
            },
        ]
        """
        # Intents that indicate a follow-up to a parent question
        FOLLOWUP_INTENTS = {"follow_up", "probe", "deep_dive"}

        groups: List[Dict] = []
        current_group: Optional[Dict] = None

        for qh in question_history:
            intent = qh.get("question_intent", "explore")
            topic = (qh.get("topic") or "").strip().lower()
            is_followup = intent in FOLLOWUP_INTENTS

            # Check if this is a follow-up to the current group (same topic)
            if is_followup and current_group and topic:
                parent_topic = (current_group.get("skill") or "").strip().lower()
                if parent_topic == topic or parent_topic in topic or topic in parent_topic:
                    current_group["follow_ups"].append({
                        "q_num": qh.get("question_number", 0),
                        "question": qh.get("question") or qh.get("question_text", ""),
                        "answer": qh.get("answer") or qh.get("response_text", ""),
                        "score": qh.get("score"),
                        "question_intent": intent,
                        "response_type": qh.get("response_type", "answered"),
                    })
                    continue

            # Start a new group (main_question in timed / explore in conversational)
            current_group = {
                "q_num": qh.get("question_number", 0),
                "skill": qh.get("topic", ""),
                "question": qh.get("question") or qh.get("question_text", ""),
                "answer": qh.get("answer") or qh.get("response_text", ""),
                "score": qh.get("score"),
                "response_type": qh.get("response_type", "answered"),
                "question_intent": intent,
                "follow_ups": [],
            }
            groups.append(current_group)

        return groups

    def _compute_round_scores(
        self,
        evaluations: List[Dict],
        rounds_config: List[Dict],
        round_budgets: List[Dict],
    ) -> Optional[List[Dict]]:
        """Compute per-round average scores from evaluations."""
        if not round_budgets:
            return None

        # Build topic → round_type mapping
        topic_round: Dict[str, str] = {}
        for rb in round_budgets:
            rtype = rb.get("type", "")
            for sk in (rb.get("jd_skills") or []) + (rb.get("custom_skills") or []) + (rb.get("topics") or []):
                topic_round[sk.lower().strip()] = rtype

        # Group scores by round
        round_scores_map: Dict[str, List[float]] = {}
        for ev in evaluations:
            topic = (ev.get("topic") or "").strip().lower()
            score = ev.get("score")
            if not isinstance(score, (int, float)):
                continue
            # Find which round this topic belongs to
            rtype = topic_round.get(topic)
            if not rtype:
                for k, v in topic_round.items():
                    if topic in k or k in topic:
                        rtype = v
                        break
            if rtype:
                round_scores_map.setdefault(rtype, []).append(float(score))

        rounds = []
        for rb in round_budgets:
            rtype = rb.get("type", "")
            scores = round_scores_map.get(rtype, [])
            avg = round(sum(scores) / len(scores), 2) if scores else 0
            pct = rb.get("percentage", 0)
            rounds.append({
                "type": rtype,
                "average_score": avg,
                "percentage": pct,
                "questions_evaluated": len(scores),
            })

        return rounds

    def _build_empty_evaluation(
        self,
        closing_reason: str = "",
        duration_minutes: float = 0.0,
    ) -> tuple:
        """Return minimal evaluation when no Q&A pairs found."""
        return {
            "evaluations": [],
            "total_questions": 0,
            "duration_minutes": round(duration_minutes, 1),
            "closing_reason": closing_reason,
            "evaluation_version": 3,
            "evaluation_method": "transcript_multi_agent",
            "_note": "No Q&A pairs found in transcript",
        }, 0.0
