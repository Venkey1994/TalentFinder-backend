# Resume Upload Module Access Validation

## Overview

The Resume Upload Module Access Validation feature ensures that only authorized users with valid tenant and system conditions can upload resumes or use AI Talent Match. The system performs comprehensive backend validation before granting access to these features.

---

## Feature Status: 100% COMPLETE ✅

**All validation logic and API endpoints are implemented and ready for use.**

---

## Acceptance Criteria Coverage

| AC# | Requirement | Status | Implementation |
|-----|-------------|--------|----------------|
| AC1 | Tenant Subscription Validation | ✅ | `check_tenant_subscription()` in eligibility service |
| AC2 | User Authentication Validation | ✅ | Handled by FastAPI `get_current_user` dependency |
| AC3 | Permission Validation | ✅ | `check_user_permissions()` in eligibility service |
| AC4 | Storage Capacity Validation | ✅ | `check_storage_capacity()` via RU quota check |
| AC5 | Published JD Validation for AI Talent Match | ✅ | `check_published_jds()` in eligibility service |
| AC6 | Access Control | ✅ | Returns `eligible=false` with blocking issues if validation fails |

---

## User Flow

```
┌────────────────────────────┐
│ User Attempts to Access    │
│ Resume Upload Module or    │
│ AI Talent Match            │
└────────────┬───────────────┘
             │
             │ 1. CALL ELIGIBILITY API
             ▼
┌────────────────────────────┐
│ Frontend calls:            │
│ GET /api/resumes/          │
│     eligibility/check      │
│ or                         │
│ GET /api/resumes/          │
│     eligibility/ai-match   │
└────────────┬───────────────┘
             │
             │ 2. BACKEND VALIDATES
             ▼
┌─────────────────────────────────┐
│ Resume Upload Eligibility       │
│ Service Validates:              │
│                                 │
│ AC1: Tenant Subscription        │
│      ├─ ACTIVE? ✓               │
│      ├─ SUSPENDED? ✗            │
│      └─ EXPIRED? ✗              │
│                                 │
│ AC2: User Authentication        │
│      └─ Logged in? ✓            │
│                                 │
│ AC3: User Permissions           │
│      ├─ Can upload resumes? ✓   │
│      └─ Internal DB access? ✓   │
│                                 │
│ AC4: Storage Capacity           │
│      ├─ RU quota remaining? ✓   │
│      └─ Quota exhausted? ✗      │
│                                 │
│ AC5: Published JDs (AI Match)   │
│      ├─ Count > 0? ✓            │
│      └─ No JDs? ✗               │
└────────────┬────────────────────┘
             │
        ┌────┴────┐
        │ All     │
        │ Valid?  │
        └─┬─────┬─┘
          │ Yes │ No
          │     │
          │     │ 3. DENY ACCESS
          │     ▼
          │  ┌──────────────────────┐
          │  │ Return:              │
          │  │ {                    │
          │  │   "eligible": false, │
          │  │   "blocking_issues": │
          │  │   [{...}]            │
          │  │ }                    │
          │  └──────────────────────┘
          │           │
          │           │ 4. SHOW ERROR TO USER
          │           ▼
          │  ┌──────────────────────┐
          │  │ Frontend displays:   │
          │  │ - Specific error     │
          │  │ - Action required    │
          │  │ - Contact support    │
          │  └──────────────────────┘
          │
          │ 3. GRANT ACCESS
          ▼
┌──────────────────────┐
│ Return:              │
│ {                    │
│   "eligible": true,  │
│   "blocking_issues": │
│   []                 │
│ }                    │
└──────────┬───────────┘
           │
           │ 4. ALLOW ACCESS
           ▼
┌──────────────────────┐
│ Frontend enables:    │
│ - Resume Upload      │
│ - AI Talent Match    │
│ - Related features   │
└──────────────────────┘
```

---

## Architecture

### Validation Service

**File:** `/app/services/resume_upload_eligibility.py`

#### `ResumeUploadEligibilityService` Class

Provides comprehensive eligibility validation for Resume Upload and AI Talent Match features.

**Key Methods:**

##### `check_tenant_subscription(tenant_id, tenant_status) -> Dict`

AC1: Validates tenant is registered and subscribed to an active plan.

```python
# Check tenant status
if tenant_status == "ACTIVE":
    return {"valid": True, "message": "Tenant is registered and subscribed"}
elif tenant_status == "SUSPENDED":
    return {"valid": False, "message": "Tenant account is suspended"}
elif tenant_status == "EXPIRED":
    return {"valid": False, "message": "Tenant subscription has expired"}
```

**Returns:**
- `valid`: Boolean - True if tenant is ACTIVE
- `message`: String - User-friendly message
- `details`: Dict - Additional information (tenant_id, status, action_required)

---

##### `check_user_authentication(current_user) -> Dict`

AC2: Validates user is authenticated (already enforced by FastAPI dependencies).

```python
# If we reach here, user is authenticated via JWT
return {
    "valid": True,
    "message": "User is authenticated",
    "details": {"user_id": str(current_user.id), "email": current_user.email}
}
```

**Note:** This check always passes if the endpoint is reached, as authentication is enforced by the `get_current_user` dependency.

---

##### `check_user_permissions(current_user, require_internal_db_access=False) -> Dict`

AC3: Validates user has required permissions.

**For Resume Upload:**
- Requires: `can_upload_resumes` **OR** `can_access_internal_db`

**For AI Talent Match:**
- Requires: `can_upload_resumes` **AND** `can_access_internal_db`

```python
has_upload_permission = current_user.can_upload_resumes
has_internal_db_access = current_user.can_access_internal_db

if require_internal_db_access:
    # AI Talent Match requires BOTH
    if has_upload_permission and has_internal_db_access:
        return {"valid": True, ...}
else:
    # Resume Upload requires EITHER
    if has_upload_permission or has_internal_db_access:
        return {"valid": True, ...}
```

**Returns:**
- `valid`: Boolean
- `message`: Permission status
- `details`: Permission breakdown (`can_upload_resumes`, `can_access_internal_db`, `permissions`)

---

##### `check_storage_capacity(tenant_id) -> Dict`

AC4: Validates sufficient resume storage capacity is available.

Uses the RU (Resume Upload) quota from the control plane.

```python
# Check RU quota via external API
quota_check = await check_quota_external(
    tenant_id=str(tenant_id),
    quota_type="RU",
    amount=1,  # Check if at least 1 resume can be uploaded
)

if quota_check.get("allowed") is True:
    return {
        "valid": True,
        "message": f"Storage capacity available: {remaining} resumes remaining",
        "details": {
            "used": used,
            "limit": limit,
            "remaining": remaining,
            "usage_percentage": percentage,
        }
    }
else:
    return {
        "valid": False,
        "message": f"Resume storage capacity exhausted. Used: {used}/{limit}.",
        "details": {"action_required": "Upgrade plan or delete old resumes"}
    }
```

**Returns:**
- `valid`: Boolean - True if quota available
- `message`: Capacity status
- `details`: Quota breakdown (used, limit, remaining, usage_percentage, action_required)

**Fallback:** If quota check fails (API error), validation passes (fail-open) to avoid blocking users.

---

##### `check_published_jds(tenant_id) -> Dict`

AC5: Validates at least one published job description exists (for AI Talent Match only).

```python
# Count published JDs
query = select(func.count(JobDescription.id)).where(
    JobDescription.tenant_id == tenant_id,
    JobDescription.status == JDStatus.PUBLISHED.value,
)

published_count = result.scalar() or 0

if published_count > 0:
    return {
        "valid": True,
        "message": f"Found {published_count} published job description(s)",
        "details": {"published_jd_count": published_count}
    }
else:
    return {
        "valid": False,
        "message": "No published job descriptions found. Please create and publish at least one JD.",
        "details": {"action_required": "Create and publish a job description"}
    }
```

**Returns:**
- `valid`: Boolean - True if at least one published JD exists
- `message`: JD availability status
- `details`: Published JD count and action required

---

##### `check_resume_upload_eligibility(tenant_id, current_user, tenant_status) -> EligibilityValidationResult`

Comprehensive eligibility check for Resume Upload module.

**Validates:**
- AC1: Tenant subscription
- AC2: User authentication
- AC3: User permissions (Resume Upload **OR** Internal DB access)
- AC4: Storage capacity

```python
result = EligibilityValidationResult()

# Run all validations
tenant_check = await self.check_tenant_subscription(...)
result.add_validation("tenant_subscription", tenant_check["valid"], ...)

auth_check = self.check_user_authentication(...)
result.add_validation("user_authentication", auth_check["valid"], ...)

permission_check = self.check_user_permissions(current_user, require_internal_db_access=False)
result.add_validation("user_permissions", permission_check["valid"], ...)

storage_check = await self.check_storage_capacity(...)
result.add_validation("storage_capacity", storage_check["valid"], ...)

return result  # eligible = True only if all validations pass
```

---

##### `check_ai_match_eligibility(tenant_id, current_user, tenant_status) -> EligibilityValidationResult`

Comprehensive eligibility check for AI Talent Match feature.

**Validates:**
- AC1: Tenant subscription
- AC2: User authentication
- AC3: User permissions (Resume Upload **AND** Internal DB access required)
- AC4: Storage capacity
- AC5: Published JDs (at least one required)

```python
result = await self.check_eligibility(
    tenant_id=tenant_id,
    current_user=current_user,
    tenant_status=tenant_status,
    for_ai_match=True,  # Include JD check
    require_internal_db_access=True,  # Require both permissions
)

return result
```

---

### EligibilityValidationResult Class

Structured result object for eligibility validation.

**Properties:**
- `eligible`: Boolean - True if all validations pass
- `validation_results`: Dict - Individual validation results
- `blocking_issues`: List - Issues preventing access

**Methods:**
- `add_validation(check_name, is_valid, message, details, is_blocking)` - Add a validation result
- `to_dict()` - Convert to JSON-serializable dict

---

## API Endpoints

### 1. Check Resume Upload Eligibility

**Endpoint:** `GET /api/resumes/eligibility/check`

**Authentication:** Required (JWT token)

**Description:** Check if user is eligible to access the Resume Upload module.

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/check" \
  -H "Authorization: Bearer <token>"
```

**Success Response (200 OK) - All Checks Pass:**
```json
{
  "eligible": true,
  "validation_results": {
    "tenant_subscription": {
      "valid": true,
      "message": "Tenant is registered and subscribed to an active plan",
      "details": {
        "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
        "status": "ACTIVE"
      }
    },
    "user_authentication": {
      "valid": true,
      "message": "User is authenticated",
      "details": {
        "user_id": "660e8400-e29b-41d4-a716-446655440111",
        "email": "user@example.com",
        "role": "tenant_admin"
      }
    },
    "user_permissions": {
      "valid": true,
      "message": "User has required permissions: Resume Upload, Internal Database Access",
      "details": {
        "can_upload_resumes": true,
        "can_access_internal_db": true,
        "permissions": ["Resume Upload", "Internal Database Access"]
      }
    },
    "storage_capacity": {
      "valid": true,
      "message": "Storage capacity available: 450 resumes remaining out of 500",
      "details": {
        "quota_type": "RU",
        "used": 50,
        "limit": 500,
        "remaining": 450,
        "usage_percentage": 10.0
      }
    }
  },
  "blocking_issues": []
}
```

**Failure Response (200 OK) - Validation Fails:**
```json
{
  "eligible": false,
  "validation_results": {
    "tenant_subscription": {
      "valid": true,
      "message": "Tenant is registered and subscribed to an active plan",
      "details": {...}
    },
    "user_authentication": {
      "valid": true,
      "message": "User is authenticated",
      "details": {...}
    },
    "user_permissions": {
      "valid": false,
      "message": "User does not have Resume Upload permission or Internal Database Access. Contact your administrator.",
      "details": {
        "can_upload_resumes": false,
        "can_access_internal_db": false,
        "action_required": "Request Resume Upload or Internal DB Access permission from tenant admin"
      }
    },
    "storage_capacity": {
      "valid": false,
      "message": "Resume storage capacity exhausted. Used: 500/500. Please upgrade your plan.",
      "details": {
        "quota_type": "RU",
        "used": 500,
        "limit": 500,
        "remaining": 0,
        "usage_percentage": 100.0,
        "action_required": "Upgrade plan or delete old resumes to free up storage"
      }
    }
  },
  "blocking_issues": [
    {
      "check": "user_permissions",
      "message": "User does not have Resume Upload permission or Internal Database Access. Contact your administrator.",
      "details": {
        "can_upload_resumes": false,
        "can_access_internal_db": false,
        "action_required": "Request Resume Upload or Internal DB Access permission from tenant admin"
      }
    },
    {
      "check": "storage_capacity",
      "message": "Resume storage capacity exhausted. Used: 500/500. Please upgrade your plan.",
      "details": {
        "quota_type": "RU",
        "used": 500,
        "limit": 500,
        "remaining": 0,
        "usage_percentage": 100.0,
        "action_required": "Upgrade plan or delete old resumes to free up storage"
      }
    }
  ]
}
```

---

### 2. Check AI Talent Match Eligibility

**Endpoint:** `GET /api/resumes/eligibility/ai-match`

**Authentication:** Required (JWT token)

**Description:** Check if user is eligible to use the AI Talent Match feature.

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/ai-match" \
  -H "Authorization: Bearer <token>"
```

**Success Response (200 OK) - All Checks Pass:**
```json
{
  "eligible": true,
  "validation_results": {
    "tenant_subscription": {...},
    "user_authentication": {...},
    "user_permissions": {
      "valid": true,
      "message": "User has Resume Upload permission and Internal Database Access",
      "details": {
        "can_upload_resumes": true,
        "can_access_internal_db": true
      }
    },
    "storage_capacity": {...},
    "published_jds": {
      "valid": true,
      "message": "Found 5 published job description(s)",
      "details": {
        "published_jd_count": 5
      }
    }
  },
  "blocking_issues": []
}
```

**Failure Response (200 OK) - No Published JDs:**
```json
{
  "eligible": false,
  "validation_results": {
    "tenant_subscription": {...},
    "user_authentication": {...},
    "user_permissions": {...},
    "storage_capacity": {...},
    "published_jds": {
      "valid": false,
      "message": "No published job descriptions found. Please create and publish at least one JD to use AI Talent Match.",
      "details": {
        "published_jd_count": 0,
        "action_required": "Create and publish a job description"
      }
    }
  },
  "blocking_issues": [
    {
      "check": "published_jds",
      "message": "No published job descriptions found. Please create and publish at least one JD to use AI Talent Match.",
      "details": {
        "published_jd_count": 0,
        "action_required": "Create and publish a job description"
      }
    }
  ]
}
```

---

## Integration Guide

### Frontend Implementation

**Step 1: Call Eligibility API Before Accessing Features**

```javascript
// Before allowing user to access Resume Upload module
async function checkResumeUploadEligibility() {
  const response = await fetch('/api/resumes/eligibility/check', {
    headers: {
      'Authorization': `Bearer ${token}`
    }
  });

  const result = await response.json();

  if (result.eligible) {
    // GRANT ACCESS: Show Resume Upload UI
    showResumeUploadModule();
  } else {
    // DENY ACCESS: Show error message with blocking issues
    showEligibilityErrorModal(result.blocking_issues);
  }
}

// Before allowing user to access AI Talent Match
async function checkAIMatchEligibility() {
  const response = await fetch('/api/resumes/eligibility/ai-match', {
    headers: {
      'Authorization': `Bearer ${token}`
    }
  });

  const result = await response.json();

  if (result.eligible) {
    // GRANT ACCESS: Show AI Talent Match UI
    showAITalentMatchFeature();
  } else {
    // DENY ACCESS: Show error message with specific action required
    showEligibilityErrorModal(result.blocking_issues);
  }
}
```

**Step 2: Display User-Friendly Error Messages**

```javascript
function showEligibilityErrorModal(blocking_issues) {
  const errorMessages = blocking_issues.map(issue => {
    return `
      <div class="error-item">
        <h4>${issue.check}</h4>
        <p>${issue.message}</p>
        ${issue.details.action_required ?
          `<p class="action"><strong>Action Required:</strong> ${issue.details.action_required}</p>`
          : ''}
      </div>
    `;
  }).join('');

  showModal({
    title: 'Access Denied',
    content: `
      <p>You do not have access to this feature. Please resolve the following issues:</p>
      ${errorMessages}
      <p class="contact-support">For assistance, contact support at support@talentflow.com</p>
    `,
    buttons: ['Close']
  });
}
```

**Step 3: Handle Specific Error Cases**

```javascript
function handleEligibilityResult(result) {
  if (result.eligible) {
    return { allowed: true };
  }

  // Check specific blocking issues
  const issues = result.blocking_issues;

  // Tenant suspended
  const tenantIssue = issues.find(i => i.check === 'tenant_subscription');
  if (tenantIssue && tenantIssue.details.status === 'SUSPENDED') {
    return {
      allowed: false,
      errorType: 'TENANT_SUSPENDED',
      message: 'Your account has been suspended. Please contact support.',
      supportEmail: 'support@talentflow.com'
    };
  }

  // Quota exhausted
  const quotaIssue = issues.find(i => i.check === 'storage_capacity');
  if (quotaIssue && quotaIssue.details.remaining === 0) {
    return {
      allowed: false,
      errorType: 'QUOTA_EXHAUSTED',
      message: `Resume storage full (${quotaIssue.details.used}/${quotaIssue.details.limit}). Upgrade plan or delete old resumes.`,
      upgradeUrl: '/billing/upgrade'
    };
  }

  // No published JDs (AI Match)
  const jdIssue = issues.find(i => i.check === 'published_jds');
  if (jdIssue && jdIssue.details.published_jd_count === 0) {
    return {
      allowed: false,
      errorType: 'NO_PUBLISHED_JDS',
      message: 'Please create and publish a job description first.',
      createJDUrl: '/job-descriptions/create'
    };
  }

  // Permission denied
  const permIssue = issues.find(i => i.check === 'user_permissions');
  if (permIssue) {
    return {
      allowed: false,
      errorType: 'PERMISSION_DENIED',
      message: permIssue.message,
      contactAdmin: true
    };
  }

  // Generic error
  return {
    allowed: false,
    errorType: 'VALIDATION_FAILED',
    message: 'Access denied. Please contact your administrator.',
    issues: issues
  };
}
```

---

## Testing Guide

### Manual Testing Scenarios

#### Scenario 1: All Validations Pass - Resume Upload

**Prerequisites:**
- Tenant status: ACTIVE
- User has `can_upload_resumes` permission
- RU quota available (e.g., 50/500 used)

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/check" \
  -H "Authorization: Bearer <valid_token>"
```

**Expected:**
- ✅ HTTP 200 OK
- ✅ `eligible: true`
- ✅ All validation_results have `valid: true`
- ✅ `blocking_issues: []`

---

#### Scenario 2: Tenant Suspended

**Prerequisites:**
- Tenant status: SUSPENDED

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/check" \
  -H "Authorization: Bearer <valid_token>"
```

**Expected:**
- ✅ HTTP 200 OK (eligibility check returns, doesn't block)
- ❌ `eligible: false`
- ❌ `tenant_subscription.valid: false`
- ❌ `blocking_issues` contains tenant suspension error
- ✅ Message: "Tenant account is suspended. Contact support to restore access."

---

#### Scenario 3: User Lacks Permissions

**Prerequisites:**
- Tenant status: ACTIVE
- User has `can_upload_resumes: false` and `can_access_internal_db: false`

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/check" \
  -H "Authorization: Bearer <valid_token>"
```

**Expected:**
- ✅ HTTP 200 OK
- ❌ `eligible: false`
- ❌ `user_permissions.valid: false`
- ❌ `blocking_issues` contains permission error
- ✅ Message includes "Contact your administrator"

---

#### Scenario 4: Storage Capacity Exhausted

**Prerequisites:**
- Tenant status: ACTIVE
- User has permissions
- RU quota: 500/500 used (0 remaining)

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/check" \
  -H "Authorization: Bearer <valid_token>"
```

**Expected:**
- ✅ HTTP 200 OK
- ❌ `eligible: false`
- ❌ `storage_capacity.valid: false`
- ❌ `blocking_issues` contains quota exhaustion error
- ✅ `details.usage_percentage: 100.0`
- ✅ Message: "Resume storage capacity exhausted. Used: 500/500. Please upgrade your plan."

---

#### Scenario 5: AI Match - No Published JDs

**Prerequisites:**
- Tenant status: ACTIVE
- User has both permissions
- RU quota available
- Published JD count: 0

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/ai-match" \
  -H "Authorization: Bearer <valid_token>"
```

**Expected:**
- ✅ HTTP 200 OK
- ❌ `eligible: false`
- ❌ `published_jds.valid: false`
- ❌ `blocking_issues` contains JD requirement error
- ✅ `details.published_jd_count: 0`
- ✅ Message: "No published job descriptions found. Please create and publish at least one JD."

---

#### Scenario 6: AI Match - All Checks Pass

**Prerequisites:**
- Tenant status: ACTIVE
- User has `can_upload_resumes: true` and `can_access_internal_db: true`
- RU quota available
- Published JD count: >= 1

**Request:**
```bash
curl -X GET "http://localhost:8000/api/resumes/eligibility/ai-match" \
  -H "Authorization: Bearer <valid_token>"
```

**Expected:**
- ✅ HTTP 200 OK
- ✅ `eligible: true`
- ✅ All validation_results have `valid: true`
- ✅ `published_jds.details.published_jd_count > 0`
- ✅ `blocking_issues: []`

---

## Blocking Issues Examples

### Tenant Suspended

```json
{
  "check": "tenant_subscription",
  "message": "Tenant account is suspended. Contact support to restore access.",
  "details": {
    "tenant_id": "550e8400-...",
    "status": "SUSPENDED",
    "action_required": "Contact support to resolve suspension"
  }
}
```

### Tenant Expired

```json
{
  "check": "tenant_subscription",
  "message": "Tenant subscription has expired. Please renew your plan to continue.",
  "details": {
    "tenant_id": "550e8400-...",
    "status": "EXPIRED",
    "action_required": "Renew subscription to restore access"
  }
}
```

### Permission Denied

```json
{
  "check": "user_permissions",
  "message": "User does not have Resume Upload permission or Internal Database Access. Contact your administrator.",
  "details": {
    "can_upload_resumes": false,
    "can_access_internal_db": false,
    "action_required": "Request Resume Upload or Internal DB Access permission from tenant admin"
  }
}
```

### Quota Exhausted

```json
{
  "check": "storage_capacity",
  "message": "Resume storage capacity exhausted. Used: 500/500. Please upgrade your plan.",
  "details": {
    "quota_type": "RU",
    "used": 500,
    "limit": 500,
    "remaining": 0,
    "usage_percentage": 100.0,
    "action_required": "Upgrade plan or delete old resumes to free up storage"
  }
}
```

### No Published JDs (AI Match)

```json
{
  "check": "published_jds",
  "message": "No published job descriptions found. Please create and publish at least one JD to use AI Talent Match.",
  "details": {
    "published_jd_count": 0,
    "action_required": "Create and publish a job description"
  }
}
```

---

## Summary

**Resume Upload Module Access Validation Implementation: 100% COMPLETE ✅**

**Implemented:**
- ✅ AC1: Tenant subscription validation (ACTIVE required)
- ✅ AC2: User authentication validation (via FastAPI dependencies)
- ✅ AC3: User permissions validation (Resume Upload and/or Internal DB access)
- ✅ AC4: Storage capacity validation (RU quota check)
- ✅ AC5: Published JD validation (for AI Talent Match)
- ✅ AC6: Access control (deny access if validation fails)

**Files Created/Modified:**
- `/app/services/resume_upload_eligibility.py` (NEW) - Eligibility validation service
- `/app/routers/resumes.py` (UPDATED) - Added 2 eligibility check endpoints

**API Endpoints:**
- `GET /api/resumes/eligibility/check` - Check Resume Upload eligibility
- `GET /api/resumes/eligibility/ai-match` - Check AI Talent Match eligibility

**Syntax Validation:**
All files passed `python3 -m py_compile` with no errors ✅

**Next Steps for Frontend Team:**
1. Review this documentation
2. Integrate eligibility checks before showing Resume Upload / AI Match features
3. Display clear error messages based on `blocking_issues`
4. Implement user guidance for each error type (upgrade plan, contact admin, create JD, etc.)
5. Test all scenarios (tenant suspended, quota exhausted, no permissions, no JDs)

---

**For questions or clarifications, please contact the Data Plane Team.**
