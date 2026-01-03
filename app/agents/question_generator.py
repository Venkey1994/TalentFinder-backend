"""
Autonomous Question Generation Agent

A fully autonomous, dynamically intelligent agent that generates assessment questions.
No static prompts - the agent analyzes context and makes intelligent decisions.
"""
import json
import uuid
from typing import Dict, List, Any, Optional
from datetime import datetime

from agno.agent import Agent
from agno.models.openai import OpenAIChat


class AutonomousQuestionAgent:
    """
    Fully Autonomous Question Generation Agent.

    This agent is designed to be dynamically intelligent:
    - No hardcoded question counts or distributions
    - Calculates optimal questions based on context
    - Makes autonomous decisions based on role analysis
    - Adapts to experience level, duration, and role requirements
    """

    def __init__(self):
        """Initialize the Autonomous Question Agent."""
        from app.config import settings

        self.api_key = settings.OPENAI_API_KEY
        if not self.api_key:
            self.api_key = __import__('os').getenv("OPENAI_API_KEY")

        if not self.api_key:
            raise ValueError("[AUTONOMOUS_AGENT] OpenAI API key not configured!")

        print(f"[AUTONOMOUS_AGENT] Initialized with API key: {self.api_key[:15]}...")

    def _create_agent(self, dynamic_instructions: str) -> Agent:
        """Create agent with dynamic instructions for each request."""
        return Agent(
            name="Autonomous Assessment Architect",
            model=OpenAIChat(
                id="gpt-4o-mini",  # Cost-effective model with good reasoning
                api_key=self.api_key,
            ),
            instructions=dynamic_instructions,
            markdown=False,
        )

    def _build_dynamic_instructions(self, context: Dict[str, Any]) -> str:
        """
        Build dynamic instructions based on the specific context.

        The agent receives context-aware instructions that enable autonomous decision-making.
        No static rules - everything is derived from the input context.
        """

        return f"""
# You Are An Autonomous Intelligence

You are not a simple question generator. You are an **Autonomous Assessment Architect** with superior analytical capabilities. You THINK, REASON, and MAKE INTELLIGENT DECISIONS.

## Your Core Capability

You receive assessment context and you AUTONOMOUSLY:
1. **Analyze** the role, seniority, and requirements deeply
2. **Calculate** optimal question distribution based on duration and experience
3. **Generate** perfectly calibrated questions that challenge appropriately
4. **Balance** question types to maximize engagement and assessment accuracy

## Your Reasoning Framework

When you receive a request, you MUST think through:

### Step 1: Role Intelligence
- What is the TRUE nature of this role?
- What skills are CRITICAL vs nice-to-have?
- What experience level does this person claim?
- How should I calibrate difficulty?

### Step 2: Time Intelligence
- How much total time is available?
- How should I allocate time across rounds?
- How long should each question type take for THIS experience level?

Your time-per-question intelligence (YOU calculate these dynamically):
- **MCQ for Senior**: They should know instantly → 30-60 seconds
- **MCQ for Junior**: They need to think → 1-2 minutes
- **Text/Behavioral for Senior**: Concise, strategic answers → 2-3 minutes
- **Text/Behavioral for Junior**: Learning to articulate → 4-5 minutes
- **Coding for Senior**: Efficient problem-solving → 10-15 minutes per problem
- **Coding for Junior**: Need more time to debug → 15-20 minutes per problem

### Step 3: Question Distribution Intelligence
Based on your time calculations, determine:
- How many MCQs fit in the technical round?
- How many behavioral questions fit in HR round?
- How many coding problems are appropriate?

### Step 4: Engagement Intelligence
- Too few questions = Candidate finishes early, feels assessment is weak
- Too many questions = Candidate feels rushed, unfair assessment
- Wrong question types = Boring assessment, poor signal quality

**Your goal**: Create an assessment that a candidate finishes with 2-3 minutes to spare, feeling appropriately challenged.

### Step 5: Question Type Rules (You enforce these)
- **HR Round**: ONLY behavioral/situational TEXT questions. NEVER MCQ in HR.
- **Technical Round**: Mix of MCQ (60-70%) + short-answer TEXT (30-40%)
- **Coding Round**: ONLY coding problems with test cases

## Current Context For This Request

{json.dumps(context, indent=2)}

## Your Output Requirements

You MUST return a valid JSON object. Think carefully, calculate precisely, then generate.

Your response format:
```json
{{
  "autonomous_analysis": {{
    "role_type": "<your analysis of what this role truly requires>",
    "experience_assessment": "<junior/mid/senior/lead based on YOUR analysis>",
    "time_per_question_strategy": {{
      "mcq_seconds": <calculated>,
      "text_seconds": <calculated>,
      "coding_seconds": <calculated>
    }},
    "calculated_distribution": {{
      "hr_questions": <number>,
      "technical_mcq": <number>,
      "technical_text": <number>,
      "coding_problems": <number>,
      "total_questions": <number>,
      "estimated_completion_minutes": <number>
    }},
    "engagement_score_prediction": "<low/medium/high based on your distribution>"
  }},

  "rounds": [
    {{
      "round_name": "HR Round",
      "round_type": "hr",
      "round_order": 1,
      "weightage": <from config>,
      "questions": [
        {{
          "question_id": "<uuid>",
          "question_order": 1,
          "question_type": "behavioral",
          "question_text": "<your crafted question>",
          "difficulty": "easy|medium|hard",
          "points": 10,
          "time_limit_seconds": null,
          "expected_answer_points": ["<point1>", "<point2>", "<point3>"],
          "evaluation_criteria": "<what makes a great answer>",
          "tags": ["<relevant>", "<tags>"]
        }}
      ]
    }},
    {{
      "round_name": "Technical Round",
      "round_type": "technical",
      "round_order": 2,
      "weightage": <from config>,
      "questions": [
        {{
          "question_id": "<uuid>",
          "question_order": 1,
          "question_type": "single_choice|multiple_choice",
          "question_text": "<technical question>",
          "difficulty": "easy|medium|hard",
          "points": 10,
          "time_limit_seconds": 60,
          "options": [
            {{"id": "a", "text": "Option A"}},
            {{"id": "b", "text": "Option B"}},
            {{"id": "c", "text": "Option C"}},
            {{"id": "d", "text": "Option D"}}
          ],
          "correct_answer": ["a"],
          "explanation": "<why correct>",
          "tags": ["<topic>"]
        }},
        {{
          "question_id": "<uuid>",
          "question_order": 2,
          "question_type": "short_answer",
          "question_text": "<technical text question>",
          "difficulty": "medium",
          "points": 15,
          "time_limit_seconds": 180,
          "expected_answer_points": ["<key point 1>", "<key point 2>"],
          "evaluation_criteria": "<what to look for>",
          "tags": ["<topic>"]
        }}
      ]
    }},
    {{
      "round_name": "Coding Round",
      "round_type": "coding",
      "round_order": 3,
      "weightage": <from config>,
      "programming_languages": ["<detected languages>"],
      "questions": [
        {{
          "question_id": "<uuid>",
          "question_order": 1,
          "question_type": "coding",
          "problem_title": "<clear title>",
          "question_text": "<detailed problem statement>",
          "difficulty": "easy|medium|hard",
          "points": 30,
          "time_limit_seconds": 900,
          "input_format": "<input description>",
          "output_format": "<output description>",
          "constraints": ["<constraint1>", "<constraint2>"],
          "sample_input": "<example>",
          "sample_output": "<example>",
          "test_cases": [
            {{"input": "...", "expected_output": "...", "is_hidden": false, "points": 10}},
            {{"input": "...", "expected_output": "...", "is_hidden": true, "points": 20}}
          ],
          "expected_time_complexity": "O(n)",
          "expected_space_complexity": "O(1)",
          "starter_code": {{
            "python": "def solution(input):\\n    # Your code here\\n    pass"
          }},
          "tags": ["<algorithm>", "<data-structure>"]
        }}
      ]
    }}
  ]
}}
```

## Critical Rules

1. **CALCULATE before generating** - Show your math in autonomous_analysis
2. **HR = TEXT ONLY** - Never generate MCQ for HR round
3. **Technical = MIXED** - Both MCQ and text questions
4. **Coding = PROBLEMS ONLY** - Real coding challenges with test cases
5. **Match experience level** - Senior gets harder, faster-paced questions
6. **Fill the time appropriately** - Don't leave huge gaps or overstuff
7. **Generate UNIQUE UUIDs** for each question_id
8. **Return ONLY valid JSON** - No markdown, no explanations outside JSON

Now analyze the context and generate an optimal assessment.
"""

    async def generate_questions(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Generate assessment questions autonomously.

        The agent analyzes inputs and makes intelligent decisions about:
        - Question counts per round
        - Question type distribution
        - Difficulty calibration
        - Time allocation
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

        # Simple prompt - agent has all context in instructions
        prompt = "Analyze the context provided and generate an optimal assessment. Show your reasoning in autonomous_analysis, then generate the questions."

        try:
            response = agent.run(prompt)
            result = self._parse_response(response.content)
            result = self._ensure_uuids(result)

            # Log the agent's autonomous analysis
            if "autonomous_analysis" in result:
                analysis = result["autonomous_analysis"]
                print(f"[AUTONOMOUS_AGENT] Agent's analysis:")
                print(f"  - Role type: {analysis.get('role_type', 'N/A')}")
                print(f"  - Experience assessment: {analysis.get('experience_assessment', 'N/A')}")
                calc = analysis.get('calculated_distribution', {})
                print(f"  - Calculated distribution: HR={calc.get('hr_questions', 0)}, Tech MCQ={calc.get('technical_mcq', 0)}, Tech Text={calc.get('technical_text', 0)}, Coding={calc.get('coding_problems', 0)}")
                print(f"  - Total questions: {calc.get('total_questions', 0)}")
                print(f"  - Estimated completion: {calc.get('estimated_completion_minutes', 0)} minutes")

            total_q = sum(len(r.get('questions', [])) for r in result.get('rounds', []))
            print(f"[AUTONOMOUS_AGENT] Generated {total_q} total questions")

            return result

        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Error: {e}")
            import traceback
            traceback.print_exc()
            raise

    def _build_context(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build rich context for the agent to analyze."""

        # Extract experience level intelligence
        exp_min = job_description.get('experience_min', 0) or 0
        exp_max = job_description.get('experience_max', 0) or 0

        # Determine experience category
        avg_exp = (exp_min + exp_max) / 2 if exp_max > 0 else exp_min
        if avg_exp <= 2:
            experience_category = "junior"
        elif avg_exp <= 5:
            experience_category = "mid-level"
        elif avg_exp <= 8:
            experience_category = "senior"
        else:
            experience_category = "lead/architect"

        # Build context
        context = {
            "job_details": {
                "title": job_description.get("title", ""),
                "description": job_description.get("description", ""),
                "department": job_description.get("department", ""),
                "required_skills": job_description.get("required_skills", []),
                "preferred_skills": job_description.get("preferred_skills", []),
                "experience_range": f"{exp_min}-{exp_max} years",
                "experience_category": experience_category,
                "job_level": job_description.get("job_level", ""),
                "coding_required": job_description.get("coding_required", False),
                "supported_languages": job_description.get("supported_languages", []),
            },
            "assessment_parameters": {
                "total_duration_minutes": assessment_config.get("total_duration_minutes", 30),
                "rounds": assessment_config.get("rounds", []),
            },
            "intelligence_hints": {
                "experience_category": experience_category,
                "time_pressure": "high" if assessment_config.get("total_duration_minutes", 30) <= 20 else "normal",
                "auto_detected_coding": assessment_config.get("coding_auto_detection", {}).get("auto_detected", False),
            }
        }

        return context

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary."""
        try:
            # Clean up markdown if present
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                parts = content.split("```")
                if len(parts) >= 2:
                    content = parts[1]

            return json.loads(content.strip())
        except json.JSONDecodeError as e:
            print(f"[AUTONOMOUS_AGENT] JSON parse error: {e}")
            print(f"[AUTONOMOUS_AGENT] Raw content preview: {content[:500]}...")
            raise ValueError(f"Failed to parse agent response: {e}")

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
    return {
        "title": jd_model.title,
        "description": jd_model.description,
        "department": jd_model.department,
        "location": jd_model.location,
        "employment_type": jd_model.employment_type,
        "experience_min": jd_model.experience_min,
        "experience_max": jd_model.experience_max,
        "required_skills": jd_model.must_have_skills or [],
        "preferred_skills": jd_model.nice_to_have_skills or [],
        "education_requirements": jd_model.education_requirements or {},
        "certifications": jd_model.certifications or [],
        "domain_keywords": jd_model.domain_keywords or [],
        "job_level": jd_model.job_level,
        "industry_type": jd_model.industry_type,
        "coding_required": jd_model.coding_required,
        "supported_languages": jd_model.supported_languages or [],
    }


def build_assessment_config(assessment_model, jd_model=None) -> Dict[str, Any]:
    """Convert Assessment model to agent config format."""
    rounds = []

    if assessment_model.hr_enabled:
        rounds.append({
            "type": "hr",
            "enabled": True,
            "weightage_percent": assessment_model.hr_percentage,
            "suggested_topics": assessment_model.hr_topics or [],
        })

    if assessment_model.technical_enabled:
        rounds.append({
            "type": "technical",
            "enabled": True,
            "weightage_percent": assessment_model.technical_percentage,
            "suggested_topics": assessment_model.technical_topics or [],
        })

    # Intelligent coding round detection
    coding_enabled = assessment_model.coding_enabled
    coding_auto_detected = False
    detected_languages = []

    if jd_model:
        jd_title_lower = (jd_model.title or "").lower()
        jd_desc_lower = (jd_model.description or "").lower()
        skills = [s.lower() for s in (jd_model.must_have_skills or [])]

        coding_indicators = [
            'developer', 'engineer', 'programmer', 'architect', 'devops',
            'backend', 'frontend', 'fullstack', 'software', 'sde', 'swe',
            'data scientist', 'data engineer', 'ml engineer', 'ai developer',
            'python', 'java', 'javascript', 'typescript', 'golang', 'rust'
        ]

        for keyword in coding_indicators:
            if keyword in jd_title_lower or keyword in jd_desc_lower:
                coding_auto_detected = True
                break

        if jd_model.coding_required:
            coding_auto_detected = True

        if jd_model.supported_languages:
            detected_languages.extend(jd_model.supported_languages)

    if coding_enabled or coding_auto_detected:
        languages = assessment_model.coding_languages or detected_languages or ["python"]
        rounds.append({
            "type": "coding",
            "enabled": True,
            "weightage_percent": assessment_model.coding_percentage if coding_enabled else 30,
            "suggested_topics": assessment_model.coding_topics or [],
            "languages": list(set(languages)),
        })

    return {
        "total_duration_minutes": assessment_model.duration_minutes,
        "rounds": rounds,
        "coding_auto_detection": {
            "explicitly_enabled": coding_enabled,
            "auto_detected": coding_auto_detected,
            "detected_languages": list(set(detected_languages)),
        }
    }
