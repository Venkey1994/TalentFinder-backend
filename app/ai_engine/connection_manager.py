"""WebSocket connection and session management for AI interviews."""

import asyncio
import re
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from collections import deque
from datetime import datetime

from app.ai_engine.prompts import build_time_message


@dataclass
class InterviewSession:
    """
    Maintains state for a single interview session.

    The agent (Linda) is fully autonomous — she manages rounds, questions,
    follow-ups, and pacing herself. The system's only interventions are:
    1. Time milestone messages (injected into conversation)
    2. Hard stop when max_duration is reached
    """

    session_id: str
    created_at: datetime = field(default_factory=datetime.utcnow)

    # TalentFlow context
    interview_id: Optional[str] = None
    tenant_id: Optional[str] = None
    db_name: Optional[str] = None
    schema_name: Optional[str] = None
    db_host: Optional[str] = None
    db_port: Optional[int] = None

    # Interview context (kept for scoring/evaluation after interview)
    position: str = ""
    experience_level: str = ""
    jd_skills: List[str] = field(default_factory=list)
    special_instructions: str = ""
    candidate_name: str = ""
    candidate_email: str = ""
    candidate_skills: List[str] = field(default_factory=list)

    # Conversation state
    conversation_history: List[Dict[str, Any]] = field(default_factory=list)
    current_question: str = ""
    question_count: int = 0

    # Audio buffering
    audio_buffer: Any = field(default_factory=lambda: deque(maxlen=100))
    current_transcript: str = ""

    # Speaking state
    is_user_speaking: bool = False
    is_ai_speaking: bool = False
    silence_frames: int = 0

    # Pipeline control
    asr_task: Optional[asyncio.Task] = None
    llm_task: Optional[asyncio.Task] = None
    tts_task: Optional[asyncio.Task] = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)

    # Interview closing state
    closing_initiated: bool = False
    closing_reason: Optional[str] = None
    max_questions: int = 10
    max_duration_minutes: int = 20

    # Round config (kept for post-interview scoring, agent manages transitions)
    rounds_config: List[Dict] = field(default_factory=list)

    # Time milestone tracking — system sends these to agent during interview
    _last_progress_minutes: int = 0       # Last progress message sent at N minutes
    _warned_5min: bool = False
    _warned_2min: bool = False
    _time_up_sent: bool = False

    # Evaluation scores (populated after interview ends)
    evaluations: List[Dict[str, Any]] = field(default_factory=list)

    def add_user_message(self, content: str) -> None:
        """Add a user message to conversation history."""
        self.conversation_history.append({
            "role": "user",
            "content": content,
            "timestamp": datetime.utcnow().isoformat(),
        })

    def add_assistant_message(self, content: str) -> None:
        """Add an assistant message to conversation history."""
        self.conversation_history.append({
            "role": "assistant",
            "content": content,
            "timestamp": datetime.utcnow().isoformat(),
        })
        self.current_question = content
        self.question_count += 1

    def add_system_message(self, content: str) -> None:
        """Add a system time message to conversation history.

        These are time milestone messages that the agent reads and uses
        to manage pacing. Never mentioned to the candidate.
        """
        self.conversation_history.append({
            "role": "system",
            "content": content,
            "timestamp": datetime.utcnow().isoformat(),
        })

    def get_messages_for_llm(self) -> List[Dict[str, Any]]:
        """Get conversation history formatted for LLM API.

        Includes system time messages so the agent is aware of time.
        """
        return [
            {"role": msg["role"], "content": msg["content"]}
            for msg in self.conversation_history
        ]

    def cancel_generation(self) -> None:
        """Signal cancellation to all running tasks."""
        self.cancel_event.set()

    def reset_cancel(self) -> None:
        """Reset cancellation event for next turn."""
        self.cancel_event.clear()

    def is_cancelled(self) -> bool:
        """Check if generation is cancelled."""
        return self.cancel_event.is_set()

    def get_elapsed_minutes(self) -> float:
        """Get interview duration in minutes."""
        delta = datetime.utcnow() - self.created_at
        return delta.total_seconds() / 60.0

    def check_time_milestones(self) -> Optional[str]:
        """Check if any time milestone messages should be sent to the agent.

        Returns a time message string or None. Only returns one message
        per call (highest priority first).
        """
        if self.closing_initiated:
            return None

        elapsed = self.get_elapsed_minutes()
        remaining = self.max_duration_minutes - elapsed

        # Priority 1: Time is up — hard stop
        if remaining <= 0 and not self._time_up_sent:
            self._time_up_sent = True
            return build_time_message("time_up")

        # Priority 2: 2-minute warning
        if remaining <= 2 and not self._warned_2min:
            self._warned_2min = True
            return build_time_message("warning_2min")

        # Priority 3: 5-minute warning
        if remaining <= 5 and not self._warned_5min:
            self._warned_5min = True
            return build_time_message("warning_5min")

        # Priority 4: Progress update every 10 minutes
        elapsed_int = int(elapsed)
        if elapsed_int >= 10 and elapsed_int // 10 > self._last_progress_minutes // 10:
            self._last_progress_minutes = elapsed_int
            return build_time_message(
                "progress",
                elapsed=elapsed_int,
                total=self.max_duration_minutes,
            )

        return None

    def check_closing_conditions(self, user_message: str) -> Optional[str]:
        """Check if interview should close. Returns reason or None.

        Only checks hard limits — the agent handles natural ending.
        """
        if self.closing_initiated:
            return None

        # User explicitly wants to end
        closing_phrases = [
            "bye", "goodbye", "good bye", "see you", "take care",
            "end interview", "end this", "lets end", "let's end",
            "close", "terminate", "exit"
        ]
        message_lower = user_message.lower().strip()
        for phrase in closing_phrases:
            pattern = r'\b' + re.escape(phrase) + r'\b'
            if re.search(pattern, message_lower):
                return f"user_phrase: '{phrase}'"

        # Hard question limit
        if self.question_count >= self.max_questions:
            return f"max_questions: {self.max_questions}"

        # Hard time limit
        elapsed = self.get_elapsed_minutes()
        if elapsed >= self.max_duration_minutes:
            return f"time_limit: {elapsed:.1f} minutes"

        return None

    def has_rounds(self) -> bool:
        """Check if this session uses round-based flow."""
        return bool(self.rounds_config)

    def get_enabled_rounds(self) -> List[Dict]:
        """Get list of enabled rounds sorted by order."""
        if not self.rounds_config:
            return []
        return sorted(
            [r for r in self.rounds_config if r.get("enabled", True)],
            key=lambda r: r.get("order", 0),
        )

    def initiate_closing(self, reason: str) -> None:
        """Mark interview as closing."""
        if not self.closing_initiated:
            self.closing_initiated = True
            self.closing_reason = reason
            print(f"[Session {self.session_id}] Closing initiated: {reason}")


class ConnectionManager:
    """Manages WebSocket connections and their associated sessions."""

    def __init__(self):
        self._sessions: Dict[str, InterviewSession] = {}
        self._lock = asyncio.Lock()

    async def create_session(
        self,
        session_id: str,
        max_questions: int = 10,
        max_duration_minutes: int = 20,
        interview_id: str = None,
        tenant_id: str = None,
        db_name: str = None,
        schema_name: str = None,
        db_host: str = None,
        db_port: int = None,
        rounds_config: list = None,
        position: str = "",
        experience_level: str = "",
        jd_skills: list = None,
        special_instructions: str = "",
        candidate_name: str = "",
        candidate_email: str = "",
        candidate_skills: list = None,
    ) -> InterviewSession:
        """Create a new interview session."""
        async with self._lock:
            if session_id in self._sessions:
                await self._cleanup_session(session_id)

            session = InterviewSession(
                session_id=session_id,
                max_questions=max_questions,
                max_duration_minutes=max_duration_minutes,
                interview_id=interview_id,
                tenant_id=tenant_id,
                db_name=db_name,
                schema_name=schema_name,
                db_host=db_host,
                db_port=db_port,
                rounds_config=rounds_config or [],
                position=position,
                experience_level=experience_level,
                jd_skills=jd_skills or [],
                special_instructions=special_instructions,
                candidate_name=candidate_name,
                candidate_email=candidate_email,
                candidate_skills=candidate_skills or [],
            )
            self._sessions[session_id] = session
            return session

    async def get_session(self, session_id: str) -> Optional[InterviewSession]:
        """Get an existing session by ID."""
        return self._sessions.get(session_id)

    async def remove_session(self, session_id: str) -> None:
        """Remove and cleanup a session."""
        async with self._lock:
            await self._cleanup_session(session_id)

    async def _cleanup_session(self, session_id: str) -> None:
        """Internal cleanup helper."""
        if session_id not in self._sessions:
            return

        session = self._sessions[session_id]
        session.cancel_generation()

        for task in [session.asr_task, session.llm_task, session.tts_task]:
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        del self._sessions[session_id]

    def get_active_sessions(self) -> List[str]:
        """Get list of active session IDs."""
        return list(self._sessions.keys())

    def get_session_count(self) -> int:
        """Get number of active sessions."""
        return len(self._sessions)
