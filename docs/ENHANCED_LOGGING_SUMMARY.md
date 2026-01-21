# Enhanced RBAC Seeding - Logging & Debugging

## What We Did

### 1. Added Comprehensive Logging to RBAC Seeding

**File**: `app/routers/migrations.py` (Lines 2700-2791)

**Before**:
- Silent failures
- No visibility into what was being seeded
- Errors caught but not logged

**After**:
- ✓ Every step prints to console
- ✓ Success: `[RBAC] ✓ Permissions seeded successfully`
- ✓ Errors: `[RBAC] ✗ Error seeding permissions: <details>`
- ✓ Full traceback on errors
- ✓ Detailed component results logged

### 2. Enhanced Provisioning Logging

**File**: `app/services/provisioning.py` (Lines 553-567)

**Added**:
- Print each RBAC component status
- Print each master data component status
- Show errors prominently with ❌
- Success messages with ✅

### 3. Created Test Endpoint

**New Endpoint**: `POST /api/v1/migrations/test-rbac-seeding`

**Usage**:
```bash
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_testcorp&schema_name=testcorp"
```

**Returns**:
```json
{
  "success": true,
  "database_name": "tenant_testcorp",
  "schema_name": "testcorp",
  "total_components": 6,
  "errors_count": 0,
  "results": [
    {"name": "rbac_permissions_seed", "status": "created", "message": "24 default permissions seeded"},
    {"name": "rbac_roles_seed", "status": "created", "message": "4 default roles seeded"},
    ...
  ]
}
```

### 4. Created Verification Tools

- **SQL Script**: `verify_rbac.sql` - Complete database verification
- **Debug Guide**: `docs/RBAC_SEEDING_DEBUG_GUIDE.md` - Step-by-step debugging
- **Test Script**: `test_rbac_seeding.py` - Python test runner

---

## What to Look For in Logs

### Successful Provisioning

```
[PROVISIONING] Running comprehensive migrations for tenant_testcorp.testcorp...
[PROVISIONING] Created 35 tables/indexes

[PROVISIONING] Starting RBAC seeding...
[RBAC] Seeding permissions...
[RBAC] ✓ Permissions seeded successfully
[RBAC] Seeding role 1/4...
[RBAC] ✓ Role 1 seeded
[RBAC] Seeding role 2/4...
[RBAC] ✓ Role 2 seeded
[RBAC] Seeding role 3/4...
[RBAC] ✓ Role 3 seeded
[RBAC] Seeding role 4/4...
[RBAC] ✓ Role 4 seeded
[RBAC] Assigning permissions to role 1...
[RBAC] ✓ Permissions assigned to role 1
[RBAC] Assigning permissions to role 2...
[RBAC] ✓ Permissions assigned to role 2
[RBAC] Assigning permissions to role 3...
[RBAC] ✓ Permissions assigned to role 3
[RBAC] Assigning permissions to role 4...
[RBAC] ✓ Permissions assigned to role 4

[PROVISIONING] RBAC results: 6 components
[PROVISIONING]   [1] rbac_permissions_seed: created - 24 default permissions seeded
[PROVISIONING]   [2] rbac_roles_seed: created - 4 default roles seeded (Admin, Recruiter, Billing Manager, Viewer)
[PROVISIONING]   [3] rbac_fix_system_roles: updated - Made recruiter and viewer roles editable
[PROVISIONING]   [4] rbac_role_permissions_seed: created - Role permissions assigned

[PROVISIONING] Starting master data seeding...
[PROVISIONING] Master data results: 3 components
[PROVISIONING]   [1] master_experience_levels: created - 6 experience levels seeded
[PROVISIONING]   [2] master_education_levels: created - 7 education levels seeded
[PROVISIONING]   [3] master_industry_types: created - 16 industry types seeded

[PROVISIONING] ✅ Migrations completed successfully
```

### Failed Provisioning (Example)

```
[PROVISIONING] Starting RBAC seeding...
[RBAC] Seeding permissions...
[RBAC] ✗ Error seeding permissions: relation "permissions" does not exist
Traceback (most recent call last):
  File "/app/routers/migrations.py", line 2703, in seed_rbac_data
    await conn.execute(text(RBAC_SEED_PERMISSIONS))
  ...
asyncpg.exceptions.UndefinedTableError: relation "permissions" does not exist

[PROVISIONING] ❌ Migration completed with 1 errors
[PROVISIONING]   ERROR: rbac_permissions_seed - relation "permissions" does not exist
```

**This tells you**: The `permissions` table wasn't created. Check the `run_migrations()` step.

---

## How to Test

### Test 1: Create New Tenant

```bash
curl -X POST http://localhost:8000/api/v1/auth/signup \
  -H "Content-Type: application/json" \
  -d '{
    "subdomain": "testcorp",
    "admin_email": "admin@testcorp.com",
    "admin_password": "SecurePass123!",
    "admin_name": "Test Admin",
    "company_name": "Test Corp"
  }'
```

**Watch backend console** for the logs shown above.

### Test 2: Verify with Test Endpoint

```bash
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_testcorp&schema_name=testcorp"
```

**Expected response**:
```json
{
  "success": true,
  "total_components": 6,
  "errors_count": 0,
  "results": [...]
}
```

### Test 3: Verify Database Directly

```bash
# Connect to tenant database
psql -U your_user -d tenant_testcorp

# Set search path
SET search_path TO testcorp, public;

# Run verification script
\i verify_rbac.sql
```

**Expected output**:
```
Table Counts
================================================
 table_name       | row_count | status
------------------+-----------+---------
 Permissions      |        24 | ✓ OK
 Roles            |         4 | ✓ OK
 Role Permissions |        43 | ✓ OK
 Users            |         1 | ✓ OK
 User Roles       |         1 | ✓ OK

Roles Detail
================================================
 code            | name            | is_system | is_default | priority | parent_role
-----------------+-----------------+-----------+------------+----------+-------------
 admin           | Admin           | t         | f          |      100 | recruiter
 recruiter       | Recruiter       | f         | t          |       50 | viewer
 billing_manager | Billing Manager | t         | f          |       40 | None
 viewer          | Viewer          | f         | f          |       10 | None
```

### Test 4: Login as Admin

```bash
# Login
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "email": "admin@testcorp.com",
    "password": "SecurePass123!"
  }'

# Get user info
curl -X GET http://localhost:8000/api/v1/auth/me \
  -H "Authorization: Bearer <token_from_login>"

# List roles
curl -X GET http://localhost:8000/api/v1/roles \
  -H "Authorization: Bearer <token_from_login>"
```

**Expected**:
- `/auth/me` shows admin role and all permissions
- `/roles` returns 4 roles

---

## Common Error Patterns

### Error: "relation 'permissions' does not exist"

**Means**: Tables weren't created before seeding

**Check**:
1. `run_migrations()` step completed successfully
2. Tables actually exist in database
3. Search path set correctly

**Fix**: Ensure `apply_migrations()` calls `run_migrations()` BEFORE `seed_rbac_data()`

### Error: "null value in column 'parent_role_id'"

**Means**: Trying to create child role before parent exists

**Check**:
1. Roles being seeded in correct order (viewer → recruiter → admin)
2. Parent role IDs being selected correctly

**Fix**: Roles must be seeded sequentially, not in parallel

### Error: No error but 0 roles in API response

**Means**: Data in wrong schema OR API querying wrong schema

**Check**:
1. Which schema has the data: `SELECT schemaname FROM pg_tables WHERE tablename = 'roles'`
2. API middleware setting correct search_path
3. JWT token contains correct tenant info

**Fix**:
1. Verify search_path set in seeding: `SET search_path TO "{schema_name}", public`
2. Verify API middleware sets search_path per request

### Error: ON CONFLICT DO NOTHING skipping everything

**Means**: Trying to seed data that already exists OR wrong schema

**Check**:
1. Is this a re-run on same tenant?
2. Is search_path pointing to correct schema?
3. Are multiple tenants sharing same schema?

**Fix**:
1. ON CONFLICT is intentional for idempotency
2. If re-seeding same tenant, data will be skipped (this is OK)
3. If new tenant getting skipped, search_path is wrong

---

## Debugging Checklist

When RBAC seeding fails:

- [ ] Check backend logs for `[RBAC] ✗ Error` messages
- [ ] Note the exact error message and table name
- [ ] Verify tables exist: `\dt` in psql
- [ ] Check search_path is correct
- [ ] Run test endpoint for detailed results
- [ ] Run verify_rbac.sql to see what's missing
- [ ] Check if it's a schema isolation issue
- [ ] Look for transaction/commit issues

---

## Files Created

1. **Enhanced Logging**:
   - `app/routers/migrations.py` - RBAC seeding with detailed logs
   - `app/services/provisioning.py` - Provisioning with component status logging

2. **Testing Tools**:
   - `app/routers/migrations.py` - Test endpoint at end of file
   - `test_rbac_seeding.py` - Python test script
   - `verify_rbac.sql` - SQL verification script

3. **Documentation**:
   - `docs/RBAC_SEEDING_DEBUG_GUIDE.md` - Complete debugging guide
   - `docs/ENHANCED_LOGGING_SUMMARY.md` - This file

---

## Next Steps

1. **Start your backend server** (if not running)
2. **Create a new test tenant** with curl or API
3. **Watch the logs** - you'll now see every step
4. **If errors occur**, note the exact error message
5. **Run verify_rbac.sql** to see what was/wasn't created
6. **Use test endpoint** to re-run seeding with detailed output
7. **Share logs** if you need help (now they're much more detailed!)

The enhanced logging will show you **exactly** where and why the seeding fails!

---

## Summary

**Before**:
- ❌ Silent failures
- ❌ No visibility into seeding process
- ❌ Hard to debug
- ❌ Unclear why roles weren't seeded

**After**:
- ✅ Detailed logging at every step
- ✅ Clear success/error messages
- ✅ Full tracebacks on errors
- ✅ Test endpoint for manual debugging
- ✅ SQL verification script
- ✅ Comprehensive debug guide

**You can now see exactly what's happening during RBAC seeding!**
