"""Streaming LLM client for Groq and OpenAI."""

import os
import json
import time
from typing import AsyncIterator, Literal, Optional, List, Dict, Any
from dataclasses import dataclass

from app.ai_engine.prompts import FOLLOW_UP_PROMPT, EVALUATION_PROMPT
from app.services.ai_usage_helpers import track_interview_llm


@dataclass
class LLMConfig:
    """LLM configuration."""
    provider: Literal["groq", "openai"]
    model: str
    max_tokens: int = 300
    temperature: float = 0.7


class StreamingLLM:
    """
    Streaming LLM client supporting Groq and OpenAI.

    Streams tokens for low-latency response generation.
    """

    def __init__(
        self,
        provider: Literal["groq", "openai"] = "groq",
        groq_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
        groq_model: str = "llama-3.3-70b-versatile",
        openai_model: str = "gpt-4o",
        max_tokens: int = 300,
        temperature: float = 0.7,
        system_prompt: str = "",
    ):
        self.provider = provider
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.system_prompt = system_prompt

        # Set by message_handler for AI usage tracking
        self.session_id: Optional[str] = None
        self.tenant_id: Optional[str] = None

        if provider == "groq":
            from groq import AsyncGroq
            api_key = groq_api_key or os.environ.get("GROQ_API_KEY")
            if not api_key:
                raise ValueError("GROQ_API_KEY not provided")
            self.client = AsyncGroq(api_key=api_key)
            self.model = groq_model
        else:
            from openai import AsyncOpenAI
            api_key = openai_api_key or os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise ValueError("OPENAI_API_KEY not provided")
            self.client = AsyncOpenAI(api_key=api_key)
            self.model = openai_model

    async def stream_response(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """Stream LLM response tokens."""
        messages = [
            {"role": "system", "content": system_prompt or self.system_prompt}
        ] + conversation_history

        if self.provider == "groq":
            async for token in self._stream_groq(messages):
                yield token
        else:
            async for token in self._stream_openai(messages):
                yield token

    async def _stream_groq(self, messages: List[Dict[str, Any]]) -> AsyncIterator[str]:
        """Stream from Groq API."""
        stream = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            stream=True,
        )

        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    async def _stream_openai(self, messages: List[Dict[str, Any]]) -> AsyncIterator[str]:
        """Stream from OpenAI API."""
        stream = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            stream=True,
        )

        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    async def generate_follow_up(
        self,
        last_response: str,
        conversation_history: List[Dict[str, Any]],
    ) -> AsyncIterator[str]:
        """Generate a follow-up question based on the last response."""
        follow_up_prompt = FOLLOW_UP_PROMPT.format(last_response=last_response)

        messages = [
            {"role": "system", "content": self.system_prompt},
            *conversation_history,
            {"role": "user", "content": follow_up_prompt},
        ]

        if self.provider == "groq":
            async for token in self._stream_groq(messages):
                yield token
        else:
            async for token in self._stream_openai(messages):
                yield token

    async def evaluate_response(
        self,
        question: str,
        response: str,
    ) -> Dict[str, Any]:
        """Evaluate a candidate's response (non-streaming)."""
        eval_prompt = EVALUATION_PROMPT.format(question=question, response=response)

        messages = [
            {"role": "system", "content": "You are an interview response evaluator. Return only valid JSON."},
            {"role": "user", "content": eval_prompt},
        ]

        _start = time.time()
        if self.provider == "groq":
            result = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=200,
                temperature=0.3,
            )
        else:
            result = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=200,
                temperature=0.3,
            )

        content = result.choices[0].message.content
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model,
                eval_prompt, content or "",
                int((time.time() - _start) * 1000),
            )
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"error": "Failed to parse evaluation", "raw": content}
