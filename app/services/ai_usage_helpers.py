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

# Module-level cache for sync model pricing (Celery workers can't access app.state)
_sync_model_registry: Optional[dict] = None


def _get_sync_model_registry(admin_url: str) -> dict:
    """Fetch and cache model registry for sync contexts."""
    global _sync_model_registry
    if _sync_model_registry is not None:
        return _sync_model_registry
    try:
        import httpx
        resp = httpx.get(f"{admin_url.rstrip('/')}/external/ai-usage/models", timeout=5.0)
        if resp.status_code < 300:
            data = resp.json()
            models = data if isinstance(data, list) else data.get("models", [])
            _sync_model_registry = {m["name"]: m for m in models if "name" in m}
        else:
            _sync_model_registry = {}
    except Exception:
        _sync_model_registry = {}
    return _sync_model_registry


def _compute_cost_sync(rec: AIUsageRecord, admin_url: str) -> None:
    """Compute cost from model registry for sync records."""
    if rec.cost > 0 or rec.is_error:
        return
    # Try async tracker first (available in FastAPI process)
    tracker = get_tracker()
    if tracker:
        tracker._compute_cost(rec)
        return
    # Fallback: fetch registry directly (Celery)
    registry = _get_sync_model_registry(admin_url)
    model_info = registry.get(rec.model_name)
    if not model_info:
        return
    input_tokens = rec.input_tokens or 0
    output_tokens = rec.output_tokens or 0
    # Per-1K pricing
    input_cost_1k = model_info.get("input_cost_per_1k") or model_info.get("input_cost_per_1k_tokens")
    output_cost_1k = model_info.get("output_cost_per_1k") or model_info.get("output_cost_per_1k_tokens")
    if input_cost_1k is not None and output_cost_1k is not None:
        rec.cost = round((input_tokens * float(input_cost_1k) / 1000) + (output_tokens * float(output_cost_1k) / 1000), 8)
        return
    # Per-token pricing
    input_cpt = model_info.get("input_cost_per_token")
    output_cpt = model_info.get("output_cost_per_token")
    if input_cpt is not None and output_cpt is not None:
        rec.cost = round((input_tokens * float(input_cpt)) + (output_tokens * float(output_cpt)), 8)
        return
    # Flat rate
    flat_rate = model_info.get("cost_per_1k_tokens")
    if flat_rate is not None:
        rec.cost = round((input_tokens + output_tokens) * float(flat_rate) / 1000, 8)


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
        _compute_cost_sync(rec, admin_url)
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
