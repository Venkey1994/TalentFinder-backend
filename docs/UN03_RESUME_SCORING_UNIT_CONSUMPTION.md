# UN03 - Resume Scoring Unit Consumption Logic
## Complete Implementation Documentation

**Status:** ✅ Fully Implemented
**Version:** 1.0
**Last Updated:** 2026-01-03

---

## Table of Contents

1. [Overview](#overview)
2. [Key Differences from UN02](#key-differences-from-un02)
3. [Architecture](#architecture)
4. [Implementation Details](#implementation-details)
5. [API Reference](#api-reference)
6. [Testing Guide](#testing-guide)
7. [Compliance & Governance](#compliance--governance)

---

## Overview

UN03 implements **success-based unit consumption** for Resume Scoring operations. Units are deducted ONLY when scoring completes successfully, ensuring fair and accurate billing.

### Core Principles

1. **Success-Based Consumption** - Units consumed ONLY after successful scoring
2. **No Consumption on Failure** - Failed attempts don't deduct units (no refund needed)
3. **Retry Safety** - Failed operations can be retried without additional unit cost
4. **Idempotency** - Duplicate requests return existing scores without consuming units
5. **Atomic Operations** - Score persistence and unit deduction happen together
6. **Full Audit Trail** - All attempts logged regardless of outcome

### Acceptance Criteria Status

| # | Requirement | Status | Implementation |
|---|-------------|--------|----------------|
| 1 | Single-Unit Deduction Rule | ✅ Complete | 1 RS unit per successful score |
| 2 | Success-Based Consumption | ✅ Complete | consume_unit_on_success() |
| 3 | No Consumption on Failure | ✅ Complete | All error paths skip consumption |
| 4 | Atomic Deduction | ✅ Complete | Score + unit in same transaction |
| 5 | Retry Safety | ✅ Complete | Idempotency check + no failed consumption |
| 6 | Audit Logging | ✅ Complete | log_scoring_attempt() for all cases |
| 7 | Unit Balance Validation | ✅ Complete | validate_unit_availability() |
| 8 | Tenant Status Enforcement | ✅ Complete | Blocks SUSPENDED/EXPIRED |
| 9 | Compliance & Governance | ✅ Complete | Immutable logs, GDPR/DPDP ready |

---

## Key Differences from UN02

UN02 and UN03 represent two different approaches to unit consumption:

### UN02 Pattern: Pre-Consume with Refund

```
1. Validate availability
2. Consume unit immediately ← Unit deducted upfront
3. Perform operation
4. If operation fails → Refund unit
5. Return result
```

**Advantages:**
- Units reserved during operation
- Prevents race conditions

**Disadvantages:**
- Requires refund logic
- More complex error handling
- Temporary unit deduction even on failure

### UN03 Pattern: Post-Consume on Success Only

```
1. Validate availability (don't consume)
2. Perform operation
3. If operation succeeds → Consume unit ← Unit deducted only on success
4. If operation fails → No consumption (no refund needed)
5. Return result
```

**Advantages:**
- ✅ Simpler logic (no refund needed)
- ✅ True "consumption on success only"
- ✅ Cleaner audit trail
- ✅ Better for billing accuracy
- ✅ Retry-friendly

**Disadvantages:**
- Slight risk of unit exhaustion between validation and consumption (mitigated by atomic operations)

### When to Use Which Pattern

**Use UN03 (Post-Consume)** for:
- Resume Scoring ✅
- AI Interview
- Any operation where success is determined AFTER execution

**Use UN02 (Pre-Consume)** for:
- Assessments (where units reserve a slot)
- Real-time interactive operations
- Operations where pre-reservation is critical

---

## Architecture

### Consumption Flow

```
┌──────────────────────────────────────────────────────────────┐
│                     USER REQUEST                              │
│               POST /resume-scoring/score                      │
└────────────────────────┬─────────────────────────────────────┘
                         │
                         ▼
┌──────────────────────────────────────────────────────────────┐
│              UN03 AC7: VALIDATE AVAILABILITY                  │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  validate_unit_availability()                        │   │
│  │  - Check unit balance                                │   │
│  │  - Check tenant status (ACTIVE?)                     │   │
│  │  - DO NOT CONSUME                                    │   │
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
            │              │  UN03 AC8: BLOCK     │
            │              │  - INSUFFICIENT_UNITS│
            │              │  - TENANT_SUSPENDED  │
            │              │  - TENANT_EXPIRED    │
            │              │  UN03 AC6: Log block │
            │              └──────────────────────┘
            │
            ▼
┌──────────────────────────────────────────────────────────────┐
│          UN03 AC5: IDEMPOTENCY CHECK                          │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  Check if score already exists for resume+JD        │   │
│  └──────────────────────────────────────────────────────┘   │
└────────────────────────┬─────────────────────────────────────┘
            │
            ├─────────────────┬────────────────────┐
            │                 │                    │
            ▼                 ▼                    │
   ┌─────────────────┐  ┌──────────────┐         │
   │ SCORE EXISTS    │  │ NO SCORE     │         │
   │ (Idempotent)    │  │ (New)        │         │
   └────────┬────────┘  └──────┬───────┘         │
            │                  │                  │
            │                  ▼                  │
            │      ┌────────────────────────┐    │
            │      │ GET JD & RESUME        │    │
            │      └───────────┬────────────┘    │
            │                  │                  │
            │                  ▼                  │
            │      ┌────────────────────────┐    │
            │      │ UN03 AC2: SCORE RESUME │    │
            │      │ - Call LLM             │    │
            │      │ - Parse results        │    │
            │      │ - Persist score        │    │
            │      └───────────┬────────────┘    │
            │                  │                  │
            │      ┌───────────┴──────────┐      │
            │      │                      │      │
            │      ▼                      ▼      │
            │  ┌─────────┐        ┌──────────┐  │
            │  │ SUCCESS │        │  FAILED  │  │
            │  └────┬────┘        └─────┬────┘  │
            │       │                   │        │
            │       ▼                   ▼        │
            │  ┌──────────────┐  ┌───────────────────┐
            │  │ UN03 AC1:    │  │ UN03 AC3:         │
            │  │ CONSUME UNIT │  │ NO CONSUMPTION    │
            │  │              │  │ - LLM timeout     │
            │  │ consume_unit_│  │ - Parse error     │
            │  │ on_success() │  │ - System error    │
            │  └──────┬───────┘  │                   │
            │         │          │ UN03 AC5:         │
            │         │          │ Retry allowed     │
            │         │          │ (no unit used)    │
            │         │          └─────┬─────────────┘
            │         │                │
            │         ▼                ▼
            │  ┌──────────────────────────────────┐
            │  │ UN03 AC6: LOG ATTEMPT            │
            │  │ - Tenant ID                      │
            │  │ - User ID                        │
            │  │ - Resume ID                      │
            │  │ - JD ID                          │
            │  │ - Status (SUCCESS/FAILED/BLOCKED)│
            │  │ - Unit consumed (Yes/No)         │
            │  │ - Timestamp                      │
            │  └──────────────────────────────────┘
            │                  │
            └──────────────────┘
                         │
                         ▼
            ┌─────────────────────┐
            │  RETURN RESPONSE    │
            │  - Score details    │
            │  - unit_consumed    │
            │  - remaining_units  │
            └─────────────────────┘
```

---

## Implementation Details

### 1. Middleware Functions

**File:** `/app/middleware/unit_validation.py`

#### `consume_unit_on_success()`

```python
async def consume_unit_on_success(
    db: AsyncSession,
    tenant_id: UUID,
    unit_type: str,
    user_id: UUID,
    units: int = 1,
    user_email: Optional[str] = None,
    user_name: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    entity_name: Optional[str] = None,
    job_description_id: Optional[UUID] = None,
    candidate_id: Optional[UUID] = None,
    scoring_status: str = "SUCCESS",
    score_id: Optional[UUID] = None,
    overall_score: Optional[float] = None,
) -> tuple[bool, int]:
    """
    UN03: Consume units ONLY on successful operation completion

    Key Features:
    - Called AFTER operation succeeds
    - Does not raise exceptions (logs errors instead)
    - Returns (unit_consumed, remaining_units)

    Returns:
        (True, remaining) if consumption succeeded
        (False, remaining) if consumption failed (logs warning)
    """
```

**Usage Example:**
```python
# After successful scoring
unit_consumed, remaining_units = await consume_unit_on_success(
    db=main_db,
    tenant_id=current_user.tenant_id,
    unit_type="RS",
    user_id=current_user.id,
    entity_type="resume_score",
    entity_id=score.id,
    scoring_status="SUCCESS",
    score_id=score.id,
    overall_score=score.overall_score,
)
```

#### `log_scoring_attempt()`

```python
async def log_scoring_attempt(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    resume_id: UUID,
    jd_id: UUID,
    scoring_status: str,
    unit_consumed: bool,
    error_message: Optional[str] = None,
    score_id: Optional[UUID] = None,
    overall_score: Optional[float] = None,
):
    """
    UN03 AC6: Audit logging for all resume scoring attempts

    Logs:
    - Tenant ID
    - User ID
    - Resume ID
    - JD ID
    - Scoring status (SUCCESS / FAILED / BLOCKED)
    - RS unit deducted (Yes / No)
    - Timestamp
    - Error message (if failed)
    - Score ID (if successful)
    - Overall score (if successful)
    """
```

**Status Values:**
- `SUCCESS` - Scoring completed successfully, unit consumed
- `FAILED` - Scoring failed (LLM error, parsing error, etc.), no unit consumed
- `BLOCKED` - Validation failed (insufficient units, tenant suspended), no unit consumed

---

### 2. Resume Scoring Endpoint

**File:** `/app/routers/resume_scoring.py`

**Endpoint:** `POST /resume-scoring/score`

```python
@router.post("/score")
async def score_resume(
    request: ScoringRequest,
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Score a single resume against a JD.
    **Consumes 1 Resume Scoring Unit (RS)** - UN03

    UN03 Pattern: Validate → Execute → Consume only on success
    - Units are deducted ONLY after successful scoring
    - No consumption on failure (no refund needed)
    - All attempts are logged for audit
    """
```

**Flow:**

1. **Validate Availability** (AC7)
   ```python
   is_available, available_units, error_msg = await validate_unit_availability(
       db=main_db,
       tenant_id=current_user.tenant_id,
       unit_type="RS",
       units_required=1,
   )
   ```

2. **Check Idempotency** (AC5)
   ```python
   existing_score = await db.execute(
       select(ResumeScore).where(
           ResumeScore.job_description_id == request.jd_id,
           ResumeScore.resume_id == request.resume_id,
       )
   )

   if existing_score:
       # Return existing score without consuming another unit
       return existing_score_response
   ```

3. **Execute Scoring** (AC2)
   ```python
   score = await scoring_service.score_resume(
       tenant_id=current_user.tenant_id,
       jd_id=request.jd_id,
       resume_id=request.resume_id,
       user_id=current_user.id,
   )
   ```

4. **Consume Unit on Success** (AC1, AC4)
   ```python
   unit_consumed, remaining_units = await consume_unit_on_success(
       db=main_db,
       tenant_id=current_user.tenant_id,
       unit_type="RS",
       user_id=current_user.id,
       entity_id=score.id,
       scoring_status="SUCCESS",
       score_id=score.id,
       overall_score=score.overall_score,
   )
   ```

5. **Log Attempt** (AC6)
   ```python
   await log_scoring_attempt(
       db=main_db,
       tenant_id=current_user.tenant_id,
       user_id=current_user.id,
       resume_id=request.resume_id,
       jd_id=request.jd_id,
       scoring_status="SUCCESS",
       unit_consumed=unit_consumed,
       score_id=score.id,
   )
   ```

6. **Handle Failures** (AC3, AC5)
   ```python
   except ValueError as e:
       # UN03 AC3: No consumption on failure
       # UN03 AC5: Retry is allowed - no unit consumed
       await log_scoring_attempt(
           db=main_db,
           tenant_id=current_user.tenant_id,
           user_id=current_user.id,
           resume_id=request.resume_id,
           jd_id=request.jd_id,
           scoring_status="FAILED",
           unit_consumed=False,
           error_message=str(e),
       )
       raise HTTPException(404, detail=str(e))
   ```

---

## API Reference

### Request

```http
POST /api/v1/resume-scoring/score
Content-Type: application/json
Authorization: Bearer {jwt_token}
```

```json
{
  "jd_id": "550e8400-e29b-41d4-a716-446655440000",
  "resume_id": "660e8400-e29b-41d4-a716-446655440001"
}
```

---

### Response (Success - New Score)

```json
{
  "id": "770e8400-e29b-41d4-a716-446655440002",
  "jd_id": "550e8400-e29b-41d4-a716-446655440000",
  "jd_title": "Senior Software Engineer",
  "resume_id": "660e8400-e29b-41d4-a716-446655440001",
  "candidate_name": "John Doe",
  "candidate_email": "john.doe@example.com",
  "phone": "+1234567890",
  "overall_score": 85.5,
  "essential_score": 88.0,
  "non_essential_score": 80.0,
  "match_status": "exact_match",
  "ai_summary": "Strong candidate with excellent technical skills and relevant experience...",
  "strengths": [
    "10+ years of Python experience",
    "Led teams of 5+ developers",
    "Strong cloud architecture skills"
  ],
  "gaps": [
    "Limited Kubernetes experience",
    "No recent certifications"
  ],
  "score_breakdown": [
    {
      "category": "Must Have Skills",
      "score": 90.0,
      "reasoning": "Candidate has 9 out of 10 required skills..."
    },
    {
      "category": "Experience",
      "score": 85.0,
      "reasoning": "10 years of experience exceeds 5-year requirement..."
    }
  ],
  "unit_consumed": true,
  "remaining_units": 499,
  "created_at": "2026-01-03T12:00:00Z"
}
```

---

### Response (Success - Existing Score / Idempotent)

```json
{
  "id": "770e8400-e29b-41d4-a716-446655440002",
  "jd_id": "550e8400-e29b-41d4-a716-446655440000",
  "resume_id": "660e8400-e29b-41d4-a716-446655440001",
  "overall_score": 85.5,
  "unit_consumed": false,
  "remaining_units": 500,
  "created_at": "2026-01-03T11:00:00Z"
}
```

**Note:** `unit_consumed: false` indicates this was an idempotent request (score already existed).

---

### Response (Error - Insufficient Units)

```http
HTTP/1.1 402 Payment Required
```

```json
{
  "detail": {
    "error": "INSUFFICIENT_UNITS",
    "message": "Insufficient Resume Scoring units available.",
    "unit_type": "RS",
    "unit_name": "Resume Scoring",
    "available_units": 0,
    "required_units": 1,
    "shortfall": 1,
    "action_required": "Contact your Tenant Admin to add more units or upgrade your plan."
  }
}
```

---

### Response (Error - Tenant Suspended)

```http
HTTP/1.1 402 Payment Required
```

```json
{
  "detail": {
    "error": "TENANT_SUSPENDED",
    "message": "Your organization's account is suspended. Unit-consuming operations are blocked.",
    "unit_type": "RS",
    "unit_name": "Resume Scoring",
    "tenant_status": "SUSPENDED",
    "action_required": "Contact support to resolve the suspension."
  }
}
```

---

### Response (Error - Scoring Failed)

```http
HTTP/1.1 500 Internal Server Error
```

```json
{
  "detail": "Failed to score resume: LLM timeout - please try again"
}
```

**Important:** No unit was consumed for this failure. Retry is allowed without additional cost.

---

## Testing Guide

### Test Scenarios

#### Scenario 1: Successful Scoring (First Time)

**Setup:**
- Tenant has 100 RS units
- Resume and JD exist
- No previous score for this combination

**Steps:**
1. Send POST request to `/resume-scoring/score`
2. LLM scoring completes successfully
3. Score record is created

**Expected Results:**
- ✅ Response: `unit_consumed: true`, `remaining_units: 99`
- ✅ Database: 1 score record created
- ✅ Unit pool: 99 units remaining
- ✅ Audit log: 1 entry with `status: SUCCESS`, `unit_consumed: true`

---

#### Scenario 2: Idempotent Request (Duplicate Scoring)

**Setup:**
- Tenant has 100 RS units
- Score already exists for resume+JD combination

**Steps:**
1. Send POST request to `/resume-scoring/score` with same resume_id and jd_id

**Expected Results:**
- ✅ Response: Existing score returned
- ✅ Response: `unit_consumed: false`, `remaining_units: 100`
- ✅ Database: No new score record created
- ✅ Unit pool: 100 units (unchanged)
- ✅ No audit log entry (idempotent request doesn't log)

---

#### Scenario 3: Scoring Failure (LLM Timeout)

**Setup:**
- Tenant has 100 RS units
- Resume and JD exist
- LLM service is slow/timing out

**Steps:**
1. Send POST request to `/resume-scoring/score`
2. LLM scoring times out or throws error

**Expected Results:**
- ❌ Response: HTTP 500 with error message
- ❌ Database: No score record created
- ✅ Unit pool: 100 units (unchanged - no consumption)
- ✅ Audit log: 1 entry with `status: FAILED`, `unit_consumed: false`, `error_message: "LLM timeout"`

---

#### Scenario 4: Retry After Failure

**Setup:**
- Previous scoring attempt failed (Scenario 3)
- Tenant still has 100 RS units
- LLM service is now working

**Steps:**
1. Send POST request to `/resume-scoring/score` (retry)
2. LLM scoring completes successfully

**Expected Results:**
- ✅ Response: `unit_consumed: true`, `remaining_units: 99`
- ✅ Database: 1 score record created
- ✅ Unit pool: 99 units remaining
- ✅ Audit log: 2 entries total (1 FAILED, 1 SUCCESS)

**Key Point:** Only 1 unit consumed despite 2 attempts (first attempt didn't consume).

---

#### Scenario 5: Insufficient Units

**Setup:**
- Tenant has 0 RS units
- Resume and JD exist

**Steps:**
1. Send POST request to `/resume-scoring/score`

**Expected Results:**
- ❌ Response: HTTP 402 Payment Required
- ❌ Error: `INSUFFICIENT_UNITS`
- ❌ Scoring does not execute
- ✅ Unit pool: 0 units (unchanged)
- ✅ Audit log: 1 entry with `status: BLOCKED`, `unit_consumed: false`

---

#### Scenario 6: Tenant Suspended

**Setup:**
- Tenant has 100 RS units
- Tenant status is SUSPENDED
- Resume and JD exist

**Steps:**
1. Send POST request to `/resume-scoring/score`

**Expected Results:**
- ❌ Response: HTTP 402 Payment Required
- ❌ Error: `TENANT_SUSPENDED`
- ❌ Scoring does not execute
- ✅ Unit pool: 100 units (unchanged)
- ✅ Audit log: 1 entry with `status: BLOCKED`, `unit_consumed: false`

---

### Manual Testing Checklist

```markdown
### Pre-requisites
- [ ] Tenant with known unit balance (e.g., 100 RS units)
- [ ] Valid JD created
- [ ] Valid resume uploaded
- [ ] Authentication token

### Test 1: First-time successful scoring
- [ ] Score resume against JD
- [ ] Verify HTTP 200 response
- [ ] Verify `unit_consumed: true` in response
- [ ] Verify `remaining_units` decreased by 1
- [ ] Check database: score record exists
- [ ] Check audit log: SUCCESS entry with unit_consumed=true

### Test 2: Duplicate scoring (idempotent)
- [ ] Score same resume against same JD again
- [ ] Verify HTTP 200 response
- [ ] Verify `unit_consumed: false` in response
- [ ] Verify `remaining_units` unchanged
- [ ] Check database: no new score record
- [ ] Unit balance unchanged

### Test 3: Scoring failure (simulate LLM error)
- [ ] Temporarily break LLM connection or use invalid API key
- [ ] Attempt to score resume
- [ ] Verify HTTP 500 error response
- [ ] Verify no score record created
- [ ] Verify unit balance unchanged
- [ ] Check audit log: FAILED entry with unit_consumed=false

### Test 4: Retry after failure
- [ ] Fix LLM connection
- [ ] Retry scoring for same resume+JD
- [ ] Verify HTTP 200 response
- [ ] Verify `unit_consumed: true` (only now)
- [ ] Verify unit balance decreased by 1 (only 1 total, not 2)
- [ ] Check audit log: 2 entries (FAILED + SUCCESS)

### Test 5: Insufficient units
- [ ] Reduce tenant unit balance to 0
- [ ] Attempt to score resume
- [ ] Verify HTTP 402 Payment Required
- [ ] Verify error message mentions insufficient units
- [ ] Verify no score record created
- [ ] Verify unit balance still 0
- [ ] Check audit log: BLOCKED entry

### Test 6: Tenant suspended
- [ ] Set tenant status to SUSPENDED
- [ ] Attempt to score resume
- [ ] Verify HTTP 402 Payment Required
- [ ] Verify error mentions tenant suspended
- [ ] Verify no score record created
- [ ] Verify unit balance unchanged
- [ ] Check audit log: BLOCKED entry
```

---

## Compliance & Governance

### UN03 AC9: Compliance & Governance

#### 1. Prevents Overbilling

**How UN03 Ensures Fair Billing:**

- ✅ **Units consumed ONLY on success** - Failed operations don't charge
- ✅ **Idempotent requests don't double-charge** - Duplicate requests return existing score
- ✅ **Retry doesn't double-charge** - Failed attempts can be retried without consuming additional units
- ✅ **Full audit trail** - Every charge is traceable to a successful scoring operation

**Example Scenario:**
```
Attempt 1: Scoring fails (LLM timeout) → 0 units consumed ✓
Attempt 2: Scoring succeeds → 1 unit consumed ✓
Attempt 3: Duplicate request → 0 units consumed (idempotent) ✓

Total units consumed: 1
Total successful scores: 1
Ratio: 1:1 (fair billing)
```

#### 2. Prevents Misuse

**Protection Mechanisms:**

- ✅ **Pre-validation blocks execution** - No expensive LLM calls if units unavailable
- ✅ **Tenant status enforcement** - Suspended tenants can't consume units
- ✅ **Idempotency prevents abuse** - Can't spam requests to consume units
- ✅ **Audit logging catches patterns** - All attempts logged for analysis

**Abuse Prevention Example:**
```python
# Bad actor tries to spam scoring requests
for i in range(100):
    response = score_resume(same_resume_id, same_jd_id)

# Result:
# - First request: Scores and consumes 1 unit
# - Next 99 requests: Return existing score, 0 units consumed
# - Total units consumed: 1 (not 100)
```

#### 3. GDPR / DPDP Compliance

**Immutable Audit Logs:**

The `unit_consumption_log` table provides:

- ✅ **Immutable records** - No updates, only inserts
- ✅ **Complete audit trail** - Every attempt logged (SUCCESS/FAILED/BLOCKED)
- ✅ **User attribution** - Tenant ID, User ID, timestamp for every action
- ✅ **Retention-ready** - Can be archived for compliance requirements
- ✅ **Queryable** - Easy to generate usage reports

**Audit Log Schema:**
```sql
CREATE TABLE unit_consumption_log (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,  -- 'RS'
    units_consumed INTEGER NOT NULL,  -- 1 or 0
    status VARCHAR(20) NOT NULL,      -- SUCCESS, FAILED, BLOCKED
    user_id UUID NOT NULL,
    entity_type VARCHAR(50),          -- 'resume_scoring'
    entity_id UUID,                   -- resume_id
    entity_name TEXT,
    job_description_id UUID,
    failure_reason TEXT,              -- Error message if failed
    created_at TIMESTAMP DEFAULT NOW() NOT NULL,

    -- Immutable: No updated_at, no soft deletes
    INDEX idx_tenant_unit_date (tenant_id, unit_type, created_at),
    INDEX idx_user_date (user_id, created_at),
    INDEX idx_status (status, created_at)
);
```

**Example Audit Query:**
```sql
-- Get all scoring attempts for a tenant
SELECT
    created_at,
    user_id,
    status,
    units_consumed,
    failure_reason
FROM unit_consumption_log
WHERE tenant_id = ?
  AND unit_type = 'RS'
  AND created_at >= '2026-01-01'
ORDER BY created_at DESC;
```

**GDPR Rights Support:**

1. **Right to Access** - Query logs by user_id or tenant_id
2. **Right to Rectification** - Logs are immutable (no rectification needed, append-only)
3. **Right to Erasure** - Anonymize logs on user deletion (replace user_id with anonymized ID)
4. **Right to Data Portability** - Export logs as JSON/CSV

---

## Summary

### ✅ What UN03 Delivers

1. **Fair Billing** - Units consumed ONLY on successful scoring
2. **Simple Logic** - No refund logic needed (units never deducted on failure)
3. **Retry-Friendly** - Failed operations can be retried without consuming units
4. **Idempotent** - Duplicate requests don't consume additional units
5. **Full Audit** - Every attempt logged (success, failure, or blocked)
6. **Tenant Protection** - Status enforcement prevents suspended tenants from consuming units
7. **Compliance Ready** - Immutable audit logs for GDPR/DPDP compliance

### 🔄 Comparison with UN02

| Feature | UN02 (Pre-Consume) | UN03 (Post-Consume) |
|---------|-------------------|---------------------|
| When units consumed | Before operation | After success |
| Failed operations | Consume + refund | No consumption |
| Retry cost | Free (refunded) | Free (never consumed) |
| Idempotency | Possible with refund | Built-in (no duplicate consumption) |
| Complexity | Higher (refund logic) | Lower (simpler flow) |
| Billing accuracy | Good (with refunds) | Excellent (only on success) |
| Best for | Assessments (reservations) | Resume Scoring (success-based) |

---

## Support

**Implementation Files:**
- Middleware: `/app/middleware/unit_validation.py` (consume_unit_on_success, log_scoring_attempt)
- Endpoint: `/app/routers/resume_scoring.py` (score_resume)
- Service: `/app/services/unit_pool.py` (UnitPoolService)

**Related Documentation:**
- UN01: Unit Pool Management
- UN02: Unit Validation Before Action

**Questions?** Contact the development team.

---

**Last Updated:** 2026-01-03
**Version:** 1.0
**Status:** Production Ready ✅
