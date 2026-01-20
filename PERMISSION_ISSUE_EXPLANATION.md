# Permission Issue: "Create" Permission Giving All Permissions

## Problem Description

When creating a user and giving them ONLY "create" permission (not "view"), they end up with ALL permissions enabled instead of just the create permission.

## Root Cause

The issue is in **`app/routers/users.py`** lines 974-1130, where RBAC permissions are mapped to boolean fields.

### Example of the Bug

When you give a user the `users:create` permission:

```python
# Line 1064-1066
elif perm_code == 'users:create':
    request.can_create_users = True
    request.can_manage_users = True  # ⚠️ PROBLEM: This gives ALL user permissions!
```

**What happens:**
1. You grant `users:create` permission only
2. The code sets `can_create_users = True` ✅ (correct)
3. The code ALSO sets `can_manage_users = True` ❌ (incorrect - this is a legacy "super permission")

**The result:**
- The user gets `can_manage_users = True`
- This legacy permission is used by the API to check if a user can do ANY user operations
- So the user can now view, create, update, AND delete users - even though you only gave them "create"!

## Where This Happens

This pattern repeats for EVERY permission type:

### 1. Job Descriptions (JD)
```python
# Line 984-995
if perm_code == 'jd:create':
    request.can_create_jd = True
    request.can_manage_jd = True  # ❌ Gives all JD permissions!
elif perm_code == 'jd:read':
    request.can_view_jd = True
    request.can_manage_jd = True  # ❌ Gives all JD permissions!
elif perm_code == 'jd:update':
    request.can_update_jd = True
    request.can_manage_jd = True  # ❌ Gives all JD permissions!
elif perm_code == 'jd:delete':
    request.can_delete_jd = True
    request.can_manage_jd = True  # ❌ Gives all JD permissions!
```

**Problem:** ANY JD permission sets `can_manage_jd = True`, which is a legacy field that grants ALL JD operations.

### 2. Resumes
```python
# Line 998-1000
elif perm_code == 'resumes:create' or perm_code == 'resumes:upload':
    request.can_create_resumes = True
    request.can_upload_resumes = True  # Legacy - OK
```

**This one is less severe** - it only affects create/upload, not view/update/delete.

### 3. Internal Database
```python
# Line 1010-1024
elif perm_code == 'internal_db:read':
    request.can_view_internal_db = True
    request.can_access_internal_db = True  # ❌ Legacy "access" might grant all operations
elif perm_code == 'internal_db:create':
    request.can_create_internal_db = True
    request.can_access_internal_db = True  # ❌ Same issue
# ... etc
```

**Problem:** ANY internal_db permission sets `can_access_internal_db = True`.

### 4. Settings
```python
# Line 1047-1058
elif perm_code == 'settings:read':
    request.can_view_settings = True
elif perm_code == 'settings:update':
    request.can_update_settings = True
    request.can_manage_settings = True  # ❌ Gives all settings permissions!
```

**Problem:** Granting "update" also grants "manage" (which is a super permission).

### 5. Users
```python
# Line 1061-1078
elif perm_code == 'users:read':
    request.can_view_users = True
    request.can_manage_users = True  # ❌ SEVERE: Read permission gives manage permission!
elif perm_code == 'users:create':
    request.can_create_users = True
    request.can_manage_users = True  # ❌ SEVERE: Create permission gives manage permission!
elif perm_code == 'users:update':
    request.can_update_users = True
    request.can_manage_users = True  # ❌ SEVERE: Update permission gives manage permission!
elif perm_code == 'users:delete':
    request.can_delete_users = True
    request.can_manage_users = True  # ❌ SEVERE: Delete permission gives manage permission!
```

**Problem:** ANY user permission sets `can_manage_users = True`, which grants ALL user operations!

### 6. Roles
```python
# Line 1081-1098
elif perm_code == 'roles:read':
    request.can_view_roles = True
    request.can_manage_roles = True  # ❌ Read permission gives manage permission!
elif perm_code == 'roles:create':
    request.can_create_roles = True
    request.can_manage_roles = True  # ❌ Create permission gives manage permission!
# ... etc
```

**Problem:** ANY role permission sets `can_manage_roles = True`.

## Why This is Wrong

The **legacy "manage" permissions** (`can_manage_jd`, `can_manage_users`, `can_manage_settings`, etc.) are used throughout the codebase as **"super permissions"** that grant ALL operations for that resource type.

By setting these legacy fields to `True` for ANY granular permission, the code is effectively giving users more permissions than intended.

## Example Scenario

**What you wanted:**
- User should only be able to CREATE job descriptions
- User should NOT be able to view, update, or delete job descriptions

**What you selected:**
- Selected only `jd:create` permission

**What actually happened:**
1. User gets `can_create_jd = True` ✅
2. User also gets `can_manage_jd = True` ❌
3. Everywhere in the code that checks `if user.can_manage_jd:` now returns True
4. User can now view, create, update, AND delete job descriptions!

## The Fix

There are two approaches:

### Approach 1: Remove Legacy Permission Auto-Assignment (Recommended)

Remove all the `= True` assignments to legacy "manage" permissions. Only set the specific granular permission that was granted:

```python
# BEFORE (wrong):
elif perm_code == 'jd:create':
    request.can_create_jd = True
    request.can_manage_jd = True  # ❌ Remove this!

# AFTER (correct):
elif perm_code == 'jd:create':
    request.can_create_jd = True  # ✅ Only set what was granted
```

Then update the codebase to check granular permissions instead of legacy "manage" permissions:
```python
# OLD: if user.can_manage_jd:
# NEW: if user.can_view_jd or user.can_create_jd or user.can_update_jd or user.can_delete_jd:
```

### Approach 2: Keep Legacy Permissions, Set Them Correctly

Only set legacy "manage" permissions when the user has ALL the granular permissions:

```python
# After mapping all permissions, check if user has all granular perms
if request.can_view_jd and request.can_create_jd and request.can_update_jd and request.can_delete_jd:
    request.can_manage_jd = True  # Only set if they have ALL permissions
else:
    request.can_manage_jd = False
```

## Impact

This bug affects:
- ❌ Job Descriptions (JD)
- ❌ Resumes (partially)
- ❌ Internal Database
- ❌ Assessments
- ❌ Settings
- ❌ **Users (SEVERE - any permission gives full access)**
- ❌ **Roles (SEVERE - any permission gives full access)**
- ✅ Billing (seems OK - no auto-manage assignment)
- ✅ Invoices (seems OK)
- ✅ Usage (seems OK)

## Recommendation

**Immediate Action Required:**
1. Remove all automatic `can_manage_*` assignments from the permission mapping code
2. Audit the codebase to find where legacy "manage" permissions are used
3. Replace legacy permission checks with granular permission checks
4. Test thoroughly with different role combinations

This is a **security issue** because users are getting more permissions than they should have!
