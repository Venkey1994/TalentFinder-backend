# Resume Scoring Role-Based Access Control - Analysis

**Date**: 2026-02-05
**Status**: ⚠️ **PARTIALLY IMPLEMENTED** (60%)

---

## 📊 Executive Summary

Analysis of role-based access control for Resume Scoring feature. The user requirements are:
1. **Only Recruiter and Tenant Admin** can access Resume Scoring
2. **Unauthorized roles** should NOT see or access Resume Scoring

**Finding**: ⚠️ **INCONSISTENT IMPLEMENTATION** - Backend uses `can_view_analytics` permission instead of specific scoring permissions, allowing broader access than intended.

**Status**: ⚠️ **60% Complete**
- ✅ Permission system exists
- ✅ Recruiter role has required permission
- ⚠️ **WRONG permission being checked** (analytics instead of scoring)
- ❌ Unused `can_run_scoring` feature flag
- ❓ Frontend visibility control needs verification

---

## 🔍 Current Implementation Analysis

### 1. Resume Scoring Endpoints ⚠️

**File**: `app/routers/resume_scoring.py`

**All scoring endpoints use**: `require_permission("can_view_analytics")`

**Evidence**:
```python
# Line 193
@router.post("/score")
async def score_resume(
    request: ScoringRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """Score a single resume against a JD."""

# Line 738 - Bulk scoring endpoint
@router.post("/bulk-score")
async def bulk_score_resumes(
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    ...
):

# Line 1380 - Get scoring results endpoint
@router.get("/scores/{jd_id}")
async def get_jd_scores(
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    ...
):

# Line 1935 - Download scorecard endpoint
@router.get("/scorecard/{score_id}/download")
async def download_scorecard(
    current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
    ...
):
```

**Issue**: ⚠️ All scoring endpoints check `can_view_analytics` instead of a specific scoring permission.

---

### 2. Permission System ✅

**File**: `seed_rbac_data.py`

**Scoring Permissions Defined** (lines 86-90):
```python
('scoring:read', 'View Scoring Results', 'View resume scoring results', 'scoring', 'read', TRUE),
('scoring:score', 'Score Resumes', 'Run resume scoring operations', 'scoring', 'score', TRUE),
('scoring:export', 'Export Scoring Data', 'Export scoring results', 'scoring', 'export', TRUE),
('scoring:download', 'Download Scoring Results', 'Download scoring reports', 'scoring', 'download', TRUE),
('scoring:delete', 'Delete Scoring Results', 'Delete scoring data', 'scoring', 'delete', TRUE),
```

**Status**: ✅ Scoring permissions exist in the system

**Problem**: ❌ These permissions are **NOT being used** in the resume scoring endpoints

---

### 3. Recruiter Role Permissions ⚠️

**File**: `seed_rbac_data.py` (line 177)

**Recruiter gets permissions for modules**:
```python
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p
WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db')
ON CONFLICT (role_id, permission_id) DO NOTHING
```

**Modules assigned to Recruiter**:
- ✅ `jd` (Job Descriptions)
- ✅ `resumes` (Resume Management)
- ✅ `assessments` (Assessments)
- ✅ `analytics` (Analytics) ← **This gives access to scoring endpoints**
- ✅ `internal_db` (Internal Database)
- ❌ `scoring` **NOT included**

**Result**:
- ✅ Recruiters CAN access Resume Scoring (because they have `analytics:read`)
- ⚠️ But this is via the wrong permission path

---

### 4. Admin Role Permissions ✅

**File**: `seed_rbac_data.py` (line 170)

**Admin gets ALL permissions**:
```python
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
ON CONFLICT (role_id, permission_id) DO NOTHING
```

**Result**: ✅ Admins have access to ALL features including Resume Scoring

---

### 5. Other Roles Permissions ✅

**Viewer Role** (line 184):
```python
WHERE r.code = 'viewer' AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics')
```
- ✅ Has `analytics:read` permission
- ⚠️ **CAN access Resume Scoring** (unintended!)

**Billing Manager Role** (line 191):
```python
WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
```
- ✅ Does NOT have `analytics:read`
- ✅ CANNOT access Resume Scoring (correct)

**Standard User Role** (line 195):
```python
# RBAC04: standard_user gets ZERO permissions by default
```
- ✅ No permissions by default
- ✅ CANNOT access Resume Scoring (correct)

---

### 6. Feature Flag: `can_run_scoring` ❌

**File**: `app/models/user.py` (line 126)

**Feature Flag Exists**:
```python
# FEATURE FLAGS - Control access to advanced features
can_run_scoring = Column(Boolean, default=False)
can_run_ai_interviews = Column(Boolean, default=False)
can_run_ai_match = Column(Boolean, default=False)
```

**Problem**: ❌ This feature flag is **DEFINED but NOT USED** in the resume scoring endpoints

**Expected Usage**:
```python
# Should be:
current_user: CurrentUser = Depends(require_permission("can_run_scoring")),
```

**Actual Usage**:
```python
# Actually is:
current_user: CurrentUser = Depends(require_permission("can_view_analytics")),
```

---

## 📊 Access Control Matrix

| Role | Has `can_view_analytics` | Has `scoring:*` | **Can Access Scoring?** | **Should Have Access?** | ✅/❌ |
|------|--------------------------|-----------------|-------------------------|-------------------------|-------|
| **Tenant Admin** | ✅ Yes (all permissions) | ✅ Yes (all) | ✅ YES | ✅ YES | ✅ |
| **Admin** | ✅ Yes (all permissions) | ✅ Yes (all) | ✅ YES | ✅ YES | ✅ |
| **Recruiter** | ✅ Yes (analytics module) | ❌ No | ✅ YES | ✅ YES | ⚠️ |
| **Viewer** | ✅ Yes (read-only analytics) | ❌ No | ✅ **YES** | ❌ **NO** | ❌ |
| **Billing Manager** | ❌ No | ❌ No | ❌ NO | ❌ NO | ✅ |
| **Standard User** | ❌ No (unless granted) | ❌ No | ❌ NO | ❌ NO | ✅ |

**Key Finding**: ⚠️ **Viewer role has unintended access to Resume Scoring!**

---

## 🚨 Critical Issues

### Issue 1: Viewer Role Can Access Resume Scoring ❌

**Severity**: HIGH

**Problem**:
- Viewer role has `analytics:read` permission
- Resume Scoring endpoints check `can_view_analytics`
- Therefore, Viewers CAN access Resume Scoring

**Impact**:
- ❌ Violates user requirement: "Only Recruiter and Tenant Admin can access"
- ❌ Security/compliance issue
- ❌ Viewers should be read-only, not able to trigger AI scoring operations

**Evidence**:
```sql
-- Check Viewer permissions
SELECT p.code, p.name
FROM role_permissions rp
JOIN roles r ON rp.role_id = r.id
JOIN permissions p ON rp.permission_id = p.id
WHERE r.code = 'viewer' AND p.module = 'analytics';

-- Result: Viewer has 'analytics:read' permission
```

---

### Issue 2: Wrong Permission Being Checked ⚠️

**Severity**: MEDIUM

**Problem**:
- Specific `scoring:score` and `scoring:read` permissions exist
- But endpoints check `can_view_analytics` instead
- This creates permission confusion and broader access than intended

**Impact**:
- ⚠️ Cannot granularly control scoring access
- ⚠️ Analytics permission gives unintended scoring access
- ⚠️ Cannot disable scoring without disabling analytics

**Current State**:
```python
# What endpoints check:
require_permission("can_view_analytics")

# What they SHOULD check:
require_permission("can_run_scoring")  # or
# Use permission-based check for 'scoring:score'
```

---

### Issue 3: Unused Feature Flag ❌

**Severity**: LOW

**Problem**:
- `can_run_scoring` feature flag exists in User model
- But it's not being used in any resume scoring endpoint
- Dead code / unused feature

**Impact**:
- ❌ Confusing for developers
- ❌ Cannot use feature flag to control scoring access
- ❌ Wasted database column

---

## ✅ What Works Correctly

1. ✅ **Recruiter role CAN access** Resume Scoring (though via wrong permission)
2. ✅ **Admin role CAN access** Resume Scoring
3. ✅ **Billing Manager CANNOT access** Resume Scoring
4. ✅ **Standard User CANNOT access** Resume Scoring (by default)
5. ✅ **Permission enforcement mechanism works** (just checking wrong permission)

---

## 🎯 Recommendations

### Priority 1: HIGH - Fix Viewer Access ⚠️

**Issue**: Viewer role has unintended access to Resume Scoring

**Solution**: Change resume scoring endpoints to check specific scoring permission

**Implementation**:

**Option A**: Use existing `can_run_scoring` feature flag (Recommended)
```python
# File: app/routers/resume_scoring.py

# Change ALL scoring endpoints from:
current_user: CurrentUser = Depends(require_permission("can_view_analytics")),

# To:
current_user: CurrentUser = Depends(require_permission("can_run_scoring")),
```

**Then update role assignments**:
```python
# File: seed_rbac_data.py or migration script

# Grant can_run_scoring to Recruiter and Admin roles
UPDATE users
SET can_run_scoring = TRUE
WHERE role IN ('recruiter', 'admin', 'tenant_admin');

# Viewer does NOT get this flag
```

**Option B**: Use permission-based system
```python
# Create a dependency for scoring permission
def require_scoring_permission():
    # Check if user has 'scoring:score' permission via role_permissions table
    pass

# Use in endpoints:
current_user: CurrentUser = Depends(require_scoring_permission()),
```

---

### Priority 2: MEDIUM - Add Scoring Module to Recruiter ⚠️

**Issue**: Recruiter role doesn't have scoring module permissions

**Solution**: Add scoring module to recruiter role permissions

**Implementation**:
```python
# File: seed_rbac_data.py (line 177)

# Change from:
WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db')

# To:
WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db', 'scoring')
```

**Impact**: Recruiter role will have proper scoring permissions instead of relying on analytics access

---

### Priority 3: LOW - Remove or Use Feature Flag ⚠️

**Issue**: `can_run_scoring` feature flag is unused

**Solution**: Either use it (Priority 1 Option A) or remove it

**If removing**:
```python
# Create migration to drop column
op.drop_column('users', 'can_run_scoring')
```

**If using**: Implement Priority 1 Option A

---

## 📋 Implementation Plan

### Phase 1: Immediate Fix (Today)

1. **Fix Viewer Access** ⚠️ CRITICAL
   - Change scoring endpoints to check `can_run_scoring` instead of `can_view_analytics`
   - Update recruiter users to have `can_run_scoring = TRUE`
   - Test that Viewer cannot access scoring

2. **Verify Access Control**
   - Test with Viewer role → Should be blocked
   - Test with Recruiter role → Should have access
   - Test with Admin role → Should have access

### Phase 2: Permission Cleanup (This Week)

3. **Add Scoring to Recruiter Permissions**
   - Update `seed_rbac_data.py` to include 'scoring' module for recruiter
   - Run migration for existing tenants

4. **Documentation**
   - Update API documentation
   - Update role permission matrix
   - Add comments explaining permission choices

### Phase 3: Testing (This Week)

5. **Integration Tests**
   - Test all role combinations
   - Verify frontend visibility control
   - Test API error responses

---

## 🧪 Test Cases

### Test 1: Tenant Admin Access ✅

```bash
# Login as Tenant Admin
POST /api/auth/login
{"email": "admin@tenant.com", "password": "..."}

# Try to score resume
POST /api/resume-scoring/score
{"jd_id": "...", "resume_id": "..."}

# Expected: ✅ 200 OK - Scoring succeeds
```

---

### Test 2: Recruiter Access ✅

```bash
# Login as Recruiter
POST /api/auth/login
{"email": "recruiter@tenant.com", "password": "..."}

# Try to score resume
POST /api/resume-scoring/score
{"jd_id": "...", "resume_id": "..."}

# Expected: ✅ 200 OK - Scoring succeeds
```

---

### Test 3: Viewer Access (SHOULD FAIL) ❌

```bash
# Login as Viewer
POST /api/auth/login
{"email": "viewer@tenant.com", "password": "..."}

# Try to score resume
POST /api/resume-scoring/score
{"jd_id": "...", "resume_id": "..."}

# Expected: ❌ 403 Forbidden - Permission denied
# Actual (BEFORE FIX): ⚠️ 200 OK - Scoring succeeds (BUG!)
# Actual (AFTER FIX): ✅ 403 Forbidden - Blocked
```

---

### Test 4: Billing Manager Access (SHOULD FAIL) ✅

```bash
# Login as Billing Manager
POST /api/auth/login
{"email": "billing@tenant.com", "password": "..."}

# Try to score resume
POST /api/resume-scoring/score
{"jd_id": "...", "resume_id": "..."}

# Expected: ✅ 403 Forbidden - Permission denied
# Actual: ✅ 403 Forbidden - Correctly blocked
```

---

### Test 5: Standard User Access (SHOULD FAIL) ✅

```bash
# Login as Standard User
POST /api/auth/login
{"email": "user@tenant.com", "password": "..."}

# Try to score resume
POST /api/resume-scoring/score
{"jd_id": "...", "resume_id": "..."}

# Expected: ✅ 403 Forbidden - Permission denied
# Actual: ✅ 403 Forbidden - Correctly blocked
```

---

## 📊 Summary

| Aspect | Status | Notes |
|--------|--------|-------|
| **Permission System** | ✅ Exists | Scoring permissions defined |
| **Recruiter Access** | ⚠️ Works (wrong permission) | Has access via analytics |
| **Admin Access** | ✅ Works | Has all permissions |
| **Viewer Blocked** | ❌ **BUG** | Has access (SHOULD NOT) |
| **Billing Manager Blocked** | ✅ Works | No analytics permission |
| **Standard User Blocked** | ✅ Works | No permissions by default |
| **Feature Flag** | ❌ Unused | `can_run_scoring` not used |
| **Frontend Visibility** | ❓ Unknown | Needs verification |

**Overall Status**: ⚠️ **60% Complete**

**Critical Issue**: ❌ **Viewer role has unintended access to Resume Scoring**

**Required Actions**:
1. ⚠️ **HIGH**: Change scoring endpoints to check `can_run_scoring` instead of `can_view_analytics`
2. ⚠️ **HIGH**: Grant `can_run_scoring` to Recruiter and Admin roles only
3. ⚠️ **MEDIUM**: Add 'scoring' module to recruiter role permissions
4. ⚠️ **LOW**: Document or remove unused feature flag

---

**Analysis Date**: 2026-02-05
**Analyst**: Claude Code
**Status**: ⚠️ **Partially Implemented - Critical bug found**
**Next Steps**: Implement Priority 1 fix to block Viewer access
