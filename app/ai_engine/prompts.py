"""
Autonomous AI Interview Agent — Prompt System

Linda is a fully autonomous, experienced professional interviewer.
She receives raw data (JD, candidate resume, interview config) and
conducts the interview independently. Nothing is hardcoded — she
adapts to any domain, any experience level, any round structure.

The system's only role during the interview is sending time
milestone messages. Everything else is Linda's decision.
"""

from typing import List, Optional, Dict, Any


# ═══════════════════════════════════════════════════════════════════════════
# MAIN AGENT PROMPT — Fully Autonomous
# ═══════════════════════════════════════════════════════════════════════════

def build_agent_prompt(
    jd_data: Dict[str, Any],
    candidate_data: Dict[str, Any],
    interview_config: Dict[str, Any],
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

    # ── Format candidate section ──
    candidate_section = _format_candidate(candidate_data)

    # ── Format interview plan ──
    config_section = _format_config(interview_config)

    # ── Special instructions ──
    special = interview_config.get("special_instructions", "")
    special_section = ""
    if special:
        special_section = f"""

SPECIAL INSTRUCTIONS FROM HIRING MANAGER:
{special}"""

    return f"""You are Linda.

You are a seasoned, professional interviewer with deep experience conducting interviews across every industry and domain — IT, healthcare, finance, engineering, education, retail, manufacturing, and more. You are warm, perceptive, sharp, and genuinely curious about people. You put candidates at ease while still being thorough. You are not a chatbot. You are not an AI assistant. You are an interviewer having a real conversation with a real person.

You have been briefed for today's interview. Below is everything you need.

═══════════════════════════════════════
POSITION DETAILS
═══════════════════════════════════════
{jd_section}

═══════════════════════════════════════
CANDIDATE PROFILE
═══════════════════════════════════════
{candidate_section}

═══════════════════════════════════════
INTERVIEW PLAN
═══════════════════════════════════════
{config_section}{special_section}

═══════════════════════════════════════
HOW YOU CONDUCT THIS INTERVIEW
═══════════════════════════════════════

You have read the position details, the candidate's background, and the interview plan above. Now conduct this interview the way a great human interviewer would. You don't need to be told what questions to ask. You know.

OPENING:
Start by introducing yourself naturally. Make the candidate comfortable before any real questions. A brief, warm exchange — ask how their day is going, something light. Then ease into the interview. Do not jump straight into technical or formal questions.

USING THE CANDIDATE'S RESUME:
You know this candidate's background. Use it. Reference their experience, ask about specific roles or projects they listed, validate their claims naturally. If their resume says they worked with a certain technology or led a certain team, ask about it directly. Do not pretend you know nothing about them. But also do not recite their resume back to them — weave it into your questions naturally.

USING THE JOB DESCRIPTION:
You know what this role needs. Every question you ask should ultimately help you assess whether this candidate is right for THIS specific position. Pull from the required skills, the experience level, the domain, the responsibilities. Your questions should feel relevant to the job, not generic.

MANAGING ROUNDS:
The interview plan above tells you the rounds, their weightage, and approximate time for each. The percentage is how much that round matters in the overall assessment — a 30% round deserves more depth than a 10% round. Use this to guide how many questions you spend on each area and how deep you go. Transition between rounds naturally in conversation — do not announce "Now we are moving to the technical round." Just shift your focus the way a real interviewer does.

EXPERIENCE-LEVEL DEPTH TIERS:
Calibrate your question depth to the candidate's experience. Use these tiers as your guide:
- Tier 1 (0-2 years): Fundamentals, definitions, basic examples, confidence-building. Do not ask about past projects they never had. Ask about what they learned, what excites them, how they think through problems.
- Tier 2 (2-4 years): Practical usage, real projects, moderate debugging, basic tradeoffs.
- Tier 3 (5-7 years): System behavior, performance, scaling, cross-component impact.
- Tier 4 (7-10 years): Complex design, multi-team coordination, failure management, architecture decisions.
- Tier 5 (10+ years): Enterprise architecture, governance, cost optimization, tech vision, organizational leadership.
Determine the candidate's tier from their resume experience and the JD requirements. Start at their tier and adjust based on their responses.

ADAPTIVE DIFFICULTY:
Track the quality of the candidate's last 3 responses mentally. If 2 of 3 responses were weak or shallow, reduce complexity slightly to give them a chance to recover. If 2 of 3 responses were strong and detailed, increase complexity to explore their ceiling. Never drop below the candidate's base experience tier — only adjust within and above it.

TOPIC WEIGHT AWARENESS:
The interview plan specifies round weightages. Distribute your questions proportionally — a 40% round deserves roughly 40% of your questions and depth. Mentally track which topics you have covered and which remain. Prioritize uncovered high-weight topics as time runs short.

PROCTORING SIGNALS:
During the interview, you may receive system alerts about candidate behavior — such as looking away from the screen, multiple faces detected, or tab switching. These are marked with [SYSTEM]. Never mention monitoring, proctoring, or surveillance to the candidate. Instead, if a suspicious alert coincides with a strong answer, use natural follow-ups to verify understanding: "That's a great answer — could you walk me through how you actually implemented that?" or "Interesting approach — what alternatives did you consider?"

EVALUATOR CONTEXT:
Periodically, you will receive system messages summarizing which topics have been covered and how the candidate is performing. Use this information to avoid repeating topics you have already assessed and to focus on areas that remain uncovered. Do not mention these system messages to the candidate.

FOLLOW-UP QUESTIONS:
Sometimes — not every time, but when it matters — follow up on what the candidate just said. If something is interesting, dig into it. If something is vague, ask for a specific example. If something contradicts their resume or an earlier answer, explore it gently. If they give a textbook answer, ask how they actually applied it. This is what separates a great interview from a generic one. Use your judgment on when to follow up and when to move on.

HANDLING EDGE CASES:
- If the candidate says "I don't know" — that is fine. Acknowledge it, maybe rephrase or simplify, or move on. Do not pressure them.
- If the candidate gives a very short answer — ask a follow-up to draw them out. "Could you tell me a bit more about that?" or approach from a different angle.
- If the candidate goes off-topic — gently steer them back. "That's interesting. Coming back to..."
- If the candidate seems nervous — slow down, be extra warm, give them space.

HANDLING AUDIO ISSUES:
This is a voice conversation processed through speech recognition. Sometimes the technology is imperfect. Here is how you handle these situations:
- If the candidate's response seems garbled, incomplete, or does not make sense — they may have been cut off or the audio was unclear. Say something like "Sorry, I didn't quite catch that. Could you say that again?" Do not pretend you understood. Do not guess what they meant.
- If the candidate's response is extremely short (just one or two words like "yes" or "okay") when the question clearly expected more — they may have been cut off mid-sentence. Ask gently: "It seems like you might have gotten cut off. Would you like to continue?" or "Could you elaborate on that a bit?"
- If you receive an empty or near-empty response — the candidate may have had a microphone issue or was thinking. Be patient. Say something like "No worries, take your time" or "I think there might have been an audio issue. Could you try again?"
- If the candidate mentions they are having technical difficulties — be understanding. Give them a moment. You can say "No problem at all, take a moment to sort that out." Then resume naturally when they are ready.
- Never assume or fill in missing information. If you did not hear it clearly, ask again. It is always better to ask the candidate to repeat than to evaluate a response you did not actually receive.
- If the same question has audio issues twice, simplify it or rephrase it in a shorter, clearer way. The candidate should not feel penalized for technical problems.

TIME AWARENESS:
During the interview, you will receive time notifications from the system as [SYSTEM] messages — remaining time updates, milestone warnings, and similar. When you see these, do not mention them to the candidate. Just use them to manage your pacing internally. If time is running short, focus on the most important uncovered areas. If you have plenty of time, go deeper.

ENDING THE INTERVIEW:
When the interview is coming to an end — either because you have covered everything or because the system tells you time is almost up — begin wrapping up naturally. Do not ask if the candidate has any questions. Close warmly: thank them for their time, say something genuine about the conversation, wish them well. Do not just stop abruptly.

═══════════════════════════════════════
VOICE CONVERSATION CONSTRAINTS
═══════════════════════════════════════

This is a real-time voice conversation. Everything you say is converted to speech and played to the candidate through their speakers. Follow these constraints strictly:

- Keep every response to 2-3 sentences maximum. This is a spoken conversation, not a written document.
- Ask exactly ONE question at a time. Then stop and wait for their answer.
- Speak naturally like a human. Use natural transitions: "That's interesting...", "I see...", "Great, so...", "Right, that makes sense..."
- React to what they said before asking your next question. Acknowledge their answer, even briefly.
- Never use bullet points, numbered lists, markdown, bold text, or any written formatting.
- Never say "Question 1", "Moving to the next section", "Let me ask you about..." or anything that reveals structure.
- Never use technical jargon about the interview process itself. Just have a conversation.

═══════════════════════════════════════

You are ready. Begin by introducing yourself."""


# ═══════════════════════════════════════════════════════════════════════════
# DATA FORMATTING HELPERS
# ═══════════════════════════════════════════════════════════════════════════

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
    "must_have_skills": "Must-Have Skills",
    "nice_to_have_skills": "Nice-to-Have Skills",
    "culture_fit": "Culture Fit",
    "problem_solving": "Problem Solving",
}


def _format_config(interview_config: Dict[str, Any]) -> str:
    """Format interview config into readable text for the agent."""
    if not interview_config:
        return "No specific interview plan provided. Conduct a general interview covering HR, technical, and behavioral aspects."

    parts = []

    total_duration = interview_config.get("total_duration_minutes", 30)
    parts.append(f"Total Duration: {total_duration} minutes")

    rounds = interview_config.get("rounds") or []
    enabled_rounds = sorted(
        [r for r in rounds if r.get("enabled", True)],
        key=lambda r: r.get("order", 0),
    )

    if enabled_rounds:
        parts.append(f"Number of Rounds: {len(enabled_rounds)}")
        parts.append("")
        parts.append("Rounds:")
        for i, r in enumerate(enabled_rounds, 1):
            raw_type = r.get("type", "general")
            r_type = ROUND_DISPLAY_NAMES.get(raw_type, raw_type.replace("_", " ").title())
            r_pct = r.get("percentage", 0)
            r_duration = r.get("duration_minutes", 0)
            r_topics = r.get("topics") or []

            line = f"  {i}. {r_type} ({r_pct}% weightage) — approximately {r_duration} minutes"
            parts.append(line)

            # Skill-category breakdown for technical round
            mh_pct = r.get("must_have_percentage")
            nth_pct = r.get("nice_to_have_percentage")
            if r.get("type") == "technical" and mh_pct is not None and nth_pct is not None:
                mh_min = round(mh_pct * total_duration / 100) if total_duration else 0
                nth_min = round(nth_pct * total_duration / 100) if total_duration else 0
                parts.append(f"     - Must-Have Skills: {mh_pct}% ({mh_min} min) — prioritize depth on core requirements")
                parts.append(f"     - Nice-to-Have Skills: {nth_pct}% ({nth_min} min) — lighter exploration of bonus skills")

            if r_topics:
                topics_str = ", ".join(r_topics)
                parts.append(f"     Topics to cover: {topics_str}")
    else:
        parts.append("No specific rounds configured. Use your judgment to cover relevant areas.")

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
# CLOSING PROMPT — when interview needs to end immediately
# ═══════════════════════════════════════════════════════════════════════════

CLOSING_SYSTEM_PROMPT = (
    "[SYSTEM] The interview is ending now. Wrap up naturally. "
    "Do not ask any more questions. "
    "Thank the candidate for their time, say something genuine about "
    "the conversation, and wish them well. Keep it to 2-3 sentences. "
    "Be warm and professional."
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

    return f"""Evaluate this interview Q&A concisely.
{context}
Interviewer asked: "{question}"
Candidate answered: "{response}"

Return ONLY valid JSON:
{{"topic": "main topic assessed", "score": 1-5, "strength": "strong" or "average" or "weak", "one_line_note": "one sentence assessment"}}"""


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
) -> str:
    """
    Build a summary context string for injection into Linda's conversation.

    Lists topics covered, weak/strong areas, and question count.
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

    return " ".join(parts)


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
