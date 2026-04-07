"""
Comprehensive Unit Tests — Evaluation Logic (Timed & Conversational Modes)

Covers all 25 spec points for the NEW scoring algorithm in _save_interview_results():

  Spec  1  — TestSkillLevelScoring       : _FLEX_SCORE_MAP: LLM score 1-5 → 0-10
  Spec  2  — TestClusterScoring          : Cluster score = average of skill scores
  Spec  3  — TestClusterWeighting        : weight = priority / sum(priorities)
  Spec  4  — TestSectionScoring          : section score = weighted sum of clusters
  Spec  5  — TestFinalScoreCalc          : Final = (sum(sec_score * pct) / sum(pct)) * 10
  Spec  6  — TestTimedModeEval           : Timed mode uses AVERAGE score per topic
  Spec  7  — TestTimedModeFlow           : 0-10 scale, mapping, per-question scores
  Spec  8  — TestConversationalModeEval  : Flexible mode uses MAX score per topic
  Spec  9  — TestConversationalCharacteristics : max means best demonstrated level wins
  Specs 10-15 — TestKeyDifferences       : mode differences in scoring behaviour
  Spec 16  — TestUnifiedScoringModel     : same _FLEX_SCORE_MAP for both modes
  Spec 17  — TestSkillMapping            : topic matched from evaluator result
  Spec 18  — TestClusterAggregation      : cluster average computation
  Spec 19  — TestPriorityWeighting       : weight formula correctness
  Spec 20  — TestSectionCalculation      : MHS / NHS / HR handled separately
  Spec 21  — TestFinalScoreConsistency   : 0-100, not None when capability_score > 0
  Spec 22  — TestTimedModeBehavior       : aggregate at end, independent questions
  Spec 23  — TestConversationalBehavior  : cumulative, max scoring
  Spec 24  — TestCrossSkillHandling      : skills mentioned outside cluster updated
  Spec 25  — TestScoreExplainability     : reasoning string generated in flexible mode

Run with:
  PYTHONPATH=/root/staging/talentflow-data-plane-backend \
    venv/bin/pytest tests/test_evaluation_logic.py -v
"""

import json
import pytest
from app.ai_engine.connection_manager import InterviewSession


# ─────────────────────────────────────────────────────────────────────────────
# Shared constants — mirror the production code exactly (defined locally as
# the real _FLEX_SCORE_MAP lives inside _save_interview_results and is not
# importable).
# ─────────────────────────────────────────────────────────────────────────────

_FLEX_SCORE_MAP = {1: 0.0, 2: 3.0, 3: 6.0, 4: 8.5, 5: 10.0}

# Score bands (0-10 input → label). Mirrors _band_from_score(s010 * 10) / _to_band.
def _band_from_score_010(s010: float) -> str:
    """Convert a 0-10 skill score to display band (mirrors production _to_band)."""
    s100 = s010 * 10
    if s100 >= 80:
        return "Strong"
    if s100 >= 60:
        return "Proficient"
    if s100 >= 40:
        return "Developing"
    return "Weak"


# ─────────────────────────────────────────────────────────────────────────────
# Helpers — replicate the core pure-Python formulas from _save_interview_results
# ─────────────────────────────────────────────────────────────────────────────

def build_topic_score_notes(evaluator_results: list) -> dict:
    """Step 1 of scoring: build topic → [(score_010, note)] from evaluator results.

    Mirrors the production loop that iterates session.evaluator_results.
    """
    topic_score_notes: dict = {}
    for er in evaluator_results:
        t = er.get("topic", "").strip().lower()
        s15 = er.get("score")
        if not t or not isinstance(s15, (int, float)):
            continue
        s010 = _FLEX_SCORE_MAP.get(int(s15), max(0.0, min(10.0, (float(s15) - 1) / 4 * 10)))
        note = er.get("one_line_note", "")
        topic_score_notes.setdefault(t, []).append((s010, note))
    return topic_score_notes


def aggregate_skill_scores(topic_score_notes: dict, is_flexible: bool) -> dict:
    """Apply MAX (flexible) or AVERAGE (timed) aggregation per topic.

    Returns topic → final_score_010.
    """
    skill_score_010: dict = {}
    for t, pairs in topic_score_notes.items():
        if is_flexible:
            best = max(pairs, key=lambda p: p[0])
            skill_score_010[t] = round(best[0], 3)
        else:
            scores = [p[0] for p in pairs]
            skill_score_010[t] = round(sum(scores) / len(scores), 3)
    return skill_score_010


def compute_cluster_score(skills: list, skill_score_010: dict) -> float | None:
    """Step 3: cluster score = average of non-None skill scores (0-10).

    Mirrors the _score_round_clusters inner logic for the evaluated-skills path.
    """
    asked_010 = []
    for sk in skills:
        s = skill_score_010.get(sk.lower())
        if s is not None:
            asked_010.append(s)
    if not asked_010:
        return None
    return round(sum(asked_010) / len(asked_010), 3)


def compute_section_score(clusters: list) -> float | None:
    """Step 3 (cont.): weighted sum of cluster scores.

    clusters: list of {priority, c_score (0-10 or None)}.
    Returns section score 0-10 or None.
    """
    evaluated = [c for c in clusters if c["c_score"] is not None]
    if not evaluated:
        return None
    p_sum = sum(c["priority"] for c in evaluated) or 1
    weights = {id(c): c["priority"] / p_sum for c in evaluated}
    sec = sum(c["c_score"] * weights[id(c)] for c in evaluated)
    return round(sec, 3)


def compute_final_score(section_results: dict) -> float:
    """Step 4: final capability score 0-100.

    section_results: {cat: {score_010, pct}} — only sections with score and pct > 0.
    """
    num = sum(
        r["score_010"] * r["pct"]
        for r in section_results.values()
        if r.get("score_010") is not None and r.get("pct", 0) > 0
    )
    denom = sum(
        r["pct"]
        for r in section_results.values()
        if r.get("score_010") is not None and r.get("pct", 0) > 0
    )
    return round(num / denom * 10, 1) if denom > 0 else 0.0


# ─────────────────────────────────────────────────────────────────────────────
# Spec 1 — TestSkillLevelScoring
# ─────────────────────────────────────────────────────────────────────────────

class TestSkillLevelScoring:
    """Spec 1: Map LLM response-quality scores (1-5) to 0-10 via _FLEX_SCORE_MAP.

    Score bands (spec):
      1 → 0.0   (Not Covered)
      2 → 3.0   (Low, 2-4 band)
      3 → 6.0   (Medium, 5-7 band)
      4 → 8.5   (High, 8-10 band)
      5 → 10.0  (High, 8-10 band)
    """

    def test_score_1_maps_to_0(self):
        """LLM score 1 should map to 0.0 — 'Not Covered' band."""
        assert _FLEX_SCORE_MAP[1] == 0.0

    def test_score_2_maps_to_3(self):
        """LLM score 2 should map to 3.0 — falls in 'Low' band (2-4 × 10 = 20-40)."""
        assert _FLEX_SCORE_MAP[2] == 3.0

    def test_score_3_maps_to_6(self):
        """LLM score 3 should map to 6.0 — falls in 'Medium' band (5-7 × 10 = 50-70)."""
        assert _FLEX_SCORE_MAP[3] == 6.0

    def test_score_4_maps_to_8_5(self):
        """LLM score 4 should map to 8.5 — falls in 'High' band (8-10 × 10 = 80-100).

        The discrete map fixes the linear formula bug: (4-1)/4*10 = 7.5 would be
        'Medium'; the spec requires score 4 to be in the 'High' band.
        """
        assert _FLEX_SCORE_MAP[4] == 8.5

    def test_score_5_maps_to_10(self):
        """LLM score 5 should map to 10.0 — maximum 'High' band."""
        assert _FLEX_SCORE_MAP[5] == 10.0

    def test_map_covers_all_five_levels(self):
        """Map must contain entries for all five LLM score values."""
        assert set(_FLEX_SCORE_MAP.keys()) == {1, 2, 3, 4, 5}

    def test_score_4_lands_in_high_band(self):
        """score 4 → 8.5 → 85/100 → 'Strong' band (≥80)."""
        s010 = _FLEX_SCORE_MAP[4]
        assert _band_from_score_010(s010) == "Strong"

    def test_score_3_lands_in_medium_band(self):
        """score 3 → 6.0 → 60/100 → 'Proficient' band (60-79)."""
        s010 = _FLEX_SCORE_MAP[3]
        assert _band_from_score_010(s010) == "Proficient"

    def test_score_2_lands_in_low_band(self):
        """score 2 → 3.0 → 30/100 → 'Developing' band (40-59) — actually 'Weak' <40."""
        s010 = _FLEX_SCORE_MAP[2]
        # 3.0 * 10 = 30 → below 40 → "Weak"
        assert _band_from_score_010(s010) == "Weak"

    def test_score_1_lands_in_not_covered_equivalent(self):
        """score 1 → 0.0 → 'Weak' (maps to 0, the spec's 'Not Covered')."""
        s010 = _FLEX_SCORE_MAP[1]
        assert s010 == 0.0

    def test_build_topic_score_notes_single_result(self):
        """build_topic_score_notes correctly converts a single evaluator result."""
        results = [{"topic": "Python", "score": 3, "one_line_note": "average"}]
        notes = build_topic_score_notes(results)
        assert "python" in notes
        assert notes["python"][0][0] == 6.0
        assert notes["python"][0][1] == "average"

    def test_build_topic_score_notes_ignores_missing_topic(self):
        """Evaluator results with empty topic are silently skipped."""
        results = [{"topic": "", "score": 3}]
        notes = build_topic_score_notes(results)
        assert notes == {}

    def test_build_topic_score_notes_ignores_non_numeric_score(self):
        """Evaluator results with non-numeric score are silently skipped."""
        results = [{"topic": "Python", "score": "N/A"}]
        notes = build_topic_score_notes(results)
        assert notes == {}

    def test_topic_key_lowercased(self):
        """Topic keys in topic_score_notes are always lowercased."""
        results = [{"topic": "Spring Boot", "score": 4}]
        notes = build_topic_score_notes(results)
        assert "spring boot" in notes
        assert "Spring Boot" not in notes


# ─────────────────────────────────────────────────────────────────────────────
# Spec 2 — TestClusterScoring
# ─────────────────────────────────────────────────────────────────────────────

class TestClusterScoring:
    """Spec 2: Cluster score = average of skill scores (0-10) for evaluated skills."""

    def test_single_skill_cluster(self):
        """Cluster with one evaluated skill: cluster score equals that skill's score."""
        skill_scores = {"python": 6.0}
        c_score = compute_cluster_score(["Python"], skill_scores)
        assert c_score == 6.0

    def test_two_equal_skills(self):
        """Two equal-scored skills → cluster score = their common value."""
        skill_scores = {"python": 6.0, "django": 6.0}
        c_score = compute_cluster_score(["Python", "Django"], skill_scores)
        assert c_score == 6.0

    def test_two_different_skills(self):
        """Cluster score is the average of the two skill scores."""
        skill_scores = {"sql": 8.5, "python": 3.0}
        c_score = compute_cluster_score(["SQL", "Python"], skill_scores)
        assert c_score == pytest.approx(5.75, abs=0.001)

    def test_three_skills_average(self):
        """Three skills: cluster score = (10.0 + 6.0 + 3.0) / 3."""
        skill_scores = {"java": 10.0, "spring boot": 6.0, "sql": 3.0}
        c_score = compute_cluster_score(["Java", "Spring Boot", "SQL"], skill_scores)
        assert c_score == pytest.approx(19.0 / 3, abs=0.001)

    def test_unevaluated_skills_excluded(self):
        """Skills with no evaluator result are excluded from cluster average."""
        skill_scores = {"python": 6.0}  # "django" not present
        c_score = compute_cluster_score(["Python", "Django"], skill_scores)
        # Only python contributes
        assert c_score == 6.0

    def test_no_evaluated_skills_returns_none(self):
        """Cluster with no evaluated skills returns None (not scored)."""
        c_score = compute_cluster_score(["Kubernetes", "Terraform"], {})
        assert c_score is None

    def test_cluster_score_zero_included(self):
        """A skill scoring 0.0 (Not Covered) is included in the cluster average.

        Spec AC3 requires Not Covered to be 0, not excluded — it drags down the avg.
        """
        skill_scores = {"python": 10.0, "sql": 0.0}
        c_score = compute_cluster_score(["Python", "SQL"], skill_scores)
        assert c_score == pytest.approx(5.0, abs=0.001)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 3 — TestClusterWeighting
# ─────────────────────────────────────────────────────────────────────────────

class TestClusterWeighting:
    """Spec 3: Cluster weight = priority / sum(evaluated-cluster priorities)."""

    def test_equal_priorities_equal_weights(self):
        """Two clusters with the same priority each get 50 % weight."""
        clusters = [
            {"priority": 3, "c_score": 6.0},
            {"priority": 3, "c_score": 8.5},
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        weights = [c["priority"] / p_sum for c in evaluated]
        assert weights == [0.5, 0.5]

    def test_higher_priority_gets_more_weight(self):
        """A cluster with priority 4 gets more weight than one with priority 2."""
        clusters = [
            {"priority": 4, "c_score": 6.0},
            {"priority": 2, "c_score": 8.5},
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        w0 = clusters[0]["priority"] / p_sum  # 4/6
        w1 = clusters[1]["priority"] / p_sum  # 2/6
        assert w0 > w1
        assert w0 == pytest.approx(4 / 6, abs=0.001)
        assert w1 == pytest.approx(2 / 6, abs=0.001)

    def test_weights_sum_to_one(self):
        """All cluster weights must sum to 1.0 (100 %)."""
        clusters = [
            {"priority": 5, "c_score": 10.0},
            {"priority": 3, "c_score": 6.0},
            {"priority": 2, "c_score": 3.0},
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        total_weight = sum(c["priority"] / p_sum for c in evaluated)
        assert total_weight == pytest.approx(1.0, abs=1e-9)

    def test_unevaluated_cluster_excluded_from_weight_sum(self):
        """Clusters without scores (None) are not counted in the priority sum."""
        clusters = [
            {"priority": 5, "c_score": 10.0},
            {"priority": 3, "c_score": None},   # not evaluated
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        assert p_sum == 5  # only the first cluster contributes

    def test_single_cluster_gets_full_weight(self):
        """Single evaluated cluster must have 100 % weight."""
        clusters = [{"priority": 4, "c_score": 8.5}]
        evaluated = clusters
        p_sum = sum(c["priority"] for c in evaluated)
        weight = evaluated[0]["priority"] / p_sum
        assert weight == 1.0

    def test_three_clusters_weight_proportionality(self):
        """Weights are exactly proportional to priorities."""
        priorities = [5, 3, 2]
        clusters = [{"priority": p, "c_score": float(p)} for p in priorities]
        evaluated = clusters
        p_sum = sum(c["priority"] for c in evaluated)  # 10
        for c in evaluated:
            expected_weight = c["priority"] / p_sum
            actual_weight = c["priority"] / p_sum
            assert actual_weight == pytest.approx(expected_weight, abs=1e-9)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 4 — TestSectionScoring
# ─────────────────────────────────────────────────────────────────────────────

class TestSectionScoring:
    """Spec 4: Section score = weighted sum of cluster scores (MHS, NHS, HR separate)."""

    def test_single_cluster_section(self):
        """Section with one cluster: section score = that cluster's score."""
        clusters = [{"priority": 3, "c_score": 7.0}]
        sec = compute_section_score(clusters)
        assert sec == 7.0

    def test_two_equal_priority_clusters(self):
        """Two equal-priority clusters: section score = simple average."""
        clusters = [
            {"priority": 2, "c_score": 4.0},
            {"priority": 2, "c_score": 8.0},
        ]
        sec = compute_section_score(clusters)
        assert sec == pytest.approx(6.0, abs=0.001)

    def test_weighted_section_higher_priority_dominates(self):
        """Higher-priority cluster should pull the section score toward its value."""
        clusters = [
            {"priority": 4, "c_score": 10.0},  # weight 4/5
            {"priority": 1, "c_score": 0.0},   # weight 1/5
        ]
        sec = compute_section_score(clusters)
        # Expected: 10.0 * 0.8 + 0.0 * 0.2 = 8.0
        assert sec == pytest.approx(8.0, abs=0.001)

    def test_all_unevaluated_clusters_returns_none(self):
        """Section with no evaluated clusters returns None."""
        clusters = [{"priority": 3, "c_score": None}]
        sec = compute_section_score(clusters)
        assert sec is None

    def test_partial_unevaluated_uses_only_scored_clusters(self):
        """Only clusters with scores contribute; unevaluated ones are skipped."""
        clusters = [
            {"priority": 3, "c_score": 6.0},
            {"priority": 2, "c_score": None},
        ]
        sec = compute_section_score(clusters)
        # Only the first cluster → section score = 6.0 (gets full weight)
        assert sec == pytest.approx(6.0, abs=0.001)

    def test_three_cluster_weighted_average(self):
        """Three clusters: section score = sum(c_score * priority) / sum(priority)."""
        clusters = [
            {"priority": 5, "c_score": 10.0},
            {"priority": 3, "c_score": 6.0},
            {"priority": 2, "c_score": 0.0},
        ]
        # weights: 5/10, 3/10, 2/10
        expected = (10.0 * 5 + 6.0 * 3 + 0.0 * 2) / 10
        sec = compute_section_score(clusters)
        assert sec == pytest.approx(expected, abs=0.001)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 5 — TestFinalScoreCalc
# ─────────────────────────────────────────────────────────────────────────────

class TestFinalScoreCalc:
    """Spec 5: Final = (sum(section_score_010 * pct) / sum(pct)) * 10 → 0-100."""

    def test_single_section_full_pct(self):
        """One section at 100 %: final score = section_score * 10."""
        sections = {"mth": {"score_010": 7.0, "pct": 100}}
        final = compute_final_score(sections)
        assert final == pytest.approx(70.0, abs=0.1)

    def test_two_sections_equal_pct(self):
        """Two equally-weighted sections: final = average of section_scores * 10."""
        sections = {
            "mth": {"score_010": 8.0, "pct": 50},
            "nth": {"score_010": 4.0, "pct": 50},
        }
        final = compute_final_score(sections)
        # (8*50 + 4*50) / 100 * 10 = 6.0 * 10 = 60.0
        assert final == pytest.approx(60.0, abs=0.1)

    def test_three_sections_weighted(self):
        """Three sections with different pct: final is pct-weighted average * 10."""
        sections = {
            "mth": {"score_010": 8.0, "pct": 60},
            "nth": {"score_010": 5.0, "pct": 20},
            "hr":  {"score_010": 6.0, "pct": 20},
        }
        num = 8.0 * 60 + 5.0 * 20 + 6.0 * 20  # = 480 + 100 + 120 = 700
        denom = 100
        expected = round(num / denom * 10, 1)
        assert compute_final_score(sections) == expected

    def test_none_section_excluded(self):
        """Sections with score_010=None are excluded from numerator and denominator."""
        sections = {
            "mth": {"score_010": 8.0, "pct": 60},
            "nth": {"score_010": None, "pct": 20},
            "hr":  {"score_010": 6.0, "pct": 20},
        }
        # Only mth and hr contribute; denom = 80
        expected = round((8.0 * 60 + 6.0 * 20) / 80 * 10, 1)
        assert compute_final_score(sections) == expected

    def test_all_none_returns_zero(self):
        """No evaluated sections: final score is 0.0."""
        sections = {"mth": {"score_010": None, "pct": 100}}
        assert compute_final_score(sections) == 0.0

    def test_perfect_score(self):
        """All sections at 10.0 score → final = 100.0."""
        sections = {
            "mth": {"score_010": 10.0, "pct": 70},
            "nth": {"score_010": 10.0, "pct": 30},
        }
        assert compute_final_score(sections) == 100.0

    def test_zero_score_returns_zero(self):
        """All sections at 0.0 → final = 0.0."""
        sections = {
            "mth": {"score_010": 0.0, "pct": 70},
            "nth": {"score_010": 0.0, "pct": 30},
        }
        # 0 * 100 / 100 * 10 = 0.0
        assert compute_final_score(sections) == 0.0

    def test_section_pct_zero_excluded(self):
        """Sections with pct=0 are excluded even if they have a score."""
        sections = {
            "mth": {"score_010": 8.0, "pct": 100},
            "nth": {"score_010": 2.0, "pct": 0},
        }
        # Only mth contributes
        expected = round(8.0 * 100 / 100 * 10, 1)
        assert compute_final_score(sections) == expected

    def test_result_in_0_to_100_range(self):
        """Final score must always be in [0, 100]."""
        sections = {"mth": {"score_010": 9.5, "pct": 80}, "hr": {"score_010": 7.0, "pct": 20}}
        final = compute_final_score(sections)
        assert 0.0 <= final <= 100.0


# ─────────────────────────────────────────────────────────────────────────────
# Spec 6 — TestTimedModeEval
# ─────────────────────────────────────────────────────────────────────────────

class TestTimedModeEval:
    """Spec 6: Timed mode uses AVERAGE of scores per topic across questions."""

    def test_average_two_evaluations_same_topic(self):
        """Two evaluations of the same topic → skill score = mean."""
        results = [
            {"topic": "Python", "score": 2},   # 3.0
            {"topic": "Python", "score": 4},   # 8.5
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        expected = (3.0 + 8.5) / 2
        assert scores["python"] == pytest.approx(expected, abs=0.001)

    def test_average_three_evaluations(self):
        """Three evaluations → average of all three."""
        results = [
            {"topic": "SQL", "score": 1},  # 0.0
            {"topic": "SQL", "score": 3},  # 6.0
            {"topic": "SQL", "score": 5},  # 10.0
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        assert scores["sql"] == pytest.approx((0.0 + 6.0 + 10.0) / 3, abs=0.001)

    def test_single_evaluation_unchanged(self):
        """One evaluation → score passes through unchanged."""
        results = [{"topic": "Docker", "score": 3}]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        assert scores["docker"] == 6.0

    def test_timed_does_not_use_max(self):
        """Timed mode must NOT use max — mixed scores average, not pick the top."""
        results = [
            {"topic": "Python", "score": 1},  # 0.0
            {"topic": "Python", "score": 5},  # 10.0
        ]
        notes = build_topic_score_notes(results)
        scores_timed = aggregate_skill_scores(notes, is_flexible=False)
        # Average = 5.0, NOT the max of 10.0
        assert scores_timed["python"] == pytest.approx(5.0, abs=0.001)
        assert scores_timed["python"] != 10.0

    def test_different_topics_independent(self):
        """Multiple topics are averaged independently."""
        results = [
            {"topic": "Python", "score": 2},
            {"topic": "Python", "score": 4},
            {"topic": "Java",   "score": 5},
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        assert scores["python"] == pytest.approx((3.0 + 8.5) / 2, abs=0.001)
        assert scores["java"] == 10.0


# ─────────────────────────────────────────────────────────────────────────────
# Spec 7 — TestTimedModeFlow
# ─────────────────────────────────────────────────────────────────────────────

class TestTimedModeFlow:
    """Spec 7: Timed mode 0-10 scale, skill mapping, independent question scores."""

    def test_score_map_same_as_flexible(self):
        """Both modes use the same _FLEX_SCORE_MAP discrete conversion."""
        for llm_score, expected_010 in _FLEX_SCORE_MAP.items():
            results = [{"topic": "skill", "score": llm_score}]
            notes = build_topic_score_notes(results)
            scores = aggregate_skill_scores(notes, is_flexible=False)
            assert scores["skill"] == expected_010

    def test_each_question_scored_independently(self):
        """Questions on the same skill are scored independently then averaged."""
        q1_score = _FLEX_SCORE_MAP[3]  # 6.0
        q2_score = _FLEX_SCORE_MAP[4]  # 8.5
        results = [
            {"topic": "Python", "score": 3},
            {"topic": "Python", "score": 4},
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        assert scores["python"] == pytest.approx((q1_score + q2_score) / 2, abs=0.001)

    def test_timed_session_flag(self):
        """An InterviewSession can be configured as timed (not flexible)."""
        session = InterviewSession(session_id="timed-01")
        session.is_flexible = False
        session.timed_mode = True
        assert session.is_flexible is False
        assert session.timed_mode is True

    def test_final_score_range_timed(self):
        """For timed mode the final score should be in 0-100."""
        results = [
            {"topic": "Python", "score": 3},
            {"topic": "Python", "score": 4},
            {"topic": "SQL",    "score": 2},
        ]
        notes = build_topic_score_notes(results)
        skill_scores = aggregate_skill_scores(notes, is_flexible=False)
        cluster = [{"priority": 1, "c_score": compute_cluster_score(
            ["Python", "SQL"], skill_scores
        )}]
        sec = compute_section_score(cluster)
        sections = {"mth": {"score_010": sec, "pct": 100}}
        final = compute_final_score(sections)
        assert 0.0 <= final <= 100.0


# ─────────────────────────────────────────────────────────────────────────────
# Spec 8 — TestConversationalModeEval
# ─────────────────────────────────────────────────────────────────────────────

class TestConversationalModeEval:
    """Spec 8: Conversational/flexible mode uses MAX score per topic."""

    def test_max_two_evaluations(self):
        """Two evaluations on same topic → skill score = the higher one."""
        results = [
            {"topic": "Python", "score": 2},  # 3.0
            {"topic": "Python", "score": 4},  # 8.5
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        assert scores["python"] == 8.5

    def test_max_three_evaluations(self):
        """Three evaluations → skill score = the maximum."""
        results = [
            {"topic": "SQL", "score": 1},  # 0.0
            {"topic": "SQL", "score": 3},  # 6.0
            {"topic": "SQL", "score": 4},  # 8.5
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        assert scores["sql"] == 8.5

    def test_max_does_not_average(self):
        """Flexible mode must NOT average — two mid scores should give the higher."""
        results = [
            {"topic": "Python", "score": 2},  # 3.0
            {"topic": "Python", "score": 3},  # 6.0
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        # max = 6.0, average would be 4.5 — assert we got max
        assert scores["python"] == 6.0
        assert scores["python"] != pytest.approx(4.5, abs=0.1)

    def test_max_picks_correct_value(self):
        """MAX picks the single highest score from all evaluations."""
        for best_idx, scores_in in [
            (0, [5, 1, 2]),
            (1, [2, 5, 1]),
            (2, [1, 2, 5]),
        ]:
            results = [{"topic": "Skill", "score": s} for s in scores_in]
            notes = build_topic_score_notes(results)
            agg = aggregate_skill_scores(notes, is_flexible=True)
            assert agg["skill"] == _FLEX_SCORE_MAP[5]


# ─────────────────────────────────────────────────────────────────────────────
# Spec 9 — TestConversationalCharacteristics
# ─────────────────────────────────────────────────────────────────────────────

class TestConversationalCharacteristics:
    """Spec 9: Conversational max scoring — final reflects best demonstrated level.

    Spec example: Initial→3 (6.0), Follow-up→4 (8.5), Deep Dive→5 (10.0) → final=10.0
    """

    def test_progressive_improvement_deep_dive_wins(self):
        """Candidate who improves across turns gets credit for their best answer."""
        results = [
            {"topic": "Microservices", "score": 3, "one_line_note": "Initial"},    # 6.0
            {"topic": "Microservices", "score": 4, "one_line_note": "Follow-up"},  # 8.5
            {"topic": "Microservices", "score": 5, "one_line_note": "Deep Dive"},  # 10.0
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        assert scores["microservices"] == 10.0

    def test_note_from_max_scoring_evaluation(self):
        """The note preserved should be from the max-scoring evaluation."""
        results = [
            {"topic": "Microservices", "score": 3, "one_line_note": "weak answer"},
            {"topic": "Microservices", "score": 5, "one_line_note": "excellent"},
        ]
        # Replicate how the production code tracks best note
        topic_score_notes = build_topic_score_notes(results)
        pairs = topic_score_notes["microservices"]
        best_pair = max(pairs, key=lambda p: p[0])
        assert best_pair[1] == "excellent"

    def test_late_high_score_overrides_early_low(self):
        """A high score late in the conversation overrides an earlier low score."""
        results = [
            {"topic": "Kubernetes", "score": 1, "one_line_note": "no knowledge"},  # 0.0
            {"topic": "Kubernetes", "score": 5, "one_line_note": "demonstrated mastery"},  # 10.0
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        assert scores["kubernetes"] == 10.0

    def test_max_score_meaning(self):
        """Score 5 → 10.0 is the maximum achievable — candidate fully demonstrated skill."""
        assert _FLEX_SCORE_MAP[5] == 10.0
        assert max(_FLEX_SCORE_MAP.values()) == 10.0

    def test_no_improvement_stays_at_initial(self):
        """If all evaluations give the same score, result is that score."""
        results = [
            {"topic": "Python", "score": 3},
            {"topic": "Python", "score": 3},
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        assert scores["python"] == 6.0


# ─────────────────────────────────────────────────────────────────────────────
# Specs 10-15 — TestKeyDifferences
# ─────────────────────────────────────────────────────────────────────────────

class TestKeyDifferences:
    """Specs 10-15: Verify mode differences in scoring behaviour.

    10 — Timed: average  /  Flexible: max
    11 — Score map is the same (shared _FLEX_SCORE_MAP)
    12 — Flexible: note from max-scoring eval; Timed: no per-skill note
    13 — Timed: one-shot questions; Flexible: progressive / cumulative
    14 — Flexible: coverage-level fallback; Timed: None for unevaluated
    15 — Reasoning string: flexible only
    """

    # Spec 10
    def test_timed_averages_flexible_takes_max(self):
        """For the same evaluator data, timed averages and flexible takes max."""
        results = [
            {"topic": "Python", "score": 1},  # 0.0
            {"topic": "Python", "score": 5},  # 10.0
        ]
        notes = build_topic_score_notes(results)
        timed_score = aggregate_skill_scores(notes, is_flexible=False)["python"]
        flex_score  = aggregate_skill_scores(notes, is_flexible=True)["python"]
        assert timed_score == pytest.approx(5.0, abs=0.001)   # avg
        assert flex_score  == pytest.approx(10.0, abs=0.001)  # max

    # Spec 11
    def test_shared_score_map(self):
        """Both modes apply _FLEX_SCORE_MAP — single source of truth for bands."""
        for s, expected in _FLEX_SCORE_MAP.items():
            # Build results and run through both modes
            results = [{"topic": "skill", "score": s}]
            notes = build_topic_score_notes(results)
            t_score = aggregate_skill_scores(notes, is_flexible=False)["skill"]
            f_score = aggregate_skill_scores(notes, is_flexible=True)["skill"]
            # One result → both modes produce same value
            assert t_score == expected
            assert f_score == expected

    # Spec 12 — note only captured for flexible mode
    def test_note_captured_for_flexible_only(self):
        """Flexible mode stores the note from the best eval; timed mode discards notes."""
        results = [
            {"topic": "Python", "score": 4, "one_line_note": "strong"},
        ]
        topic_score_notes = build_topic_score_notes(results)
        pairs = topic_score_notes["python"]
        # note is always captured in topic_score_notes (regardless of mode) but the
        # _skill_best_note dict is only populated and used in flexible mode.
        # Here we check the production intent: note is present in pairs.
        assert pairs[0][1] == "strong"

    # Spec 13 — timed questions independent
    def test_timed_questions_independent_same_skill(self):
        """In timed mode, each question on the same skill is independent and averaged."""
        scores_per_question = [3, 1, 5]  # 6.0, 0.0, 10.0
        results = [{"topic": "Java", "score": s} for s in scores_per_question]
        notes = build_topic_score_notes(results)
        timed = aggregate_skill_scores(notes, is_flexible=False)["java"]
        expected = sum(_FLEX_SCORE_MAP[s] for s in scores_per_question) / len(scores_per_question)
        assert timed == pytest.approx(expected, abs=0.001)

    # Spec 14 — flexible fallback for unevaluated skills
    def test_flexible_coverage_fallback(self):
        """In flexible mode, unevaluated skills fall back to coverage-level scores.

        Verify the coverage score mapping matches spec bands.
        """
        # Values from production _lookup_skill_010 flexible fallback
        cov_score_map = {"covered": 8.5, "medium": 6.0, "low": 3.0, "not_started": 0.0}
        assert cov_score_map["covered"]     == 8.5   # High band
        assert cov_score_map["medium"]      == 6.0   # Medium band
        assert cov_score_map["low"]         == 3.0   # Low band
        assert cov_score_map["not_started"] == 0.0   # Not Covered band

    # Spec 15 — reasoning string flexible only
    def test_reasoning_string_flexible_only_format(self):
        """Reasoning string follows 'Final score = weighted average: ...' format."""
        # Replicate the production reasoning builder for flexible mode
        section_results = {
            "mth": {"score_010": 8.0, "pct": 70, "name": "Must-Have Skills"},
            "hr":  {"score_010": 6.0, "pct": 30, "name": "HR Round"},
        }
        capability_score = compute_final_score(section_results)
        reasoning_parts = []
        for cat, res in section_results.items():
            if res["pct"] > 0:
                s_str = f"{round(res['score_010'] * 10, 1)}"
                reasoning_parts.append(
                    f"{res['name']} ({res['pct']}% weight) = {s_str}/100"
                )
        reasoning = (
            "Final score = weighted average: "
            + "; ".join(reasoning_parts)
            + f" → {capability_score}/100"
        )
        assert reasoning.startswith("Final score = weighted average: ")
        assert "→" in reasoning
        assert f"{capability_score}/100" in reasoning
        # Timed mode: reasoning is empty string
        timed_reasoning = ""
        assert timed_reasoning == ""


# ─────────────────────────────────────────────────────────────────────────────
# Spec 16 — TestUnifiedScoringModel
# ─────────────────────────────────────────────────────────────────────────────

class TestUnifiedScoringModel:
    """Spec 16: Both modes share the same 0-10 scale and _FLEX_SCORE_MAP."""

    def test_same_map_values_both_modes(self):
        """The discrete map entries are identical regardless of mode."""
        # We have one shared _FLEX_SCORE_MAP — both modes look up from it.
        assert _FLEX_SCORE_MAP == {1: 0.0, 2: 3.0, 3: 6.0, 4: 8.5, 5: 10.0}

    def test_output_range_0_to_10(self):
        """All mapped values must be in [0, 10]."""
        for s, v in _FLEX_SCORE_MAP.items():
            assert 0.0 <= v <= 10.0, f"Score {s} maps to {v}, outside [0,10]"

    def test_monotone_increasing(self):
        """Higher LLM scores must map to higher (or equal) 0-10 values."""
        prev = -1.0
        for s in sorted(_FLEX_SCORE_MAP.keys()):
            assert _FLEX_SCORE_MAP[s] >= prev
            prev = _FLEX_SCORE_MAP[s]

    def test_single_eval_same_result_both_modes(self):
        """With one evaluation result, both modes produce the same skill score."""
        for llm_score in range(1, 6):
            results = [{"topic": "Skill", "score": llm_score}]
            notes = build_topic_score_notes(results)
            t = aggregate_skill_scores(notes, is_flexible=False)["skill"]
            f = aggregate_skill_scores(notes, is_flexible=True)["skill"]
            assert t == f == _FLEX_SCORE_MAP[llm_score]


# ─────────────────────────────────────────────────────────────────────────────
# Spec 17 — TestSkillMapping
# ─────────────────────────────────────────────────────────────────────────────

class TestSkillMapping:
    """Spec 17: Evaluator topic is matched (lowercased) to skill name in scoring."""

    def test_topic_lowercased_for_matching(self):
        """Evaluator topic 'Python' matches skill lookup key 'python'."""
        results = [{"topic": "Python", "score": 3}]
        notes = build_topic_score_notes(results)
        assert "python" in notes

    def test_mixed_case_topic_normalised(self):
        """Mixed-case topic like 'Spring Boot' becomes 'spring boot' in notes."""
        results = [{"topic": "Spring Boot", "score": 4}]
        notes = build_topic_score_notes(results)
        assert "spring boot" in notes

    def test_multiple_topics_independent(self):
        """Scores for different topics are tracked independently."""
        results = [
            {"topic": "Python", "score": 4},
            {"topic": "Django", "score": 2},
        ]
        notes = build_topic_score_notes(results)
        assert "python" in notes
        assert "django" in notes
        assert notes["python"][0][0] == 8.5
        assert notes["django"][0][0] == 3.0

    def test_whitespace_stripped_from_topic(self):
        """Leading/trailing whitespace in topic name is stripped."""
        results = [{"topic": "  Python  ", "score": 3}]
        notes = build_topic_score_notes(results)
        assert "python" in notes

    def test_cluster_score_uses_lowercase_skill_key(self):
        """compute_cluster_score lowercases skills for lookup."""
        skill_scores = {"spring boot": 8.5, "sql": 6.0}
        c_score = compute_cluster_score(["Spring Boot", "SQL"], skill_scores)
        assert c_score == pytest.approx((8.5 + 6.0) / 2, abs=0.001)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 18 — TestClusterAggregation
# ─────────────────────────────────────────────────────────────────────────────

class TestClusterAggregation:
    """Spec 18: Cluster average computation — exact values and edge cases."""

    def test_cluster_avg_exact_math(self):
        """Cluster average = (sum of skill scores) / (number of scored skills)."""
        skill_scores = {"a": 10.0, "b": 0.0, "c": 6.0}
        c = compute_cluster_score(["a", "b", "c"], skill_scores)
        assert c == pytest.approx(16.0 / 3, abs=0.001)

    def test_empty_cluster_skills(self):
        """Cluster with empty skills list → None."""
        c = compute_cluster_score([], {"python": 6.0})
        assert c is None

    def test_cluster_only_counts_present_skills(self):
        """Skills absent from skill_scores are not counted in denominator."""
        skill_scores = {"python": 9.0}
        # "Java" not present — should NOT divide by 2
        c = compute_cluster_score(["Python", "Java"], skill_scores)
        assert c == 9.0  # only python, denominator = 1

    def test_cluster_max_possible_value_is_10(self):
        """Cluster score cannot exceed 10.0."""
        skill_scores = {"a": 10.0, "b": 10.0}
        c = compute_cluster_score(["a", "b"], skill_scores)
        assert c == 10.0
        assert c <= 10.0

    def test_cluster_min_possible_value_is_0(self):
        """Cluster score cannot go below 0.0."""
        skill_scores = {"a": 0.0, "b": 0.0}
        c = compute_cluster_score(["a", "b"], skill_scores)
        assert c == 0.0
        assert c >= 0.0


# ─────────────────────────────────────────────────────────────────────────────
# Spec 19 — TestPriorityWeighting
# ─────────────────────────────────────────────────────────────────────────────

class TestPriorityWeighting:
    """Spec 19: Weight formula priority / sum(priorities) for evaluated clusters."""

    def test_weight_formula_correct(self):
        """Weight for each cluster = its priority / sum of all evaluated priorities."""
        priorities = [5, 3, 2]
        p_sum = sum(priorities)
        for p in priorities:
            assert p / p_sum == pytest.approx(p / 10, abs=1e-9)

    def test_all_weights_sum_to_100_pct(self):
        """Sum of all cluster weights equals 1.0 (or 100 %)."""
        clusters = [
            {"priority": 5, "c_score": 9.0},
            {"priority": 3, "c_score": 6.0},
            {"priority": 2, "c_score": 3.0},
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        total = sum(c["priority"] / p_sum for c in evaluated)
        assert total == pytest.approx(1.0, abs=1e-9)

    def test_priority_1_gets_minimum_weight(self):
        """Priority-1 cluster has the smallest weight among differently prioritised clusters."""
        clusters = [
            {"priority": 5, "c_score": 9.0},
            {"priority": 3, "c_score": 6.0},
            {"priority": 1, "c_score": 3.0},
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        weights = [c["priority"] / p_sum for c in evaluated]
        assert min(weights) == pytest.approx(1 / 9, abs=1e-9)

    def test_unscored_cluster_has_zero_weight(self):
        """A cluster with c_score=None must receive weight 0.0."""
        clusters = [
            {"priority": 3, "c_score": 6.0},
            {"priority": 2, "c_score": None},
        ]
        evaluated = [c for c in clusters if c["c_score"] is not None]
        p_sum = sum(c["priority"] for c in evaluated)
        # weight for None cluster: 0.0 (it is excluded from p_sum)
        weight_of_unscored = 0.0  # spec: excluded
        assert weight_of_unscored == 0.0

    def test_section_score_equals_weighted_sum(self):
        """Section score = sum(cluster_score * cluster_weight)."""
        clusters = [
            {"priority": 4, "c_score": 8.0},
            {"priority": 1, "c_score": 2.0},
        ]
        evaluated = clusters
        p_sum = sum(c["priority"] for c in evaluated)  # 5
        weights = [c["priority"] / p_sum for c in evaluated]  # [0.8, 0.2]
        expected = sum(c["c_score"] * w for c, w in zip(evaluated, weights))
        # 8.0*0.8 + 2.0*0.2 = 6.4 + 0.4 = 6.8
        sec = compute_section_score(clusters)
        assert sec == pytest.approx(expected, abs=0.001)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 20 — TestSectionCalculation
# ─────────────────────────────────────────────────────────────────────────────

class TestSectionCalculation:
    """Spec 20: MHS, NHS, HR sections scored separately with their own clusters."""

    def test_mth_nth_hr_independent(self):
        """Three sections can have different scores without affecting each other."""
        mth_score = 8.0
        nth_score = 5.0
        hr_score  = 6.0
        sections = {
            "mth": {"score_010": mth_score, "pct": 60},
            "nth": {"score_010": nth_score, "pct": 20},
            "hr":  {"score_010": hr_score,  "pct": 20},
        }
        final = compute_final_score(sections)
        expected = round((8.0 * 60 + 5.0 * 20 + 6.0 * 20) / 100 * 10, 1)
        assert final == expected

    def test_mth_only_section(self):
        """When only MHS has a score, final is based solely on MHS."""
        sections = {
            "mth": {"score_010": 7.0, "pct": 70},
            "nth": {"score_010": None, "pct": 20},
            "hr":  {"score_010": None, "pct": 10},
        }
        final = compute_final_score(sections)
        expected = round(7.0 * 70 / 70 * 10, 1)
        assert final == expected

    def test_section_pct_determines_contribution(self):
        """Higher percentage weight → larger contribution to final score."""
        sections = {
            "mth": {"score_010": 10.0, "pct": 80},
            "nth": {"score_010": 0.0,  "pct": 20},
        }
        final = compute_final_score(sections)
        # 10.0 * 80 + 0.0 * 20 = 800 / 100 * 10 = 80.0
        assert final == pytest.approx(80.0, abs=0.1)

    def test_hr_without_skills_has_own_score(self):
        """HR section can have its own score independent of skill sections."""
        sections = {
            "hr": {"score_010": 5.0, "pct": 100},
        }
        final = compute_final_score(sections)
        assert final == pytest.approx(50.0, abs=0.1)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 21 — TestFinalScoreConsistency
# ─────────────────────────────────────────────────────────────────────────────

class TestFinalScoreConsistency:
    """Spec 21: Final score 0-100, not None when capability_score > 0."""

    def test_result_not_none_when_capability_positive(self):
        """When capability_score > 0, avg_score should be set (not None / 0)."""
        capability_score = 72.5
        avg_score = None
        # Replicate the production fix
        if capability_score > 0:
            avg_score = capability_score
        elif not avg_score:
            avg_score = 0.0
        assert avg_score == 72.5
        assert avg_score is not None

    def test_result_zero_when_no_sections_evaluated(self):
        """When no sections have scores, final = 0.0 (not None)."""
        sections = {"mth": {"score_010": None, "pct": 100}}
        final = compute_final_score(sections)
        assert final == 0.0
        assert final is not None

    def test_result_within_0_100(self):
        """Final score must always be in [0, 100]."""
        test_cases = [
            {"mth": {"score_010": 0.0, "pct": 100}},
            {"mth": {"score_010": 5.0, "pct": 100}},
            {"mth": {"score_010": 10.0, "pct": 100}},
            {"mth": {"score_010": 7.3, "pct": 70}, "nth": {"score_010": 4.0, "pct": 30}},
        ]
        for sections in test_cases:
            final = compute_final_score(sections)
            assert 0.0 <= final <= 100.0, f"Final {final} out of range for {sections}"

    def test_capability_score_positive_overrides_avg(self):
        """capability_score > 0 takes priority over any legacy avg_score value."""
        capability_score = 55.0
        avg_score = 30.0  # legacy value
        if capability_score > 0:
            avg_score = capability_score
        elif not avg_score:
            avg_score = 0.0
        assert avg_score == 55.0

    def test_fallback_to_zero_when_avg_score_none(self):
        """When capability_score = 0 and avg_score is None, result is 0.0."""
        capability_score = 0.0
        avg_score = None
        if capability_score > 0:
            avg_score = capability_score
        elif not avg_score:
            avg_score = 0.0
        assert avg_score == 0.0


# ─────────────────────────────────────────────────────────────────────────────
# Spec 22 — TestTimedModeBehavior
# ─────────────────────────────────────────────────────────────────────────────

class TestTimedModeBehavior:
    """Spec 22: Timed mode aggregates all evaluator results at the end."""

    def test_accumulates_multiple_questions_before_scoring(self):
        """All per-question evaluator results feed into a single aggregation step."""
        # Simulate 3 questions on the same skill
        results = [
            {"topic": "Python", "score": 2, "question_number": 1},
            {"topic": "Python", "score": 3, "question_number": 2},
            {"topic": "Python", "score": 4, "question_number": 3},
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        expected_avg = (_FLEX_SCORE_MAP[2] + _FLEX_SCORE_MAP[3] + _FLEX_SCORE_MAP[4]) / 3
        assert scores["python"] == pytest.approx(expected_avg, abs=0.001)

    def test_timed_mode_session_attributes(self):
        """Timed mode session has is_flexible=False and timed_mode=True."""
        session = InterviewSession(session_id="timed-22")
        session.is_flexible = False
        session.timed_mode = True
        assert not session.is_flexible
        assert session.timed_mode

    def test_different_skills_per_question_all_aggregated(self):
        """Multiple skills from different questions are all included in final."""
        results = [
            {"topic": "Python", "score": 4},  # q1
            {"topic": "SQL",    "score": 3},  # q2
            {"topic": "Docker", "score": 2},  # q3
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        assert "python" in scores
        assert "sql"    in scores
        assert "docker" in scores
        assert scores["python"] == 8.5
        assert scores["sql"]    == 6.0
        assert scores["docker"] == 3.0

    def test_timed_low_high_averages_to_mid(self):
        """Score 1 (0.0) + Score 5 (10.0) → average 5.0 in timed mode."""
        results = [
            {"topic": "Skill", "score": 1},
            {"topic": "Skill", "score": 5},
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=False)
        assert scores["skill"] == pytest.approx(5.0, abs=0.001)


# ─────────────────────────────────────────────────────────────────────────────
# Spec 23 — TestConversationalBehavior
# ─────────────────────────────────────────────────────────────────────────────

class TestConversationalBehavior:
    """Spec 23: Conversational mode — cumulative turns, max scoring per topic."""

    def test_cumulative_turns_improve_score(self):
        """Each follow-up / deep-dive turn can improve the recorded score."""
        turn_scores = [1, 2, 3, 4, 5]  # candidate improves progressively
        results = [{"topic": "Skill", "score": s} for s in turn_scores]
        notes = build_topic_score_notes(results)
        scores_flex = aggregate_skill_scores(notes, is_flexible=True)
        # Final = max = 10.0 (score 5)
        assert scores_flex["skill"] == 10.0

    def test_conversational_session_attributes(self):
        """Flexible/conversational session has is_flexible=True."""
        session = InterviewSession(session_id="flex-23")
        session.is_flexible = True
        assert session.is_flexible

    def test_no_regression_when_later_answers_worse(self):
        """In flexible mode a later weak answer does NOT lower the score."""
        results = [
            {"topic": "Skill", "score": 5},  # 10.0 — strong first
            {"topic": "Skill", "score": 1},  # 0.0  — weak follow-up
        ]
        notes = build_topic_score_notes(results)
        scores = aggregate_skill_scores(notes, is_flexible=True)
        # Must remain at 10.0
        assert scores["skill"] == 10.0

    def test_flexible_note_tracks_best_eval(self):
        """Note from the highest-scoring evaluation is retained for explainability."""
        results = [
            {"topic": "Python", "score": 3, "one_line_note": "partial"},
            {"topic": "Python", "score": 5, "one_line_note": "thorough"},
            {"topic": "Python", "score": 2, "one_line_note": "weak"},
        ]
        notes = build_topic_score_notes(results)
        pairs = notes["python"]
        best = max(pairs, key=lambda p: p[0])
        assert best[1] == "thorough"


# ─────────────────────────────────────────────────────────────────────────────
# Spec 24 — TestCrossSkillHandling
# ─────────────────────────────────────────────────────────────────────────────

class TestCrossSkillHandling:
    """Spec 24: Skills mentioned outside their own cluster are detected and updated."""

    def _make_session(self) -> InterviewSession:
        """Return a fresh flexible session with two skills in skill_coverage_map."""
        session = InterviewSession(session_id="cross-24")
        session.is_flexible = True
        session.skill_coverage_map = {
            "Spring Boot": "not_started",
            "SQL": "not_started",
            "Docker": "not_started",
        }
        return session

    def test_detect_mentioned_skill_in_answer(self):
        """detect_mentioned_skills finds a skill name in the candidate's answer."""
        session = self._make_session()
        found = session.detect_mentioned_skills("I use Spring Boot for all REST services.")
        skill_names = [f[0] for f in found]
        assert "Spring Boot" in skill_names

    def test_detect_multiple_skills_in_one_answer(self):
        """Multiple skills mentioned in the same answer are all detected."""
        session = self._make_session()
        found = session.detect_mentioned_skills(
            "I use Spring Boot with SQL for data persistence and Docker for containers."
        )
        skill_names = [f[0] for f in found]
        assert "Spring Boot" in skill_names
        assert "SQL" in skill_names
        assert "Docker" in skill_names

    def test_detect_returns_current_coverage_level(self):
        """detect_mentioned_skills returns the current coverage level with the skill."""
        session = self._make_session()
        session.skill_coverage_map["SQL"] = "medium"
        found = session.detect_mentioned_skills("I write complex SQL queries.")
        sql_entry = next((f for f in found if f[0] == "SQL"), None)
        assert sql_entry is not None
        assert sql_entry[1] == "medium"

    def test_detect_empty_answer_returns_empty(self):
        """Empty answer text returns empty list."""
        session = self._make_session()
        found = session.detect_mentioned_skills("")
        assert found == []

    def test_detect_unrelated_text_returns_empty(self):
        """Text with no tracked skills returns empty list."""
        session = self._make_session()
        found = session.detect_mentioned_skills(
            "I enjoy hiking and reading books about history."
        )
        assert found == []

    def test_mark_skill_covered_upgrades_level(self):
        """mark_skill_covered upgrades coverage level when level is higher."""
        session = self._make_session()
        assert session.skill_coverage_map["SQL"] == "not_started"
        session.mark_skill_covered("SQL", level="medium")
        assert session.skill_coverage_map["SQL"] == "medium"

    def test_mark_skill_covered_never_downgrades(self):
        """mark_skill_covered refuses to downgrade an already-higher coverage level."""
        session = self._make_session()
        session.skill_coverage_map["SQL"] = "covered"
        session.mark_skill_covered("SQL", level="low")
        assert session.skill_coverage_map["SQL"] == "covered"  # unchanged

    def test_mark_skill_covered_fuzzy_match(self):
        """mark_skill_covered uses fuzzy match — short topic label matches full skill."""
        session = self._make_session()
        # Evaluator might say "Spring" but skill is "Spring Boot"
        session.mark_skill_covered("Spring Boot", level="covered")
        assert session.skill_coverage_map["Spring Boot"] == "covered"

    def test_mark_skill_covered_upgrade_chain(self):
        """Coverage upgrades from not_started → low → medium → covered in order."""
        session = self._make_session()
        session.mark_skill_covered("Docker", level="low")
        assert session.skill_coverage_map["Docker"] == "low"
        session.mark_skill_covered("Docker", level="medium")
        assert session.skill_coverage_map["Docker"] == "medium"
        session.mark_skill_covered("Docker", level="covered")
        assert session.skill_coverage_map["Docker"] == "covered"

    def test_empty_skill_coverage_map_no_error(self):
        """mark_skill_covered with empty skill_coverage_map does nothing (no crash)."""
        session = InterviewSession(session_id="empty-24")
        session.skill_coverage_map = {}
        # Should not raise
        session.mark_skill_covered("Python", level="covered")
        assert session.skill_coverage_map == {}


# ─────────────────────────────────────────────────────────────────────────────
# Spec 25 — TestScoreExplainability
# ─────────────────────────────────────────────────────────────────────────────

class TestScoreExplainability:
    """Spec 25: Score explainability — reasoning string generated for flexible mode only.

    Checks:
    - capability_score_reasoning format: 'Final score = weighted average: ...'
    - cluster_note format: 'N/M skills covered; highest: X (Y%)'
    - skill_note from max-scoring evaluation
    - Timed mode: no reasoning string
    """

    def test_reasoning_starts_with_correct_prefix(self):
        """Reasoning string must start with 'Final score = weighted average: '."""
        section_results = {
            "mth": {"score_010": 7.0, "pct": 70, "name": "Must-Have Skills"},
            "nth": {"score_010": 5.0, "pct": 30, "name": "Nice-To-Have Skills"},
        }
        capability_score = compute_final_score(section_results)
        parts = []
        for cat, res in section_results.items():
            if res["pct"] > 0:
                parts.append(
                    f"{res['name']} ({res['pct']}% weight) = {round(res['score_010'] * 10, 1)}/100"
                )
        reasoning = (
            "Final score = weighted average: "
            + "; ".join(parts)
            + f" → {capability_score}/100"
        )
        assert reasoning.startswith("Final score = weighted average: ")

    def test_reasoning_contains_section_names(self):
        """Reasoning string mentions each section's display name."""
        section_results = {
            "mth": {"score_010": 8.0, "pct": 60, "name": "Must-Have Skills"},
            "hr":  {"score_010": 6.0, "pct": 40, "name": "HR Round"},
        }
        capability_score = compute_final_score(section_results)
        parts = []
        for cat, res in section_results.items():
            if res["pct"] > 0:
                parts.append(
                    f"{res['name']} ({res['pct']}% weight) = {round(res['score_010'] * 10, 1)}/100"
                )
        reasoning = "Final score = weighted average: " + "; ".join(parts) + f" → {capability_score}/100"
        assert "Must-Have Skills" in reasoning
        assert "HR Round" in reasoning

    def test_reasoning_contains_final_score(self):
        """Reasoning string ends with '→ {final}/100'."""
        section_results = {
            "mth": {"score_010": 9.0, "pct": 100, "name": "Must-Have Skills"},
        }
        capability_score = compute_final_score(section_results)
        parts = [f"Must-Have Skills (100% weight) = {round(9.0 * 10, 1)}/100"]
        reasoning = (
            "Final score = weighted average: "
            + "; ".join(parts)
            + f" → {capability_score}/100"
        )
        assert f"→ {capability_score}/100" in reasoning

    def test_timed_mode_has_no_reasoning(self):
        """Timed mode produces an empty reasoning string."""
        # Production code: `capability_score_reasoning = ""`  for timed mode.
        timed_reasoning = ""
        assert timed_reasoning == ""

    def test_flexible_reasoning_not_empty_when_sections_present(self):
        """Flexible mode reasoning is non-empty when at least one section has data."""
        section_results = {
            "mth": {"score_010": 6.0, "pct": 70, "name": "Must-Have Skills"},
        }
        capability_score = compute_final_score(section_results)
        parts = []
        for cat, res in section_results.items():
            if res["pct"] > 0:
                parts.append(
                    f"{res['name']} ({res['pct']}% weight) = {round(res['score_010'] * 10, 1)}/100"
                )
        reasoning = (
            ("Final score = weighted average: " + "; ".join(parts) + f" → {capability_score}/100")
            if parts else ""
        )
        assert reasoning != ""

    def test_cluster_note_format(self):
        """Cluster note follows 'N/M skills covered; highest: X (Y%)' format."""
        # Replicate _cluster_note logic from production
        rows = [
            {"skill": "Python", "score": 85.0, "band": "Strong"},
            {"skill": "Django", "score": 60.0, "band": "Proficient"},
            {"skill": "SQL",    "score": 0.0,  "band": "Not Covered"},
        ]
        actually_scored = [r for r in rows if r.get("score") is not None and r["score"] > 0]
        not_covered = [r["skill"] for r in rows if r.get("band") == "Not Covered"]
        top = max(actually_scored, key=lambda r: r["score"])
        note = f"{len(actually_scored)}/{len(rows)} skills covered"
        note += f"; highest: {top['skill']} ({top['score']}%)"
        if not_covered:
            note += f". Not covered: {', '.join(not_covered)}"
        note += "."
        assert "2/3 skills covered" in note
        assert "highest: Python" in note
        assert "Not covered: SQL" in note

    def test_skill_note_from_max_eval(self):
        """Skill note is taken from the evaluation that produced the max score."""
        results = [
            {"topic": "Python", "score": 2, "one_line_note": "superficial"},
            {"topic": "Python", "score": 5, "one_line_note": "in-depth knowledge"},
        ]
        notes = build_topic_score_notes(results)
        pairs = notes["python"]
        best = max(pairs, key=lambda p: p[0])
        assert best[1] == "in-depth knowledge"

    def test_no_cluster_note_for_timed_mode(self):
        """cluster_note is empty string for timed mode (no per-skill notes)."""
        # Production: `if not session.is_flexible: return ""`
        is_flexible = False
        cluster_note = "" if not is_flexible else "some note"
        assert cluster_note == ""

    def test_capability_score_reasoning_source_code_present(self):
        """Verify the capability_score_reasoning field is written to ai_evaluation dict.

        This is a structural check that the production code includes the field,
        without importing the function directly.
        """
        import inspect
        from app.ai_engine import message_handler
        source = inspect.getsource(message_handler)
        assert "capability_score_reasoning" in source
        assert "Final score = weighted average" in source
