"""
Convenience helpers that create AIUsageRecord objects and enqueue them.

Each helper is a thin wrapper — safe to call even when tracking is disabled
(the ``get_tracker()`` call returns None and the function silently returns).
"""

from __future__ import annotations

import logging
from typing import Optional

from app.services.ai_usage_tracker import AIModule, AIUsageRecord, get_tracker

logger = logging.getLogger(__name__)

# ── Token estimation ─────────────────────────────────────────────────────────

def _estimate_tokens(text: str) -> int:
    """Rough estimate: ~1 token per 4 characters."""
    return max(1, len(text) // 4) if text else 0


# ── OpenAI chat completions (non-streaming) ──────────────────────────────────

async def track_openai_chat(
    tenant_id: str,
    module: AIModule,
    response,  # openai ChatCompletion object
    model: str,
    latency_ms: int,
    resource_id: Optional[str] = None,
    is_error: bool = False,
) -> None:
    tracker = get_tracker()
    if not tracker:
        return
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
    output_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
    tracker.record(AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=module,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
        is_error=is_error,
        request_type="chat",
        resource_id=str(resource_id) if resource_id else None,
    ))


# ── Gemini (google-generativeai) ─────────────────────────────────────────────

async def track_gemini(
    tenant_id: str,
    module: AIModule,
    response,  # google.generativeai GenerateContentResponse
    model: str,
    latency_ms: int,
    resource_id: Optional[str] = None,
    is_error: bool = False,
) -> None:
    tracker = get_tracker()
    if not tracker:
        return
    meta = getattr(response, "usage_metadata", None)
    input_tokens = getattr(meta, "prompt_token_count", 0) if meta else 0
    output_tokens = getattr(meta, "candidates_token_count", 0) if meta else 0
    tracker.record(AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=module,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
        is_error=is_error,
        request_type="chat",
        resource_id=str(resource_id) if resource_id else None,
    ))


# ── Streaming (char-based estimation) ────────────────────────────────────────

async def track_streaming(
    tenant_id: str,
    module: AIModule,
    model: str,
    input_text: str,
    output_text: str,
    latency_ms: int,
    resource_id: Optional[str] = None,
    is_error: bool = False,
) -> None:
    tracker = get_tracker()
    if not tracker:
        return
    tracker.record(AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=module,
        input_tokens=_estimate_tokens(input_text),
        output_tokens=_estimate_tokens(output_text),
        latency_ms=latency_ms,
        is_error=is_error,
        request_type="chat",
        resource_id=str(resource_id) if resource_id else None,
    ))


# ── Interview helpers (buffered per session) ─────────────────────────────────

def track_interview_asr(
    session_id: str,
    tenant_id: str,
    model: str,
    audio_duration_secs: float,
) -> None:
    """Estimate ~25 tokens/sec of audio for ASR (Whisper-class models)."""
    tracker = get_tracker()
    if not tracker:
        return
    tokens = max(1, int(audio_duration_secs * 25))
    tracker.buffer_interview_record(session_id, AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=AIModule.AI_INTERVIEWS,
        input_tokens=tokens,
        output_tokens=0,
        request_type="asr",
        resource_id=session_id,
    ))


def track_interview_tts(
    session_id: str,
    tenant_id: str,
    model: str,
    text: str,
) -> None:
    """Estimate ~1 token per 4 chars for TTS."""
    tracker = get_tracker()
    if not tracker:
        return
    tokens = _estimate_tokens(text)
    tracker.buffer_interview_record(session_id, AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=AIModule.AI_INTERVIEWS,
        input_tokens=tokens,
        output_tokens=0,
        request_type="tts",
        resource_id=session_id,
    ))


def track_interview_llm(
    session_id: str,
    tenant_id: str,
    model: str,
    input_text: str,
    output_text: str,
    latency_ms: int = 0,
) -> None:
    """Estimate tokens for LLM chat during interviews."""
    tracker = get_tracker()
    if not tracker:
        return
    tracker.buffer_interview_record(session_id, AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=AIModule.AI_INTERVIEWS,
        input_tokens=_estimate_tokens(input_text),
        output_tokens=_estimate_tokens(output_text),
        latency_ms=latency_ms,
        request_type="chat",
        resource_id=session_id,
    ))


# ── Error-only record (any module) ──────────────────────────────────────────

async def track_error(
    tenant_id: str,
    module: AIModule,
    model: str,
    latency_ms: int = 0,
    resource_id: Optional[str] = None,
) -> None:
    tracker = get_tracker()
    if not tracker:
        return
    tracker.record(AIUsageRecord(
        tenant_id=str(tenant_id),
        model_name=model,
        module=module,
        is_error=True,
        latency_ms=latency_ms,
        request_type="chat",
        resource_id=str(resource_id) if resource_id else None,
    ))


# ── Synchronous helpers (for Celery / sync contexts) ─────────────────────────

def track_openai_chat_sync(
    tenant_id: str,
    module: AIModule,
    response,  # openai ChatCompletion object
    model: str,
    latency_ms: int,
    resource_id: Optional[str] = None,
) -> None:
    """Sync version of track_openai_chat — direct HTTP POST to CP.

    Used by Celery tasks and other sync code paths where the async tracker
    is not available.  Fails silently on error.
    """
    try:
        from app.config import settings as _settings
        admin_url = getattr(_settings, "ADMIN_API_URL", None)
        if not admin_url:
            return
        import httpx
        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
        output_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
        rec = AIUsageRecord(
            tenant_id=str(tenant_id),
            model_name=model,
            module=module,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            request_type="chat",
            resource_id=str(resource_id) if resource_id else None,
        )
        from dataclasses import asdict
        httpx.post(
            f"{admin_url.rstrip('/')}/external/ai-usage/record",
            json=asdict(rec),
            timeout=5.0,
        )
    except Exception:
        logger.debug("[AI-USAGE] Sync tracking failed (non-critical)", exc_info=True)


def track_error_sync(
    tenant_id: str,
    module: AIModule,
    model: str,
    latency_ms: int = 0,
    resource_id: Optional[str] = None,
) -> None:
    """Sync version of track_error — direct HTTP POST to CP."""
    try:
        from app.config import settings as _settings
        admin_url = getattr(_settings, "ADMIN_API_URL", None)
        if not admin_url:
            return
        import httpx
        from dataclasses import asdict
        rec = AIUsageRecord(
            tenant_id=str(tenant_id),
            model_name=model,
            module=module,
            is_error=True,
            latency_ms=latency_ms,
            request_type="chat",
            resource_id=str(resource_id) if resource_id else None,
        )
        httpx.post(
            f"{admin_url.rstrip('/')}/external/ai-usage/record",
            json=asdict(rec),
            timeout=5.0,
        )
    except Exception:
        logger.debug("[AI-USAGE] Sync error tracking failed (non-critical)", exc_info=True)
