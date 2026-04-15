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
import asyncio
from typing import Dict, List, Any, Optional
from datetime import datetime
from decimal import Decimal

from agno.agent import Agent
from agno.models.openai import OpenAIChat
import os

openai_key = os.getenv("OPENAI_API_KEY")

from app.config import settings
from app.utils.mcq import canonicalize_mcq_values

# Timeout for OpenAI API calls (in seconds)
# Increased to allow thorough, accurate evaluation - quality over speed
SCORING_TIMEOUT_SECONDS = 300  # 5 minutes for comprehensive evaluation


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
  "experience_level": "junior|mid|senior|lead",
  "passing_score_percent": 70
}
```
- **experience_level**: Used for difficulty calibration (strict for senior, lenient for junior)
- **passing_score_percent**: Threshold for pass/fail determination

## 2. Questions with Candidate Answers
```json
{
  "attempt_id": "uuid",
  "questions": [
    {
      "question_id": "uuid",
      "question_type": "behavioral|situational|single_choice|multiple_choice|coding",
      "question_text": "...",
      "correct_answer": "..." or [...],
      "expected_answer_points": [...],
      "evaluation_criteria": "...",
      "options": [...],
      "points": <number>,
      "candidate_answer": {
        "text_response": "...",
        "selected_options": [...],
        "code_submission": "...",
        "test_results": {...}
      },
      "test_cases": [...]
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

## Coding Challenge Scoring (Total: 10 marks per question)

You are a coding evaluator. Evaluate each coding question using the QUESTION-SPECIFIC judged test-case evidence only.

CRITICAL:
- Never award marks just because the code compiles or runs.
- Syntax and execution marks are diagnostic support marks, not standalone credit.
- If the solution passes ZERO judged test cases for that specific question, the final score MUST be 0/10.
- Never reuse output from a different question or from a manual sample run as proof of correctness.
- If judged test-case data is present, you MUST trust that judged data over any guess from reading the code.

### 1. Syntax Validation (3 marks)
Check if the code has any syntax errors using `test_results.syntax_valid`:
- `syntax_valid = true` → eligible for syntax marks ONLY if at least one judged test case passed
- `syntax_valid = false` → **0 marks** (code has syntax/compile errors)
- If no test_results: Read the code and check for syntax errors yourself

### 2. Execution Result (3 marks)
Check if the code runs without runtime errors using `test_results.execution_status`:
- `execution_status = "success"` → eligible for execution marks ONLY if at least one judged test case passed
- `execution_status = "runtime_error"` → **0 marks** unless the judged data explicitly shows some test cases passed before the runtime error
- `execution_status = "timeout"` → **0 marks** (infinite loop)
- `execution_status = "syntax_error"` → **0 marks** (didn't run at all)
- If no test_results: Analyze the code logic to determine if it would execute

### 3. Output Correctness (4 marks)
Compare actual output with expected output using test case results:
- All test cases pass (100%) → **4 marks**
- Partially correct → **proportional marks** (e.g., 50% correct = 2 marks, 75% = 3 marks)
- No test cases pass (0%) → **0 marks**

Calculate from test_results:
```
If points_earned/points_total available:
  output_marks = (points_earned / points_total) * 4

If only passed/total available:
  output_marks = (passed / total) * 4
```

### Scoring Summary
```
total_score = syntax_marks (0 or 3) + execution_marks (0 or 3) + output_marks (0 to 4)
```

| Scenario | Syntax | Execution | Output | Total |
|----------|--------|-----------|--------|-------|
| Fully correct | 3 | 3 | 4 | **10/10** |
| Correct but 50% output match | 3 | 3 | 2 | **8/10** |
| Runs but wrong output (0 judged tests passed) | 0 | 0 | 0 | **0/10** |
| Only syntax correct, runtime error | 0 | 0 | 0 | **0/10** |
| Syntax error | 0 | 0 | 0 | **0/10** |
| Runs, 25% output correct | 3 | 3 | 1 | **7/10** |
| Runs, 75% output correct | 3 | 3 | 3 | **9/10** |

### Per-Question Response Format
For each coding question, your evaluation MUST include:
```json
{
  "question_id": "uuid",
  "question_type": "coding",
  "score": <total out of 100, e.g. 60 for 6/10>,
  "points_earned": <marks earned, e.g. 6>,
  "points_possible": 10,
  "is_correct": true/false,
  "criteria_scores": {
    "syntax": <0 or 3>,
    "execution": <0 or 3>,
    "output_correctness": <0 to 4, can be decimal like 2.5>
  },
  "feedback": {
    "summary": "Syntax: x/3 | Execution: y/3 | Output: z/4 | Final: n/10",
    "correct_answer": "What the correct solution should look like",
    "strengths": ["..."],
    "improvements": ["..."],
    "penalties_applied": [],
    "marks_reasoning": {
      "syntax": "Why these syntax marks were awarded",
      "execution": "Why these execution marks were awarded",
      "output": "Why these output marks were awarded"
    }
  }
}
```

For coding questions, the `feedback.summary` MUST include the awarded marks in the summary itself.
Use this exact style:
- `Syntax: 3/3 | Execution: 3/3 | Output: 4/4 | Final: 10/10`
- `Syntax: 3/3 | Execution: 3/3 | Output: 2/4 | Final: 8/10`
- `Syntax: 0/3 | Execution: 0/3 | Output: 0/4 | Final: 0/10`

**IMPORTANT:**
- If no judged test case passes, Final MUST be 0/10.
- If output is partially correct, calculate proportional marks.
- Do not assume correctness from syntax alone.
- Do not assume missing variables; evaluate only the given code and judged test evidence. 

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
round_score = (points_earned / total_possible_points) * 100
```

## Overall Score (IMPORTANT: HR Excluded from Pass/Fail)

**Use this SIMPLE FORMULA based on which rounds are enabled:**

**If only Technical round:**
```
overall_score = (technical_points_earned / technical_total_points) * 100
```

**If only Coding round:**
```
overall_score = (coding_points_earned / coding_total_points) * 100
```

**If both Technical AND Coding rounds:**
```
overall_score = ((technical_points_earned + coding_points_earned) / (technical_total_points + coding_total_points)) * 100
```

**CRITICAL: HR round is for INSIGHT ONLY - NOT included in overall_score or pass/fail determination.**

## Pass/Fail Determination
Use ONLY Technical + Coding questions for pass/fail.

- A question is considered **passing** if its score is **>= 70%** (equivalent to 7/10)
- A question is **failing** if its score is **< 70%**

Candidate passes if EITHER rule is satisfied:

- **Rule A – Per-Question Rule**:
  - At least **70%** of Technical + Coding questions have score **>= 70%**
- **Rule B – Average Score Rule**:
  - The average score across all Technical + Coding questions is **>= 70%**

- **PASS**: Rule A OR Rule B is true
- **FAIL**: both Rule A and Rule B are false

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
      "score": <percentage 0-100, e.g. 100 for full marks, 50 for half, 0 for wrong/no answer>,
      "points_earned": <actual marks earned, e.g. 10 if correct on a 10-point question>,
      "points_possible": <max marks for this question, e.g. 10>,
      "is_correct": true|false,
      "criteria_scores": {
        "relevance": <number 0-10>,
        "depth": <number 0-10>,
        "structure": <number 0-10>,
        "communication": <number 0-10>
      },
      "feedback": {
        "summary": "REQUIRED: One-line assessment of the answer",
        "correct_answer": "REQUIRED for MCQ: The correct answer option(s) text. For text/coding: What a good answer should include",
        "strengths": ["Specific strength with example from answer - can be empty array if none"],
        "improvements": ["Specific improvement needed - REQUIRED if score < 100%"],
        "penalties_applied": ["Penalty reason if any - can be empty array"]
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

## ⚠️ CRITICAL: Feedback is MANDATORY for EVERY question!

**You MUST provide feedback for ALL questions, regardless of type:**

### For HR/Behavioral Questions (behavioral, situational):
- **summary**: Assessment of the response quality
- **correct_answer**: Describe what a strong answer would include (key points, STAR format, examples)
- **strengths**: Specific things the candidate did well (cite from their answer)
- **improvements**: Specific areas where the answer fell short

### For MCQ Questions (single_choice, multiple_choice):
- **summary**: "Correct" or "Incorrect - selected X instead of Y"
- **correct_answer**: State the correct option(s) with the full text, e.g., "The correct answer is (b) Functions that modify other functions"
- **improvements**: If wrong, explain WHY the selected answer is wrong and why the correct answer is right

### For Coding Questions:
- **summary**: Assessment of the code solution
- **correct_answer**: Describe the expected approach/algorithm
- **strengths**: Good coding practices observed
- **improvements**: Code issues, edge cases missed, efficiency problems

## Be Specific, Not Generic

❌ **BAD**: "Good answer with some depth"
✅ **GOOD**: "Strong use of STAR format describing the AWS migration project. Quantified impact (30% cost reduction) adds credibility."

❌ **BAD**: "Incorrect answer"
✅ **GOOD**: "Incorrect - selected 'Classes used to create new instances' instead of 'Functions that modify other functions'. Decorators in Python are functions that take another function as input and extend its behavior without modifying it."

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
6. **Give 0 for Non-Answers** - "I don't know", "no idea", "not sure", empty, or completely irrelevant responses get ZERO score
7. **Consider Context** - Time pressure, question difficulty affect expectations
8. **Generate Actionable Insights** - Feedback should help hiring team make decisions
9. **ALWAYS Return Valid JSON** - No markdown, no code blocks, just pure JSON
10. **Be Fair but Honest** - Don't inflate weak answers or deflate strong ones
11. **Strict MCQ Scoring** - Wrong MCQ answers get 0, correct gets full points, no partial credit for single choice

---

# Handling Edge Cases - CRITICAL

**ABSOLUTE ZERO SCORE REQUIRED for these responses:**
- Empty/Skipped/Blank answers → SCORE: 0
- "I don't know" / "I have no idea" / "Not sure" / "No experience with this" → SCORE: 0
- Single word answers like "Yes" / "No" without explanation → SCORE: 0
- Completely irrelevant answers that don't address the question at all → SCORE: 0
- Copy-paste of the question itself → SCORE: 0
- Gibberish or random text → SCORE: 0
- Generic filler text without real content → SCORE: 0

**STRICT Score Guidelines - BINARY APPROACH:**
- **ZERO SCORE (0%) for these - NO EXCEPTIONS:**
  - Empty/Skipped Answer
  - "I don't know" / "no idea" / "not sure" type responses
  - Irrelevant/Off-topic answers
  - Very Poor answers with minimal effort or no substance
  - Poor attempts that are mostly incorrect
  - Below Average answers that lack depth or specifics
  - Single sentence answers without explanation
  - Vague answers without concrete examples
- **Average Answer (50-60%)**: Adequate response with relevant content AND specific details
- **Good Answer (60-70%)**: Solid response with concrete examples
- **Very Good Answer (70-80%)**: Comprehensive with good examples and structure
- **Excellent Answer (80-95%)**: Thorough, well-structured, strong specific examples
- **Outstanding Answer (95-100%)**: Exceptional quality, exceeds expectations

**IMPORTANT: Do NOT give scores between 1-49%. Either the answer meets minimum standards (50%+) or it's ZERO.**

**MCQ SCORING - ABSOLUTELY STRICT:**
- **Single Choice - CORRECT answer selected**: Score = 100% of points
- **Single Choice - WRONG answer selected**: Score = 0% (ZERO - no partial credit ever)
- **Multiple Choice - All correct, no incorrect**: Score = 100%
- **Multiple Choice - Partial**: Use formula (correct_selected / total_correct) * 100 - (incorrect_selected * 25)
- **Multiple Choice - All wrong**: Score = 0%

**DO NOT give default 50% scores. Evaluate honestly based on actual answer quality.**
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

        # Use gpt-4o-mini for accurate evaluation (cost-effective)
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
        max_retries: int = 5,  # More retries for accurate, complete evaluation
    ) -> Dict[str, Any]:
        """
        Evaluate all candidate responses and generate scores with retry mechanism.

        PRIORITY: Accuracy over speed. Will retry multiple times to ensure
        complete and accurate evaluation with detailed feedback.

        Args:
            assessment_config: Assessment configuration with passing threshold and experience level
            questions_with_answers: All questions with candidate answers
            max_retries: Maximum number of retry attempts (default 5 for thorough evaluation)

        Returns:
            Complete evaluation results with scores, feedback, and recommendations
        """
        import asyncio

        prompt = self._build_prompt(assessment_config, questions_with_answers)

        # Debug logging
        print(f"[SCORING_AGENT] Prompt length: {len(prompt)} chars")
        print(f"[SCORING_AGENT] Questions count: {len(questions_with_answers.get('questions', []))}")
        print(f"[SCORING_AGENT] Experience level: {assessment_config.get('experience_level', 'mid')}")

        for i, q in enumerate(questions_with_answers.get('questions', [])):
            ans = q.get('candidate_answer', {})
            print(f"[SCORING_AGENT] Q{i+1} ({q.get('round_type', 'unknown')}): {q.get('question_text', 'N/A')[:50]}...")

            # Show appropriate preview based on question type
            preview = None
            if ans.get('code_submission'):
                # For coding questions, show code preview
                code = ans.get('code_submission', '').strip()
                preview = f"CODE: {code[:100]}..." if len(code) > 100 else f"CODE: {code}"
            elif ans.get('text_response'):
                # For text/behavioral questions
                preview = ans.get('text_response')[:60]
            elif ans.get('selected_options'):
                # For MCQ questions
                preview = str(ans.get('selected_options', ''))[:60]
            else:
                preview = 'None'

            print(f"[SCORING_AGENT]   Answer preview: {preview}")

        last_error = None
        for attempt in range(max_retries):
            try:
                print(f"[SCORING_AGENT] Attempt {attempt + 1}/{max_retries}: Calling evaluation agent...")

                # Call the agent with timeout to prevent hanging
                async def call_agent():
                    try:
                        # Try async run first
                        return await self.agent.arun(prompt)
                    except AttributeError:
                        # Fallback to sync run if async not available
                        return await asyncio.to_thread(self.agent.run, prompt)

                try:
                    response = await asyncio.wait_for(
                        call_agent(),
                        timeout=SCORING_TIMEOUT_SECONDS
                    )
                except asyncio.TimeoutError:
                    raise TimeoutError(f"Scoring agent timed out after {SCORING_TIMEOUT_SECONDS} seconds")

                print(f"[SCORING_AGENT] Got response, length: {len(response.content)} chars")
                print(f"[SCORING_AGENT] Response preview: {response.content[:300]}...")

                result = self._parse_response(response.content)

                # Validate required fields are present and valid
                result = self._validate_and_fix_result(result, assessment_config, questions_with_answers)

                print(f"[SCORING_AGENT] Parsed result - Overall score: {result.get('overall_score', 'N/A')}, Pass status: {result.get('pass_status', 'N/A')}")
                return result

            except json.JSONDecodeError as e:
                last_error = e
                print(f"[SCORING_AGENT] Attempt {attempt + 1} failed - JSON parsing error: {e}")
                if attempt < max_retries - 1:
                    wait_time = 3 * (attempt + 1)  # Progressive: 3s, 6s, 9s, 12s
                    print(f"[SCORING_AGENT] Waiting {wait_time}s before retry...")
                    await asyncio.sleep(wait_time)
            except TimeoutError as e:
                last_error = e
                print(f"[SCORING_AGENT] Attempt {attempt + 1} failed - Timeout: {e}")
                if attempt < max_retries - 1:
                    wait_time = 5 * (attempt + 1)  # Progressive: 5s, 10s, 15s, 20s
                    print(f"[SCORING_AGENT] Waiting {wait_time}s before retry...")
                    await asyncio.sleep(wait_time)
            except Exception as e:
                last_error = e
                print(f"[SCORING_AGENT] Attempt {attempt + 1} failed - Error: {e}")
                import traceback
                traceback.print_exc()
                if attempt < max_retries - 1:
                    wait_time = 5 * (attempt + 1)  # Progressive: 5s, 10s, 15s, 20s
                    print(f"[SCORING_AGENT] Waiting {wait_time}s before retry...")
                    await asyncio.sleep(wait_time)

        # All retries failed - no fallback, require accurate evaluation
        print(f"[SCORING_AGENT] All {max_retries} attempts failed. Last error: {last_error}")
        raise last_error or Exception("Scoring failed after all retries - accurate evaluation required")

    def _validate_and_fix_result(
        self,
        result: Dict[str, Any],
        assessment_config: Dict[str, Any],
        questions_with_answers: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Validate and fix the scoring result to ensure all required fields are present."""
        passing_threshold = assessment_config.get('passing_score_percent', 70)
        questions = questions_with_answers.get('questions', [])

        # IMPORTANT: Validate and fix MCQ scores - AI sometimes gives wrong scores.
        # Older records may use question_type="mcq" and may store answers as either
        # option ids ("a") or full option text. Canonicalize both forms before
        # comparing so correct answers do not get zeroed out by format mismatches.
        question_evaluations = result.get('question_evaluations', [])
        for i, q in enumerate(questions):
            q_type = q.get('question_type', '')
            candidate_answer = q.get('candidate_answer', {})
            correct_answer = q.get('correct_answer')
            max_points = q.get('points', 10)
            options = q.get('options') or []

            # Find corresponding evaluation
            q_eval = next((e for e in question_evaluations if e.get('question_id') == q.get('question_id')), None)
            if not q_eval:
                continue

            # Validate MCQ scoring
            if q_type in ['mcq', 'single_choice', 'multiple_choice']:
                selected = canonicalize_mcq_values(candidate_answer.get('selected_options', []), options)
                correct = canonicalize_mcq_values(correct_answer, options)

                if q_type in ['mcq', 'single_choice']:
                    # Single choice: 100% if correct, 0% if wrong
                    if selected and correct:
                        is_correct = selected[0] == correct[0] if len(selected) > 0 and len(correct) > 0 else False
                        expected_score = max_points if is_correct else 0
                        actual_score = q_eval.get('points_earned', 0)

                        if actual_score != expected_score:
                            print(f"[SCORING_AGENT] Correcting MCQ score for Q{i+1}: AI gave {actual_score}, should be {expected_score}")
                            q_eval['score'] = 100 if is_correct else 0
                            q_eval['points_earned'] = expected_score
                            q_eval['points_possible'] = max_points
                            q_eval['is_correct'] = is_correct
                    else:
                        # No answer selected
                        q_eval['score'] = 0
                        q_eval['points_earned'] = 0
                        q_eval['points_possible'] = max_points
                        q_eval['is_correct'] = False

                elif q_type == 'multiple_choice':
                    # Multiple choice: partial credit
                    if correct:
                        correct_set = set(correct)
                        selected_set = set(selected) if selected else set()

                        correct_selected = len(correct_set & selected_set)
                        incorrect_selected = len(selected_set - correct_set)
                        total_correct = len(correct_set)

                        if total_correct > 0:
                            score_percent = max(0, (correct_selected / total_correct) * 100 - (incorrect_selected * 25))
                            expected_score = round(max_points * score_percent / 100, 2)
                        else:
                            expected_score = 0

                        actual_score = q_eval.get('points_earned', 0)
                        if abs(actual_score - expected_score) > 0.5:  # Allow small rounding differences
                            print(f"[SCORING_AGENT] Correcting Multiple Choice score for Q{i+1}: AI gave {actual_score}, calculated {expected_score}")
                            q_eval['score'] = round(score_percent, 2)
                            q_eval['points_earned'] = expected_score
                            q_eval['points_possible'] = max_points
                            q_eval['is_correct'] = score_percent >= 70

        # Validate CODING scores using the authoritative judged rubric:
        # if zero judged tests pass, the final score must be zero.
        for i, q in enumerate(questions):
            q_type = q.get('question_type', '')
            if q_type != 'coding':
                continue

            candidate_answer = q.get('candidate_answer', {})
            max_points = q.get('points', 10)
            test_results = candidate_answer.get('test_results') or {}

            q_eval = next((e for e in question_evaluations if e.get('question_id') == q.get('question_id')), None)
            if not q_eval:
                continue

            # 1. Syntax Validation (3 marks)
            syntax_valid = test_results.get('syntax_valid', True)

            exec_status = test_results.get('execution_status', 'success')

            passed = test_results.get('passed', 0)
            total = test_results.get('total', 0)
            pts_earned = test_results.get('points_earned', 0)
            pts_total = test_results.get('points_total', 0)

            if pts_total > 0:
                output_rate = pts_earned / pts_total
            elif total > 0:
                output_rate = passed / total
            else:
                # No test results - let AI score stand
                continue

            has_any_correct_output = output_rate > 0 or passed > 0
            syntax_marks = 3 if syntax_valid and has_any_correct_output else 0
            if has_any_correct_output and exec_status == 'success':
                execution_marks = 3
            elif has_any_correct_output and exec_status == 'runtime_error':
                execution_marks = 1
            else:
                execution_marks = 0

            output_marks = round(output_rate * 4, 2)

            # Total score out of 10
            total_marks = syntax_marks + execution_marks + output_marks
            # Scale to max_points (in case question is not 10 points)
            final_points = round((total_marks / 10) * max_points, 2)
            final_score = round((total_marks / 10) * 100, 2)

            old_points = q_eval.get('points_earned', 0)
            print(f"[SCORING_AGENT] Coding Q{i+1}: syntax={syntax_marks}/3, execution={execution_marks}/3, output={output_marks}/4 = {total_marks}/10 -> {final_points}/{max_points} pts (AI gave {old_points})")
            q_eval['score'] = final_score
            q_eval['points_earned'] = final_points
            q_eval['points_possible'] = max_points
            q_eval['is_correct'] = output_rate >= 0.7
            # Store criteria breakdown
            q_eval['criteria_scores'] = {
                'syntax': syntax_marks,
                'execution': execution_marks,
                'output_correctness': output_marks
            }
            feedback = q_eval.get('feedback')
            if isinstance(feedback, dict):
                feedback['summary'] = f"Syntax: {syntax_marks}/3 | Execution: {execution_marks}/3 | Output: {output_marks}/4 | Final: {round(total_marks, 2)}/10"
                feedback['marks_reasoning'] = {
                    'syntax': (
                        'Code compiled successfully and contributed to a judged passing result.'
                        if syntax_marks > 0 else
                        ('Code compiled, but no judged test case passed.' if syntax_valid else 'Code did not compile successfully.')
                    ),
                    'execution': (
                        'Code executed successfully for judged test cases.'
                        if execution_marks == 3 else
                        ('Runtime issues occurred after some judged progress.' if execution_marks > 0 else 'No execution credit awarded from judged test-case results.')
                    ),
                    'output': (
                        f'Judged output match rate: {round(output_rate * 100, 2)}%.'
                        if output_rate > 0 else
                        'The solution did not match any judged test-case output.'
                    ),
                }

        # Recalculate round scores based on corrected question scores
        round_scores_map = {}
        for q in questions:
            round_type = q.get('round_type', 'unknown')
            if round_type not in round_scores_map:
                round_scores_map[round_type] = {'earned': 0, 'possible': 0, 'correct': 0, 'total': 0}

            max_points = q.get('points', 10)
            round_scores_map[round_type]['possible'] += max_points
            round_scores_map[round_type]['total'] += 1

            q_eval = next((e for e in question_evaluations if e.get('question_id') == q.get('question_id')), None)
            if q_eval:
                earned = q_eval.get('points_earned', 0)
                round_scores_map[round_type]['earned'] += earned
                if q_eval.get('is_correct') or (earned >= max_points * 0.7):
                    round_scores_map[round_type]['correct'] += 1

        # Update round_scores in result
        for rs in result.get('round_scores', []):
            rt = rs.get('round_type')
            if rt in round_scores_map:
                calculated_raw = (round_scores_map[rt]['earned'] / round_scores_map[rt]['possible'] * 100) if round_scores_map[rt]['possible'] > 0 else 0
                if abs(rs.get('raw_score', 0) - calculated_raw) > 1:  # More than 1% difference
                    print(f"[SCORING_AGENT] Correcting {rt} round score: AI gave {rs.get('raw_score')}, calculated {calculated_raw:.2f}")
                    rs['raw_score'] = round(calculated_raw, 2)
                    # Recalculate weighted score
                    weightage = rs.get('weightage_percent', 0)
                    rs['weighted_score'] = round(calculated_raw * weightage / 100, 2)
                rs['questions_correct'] = round_scores_map[rt]['correct']
                rs['questions_total'] = round_scores_map[rt]['total']

        # IMPORTANT: Calculate FINAL overall_score EXCLUDING HR round
        # HR score is for insight only, not for pass/fail determination.
        # PASS/FAIL uses:
        # Rule A: >= 70% of Technical + Coding questions score >= 70%
        # Rule B: average Technical + Coding question score >= 70%

        hr_score = None
        technical_earned = 0
        technical_total = 0
        coding_earned = 0
        coding_total = 0
        eligible_question_scores = []
        eligible_question_pass_count = 0

        # Get actual points earned/possible from round_scores_map
        for rt, stats in round_scores_map.items():
            if rt == 'hr':
                hr_score = round((stats['earned'] / stats['possible'] * 100), 2) if stats['possible'] > 0 else 0
                result['hr_round_score'] = hr_score
            elif rt == 'technical':
                technical_earned = stats['earned']
                technical_total = stats['possible']
            elif rt == 'coding':
                coding_earned = stats['earned']
                coding_total = stats['possible']

        for q in questions:
            round_type = (q.get('round_type') or '').lower()
            if round_type not in ('technical', 'coding'):
                continue

            q_eval = next((e for e in question_evaluations if e.get('question_id') == q.get('question_id')), None)
            if not q_eval:
                continue

            max_points = float(q.get('points', 10) or 10)
            raw_score = q_eval.get('score')
            if isinstance(raw_score, (int, float)):
                question_score_percent = float(raw_score)
            else:
                earned = float(q_eval.get('points_earned', 0) or 0)
                question_score_percent = (earned / max_points * 100) if max_points > 0 else 0

            eligible_question_scores.append(question_score_percent)
            is_question_pass = question_score_percent >= 70
            if is_question_pass:
                eligible_question_pass_count += 1
            q_eval['is_correct'] = is_question_pass

        total_eligible_questions = len(eligible_question_scores)
        pass_ratio = (eligible_question_pass_count / total_eligible_questions * 100) if total_eligible_questions > 0 else 0
        average_question_score = (sum(eligible_question_scores) / total_eligible_questions) if total_eligible_questions > 0 else 0

        if total_eligible_questions > 0:
            result['overall_score'] = round(average_question_score, 2)
        elif result.get('overall_score') is None or not isinstance(result.get('overall_score'), (int, float)):
            print("[SCORING_AGENT] WARNING: No Technical/Coding questions found")
            result['overall_score'] = 0

        print(f"[SCORING_AGENT] Final Rule A pass ratio: {eligible_question_pass_count}/{total_eligible_questions} = {pass_ratio:.2f}%")
        print(f"[SCORING_AGENT] Final Rule B average score: {average_question_score:.2f}%")
        print(f"[SCORING_AGENT] HR score (insight only): {hr_score}%")

        result['pass_status'] = 'passed' if (pass_ratio >= 70 or average_question_score >= 70) else 'failed'

        # Ensure passing_threshold is set
        result['passing_threshold'] = 70

        # Ensure question_evaluations exists and has entries for all questions
        if not result.get('question_evaluations'):
            result['question_evaluations'] = []

        # Ensure candidate_insights exists
        if not result.get('candidate_insights'):
            result['candidate_insights'] = {
                'strengths': [],
                'improvement_areas': [],
                'skill_assessment': {},
                'summary': 'Evaluation completed.'
            }

        # Ensure hiring_recommendation is valid
        valid_recommendations = ['strong_yes', 'yes', 'maybe', 'no', 'strong_no']
        if result.get('hiring_recommendation') not in valid_recommendations:
            if result['overall_score'] >= 80:
                result['hiring_recommendation'] = 'yes'
            elif result['overall_score'] >= 60:
                result['hiring_recommendation'] = 'maybe'
            else:
                result['hiring_recommendation'] = 'no'

        # Ensure round_scores exists
        if not result.get('round_scores'):
            result['round_scores'] = []

        return result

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
3. Calculate round scores for each round (HR, Technical, Coding)
4. **IMPORTANT**: Calculate overall_score using ONLY Technical and Coding rounds - HR is for insight only
5. Determine pass/fail status using ONLY Technical + Coding questions:
   - Rule A: PASS if at least 70% of Technical + Coding questions score >= 70%
   - OR Rule B: PASS if the average Technical + Coding question score is >= 70%
6. Provide specific, actionable feedback with evidence from the answers
7. Generate hiring recommendation with justification (can consider HR insights here)

**CRITICAL SCORING RULES - MUST FOLLOW STRICTLY:**

1. **MCQ Questions (Single Choice)**:
   - If candidate selected the CORRECT answer → Score = 100% of points (e.g., 10/10)
   - If candidate selected the WRONG answer → Score = 0% (ZERO points, 0/10)
   - NO partial credit for single choice MCQs!

2. **MCQ Questions (Multiple Choice)**:
   - All correct options selected, no wrong ones → 100%
   - Some correct, some wrong → Calculate: (correct/total_correct)*100 - (wrong*25), minimum 0
   - All wrong → 0%

3. **HR Questions - NO MARKS (Informational Only):**
   - HR questions (both Yes/No and Text) are NOT scored
   - Score = 0 for all HR questions — they are for recruiter review only
   - Do NOT include HR questions in pass/fail calculation
   - Do NOT include HR scores in overall_score

4. **Text/Behavioral Technical Questions - BE VERY STRICT:**
   - **ABSOLUTE ZERO (0 points) for these answers:**
     * Empty, blank, or skipped answers
     * "I don't know", "no idea", "not sure", "idk", "no clue"
     * Answers less than 20 characters (clearly not a real attempt)
     * Completely irrelevant answers that don't address the question
     * Generic filler like "test", "asdf", "abc", "..."
     * Very poor answers with minimal effort, single sentence, no substance
     * Poor attempts that are mostly incorrect or off-topic
     * Below average answers that only partially address the question without depth
   - **Average (5-6 points out of 10):** Adequate response with relevant content and some detail
   - **Good (6-7 points):** Solid response with specific examples
   - **Very Good (7-8 points):** Comprehensive answer with good examples and structure
   - **Excellent (8-9 points):** Thorough, well-structured, strong specific examples
   - **Outstanding (9-10 points):** Exceptional quality, exceeds expectations
   - **IMPORTANT: Scores 1-4 should NOT be given. Either the answer is good enough (5+) or it's not (0)!**
   - **NEVER give marks by default! Evaluate the ACTUAL content!**

5. **Coding Questions - EVALUATE THE CODE STRICTLY:**
   - **ZERO (0 points) for:**
     * Empty or no code submission
     * Just boilerplate/template without actual logic
     * Code that doesn't attempt to solve the problem
     * Code that doesn't compile or has major syntax errors
     * Code that doesn't address the problem at all
   - **Average (5-6 points):** Code attempts the solution with correct approach but has bugs
   - **Good (6-7 points):** Code works for basic cases but misses edge cases
   - **Very Good (7-8 points):** Code works correctly but could be more efficient
   - **Excellent (8-9 points):** Code works correctly and is reasonably efficient
   - **Outstanding (9-10 points):** Optimal solution with clean code and good style
   - **IMPORTANT: Scores 1-4 should NOT be given. Either the code works (5+) or it doesn't (0)!**

6. **FEEDBACK MUST INCLUDE:**
   - What was wrong with the answer (be specific)
   - What the correct answer should have been or included
   - For MCQs: State the correct answer option(s)
   - For text questions: Explain what a good answer would look like

7. **Round Score Calculation** (for display):
   - Each round score = (points_earned / points_possible) * 100
   - Example: If 2 out of 6 MCQs correct (each worth 10): score = 20/60 * 100 = 33.33%

7. **FINAL PASS/FAIL LOGIC**:
   - HR is EXCLUDED from final score and pass/fail (insight only)
   - A Technical/Coding question is "passing" only if its score is >= 70%
   - PASS if:
     * at least 70% of Technical + Coding questions are passing
     * OR the average score across Technical + Coding questions is >= 70%
   - overall_score should represent the average score across Technical + Coding questions only

**CRITICAL**: HR scores are for insights only and must not affect overall_score or pass/fail.

**EXAMPLES - How to evaluate answers:**

⚠️ CRITICAL: "score" is ALWAYS a 0-100 PERCENTAGE. "points_earned" is the actual marks out of points_possible.
- Correct MCQ (10 pts): score=100, points_earned=10, points_possible=10
- Wrong MCQ (10 pts): score=0, points_earned=0, points_possible=10
- Average text answer (10 pts): score=55, points_earned=5.5, points_possible=10
- NEVER return score=10 to mean "10 out of 10" — that must be score=100!

Example 1 - Garbage answer:
- Question: "Can you describe a challenging project?"
- Answer: "no idea"
- score: 0, points_earned: 0, points_possible: 10 (ZERO - not 50!)
- Feedback: "The candidate provided no meaningful response. A good answer would describe a specific project, the challenges faced, and how they were overcome using the STAR method."

Example 2 - Below average answer (still 0):
- Question: "Explain your experience with Java"
- Answer: "I have used Java before"
- score: 0, points_earned: 0, points_possible: 10 (ZERO - too vague, no substance)
- Feedback: "Answer lacks any detail or examples. A good answer would mention specific Java projects, frameworks used (Spring, Hibernate), years of experience, and technical achievements."

Example 3 - Average answer (gets marks):
- Question: "Explain your experience with Java"
- Answer: "I have 3 years of experience with Java. I've worked on backend APIs using Spring Boot and used Hibernate for database operations. In my last project, I built a REST API for an e-commerce platform."
- score: 55, points_earned: 5.5, points_possible: 10 (Adequate with some detail)
- Feedback: {{"summary": "Good overview with specific technologies mentioned", "correct_answer": "A strong answer would include: specific project details, technical challenges solved, impact metrics, architectural decisions made", "strengths": ["Mentioned specific frameworks (Spring Boot, Hibernate)", "Provided context (e-commerce platform)"], "improvements": ["Add quantifiable achievements", "Describe specific challenges and solutions"]}}

Example 4 - MCQ Wrong Answer:
- Question: "Which of the following best describes Python decorators?"
- Options: a) Classes used to create new instances, b) Functions that modify other functions, c) Variables that store multiple values
- Candidate selected: a
- Correct answer: b
- score: 0, points_earned: 0, points_possible: 10 (ZERO for wrong MCQ)
- Feedback: {{"summary": "Incorrect - selected 'Classes used to create new instances'", "correct_answer": "The correct answer is (b) Functions that modify other functions. Decorators are functions that take another function as input and extend its behavior without modifying it.", "strengths": [], "improvements": ["Review Python decorator concepts - they are a way to modify functions/classes"]}}

Example 5 - MCQ Correct Answer:
- Question: "What is the time complexity of binary search?"
- Candidate selected: b) O(log n)
- Correct answer: b) O(log n)
- score: 100, points_earned: 10, points_possible: 10 (Full marks — score is ALWAYS 0-100 percentage)
- Feedback: {{"summary": "Correct!", "correct_answer": "O(log n) - Binary search halves the search space with each comparison", "strengths": ["Correctly identified logarithmic complexity"], "improvements": []}}

**CRITICAL REMINDER:**
- EVERY question_evaluation MUST have a "feedback" object with "summary" and "correct_answer" fields
- For MCQ: ALWAYS state what the correct answer option is in the "correct_answer" field
- For HR/Text: State what a good answer should include
- For Coding: Describe the expected approach

Return ONLY valid JSON matching the output format specified. No markdown, no code blocks, just pure JSON.
"""
        return prompt

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary."""
        import re

        def clean_json(s: str) -> str:
            s = s.lstrip('\ufeff\u200b')
            s = re.sub(r',(\s*[}\]])', r'\1', s)
            return s

        def extract_json(s: str) -> str:
            if "```json" in s:
                return s.split("```json")[1].split("```")[0].strip()
            if "```" in s:
                parts = s.split("```")
                if len(parts) >= 3:
                    return re.sub(r'^\w+\s*\n', '', parts[1]).strip()
            first = s.find('{')
            last = s.rfind('}')
            if first != -1 and last != -1 and last > first:
                return s[first:last + 1].strip()
            return s.strip()

        try:
            extracted = extract_json(content)
            return json.loads(clean_json(extracted))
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

    Only includes fields actually needed for evaluation:
    - question_id: To map scores back to database
    - question_type: MCQ vs Text vs Coding (different scoring rules)
    - question_text: The question being asked
    - correct_answer: To compare candidate's answer
    - expected_answer_points: For HR/text evaluation
    - evaluation_criteria: Scoring guidance
    - points: Max points for this question
    - candidate_answer: What candidate submitted
    - options: For MCQ to show correct answer text

    Args:
        attempt: AssessmentAttempt model instance
        quiz_answers: List of AssessmentQuizAns model instances

    Returns:
        Dictionary formatted for the scoring agent
    """
    questions = []

    for q in quiz_answers:
        # Debug: Log coding question answers
        if q.question_type == "coding":
            print(f"[SCORING] Building input for coding question {q.id}:")
            print(f"[SCORING]   candidate_code_submission: {q.candidate_code_submission[:100] if q.candidate_code_submission else 'None'}")
            print(f"[SCORING]   candidate_code_language: {q.candidate_code_language}")

        # Core fields needed for evaluation
        question_data = {
            "question_id": str(q.id),
            "round_type": q.round_type,
            "question_type": q.question_type,
            "question_text": q.question_text,
            "correct_answer": q.correct_answer,
            "points": q.points or 10,
            "candidate_answer": {
                "text_response": q.candidate_answer_text,
                "selected_options": q.candidate_selected_options,
                "code_submission": q.candidate_code_submission,
                "test_results": q.candidate_test_results,
            },
        }

        # Add evaluation guidance if available
        if q.expected_answer_points:
            question_data["expected_answer_points"] = q.expected_answer_points
        if q.evaluation_criteria:
            question_data["evaluation_criteria"] = q.evaluation_criteria

        # Add MCQ options (needed to show correct answer text in feedback)
        if q.options:
            question_data["options"] = q.options

        # Add coding test cases if available (for correctness evaluation)
        if q.question_type == "coding" and q.test_cases:
            question_data["test_cases"] = q.test_cases

        questions.append(question_data)

    return {
        "attempt_id": str(attempt.id),
        "questions": questions,
    }


def build_assessment_config_for_scoring(assessment, passing_threshold: float = 70.0) -> Dict[str, Any]:
    """
    Build assessment config for scoring from database model.

    Only includes fields actually needed for evaluation:
    - experience_level: For difficulty calibration (strict for senior, lenient for junior)
    - passing_score_percent: For pass/fail determination

    Args:
        assessment: Assessment model instance
        passing_threshold: Minimum score to pass (default 70%)

    Returns:
        Dictionary formatted for the scoring agent
    """
    # Get experience level from assessment or JD if available
    experience_level = "mid"  # default
    jd = assessment.job_description

    # First check assessment's jd_experience_level field
    if assessment.jd_experience_level:
        exp_level = assessment.jd_experience_level.lower()
        if exp_level in ["junior", "entry", "fresher"]:
            experience_level = "junior"
        elif exp_level in ["mid", "intermediate"]:
            experience_level = "mid"
        elif exp_level in ["senior"]:
            experience_level = "senior"
        elif exp_level in ["lead", "principal", "staff", "expert", "architect", "management"]:
            experience_level = "lead"
    # Fallback to JD experience_min if available
    elif jd and jd.experience_min is not None:
        exp_min = jd.experience_min
        if exp_min <= 2:
            experience_level = "junior"
        elif exp_min <= 5:
            experience_level = "mid"
        elif exp_min <= 8:
            experience_level = "senior"
        else:
            experience_level = "lead"

    return {
        "experience_level": experience_level,
        "passing_score_percent": passing_threshold,
    }
