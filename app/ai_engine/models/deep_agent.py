"""DeepAgent (OpenAI) wrapper for AI Interview — uses AsyncOpenAI directly for low-latency streaming."""

import json
import re
import time
from typing import AsyncIterator, Optional, List, Dict, Any

from openai import AsyncOpenAI

from app.ai_engine.schemas import EvaluatorResult, EvaluatorResultFlexible
from app.ai_engine.prompts import (
    build_evaluation_prompt,
    build_evaluator_turn_prompt,
    build_hr_evaluator_turn_prompt,
    build_flexible_evaluator_turn_prompt,
    build_batch_analysis_prompt,
    build_long_answer_summary_prompt,
    build_interview_summary_prompt,
    build_sentiment_turn_prompt,
    build_clarification_intent_prompt,
    build_narrative_insight_prompt,
)
from app.services.ai_usage_helpers import track_interview_llm


class DeepInterviewAgent:
    """
    OpenAI gpt-4o-mini based interview agent.

    Uses AsyncOpenAI directly (no LangChain wrapper) for minimal latency
    during real-time voice streaming. Same 3 public methods as before:
    stream_response, evaluate_response, generate_interview_summary.
    """

    def __init__(
        self,
        openai_api_key: str,
        model_id: str = "gpt-4o-mini",
        max_tokens: int = 300,
        temperature: float = 0.7,
        # Legacy Groq params accepted but ignored
        groq_api_key: str = None,
        **kwargs,
    ):
        self.client = AsyncOpenAI(api_key=openai_api_key)
        self.model_id = model_id
        self.max_tokens = max_tokens
        self.temperature = temperature
        # Set by message_handler for AI usage tracking
        self.session_id: Optional[str] = None
        self.tenant_id: Optional[str] = None

    def _build_messages(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> list:
        """Convert conversation_history dicts to OpenAI message format."""
        messages = []

        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        for msg in conversation_history:
            role = msg.get("role")
            content = msg.get("content", "")
            if role in ("user", "assistant", "system"):
                messages.append({"role": role, "content": content})

        return messages

    async def stream_response(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """Stream LLM response tokens via OpenAI streaming API."""
        messages = self._build_messages(conversation_history, system_prompt)

        stream = await self.client.chat.completions.create(
            model=self.model_id,
            messages=messages,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            stream=True,
        )

        async for chunk in stream:
            delta = chunk.choices[0].delta
            if delta.content:
                yield delta.content

    async def get_response(
        self,
        conversation_history: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
    ) -> str:
        """Get a single non-streaming LLM response.

        Used for flexible mode question regeneration — called only when the
        initial streamed question fails a relevance check.
        """
        messages = self._build_messages(conversation_history, system_prompt)
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=messages,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            stream=False,
        )
        return result.choices[0].message.content or ""

    async def evaluate_turn(
        self,
        question: str,
        response: str,
        position: str = "",
        experience_level: str = "",
        known_skills: list | None = None,
    ) -> EvaluatorResult:
        """Lightweight per-turn evaluation — used by both timed (sequential) and background paths.

        Uses low max_tokens and temperature for fast, deterministic scoring.
        Returns a validated EvaluatorResult Pydantic model.
        """
        eval_prompt = build_evaluator_turn_prompt(
            question=question,
            response=response,
            position=position,
            experience_level=experience_level,
            known_skills=known_skills or [],
        )

        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise interview evaluator. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": eval_prompt},
            ],
            max_tokens=150,
            temperature=0.2,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                eval_prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)

        return EvaluatorResult(
            topic=parsed.get("topic", "general") or "general",
            score=max(1, min(5, int(parsed.get("score", 4)))),
            strength=parsed.get("strength", "average") if parsed.get("strength") in ("strong", "average", "weak") else "average",
            one_line_note=parsed.get("one_line_note", ""),
        )

    async def evaluate_turn_hr(
        self,
        question: str,
        response: str,
        position: str = "",
        experience_level: str = "",
        hr_topics: list | None = None,
    ) -> EvaluatorResult:
        """HR-specific per-turn evaluation — fire-and-forget background call.

        Uses a tailored prompt that scores communication quality, self-awareness,
        and motivation rather than technical knowledge. The LLM identifies which
        HR topic was addressed and assigns a 1-5 score that drives topic coverage
        levels — no hardcoded count thresholds.
        Returns a validated EvaluatorResult Pydantic model.
        """
        eval_prompt = build_hr_evaluator_turn_prompt(
            question=question,
            response=response,
            position=position,
            experience_level=experience_level,
            hr_topics=hr_topics or [],
        )

        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise HR interview evaluator. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": eval_prompt},
            ],
            max_tokens=150,
            temperature=0.2,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                eval_prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)

        return EvaluatorResult(
            topic=parsed.get("topic", "general") or "general",
            score=max(1, min(5, int(parsed.get("score", 4)))),
            strength=parsed.get("strength", "average") if parsed.get("strength") in ("strong", "average", "weak") else "average",
            one_line_note=parsed.get("one_line_note", ""),
        )

    async def evaluate_turn_flexible(
        self,
        question: str,
        response: str,
        position: str = "",
        experience_level: str = "",
        known_skills: list | None = None,
    ) -> EvaluatorResultFlexible:
        """Extended per-turn evaluation for flexible/conversational mode.

        Returns a validated EvaluatorResultFlexible Pydantic model with all base
        fields PLUS:
        - alignment (1-5): how aligned the response is with the question topic
        - is_complete (bool): whether the response addressed the key aspects
        - missing_aspects (str): brief note on what was missing (empty if complete)

        Only called in flexible mode — fixed/timed mode uses evaluate_turn() instead.
        """
        eval_prompt = build_flexible_evaluator_turn_prompt(
            question=question,
            response=response,
            position=position,
            experience_level=experience_level,
            known_skills=known_skills or [],
        )

        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise interview evaluator. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": eval_prompt},
            ],
            max_tokens=300,
            temperature=0.2,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                eval_prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)

        # Parse additional_skills: [{"skill": str, "score": float}]
        raw_additional = parsed.get("additional_skills") or []
        additional_skills = []
        if isinstance(raw_additional, list):
            for entry in raw_additional:
                if isinstance(entry, dict) and entry.get("skill"):
                    try:
                        additional_skills.append({
                            "skill": str(entry["skill"]),
                            "score": max(0.0, min(10.0, float(entry.get("score", 0.0)))),
                        })
                    except (ValueError, TypeError):
                        pass

        return EvaluatorResultFlexible(
            topic=parsed.get("topic", "general") or "general",
            # Score is 0–10 (document spec for conversational mode)
            score=max(0.0, min(10.0, float(parsed.get("score", 5.0)))),
            strength=parsed.get("strength", "average") if parsed.get("strength") in ("strong", "average", "weak") else "average",
            one_line_note=parsed.get("one_line_note", ""),
            alignment=max(1, min(5, int(parsed.get("alignment", 4)))),
            is_complete=bool(parsed.get("is_complete", True)),
            missing_aspects=parsed.get("missing_aspects", ""),
            next_action=(
                parsed.get("next_action", "move_next_skill")
                if parsed.get("next_action") in ("deepen", "simplify", "refocus", "move_next_skill", "continue_same_skill")
                else "move_next_skill"
            ),
            next_depth=(
                parsed.get("next_depth", "same")
                if parsed.get("next_depth") in ("higher", "lower", "same")
                else "same"
            ),
            target_skill=parsed.get("target_skill", "") or "",
            target_cluster=parsed.get("target_cluster", "") or "",
            additional_skills=additional_skills,
        )

    async def analyze_batch_flexible(
        self,
        batch_text: str,
        question: str,
        known_skills: list | None = None,
        position: str = "",
    ) -> Dict[str, Any]:
        """Lightweight LLM analysis of a single ~350-char batch from a long candidate answer.

        AC2 (Long Answer Handling): each batch is sent to the LLM immediately and
        analyzed concurrently with other batches via asyncio.gather() — without
        waiting for the full response to be transcribed.

        Returns {"skills": [...], "intent": "answer|clarification|question|off_topic"}.
        Only called in flexible mode — never in fixed/timed mode.
        """
        prompt = build_batch_analysis_prompt(
            batch_text=batch_text,
            question=question,
            known_skills=known_skills or [],
        )
        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise interview evaluator. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=80,
            temperature=0.1,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)
        return {
            "skills": parsed.get("skills", []),
            "intent": parsed.get("intent", "answer"),
        }

    async def summarize_long_answer_batches(
        self,
        full_answer: str,
        question: str,
        batch_results: list,
        known_skills: list | None = None,
    ) -> Dict[str, Any]:
        """Summarize a candidate's long answer after all batches are analyzed.

        Called once per long answer in flexible/conversational mode after
        _process_long_answer_batches_flexible() completes. Result is stored in DB.

        Returns:
            {
                "summary": str,
                "key_points": list[str],
                "skills_covered": list[str],
                "quality": "strong|adequate|weak"
            }
        """
        prompt = build_long_answer_summary_prompt(
            full_answer=full_answer,
            question=question,
            batch_results=batch_results,
            known_skills=known_skills or [],
        )
        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise interview evaluator. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=200,
            temperature=0.1,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)
        quality = parsed.get("quality", "adequate")
        if quality not in ("strong", "adequate", "weak"):
            quality = "adequate"
        return {
            "summary": parsed.get("summary", ""),
            "key_points": parsed.get("key_points", []),
            "skills_covered": parsed.get("skills_covered", []),
            "quality": quality,
        }

    async def detect_clarification_intent(
        self,
        text: str,
        question: str,
        known_skills: list | None = None,
    ) -> Dict[str, Any]:
        """Dynamically detect if a candidate utterance is a clarification request.

        Uses LLM classification — no static phrase matching.
        Only called in flexible mode. Never used in fixed/timed mode.

        Returns:
            {
                "is_clarification": bool,
                "type": "question_repetition"|"question_clarification"|"scope"|"example"|"permission"|"question_to_interviewer"|"irrelevant"|"answer",
                "is_relevant": bool  # False for "question_to_interviewer" and "irrelevant"
            }
        """
        prompt = build_clarification_intent_prompt(
            text=text,
            question=question,
            known_skills=known_skills,
        )
        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise intent classifier. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=60,
            temperature=0.1,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)
        return {
            "is_clarification": bool(parsed.get("is_clarification", False)),
            "type": parsed.get("type", "answer"),
            "is_relevant": bool(parsed.get("is_relevant", True)),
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
        sentiment_prompt = build_sentiment_turn_prompt(
            question=question,
            response=response,
            turn_number=turn_number,
            previous_sentiment=previous_sentiment,
        )

        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a concise emotional intelligence analyst. Analyze the candidate's emotional state from their interview response. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": sentiment_prompt},
            ],
            max_tokens=150,
            temperature=0.2,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                sentiment_prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)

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
        """Evaluate a candidate's response."""
        eval_prompt = build_evaluation_prompt(
            question=question,
            response=response,
            position=position,
            round_type=round_type,
            experience_level=experience_level,
        )

        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an expert interview evaluator. Evaluate the candidate's "
                        "response objectively based on the criteria provided. "
                        "Return ONLY valid JSON, no other text."
                    ),
                },
                {"role": "user", "content": eval_prompt},
            ],
            max_tokens=400,
            temperature=0.3,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                eval_prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        return self._parse_json_response(result.choices[0].message.content)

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

        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a senior hiring manager evaluating interview performance. "
                        "Provide an objective, thorough assessment based on the data provided. "
                        "Return ONLY valid JSON, no other text."
                    ),
                },
                {"role": "user", "content": summary_prompt},
            ],
            max_tokens=600,
            temperature=0.3,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                summary_prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        return self._parse_json_response(result.choices[0].message.content)

    async def generate_narrative_insight(
        self,
        candidate_name: str,
        position: str,
        experience_level: str,
        capability_score: float,
        section_scores: dict,
        strengths: list,
        weaknesses: list,
        performance_note: str,
        duration_minutes: float,
    ) -> str:
        """Generate a narrative insight paragraph for the final evaluation report.

        Only called in flexible/conversational mode after _save_interview_results
        has computed scores and strengths/weaknesses. Returns a plain-text 2-3
        sentence summary suitable for display in the recruiter report.
        """
        prompt = build_narrative_insight_prompt(
            candidate_name=candidate_name,
            position=position,
            experience_level=experience_level,
            capability_score=capability_score,
            section_scores=section_scores,
            strengths=strengths,
            weaknesses=weaknesses,
            performance_note=performance_note,
            duration_minutes=duration_minutes,
        )
        _start = time.time()
        result = await self.client.chat.completions.create(
            model=self.model_id,
            messages=[
                {"role": "system", "content": "You are a senior technical recruiter. Return ONLY valid JSON, no other text."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=200,
            temperature=0.4,
        )
        if self.session_id and self.tenant_id:
            track_interview_llm(
                self.session_id, self.tenant_id, self.model_id,
                prompt, result.choices[0].message.content or "",
                int((time.time() - _start) * 1000),
            )
        parsed = self._parse_json_response(result.choices[0].message.content)
        return parsed.get("narrative", "") or ""

    def _parse_json_response(self, content: str) -> Dict[str, Any]:
        """Parse JSON from LLM response, handling common formatting issues."""
        if not content:
            return {"error": "Empty response", "raw": ""}

        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass

        json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', content)
        if json_match:
            try:
                return json.loads(json_match.group(1))
            except json.JSONDecodeError:
                pass

        brace_match = re.search(r'\{[\s\S]*\}', content)
        if brace_match:
            try:
                return json.loads(brace_match.group(0))
            except json.JSONDecodeError:
                pass

        return {"error": "Failed to parse evaluation", "raw": content}
