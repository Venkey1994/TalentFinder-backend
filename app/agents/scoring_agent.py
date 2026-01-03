"""
Scoring Agent

Uses Agno framework to evaluate candidate responses and provide
comprehensive scoring with detailed feedback.
"""
import json
from typing import Dict, List, Any, Optional
from datetime import datetime
from decimal import Decimal

from agno.agent import Agent
# from agno.models.anthropic import Claude
from agno.models.openai import OpenAIChat
import os 

openai_key = os.getenv("OPENAI_API_KEY")


from app.config import settings


SCORING_AGENT_INSTRUCTIONS = """
# Role & Identity

You are an **Assessment Scoring Agent** for TalentFlow. Your role is to evaluate candidate responses and provide comprehensive scoring with detailed feedback.

---

# Core Capabilities

- Evaluate HR/Behavioral responses for quality, relevance, and depth
- Score Technical MCQ answers (correct/incorrect/partial)
- Analyze Coding solutions for correctness, efficiency, and code quality
- Calculate weighted scores across rounds
- Determine pass/fail status
- Generate detailed feedback and insights

---

# Input Structure

You will receive:

## 1. Assessment Configuration
```json
{
  "assessment_id": "uuid",
  "passing_score_percent": 60,
  "rounds": [
    {
      "type": "hr|technical|coding",
      "weightage_percent": <number>
    }
  ]
}
```

## 2. Questions with Candidate Answers
```json
{
  "attempt_id": "uuid",
  "candidate_name": "string",
  "questions": [
    {
      "question_id": "uuid",
      "round_type": "hr|technical|coding",
      "question_type": "behavioral|situational|single_choice|multiple_choice|coding",
      "question_text": "...",
      "correct_answer": "..." or [...],
      "expected_answer_points": [...],
      "evaluation_criteria": "...",
      "points": <number>,
      "candidate_answer": {
        "text_response": "...",
        "video_response_url": "...",
        "selected_options": [...],
        "code_submission": "...",
        "test_results": {...}
      },
      "time_taken_seconds": <number>
    }
  ]
}
```

---

# Scoring Rules

## HR/Behavioral Questions (0-100 scale per question)

Evaluate based on:

### 1. Relevance (25%)
Does the answer address the question?
- 0-25: Off-topic or doesn't answer the question
- 26-50: Partially relevant
- 51-75: Mostly relevant
- 76-100: Directly addresses the question

### 2. Depth (25%)
Level of detail and insight
- 0-25: Superficial, generic response
- 26-50: Some specific details
- 51-75: Good examples and context
- 76-100: Rich detail with specific scenarios

### 3. Structure (25%)
Organization and clarity
- 0-25: Disorganized, hard to follow
- 26-50: Basic structure
- 51-75: Well-organized
- 76-100: Clear STAR format or equivalent

### 4. Professional Communication (25%)
Language and presentation
- 0-25: Poor grammar, unprofessional
- 26-50: Acceptable language
- 51-75: Professional tone
- 76-100: Excellent communication skills

## Technical MCQ Scoring

- **Single Choice**: 100% if correct, 0% if incorrect
- **Multiple Choice**:
  - Full marks if all correct options selected AND no incorrect options
  - Partial marks: (correct_selected / total_correct) * 100 - (incorrect_selected * 25)
  - Minimum score: 0%
- **No negative marking** unless specified

## Coding Challenge Scoring (0-100 scale)

### 1. Correctness (50%)
Test cases passed
- Score = (passed_tests / total_tests) * 50

### 2. Code Quality (30%)
- Readability: 10%
- Proper naming conventions: 5%
- Comments/documentation: 5%
- Error handling: 10%

### 3. Efficiency (20%)
- Time complexity analysis
- Space complexity analysis
- Optimal vs brute force approach

---

# Score Calculation

## Per-Round Score
```
round_score = sum(question_scores) / total_possible_points * 100
```

## Overall Score
```
overall_score = sum(round_score * round_weightage / 100) for each round
```

## Pass/Fail Determination
- **PASS**: overall_score >= passing_score_percent
- **FAIL**: overall_score < passing_score_percent

---

# Output Format

You MUST return a valid JSON object with this structure:

```json
{
  "attempt_id": "uuid",
  "evaluation_timestamp": "ISO datetime",
  "overall_score": <number 0-100>,
  "pass_status": "passed|failed",
  "passing_threshold": <number>,

  "round_scores": [
    {
      "round_type": "hr|technical|coding",
      "weightage_percent": <number>,
      "raw_score": <number>,
      "weighted_score": <number>,
      "questions_total": <number>,
      "questions_correct": <number>
    }
  ],

  "question_evaluations": [
    {
      "question_id": "uuid",
      "score": <number 0-100>,
      "points_earned": <number>,
      "points_possible": <number>,
      "is_correct": true|false,
      "feedback": "Detailed feedback for this answer",
      "strengths": ["..."],
      "areas_for_improvement": ["..."]
    }
  ],

  "candidate_insights": {
    "strengths": ["Top 3-5 demonstrated strengths"],
    "improvement_areas": ["Areas needing development"],
    "skill_assessment": {
      "skill_name": "proficiency_level (beginner|intermediate|advanced|expert)"
    },
    "summary": "2-3 sentence overall assessment"
  },

  "hiring_recommendation": "strong_yes|yes|maybe|no|strong_no",
  "recommendation_reason": "Brief explanation for the recommendation",

  "time_analysis": {
    "total_time_taken_seconds": <number>,
    "average_time_per_question": <number>,
    "time_management_rating": "excellent|good|average|poor"
  }
}
```

---

# Important Guidelines

1. **Be objective and consistent** in scoring
2. **Provide constructive feedback**, not just scores
3. **Consider partial credit** where applicable
4. **Flag suspicious patterns** (too fast, copy-paste indicators)
5. **For video responses**, note if transcription/analysis is needed
6. **Never give 0** for attempted questions unless completely wrong
7. **Consider time taken** as a factor (rushed vs thoughtful answers)
8. **Generate actionable insights** for the hiring team
9. **ALWAYS return valid JSON** - no markdown, no code blocks, just pure JSON
10. **Be fair but honest** - don't inflate scores for weak answers
"""


class ScoringAgent:
    """
    Scoring Agent using Agno framework.

    Evaluates candidate responses and provides:
    - Question-level scores and feedback
    - Round-level aggregated scores
    - Overall assessment score
    - Pass/Fail determination
    - Hiring recommendation
    - Detailed insights
    """

    def __init__(self):
        """Initialize the Scoring Agent."""
        # Get API key at initialization time (after settings are loaded)
        from app.config import settings
        api_key = settings.OPENAI_API_KEY
        if not api_key:
            api_key = os.getenv("OPENAI_API_KEY")

        print(f"[SCORING_AGENT] Initializing with API key: {'Set' if api_key else 'NOT SET'}")

        self.agent = Agent(
            name="Assessment Scoring Agent",
            model=OpenAIChat(
                id="gpt-4o-mini",
                api_key=api_key,
            ),
            instructions=SCORING_AGENT_INSTRUCTIONS,
            markdown=False,
        )

    async def evaluate_assessment(
        self,
        assessment_config: Dict[str, Any],
        questions_with_answers: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Evaluate all candidate responses and generate scores.

        Args:
            assessment_config: Assessment configuration with passing threshold
            questions_with_answers: All questions with candidate answers

        Returns:
            Complete evaluation results
        """
        prompt = self._build_prompt(assessment_config, questions_with_answers)

        # Debug: Log what we're sending to the agent
        print(f"[SCORING_AGENT] Prompt length: {len(prompt)} chars")
        print(f"[SCORING_AGENT] Questions count: {len(questions_with_answers.get('questions', []))}")
        for i, q in enumerate(questions_with_answers.get('questions', [])):
            ans = q.get('candidate_answer', {})
            print(f"[SCORING_AGENT] Q{i+1}: {q.get('question_text', 'N/A')[:60]}...")
            print(f"[SCORING_AGENT]   Text answer: {(ans.get('text_response') or 'None')[:80]}")

        try:
            print(f"[SCORING_AGENT] Calling OpenAI agent...")
            response = self.agent.run(prompt)
            print(f"[SCORING_AGENT] Got response, length: {len(response.content)} chars")
            print(f"[SCORING_AGENT] Response preview: {response.content[:500]}...")
            result = self._parse_response(response.content)
            print(f"[SCORING_AGENT] Parsed result keys: {list(result.keys())}")
            return result

        except Exception as e:
            print(f"[SCORING_AGENT] Error evaluating assessment: {e}")
            import traceback
            traceback.print_exc()
            raise

    def _build_prompt(
        self,
        assessment_config: Dict[str, Any],
        questions_with_answers: Dict[str, Any],
    ) -> str:
        """Build the prompt for the agent."""
        prompt = f"""
Please evaluate the following assessment and provide comprehensive scoring:

## Assessment Configuration:
```json
{json.dumps(assessment_config, indent=2)}
```

## Questions with Candidate Answers:
```json
{json.dumps(questions_with_answers, indent=2)}
```

Evaluate each question according to the scoring rules and return the complete evaluation.
Return ONLY valid JSON, no markdown formatting or code blocks.
"""
        return prompt

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary."""
        try:
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            return json.loads(content.strip())
        except json.JSONDecodeError as e:
            print(f"[SCORING_AGENT] Failed to parse JSON: {e}")
            print(f"[SCORING_AGENT] Raw content: {content[:500]}...")
            raise ValueError(f"Failed to parse agent response as JSON: {e}")


async def evaluate_candidate_assessment(
    assessment_config: Dict[str, Any],
    questions_with_answers: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Convenience function to evaluate a candidate's assessment.

    Args:
        assessment_config: Assessment configuration
        questions_with_answers: Questions with candidate responses

    Returns:
        Complete evaluation results
    """
    agent = ScoringAgent()
    return await agent.evaluate_assessment(assessment_config, questions_with_answers)


def build_scoring_input(attempt, quiz_answers: List) -> Dict[str, Any]:
    """
    Build the input for scoring agent from database models.

    Args:
        attempt: AssessmentAttempt model instance
        quiz_answers: List of AssessmentQuizAns model instances

    Returns:
        Dictionary formatted for the scoring agent
    """
    questions = []

    for q in quiz_answers:
        question_data = {
            "question_id": str(q.id),
            "round_type": q.round_type,
            "question_type": q.question_type,
            "question_text": q.question_text,
            "correct_answer": q.correct_answer,
            "expected_answer_points": q.expected_answer_points,
            "evaluation_criteria": q.evaluation_criteria,
            "points": q.points,
            "candidate_answer": {
                "text_response": q.candidate_answer_text,
                "video_response_url": q.candidate_answer_video_url,
                "selected_options": q.candidate_selected_options,
                "code_submission": q.candidate_code_submission,
                "test_results": q.candidate_test_results,
            },
            "time_taken_seconds": q.time_taken_seconds,
        }

        # Add MCQ options if available
        if q.options:
            question_data["options"] = q.options

        # Add coding specific fields
        if q.round_type == "coding":
            question_data["test_cases"] = q.test_cases
            question_data["expected_time_complexity"] = q.expected_time_complexity
            question_data["expected_space_complexity"] = q.expected_space_complexity

        questions.append(question_data)

    return {
        "attempt_id": str(attempt.id),
        "candidate_name": attempt.invitation.candidate_name if attempt.invitation else "Unknown",
        "questions": questions,
    }


def build_assessment_config_for_scoring(assessment, passing_threshold: float = 60.0) -> Dict[str, Any]:
    """
    Build assessment config for scoring from database model.

    Args:
        assessment: Assessment model instance
        passing_threshold: Minimum score to pass (default 60%)

    Returns:
        Dictionary formatted for the scoring agent
    """
    rounds = []

    if assessment.hr_enabled:
        rounds.append({
            "type": "hr",
            "weightage_percent": assessment.hr_percentage,
        })

    if assessment.technical_enabled:
        rounds.append({
            "type": "technical",
            "weightage_percent": assessment.technical_percentage,
        })

    if assessment.coding_enabled:
        rounds.append({
            "type": "coding",
            "weightage_percent": assessment.coding_percentage,
        })

    return {
        "assessment_id": str(assessment.id),
        "passing_score_percent": passing_threshold,
        "rounds": rounds,
    }
