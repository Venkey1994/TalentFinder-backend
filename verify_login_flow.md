# Login Flow Verification - Complete Guide

## ✅ Changes Applied:

### 1. **app/dependencies.py** (Line 742-744)
- ❌ Removed: `if role_str == "admin": role_str = "tenant_admin"`
- ✅ Now: All roles stay as-is, no automatic conversion

### 2. **app/services/auth.py** (Line 583-586)
- ❌ Removed: `if role_str == "admin": role_str = "tenant_admin"`
- ✅ Now: All roles stay as-is, no automatic conversion

### 3. **app/services/provisioning.py** (Line 1623)
- ❌ Before: `"role": "admin"`
- ✅ Now: `"role": "tenant_admin"`

---

## How Login Works Now:

### Scenario 1: New Tenant Signup + Login

```
Step 1: User Signs Up
├─ POST /api/v1/signup/public-register
├─ Calls: provisioning_service.provision_tenant()
├─ Creates tenant in landlord database
└─ Creates admin user with role='tenant_admin' in tenant database

Step 2: User Logs In
├─ POST /api/v1/auth/login { email, password }
├─ AuthService.login() searches tenants table by admin_email
├─ Finds tenant → tenant.admin_email = user's email
├─ Authenticates against tenants.password (landlord table)
├─ Then fetches user from tenant database
├─ User has role='tenant_admin' in users table
├─ Token created with user_id and tenant_id
└─ Returns LoginResponse with role='tenant_admin'

Step 3: Making API Requests
├─ Request with JWT token
├─ get_current_user() decodes token
├─ Fetches user from tenant database
├─ role='tenant_admin' → is_tenant_admin = TRUE
├─ require_permission() checks is_tenant_admin
└─ FULL ACCESS (bypasses all RBAC checks)
```

### Scenario 2: Tenant Admin Creates New User with role='admin'

```
Step 1: Tenant Admin Creates User
├─ POST /api/v1/users/invite
├─ Request: { email: "newuser@example.com", role: "admin" }
├─ User created in tenant database with role='admin'
└─ Invitation email sent

Step 2: New User Logs In
├─ POST /api/v1/auth/login { email, password }
├─ AuthService.login() searches tenants table by admin_email
├─ NOT FOUND (this user is not tenant admin)
├─ Searches all tenant databases for user with this email
├─ Finds user in tenant database with role='admin'
├─ Authenticates against users.password_hash
├─ Token created
└─ Returns LoginResponse with role='admin'

Step 3: Making API Requests
├─ Request with JWT token
├─ get_current_user() decodes token
├─ Fetches user from tenant database
├─ role='admin' → is_tenant_admin = FALSE
├─ require_permission() checks RBAC permissions
└─ LIMITED ACCESS (permissions from roles table + role_permissions)
```

---

## Key Points:

### ✅ Tenant Lookup During Login:

**Priority Order:**
1. **If subdomain provided** → Find tenant by subdomain
2. **Else** → Find tenant by admin_email in tenants table (tenant admin path)
3. **If not found** → Search all tenant databases for user with email (regular user path)

### ✅ Role Detection:

**From tenants table:**
- User is in `tenants.admin_email` → Tenant admin login path
- Authenticates against `tenants.password`
- Then fetches user record from tenant database
- User should have `role='tenant_admin'` in users table

**From users table:**
- User is NOT in `tenants.admin_email` → Regular user login path
- Searches tenant databases for user
- Authenticates against `users.password_hash`
- User has `role='admin'` or `'recruiter'` or `'viewer'` or `'billing_manager'`

### ✅ Full Access vs Limited Access:

```python
# In app/dependencies.py - get_current_user()
role_str = tenant_user.role.lower()  # e.g., 'tenant_admin', 'admin', 'recruiter'

# is_tenant_admin check (line ~766)
is_tenant_admin = (role_str == "tenant_admin")

# If is_tenant_admin = TRUE:
#   → All permission flags set to TRUE
#   → Bypasses ALL require_permission() checks
# If is_tenant_admin = FALSE:
#   → Permission flags from RBAC (roles table + role_permissions)
#   → require_permission() checks each permission
```

---

## Testing Checklist:

### ✅ Test 1: New Tenant Signup
```bash
# 1. Sign up new tenant via frontend
POST /api/v1/signup/public-register
{
  "company_name": "Test Corp",
  "subdomain": "testcorp",
  "full_name": "John Doe",
  "email": "john@testcorp.com",
  "password": "password123",
  "terms_accepted": true,
  "privacy_accepted": true
}

# 2. Check database - user should have role='tenant_admin'
SELECT role FROM users WHERE email = 'john@testcorp.com';
-- Expected: 'tenant_admin'

# 3. Login
POST /api/v1/auth/login
{
  "email": "john@testcorp.com",
  "password": "password123"
}
-- Expected: role='tenant_admin' in response
-- Expected: Can access all endpoints without permission errors
```

### ✅ Test 2: Tenant Admin Creates User with role='admin'
```bash
# 1. Login as tenant admin
# 2. Create new user via UI or API
POST /api/v1/users/invite
{
  "email": "admin@testcorp.com",
  "role": "admin",  # This is a LIMITED access role now
  "full_name": "Admin User"
}

# 3. Check database
SELECT role FROM users WHERE email = 'admin@testcorp.com';
-- Expected: 'admin'

# 4. Login as new user
POST /api/v1/auth/login
{
  "email": "admin@testcorp.com",
  "password": "password123"
}
-- Expected: role='admin' in response (NOT 'tenant_admin')
-- Expected: RBAC permissions apply (may get 403 on some endpoints)
```

### ✅ Test 3: Role Dropdown in UI
```bash
# 1. Login as tenant_admin
# 2. Go to Users → Add User
# 3. Check role dropdown

Expected roles shown:
- admin (RBAC-controlled)
- recruiter (RBAC-controlled)
- viewer (RBAC-controlled)
- billing_manager (RBAC-controlled)

Should NOT show:
- tenant_admin (hidden/system role)
```

### ✅ Test 4: Roles Management Page
```bash
# 1. Login as tenant_admin
# 2. Go to Settings → Roles

Expected:
- Shows 4 roles: admin, recruiter, viewer, billing_manager
- Can edit permissions for each role
- Should NOT show tenant_admin role
```

---

## Database Verification:

```sql
-- Check all tenant admins have correct role
SELECT t.subdomain, t.admin_email, u.role
FROM tenants t
JOIN users u ON u.email = t.admin_email
WHERE t.status = 'ACTIVE';
-- Expected: All should have role='tenant_admin'

-- Check roles table (should NOT include tenant_admin)
SELECT code, name FROM roles ORDER BY priority;
-- Expected: viewer, billing_manager, recruiter, admin
-- Should NOT include: tenant_admin
```

---

## Summary:

| Role | Login Path | Auth Against | is_tenant_admin | Access Level |
|------|-----------|--------------|-----------------|--------------|
| `tenant_admin` | tenants.admin_email | tenants.password | TRUE | FULL (bypass RBAC) |
| `admin` | users table search | users.password_hash | FALSE | Limited (RBAC) |
| `recruiter` | users table search | users.password_hash | FALSE | Limited (RBAC) |
| `viewer` | users table search | users.password_hash | FALSE | Limited (RBAC) |
| `billing_manager` | users table search | users.password_hash | FALSE | Limited (RBAC) |

✅ New signups → `tenant_admin` role automatically
✅ Login checks tenants table first (for tenant admins)
✅ If not tenant admin → searches users table across all tenants
✅ `tenant_admin` not shown in UI dropdowns or role management
✅ Only `tenant_admin` has full access (all others are RBAC-controlled)
