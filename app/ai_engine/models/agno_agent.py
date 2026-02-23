"""Agno Agent wrapper for AI Interview — drop-in replacement for StreamingLLM."""

import json
import re
from typing import AsyncIterator, Optional, List, Dict, Any

from agno.agent import Agent, RunEvent
from agno.models.groq import Groq
from agno.models.message import Message

from app.ai_engine.prompts import (
    build_evaluation_prompt,
    build_interview_summary_prompt,
)


class AgnoInterviewAgent:
    """
    Agno Agent wrapper for the interview pipeline.

    No tool calls — the agent is fully autonomous. It receives all data
    (JD, resume, config) via the system prompt and conducts the interview
    as a natural conversation. The system only sends time milestone messages.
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

    def _create_agent(
        self,
        system_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> Agent:
        """Create an Agno Agent with Groq model."""
        return Agent(
            model=Groq(
                id=self.model_id,
                api_key=self.groq_api_key,
                max_tokens=max_tokens or self.max_tokens,
                temperature=temperature if temperature is not None else self.temperature,
            ),
            instructions=system_prompt,
            markdown=False,
        )

    async def stream_response(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """Stream LLM response tokens via Agno Agent."""
        agent = self._create_agent(
            system_prompt=system_prompt or "",
        )

        messages = [
            Message(role=msg["role"], content=msg["content"])
            for msg in conversation_history
        ]

        async for event in agent.arun(input=messages, stream=True, stream_events=True):
            if event.event == RunEvent.run_content:
                if event.content:
                    yield event.content

    async def evaluate_response(
        self,
        question: str,
        response: str,
        position: str = "",
        round_type: str = "general",
        experience_level: str = "",
    ) -> Dict[str, Any]:
        """Evaluate a candidate's response autonomously.

        The evaluator determines what dimensions matter based on the
        question itself — no hardcoded criteria per round type.
        """
        agent = self._create_agent(
            system_prompt=(
                "You are an expert interview evaluator. Evaluate the candidate's "
                "response objectively based on the criteria provided. "
                "Return ONLY valid JSON, no other text."
            ),
            max_tokens=400,
            temperature=0.3,
        )

        eval_prompt = build_evaluation_prompt(
            question=question,
            response=response,
            position=position,
            round_type=round_type,
            experience_level=experience_level,
        )
        result = await agent.arun(input=eval_prompt, stream=False)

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
        agent = self._create_agent(
            system_prompt=(
                "You are a senior hiring manager evaluating interview performance. "
                "Provide an objective, thorough assessment based on the data provided. "
                "Return ONLY valid JSON, no other text."
            ),
            max_tokens=600,
            temperature=0.3,
        )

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
        result = await agent.arun(input=summary_prompt, stream=False)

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
