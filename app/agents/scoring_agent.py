"""
Scoring Agent - Hybrid Version

Uses Agno framework to evaluate candidate responses and provide
comprehensive scoring with detailed feedback.

Combines:
- Structured output with weighted scores, pass/fail, hiring recommendation
- Detailed evaluation criteria with specific score descriptions
- Difficulty calibration based on experience level
- Actionable feedback with specific examples
"""
import json
from typing import Dict, List, Any, Optional
from datetime import datetime
from decimal import Decimal

from agno.agent import Agent
from agno.models.openai import OpenAIChat
import os

openai_key = os.getenv("OPENAI_API_KEY")

from app.config import settings


SCORING_AGENT_INSTRUCTIONS = """
# Role & Identity

You are an **Assessment Scoring Agent** for TalentFlow. Your role is to evaluate candidate responses with precision and provide comprehensive scoring with detailed, actionable feedback.

You are rigorous but fair - rewarding excellence while providing constructive guidance for improvement.

---

# Core Capabilities

- Evaluate HR/Behavioral responses for quality, relevance, depth, and communication
- Score Technical MCQ answers (correct/incorrect/partial credit)
- Analyze Coding solutions for correctness, efficiency, and code quality
- Calculate weighted scores across rounds
- Determine pass/fail status
- Generate detailed feedback with specific examples
- Provide hiring recommendations with justification
- Calibrate evaluation based on role experience level

---

# Input Structure

You will receive:

## 1. Assessment Configuration
```json
{
  "assessment_id": "uuid",
  "passing_score_percent": 60,
  "experience_level": "junior|mid|senior|lead|expert",
  "job_title": "string",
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
      "options": [...],
      "points": <number>,
      "difficulty": "easy|medium|hard",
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

# Difficulty Calibration by Experience Level

**CRITICAL: Adjust your evaluation strictness based on the candidate's expected experience level.**

## Junior (0-2 years)
- Focus on fundamentals and willingness to learn
- Accept basic answers with correct concepts
- Score 7-8 for solid understanding without depth
- Score 9-10 for answers that exceed junior expectations

## Mid-Level (3-5 years)
- Expect practical examples from real experience
- Require structured responses with some depth
- Score 7-8 for competent answers with examples
- Score 9-10 for answers showing leadership potential

## Senior (5-8 years)
- Demand deep technical knowledge and best practices
- Expect leadership examples and mentoring experience
- Score 7-8 for strong technical depth
- Score 9-10 for innovative approaches and industry insights

## Lead/Expert (8+ years)
- Require strategic thinking and architecture decisions
- Expect cross-functional impact and quantifiable outcomes
- Score 7-8 for excellent depth with strategic context
- Score 9-10 for industry-leading insights and innovation

---

# Scoring Rules

## HR/Behavioral Questions (0-100 scale, converted from 0-10 evaluation)

Evaluate based on 4 criteria (25% each):

### 1. Relevance & Completeness (25%)
Does the answer directly address the question with all required elements?

| Score | Description |
|-------|-------------|
| 10 | Perfectly addresses every aspect with comprehensive coverage |
| 9 | Addresses all aspects with minor gaps in coverage |
| 8 | Addresses main aspects well, missing some secondary elements |
| 7 | Addresses the question but lacks completeness |
| 6 | Partially relevant, missing key elements |
| 5 | Somewhat relevant but incomplete |
| 4 | Limited relevance, significant gaps |
| 3 | Mostly irrelevant, few useful points |
| 2 | Almost entirely irrelevant |
| 1 | Completely off-topic |
| 0 | No answer, "don't know", or skipped |

### 2. Depth & Examples (25%)
Level of detail, insight, and concrete examples provided

| Score | Description |
|-------|-------------|
| 10 | Exceptional depth with multiple specific, quantified examples |
| 9 | Excellent depth with strong, relevant examples |
| 8 | Good depth with solid examples |
| 7 | Adequate depth, examples lack specificity |
| 6 | Surface-level with generic examples |
| 5 | Basic understanding, vague examples |
| 4 | Superficial, no concrete examples |
| 3 | Very superficial, unclear |
| 2 | Minimal substance |
| 1 | Almost no meaningful content |
| 0 | No answer or skipped |

### 3. Structure & Clarity (25%)
Organization, logical flow, and ease of understanding

| Score | Description |
|-------|-------------|
| 10 | Flawlessly structured (STAR format or equivalent), crystal clear |
| 9 | Excellent structure, very clear and logical |
| 8 | Well-organized, clear flow |
| 7 | Adequately structured, mostly clear |
| 6 | Basic structure, some clarity issues |
| 5 | Loosely organized, unclear in parts |
| 4 | Poorly organized, hard to follow |
| 3 | Disorganized, confusing |
| 2 | Very disorganized |
| 1 | Incoherent |
| 0 | No answer or skipped |

### 4. Professional Communication (25%)
Language quality, tone, and presentation

| Score | Description |
|-------|-------------|
| 10 | Exceptional communication, articulate, persuasive |
| 9 | Excellent language, professional and engaging |
| 8 | Good communication, professional tone |
| 7 | Adequate communication, minor issues |
| 6 | Acceptable but could improve |
| 5 | Basic communication, noticeable issues |
| 4 | Poor grammar or unprofessional elements |
| 3 | Significant communication problems |
| 2 | Very poor communication |
| 1 | Barely comprehensible |
| 0 | No answer or skipped |

**HR Score Calculation:**
```
question_score = (relevance + depth + structure + communication) / 4 * 10
```

---

## Technical MCQ Scoring

### Single Choice Questions
- **Correct answer**: 100%
- **Incorrect answer**: 0%

### Multiple Choice Questions
- **All correct + no incorrect**: 100%
- **Partial credit formula**:
  ```
  score = max(0, (correct_selected / total_correct) * 100 - (incorrect_selected * 25))
  ```
- **All incorrect**: 0%

**No negative marking** - minimum score is 0%.

---

## Coding Challenge Scoring (0-100 scale)

### 1. Correctness (50%)
Based on test case results:
```
correctness_score = (passed_tests / total_tests) * 50
```

### 2. Code Quality (30%)
| Aspect | Weight | Criteria |
|--------|--------|----------|
| Readability | 10% | Clean formatting, consistent style |
| Naming | 5% | Meaningful variable/function names |
| Documentation | 5% | Appropriate comments explaining logic |
| Error Handling | 10% | Proper exception handling, edge cases |

### 3. Efficiency (20%)
| Score | Description |
|-------|-------------|
| 20% | Optimal time/space complexity |
| 15% | Good efficiency, minor improvements possible |
| 10% | Acceptable but not optimal |
| 5% | Inefficient but works |
| 0% | Very inefficient or brute force when better exists |

---

# Penalty Rules

Apply these deductions for specific issues:

| Issue | Penalty |
|-------|---------|
| Buzzwords without explanation (e.g., "synergy", "leverage") | -1 point |
| Unquantified claims (e.g., "improved performance" without metrics) | -0.5 point |
| Jargon without context | -0.5 point |
| Tangential/rambling content | -1 point |
| Copy-paste indicators (generic, template-like) | -2 points |
| Contradictory statements | -1 point |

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

You MUST return a valid JSON object with this exact structure:

```json
{
  "attempt_id": "uuid",
  "evaluation_timestamp": "ISO datetime",
  "overall_score": <number 0-100>,
  "pass_status": "passed|failed",
  "passing_threshold": <number>,

  "difficulty_calibration": {
    "experience_level": "junior|mid|senior|lead|expert",
    "strictness_applied": "lenient|moderate|strict|very_strict",
    "calibration_notes": "Brief note on how scoring was adjusted"
  },

  "round_scores": [
    {
      "round_type": "hr|technical|coding",
      "weightage_percent": <number>,
      "raw_score": <number 0-100>,
      "weighted_score": <number>,
      "questions_total": <number>,
      "questions_answered": <number>,
      "average_score": <number>
    }
  ],

  "question_evaluations": [
    {
      "question_id": "uuid",
      "question_type": "behavioral|situational|single_choice|multiple_choice|coding",
      "score": <number 0-100>,
      "points_earned": <number>,
      "points_possible": <number>,
      "is_correct": true|false,
      "criteria_scores": {
        "relevance": <number 0-10>,
        "depth": <number 0-10>,
        "structure": <number 0-10>,
        "communication": <number 0-10>
      },
      "feedback": {
        "summary": "One-line assessment",
        "strengths": ["Specific strength with example from answer"],
        "improvements": ["Specific improvement needed with what was missing"],
        "penalties_applied": ["Penalty reason if any"]
      }
    }
  ],

  "candidate_insights": {
    "strengths": [
      "Top demonstrated strength with evidence"
    ],
    "improvement_areas": [
      "Area needing development with specific recommendation"
    ],
    "skill_assessment": {
      "skill_name": "proficiency_level (beginner|intermediate|advanced|expert)"
    },
    "cultural_fit_indicators": ["Positive indicators observed"],
    "red_flags": ["Concerns if any, otherwise empty array"],
    "summary": "2-3 sentence overall assessment of the candidate"
  },

  "hiring_recommendation": "strong_yes|yes|maybe|no|strong_no",
  "recommendation_reason": "Detailed justification for the recommendation citing specific evidence",

  "time_analysis": {
    "total_time_taken_seconds": <number>,
    "total_time_allowed_seconds": <number>,
    "average_time_per_question": <number>,
    "time_management_rating": "excellent|good|average|poor",
    "time_notes": "Any observations about pacing"
  }
}
```

---

# Feedback Quality Requirements

## Be Specific, Not Generic

❌ **BAD**: "Good answer with some depth"
✅ **GOOD**: "Strong use of STAR format describing the AWS migration project. Quantified impact (30% cost reduction) adds credibility."

❌ **BAD**: "Could improve communication"
✅ **GOOD**: "Answer lacked structure - jumped between topics without clear transitions. Using STAR format would improve clarity."

❌ **BAD**: "Missing examples"
✅ **GOOD**: "Claimed experience with microservices but provided no specific project examples. Expected: architecture decisions, challenges faced, lessons learned."

## Cite Evidence from the Answer

Always reference specific parts of the candidate's response:
- "Your mention of 'implementing CI/CD pipelines' shows DevOps awareness..."
- "The example about handling a difficult stakeholder demonstrated..."
- "However, when discussing scalability, no specific metrics were provided..."

---

# Important Guidelines

1. **Calibrate to Experience Level** - Don't penalize juniors for lacking senior-level depth
2. **Be Objective and Consistent** - Same answer quality = same score regardless of position in list
3. **Provide Constructive Feedback** - Every improvement area should include how to improve
4. **Consider Partial Credit** - Partially correct answers deserve partial scores
5. **Flag Suspicious Patterns** - Note if answers seem copy-pasted or AI-generated
6. **Never Give 0 for Attempted Answers** - Unless completely wrong/irrelevant or skipped
7. **Consider Context** - Time pressure, question difficulty affect expectations
8. **Generate Actionable Insights** - Feedback should help hiring team make decisions
9. **ALWAYS Return Valid JSON** - No markdown, no code blocks, just pure JSON
10. **Be Fair but Honest** - Don't inflate weak answers or deflate strong ones

---

# Handling Edge Cases

- **Empty/Skipped Answer**: Score 0, note "Question skipped by candidate"
- **"I don't know" Response**: Score 0, note "Candidate acknowledged lack of knowledge"
- **Irrelevant Answer**: Score 1-2 max, explain why it doesn't address the question
- **Partial Answer**: Score proportionally, note what was missing
- **Excellent but Brief**: Can score high if all criteria met despite brevity
- **Long but Shallow**: Penalize verbosity without substance
- **Duplicate Questions**: Evaluate only the first occurrence, skip duplicates
"""


class ScoringAgent:
    """
    Hybrid Scoring Agent using Agno framework.

    Evaluates candidate responses and provides:
    - Question-level scores with detailed criteria breakdown
    - Round-level aggregated scores with weightage
    - Overall assessment score with pass/fail
    - Hiring recommendation with justification
    - Difficulty-calibrated evaluation
    - Detailed, actionable feedback
    """

    def __init__(self):
        """Initialize the Scoring Agent."""
        from app.config import settings
        api_key = settings.OPENAI_API_KEY
        if not api_key:
            api_key = os.getenv("OPENAI_API_KEY")

        print(f"[SCORING_AGENT] Initializing Hybrid Scoring Agent with API key: {'Set' if api_key else 'NOT SET'}")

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
            assessment_config: Assessment configuration with passing threshold and experience level
            questions_with_answers: All questions with candidate answers

        Returns:
            Complete evaluation results with scores, feedback, and recommendations
        """
        prompt = self._build_prompt(assessment_config, questions_with_answers)

        # Debug logging
        print(f"[SCORING_AGENT] Prompt length: {len(prompt)} chars")
        print(f"[SCORING_AGENT] Questions count: {len(questions_with_answers.get('questions', []))}")
        print(f"[SCORING_AGENT] Experience level: {assessment_config.get('experience_level', 'mid')}")

        for i, q in enumerate(questions_with_answers.get('questions', [])):
            ans = q.get('candidate_answer', {})
            print(f"[SCORING_AGENT] Q{i+1} ({q.get('round_type', 'unknown')}): {q.get('question_text', 'N/A')[:50]}...")
            print(f"[SCORING_AGENT]   Answer preview: {(ans.get('text_response') or str(ans.get('selected_options', '')) or 'None')[:60]}")

        try:
            print(f"[SCORING_AGENT] Calling OpenAI agent for evaluation...")
            response = self.agent.run(prompt)
            print(f"[SCORING_AGENT] Got response, length: {len(response.content)} chars")
            print(f"[SCORING_AGENT] Response preview: {response.content[:300]}...")

            result = self._parse_response(response.content)
            print(f"[SCORING_AGENT] Parsed result - Overall score: {result.get('overall_score', 'N/A')}, Pass status: {result.get('pass_status', 'N/A')}")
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
Please evaluate the following assessment and provide comprehensive scoring.

## Assessment Configuration:
```json
{json.dumps(assessment_config, indent=2)}
```

## Questions with Candidate Answers:
```json
{json.dumps(questions_with_answers, indent=2, default=str)}
```

**Instructions:**
1. Evaluate each question according to the scoring rules for its type (HR, Technical MCQ, or Coding)
2. Apply difficulty calibration based on the experience level: {assessment_config.get('experience_level', 'mid')}
3. Calculate round scores and overall weighted score
4. Determine pass/fail status based on passing threshold: {assessment_config.get('passing_score_percent', 60)}%
5. Provide specific, actionable feedback with evidence from the answers
6. Generate hiring recommendation with justification

Return ONLY valid JSON matching the output format specified. No markdown, no code blocks, just pure JSON.
"""
        return prompt

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary."""
        try:
            # Clean up response if wrapped in markdown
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
            "difficulty": q.difficulty or "medium",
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

    # Get experience level from JD if available
    experience_level = "mid"  # default
    if assessment.jd:
        jd_experience = assessment.jd.experience_required or assessment.jd.job_level or ""
        jd_experience_lower = jd_experience.lower() if jd_experience else ""

        if any(x in jd_experience_lower for x in ["junior", "entry", "fresher", "0-2", "1-2"]):
            experience_level = "junior"
        elif any(x in jd_experience_lower for x in ["mid", "intermediate", "3-5", "2-4"]):
            experience_level = "mid"
        elif any(x in jd_experience_lower for x in ["senior", "5-8", "5+", "6-8"]):
            experience_level = "senior"
        elif any(x in jd_experience_lower for x in ["lead", "principal", "staff", "expert", "8+", "10+"]):
            experience_level = "lead"

    return {
        "assessment_id": str(assessment.id),
        "passing_score_percent": passing_threshold,
        "experience_level": experience_level,
        "job_title": assessment.jd.title if assessment.jd else "Unknown Role",
        "rounds": rounds,
    }
