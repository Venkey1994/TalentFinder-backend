# UN02 - Unit Availability Validation Before Action
## Complete Implementation Documentation

**Status:** ✅ Fully Implemented
**Version:** 1.0
**Last Updated:** 2026-01-03

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Backend Components](#backend-components)
4. [Frontend Components](#frontend-components)
5. [Integration Examples](#integration-examples)
6. [API Reference](#api-reference)
7. [Error Handling](#error-handling)
8. [Testing Guide](#testing-guide)
9. [Future Integrations](#future-integrations)

---

## Overview

UN02 implements pre-action validation to ensure unit availability BEFORE executing unit-consuming operations (Resume Scoring, Assessment, AI Interview).

### Key Features

✅ **Pre-action Validation** - Validates units before starting operations
✅ **Atomic Operations** - Validation and consumption in single transaction
✅ **Blocking on Exhaustion** - Clear user messaging when units depleted
✅ **Tenant Status Enforcement** - Blocks SUSPENDED/EXPIRED tenants
✅ **Audit Logging** - All validation attempts logged for compliance
✅ **Refund on Failure** - Automatic unit refund if operation fails
✅ **Frontend Integration** - React hooks and UI components

### Acceptance Criteria Met

| # | Requirement | Status |
|---|-------------|--------|
| 1 | Pre-action validation endpoint | ✅ Complete |
| 2 | Block operations when units exhausted | ✅ Complete |
| 3 | User-friendly error messaging | ✅ Complete |
| 4 | Atomic validation & consumption | ✅ Complete |
| 5 | Audit logging (pass/fail) | ✅ Complete |
| 6 | Tenant status enforcement | ✅ Complete |
| 7 | Resume Scoring integration | ✅ Complete |
| 8 | Assessment integration | ✅ Complete |
| 9 | Frontend validation components | ✅ Complete |
| 10 | AI Interview pattern documented | ✅ Complete |

---

## Architecture

### Validation Flow

```
┌─────────────────────────────────────────────────────────────────┐
│                        USER ACTION                              │
│            (Score Resume / Run Assessment / AI Interview)       │
└───────────────────────────────┬─────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────┐
│                   FRONTEND VALIDATION (Optional)                │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  useUnitValidation() Hook                               │   │
│  │  - Pre-check availability                               │   │
│  │  - Show warnings/blocks                                 │   │
│  │  - Disable buttons if insufficient                      │   │
│  └─────────────────────────────────────────────────────────┘   │
└───────────────────────────────┬─────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────┐
│                    BACKEND VALIDATION (Required)                │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  validate_and_consume_units()                           │   │
│  │  1. Lock unit pool row (FOR UPDATE)                     │   │
│  │  2. Check tenant status (ACTIVE?)                       │   │
│  │  3. Check unit availability (available >= required?)    │   │
│  │  4. Deduct units atomically                             │   │
│  │  5. Log consumption                                      │   │
│  │  6. Commit transaction                                   │   │
│  └─────────────────────────────────────────────────────────┘   │
└───────────────────────────────┬─────────────────────────────────┘
                                │
                    ┌───────────┴───────────┐
                    │                       │
                    ▼                       ▼
        ┌──────────────────┐    ┌──────────────────┐
        │   VALIDATION     │    │   VALIDATION     │
        │     PASSED       │    │     FAILED       │
        └────────┬─────────┘    └────────┬─────────┘
                 │                       │
                 ▼                       ▼
    ┌────────────────────┐   ┌───────────────────────┐
    │  EXECUTE OPERATION │   │  RAISE ERROR (402)    │
    │  (Scoring/Assess)  │   │  - INSUFFICIENT_UNITS │
    │                    │   │  - TENANT_SUSPENDED   │
    └────────┬───────────┘   │  - TENANT_EXPIRED     │
             │               └───────────────────────┘
    ┌────────┴────────┐
    │                 │
    ▼                 ▼
┌─────────┐      ┌─────────┐
│ SUCCESS │      │ FAILURE │
└────┬────┘      └────┬────┘
     │                │
     ▼                ▼
  [Done]       ┌──────────────┐
               │ REFUND UNITS │
               └──────────────┘
```

### Database Lock Strategy

Uses PostgreSQL row-level locking to prevent race conditions:

```sql
-- Lock the specific unit pool row
SELECT * FROM tenant_unit_pools
WHERE tenant_id = ? AND unit_type = ?
FOR UPDATE;

-- Then atomically update
UPDATE tenant_unit_pools
SET available_units = available_units - 1,
    total_consumed = total_consumed + 1
WHERE tenant_id = ? AND unit_type = ?;
```

---

## Backend Components

### 1. Validation Middleware

**File:** `/app/middleware/unit_validation.py`

#### `UnitValidationError` Exception

Custom HTTP exception with structured error responses.

```python
class UnitValidationError(HTTPException):
    """
    Raised when unit validation fails.
    Returns 402 Payment Required with detailed error information.
    """
    def __init__(
        self,
        unit_type: str,
        available: int,
        required: int,
        reason: str,
        tenant_status: str = None,
        action_required: str = None
    ):
        detail = {
            "error": reason,  # INSUFFICIENT_UNITS, TENANT_SUSPENDED, TENANT_EXPIRED
            "message": "User-friendly message",
            "unit_type": unit_type,
            "unit_name": UNIT_TYPE_NAMES[unit_type],
            "units_available": available,
            "units_required": required,
            "tenant_status": tenant_status,
            "action_required": action_required,
        }
        super().__init__(status_code=402, detail=detail)
```

**Error Reasons:**
- `INSUFFICIENT_UNITS` - Not enough units in pool
- `TENANT_SUSPENDED` - Tenant account suspended
- `TENANT_EXPIRED` - Subscription expired
- `POOL_NOT_FOUND` - Unit pool not initialized

#### `validate_unit_availability()` Function

Pre-validates without consuming units.

```python
async def validate_unit_availability(
    db: AsyncSession,
    tenant_id: UUID,
    unit_type: str,
    units_required: int = 1,
    raise_on_fail: bool = True,
) -> tuple[bool, int]:
    """
    Validate unit availability without consuming.

    Args:
        db: Database session (landlord DB)
        tenant_id: Tenant UUID
        unit_type: RS, AS, or AIU
        units_required: Number of units needed
        raise_on_fail: Whether to raise exception on failure

    Returns:
        (is_valid, available_units)

    Raises:
        UnitValidationError: If validation fails and raise_on_fail=True
    """
```

**Usage Example:**
```python
# Quick check without consuming
is_valid, available = await validate_unit_availability(
    db=main_db,
    tenant_id=current_user.tenant_id,
    unit_type="RS",
    units_required=1,
    raise_on_fail=False  # Don't raise, just return boolean
)

if not is_valid:
    return {"error": "Insufficient units", "available": available}
```

#### `validate_and_consume_units()` Function

**Atomic validation and consumption** - The primary function for all unit-consuming operations.

```python
async def validate_and_consume_units(
    db: AsyncSession,
    tenant_id: UUID,
    unit_type: str,
    user_id: UUID,
    units: int = 1,
    entity_type: str = None,
    entity_id: str = None,
    entity_name: str = None,
) -> tuple[bool, int]:
    """
    Atomically validate and consume units in a single transaction.

    This is the PRIMARY function to use in all unit-consuming operations.

    Flow:
    1. Lock unit pool row (SELECT FOR UPDATE)
    2. Check tenant status (ACTIVE?)
    3. Validate availability (available >= required?)
    4. Deduct units
    5. Log consumption (success/failure)
    6. Commit transaction

    Args:
        db: Database session (landlord DB)
        tenant_id: Tenant UUID
        unit_type: RS (Resume Scoring), AS (Assessment), AIU (AI Interview)
        user_id: User performing the action
        units: Number of units to consume (default 1)
        entity_type: Type of entity (e.g., "resume_score", "assessment")
        entity_id: Entity UUID
        entity_name: Human-readable entity name

    Returns:
        (success, remaining_units)

    Raises:
        UnitValidationError: On validation failure (402)
    """
```

**Usage Example:**
```python
from app.middleware.unit_validation import validate_and_consume_units

# In your endpoint
success, remaining = await validate_and_consume_units(
    db=main_db,
    tenant_id=current_user.tenant_id,
    unit_type="RS",
    user_id=current_user.id,
    units=1,
    entity_type="resume_score",
    entity_id=str(score_id),
    entity_name="John_Doe_Resume.pdf"
)

# If we reach here, validation passed and unit was consumed
# remaining = number of units left in pool
```

---

### 2. Validation Endpoint

**File:** `/app/routers/unit_pool.py`

```python
@router.post("/validate-before-action", tags=["Unit Pool - Validation"])
async def validate_before_action(
    request: ValidateBeforeActionRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    UN02: Validate unit availability before starting an operation.

    This endpoint performs validation WITHOUT consuming units.
    Use this for:
    - Frontend pre-checks
    - Showing warnings to users
    - Disabling buttons when insufficient

    The actual consumption happens in the operation endpoint
    using validate_and_consume_units().
    """
```

**Request:**
```json
{
  "unit_type": "RS",
  "units_required": 1,
  "action_type": "resume_scoring",
  "entity_id": "jd_uuid"
}
```

**Response (Success):**
```json
{
  "valid": true,
  "can_proceed": true,
  "unit_type": "RS",
  "unit_name": "Resume Scoring",
  "units_required": 1,
  "units_available": 766,
  "tenant_status": "ACTIVE",
  "message": "Validation passed. You have sufficient units to proceed."
}
```

**Response (Failure - Insufficient Units):**
```json
{
  "valid": false,
  "can_proceed": false,
  "unit_type": "RS",
  "unit_name": "Resume Scoring",
  "units_required": 1,
  "units_available": 0,
  "tenant_status": "ACTIVE",
  "error": "INSUFFICIENT_UNITS",
  "message": "Insufficient Resume Scoring units. You need 1 unit but have 0 available.",
  "action_required": "Contact your Tenant Admin to purchase additional units or upgrade your plan."
}
```

**Response (Failure - Tenant Suspended):**
```json
{
  "valid": false,
  "can_proceed": false,
  "unit_type": "RS",
  "unit_name": "Resume Scoring",
  "units_required": 1,
  "units_available": 500,
  "tenant_status": "SUSPENDED",
  "error": "TENANT_SUSPENDED",
  "message": "Your organization account is suspended.",
  "action_required": "Contact support to resolve the suspension and restore access."
}
```

---

### 3. Unit Pool Service

**File:** `/app/services/unit_pool.py`

#### Refund Units Method

```python
async def refund_units(
    self,
    tenant_id: UUID,
    unit_type: str,
    units: int,
    user_id: UUID,
    reason: str,
    entity_type: str = None,
    entity_id: UUID = None,
) -> dict:
    """
    Refund units back to the pool (for failed operations).

    Usage: When an operation fails AFTER consuming units,
    call this to credit the unit back.

    Example:
        # Unit was consumed
        success, remaining = await validate_and_consume_units(...)

        try:
            result = await perform_operation()
        except Exception as e:
            # Operation failed, refund the unit
            await service.refund_units(
                tenant_id=tenant_id,
                unit_type="RS",
                units=1,
                user_id=user_id,
                reason=f"Resume scoring failed: {str(e)}"
            )
            raise
    """
```

---

## Frontend Components

### 1. Unit Validation Service

**File:** `/lib/services/unitPoolService.ts`

```typescript
export const unitPoolService = {
  /**
   * UN02: Pre-validate before action
   * Call this before starting Resume Scoring, Assessment, or AI Interview
   */
  async validateBeforeAction(request: {
    unit_type: UnitType;
    units_required?: number;
    action_type: string;
    entity_id?: string;
  }): Promise<{
    valid: boolean;
    can_proceed: boolean;
    unit_type: UnitType;
    unit_name: string;
    units_required: number;
    units_available: number;
    tenant_status?: string;
    error?: string;
    message: string;
    action_required?: string;
  }>,
};
```

**Usage Example:**
```typescript
import { unitPoolService } from '@/lib/services/unitPoolService';

const handleScoreResume = async () => {
  try {
    const result = await unitPoolService.validateBeforeAction({
      unit_type: 'RS',
      units_required: 1,
      action_type: 'resume_scoring',
      entity_id: jdId,
    });

    if (!result.can_proceed) {
      alert(result.message);
      return;
    }

    // Proceed with scoring
    await scoreResume();
  } catch (error) {
    console.error('Validation error:', error);
  }
};
```

---

### 2. Unit Validation Hook

**File:** `/lib/hooks/useUnitValidation.ts`

```typescript
export function useUnitValidation(): {
  isValidating: boolean;
  validationResult: ValidationResult | null;
  validateBeforeAction: (
    unitType: UnitType,
    actionType: string,
    unitsRequired?: number,
    entityId?: string
  ) => Promise<boolean>;
  checkAvailability: (unitType: UnitType, unitsRequired?: number) => Promise<boolean>;
  reset: () => void;
}
```

**Usage Example:**
```typescript
import { useUnitValidation } from '@/lib/hooks/useUnitValidation';

function ResumeScoring() {
  const { validateBeforeAction, isValidating, validationResult } = useUnitValidation();

  const handleScore = async () => {
    // Validate before proceeding
    const canProceed = await validateBeforeAction(
      'RS',
      'resume_scoring',
      1,
      jdId
    );

    if (!canProceed) {
      // User already sees toast notification from hook
      return;
    }

    // Proceed with scoring
    await performScoring();
  };

  return (
    <button
      onClick={handleScore}
      disabled={isValidating}
    >
      {isValidating ? 'Validating...' : 'Score Resume'}
    </button>
  );
}
```

**Features:**
- Automatic toast notifications on failure
- Returns validation result with details
- Loading state management
- Reset function to clear validation state

---

### 3. Validation Alert Component

**File:** `/components/usage/UnitValidationAlert.tsx`

```typescript
export default function UnitValidationAlert({
  isVisible,
  valid,
  unitType,
  unitName,
  unitsAvailable,
  unitsRequired,
  error,
  message,
  actionRequired,
  onDismiss,
}: ValidationAlertProps): JSX.Element | null
```

**Usage Example:**
```tsx
import UnitValidationAlert from '@/components/usage/UnitValidationAlert';
import { useUnitValidation } from '@/lib/hooks/useUnitValidation';

function ScoringPage() {
  const { validationResult } = useUnitValidation();

  return (
    <div>
      <UnitValidationAlert
        isVisible={!!validationResult}
        valid={validationResult?.valid || false}
        unitType={validationResult?.unit_type}
        unitName={validationResult?.unit_name}
        unitsAvailable={validationResult?.units_available}
        unitsRequired={validationResult?.units_required}
        error={validationResult?.error}
        message={validationResult?.message}
        actionRequired={validationResult?.action_required}
      />

      {/* Your scoring UI */}
    </div>
  );
}
```

**Alert Types:**
- ✅ **Success** - Green, validation passed
- ⚠️ **Warning** - Amber, insufficient units
- ❌ **Error** - Red, tenant suspended/expired
- ℹ️ **Info** - Blue, general information

---

## Integration Examples

### Example 1: Resume Scoring Integration

**File:** `/app/routers/resume_scoring.py`

```python
from app.middleware.unit_validation import validate_and_consume_units
from app.services.unit_pool import UnitPoolService

@router.post("/score")
async def score_resume(
    request: ScoreResumeRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """Score a resume against a job description"""

    # UN02: Atomically validate and consume RS unit
    success, remaining_units = await validate_and_consume_units(
        db=main_db,
        tenant_id=current_user.tenant_id,
        unit_type="RS",
        user_id=current_user.id,
        units=1,
        entity_type="resume_score",
        entity_id=None,  # Will be set after scoring
        entity_name=f"Resume scoring for JD {request.job_description_id}",
    )

    # If we reach here, validation passed and unit was consumed
    print(f"[UN02] Resume Scoring unit consumed. Remaining: {remaining_units}")

    # Fetch job description
    jd_result = await db.execute(
        select(JobDescription).where(JobDescription.id == UUID(request.job_description_id))
    )
    jd = jd_result.scalar_one_or_none()

    if not jd:
        # JD not found, refund the unit
        unit_service = UnitPoolService(main_db)
        await unit_service.refund_units(
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units=1,
            user_id=current_user.id,
            reason="Job description not found",
        )
        raise HTTPException(status_code=404, detail="Job description not found")

    try:
        # Perform resume scoring
        scoring_service = ResumeScoringService(db, main_db)
        score = await scoring_service.score_resume(
            resume_id=UUID(request.resume_id),
            jd_id=UUID(request.job_description_id),
            user_id=current_user.id,
        )

        return {
            "success": True,
            "score_id": str(score.id),
            "overall_score": score.overall_score,
            "remaining_units": remaining_units,
        }

    except Exception as e:
        # Scoring failed, refund the unit
        unit_service = UnitPoolService(main_db)
        await unit_service.refund_units(
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units=1,
            user_id=current_user.id,
            reason=f"Resume scoring failed: {str(e)}",
        )
        raise HTTPException(
            status_code=500,
            detail=f"Resume scoring failed: {str(e)}"
        )
```

**Key Points:**
1. ✅ Call `validate_and_consume_units()` FIRST
2. ✅ If validation fails, it raises UnitValidationError (402)
3. ✅ If validation passes, unit is consumed atomically
4. ✅ If operation fails, refund the unit
5. ✅ Return remaining units in response

---

### Example 2: Assessment Integration

**File:** `/app/routers/assessments.py`

```python
from app.middleware.unit_validation import validate_and_consume_units
from app.services.unit_pool import UnitPoolService

@router.post("/complete")
async def complete_assessment(
    request: CompleteAssessmentRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """Complete an assessment and consume AS unit"""

    # UN02: Atomically validate and consume AS unit
    success, remaining_units = await validate_and_consume_units(
        db=main_db,
        tenant_id=current_user.tenant_id,
        unit_type="AS",
        user_id=current_user.id,
        units=1,
        entity_type="assessment",
        entity_id=str(request.assessment_id),
        entity_name=f"Assessment completion: {request.assessment_id}",
    )

    print(f"[UN02] Assessment unit consumed. Remaining: {remaining_units}")

    try:
        # Complete the assessment
        assessment_service = AssessmentService(db)
        result = await assessment_service.complete_assessment(
            assessment_id=request.assessment_id,
            answers=request.answers,
        )

        return {
            "success": True,
            "assessment_id": str(result.id),
            "score": result.score,
            "remaining_units": remaining_units,
        }

    except Exception as e:
        # Assessment completion failed, refund the unit
        unit_service = UnitPoolService(main_db)
        await unit_service.refund_units(
            tenant_id=current_user.tenant_id,
            unit_type="AS",
            units=1,
            user_id=current_user.id,
            reason=f"Assessment completion failed: {str(e)}",
        )
        raise
```

---

### Example 3: Frontend Integration

**File:** `/components/ResumeScoring.tsx`

```tsx
'use client';

import { useState } from 'react';
import { useUnitValidation } from '@/lib/hooks/useUnitValidation';
import UnitValidationAlert from '@/components/usage/UnitValidationAlert';

export default function ResumeScoring({ jdId, resumeId }) {
  const [isScoring, setIsScoring] = useState(false);
  const {
    validateBeforeAction,
    isValidating,
    validationResult
  } = useUnitValidation();

  const handleScore = async () => {
    // Step 1: Validate before proceeding
    const canProceed = await validateBeforeAction(
      'RS',
      'resume_scoring',
      1,
      jdId
    );

    if (!canProceed) {
      // Validation failed, user sees toast + alert
      return;
    }

    // Step 2: Proceed with scoring
    setIsScoring(true);
    try {
      const response = await fetch('/api/v1/resume-scoring/score', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          job_description_id: jdId,
          resume_id: resumeId,
        }),
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail?.message || 'Scoring failed');
      }

      const result = await response.json();
      console.log('Scoring complete:', result);

      // Show success
      alert(`Score: ${result.overall_score}. Remaining units: ${result.remaining_units}`);

    } catch (error) {
      console.error('Scoring error:', error);
      alert('Scoring failed: ' + error.message);
    } finally {
      setIsScoring(false);
    }
  };

  return (
    <div>
      {/* Validation alert */}
      <UnitValidationAlert
        isVisible={!!validationResult}
        valid={validationResult?.valid || false}
        unitType={validationResult?.unit_type}
        unitName={validationResult?.unit_name}
        unitsAvailable={validationResult?.units_available}
        unitsRequired={validationResult?.units_required}
        error={validationResult?.error}
        message={validationResult?.message}
        actionRequired={validationResult?.action_required}
      />

      {/* Scoring button */}
      <button
        onClick={handleScore}
        disabled={isValidating || isScoring}
        className="px-4 py-2 bg-blue-600 text-white rounded"
      >
        {isValidating ? 'Validating...' : isScoring ? 'Scoring...' : 'Score Resume'}
      </button>
    </div>
  );
}
```

---

## API Reference

### Validation Endpoint

**Endpoint:** `POST /api/v1/unit-pool/validate-before-action`

**Purpose:** Pre-validate unit availability WITHOUT consuming units

**Headers:**
```
Authorization: Bearer {jwt_token}
Content-Type: application/json
```

**Request Body:**
```json
{
  "unit_type": "RS" | "AS" | "AIU",
  "units_required": 1,
  "action_type": "resume_scoring" | "assessment" | "ai_interview",
  "entity_id": "uuid" // Optional
}
```

**Response (200 OK - Valid):**
```json
{
  "valid": true,
  "can_proceed": true,
  "unit_type": "RS",
  "unit_name": "Resume Scoring",
  "units_required": 1,
  "units_available": 500,
  "tenant_status": "ACTIVE",
  "message": "Validation passed. You have sufficient units to proceed."
}
```

**Response (200 OK - Invalid):**
```json
{
  "valid": false,
  "can_proceed": false,
  "unit_type": "RS",
  "unit_name": "Resume Scoring",
  "units_required": 1,
  "units_available": 0,
  "tenant_status": "ACTIVE",
  "error": "INSUFFICIENT_UNITS",
  "message": "Insufficient Resume Scoring units. You need 1 unit but have 0 available.",
  "action_required": "Contact your Tenant Admin to purchase additional units or upgrade your plan."
}
```

**Response (401 Unauthorized):**
```json
{
  "detail": "Could not validate credentials"
}
```

**Response (422 Validation Error):**
```json
{
  "detail": [
    {
      "loc": ["body", "unit_type"],
      "msg": "field required",
      "type": "value_error.missing"
    }
  ]
}
```

---

### Error Codes

| HTTP Code | Error Type | Description |
|-----------|------------|-------------|
| 200 | Success | Validation completed (check `valid` field) |
| 401 | Unauthorized | Invalid or missing JWT token |
| 402 | Payment Required | Insufficient units (from consumption endpoint) |
| 403 | Forbidden | Tenant suspended/expired |
| 404 | Not Found | Unit pool not found |
| 422 | Validation Error | Invalid request body |
| 500 | Internal Error | Server error |

---

### Validation Error Types

| Error Code | Description | Action Required |
|------------|-------------|-----------------|
| `INSUFFICIENT_UNITS` | Not enough units available | Purchase more units or upgrade plan |
| `TENANT_SUSPENDED` | Tenant account suspended | Contact support to resolve suspension |
| `TENANT_EXPIRED` | Subscription expired | Renew subscription |
| `POOL_NOT_FOUND` | Unit pool not initialized | Contact administrator |

---

## Error Handling

### Backend Error Handling Pattern

```python
from app.middleware.unit_validation import validate_and_consume_units, UnitValidationError
from app.services.unit_pool import UnitPoolService

@router.post("/operation")
async def perform_operation(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    try:
        # Validate and consume
        success, remaining = await validate_and_consume_units(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            user_id=current_user.id,
        )

    except UnitValidationError as e:
        # Validation failed - error is already user-friendly
        # FastAPI will automatically return 402 with e.detail
        raise

    try:
        # Perform operation
        result = await do_operation()
        return result

    except Exception as e:
        # Operation failed, refund unit
        unit_service = UnitPoolService(main_db)
        await unit_service.refund_units(
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units=1,
            user_id=current_user.id,
            reason=f"Operation failed: {str(e)}",
        )
        raise HTTPException(500, detail=str(e))
```

---

### Frontend Error Handling Pattern

```typescript
import { unitPoolService } from '@/lib/services/unitPoolService';
import { toast } from 'sonner';

const handleOperation = async () => {
  try {
    // Validate first
    const validation = await unitPoolService.validateBeforeAction({
      unit_type: 'RS',
      units_required: 1,
      action_type: 'resume_scoring',
    });

    if (!validation.can_proceed) {
      // Show error to user
      toast.error(validation.message, {
        description: validation.action_required,
      });
      return;
    }

    // Proceed with operation
    const response = await fetch('/api/operation', {
      method: 'POST',
      // ... request
    });

    if (response.status === 402) {
      // Insufficient units (from backend consumption)
      const error = await response.json();
      toast.error(error.detail.message, {
        description: error.detail.action_required,
      });
      return;
    }

    if (!response.ok) {
      throw new Error('Operation failed');
    }

    // Success
    const result = await response.json();
    toast.success('Operation completed', {
      description: `Remaining units: ${result.remaining_units}`,
    });

  } catch (error) {
    console.error('Operation error:', error);
    toast.error('An error occurred', {
      description: error.message,
    });
  }
};
```

---

## Testing Guide

### Backend Testing

#### Test 1: Successful Validation and Consumption

```python
import pytest
from app.middleware.unit_validation import validate_and_consume_units

@pytest.mark.asyncio
async def test_successful_validation_and_consumption(db_session, test_tenant, test_user):
    # Given: Tenant has 100 RS units
    # When: Validate and consume 1 unit
    success, remaining = await validate_and_consume_units(
        db=db_session,
        tenant_id=test_tenant.id,
        unit_type="RS",
        user_id=test_user.id,
    )

    # Then: Success and 99 remaining
    assert success == True
    assert remaining == 99
```

#### Test 2: Insufficient Units

```python
@pytest.mark.asyncio
async def test_insufficient_units(db_session, test_tenant, test_user):
    # Given: Tenant has 0 RS units
    # When: Try to validate and consume 1 unit
    with pytest.raises(UnitValidationError) as exc_info:
        await validate_and_consume_units(
            db=db_session,
            tenant_id=test_tenant.id,
            unit_type="RS",
            user_id=test_user.id,
        )

    # Then: 402 error with INSUFFICIENT_UNITS
    assert exc_info.value.status_code == 402
    assert exc_info.value.detail["error"] == "INSUFFICIENT_UNITS"
```

#### Test 3: Tenant Suspended

```python
@pytest.mark.asyncio
async def test_tenant_suspended(db_session, suspended_tenant, test_user):
    # Given: Tenant is SUSPENDED with 100 units
    # When: Try to validate and consume
    with pytest.raises(UnitValidationError) as exc_info:
        await validate_and_consume_units(
            db=db_session,
            tenant_id=suspended_tenant.id,
            unit_type="RS",
            user_id=test_user.id,
        )

    # Then: 402 error with TENANT_SUSPENDED
    assert exc_info.value.status_code == 402
    assert exc_info.value.detail["error"] == "TENANT_SUSPENDED"
```

#### Test 4: Refund on Failure

```python
@pytest.mark.asyncio
async def test_refund_on_failure(db_session, test_tenant, test_user):
    # Given: Tenant has 100 units
    initial_balance = 100

    # When: Consume unit
    success, remaining = await validate_and_consume_units(
        db=db_session,
        tenant_id=test_tenant.id,
        unit_type="RS",
        user_id=test_user.id,
    )
    assert remaining == 99  # Unit consumed

    # And: Operation fails, refund unit
    unit_service = UnitPoolService(db_session)
    await unit_service.refund_units(
        tenant_id=test_tenant.id,
        unit_type="RS",
        units=1,
        user_id=test_user.id,
        reason="Test refund",
    )

    # Then: Balance restored
    pool = await unit_service.get_pool_by_type(test_tenant.id, "RS")
    assert pool.available_units == 100  # Refunded
```

---

### Frontend Testing

#### Test 1: useUnitValidation Hook

```typescript
import { renderHook, waitFor } from '@testing-library/react';
import { useUnitValidation } from '@/lib/hooks/useUnitValidation';

test('validates and returns success', async () => {
  const { result } = renderHook(() => useUnitValidation());

  // Mock successful validation
  global.fetch = jest.fn(() =>
    Promise.resolve({
      ok: true,
      json: () => Promise.resolve({
        valid: true,
        can_proceed: true,
        units_available: 100,
      }),
    })
  );

  const canProceed = await result.current.validateBeforeAction(
    'RS',
    'resume_scoring',
    1
  );

  expect(canProceed).toBe(true);
  expect(result.current.validationResult?.valid).toBe(true);
});
```

---

### Manual Testing Checklist

#### Scenario 1: Sufficient Units
- [ ] User has 100 RS units
- [ ] Click "Score Resume"
- [ ] ✅ Validation passes
- [ ] ✅ Scoring completes successfully
- [ ] ✅ Remaining units: 99
- [ ] ✅ Consumption logged in database

#### Scenario 2: Insufficient Units
- [ ] User has 0 RS units
- [ ] Click "Score Resume"
- [ ] ❌ Validation fails
- [ ] ❌ Toast error: "Insufficient Resume Scoring units"
- [ ] ❌ Alert shows: "Available: 0, Required: 1"
- [ ] ❌ Action required message displayed
- [ ] ❌ Scoring does not execute
- [ ] ✅ Failed attempt logged

#### Scenario 3: Tenant Suspended
- [ ] Tenant status set to SUSPENDED
- [ ] User has 100 RS units
- [ ] Click "Score Resume"
- [ ] ❌ Validation fails
- [ ] ❌ Error: "Your organization account is suspended"
- [ ] ❌ Action required: "Contact support"
- [ ] ✅ Blocked attempt logged

#### Scenario 4: Operation Failure with Refund
- [ ] User has 50 RS units
- [ ] Click "Score Resume"
- [ ] ✅ Validation passes, unit consumed (49 remaining)
- [ ] Simulate scoring service failure
- [ ] ✅ Unit automatically refunded (50 remaining)
- [ ] ✅ Error shown to user
- [ ] ✅ Refund logged in adjustment log

---

## Future Integrations

### AI Interview Unit Consumption

When the AI Interview feature is built, integrate AIU units following this pattern:

**File:** `/app/routers/ai_interview.py` (to be created)

```python
from fastapi import APIRouter, Depends, HTTPException
from app.middleware.unit_validation import validate_and_consume_units
from app.services.unit_pool import UnitPoolService
from app.dependencies import get_current_user, get_db, get_tenant_db
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/ai-interview", tags=["AI Interview"])

@router.post("/start")
async def start_ai_interview(
    request: StartInterviewRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Start an AI-powered interview with a candidate.
    Consumes 1 AIU (AI Interview Unit) per interview.
    """

    # UN02: Atomically validate and consume AIU unit
    success, remaining_units = await validate_and_consume_units(
        db=main_db,
        tenant_id=current_user.tenant_id,
        unit_type="AIU",  # AI Interview Unit
        user_id=current_user.id,
        units=1,
        entity_type="ai_interview",
        entity_id=None,  # Will be set after interview creation
        entity_name=f"AI Interview for candidate {request.candidate_id}",
    )

    print(f"[UN02] AI Interview unit consumed. Remaining: {remaining_units}")

    try:
        # Start AI Interview
        interview_service = AIInterviewService(db)
        interview = await interview_service.start_interview(
            candidate_id=request.candidate_id,
            job_description_id=request.job_description_id,
            interview_type=request.interview_type,
        )

        # Update consumption log with interview ID
        # (Optional: update entity_id in consumption log)

        return {
            "success": True,
            "interview_id": str(interview.id),
            "interview_url": interview.url,
            "expires_at": interview.expires_at,
            "remaining_units": remaining_units,
        }

    except Exception as e:
        # Interview creation failed, refund the unit
        unit_service = UnitPoolService(main_db)
        await unit_service.refund_units(
            tenant_id=current_user.tenant_id,
            unit_type="AIU",
            units=1,
            user_id=current_user.id,
            reason=f"AI Interview start failed: {str(e)}",
        )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to start AI interview: {str(e)}"
        )
```

**Frontend Integration:**

```tsx
import { useUnitValidation } from '@/lib/hooks/useUnitValidation';

function AIInterviewPage() {
  const { validateBeforeAction, isValidating } = useUnitValidation();

  const handleStartInterview = async () => {
    // Validate AIU units
    const canProceed = await validateBeforeAction(
      'AIU',
      'ai_interview',
      1,
      candidateId
    );

    if (!canProceed) {
      return; // User sees error message
    }

    // Start interview
    const response = await fetch('/api/v1/ai-interview/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        candidate_id: candidateId,
        job_description_id: jdId,
        interview_type: 'technical',
      }),
    });

    // Handle response...
  };

  return (
    <button onClick={handleStartInterview} disabled={isValidating}>
      Start AI Interview
    </button>
  );
}
```

---

## Summary

### ✅ What's Complete

1. **Backend Infrastructure**
   - `validate_and_consume_units()` - Atomic validation + consumption
   - `UnitValidationError` - User-friendly 402 errors
   - Validation endpoint - Pre-check without consuming
   - Refund logic - Automatic unit recovery on failure

2. **Integrations**
   - Resume Scoring - Full integration with refund
   - Assessment - Full integration with refund

3. **Frontend Infrastructure**
   - `unitPoolService` - API client
   - `useUnitValidation()` - React hook with toast notifications
   - `UnitValidationAlert` - Validation result UI component

4. **Audit & Compliance**
   - All validation attempts logged
   - Consumption success/failure tracked
   - Refunds logged with reasons
   - Tenant status enforcement

### ⏳ What's Pending

- **AI Interview Integration** - Waiting for AI Interview feature to be built
  - Infrastructure ready
  - Integration pattern documented above
  - Estimated time: 5-10 minutes when feature exists

---

## Support

**Documentation:** This file
**Backend Code:** `/app/middleware/unit_validation.py`
**Frontend Code:** `/lib/hooks/useUnitValidation.ts`
**Related:** See `UN01_UNIT_POOL_DOCUMENTATION.md` for unit pool management

**Questions?** Contact the development team.

---

**Last Updated:** 2026-01-03
**Version:** 1.0
**Status:** Production Ready ✅
