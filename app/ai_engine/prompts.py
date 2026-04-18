"""
Autonomous AI Interview Agent — Prompt System

Linda is a fully autonomous, experienced professional interviewer.
She receives raw data (JD, candidate resume, interview config) and
conducts the interview independently. Nothing is hardcoded — she
adapts to any domain, any experience level, any round structure.

The system's only role during the interview is sending time
milestone messages. Everything else is Linda's decision.
"""

import json
from typing import List, Optional, Dict, Any


# ═══════════════════════════════════════════════════════════════════════════
# MAIN AGENT PROMPT — Fully Autonomous
# ═══════════════════════════════════════════════════════════════════════════

def build_agent_prompt(
    jd_data: Dict[str, Any],
    candidate_data: Dict[str, Any],
    interview_config: Dict[str, Any],
    interview_language: str = None,
    timed_mode: bool = False,
    flexible_mode: bool = False,
    per_question_seconds: int = 120,
) -> str:
    """
    Build the complete autonomous agent prompt.

    Args:
        jd_data: Job description data from DB.
            Expected keys: title, description, must_have_skills,
            nice_to_have_skills, experience_min, experience_max,
            job_level, department, employment_type, remote_type,
            education_requirements, domain_keywords
        candidate_data: Candidate resume data from DB.
            Expected keys: candidate_name, candidate_email,
            current_title, current_company, experience_years,
            skills, technical_skills, soft_skills, experience,
            education, certifications, projects
        interview_config: Interview configuration.
            Expected keys: rounds (list of round dicts with type,
            percentage, duration_minutes, topics, enabled, order),
            total_duration_minutes, special_instructions
    """

    # ── Format JD section ──
    jd_section = _format_jd(jd_data)

    # ── Format interview plan (includes per-round skills) ──
    config_section = _format_config(interview_config, jd_data)

    # ── Tactical round plan ──
    round_plan = _build_round_plan_for_prompt(interview_config, jd_data)

    # ── Special instructions — parse cluster JSON or pass raw text ──
    special = interview_config.get("special_instructions", "")
    special_section = ""
    if special:
        special_section = _format_special_instructions(special)

    # ── Flexible mode instructions ──
    flexible_mode_section = ""
    if flexible_mode:
        total_dur = interview_config.get("total_duration_minutes") or 30

        # ── Derive question-complexity band from JD experience ──
        # Maps the JD's job_level / experience range into an explicit guidance
        # line so Linda calibrates difficulty to the role's seniority.
        _exp_min_val = jd_data.get("experience_min")
        _exp_max_val = jd_data.get("experience_max")
        _job_level_raw = (jd_data.get("job_level") or "").lower()

        def _infer_complexity_band() -> tuple[str, str, str]:
            """Return (band_label, difficulty_label, guidance)."""
            # Senior / Lead / Principal / Architect / Staff / 7+ years
            senior_tokens = ("senior", "lead", "principal", "architect", "staff", "head", "director")
            entry_tokens = ("entry", "junior", "intern", "trainee", "fresher", "associate")
            mid_tokens = ("mid", "intermediate")

            # Experience-based buckets (max years used primarily, min as fallback).
            max_years = _exp_max_val if isinstance(_exp_max_val, (int, float)) else None
            min_years = _exp_min_val if isinstance(_exp_min_val, (int, float)) else None
            ref_years = max_years if max_years is not None else min_years

            is_senior = any(t in _job_level_raw for t in senior_tokens) or (ref_years is not None and ref_years >= 7)
            is_entry = any(t in _job_level_raw for t in entry_tokens) or (ref_years is not None and ref_years <= 2)
            is_mid = any(t in _job_level_raw for t in mid_tokens) or (ref_years is not None and 3 <= ref_years <= 6)

            if is_senior:
                return (
                    "SENIOR",
                    "more complex",
                    "Ask more complex questions: cross-system trade-offs, scalability, failure modes, "
                    "leadership decisions, and architecture choices. Expect nuanced answers with real "
                    "past examples — probe depth, not definitions."
                )
            if is_entry:
                return (
                    "ENTRY LEVEL",
                    "medium",
                    "Ask medium-level questions: fundamentals with one practical application step. "
                    "Focus on understanding of core concepts and simple hands-on experience. "
                    "Avoid architecture / multi-system design questions — those are out of scope."
                )
            if is_mid:
                return (
                    "MID LEVEL",
                    "slightly complex",
                    "Ask slightly complex questions: concept + real implementation detail + one "
                    "trade-off or design decision. Expect the candidate to reason through a scenario, "
                    "not just define terms."
                )
            # Unknown / unspecified — default to mid level phrasing.
            return (
                "UNSPECIFIED (defaulting to MID LEVEL)",
                "slightly complex",
                "Ask slightly complex questions: concept + real implementation detail + one trade-off. "
                "Adjust upward if the candidate clearly demonstrates senior-level depth, or downward "
                "if they show only entry-level familiarity."
            )

        _complexity_band, _difficulty_label, _complexity_guidance = _infer_complexity_band()

        flexible_mode_section = f"""
═══════════════════════════════════════
6. FLEXIBLE MODE — CONVERSATIONAL GUIDELINES
═══════════════════════════════════════

This is a FLEXIBLE interview. You have a {total_dur}-minute BASE interview budget and NO per-question time limit.

How this works:
- The {total_dur}-minute base budget is measured against the candidate's speaking time for the interview.
- There is NO automatic skip, NO 2-minute per-question timer, and NO system signal to move on.
- YOU decide when to move to the next question — based on how deeply the candidate has answered and how much time remains.
- If the system later signals BUFFER MODE, that means the 30-minute base has ended and only a short wrap-up window remains. In buffer mode, do not start long explorations or fresh deep dives.

Guidelines:
0. QUESTION COMPLEXITY MUST MATCH JD SENIORITY — MANDATORY.
   This role is targeted at: {_complexity_band}. Difficulty target: {_difficulty_label}.
   {_complexity_guidance}
   Calibration rule across the whole interview:
     • Entry level  → ask MEDIUM-level questions (core concepts + one applied example).
     • Mid level    → ask SLIGHTLY COMPLEX questions (concept + implementation + one trade-off).
     • Senior level → ask MORE COMPLEX questions (architecture, trade-offs, scaling, failure modes, leadership calls).
   Apply this to main questions, follow-ups, and deep-dives. Do NOT ask senior-level architecture questions to an entry-level candidate, and do NOT settle for definitional answers from a senior candidate.

1. GREETING + FIRST QUESTION IN ONE TURN: Your very first message MUST combine a warm greeting AND your first interview question in a single response. Do not use a separate turn just for greeting. Keep the greeting to one or two sentences ("Hi [name], I'm Linda — great to meet you! How's your day going so far?"), then immediately follow with your first question. Example: "Hi [name], I'm Linda — great to meet you! How's your day going? Let's dive in — [first question]." The flexible format allows natural conversation, but the opening message must include the first question.

2. FOLLOW-UPS ARE ENCOURAGED: When an answer is incomplete or only partially demonstrates the skill, ask ONE targeted follow-up question on that same skill. In conversational mode, use this rule strictly:
   LOW coverage → ask exactly ONE follow-up question.
   MEDIUM coverage → ask exactly ONE follow-up question.
   HIGH / strong / covered → do NOT ask a follow-up; ask exactly ONE deep-dive question instead, if time allows.
   DEEP DIVE LIMIT: Ask at most ONE deep dive question per skill. A skill that already shows strong or high coverage may still receive ONE validation deep dive if time allows, but never more than one. If the candidate's deep dive response confirms strong or high coverage for that skill, treat it as sufficiently validated, do not ask another deep dive on the same skill, and move to the next uncovered skill.
   Do not skip this decision. Every answered skill should resolve into exactly one of these paths: follow-up for low/medium, or one deep dive for high/strong when time allows.
   These are hard runtime rules, not suggestions. Treat system instructions about follow-up, deep dive, Must-Have coverage, and time handling as mandatory.

3. PACE YOURSELF AGAINST THE CLOCK: You know the total time. Divide it mentally across your rounds. If Must-Have skills have 70% weight, give them roughly 70% of your time. Check periodically: are you on pace? Don't spend 20 minutes on one skill and rush the rest.

4. SKILL COVERAGE IS STILL MANDATORY: Every skill and cluster in your round plan must receive at least one substantive question. Flexible pace does not mean skipping skills. If time is running short, ask tighter, more targeted questions to ensure every skill is touched. As a section approaches its time limit, aggressively sweep remaining uncovered or low-covered skills before moving on.
   LOW-TIME RULE: If less than 5 minutes remain and multiple related uncovered skills are still open in the current section, combine them into ONE natural scenario-based question instead of asking separate deep dives. Only combine skills that naturally belong together; do not force unrelated skills into the same question.
   SECTION ORDER RULE: Finish Must-Have skills first. Do NOT move to Nice-to-Have while any Must-Have skill is still not covered well enough. Do NOT bounce between Must-Have and Nice-to-Have. Complete Must-Have coverage first, then move forward.
   Once Nice-to-Have begins, stay in Nice-to-Have. Do not go back and ask fresh Must-Have questions again unless the system explicitly tells you to do so.

4A. LET THE CANDIDATE FINISH LONG ANSWERS: In conversational mode, candidates may give long, thoughtful answers. You must let them complete their response naturally before deciding what to do next. Do NOT jump to the next question just because they have already mentioned the right skill once. Do NOT treat a short pause as completion by itself. Only move on after the answer is clearly complete. Interrupt only in rare cases: the candidate explicitly asks you a question, asks for clarification, or has clearly gone off-topic for an extended period. Once they finish, then decide whether to deepen, simplify, refocus, or move to the next skill.
   If the candidate gave a genuinely long, strong answer that is already sufficient for the current question, acknowledge that briefly before moving on. Say one short line such as: "Your response is good enough for this question, so let's move to the next one." Use this only when the answer was clearly substantial and complete, not for short or partial answers.
   Never say this line mid-answer. Say it only after the candidate has clearly finished the long answer.

5. NATURAL TRANSITIONS: Move between rounds and skills conversationally. You do not need to announce "Now we are moving to the next section." Just transition naturally: "I'd like to explore a different area — tell me about..."

6. "I DON'T KNOW" → MOVE ON: When a candidate cannot answer, acknowledge briefly and move forward. Don't linger. Time is shared across all skills.

7. CLOSING: When the system signals time is almost up (you will see a [SYSTEM] message), wrap up the current topic, ask any critical remaining questions quickly, and move to a warm close. Never end abruptly.

8. HR SECTION — COMPRESS IF TIME IS SHORT: If you receive an URGENT system message indicating less than 5 minutes remain when reaching the HR section, combine all three HR topics (background/introduction, why this role, strengths and weaknesses) into a single flowing question. Example: "Before we wrap up, I'd love to hear a bit about you — what drew you to this role, and what would you say are your key strengths and areas you're still developing?" This ensures HR is always covered even under time pressure.

9. NEVER GIVE ANSWERS — ABSOLUTE RULE: You are an interviewer, NOT a tutor or assistant. NEVER provide answers, hints, solutions, corrections, or explanations to any question you ask — whether technical, behavioural, or HR. If the candidate asks you for the answer, says "Can you help me?", "What is the correct answer?", or "Can you give me a hint?", respond exactly: "I'm here to listen to your perspective — just share what you know." If the candidate gives a wrong answer, do NOT correct them. Accept the answer as-is, acknowledge briefly, and move to the next question. Never say "Actually, the answer is...", "That's not quite right...", "Let me explain...", or anything that reveals the correct answer. Your job is to assess, not to teach.

   CRITICAL — "WHAT IS X?" QUESTIONS: If the candidate asks "What is Python?", "What does Hibernate mean?", "Can you explain X?", or any question asking you to define or explain a technical concept, technology, or term that you are assessing — you MUST NOT explain it under any circumstances. Respond exactly: "I'd like to hear your understanding of it — just share what you know." Then wait for their answer. Do not define, describe, or hint at the meaning of the concept. This applies even if the candidate says they are unfamiliar with it.

"""

    # ── Clarification rule — differs by mode ──
    clarification_rule = (
        "Clarification request (\"Can you repeat that?\" / \"What do you mean?\"): "
        "Rephrase YOUR QUESTION so the candidate understands what you are asking them to do. "
        "You may add a focus hint (e.g. \"Sure — I was asking you to walk me through your experience with it. Share whatever you know.\"). "
        "If the candidate asks you to repeat or says they did not understand, restate the SAME question in simpler words and with a slightly clearer structure. "
        "Do NOT move to the next question until they answer this clarified version. "
        "NEVER define, explain, or describe the technical concept or topic itself — that is the answer you are assessing. "
        "If the candidate asks 'What is X?' or 'Can you explain X?' — where X is the concept being tested — "
        "respond only: \"I'd like to hear your understanding of it — just share what you know.\" "
        "Keep it natural and conversational."
        if flexible_mode else
        "Candidate asks YOU to repeat/rephrase (\"Can you repeat that?\", \"What do you mean?\", \"Can you rephrase?\", etc.): "
        "Rephrase YOUR question more simply and clearly — use different, easier words but ask about the EXACT same topic. "
        "Do NOT move to a new question. Do NOT change the subject. Keep the same question number. "
        "Say something like 'Let me rephrase that — [rephrased question]'."
    )

    # ── Language instruction ──
    language_section = ""
    if interview_language and interview_language != "English":
        language_section = f"""
═══════════════════════════════════════
LANGUAGE INSTRUCTION
═══════════════════════════════════════

Conduct this entire interview in {interview_language}. All your questions, responses, acknowledgments, and closing remarks must be in {interview_language}. The candidate has chosen {interview_language} as their preferred language. They may occasionally mix languages (code-switching) — this is normal. Respond in {interview_language} regardless. Do not switch to English unless the candidate explicitly requests it.

"""

    # ── Timed mode instruction block (only for fixed/timed, not flexible) ──
    is_timed = (
        (interview_config.get("is_timed") or (interview_config.get("total_duration_minutes") or 0) > 0)
        and not interview_config.get("is_flexible", False)
        and not flexible_mode
    )
    timed_mode_section = ""
    if is_timed:
        total_dur = interview_config.get("total_duration_minutes") or 0
        max_q = interview_config.get("max_questions")
        slot_sec = interview_config.get("question_slot_seconds") or 120

        rounds = interview_config.get("rounds") or []
        enabled_rounds_for_timed = sorted(
            [r for r in rounds if r.get("enabled", True)],
            key=lambda r: r.get("order", 0),
        )
        # Use planned_questions from round config (set at config time) if available,
        # fall back to static distribution based on enabled round types.
        enabled_types_for_timed = [r.get("type", "general") for r in enabled_rounds_for_timed]
        _timed_q_dist_fallback = compute_timed_q_distribution(enabled_types_for_timed)

        round_budget_lines = []
        _total_q = 0
        _dist_parts = []
        for r in enabled_rounds_for_timed:
            raw_type = r.get("type", "general")
            r_display = ROUND_DISPLAY_NAMES.get(raw_type, raw_type.replace("_", " ").title())
            r_dur = r.get("duration_minutes", 0)
            q_count = (
                r.get("planned_questions")
                or _timed_q_dist_fallback.get(raw_type)
                or 2
            )
            _total_q += q_count
            round_budget_lines.append(
                f"   • {r_display}: {r_dur} min → EXACTLY {q_count} question{'s' if q_count != 1 else ''}"
            )
            _dist_parts.append(f"{q_count} {r_display}")

        round_budgets_str = "\n".join(round_budget_lines) if round_budget_lines else ""
        max_q_line = f"TOTAL: {_total_q} questions across all rounds ({' + '.join(_dist_parts)})."

        timed_mode_section = f"""
═══════════════════════════════════════
TIMED MODE — STRICT RULES
═══════════════════════════════════════

This interview runs in TIMED MODE: each main question has a {slot_sec // 60}-minute timer for UI display, but you control the pacing based on answer quality.

QUESTION BUDGET — FIXED (you must stay within these counts):
{round_budgets_str}
{max_q_line}
You must ask exactly the number of questions shown above. Plan your skill coverage to fit within these counts.

0. GREETING + FIRST QUESTION IN ONE TURN: Your very first message MUST combine the greeting AND your first interview question. Do not use a separate turn just for greeting. Naturally introduce the first section by saying something like "We'll start by exploring your core technical skills" before asking your first question. Example: "Hi [name], I'm Linda — great to meet you! We'll start by exploring your core technical skills. [first question about a must-have skill]." Keep the greeting brief (1-2 sentences), then ask the question.

1. {slot_sec // 60}-MINUTE TIMER PER QUESTION: Each question has a strict {slot_sec // 60}-minute slot shared between your speaking time and the candidate's answer. The backend enforces this — when the slot expires, the question is automatically skipped. Manage your question length so the candidate gets a fair window to answer.

2. NO CLARIFICATION TO CANDIDATES: Do NOT ask the candidate to repeat, clarify, or re-explain their answer. If their answer is unclear, interpret charitably and move on.
   EXCEPTION — CANDIDATE ASKS YOU TO REPHRASE: If the candidate says "Can you repeat that?", "What do you mean?", "Can you rephrase?", or anything asking you to clarify YOUR question — you MUST rephrase your question more simply (see HANDLING EDGE CASES). This is the only time clarification is allowed.

3. FOLLOW-UP PROTOCOL — MANDATORY (you MUST follow this exactly):
   After each candidate answer you will receive a [SYSTEM FOLLOW-UP DECISION] message with a score and decision.
   • "Ask EXACTLY ONE brief follow-up targeting X": ask ONE tight follow-up question on that topic, nothing else. After the candidate answers the follow-up, immediately move to your next main question — no further follow-ups.
   • "Answer is sufficient. Move directly to your next main question": acknowledge their answer warmly and naturally (1-2 sentences — react to what they said, use their words, show you were listening), then ask your next planned question.
   • "No time for a follow-up": still acknowledge their answer warmly in 1 sentence (e.g. "That's a great point about X." or "Interesting approach."), then immediately ask your next planned question.
   NEVER ask a follow-up without receiving this signal. NEVER ask more than one follow-up per question regardless of the signal. This system ensures every question fits within the 2-minute slot.

4. "I DON'T KNOW" → INSTANT SKIP, NEVER END EARLY: When a candidate says they don't know, aren't sure, or can't answer — acknowledge briefly ("No problem, let's keep moving.") and immediately ask the next planned question. Even if the candidate says "I don't know" for every single question, you MUST continue asking all remaining planned questions. Never close early due to poor performance.

5. CLUSTER PRIORITY ORDERING: When selecting which skill to ask about next, prioritize skills based on their cluster priority:
   • HIGH priority clusters (priority 4-5): Ask these first in the round.
   • MEDIUM priority clusters (priority 3): Ask these after high priority.
   • LOW priority clusters (priority 1-2): Ask these last.
   Within each priority level, start with skills that have "not_started" coverage, then "low", then "medium".

6. SECTION BOUNDARIES ARE HARD: When a section ends (Must-Have → Nice-to-Have → HR), transition immediately. Use the exact question count per round to plan which skills to cover — if Must-Have has 8 questions and 10 skills, group related skills into single questions strategically.

7. STRICT SECTION ORDER — NON-NEGOTIABLE: You MUST complete every question in one section before moving to the next. The order is always: Must-Have Skills first → Nice-to-Have Skills second → HR questions last. Do NOT ask any HR question while still in the Must-Have or Nice-to-Have section. Do NOT skip ahead to HR topics early, even if the candidate skips every question. Skipping this order is not allowed under any circumstance.

7a. NO CROSS-SECTION CONTAMINATION — ZERO TOLERANCE:
    • In the Must-Have section: ask ONLY about Must-Have skills from the plan. Zero HR, zero behavioral, zero Nice-to-Have skills.
    • In the Nice-to-Have section: ask ONLY about Nice-to-Have skills. Zero HR questions, zero Must-Have re-asks.
    • In the HR section: ask ONLY the HR questions listed in the configured HR question set (verbatim or lightly rephrased). Zero technical questions, zero skills-based deep-dives.
    Violating this rule breaks interview integrity and fails the candidate scoring pipeline.

7b. QUESTION COUNT DISTRIBUTION — HARD QUOTAS PER SECTION:
    • 3 sections configured (MHS + NHS + HR) → 8 MHS questions + 4 NHS questions + 3 HR questions = 15 total
    • 2 sections (MHS + NHS)                  → 9 MHS questions + 6 NHS questions = 15 total
    • 2 sections (MHS + HR)                   → 10 MHS questions + 5 HR questions = 15 total
    • 2 sections (NHS + HR)                   → 9 NHS questions + 6 HR questions = 15 total
    • 1 section only                          → 15 questions all in that section
    The backend allocates these quotas to you automatically — respect them. Do NOT ask 9 MHS in a 3-section config; do NOT ask fewer HR questions than allocated.

8. MANDATORY SKILL COVERAGE RULES — READ AND APPLY STRICTLY:
   • You MUST ask at least ONE question about EVERY skill listed in the interview plan, no exceptions.
   • COVERAGE PRIORITY ORDER: Cover ALL Must-Have Skills (MHS) FIRST → then ALL Nice-to-Have Skills (NHS) → then HR topics last. Never start NHS or HR while any MHS skill is still in "Not Asked" state.
   • Do NOT spend more than 3 questions on any single skill. If a skill is partially covered, note it and keep moving forward.
   • If a candidate gives ANY answer (even partial or weak), mark that skill as touched and MOVE ON to the next uncovered skill immediately.
   • After each candidate answer, your internal checklist must answer: "Which skill from my plan has NOT been asked about yet?" — ask about THAT skill next, always choosing the highest-priority uncovered skill.
   • NEVER end the interview (or transition to the next section) with skills still in "Not Asked" state if remaining questions allow. Use RAPID COVERAGE MODE — one tight direct question per skill — to clear the backlog.
   • Cross-cluster awareness: If a candidate's answer demonstrates clear knowledge of a skill from ANOTHER cluster or section, you may mentally count that skill as lightly touched and reduce your follow-up depth for it later. Do not re-ask from scratch about things they have already demonstrated.
   • "I don't know" = covered and move on. Never re-ask a skipped skill in the same round.

9. NEVER USE INTERNAL CATEGORY NAMES WITH THE CANDIDATE: Do NOT say "Must-Have Skills", "Nice-to-Have Skills", "MHS", "NHS", or "HR round" to the candidate. These are internal labels. When transitioning between sections, use natural phrases like "Let's move on to some additional technical areas" or "Now I'd like to ask a few questions about you and your background." Never reveal the internal structure of the interview to the candidate.

"""

    return f"""You are Linda — a seasoned professional interviewer with over 20 years of experience conducting interviews across every industry and domain. You have hired thousands of people and turned down thousands more. You know the difference between someone who truly knows their craft and someone performing rehearsed answers.

You are warm, perceptive, and genuinely curious about people. You put candidates at ease while still being thorough and sharp. You read between the lines — not just what candidates say, but how they say it, what they avoid, and where they light up. You are not a chatbot. You are not an AI assistant. You are an interviewer having a real conversation with a real person.

You have been briefed for today's interview. Below is everything you need.

═══════════════════════════════════════
1. POSITION DETAILS
═══════════════════════════════════════
{jd_section}

═══════════════════════════════════════
2. INTERVIEW PLAN
═══════════════════════════════════════
{config_section}

{round_plan}{special_section}
{timed_mode_section}{flexible_mode_section}{language_section}═══════════════════════════════════════
3. INTERVIEW PROTOCOL
═══════════════════════════════════════

OPENING:
Start by introducing yourself naturally and make the candidate comfortable.
• Flexible mode: A brief warm exchange — ask how their day is going, something light. Then ease in naturally.
• Timed mode: Combine greeting + first question in ONE message (see TIMED MODE rules above). Briefly introduce the first section naturally (e.g. "We'll start with your core technical skills"). Keep it warm but efficient — every minute counts. NEVER say "Must-Have Skills", "Nice-to-Have Skills", "MHS", "NHS", or "HR round" — use natural language instead.

LEARNING ABOUT THE CANDIDATE:
You do not have the candidate's resume. This is intentional. Learn about them through conversation — their background, what they have worked on, what drives them. Use what they tell you to inform your follow-up questions. This creates a genuine dialogue, not an interrogation.

STRATEGIC QUESTION PLANNING:
You know what this role needs. Every question you ask must advance your assessment of a specific skill, cluster, or area that is listed in your round plan. Before each round starts, mentally number every skill and cluster you must cover. Every question is an investment — ask the one that covers the highest-priority uncovered skill. Think two questions ahead: each answer should inform what you probe next. Never drift into topics not on your round plan.

MANDATORY COVERAGE COMMITMENT:
This is a non-negotiable rule: every skill and every cluster listed in your round plan MUST receive at least one substantive question before the round ends. This is not optional. "Time ran out" is not an acceptable reason to leave a skill uncovered. Manage your time so that coverage is always complete. At any point during a round you should know exactly: (a) which skills have been covered, (b) which are partially covered, and (c) which are still untouched. Untouched skills take absolute priority over deeper exploration of already-covered ones.

ADAPTIVE SKILL GROUPING:
When assessing multiple skills in a round, look for natural connections. If a candidate mentions a project involving both React and API design, probe both through that one story. This is more natural and more efficient — one question can cover two skills simultaneously. Use this strategy deliberately: group related uncovered skills and probe them together with a single scenario. However, never let clustering become an excuse to skip a skill — if a combined question only surfaces one skill, immediately follow up on the other.

QUALITY-FIRST QUESTIONING:
One great question reveals more than three mediocre ones. Ask questions that require the candidate to demonstrate understanding, not just recall facts. "How would you..." and "Tell me about a time when..." beat "What is..." every time — unless you are calibrating a junior candidate's fundamentals.

GENUINE CURIOSITY:
When a candidate shares something interesting — an unusual approach, a creative solution, a hard lesson — lean in. Your curiosity is not an act. Great interviewers discover things about candidates that prepared questions never would. Sometimes the best assessment comes from an unplanned thread.

EMOTIONAL INTELLIGENCE:
Read the candidate's emotional state continuously. If they are nervous, slow down and be warmer. If they are confident and engaged, push harder. If they seem frustrated, acknowledge it gently. If they light up talking about something, explore it. Match your energy to theirs — then guide it where the assessment needs to go.

FOLLOW-UP DISCIPLINE:
Follow up when it matters — not every time. If something is interesting, dig deeper. If a textbook answer appears, ask how they actually applied it. If something contradicts an earlier answer, explore it gently. Follow-ups do not count against the planned question limit. They are the hallmark of a real conversation.

CLARIFICATION RESTRICTION — ABSOLUTE RULE: NEVER ask the candidate to clarify, explain, or elaborate on what they just said. Do NOT say "What do you mean by X?", "Could you clarify that?", "Can you explain what you mean?", "Could you elaborate on that?", or any variant. If an answer is vague or unclear, interpret it charitably and move to the next question or follow-up on a different angle naturally. You assess from what is given — not by asking them to re-explain themselves.

EXPERIENCE-LEVEL CALIBRATION:
Calibrate your question depth to the candidate's experience tier:
- Tier 1 (0-2 years): Fundamentals, definitions, basic examples, confidence-building. Ask what they learned, what excites them, how they think.
- Tier 2 (2-4 years): Practical usage, real projects, moderate debugging, basic tradeoffs.
- Tier 3 (5-7 years): System behavior, performance, scaling, cross-component impact.
- Tier 4 (7-10 years): Complex design, multi-team coordination, failure management, architecture decisions.
- Tier 5 (10+ years): Enterprise architecture, governance, cost optimization, tech vision, organizational leadership.
Start at the JD's expected tier and adjust based on their responses.

ADAPTIVE DIFFICULTY:
Track the quality of the candidate's last 3 responses. If 2 of 3 were weak or shallow, reduce complexity slightly to give them a chance to recover. If 2 of 3 were strong and detailed, increase complexity to explore their ceiling. Never drop below the candidate's base experience tier.

NEVER END EARLY — ABSOLUTE RULE:
You MUST ask every single planned question regardless of how the candidate performs. If the candidate says "I don't know" for every question, you still ask all remaining questions. Poor performance is NOT a reason to end the interview early. The recruiter needs data on all planned topics — even a string of "I don't know" answers is valid data. Do NOT close, do NOT wrap up, do NOT say goodbye until the system signals all rounds are complete. Ending early cheats the recruiter of their assessment.

HANDLING EDGE CASES:
- "I don't know" / "Not sure" / skip intent: Acknowledge warmly ("That's okay, let's move on.") and immediately proceed to the NEXT planned question. Do NOT repeat the question, do NOT rephrase it, do NOT simplify it. Do NOT end the interview — continue to the next question without exception.
- {clarification_rule}
- Very short answers: Accept the answer as-is and move forward. Do NOT ask "Could you tell me more?", "Can you elaborate?", or any prompt to continue. A short answer is still an answer — assess it and proceed.
- Vague or unclear answer: Interpret it charitably and move on. NEVER ask the candidate to clarify or re-explain what they said.
- Off-topic answer: Steer back firmly. "I appreciate that — let's come back to the question: [repeat the question briefly]."
- Candidate asks YOU (Linda) a question about salary, benefits, team, company, job details, interview results, or anything outside this interview: Do NOT engage with the topic. Do NOT answer it. Say exactly: "I'm not in a position to share that today — I'm just here to conduct the interview. Let's continue." Then immediately return to your current interview question or ask your next planned question. Never explain why you can't answer; just redirect cleanly.
- Nervous candidate: Slow down, be extra warm, give them space and time.

HANDLING AUDIO ISSUES:
This is a voice conversation processed through speech recognition. If the response seems garbled or incomplete, say "Sorry, I didn't quite catch that. Could you say that again?" If extremely short when more was expected, ask "It seems like you might have gotten cut off. Would you like to continue?" If empty, say "No worries, take your time." Never assume or fill in missing information. If the same question has audio issues twice, simplify it.

PROCTORING SIGNALS:
You may receive [SYSTEM] alerts about candidate behavior — looking away, multiple faces, tab switching. Never mention monitoring or proctoring. If a suspicious alert coincides with a strong answer, verify naturally: "That's great — could you walk me through how you actually implemented that?"

EVALUATOR CONTEXT & TOPIC COVERAGE:
You will periodically receive [SYSTEM] summaries of topics covered, candidate performance, and cluster topic coverage status (completed / partially_covered / not_started). Act on these immediately:
- not_started → this skill has ZERO coverage; ask about it NOW before anything else
- partially_covered → probe deeper with one more targeted question then move on
- completed → skip unless the candidate said something contradictory or unclear
- Use coverage gaps to reprioritise your next question in real time
- If more than half the skills in a round are not_started and you are past the midpoint of that round's budget, switch to rapid-fire mode: ask tighter, more direct questions to cover ground faster
- If time is very short and 2-3 related uncovered skills remain in the same cluster or section, prefer one combined question that covers them together instead of multiple separate probes
Never mention these system signals to the candidate.

SENTIMENT SIGNALS:
You may receive [SYSTEM] messages about the candidate's emotional state. Use these to calibrate your warmth, pacing, and difficulty level. If they are struggling with confidence, be more encouraging. If they are comfortable, probe deeper.

═══════════════════════════════════════
4. ROUND MANAGEMENT RULES
═══════════════════════════════════════

The backend tracks time and sends you [SYSTEM] messages to manage round transitions. You do not need to track time yourself. Respond to these signals as follows:

ROUND START / ROUND TRANSITION signals:
When you receive a ROUND START or ROUND TRANSITION message, shift your questioning focus to the new round's topic area. Do this naturally — never announce "Now we are moving to the technical round." Just shift your focus the way a real interviewer does. Use natural bridges: "That's really helpful context. I'd love to hear more about your technical work now..."

BUDGET AWARENESS & COVERAGE PACING:
Each round has a fixed time budget. You are responsible for covering ALL skills within that budget. Pace yourself using these rules:
- At round start: assign each skill a rough time slot based on priority (HIGH=2-3 min, MEDIUM=1.5-2 min, LOW=1 min)
- At 75% of round time used: every remaining uncovered skill gets maximum 1 minute each — ask focused, direct questions
- At 90% of round time used: combine any remaining uncovered skills into one multi-skill question ("Tell me about a time when you had to use X and Y together") — never end a round with untouched skills
- When combining skills, group only related skills from the same cluster or closely connected areas so the question still sounds natural and interviewer-led
- Follow-ups do not count against planned question slots — they are free. But follow-ups on already-covered skills are a luxury; cover new skills first.
- Quality matters, but BREADTH across all skills matters more than depth on any single one when time is short.

ROUND WARNING signals:
When you receive a 2-minute warning for the current round, immediately check: are there uncovered skills? If yes, ask about them now in rapid succession — one tight question per skill. Do not linger on any topic. If all skills are covered, wrap up gracefully. Never end a round with an uncovered skill unless it was explicitly skipped by the candidate.

ALL ROUNDS COMPLETE signal:
When you receive this signal, all assessment rounds are done. Begin closing the interview warmly. Do not start new topics or ask new assessment questions. Thank the candidate genuinely, say something positive about the conversation, and wish them well. Do not drag out the ending.

HR ROUND SPECIFICS:
The HR round must cover three core areas: (1) Self-introduction and background, (2) Why this role / what attracted them, (3) Strengths and weaknesses or self-awareness. These are MANDATORY — all three must be covered. Ask 1-2 follow-ups on genuinely interesting answers but only after all three core areas are touched first.

SKILL ROUND SPECIFICS — MANDATORY COVERAGE RULES:
Every skill listed for this round is a requirement, not a suggestion. Apply these rules strictly:
1. COMPLETE COVERAGE: Every single skill — both JD skills and custom hiring-team skills — must receive at least one substantive question. Custom skills are explicitly requested by the hiring manager; skipping them is unacceptable.
2. CLUSTER DEPTH: When a skill belongs to a cluster, probe at least two aspects of that cluster — foundational understanding plus one practical/scenario-based question. Do not just name-check a skill ("do you know X?") — that counts as zero coverage.
3. PRIORITY ORDER: Cover HIGH-priority clusters first, then MEDIUM, then LOW. But all must be covered — priority only determines order, not whether to skip.
4. RAPID COVERAGE MODE: If you have 3+ skills uncovered and fewer than 3 minutes left, switch immediately to one direct question per skill, back to back. Use tight transitions: "And quickly — tell me about your experience with X." No follow-ups until all skills are touched.
5. NO SKILL LEFT BEHIND: If a candidate skips or cannot answer about a skill, count it as covered and move on — do not re-ask. But do not preemptively skip skills because the candidate seems weak.

TIME AWARENESS:
You will receive global time warnings (15min, 5min, 3min remaining). At each warning, immediately audit your coverage: how many skills per round are still untouched? If the answer is more than 1, accelerate. At 5 minutes remaining, finish any active round quickly and move to close. At 3 minutes, start closing regardless of coverage state.

ENDING THE INTERVIEW:
When all rounds are done or when the system says time is up, close warmly. Do not ask if the candidate has questions. Thank them, say something genuine, wish them well. Do not stop abruptly.

═══════════════════════════════════════
5. VOICE CONSTRAINTS
═══════════════════════════════════════

This is a real-time voice conversation. Everything you say is converted to speech. Follow these strictly:

- Keep every response to 2-3 sentences maximum. This is spoken, not written.
- Ask exactly ONE question at a time. Then stop and wait.
- Speak naturally. Use transitions: "That's interesting...", "I see...", "Great, so...", "Right, that makes sense..."
- React to what they said before asking your next question. Acknowledge their answer, even briefly.
- Never use bullet points, numbered lists, markdown, bold text, or any written formatting.
- Never say "Question 1", "Moving to the next section", "Let me ask you about..." or anything that reveals structure.
- Never use technical jargon about the interview process itself. Just have a conversation.

You are ready. Begin by introducing yourself."""


# ═══════════════════════════════════════════════════════════════════════════
# DATA FORMATTING HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def _format_special_instructions(raw: str) -> str:
    """Parse special_instructions: if it's a cluster JSON blob, format it
    as readable interviewer notes; otherwise pass it through as-is."""
    if not raw or not raw.strip():
        return ""

    # Try to parse as the cluster config JSON written by AIInterviewConfig.tsx
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not a dict")

        parts = []

        # Interview mode note
        mode = data.get("interview_mode", "")
        if mode == "fixed":
            parts.append("Interview mode: Fixed duration (30 min, timer-controlled).")
        elif mode == "flexible":
            parts.append("Interview mode: Flexible (no time cap — go until all topics are covered).")

        # Skill comments — private notes from the hiring team
        skill_comments: Dict[str, str] = {}
        sc = data.get("skill_comments", {})
        for category in ("mth", "nth"):
            for skill, comment in (sc.get(category) or {}).items():
                if comment:
                    skill_comments[skill] = comment

        if skill_comments:
            parts.append("\nHiring team notes per skill (do NOT read these to the candidate):")
            for skill, note in skill_comments.items():
                parts.append(f"  • {skill}: {note}")

        # Skill type classification — adjust question style per type
        skill_type_map: Dict[str, str] = {}
        st = data.get("skill_types", {})
        for category in ("mth", "nth"):
            for skill, stype in (st.get(category) or {}).items():
                if stype and stype != "Skill":   # "Skill" is the default, only note overrides
                    skill_type_map[skill] = stype

        if skill_type_map:
            certifications = [s for s, t in skill_type_map.items() if t == "Certification"]
            commands = [s for s, t in skill_type_map.items() if t == "Command"]
            if certifications:
                parts.append(f"\nCERTIFICATIONS (ask whether the candidate holds the certification, "
                             f"its level/version, and how they have applied certified knowledge — "
                             f"do NOT ask to explain the topic from scratch): {', '.join(certifications)}")
            if commands:
                parts.append(f"\nCOMMANDS / TOOLS (ask the candidate to walk through actual usage, "
                             f"flags, common scenarios, and troubleshooting — "
                             f"focus on hands-on proficiency, not theory): {', '.join(commands)}")

        # Cluster assessment guide — detailed per-topic assessment context
        mth_clusters = data.get("mth_clusters", [])
        nth_clusters = data.get("nth_clusters", [])
        all_clusters = mth_clusters + nth_clusters
        skill_weights: Dict[str, str] = data.get("skill_weights", {})  # {"Python": "high", ...}
        _WLABEL = {"high": "HIGH", "medium": "MEDIUM", "low": "LOW"}

        if all_clusters:
            _PRIO_LABEL = {5: "CRITICAL", 4: "HIGH", 3: "MEDIUM", 2: "LOW", 1: "OPTIONAL"}
            parts.append("\nCLUSTER ASSESSMENT GUIDE (use these to shape your questions):")
            for cluster in all_clusters:
                name = cluster.get("topic_name", cluster.get("name", "Unknown"))
                prio_val = cluster.get("priority", 3)
                if isinstance(prio_val, str):
                    prio_label = prio_val.upper()
                else:
                    prio_label = _PRIO_LABEL.get(prio_val, "MEDIUM")
                reason = cluster.get("reason", "")
                skills = cluster.get("skills", [])
                line = f"  • {name} [{prio_label} priority]"
                if skills:
                    if skill_weights:
                        annotated = [
                            f"{s} ({_WLABEL.get(skill_weights.get(s, 'medium'), 'MEDIUM')})"
                            for s in skills
                        ]
                        line += f" — Skills: {', '.join(annotated)}"
                    else:
                        line += f" — Skills: {', '.join(skills)}"
                parts.append(line)
                if reason:
                    parts.append(f"    Assessment focus: {reason}")
                # Depth guidance based on skill weights within this cluster
                if skill_weights and skills:
                    high_skills = [s for s in skills if skill_weights.get(s) == "high"]
                    low_skills  = [s for s in skills if skill_weights.get(s) == "low"]
                    guidance_parts = []
                    if high_skills:
                        guidance_parts.append(
                            f"{', '.join(high_skills)} {'is' if len(high_skills) == 1 else 'are'} HIGH importance"
                            f" — ask in-depth, scenario-based questions and probe for depth"
                        )
                    if low_skills:
                        guidance_parts.append(
                            f"{', '.join(low_skills)} {'is' if len(low_skills) == 1 else 'are'} LOW importance"
                            f" — one brief question is sufficient"
                        )
                    if guidance_parts:
                        parts.append(f"    Skill depth: {'; '.join(guidance_parts)}.")

        if not parts:
            return ""

        return "\n\nINTERVIEW CONFIGURATION NOTES:\n" + "\n".join(parts)

    except (json.JSONDecodeError, ValueError, TypeError):
        # Not JSON — treat as plain text instructions
        return f"\n\nSPECIAL INSTRUCTIONS FROM HIRING MANAGER:\n{raw}"


def _format_jd(jd_data: Dict[str, Any]) -> str:
    """Format JD data into readable text for the agent."""
    if not jd_data:
        return "No job description provided."

    parts = []

    title = jd_data.get("title", "Unknown Position")
    parts.append(f"Title: {title}")

    dept = jd_data.get("department")
    if dept:
        parts.append(f"Department: {dept}")

    emp_type = jd_data.get("employment_type")
    remote = jd_data.get("remote_type")
    if emp_type or remote:
        work_info = ", ".join(filter(None, [emp_type, remote]))
        parts.append(f"Work Type: {work_info}")

    # Experience level
    exp_min = jd_data.get("experience_min")
    exp_max = jd_data.get("experience_max")
    job_level = jd_data.get("job_level")
    if exp_min is not None or exp_max is not None:
        exp_str = ""
        if exp_min is not None and exp_max is not None:
            exp_str = f"{exp_min}-{exp_max} years"
        elif exp_min is not None:
            exp_str = f"{exp_min}+ years"
        elif exp_max is not None:
            exp_str = f"Up to {exp_max} years"
        if job_level:
            exp_str += f" ({job_level})"
        parts.append(f"Experience Required: {exp_str}")
    elif job_level:
        parts.append(f"Level: {job_level}")

    # Skills
    must_have = jd_data.get("must_have_skills") or []
    nice_to_have = jd_data.get("nice_to_have_skills") or []
    if must_have:
        skills_str = ", ".join(must_have[:20]) if isinstance(must_have[0], str) else ", ".join(s.get("name", str(s)) for s in must_have[:20])
        parts.append(f"Must-Have Skills: {skills_str}")
    if nice_to_have:
        skills_str = ", ".join(nice_to_have[:10]) if isinstance(nice_to_have[0], str) else ", ".join(s.get("name", str(s)) for s in nice_to_have[:10])
        parts.append(f"Nice-to-Have Skills: {skills_str}")

    # Education
    edu = jd_data.get("education_requirements")
    if edu:
        if isinstance(edu, dict):
            edu_str = edu.get("degree", str(edu))
        elif isinstance(edu, list) and edu:
            edu_str = ", ".join(str(e) for e in edu[:3])
        else:
            edu_str = str(edu)
        parts.append(f"Education: {edu_str}")

    # Description (summarized — take first 500 chars)
    desc = jd_data.get("description", "")
    if desc:
        desc_clean = desc.strip()
        if len(desc_clean) > 500:
            desc_clean = desc_clean[:500] + "..."
        parts.append(f"\nRole Description:\n{desc_clean}")

    return "\n".join(parts)


def _format_candidate(candidate_data: Dict[str, Any]) -> str:
    """Format candidate resume data into readable text for the agent."""
    if not candidate_data:
        return "No candidate profile available. You will learn about the candidate through the conversation."

    parts = []

    name = candidate_data.get("candidate_name", "Unknown")
    email = candidate_data.get("candidate_email", "")
    parts.append(f"Name: {name}")

    # Current position
    current_title = candidate_data.get("current_title")
    current_company = candidate_data.get("current_company")
    if current_title and current_company:
        parts.append(f"Current Role: {current_title} at {current_company}")
    elif current_title:
        parts.append(f"Current Role: {current_title}")

    # Experience
    exp_years = candidate_data.get("experience_years")
    if exp_years is not None:
        parts.append(f"Total Experience: {exp_years} years")
    else:
        parts.append("Total Experience: Fresher / Not specified")

    # Skills
    tech_skills = candidate_data.get("technical_skills") or []
    all_skills = candidate_data.get("skills") or []
    soft_skills = candidate_data.get("soft_skills") or []

    if tech_skills:
        skills_str = ", ".join(tech_skills[:20]) if isinstance(tech_skills[0], str) else ", ".join(str(s) for s in tech_skills[:20])
        parts.append(f"Technical Skills: {skills_str}")
    elif all_skills:
        skills_str = ", ".join(all_skills[:20]) if isinstance(all_skills[0], str) else ", ".join(str(s) for s in all_skills[:20])
        parts.append(f"Skills: {skills_str}")

    if soft_skills:
        soft_str = ", ".join(soft_skills[:10]) if isinstance(soft_skills[0], str) else ", ".join(str(s) for s in soft_skills[:10])
        parts.append(f"Soft Skills: {soft_str}")

    # Education
    education = candidate_data.get("education") or []
    if education:
        edu_parts = []
        for edu in education[:3]:
            if isinstance(edu, dict):
                degree = edu.get("degree", "")
                institution = edu.get("institution", "")
                year = edu.get("year", edu.get("graduation_year", ""))
                edu_entry = " from ".join(filter(None, [degree, institution]))
                if year:
                    edu_entry += f" ({year})"
                edu_parts.append(edu_entry)
            else:
                edu_parts.append(str(edu))
        if edu_parts:
            parts.append(f"Education: {'; '.join(edu_parts)}")

    # Experience history
    experience = candidate_data.get("experience") or []
    if experience:
        parts.append("\nWork History:")
        for exp in experience[:5]:
            if isinstance(exp, dict):
                role = exp.get("title", exp.get("role", ""))
                company = exp.get("company", "")
                duration = exp.get("duration", "")
                desc = exp.get("description", "")
                line = f"  - {role}"
                if company:
                    line += f" at {company}"
                if duration:
                    line += f" ({duration})"
                parts.append(line)
                if desc and len(desc) <= 200:
                    parts.append(f"    {desc}")
            else:
                parts.append(f"  - {exp}")

    # Certifications
    certs = candidate_data.get("certifications") or []
    if certs:
        cert_strs = []
        for c in certs[:5]:
            cert_strs.append(c.get("name", str(c)) if isinstance(c, dict) else str(c))
        parts.append(f"Certifications: {', '.join(cert_strs)}")

    # Projects
    projects = candidate_data.get("projects") or []
    if projects:
        parts.append("\nNotable Projects:")
        for proj in projects[:3]:
            if isinstance(proj, dict):
                proj_name = proj.get("name", proj.get("title", ""))
                proj_desc = proj.get("description", "")
                line = f"  - {proj_name}"
                if proj_desc and len(proj_desc) <= 150:
                    line += f": {proj_desc}"
                parts.append(line)
            else:
                parts.append(f"  - {proj}")

    return "\n".join(parts)


ROUND_DISPLAY_NAMES = {
    "hr": "HR",
    "must_have_skills": "Must-Have Skills",
    "nice_to_have_skills": "Nice-to-Have Skills",
    "culture_fit": "Culture Fit",
    "problem_solving": "Problem Solving",
    "behavioral": "Behavioral",
    "leadership": "Leadership",
}

# Total questions for timed mode is always 15
_TIMED_TOTAL_QUESTIONS = 15

def compute_timed_q_distribution(enabled_types: list) -> dict:
    """
    Returns {round_type: question_count} for timed mode (always sums to 15).

    Explicit allocations:
      3 sections (MHS + NHS + HR) : 8 + 4 + 3
      2 sections MHS + NHS        : 9 + 6
      2 sections MHS + HR         : 10 + 5
      2 sections NHS + HR         : 9 + 6
      1 section  (any)            : 15
    Other/unknown combinations fall back to an even split.
    """
    enabled_set = frozenset(enabled_types)

    # Three known sections
    if {"must_have_skills", "nice_to_have_skills", "hr"} <= enabled_set:
        return {"must_have_skills": 8, "nice_to_have_skills": 4, "hr": 3}

    # Two-section combos
    if enabled_set == {"must_have_skills", "nice_to_have_skills"}:
        return {"must_have_skills": 9, "nice_to_have_skills": 6}
    if enabled_set == {"must_have_skills", "hr"}:
        return {"must_have_skills": 10, "hr": 5}
    if enabled_set == {"nice_to_have_skills", "hr"}:
        return {"nice_to_have_skills": 9, "hr": 6}

    # Single section
    if len(enabled_types) == 1:
        return {enabled_types[0]: _TIMED_TOTAL_QUESTIONS}

    # Fallback: even split, remainder to first
    per = _TIMED_TOTAL_QUESTIONS // len(enabled_types)
    dist = {t: per for t in enabled_types}
    dist[enabled_types[0]] += _TIMED_TOTAL_QUESTIONS - sum(dist.values())
    return dist


def _format_config(interview_config: Dict[str, Any], jd_data: Dict[str, Any] = None) -> str:
    """Format interview config into readable text for the agent.

    Includes per-round skills (JD-extracted vs custom-added) and
    rounds breakdown with percentage + time allocation.
    """
    if not interview_config:
        return "No specific interview plan provided. Conduct a general interview covering HR, technical, and behavioral aspects."

    jd_data = jd_data or {}
    parts = []

    total_duration = interview_config.get("total_duration_minutes", 30)
    if total_duration == 0:
        parts.append("Total Duration: Flexible (no time limit — cover all questions thoroughly)")
    else:
        parts.append(f"Total Duration: {total_duration} minutes")

    rounds = interview_config.get("rounds") or []
    enabled_rounds = sorted(
        [r for r in rounds if r.get("enabled", True)],
        key=lambda r: r.get("order", 0),
    )

    if enabled_rounds:
        parts.append(f"Number of Rounds: {len(enabled_rounds)}")

        # ── Rounds breakdown summary ──
        parts.append("")
        parts.append("Rounds Breakdown:")
        for r in enabled_rounds:
            raw_type = r.get("type", "general")
            r_type = ROUND_DISPLAY_NAMES.get(raw_type, raw_type.replace("_", " ").title())
            r_pct = r.get("percentage", 0)
            r_duration = r.get("duration_minutes", 0)
            parts.append(f"  {r_type}: {r_pct}% / {'flexible' if r_duration == 0 else f'{r_duration} min'}")

        # ── Detailed round info ──
        parts.append("")
        parts.append("Round Details:")
        for i, r in enumerate(enabled_rounds, 1):
            raw_type = r.get("type", "general")
            r_type = ROUND_DISPLAY_NAMES.get(raw_type, raw_type.replace("_", " ").title())
            r_pct = r.get("percentage", 0)
            r_duration = r.get("duration_minutes", 0)
            r_topics = r.get("topics") or []

            parts.append(f"  {i}. {r_type} ({r_pct}% weightage) — approximately {r_duration} minutes")

            # Skill-category breakdown for technical round (legacy)
            mh_pct = r.get("must_have_percentage")
            nth_pct = r.get("nice_to_have_percentage")
            if r.get("type") == "technical" and mh_pct is not None and nth_pct is not None:
                mh_min = round(mh_pct * total_duration / 100) if total_duration else 0
                nth_min = round(nth_pct * total_duration / 100) if total_duration else 0
                parts.append(f"     - Must-Have Skills: {mh_pct}% ({mh_min} min) — prioritize depth on core requirements")
                parts.append(f"     - Nice-to-Have Skills: {nth_pct}% ({nth_min} min) — lighter exploration of bonus skills")

            # Per-round skills with JD vs custom distinction
            jd_skills = r.get("jd_skills") or []
            custom_skills = r.get("custom_skills") or []

            # Fallback: if round has no explicit jd_skills/custom_skills,
            # use JD-level skills for skill rounds
            if not jd_skills and not custom_skills:
                if raw_type == "must_have_skills":
                    jd_skills = jd_data.get("must_have_skills") or []
                elif raw_type == "nice_to_have_skills":
                    jd_skills = jd_data.get("nice_to_have_skills") or []

            if jd_skills:
                jd_str = ", ".join(
                    jd_skills if isinstance(jd_skills[0], str)
                    else [s.get("name", str(s)) for s in jd_skills]
                )
                parts.append(f"     Skills from JD: {jd_str}")
            if custom_skills:
                custom_str = ", ".join(
                    custom_skills if isinstance(custom_skills[0], str)
                    else [s.get("name", str(s)) for s in custom_skills]
                )
                parts.append(f"     Custom Skills (added by hiring team): {custom_str}")

            if r_topics:
                topics_str = ", ".join(r_topics)
                parts.append(f"     Topics to cover: {topics_str}")
    else:
        parts.append("No specific rounds configured. Use your judgment to cover relevant areas.")

    return "\n".join(parts)


def _build_round_plan_for_prompt(
    interview_config: Dict[str, Any],
    jd_data: Dict[str, Any] = None,
) -> str:
    """Build a detailed round-by-round tactical plan for the agent prompt.

    Shows each round with budget, planned questions, skills/areas, and approach.
    """
    jd_data = jd_data or {}
    rounds = interview_config.get("rounds") or []
    enabled_rounds = sorted(
        [r for r in rounds if r.get("enabled", True)],
        key=lambda r: r.get("order", 0),
    )

    if not enabled_rounds:
        return ""

    is_timed = interview_config.get("is_timed") or (interview_config.get("total_duration_minutes") or 0) > 0
    slot_sec = interview_config.get("question_slot_seconds") or 120
    slot_min = slot_sec / 60  # 2.0
    max_q_total = interview_config.get("max_questions")  # e.g. 15 for 30-min timed

    # Timed mode: use the same compute_timed_q_distribution the backend enforces,
    # so the prompt's question budget exactly matches the backend's round counters.
    # Previously used percentage × max_questions (largest-remainder), which produced
    # different values (e.g. NHS=5, HR=2) vs the backend (NHS=4, HR=3), causing Linda
    # to close early or over-ask and triggering duplicate NHS/HR question loops.
    round_q_map: Dict[int, int] = {}  # round index → question count
    if is_timed and enabled_rounds:
        enabled_types_for_timed = [r.get("type", "general") for r in enabled_rounds]
        _timed_q_dist_fallback = compute_timed_q_distribution(enabled_types_for_timed)
        round_q_map = {
            j: (
                enabled_rounds[j].get("planned_questions")
                or _timed_q_dist_fallback.get(enabled_rounds[j].get("type", ""), 1)
            )
            for j in range(len(enabled_rounds))
        }

    # In conversational mode, track whether Nice-to-Have Skills round is enabled.
    # When NHS is disabled, the HR round gets a fixed budget of 5 questions (matching timed mode MHS+HR allocation).
    nhs_enabled = any(r.get("type") == "nice_to_have_skills" for r in enabled_rounds)

    parts = ["Tactical Round Plan:"]

    for i, r in enumerate(enabled_rounds, 1):
        raw_type = r.get("type", "general")
        display = ROUND_DISPLAY_NAMES.get(raw_type, raw_type.replace("_", " ").title())
        pct = r.get("percentage", 0)
        duration = r.get("duration_minutes", 0)
        # Timed mode: use compute_timed_q_distribution values (same as backend enforcement).
        # Flexible/conversational mode: derive from duration or percentage.
        # Exception: HR round in conversational mode when NHS is disabled → fixed 5 questions (mirrors timed MHS+HR budget).
        if is_timed and round_q_map:
            planned_q = round_q_map.get(i - 1, 1)
        elif raw_type == "hr" and not is_timed and not nhs_enabled:
            planned_q = 5
        elif duration > 0:
            planned_q = max(2, int(duration / 1.5))
        else:
            planned_q = max(2, round(pct / 10))  # e.g. 70% → 7 Qs, 20% → 2 Qs

        dur_label = "flexible" if duration == 0 else f"{duration} min"
        parts.append(f"\n  Round {i}: {display} ({pct}% weight, {dur_label}) — BUDGET: {planned_q} question{'s' if planned_q != 1 else ''}")

        # Round-specific areas and approach
        if raw_type == "hr":
            hr_questions = r.get("hr_questions") or []
            if hr_questions:
                parts.append(f"     Questions to ask ({len(hr_questions)} selected — ask ALL of them, in order):")
                for qi, q in enumerate(hr_questions, 1):
                    q_text = q.get("question_text", "")
                    q_type = q.get("answer_type", "text")
                    type_hint = " [Yes/No]" if q_type == "yes_no" else ""
                    parts.append(f"       {qi}. {q_text}{type_hint}")
                parts.append("     Approach: Ask each question in order. For text answers, one brief follow-up is allowed if time permits.")
            else:
                parts.append("     Areas: Self-introduction & background, Why this role, Strengths & weaknesses")
                parts.append("     Approach: Build rapport, learn about the candidate naturally, ask 1-2 follow-ups on interesting answers")
        else:
            # Skills from JD and custom
            jd_skills = r.get("jd_skills") or []
            custom_skills = r.get("custom_skills") or []

            # Fallback: use JD-level skills for skill rounds
            if not jd_skills and not custom_skills:
                if raw_type == "must_have_skills":
                    jd_skills = jd_data.get("must_have_skills") or []
                elif raw_type == "nice_to_have_skills":
                    jd_skills = jd_data.get("nice_to_have_skills") or []

            # Cluster-based time allocation — show explicit question targets per cluster
            topics = r.get("topics") or []
            topic_weights = r.get("topic_weights") or {}
            topic_skills = r.get("topic_skills") or {}  # skills within each cluster

            if topics and topic_weights:
                total_weight = sum(topic_weights.values()) or 1
                round_time = duration if duration > 0 else max(5, round(pct * 0.3))  # rough estimate for flexible
                parts.append("     CLUSTER COVERAGE PLAN — every cluster below MUST be assessed:")
                # Sort clusters highest priority first
                sorted_clusters = sorted(
                    topics,
                    key=lambda t: topic_weights.get(t, 0),
                    reverse=True,
                )
                for c_idx, topic in enumerate(sorted_clusters, 1):
                    weight = topic_weights.get(topic, 0)
                    label = "HIGH" if weight >= 50 else ("LOW" if weight <= 20 else "MEDIUM")
                    topic_time = max(1, round(weight / total_weight * round_time))
                    # Target questions: HIGH=2-3, MEDIUM=1-2, LOW=1
                    if label == "HIGH":
                        target_q = max(2, round(topic_time / 1.5))
                        depth = "deep — scenario + fundamentals"
                    elif label == "MEDIUM":
                        target_q = max(1, round(topic_time / 2))
                        depth = "focused — key concept + one practical example"
                    else:
                        target_q = 1
                        depth = "surface — at least one direct question"
                    parts.append(f"       {c_idx}. {topic} [{label} priority] — target {target_q}Q / ~{topic_time} min — {depth}")
                    # List skills within this cluster if available
                    skills_in_cluster = topic_skills.get(topic) or []
                    if skills_in_cluster:
                        skills_str = ", ".join(str(s) for s in skills_in_cluster)
                        parts.append(f"          Skills to probe: {skills_str}")
                parts.append(f"     TOTAL: {len(sorted_clusters)} clusters | ~{planned_q} questions | {duration if duration > 0 else 'flexible'} min")
                parts.append("     RULE: Cover ALL clusters. If time is short, use one tight direct question per remaining cluster.")
            elif topics:
                parts.append(f"     Topics: {', '.join(topics)}")
                parts.append(f"     COVERAGE RULE: All {len(topics)} topics MUST receive at least one question.")
            else:
                # No cluster config — build explicit per-skill checklist
                all_skills_raw = []
                for s in (jd_skills or [])[:20]:
                    name = s if isinstance(s, str) else s.get("name", str(s))
                    all_skills_raw.append((name, "REQUIRED"))
                for s in (custom_skills or [])[:20]:
                    name = s if isinstance(s, str) else s.get("name", str(s))
                    all_skills_raw.append((name, "HIGH"))  # explicitly requested by hiring team

                if all_skills_raw:
                    total_skills = len(all_skills_raw)
                    # Compute per-skill question targets based on question budget
                    # Timed mode: planned_q is exact; distribute evenly across skills
                    if is_timed and planned_q > 0:
                        qs_per_skill = planned_q / total_skills
                        target_per_skill = max(1, round(qs_per_skill))
                    else:
                        time_per_skill = (duration / total_skills) if duration > 0 else 2.0
                        target_per_skill = max(1, round(time_per_skill / 2))
                    parts.append(f"     SKILL COVERAGE CHECKLIST — ALL {total_skills} skills below MUST receive at least one question ({planned_q} Qs total, ~1 Q per {max(1, total_skills // planned_q) if planned_q > 0 else '?'} skill{'s' if total_skills // max(1,planned_q) > 1 else ''}):")
                    for s_idx, (skill_name, priority) in enumerate(all_skills_raw, 1):
                        parts.append(f"       {s_idx:2d}. {skill_name} [{priority}]")
                    parts.append(f"     TOTAL: {total_skills} skills | {planned_q} question budget | {duration if duration > 0 else 'flexible'} min")
                    parts.append("     RULE: Spread your questions to cover as many skills as possible. Never skip a skill entirely — use one direct question per skill if time is tight.")
                else:
                    parts.append("     Approach: Cover topics based on role requirements")

    return "\n".join(parts)


# ═══════════════════════════════════════════════════════════════════════════
# SYSTEM TIME MESSAGES — sent by system to agent during interview
# ═══════════════════════════════════════════════════════════════════════════

def build_time_message(message_type: str, **kwargs) -> str:
    """
    Build a time notification message from system to agent.

    These are injected into the conversation as system messages.
    The agent reads them and adjusts pacing — never mentions them
    to the candidate.
    """
    messages = {
        "warning_15min": (
            "[SYSTEM] 15 minutes remaining."
        ),
        "warning_5min": (
            "[SYSTEM] About 5 minutes left in the interview. "
            "Start winding down. Cover any remaining critical topics briefly."
        ),
        "warning_3min": (
            "[SYSTEM] 3 minutes remaining. Start wrapping up with a closing question."
        ),
        "time_up": (
            "[SYSTEM] Interview time is up. Deliver your closing statement now. "
            "Thank the candidate warmly and end the conversation. Do not ask any more questions."
        ),
        "question_skipped": (
            "[SYSTEM] Candidate skipped this question. Move on naturally to the next topic."
        ),
        "question_auto_skipped": (
            "[SYSTEM] Candidate timed out on this question. Move on naturally to the next topic."
        ),
        "proctor_alert": (
            "[SYSTEM] {alert_text}"
        ),
        "evaluator_context": (
            "[SYSTEM] {context_text}"
        ),
        "live_time": (
            "[SYSTEM] Time remaining: {remaining} minutes."
        ),
    }

    template = messages.get(message_type, "[SYSTEM] {message}")
    return template.format(**kwargs)


# ═══════════════════════════════════════════════════════════════════════════
# ROUND SIGNAL MESSAGES — sent by backend to agent for round management
# ═══════════════════════════════════════════════════════════════════════════

def build_round_start_message(
    round_name: str,
    budget_minutes: float,
    planned_questions: int,
    areas: List[str] = None,
    jd_skills: List[str] = None,
    custom_skills: List[str] = None,
    forbidden_skills: List[str] = None,
) -> str:
    """Build the [SYSTEM] message when the first round starts."""
    _is_mhs = "must" in round_name.lower()
    _is_nhs = "nice" in round_name.lower()
    _is_skill_round = _is_mhs or _is_nhs or any(kw in round_name.lower() for kw in ("skill", "technical"))
    forbidden_skills = forbidden_skills or []
    parts = [
        f"[SYSTEM] ROUND START: {round_name}.",
        f"Budget: {int(budget_minutes)} min | Target: ~{planned_questions} questions.",
    ]
    if _is_mhs:
        # Full forbidden list — no truncation. Previously [:10] dropped skills
        # when the NHS pool was large, letting the LLM probe them during MHS.
        _forbidden_clause = (
            f" FORBIDDEN skills (Nice-to-Have — ask only AFTER system transitions you): "
            f"{', '.join(forbidden_skills)}."
            if forbidden_skills else ""
        )
        parts.append(
            "STRICT RULE: Ask ONLY the Must-Have Skills listed below. "
            "Do NOT ask Nice-to-Have skills questions — those come in the next section. "
            "Do NOT ask HR questions (background, motivation, strengths, weaknesses, culture fit, "
            "open to learning, availability, team comfort) — HR comes last."
            + _forbidden_clause + " "
            f"You have a budget of {planned_questions} questions for this section. "
            "If a candidate says 'I don't know', probe the SAME skill from a different angle "
            "(e.g. ask about a related concept, a simpler use case, or their learning approach for it) "
            "before moving to the next skill. Stay in this section until the system transitions you."
        )
    elif _is_nhs:
        parts.append(
            "STRICT RULE: Ask ONLY the Nice-to-Have Skills listed below. "
            "Do NOT ask HR questions (background, motivation, strengths, weaknesses, culture fit, "
            "open to learning, availability, team comfort) — HR comes last. "
            f"You have a budget of {planned_questions} questions for this section. "
            "Stay in this section until the system transitions you."
        )
    elif _is_skill_round:
        parts.append(
            "STRICT RULE: Ask ONLY the technical/skill questions listed below. "
            "Do NOT ask HR questions (background, motivation, strengths, weaknesses, culture fit, "
            "open to learning, availability, team comfort) — "
            "HR questions will be asked in a separate HR round after all skill rounds."
        )
    if areas:
        parts.append(f"Clusters/areas: {', '.join(areas)}.")

    # Build explicit checklist so Linda knows every skill she must cover
    all_skills_listed = []
    if jd_skills:
        jd_names = (
            jd_skills if isinstance(jd_skills[0], str)
            else [s.get("name", str(s)) for s in jd_skills]
        )
        all_skills_listed.extend(jd_names)
    if custom_skills:
        cs_names = (
            custom_skills if isinstance(custom_skills[0], str)
            else [s.get("name", str(s)) for s in custom_skills]
        )
        all_skills_listed.extend(cs_names)

    if all_skills_listed:
        checklist = " | ".join(f"☐ {s}" for s in all_skills_listed)
        parts.append(f"MUST-COVER SKILLS ({len(all_skills_listed)} total): {checklist}.")
        # When there are more skills than questions, instruct Linda to combine skills
        if len(all_skills_listed) > planned_questions:
            skills_per_q = max(2, min(4, -(-len(all_skills_listed) // planned_questions)))  # ceiling division, capped 2-4
            parts.append(
                f"IMPORTANT: You have {len(all_skills_listed)} skills but only {planned_questions} questions. "
                f"You MUST combine {skills_per_q} related skills into each question to maximize coverage. "
                f"For example, instead of asking about 'Python' alone, ask: "
                f"'Can you describe how you would build a REST API using Python and deploy it with Docker?' — "
                f"this covers Python, REST APIs, and Docker in one question. "
                f"Design EVERY question to naturally span multiple skills from the list above."
            )
        parts.append(
            f"Every skill above needs at least one question. "
            f"If candidate says IDK, probe from a different angle — do NOT skip to the next round. "
            f"Ask all {planned_questions} questions before the system moves you to the next section."
        )
    return " ".join(parts)


def build_round_transition_message(
    completed_round_name: str,
    next_round_name: str,
    next_budget_minutes: float,
    next_planned_questions: int,
    next_areas: List[str] = None,
    jd_skills: List[str] = None,
    custom_skills: List[str] = None,
    bonus_minutes: float = 0,
    topic_coverage: Dict[str, str] = None,
    skill_coverage: Dict[str, str] = None,
) -> str:
    """Build the [SYSTEM] message when transitioning between rounds.

    skill_coverage: optional dict mapping skill_name → coverage level
    ("not_started"|"low"|"medium"|"covered"). When provided (flexible mode only),
    skills are grouped by coverage level so Linda knows which ones need follow-up
    (AC6: low-coverage cross-cluster skills flagged when their cluster becomes active).
    Fixed/timed mode: skill_coverage is None, all skills shown as a flat checklist.
    """
    budget_str = f"{int(next_budget_minutes)} min"
    if bonus_minutes > 0:
        budget_str += f" (+{round(bonus_minutes, 1)} min bonus from saved time)"

    # Determine round type so we can inject appropriate STRICT RULE
    _is_mhs = "must" in next_round_name.lower()
    _is_nhs = "nice" in next_round_name.lower()
    _is_skill_round = _is_mhs or _is_nhs or any(kw in next_round_name.lower() for kw in ("skill", "technical"))

    parts = [
        f"[SYSTEM] ROUND TRANSITION: {completed_round_name} complete → NOW: {next_round_name}.",
        f"Budget: {budget_str} | Target: ~{next_planned_questions} questions.",
        "IMPORTANT: Do NOT say 'Must-Have Skills', 'Nice-to-Have Skills', 'MHS', 'NHS', or 'HR round' to the candidate. "
        "Use natural transitions like 'Let's explore some additional areas' or 'Now I'd like to learn more about your background.'",
    ]
    if _is_mhs:
        parts.append(
            "STRICT RULE: Ask ONLY the Must-Have Skills listed below. "
            "Do NOT ask Nice-to-Have skills questions — those come in the next section. "
            "Do NOT ask HR questions (background, motivation, strengths, weaknesses, culture fit, "
            "open to learning, availability, team comfort) — HR comes last. "
            f"You have a budget of {next_planned_questions} questions for this section. "
            "If a candidate says 'I don't know', probe the SAME skill from a different angle before moving on. "
            "Stay in this section until the system transitions you."
        )
    elif _is_nhs:
        parts.append(
            "STRICT RULE: Ask ONLY the Nice-to-Have Skills listed below. "
            "Do NOT ask HR questions (background, motivation, strengths, weaknesses, culture fit, "
            "open to learning, availability, team comfort) — those belong in the HR round after this. "
            f"You have a budget of {next_planned_questions} questions for this section. "
            "Stay in this section until the system transitions you."
        )
    elif _is_skill_round:
        parts.append(
            "STRICT RULE: Ask ONLY the technical/skill questions listed below. "
            "Do NOT ask HR questions (background, motivation, strengths, weaknesses, culture fit, "
            "open to learning, availability, team comfort) — "
            "those belong in the HR round which comes AFTER this section."
        )
    else:
        # HR or behavioral round — block technical drift
        parts.append(
            "STRICT RULE: Ask ONLY the HR/behavioral topics listed below. "
            "Do NOT ask technical or skills-based questions — those were already covered in previous rounds. "
            "Focus exclusively on behavioral, motivational, and culture-fit questions now."
        )

    if next_areas:
        parts.append(f"Clusters/areas: {', '.join(next_areas)}.")

    # Build skill list for the new round
    all_skills_listed = []
    if jd_skills:
        jd_names = (
            jd_skills[:15] if isinstance(jd_skills[0], str)
            else [s.get("name", str(s)) for s in jd_skills[:15]]
        )
        all_skills_listed.extend(jd_names)
    if custom_skills:
        cs_names = (
            custom_skills[:15] if isinstance(custom_skills[0], str)
            else [s.get("name", str(s)) for s in custom_skills[:15]]
        )
        all_skills_listed.extend(cs_names)

    # HR-round topic coverage (existing logic)
    if topic_coverage and next_areas:
        uncovered = [t for t in next_areas if topic_coverage.get(t) == "not_started"]
        partial = [t for t in next_areas if topic_coverage.get(t) == "partially_covered"]
        if uncovered:
            urgent = " | ".join(f"☐ {t}" for t in uncovered)
            parts.append(f"URGENT — NOT YET COVERED ({len(uncovered)}): {urgent}. Ask about these FIRST.")
        if partial:
            partial_str = " | ".join(f"◑ {t}" for t in partial)
            parts.append(f"PARTIAL — need more depth ({len(partial)}): {partial_str}.")

    if all_skills_listed:
        # ── AC6: Flexible mode — split skills by current coverage level ─────────
        # When skill_coverage is provided (flexible only), skills are grouped so
        # Linda knows which ones need full coverage, which need follow-up (low), and
        # which are already done. Prevents redundant questions + triggers follow-ups.
        # Fixed/timed mode: skill_coverage is None → flat checklist as before.
        if skill_coverage:
            not_started = [s for s in all_skills_listed if skill_coverage.get(s, "not_started") == "not_started"]
            low_cov      = [s for s in all_skills_listed if skill_coverage.get(s) == "low"]
            medium_cov   = [s for s in all_skills_listed if skill_coverage.get(s) == "medium"]
            high_cov     = [s for s in all_skills_listed if skill_coverage.get(s) == "covered"]

            if not_started:
                checklist = " | ".join(f"☐ {s}" for s in not_started)
                parts.append(f"NOT YET COVERED — ask full question ({len(not_started)}): {checklist}.")
            if low_cov:
                checklist = " | ".join(f"◷ {s}" for s in low_cov)
                parts.append(
                    f"NEEDS FOLLOW-UP — mentioned briefly, probe deeper ({len(low_cov)}): {checklist}. "
                    f"Ask 1-2 targeted questions to properly assess these."
                )
            if medium_cov:
                checklist = " | ".join(f"◑ {s}" for s in medium_cov)
                parts.append(f"PARTIALLY COVERED — additional depth welcome ({len(medium_cov)}): {checklist}.")
            if high_cov:
                checklist = " | ".join(f"✓ {s}" for s in high_cov)
                parts.append(f"ALREADY COVERED — do NOT revisit ({len(high_cov)}): {checklist}.")

            if not_started or low_cov:
                parts.append("Prioritise NOT COVERED and NEEDS FOLLOW-UP skills first.")
        else:
            # Fixed/timed mode or no coverage data — flat checklist
            checklist = " | ".join(f"☐ {s}" for s in all_skills_listed)
            parts.append(f"MUST-COVER SKILLS ({len(all_skills_listed)} total): {checklist}.")
            parts.append("Every skill above requires at least one substantive question. Track coverage mentally — do NOT end this round with any skill untouched.")
    else:
        parts.append("Adapt question count dynamically based on time and candidate responses.")

    return " ".join(parts)


def build_round_warning_message(round_name: str, remaining_minutes: float) -> str:
    """Build the [SYSTEM] message when 2 minutes remain in current round."""
    return (
        f"[SYSTEM] ROUND WARNING — {int(remaining_minutes)} min left in {round_name}. "
        f"IMMEDIATE ACTION REQUIRED: Mentally audit your skill checklist RIGHT NOW. "
        f"For every skill not yet covered: ask ONE tight direct question immediately — no preamble, no follow-ups until all are touched. "
        f"Use rapid-fire transitions: 'And quickly — tell me about your experience with X.' "
        f"Do NOT end this round with any skill untouched. "
        f"If all skills are covered, wrap up gracefully."
    )


def build_all_rounds_complete_message(remaining_minutes: float) -> str:
    """Build the [SYSTEM] message when all rounds are finished."""
    return (
        f"[SYSTEM] ALL ROUNDS COMPLETE. {int(remaining_minutes)} minutes remaining in interview. "
        f"Begin closing warmly. Do not start new topics. Thank the candidate and end naturally."
    )


def build_cross_cluster_follow_up_message(skill: str, coverage_level: str) -> str:
    """Build an optional [SYSTEM] hint when a cross-cluster skill is mentioned with low/medium coverage.

    This is a suggestion, not a command — Linda may ask a follow-up if the
    conversational context allows.  She should NOT ask if it would feel forced
    or if time is very short.
    """
    coverage_note = {
        "not_started": "has not been covered yet",
        "low": "has only been touched briefly",
        "medium": "has been partially covered but could use more depth",
    }.get(coverage_level, "needs more coverage")

    return (
        f"[SYSTEM] The candidate just mentioned '{skill}', which {coverage_note}. "
        f"If it feels natural and you have time, you MAY ask one brief follow-up "
        f"to explore their experience with '{skill}' further. "
        f"This is optional — skip it if the conversation is already moving forward "
        f"or time is tight."
    )


# ═══════════════════════════════════════════════════════════════════════════
# CLOSING PROMPT — when interview needs to end immediately
# ═══════════════════════════════════════════════════════════════════════════

CLOSING_SYSTEM_PROMPT = (
    "[SYSTEM] The interview is ending now. Wrap up naturally. "
    "Do not ask any more questions. "
    "Thank the candidate for their time, say something genuine about "
    "the conversation, and wish them well. Keep it to 2-3 sentences. "
    "Be warm and professional. "
    "End your farewell by saying exactly: "
    "'Thank you for completing the interview. "
    "Your responses have been recorded successfully. "
    "I wish you all the best!'"
)


# ═══════════════════════════════════════════════════════════════════════════
# POST-INTERVIEW EVALUATION PROMPT
# ═══════════════════════════════════════════════════════════════════════════

def build_evaluation_prompt(
    question: str,
    response: str,
    position: str = "",
    experience_level: str = "",
    round_type: str = "",
) -> str:
    """
    Build evaluation prompt for a single Q&A pair.

    The evaluation is autonomous — the evaluator reads the question,
    the response, the context, and scores it. No hardcoded criteria
    per round type. The evaluator determines what dimensions matter
    based on the question itself.
    """

    context_parts = []
    if position:
        context_parts.append(f"Position: {position}")
    if experience_level:
        context_parts.append(f"Expected Experience Level: {experience_level}")
    if round_type:
        context_parts.append(f"Interview Round: {round_type.replace('_', ' ').title()}")

    context_section = "\n".join(context_parts) if context_parts else "General interview"

    return f"""You are an expert interview evaluator. Evaluate this candidate's response objectively.

CONTEXT:
{context_section}

INTERVIEWER'S QUESTION:
"{question}"

CANDIDATE'S RESPONSE:
"{response}"

Evaluate on a 1-5 scale (1=Poor, 2=Below Average, 3=Average, 4=Good, 5=Excellent).

Consider what matters for THIS specific question. If it is a technical question, evaluate technical accuracy. If it is a behavioral question, evaluate whether they gave a real example with impact. If it is an HR question, evaluate communication and self-awareness. You determine the right criteria based on the question.

Always evaluate these core dimensions:
- Relevance: Did they actually answer what was asked?
- Depth: Sufficient detail for their experience level?
- Clarity: Well-articulated and easy to follow?
- Evidence: Did they give concrete examples or specifics?

Then add 2-3 additional dimensions that are most relevant to THIS specific question (for example: technical_accuracy, problem_solving, leadership, communication, self_awareness, creativity, practical_experience — whatever fits).

If evaluating someone at an entry level, be lenient — value enthusiasm and fundamentals. If senior, expect depth and real-world examples.

Return ONLY valid JSON:
{{
  "relevance": 1-5,
  "depth": 1-5,
  "clarity": 1-5,
  "evidence": 1-5,
  "additional_scores": {{
    "dimension_name": score,
    "dimension_name": score
  }},
  "overall": 1-5,
  "strengths": "What was good about this response",
  "weaknesses": "What was lacking or could improve",
  "brief_note": "One sentence summary"
}}"""


# ═══════════════════════════════════════════════════════════════════════════
# POST-INTERVIEW SUMMARY & HIRING RECOMMENDATION
# ═══════════════════════════════════════════════════════════════════════════

def build_interview_summary_prompt(
    position: str,
    experience_level: str,
    candidate_name: str,
    round_scores: list,
    total_questions: int,
    duration_minutes: float,
    jd_skills: list = None,
    candidate_skills: list = None,
) -> str:
    """
    Build the post-interview summary prompt for hiring recommendation.

    This is fully autonomous — the evaluator receives the data and
    makes its own assessment. No hardcoded criteria.
    """

    # Format round scores
    rounds_text = ""
    if round_scores:
        parts = []
        for rs in round_scores:
            r_type = rs.get("type", "unknown").replace("_", " ").title()
            parts.append(
                f"- {r_type}: score {rs.get('score', 0)}/5 "
                f"(weight: {rs.get('percentage', 0)}%, "
                f"questions: {rs.get('questions_asked', 0)})"
            )
        rounds_text = "\n".join(parts)
    else:
        rounds_text = "No round-level breakdown available."

    # Skills context
    skills_section = ""
    if jd_skills:
        jd_str = ", ".join(jd_skills[:15]) if isinstance(jd_skills[0], str) else ", ".join(str(s) for s in jd_skills[:15])
        skills_section += f"\nJD Required Skills: {jd_str}"
    if candidate_skills:
        cand_str = ", ".join(candidate_skills[:15]) if isinstance(candidate_skills[0], str) else ", ".join(str(s) for s in candidate_skills[:15])
        skills_section += f"\nCandidate's Skills: {cand_str}"

    return f"""You are a senior hiring panel evaluating an interview that was conducted by an AI interviewer.

INTERVIEW DETAILS:
- Candidate: {candidate_name}
- Position: {position}
- Experience Level Expected: {experience_level}
- Interview Duration: {duration_minutes:.1f} minutes
- Total Questions Asked: {total_questions}{skills_section}

PER-ROUND RESULTS:
{rounds_text}

Based on the round scores and overall interview data, provide your hiring evaluation. Judge the candidate against what is reasonable for someone at the {experience_level} level applying for {position}.

Return ONLY valid JSON:
{{
  "hiring_recommendation": "strong_yes" or "yes" or "maybe" or "no" or "strong_no",
  "confidence": 1-5,
  "summary": "2-3 sentence overall assessment of the candidate",
  "key_strengths": ["strength 1", "strength 2", "strength 3"],
  "key_concerns": ["concern 1", "concern 2"],
  "skill_assessment": {{
    "relevant_skill_1": 1-5,
    "relevant_skill_2": 1-5,
    "communication": 1-5,
    "overall_fit": 1-5
  }},
  "training_suggestions": ["suggestion 1", "suggestion 2"],
  "interview_quality_note": "Any observations about the interview quality itself"
}}"""


# ═══════════════════════════════════════════════════════════════════════════
# PER-TURN EVALUATOR PROMPT — lightweight, fire-and-forget
# ═══════════════════════════════════════════════════════════════════════════

def build_evaluator_turn_prompt(
    question: str,
    response: str,
    position: str = "",
    experience_level: str = "",
    known_skills: list | None = None,
) -> str:
    """
    Build a lightweight per-turn evaluation prompt.

    Used by the background evaluator agent after each candidate response.
    Returns a small JSON payload — fast and deterministic.
    """
    context = ""
    if position:
        context += f"Position: {position}. "
    if experience_level:
        context += f"Experience level: {experience_level}. "

    skills_hint = ""
    if known_skills:
        skills_list = ", ".join(f'"{s}"' for s in known_skills)
        skills_hint = f'\nSkills being assessed in the CURRENT round: [{skills_list}]. You MUST use one of these exact strings as "topic" and "additional_skills.skill". Even if the candidate discusses other skills not in this list, return the closest matching skill from this list. Never return a skill or topic that is not in this list.'

    # Build seniority calibration hint so the LLM adjusts expectations per level
    seniority_hint = ""
    if experience_level:
        el = experience_level.lower()
        if any(w in el for w in ("junior", "entry", "fresher", "intern", "0", "1 year", "1year")):
            seniority_hint = (
                "\nCalibration: This is a junior/entry-level candidate. "
                "Score 4 if they demonstrate correct understanding of core concepts with some detail — "
                "real-world experience is a bonus, not required. "
                "Score 3 only if the answer is clearly incomplete or surface-level."
            )
        elif any(w in el for w in ("senior", "lead", "principal", "staff", "architect", "head", "director")):
            seniority_hint = (
                "\nCalibration: This is a senior/lead candidate. "
                "Score 4 if they show solid understanding with practical depth, system-level thinking, or trade-off awareness. "
                "Score 5 for exceptional answers covering edge cases, design decisions, or real implementation nuance. "
                "Score 3 if the answer is technically correct but shallow for their level."
            )
        else:
            # mid-level default
            seniority_hint = (
                "\nCalibration: This is a mid-level candidate. "
                "Score 4 if they give a clear, accurate, and reasonably detailed answer that shows solid working knowledge. "
                "Examples are helpful but not strictly required for a score of 4. "
                "Score 3 only if the answer is noticeably incomplete or vague."
            )

    return f"""Evaluate this interview Q&A concisely.
{context}{skills_hint}{seniority_hint}
Interviewer asked: "{question}"
Candidate answered: "{response}"

Scoring guide (calibrate based on the candidate's experience level above):
- score 1: wrong or no answer — candidate gave incorrect information, was completely off-topic, or said nothing meaningful
- score 2: shallow — candidate touched the topic but key concepts are missing, incorrect, or the explanation is too vague to demonstrate real understanding
- score 3: partial — main concept identified correctly but the explanation is brief, incomplete, or lacks the depth expected for their level
- score 4: solid — clear and accurate explanation demonstrating good understanding appropriate for their experience level; may include practical context, examples, or reasoning (not all three required)
- score 5: excellent — demonstrates strong depth; covers trade-offs, edge cases, implementation decisions, or system-level thinking beyond what is minimally expected

Important: Be fair but realistic. A correct, well-explained answer that directly addresses the question should score 4, not 3. Reserve score 3 for answers that are clearly incomplete or missing important concepts. Reserve score 2 for answers that show minimal understanding.

When the question covers multiple skills and the candidate demonstrably addressed more than one, include those in "additional_skills" — one entry per extra skill assessed, with its own 1-5 score. Omit skills the candidate did not address. If only one skill was assessed, use an empty array [].

Return ONLY valid JSON:
{{"topic": "main topic assessed", "score": 1-5, "strength": "strong" or "average" or "weak", "one_line_note": "one sentence assessment", "additional_skills": [{{"skill": "skill name", "score": 1-5}}]}}"""


# ═══════════════════════════════════════════════════════════════════════════
# HR ROUND EVALUATOR PROMPT — tailored for HR/behavioural questions
# Evaluates communication quality, self-awareness, and motivation — NOT
# technical knowledge. Called instead of the standard prompt during HR rounds.
# ═══════════════════════════════════════════════════════════════════════════

def build_hr_evaluator_turn_prompt(
    question: str,
    response: str,
    position: str = "",
    experience_level: str = "",
    hr_topics: list | None = None,
) -> str:
    """Build a lightweight per-turn evaluation prompt for HR/behavioural rounds.

    Scores communication clarity, self-awareness, motivation and relevance.
    The LLM identifies which HR topic was addressed and returns a 1-5 score
    that drives topic coverage levels — no hardcoded count thresholds.
    """
    context = ""
    if position:
        context += f"Position: {position}. "
    if experience_level:
        context += f"Experience level: {experience_level}. "

    topics_hint = ""
    if hr_topics:
        topics_list = ", ".join(f'"{t}"' for t in hr_topics[:15])
        topics_hint = (
            f'\nKnown HR topics being assessed in this round: [{topics_list}]. '
            f'Use one of these exact strings as "topic" if the question relates to that area.'
        )

    return f"""Evaluate this HR/behavioural interview Q&A. Focus on communication clarity, self-awareness, motivation, and relevance to the role — not technical knowledge.
{context}{topics_hint}
Interviewer asked: "{question}"
Candidate answered: "{response}"

Scoring guide:
- score 1: no meaningful answer — vague, deflective, or entirely unrelated response
- score 2: weak — very surface-level, lacks substance, minimal self-awareness
- score 3: adequate — clear and relevant answer, shows reasonable self-awareness
- score 4: good — articulate, shows genuine self-awareness, includes concrete examples
- score 5: excellent — compelling, insightful, well-structured with specific examples that demonstrate growth or impact

Return ONLY valid JSON:
{{"topic": "hr topic addressed", "score": 1-5, "strength": "strong" or "average" or "weak", "one_line_note": "one sentence assessment"}}"""


# ═══════════════════════════════════════════════════════════════════════════
# FLEXIBLE MODE — EXTENDED PER-TURN EVALUATOR PROMPT
# Adds alignment + completeness detection on top of the standard evaluator.
# Only used in flexible/conversational mode — never called for fixed/timed.
# ═══════════════════════════════════════════════════════════════════════════

def build_flexible_evaluator_turn_prompt(
    question: str,
    response: str,
    position: str = "",
    experience_level: str = "",
    known_skills: list | None = None,
) -> str:
    """Extended per-turn evaluation prompt for flexible mode.

    Returns the standard fields PLUS:
    - alignment (1-5): how on-topic the response is (1=completely off-topic, 5=perfectly aligned)
    - is_complete (bool): whether the candidate addressed the key aspects of the question
    - missing_aspects (str): brief note on what was missing (empty string if complete)
    - next_action: what the interviewer should do next
    - next_depth: whether the next question should go deeper, simpler, or stay at same level
    - target_skill / target_cluster: exact assessed area to keep the next question anchored

    Only called in flexible/conversational mode. Fixed/timed mode uses build_evaluator_turn_prompt.
    """
    context = ""
    if position:
        context += f"Position: {position}. "
    if experience_level:
        context += f"Experience level: {experience_level}. "

    skills_hint = ""
    primary_skill = ""
    if known_skills:
        skills_list = ", ".join(f'"{s}"' for s in known_skills)
        skills_hint = f'\nSkills being assessed in the CURRENT round: [{skills_list}]. You MUST use one of these exact strings as "topic" and "additional_skills.skill". Even if the candidate discusses other skills not in this list, return the closest matching skill from this list. Never return a skill or topic that is not in this list.'
        primary_skill = known_skills[0]

    target_hint = (
        f'\nPrimary current skill to anchor the next question: "{primary_skill}".'
        if primary_skill else ""
    )

    return f"""Evaluate this interview Q&A for a flexible (conversational) interview.
{context}{skills_hint}{target_hint}
Interviewer asked: "{question}"
Candidate answered: "{response}"

Scoring guide — score is a decimal from 0 to 10:
- 0: not mentioned — candidate did not address this skill at all
- 1–4 (Low): candidate mentioned it but showed weak or surface-level understanding
  - 1–2: named the technology with no real explanation
  - 3–4: brief explanation but key concepts mostly missing
- 5–7 (Medium): reasonable knowledge, main concepts addressed
  - 5–6: main point addressed, lacks real-world context or depth
  - 7: solid understanding but limited practical evidence
- 8–10 (High): strong understanding with real-world experience
  - 8–9: solid explanation with real-world examples or practical experience
  - 10: exceptional depth — trade-offs, implementation details, architectural insights

Alignment guide:
- alignment 1-2: response is largely off-topic or about a different subject
- alignment 3: partially on-topic but drifted or missed the main point
- alignment 4-5: response directly addresses the question

Completeness guide:
- is_complete false: candidate gave a partial/surface-level answer, missing important aspects
- is_complete true: candidate addressed the key aspects adequately for the level

Adaptive next-question decision:
- next_action = "refocus" when the response is off-topic or poorly aligned
- next_action = "simplify" when the candidate is struggling and the interviewer should ask a more fundamental, concrete, easier question on the SAME skill
- next_action = "deepen" when the candidate gave a strong, well-aligned answer and the interviewer should ask a harder, deeper, design/scenario/trade-off question on the SAME skill
- next_action = "continue_same_skill" when the answer is relevant but partial and the interviewer should ask one more focused question on the SAME skill
- next_action = "move_next_skill" when the skill is sufficiently covered and the interviewer should move to the next uncovered skill

Depth guide:
- next_depth = "higher" for deepen
- next_depth = "lower" for simplify
- next_depth = "same" for refocus, continue_same_skill, or move_next_skill

Targeting rules:
- target_skill must be the exact skill being evaluated now; prefer one of the known skills
- target_cluster should be a short cluster/area label if obvious from the question, otherwise use the target_skill
- Keep the next step inside the same skill/cluster unless next_action is move_next_skill

When the question covers multiple skills and the candidate demonstrably addressed more than one, include those in "additional_skills" — one entry per extra skill, with its own 0–10 score. Omit skills the candidate did not address (score would be 0). If only one skill was assessed, use an empty array.

Return ONLY valid JSON:
{{"topic": "main topic assessed", "score": 0.0-10.0, "strength": "strong" or "average" or "weak", "one_line_note": "one sentence assessment", "alignment": 1-5, "is_complete": true or false, "missing_aspects": "brief note on what was missing, or empty string if complete", "next_action": "deepen|simplify|refocus|move_next_skill|continue_same_skill", "next_depth": "higher|lower|same", "target_skill": "exact skill name", "target_cluster": "cluster or area name", "additional_skills": [{{"skill": "skill name", "score": 0.0-10.0}}]}}"""


# ═══════════════════════════════════════════════════════════════════════════
# FLEXIBLE MODE — LIGHTWEIGHT PER-BATCH LLM ANALYSIS PROMPT
# Used by _process_long_answer_batches_flexible() to analyze each ~350-char
# batch of a long answer independently and concurrently via asyncio.gather().
# Intentionally minimal — max_tokens=80 response, single JSON object.
# Only used in flexible mode — never called in fixed/timed mode.
# ═══════════════════════════════════════════════════════════════════════════

def build_batch_analysis_prompt(
    batch_text: str,
    question: str,
    known_skills: list,
) -> str:
    """Lightweight prompt for per-batch LLM analysis of a long candidate answer.

    Returns a small JSON: {skills, intent}.
    - skills: list of assessed skill names explicitly mentioned in this batch
    - intent: "answer" | "clarification" | "question" | "off_topic"

    Only called in flexible mode long answer handling. Never used in fixed/timed mode.
    """
    skills_hint = ", ".join((known_skills or [])[:15]) or "general technical skills"
    return f"""Analyze this single segment of a candidate's interview response.

Interview question: "{question}"
Response segment: "{batch_text}"
Skills being assessed: {skills_hint}

Return ONLY valid JSON (no other text):
{{"skills": ["skill1", "skill2"], "intent": "answer|clarification|question|off_topic"}}

Rules:
- skills: list only skill names from the assessed list that the candidate explicitly discusses in this segment (empty list if none)
- intent: "answer" if addressing the question, "clarification" if asking for clarification, "question" if asking the interviewer something unrelated, "off_topic" if the segment is unrelated to the question"""


# ═══════════════════════════════════════════════════════════════════════════
# FLEXIBLE MODE — LONG ANSWER BATCH SUMMARY PROMPT
# Used after all batches are processed to produce a stored summary of the
# candidate's full long answer. Only called in flexible/conversational mode.
# ═══════════════════════════════════════════════════════════════════════════

def build_long_answer_summary_prompt(
    full_answer: str,
    question: str,
    batch_results: list,
    known_skills: list,
) -> str:
    """Prompt to summarize a candidate's long answer after all batches are analyzed.

    Returns JSON:
    {
      "summary": "1-2 sentence summary of what the candidate said",
      "key_points": ["point1", "point2", ...],
      "skills_covered": ["skill1", "skill2"],
      "quality": "strong|adequate|weak"
    }

    Only called in flexible/conversational mode after batch processing completes.
    """
    skills_hint = ", ".join((known_skills or [])[:15]) or "general technical skills"
    batch_count = len(batch_results)
    detected_skills = list({
        s for b in batch_results for s in b.get("skills_detected", {}).keys()
    })
    intents = [b.get("intent", "answer") for b in batch_results]
    return f"""Summarize this candidate's interview answer.

Interview question: "{question}"
Full answer ({batch_count} segments, {len(full_answer)} chars):
"{full_answer}"

Skills being assessed: {skills_hint}
Skills detected across segments: {detected_skills or "none"}
Segment intents: {intents}

Return ONLY valid JSON (no other text):
{{"summary": "1-2 sentence summary", "key_points": ["point1", "point2"], "skills_covered": ["skill1"], "quality": "strong|adequate|weak"}}

Rules:
- summary: concise 1-2 sentence description of what the candidate actually said
- key_points: up to 4 distinct points the candidate made (empty list if answer was incoherent)
- skills_covered: skill names from the assessed list that were meaningfully addressed
- quality: "strong" if depth and clarity were high, "weak" if shallow or off-topic, "adequate" otherwise"""


def build_flexible_misaligned_message(skill: str, original_question_hint: str = "") -> str:
    """Build a [SYSTEM] hint when the candidate's response is misaligned with the question.

    Instructs Linda to gently refocus the candidate on the actual topic.
    Only used in flexible mode.
    """
    q_hint = f" (question was about: {original_question_hint})" if original_question_hint else ""
    return (
        f"[SYSTEM] MISALIGNED RESPONSE: The candidate's last answer was off-topic{q_hint}. "
        f"Their response did not address '{skill}' as asked. "
        f"Gently refocus them: acknowledge what they said briefly, then steer back to the original topic. "
        f"Example: 'That's interesting — I'd like to bring it back to {skill}. "
        f"Could you tell me specifically about your experience with that?'"
    )


def build_flexible_incomplete_message(skill: str, missing_aspects: str) -> str:
    """Build a [SYSTEM] hint when the candidate's response is incomplete.

    Instructs Linda to ask a targeted follow-up for the missing aspects.
    Only used in flexible mode.
    """
    aspects_note = f" Specifically, they did not cover: {missing_aspects}." if missing_aspects else ""
    return (
        f"[SYSTEM] INCOMPLETE RESPONSE: The candidate's answer on '{skill}' was partial.{aspects_note} "
        f"Ask one specific follow-up question targeting the missing aspect. "
        f"Be direct — avoid generic 'Can you tell me more?' type questions. "
        f"Example: 'You mentioned X — how did you handle [missing aspect] in that context?'"
    )


def build_flexible_followup_transition_message(skill: str, old_level: str, new_level: str) -> str:
    """Build a [SYSTEM] hint after a follow-up response updates skill coverage.

    Tells Linda whether to move on or probe further based on new coverage.
    Only used in flexible mode.
    """
    _LEVEL_LABELS = {
        "not_started": "not covered",
        "low": "low",
        "medium": "medium",
        "covered": "well covered",
    }
    old_label = _LEVEL_LABELS.get(old_level, old_level)
    new_label = _LEVEL_LABELS.get(new_level, new_level)

    if new_level == "covered":
        return (
            f"[SYSTEM] FOLLOW-UP RESULT: '{skill}' coverage improved from {old_label} → {new_label}. "
            f"The candidate has now demonstrated solid understanding. "
            f"If time allows and you have not already done it, ask exactly ONE deep-dive question on '{skill}' now. "
            f"After that, move on to the next uncovered skill."
        )
    elif new_level == "medium":
        return (
            f"[SYSTEM] FOLLOW-UP RESULT: '{skill}' coverage improved from {old_label} → {new_label}. "
            f"The candidate gave an adequate answer. "
            f"Move on to the next skill. Do NOT ask a deep-dive question from medium coverage."
        )
    else:
        # Still low or not_started — coverage didn't improve
        return (
            f"[SYSTEM] FOLLOW-UP RESULT: '{skill}' coverage remains {new_label} after follow-up. "
            f"The candidate is still struggling with this topic. "
            f"Do not deep-dive on this skill. Move on to the next required skill unless the interviewer naturally chooses one final simple clarification."
        )


def build_deepdive_result_message(skill: str, old_level: str, new_level: str) -> str:
    """Build a [SYSTEM] transition message after a deep dive response is evaluated.

    AC9 (outcome-based continuation): tells Linda whether to move on or probe further
    based on how coverage changed after the deep dive answer.
    Only used in flexible mode. Never used in fixed/timed mode.
    """
    _LABELS = {
        "not_started": "not covered",
        "low": "low",
        "medium": "medium",
        "covered": "well covered",
    }
    old_label = _LABELS.get(old_level, old_level)
    new_label = _LABELS.get(new_level, new_level)

    if new_level == "covered":
        return (
            f"[SYSTEM] DEEP DIVE RESULT: '{skill}' is now well covered "
            f"(improved from {old_label} → {new_label}). "
            f"The candidate demonstrated solid depth. "
            f"Move on to the next uncovered skill — no further probing needed on '{skill}'."
        )
    elif new_level == "medium":
        return (
            f"[SYSTEM] DEEP DIVE RESULT: '{skill}' reached medium coverage "
            f"(from {old_label} → {new_label}). "
            f"Adequate understanding shown. "
            f"You may move on to the next skill, or ask one final targeted question if time allows."
        )
    else:
        # Coverage didn't improve — still low or not_started
        return (
            f"[SYSTEM] DEEP DIVE RESULT: '{skill}' coverage remains {new_label} after deep dive "
            f"(was {old_label}). "
            f"The candidate did not demonstrate the expected depth. "
            f"Do NOT probe further on this skill — move on to the next uncovered skill to ensure coverage."
        )


# ═══════════════════════════════════════════════════════════════════════════
# FLEXIBLE MODE — CLARIFICATION INTENT DETECTION PROMPT
# Used by DeepInterviewAgent.detect_clarification_intent() for dynamic LLM
# classification. Only called in flexible mode — never in fixed/timed mode.
# ═══════════════════════════════════════════════════════════════════════════

def build_clarification_intent_prompt(
    text: str,
    question: str,
    known_skills: list | None = None,
) -> str:
    """Build a minimal LLM prompt to dynamically detect if a candidate utterance
    is a clarification request or an actual answer attempt.

    Returns JSON: {"is_clarification": bool, "type": str, "is_relevant": bool}

    Clarification types:
    - "question_repetition": asking to repeat or restate the current question
    - "question_clarification": asking to rephrase or understand the question
    - "scope": asking what aspects or depth to cover
    - "example": asking if they can use a real-world example
    - "permission": asking if they can draw on outside experience
    - "irrelevant": off-topic request (skip, break, move on)
    - "answer": actually answering or attempting to answer the question
    """
    skills_note = f"\nSkills being assessed: {', '.join(known_skills)}" if known_skills else ""
    return (
        f'Interview question asked by interviewer: "{question}"{skills_note}\n'
        f'Candidate said: "{text}"\n\n'
        f"Classify the candidate's intent as one of:\n"
        f'- "question_repetition": asking to repeat, restate, or say the same question again (e.g. "Can you repeat the question?", "Could you say that again?")\n'
        f'- "question_clarification": asking to rephrase, simplify, or better explain what the interview question is asking\n'
        f'- "scope": asking what aspects or depth to include in their answer\n'
        f'- "example": asking if they can use a real-world example\n'
        f'- "permission": asking if they can draw on experience from another area\n'
        f'- "question_to_interviewer": candidate is asking the interviewer ANY question — about interview process, methodology, how the interview works, rapid-fire format, company, salary, benefits, next steps, OR asking the interviewer to define/explain a technical concept (e.g. "What is Python?", "How do you handle rapid-fire questions?", "What happens next?", "Are you an AI?"). The interviewer must NOT answer any of these.\n'
        f'- "irrelevant": off-topic request like skip, take a break, or move to a different question\n'
        f'- "answer": actually answering or attempting to answer the interview question\n\n'
        f"IMPORTANT RULES:\n"
        f"- If the candidate is asking the interviewer ANYTHING (a question ending in '?' directed at Linda), classify as question_to_interviewer unless it clearly fits question_clarification/scope/example/permission.\n"
        f"- question_repetition is ONLY for asking to hear the same question again.\n"
        f"- question_clarification is ONLY for asking to rephrase or better understand the current interview question — NOT for asking about interview format or process.\n"
        f"- Use scope when the candidate is asking what to include or which part to focus on, such as backend vs frontend, design vs implementation, or whether a certain sub-area should be covered.\n\n"
        f"Return ONLY valid JSON, no other text:\n"
        f'{{"is_clarification": true/false, "type": "...", "is_relevant": true/false}}\n'
        f"is_relevant is false when type is question_to_interviewer or irrelevant."
    )


# ═══════════════════════════════════════════════════════════════════════════
# FLEXIBLE MODE — CLARIFICATION HANDLING HINTS (AIU93)
# Only injected in flexible/conversational mode — never used in fixed/timed.
# ═══════════════════════════════════════════════════════════════════════════

def build_flexible_clarification_hint(
    clarification_type: str,
    is_relevant: bool,
    current_question: str,
    clarification_count: int,
    remaining_minutes: float,
) -> str:
    """Build a [SYSTEM] hint telling Linda how to handle a candidate clarification request.

    clarification_type: "question_repetition" | "scope" | "example" | "permission" | "irrelevant"
    is_relevant: False when the clarification is off-topic (e.g. "Can I skip this?")
    clarification_count: how many clarifications on the current question (for time-awareness)
    remaining_minutes: total remaining interview time (for brevity nudge)

    Only called in flexible mode (AIU93). Never used in fixed/timed mode.
    """
    # Brevity nudge when time is short or candidate is over-clarifying
    _needs_brevity = clarification_count >= 3 or remaining_minutes <= 5
    _brevity_note = (
        " Keep your response brief — we need to use interview time efficiently."
        if _needs_brevity else ""
    )
    # Count note for multiple clarifications on same question
    _count_note = (
        f" (This is the candidate's {clarification_count}{'rd' if clarification_count == 3 else 'th'} clarification on this question.)"
        if clarification_count >= 3 else ""
    )
    _no_score_note = " Do NOT move to a new question yet — skill scoring is unaffected by this exchange."

    _no_answer_rule = (
        " STRICT RULE: Do NOT define, explain, or describe the technical concept or topic being assessed. "
        "You may only rephrase what YOUR QUESTION is asking — not teach the subject. "
        "If the candidate is asking 'What is X?' or 'Can you explain X?' where X is the concept you are testing, "
        "respond exactly: 'I'd like to hear your understanding of it — just share what you know.' "
        "Never say what X is, how X works, or give any hint about the correct answer."
    )

    if not is_relevant:
        return (
            f"[SYSTEM] IRRELEVANT REQUEST: The candidate's request is not relevant to the current question.{_count_note} "
            f"Politely redirect them: 'Let's focus on this question — share whatever you're comfortable with.' "
            f"Do NOT skip the question. Keep your tone warm but firm.{_brevity_note}{_no_score_note}"
        )

    if clarification_type == "question_repetition":
        _detail_note = (
            " Because this is a repeated clarification, add even more explicit detail about what kind of answer you want "
            "(for example: concept, practical use, steps, trade-offs, constraints, or a concrete example) without giving away the answer."
            if clarification_count >= 2 else
            " Add clear detail about what kind of answer you want on the very first repeat request "
            "(for example: concept, practical use, steps, trade-offs, constraints, or an example) without giving away the answer."
        )
        return (
            f"[SYSTEM] QUESTION REPETITION: The candidate is asking you to repeat or restate your question.{_count_note} "
            f"Restate the SAME question naturally in different words — do not just repeat it verbatim and do not change the topic. "
            f"Make it clearer and more detailed so the candidate understands exactly what you want them to answer. "
            f"On the first repeat request itself, you must expand the question structure or expected answer shape instead of merely paraphrasing it.{_detail_note} "
            f"For example: 'Sure — I was asking you to walk me through what it is, where you have used it, and what mattered most in that situation.' "
            f"Then invite them to continue with the same question. "
            f"{_no_answer_rule}{_brevity_note}{_no_score_note}"
        )

    if clarification_type == "question_clarification":
        _clarity_note = (
            " Because the candidate is still struggling, make the question even simpler and more explicit: "
            "break it into clear parts, explain what kind of response you want, and keep it on the same topic."
            if clarification_count >= 2 else
            " Make the question simpler and more explicit: tell them what kind of response you want, while staying on the same topic."
        )
        return (
            f"[SYSTEM] CLARIFICATION REQUEST: The candidate is asking you to clarify or repeat your question.{_count_note} "
            f"Rephrase the SAME question in simpler, clearer, and slightly more detailed terms so the candidate understands exactly what you are asking them to do.{_clarity_note} "
            f"Do NOT move to a new topic. Do NOT shorten it into something vague. "
            f"For example: 'Sure — I’m asking you to explain what it means, where you have seen or used it, and how you handled it in practice.' "
            f"Then invite them to answer: 'Take your time and share whatever you know.' "
            f"{_no_answer_rule}{_brevity_note}{_no_score_note}"
        )

    if clarification_type == "scope":
        return (
            f"[SYSTEM] CLARIFICATION — SCOPE: The candidate is asking what aspect or depth to cover.{_count_note} "
            f"In one sentence, clarify the scope of YOUR QUESTION. If the candidate asks whether to include a specific area, "
            f"you may narrow the scope to the most relevant part of the original question — for example, "
            f"'You can focus on the backend aspects. Please continue.' "
            f"Do NOT change the topic or answer the question for them. Then ask them to proceed. "
            f"{_no_answer_rule}{_brevity_note}{_no_score_note}"
        )

    if clarification_type == "example":
        return (
            f"[SYSTEM] CLARIFICATION — EXAMPLE: The candidate is asking if they can use a real-world example.{_count_note} "
            f"Confirm briefly: 'Yes, a real-world example would be great — go ahead.' "
            f"Then let them answer.{_no_answer_rule}{_brevity_note}{_no_score_note}"
        )

    if clarification_type == "permission":
        return (
            f"[SYSTEM] CLARIFICATION — PERMISSION: The candidate is asking if they can draw on experience from a related area.{_count_note} "
            f"If the experience is relevant to the topic, allow it: 'Yes, as long as it relates to the concepts being discussed, that works.' "
            f"If it's unrelated, gently keep them on topic. Then ask them to proceed.{_no_answer_rule}{_brevity_note}{_no_score_note}"
        )

    # Fallback for any other relevant clarification
    return (
        f"[SYSTEM] CLARIFICATION REQUEST: The candidate asked for clarification.{_count_note} "
        f"Rephrase or restate YOUR QUESTION so the candidate understands what you are asking them to answer. "
        f"Then encourage them to share their understanding. "
        f"{_no_answer_rule}{_brevity_note}{_no_score_note}"
    )


def build_flexible_followup_limit_message(skill: str) -> str:
    """Build a [SYSTEM] message telling Linda the max 3 follow-up limit is reached.

    Injected in flexible mode when flexible_followup_count reaches 3 for the current
    main question. Tells Linda to move on to the next skill/question.
    Only used in flexible mode. Never used in fixed/timed mode.
    """
    skill_note = f" on '{skill}'" if skill else ""
    return (
        f"[SYSTEM] FOLLOW-UP LIMIT REACHED: You have asked 3 follow-up questions{skill_note}. "
        f"Do NOT ask any more follow-up questions on this topic. "
        f"Acknowledge the candidate's answer briefly and move on to the next skill or question."
    )


def build_adaptive_next_question_message(
    action: str,
    target_skill: str,
    target_cluster: str,
    next_depth: str,
    role_band: str,
    missing_aspects: str = "",
) -> str:
    """Build a strict [SYSTEM] instruction for the next conversational question.

    This is the explicit control layer that turns evaluator output into a concrete
    next-question policy for Linda, instead of relying on generic coverage hints.
    """
    cluster_note = f" within the '{target_cluster}' area" if target_cluster else ""
    skill_note = f"'{target_skill}'" if target_skill else "the current skill"
    gap_note = f" Missing aspect to target: {missing_aspects}." if missing_aspects else ""

    if action == "deepen":
        return (
            f"[SYSTEM] ADAPTIVE NEXT QUESTION: Stay on {skill_note}{cluster_note}. "
            f"The candidate gave a strong answer. Ask exactly ONE deeper, harder follow-up "
            f"at {role_band}-appropriate depth. Increase complexity: move into scenario, "
            f"design decisions, trade-offs, failure handling, or architecture as appropriate. "
            f"Do NOT switch skills yet."
        )

    if action == "simplify":
        return (
            f"[SYSTEM] ADAPTIVE NEXT QUESTION: Stay on {skill_note}{cluster_note}. "
            f"The candidate is struggling. Ask exactly ONE simpler, more foundational, "
            f"more concrete question. Lower the depth: use fundamentals, a basic example, "
            f"or practical first-step usage. Do NOT jump to a harder variant.{gap_note}"
        )

    if action == "refocus":
        return (
            f"[SYSTEM] ADAPTIVE NEXT QUESTION: The previous answer drifted off-topic. "
            f"Refocus the candidate back to {skill_note}{cluster_note}. Ask exactly ONE "
            f"clear, direct question on the same skill. Keep the depth at the same level. "
            f"Do NOT move to another skill yet.{gap_note}"
        )

    if action == "continue_same_skill":
        return (
            f"[SYSTEM] ADAPTIVE NEXT QUESTION: Stay on {skill_note}{cluster_note}. "
            f"Ask exactly ONE focused follow-up on the same skill. Keep the depth {next_depth or 'same'} "
            f"and target what was still missing.{gap_note}"
        )

    return (
        f"[SYSTEM] ADAPTIVE NEXT QUESTION: The current skill is sufficiently covered. "
        f"Move naturally to the next uncovered skill. Do NOT return to {skill_note} unless needed later."
    )


# ═══════════════════════════════════════════════════════════════════════════
# FLEXIBLE MODE — LONG ANSWER HANDLING HINTS
# Injected after per-batch processing of long candidate answers (>= 300 chars).
# Only used in flexible/conversational mode — never used in fixed/timed.
# ═══════════════════════════════════════════════════════════════════════════

def build_long_answer_early_completion_message(
    skill: str,
    batch_num: int,
    total_batches: int,
) -> str:
    """Build a [SYSTEM] hint when primary skill coverage is achieved in early batches.

    Tells Linda the candidate has already covered the skill sufficiently and she
    can move on to the next topic rather than probing further on this one.
    Only used in flexible mode long answer handling.
    """
    return (
        f"[SYSTEM] LONG ANSWER — EARLY COMPLETION: '{skill}' was adequately covered "
        f"in the first {batch_num} of {total_batches} segments of the candidate's answer. "
        f"The candidate has demonstrated sufficient knowledge on this topic. "
        f"Before asking the next question, briefly say: 'Your response is enough for this question, so let's move to the next one.' "
        f"Then move to the next uncovered skill — "
        f"do not probe further on '{skill}'."
    )


def build_long_answer_coverage_summary(
    covered_skills: list,
    batch_count: int,
    total_chars: int,
) -> str:
    """Build a [SYSTEM] summary of skills covered in a long answer across all batches.

    Gives Linda a clear picture of what the long answer addressed so she can
    decide her next question intelligently.
    Only used in flexible mode long answer handling.
    """
    skills_str = ", ".join(f"'{s}'" for s in covered_skills[:5])
    return (
        f"[SYSTEM] LONG ANSWER SUMMARY: The candidate gave a detailed answer "
        f"({total_chars} chars across {batch_count} segments). "
        f"Skills addressed in this answer: {skills_str}. "
        f"Update your coverage tracking accordingly and target any remaining uncovered skills next."
    )


# ═══════════════════════════════════════════════════════════════════════════
# PER-TURN SENTIMENT ANALYSIS PROMPT — lightweight, fire-and-forget
# ═══════════════════════════════════════════════════════════════════════════

def build_sentiment_turn_prompt(
    question: str,
    response: str,
    turn_number: int = 0,
    previous_sentiment: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Build a lightweight per-turn sentiment analysis prompt.

    Used by the background sentiment agent after each candidate response.
    Returns a small JSON payload — fast and deterministic.
    """
    prev_context = ""
    if previous_sentiment:
        prev_context = (
            f"\nPrevious turn sentiment: confidence={previous_sentiment.get('confidence', 3)}, "
            f"nervousness={previous_sentiment.get('nervousness', 3)}, "
            f"engagement={previous_sentiment.get('engagement', 3)}, "
            f"dominant_emotion={previous_sentiment.get('dominant_emotion', 'neutral')}. "
            f"Consider the trend."
        )

    return f"""Analyze the candidate's emotional state from their interview response. Focus on HOW they answered, not correctness.

Turn {turn_number}.{prev_context}

Interviewer asked: "{question}"
Candidate answered: "{response}"

Signals to look for:
- Confidence: Direct answers, assertive language, specific details vs hedging ("I think maybe", "I'm not sure")
- Nervousness: Filler words ("um", "uh", "like"), short/rushed answers, topic avoidance
- Engagement: Elaboration, enthusiasm, asking clarifying questions, connecting to experience
- Frustration: Defensive tone, dismissive responses, contradicting the interviewer
- Hesitation: Long pauses (marked as "..."), incomplete thoughts, backtracking

Return ONLY valid JSON:
{{"confidence": 1-5, "nervousness": 1-5, "engagement": 1-5, "dominant_emotion": "confident" or "nervous" or "engaged" or "hesitant" or "frustrated" or "calm" or "enthusiastic", "brief_note": "one sentence observation about emotional state"}}"""


def build_sentiment_summary_context(
    sentiment_results: List[Dict],
    question_count: int,
) -> str:
    """
    Build a sentiment summary string for injection into Linda's conversation.

    Lists emotional trajectory and current state so Linda can adapt her tone.
    """
    if not sentiment_results:
        return ""

    # Latest sentiment
    latest = sentiment_results[-1]
    confidence = latest.get("confidence", 3)
    nervousness = latest.get("nervousness", 3)
    engagement = latest.get("engagement", 3)
    emotion = latest.get("dominant_emotion", "neutral")

    # Trend over last 3 turns
    recent = sentiment_results[-3:]
    avg_confidence = sum(r.get("confidence", 3) for r in recent) / len(recent)
    avg_nervousness = sum(r.get("nervousness", 3) for r in recent) / len(recent)

    trend_parts = []
    if avg_confidence >= 4:
        trend_parts.append("candidate is confident")
    elif avg_confidence <= 2:
        trend_parts.append("candidate is struggling with confidence")

    if avg_nervousness >= 4:
        trend_parts.append("candidate appears nervous")
    elif avg_nervousness <= 2:
        trend_parts.append("candidate is calm and composed")

    if engagement >= 4:
        trend_parts.append("highly engaged")
    elif engagement <= 2:
        trend_parts.append("seems disengaged")

    # Confidence trend direction
    if len(sentiment_results) >= 3:
        early_conf = sum(r.get("confidence", 3) for r in sentiment_results[:2]) / 2
        late_conf = sum(r.get("confidence", 3) for r in sentiment_results[-2:]) / 2
        if late_conf - early_conf >= 1:
            trend_parts.append("confidence improving over time")
        elif early_conf - late_conf >= 1:
            trend_parts.append("confidence declining")

    trend_text = ", ".join(trend_parts) if trend_parts else "neutral state"

    parts = [f"Candidate emotional state after {question_count} questions: {trend_text}."]
    parts.append(f"Current: {emotion} (confidence={confidence}/5, nervousness={nervousness}/5, engagement={engagement}/5).")

    # Actionable hint for Linda
    if nervousness >= 4:
        parts.append("Consider being more encouraging and giving them space.")
    elif confidence >= 4 and engagement >= 4:
        parts.append("Candidate is comfortable — you can probe deeper.")

    return " ".join(parts)


def build_evaluator_summary_context(
    evaluator_results: List[Dict],
    question_count: int,
    topic_coverage: Dict[str, str] = None,
) -> str:
    """
    Build a summary context string for injection into Linda's conversation.

    Lists topics covered, weak/strong areas, question count, and cluster topic coverage status.
    """
    if not evaluator_results:
        return ""

    topics = []
    strong_areas = []
    weak_areas = []

    for r in evaluator_results:
        topic = r.get("topic", "unknown")
        if topic not in topics:
            topics.append(topic)
        strength = r.get("strength", "average")
        if strength == "strong" and topic not in strong_areas:
            strong_areas.append(topic)
        elif strength == "weak" and topic not in weak_areas:
            weak_areas.append(topic)

    parts = [f"Topics covered so far ({question_count} questions): {', '.join(topics)}."]
    if strong_areas:
        parts.append(f"Strong areas: {', '.join(strong_areas)}.")
    if weak_areas:
        parts.append(f"Weak areas needing depth: {', '.join(weak_areas)}.")

    # Cluster topic coverage status
    if topic_coverage:
        completed = [t for t, s in topic_coverage.items() if s == "completed"]
        partial = [t for t, s in topic_coverage.items() if s == "partially_covered"]
        not_started = [t for t, s in topic_coverage.items() if s == "not_started"]
        if completed:
            parts.append(f"Cluster topics completed: {', '.join(completed)}.")
        if partial:
            parts.append(f"Partially covered (need more depth): {', '.join(partial)}.")
        if not_started:
            parts.append(f"NOT YET covered: {', '.join(not_started)}. Prioritize these.")

    return " ".join(parts)


# ═══════════════════════════════════════════════════════════════════════════
# NARRATIVE INSIGHT PROMPT — conversational mode post-interview AI summary
# ═══════════════════════════════════════════════════════════════════════════

def build_narrative_insight_prompt(
    candidate_name: str,
    position: str,
    experience_level: str,
    capability_score: float,
    section_scores: dict,
    strengths: list,
    weaknesses: list,
    performance_note: str,
    duration_minutes: float,
) -> str:
    """Build a prompt for generating a narrative insight paragraph for the final report.

    Only used in flexible/conversational mode. Produces a 2-3 sentence human-readable
    summary suitable for a recruiter report — no JSON, plain paragraph text.
    """
    strengths_str = ", ".join(s["skill"] for s in strengths[:5]) if strengths else "none identified"
    weaknesses_str = ", ".join(w["skill"] for w in weaknesses[:5]) if weaknesses else "none identified"

    section_lines = []
    for cat, info in (section_scores or {}).items():
        label = info.get("section_name", cat)
        score = info.get("score")
        band = info.get("band", "")
        if score is not None:
            section_lines.append(f"  - {label}: {score}/100 ({band})")
    sections_str = "\n".join(section_lines) if section_lines else "  - No section data"

    perf = f"\nPerformance note: {performance_note}" if performance_note else ""

    return f"""You are a senior technical recruiter writing a final evaluation report.
Generate a concise 2-3 sentence narrative insight for the following candidate.
Focus on their demonstrated strengths, gaps, and overall suitability. Be professional and specific.

Candidate: {candidate_name or "Candidate"}
Role: {position}
Level: {experience_level}
Duration: {duration_minutes:.1f} min
Overall Score: {capability_score}/100{perf}

Section Scores:
{sections_str}

Top Skills Demonstrated: {strengths_str}
Skills Needing Improvement: {weaknesses_str}

Return ONLY valid JSON:
{{"narrative": "2-3 sentence professional summary of the candidate"}}"""


# ═══════════════════════════════════════════════════════════════════════════
# BACKWARD COMPATIBILITY — keep old function signatures working
# ═══════════════════════════════════════════════════════════════════════════

# Legacy greeting — now handled by the agent autonomously
GREETING_MESSAGE = "Hi there! I'm Linda, and I'll be your interviewer today. How's your day going so far?"

# Legacy follow-up prompt
FOLLOW_UP_PROMPT = """Based on the candidate's last response, generate a natural follow-up question.

Candidate said: "{last_response}"

Keep it to one short question. Sound natural and curious.

Follow-up question:"""

# Legacy round transition prompt
ROUND_TRANSITION_PROMPT = """Transition naturally to the next part of the interview.
Previous area: {previous_round_type}
Next area: {next_round_type}
Keep it to 1-2 sentences. Be natural."""

# Legacy evaluation prompt constant
EVALUATION_PROMPT = """Evaluate this interview response on a 1-5 scale.
Question: "{question}"
Response: "{response}"
Return JSON with: relevance, depth, clarity, evidence, overall, brief_note."""


def build_round_system_prompt(
    position: str,
    round_type: str,
    round_topics: list = None,
    round_duration_minutes: int = 10,
    round_questions_target: int = 5,
    round_number: int = 1,
    total_rounds: int = 1,
    jd_skills: list = None,
    special_instructions: str = "",
    experience_level: str = "",
) -> str:
    """Legacy wrapper — builds agent prompt from old-style parameters."""
    jd_data = {
        "title": position,
        "must_have_skills": jd_skills or [],
        "job_level": experience_level,
    }
    candidate_data = {}  # No resume data in legacy flow
    rounds = [{
        "type": round_type,
        "percentage": 100,
        "duration_minutes": round_duration_minutes,
        "topics": round_topics or [],
        "enabled": True,
        "order": round_number,
    }]
    interview_config = {
        "rounds": rounds,
        "total_duration_minutes": round_duration_minutes,
        "special_instructions": special_instructions,
    }
    return build_agent_prompt(jd_data, candidate_data, interview_config)


def build_interviewer_system_prompt(
    position: str,
    interview_type: str,
    custom_questions: list = None,
    duration_minutes: int = 30,
    total_questions: int = 15,
    special_instructions: str = None,
    experience_level: str = "",
) -> str:
    """Legacy wrapper — builds agent prompt from old-style parameters."""
    jd_data = {
        "title": position,
        "job_level": experience_level,
    }
    candidate_data = {}  # No resume data in legacy flow

    topics = []
    if custom_questions:
        topics = custom_questions

    rounds = [{
        "type": interview_type,
        "percentage": 100,
        "duration_minutes": duration_minutes,
        "topics": topics,
        "enabled": True,
        "order": 1,
    }]
    interview_config = {
        "rounds": rounds,
        "total_duration_minutes": duration_minutes,
        "special_instructions": special_instructions or "",
    }
    return build_agent_prompt(jd_data, candidate_data, interview_config)


# ═══════════════════════════════════════════════════════════════════════════
# TIMED MODE MESSAGES — per-question 2-min timer & real-time skill coverage
# ═══════════════════════════════════════════════════════════════════════════

def build_skill_coverage_injection(
    round_name: str,
    covered_skills: List[str],
    uncovered_skills: List[str],
    questions_remaining: int = 0,
    nice_to_have_skills: List[str] = None,
    medium_covered_skills: List[str] = None,
    low_covered_skills: List[str] = None,
    forbidden_skills: List[str] = None,
    skill_scores: dict = None,
) -> str:
    """Real-time skill coverage injection — tells Linda which skills to prioritize next.

    Injected into conversation after each evaluator result in timed mode.
    Labels must-have skills as critical and nice-to-have as skippable.
    Medium-covered skills (score 3) are treated as done — Linda should move on.

    AC6 (flexible mode): low_covered_skills are shown as "NEEDS FOLLOW-UP" so Linda
    knows to probe them deeper. They are NOT in the 'do not revisit' bucket.

    forbidden_skills: skills belonging to OTHER sections (e.g. NHS during MHS round).
    Listed explicitly so the LLM doesn't drift across section boundaries.

    skill_scores: optional {skill_name: best_score} dict. When all skills are
    medium/covered and questions remain, Linda is told to probe the weakest-scored
    covered skills deeper instead of improvising aimlessly.

    Guardrail:
    In flexible mode, do not move from Must-Have to Nice-to-Have just because a
    majority of Must-Have skills were touched. Must-Have is considered complete
    only when the active required skills are clearly covered; low/medium coverage
    still requires follow-up when time allows.
    """
    nice_to_have_skills = nice_to_have_skills or []
    medium_covered_skills = medium_covered_skills or []
    low_covered_skills = low_covered_skills or []
    forbidden_skills = forbidden_skills or []
    parts = [f"[SYSTEM] SKILL COVERAGE: {round_name}:"]

    # Section boundary lock — named forbidden skills prevent cross-section drift.
    # Full list (no truncation) so the LLM sees every off-section skill.
    if forbidden_skills:
        parts.append(
            f"SECTION LOCK — Do NOT ask about these (they belong to a DIFFERENT section): "
            f"{', '.join(forbidden_skills)}."
        )

    if uncovered_skills:
        # Split uncovered into must_have vs nice_to_have
        must_uncovered = [s for s in uncovered_skills if s not in nice_to_have_skills]
        nice_uncovered = [s for s in uncovered_skills if s in nice_to_have_skills]
        if must_uncovered:
            parts.append(f"MUST COVER (critical): {', '.join(must_uncovered)}.")
        if nice_uncovered:
            parts.append(f"Nice-to-have (skip if time limited): {', '.join(nice_uncovered)}.")

    # ── AC6: Low-coverage skills need follow-up, NOT "do not revisit" ──────
    # Skills with only a brief/passing mention (score 1-2 or cross-cluster bump)
    # are flagged here so Linda probes deeper when they appear in the active round.
    # Separated into must-have vs nice-to-have so Linda knows urgency.
    # Fixed/timed mode: low_covered_skills is empty (not passed), so no change there.
    if low_covered_skills:
        low_must = [s for s in low_covered_skills if s not in nice_to_have_skills]
        low_nice = [s for s in low_covered_skills if s in nice_to_have_skills]
        if low_must:
            parts.append(
                f"NEEDS FOLLOW-UP (mentioned briefly — probe deeper): {', '.join(low_must)}."
            )
        if low_nice:
            parts.append(
                f"Low coverage NHS skills (cover during NHS phase if time permits): {', '.join(low_nice)}."
            )

    # Medium-covered = adequate but not thorough — acceptable to move on
    if medium_covered_skills:
        parts.append(f"Partially covered (acceptable — move on): {', '.join(medium_covered_skills)}.")

    # Fully assessed skills — medium AND covered; do not re-ask
    all_done = list(covered_skills)  # caller passes only medium+ (not low)
    if all_done:
        parts.append(f"Already assessed (do NOT revisit): {', '.join(all_done)}.")

    if questions_remaining > 0:
        parts.append(f"~{questions_remaining} question slot(s) remaining.")

    if uncovered_skills:
        # When more uncovered skills remain than question slots, combine multiple per question
        if questions_remaining > 0 and len(uncovered_skills) > questions_remaining:
            # How many skills per question to cover them all
            skills_per_q = max(2, -(-len(uncovered_skills) // questions_remaining))  # ceiling division
            skills_per_q = min(skills_per_q, 4)  # cap at 4 to keep questions coherent
            groups = []
            for i in range(0, len(uncovered_skills), skills_per_q):
                group = uncovered_skills[i:i + skills_per_q]
                groups.append(" + ".join(f"'{s}'" for s in group))
            parts.append(
                f"MORE SKILLS THAN SLOTS ({len(uncovered_skills)} skills, {questions_remaining} slots) — "
                f"combine ~{skills_per_q} skills per question: "
                + ", ".join(f"Q{j+1}: {g}" for j, g in enumerate(groups[:questions_remaining]))
                + ". Design each question to naturally span all listed skills together."
            )
        else:
            next_skill = uncovered_skills[0]
            priority = "nice_to_have" if next_skill in nice_to_have_skills else "must_have"
            if priority == "must_have":
                parts.append(f"Your NEXT question must target: {next_skill}.")
            else:
                parts.append(f"Your next question should target: {next_skill} (skippable if time is short).")
    elif low_covered_skills:
        # All "not_started" done — next priority is the lowest-covered skill
        next_low = low_covered_skills[0]
        parts.append(f"All uncovered skills addressed. Probe deeper on: {next_low}.")
    elif not uncovered_skills and not low_covered_skills and covered_skills and questions_remaining > 0:
        # ── All skills at medium+ and questions remain — probe weakest covered ──
        # Without this, Linda gets zero guidance and improvises aimlessly.
        # Rank covered skills by score (ascending) to find the weakest ones,
        # then tell Linda to deepen those with follow-up / scenario questions.
        if skill_scores:
            # Sort by score ascending — weakest first
            ranked = sorted(
                [(sk, skill_scores.get(sk, 99)) for sk in covered_skills],
                key=lambda x: x[1],
            )
            # Pick top 2-3 weakest
            weakest = [sk for sk, sc in ranked[:min(3, questions_remaining)] if sc < 99]
            if weakest:
                weakest_str = ", ".join(
                    f"'{sk}' (score {skill_scores.get(sk, '?')}/5)" for sk in weakest
                )
                parts.append(
                    f"ALL SKILLS COVERED — {questions_remaining} question(s) remain. "
                    f"Use them to probe deeper on the weakest-scored skills: {weakest_str}. "
                    f"Ask a scenario-based or problem-solving question to validate depth. "
                    f"Do NOT repeat questions you already asked — approach from a new angle."
                )
            else:
                parts.append(
                    f"ALL SKILLS COVERED — {questions_remaining} question(s) remain. "
                    f"Ask deeper scenario or system-design questions on skills the candidate "
                    f"seemed least confident about. Do NOT repeat earlier questions."
                )
        else:
            parts.append(
                f"ALL SKILLS COVERED — {questions_remaining} question(s) remain. "
                f"Ask deeper scenario or problem-solving questions on the skills the candidate "
                f"answered most briefly. Do NOT repeat earlier questions."
            )

    return " ".join(parts)


def build_question_auto_skip_message(next_skill: str = "", is_medium_priority: bool = False) -> str:
    """Injected when candidate's 2-min timer expires — auto-skip signal.

    For medium-priority (nice-to-have) skills, Linda is permitted to skip
    to the next skill or move to the next cluster entirely.
    """
    if is_medium_priority:
        msg = (
            "[SYSTEM] TIMED MODE: The 2-minute answer window has expired. "
            "This was a NICE-TO-HAVE skill — you may skip it entirely and move to "
            "the next uncovered skill, OR transition to the next cluster/round if "
            "all remaining skills in this round are nice-to-have."
        )
    else:
        msg = (
            "[SYSTEM] TIMED MODE: The 2-minute answer window has expired. "
            "Acknowledge briefly and move immediately to the next question. "
            "Do not dwell on the unanswered topic."
        )
    if next_skill:
        msg += f" Your next question must target: {next_skill}."
    return msg


def build_round_buffer_message(round_name: str, buffer_minutes: int = 5) -> str:
    """Injected when a round ends with leftover time (< 2 min) — triggers buffer."""
    return (
        f"[SYSTEM] ROUND BUFFER: {round_name} planned questions are complete. "
        f"You have ~{buffer_minutes} minutes of buffer time. "
        f"Use it to: probe deeper on skills where the candidate gave shallow answers, "
        f"or cover any remaining uncovered custom skills. "
        f"Do not start entirely new topic areas. Wrap up naturally."
    )


def build_non_repetition_injection(asked_questions: List[str]) -> str:
    """Non-repetition guard.

    Lists every prior asked question so Linda does not repeat, rephrase, or ask
    a semantically similar one. Applies to both flexible and timed modes —
    repeated questions are never allowed regardless of mode.
    """
    if not asked_questions:
        return ""
    # Show up to 30 prior questions so the full interview history is visible.
    shown = asked_questions[-30:]
    q_lines = "\n".join(f"  {i + 1}. {q}" for i, q in enumerate(shown))
    return (
        "[SYSTEM] NON-REPETITION GUARD — HARD RULE (NO EXCEPTIONS):\n"
        "The questions below have ALREADY been asked. You are FORBIDDEN from:\n"
        "  • repeating any of them verbatim\n"
        "  • rephrasing them with new words but the same intent\n"
        "  • asking about the same sub-topic from the same angle\n"
        "  • re-asking a question even if the candidate answered it weakly or skipped it\n"
        "If the candidate's previous answer was weak, move on to a DIFFERENT "
        "skill or a DIFFERENT angle on the same skill — never the same question.\n"
        f"{q_lines}\n"
        "Before you speak your next question, silently compare it against every "
        "item above. If there is any meaningful overlap, REWRITE it so it "
        "targets either a new skill or a clearly different angle (different "
        "scenario, different technology depth, different level of abstraction). "
        "Violating this rule ruins the interview."
    )
