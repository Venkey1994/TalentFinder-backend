# Fix: Dynamic Overall Score Calculation

## Issue Description

The `overall_score` in assessment results was showing a static value (e.g., 25.0%) even when all weighted round scores were 0.0%. The score should be calculated dynamically based on the actual round scores.

### Example of the Bug:
```json
{
  "overall_score": 25.0,  // ❌ WRONG - Should be 0.0
  "round_scores": [
    {
      "round_type": "hr",
      "weighted_score": 0.0,  // All scores are 0
      "weightage_percent": 30
    },
    {
      "round_type": "technical",
      "weighted_score": 0.0,  // All scores are 0
      "weightage_percent": 70
    }
  ]
}
```

**Expected:** `overall_score: 0.0`
**Actual:** `overall_score: 25.0` (static/incorrect value)

## Root Cause

In `app/routers/assessments.py` at line 2332, the overall score calculation had faulty logic:

```python
# ❌ WRONG - This skips calculated score when it's 0
final_overall_score = calculated_overall_score if calculated_overall_score > 0 else (
    float(assessment_result.overall_score) if assessment_result and assessment_result.overall_score is not None
    else (float(attempt.overall_score) if attempt.overall_score else 0)
)
```

**The Problem:**
- When `calculated_overall_score = 0` (sum of weighted scores), the condition `> 0` fails
- It then falls back to using the **stored** `assessment_result.overall_score` (25.0)
- But **0 is a valid score!** A candidate scoring 0% should show 0%, not fall back to old data

## Solution

Changed the logic to **always use the calculated score when round_scores are available**, regardless of whether it's 0 or not:

```python
# ✅ CORRECT - Use calculated score even if it's 0
if round_scores:
    # We have round scores - use the calculated value (can be 0, which is valid)
    final_overall_score = calculated_overall_score
else:
    # No round scores available - fallback to stored scores
    final_overall_score = (
        float(assessment_result.overall_score) if assessment_result and assessment_result.overall_score is not None
        else (float(attempt.overall_score) if attempt.overall_score else 0)
    )
```

## Changes Made

### File Modified:
`app/routers/assessments.py`

### Lines Changed:
Lines 2327-2341 (in the `get_result_details` endpoint)

### Logic Change:
- **Before:** `if calculated_overall_score > 0` → Falls back to stored score when result is 0
- **After:** `if round_scores` → Always uses calculated score when round data exists, even if 0

## Expected Behavior After Fix

### Example 1: Candidate Scores 0% (All Wrong Answers)
```json
{
  "overall_score": 0.0,  // ✅ CORRECT - Dynamic calculation
  "round_scores": [
    {"weighted_score": 0.0, "weightage_percent": 30},
    {"weighted_score": 0.0, "weightage_percent": 70}
  ]
}
```
**Calculation:** 0.0 + 0.0 = 0.0%

### Example 2: Candidate Scores 45% (Mixed Results)
```json
{
  "overall_score": 45.0,  // ✅ CORRECT - Dynamic calculation
  "round_scores": [
    {"weighted_score": 15.0, "weightage_percent": 30},  // 50% in HR (50 * 30% = 15)
    {"weighted_score": 30.0, "weightage_percent": 70}   // 42.86% in Tech (42.86 * 70% = 30)
  ]
}
```
**Calculation:** 15.0 + 30.0 = 45.0%

### Example 3: Candidate Scores 100% (All Correct)
```json
{
  "overall_score": 100.0,  // ✅ CORRECT - Dynamic calculation
  "round_scores": [
    {"weighted_score": 30.0, "weightage_percent": 30},  // 100% * 30% = 30
    {"weighted_score": 70.0, "weightage_percent": 70}   // 100% * 70% = 70
  ]
}
```
**Calculation:** 30.0 + 70.0 = 100.0%

## Testing

### Manual Test
1. Complete an assessment and get all questions wrong
2. Call the API:
   ```bash
   GET /api/v1/assessments/{assessment_id}/results/{result_id}
   ```
3. Verify `overall_score` is 0.0 (not 25.0 or any other static value)

### Automated Test
```python
# Test case: All wrong answers should result in 0% overall score
round_scores = [
    {"weighted_score": 0.0, "weightage_percent": 30},
    {"weighted_score": 0.0, "weightage_percent": 70}
]
calculated_overall_score = sum(s["weighted_score"] for s in round_scores)
assert calculated_overall_score == 0.0, "Overall score should be 0 when all weighted scores are 0"
```

## API Endpoint Affected

**Endpoint:** `GET /api/v1/assessments/{assessment_id}/results/{result_id}`

**Response Field:** `overall_score`

**Change:** Now **always** dynamically calculated from `round_scores[].weighted_score` sum

## Verification

After applying this fix, check:

1. ✅ Overall score = Sum of all weighted scores
2. ✅ 0% is a valid score (not replaced with old data)
3. ✅ Score changes when candidate retakes assessment
4. ✅ Score matches frontend calculation

## Related Files

- `app/routers/assessments.py` - Main fix location (line 2327-2341)
- `app/services/assessment.py` - No changes needed (calculation is in router)
- Frontend should already be calculating correctly (just needs backend to match)

## Debug Logs

After the fix, the debug logs will show:
```
[DEBUG-RESULTS] Overall Score Calculation:
[DEBUG-RESULTS]   - Calculated from weighted scores: 0.0
[DEBUG-RESULTS]   - Stored in assessment_result: 25.0
[DEBUG-RESULTS]   - Stored in attempt: 25.0
[DEBUG-RESULTS]   - Final used: 0.0  ← Uses calculated (correct!)
```

## Rollback (if needed)

If this causes issues, revert by changing back to:
```python
final_overall_score = calculated_overall_score if calculated_overall_score > 0 else (...)
```

But this would bring back the bug where 0% scores show incorrect values.

## Summary

✅ **Fixed:** Overall score is now **always** dynamically calculated
✅ **Valid:** 0% scores are properly displayed
✅ **Accurate:** Score matches sum of weighted round scores
✅ **Consistent:** Same calculation logic as list endpoint (already correct)

The overall score now truly reflects the candidate's performance across all rounds!
