# RBAC Seeding Debug Guide

## What Was Fixed

### Problem
- Tables were being created but RBAC roles/permissions were NOT being seeded
- Roles API returned 0 roles
- Silent failures in seeding process

### Solution
1. **Enhanced logging** - Added detailed print statements to track seeding progress
2. **Test endpoint** - Created `/test-rbac-seeding` for manual debugging
3. **Error visibility** - All seeding errors now logged with full traceback

---

## How to Debug RBAC Seeding Issues

### Step 1: Create New Tenant with Enhanced Logging

```bash
# Create a new tenant
curl -X POST http://localhost:8000/api/v1/auth/signup \
  -H "Content-Type: application/json" \
  -d '{
    "subdomain": "debugtest",
    "admin_email": "admin@debugtest.com",
    "admin_password": "SecurePass123!",
    "admin_name": "Debug Admin",
    "company_name": "Debug Test Corp"
  }'
```

**Watch the backend logs for**:
```
[PROVISIONING] Running comprehensive migrations for...
[PROVISIONING] Created XX tables/indexes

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

[PROVISIONING] ✅ Migrations completed successfully
```

**If you see errors**:
```
[RBAC] ✗ Error seeding permissions: <error details>
[RBAC] ✗ Error seeding role 1: <error details>
[PROVISIONING]   ERROR: <component name> - <error message>
```

### Step 2: Use Test Endpoint for Manual Debugging

```bash
# Test RBAC seeding for existing tenant
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_debugtest&schema_name=debugtest"

# Response will show detailed results:
{
  "success": true/false,
  "database_name": "tenant_debugtest",
  "schema_name": "debugtest",
  "total_components": 6,
  "errors_count": 0,
  "results": [
    {
      "name": "rbac_permissions_seed",
      "status": "created",
      "message": "24 default permissions seeded"
    },
    {
      "name": "rbac_roles_seed",
      "status": "created",
      "message": "4 default roles seeded (Admin, Recruiter, Billing Manager, Viewer)"
    },
    ...
  ],
  "timestamp": "2026-01-20T12:00:00.000000"
}
```

### Step 3: Verify Database Directly

```bash
# Connect to tenant database
psql -U your_user -d tenant_debugtest

# Or if using schema isolation
psql -U your_user -d talentflow_main
```

**Check search path**:
```sql
SHOW search_path;
-- Should include your schema

-- Set it if needed
SET search_path TO debugtest, public;
```

**Check tables exist**:
```sql
\dt

-- Expected tables:
-- permissions
-- roles
-- role_permissions
-- user_roles
-- users
-- (and 25+ more)
```

**Check permissions**:
```sql
SELECT COUNT(*) as permission_count FROM permissions;
-- Expected: 24+

SELECT code, name, module, action FROM permissions ORDER BY module, action;
-- Expected to see:
-- jd:create, jd:read, jd:update, jd:delete
-- resumes:create, resumes:read, resumes:update, resumes:delete
-- assessments:create, assessments:read, assessments:update, assessments:delete
-- etc.
```

**Check roles**:
```sql
SELECT code, name, is_system, is_default, priority FROM roles ORDER BY priority DESC;
-- Expected output:
-- admin | Admin | true | false | 100
-- recruiter | Recruiter | false | true | 50
-- billing_manager | Billing Manager | true | false | 40
-- viewer | Viewer | false | false | 10
```

**Check role-permission mappings**:
```sql
SELECT r.code as role, COUNT(rp.permission_id) as perm_count
FROM roles r
LEFT JOIN role_permissions rp ON r.id = rp.role_id
GROUP BY r.code
ORDER BY perm_count DESC;

-- Expected:
-- admin: 24+
-- recruiter: 13+
-- billing_manager: 3
-- viewer: 3
```

**Check admin user has admin role**:
```sql
SELECT
    u.email,
    u.full_name,
    r.code as role_code,
    r.name as role_name
FROM users u
LEFT JOIN user_roles ur ON u.id = ur.user_id
LEFT JOIN roles r ON ur.role_id = r.id
WHERE u.email LIKE '%admin%';

-- Expected: admin@debugtest.com with 'admin' role
```

---

## Common Issues and Fixes

### Issue 1: Tables Created But Empty

**Symptoms**:
- Tables exist (permissions, roles, etc.)
- But all are empty (0 rows)
- Logs show "created" status but no actual data

**Possible Causes**:
1. **Wrong search_path** - Seeding is happening in wrong schema
2. **Transaction not committed** - Data inserted but rolled back
3. **Silent SQL errors** - INSERT statements failing quietly

**Debug**:
```bash
# Check backend logs for:
[RBAC] ✗ Error seeding permissions: <error>
[RBAC] ✗ Error seeding role X: <error>
```

**Fix**:
1. Check the search_path is set correctly before seeding
2. Ensure the engine connection uses `begin()` (commits automatically)
3. Look for SQL syntax errors in RBAC_SEED_PERMISSIONS and RBAC_SEED_ROLES constants

### Issue 2: Roles Exist But No Permissions Assigned

**Symptoms**:
- roles table has 4 roles
- permissions table has 24+ permissions
- role_permissions table is EMPTY

**Possible Causes**:
1. Parent role references failing (recruiter needs viewer id, admin needs recruiter id)
2. SQL JOIN in RBAC_SEED_ROLE_PERMISSIONS failing
3. IDs not matching between roles and permissions

**Debug**:
```sql
-- Check if parent_role_id is set correctly
SELECT code, name, parent_role_id FROM roles;

-- Check if the JOIN query would work
SELECT r.id as role_id, p.id as perm_id
FROM roles r, permissions p
WHERE r.code = 'admin'
LIMIT 5;
-- Should return results
```

**Fix**:
Check the RBAC_SEED_ROLE_PERMISSIONS SQL in migrations.py (lines 1389-1409)

### Issue 3: ON CONFLICT DO NOTHING Skipping Everything

**Symptoms**:
- First tenant seeding works
- Second tenant shows "created" but data not actually inserted
- Data from first tenant somehow visible

**Possible Causes**:
1. **Wrong search_path** - All tenants writing to same schema
2. **Shared public schema** - tables created in public, not tenant schema
3. **Missing schema creation** - Schema doesn't exist

**Debug**:
```sql
-- Check which schema tables are in
SELECT schemaname, tablename
FROM pg_tables
WHERE tablename IN ('roles', 'permissions', 'users')
ORDER BY schemaname;

-- Expected: Each tenant should have their own schema with these tables
-- debugtest.roles
-- debugtest.permissions
-- othertenant.roles
-- othertenant.permissions
```

**Fix**:
1. Ensure `SET search_path TO "{schema_name}", public` happens BEFORE any CREATE TABLE
2. Verify schema exists before setting search_path
3. Check isolation_type is SCHEMA and schema_name is set on tenant record

### Issue 4: Permissions/Roles Created But User Can't Access Them

**Symptoms**:
- Database shows 4 roles, 24 permissions
- API endpoint `/api/v1/roles` returns empty array
- User login works but has no permissions

**Possible Causes**:
1. **Wrong schema in API query** - API querying wrong schema
2. **search_path not set in request** - Each request needs correct search_path
3. **Admin user not assigned admin role** - user_roles table missing entry

**Debug**:
```sql
-- Check admin user role assignment
SELECT
    u.email,
    r.code,
    ur.user_id,
    ur.role_id
FROM users u
LEFT JOIN user_roles ur ON u.id = ur.user_id
LEFT JOIN roles r ON ur.role_id = r.id
WHERE u.email = 'admin@debugtest.com';

-- Should show admin role assigned
```

**Fix**:
1. Check middleware sets search_path based on tenant from JWT token
2. Verify admin user creation in provisioning.py calls `create_admin_user()` which assigns admin role
3. Check auth middleware in app/middleware/

---

## Testing Checklist

After creating a new tenant, verify:

- [ ] **Tables Created**: Run `\dt` and see 30+ tables
- [ ] **Permissions Seeded**: `SELECT COUNT(*) FROM permissions;` returns 24+
- [ ] **Roles Seeded**: `SELECT COUNT(*) FROM roles;` returns 4
- [ ] **Role Permissions Mapped**: `SELECT COUNT(*) FROM role_permissions;` returns 40+
- [ ] **Admin User Created**: `SELECT * FROM users WHERE email LIKE '%admin%';` returns 1 row
- [ ] **Admin Has Admin Role**: Check user_roles table
- [ ] **API Returns Roles**: `GET /api/v1/roles` returns 4 roles
- [ ] **Admin Can Login**: Login with admin credentials
- [ ] **Admin Has Permissions**: `GET /api/v1/auth/me` shows all permissions

---

## Manual RBAC Seeding (Emergency Fix)

If RBAC wasn't seeded during provisioning, run manually:

```bash
# Method 1: Using test endpoint
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_SUBDOMAIN&schema_name=SUBDOMAIN"

# Method 2: Using comprehensive migration endpoint
curl -X POST http://localhost:8000/api/v1/migrations/apply \
  -H "Content-Type: application/json" \
  -d '{
    "subdomain": "SUBDOMAIN",
    "admin_email": "admin@SUBDOMAIN.com",
    "admin_password": "HASHED_PASSWORD_FROM_LANDLORD"
  }'

# Method 3: Using Python script
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
source venv/bin/activate
python test_rbac_seeding.py tenant_SUBDOMAIN SUBDOMAIN
```

---

## Log Analysis

### Successful RBAC Seeding Logs

```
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
[PROVISIONING]   [2] rbac_roles_seed: created - 4 default roles seeded
[PROVISIONING]   [3] rbac_fix_system_roles: updated - Made recruiter and viewer roles editable
[PROVISIONING]   [4] rbac_role_permissions_seed: created - Role permissions assigned
[PROVISIONING] ✅ Migrations completed successfully
```

### Failed RBAC Seeding Logs

```
[PROVISIONING] Starting RBAC seeding...
[RBAC] Seeding permissions...
[RBAC] ✗ Error seeding permissions: relation "permissions" does not exist
Traceback (most recent call last):
  ...
[RBAC] Seeding role 1/4...
[RBAC] ✗ Error seeding role 1: relation "roles" does not exist
[PROVISIONING] ❌ Migration completed with 2 errors
[PROVISIONING]   ERROR: rbac_permissions_seed - relation "permissions" does not exist
[PROVISIONING]   ERROR: rbac_role_0 - relation "roles" does not exist
```

**This means**: Tables were not created before seeding. Check `run_migrations()` step.

---

## Quick Verification Script

```bash
#!/bin/bash
# verify_rbac.sh - Quick RBAC verification
TENANT_DB=$1
SCHEMA=$2

if [ -z "$TENANT_DB" ] || [ -z "$SCHEMA" ]; then
    echo "Usage: ./verify_rbac.sh <tenant_db> <schema>"
    exit 1
fi

echo "Verifying RBAC for $TENANT_DB.$SCHEMA..."
echo ""

psql -U postgres -d $TENANT_DB -c "SET search_path TO $SCHEMA, public;" -c "
SELECT
    'Permissions' as table_name,
    COUNT(*) as row_count
FROM permissions
UNION ALL
SELECT 'Roles', COUNT(*) FROM roles
UNION ALL
SELECT 'Role Permissions', COUNT(*) FROM role_permissions
UNION ALL
SELECT 'Users', COUNT(*) FROM users
UNION ALL
SELECT 'User Roles', COUNT(*) FROM user_roles;
"

echo ""
echo "Expected counts:"
echo "Permissions: 24+"
echo "Roles: 4"
echo "Role Permissions: 40+"
echo "Users: 1+"
echo "User Roles: 1+"
```

---

## Next Steps

1. **Create a new tenant** and watch logs carefully
2. **If seeding fails**, note the exact error message
3. **Check database directly** to see what was/wasn't created
4. **Use test endpoint** to re-run seeding with detailed output
5. **Share logs** if you need help debugging further

The enhanced logging will now show you exactly where the seeding process is failing!
