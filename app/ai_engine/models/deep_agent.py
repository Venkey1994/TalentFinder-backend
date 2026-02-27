"""DeepAgent (LangChain) wrapper for AI Interview — drop-in replacement for AgnoInterviewAgent."""

import json
import re
from typing import AsyncIterator, Optional, List, Dict, Any

from langchain_groq import ChatGroq
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage

from app.ai_engine.prompts import (
    build_evaluation_prompt,
    build_evaluator_turn_prompt,
    build_interview_summary_prompt,
    build_sentiment_turn_prompt,
)


class DeepInterviewAgent:
    """
    LangChain DeepAgent wrapper for the interview pipeline.

    Drop-in replacement for AgnoInterviewAgent — same 3 public methods,
    same signatures, same return types. Uses ChatGroq (LangChain) instead
    of Agno's Agent + Groq model.
    """

    def __init__(
        self,
        groq_api_key: str,
        model_id: str = "llama-3.3-70b-versatile",
        max_tokens: int = 300,
        temperature: float = 0.7,
    ):
        self.groq_api_key = groq_api_key
        self.model_id = model_id
        self.max_tokens = max_tokens
        self.temperature = temperature

    def _create_llm(
        self,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> ChatGroq:
        """Create a ChatGroq LLM instance with the given overrides."""
        return ChatGroq(
            model=self.model_id,
            api_key=self.groq_api_key,
            max_tokens=max_tokens or self.max_tokens,
            temperature=temperature if temperature is not None else self.temperature,
        )

    def _build_messages(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> list:
        """Convert conversation_history dicts to LangChain message objects."""
        messages = []

        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))

        for msg in conversation_history:
            role = msg["role"]
            content = msg["content"]
            if role == "user":
                messages.append(HumanMessage(content=content))
            elif role == "assistant":
                messages.append(AIMessage(content=content))
            elif role == "system":
                messages.append(SystemMessage(content=content))

        return messages

    async def stream_response(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """Stream LLM response tokens via LangChain ChatGroq."""
        llm = self._create_llm()
        messages = self._build_messages(conversation_history, system_prompt)

        async for chunk in llm.astream(messages):
            if chunk.content:
                yield chunk.content

    async def evaluate_turn(
        self,
        question: str,
        response: str,
        position: str = "",
        experience_level: str = "",
    ) -> Dict[str, Any]:
        """Lightweight per-turn evaluation — fire-and-forget background call.

        Uses low max_tokens and temperature for fast, deterministic scoring.
        Returns {topic, score, strength, one_line_note}.
        """
        llm = self._create_llm(max_tokens=150, temperature=0.2)

        system_msg = SystemMessage(content=(
            "You are a concise interview evaluator. "
            "Return ONLY valid JSON, no other text."
        ))

        eval_prompt = build_evaluator_turn_prompt(
            question=question,
            response=response,
            position=position,
            experience_level=experience_level,
        )

        result = await llm.ainvoke([system_msg, HumanMessage(content=eval_prompt)])
        parsed = self._parse_json_response(result.content)

        # Ensure required fields have defaults
        return {
            "topic": parsed.get("topic", "general"),
            "score": parsed.get("score", 3),
            "strength": parsed.get("strength", "average"),
            "one_line_note": parsed.get("one_line_note", ""),
        }

    async def analyze_sentiment(
        self,
        question: str,
        response: str,
        turn_number: int = 0,
        previous_sentiment: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """Lightweight per-turn sentiment analysis — fire-and-forget background call.

        Uses low max_tokens and temperature for fast, deterministic analysis.
        Returns {confidence, nervousness, engagement, dominant_emotion, brief_note}.
        """
        llm = self._create_llm(max_tokens=150, temperature=0.2)

        system_msg = SystemMessage(content=(
            "You are a concise emotional intelligence analyst. "
            "Analyze the candidate's emotional state from their interview response. "
            "Return ONLY valid JSON, no other text."
        ))

        sentiment_prompt = build_sentiment_turn_prompt(
            question=question,
            response=response,
            turn_number=turn_number,
            previous_sentiment=previous_sentiment,
        )

        result = await llm.ainvoke([system_msg, HumanMessage(content=sentiment_prompt)])
        parsed = self._parse_json_response(result.content)

        # Ensure required fields have defaults
        return {
            "confidence": parsed.get("confidence", 3),
            "nervousness": parsed.get("nervousness", 3),
            "engagement": parsed.get("engagement", 3),
            "dominant_emotion": parsed.get("dominant_emotion", "neutral"),
            "brief_note": parsed.get("brief_note", ""),
        }

    async def evaluate_response(
        self,
        question: str,
        response: str,
        position: str = "",
        round_type: str = "general",
        experience_level: str = "",
    ) -> Dict[str, Any]:
        """Evaluate a candidate's response.

        The evaluator determines what dimensions matter based on the
        question itself — no hardcoded criteria per round type.
        """
        llm = self._create_llm(max_tokens=400, temperature=0.3)

        system_msg = SystemMessage(content=(
            "You are an expert interview evaluator. Evaluate the candidate's "
            "response objectively based on the criteria provided. "
            "Return ONLY valid JSON, no other text."
        ))

        eval_prompt = build_evaluation_prompt(
            question=question,
            response=response,
            position=position,
            round_type=round_type,
            experience_level=experience_level,
        )

        result = await llm.ainvoke([system_msg, HumanMessage(content=eval_prompt)])
        return self._parse_json_response(result.content)

    async def generate_interview_summary(
        self,
        position: str,
        experience_level: str,
        candidate_name: str = "",
        round_scores: list = None,
        total_questions: int = 0,
        duration_minutes: float = 0,
        jd_skills: list = None,
        candidate_skills: list = None,
    ) -> Dict[str, Any]:
        """Generate post-interview summary with hiring recommendation."""
        llm = self._create_llm(max_tokens=600, temperature=0.3)

        system_msg = SystemMessage(content=(
            "You are a senior hiring manager evaluating interview performance. "
            "Provide an objective, thorough assessment based on the data provided. "
            "Return ONLY valid JSON, no other text."
        ))

        summary_prompt = build_interview_summary_prompt(
            position=position,
            experience_level=experience_level,
            candidate_name=candidate_name,
            round_scores=round_scores or [],
            total_questions=total_questions,
            duration_minutes=duration_minutes,
            jd_skills=jd_skills,
            candidate_skills=candidate_skills,
        )

        result = await llm.ainvoke([system_msg, HumanMessage(content=summary_prompt)])
        return self._parse_json_response(result.content)

    def _parse_json_response(self, content: str) -> Dict[str, Any]:
        """Parse JSON from LLM response, handling common formatting issues."""
        if not content:
            return {"error": "Empty response", "raw": ""}

        # Try direct parse first
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass

        # Try extracting JSON from markdown code blocks
        json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', content)
        if json_match:
            try:
                return json.loads(json_match.group(1))
            except json.JSONDecodeError:
                pass

        # Try finding JSON object in the text
        brace_match = re.search(r'\{[\s\S]*\}', content)
        if brace_match:
            try:
                return json.loads(brace_match.group(0))
            except json.JSONDecodeError:
                pass

        return {"error": "Failed to parse evaluation", "raw": content}
