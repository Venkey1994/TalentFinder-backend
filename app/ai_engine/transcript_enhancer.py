"""
Transcript Enhancer — LLM-based ASR correction.

Uses GPT-4o-mini to contextually fix technical terms, proper nouns,
abbreviations, and domain-specific jargon misrecognized by ASR.

Pipeline: ASR → LLM Enhancement → Interviewer LLM
"""

import asyncio

from openai import AsyncOpenAI
from app.config import settings

_LLM_SYSTEM_PROMPT = """You are a speech-to-text post-processor for technical interviews. Your ONLY job is to fix ASR (Automatic Speech Recognition) errors in the transcript.

RULES:
1. Fix misspelled/misheard technical terms (programming languages, frameworks, tools, databases, cloud services, design patterns, etc.)
2. Fix broken acronyms and abbreviations (e.g. "A P I" → "API", "J W T" → "JWT")
3. Fix proper nouns of technologies (e.g. "post gress" → "PostgreSQL", "coober netties" → "Kubernetes")
4. Preserve the candidate's original meaning, sentence structure, and tone EXACTLY
5. Do NOT add, remove, or rephrase words beyond correcting ASR errors
6. Do NOT add punctuation or capitalization unless it's part of a technical term (e.g. "MongoDB", "GraphQL")
7. If the transcript has no ASR errors, return it UNCHANGED
8. Return ONLY the corrected text — no explanations, no quotes, no prefixes

EXAMPLES:
Input: "I used bb net and see sharp for backend development"
Output: "I used VB.NET and C# for backend development"

Input: "we deployed on coober netties with doctor containers"
Output: "we deployed on Kubernetes with Docker containers"

Input: "I built rest a p i using fast a p i framework"
Output: "I built REST API using FastAPI framework"

Input: "I have experience in machine learning with tensor flow"
Output: "I have experience in machine learning with TensorFlow"

Input: "naan React use pannuven frontend ku"
Output: "naan React use pannuven frontend ku"
"""

# Singleton client — initialized lazily
_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
    return _client


async def enhance_transcript(text: str) -> str:
    """Enhance ASR transcript using LLM contextual correction.

    Returns corrected text. If enhancement fails, returns original.
    """
    if not text or not text.strip():
        return text

    try:
        client = _get_client()
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": _LLM_SYSTEM_PROMPT},
                    {"role": "user", "content": text},
                ],
                temperature=0,
                max_tokens=500,
            ),
            timeout=3.0,  # Hard 3s timeout — don't delay the interview
        )
        result = response.choices[0].message.content.strip()
        # Safety: if LLM returns empty or something wildly different length, use original
        if not result or len(result) > len(text) * 2:
            return text

        if result != text:
            print(f"[Enhancer] {text[:80]} → {result[:80]}")

        return result
    except asyncio.TimeoutError:
        print("[Enhancer] LLM enhancement timed out (3s) — using original")
        return text
    except Exception as e:
        print(f"[Enhancer] LLM enhancement failed: {e} — using original")
        return text
