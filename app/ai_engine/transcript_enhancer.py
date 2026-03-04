"""
Transcript Enhancer — Two-layer ASR correction system.

Layer 1: Fast regex corrections for the most common ASR misrecognitions.
         Zero latency, runs synchronously.

Layer 2: LLM-based enhancement (GPT-4o-mini) for contextual correction of
         technical terms, proper nouns, abbreviations, and domain-specific
         jargon that regex can't catch.
         Adds ~300-500ms latency but catches everything.

Pipeline: ASR → Regex (Layer 1) → LLM (Layer 2) → Interviewer LLM
"""

import asyncio
import re
from typing import List, Tuple

from openai import AsyncOpenAI
from app.config import settings

# ═══════════════════════════════════════════════════════════════════════
# LAYER 1: Regex-based fast corrections (zero latency)
# ═══════════════════════════════════════════════════════════════════════

_TECH_CORRECTIONS: List[Tuple[str, str]] = [
    # ── .NET family ──
    (r'\bbb\s*\.?\s*net\b', 'VB.NET'),
    (r'\bvv\s*\.?\s*net\b', 'VB.NET'),
    (r'\bvb\s+net\b', 'VB.NET'),
    (r'\bv\s*b\s*\.?\s*net\b', 'VB.NET'),
    (r'\bdot\s*net\b', '.NET'),
    (r'\bASP\s+net\b', 'ASP.NET'),
    (r'\basp\s*\.?\s*net\b', 'ASP.NET'),

    # ── C-family ──
    (r'\bc\s+hash\b', 'C#'),
    (r'\bc\s+sharp\b', 'C#'),
    (r'\bsee\s+sharp\b', 'C#'),
    (r'\bsee\s+hash\b', 'C#'),
    (r'\bc\s+plus\s+plus\b', 'C++'),
    (r'\bsee\s+plus\s+plus\b', 'C++'),

    # ── JavaScript ecosystem ──
    (r'\bjay\s*query\b', 'jQuery'),
    (r'\bj\s+query\b', 'jQuery'),
    (r'\bjay\s+script\b', 'JavaScript'),
    (r'\btype\s+script\b', 'TypeScript'),
    (r'\bnode\s*\.?\s*j\s*s\b', 'Node.js'),
    (r'\bnext\s*\.?\s*j\s*s\b', 'Next.js'),
    (r'\breact\s*\.?\s*j\s*s\b', 'React.js'),

    # ── Common spaced-out acronyms ──
    (r'\ba\s+p\s+i\b', 'API'),
    (r'\ba\s+w\s+s\b', 'AWS'),
    (r'\bs\s+q\s+l\b', 'SQL'),
]

_COMPILED_CORRECTIONS = [
    (re.compile(p, re.IGNORECASE), r) for p, r in _TECH_CORRECTIONS
]


def _regex_enhance(text: str) -> str:
    """Layer 1: Apply fast regex corrections."""
    result = text
    for pattern, replacement in _COMPILED_CORRECTIONS:
        result = pattern.sub(replacement, result)
    return result


# ═══════════════════════════════════════════════════════════════════════
# LAYER 2: LLM-based contextual enhancement (GPT-4o-mini)
# ═══════════════════════════════════════════════════════════════════════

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


async def _llm_enhance(text: str) -> str:
    """Layer 2: Use GPT-4o-mini to contextually fix ASR errors."""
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
        return result
    except asyncio.TimeoutError:
        print("[Enhancer] LLM enhancement timed out (3s) — using regex-only result")
        return text
    except Exception as e:
        print(f"[Enhancer] LLM enhancement failed: {e} — using regex-only result")
        return text


# ═══════════════════════════════════════════════════════════════════════
# PUBLIC API
# ═══════════════════════════════════════════════════════════════════════

async def enhance_transcript(text: str) -> str:
    """Enhance ASR transcript: regex corrections → LLM contextual fix.

    Returns corrected text. If all enhancements fail, returns original.
    """
    if not text or not text.strip():
        return text

    # Layer 1: Fast regex
    result = _regex_enhance(text)

    # Layer 2: LLM contextual fix
    result = await _llm_enhance(result)

    if result != text:
        print(f"[Enhancer] {text[:80]} → {result[:80]}")

    return result
