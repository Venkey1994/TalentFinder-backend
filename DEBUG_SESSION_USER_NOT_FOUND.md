# Debug Session: "User not found" Error

## Session Date
2026-01-22

## Problem Statement

User reported error when trying to save permission changes:
```
{"detail":"User not found"}
URL: http://localhost:8001/api/v1/users/bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
```

## User Information

- **User ID:** `bfb567b3-cc82-42ff-9b15-e2e9968ba0c6`
- **Tenant:** Abihan (talentflow.ai)
- **Database:** `talentflow_trail`
- **Schema:** `tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a`
- **Email:** abihan@talentflow.ai
- **Role:** recruiter
- **Permissions:** 14 permissions in user_permissions table

## Verification Steps Completed

### 1. Verified User Exists in Database

**Script:** `find_user.py`

**Result:** ✅ User found
```
✅ FOUND IN: Abihan
   Database: talentflow_trail
   Schema: tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a
   Email: abihan@talentflow.ai
   Name: Abihan
   Role: recruiter
   Permissions: 14
```

### 2. Verified Table Structure

**Script:** `check_user_table_columns.py`

**Result:** ✅ All columns exist
- Total columns: 74
- Boolean permission columns: 55
- All expected columns present

### 3. Verified Permissions Data

**Query:**
```sql
SELECT COUNT(*) FROM user_permissions WHERE user_id = 'bfb567b3-cc82-42ff-9b15-e2e9968ba0c6';
```

**Result:** ✅ 14 permissions

## Root Cause Analysis

### Hypothesis 1: Tenant Context Mismatch
**Most Likely:** The JWT token contains wrong tenant information (database_name or schema_name), causing the backend to search in the wrong schema.

### Hypothesis 2: Search Path Not Set
The database session's search_path is not being set correctly, defaulting to `public` schema instead of the tenant's schema.

### Hypothesis 3: Cross-Tenant Access Attempt
User is logged in as one tenant but trying to edit a user from a different tenant. This would be expected security behavior.

## Code Flow Analysis

### Update User Endpoint Flow

```
1. PUT /api/v1/users/{user_id}
   ↓
2. update_user() endpoint (line 1447)
   ↓
3. Log tenant context (lines 1466-1470) ← NEW DEBUG LOGGING
   - tenant_id from JWT
   - database_name from JWT
   - schema_name from JWT
   - isolation_type from JWT
   ↓
4. get_tenant_db() dependency
   ↓
5. TenantDatabaseManager.get_tenant_session_with_schema()
   ↓
6. Set search_path (line 2000 in tenant_db.py)
   - SET search_path TO "{schema_name}", public
   ↓
7. FIRST CHECK: get_user_by_id() (line 1474)
   ↓
   a. Log search_path (line 267) ← NEW DEBUG LOGGING
   b. Log user_id being searched (line 270) ← NEW DEBUG LOGGING
   c. Execute SELECT query (line 294)
   d. Log result (line 296) ← NEW DEBUG LOGGING
   ↓
   IF NOT FOUND:
   - Raise HTTPException "User not found" (line 1477)
   - STOP HERE
   ↓
   IF FOUND:
   ↓
8. Continue with permission logic
   ↓
9. Call user_service.update_user() (line 1877)
   ↓
10. SECOND CHECK: get_user_by_id() (line 1097) ← NEW DEBUG LOGGING
    ↓
    IF NOT FOUND:
    - Return None (line 1100)
    - Endpoint raises "User not found" (line 1883)
    ↓
    IF FOUND:
    ↓
11. Execute UPDATE SQL (line 1161)
    ↓
12. Commit transaction (line 1162)
    ↓
13. Return updated user
```

### Two Possible Failure Points

1. **First Check (Line 1474)**
   - `existing_user = await user_service.get_user_by_id(user_id=user_id)`
   - If None → raises error at line 1477
   - Most likely failure point

2. **Second Check (Line 1097)**
   - Inside `update_user()` service method
   - If None → returns None, then endpoint raises error at line 1883
   - Less likely (same search_path as first check)

## Debug Logging Added

### File 1: `app/routers/users.py`

**Lines 1465-1470:**
```python
# DEBUG: Log tenant context for debugging "User not found" issue
print(f"[UPDATE USER] Attempting to update user_id: {user_id}")
print(f"[UPDATE USER] Tenant context - tenant_id: {current_user.tenant_id}")
print(f"[UPDATE USER] Tenant context - database_name: {current_user.database_name}")
print(f"[UPDATE USER] Tenant context - schema_name: {current_user.schema_name}")
print(f"[UPDATE USER] Tenant context - isolation_type: {current_user.isolation_type}")
```

**Purpose:** Shows what tenant information is in the JWT token

### File 2: `app/services/tenant_user.py`

**Lines 266-270 (in get_user_by_id):**
```python
# DEBUG: Check what search_path is actually being used
check_path_result = await self.db.execute(text("SHOW search_path"))
current_search_path = check_path_result.scalar()
print(f"[GET_USER_BY_ID] Current search_path: {current_search_path}")
print(f"[GET_USER_BY_ID] Looking for user_id: {user_id}")
```

**Purpose:** Shows what schema the database is actually searching in

**Line 296 (in get_user_by_id):**
```python
print(f"[GET_USER_BY_ID] Query returned: {'User found' if row else 'User NOT found'}")
```

**Purpose:** Shows if the query found the user or not

**Lines 301-304 (in get_user_by_id):**
```python
except Exception as e:
    print(f"[ERROR] get_user_by_id failed for {user_id}: {e}")
    import traceback
    traceback.print_exc()
    return None
```

**Purpose:** Catches and logs any SQL errors

**Lines 1096, 1099, 1101 (in update_user):**
```python
print(f"[UPDATE_USER_SERVICE] Starting update for user_id: {user_id}")
existing = await self.get_user_by_id(user_id)
if not existing:
    print(f"[UPDATE_USER_SERVICE] User {user_id} not found in second check")
    return None
print(f"[UPDATE_USER_SERVICE] User {user_id} found, proceeding with update")
```

**Purpose:** Shows progress through the update service method

## Expected Log Output (Success Case)

```bash
[UPDATE USER] Attempting to update user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
[UPDATE USER] Tenant context - tenant_id: 0239aaaa-69c2-44e4-8e8d-19f2480fda7a
[UPDATE USER] Tenant context - database_name: talentflow_trail
[UPDATE USER] Tenant context - schema_name: tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a
[UPDATE USER] Tenant context - isolation_type: SCHEMA

[SCHEMA] search_path set to: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public

[GET_USER_BY_ID] Current search_path: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public
[GET_USER_BY_ID] Looking for user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
[GET_USER_BY_ID] Query returned: User found

[UPDATE_USER_SERVICE] Starting update for user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6

[GET_USER_BY_ID] Current search_path: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public
[GET_USER_BY_ID] Looking for user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
[GET_USER_BY_ID] Query returned: User found

[UPDATE_USER_SERVICE] User bfb567b3-cc82-42ff-9b15-e2e9968ba0c6 found, proceeding with update

✅ UPDATE SUCCESS
```

## Failure Scenarios

### Scenario 1: Wrong Schema in JWT Token

```bash
[UPDATE USER] Tenant context - schema_name: tenant_DIFFERENT_SCHEMA
[SCHEMA] search_path set to: "tenant_DIFFERENT_SCHEMA", public
[GET_USER_BY_ID] Current search_path: "tenant_DIFFERENT_SCHEMA", public
[GET_USER_BY_ID] Query returned: User NOT found
❌ HTTPException: User not found
```

**Diagnosis:** JWT token has wrong tenant information
**Solution:** User needs to re-login

### Scenario 2: Search Path Not Set

```bash
[UPDATE USER] Tenant context - schema_name: tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a
[GET_USER_BY_ID] Current search_path: "$user", public
[GET_USER_BY_ID] Query returned: User NOT found
❌ HTTPException: User not found
```

**Diagnosis:** Search path not being set correctly
**Solution:** Bug in TenantDatabaseManager.get_tenant_session_with_schema

### Scenario 3: SQL Error

```bash
[UPDATE USER] Tenant context - schema_name: tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a
[SCHEMA] search_path set to: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public
[GET_USER_BY_ID] Current search_path: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public
[ERROR] get_user_by_id failed for bfb567b3-cc82-42ff-9b15-e2e9968ba0c6: <error details>
<full stack trace>
❌ Returns None → HTTPException: User not found
```

**Diagnosis:** SQL execution error (missing column, syntax error, etc.)
**Solution:** Fix the SQL query or table structure

## Next Steps

### For User

1. **Try saving again** with the backend server running
2. **Copy all console logs** from the backend terminal
3. **Share the logs** - they will show exactly what's happening

### For Developer

Once we see the logs, we can:

1. **Verify tenant context** - Is schema_name correct?
2. **Verify search_path** - Is it being set correctly?
3. **Identify failure point** - First check or second check?
4. **Fix root cause** - Based on diagnosis

## Related Files

### Modified Files
1. `app/routers/users.py` - Added tenant context logging
2. `app/services/tenant_user.py` - Added search_path and query result logging

### Debug Scripts Created
1. `find_user.py` - Locate user across all tenants
2. `check_user_table_columns.py` - Verify table structure
3. `USER_NOT_FOUND_DEBUG_GUIDE.md` - Complete debug guide

### Documentation
1. `DEBUG_SESSION_USER_NOT_FOUND.md` - This file
2. `USER_NOT_FOUND_DEBUG_GUIDE.md` - User-facing guide

## Summary

✅ **User exists** - Verified in database
✅ **Table structure correct** - All columns present
✅ **Permissions populated** - 14 permissions in user_permissions table
✅ **Debug logging added** - Comprehensive tracing at all levels
🔄 **Awaiting logs** - Need to see actual execution to diagnose

**Most Likely Issue:** JWT token contains wrong tenant context (different schema_name than where user actually exists)

**Next Action:** Run the update operation and examine the logs to confirm diagnosis.
