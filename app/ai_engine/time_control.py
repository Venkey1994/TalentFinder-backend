"""
Time Control Engine (AIU55, AIU56)
Manages all timing for timed mode AI interviews.
"""
import asyncio
from datetime import datetime, timedelta
from typing import Optional, Callable
from dataclasses import dataclass, field
from enum import Enum


class TimerStatus(str, Enum):
    NOT_STARTED = "not_started"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    EXPIRED = "expired"


@dataclass
class ClusterTimeAllocation:
    cluster_id: str
    cluster_name: str
    allocated_seconds: int
    consumed_seconds: int = 0
    question_count: int = 0
    questions_asked: int = 0

    @property
    def remaining_seconds(self) -> int:
        return max(0, self.allocated_seconds - self.consumed_seconds)

    @property
    def is_exhausted(self) -> bool:
        return self.consumed_seconds >= self.allocated_seconds


@dataclass
class InterviewTimeStructure:
    """
    Pre-interview time plan (AIU56).
    Generated from rounds_config before interview starts.
    Immutable once interview begins.
    """
    total_duration_seconds: int
    buffer_seconds: int  # 120 default for transitions
    clusters: list = field(default_factory=list)  # list[ClusterTimeAllocation]

    @classmethod
    def from_rounds_config(cls, rounds_config: list, buffer_seconds: int = 120) -> 'InterviewTimeStructure':
        """Build time structure from interview rounds_config"""
        clusters = []
        total_allocated = 0
        for round_cfg in rounds_config:
            if not round_cfg.get('enabled', True):
                continue
            duration_min = round_cfg.get('duration_minutes', 0)
            allocated_sec = duration_min * 60
            total_allocated += allocated_sec
            clusters.append(ClusterTimeAllocation(
                cluster_id=round_cfg.get('type', ''),
                cluster_name=round_cfg.get('type', '').replace('_', ' ').title(),
                allocated_seconds=allocated_sec,
                question_count=round_cfg.get('planned_questions', 0),
            ))
        # total_duration_seconds is the BASE duration only. The buffer is tracked
        # separately and activated after the base expires — it must not inflate
        # the session's total timer upfront (that caused the interview to behave
        # like it started at 35 min instead of 30).
        return cls(
            total_duration_seconds=total_allocated,
            buffer_seconds=buffer_seconds,
            clusters=clusters,
        )

    def validate(self) -> list:
        """Returns list of validation errors"""
        errors = []
        cluster_total = sum(c.allocated_seconds for c in self.clusters)
        if cluster_total != self.total_duration_seconds:
            errors.append(
                f"Cluster total {cluster_total}s "
                f"!= base total {self.total_duration_seconds}s"
            )
        return errors

    def to_dict(self) -> dict:
        return {
            'total_duration_seconds': self.total_duration_seconds,
            'buffer_seconds': self.buffer_seconds,
            'clusters': [
                {
                    'cluster_id': c.cluster_id,
                    'cluster_name': c.cluster_name,
                    'allocated_seconds': c.allocated_seconds,
                    'consumed_seconds': c.consumed_seconds,
                    'question_count': c.question_count,
                    'questions_asked': c.questions_asked,
                }
                for c in self.clusters
            ]
        }


class TimeControlEngine:
    """
    Central time control for timed mode (AIU55).
    Non-pausable by candidate. Continues through disconnections.
    """

    def __init__(
        self,
        time_structure: InterviewTimeStructure,
        on_question_expire: Optional[Callable] = None,
        on_interview_expire: Optional[Callable] = None,
        on_warning: Optional[Callable] = None,
    ):
        self.structure = time_structure
        self.on_question_expire = on_question_expire
        self.on_interview_expire = on_interview_expire
        self.on_warning = on_warning

        self.session_start: Optional[datetime] = None
        self.question_start: Optional[datetime] = None
        self.current_question_seconds: int = 120  # default 2 min
        self.current_cluster_index: int = 0
        self._question_timer_task: Optional[asyncio.Task] = None
        self._global_timer_task: Optional[asyncio.Task] = None
        self._warning_sent: bool = False

    def start_session(self):
        self.session_start = datetime.utcnow()
        self._global_timer_task = asyncio.create_task(self._global_timer_loop())

    def start_question(self, duration_seconds: int = 120):
        """Start per-question timer. Non-pausable."""
        self.question_start = datetime.utcnow()
        self.current_question_seconds = duration_seconds
        self._warning_sent = False
        if self._question_timer_task:
            self._question_timer_task.cancel()
        self._question_timer_task = asyncio.create_task(
            self._question_timer_loop(duration_seconds)
        )

    def end_question(self) -> int:
        """End current question, return seconds consumed"""
        if not self.question_start:
            return 0
        consumed = int((datetime.utcnow() - self.question_start).total_seconds())
        if self._question_timer_task:
            self._question_timer_task.cancel()
        # Deduct from current cluster
        current_cluster = self._get_current_cluster()
        if current_cluster:
            current_cluster.consumed_seconds += consumed
            current_cluster.questions_asked += 1
        return consumed

    def get_session_remaining_seconds(self) -> int:
        if not self.session_start:
            return self.structure.total_duration_seconds
        elapsed = int((datetime.utcnow() - self.session_start).total_seconds())
        return max(0, self.structure.total_duration_seconds - elapsed)

    def get_question_remaining_seconds(self) -> int:
        if not self.question_start:
            return self.current_question_seconds
        elapsed = int((datetime.utcnow() - self.question_start).total_seconds())
        return max(0, self.current_question_seconds - elapsed)

    def get_current_cluster_remaining(self) -> int:
        cluster = self._get_current_cluster()
        if not cluster:
            return 0
        return cluster.remaining_seconds

    def advance_cluster(self):
        self.current_cluster_index += 1

    def handle_mhs_overflow(self) -> int:
        """
        AIU61: Borrow time from NHS then HR if MHS runs over.
        Returns additional seconds borrowed.
        """
        borrowed = 0
        mhs_cluster = next(
            (c for c in self.structure.clusters if 'must_have' in c.cluster_id), None
        )
        nhs_cluster = next(
            (c for c in self.structure.clusters if 'nice_to_have' in c.cluster_id), None
        )
        hr_cluster = next(
            (c for c in self.structure.clusters if c.cluster_id == 'hr'), None
        )

        if not mhs_cluster:
            return 0

        # Try borrowing from NHS first (max 300 seconds = 5 min)
        if nhs_cluster and nhs_cluster.remaining_seconds > 60:
            borrow_from_nhs = min(300, nhs_cluster.remaining_seconds - 60)
            nhs_cluster.allocated_seconds -= borrow_from_nhs
            mhs_cluster.allocated_seconds += borrow_from_nhs
            borrowed += borrow_from_nhs

        # Fallback: borrow from HR (max 180 seconds = 3 min)
        if borrowed < 300 and hr_cluster and hr_cluster.remaining_seconds > 60:
            still_needed = 300 - borrowed
            borrow_from_hr = min(180, min(still_needed, hr_cluster.remaining_seconds - 60))
            hr_cluster.allocated_seconds -= borrow_from_hr
            mhs_cluster.allocated_seconds += borrow_from_hr
            borrowed += borrow_from_hr

        return borrowed

    def _get_current_cluster(self) -> Optional[ClusterTimeAllocation]:
        if 0 <= self.current_cluster_index < len(self.structure.clusters):
            return self.structure.clusters[self.current_cluster_index]
        return None

    async def _question_timer_loop(self, duration_seconds: int):
        warning_at = duration_seconds - 30
        try:
            await asyncio.sleep(warning_at)
            if not self._warning_sent and self.on_warning:
                self._warning_sent = True
                await self.on_warning(30)
            await asyncio.sleep(30)
            if self.on_question_expire:
                await self.on_question_expire()
        except asyncio.CancelledError:
            pass

    async def _global_timer_loop(self):
        try:
            await asyncio.sleep(self.structure.total_duration_seconds)
            if self.on_interview_expire:
                await self.on_interview_expire()
        except asyncio.CancelledError:
            pass

    def to_state_dict(self) -> dict:
        return {
            'session_start': self.session_start.isoformat() if self.session_start else None,
            'session_remaining_seconds': self.get_session_remaining_seconds(),
            'question_remaining_seconds': self.get_question_remaining_seconds(),
            'current_cluster_index': self.current_cluster_index,
            'time_structure': self.structure.to_dict(),
        }
