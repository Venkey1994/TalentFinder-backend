"""
AI Agent for generating candidate insights from Tech and Coding rounds.
Uses OpenAI GPT-4o-mini to analyze candidate responses and provide:
- Interview Strengths
- Interview Weaknesses
- Training Modules Needed
- Suggested Courses
"""

import json
import logging
import asyncio
import time
from typing import Dict, Optional
from openai import OpenAI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models.assessment import AssessmentQuizAns, AssessmentResult, AssessmentAttempt
from app.services.ai_usage_helpers import track_openai_chat_sync
from app.services.ai_usage_tracker import AIModule

logger = logging.getLogger(__name__)


class CandidateInsightsAgent:
    """
    AI Agent to generate comprehensive candidate insights
    from Technical and Coding round responses only.
    """

    def __init__(self, openai_api_key: str):
        """Initialize the agent with OpenAI API key."""
        self.client = OpenAI(api_key=openai_api_key)
        self.model = "gpt-4o-mini"
        self.tenant_id = None
        self.resource_id = None

    async def generate_insights(
        self,
        db: AsyncSession,
        attempt_id: str,
        result_id: Optional[str] = None
    ) -> Dict[str, str]:
        """
        Generate AI insights for a candidate based on their Tech and Coding round responses.

        Args:
            db: Database session
            attempt_id: Assessment attempt ID
            result_id: Assessment result ID (optional, for updating existing result)

        Returns:
            Dictionary with insights: {
                "interview_strength": str,
                "interview_weakness": str,
                "interview_training_modules": str,
                "interview_training_suggestion": str
            }
        """
        try:
            # Fetch all quiz answers for Tech and Coding rounds only (exclude HR)
            result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt_id,
                    AssessmentQuizAns.round_type.in_(["technical", "coding"])
                )
                .order_by(
                    AssessmentQuizAns.round_order,
                    AssessmentQuizAns.question_order
                )
            )
            quiz_answers = result.scalars().all()

            if not quiz_answers:
                logger.warning(f"No Tech/Coding quiz answers found for attempt {attempt_id}")
                return self._get_empty_insights()

            # Build chat history from questions and answers
            chat_history = self._build_chat_history(quiz_answers)

            # Generate insights using OpenAI
            self.resource_id = str(attempt_id)
            insights = await self._call_openai(chat_history)

            # Update the AssessmentResult with insights
            if result_id:
                await self._update_result_with_insights(db, result_id, insights)

            return insights

        except Exception as e:
            logger.error(f"Error generating candidate insights: {str(e)}", exc_info=True)
            return self._get_empty_insights()

    def _build_chat_history(self, quiz_answers) -> list:
        """
        Build a structured chat history from quiz answers.
        Includes only Technical and Coding rounds.
        """
        chat_history = []

        for qa in quiz_answers:
            question_entry = {
                "round": qa.round_type,
                "question_type": qa.question_type,
                "difficulty": qa.difficulty,
                "question": qa.question_text,
                "candidate_answer": None,
                "score": None,
                "feedback": None
            }

            # Add candidate's answer
            if qa.question_type == "coding":
                question_entry["candidate_answer"] = qa.candidate_code_submission
                question_entry["language"] = qa.candidate_code_language
                question_entry["test_results"] = qa.candidate_test_results
            elif qa.question_type in ["mcq", "single_choice", "multiple_choice"]:
                question_entry["candidate_answer"] = qa.candidate_selected_options
                question_entry["correct_answer"] = qa.correct_answer
            else:
                question_entry["candidate_answer"] = qa.candidate_answer_text

            # Add scoring info
            question_entry["score"] = float(qa.score) if qa.score else None
            question_entry["is_correct"] = qa.is_correct
            question_entry["feedback"] = qa.feedback
            question_entry["time_taken_seconds"] = qa.time_taken_seconds

            chat_history.append(question_entry)

        return chat_history

    async def _call_openai(self, chat_history: list) -> Dict[str, str]:
        """
        Call OpenAI GPT-4o-mini to analyze the chat history and generate insights.
        """
        system_prompt = """You are an expert technical interviewer analyzing candidate performance from Technical and Coding assessment rounds.

Analyze the provided chat history and return a JSON object with these exact keys:
- Overall_Strengths: Concise summary of the candidate's technical strengths (2-3 sentences)
- Overall_Weakness: Concise summary of areas where the candidate struggled (2-3 sentences)
- Need_Training_In: Specific technical areas/skills where training is needed (comma-separated)
- Suggested_Courses: Recommended courses, certifications, or learning resources (comma-separated)

Focus on:
- Technical problem-solving ability
- Coding skills and code quality
- Understanding of core concepts
- Communication and reasoning
- Time management

Be concise, professional, and actionable. Ensure the response is valid JSON."""

        try:
            _start = time.time()
            response = await asyncio.to_thread(
                self.client.chat.completions.create,
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(chat_history, default=str)}
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
                max_completion_tokens=1000
            )
            if self.tenant_id:
                track_openai_chat_sync(self.tenant_id, AIModule.ASSESSMENTS, response, self.model, int((time.time() - _start) * 1000), resource_id=self.resource_id)

            content = response.choices[0].message.content or "{}"
            raw_output = json.loads(content)

            # Convert to standard format
            insights = {
                "interview_strength": self._to_string(raw_output.get("Overall_Strengths", "")),
                "interview_weakness": self._to_string(raw_output.get("Overall_Weakness", "")),
                "interview_training_modules": self._to_string(raw_output.get("Need_Training_In", "")),
                "interview_training_suggestion": self._to_string(raw_output.get("Suggested_Courses", ""))
            }

            logger.info(f"Generated insights: {insights}")
            return insights

        except Exception as e:
            logger.error(f"OpenAI API call failed: {str(e)}", exc_info=True)
            return self._get_empty_insights()

    def _to_string(self, value) -> str:
        """Convert value to string, handling lists and None."""
        if isinstance(value, list):
            return ", ".join(str(item) for item in value)
        return str(value) if value else ""

    async def _update_result_with_insights(
        self,
        db: AsyncSession,
        result_id: str,
        insights: Dict[str, str]
    ):
        """Update AssessmentResult with generated insights."""
        try:
            result_query = await db.execute(
                select(AssessmentResult)
                .where(AssessmentResult.id == result_id)
            )
            result = result_query.scalar_one_or_none()

            if result:
                # Update candidate_insights JSONB field
                current_insights = result.candidate_insights or {}
                current_insights.update(insights)
                result.candidate_insights = current_insights

                # Mark the JSONB field as modified (important for SQLAlchemy to detect changes)
                from sqlalchemy.orm import attributes
                attributes.flag_modified(result, 'candidate_insights')

                await db.commit()
                await db.refresh(result)
                logger.info(f"Updated result {result_id} with insights and committed to database")
            else:
                logger.warning(f"Result {result_id} not found")
                raise ValueError(f"Result {result_id} not found")

        except Exception as e:
            logger.error(f"Error updating result with insights: {str(e)}", exc_info=True)
            await db.rollback()
            raise  # Re-raise to let caller know persistence failed

    def _get_empty_insights(self) -> Dict[str, str]:
        """Return empty insights structure."""
        return {
            "interview_strength": "",
            "interview_weakness": "",
            "interview_training_modules": "",
            "interview_training_suggestion": ""
        }
