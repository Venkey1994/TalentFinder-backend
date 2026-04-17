"""Skill Coverage System — AIU28, AIU29, AIU43, AIU52.

Pure algorithmic detection: no external AI calls. Regex-based keyword matching
drives coverage scoring, IDK/vague detection, and state machine transitions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


# ── Enums ─────────────────────────────────────────────────────────────────────


class CoverageState(str, Enum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    COVERED = "covered"
    PARTIALLY_COVERED = "partially_covered"
    SKIPPED = "skipped"
    WEAK = "weak"
    NOT_COVERED_IDK = "not_covered_idk"
    UNCLEAR = "unclear"


# ── Dataclasses ───────────────────────────────────────────────────────────────


@dataclass
class SkillCoverage:
    skill_id: str
    skill_name: str
    cluster_id: str
    state: CoverageState
    score: float  # 0.0–1.0
    questions_asked: int
    last_updated: str
    evidence: list[str]  # matched keywords/concepts

    def to_dict(self) -> dict:
        return {
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "cluster_id": self.cluster_id,
            "state": self.state.value,
            "score": self.score,
            "questions_asked": self.questions_asked,
            "last_updated": self.last_updated,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SkillCoverage":
        return cls(
            skill_id=data["skill_id"],
            skill_name=data["skill_name"],
            cluster_id=data["cluster_id"],
            state=CoverageState(data.get("state", CoverageState.NOT_STARTED.value)),
            score=float(data.get("score", 0.0)),
            questions_asked=int(data.get("questions_asked", 0)),
            last_updated=data.get("last_updated", _utc_now()),
            evidence=list(data.get("evidence", [])),
        )


@dataclass
class ClusterCoverage:
    cluster_id: str
    cluster_name: str
    skills: dict[str, SkillCoverage]
    is_complete: bool
    completion_reason: Optional[str]

    def to_dict(self) -> dict:
        return {
            "cluster_id": self.cluster_id,
            "cluster_name": self.cluster_name,
            "skills": {k: v.to_dict() for k, v in self.skills.items()},
            "is_complete": self.is_complete,
            "completion_reason": self.completion_reason,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ClusterCoverage":
        skills = {
            k: SkillCoverage.from_dict(v)
            for k, v in data.get("skills", {}).items()
        }
        return cls(
            cluster_id=data["cluster_id"],
            cluster_name=data.get("cluster_name", data["cluster_id"]),
            skills=skills,
            is_complete=bool(data.get("is_complete", False)),
            completion_reason=data.get("completion_reason"),
        )


# ── Helpers ───────────────────────────────────────────────────────────────────


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _skill_id(skill_name: str) -> str:
    """Normalise a skill name into a stable identifier."""
    return re.sub(r"[^a-z0-9]+", "_", skill_name.lower()).strip("_")


# ── SkillCoverageMap ──────────────────────────────────────────────────────────


class SkillCoverageMap:
    """Global skill coverage map — maintains state throughout an interview.

    Initialised once from ``rounds_config`` and updated after every candidate
    response.  Serialises to/from plain dicts for JSONB storage.
    """

    def __init__(self, rounds_config: list[dict]) -> None:
        self.clusters: dict[str, ClusterCoverage] = {}
        self._initialize_from_rounds(rounds_config)

    # ── Init ──────────────────────────────────────────────────────────────────

    def _initialize_from_rounds(self, rounds_config: list[dict]) -> None:
        """Parse rounds_config into cluster/skill entries.

        Each round becomes a cluster keyed by its ``round_id`` (or an index-
        based fallback).  Skills come from ``jd_skills`` + ``custom_skills``.
        """
        for idx, round_def in enumerate(rounds_config or []):
            cluster_id = round_def.get("round_id") or round_def.get("id") or f"cluster_{idx}"
            cluster_name = (
                round_def.get("display_name")
                or round_def.get("name")
                or f"Round {idx + 1}"
            )
            all_skills: list[str] = []
            seen: set[str] = set()
            for s in (round_def.get("jd_skills") or []) + (round_def.get("custom_skills") or []):
                if s and s not in seen:
                    all_skills.append(s)
                    seen.add(s)

            skill_entries: dict[str, SkillCoverage] = {}
            for skill_name in all_skills:
                sid = _skill_id(skill_name)
                skill_entries[sid] = SkillCoverage(
                    skill_id=sid,
                    skill_name=skill_name,
                    cluster_id=cluster_id,
                    state=CoverageState.NOT_STARTED,
                    score=0.0,
                    questions_asked=0,
                    last_updated=_utc_now(),
                    evidence=[],
                )

            self.clusters[cluster_id] = ClusterCoverage(
                cluster_id=cluster_id,
                cluster_name=cluster_name,
                skills=skill_entries,
                is_complete=False,
                completion_reason=None,
            )

    # ── Mutation ──────────────────────────────────────────────────────────────

    def update_skill(
        self,
        cluster_id: str,
        skill_id: str,
        score: float,
        evidence: list[str],
        state: Optional[CoverageState] = None,
    ) -> None:
        """Update a single skill's coverage; apply state-machine transitions.

        If ``state`` is not supplied the method derives it from ``score`` and
        the current ``questions_asked`` count.
        """
        cluster = self.clusters.get(cluster_id)
        if cluster is None:
            return
        skill = cluster.skills.get(skill_id)
        if skill is None:
            return

        # Increment question counter
        skill.questions_asked += 1

        # Merge evidence (dedup, keep last 10)
        merged = list(dict.fromkeys(skill.evidence + evidence))
        skill.evidence = merged[-10:]

        # Apply best-score policy — never downgrade a covered skill
        detector = SkillCoverageDetector()
        best_score = max(skill.score, score)
        skill.score = round(best_score, 4)

        # Derive state if not explicitly provided
        if state is not None:
            new_state = state
        else:
            new_state = detector.determine_state(best_score, is_idk=False, questions_asked=skill.questions_asked)

        # State machine: only allow forward transitions
        _order = {
            CoverageState.NOT_STARTED: 0,
            CoverageState.IN_PROGRESS: 1,
            CoverageState.NOT_COVERED_IDK: 1,
            CoverageState.UNCLEAR: 1,
            CoverageState.WEAK: 2,
            CoverageState.PARTIALLY_COVERED: 3,
            CoverageState.COVERED: 4,
            CoverageState.SKIPPED: 4,
        }
        if _order.get(new_state, 0) >= _order.get(skill.state, 0):
            skill.state = new_state

        skill.last_updated = _utc_now()

        # Re-evaluate cluster completion
        is_complete, reason = self.is_cluster_complete(cluster_id)
        cluster.is_complete = is_complete
        cluster.completion_reason = reason if is_complete else None

    # ── Queries ───────────────────────────────────────────────────────────────

    def get_coverage_percentage(self, cluster_id: str) -> float:
        """Return the fraction of skills in a cluster that are fully COVERED.

        Strict version — PARTIALLY_COVERED no longer counts toward the
        completion percentage. A cluster with 80% weakly-covered skills must
        not be treated as done (that previously let Linda jump to Nice-to-Have
        while Must-Have skills still lacked real coverage).
        """
        cluster = self.clusters.get(cluster_id)
        if not cluster or not cluster.skills:
            return 0.0
        countable = {CoverageState.COVERED, CoverageState.SKIPPED}
        covered_count = sum(
            1 for s in cluster.skills.values() if s.state in countable
        )
        return round(covered_count / len(cluster.skills), 4)

    def is_cluster_complete(
        self, cluster_id: str, threshold: float = 0.8
    ) -> tuple[bool, str]:
        """Return ``(is_complete, reason)`` for a cluster.

        A cluster is complete only when:
          • ≥ ``threshold`` of its skills are fully COVERED/SKIPPED, AND
          • no skill remains WEAK / NOT_COVERED_IDK / UNCLEAR / IN_PROGRESS.
        PARTIALLY_COVERED alone is not enough — those skills still need a
        follow-up before the cluster counts as done.
        """
        cluster = self.clusters.get(cluster_id)
        if not cluster or not cluster.skills:
            return False, ""

        skills = list(cluster.skills.values())
        pct = self.get_coverage_percentage(cluster_id)

        blocking_states = {
            CoverageState.NOT_STARTED,
            CoverageState.IN_PROGRESS,
            CoverageState.WEAK,
            CoverageState.NOT_COVERED_IDK,
            CoverageState.UNCLEAR,
            CoverageState.PARTIALLY_COVERED,
        }
        has_blocker = any(s.state in blocking_states for s in skills)

        if pct >= threshold and not has_blocker:
            return True, f"coverage_threshold_{int(threshold * 100)}pct"

        return False, ""

    def get_next_uncovered_skill(self, cluster_id: str) -> Optional[str]:
        """Return the skill_id of the next skill that still needs coverage.

        Priority: NOT_STARTED > IN_PROGRESS > WEAK > PARTIALLY_COVERED.
        Returns ``None`` if all skills are COVERED/SKIPPED.
        """
        cluster = self.clusters.get(cluster_id)
        if not cluster:
            return None
        priority = [
            CoverageState.NOT_STARTED,
            CoverageState.IN_PROGRESS,
            CoverageState.WEAK,
            CoverageState.NOT_COVERED_IDK,
            CoverageState.UNCLEAR,
            CoverageState.PARTIALLY_COVERED,
        ]
        for target_state in priority:
            for sid, skill in cluster.skills.items():
                if skill.state == target_state:
                    return sid
        return None

    def get_cross_coverage_candidates(
        self, response_text: str, current_cluster_id: str
    ) -> list[tuple[str, str]]:
        """Find (cluster_id, skill_id) pairs that the response may cover outside the current cluster.

        Uses simple substring matching of skill_name tokens against the response.
        Returns at most 5 candidates, sorted by name length (longer = more specific).
        """
        text_lower = response_text.lower()
        candidates: list[tuple[str, str, int]] = []  # (cluster_id, skill_id, name_len)

        for cid, cluster in self.clusters.items():
            if cid == current_cluster_id:
                continue
            for sid, skill in cluster.skills.items():
                if skill.state in (CoverageState.COVERED, CoverageState.SKIPPED):
                    continue
                # Match if any word in the skill name appears in the response
                skill_tokens = re.findall(r"[a-z0-9]+", skill.skill_name.lower())
                significant = [t for t in skill_tokens if len(t) >= 3]
                if significant and all(t in text_lower for t in significant):
                    candidates.append((cid, sid, len(skill.skill_name)))

        candidates.sort(key=lambda x: x[2], reverse=True)
        return [(cid, sid) for cid, sid, _ in candidates[:5]]

    # ── Serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        """Serialise to a plain dict suitable for JSONB storage."""
        return {
            "clusters": {cid: c.to_dict() for cid, c in self.clusters.items()}
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SkillCoverageMap":
        """Deserialise from a JSONB-stored dict."""
        instance = cls.__new__(cls)
        instance.clusters = {}
        for cid, cdata in (data.get("clusters") or {}).items():
            instance.clusters[cid] = ClusterCoverage.from_dict(cdata)
        return instance

    def get_ws_update_payload(self) -> dict:
        """Return a dict matching the SkillCoverageUpdateMessage wire format.

        Aggregates all clusters so the frontend coverage panel can show a
        holistic view across rounds.
        """
        covered: list[str] = []
        medium_covered: list[str] = []
        low_covered: list[str] = []
        uncovered: list[str] = []
        nice_to_have: list[str] = []
        total_questions = 0
        questions_asked = 0

        for cluster in self.clusters.values():
            for skill in cluster.skills.values():
                total_questions += 1
                if skill.questions_asked > 0:
                    questions_asked += 1

                if skill.state == CoverageState.COVERED:
                    covered.append(skill.skill_name)
                elif skill.state == CoverageState.PARTIALLY_COVERED:
                    medium_covered.append(skill.skill_name)
                elif skill.state in (CoverageState.WEAK, CoverageState.IN_PROGRESS):
                    low_covered.append(skill.skill_name)
                else:
                    uncovered.append(skill.skill_name)

        return {
            "covered": covered,
            "medium_covered": medium_covered,
            "low_covered": low_covered,
            "uncovered": uncovered,
            "nice_to_have_skills": nice_to_have,
            "total_questions": total_questions,
            "questions_asked": questions_asked,
        }


# ── SkillCoverageDetector ─────────────────────────────────────────────────────


class SkillCoverageDetector:
    """Detects skill coverage from candidate responses using regex/heuristics.

    No external AI calls — purely algorithmic.
    """

    COVERAGE_THRESHOLD = 0.7    # ≥ 0.7 → COVERED
    WEAK_THRESHOLD = 0.4        # < 0.4 → WEAK
    PARTIAL_THRESHOLD = 0.4     # 0.4–0.69 → PARTIALLY_COVERED

    IDK_PHRASES: list[str] = [
        r"i don'?t know",
        r"not sure",
        r"no experience",
        r"haven'?t worked",
        r"never used",
        r"not familiar",
        r"can'?t answer",
        r"no idea",
        r"pass on this",
        r"skip this",
        r"have no (idea|clue|knowledge)",
        r"never heard",
        r"don'?t have (any )?experience",
        r"haven'?t (used|tried|worked with)",
    ]

    VAGUE_PHRASES: list[str] = [
        r"it'?s like",
        r"kind of",
        r"sort of",
        r"basically",
        r"i think it'?s",
        r"something like",
        r"i believe",
        r"i guess",
        r"i'?m not (totally|completely|fully|100%) sure",
        r"more or less",
        r"roughly",
        r"i suppose",
    ]

    # Technical confidence markers that boost the score
    _CONFIDENCE_PHRASES: list[str] = [
        r"i (have|had) (used|implemented|built|designed|worked with)",
        r"in my (experience|project|company|team)",
        r"we (used|built|implemented|deployed|adopted)",
        r"specifically",
        r"for example",
        r"such as",
        r"in practice",
        r"concretely",
        r"the (reason|advantage|trade.?off|benefit)",
    ]

    # Common technical concept tokens (broad set) used by extract_concepts
    _TECH_PATTERN = re.compile(
        r"\b("
        r"api|rest|graphql|grpc|websocket|http|https|tcp|udp|"
        r"sql|nosql|postgres|mysql|mongodb|redis|elasticsearch|kafka|rabbitmq|"
        r"docker|kubernetes|k8s|helm|terraform|ansible|ci|cd|jenkins|github|gitlab|"
        r"python|java|javascript|typescript|golang|rust|c\+\+|scala|kotlin|swift|"
        r"react|angular|vue|next\.?js|node\.?js|django|flask|fastapi|spring|rails|"
        r"aws|azure|gcp|lambda|s3|ec2|cloudfront|bigquery|"
        r"microservice|monolith|event.?driven|cqrs|saga|circuit.?breaker|"
        r"cache|caching|cdn|load.?balanc|shard|partition|replication|"
        r"jwt|oauth|saml|encryption|tls|ssl|"
        r"machine.?learning|deep.?learning|neural|transformer|llm|embedding|"
        r"test|unit.?test|integration.?test|e2e|tdd|bdd|mock|"
        r"async|sync|concurren|thread|coroutine|event.?loop|"
        r"oop|solid|design.?pattern|factory|singleton|observer|strategy"
        r")\b",
        re.IGNORECASE,
    )

    # ── Public API ────────────────────────────────────────────────────────────

    def detect_idk(self, response_text: str) -> bool:
        """Return True if the response signals the candidate doesn't know."""
        text = (response_text or "").lower()
        for pattern in self.IDK_PHRASES:
            if re.search(pattern, text):
                return True
        return False

    def detect_vague(self, response_text: str) -> bool:
        """Return True if the response is dominated by vague/hedging language."""
        text = (response_text or "").lower()
        hits = sum(1 for p in self.VAGUE_PHRASES if re.search(p, text))
        # Vague when ≥ 3 vague-phrase matches or vague:confidence ratio is high
        confidence_hits = sum(1 for p in self._CONFIDENCE_PHRASES if re.search(p, text))
        return hits >= 3 or (hits >= 2 and confidence_hits == 0)

    def calculate_coverage_score(
        self,
        response_text: str,
        skill_name: str,
        skill_keywords: Optional[list[str]] = None,
    ) -> tuple[float, list[str]]:
        """Compute a 0.0–1.0 coverage score and list of matched evidence.

        Scoring breakdown:
          - Keyword matching  (40 %): skill name tokens + optional skill_keywords
          - Response depth    (40 %): word-count heuristic
          - Confidence signal (20 %): presence of confidence-phrase markers
        """
        text = (response_text or "").strip()
        if not text:
            return 0.0, []

        text_lower = text.lower()

        # ── Keyword score (40 %) ───────────────────────────────────────────
        keywords: list[str] = []
        # From skill name
        name_tokens = re.findall(r"[a-z0-9]+", skill_name.lower())
        keywords.extend([t for t in name_tokens if len(t) >= 3])
        # Caller-supplied keywords
        if skill_keywords:
            for kw in skill_keywords:
                keywords.extend(re.findall(r"[a-z0-9]+", kw.lower()))

        keywords = list(dict.fromkeys(keywords))  # dedup, preserve order
        evidence: list[str] = []
        matched = 0
        for kw in keywords:
            if kw in text_lower:
                matched += 1
                evidence.append(kw)

        kw_score = (matched / len(keywords)) if keywords else 0.5

        # ── Depth score (40 %) ────────────────────────────────────────────
        word_count = len(text.split())
        # 0 words → 0.0; 20 words → 0.4; 60 words → 0.8; 100+ words → 1.0
        depth_score = min(1.0, word_count / 100)

        # ── Confidence score (20 %) ───────────────────────────────────────
        confidence_hits = sum(1 for p in self._CONFIDENCE_PHRASES if re.search(p, text_lower))
        confidence_score = min(1.0, confidence_hits / 3)

        # ── Penalise vague / IDK ──────────────────────────────────────────
        idk_penalty = 0.5 if self.detect_idk(text) else 0.0
        vague_penalty = 0.2 if self.detect_vague(text) else 0.0

        raw = (
            0.40 * kw_score
            + 0.40 * depth_score
            + 0.20 * confidence_score
        )
        final = max(0.0, raw - idk_penalty - vague_penalty)
        return round(min(1.0, final), 4), evidence

    def determine_state(
        self, score: float, is_idk: bool, questions_asked: int
    ) -> CoverageState:
        """Map a numeric score and flags to a CoverageState."""
        if is_idk:
            return CoverageState.NOT_COVERED_IDK

        if questions_asked == 0:
            return CoverageState.NOT_STARTED

        if score >= self.COVERAGE_THRESHOLD:
            return CoverageState.COVERED

        if score >= self.PARTIAL_THRESHOLD:
            return CoverageState.PARTIALLY_COVERED

        if score >= self.WEAK_THRESHOLD:
            return CoverageState.WEAK

        # Very low score after ≥ 1 question
        if questions_asked == 1:
            return CoverageState.IN_PROGRESS

        # Multiple attempts, still low → unclear
        if questions_asked >= 2:
            return CoverageState.UNCLEAR

        return CoverageState.IN_PROGRESS

    def extract_concepts(self, response_text: str) -> list[str]:
        """Extract unique technical concept tokens mentioned in the response."""
        matches = self._TECH_PATTERN.findall(response_text or "")
        # Normalise and deduplicate while preserving order
        seen: set[str] = set()
        result: list[str] = []
        for m in matches:
            norm = m.lower()
            if norm not in seen:
                seen.add(norm)
                result.append(norm)
        return result
