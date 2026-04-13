"""
Cluster Execution Order (AIU27) and Cluster Completion (AIU34).
Manages the ordered execution of skill clusters in timed mode.
"""
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum


class ClusterStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    COMPLETED = "completed"
    SKIPPED = "skipped"  # time ran out


@dataclass
class ClusterExecution:
    cluster_id: str
    cluster_name: str
    priority: int  # higher = execute first
    skills: list
    must_have_skills: list  # skills that must be covered
    status: ClusterStatus = ClusterStatus.PENDING
    completion_reason: Optional[str] = None  # "coverage_threshold" | "quota_met" | "time_exhausted"
    questions_asked: int = 0
    skills_covered: list = field(default_factory=list)


class ClusterExecutor:
    """
    Manages ordered execution of clusters (AIU27).
    Clusters sorted by priority (descending).
    """

    COVERAGE_THRESHOLD = 0.8  # 80% of skills must be covered

    def __init__(self, rounds_config: list):
        self.clusters = self._build_from_rounds(rounds_config)
        self.current_index = 0

    def _build_from_rounds(self, rounds_config: list) -> list:
        """Build sorted cluster list from rounds_config"""
        clusters = []
        for i, round_cfg in enumerate(rounds_config):
            if not round_cfg.get('enabled', True):
                continue
            topics = round_cfg.get('topics', [])
            weights = round_cfg.get('topic_weights', {})

            # Sort topics by weight (priority)
            sorted_topics = sorted(topics, key=lambda t: weights.get(t, 1), reverse=True)

            clusters.append(ClusterExecution(
                cluster_id=round_cfg.get('type', f'cluster_{i}'),
                cluster_name=round_cfg.get('type', '').replace('_', ' ').title(),
                priority=round_cfg.get('order', i),
                skills=sorted_topics,
                must_have_skills=round_cfg.get('jd_skills', sorted_topics[:3]),  # first 3 are must-have by default
            ))

        # Sort by priority descending (higher priority = execute first)
        clusters.sort(key=lambda c: c.priority, reverse=True)

        # Mark MHS first always
        mhs = [c for c in clusters if 'must_have' in c.cluster_id]
        nhs = [c for c in clusters if 'nice_to_have' in c.cluster_id]
        hr = [c for c in clusters if c.cluster_id == 'hr']
        others = [c for c in clusters if c not in mhs and c not in nhs and c not in hr]

        return mhs + others + nhs + hr

    def get_current_cluster(self) -> Optional[ClusterExecution]:
        active = [c for c in self.clusters if c.status == ClusterStatus.ACTIVE]
        if active:
            return active[0]
        pending = [c for c in self.clusters if c.status == ClusterStatus.PENDING]
        if pending:
            return pending[0]
        return None

    def activate_next_cluster(self) -> Optional[ClusterExecution]:
        """Advance to next pending cluster"""
        # Complete current active
        for c in self.clusters:
            if c.status == ClusterStatus.ACTIVE:
                c.status = ClusterStatus.COMPLETED
                break
        # Activate next pending
        for c in self.clusters:
            if c.status == ClusterStatus.PENDING:
                c.status = ClusterStatus.ACTIVE
                return c
        return None

    def check_cluster_completion(
        self, cluster_id: str, covered_skills: list, time_exhausted: bool = False
    ) -> tuple:
        """
        AIU34: Check if cluster should be marked complete.
        Returns (is_complete, reason)
        """
        cluster = next((c for c in self.clusters if c.cluster_id == cluster_id), None)
        if not cluster:
            return False, ""

        # Time exhausted
        if time_exhausted:
            return True, "time_exhausted"

        # All must-have skills covered
        must_have_covered = all(s in covered_skills for s in cluster.must_have_skills)
        if must_have_covered and cluster.must_have_skills:
            return True, "must_have_skills_covered"

        # 80% of all skills covered
        if len(cluster.skills) > 0:
            coverage_pct = (
                len([s for s in cluster.skills if s in covered_skills]) / len(cluster.skills)
            )
            if coverage_pct >= self.COVERAGE_THRESHOLD:
                return True, "coverage_threshold"

        return False, ""

    def get_section_transition_message(self, next_cluster: ClusterExecution) -> str:
        """AIU40: Generate transition message"""
        return f"Great, let's move on to the next area: {next_cluster.cluster_name}."

    def is_last_cluster(self) -> bool:
        return all(
            c.status in (ClusterStatus.COMPLETED, ClusterStatus.SKIPPED)
            for c in self.clusters[self.current_index + 1:]
        )

    def get_state(self) -> dict:
        return {
            'clusters': [
                {
                    'cluster_id': c.cluster_id,
                    'cluster_name': c.cluster_name,
                    'priority': c.priority,
                    'status': c.status.value,
                    'questions_asked': c.questions_asked,
                    'skills_covered': c.skills_covered,
                    'completion_reason': c.completion_reason,
                }
                for c in self.clusters
            ],
            'current_index': self.current_index,
        }
