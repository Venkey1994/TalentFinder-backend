# Granular Permissions - Backend Implementation Guide

## Overview

The backend now supports **granular CRUD permissions** for all modules. This guide explains how the permission system works and how to implement permission checking in API endpoints.

## Key Principles

### 1. **tenant_admin Role** (Owner)
- ✅ **Gets ALL permissions automatically**
- ✅ **Bypasses all permission checks**
- ✅ **Set via `set_permissions_for_role()` method**
- This is the ONLY role that gets automatic permissions

### 2. **All Other Roles** (recruiter, viewer, billing_manager, standard_user)
- ❌ **NO automatic permissions**
- ❌ **NO role-based defaults**
- ✅ **ONLY uses explicitly assigned permissions**
- ✅ **Must assign permissions via User Management UI or API**

---

## Permission Flow

### Step 1: User Creation in User Management (Frontend)

When a user is created or edited in the frontend:

```
1. Admin selects role (e.g., "recruiter")
2. Admin selects specific permissions:
   - ✅ Read Job Descriptions (can_read_jd)
   - ✅ Create Job Descriptions (can_create_jd)
   - ❌ Update Job Descriptions (can_update_jd)
   - ❌ Delete Job Descriptions (can_delete_jd)
3. Frontend sends API request with explicit permissions
```

### Step 2: Backend Saves Permissions

Backend API endpoint (`POST /users` or `PUT /users/{user_id}`):

```python
# Create user
user = User(
    email=user_data.email,
    role=user_data.role,  # e.g., "recruiter"
    # ... other fields
)

# Set role-based permissions (only for tenant_admin)
user.set_permissions_for_role()

# Override with explicitly assigned permissions
if user.role != "tenant_admin":
    # For non-admin roles, use ONLY the permissions sent from frontend
    user.can_read_jd = user_data.can_read_jd
    user.can_create_jd = user_data.can_create_jd
    user.can_update_jd = user_data.can_update_jd
    user.can_delete_jd = user_data.can_delete_jd
    # ... other permissions
```

**IMPORTANT**: For non-admin users, explicitly set each permission field. Don't rely on `set_permissions_for_role()` as it now sets everything to False for non-admin roles.

### Step 3: User Login

When user logs in via `/auth/login`:

1. Backend authenticates user
2. Backend returns user data with ALL permissions
3. Frontend receives and stores permissions
4. Frontend uses EXACTLY what backend sent

### Step 4: Permission Checking

**In API Endpoints:**

```python
from app.dependencies import get_current_user, CurrentUser

@router.post("/jd/create")
async def create_job_description(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check permission
    if not current_user.can_create_jd:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to create job descriptions"
        )

    # Proceed with creation
    # ...
```

---

## Database Schema

### User Model Columns

The `users` table has the following permission columns:

```sql
-- Legacy permissions (backward compatibility)
can_create_jd BOOLEAN DEFAULT FALSE
can_manage_jd BOOLEAN DEFAULT FALSE
can_upload_resumes BOOLEAN DEFAULT FALSE
can_view_resumes BOOLEAN DEFAULT FALSE
can_access_internal_db BOOLEAN DEFAULT FALSE
can_create_assessments BOOLEAN DEFAULT FALSE
can_view_analytics BOOLEAN DEFAULT FALSE
can_manage_settings BOOLEAN DEFAULT FALSE
can_manage_users BOOLEAN DEFAULT FALSE
can_manage_roles BOOLEAN DEFAULT FALSE
can_view_billing BOOLEAN DEFAULT FALSE
can_view_invoices BOOLEAN DEFAULT FALSE
can_view_usage BOOLEAN DEFAULT FALSE

-- Granular permissions - Job Descriptions
can_view_jd BOOLEAN DEFAULT FALSE  -- Read permission
can_update_jd BOOLEAN DEFAULT FALSE
can_delete_jd BOOLEAN DEFAULT FALSE

-- Granular permissions - Resumes
can_view_resumes_granular BOOLEAN DEFAULT FALSE
can_create_resumes BOOLEAN DEFAULT FALSE
can_update_resumes BOOLEAN DEFAULT FALSE
can_delete_resumes BOOLEAN DEFAULT FALSE

-- Granular permissions - Internal Database
can_view_internal_db BOOLEAN DEFAULT FALSE
can_create_internal_db BOOLEAN DEFAULT FALSE
can_update_internal_db BOOLEAN DEFAULT FALSE
can_delete_internal_db BOOLEAN DEFAULT FALSE

-- Granular permissions - Assessments
can_view_assessments BOOLEAN DEFAULT FALSE
can_update_assessments BOOLEAN DEFAULT FALSE
can_delete_assessments BOOLEAN DEFAULT FALSE

-- Granular permissions - Analytics
can_view_analytics_granular BOOLEAN DEFAULT FALSE
can_export_analytics BOOLEAN DEFAULT FALSE

-- Granular permissions - Settings
can_view_settings BOOLEAN DEFAULT FALSE
can_update_settings BOOLEAN DEFAULT FALSE
can_delete_settings BOOLEAN DEFAULT FALSE

-- Granular permissions - Users
can_view_users BOOLEAN DEFAULT FALSE
can_create_users BOOLEAN DEFAULT FALSE
can_update_users BOOLEAN DEFAULT FALSE
can_delete_users BOOLEAN DEFAULT FALSE

-- Granular permissions - Roles
can_view_roles BOOLEAN DEFAULT FALSE
can_create_roles BOOLEAN DEFAULT FALSE
can_update_roles BOOLEAN DEFAULT FALSE
can_delete_roles BOOLEAN DEFAULT FALSE

-- Granular permissions - Billing
can_view_billing_granular BOOLEAN DEFAULT FALSE
can_manage_billing BOOLEAN DEFAULT FALSE
can_update_billing BOOLEAN DEFAULT FALSE

-- Granular permissions - Invoices
can_view_invoices_granular BOOLEAN DEFAULT FALSE
can_create_invoices BOOLEAN DEFAULT FALSE
can_update_invoices BOOLEAN DEFAULT FALSE
can_delete_invoices BOOLEAN DEFAULT FALSE

-- Granular permissions - Usage
can_view_usage_granular BOOLEAN DEFAULT FALSE
can_manage_usage BOOLEAN DEFAULT FALSE

-- Feature flags
can_run_scoring BOOLEAN DEFAULT FALSE
can_run_ai_interviews BOOLEAN DEFAULT FALSE
can_run_ai_match BOOLEAN DEFAULT FALSE
can_bulk_operations BOOLEAN DEFAULT FALSE
can_export BOOLEAN DEFAULT FALSE
can_api_access BOOLEAN DEFAULT FALSE
```

---

## API Response Format

### `/auth/me` Endpoint Response

```json
{
  "id": "uuid",
  "email": "user@example.com",
  "name": "John Doe",
  "role": "recruiter",
  "tenant_id": "uuid",
  "permissions": {
    // Legacy permissions
    "can_create_jd": true,
    "can_manage_jd": true,
    "can_upload_resumes": true,
    "can_view_resumes": true,
    "can_access_internal_db": false,
    "can_create_assessments": true,
    "can_view_analytics": false,
    "can_manage_settings": false,
    "can_manage_users": false,
    "can_manage_roles": false,
    "can_view_billing": false,
    "can_view_invoices": false,
    "can_view_usage": false,

    // Granular permissions - Job Descriptions
    "can_read_jd": true,      // Read/View permission
    "can_view_jd": true,
    "can_update_jd": false,   // No update permission
    "can_delete_jd": false,   // No delete permission

    // Granular permissions - Resumes
    "can_view_resumes_granular": true,
    "can_create_resumes": true,
    "can_update_resumes": false,
    "can_delete_resumes": false,

    // ... other granular permissions

    // Feature flags
    "can_run_scoring": true,
    "can_run_ai_interviews": true,
    "can_run_ai_match": true,
    "can_bulk_operations": false,
    "can_export": true,
    "can_api_access": false
  }
}
```

---

## Permission Checking Patterns

### Pattern 1: Simple Permission Check

```python
@router.get("/jd/list")
async def list_job_descriptions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check if user can read JDs
    if not (current_user.can_view_jd or current_user.can_read_jd):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to view job descriptions"
        )

    # Fetch and return JDs
    # ...
```

### Pattern 2: Permission Decorator (Recommended)

Create a reusable permission decorator:

```python
# app/dependencies/permissions.py
from functools import wraps
from fastapi import HTTPException, status

def require_permission(permission: str):
    """Decorator to check if user has a specific permission"""
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, current_user, **kwargs):
            if not getattr(current_user, permission, False):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Missing required permission: {permission}"
                )
            return await func(*args, current_user=current_user, **kwargs)
        return wrapper
    return decorator

# Usage:
@router.post("/jd/create")
@require_permission("can_create_jd")
async def create_job_description(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Permission already checked by decorator
    # Proceed with creation
    # ...
```

### Pattern 3: Multiple Permission Check (ANY)

```python
@router.get("/jd/{jd_id}")
async def get_job_description(
    jd_id: int,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # User needs ANY of these permissions to view
    has_access = (
        current_user.can_view_jd or
        current_user.can_read_jd or
        current_user.can_update_jd or
        current_user.can_delete_jd
    )

    if not has_access:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to access job descriptions"
        )

    # Fetch and return JD
    # ...
```

### Pattern 4: Multiple Permission Check (ALL)

```python
@router.post("/jd/bulk-delete")
async def bulk_delete_job_descriptions(
    jd_ids: List[int],
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # User needs BOTH permissions for bulk delete
    if not (current_user.can_delete_jd and current_user.can_bulk_operations):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to perform bulk delete operations"
        )

    # Proceed with bulk delete
    # ...
```

---

## Permission Matrix

### Job Descriptions Module

| Endpoint | Permission Required | Description |
|----------|-------------------|-------------|
| `GET /jd/list` | `can_view_jd` OR `can_read_jd` | View list of JDs |
| `GET /jd/{id}` | `can_view_jd` OR `can_read_jd` | View single JD |
| `POST /jd/create` | `can_create_jd` | Create new JD |
| `PUT /jd/{id}` | `can_update_jd` | Update existing JD |
| `DELETE /jd/{id}` | `can_delete_jd` | Delete JD |

### Resumes Module

| Endpoint | Permission Required | Description |
|----------|-------------------|-------------|
| `GET /resumes/list` | `can_view_resumes` OR `can_view_resumes_granular` | View resume list |
| `POST /resumes/upload` | `can_upload_resumes` OR `can_create_resumes` | Upload resume |
| `PUT /resumes/{id}` | `can_update_resumes` | Update resume |
| `DELETE /resumes/{id}` | `can_delete_resumes` | Delete resume |

### Internal Database Module

| Endpoint | Permission Required | Description |
|----------|-------------------|-------------|
| `GET /internal-db/resumes` | `can_access_internal_db` OR `can_view_internal_db` | Access internal resume database |
| `PUT /internal-db/resumes/{id}` | `can_update_internal_db` | Update internal DB record |
| `DELETE /internal-db/resumes/{id}` | `can_delete_internal_db` | Delete internal DB record |

### Assessments Module

| Endpoint | Permission Required | Description |
|----------|-------------------|-------------|
| `GET /assessments/list` | `can_view_assessments` | View assessments |
| `POST /assessments/create` | `can_create_assessments` | Create assessment |
| `PUT /assessments/{id}` | `can_update_assessments` | Update assessment |
| `DELETE /assessments/{id}` | `can_delete_assessments` | Delete assessment |

---

## User Creation/Update Example

### Creating a User with Custom Permissions

```python
@router.post("/users", response_model=UserResponse)
async def create_user(
    user_data: UserCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Only tenant_admin can create users
    if not current_user.can_manage_users:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to create users"
        )

    # Create user instance
    from app.models.user import User
    from app.services.auth import hash_password

    user = User(
        email=user_data.email,
        password_hash=hash_password(user_data.password),
        full_name=user_data.name,
        role=user_data.role,
        tenant_id=current_user.tenant_id,
        phone=user_data.phone,
    )

    # Set role-based permissions (only applies to tenant_admin)
    user.set_permissions_for_role()

    # For non-admin roles, override with explicitly assigned permissions
    if user.role != "tenant_admin":
        # Job Descriptions
        user.can_create_jd = user_data.can_create_jd
        user.can_manage_jd = user_data.can_manage_jd
        user.can_view_jd = user_data.can_view_jd  # Granular
        user.can_update_jd = user_data.can_update_jd  # Granular
        user.can_delete_jd = user_data.can_delete_jd  # Granular

        # Resumes
        user.can_upload_resumes = user_data.can_upload_resumes
        user.can_view_resumes = user_data.can_view_resumes
        user.can_view_resumes_granular = user_data.can_view_resumes_granular
        user.can_create_resumes = user_data.can_create_resumes
        user.can_update_resumes = user_data.can_update_resumes
        user.can_delete_resumes = user_data.can_delete_resumes

        # Internal Database
        user.can_access_internal_db = user_data.can_access_internal_db
        user.can_view_internal_db = user_data.can_view_internal_db
        user.can_update_internal_db = user_data.can_update_internal_db
        user.can_delete_internal_db = user_data.can_delete_internal_db

        # Assessments
        user.can_create_assessments = user_data.can_create_assessments
        user.can_view_assessments = user_data.can_view_assessments
        user.can_update_assessments = user_data.can_update_assessments
        user.can_delete_assessments = user_data.can_delete_assessments

        # Analytics
        user.can_view_analytics = user_data.can_view_analytics
        user.can_view_analytics_granular = user_data.can_view_analytics_granular
        user.can_export_analytics = user_data.can_export_analytics

        # Settings
        user.can_manage_settings = user_data.can_manage_settings
        user.can_view_settings = user_data.can_view_settings
        user.can_update_settings = user_data.can_update_settings
        user.can_delete_settings = user_data.can_delete_settings

        # Users
        user.can_manage_users = user_data.can_manage_users
        user.can_view_users = user_data.can_view_users
        user.can_create_users = user_data.can_create_users
        user.can_update_users = user_data.can_update_users
        user.can_delete_users = user_data.can_delete_users

        # Roles
        user.can_manage_roles = user_data.can_manage_roles
        user.can_view_roles = user_data.can_view_roles
        user.can_create_roles = user_data.can_create_roles
        user.can_update_roles = user_data.can_update_roles
        user.can_delete_roles = user_data.can_delete_roles

        # Billing
        user.can_view_billing = user_data.can_view_billing
        user.can_view_billing_granular = user_data.can_view_billing_granular
        user.can_manage_billing = user_data.can_manage_billing
        user.can_update_billing = user_data.can_update_billing

        # Invoices
        user.can_view_invoices = user_data.can_view_invoices
        user.can_view_invoices_granular = user_data.can_view_invoices_granular
        user.can_create_invoices = user_data.can_create_invoices
        user.can_update_invoices = user_data.can_update_invoices
        user.can_delete_invoices = user_data.can_delete_invoices

        # Usage
        user.can_view_usage = user_data.can_view_usage
        user.can_view_usage_granular = user_data.can_view_usage_granular
        user.can_manage_usage = user_data.can_manage_usage

        # Feature flags
        user.can_run_scoring = user_data.can_run_scoring
        user.can_run_ai_interviews = user_data.can_run_ai_interviews
        user.can_run_ai_match = user_data.can_run_ai_match
        user.can_bulk_operations = user_data.can_bulk_operations
        user.can_export = user_data.can_export
        user.can_api_access = user_data.can_api_access

    # Save to database
    db.add(user)
    await db.commit()
    await db.refresh(user)

    return user
```

---

## Testing Checklist

### Test 1: tenant_admin
- [ ] Login as tenant_admin
- [ ] Verify `/auth/me` returns ALL permissions as `true`
- [ ] Verify can access ALL endpoints

### Test 2: Recruiter with Limited Permissions
- [ ] Create user with role "recruiter"
- [ ] Assign ONLY `can_read_jd` and `can_create_jd`
- [ ] Verify other JD permissions are `false`
- [ ] Login as this user
- [ ] Verify `/auth/me` returns correct permissions
- [ ] Verify can call `GET /jd/list` (has can_read_jd)
- [ ] Verify can call `POST /jd/create` (has can_create_jd)
- [ ] Verify CANNOT call `PUT /jd/{id}` (missing can_update_jd)
- [ ] Verify CANNOT call `DELETE /jd/{id}` (missing can_delete_jd)

### Test 3: Standard User with Custom Permissions
- [ ] Create user with role "standard_user"
- [ ] Assign ONLY `can_view_resumes` and `can_create_assessments`
- [ ] Login as this user
- [ ] Verify can access resume endpoints
- [ ] Verify can access assessment create endpoint
- [ ] Verify CANNOT access JD endpoints (no permissions)

### Test 4: No Permissions
- [ ] Create user with NO permissions selected
- [ ] Login as this user
- [ ] Verify `/auth/me` returns all permissions as `false`
- [ ] Verify CANNOT access any protected endpoints (403 errors)

---

## Summary

| User Type | Permission Source | API Response |
|-----------|------------------|--------------|
| **tenant_admin** | `set_permissions_for_role()` sets all to `true` | ALL permissions `true` |
| **Any other role** | ONLY explicitly assigned in User Management | ONLY assigned permissions `true` |

**Key Principle:**
> The backend returns EXACTLY what was assigned. Frontend trusts backend completely. No role-based defaults are applied for non-admin roles.

---

## Migration Notes

If you have existing users in the database:

1. **tenant_admin users**: Already have all permissions set to `true` ✅
2. **Other users**: Currently have role-based defaults from old logic
   - **Option A**: Run migration to reset all non-admin permissions to `false`
   - **Option B**: Keep existing permissions but ensure new users follow the new pattern

### Migration Script Example

```python
# migrations/reset_non_admin_permissions.py
async def reset_non_admin_permissions(db: AsyncSession):
    """Reset all permissions for non-admin users to false"""
    from sqlalchemy import select, update
    from app.models.user import User

    # Get all non-admin users
    result = await db.execute(
        select(User).where(User.role != 'tenant_admin')
    )
    users = result.scalars().all()

    for user in users:
        # Reset all permissions to false
        user._set_all_permissions_false()

    await db.commit()
    print(f"Reset permissions for {len(users)} non-admin users")
```

**Recommendation**: Run this migration to ensure consistency, then assign permissions via User Management UI.
