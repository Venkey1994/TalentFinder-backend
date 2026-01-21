# Role-Permission Constraint Fix

## Problem Summary

RBAC seeding was **partially failing** with this error:

```
InvalidColumnReferenceError: there is no unique or exclusion constraint matching the ON CONFLICT specification
```

### What Was Happening

1. ✅ **Permissions seeded successfully** (24 permissions created)
2. ✅ **Roles seeded successfully** (4 roles created: Admin, Recruiter, Billing Manager, Viewer)
3. ❌ **Role-permission assignment FAILED** (0 permissions assigned to roles)
4. ❌ **Master data seeding FAILED** (due to transaction rollback from previous error)

### Root Cause

The `role_permissions` table was **missing a UNIQUE constraint** on `(role_id, permission_id)`.

The RBAC seeding SQL uses:
```sql
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
ON CONFLICT (role_id, permission_id) DO NOTHING
```

The `ON CONFLICT` clause **requires a UNIQUE constraint** to work, but the table was created without one.

---

## The Complete Fix

### Step 1: Update SQLAlchemy Model ✅ (DONE)

**File**: `app/models/rbac.py`

**Added**:
```python
# Import at top
from sqlalchemy import UniqueConstraint

# In RolePermission class
class RolePermission(Base):
    # ... existing columns ...

    # Unique constraint to prevent duplicate role-permission assignments
    __table_args__ = (
        UniqueConstraint('role_id', 'permission_id', name='uq_role_permission'),
    )
```

This ensures **new tenants** will have the constraint automatically.

### Step 2: Add Constraint to Existing Tenants

**Existing tenants** still have the old table without the constraint. We need to add it.

#### Option A: Via API Endpoint (Recommended)

```bash
curl -X POST http://localhost:8000/api/v1/migrations/fix-role-permission-constraint
```

**Response**:
```json
{
  "success": true,
  "total": 5,
  "summary": {
    "added": 3,
    "already_exists": 2,
    "skipped": 0,
    "errors": 0
  },
  "results": [
    {
      "tenant_id": "...",
      "subdomain": "tenant1",
      "status": "added"
    },
    ...
  ]
}
```

#### Option B: Via Python Script

```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
source venv/bin/activate
python add_role_permission_constraint.py
```

**Output**:
```
============================================================
Adding role_permissions UNIQUE constraint to all tenants
============================================================

Found 5 active tenants

[MIGRATE] Processing: tenant1 (talentflow_trail.tenant1)
[MIGRATE]   Removing duplicates (if any)...
[MIGRATE]   Adding UNIQUE constraint...
[MIGRATE]   ✅ Constraint added successfully

[MIGRATE] Processing: tenant2 (talentflow_trail.tenant2)
[MIGRATE]   ✓ Constraint already exists

...

============================================================
Migration Summary
============================================================
Total tenants: 5
  ✅ Constraint added: 3
  ✓  Already exists: 2
  ⚠️  Skipped: 0
  ❌ Errors: 0
============================================================
```

### Step 3: Restart Backend Server

**IMPORTANT**: The model changes require a backend restart.

```bash
# Restart backend
sudo systemctl restart talentflow-backend

# OR if running manually:
# Ctrl+C to stop, then:
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
source venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Step 4: Re-seed RBAC for Existing Tenants

Now that the constraint is in place, you need to **re-seed RBAC data** for tenants that failed previously.

```bash
# For specific tenant (e.g., "abihan")
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_abihan&schema_name=abihan"

# Expected response:
{
  "success": true,
  "total_components": 8,
  "errors_count": 0,
  "results": [
    {"name": "rbac_permissions_seed", "status": "created", "message": "24 default permissions seeded"},
    {"name": "rbac_roles_seed", "status": "created", "message": "4 default roles seeded"},
    {"name": "rbac_role_permissions_0", "status": "created", "message": "Permissions assigned to admin"},
    {"name": "rbac_role_permissions_1", "status": "created", "message": "Permissions assigned to recruiter"},
    {"name": "rbac_role_permissions_2", "status": "created", "message": "Permissions assigned to billing_manager"},
    {"name": "rbac_role_permissions_3", "status": "created", "message": "Permissions assigned to viewer"},
    ...
  ]
}
```

### Step 5: Verify RBAC Data

```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
./verify_tenant_seeding.sh
```

**Expected Output**:
```
Permissions: 24 ✓ OK
Roles: 4 ✓ OK
Role Permissions: 40+ ✓ OK
Users: 1+ ✓ OK
User Roles: 1+ ✓ OK
```

---

## What to Expect for New Tenants

After completing all steps above, **new tenants** will automatically:

1. ✅ Get `role_permissions` table **with UNIQUE constraint**
2. ✅ Have permissions seeded (24 permissions)
3. ✅ Have roles seeded (4 roles)
4. ✅ Have role-permission assignments (Admin: 24, Recruiter: 13, Billing Manager: 3, Viewer: 3)
5. ✅ Have master data seeded (experience levels, education levels, industry types)
6. ✅ Have admin user created and assigned Admin role

**Logs you should see**:
```
[SIGNUP] Creating tables for tenant_SUBDOMAIN.SUBDOMAIN
[SIGNUP] Created 62 tables
[SIGNUP] Seeding RBAC data for tenant_SUBDOMAIN.SUBDOMAIN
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
[SIGNUP] RBAC seeding completed: 8 components
[SIGNUP]   [1] ✓ rbac_permissions_seed: created
[SIGNUP]   [2] ✓ rbac_roles_seed: created
[SIGNUP]   [3] ✓ rbac_fix_system_roles: updated
[SIGNUP]   [4] ✓ rbac_role_permissions_0: created    <-- NOW WORKING
[SIGNUP]   [5] ✓ rbac_role_permissions_1: created    <-- NOW WORKING
[SIGNUP]   [6] ✓ rbac_role_permissions_2: created    <-- NOW WORKING
[SIGNUP]   [7] ✓ rbac_role_permissions_3: created    <-- NOW WORKING
[SIGNUP]   [8] ✓ rbac_role_permissions_seed: created <-- NOW WORKING
[SIGNUP] Seeding master data for tenant_SUBDOMAIN.SUBDOMAIN
[SIGNUP] Master data seeding completed: 3 components
[SIGNUP]   [1] ✓ master_experience_levels: created
[SIGNUP]   [2] ✓ master_education_levels: created
[SIGNUP]   [3] ✓ master_industry_types: created
[SIGNUP] Copying admin user
[SIGNUP] Admin copy result: created
```

**All ✓ marks = Success!**

---

## Quick Command Reference

```bash
# 1. Add constraint to all existing tenants
curl -X POST http://localhost:8000/api/v1/migrations/fix-role-permission-constraint

# 2. Restart backend
sudo systemctl restart talentflow-backend

# 3. Re-seed RBAC for specific tenant (if needed)
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_abihan&schema_name=abihan"

# 4. Verify tenant
./verify_tenant_seeding.sh

# 5. Create new test tenant to confirm fix
# (Use frontend or API)
```

---

## SQL Verification

To manually check if constraint exists:

```sql
-- Connect to tenant database
psql -U postgres -d talentflow_trail

-- Set schema
SET search_path TO tenant_SUBDOMAIN, public;

-- Check constraint exists
SELECT
    conname as constraint_name,
    contype as constraint_type,
    pg_get_constraintdef(oid) as definition
FROM pg_constraint
WHERE conname = 'uq_role_permission';

-- Expected output:
-- constraint_name      | constraint_type | definition
-- uq_role_permission   | u               | UNIQUE (role_id, permission_id)
```

To check role-permission data:

```sql
-- Check role-permission counts
SELECT
    r.code as role,
    r.name,
    COUNT(rp.permission_id) as permission_count
FROM roles r
LEFT JOIN role_permissions rp ON r.id = rp.role_id
GROUP BY r.code, r.name
ORDER BY permission_count DESC;

-- Expected output:
-- role            | name            | permission_count
-- admin           | Admin           | 24
-- recruiter       | Recruiter       | 13
-- billing_manager | Billing Manager | 3
-- viewer          | Viewer          | 3
```

---

## Troubleshooting

### Error: "constraint already exists"

**Solution**: Constraint is already added, no action needed. Move to Step 3 (restart backend).

### Error: "could not create unique index"

**Cause**: Duplicate rows exist in `role_permissions` table.

**Solution**: The migration script automatically removes duplicates before adding constraint. If it still fails:

```sql
-- Manually remove duplicates
DELETE FROM role_permissions a USING role_permissions b
WHERE a.id > b.id
AND a.role_id = b.role_id
AND a.permission_id = b.permission_id;

-- Then run migration again
```

### RBAC seeding still fails after adding constraint

**Check**:
1. Did you restart the backend? (Model changes require restart)
2. Does the constraint exist in the tenant schema?
3. Are there any transaction errors in logs?

**Debug**:
```bash
# Check logs for exact error
tail -f /var/log/talentflow/backend.log

# Test endpoint with detailed output
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_SUBDOMAIN&schema_name=SUBDOMAIN"
```

---

## Summary of Changes

### Files Modified

1. **`app/models/rbac.py`** (lines 5, 95-97)
   - Added `UniqueConstraint` import
   - Added `__table_args__` to `RolePermission` class with unique constraint

2. **`app/routers/migrations.py`** (lines 6149-6297)
   - Added `/fix-role-permission-constraint` endpoint to add constraint to all tenants

3. **Created `add_role_permission_constraint.py`**
   - Standalone script to add constraint to all tenants

4. **Created `docs/ROLE_PERMISSION_CONSTRAINT_FIX.md`**
   - This comprehensive fix guide

### Database Changes

- Added `UNIQUE (role_id, permission_id)` constraint to `role_permissions` table in all tenant schemas
- Constraint name: `uq_role_permission`

---

## Before vs After

### Before Fix

```
[RBAC] Assigning permissions to role 1...
[RBAC] ✗ Error assigning permissions to role 1: there is no unique or exclusion constraint matching the ON CONFLICT specification
```

**Result**: 0 permissions assigned to roles, roles API returns empty array

### After Fix

```
[RBAC] Assigning permissions to role 1...
[RBAC] ✓ Permissions assigned to role 1
[RBAC] Assigning permissions to role 2...
[RBAC] ✓ Permissions assigned to role 2
[RBAC] Assigning permissions to role 3...
[RBAC] ✓ Permissions assigned to role 3
[RBAC] Assigning permissions to role 4...
[RBAC] ✓ Permissions assigned to role 4
```

**Result**: 43+ permissions assigned to 4 roles, roles API returns all roles with permissions

---

## Support

If you still encounter issues after following this guide:

1. Share the output of:
   ```bash
   curl -X POST http://localhost:8000/api/v1/migrations/fix-role-permission-constraint
   ```

2. Share logs from:
   ```bash
   tail -100 /var/log/talentflow/backend.log
   ```

3. Share output of:
   ```sql
   -- In tenant database
   \d role_permissions
   ```

This will help diagnose the issue.
