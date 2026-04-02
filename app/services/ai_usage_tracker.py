"""
AI Usage Tracker — reports token/cost/latency data to the Control Plane.

All operations are fire-and-forget: if the CP is unreachable the AI features
continue to work normally.  Records are queued in-memory and flushed in
batches by a background asyncio task.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, List, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# ── Module enum ──────────────────────────────────────────────────────────────

class AIModule(str, Enum):
    JD_GENERATION = "jd_generation"
    RESUME_PARSING = "resume_parsing"
    RESUME_SCORING = "resume_scoring"
    ASSESSMENTS = "assessments"
    AI_INTERVIEWS = "ai_interviews"
    AI_TALENT_MATCH = "ai_talent_match"


# ── Usage record ─────────────────────────────────────────────────────────────

@dataclass
class AIUsageRecord:
    tenant_id: str
    model_name: str
    module: str              # AIModule value
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0        # computed from model registry pricing before sending
    latency_ms: int = 0
    is_error: bool = False
    request_type: str = "chat"   # chat | asr | tts | embedding
    resource_id: Optional[str] = None  # JD id, resume id, session id, etc.


# ── Tracker singleton ───────────────────────────────────────────────────────

class AIUsageTracker:
    """
    Central tracker stored on ``app.state.ai_usage_tracker``.

    * ``record(rec)`` — non-blocking enqueue
    * ``buffer_interview_record(session_id, rec)`` — per-session buffer
    * ``flush_interview_session(session_id)`` — batch-send buffered records
    * Background sender drains the queue and POSTs batches to CP.
    """

    BATCH_SIZE = 100
    FLUSH_INTERVAL = 5.0        # seconds between background flushes
    REQUEST_TIMEOUT = 10.0      # seconds per HTTP call to CP

    def __init__(self, admin_api_url: str):
        self._base_url = admin_api_url.rstrip("/")
        self._queue: asyncio.Queue[AIUsageRecord] = asyncio.Queue()
        self._interview_buffers: Dict[str, List[AIUsageRecord]] = {}
        self._client: Optional[httpx.AsyncClient] = None
        self._sender_task: Optional[asyncio.Task] = None
        self._model_registry: Dict[str, dict] = {}
        self._shutdown_event = asyncio.Event()

    # ── lifecycle ────────────────────────────────────────────────────────

    async def initialize(self) -> None:
        """Create HTTP client, fetch model registry, start background sender."""
        self._client = httpx.AsyncClient(timeout=self.REQUEST_TIMEOUT)
        await self._fetch_model_registry()
        self._sender_task = asyncio.create_task(self._background_sender())
        logger.info("[AI-USAGE] Tracker initialised (CP: %s)", self._base_url)

    async def shutdown(self) -> None:
        """Flush remaining records and tear down."""
        self._shutdown_event.set()
        if self._sender_task:
            # Give the sender a chance to drain
            try:
                await asyncio.wait_for(self._sender_task, timeout=10)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        # Final drain
        await self._drain_queue()
        if self._client:
            await self._client.aclose()
        logger.info("[AI-USAGE] Tracker shut down — all records flushed")

    # ── public API ───────────────────────────────────────────────────────

    def record(self, rec: AIUsageRecord) -> None:
        """Non-blocking enqueue.  Drops silently if queue is full (back-pressure)."""
        self._compute_cost(rec)
        try:
            self._queue.put_nowait(rec)
        except asyncio.QueueFull:
            logger.warning("[AI-USAGE] Queue full — dropping record for %s", rec.module)

    def buffer_interview_record(self, session_id: str, rec: AIUsageRecord) -> None:
        """Store a record in a per-session buffer (sent later as a batch)."""
        self._compute_cost(rec)
        self._interview_buffers.setdefault(session_id, []).append(rec)

    async def flush_interview_session(self, session_id: str) -> None:
        """Batch-send all buffered records for a finished interview session."""
        records = self._interview_buffers.pop(session_id, [])
        if not records:
            return
        await self._send_batch(records)
        logger.info("[AI-USAGE] Flushed %d interview records for session %s", len(records), session_id)

    # ── cost calculation ────────────────────────────────────────────────

    def _compute_cost(self, rec: AIUsageRecord) -> None:
        """Look up model pricing from registry and set rec.cost.

        Supports CP registry fields:
          - input_cost_per_1k / output_cost_per_1k  (per 1K tokens)
          - input_cost_per_token / output_cost_per_token  (per token)
          - cost_per_1k_tokens  (single rate for both input & output)
        Falls back to 0.0 if model not found in registry.
        """
        if rec.cost > 0 or rec.is_error:
            return  # already set or error record — skip

        model_info = self._model_registry.get(rec.model_name)
        if not model_info:
            return

        input_tokens = rec.input_tokens or 0
        output_tokens = rec.output_tokens or 0

        # Try per-1K pricing first (most common)
        input_cost_1k = model_info.get("input_cost_per_1k") or model_info.get("input_cost_per_1k_tokens")
        output_cost_1k = model_info.get("output_cost_per_1k") or model_info.get("output_cost_per_1k_tokens")

        if input_cost_1k is not None and output_cost_1k is not None:
            rec.cost = round(
                (input_tokens * float(input_cost_1k) / 1000)
                + (output_tokens * float(output_cost_1k) / 1000),
                8,
            )
            return

        # Try per-token pricing
        input_cpt = model_info.get("input_cost_per_token")
        output_cpt = model_info.get("output_cost_per_token")

        if input_cpt is not None and output_cpt is not None:
            rec.cost = round(
                (input_tokens * float(input_cpt))
                + (output_tokens * float(output_cpt)),
                8,
            )
            return

        # Try single flat rate
        flat_rate = model_info.get("cost_per_1k_tokens")
        if flat_rate is not None:
            rec.cost = round(
                (input_tokens + output_tokens) * float(flat_rate) / 1000,
                8,
            )
            return

    def get_model_pricing(self, model_name: str) -> Optional[dict]:
        """Return model pricing info from registry (for sync helpers)."""
        return self._model_registry.get(model_name)

    # ── background sender ────────────────────────────────────────────────

    async def _background_sender(self) -> None:
        """Periodically drain the queue and send batches to CP."""
        while not self._shutdown_event.is_set():
            try:
                await asyncio.wait_for(
                    self._shutdown_event.wait(),
                    timeout=self.FLUSH_INTERVAL,
                )
            except asyncio.TimeoutError:
                pass  # normal wakeup
            await self._drain_queue()

    async def _drain_queue(self) -> None:
        batch: List[AIUsageRecord] = []
        while not self._queue.empty():
            try:
                batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
            if len(batch) >= self.BATCH_SIZE:
                await self._send_batch(batch)
                batch = []
        if batch:
            await self._send_batch(batch)

    # ── HTTP helpers ─────────────────────────────────────────────────────

    async def _send_batch(self, records: List[AIUsageRecord]) -> None:
        if not self._client or not records:
            return
        payload = [asdict(r) for r in records]
        try:
            resp = await self._client.post(
                f"{self._base_url}/external/ai-usage/record-batch",
                json={"records": payload},
            )
            if resp.status_code < 300:
                logger.info("[AI-USAGE] Sent batch of %d records to CP", len(records))
            else:
                logger.warning("[AI-USAGE] CP returned %s for batch: %s", resp.status_code, resp.text[:200])
        except Exception as exc:
            logger.warning("[AI-USAGE] Failed to send batch of %d records (CP unreachable): %s", len(records), type(exc).__name__)

    async def _fetch_model_registry(self) -> None:
        if not self._client:
            return
        try:
            resp = await self._client.get(f"{self._base_url}/external/ai-usage/models")
            if resp.status_code < 300:
                data = resp.json()
                # Expecting list of model dicts with at least "name"
                models = data if isinstance(data, list) else data.get("models", [])
                self._model_registry = {m["name"]: m for m in models if "name" in m}
                logger.info("[AI-USAGE] Loaded %d models from CP registry", len(self._model_registry))
            else:
                logger.warning("[AI-USAGE] Could not fetch model registry: %s", resp.status_code)
        except Exception as exc:
            logger.warning("[AI-USAGE] Failed to fetch model registry (CP unreachable): %s", type(exc).__name__)


# ── Module-level helper to get the tracker from app state ────────────────────

def get_tracker() -> Optional[AIUsageTracker]:
    """Return the tracker singleton, or None if tracking is disabled."""
    try:
        # Import at call time to avoid circular imports
        from app.main import app
        return getattr(app.state, "ai_usage_tracker", None)
    except Exception:
        return None
