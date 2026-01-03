# UN04 - Assessment Unit Consumption Rules
## Complete Implementation Documentation

**Status:** ✅ Fully Implemented
**Version:** 1.0
**Last Updated:** 2026-01-03

---

## Table of Contents

1. [Overview](#overview)
2. [Completion-Based Deduction Model](#completion-based-deduction-model)
3. [Architecture](#architecture)
4. [Implementation Details](#implementation-details)
5. [API Reference](#api-reference)
6. [Testing Guide](#testing-guide)
7. [Compliance & Governance](#compliance--governance)

---

## Overview

UN04 implements **partial and full unit deduction** for assessments based on candidate completion percentage. Units are consumed ONLY after completion is evaluated, ensuring fair billing that reflects actual usage.

### Core Principles

1. **Completion-Based Deduction** - Units vary by completion: 0, 0.5, or 1
2. **Post-Completion Evaluation** - Units consumed AFTER assessment completes
3. **No Consumption on Zero Completion** - Abandoned assessments cost nothing
4. **Fair Billing** - Partial completion = partial cost
5. **Atomic Operations** - Result persistence and unit deduction together
6. **Idempotent** - Re-processing doesn't double-charge
7. **Full Audit Trail** - All attempts logged with completion percentage

### Acceptance Criteria Status

| # | Requirement | Status | Implementation |
|---|-------------|--------|----------------|
| 1 | Completion-Based Deduction Model | ✅ Complete | 0, 0.5, or 1 units based on % |
| 2 | Completion Threshold Definitions | ✅ Complete | 0%, 1-99%, 100% thresholds |
| 3 | Post-Completion Evaluation | ✅ Complete | Units consumed AFTER completion |
| 4 | No Deduction on Zero Completion | ✅ Complete | 0% = 0 units |
| 5 | Atomic Deduction & Persistence | ✅ Complete | Result + unit in same flow |
| 6 | Retry & Idempotency Safety | ✅ Complete | completed_at check prevents duplicates |
| 7 | Audit Logging | ✅ Complete | log_assessment_attempt() |
| 8 | Unit Availability Validation | ✅ Complete | Pre-validate before finalization |
| 9 | Tenant Status Enforcement | ✅ Complete | Blocks SUSPENDED/EXPIRED |
| 10 | Compliance & Governance | ✅ Complete | Immutable logs, fair billing |

---

## Completion-Based Deduction Model

### UN04 AC1 & AC2: Unit Deduction Rules

```
┌─────────────────────────────────────────────────────────────┐
│          COMPLETION PERCENTAGE → UNITS CONSUMED             │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  0% Completion      →  0 AS units                          │
│  (No answers)          💰 NO COST                           │
│                        Candidate didn't start or           │
│                        exited immediately                  │
│                                                             │
│  1-99% Completion   →  0.5 AS units                        │
│  (Partial answers)     💰 HALF COST                         │
│                        Candidate started but              │
│                        didn't finish all sections         │
│                                                             │
│  100% Completion    →  1 AS unit                           │
│  (All answered)        💰 FULL COST                         │
│                        Candidate completed                │
│                        entire assessment                  │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### Completion Percentage Calculation

```python
completion_percentage = (answered_questions / total_questions) * 100

# Examples:
# 0 answered out of 30 questions = 0% → 0 units
# 15 answered out of 30 questions = 50% → 0.5 units
# 29 answered out of 30 questions = 96.67% → 0.5 units
# 30 answered out of 30 questions = 100% → 1 unit
```

### Why This Model?

**Fair to Tenants:**
- Don't pay for abandoned assessments (0% = free)
- Pay half for partially engaged candidates (1-99% = 0.5 units)
- Pay full only for complete assessments (100% = 1 unit)

**Fair to Platform:**
- Partial completion still consumed resources (LLM generation, evaluation)
- 0.5 unit charge reflects actual cost incurred

**Encourages Quality:**
- Candidates more likely to complete (tenant doesn't lose full unit on abandonment)
- Tenants can retry with abandoned candidates without full penalty

---

## Architecture

### Consumption Flow

```
┌──────────────────────────────────────────────────────────────┐
│                  CANDIDATE COMPLETES ASSESSMENT               │
│                  POST /candidate/{attempt_id}/complete        │
└────────────────────────┬─────────────────────────────────────┘
                         │
                         ▼
┌──────────────────────────────────────────────────────────────┐
│      UN04 AC8: PRE-VALIDATE UNIT AVAILABILITY                │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  validate_unit_availability(AS, 1)                   │   │
│  │  - Check at least 1 unit available (max possible)    │   │
│  │  - Check tenant status (ACTIVE?)                     │   │
│  │  - DO NOT CONSUME YET                                │   │
│  └──────────────────────────────────────────────────────┘   │
└────────────────────────┬─────────────────────────────────────┘
                         │
            ┌────────────┴────────────┐
            │                         │
            ▼                         ▼
     ┌─────────────┐        ┌──────────────────┐
     │  AVAILABLE  │        │  NOT AVAILABLE   │
     └──────┬──────┘        └────────┬─────────┘
            │                        │
            │                        ▼
            │              ┌──────────────────────┐
            │              │  UN04 AC9: BLOCK     │
            │              │  - INSUFFICIENT_UNITS│
            │              │  - TENANT_SUSPENDED  │
            │              │  - Log BLOCKED       │
            │              └──────────────────────┘
            │
            ▼
┌──────────────────────────────────────────────────────────────┐
│      UN04 AC6: IDEMPOTENCY CHECK                              │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  If attempt.completed_at is not None:                │   │
│  │    Return existing result (no additional units)      │   │
│  └──────────────────────────────────────────────────────┘   │
└────────────────────────┬─────────────────────────────────────┘
            │
            ├─────────────────┬────────────────┐
            │                 │                │
            ▼                 ▼                │
   ┌─────────────────┐  ┌──────────────┐     │
   │ ALREADY         │  │ NOT          │     │
   │ COMPLETED       │  │ COMPLETED    │     │
   │ (Idempotent)    │  │ (New)        │     │
   └────────┬────────┘  └──────┬───────┘     │
            │                  │              │
            │                  ▼              │
            │      ┌────────────────────┐    │
            │      │ UN04 AC3:          │    │
            │      │ COMPLETE ASSESSMENT│    │
            │      │ - Calculate scores │    │
            │      │ - Save results     │    │
            │      │ - Set completed_at │    │
            │      └───────────┬────────┘    │
            │                  │              │
            │      ┌───────────┴──────────┐  │
            │      │                      │  │
            │      ▼                      ▼  │
            │  ┌─────────┐        ┌──────────┐
            │  │ SUCCESS │        │  FAILED  │
            │  └────┬────┘        └─────┬────┘
            │       │                   │
            │       ▼                   ▼
            │  ┌──────────────────────────────┐
            │  │ UN04 AC2: CALCULATE         │
            │  │ - Total questions          │
            │  │ - Answered questions       │
            │  │ - Completion %             │
            │  └──────────┬─────────────────┘
            │             │
            │             ▼
            │  ┌──────────────────────────────┐
            │  │ UN04 AC1: DETERMINE UNITS   │
            │  │ - 0% → 0 units              │
            │  │ - 1-99% → 0.5 units         │
            │  │ - 100% → 1 unit             │
            │  └──────────┬─────────────────┘
            │             │
            │             ▼
            │  ┌──────────────────────────────┐
            │  │ UN04 AC3 & AC5:             │
            │  │ CONSUME UNITS               │
            │  │ - consume_assessment_units()│
            │  │ - Atomic operation          │
            │  └──────────┬─────────────────┘
            │             │
            │             ▼
            │  ┌──────────────────────────────┐
            │  │ UN04 AC7: LOG ATTEMPT       │
            │  │ - Tenant ID                 │
            │  │ - Candidate ID              │
            │  │ - Completion %              │
            │  │ - Units consumed (0/0.5/1)  │
            │  │ - Score, passed             │
            │  └──────────┬─────────────────┘
            │             │
            └─────────────┘
                         │
                         ▼
            ┌─────────────────────┐
            │  RETURN RESPONSE    │
            │  - Assessment result│
            │  - Completion %     │
            │  - Units consumed   │
            │  - Remaining units  │
            └─────────────────────┘
```

---

## Implementation Details

### 1. Completion Calculation Functions

**File:** `/app/middleware/unit_validation.py`

#### `calculate_completion_percentage()`

```python
def calculate_completion_percentage(
    total_questions: int,
    answered_questions: int,
) -> float:
    """
    UN04 AC2: Calculate completion percentage for assessment

    Args:
        total_questions: Total number of questions in assessment
        answered_questions: Number of questions answered by candidate

    Returns:
        Completion percentage (0.0 to 100.0)
    """
    if total_questions == 0:
        return 0.0

    percentage = (answered_questions / total_questions) * 100.0
    return round(percentage, 2)
```

**Examples:**
```python
calculate_completion_percentage(30, 0)   # 0.0%
calculate_completion_percentage(30, 15)  # 50.0%
calculate_completion_percentage(30, 29)  # 96.67%
calculate_completion_percentage(30, 30)  # 100.0%
```

---

#### `determine_unit_deduction()`

```python
def determine_unit_deduction(completion_percentage: float) -> float:
    """
    UN04 AC1 & AC2: Determine AS units to deduct based on completion percentage

    Completion-Based Deduction Model:
    - 0% completion → 0 AS units (candidate didn't start or exited immediately)
    - 1-99% completion → 0.5 AS units (partial completion)
    - 100% completion → 1 AS unit (full completion)

    Args:
        completion_percentage: Completion percentage (0.0 to 100.0)

    Returns:
        Units to deduct: 0, 0.5, or 1
    """
    if completion_percentage == 0:
        # UN04 AC4: No deduction on zero completion
        return 0.0
    elif completion_percentage >= 100:
        # Full completion
        return 1.0
    else:
        # UN04 AC2: Partial completion (1-99%)
        return 0.5
```

**Examples:**
```python
determine_unit_deduction(0.0)    # 0 units
determine_unit_deduction(1.0)    # 0.5 units
determine_unit_deduction(50.0)   # 0.5 units
determine_unit_deduction(99.99)  # 0.5 units
determine_unit_deduction(100.0)  # 1 unit
```

---

### 2. Unit Consumption Function

#### `consume_assessment_units()`

```python
async def consume_assessment_units(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    assessment_id: UUID,
    attempt_id: UUID,
    candidate_id: Optional[UUID],
    candidate_email: str,
    completion_percentage: float,
    units_to_deduct: float,
    overall_score: Optional[float] = None,
    passed: Optional[bool] = None,
) -> tuple[bool, float]:
    """
    UN04 AC3 & AC5: Consume AS units based on assessment completion

    Post-completion evaluation: Units consumed AFTER assessment is evaluated.
    Variable consumption: 0, 0.5, or 1 units based on completion percentage.

    Returns:
        (success, remaining_units)
    """
```

**Features:**
- ✅ Variable unit consumption (0, 0.5, or 1)
- ✅ Called AFTER assessment completion
- ✅ Atomic with result persistence
- ✅ Logs consumption for audit
- ✅ Returns remaining units

---

### 3. Audit Logging Function

#### `log_assessment_attempt()`

```python
async def log_assessment_attempt(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    assessment_id: UUID,
    attempt_id: UUID,
    candidate_id: Optional[UUID],
    candidate_email: str,
    assessment_status: str,
    completion_percentage: float,
    units_consumed: float,
    error_message: Optional[str] = None,
    overall_score: Optional[float] = None,
    passed: Optional[bool] = None,
):
    """
    UN04 AC7: Audit logging for all assessment attempts

    Logs:
    - Tenant ID
    - Candidate ID
    - Assessment ID
    - Completion percentage (KEY for UN04)
    - AS units deducted (0 / 0.5 / 1)
    - Timestamp
    """
```

**Status Values:**
- `COMPLETED` - Assessment completed (with any completion %)
- `FAILED` - Assessment completion failed
- `BLOCKED` - Validation failed (insufficient units, tenant suspended)

---

### 4. Assessment Completion Endpoint

**File:** `/app/routers/assessments.py`

**Endpoint:** `POST /candidate/{attempt_id}/complete`

```python
@router.post("/candidate/{attempt_id}/complete")
async def complete_candidate_assessment(
    attempt_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    """
    Complete the assessment (manual submit or auto-submit at 30 min).
    **Consumes 0, 0.5, or 1 Assessment Unit (AS) based on completion** - UN04

    UN04 Pattern: Complete → Evaluate completion → Consume based on completion %
    - 0% completion → 0 units
    - 1-99% completion → 0.5 units (partial)
    - 100% completion → 1 unit (full)
    """
```

**Flow:**

1. **Get attempt and assessment** (lines 885-905)
2. **Pre-validate availability** (AC8) - lines 918-943
3. **Check idempotency** (AC6) - lines 946-969
4. **Complete assessment** (AC3) - lines 972-993
5. **Calculate completion %** (AC2) - lines 996-1000
6. **Determine units** (AC1) - line 1003
7. **Consume units** (AC3, AC5) - lines 1008-1026
8. **Log attempt** (AC7) - lines 1029-1042
9. **Return response** with completion info - lines 1054-1068

---

## API Reference

### Request

```http
POST /api/v1/assessments/candidate/{attempt_id}/complete
```

**No request body required** - uses attempt_id from URL.

---

### Response (Full Completion)

```json
{
  "id": "770e8400-e29b-41d4-a716-446655440002",
  "assessment_id": "550e8400-e29b-41d4-a716-446655440000",
  "overall_score": 85.5,
  "passed": true,
  "completed_at": "2026-01-03T12:00:00Z",
  "completion_percentage": 100.0,
  "units_consumed": 1,
  "remaining_units": 499,
  "answered_questions": 30,
  "total_questions": 30
}
```

**Key Fields:**
- `completion_percentage`: 100.0 (all questions answered)
- `units_consumed`: 1 (full completion = 1 unit)
- `answered_questions`: 30
- `total_questions`: 30

---

### Response (Partial Completion)

```json
{
  "id": "770e8400-e29b-41d4-a716-446655440002",
  "assessment_id": "550e8400-e29b-41d4-a716-446655440000",
  "overall_score": 42.0,
  "passed": false,
  "completed_at": "2026-01-03T12:00:00Z",
  "completion_percentage": 50.0,
  "units_consumed": 0.5,
  "remaining_units": 499.5,
  "answered_questions": 15,
  "total_questions": 30
}
```

**Key Fields:**
- `completion_percentage`: 50.0 (half answered)
- `units_consumed`: 0.5 (partial completion = half unit)
- `remaining_units`: 499.5 (fractional units supported)

---

### Response (Zero Completion / Abandoned)

```json
{
  "id": "770e8400-e29b-41d4-a716-446655440002",
  "assessment_id": "550e8400-e29b-41d4-a716-446655440000",
  "overall_score": 0,
  "passed": false,
  "completed_at": "2026-01-03T12:00:00Z",
  "completion_percentage": 0.0,
  "units_consumed": 0,
  "remaining_units": 500,
  "answered_questions": 0,
  "total_questions": 30
}
```

**Key Fields:**
- `completion_percentage`: 0.0 (no questions answered)
- `units_consumed`: 0 (zero completion = free!)
- `remaining_units`: 500 (unchanged)

---

### Response (Idempotent / Already Completed)

```json
{
  "id": "770e8400-e29b-41d4-a716-446655440002",
  "assessment_id": "550e8400-e29b-41d4-a716-446655440000",
  "overall_score": 85.5,
  "passed": true,
  "completed_at": "2026-01-03T11:00:00Z",
  "completion_percentage": 100.0,
  "units_consumed": 1,
  "remaining_units": 499,
  "answered_questions": 30,
  "total_questions": 30,
  "idempotent": true
}
```

**Key Fields:**
- `idempotent`: true (indicates this was a duplicate request)
- `units_consumed`: 1 (from original completion, not this request)

---

## Testing Guide

### Test Scenarios

#### Scenario 1: Full Completion (100%)

**Setup:**
- Assessment with 30 questions
- Candidate answers all 30 questions
- Tenant has 100 AS units

**Steps:**
1. Candidate completes all 30 questions
2. POST to `/candidate/{attempt_id}/complete`

**Expected Results:**
- ✅ Response: `completion_percentage: 100.0`
- ✅ Response: `units_consumed: 1`
- ✅ Response: `remaining_units: 99`
- ✅ Database: Unit pool shows 99 AS units
- ✅ Audit log: 1 entry with `units_consumed: 1.0`, `status: COMPLETED`

---

#### Scenario 2: Partial Completion (50%)

**Setup:**
- Assessment with 30 questions
- Candidate answers 15 questions (50%)
- Tenant has 100 AS units

**Steps:**
1. Candidate answers 15 out of 30 questions
2. POST to `/candidate/{attempt_id}/complete`

**Expected Results:**
- ✅ Response: `completion_percentage: 50.0`
- ✅ Response: `units_consumed: 0.5`
- ✅ Response: `remaining_units: 99.5`
- ✅ Database: Unit pool shows 99.5 AS units
- ✅ Audit log: 1 entry with `units_consumed: 0.5`, `status: COMPLETED`

---

#### Scenario 3: Zero Completion (Abandoned)

**Setup:**
- Assessment with 30 questions
- Candidate answers 0 questions (abandoned/exited immediately)
- Tenant has 100 AS units

**Steps:**
1. Candidate doesn't answer any questions
2. POST to `/candidate/{attempt_id}/complete`

**Expected Results:**
- ✅ Response: `completion_percentage: 0.0`
- ✅ Response: `units_consumed: 0`
- ✅ Response: `remaining_units: 100`
- ✅ Database: Unit pool shows 100 AS units (unchanged)
- ✅ Audit log: 1 entry with `units_consumed: 0`, `status: COMPLETED`

**Key Point:** Tenant is NOT charged for abandoned assessments!

---

#### Scenario 4: Near-Full Completion (96.67%)

**Setup:**
- Assessment with 30 questions
- Candidate answers 29 questions (one missed)
- Tenant has 100 AS units

**Steps:**
1. Candidate answers 29 out of 30 questions
2. POST to `/candidate/{attempt_id}/complete`

**Expected Results:**
- ✅ Response: `completion_percentage: 96.67`
- ✅ Response: `units_consumed: 0.5` (not 1 - still partial!)
- ✅ Response: `remaining_units: 99.5`
- ✅ Database: Unit pool shows 99.5 AS units
- ✅ Audit log: 1 entry with `units_consumed: 0.5`, `status: COMPLETED`

**Important:** Only 100% completion gets full unit charge!

---

#### Scenario 5: Idempotent Request (Already Completed)

**Setup:**
- Assessment already completed (completed_at is set)
- Previous completion was 100% (1 unit consumed)
- Tenant has 99 AS units remaining

**Steps:**
1. POST to `/candidate/{attempt_id}/complete` again

**Expected Results:**
- ✅ Response: Existing completion data returned
- ✅ Response: `units_consumed: 1` (from original)
- ✅ Response: `remaining_units: 99`
- ✅ Response: `idempotent: true`
- ✅ Database: Unit pool still shows 99 AS units (no additional consumption)
- ✅ Audit log: No new entry (idempotent request doesn't log)

---

#### Scenario 6: Insufficient Units

**Setup:**
- Assessment with 30 questions
- Candidate completes all 30 questions
- Tenant has 0 AS units

**Steps:**
1. Candidate completes assessment
2. POST to `/candidate/{attempt_id}/complete`

**Expected Results:**
- ❌ Response: HTTP 402 Payment Required
- ❌ Error: `INSUFFICIENT_UNITS`
- ❌ Assessment finalization blocked
- ✅ Unit pool: 0 units (unchanged)
- ✅ Audit log: 1 entry with `status: BLOCKED`, `units_consumed: 0`

---

#### Scenario 7: Tenant Suspended

**Setup:**
- Assessment with 30 questions
- Candidate completes all 30 questions
- Tenant has 100 AS units BUT status is SUSPENDED

**Steps:**
1. Candidate completes assessment
2. POST to `/candidate/{attempt_id}/complete`

**Expected Results:**
- ❌ Response: HTTP 402 Payment Required
- ❌ Error: `TENANT_SUSPENDED`
- ❌ Assessment finalization blocked
- ✅ Unit pool: 100 units (unchanged)
- ✅ Audit log: 1 entry with `status: BLOCKED`, `units_consumed: 0`

---

### Manual Testing Checklist

```markdown
### Pre-requisites
- [ ] Tenant with known unit balance (e.g., 100 AS units)
- [ ] Assessment created with 30 questions
- [ ] Assessment invitation sent to candidate

### Test 1: Full completion (100%)
- [ ] Candidate answers all 30 questions
- [ ] Complete assessment
- [ ] Verify HTTP 200 response
- [ ] Verify `completion_percentage: 100.0`
- [ ] Verify `units_consumed: 1`
- [ ] Verify `remaining_units` decreased by 1
- [ ] Check database: unit pool shows 99 AS units
- [ ] Check audit log: COMPLETED with 1 unit consumed

### Test 2: Partial completion (50%)
- [ ] Candidate answers 15 out of 30 questions
- [ ] Complete assessment
- [ ] Verify HTTP 200 response
- [ ] Verify `completion_percentage: 50.0`
- [ ] Verify `units_consumed: 0.5`
- [ ] Verify `remaining_units` decreased by 0.5
- [ ] Check database: unit pool shows fractional balance (e.g., 99.5)
- [ ] Check audit log: COMPLETED with 0.5 units consumed

### Test 3: Zero completion (abandoned)
- [ ] Candidate answers 0 questions
- [ ] Complete assessment
- [ ] Verify HTTP 200 response
- [ ] Verify `completion_percentage: 0.0`
- [ ] Verify `units_consumed: 0`
- [ ] Verify `remaining_units` unchanged
- [ ] Check database: unit pool unchanged
- [ ] Check audit log: COMPLETED with 0 units consumed

### Test 4: Near-full completion (96.67%)
- [ ] Candidate answers 29 out of 30 questions
- [ ] Complete assessment
- [ ] Verify `completion_percentage: 96.67`
- [ ] Verify `units_consumed: 0.5` (NOT 1!)
- [ ] Verify partial unit charge applied

### Test 5: Idempotent request
- [ ] Complete assessment once (track units consumed)
- [ ] Complete same assessment again
- [ ] Verify HTTP 200 response
- [ ] Verify `idempotent: true` in response
- [ ] Verify no additional units consumed
- [ ] Verify same completion data returned

### Test 6: Insufficient units
- [ ] Reduce tenant unit balance to 0
- [ ] Attempt to complete assessment
- [ ] Verify HTTP 402 Payment Required
- [ ] Verify error mentions insufficient units
- [ ] Verify assessment not finalized
- [ ] Verify unit balance still 0
- [ ] Check audit log: BLOCKED entry

### Test 7: Tenant suspended
- [ ] Set tenant status to SUSPENDED
- [ ] Attempt to complete assessment
- [ ] Verify HTTP 402 Payment Required
- [ ] Verify error mentions tenant suspended
- [ ] Verify assessment not finalized
- [ ] Check audit log: BLOCKED entry
```

---

## Compliance & Governance

### UN04 AC10: Compliance & Governance

#### 1. Fair Billing

**How UN04 Ensures Fair Billing:**

- ✅ **No charge for abandoned assessments** - 0% completion = 0 units
- ✅ **Half charge for partial completion** - 1-99% = 0.5 units
- ✅ **Full charge only for complete assessments** - 100% = 1 unit
- ✅ **Transparent pricing** - Completion % shown in response
- ✅ **Fractional units supported** - 99.5 units is valid

**Example Billing Scenarios:**

```
Scenario A: Technical Issues
- Candidate starts but browser crashes at 20%
- Units consumed: 0.5 (fair - candidate engaged, platform used resources)
- Tenant can retry without full penalty

Scenario B: Candidate Abandonment
- Candidate opens assessment but never answers
- Units consumed: 0 (fair - no actual effort from candidate)
- Tenant pays nothing for no-show

Scenario C: Strategic Partial Completion
- Candidate realizes they're underqualified, stops at 40%
- Units consumed: 0.5 (fair - candidate tried, platform evaluated)
- Tenant gets partial data at partial cost
```

#### 2. Transparency

**Audit Trail Provides:**

- ✅ **Completion percentage** - Exact % for every attempt
- ✅ **Units consumed** - 0, 0.5, or 1 clearly logged
- ✅ **Answered vs total questions** - Full breakdown
- ✅ **Pass/fail status** - Assessment result
- ✅ **Timestamp** - When assessment completed
- ✅ **Candidate ID** - Who took the assessment

**Example Audit Query:**
```sql
-- Get all assessments with completion details
SELECT
    created_at,
    candidate_id,
    entity_name,  -- Includes completion % in description
    units_consumed,
    status
FROM unit_consumption_log
WHERE tenant_id = ?
  AND unit_type = 'AS'
  AND created_at >= '2026-01-01'
ORDER BY created_at DESC;
```

#### 3. GDPR / DPDP Compliance

**Immutable Audit Logs:**

The `unit_consumption_log` table provides:

- ✅ **Immutable records** - No updates, only inserts
- ✅ **Complete history** - Every assessment attempt logged
- ✅ **Candidate tracking** - candidate_id for GDPR requests
- ✅ **Retention-ready** - Can be archived per policy
- ✅ **Queryable** - Easy reporting and analysis

**GDPR Rights Support:**

1. **Right to Access** - Query logs by candidate_id
2. **Right to Erasure** - Anonymize candidate_id on deletion
3. **Right to Data Portability** - Export logs as JSON/CSV
4. **Right to be Informed** - Transparent completion-based pricing

---

## Summary

### ✅ What UN04 Delivers

1. **Fair Billing** - 0, 0.5, or 1 units based on actual completion
2. **No Penalty for Abandonment** - 0% completion = free
3. **Encourages Completion** - Tenant doesn't lose full unit on partial completion
4. **Transparent** - Completion % clearly shown and logged
5. **Post-Completion Evaluation** - Units consumed AFTER assessment completes
6. **Idempotent** - Re-processing doesn't duplicate charges
7. **Full Audit** - Every attempt logged with completion details
8. **Compliance Ready** - Immutable logs for GDPR/DPDP

### 🔄 Comparison: UN03 vs UN04

| Feature | UN03 (Resume Scoring) | UN04 (Assessment) |
|---------|----------------------|-------------------|
| **Pattern** | Post-consume on success | Post-consume based on completion |
| **Unit Values** | Fixed: 0 or 1 | Variable: 0, 0.5, or 1 |
| **Success Definition** | Scoring completes | Any completion % |
| **Partial Credit** | No (all or nothing) | Yes (0.5 for 1-99%) |
| **Zero Completion** | No score = 0 units | 0 answers = 0 units |
| **Best for** | Single binary operation | Multi-step candidate interaction |

---

## Support

**Implementation Files:**
- Middleware: `/app/middleware/unit_validation.py` (calculate_completion_percentage, determine_unit_deduction, consume_assessment_units, log_assessment_attempt)
- Endpoint: `/app/routers/assessments.py` (complete_candidate_assessment)
- Service: `/app/services/unit_pool.py` (UnitPoolService)

**Related Documentation:**
- UN01: Unit Pool Management
- UN02: Unit Validation Before Action
- UN03: Resume Scoring Unit Consumption

**Questions?** Contact the development team.

---

**Last Updated:** 2026-01-03
**Version:** 1.0
**Status:** Production Ready ✅
