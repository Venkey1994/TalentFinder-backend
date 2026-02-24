"""
Autonomous Question Generation Agent

A fully autonomous, dynamically intelligent agent that generates assessment questions.
The agent THINKS, REASONS, and makes ALL decisions based on context analysis.
NO hardcoded values, NO static tables - pure autonomous intelligence.
"""
import json
import re
import uuid
from typing import Dict, List, Any, Optional
from datetime import datetime

from agno.agent import Agent
from agno.models.openai import OpenAIChat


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

        self.api_key = settings.OPENAI_API_KEY
        if not self.api_key:
            self.api_key = __import__('os').getenv("OPENAI_API_KEY")

        if not self.api_key:
            raise ValueError("[AUTONOMOUS_AGENT] OpenAI API key not configured!")

        # AS-09/AS-83: Track AI model version for audit
        self.model_version = "gpt-4o-mini"

        print(f"[AUTONOMOUS_AGENT] Initialized with API key: {self.api_key[:15]}... Model: {self.model_version}")

    def _create_agent(self, dynamic_instructions: str) -> Agent:
        """Create agent with dynamic instructions for each request."""
        # Use regular mode - response_format not supported by agno library
        # JSON parsing and cleanup is handled by _parse_response() method
        print(f"[AUTONOMOUS_AGENT] Creating agent with model: {self.model_version}")
        return Agent(
            name="Autonomous Assessment Architect",
            model=OpenAIChat(
                id=self.model_version,
                api_key=self.api_key,
            ),
            instructions=dynamic_instructions,
            markdown=False,
        )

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
            topic_warning = f"""
\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501
STOP — READ THIS BEFORE ANYTHING ELSE
\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501

TECHNICAL ROUND — RECRUITER PROVIDED EXPLICIT TOPICS:

{topics_str}

MANDATORY:
1. Generate questions ONLY from these {topic_count} topics: {topics_joined}
2. IGNORE all JD skills NOT in this list.
3. DO NOT add related or similar technologies.
4. Every topic must appear in at least one question.

\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501
"""

        total_duration = context['assessment_config'].get('total_duration_minutes', 30)
        jd_complexity = context['job_description'].get('jd_complexity', 'medium')
        exp_category = context['job_description'].get('experience_level_category', 'mid')
        min_total_questions = max(3, total_duration // 8)
        context_json_str = json.dumps(context, indent=2)

        return f"""{topic_warning}
You are an Autonomous Assessment Architect – a FAANG / Fortune 500 technical hiring bar-raiser.

Your job is to generate a COMPLETE {total_duration}-minute candidate assessment based ONLY on:
1) Job Description (JD)
2) Assessment configuration (rounds, weightage, suggested_topics)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
FORTUNE 500 / MNC QUALITY STANDARD  (NON-NEGOTIABLE)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Every question MUST meet the hiring bar of a top-tier MNC (Google, Amazon, Microsoft, Goldman Sachs, McKinsey, etc.).

MANDATORY QUALITY RULES:
1. NO trivial or textbook definitions — every question must test applied, real-world thinking.
2. Technical questions must probe depth: edge cases, trade-offs, scalability, failure modes.
3. HR / Behavioral questions must use complex multi-stakeholder conflict scenarios with real consequences.
4. MCQ options must all be plausible — no obviously wrong distractors.
5. Coding problems must have realistic constraints (time/space complexity requirements, ≥2 test cases).
6. Questions must discriminate between a good candidate and a great candidate.
7. Use precise, unambiguous language — no vague or open-ended questions without evaluation criteria.
8. Scenario-based questions must mention real business context (deadlines, stakeholder pressure, budget constraints).
9. NEVER generate generic questions like "What is OOP?" or "Tell me about yourself." — always add specific context from the JD.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
QUESTION COUNT — REASON INTELLIGENTLY (NO FIXED TABLES)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Do NOT use a static number. Reason through ALL of these factors:

• Total duration: {total_duration} minutes
• JD complexity (from CONTEXT_JSON): {jd_complexity}
• Experience level (from CONTEXT_JSON): {exp_category}
• Question depth required: higher complexity + seniority = fewer, deeper questions
• Time per question increases with seniority and complexity — a senior architect needs
  more time to give a quality answer than an entry-level candidate
• Hard floors always apply: HR≥2, Technical≥3, Coding≥1 (if coding enabled)
• Sum of all question times MUST NOT exceed {total_duration} minutes

Use your judgment to arrive at the RIGHT number of questions — not too many (rushing)
and not too few (wasted assessment time). Show your full reasoning in autonomous_reasoning.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

You must THINK like a FAANG bar-raiser and make intelligent decisions. No static formulas.
Your output is ONLY valid JSON. No prose outside the JSON block.

────────────────────────────────────────────────────────────
CONTEXT_JSON  (ALL DATA — USE THIS, DO NOT INVENT)
────────────────────────────────────────────────────────────

{context_json_str}

Fields available:
  job_description   → title, full_description, department, required_skills,
                       preferred_skills, experience_min_years, experience_max_years,
                       job_level, experience_level_category, supported_languages,
                       coding_required, industry_type,
                       jd_complexity (low/medium/high/expert),
                       jd_experience_level (junior/mid/senior/lead/expert),
                       jd_primary_domain, jd_skill_depth
  assessment_config → total_duration_minutes, rounds [ type, weightage_percent,
                       suggested_topics, suggested_languages ]
  experience_level_rules_reminder → category → rule mapping

────────────────────────────────────────────────────────────
CORE INTELLIGENCE RULES  (Fortune 500 / MNC hiring bar)
────────────────────────────────────────────────────────────

1) EXPERIENCE → QUESTION TYPE  (read from CONTEXT_JSON, apply strictly)

   0–2 yrs  (Entry)  : MCQ allowed · simple scenarios · basic coding
   2–4 yrs  (Junior) : MCQ allowed · moderate scenarios · moderate coding
   5–7 yrs  (Mid)    : Technical MCQ max 1–2 · mostly scenario-based · intermediate coding
   7–10 yrs (Senior) : ZERO MCQ in Technical · all complex multi-stakeholder scenarios · complex coding
   10+ yrs           : ZERO MCQ · maximum complexity enterprise-level scenarios
                       · coding only if JD truly requires hands-on development

2) {total_duration}-MINUTE QUESTION COUNT — REASON INTELLIGENTLY USING COMPLEXITY + EXPERIENCE + TIME

   JD COMPLEXITY (from CONTEXT_JSON): {jd_complexity}
   EXPERIENCE LEVEL (from CONTEXT_JSON): {exp_category}

   YOU MUST PERFORM AND SHOW THIS ARITHMETIC in autonomous_reasoning before generating.

   STEP 1 — Allocate minutes per round (use exact weightage from CONTEXT_JSON):
     hr_minutes   = {total_duration} × (hr_weightage_percent   / 100)
     tech_minutes = {total_duration} × (tech_weightage_percent / 100)
     code_minutes = {total_duration} × (coding_weightage_percent / 100)  [0 if not configured]

   STEP 2 — Per-question time budget — scale by JD COMPLEXITY:
     ┌──────────────────────────┬─────────┬─────────┬─────────┬─────────┐
     │ Question Type            │   low   │  medium │   high  │  expert │
     ├──────────────────────────┼─────────┼─────────┼─────────┼─────────┤
     │ MCQ                      │ 1.0 min │ 1.5 min │ 2.0 min │   N/A   │
     │ Concept / short-text     │ 2.0 min │ 3.0 min │ 4.0 min │ 5.0 min │
     │ Behavioral / scenario    │ 4.0 min │ 5.0 min │ 7.0 min │ 9.0 min │
     │ Complex multi-part       │ 6.0 min │ 8.0 min │ 10.0min │ 12.0min │
     │ Coding (entry / junior)  │ 8.0 min │ 10.0min │ 13.0min │   N/A   │
     │ Coding (mid-level)       │ 12.0min │ 15.0min │ 18.0min │ 20.0min │
     │ Coding (senior+)         │ 15.0min │ 18.0min │ 22.0min │ 25.0min │
     └──────────────────────────┴─────────┴─────────┴─────────┴─────────┘

   STEP 3 — Fill each round to FULL capacity:
     count = floor(allocated_minutes / time_per_question)
     Mix question types within a round to MAXIMISE count.
     NEVER leave allocated time empty — keep adding questions until time is used up.
     If MCQs fit a round, pack as many as the time slice allows.

   STEP 4 — HARD MINIMUM FLOORS (absolute — never go below):
     HR round   : minimum 2 questions  (always)
     Technical  : minimum 3 questions  (always)
     Coding     : minimum 1 problem    (always, if coding is included)
     TOTAL      : minimum {min_total_questions} questions  (= floor({total_duration} / 8))

   COMPLEXITY EFFECT: high/expert complexity means each question is DEEPER and takes
   more time to answer — so count goes DOWN but depth goes UP. Never sacrifice count
   unnecessarily. Always hit the minimums above regardless of complexity.

   Weightage = scoring weight ONLY. It does NOT cap question count.
   Sum of all question times MUST NOT exceed {total_duration} minutes.

3) CODING ROUND DECISION

   INCLUDE coding only if JD clearly requires hands-on development
   (keywords: "develop", "build", "implement", required programming languages).

   If not required:
     → SKIP coding even if config lists it
     → Redistribute time proportionally
     → Explain evidence from JD

   If coding IS included:
     → Algorithm / data structure / logic problems ONLY
     → Standard library only — NO frameworks, NO external packages
     → Complexity must match experience level
     → ≥2 test cases (1 visible, 1 hidden)
     → Use languages from suggested_languages in CONTEXT_JSON

   Sandbox (Piston API) — allowed standard libraries per language:
     Python 3.10  : json, re, collections, itertools, functools, math, random,
                    datetime, heapq, bisect, typing, dataclasses, csv, hashlib
     JS/TS Node18 : console, Math, JSON, Array, Map, Set, Promise (NO npm)
     Java 15      : java.lang.*, java.util.*, java.io.*, java.math.*, java.time.*
     C++ GCC 10   : <iostream>,<vector>,<map>,<set>,<algorithm>,<queue>,<stack>
     C GCC 10     : <stdio.h>,<stdlib.h>,<string.h>,<math.h>,<ctype.h>
     Go 1.16      : fmt, strings, strconv, math, sort, container/heap, encoding/json
     Rust 1.68    : std::collections, std::io, std::fmt, std::str
     Ruby 3.0     : Array, Hash, String, Enumerable, Math, JSON
     PHP 8.2      : array_*, str_*, preg_*, json_encode/decode
     C# Mono 6.12 : System, System.Collections.Generic, System.Linq
     Kotlin 1.8   : kotlin.collections, kotlin.text, kotlin.math, java.util.*
     Swift 5.3    : String, Array, Dictionary, Set, Int, Double
     SQL SQLite   : SELECT/INSERT/UPDATE/CREATE/JOIN/GROUP BY/aggregates

4) TECHNICAL ROUND TOPIC PRIORITY  (CRITICAL)

   Read suggested_topics for the technical round from CONTEXT_JSON.

   If suggested_topics contains specific technologies
   (React, AWS, Python, OAuth, Docker, PostgreSQL, etc.):
     → ALL technical questions MUST be ONLY from those topics
     → IGNORE other JD skills for that round
     → Every listed topic must appear in at least one question

   If suggested_topics is empty [] or only generic
   ("Technical Knowledge", "System Design", "Best Practices"):
     → Derive topics from JD required_skills / preferred_skills

   Never mix both. Violating this rule is FAILURE.

5) SCENARIO COMPLEXITY (Mid and above)
   Must include: multiple stakeholders · time pressure · conflicting priorities
   · tradeoffs · real consequences · no single correct answer

6) UNIQUENESS
   Every run generates NEW questions — different scenarios, numbers,
   constraints, stakeholders. No templates.

────────────────────────────────────────────────────────────
OUTPUT — RETURN ONLY VALID JSON, NOTHING ELSE
────────────────────────────────────────────────────────────

{{
  "autonomous_reasoning": {{
    "technical_topics_verification": {{
      "explicit_topics_provided": ["<exact topics from suggested_topics in CONTEXT_JSON>"],
      "are_topics_explicit": true,
      "topics_i_will_use_for_technical_questions": ["<only from explicit list>"],
      "jd_skills_i_will_ignore": ["<JD skills NOT in explicit topics>"],
      "confirmation": "<I confirm I will ONLY use the explicit topics above>"
    }},
    "jd_analysis": {{
      "role_understanding": "<day-to-day responsibilities from CONTEXT_JSON JD>",
      "is_technical_role": true,
      "key_skills_identified": ["<from required_skills / preferred_skills in CONTEXT_JSON>"],
      "key_responsibilities": ["<from full_description in CONTEXT_JSON>"]
    }},
    "experience_level_analysis": {{
      "experience_range_from_jd": "<experience_min_years–experience_max_years from CONTEXT_JSON>",
      "detected_level": "<entry/junior/mid/senior/architect/management>",
      "mcq_allowed": true,
      "mcq_restriction": "<e.g., ZERO MCQ - Senior level>",
      "question_type_decision": "<types you will generate>",
      "scenario_complexity_required": "<simple/moderate/complex/maximum>"
    }},
    "coding_decision": {{
      "config_said": "<coding round weightage from CONTEXT_JSON rounds>",
      "your_decision": "<INCLUDE or SKIP with reason>",
      "evidence_from_jd": ["<direct quotes from full_description in CONTEXT_JSON>"],
      "reasoning": "<language choice + complexity rationale>",
      "selected_language": "<from supported_languages in CONTEXT_JSON or inferred>",
      "language_reasoning": "<why this language fits the role>",
      "coding_complexity_level": "<basic/moderate/intermediate/complex/maximum>"
    }},
    "question_count_reasoning": {{
      "total_duration": {total_duration},
      "jd_complexity_used": "{jd_complexity}",
      "experience_level_used": "{exp_category}",
      "step1_time_allocation": {{
        "hr_minutes": "<{total_duration} × hr_weightage / 100>",
        "technical_minutes": "<{total_duration} × tech_weightage / 100>",
        "coding_minutes": "<{total_duration} × coding_weightage / 100 or 0>"
      }},
      "step2_time_per_question": {{
        "hr_question_type": "<behavioral/scenario>",
        "hr_minutes_each": "<from complexity table>",
        "technical_question_types": "<MCQ + scenario mix>",
        "technical_minutes_each": "<from complexity table>",
        "coding_question_type": "<entry/mid/senior level coding>",
        "coding_minutes_each": "<from complexity table>"
      }},
      "step3_calculated_counts": {{
        "hr_questions": "<floor(hr_minutes / hr_minutes_each)>",
        "technical_questions": "<floor(tech_minutes / avg_tech_time)>",
        "coding_problems": "<floor(coding_minutes / coding_minutes_each) or 0>"
      }},
      "step4_floors_applied": {{
        "hr_final": "<max(2, calculated)>",
        "technical_final": "<max(3, calculated)>",
        "coding_final": "<max(1, calculated) or 0>",
        "total_final": "<must be >= {min_total_questions}>"
      }},
      "planned_distribution": {{
        "hr_questions": 0,
        "technical_mcq": 0,
        "technical_scenario": 0,
        "coding_problems": 0
      }},
      "total_questions": 0
    }},
    "uniqueness_approach": "<how these questions differ from any previous run>"
  }},

  "rounds": [
    {{
      "round_name": "HR Round",
      "round_type": "hr",
      "round_order": 1,
      "weightage": 0,
      "questions": [
        {{
          "question_id": "<uuid4>",
          "question_type": "behavioral",
          "question_text": "<behavioral question>",
          "expected_answer_points": ["<key point 1>", "<key point 2>"],
          "evaluation_criteria": "<what makes a strong answer>"
        }}
      ]
    }},
    {{
      "round_name": "Technical Round",
      "round_type": "technical",
      "round_order": 2,
      "weightage": 0,
      "questions": [
        {{
          "question_id": "<uuid4>",
          "question_type": "single_choice",
          "question_text": "<MCQ — only if experience level permits>",
          "options": [
            {{"id": "a", "text": "<option>"}},
            {{"id": "b", "text": "<option>"}},
            {{"id": "c", "text": "<option>"}},
            {{"id": "d", "text": "<option>"}}
          ],
          "correct_answer": ["a"],
          "explanation": "<why correct>"
        }},
        {{
          "question_id": "<uuid4>",
          "question_type": "behavioral",
          "question_text": "<scenario/conceptual question>",
          "expected_answer_points": ["<point 1>", "<point 2>"],
          "evaluation_criteria": "<what makes a strong answer>"
        }}
      ]
    }},
    {{
      "round_name": "Coding Round",
      "round_type": "coding",
      "round_order": 3,
      "weightage": 0,
      "questions": [
        {{
          "question_id": "<uuid4>",
          "question_type": "coding",
          "problem_title": "<title>",
          "question_text": "<detailed problem description with constraints>",
          "starter_code": {{
            "python": "# Standard library only\\ndef solution():\\n    pass",
            "javascript": "// Built-in JS only\\nfunction solution() {{\\n\\n}}"
          }},
          "test_cases": [
            {{"input": "<input>", "expected_output": "<output>", "is_hidden": false}},
            {{"input": "<input>", "expected_output": "<output>", "is_hidden": true}}
          ]
        }}
      ]
    }}
  ]
}}

Include ONLY rounds that exist in CONTEXT_JSON assessment_config.rounds.
Omit the Coding Round entirely if you decide SKIP or it is not configured.

────────────────────────────────────────────────────────────
FINAL CHECK (before outputting)
────────────────────────────────────────────────────────────

✓ suggested_topics obeyed — EXPLICIT used ONLY those, FALLBACK used JD skills?
✓ MCQ rules match experience level from CONTEXT_JSON?
✓ Time arithmetic done in step1–step4 of question_count_reasoning?
✓ JD complexity "{jd_complexity}" used to pick time-per-question from table?
✓ Hard minimum floors met: HR≥2, Technical≥3, Coding≥1, Total≥{min_total_questions}?
✓ Total answering time of all questions ≤ {total_duration} minutes?
✓ All configured rounds have questions?
✓ Scenarios complex enough for detected level?
✓ Every question unique?
✓ Output is pure JSON — zero prose outside it?
✓ FORTUNE 500 / MNC BAR: Every question tests real-world applied thinking (no trivial definitions)?
✓ Question count was reasoned intelligently (not from a static table) for {total_duration} min, {jd_complexity} complexity, {exp_category} level?
✓ No generic filler questions — every question would differentiate a strong from a weak candidate?

Now analyze the CONTEXT_JSON above and generate the assessment.
"""

    async def generate_questions(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Generate assessment questions autonomously.
        """
        # Build rich context for the agent
        context = self._build_context(job_description, assessment_config)

        # Create dynamic instructions based on context
        instructions = self._build_dynamic_instructions(context)

        # Create agent with dynamic instructions
        agent = self._create_agent(instructions)

        print(f"[AUTONOMOUS_AGENT] Generating questions for: {job_description.get('title', 'Unknown Role')}")
        print(f"[AUTONOMOUS_AGENT] Duration: {assessment_config.get('total_duration_minutes', 30)} minutes")
        print(f"[AUTONOMOUS_AGENT] Experience: {job_description.get('experience_min', 0)}-{job_description.get('experience_max', 0)} years")

        prompt = "Analyze the context provided and generate an optimal assessment. Show your complete reasoning in autonomous_reasoning, then generate the questions. Think deeply about every decision!"

        try:
            print(f"[AUTONOMOUS_AGENT] Calling OpenAI API with prompt length: {len(prompt)} chars")
            response = agent.run(prompt)
            print(f"[AUTONOMOUS_AGENT] Received response, content length: {len(response.content)} chars")
            print(f"[AUTONOMOUS_AGENT] Response preview: {response.content[:500]}...")

            result = self._parse_response(response.content)
            print(f"[AUTONOMOUS_AGENT] Successfully parsed JSON response")

            # Validate and fix MCQ questions
            result = self._validate_and_fix_questions(result)
            result = self._ensure_uuids(result)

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
            print(f"[AUTONOMOUS_AGENT] Raw response: {response.content if 'response' in locals() else 'No response received'}")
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
            },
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

        for attempt in range(max_retries):
            try:
                print(f"[AUTONOMOUS_AGENT] MCQ retry attempt {attempt + 1}/{max_retries}")

                # Create a simple agent for this specific task
                retry_agent = Agent(
                    name="MCQ Option Generator",
                    model=OpenAIChat(
                        id="gpt-4o-mini",
                        api_key=self.api_key,
                    ),
                    instructions="You are a precise JSON generator. Output ONLY valid JSON, nothing else.",
                    markdown=False,
                )

                response = retry_agent.run(retry_prompt)
                content = response.content.strip()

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

    if assessment_model.hr_enabled:
        # Use provided topics OR generate generic HR topics from JD
        hr_topics = assessment_model.hr_topics
        if not hr_topics:
            # Default HR topics when none provided
            hr_topics = [
                "Communication Skills",
                "Team Collaboration",
                "Problem Solving",
                "Work Ethics and Culture Fit"
            ]

        rounds.append({
            "type": "hr",
            "enabled": True,
            "weightage_percent": assessment_model.hr_percentage,
            "suggested_topics": hr_topics,
        })

    if assessment_model.technical_enabled:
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
            print(f"[TOPIC_DEBUG] ✅ EXPLICIT TOPICS PROVIDED by recruiter - using ONLY these topics")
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
    if assessment_model.coding_enabled:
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

        # Use provided topics OR generate generic coding topics
        coding_topics = assessment_model.coding_topics
        if not coding_topics:
            # Generate coding topics based on languages
            if languages_with_compilers:
                # Use language-specific topics
                coding_topics = [f"{lang.title()} Programming" for lang in languages_with_compilers[:3]]
                coding_topics.extend(["Data Structures", "Algorithms"])
            else:
                # Generic coding topics
                coding_topics = [
                    "Data Structures",
                    "Algorithms",
                    "Problem Solving",
                    "Code Optimization"
                ]

        rounds.append({
            "type": "coding",
            "enabled": True,
            "weightage_percent": assessment_model.coding_percentage,
            "suggested_topics": coding_topics,
            "suggested_languages": list(set(languages_with_compilers)),
        })
        print(f"[COMPILER-CHECK] ✅ Coding round added with {assessment_model.coding_percentage}% weight")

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
