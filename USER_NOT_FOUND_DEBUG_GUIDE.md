# User Not Found Error - Debug Guide

## Problem

When trying to save permission changes for user `bfb567b3-cc82-42ff-9b15-e2e9968ba0c6`, the backend returns:

```
{"detail":"User not found"}
```

## Investigation

### What We Know

From the `find_user.py` script:
- ✅ User EXISTS in the database
- ✅ Database: `talentflow_trail`
- ✅ Schema: `tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a`
- ✅ User has 14 permissions in `user_permissions` table
- ✅ User details:
  ```
  Email: abihan@talentflow.ai
  Name: Abihan
  Role: recruiter
  ```

### Possible Root Causes

1. **Tenant Context Mismatch**
   - JWT token has wrong `tenant_id`, `database_name`, or `schema_name`
   - The logged-in user's token points to a different tenant

2. **Search Path Not Set Correctly**
   - The database session isn't using the correct schema
   - Search path is set to wrong schema or `public` schema

3. **Cross-Tenant Access Attempt**
   - User is logged in as one tenant but trying to edit another tenant's user
   - Security isolation is working correctly (this would be expected behavior)

## Debug Logging Added

### 1. Update User Endpoint Logging

**File:** `app/routers/users.py` (Lines 1466-1470)

When the update endpoint is called, it now logs:

```python
print(f"[UPDATE USER] Attempting to update user_id: {user_id}")
print(f"[UPDATE USER] Tenant context - tenant_id: {current_user.tenant_id}")
print(f"[UPDATE USER] Tenant context - database_name: {current_user.database_name}")
print(f"[UPDATE USER] Tenant context - schema_name: {current_user.schema_name}")
print(f"[UPDATE USER] Tenant context - isolation_type: {current_user.isolation_type}")
```

**What to look for:**
- Does `schema_name` match `tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a`?
- Does `database_name` match `talentflow_trail`?

### 2. Get User By ID Logging

**File:** `app/services/tenant_user.py` (Lines 267-270, 296)

When looking up the user, it now logs:

```python
print(f"[GET_USER_BY_ID] Current search_path: {current_search_path}")
print(f"[GET_USER_BY_ID] Looking for user_id: {user_id}")
print(f"[GET_USER_BY_ID] Query returned: {'User found' if row else 'User NOT found'}")
```

**What to look for:**
- Does `search_path` include `tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a`?
- Or is it showing `public` or a different schema?

### 3. Error Logging (if exception occurs)

**File:** `app/services/tenant_user.py` (Lines 301-304)

If an exception occurs:

```python
print(f"[ERROR] get_user_by_id failed for {user_id}: {e}")
import traceback
traceback.print_exc()
```

**What to look for:**
- Full stack trace showing the actual error

## How to Test

### Step 1: Reproduce the Error

1. Login as the user who owns this user (Abihan tenant admin)
2. Go to User Management
3. Click Edit on user `bfb567b3-cc82-42ff-9b15-e2e9968ba0c6`
4. Select some permissions
5. Click "Save Changes"

### Step 2: Check Backend Console Logs

Look for these log entries in order:

```bash
# STEP 1: When update endpoint is called
[UPDATE USER] Attempting to update user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
[UPDATE USER] Tenant context - tenant_id: <tenant_id>
[UPDATE USER] Tenant context - database_name: <database_name>
[UPDATE USER] Tenant context - schema_name: <schema_name>
[UPDATE USER] Tenant context - isolation_type: SCHEMA

# STEP 2: Database session sets search_path
[SCHEMA] search_path set to: "<schema_name>", public

# STEP 3: First get_user_by_id call (endpoint level check)
[GET_USER_BY_ID] Current search_path: <search_path>
[GET_USER_BY_ID] Looking for user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
[GET_USER_BY_ID] Query returned: User NOT found  # OR "User found"

# IF USER NOT FOUND AT STEP 3:
# - Error raised immediately at endpoint level (line 1477)
# - Process stops here

# IF USER FOUND AT STEP 3:
# STEP 4: Continue with update logic
[UPDATE_USER_SERVICE] Starting update for user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6

# STEP 5: Second get_user_by_id call (service level check)
[GET_USER_BY_ID] Current search_path: <search_path>
[GET_USER_BY_ID] Looking for user_id: bfb567b3-cc82-42ff-9b15-e2e9968ba0c6
[GET_USER_BY_ID] Query returned: User NOT found  # OR "User found"

# IF USER NOT FOUND AT STEP 5:
[UPDATE_USER_SERVICE] User bfb567b3-cc82-42ff-9b15-e2e9968ba0c6 not found in second check
# - Returns None, then endpoint raises error at line 1883

# IF USER FOUND AT STEP 5:
[UPDATE_USER_SERVICE] User bfb567b3-cc82-42ff-9b15-e2e9968ba0c6 found, proceeding with update
# - Update SQL executed
# - Success!

# If exception occurs at any point:
[ERROR] get_user_by_id failed for bfb567b3-cc82-42ff-9b15-e2e9968ba0c6: <error details>
<full stack trace>
```

## Expected vs Actual

### Expected (Correct) Output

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
```

### Scenario 1: Wrong Schema

```bash
[UPDATE USER] Tenant context - schema_name: tenant_DIFFERENT_SCHEMA
[GET_USER_BY_ID] Current search_path: "tenant_DIFFERENT_SCHEMA", public
[GET_USER_BY_ID] Query returned: User NOT found
```

**Solution:** JWT token has wrong tenant information. Need to re-login.

### Scenario 2: Public Schema Fallback

```bash
[GET_USER_BY_ID] Current search_path: "$user", public
[GET_USER_BY_ID] Query returned: User NOT found
```

**Solution:** Search path not being set correctly. Check `TenantDatabaseManager.get_tenant_session_with_schema`.

### Scenario 3: Cross-Tenant Access

```bash
[UPDATE USER] Tenant context - tenant_id: DIFFERENT_TENANT_ID
[UPDATE USER] Tenant context - schema_name: tenant_DIFFERENT_SCHEMA
```

**Solution:** User is logged in as wrong tenant. This is expected security behavior.

## Quick Verification Script

You can also verify the tenant context by running:

```bash
python3 - <<EOF
import jwt
import os
from dotenv import load_dotenv

load_dotenv()

# Paste your JWT token here (from browser localStorage or API response)
token = "YOUR_JWT_TOKEN_HERE"

secret = os.getenv("SECRET_KEY")
decoded = jwt.decode(token, secret, algorithms=["HS256"])

print("JWT Token Contents:")
print(f"  sub (user_id): {decoded.get('sub')}")
print(f"  tenant_id: {decoded.get('tenant_id')}")
print(f"  database_name: {decoded.get('database_name')}")
print(f"  schema_name: {decoded.get('schema_name')}")
print(f"  isolation_type: {decoded.get('isolation_type')}")
print(f"  role: {decoded.get('role')}")
EOF
```

## What to Do Next

### If Schema Mismatch Found

If the logs show:
```
schema_name: tenant_WRONG_SCHEMA
```

**Solution:**
1. The logged-in user is from a different tenant
2. You need to login as the Abihan tenant admin
3. Check which tenant you're logged in as:
   - Look at browser console: `localStorage.getItem('token')`
   - Decode the JWT to see tenant_id

### If Search Path Wrong

If the logs show:
```
Current search_path: public
```

**Solution:**
1. Bug in `TenantDatabaseManager.get_tenant_session_with_schema`
2. The schema isolation is not working
3. Need to check `app/tenant_db.py` line 2000

### If User Actually Doesn't Exist

If the logs show:
```
Current search_path: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public
Query returned: User NOT found
```

**Solution:**
1. Run `find_user.py` again to verify user still exists
2. Check if user was deleted
3. Check if there's a database replication lag

## Success Criteria

✅ **Logs should show:**
```bash
[UPDATE USER] Tenant context - schema_name: tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a
[GET_USER_BY_ID] Current search_path: "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public
[GET_USER_BY_ID] Query returned: User found
```

✅ **Then the update should succeed!**

---

## Files Modified for Debug Logging

1. **`app/routers/users.py`** (Lines 1466-1470)
   - Added tenant context logging

2. **`app/services/tenant_user.py`** (Lines 267-270, 296)
   - Added search_path verification
   - Added query result logging

3. **`app/services/tenant_user.py`** (Lines 301-304)
   - Error logging with full traceback (added in previous session)

---

**Next Step:** Try saving permission changes again and paste the backend console logs here.

The logs will reveal exactly why the user isn't being found!
