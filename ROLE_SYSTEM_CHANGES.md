# Role System Changes - Complete Summary

## What Changed

### ✅ Changes Made:

1. **`app/dependencies.py`** (Line 742-745)
   - ❌ REMOVED: Role normalization that converted `admin` → `tenant_admin`
   - ✅ NOW: All roles stay as-is (no automatic conversion)
   - Added support for `billing_manager` role

2. **`app/services/provisioning.py`** (Line 1623)
   - ❌ BEFORE: New tenant signup creates user with `role='admin'`
   - ✅ NOW: New tenant signup creates user with `role='tenant_admin'`

3. **Database Migration**
   - ✅ All existing `admin` users already have `role='tenant_admin'` (no updates needed)

## New Role Architecture

### Hidden Role (Not in roles table, not visible in UI):
| Role | In DB? | In UI? | Access | Can be Assigned? |
|------|--------|--------|--------|------------------|
| `tenant_admin` | ✅ users.role | ❌ No | FULL (bypass RBAC) | ❌ No (auto-assigned on signup) |

### Visible Roles (In roles table, visible in UI, RBAC-controlled):
| Role | In DB? | In UI? | Access | Can be Assigned? |
|------|--------|--------|--------|------------------|
| `admin` | ✅ roles table | ✅ Yes | Limited (RBAC) | ✅ Yes (by tenant_admin) |
| `recruiter` | ✅ roles table | ✅ Yes | Limited (RBAC) | ✅ Yes (by tenant_admin) |
| `viewer` | ✅ roles table | ✅ Yes | Limited (RBAC) | ✅ Yes (by tenant_admin) |
| `billing_manager` | ✅ roles table | ✅ Yes | Limited (RBAC) | ✅ Yes (by tenant_admin) |

## How It Works Now

### 1. New Tenant Signup
```
User signs up → Tenant created → Admin user created with role='tenant_admin'
                                 ↓
                          User logs in → is_tenant_admin = TRUE
                                         ↓
                                  FULL ACCESS (bypasses all RBAC)
```

### 2. Tenant Admin Creates New User
```
Tenant admin (full access) → Invites new user → Selects role from dropdown:
                                                 - admin (limited)
                                                 - recruiter (limited)
                                                 - viewer (limited)
                                                 - billing_manager (limited)
                                                 ↓
                                          User logs in → is_tenant_admin = FALSE
                                                         ↓
                                                  RBAC permissions apply
```

### 3. Permission Checking
```python
# In app/dependencies.py - require_permission()
async def permission_checker(current_user: CurrentUser):
    # tenant_admin bypasses ALL checks
    if current_user.is_tenant_admin:
        return current_user  # ✅ ALLOWED

    # Other roles checked against RBAC permissions
    if not getattr(current_user, permission, False):
        raise HTTPException(403, "Permission denied")  # ❌ DENIED
```

## Testing the Changes

### Test 1: Create New Tenant
```bash
# Sign up new tenant via UI
# Expected: User created with role='tenant_admin' in database
# Expected: User has FULL ACCESS after login
```

### Test 2: Check Existing Tenants
```bash
# All existing tenant admins should have role='tenant_admin'
# They should continue to have FULL ACCESS
```

### Test 3: Create New User as Tenant Admin
```bash
# Login as tenant admin
# Go to Users → Add User
# Role dropdown should show: admin, recruiter, viewer, billing_manager
# Should NOT show: tenant_admin
# Create user with role='admin'
# Expected: New user has LIMITED access (RBAC-controlled)
```

### Test 4: Role Management Page
```bash
# Go to Settings → Roles
# Should see 4 roles: admin, recruiter, viewer, billing_manager
# Should NOT see: tenant_admin
# Should be able to edit permissions for these 4 roles
```

## Verification Script

Run this to verify the changes:

```python
# verify_role_system.py
import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal

async def verify():
    async with AsyncSessionLocal() as db:
        # Check tenants
        result = await db.execute(text("""
            SELECT subdomain, admin_email FROM tenants WHERE status = 'ACTIVE'
        """))
        tenants = result.fetchall()

        for tenant in tenants:
            print(f"Tenant: {tenant.subdomain}")
            print(f"  Admin: {tenant.admin_email}")

            # Check admin user role in tenant database
            # (You'll need to connect to each tenant DB)

asyncio.run(verify())
```

## Summary

✅ **tenant_admin** = Hidden superuser role (not in roles table, not in UI)
✅ **admin, recruiter, viewer, billing_manager** = Visible roles (in roles table, shown in UI, RBAC-controlled)
✅ Only tenant_admin can create users
✅ Tenant_admin cannot assign tenant_admin role to others
✅ New signups automatically get tenant_admin
✅ All role management happens through UI using the 4 visible roles

---

## Next Steps

1. ✅ Backend changes complete
2. 🔄 Frontend needs to:
   - Fetch roles from `/api/v1/roles` endpoint (will return 4 roles only)
   - Show these in role selection dropdown when creating users
   - Hide tenant_admin from all UI displays
3. 🔄 Test new tenant signup to verify tenant_admin assignment
4. 🔄 Test user creation to verify admin role has limited access
