"""
Response Analysis Engine (AIU32, AIU47-51, AIU72)
Handles: cross-cluster detection, weak/partial/IDK responses, redundancy, unclear speech.
"""
import re
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum


class ResponseQuality(str, Enum):
    STRONG = "strong"        # score >= 0.7 -> COVERED
    PARTIAL = "partial"      # score 0.4-0.69 -> follow-up
    WEAK = "weak"           # score < 0.4 -> remedial or skip
    IDK = "idk"             # explicit "I don't know"
    UNCLEAR = "unclear"     # confidence < 0.5 or [INAUDIBLE]


@dataclass
class ResponseAnalysis:
    raw_text: str
    quality: ResponseQuality
    score: float
    evidence: list[str]
    is_idk: bool
    is_unclear: bool
    detected_concepts: list[str]
    cross_coverage: list[dict]  # [{"cluster_id": ..., "skill": ..., "score": ...}]
    action: str  # "advance" | "follow_up" | "remedial" | "idk_acknowledge" | "repeat_request"
    action_reason: str


class IDKDetector:
    """AIU51: Detect 'I don't know' responses"""

    PATTERNS = [
        r"\bi don'?t know\b",
        r"\bnot sure\b",
        r"\bno experience\b",
        r"\bhaven'?t worked with\b",
        r"\bnever used\b",
        r"\bnot familiar\b",
        r"\bcan'?t answer\b",
        r"\bno idea\b",
        r"\bpass on this\b",
        r"\bskip this\b",
        r"\bi'?m not aware\b",
        r"\bdon'?t have experience\b",
    ]

    def detect(self, text: str) -> bool:
        text_lower = text.lower().strip()
        # Very short responses are likely IDK
        if len(text_lower.split()) < 5:
            return True
        return any(re.search(p, text_lower) for p in self.PATTERNS)

    def get_acknowledgment(self) -> str:
        return "That's completely fine, let's move on to the next question."


class UnclearSpeechHandler:
    """AIU72: Handle unclear/unintelligible speech"""

    def __init__(self):
        self._repeat_requests: dict[str, int] = {}  # question_id -> count

    def is_unclear(self, transcript: str, confidence: float) -> bool:
        if confidence < 0.5:
            return True
        if "[INAUDIBLE]" in transcript.upper():
            return True
        if len(transcript.strip()) < 3:
            return True
        return False

    def can_request_repeat(self, question_id: str) -> bool:
        return self._repeat_requests.get(question_id, 0) < 1

    def record_repeat_request(self, question_id: str):
        self._repeat_requests[question_id] = self._repeat_requests.get(question_id, 0) + 1

    def get_repeat_prompt(self) -> str:
        return "I didn't quite catch that. Could you please repeat your answer?"

    def get_unclear_acknowledgment(self) -> str:
        return "I'm having trouble hearing you clearly. Let's move on."


class RedundancyChecker:
    """AIU48: Avoid asking redundant questions"""

    def __init__(self):
        self.covered_concepts: list[str] = []
        self._regeneration_counts: dict[str, int] = {}  # skill -> count

    def add_concepts(self, concepts: list[str]):
        self.covered_concepts.extend(c.lower() for c in concepts)

    def is_redundant(self, question: str, skill: str) -> bool:
        question_lower = question.lower()
        overlap = sum(1 for concept in self.covered_concepts if concept in question_lower)
        return overlap >= 3  # 3+ covered concepts = redundant

    def can_regenerate(self, skill: str) -> bool:
        return self._regeneration_counts.get(skill, 0) < 3

    def record_regeneration(self, skill: str):
        self._regeneration_counts[skill] = self._regeneration_counts.get(skill, 0) + 1

    def get_excluded_concepts(self) -> list[str]:
        return self.covered_concepts


class CrossClusterDetector:
    """AIU32: Detect when a response covers skills from other clusters"""

    def detect_cross_coverage(
        self,
        response_text: str,
        current_cluster_id: str,
        all_clusters: dict,  # {cluster_id: {skill_id: {"keywords": [...], "state": ...}}}
        threshold: float = 0.6,
    ) -> list[dict]:
        """
        Returns list of cross-coverage detections:
        [{"cluster_id": ..., "skill_id": ..., "skill_name": ..., "score": ...}]
        """
        detections = []
        response_lower = response_text.lower()

        for cluster_id, skills in all_clusters.items():
            if cluster_id == current_cluster_id:
                continue
            for skill_id, skill_data in skills.items():
                if skill_data.get('state') in ('covered', 'partially_covered'):
                    continue  # already covered
                keywords = skill_data.get('keywords', [skill_data.get('name', '')])
                matches = sum(1 for kw in keywords if kw.lower() in response_lower)
                score = min(1.0, matches / max(len(keywords), 1))
                if score >= threshold:
                    detections.append({
                        'cluster_id': cluster_id,
                        'skill_id': skill_id,
                        'skill_name': skill_data.get('name', skill_id),
                        'score': score,
                    })
        return detections


class PartialAnswerHandler:
    """AIU49: Handle partial answers (score 0.4-0.69)"""

    def __init__(self):
        self._followup_counts: dict[str, int] = {}  # skill -> count

    def needs_followup(self, score: float) -> bool:
        return 0.4 <= score < 0.7

    def can_ask_followup(self, skill_id: str) -> bool:
        return self._followup_counts.get(skill_id, 0) < 1

    def record_followup(self, skill_id: str):
        self._followup_counts[skill_id] = self._followup_counts.get(skill_id, 0) + 1

    def build_followup_context(self, skill_name: str, response_text: str, missing_aspects: list[str] = None) -> str:
        if missing_aspects:
            aspects_str = ", ".join(missing_aspects)
            return f"Could you elaborate more on {aspects_str} in relation to {skill_name}?"
        return f"Could you tell me more about your experience with {skill_name}?"


class WeakAnswerHandler:
    """AIU50: Handle weak answers (score < 0.4)"""

    def __init__(self):
        self._remedial_counts: dict[str, int] = {}

    def get_action(self, skill_id: str, skill_priority: str) -> str:
        """
        MHS: give 1 remedial question
        NHS: move on immediately
        HR: continue (no follow-up)
        """
        if 'must_have' in skill_priority or skill_priority == 'mhs':
            if self._remedial_counts.get(skill_id, 0) < 1:
                return 'remedial'
        return 'advance'

    def record_remedial(self, skill_id: str):
        self._remedial_counts[skill_id] = self._remedial_counts.get(skill_id, 0) + 1

    def build_remedial_prompt(self, skill_name: str) -> str:
        return f"Let me ask that differently — can you give me a simple example of how you've worked with {skill_name}?"


class QuestionSkipHandler:
    """AIU39: Handle candidate question skip requests"""

    MAX_SKIPS = 3

    def __init__(self):
        self.skip_count = 0
        self.skipped_questions: list[dict] = []

    def can_skip(self) -> bool:
        return self.skip_count < self.MAX_SKIPS

    def record_skip(self, question_id: str, skill_id: str, reason: str = "candidate_requested"):
        self.skip_count += 1
        self.skipped_questions.append({
            'question_id': question_id,
            'skill_id': skill_id,
            'reason': reason,
            'skip_number': self.skip_count,
        })

    def get_skip_confirmation_message(self) -> str:
        remaining = self.MAX_SKIPS - self.skip_count
        return f"No problem, we'll skip that. You have {remaining} skip{'s' if remaining != 1 else ''} remaining."

    def get_max_skips_message(self) -> str:
        return "You've used all your skips. Let's continue with this question."

    def get_state(self) -> dict:
        return {
            'skip_count': self.skip_count,
            'max_skips': self.MAX_SKIPS,
            'skipped_questions': self.skipped_questions,
        }


class NextQuestionDecision:
    """AIU33: Decide next question in timed mode based on coverage + time"""

    def decide(
        self,
        current_skill: str,
        skill_state: str,
        time_remaining_seconds: int,
        questions_asked_for_skill: int,
        partial_followup_available: bool,
        cluster_priority: str,
    ) -> dict:
        """
        Returns:
        {
            "action": "follow_up" | "next_skill" | "skip_to_priority" | "end_cluster",
            "reason": str,
            "question_type": "initial" | "follow_up" | "remedial" | "clarification"
        }
        """
        # Time critical: < 60 seconds remaining
        if time_remaining_seconds < 60:
            return {"action": "skip_to_priority", "reason": "time_critical", "question_type": "initial"}

        # Skill already covered
        if skill_state in ('covered', 'not_covered_idk'):
            return {"action": "next_skill", "reason": "skill_complete", "question_type": "initial"}

        # Partial coverage with follow-up available
        if skill_state == 'in_progress' and partial_followup_available and time_remaining_seconds > 120:
            return {"action": "follow_up", "reason": "partial_coverage", "question_type": "follow_up"}

        # Weak coverage - MHS gets remedial
        if skill_state == 'weak' and 'must_have' in cluster_priority and questions_asked_for_skill < 2:
            return {"action": "follow_up", "reason": "weak_coverage_mhs", "question_type": "remedial"}

        # Default: move to next skill
        return {"action": "next_skill", "reason": "quota_met", "question_type": "initial"}
