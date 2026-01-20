# RBAC Permission Checking Fix

## Problem Summary

When users select "Can create roles" or "Can create users" permissions in the UI, **it doesn't affect the users/roles API** - the permissions seem to have no effect.

**However**, other permissions like "Can create JD", "Can upload resumes", etc. work fine.

## Root Cause Analysis

There's a **mismatch** between:

1. **What RBAC seeds** (the actual permission codes in database):
   - `users:create`, `users:read`, `users:update`, `users:delete`
   - `roles:create`, `roles:read`, `roles:update`, `roles:delete`

2. **What the API endpoints check for** (legacy boolean fields):
   - Users API: checks for `can_manage_users` boolean
   - Roles API: checks for `can_manage_users` boolean OR no check at all

### Evidence

**RBAC Seeding** (in `migrations.py` lines 1351-1359):
```sql
-- Users
('users:create', 'Create Users', 'Invite and create new users', 'users', 'create', TRUE),
('users:read', 'View Users', 'View user list and details', 'users', 'read', TRUE),
('users:update', 'Update Users', 'Edit user information', 'users', 'update', TRUE),
('users:delete', 'Delete Users', 'Remove users from system', 'users', 'delete', TRUE),
-- Roles
('roles:create', 'Create Roles', 'Create custom roles', 'roles', 'create', TRUE),
('roles:read', 'View Roles', 'View role list and permissions', 'roles', 'read', TRUE),
('roles:update', 'Update Roles', 'Modify role permissions', 'roles', 'update', TRUE),
('roles:delete', 'Delete Roles', 'Delete custom roles', 'roles', 'delete', TRUE)
```

**Users API** (in `users.py` line 833):
```python
@router.post("", response_model=UserResponse)
async def create_user(
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),  # ❌ WRONG
    ...
```

**Roles API** (in `rbac.py` line 61):
```python
@router.get("/roles", response_model=RoleListResponse)
async def list_roles(
    current_user: CurrentUser = Depends(get_current_user),  # ❌ NO PERMISSION CHECK
    ...
```

### Why Other Permissions Work

Other endpoints (JD, resumes, etc.) use the **legacy permission system correctly**:

```python
# JD endpoints check can_create_jd, can_manage_jd
# Resume endpoints check can_upload_resumes, can_view_resumes
# These boolean fields ARE being set from role permissions
```

But `users:create` and `roles:create` permissions **don't map to any boolean field** that gets checked!

---

## The Solution

You have **TWO options**:

### Option 1: Use RBAC Permission Checking (Recommended)

Update endpoints to use `require_rbac_permission()` which checks the RBAC `role_permissions` table directly.

**Advantages**:
- Uses the new RBAC system properly
- Granular permissions (`users:create` vs `users:read` vs `users:update`)
- No need to maintain legacy boolean fields
- Changes take effect immediately when roles are updated

**File**: `app/routers/users.py`

**Change**:
```python
# BEFORE
from app.dependencies import get_current_user, require_permission

@router.post("", response_model=UserResponse)
async def create_user(
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    ...
```

```python
# AFTER
from app.dependencies import get_current_user, require_rbac_permission

@router.post("", response_model=UserResponse)
async def create_user(
    current_user: CurrentUser = Depends(require_rbac_permission("users:create")),
    ...

@router.get("", response_model=List[UserResponse])
async def list_users(
    current_user: CurrentUser = Depends(require_rbac_permission("users:read")),
    ...

@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    current_user: CurrentUser = Depends(require_rbac_permission("users:update")),
    ...

@router.delete("/{user_id}")
async def delete_user(
    current_user: CurrentUser = Depends(require_rbac_permission("users:delete")),
    ...
```

**File**: `app/routers/rbac.py`

```python
# BEFORE
@router.get("/roles")
async def list_roles(
    current_user: CurrentUser = Depends(get_current_user),
    ...

@router.post("/roles")
async def create_role(
    current_user: CurrentUser = Depends(get_current_user),
    ...
```

```python
# AFTER
from app.dependencies import require_rbac_permission

@router.get("/roles")
async def list_roles(
    current_user: CurrentUser = Depends(require_rbac_permission("roles:read")),
    ...

@router.post("/roles")
async def create_role(
    current_user: CurrentUser = Depends(require_rbac_permission("roles:create")),
    ...

@router.put("/roles/{role_id}")
async def update_role(
    current_user: CurrentUser = Depends(require_rbac_permission("roles:update")),
    ...

@router.delete("/roles/{role_id}")
async def delete_role(
    current_user: CurrentUser = Depends(require_rbac_permission("roles:delete")),
    ...
```

### Option 2: Populate Boolean Fields from RBAC (Backward Compatible)

Update `get_current_user()` to populate legacy boolean fields from RBAC role permissions.

**Advantages**:
- Backward compatible with existing code
- No need to change endpoints
- Uses RBAC under the hood

**File**: `app/dependencies.py`

**Add after line 458** (inside `get_current_user()`, after getting user permissions from JSON):

```python
# Get permissions from JSON merged with defaults
default_perms = tenant_user.get_default_permissions()
user_perms = tenant_user.permissions or {}
perms = {**default_perms, **user_perms}  # User perms override defaults

# NEW: Populate permissions from RBAC role permissions
try:
    from app.services.rbac import RBACService

    # Check if user has RBAC roles assigned
    user_role_perms = await RBACService.get_user_permissions(tenant_db, tenant_user.id)

    if user_role_perms:
        # Map RBAC permissions to legacy boolean fields
        rbac_to_legacy = {
            "users:create": "can_manage_users",
            "users:read": "can_manage_users",
            "users:update": "can_manage_users",
            "users:delete": "can_manage_users",
            "roles:create": "can_manage_users",  # Same field for roles
            "roles:read": "can_manage_users",
            "roles:update": "can_manage_users",
            "roles:delete": "can_manage_users",
            "jd:create": "can_create_jd",
            "jd:update": "can_manage_jd",
            "resumes:create": "can_upload_resumes",
            "resumes:read": "can_view_resumes",
            "assessments:create": "can_create_assessments",
            "analytics:read": "can_view_analytics",
            "settings:update": "can_manage_settings",
            "internal_db:read": "can_access_internal_db",
        }

        # Populate boolean fields from RBAC permissions
        for perm_code in user_role_perms:
            legacy_field = rbac_to_legacy.get(perm_code)
            if legacy_field:
                perms[legacy_field] = True

    print(f"[AUTH] User {tenant_user.email} RBAC permissions: {user_role_perms}")
except Exception as e:
    print(f"[AUTH] Error loading RBAC permissions: {e}")
    # Fall back to JSON permissions
```

---

## Recommended Approach

**I recommend Option 1** (use `require_rbac_permission()`) because:

1. **Granular control**: Different permissions for create/read/update/delete
2. **Cleaner code**: Direct mapping to RBAC permissions
3. **Future-proof**: New permission types don't need boolean fields
4. **Immediate effect**: Permission changes apply instantly without re-login

## Implementation Steps

### Step 1: Update Users Router

```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
```

Edit `app/routers/users.py`:

1. Change import:
   ```python
   # Line 18: Change
   from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser

   # To:
   from app.dependencies import get_current_user, require_permission, require_rbac_permission, get_tenant_db, CurrentUser
   ```

2. Update each endpoint:
   - `POST /users` (create): `require_rbac_permission("users:create")`
   - `GET /users` (list): `require_rbac_permission("users:read")`
   - `GET /users/{id}` (get): `require_rbac_permission("users:read")`
   - `PUT /users/{id}` (update): `require_rbac_permission("users:update")`
   - `DELETE /users/{id}` (delete): `require_rbac_permission("users:delete")`

### Step 2: Update Roles Router

Edit `app/routers/rbac.py`:

1. Add import:
   ```python
   from app.dependencies import require_rbac_permission
   ```

2. Update endpoints:
   - `GET /roles` (list): `require_rbac_permission("roles:read")`
   - `GET /roles/{id}` (get): `require_rbac_permission("roles:read")`
   - `POST /roles` (create): `require_rbac_permission("roles:create")`
   - `PUT /roles/{id}` (update): `require_rbac_permission("roles:update")`
   - `DELETE /roles/{id}` (delete): `require_rbac_permission("roles:delete")`

### Step 3: Restart Backend

```bash
sudo systemctl restart talentflow-backend
```

### Step 4: Test

1. **Create a test user** with only `users:read` permission (not `users:create`)
2. **Try to list users** - should work ✅
3. **Try to create user** - should fail with 403 ❌
4. **Assign `users:create` permission** to their role
5. **Try to create user again** - should work ✅

---

## Verification

### Check Current Permissions

```sql
-- Connect to tenant database
psql -U postgres -d talentflow_trail

-- Set schema
SET search_path TO tenant_SUBDOMAIN, public;

-- Check what permissions a role has
SELECT
    r.code as role,
    r.name as role_name,
    p.code as permission_code,
    p.name as permission_name,
    p.module
FROM roles r
JOIN role_permissions rp ON r.id = rp.role_id
JOIN permissions p ON rp.permission_id = p.id
WHERE r.code = 'recruiter'  -- Or 'admin', 'billing_manager', 'viewer'
ORDER BY p.module, p.code;
```

### Test Permission Checking

```python
# In Python shell or test script
from app.services.rbac import RBACService

# Check if user has permission
has_perm = await RBACService.check_user_permission(
    db_session,
    user_id="USER_UUID",
    permission_code="users:create"
)
print(f"Has users:create: {has_perm}")

# Get all user permissions
perms = await RBACService.get_user_permissions(
    db_session,
    user_id="USER_UUID"
)
print(f"All permissions: {perms}")
```

---

## Quick Fix Script

I can create a script to automatically update all the endpoints. Want me to do that?

The script would:
1. Find all `require_permission("can_manage_users")` in users.py
2. Replace with appropriate `require_rbac_permission("users:*")` based on HTTP method
3. Update rbac.py endpoints to add permission checks
4. Create a backup before making changes

---

## Summary

**Problem**: Users/Roles API checks for `can_manage_users` boolean, but RBAC seeds `users:create`, `users:read`, `roles:create`, `roles:read` permissions.

**Solution**: Update endpoints to use `require_rbac_permission()` which checks the actual RBAC `role_permissions` table.

**Result**: When you assign `users:create` or `roles:create` to a role, the permission will work immediately!

Do you want me to create the automated fix script?
