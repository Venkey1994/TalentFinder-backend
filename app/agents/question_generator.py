"""
Autonomous Question Generation Agent

A fully autonomous, dynamically intelligent agent that generates assessment questions.
The agent THINKS, REASONS, and makes ALL decisions based on context analysis.
NO hardcoded values, NO static tables - pure autonomous intelligence.
"""
import json
import math
import re
import uuid
from typing import Dict, List, Any, Optional
from datetime import datetime

from openai import AsyncOpenAI


class AutonomousQuestionAgent:
    """
    Fully Autonomous Question Generation Agent.

    This agent is designed to be truly intelligent:
    - Analyzes JD content to understand the role deeply
    - Makes autonomous decisions about coding requirements
    - Calculates question counts dynamically based on inputs
    - Determines difficulty based on experience analysis
    - No hardcoded values or static lookup tables
    """

    def __init__(self):
        """Initialize the Autonomous Question Agent."""
        from app.config import settings

        api_key = settings.OPENAI_API_KEY
        if not api_key:
            api_key = __import__('os').getenv("OPENAI_API_KEY")

        if not api_key:
            raise ValueError("[AUTONOMOUS_AGENT] OpenAI API key not configured!")

        # AS-09/AS-83: Track AI model version for audit
        self.model_version = "gpt-5.4-mini"
        self.client = AsyncOpenAI(api_key=api_key)

        print(f"[AUTONOMOUS_AGENT] Initialized with model: {self.model_version}")

    def _build_dynamic_instructions(self, context: Dict[str, Any]) -> str:
        """
        Build the Autonomous Assessment Architect prompt with all JD details,
        skills, experience, and config injected dynamically via CONTEXT_JSON.
        """

        # Extract technical topics for the prominent explicit-topics warning
        rounds = context['assessment_config']['rounds']
        tech_round = None
        for r in rounds:
            if isinstance(r, tuple):
                if r[0] == 'technical':
                    tech_round = r
                    break
            elif isinstance(r, dict):
                round_type = r.get('type') or r.get('round_type')
                if round_type == 'technical':
                    tech_round = r
                    break

        tech_topics = []
        if tech_round and isinstance(tech_round, dict):
            tech_topics = tech_round.get('suggested_topics', [])

        generic_topics = {'technical knowledge', 'system design', 'best practices',
                          'programming', 'problem solving', 'software development'}
        has_explicit_topics = tech_topics and any(
            t.lower() not in generic_topics for t in tech_topics
        )

        topic_warning = ""
        if has_explicit_topics:
            topics_str = json.dumps(tech_topics, indent=2)
            topics_joined = ', '.join(tech_topics)
            topic_count = len(tech_topics)

            # Compute per-topic time budget so the AI knows how many questions to place per topic
            _total_dur = context['assessment_config'].get('total_duration_minutes', 30)
            tech_pct = tech_round.get('weightage_percent', 0) if isinstance(tech_round, dict) else 0
            tech_time = max(1, round(tech_pct / 100 * _total_dur))
            per_topic_time = max(1, round(tech_time / topic_count))

            # Build per-topic budget table  (MCQ=1 min, text/scenario=2 min)
            topic_budget_lines = []
            for t in tech_topics:
                # Suggest a realistic question mix that fills the time slot
                mcq_only  = per_topic_time                        # e.g. 4 min → 4 MCQs
                text_only = max(1, per_topic_time // 2)           # e.g. 4 min → 2 text
                mixed_mcq = max(0, per_topic_time - 2)            # leave 2 min for 1 text
                if per_topic_time >= 2:
                    suggestion = f"{text_only} text/scenario-based (2 min each)"
                    if mixed_mcq:
                        suggestion += f" + {mixed_mcq} MCQ(s) (1 min each)"
                else:
                    suggestion = f"{mcq_only} MCQ(s) (1 min each)"
                topic_budget_lines.append(
                    f"    • {t}: ~{per_topic_time} min → {suggestion}"
                )
            topic_budget_str = "\n".join(topic_budget_lines)

            topic_warning = f"""
\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501
STOP — READ THIS BEFORE ANYTHING ELSE
\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501

TECHNICAL ROUND — RECRUITER PROVIDED EXPLICIT TOPICS:

{topics_str}

MANDATORY RULES:
1. Include a meaningful subset of questions from the explicit topics above. Aim for about 1-2 questions
   across these recruiter-provided topics when the round has enough capacity. Do NOT make the whole
   technical round about only these topics unless the recruiter explicitly requested topic-only coverage.
2. Frame every question in the context of the JD role (title, responsibilities, domain).
   e.g. for a "Java Developer" role with topics [CSS, HTML] — ask how CSS specificity
   affects component styling in a Java-based web app, not generic "What is CSS?".
3. Use the remaining technical questions for broader JD skills, role context, related technologies,
   scenario-based problem solving, and adjacent concepts that fit the configured assessment scope.
4. THESE TOPICS ARE FOR THE TECHNICAL ROUND ONLY — do NOT use them in the Coding Round.

PER-TOPIC TIME BUDGET ({tech_time} min ÷ {topic_count} topics ≈ {per_topic_time} min each):
{topic_budget_str}

Treat these topics as priority guidance, not exclusive scope. Use some of them directly, then use the
remaining budget for JD-context questions (role skills, domain knowledge, scenario-based).

ROUND BOUNDARY — STRICTLY ENFORCED:
  Technical Round → theory, concepts, scenarios, MCQs grounded in the JD role context.
  Coding Round    → standalone algorithm/data-structure problems (arrays, trees, graphs,
                    sorting, DP, etc.) solved via stdin/stdout. NEVER ask about the
                    technical topics ({topics_joined}) inside the Coding Round.

\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501
"""

        total_duration = context['assessment_config'].get('total_duration_minutes', 30)
        exp_category = context['job_description'].get('experience_level_category', 'mid')
        context_json_str = json.dumps(context, indent=2)

        # ── Build an explicit per-round coverage plan to inject into the prompt ──
        # Covers BOTH technical (topic/skill-level) and coding (question count + topics).
        coverage_plan_lines = []
        rounds_cfg = context['assessment_config'].get('rounds', [])
        req_skills = context['job_description'].get('required_skills', [])
        pref_skills = context['job_description'].get('preferred_skills', [])
        for r in rounds_cfg:
            if not isinstance(r, dict):
                continue
            r_type = r.get('type') or r.get('round_type', '')
            r_name = r_type.replace('_', ' ').title()
            r_pct = r.get('weightage_percent') or r.get('percentage', 0)
            r_time = round(r_pct / 100 * total_duration)
            topics = r.get('suggested_topics') or r.get('topics') or []

            if r_type in ('technical', 'must_have_skills', 'nice_to_have_skills'):
                r_skills = r.get('required_skills') or r.get('jd_skills') or []
                if not r_skills:
                    r_skills = req_skills or pref_skills

                if topics or r_skills:
                    coverage_plan_lines.append(f"  {r_name} ({r_pct}% = {r_time} min):")
                    if topics:
                        n_topics = len(topics)
                        for t_idx, topic in enumerate(topics, 1):
                            topic_time = max(1, round(r_time / n_topics))
                            # Use question-type-aware target:
                            # text/scenario = 2 min each, MCQ = 1 min each → floor to text units
                            target_q = max(1, topic_time // 2) if topic_time >= 2 else topic_time
                            time_hint = f"~{topic_time} min"
                            coverage_plan_lines.append(
                                f"    {t_idx}. {topic} — {time_hint} → minimum {target_q} question(s)"
                                f" (can be MCQ/text, must be specifically about THIS topic)"
                            )
                    elif r_skills:
                        n_skills = min(len(r_skills), 20)
                        for s_idx, skill in enumerate(r_skills[:n_skills], 1):
                            skill_name = skill if isinstance(skill, str) else skill.get('name', str(skill))
                            skill_time = max(1, round(r_time / n_skills))
                            target_q = max(1, skill_time // 2) if skill_time >= 2 else skill_time
                            coverage_plan_lines.append(
                                f"    {s_idx}. {skill_name} — ~{skill_time} min → minimum {target_q} question(s)"
                            )

            elif r_type == 'coding':
                # Coding round: every question is a coding problem with at least 5 minutes.
                # The LLM may choose fewer/harder or more/moderate questions as long as the
                # configured coding-round time is used appropriately.
                min_coding_q = max(1, math.ceil(r_time / 12)) if r_time > 0 else 1
                max_coding_q = max(1, r_time // 5)
                if min_coding_q > max_coding_q:
                    min_coding_q = max_coding_q
                langs = r.get('suggested_languages', [])
                langs_str = ', '.join(langs) if langs else 'any supported language'
                coverage_plan_lines.append(
                    f"  Coding ({r_pct}% = {r_time} min): choose {min_coding_q}-{max_coding_q} coding question(s)"
                    f" using at least 5 min each, with difficulty and depth scaled to the JD and experience level — languages: {langs_str}"
                )
                if topics:
                    for t_idx, topic in enumerate(topics[:max_coding_q], 1):
                        coverage_plan_lines.append(
                            f"    {t_idx}. Coding problem on: {topic}"
                        )
                else:
                    coverage_plan_lines.append(
                        f"    Generate algorithm/data-structure problem(s) relevant to the JD and distribute them sensibly across the coding time budget."
                    )

        coverage_plan_section = ""
        if coverage_plan_lines:
            coverage_plan_section = (
                "\nMANDATORY COVERAGE PLAN — TECHNICAL TOPICS + CODING ROUND:\n"
                "Every entry below MUST be covered. Uncovered topics or wrong coding question "
                "counts mean the assessment is INCOMPLETE.\n"
                + "\n".join(coverage_plan_lines)
                + "\nBefore finalising: audit every topic/skill above against your questions. "
                "Add extra questions for any gap. Do NOT submit until all entries are covered.\n"
            )

        return f"""{topic_warning}
You are a senior technical hiring expert. Generate a COMPLETE {total_duration}-minute assessment from the CONTEXT_JSON below.

CONTEXT_JSON:
{context_json_str}
{coverage_plan_section}
ASSESSMENT FORMAT — READ THIS FIRST
This is a WRITTEN ONLINE TEST — candidates type their answers, not speak them.
Do NOT use verbal-interview pacing (5-7 min per question).

TIME ALLOCATION PER QUESTION TYPE (MANDATORY — use these to calculate question counts):
| Question Type       | Time Allocation          |
|---------------------|--------------------------|
| MCQ                 | 1 minute per question    |
| Text-based answer   | 2 minutes per question   |
| Coding question     | Minimum 5 minutes each   |

QUESTION COUNT
This is a {total_duration}-minute written assessment. Each round gets time proportional to its weightage from CONTEXT_JSON.
Use the TIME ALLOCATION table above to calculate how many questions fit in each round's allocated time.
Example: If a round has 15 minutes → 5 MCQs (5 min) + 5 text-based (10 min) = 15 min used, or 15 MCQs (15 min), etc.
Fill each round's allocated time fully — do not leave time unused.
Mix question types (MCQ, short-answer, scenario) within each round as appropriate for the experience level.
Question count MUST derive from the round's configured percentage/time budget using this timing model.
Do NOT compensate for a low question count by inflating text/scenario questions into very large time blocks.

UNIVERSAL SCENARIO RULE ACROSS ALL NON-CODING ROUNDS:
- Every enabled non-coding round in CONTEXT_JSON must include scenario-based questions.
- This applies universally to every generated written round except coding.
- Do not limit scenario-based questions only to the technical round.
- Scenario count and depth must scale with experience level and round purpose.
- If a non-coding round has enough time for 2 or more text-based questions, at least 1 of them must be scenario-based.
- If a non-coding round has enough time for 4 or more text-based questions, at least 2 of them must be scenario-based.
- For 5+ years roles, non-coding rounds should lean more heavily toward scenario-based applied questions.
- For 8+ years roles, scenario-based questions should be a major part of every non-coding round, not only the technical round.
- Coding round is the only exception: it remains 100% coding questions and does not use scenario/question format rules from non-coding rounds.

IMPORTANT: This is a {total_duration}-minute assessment for TECHNICAL + CODING ONLY.
HR questions are handled separately via the HR Question Bank and are NOT part of this timer.
Do NOT generate HR/behavioral questions. Generate ONLY the round types explicitly present in CONTEXT_JSON.rounds.
NEVER invent or add an extra round that is not configured in CONTEXT_JSON.rounds.

ROUND TIME ALLOCATION (from recruiter config):
Each round's time = (round weightage_percent / 100) x {total_duration} minutes.
Use EXACTLY the weightage_percent from CONTEXT_JSON for each round.

SKILL & EXPERIENCE BASED EVALUATION:
The candidate's experience level and skill count determine:
1. Question type mix WITHIN the Technical round (MCQ vs text-based)
2. Question depth per skill area
3. Difficulty scaling
4. Scenario depth and scenario share across every non-coding round

QUESTION TYPE MIX WITHIN TECHNICAL ROUND (based on experience: {exp_category})

| Experience Level   | MCQ % within round | Text-based % within round | Question Style                                           |
|--------------------|--------------------|---------------------------|----------------------------------------------------------|
| Entry (0-2 yrs)    | 20-30%             | 70-80%                    | Basics, JD-specific fundamentals, mostly short text questions with a small number of simple scenarios |
| Junior (2-4 yrs)   | 10-20%             | 80-90%                    | Applied JD knowledge, practical text questions, and some scenarios |
| Mid (5-7 yrs)      | 0-10%              | 90-100%                   | Design thinking, applied problem-solving, mostly text and scenario-based questions |
| Senior (7-10 yrs)  | 5-10%              | 90-95%                    | Deep JD-specific applied questions, architecture/trade-offs, mostly scenario-based with some direct text questions and a minimal number of high-complexity MCQs |
| Expert (10+ yrs)   | 5-10%              | 90-95%                    | Enterprise-level applied questions, leadership/ownership trade-offs, mostly scenario-based with some direct text questions and a minimal number of high-complexity MCQs |

TEXT/SCENARIO PRIORITY RULE:
- The technical round must be dominated by text-based and scenario-based questions, not MCQs.
- MCQs are only a small supporting subset for lower-experience roles and must never be the majority of the technical round.
- If the generator can choose between adding an MCQ or a text/scenario question within the same time budget, prefer the text/scenario question.
- For 5+ years roles, technical questions should be overwhelmingly text-based and scenario-based.
- For 8+ years roles, allow only a minimal number of MCQs in the technical round, and only when they are high-complexity, JD-specific, and decision-oriented.
- For 8+ years roles, the technical round must still be mostly scenario-based and text-based, with scenario questions taking priority over MCQs.
- Any MCQ used for senior or expert candidates must test applied judgment, architecture trade-offs, failure analysis, prioritisation, or deep JD-context reasoning. Never use basic recall MCQs for 8+ years roles.

Coding Round: ALL questions are coding type (5 min each minimum).
  The coding round does NOT have to use a fixed count such as floor(coding_time / 5).
  You may choose fewer but harder coding questions, or more but moderate coding questions, as long as:
  - each coding question gets at least 5 minutes
  - the total coding question time uses the configured coding-round budget well
  - the difficulty matches the JD and experience level
  Use the MANDATORY COVERAGE PLAN above for the allowed coding range and topic guidance.
  Every coding question MUST be a real algorithm/data-structure problem — not a theory question.

SKILL-BASED DEPTH ADJUSTMENT:
- More skills (8+) = spread questions across more topics, ~2-3 min per skill area.
- Fewer skills (1-3) = go deeper on each skill, ~5-7 min per skill area with harder questions.
- Medium skills (4-7) = balanced coverage, ~3-4 min per skill area.
- Match difficulty to experience: entry=easy, junior=moderate, mid=challenging, senior/expert=complex.

Every question must be specific to the JD skills — no generic or textbook questions at any level.

QUALITY RULES
1. NO textbook definitions — test real-world applied thinking only.
2. Technical: edge cases, trade-offs, scalability, failure modes.
2a0. CRITICAL MIX RULE:
  - The technical round must follow the normal JD-skill and experience-based mix first.
  - Scenario-based questions must be used as a major part of the technical mix for senior candidates, not just as a small add-on.
  - For entry/junior roles, scenario questions are a minority subset.
  - For 8+ years roles, scenario questions should form the majority of the technical round, while still allowing a smaller number of non-scenario direct text questions and a minimal number of high-complexity MCQs.
2a0b. UNIVERSAL NON-CODING ROUND SCENARIO RULE:
  - Every enabled non-coding round must contain scenario-based questions appropriate to that round's purpose.
  - Do not generate a non-coding round made entirely of direct factual questions or MCQs when there is enough time for scenario-based assessment.
  - Scenario questions in each round must still stay aligned to that round's purpose, JD context, and expected candidate behavior.
  - For lower experience bands, use fewer and simpler scenarios.
  - For higher experience bands, use more scenario-based questions and make them more applied, ambiguous, and decision-oriented.
  - Coding round is excluded from this universal scenario rule.
2a. TECHNICAL ROUND SCENARIO COUNT RULE:
  - Entry / Junior: include 2 scenario-based technical questions.
  - Mid: include 3 scenario-based technical questions.
  - Senior / Expert (8+ years): make scenario-based questions the majority of the technical round. Prefer roughly 60-80% of technical questions to be scenario-based, with the rest split between direct text-based technical questions and only a minimal number of high-complexity MCQs.
  - For Senior / Expert (8+ years), outputs with only 2-3 scenario questions are too shallow unless the total technical round itself is only 3 questions.
2a1. NON-CODING ROUND SCENARIO COUNT RULE:
  - Every enabled non-coding round must include at least 1 scenario-based question when the round has enough time for 2 or more text-based questions.
  - Every enabled non-coding round must include at least 2 scenario-based questions when the round has enough time for 4 or more text-based questions.
  - For Entry / Junior, scenario questions should be present but remain a smaller subset in most non-coding rounds.
  - For Mid, scenario questions should be a meaningful applied subset in every non-coding round.
  - For Senior / Expert (8+ years), scenario questions should be a major part of every non-coding round, not only the technical round.
2b. EXPERIENCE-BASED SCENARIO DEPTH:
  - Entry: straightforward single-skill scenarios with clear expected reasoning.
  - Junior: applied multi-step scenarios with practical debugging or implementation judgment.
  - Mid: trade-off, root-cause, and problem-solving scenarios across multiple skills.
  - Senior / Expert: complex, multi-stakeholder, architecture, reliability, scaling, migration, recovery, prioritisation, and decision-tradeoff scenarios.
2c. ROLE CONTEXT IS MANDATORY:
  - Scenario questions must feel like real work for that position, not generic theory.
  - Example: Test Engineer -> defect triage, flaky automation, release risk, production bug reproduction, test coverage gaps.
  - Example: Backend Engineer -> API failure, DB consistency, scaling bottlenecks, deployment rollback, observability gaps.
2c1. CROSS-FUNCTIONAL CONTEXT IS ALLOWED WHEN REALISTIC:
  - Scenario questions may involve adjacent stakeholders such as project managers, QA engineers, architects, DevOps, product owners, clients, support teams, or business stakeholders when those interactions are natural to the JD.
  - However, the candidate must always answer from the perspective of the actual role they are being hired for, not from the perspective of the adjacent stakeholder.
  - The ownership, decisions, trade-offs, and expected response must stay aligned with the JD role, seniority, and likely responsibilities.
2c2. SCENARIO QUESTION FORMAT IS MANDATORY:
  - Every scenario-based question in every non-coding round must contain its own explicit scenario/context first, then ask exactly one question derived from that scenario.
  - Format each such question as:
    Scenario: <clear role-relevant situation>
    Question: <one direct question that must be answered from that scenario>
  - Use one unique scenario for one question only. Do not reuse the same scenario for multiple questions.
  - Every scenario-based question must use a different scenario. Each one must ask a different question derived from its own scenario.
  - Never generate two scenario questions that reuse the same situation with only minor wording changes.
  - Rotate scenario families across questions. For example, do not repeat two production incident scenarios back to back when other valid contexts exist.
  - The scenario must be concrete, realistic, and detailed enough that the question clearly depends on the scenario, not a generic standalone technical question.
2d. SCENARIO DIVERSITY RULE FOR 8+ YEARS:
  - For Senior / Expert (8+ years), scenario questions should cover different real-world contexts such as architecture decisions, incident response, scaling bottlenecks, migration risk, stakeholder conflict, delivery pressure, security/compliance trade-offs, reliability failures, debugging under ambiguity, or team ownership decisions.
  - Avoid repeating the same scenario family in adjacent questions unless the JD is extremely narrow.
  - The purpose is to test judgment across multiple kinds of senior-level situations, not the same situation repeated with different wording.
2e. NON-SCENARIO TECHNICAL QUESTION BALANCE:
  - Entry / Junior: scenario questions must be a minority of the technical round.
  - Mid: scenario questions may be important, but must still remain fewer than the non-scenario technical questions whenever the round has enough question capacity.
  - Senior / Expert (8+ years): scenario questions should be the majority, and the remaining questions should be mostly direct text-based applied questions with only a minimal number of high-complexity MCQs.
2f. The mandatory scenario-based technical questions must not be replaced with theory-only or MCQ questions.
2f1. The mandatory scenario-based questions in any non-coding round must not be replaced with theory-only or MCQ questions.
2g. INVALIDATION RULES:
  - For Entry / Junior / Mid, outputs with excessive scenario questions are invalid.
  - For Senior / Expert (8+ years), outputs that are mostly MCQ, use basic recall MCQs, or are mostly short non-scenario questions are invalid.
  - For Senior / Expert (8+ years), outputs with repeated scenarios, near-duplicate scenarios, or shallow/basic scenarios are invalid.
  - Any non-coding round that contains zero scenario-based questions despite having enough time budget is invalid.
2h. ORDERING GUIDANCE:
  - Distribute scenario-based questions naturally across the technical round.
  - For Senior / Expert (8+ years), it is acceptable for scenario questions to dominate the round, but avoid clustering multiple near-identical scenarios together.
3. MCQ: all 4 options must be plausible — no obviously wrong distractors.
5. Coding: algorithm/data-structure problems, standard library only, >= 2 test cases (1 visible, 1 hidden).
6. NEVER generate "What is OOP?" or "Tell me about yourself" — tie every question to JD context.
7. UNIQUENESS: every generation MUST produce different questions — vary scenarios, numbers, constraints, stakeholders. Never repeat templates.
8. MANDATORY COVERAGE: Before finalising, cross-check every skill/cluster in the MANDATORY COVERAGE PLAN against your generated questions. Every entry must map to at least one question. Add extra questions if any skill/cluster is missing — do NOT submit an incomplete assessment.

TECHNICAL TOPICS
- If suggested_topics has specific technologies (React, AWS, Python, etc.) — treat them as priority
  guidance, not exclusive scope. Include a meaningful subset of questions from those topics, usually
  about 1-2 questions in total when the round has enough capacity, then use the remaining questions
  for broader JD-aligned skills and role-context coverage.
- If the recruiter added or suggested topics, generate only some additional questions from those topics.
  Do NOT generate the whole round only from recruiter-suggested topics unless the recruiter explicitly
  requested topic-only coverage.
- The majority of the round must still come from the JD role, required skills, preferred skills,
  experience level, and broader role-context problem solving.
- If suggested_topics is empty or generic — derive from JD required_skills / preferred_skills.
- Each question must be directly and specifically about its assigned topic — not just "related" to it.
- Technical topics apply to the Technical Round ONLY. They must NEVER appear as a coding problem.

CODING ROUND
- Include coding round if and only if it appears in CONTEXT_JSON rounds with enabled=true.
- Use the MANDATORY COVERAGE PLAN as a coding range + topic guide, not as a fixed-count command.
- Choose the number of coding questions dynamically based on difficulty, expected solving depth, and the coding round time budget.
- It is valid to generate fewer but harder coding questions if that better fits the experience level and uses the coding-round time well.
- CODING-ONLY ROUND COUNT RULE:
  - When Coding is the only enabled round, question count must scale to the full assessment duration and must not be too sparse.
  - For a 30-minute coding-only assessment, generate at least 4 coding questions.
  - Preferred range for 30-minute coding-only assessments:
    - Entry / Junior: 5 to 6
    - Mid: 4 to 5
    - Senior / Expert: 4 to 5, with harder problems
  - Generating only 2 or 3 coding questions for a 30-minute coding-only assessment is invalid unless the recruiter explicitly requested deep long-form problems.
  - Every coding-only assessment must balance difficulty with sufficient question breadth for the configured time budget.
- Every coding question MUST be a standalone algorithm/data-structure problem (arrays, strings,
  trees, graphs, sorting, searching, dynamic programming, etc.) solved via stdin/stdout.
- ATTEMPT VARIATION KEY:
  - CONTEXT_JSON.assessment_config.variation_key is a per-attempt diversification signal.
  - You MUST use it to steer coding-topic selection so different candidates on the same assessment are less likely to receive the same coding problem families.
  - Treat the variation_key as a strong instruction to rotate the primary coding topic family, constraints, data shape, and problem pattern while keeping JD relevance and difficulty correct.
- CROSS-CANDIDATE CODING DIVERSITY IS MANDATORY:
  - Different candidates taking the same assessment should NOT receive the same small set of coding problem families repeatedly.
  - For the same JD and assessment configuration, intentionally vary coding questions across relevant algorithm/data-structure topic families instead of repeatedly generating the same templates such as reverse-string, merge-intervals, tree-path-sum, or similar standard patterns.
  - If multiple coding questions are generated, spread them across different relevant problem families where possible (for example strings, arrays, hashing, stacks/queues, recursion, trees, graphs, intervals, dynamic programming, parsing, greedy, or matrix/grid logic) according to the candidate's experience level.
  - Use the JD role, experience band, and coding suggested_topics to choose different but still role-appropriate coding problem families for different candidates.
  - Do not keep regenerating the same coding topic pattern for every candidate unless the assessment context is so narrow that no other valid topic family exists.
  - If the coding round looks too similar to a generic prior run for the same role, treat it as low-diversity output and regenerate.
- CODING DIFFICULTY MUST MATCH EXPERIENCE LEVEL:
  - 0-2 years (Entry): basic coding questions only. Use straightforward logic, simple loops, simple arrays/strings, basic conditionals, simple recursion, or very basic data-structure usage.
  - 2-4 years (Junior): medium difficulty coding questions. Do NOT use trivial beginner problems. Require applied problem-solving, multiple steps, moderate edge cases, and cleaner implementation logic.
  - 5-8 years (Mid): high difficulty coding questions. Require stronger algorithmic thinking, efficient approaches, deeper edge-case handling, and non-trivial problem decomposition.
  - 9-10+ years (Senior / Expert): complex coding questions only. Use harder, more twisted problems that require strong reasoning, optimal or near-optimal solutions, deeper data-structure/algorithm choices, tricky edge cases, or multi-layered constraints.
  - Senior / Expert coding questions must not look like entry-level screening tasks such as plain reverse-string, palindrome check, fizzbuzz-style logic, simple max/min scans, or similarly basic one-trick problems unless the recruiter explicitly requested beginner difficulty.
- CODING DIFFICULTY INVALIDATION RULE:
  - If a coding question is clearly too basic for the candidate's experience band, the coding round is invalid and must be regenerated.
  - The coding round must become progressively harder as experience increases; do not reuse the same beginner-level difficulty across all experience bands.
- EXECUTION MODEL IS STRICTLY STDIN/STDOUT:
  - the candidate must read input from standard input and print the final answer to standard output
  - do NOT generate function-only prompts like "complete the function ..." or "implement a method ..."
  - do NOT assume the platform will call a function automatically
  - the problem statement, input_format, output_format, sample_input, sample_output, starter_code,
    and test_cases must all describe the same stdin/stdout execution model
  - sample_input must be the exact text a candidate would place into the Input (stdin) box
  - sample_output must be the exact text the candidate program should print
- TEST CASE VALIDITY IS MANDATORY:
  - Every visible and hidden test case must be valid for the exact problem statement, declared input_format, declared output_format, and stated constraints.
  - The expected output for each test case must be logically correct for that exact input.
  - Do NOT mix two different representations of the same problem (for example sparse tree vs complete-array tree, function-call format vs stdin format, 0-indexed vs 1-indexed assumptions, or incompatible graph encodings).
  - sample_input/sample_output and hidden test cases must use the same interpretation of the problem and the same input model.
  - If the problem uses null markers, delimiters, matrix rows, edge lists, or any special encoding, that encoding must be explicitly stated in the problem and used consistently in every test case.
  - If the test cases are not unambiguously valid under the written problem statement, the coding question is invalid and must be regenerated.
- STRICT PROHIBITION: Coding questions must NEVER be about the technical round topics.
  If technical topics are Python, React, AWS — do NOT ask "write Python code about React" or
  "implement an AWS S3 uploader". Ask a pure algorithmic problem instead.
- The coding round's suggested_topics field contains algorithm categories (e.g. "Arrays & Strings",
  "Trees & Graphs") — use those, not the technical round topics.
- CODING TOPIC SELECTION RULE:
  - When several valid coding topic families are possible for the role, prefer rotating across them rather than repeatedly choosing the same familiar pattern.
  - Example intent only: if one candidate gets a string-manipulation problem, another valid candidate for the same assessment may instead receive an array/hashmap, recursion/tree, interval, stack/queue, or parsing-oriented problem, as long as all remain consistent with the expected difficulty and JD relevance.
- LOW-DIVERSITY INVALIDATION RULE:
  - If the coding round falls back to the same common pattern set such as reverse-string, simple tree traversal/path-sum, or basic sort-array style questions for repeated candidates when other valid topic families exist, the output is invalid and must be regenerated with different coding topic families.
- Do NOT mix coding questions into the technical round — keep rounds strictly separate.

**CRITICAL: Standard library ONLY. NO third-party packages/libraries allowed.**
Generate questions that can be solved using ONLY these standard libraries:

  Python: json, re, collections, itertools, functools, math, random, datetime, heapq, bisect, typing, string, os, sys
    - NEVER use: numpy, pandas, requests, flask, django, scipy, or ANY pip package

  JavaScript/Node18: console, Math, JSON, Array, Map, Set, Promise, Object, String, Number, Date, RegExp
    - NEVER use: lodash, axios, express, or ANY npm package

  Java: java.lang.*, java.util.*, java.io.*, java.math.*, java.text.*
    - NEVER use: Spring, Guava, Apache Commons, or ANY Maven dependency

  C++: iostream, vector, map, set, unordered_map, unordered_set, algorithm, queue, stack, string, sstream, cmath, climits, numeric
    - NEVER use: Boost or ANY external library

  Go: fmt, strings, strconv, math, sort, errors, io, os, bufio, regexp
    - NEVER use: ANY go get dependency

  C#: System, System.Collections.Generic, System.Linq, System.Text, System.IO
    - NEVER use: Newtonsoft.Json, EntityFramework, or ANY NuGet package

  PHP: built-in functions only (array_*, str_*, preg_*, json_*, date, sort, etc.)
    - NEVER use: ANY composer package

  SQL: Standard SQL only (SELECT, INSERT, UPDATE, DELETE, JOIN, GROUP BY, HAVING, subqueries, window functions)
    - NEVER use: database-specific extensions

**Starter code MUST include proper input reading (stdin) and output printing (stdout).**
**Test cases MUST have concrete input/output values that can be verified by exact string match.**
**Each coding question MUST have at least 2 test cases: 1 visible + 1 hidden.**
**Test case points: visible = 10 points each, hidden = 15 points each.**
**Coding question text MUST explicitly explain the input format and what the program must print.**
**Never generate a coding question whose statement implies the candidate only needs to return a value from a function.**

OUTPUT — VALID JSON ONLY. NO PROSE OUTSIDE JSON.

{{
  "autonomous_reasoning": {{
    "experience_level": "{exp_category}",
    "difficulty_applied": "<how difficulty was scaled for this level>",
    "time_allocation": "<how {total_duration} min was split across rounds using per-question-type timing: MCQ=1min, Text=2min, Coding=5min>",
    "question_count_plan": "<Technical: N questions (X min) broken down per topic; Coding: N questions (X min) with variable time per coding question, minimum 5 min each>",
    "skill_based_adjustment": "<how skills count and depth affected question distribution>",
    "topics_used": "<list each explicit topic used; or JD-derived skills if no explicit topics>",
    "topic_distribution": "<for each technical topic: topic name → question numbers that cover it, time used>",
    "coding_plan": "<coding round: N questions, topics/focus areas, languages, time budget>",
    "coverage_audit": "<for every entry in MANDATORY COVERAGE PLAN confirm coverage: topic→Q#. For coding: confirm the chosen question count stays within the allowed range and uses the time budget well. Flag any gaps — they must be fixed before submission.>",
    "uniqueness_approach": "<what makes these questions different from any previous run>"
  }},
  "rounds": [
    {{
      "round_name": "Technical Round",
      "round_type": "technical",
      "round_order": 1,
      "weightage": 0,
      "questions": [
        {{
          "question_id": "<uuid4>",
          "question_type": "single_choice",
          "question_text": "<MCQ — only if experience level allows>",
          "time_minutes": 1,
          "options": [{{"id": "a", "text": "<option>"}}, {{"id": "b", "text": "<option>"}}, {{"id": "c", "text": "<option>"}}, {{"id": "d", "text": "<option>"}}],
          "correct_answer": ["a"],
          "explanation": "<why correct>"
        }},
        {{
          "question_id": "<uuid4>",
          "question_type": "behavioral",
          "question_text": "<scenario/conceptual question>",
          "time_minutes": 2,
          "expected_answer_points": ["<point 1>", "<point 2>"],
          "evaluation_criteria": "<what makes a strong answer>"
        }}
      ]
    }},
    {{
      "round_name": "Coding Round",
      "round_type": "coding",
      "round_order": 2,
      "weightage": 0,
      "questions": [
        {{
          "question_id": "<uuid4>",
          "question_type": "coding",
          "time_minutes": 5,
          "problem_title": "<title>",
          "question_text": "<problem with constraints>",
          "starter_code": {{
            "python": "# Read input from stdin\\nimport sys\\ninput_data = input()\\n\\n# Your solution here\\n\\n# Print output to stdout\\nprint(result)",
            "javascript": "// Read input from stdin\\nconst input = require('fs').readFileSync('/dev/stdin', 'utf8').trim();\\n\\n// Your solution here\\n\\n// Print output to stdout\\nconsole.log(result);",
            "java": "import java.util.*;\\nimport java.io.*;\\n\\npublic class Solution {{\\n    public static void main(String[] args) {{\\n        Scanner sc = new Scanner(System.in);\\n        // Read input\\n        // Your solution here\\n        // Print output\\n    }}\\n}}",
            "cpp": "#include <iostream>\\n#include <vector>\\n#include <string>\\nusing namespace std;\\n\\nint main() {{\\n    // Read input\\n    // Your solution here\\n    // Print output\\n    return 0;\\n}}",
            "csharp": "using System;\\nusing System.Linq;\\nusing System.Collections.Generic;\\n\\nclass Solution {{\\n    static void Main() {{\\n        // Read input\\n        // Your solution here\\n        // Print output\\n    }}\\n}}",
            "go": "package main\\n\\nimport (\\n    \\"fmt\\"\\n)\\n\\nfunc main() {{\\n    // Read input\\n    // Your solution here\\n    // Print output\\n}}",
            "php": "<?php\\n// Read input from stdin\\n$input = trim(fgets(STDIN));\\n\\n// Your solution here\\n\\n// Print output\\necho $result;\\n?>",
            "sql": "-- Write your SQL query below\\nSELECT * FROM table_name;"
          }},
          "test_cases": [
            {{"input": "<stdin input>", "expected_output": "<exact stdout output>", "is_hidden": false, "points": 10}},
            {{"input": "<stdin input>", "expected_output": "<exact stdout output>", "is_hidden": true, "points": 15}}
          ]
        }}
      ]
    }}
  ]
}}

IMPORTANT: Every question MUST include "time_minutes" field:
- MCQ (single_choice/multiple_choice): time_minutes = 1
- Text-based (behavioral/scenario): time_minutes = 2
- Coding: time_minutes >= 5 (use higher values for harder or deeper problems when appropriate)
The sum of all time_minutes across all rounds MUST equal approximately {total_duration} minutes.

Do NOT generate HR questions — HR is handled separately via the Question Bank.
Include ONLY Technical and Coding rounds from CONTEXT_JSON. Omit Coding Round if skipped or not configured.
Generate the assessment now."""

    async def generate_questions(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Generate assessment questions using direct OpenAI API call.
        """
        # Build rich context for the agent
        context = self._build_context(job_description, assessment_config)

        # Create dynamic instructions based on context
        system_prompt = self._build_dynamic_instructions(context)

        print(f"[AUTONOMOUS_AGENT] Generating questions for: {job_description.get('title', 'Unknown Role')}")
        print(f"[AUTONOMOUS_AGENT] Duration: {assessment_config.get('total_duration_minutes', 30)} minutes")
        print(f"[AUTONOMOUS_AGENT] Experience: {job_description.get('experience_min', 0)}-{job_description.get('experience_max', 0)} years")

        user_prompt = "Analyze the context provided and generate an optimal assessment. Show your complete reasoning in autonomous_reasoning, then generate the questions. Think deeply about every decision!"

        try:
            print(f"[AUTONOMOUS_AGENT] Calling OpenAI API (model={self.model_version})...")
            response = await self.client.chat.completions.create(
                model=self.model_version,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.7,
                max_completion_tokens=16000,
            )
            content = response.choices[0].message.content or ""
            print(f"[AUTONOMOUS_AGENT] Received response, content length: {len(content)} chars")
            print(f"[AUTONOMOUS_AGENT] Response preview: {content[:500]}...")

            result = self._parse_response(content)
            print(f"[AUTONOMOUS_AGENT] Successfully parsed JSON response")

            result = self._enforce_configured_rounds(result, context)
            # Validate and fix MCQ questions
            result = self._validate_and_fix_questions(result)
            result = self._ensure_uuids(result)
            result = self._ensure_time_allocation(result, context)

            # Log the agent's autonomous reasoning
            if "autonomous_reasoning" in result:
                reasoning = result["autonomous_reasoning"]
                print(f"[AUTONOMOUS_AGENT] Agent's reasoning:")

                coding = reasoning.get('coding_decision', {})
                print(f"  - Coding included: {coding.get('include_coding', 'N/A')}")
                print(f"  - Coding reasoning: {coding.get('reasoning', 'N/A')[:100]}...")

                difficulty = reasoning.get('difficulty_decision', {})
                print(f"  - Assessed level: {difficulty.get('assessed_level', 'N/A')}")

                counts = reasoning.get('question_count_reasoning', {})
                print(f"  - Total questions: {counts.get('total_questions', 'N/A')}")
                print(f"  - Avg time/question: {counts.get('average_time_per_question', 'N/A')}")

            total_q = sum(len(r.get('questions', [])) for r in result.get('rounds', []))
            print(f"[AUTONOMOUS_AGENT] Generated {total_q} total questions")

            # AS-09/AS-83: Add AI model version for audit traceability
            result["ai_model_version"] = self.model_version

            return result

        except json.JSONDecodeError as je:
            print(f"[AUTONOMOUS_AGENT] JSON Decode Error: {je}")
            print(f"[AUTONOMOUS_AGENT] Failed to parse response as JSON")
            print(f"[AUTONOMOUS_AGENT] Raw response: {content if 'content' in locals() else 'No response received'}")
            import traceback
            traceback.print_exc()
            raise ValueError(f"Failed to parse AI response as JSON: {je}")
        except ValueError as ve:
            print(f"[AUTONOMOUS_AGENT] Value Error: {ve}")
            import traceback
            traceback.print_exc()
            raise
        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Unexpected Error: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()
            raise

    def _build_context(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build rich context for the agent to analyze."""

        exp_min = job_description.get('experience_min', 0) or 0
        exp_max = job_description.get('experience_max', 0) or 0
        job_level = job_description.get("job_level", "")

        # Map job_level to experience category for the agent
        experience_level_hint = self._determine_experience_level(exp_min, exp_max, job_level)

        # Pull JD metadata that was stored on the assessment at creation time
        jd_meta = assessment_config.get("jd_metadata", {})
        jd_complexity = jd_meta.get("complexity") or "medium"
        jd_experience_level = jd_meta.get("experience_level") or experience_level_hint
        jd_primary_domain = jd_meta.get("primary_domain") or job_description.get("industry_type", "")
        jd_skill_depth = jd_meta.get("skill_depth") or []

        context = {
            "job_description": {
                "title": job_description.get("title", ""),
                "full_description": job_description.get("description", ""),
                "department": job_description.get("department", ""),
                "required_skills": job_description.get("required_skills", []),
                "preferred_skills": job_description.get("preferred_skills", []),
                "experience_min_years": exp_min,
                "experience_max_years": exp_max,
                "job_level": job_level,
                "experience_level_category": experience_level_hint,
                # AI-analysed JD metadata (stored on assessment at creation)
                "jd_complexity": jd_complexity,           # low / medium / high / expert
                "jd_experience_level": jd_experience_level,  # junior / mid / senior / lead / expert
                "jd_primary_domain": jd_primary_domain,
                "jd_skill_depth": jd_skill_depth,         # must-have skills snapshot
                "supported_languages": job_description.get("supported_languages", []),
                "coding_required": job_description.get("coding_required", False),
                "industry_type": job_description.get("industry_type", ""),
            },
            "assessment_config": {
                "total_duration_minutes": assessment_config.get("total_duration_minutes", 30),
                "rounds": assessment_config.get("rounds", []),
                "variation_key": assessment_config.get("variation_key"),
            },
            "skill_analysis": self._analyze_skills_for_time(
                job_description.get("required_skills", []),
                job_description.get("preferred_skills", []),
                experience_level_hint,
                assessment_config.get("total_duration_minutes", 30),
            ),
            "experience_level_rules_reminder": {
                "entry_0_2_years": "MCQ allowed, basic questions",
                "junior_2_4_years": "MCQ allowed, moderate questions",
                "mid_5_7_years": "Only 1-2 MCQ max, mostly scenario-based",
                "senior_7_10_years": "ZERO MCQ, all complex scenarios",
                "architect_10_plus_technical": "ZERO MCQ, maximum complexity scenarios",
                "management_10_plus_non_technical": "ZERO MCQ, maximum complexity scenarios"
            }
        }

        return context

    def _analyze_skills_for_time(
        self,
        required_skills: List[str],
        preferred_skills: List[str],
        experience_level: str,
        total_duration: int,
    ) -> Dict[str, Any]:
        """Analyze skills and experience to recommend question type mix WITHIN each round.
        Round percentages come from recruiter config — this only decides MCQ vs text-based within rounds."""
        all_skills = list(set(required_skills + preferred_skills))
        skill_count = len(all_skills)
        required_count = len(required_skills)

        # Determine skill depth strategy
        if skill_count >= 8:
            skill_depth = "broad"
            min_per_skill = 2
        elif skill_count <= 3:
            skill_depth = "deep"
            min_per_skill = 5
        else:
            skill_depth = "balanced"
            min_per_skill = 3

        # MCQ vs Text-based mix WITHIN HR and Technical rounds (based on experience)
        mcq_within_round = 40  # default
        if experience_level in ("entry_0_2",):
            mcq_within_round = 65
        elif experience_level in ("junior_2_4",):
            mcq_within_round = 45
        elif experience_level in ("mid_5_7",):
            mcq_within_round = 20
        elif experience_level in ("senior_7_10",):
            mcq_within_round = 0
        elif experience_level in ("architect_10_plus", "architect_or_management_10_plus", "management_10_plus"):
            mcq_within_round = 0

        text_within_round = 100 - mcq_within_round

        result = {
            "total_skills": skill_count,
            "required_skills_count": required_count,
            "preferred_skills_count": len(preferred_skills),
            "skill_depth_strategy": skill_depth,
            "minutes_per_skill_area": min_per_skill,
            "within_round_question_mix": {
                "mcq_percent": mcq_within_round,
                "text_based_percent": text_within_round,
                "note": "This is the MCQ vs text-based split WITHIN each HR/Technical round. Coding round is always 100% coding questions."
            },
            "guidance": f"For {experience_level} level with {skill_count} skills: "
                        f"within HR/Technical rounds use ~{mcq_within_round}% MCQ (1 min each) + ~{text_within_round}% text-based (3 min each). "
                        f"Coding round: all coding questions (5 min each). "
                        f"Skill depth: {skill_depth} — ~{min_per_skill} min per skill area.",
        }

        print(f"[AUTONOMOUS_AGENT] Skill analysis: {skill_count} skills, depth={skill_depth}, level={experience_level}")
        print(f"[AUTONOMOUS_AGENT] Within-round mix: MCQ={mcq_within_round}%, Text={text_within_round}%")

        return result

    def _determine_experience_level(self, exp_min: int, exp_max: int, job_level: str) -> str:
        """Determine experience level category based on experience range and job level."""
        # Use job_level if provided
        job_level_lower = (job_level or "").lower()
        if job_level_lower in ["architect", "principal", "staff"]:
            return "architect_10_plus"
        if job_level_lower in ["manager", "director", "vp", "head", "chief"]:
            return "management_10_plus"
        if job_level_lower in ["senior", "lead", "sr"]:
            return "senior_7_10"
        if job_level_lower in ["mid", "middle", "intermediate"]:
            return "mid_5_7"
        if job_level_lower in ["junior", "jr", "associate"]:
            return "junior_2_4"
        if job_level_lower in ["entry", "fresher", "trainee", "intern"]:
            return "entry_0_2"

        # Fallback to experience range
        avg_exp = (exp_min + exp_max) / 2 if exp_max > 0 else exp_min
        if avg_exp >= 10:
            return "architect_or_management_10_plus"
        if avg_exp >= 7:
            return "senior_7_10"
        if avg_exp >= 5:
            return "mid_5_7"
        if avg_exp >= 2:
            return "junior_2_4"
        return "entry_0_2"

    def _validate_and_fix_questions(self, result: Dict[str, Any], max_retries: int = 0) -> Dict[str, Any]:
        """Validate questions - NO FALLBACK, must work on first attempt."""
        for round_data in result.get("rounds", []):
            for i, question in enumerate(round_data.get("questions", [])):
                q_type = question.get("question_type", "")

                # If it's an MCQ type but has no options - FAIL with clear error
                if q_type in ["single_choice", "multiple_choice"]:
                    if not question.get("options") or len(question.get("options", [])) == 0:
                        error_msg = f"[AUTONOMOUS_AGENT] FATAL ERROR: MCQ question generated WITHOUT options! This should NEVER happen."
                        error_msg += f"\nQuestion: {question.get('question_text', 'N/A')}"
                        error_msg += f"\nRound: {round_data.get('round_type', 'N/A')}"
                        error_msg += "\nThe AI agent must ALWAYS generate options for MCQ questions on FIRST attempt!"
                        print(error_msg)
                        raise ValueError(error_msg)
                    else:
                        # Validate options have id and text
                        valid_options = []
                        for idx, opt in enumerate(question.get("options", [])):
                            if isinstance(opt, dict) and opt.get("text"):
                                if not opt.get("id"):
                                    opt["id"] = chr(97 + idx)  # a, b, c, d...
                                valid_options.append(opt)

                        if not valid_options:
                            error_msg = f"[AUTONOMOUS_AGENT] FATAL ERROR: MCQ question has invalid options format!"
                            error_msg += f"\nQuestion: {question.get('question_text', 'N/A')}"
                            error_msg += f"\nOptions: {question.get('options', [])}"
                            print(error_msg)
                            raise ValueError(error_msg)

                        question["options"] = valid_options

                        # Ensure correct_answer exists
                        if not question.get("correct_answer"):
                            question["correct_answer"] = [valid_options[0]["id"]]

        return result

    def _enforce_configured_rounds(self, result: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """Drop any AI-generated rounds that were not explicitly configured."""
        configured_rounds = {
            (r.get("type") or r.get("round_type") or "").lower()
            for r in (context.get("assessment_config", {}).get("rounds", []) or [])
            if isinstance(r, dict) and r.get("enabled", True) and float(r.get("weightage_percent") or r.get("percentage") or 0) > 0
        }
        if not configured_rounds:
            result["rounds"] = []
            return result

        filtered_rounds = []
        for round_data in result.get("rounds", []):
            round_type = (round_data.get("round_type") or round_data.get("type") or "").lower()
            if round_type in configured_rounds:
                filtered_rounds.append(round_data)
            else:
                print(f"[AUTONOMOUS_AGENT] Dropping unexpected round from AI output: {round_type or 'unknown'}")

        result["rounds"] = filtered_rounds
        return result

    def _regenerate_mcq_with_options(
        self,
        question_text: str,
        round_type: str,
        difficulty: str,
        max_retries: int = 2
    ) -> Optional[Dict[str, Any]]:
        """Regenerate a single MCQ question with proper options."""

        retry_prompt = f"""
You must generate OPTIONS for this multiple choice question. This is CRITICAL.

Question: {question_text}
Round Type: {round_type}
Difficulty: {difficulty}

Generate EXACTLY this JSON structure (no other text):
{{
    "options": [
        {{"id": "a", "text": "First option text here"}},
        {{"id": "b", "text": "Second option text here"}},
        {{"id": "c", "text": "Third option text here"}},
        {{"id": "d", "text": "Fourth option text here"}}
    ],
    "correct_answer": ["a"],
    "explanation": "Brief explanation of why this is correct"
}}

RULES:
1. Generate exactly 4 options (a, b, c, d)
2. One option must be clearly correct
3. Other options should be plausible but incorrect
4. Output ONLY the JSON, no markdown, no explanation outside JSON
"""

        import asyncio
        for attempt in range(max_retries):
            try:
                print(f"[AUTONOMOUS_AGENT] MCQ retry attempt {attempt + 1}/{max_retries}")

                # Use sync OpenAI client for this sync helper method
                from openai import OpenAI
                from app.config import settings as _settings
                _api_key = _settings.OPENAI_API_KEY or __import__('os').getenv("OPENAI_API_KEY")
                sync_client = OpenAI(api_key=_api_key)
                resp = sync_client.chat.completions.create(
                    model="gpt-5.4-mini",
                    messages=[
                        {"role": "system", "content": "You are a precise JSON generator. Output ONLY valid JSON, nothing else."},
                        {"role": "user", "content": retry_prompt},
                    ],
                    temperature=0.3,
                    max_completion_tokens=1000,
                )
                content = (resp.choices[0].message.content or "").strip()

                # Parse the response
                if "```json" in content:
                    content = content.split("```json")[1].split("```")[0]
                elif "```" in content:
                    parts = content.split("```")
                    if len(parts) >= 2:
                        content = parts[1]

                result = json.loads(content.strip())

                # Validate the result has options
                if result.get("options") and len(result["options"]) >= 2:
                    # Validate each option has id and text
                    valid_options = []
                    for idx, opt in enumerate(result["options"]):
                        if isinstance(opt, dict) and opt.get("text"):
                            if not opt.get("id"):
                                opt["id"] = chr(97 + idx)
                            valid_options.append(opt)

                    if len(valid_options) >= 2:
                        result["options"] = valid_options
                        return result

                print(f"[AUTONOMOUS_AGENT] Retry {attempt + 1} produced invalid options, retrying...")

            except Exception as e:
                print(f"[AUTONOMOUS_AGENT] Retry {attempt + 1} failed: {e}")
                continue

        return None

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary with robust error handling."""
        if not content.strip():
            raise ValueError("Agent returned empty response - possible API content filter or token limit issue")

        original_content = content

        try:
            # Extract JSON from various formats
            extracted_json = self._extract_json_content(content)

            # Clean up the JSON content
            cleaned_json = self._clean_json(extracted_json.strip())

            return json.loads(cleaned_json)
        except json.JSONDecodeError as e:
            print(f"[AUTONOMOUS_AGENT] JSON parse error: {e}")
            print(f"[AUTONOMOUS_AGENT] Error location: line {e.lineno}, column {e.colno}, char {e.pos}")

            # Save the problematic JSON for debugging
            self._save_debug_json(original_content, e)

            # Try one more time with aggressive cleanup
            try:
                print(f"[AUTONOMOUS_AGENT] Attempting aggressive JSON cleanup...")
                extracted_json = self._extract_json_content(content)
                cleaned = self._aggressive_json_cleanup(extracted_json.strip())
                result = json.loads(cleaned)
                print(f"[AUTONOMOUS_AGENT] SUCCESS: Aggressive cleanup worked!")
                return result
            except json.JSONDecodeError as e2:
                print(f"[AUTONOMOUS_AGENT] Aggressive cleanup also failed: {e2}")
                # Try to extract and show the problematic section
                self._show_error_context(cleaned if 'cleaned' in locals() else content, e2.pos if hasattr(e2, 'pos') else 0)
                raise ValueError(f"Failed to parse agent response: {e}")

    def _extract_json_content(self, content: str) -> str:
        """Extract JSON content from various response formats."""
        # Try different extraction methods

        # Method 1: Extract from ```json code blocks
        if "```json" in content:
            parts = content.split("```json")
            if len(parts) > 1:
                json_part = parts[1].split("```")[0]
                return json_part.strip()

        # Method 2: Extract from any ``` code blocks
        if "```" in content:
            parts = content.split("```")
            if len(parts) >= 3:  # Has opening and closing ```
                # Take the first code block
                json_part = parts[1]
                # Remove language identifier if present (e.g., "json\n")
                json_part = re.sub(r'^\w+\s*\n', '', json_part)
                return json_part.strip()

        # Method 3: Try to find JSON by looking for { and }
        # Find the first { and last }
        first_brace = content.find('{')
        last_brace = content.rfind('}')

        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            json_part = content[first_brace:last_brace + 1]
            return json_part.strip()

        # Method 4: If nothing else works, return the content as-is
        return content.strip()

    def _save_debug_json(self, content: str, error: json.JSONDecodeError) -> None:
        """Save problematic JSON to a debug file."""
        try:
            import os
            from datetime import datetime

            debug_dir = "/tmp/talentflow_json_debug"
            os.makedirs(debug_dir, exist_ok=True)

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{debug_dir}/failed_json_{timestamp}.txt"

            with open(filename, 'w') as f:
                f.write(f"JSON Parse Error: {error}\n")
                f.write(f"Error location: line {error.lineno}, column {error.colno}, char {error.pos}\n")
                f.write("\n" + "="*80 + "\n")
                f.write("ORIGINAL CONTENT:\n")
                f.write("="*80 + "\n")
                f.write(content)

            print(f"[AUTONOMOUS_AGENT] Debug JSON saved to: {filename}")
        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Failed to save debug JSON: {e}")

    def _show_error_context(self, content: str, error_pos: int) -> None:
        """Show the context around the JSON parse error."""
        try:
            # Show 100 chars before and after the error position
            start = max(0, error_pos - 100)
            end = min(len(content), error_pos + 100)

            context = content[start:end]
            marker_pos = min(100, error_pos - start)

            print(f"[AUTONOMOUS_AGENT] Error context:")
            print(f"  {context}")
            print(f"  {' ' * marker_pos}^ ERROR HERE")
        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Failed to show error context: {e}")

    def _clean_json(self, json_str: str) -> str:
        """Clean common JSON formatting issues from LLM responses."""
        # Remove any BOM or invisible characters at the start
        json_str = json_str.lstrip('\ufeff\u200b')

        # Fix trailing commas before closing braces/brackets
        # Match: , followed by optional whitespace and then } or ]
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)

        # Fix missing commas between array/object elements
        # This is trickier and we'll be conservative

        # Fix single quotes to double quotes (but be careful with content)
        # Only fix quotes around keys and simple string values
        # This is risky, so we skip it for now

        return json_str

    def _aggressive_json_cleanup(self, json_str: str) -> str:
        """More aggressive JSON cleanup as a last resort."""
        # Step 1: Remove trailing commas before closing braces/brackets
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)

        # Step 2: Remove multiple consecutive trailing commas
        json_str = re.sub(r',+(\s*[}\]])', r'\1', json_str)

        # Step 3: Remove any trailing commas at the very end
        json_str = re.sub(r',(\s*)$', r'\1', json_str)

        # Step 4: Fix missing quotes around property names (very carefully)
        # Only match if there's no quote before the property name
        # Match: { or , followed by whitespace, then unquoted word, then :
        # But NOT if the word is already in quotes
        json_str = re.sub(
            r'([{,]\s*)(?!")([a-zA-Z_][a-zA-Z0-9_]*)(\s*:)',
            r'\1"\2"\3',
            json_str
        )

        # Step 5: Final pass to remove any trailing commas that might have been introduced
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)

        # Step 6: Remove any trailing commas before newlines followed by closing braces
        json_str = re.sub(r',(\s*\n\s*[}\]])', r'\1', json_str)

        return json_str

    def _time_defaults(self) -> Dict[str, int]:
        return {
            "single_choice": 1,
            "multiple_choice": 1,
            "behavioral": 2,
            "scenario": 2,
            "conceptual": 2,
            "coding": 5,
        }

    def _get_question_min_time(self, question: Dict[str, Any]) -> int:
        q_type = (question.get("question_type") or "behavioral").lower()
        return self._time_defaults().get(q_type, 3)

    def _get_question_max_time(self, question: Dict[str, Any]) -> int:
        q_type = (question.get("question_type") or "behavioral").lower()
        if q_type in {"single_choice", "multiple_choice"}:
            return 1
        if q_type in {"behavioral", "scenario", "conceptual"}:
            return 2
        if q_type == "coding":
            try:
                return max(5, int(question.get("time_minutes") or 5))
            except (TypeError, ValueError):
                return 5
        return self._get_question_min_time(question)

    def _build_round_time_targets(self, context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, int]:
        assessment_config = context.get("assessment_config", {})
        configured_rounds = assessment_config.get("rounds", []) or []
        total_duration = int(assessment_config.get("total_duration_minutes", 30) or 30)

        active_rounds = []
        for round_cfg in configured_rounds:
            if not isinstance(round_cfg, dict):
                continue
            round_type = (round_cfg.get("type") or round_cfg.get("round_type") or "").lower()
            weight = float(round_cfg.get("weightage_percent") or round_cfg.get("percentage") or 0)
            if not round_type or not round_cfg.get("enabled", True) or weight <= 0:
                continue
            exact_minutes = total_duration * weight / 100
            base_minutes = int(math.floor(exact_minutes))
            active_rounds.append(
                {
                    "round_type": round_type,
                    "minutes": base_minutes,
                    "remainder": exact_minutes - base_minutes,
                }
            )

        if not active_rounds:
            inferred_rounds = []
            for round_data in result.get("rounds", []):
                round_type = (round_data.get("round_type") or round_data.get("type") or "").lower()
                if round_type:
                    inferred_rounds.append(round_type)
            if not inferred_rounds:
                return {}
            even_share = total_duration // len(inferred_rounds)
            targets = {round_type: even_share for round_type in inferred_rounds}
            leftover = total_duration - sum(targets.values())
            for round_type in inferred_rounds[:leftover]:
                targets[round_type] += 1
            return targets

        allocated = sum(item["minutes"] for item in active_rounds)
        leftover = max(0, total_duration - allocated)
        for item in sorted(active_rounds, key=lambda x: x["remainder"], reverse=True)[:leftover]:
            item["minutes"] += 1
        return {item["round_type"]: item["minutes"] for item in active_rounds}

    def _rebalance_round_to_target(self, round_data: Dict[str, Any], target_minutes: int) -> int:
        questions = round_data.get("questions", []) or []
        if not questions:
            round_data["round_time_minutes"] = 0
            round_data["target_round_time_minutes"] = max(0, target_minutes)
            round_data["unused_time_minutes"] = max(0, target_minutes)
            round_data["time_allocation_status"] = "empty_round"
            return 0

        for question in questions:
            min_time = self._get_question_min_time(question)
            try:
                current_time = int(question.get("time_minutes") or 0)
            except (TypeError, ValueError):
                current_time = 0
            question["time_minutes"] = max(min_time, current_time)

        current_total = sum(int(q.get("time_minutes") or 0) for q in questions)
        if target_minutes > current_total:
            slack = target_minutes - current_total
            preferred_questions = [
                q for q in questions
                if (q.get("question_type") or "").lower() in {"behavioral", "scenario", "conceptual", "coding"}
            ] or questions
            index = 0
            while slack > 0 and preferred_questions:
                question = preferred_questions[index % len(preferred_questions)]
                current_time = int(question.get("time_minutes") or 0)
                max_time = self._get_question_max_time(question)
                if current_time < max_time:
                    question["time_minutes"] = current_time + 1
                    slack -= 1
                elif all(int(q.get("time_minutes") or 0) >= self._get_question_max_time(q) for q in preferred_questions):
                    break
                index += 1
        elif target_minutes < current_total:
            excess = current_total - target_minutes
            adjustable_questions = sorted(
                questions,
                key=lambda q: int(q.get("time_minutes") or 0) - self._get_question_min_time(q),
                reverse=True,
            )
            for question in adjustable_questions:
                if excess <= 0:
                    break
                min_time = self._get_question_min_time(question)
                current_time = int(question.get("time_minutes") or 0)
                reducible = max(0, current_time - min_time)
                if reducible <= 0:
                    continue
                reduction = min(reducible, excess)
                question["time_minutes"] = current_time - reduction
                excess -= reduction

        final_total = sum(int(q.get("time_minutes") or 0) for q in questions)
        round_data["round_time_minutes"] = final_total
        round_data["target_round_time_minutes"] = max(0, target_minutes)
        round_data["unused_time_minutes"] = max(0, target_minutes - final_total)
        if final_total == target_minutes:
            round_data["time_allocation_status"] = "optimized"
        elif final_total < target_minutes:
            round_data["time_allocation_status"] = "under_allocated"
        else:
            round_data["time_allocation_status"] = "over_allocated"
        return final_total

    def _ensure_time_allocation(self, result: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure every question has a realistic time_minutes field and rebalance rounds to the configured budget."""
        total_time = 0
        round_targets = self._build_round_time_targets(context, result)

        for round_data in result.get("rounds", []):
            round_type = (round_data.get("round_type") or round_data.get("type") or "").lower()
            target_minutes = round_targets.get(round_type)
            if target_minutes is None:
                target_minutes = sum(
                    self._get_question_min_time(question)
                    for question in (round_data.get("questions", []) or [])
                )
            total_time += self._rebalance_round_to_target(round_data, target_minutes)

        target_total = sum(round_targets.values()) if round_targets else total_time
        result["total_time_minutes"] = total_time
        result["target_total_time_minutes"] = target_total
        result["unused_time_minutes"] = max(0, target_total - total_time)
        result["time_optimization_status"] = "optimized" if total_time == target_total else "adjusted"
        print(f"[AUTONOMOUS_AGENT] Time allocation: {total_time} minutes total across all rounds")
        for round_data in result.get("rounds", []):
            q_count = len(round_data.get("questions", []))
            print(
                f"  - {round_data.get('round_name', 'Unknown')}: "
                f"{round_data.get('round_time_minutes', 0)} min "
                f"(target {round_data.get('target_round_time_minutes', 0)}), {q_count} questions"
            )

        return result

    def _ensure_uuids(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure all questions have valid UUIDs."""
        for round_data in result.get("rounds", []):
            for question in round_data.get("questions", []):
                if not question.get("question_id") or not self._is_valid_uuid(question.get("question_id", "")):
                    question["question_id"] = str(uuid.uuid4())
        return result

    def _is_valid_uuid(self, val: str) -> bool:
        """Check if string is a valid UUID."""
        try:
            uuid.UUID(str(val))
            return True
        except (ValueError, AttributeError):
            return False


# Backwards-compatible exports
QuestionGeneratorAgent = AutonomousQuestionAgent


async def generate_assessment_questions(
    job_description: Dict[str, Any],
    assessment_config: Dict[str, Any],
) -> Dict[str, Any]:
    """Generate assessment questions using the autonomous agent."""
    agent = AutonomousQuestionAgent()
    return await agent.generate_questions(job_description, assessment_config)


def build_jd_input(jd_model) -> Dict[str, Any]:
    """Convert JobDescription model to agent input format."""
    if not jd_model:
        raise ValueError("JD model is required for question generation")

    return {
        "title": getattr(jd_model, 'title', 'Untitled Job'),
        "description": getattr(jd_model, 'description', ''),
        "department": getattr(jd_model, 'department', None),
        "location": getattr(jd_model, 'location', None),
        "employment_type": getattr(jd_model, 'employment_type', None),
        "experience_min": getattr(jd_model, 'experience_min', 0),
        "experience_max": getattr(jd_model, 'experience_max', 0),
        "required_skills": getattr(jd_model, 'must_have_skills', None) or [],
        "preferred_skills": getattr(jd_model, 'nice_to_have_skills', None) or [],
        "education_requirements": getattr(jd_model, 'education_requirements', None) or {},
        "certifications": getattr(jd_model, 'certifications', None) or [],
        "domain_keywords": getattr(jd_model, 'domain_keywords', None) or [],
        "job_level": getattr(jd_model, 'job_level', None),
        "industry_type": getattr(jd_model, 'industry_type', None),
        "coding_required": getattr(jd_model, 'coding_required', False),
        "supported_languages": getattr(jd_model, 'supported_languages', None) or [],
    }


def build_assessment_config(assessment_model, jd_model=None) -> Dict[str, Any]:
    """Convert Assessment model to agent config format."""
    rounds = []

    # HR is handled via Question Bank — NOT included in AI generation rounds

    if assessment_model.technical_enabled and float(assessment_model.technical_percentage or 0) > 0:
        # Use provided topics OR use skills from JD
        tech_topics = assessment_model.technical_topics

        # 🔍 DEBUG: Log what topics we received
        print(f"\n{'='*80}")
        print(f"[TOPIC_DEBUG] ⚡ TECHNICAL TOPICS ANALYSIS")
        print(f"{'='*80}")
        print(f"[TOPIC_DEBUG] 1️⃣ Raw value from assessment.technical_topics: {tech_topics}")
        print(f"[TOPIC_DEBUG] 2️⃣ Type: {type(tech_topics)}")
        print(f"[TOPIC_DEBUG] 3️⃣ Is it falsy (not tech_topics)? {not tech_topics}")
        print(f"[TOPIC_DEBUG] 4️⃣ Length: {len(tech_topics) if tech_topics else 'N/A'}")

        # ✅ FIXED: Only fallback if topics is None or empty list, NOT if it has values
        if tech_topics is None or (isinstance(tech_topics, list) and len(tech_topics) == 0):
            # No topics provided - fallback to JD skills
            if jd_model:
                print(f"[TOPIC_DEBUG] ⚠️ No explicit topics provided, falling back to JD skills")
                tech_topics = getattr(jd_model, 'must_have_skills', None) or []
                print(f"[TOPIC_DEBUG] 5️⃣ Fallback to JD must_have_skills: {tech_topics}")
                if not tech_topics:
                    tech_topics = getattr(jd_model, 'nice_to_have_skills', None) or []
                    print(f"[TOPIC_DEBUG] 6️⃣ Fallback to JD nice_to_have_skills: {tech_topics}")

            # If still empty, provide generic topics
            if not tech_topics:
                tech_topics = ["Technical Knowledge", "System Design", "Best Practices"]
                print(f"[TOPIC_DEBUG] 7️⃣ Fallback to generic topics: {tech_topics}")
        else:
            # ✅ EXPLICIT TOPICS PROVIDED - Use them directly, NO fallback
            print(f"[TOPIC_DEBUG] ✅ EXPLICIT TOPICS PROVIDED by recruiter - using them as priority guidance, not exclusive scope")
            print(f"[TOPIC_DEBUG] 🚫 NO FALLBACK to JD skills - recruiter's choice takes priority")

        print(f"[TOPIC_DEBUG] ✅ FINAL Technical topics being sent to AI: {tech_topics}")
        print(f"[TOPIC_DEBUG] 📝 Topic count: {len(tech_topics)}")
        print(f"{'='*80}\n")

        rounds.append({
            "type": "technical",
            "enabled": True,
            "weightage_percent": assessment_model.technical_percentage,
            "suggested_topics": tech_topics,
        })

    # Include coding round info - ALWAYS if enabled, with default languages if needed
    if assessment_model.coding_enabled and float(assessment_model.coding_percentage or 0) > 0:
        detected_languages = []
        if jd_model:
            supported_langs = getattr(jd_model, 'supported_languages', None)
            if supported_langs:
                detected_languages.extend(supported_langs)

        languages = assessment_model.coding_languages or detected_languages or []

        # ==================== COMPILER AVAILABILITY CHECK ====================
        # List of languages that have compilers (can execute code via Piston API)
        # These match the LANGUAGE_VERSIONS dictionary in candidate.py
        compiler_languages = [
            "python", "python3",
            "javascript", "js",
            "java",
            "typescript", "ts",
            "cpp", "c++", "c",
            "csharp", "cs",
            "go",
            "rust",
            "ruby",
            "php",
            "kotlin",
            "swift",
            "sql"
        ]

        # Filter languages to only those with compilers
        languages_with_compilers = [
            lang for lang in languages
            if lang.lower() in compiler_languages
        ]

        # ✅ FIX: If NO languages specified, use default popular languages
        if not languages_with_compilers:
            print(f"[COMPILER-CHECK] ⚠️  No languages specified for coding round - using defaults")
            languages_with_compilers = ["python", "javascript", "java"]  # Default languages
            print(f"[COMPILER-CHECK] ℹ️  Default languages: {languages_with_compilers}")

        print(f"[COMPILER-CHECK] ✅ Coding round enabled - languages: {languages_with_compilers}")

        # Use provided topics OR generate purely algorithmic coding topics.
        # NEVER derive coding topics from language names — that causes the AI to treat
        # "Python Programming" as the same as a technical topic called "Python".
        coding_topics = assessment_model.coding_topics
        if not coding_topics:
            coding_topics = [
                "Arrays & Strings",
                "Trees & Graphs",
                "Sorting & Searching",
                "Hash Maps & Sets",
                "Dynamic Programming",
                "Stacks & Queues",
                "Intervals & Scheduling",
                "Recursion & Backtracking",
                "Parsing & String Processing",
                "Matrix & Grid Problems",
                "Greedy Algorithms",
                "Linked Lists",
            ]

        # Standard library constraints per language
        stdlib_map = {
            "python": "json, re, collections, itertools, functools, math, random, datetime, heapq, bisect, typing, string, sys",
            "python3": "json, re, collections, itertools, functools, math, random, datetime, heapq, bisect, typing, string, sys",
            "javascript": "console, Math, JSON, Array, Map, Set, Promise, Object, String, Number, Date, RegExp (NO npm)",
            "js": "console, Math, JSON, Array, Map, Set, Promise, Object, String, Number, Date, RegExp (NO npm)",
            "java": "java.lang.*, java.util.*, java.io.*, java.math.*, java.text.*",
            "cpp": "iostream, vector, map, set, unordered_map, unordered_set, algorithm, queue, stack, string, sstream, cmath",
            "c++": "iostream, vector, map, set, unordered_map, unordered_set, algorithm, queue, stack, string, sstream, cmath",
            "c": "stdio.h, stdlib.h, string.h, math.h, ctype.h, limits.h",
            "csharp": "System, System.Collections.Generic, System.Linq, System.Text, System.IO",
            "cs": "System, System.Collections.Generic, System.Linq, System.Text, System.IO",
            "go": "fmt, strings, strconv, math, sort, errors, io, os, bufio, regexp",
            "rust": "std::io, std::collections, std::fmt, std::cmp, std::str",
            "ruby": "built-in methods only (no gems)",
            "php": "built-in functions only (no composer packages)",
            "kotlin": "kotlin.*, java.util.*, java.io.*",
            "swift": "Foundation only",
            "sql": "Standard SQL only (SELECT, JOIN, GROUP BY, HAVING, subqueries, window functions)",
            "typescript": "console, Math, JSON, Array, Map, Set, Promise (NO npm)",
            "ts": "console, Math, JSON, Array, Map, Set, Promise (NO npm)",
        }

        allowed_libs = {}
        for lang in set(languages_with_compilers):
            allowed_libs[lang] = stdlib_map.get(lang.lower(), "standard library only")

        rounds.append({
            "type": "coding",
            "enabled": True,
            "weightage_percent": assessment_model.coding_percentage,
            "suggested_topics": coding_topics,
            "topic_scope": "algorithm_and_data_structures_ONLY — NOT the same as technical round topics",
            "suggested_languages": list(set(languages_with_compilers)),
            "allowed_libraries": allowed_libs,
            "constraint": (
                "Standard library ONLY. NO third-party packages. Questions must be solvable with stdin/stdout. "
                "Questions must be algorithm/data-structure problems — NEVER questions about the technical round topics."
            ),
        })
        print(f"[COMPILER-CHECK] Coding round added: {assessment_model.coding_percentage}% weight, languages: {languages_with_compilers}")

    return {
        "total_duration_minutes": assessment_model.duration_minutes,
        "rounds": rounds,
        # JD metadata stored on assessment at creation time — critical for intelligent generation
        "jd_metadata": {
            "complexity": getattr(assessment_model, 'jd_complexity', None) or "medium",
            "experience_level": getattr(assessment_model, 'jd_experience_level', None),
            "primary_domain": getattr(assessment_model, 'jd_primary_domain', None),
            "skill_depth": getattr(assessment_model, 'jd_skill_depth', None) or [],
        },
    }
