"""
Proctoring risk computation utility.

Used by both AI interview completion (services/ai_interview.py) and
assessment result retrieval (routers/assessments.py) to produce a
consistent, severity-weighted risk score and risk level.

Severity point weights
----------------------
minor / low     → 1 pt
moderate / medium → 2 pts
severe / high / critical → 3 pts

Count-aware upgrades
--------------------
tab_switch: the 2nd+ occurrence is treated as moderate (2 pts) rather
than minor (1 pt), matching the spec:
  "One tab switch → Minor, Multiple tab switches → Moderate"

Risk classification
-------------------
score 0                              → "none"
1 ≤ score ≤ low_threshold  (def 3)  → "low"
low < score ≤ medium_threshold (def 8) → "medium"
score > medium_threshold             → "high"
"""
from __future__ import annotations
from typing import Any


# ──────────────────────────────────────────────────────────────────────────────
# Severity → point weight
# ──────────────────────────────────────────────────────────────────────────────
_SEVERITY_POINTS: dict[str, int] = {
    "minor": 1, "low": 1,
    "moderate": 2, "medium": 2,
    "severe": 3, "high": 3, "critical": 3,
}

# Events whose 2nd+ occurrence is bumped one tier (count-aware).
# Value = (threshold_count, upgraded_points)
#   threshold_count = after this many occurrences, additional ones get upgraded_points
_COUNT_UPGRADES: dict[str, tuple[int, int]] = {
    "tab_switch": (1, 2),   # 1st=minor(1pt), 2nd+=moderate(2pts)
}


def compute_proctoring_risk(
    violations: list[dict[str, Any]],
    low_threshold: int = 3,
    medium_threshold: int = 8,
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

    Returns:
        {
          "score":            int,          # total weighted points
          "risk_level":       str,          # "none"|"low"|"medium"|"high"
          "flags":            list[dict],   # [{"type": et, "count": n}, ...]
          "violation_counts": dict[str,int] # {event_type: count}
        }
    """
    # Sort by timestamp (ascending) so count-upgrade logic is deterministic
    sorted_violations = sorted(
        violations,
        key=lambda v: v.get("timestamp") or "",
    )

    # Count occurrences per event type
    violation_counts: dict[str, int] = {}
    for v in sorted_violations:
        et = v.get("event_type") or ""
        violation_counts[et] = violation_counts.get(et, 0) + 1

    # Score each violation in chronological order
    seen_per_type: dict[str, int] = {}
    total_score = 0

    for v in sorted_violations:
        et = v.get("event_type") or ""
        raw_sev = (v.get("severity") or "low").lower()
        seen_per_type[et] = seen_per_type.get(et, 0) + 1
        occurrence = seen_per_type[et]

        base_pts = _SEVERITY_POINTS.get(raw_sev, 1)

        # Apply count-aware upgrade if configured
        if et in _COUNT_UPGRADES:
            threshold, upgraded_pts = _COUNT_UPGRADES[et]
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
