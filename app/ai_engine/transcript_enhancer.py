"""
Transcript Enhancer — Dynamic, context-aware LLM-based ASR correction.

Uses GPT-4o-mini to contextually fix technical terms, proper nouns,
abbreviations, and domain-specific jargon misrecognized by ASR.

Context-first approach:
- The LAST INTERVIEWER QUESTION is the strongest signal — it tells you
  what domain/topic the candidate is responding about.
- JD skills + candidate skills tell you what terms to expect.
- Recent candidate answers provide conversational continuity.
- Full LLM knowledge catches everything else.

Pipeline: ASR → LLM Enhancement → Interviewer LLM
"""

import asyncio
from typing import List, Optional

from openai import AsyncOpenAI
from app.config import settings

_BASE_SYSTEM_PROMPT = """You are a speech-to-text post-processor for a live technical interview. Your ONLY job is to fix ASR (Automatic Speech Recognition) errors in the transcript.

RULES:
1. Preserve the candidate's original meaning, sentence structure, and tone EXACTLY
2. Do NOT add, remove, or rephrase words beyond correcting ASR errors
3. Do NOT add punctuation or capitalization unless it's part of a technical term
4. If the transcript has no ASR errors, return it UNCHANGED
5. Return ONLY the corrected text — no explanations, no quotes, no prefixes
6. For non-English or code-mixed speech (e.g. Tamil + English), preserve the non-English words as-is and only fix the technical/English terms within them

CONTEXT-FIRST CORRECTION STRATEGY:

Your #1 tool for correction is CONTEXT — understanding WHAT is being discussed right now.

STEP 1: READ THE CONTEXT
- Look at the LAST INTERVIEWER QUESTION — this tells you what topic the candidate is answering about (databases? CI/CD? frontend? cloud? etc.)
- Look at the RECENT CANDIDATE ANSWERS — this tells you what technologies the candidate has been talking about
- Look at the JOB POSITION and SKILLS LIST — this tells you the domain of the interview

STEP 2: USE CONTEXT TO INTERPRET THE TRANSCRIPT
Every garbled/misheard word should be interpreted IN THE CONTEXT of the current discussion:
- If the interviewer just asked about "database experience" and the candidate says "post gray" → that's "PostgreSQL" (context: databases)
- If the interviewer asked about "deployment" and the candidate says "docket compose" → that's "Docker Compose" (context: deployment)
- If the conversation is about CI/CD and the candidate says "jen kins" → that's "Jenkins" (context: CI/CD)
- If discussing cloud and the candidate says "easy two" → that's "EC2" (context: cloud/AWS)
- If discussing state management and the candidate says "read ducks" → that's "Redux" (context: frontend state)

STEP 3: APPLY CORRECTION TECHNIQUES
Once you understand the context, use these to match garbled words to real terms:
1. PHONETIC — What real tech term SOUNDS LIKE this word when spoken aloud?
2. FUZZY — What real tech term is CLOSE to this word (extra/missing/wrong letters)?
3. SPLIT/JOINED — Did ASR split one term into multiple words or merge multiple terms?
4. ACRONYMS — Did ASR spell out letters separately instead of as an acronym?

STEP 4: NO LIMITS ON WHAT YOU CAN CORRECT
- If the term is in the skills list → correct it (high priority)
- If the term is NOT in the skills list but IS a real technology/tool/concept → STILL correct it
- Use your full knowledge of every programming language, framework, library, tool, cloud service, database, methodology, certification, company, and CS concept that exists
- The skills list is a HINT, not a boundary

IMPORTANT: Only correct when you are confident the candidate intended a real technical term. If a word is genuinely a normal English word used in its normal sense, do NOT force-correct it into a tech term."""

# Singleton client — initialized lazily
_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
    return _client


def _build_context_prompt(
    position: str = "",
    jd_skills: Optional[List[str]] = None,
    candidate_skills: Optional[List[str]] = None,
    last_interviewer_question: str = "",
    recent_candidate_answers: Optional[List[str]] = None,
) -> str:
    """Build a dynamic system prompt enriched with interview context."""
    parts = [_BASE_SYSTEM_PROMPT]

    context_sections = []

    # Last interviewer question — THE strongest context signal
    if last_interviewer_question:
        context_sections.append(
            f"LAST INTERVIEWER QUESTION (this is what the candidate is responding to — "
            f"use this to understand what topic/domain they are talking about):\n"
            f'"{last_interviewer_question}"'
        )

    # Recent candidate answers — conversational continuity
    if recent_candidate_answers:
        answers_text = "\n".join(
            f'  - "{a}"' for a in recent_candidate_answers
        )
        context_sections.append(
            f"RECENT CANDIDATE ANSWERS (previous things the candidate said — "
            f"they may continue discussing the same technologies):\n{answers_text}"
        )

    # Position
    if position:
        context_sections.append(f"JOB POSITION: {position}")

    # Skills — high-priority reference terms
    all_skills = []
    if jd_skills:
        all_skills.extend(jd_skills)
    if candidate_skills:
        all_skills.extend(candidate_skills)

    if all_skills:
        seen = set()
        unique_skills = []
        for s in all_skills:
            if s.lower() not in seen:
                seen.add(s.lower())
                unique_skills.append(s)
        context_sections.append(
            f"EXPECTED SKILLS (high-priority terms — but do NOT limit corrections to only these):\n"
            f"{', '.join(unique_skills)}"
        )

    if context_sections:
        parts.append(
            "INTERVIEW CONTEXT:\n" + "\n\n".join(context_sections)
        )

    return "\n\n".join(parts)


async def enhance_transcript(
    text: str,
    position: str = "",
    jd_skills: Optional[List[str]] = None,
    candidate_skills: Optional[List[str]] = None,
    last_interviewer_question: str = "",
    recent_candidate_answers: Optional[List[str]] = None,
) -> str:
    """Enhance ASR transcript using context-aware LLM correction.

    Args:
        text: Raw ASR transcript to enhance.
        position: Job position title (e.g. "Senior Backend Engineer").
        jd_skills: Skills from the job description.
        candidate_skills: Skills the candidate has mentioned/claimed.
        last_interviewer_question: The most recent question Linda asked
            — strongest context signal for what the candidate is responding to.
        recent_candidate_answers: Last 1-2 candidate answers for continuity.

    Returns corrected text. If enhancement fails, returns original.
    """
    if not text or not text.strip():
        return text

    system_prompt = _build_context_prompt(
        position=position,
        jd_skills=jd_skills,
        candidate_skills=candidate_skills,
        last_interviewer_question=last_interviewer_question,
        recent_candidate_answers=recent_candidate_answers,
    )

    try:
        client = _get_client()
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                ],
                temperature=0,
                max_tokens=500,
            ),
            timeout=3.0,  # Hard 3s timeout — don't delay the interview
        )
        result = response.choices[0].message.content.strip()
        # Safety: reject empty, wildly longer (hallucinated additions), or too short
        # (LLM "collapsed" real words — e.g. "I work with post grey SQL" → "I work with PostgreSQL"
        # is fine, but "I have been working for five years" → "five years" is NOT a correction)
        if not result:
            return text
        if len(result) > len(text) * 2:
            print(f"[Enhancer] Rejected — too long ({len(result)} > {len(text)*2}): '{result[:60]}'")
            return text
        if len(result) < len(text) * 0.5:
            print(f"[Enhancer] Rejected — too short ({len(result)} < {len(text)*0.5:.0f}): '{text[:60]}' → '{result[:60]}'")
            return text

        # Safety: if the enhanced text shares almost no words with the original,
        # the LLM hallucinated a replacement instead of correcting ASR errors.
        # Only check for longer texts (>= 6 words) where overlap is meaningful.
        # Short texts (e.g. "post gray sequel" → "PostgreSQL") are naturally
        # low-overlap due to phonetic corrections — let those through.
        # The prompt-echo filter in message_handler catches short hallucinations.
        orig_words = set(text.lower().split())
        result_words = set(result.lower().split())
        if len(orig_words) >= 6 and result_words:
            overlap = len(orig_words & result_words) / max(len(orig_words), len(result_words))
            if overlap <= 0.3:
                print(f"[Enhancer] Rejected — too different ({overlap:.0%} overlap): '{text[:60]}' → '{result[:60]}'")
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
