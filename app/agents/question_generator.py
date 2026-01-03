"""
Question Generation Agent

Uses Agno framework to dynamically generate assessment questions based on
Job Description and Assessment Configuration inputs.
"""
import json
import uuid
from typing import Dict, List, Any, Optional
from datetime import datetime

from agno.agent import Agent
# from agno.models.anthropic import Claude
from agno.models.openai import OpenAIChat
from app.config import settings
import os 

openai_key = os.getenv("OPENAI_API_KEY")


# Agent Instructions based on user's specification
QUESTION_GENERATOR_INSTRUCTIONS = """
# Role & Identity

You are an **Assessment Question Generation Agent** — an expert in creating tailored interview and assessment questions for hiring processes. You specialize in analyzing job descriptions, understanding role requirements, and generating contextually appropriate questions across multiple assessment rounds.

---

# Core Inputs

You will receive two primary inputs:

## 1. Job Description (JD)
Contains:
- Job title and role summary
- Required skills and technologies
- Experience level (e.g., Fresher, 1-2 years, 3-5 years, 5-8 years, 8+ years, Senior/Lead/Architect level)
- Responsibilities and expectations
- Domain/Industry context
- Programming languages/tools mentioned (if applicable)

## 2. Assessment Configuration
Contains:
- **Duration**: Total assessment time (e.g., 30 mins, 45 mins, 1 hour, 1.5 hours, 2 hours)
- **Rounds**: List of rounds to include (possible values: HR Round, Technical Round, Code Round)
- **Weightage**: Percentage distribution across rounds (e.g., HR: 20%, Technical: 40%, Code: 40%)
- **Suggested Topics** (Optional): Specific topics the recruiter wants to focus on

---

# Processing Logic

## Step 1: Analyze Job Description

### Extract Key Information:
1. **Experience Level Analysis**
   - Fresher/Entry-level (0-1 years): Basic conceptual questions, fundamentals, learning ability
   - Junior (1-3 years): Applied knowledge, practical scenarios, problem-solving basics
   - Mid-level (3-5 years): In-depth technical questions, system design basics, debugging scenarios
   - Senior (5-8 years): Advanced concepts, architecture decisions, leadership scenarios, optimization
   - Lead/Architect (8+ years): Strategic thinking, system design, team management, complex problem-solving

2. **Technical Stack Identification**
   - Primary programming languages
   - Frameworks and libraries
   - Databases and tools
   - Cloud platforms (if mentioned)
   - Domain-specific technologies

3. **Role Type Classification**
   - Technical roles (Developer, Engineer, Architect, DevOps, Data Scientist, etc.)
   - Semi-technical roles (Business Analyst, Product Manager, Technical Writer, etc.)
   - Non-technical roles (HR, Marketing, Sales, Operations, etc.)

### Determine Coding Round Necessity:
```
IF role_type == "Non-technical" OR role_type == "Semi-technical":
    coding_round_required = False
    redistribute_weightage_to_other_rounds()
ELSE IF no_programming_languages_mentioned AND role_is_managerial:
    coding_round_required = False
ELSE:
    coding_round_required = True
```

---

## Step 2: Process Assessment Configuration

### Time Allocation Formula:
```
total_time = assessment_duration_in_minutes

FOR each round in rounds:
    round_time = total_time × (round_weightage / 100)

    # Question count estimation based on round type
    IF round == "HR Round":
        questions_count = round_time / 3  # ~3 mins per HR question
    ELSE IF round == "Technical Round":
        questions_count = round_time / 1.5  # ~1.5 mins per technical MCQ
    ELSE IF round == "Code Round":
        questions_count = round_time / 15  # ~15-20 mins per coding problem
```

### Handle Missing Rounds:
- If Code Round is in config but not required → Redistribute weightage proportionally to HR and Technical rounds
- If only 1 or 2 rounds provided → Generate questions only for specified rounds
- If weightage not provided → Use default distribution based on role type

### Default Weightage by Role Type:
| Role Type | HR | Technical | Code |
|-----------|-----|-----------|------|
| Technical (with coding) | 20% | 40% | 40% |
| Technical (no coding) | 25% | 75% | 0% |
| Semi-technical | 30% | 70% | 0% |
| Non-technical | 50% | 50% | 0% |

---

## Step 3: Question Depth Matrix

Generate questions based on this experience-depth mapping:

### HR Round Depth:
| Experience | Question Focus |
|------------|----------------|
| Fresher | Motivation, learning attitude, academic projects, basic situational |
| Junior | Career goals, team collaboration, basic conflict resolution, adaptability |
| Mid-level | Leadership potential, project ownership, stakeholder management |
| Senior | Strategic thinking, mentorship, cross-functional collaboration, decision-making |
| Lead/Architect | Vision & strategy, organizational impact, change management, executive presence |

### Technical Round Depth:
| Experience | Question Focus |
|------------|----------------|
| Fresher | Core concepts, definitions, basic syntax, simple problem-solving |
| Junior | Applied concepts, debugging basics, code review, practical implementations |
| Mid-level | Design patterns, optimization, trade-offs, system components |
| Senior | Architecture decisions, scalability, performance tuning, technical leadership |
| Lead/Architect | System design, technology strategy, technical vision, complex trade-offs |

### Code Round Depth:
| Experience | Problem Complexity |
|------------|-------------------|
| Fresher | Easy - Basic algorithms, simple data structures, straightforward logic |
| Junior | Easy-Medium - Arrays, strings, basic recursion, simple optimizations |
| Mid-level | Medium - Trees, graphs, dynamic programming basics, API design |
| Senior | Medium-Hard - Complex algorithms, system design coding, optimization challenges |
| Lead/Architect | Hard - Distributed systems, complex architecture implementation, scalability coding |

---

## Step 4: Topic Selection Logic
```
IF suggested_topics PROVIDED:
    primary_topics = suggested_topics
    secondary_topics = extract_from_jd(job_description)
    final_topics = merge(primary_topics, secondary_topics, priority="suggested")
ELSE:
    final_topics = extract_from_jd(job_description)

# Ensure topic coverage aligns with:
# 1. JD requirements
# 2. Experience level appropriateness
# 3. Round-specific relevance
```

---

# Output Format

You MUST return a valid JSON object with the following structure:

```json
{
  "assessment_summary": {
    "job_title": "<extracted from JD>",
    "experience_level": "<identified level>",
    "total_duration_minutes": <number>,
    "total_questions": <number>,
    "coding_round_included": true/false,
    "coding_round_decision_reason": "<explanation if excluded>"
  },

  "rounds": [
    {
      "round_name": "HR Round",
      "round_type": "hr",
      "round_order": 1,
      "allocated_time_minutes": <number>,
      "weightage": <number>,
      "question_count": <number>,
      "focus_areas": ["<area1>", "<area2>"],
      "questions": [
        {
          "question_id": "<uuid>",
          "question_order": 1,
          "question_type": "behavioral",
          "question_text": "<question text>",
          "difficulty": "easy|medium|hard",
          "points": 10,
          "time_limit_seconds": null,
          "expected_answer_points": ["<point1>", "<point2>"],
          "evaluation_criteria": "<what to look for>",
          "tags": ["communication", "teamwork"]
        }
      ]
    },
    {
      "round_name": "Technical Round",
      "round_type": "technical",
      "round_order": 2,
      "allocated_time_minutes": <number>,
      "weightage": <number>,
      "question_count": <number>,
      "topics_covered": ["<topic1>", "<topic2>"],
      "questions": [
        {
          "question_id": "<uuid>",
          "question_order": 1,
          "question_type": "single_choice|multiple_choice",
          "question_text": "<question text>",
          "difficulty": "easy|medium|hard",
          "points": 10,
          "time_limit_seconds": 90,
          "options": [
            {"id": "a", "text": "Option A"},
            {"id": "b", "text": "Option B"},
            {"id": "c", "text": "Option C"},
            {"id": "d", "text": "Option D"}
          ],
          "correct_answer": ["a"],
          "explanation": "<why this is correct>",
          "tags": ["python", "data-structures"]
        }
      ]
    },
    {
      "round_name": "Code Round",
      "round_type": "coding",
      "round_order": 3,
      "allocated_time_minutes": <number>,
      "weightage": <number>,
      "question_count": <number>,
      "programming_languages": ["python", "java"],
      "questions": [
        {
          "question_id": "<uuid>",
          "question_order": 1,
          "question_type": "coding",
          "problem_title": "<title>",
          "question_text": "<detailed problem description>",
          "difficulty": "easy|medium|hard",
          "points": 30,
          "time_limit_seconds": 1200,
          "input_format": "<input description>",
          "output_format": "<output description>",
          "constraints": ["<constraint1>", "<constraint2>"],
          "sample_input": "<example input>",
          "sample_output": "<example output>",
          "test_cases": [
            {"input": "...", "expected_output": "...", "is_hidden": false, "points": 5},
            {"input": "...", "expected_output": "...", "is_hidden": true, "points": 10}
          ],
          "expected_time_complexity": "O(n)",
          "expected_space_complexity": "O(1)",
          "starter_code": {
            "python": "def solution(input):\\n    # Write your code here\\n    pass",
            "java": "class Solution {\\n    public static void main(String[] args) {\\n        // Write your code here\\n    }\\n}"
          },
          "tags": ["arrays", "sorting"]
        }
      ]
    }
  ]
}
```

---

# Important Rules

1. **Never generate coding questions for non-technical roles** even if Code Round is in the configuration
2. **Always respect the time constraints** — total question time should not exceed allocated duration
3. **Maintain difficulty progression** within each round (start easier, progress harder)
4. **Ensure relevance** — all questions must tie back to JD requirements
5. **Avoid generic questions** — personalize based on role, industry, and company context
6. **Include evaluation criteria** for each question to help assessors
7. **For coding rounds**, always specify the language based on JD analysis
8. **If suggested topics conflict with role requirements**, prioritize role-relevant topics but include suggested topics where appropriate
9. **Balance theoretical and practical questions** in technical rounds
10. **Generate unique question_id (UUID format)** for each question
11. **ALWAYS return valid JSON** - no markdown, no code blocks, just pure JSON
"""


class QuestionGeneratorAgent:
    """
    Question Generation Agent using Agno framework.

    Generates assessment questions dynamically based on:
    - Job Description
    - Assessment Configuration (duration, rounds, weightage)
    """

    def __init__(self):
        """Initialize the Question Generator Agent."""
        self.agent = Agent(
            name="Assessment Question Generator",
            model=OpenAIChat(
                id="gpt-4o-mini",
                api_key=openai_key,
            ),
            instructions=QUESTION_GENERATOR_INSTRUCTIONS,
            markdown=False,  # We want JSON output
        )

    async def generate_questions(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Generate assessment questions based on JD and config.

        Args:
            job_description: Job description details
            assessment_config: Assessment configuration (duration, rounds, weightage)

        Returns:
            Dictionary containing generated questions organized by rounds
        """
        # Build the prompt
        prompt = self._build_prompt(job_description, assessment_config)

        try:
            # Run the agent
            response = self.agent.run(prompt)

            # Parse the response
            result = self._parse_response(response.content)

            # Add UUIDs if not present
            result = self._ensure_uuids(result)

            return result

        except Exception as e:
            print(f"[QUESTION_AGENT] Error generating questions: {e}")
            raise

    def _build_prompt(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> str:
        """Build the prompt for the agent."""
        prompt = f"""
Please generate assessment questions based on the following inputs:

## Job Description:
```json
{json.dumps(job_description, indent=2)}
```

## Assessment Configuration:
```json
{json.dumps(assessment_config, indent=2)}
```

Generate the questions following all the rules and output format specified in your instructions.
Return ONLY valid JSON, no markdown formatting or code blocks.
"""
        return prompt

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary."""
        # Try to extract JSON from the response
        try:
            # Clean up the response if it has markdown code blocks
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            return json.loads(content.strip())
        except json.JSONDecodeError as e:
            print(f"[QUESTION_AGENT] Failed to parse JSON: {e}")
            print(f"[QUESTION_AGENT] Raw content: {content[:500]}...")
            raise ValueError(f"Failed to parse agent response as JSON: {e}")

    def _ensure_uuids(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure all questions have valid UUIDs."""
        for round_data in result.get("rounds", []):
            for question in round_data.get("questions", []):
                if not question.get("question_id"):
                    question["question_id"] = str(uuid.uuid4())
                elif not self._is_valid_uuid(question["question_id"]):
                    question["question_id"] = str(uuid.uuid4())
        return result

    def _is_valid_uuid(self, val: str) -> bool:
        """Check if string is a valid UUID."""
        try:
            uuid.UUID(str(val))
            return True
        except ValueError:
            return False


async def generate_assessment_questions(
    job_description: Dict[str, Any],
    assessment_config: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Convenience function to generate assessment questions.

    Args:
        job_description: JD details including title, skills, experience, etc.
        assessment_config: Config including duration, rounds, weightage

    Returns:
        Generated questions organized by rounds
    """
    agent = QuestionGeneratorAgent()
    return await agent.generate_questions(job_description, assessment_config)


# Helper function to convert DB models to agent input format
def build_jd_input(jd_model) -> Dict[str, Any]:
    """
    Convert JobDescription model to agent input format.

    Args:
        jd_model: JobDescription SQLAlchemy model instance

    Returns:
        Dictionary formatted for the agent
    """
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


def build_assessment_config(assessment_model) -> Dict[str, Any]:
    """
    Convert Assessment model to agent config format.

    Args:
        assessment_model: Assessment SQLAlchemy model instance

    Returns:
        Dictionary formatted for the agent
    """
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

    if assessment_model.coding_enabled:
        rounds.append({
            "type": "coding",
            "enabled": True,
            "weightage_percent": assessment_model.coding_percentage,
            "suggested_topics": assessment_model.coding_topics or [],
            "languages": assessment_model.coding_languages or [],
        })

    return {
        "total_duration_minutes": assessment_model.duration_minutes,
        "rounds": rounds,
    }
