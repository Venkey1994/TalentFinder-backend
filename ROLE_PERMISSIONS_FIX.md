# Role Permissions Fix - Complete Guide

## Date: 2026-01-19

## What Was Fixed

### Problem 1: Missing `can_manage_roles` Field
**Issue**: When selecting "Users" and "Roles" permissions in the UI, only `can_manage_users` appeared in the API response. Role permissions were being stored in RBAC but not reflected in the legacy boolean system.

**Solution**: Added `can_manage_roles` field to:
1. User model (`app/models/user.py`)
2. API responses (`app/routers/users.py`)
3. Permission mapping logic
4. Table creation SQL (`app/routers/migrations.py`)

### Problem 2: Permission Reset Bug
**Issue**: When editing users with specific permissions (like billing_manager with Users+Roles permissions), ALL permissions were reset to False first, losing role-based defaults.

**Solution**: Modified permission initialization to preserve role-based defaults before applying custom permissions.

---

## Permanent Fix for All Tenants

### For FUTURE Tenants
✅ **Automatically Fixed** - All new tenants created after this update will have the `can_manage_roles` column.

Location: `/app/routers/migrations.py` - line 94

### For EXISTING Tenants
⚠️ **Migration Required** - Run the migration script to add the column to existing tenant databases.

---

## Migration Instructions

### Option 1: Automatic Migration (All Tenants)

Run the Python migration script to update all existing tenants:

```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
python migrate_roles_permission.py
```

This will:
- Add `can_manage_roles` column to all tenant databases
- Set `can_manage_roles = TRUE` for all tenant admins
- Show progress for each tenant
- Display a summary report

### Option 2: Manual SQL (Single Tenant)

If you want to migrate a specific tenant:

```sql
-- Connect to the tenant database
\c tenant_xyz

-- Add the column
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_manage_roles BOOLEAN DEFAULT FALSE;

-- Update tenant admins
UPDATE users
SET can_manage_roles = TRUE
WHERE role = 'tenant_admin' AND is_active = TRUE;
```

---

## Important Limitation: Granular Permissions

### The Problem

You asked: **"If I select 'View Users' only (not Create/Edit/Delete), will it work?"**

**Answer**: The legacy boolean system has a limitation:

- Selecting **ANY** "Users" permission → `can_manage_users = TRUE`
- Selecting **ANY** "Roles" permission → `can_manage_roles = TRUE`

This means:
- ✅ RBAC system stores granular permissions (`users:read`, `users:create`, `users:update`, `users:delete`)
- ❌ Legacy booleans are **ALL-OR-NOTHING** (`can_manage_users` = all user operations)

### Why This Happens

The User model has only:
```python
can_manage_users = True/False  # Cannot distinguish between read vs write
can_manage_roles = True/False  # Cannot distinguish between read vs write
```

But RBAC has:
```
users:create, users:read, users:update, users:delete
roles:create, roles:read, roles:update, roles:delete
```

### Solution: Check RBAC Permissions Directly

For granular control, your API endpoints should check **RBAC permissions directly** instead of legacy booleans.

#### Example: Check Granular Permission

Add this helper function to `app/dependencies.py`:

```python
async def check_rbac_permission(
    user_id: UUID,
    permission_code: str,  # e.g., "users:read", "roles:create"
    db: AsyncSession
) -> bool:
    """
    Check if user has a specific RBAC permission.
    Use this for granular permission checks.
    """
    try:
        result = await db.execute(
            text("""
                SELECT 1 FROM user_roles ur
                JOIN role_permissions rp ON ur.role_id = rp.role_id
                JOIN permissions p ON rp.permission_id = p.id
                WHERE ur.user_id = :user_id
                  AND ur.is_active = TRUE
                  AND p.code = :permission_code
                LIMIT 1
            """),
            {"user_id": user_id, "permission_code": permission_code}
        )
        return result.fetchone() is not None
    except Exception:
        return False
```

#### Example: Use in API Endpoint

```python
@router.get("/users")
async def list_users(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    # Check granular permission
    has_view_permission = await check_rbac_permission(
        current_user.id,
        "users:read",  # Only check read permission
        db
    )

    if not has_view_permission:
        raise HTTPException(
            status_code=403,
            detail="You don't have permission to view users"
        )

    # ... rest of your code
```

---

## Current Behavior

### When You Select Permissions in UI

**Scenario 1: Recruiter + "Manage Users" + "Manage Roles"**
- Role defaults: Recruiter permissions (JD, Resumes, etc.)
- Custom permissions: Users + Roles management
- Result in API:
  ```json
  "permissions": {
    "can_create_jd": true,           // From recruiter role
    "can_manage_jd": true,           // From recruiter role
    "can_upload_resumes": true,      // From recruiter role
    "can_view_resumes": true,        // From recruiter role
    "can_access_internal_db": true,  // From recruiter role
    "can_create_assessments": true,  // From recruiter role
    "can_view_analytics": true,      // From recruiter role
    "can_manage_settings": false,    // Not selected
    "can_manage_users": true,        // ✅ From "Users" permissions
    "can_manage_roles": true         // ✅ From "Roles" permissions
  }
  ```

**Scenario 2: Billing Manager + "Manage Users" + "Manage Roles"**
- Role defaults: Billing permissions (billing, invoices, usage)
- Custom permissions: Users + Roles management
- Result in API:
  ```json
  "permissions": {
    "can_create_jd": false,          // Billing manager can't create JDs
    "can_manage_jd": false,
    "can_upload_resumes": false,
    "can_view_resumes": false,
    "can_access_internal_db": false,
    "can_create_assessments": false,
    "can_view_analytics": true,      // ✅ From billing_manager role
    "can_manage_settings": false,
    "can_manage_users": true,        // ✅ From "Users" permissions
    "can_manage_roles": true,        // ✅ From "Roles" permissions
    "can_view_billing": true,        // ✅ From billing_manager role
    "can_view_invoices": true,       // ✅ From billing_manager role
    "can_view_usage": true           // ✅ From billing_manager role
  }
  ```

---

## Files Modified

### Backend Files
1. `app/models/user.py` - Added `can_manage_roles` field
2. `app/routers/users.py` - Updated permission mapping and API responses
3. `app/routers/migrations.py` - Added column to table creation SQL

### Migration Files
1. `migrate_roles_permission.py` - Python migration script
2. `migrate_roles_permission.sql` - SQL migration script

---

## Testing Checklist

After running the migration, test the following:

### 1. Check Column Exists
```sql
SELECT column_name, data_type, column_default
FROM information_schema.columns
WHERE table_name = 'users' AND column_name = 'can_manage_roles';
```

Expected: `can_manage_roles | boolean | false`

### 2. Test API Response
```bash
curl http://localhost:8000/api/v1/users
```

Should include `"can_manage_roles": true/false` in permissions object.

### 3. Test Role Assignment
1. Create a user with "Billing Manager" role
2. Select "Manage Users" + "Manage Roles" permissions
3. Save user
4. Check API response:
   - ✅ `can_view_billing`: true (from role)
   - ✅ `can_manage_users`: true (from selection)
   - ✅ `can_manage_roles`: true (from selection)

### 4. Test Login
1. Login as the user created above
2. Verify they can access billing pages
3. Verify they can access user management
4. Verify they can access role management

---

## Need Granular Control?

If you need to distinguish between:
- `users:read` (View Users only)
- `users:create` (Create Users)
- `users:update` (Edit Users)
- `users:delete` (Delete Users)

You have two options:

### Option A: Add More Boolean Fields (Not Recommended)
Add separate fields like:
- `can_view_users`
- `can_create_users`
- `can_update_users`
- `can_delete_users`

**Cons**: This explodes the number of fields and becomes unmaintainable.

### Option B: Use RBAC Permissions Directly (Recommended)
Update your API endpoints to check RBAC permissions directly using the `check_rbac_permission` helper function shown above.

**Pros**:
- Granular control
- Follows RBAC best practices
- No database schema changes needed

---

## Summary

✅ **Fixed**: `can_manage_roles` field now exists and works
✅ **Fixed**: Role-based permissions are preserved when customizing
✅ **Permanent**: All future tenants get the column automatically
⚠️ **Action Required**: Run migration for existing tenants
ℹ️ **Limitation**: Legacy booleans are all-or-nothing (use RBAC for granular control)

---

## Support

If you encounter issues:
1. Check migration script output for errors
2. Verify the column exists in your tenant database
3. Check API response format
4. Review RBAC permissions table for granular permissions
