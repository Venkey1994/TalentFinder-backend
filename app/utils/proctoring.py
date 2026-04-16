"""
Proctoring risk computation utility.

Used by both AI interview completion (services/ai_interview.py) and
assessment result retrieval (routers/assessments.py) to produce a
consistent, severity-weighted risk score and risk level.

Severity point weights
----------------------
Default weights mirror the historical hardcoded values:
  minor / low                → 1 pt
  moderate / medium          → 2 pts
  severe / high / critical   → 3 pts

These defaults can be overridden per organization via the
ProctoringSettings row (severity_minor_points / severity_moderate_points /
severity_severe_points) — pass the resolved values through the
``severity_points`` argument to :func:`compute_proctoring_risk`, or use the
:func:`severity_points_from_settings` helper to build the dict from a
ProctoringSettings instance.

Count-aware upgrades
--------------------
tab_switch: the 2nd+ occurrence is treated as moderate rather than minor,
matching the spec:
  "One tab switch → Minor, Multiple tab switches → Moderate"

Risk classification
-------------------
score 0                                 → "none"
1 ≤ score ≤ low_threshold     (def 3)  → "low"
low < score ≤ medium_threshold (def 8) → "medium"
score > medium_threshold                → "high"

Both thresholds come from ProctoringSettings too (violation_low_threshold
and violation_medium_threshold).
"""
from __future__ import annotations
from typing import Any, Optional


# ──────────────────────────────────────────────────────────────────────────────
# Severity → point weight (defaults)
# ──────────────────────────────────────────────────────────────────────────────
# Ordered so every backend severity label maps to exactly one of three tiers.
_SEVERITY_ALIASES = {
    "minor":    "minor",
    "low":      "minor",
    "moderate": "moderate",
    "medium":   "moderate",
    "severe":   "severe",
    "high":     "severe",
    "critical": "severe",
}

DEFAULT_SEVERITY_POINTS: dict[str, int] = {
    "minor": 1,
    "moderate": 2,
    "severe": 3,
}


def severity_points_from_settings(p_settings) -> dict[str, int]:
    """Build a severity → point mapping from a ProctoringSettings row.

    Accepts None / missing attributes gracefully and falls back to the
    historical 1/2/3 defaults, so existing callers that forget to pass
    settings keep their current behavior.
    """
    def _pick(attr: str, default: int) -> int:
        if p_settings is None:
            return default
        val = getattr(p_settings, attr, None)
        return int(val) if val is not None else default
    return {
        "minor":    _pick("severity_minor_points", DEFAULT_SEVERITY_POINTS["minor"]),
        "moderate": _pick("severity_moderate_points", DEFAULT_SEVERITY_POINTS["moderate"]),
        "severe":   _pick("severity_severe_points", DEFAULT_SEVERITY_POINTS["severe"]),
    }


def _resolve_severity_points(severity_points: Optional[dict[str, int]]) -> dict[str, int]:
    """Expand a tier-keyed dict (minor/moderate/severe) into a full alias map."""
    tiered = {**DEFAULT_SEVERITY_POINTS, **(severity_points or {})}
    return {alias: tiered[tier] for alias, tier in _SEVERITY_ALIASES.items()}


def compute_proctoring_risk(
    violations: list[dict[str, Any]],
    low_threshold: int = 3,
    medium_threshold: int = 8,
    severity_points: Optional[dict[str, int]] = None,
) -> dict[str, Any]:
    """
    Compute a weighted proctoring risk score and risk classification.

    Args:
        violations: list of violation dicts, each with at least
                    ``event_type`` (str) and ``severity`` (str).
                    Optionally includes ``timestamp`` (ISO str) for
                    ordering — earliest events are processed first.
        low_threshold:    score ≤ this  → "low" risk
        medium_threshold: score ≤ this  → "medium" risk; above → "high"
        severity_points:  optional tier → points override, e.g.
                          ``{"minor": 1, "moderate": 2, "severe": 3}``.
                          Build this from a ProctoringSettings row using
                          :func:`severity_points_from_settings`. Missing tiers
                          fall back to :data:`DEFAULT_SEVERITY_POINTS`.

    Returns:
        {
          "score":            int,          # total weighted points
          "risk_level":       str,          # "none"|"low"|"medium"|"high"
          "flags":            list[dict],   # [{"type": et, "count": n}, ...]
          "violation_counts": dict[str,int] # {event_type: count}
        }
    """
    resolved_points = _resolve_severity_points(severity_points)
    # The count-aware upgrade for tab_switch moves the 2nd+ occurrence from
    # the "minor" tier to the "moderate" tier. We resolve that dynamically
    # against `resolved_points` so a tenant that redefines moderate=4 still
    # gets the upgrade (4 pts instead of 2) without any other code change.
    moderate_pts = resolved_points.get("moderate", DEFAULT_SEVERITY_POINTS["moderate"])
    count_upgrades: dict[str, tuple[int, int]] = {
        "tab_switch": (1, moderate_pts),  # 1st=minor, 2nd+=moderate
    }

    # Sort by timestamp (ascending) so count-upgrade logic is deterministic
    sorted_violations = sorted(
        violations,
        key=lambda v: v.get("timestamp") or "",
    )

    # Count occurrences per event type. "info"-severity events (session_paused /
    # session_resumed and any future informational timeline markers) are
    # excluded so they don't inflate the flags list OR the risk score.
    violation_counts: dict[str, int] = {}
    for v in sorted_violations:
        et = v.get("event_type") or ""
        raw_sev = (v.get("severity") or "low").lower()
        if raw_sev == "info":
            continue
        violation_counts[et] = violation_counts.get(et, 0) + 1

    # Score each violation in chronological order
    seen_per_type: dict[str, int] = {}
    total_score = 0

    for v in sorted_violations:
        et = v.get("event_type") or ""
        raw_sev = (v.get("severity") or "low").lower()
        # Skip informational events — they are recorded for timeline display
        # only and must not contribute to the candidate's risk score.
        if raw_sev == "info":
            continue
        seen_per_type[et] = seen_per_type.get(et, 0) + 1
        occurrence = seen_per_type[et]

        base_pts = resolved_points.get(raw_sev, resolved_points["minor"])

        # Apply count-aware upgrade if configured
        if et in count_upgrades:
            threshold, upgraded_pts = count_upgrades[et]
            if occurrence > threshold:
                base_pts = max(base_pts, upgraded_pts)  # never downgrade

        total_score += base_pts

    # Build flags list (one entry per unique event type)
    flags = [
        {"type": et, "count": cnt}
        for et, cnt in sorted(violation_counts.items())
    ]

    # Classify
    if total_score == 0:
        risk_level = "none"
    elif total_score <= low_threshold:
        risk_level = "low"
    elif total_score <= medium_threshold:
        risk_level = "medium"
    else:
        risk_level = "high"

    return {
        "score": total_score,
        "risk_level": risk_level,
        "flags": flags,
        "violation_counts": violation_counts,
    }


def risk_level_to_integrity_status(risk_level: str) -> str:
    """Map risk_level → AssessmentResult.integrity_status string."""
    return {
        "none": "clean",
        "low": "clean",
        "medium": "suspicious",
        "high": "flagged",
    }.get(risk_level, "clean")
