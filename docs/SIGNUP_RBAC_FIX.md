# RBAC Seeding Fix for Signup Flow

## Problem Identified

When creating new tenants through the **signup flow** (`/complete-registration` endpoint), RBAC data (roles and permissions) was **NOT being seeded**.

### Root Cause

There are **TWO different provisioning paths** in TalentFlow:

1. **Direct Provisioning** (via `ProvisioningService.provision_tenant()`)
   - Used by: `/api/v1/auth/signup` endpoint
   - Status: ✅ **Already fixed** - calls `seed_rbac_data()` and `seed_master_data()`

2. **Signup Flow** (via `/complete-registration` endpoint)
   - Used by: Frontend signup after email verification
   - Status: ❌ **WAS BROKEN** - only called `run_migrations()`, never seeded RBAC/master data
   - File: `app/routers/signup.py` lines 606-635

### Evidence from Your Logs

Your logs showed `[SIGNUP]` prefix, indicating the signup flow was used:
```
[SIGNUP] Creating tables for tenant_abihan.abihan
[SIGNUP] Created 62 tables
[SIGNUP] Admin copy result: created - Admin user abishekd@xmediasolutions.in copied
```

**Missing**: No `[SIGNUP] Seeding RBAC data...` or `[SIGNUP] Seeding master data...` logs.

---

## Fix Applied

### File: `app/routers/signup.py`

**Added** RBAC and master data seeding steps **after table creation** (lines 619-651):

```python
# STEP 1.5: Seed RBAC data (permissions, roles, role-permissions)
print(f"[SIGNUP] Seeding RBAC data for {database_name}.{schema_name}")
try:
    rbac_results = await seed_rbac_data(database_name, schema_name)
    print(f"[SIGNUP] RBAC seeding completed: {len(rbac_results)} components")
    for idx, r in enumerate(rbac_results):
        if hasattr(r, 'status') and hasattr(r, 'name'):
            status_icon = "✓" if r.status != "error" else "✗"
            print(f"[SIGNUP]   [{idx+1}] {status_icon} {r.name}: {r.status}")
            if hasattr(r, 'message'):
                print(f"[SIGNUP]       {r.message}")
    logger.info(f"RBAC seeded for tenant {subdomain}: {len(rbac_results)} components")
except Exception as e:
    print(f"[SIGNUP] Error seeding RBAC data: {e}")
    logger.error(f"Error seeding RBAC data for tenant {subdomain}: {e}")
    traceback.print_exc()
    # Continue anyway - RBAC can be seeded manually later

# STEP 1.6: Seed master data (experience levels, education levels, etc.)
print(f"[SIGNUP] Seeding master data for {database_name}.{schema_name}")
try:
    master_results = await seed_master_data(database_name, schema_name)
    print(f"[SIGNUP] Master data seeding completed: {len(master_results)} components")
    for idx, r in enumerate(master_results):
        if hasattr(r, 'status') and hasattr(r, 'name'):
            status_icon = "✓" if r.status != "error" else "✗"
            print(f"[SIGNUP]   [{idx+1}] {status_icon} {r.name}: {r.status}")
    logger.info(f"Master data seeded for tenant {subdomain}: {len(master_results)} components")
except Exception as e:
    print(f"[SIGNUP] Error seeding master data: {e}")
    logger.error(f"Error seeding master data for tenant {subdomain}: {e}")
    # Continue anyway - master data can be seeded manually later
```

---

## Verification Steps

### Step 1: Restart Backend Server

**IMPORTANT**: The code changes require a backend restart to take effect.

```bash
# If using systemd/supervisor
sudo systemctl restart talentflow-backend

# If running manually
# Stop the current process (Ctrl+C)
# Then restart:
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
source venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Step 2: Check Existing Tenant (abihan)

Run the verification script for the tenant you just created:

```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
./verify_tenant_seeding.sh
```

**OR** run SQL directly:

```bash
psql -U postgres -d talentflow_trail
```

```sql
-- Find the tenant's schema name
SELECT id, subdomain, database_name, schema_name
FROM tenants
WHERE subdomain = 'abihan';

-- Set search path to tenant's schema
SET search_path TO abihan, public;  -- Or whatever schema_name is

-- Check RBAC data
SELECT 'Permissions' as table_name, COUNT(*) as count FROM permissions
UNION ALL
SELECT 'Roles', COUNT(*) FROM roles
UNION ALL
SELECT 'Role Permissions', COUNT(*) FROM role_permissions
UNION ALL
SELECT 'Users', COUNT(*) FROM users
UNION ALL
SELECT 'User Roles', COUNT(*) FROM user_roles;
```

**Expected Results**:
- Permissions: 24+ ✓
- Roles: 4 ✓
- Role Permissions: 40+ ✓
- Users: 1+ ✓
- User Roles: 1+ ✓

**If all are 0**: RBAC was NOT seeded (this is expected for existing tenant "abihan" - see backfill below)

### Step 3: Test with New Tenant

Create a **brand new tenant** after restarting the backend:

```bash
# Use your frontend signup flow or API
curl -X POST http://localhost:8000/api/v1/signup/register \
  -H "Content-Type: application/json" \
  -d '{
    "company_name": "Test Company",
    "subdomain": "testcorp2",
    "email": "admin@testcorp2.com",
    "full_name": "Test Admin",
    "password": "SecurePass123!",
    "terms_accepted": true,
    "privacy_accepted": true,
    "plan_id": 1
  }'

# Then verify email and complete registration
# ...
```

**Watch the backend logs** for the new logging:

```
[SIGNUP] Creating tables for tenant_testcorp2.testcorp2
[SIGNUP] Created 62 tables
[SIGNUP] Seeding RBAC data for tenant_testcorp2.testcorp2
[SIGNUP] RBAC seeding completed: 6 components
[SIGNUP]   [1] ✓ rbac_permissions_seed: created
[SIGNUP]       24 default permissions seeded
[SIGNUP]   [2] ✓ rbac_roles_seed: created
[SIGNUP]       4 default roles seeded (Admin, Recruiter, Billing Manager, Viewer)
[SIGNUP]   [3] ✓ rbac_fix_system_roles: updated
[SIGNUP]       Made recruiter and viewer roles editable
[SIGNUP]   [4] ✓ rbac_role_permissions_seed: created
[SIGNUP]       Role permissions assigned (Admin: 24, Recruiter: 13, Billing Manager: 3, Viewer: 3)
[SIGNUP] Seeding master data for tenant_testcorp2.testcorp2
[SIGNUP] Master data seeding completed: 3 components
[SIGNUP]   [1] ✓ master_experience_levels: created
[SIGNUP]   [2] ✓ master_education_levels: created
[SIGNUP]   [3] ✓ master_industry_types: created
[SIGNUP] Copying admin user admin@testcorp2.com
[SIGNUP] Admin copy result: created - Admin user copied to users table
```

**If you see this**: ✅ RBAC seeding is now working!

---

## Backfill Existing Tenants (IMPORTANT!)

Tenants created **before this fix** (like "abihan") will have **0 roles** because RBAC was never seeded.

### Option 1: Manual Seeding via Test Endpoint

```bash
# Seed RBAC for a specific tenant
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_abihan&schema_name=abihan"

# Response will show detailed results:
{
  "success": true,
  "total_components": 6,
  "errors_count": 0,
  "results": [
    {"name": "rbac_permissions_seed", "status": "created", "message": "24 default permissions seeded"},
    {"name": "rbac_roles_seed", "status": "created", "message": "4 default roles seeded"},
    ...
  ]
}
```

### Option 2: Bulk Backfill All Tenants

Create a backfill endpoint (add to `app/routers/migrations.py`):

```python
@router.post("/backfill-all-rbac")
async def backfill_rbac_for_all_tenants(db: AsyncSession = Depends(get_db)):
    """Backfill RBAC data for all active tenants missing it."""
    from sqlalchemy import text

    # Get all active tenants
    result = await db.execute(text("""
        SELECT id, subdomain, database_name, schema_name
        FROM tenants
        WHERE status = 'ACTIVE'
        ORDER BY created_at ASC
    """))
    tenants = result.fetchall()

    results = []
    for tenant_id, subdomain, db_name, schema_name in tenants:
        print(f"\n[BACKFILL] Processing tenant: {subdomain} ({tenant_id})")

        try:
            # Check if RBAC already exists
            from app.database import create_async_engine
            from app.config import settings

            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{db_name}"
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Check if roles exist
                check_result = await conn.execute(text("SELECT COUNT(*) FROM roles"))
                role_count = check_result.scalar()

                if role_count >= 4:
                    print(f"[BACKFILL] {subdomain}: Already has {role_count} roles, skipping")
                    results.append({
                        "tenant_id": str(tenant_id),
                        "subdomain": subdomain,
                        "status": "skipped",
                        "reason": f"Already has {role_count} roles"
                    })
                    continue

                # Seed RBAC
                print(f"[BACKFILL] {subdomain}: Seeding RBAC (currently {role_count} roles)")
                rbac_results = await seed_rbac_data(db_name, schema_name)

                # Seed master data
                master_results = await seed_master_data(db_name, schema_name)

                errors = [r for r in (rbac_results + master_results) if r.status == "error"]

                results.append({
                    "tenant_id": str(tenant_id),
                    "subdomain": subdomain,
                    "status": "success" if not errors else "partial",
                    "rbac_components": len(rbac_results),
                    "master_components": len(master_results),
                    "errors": [{"name": e.name, "message": e.message} for e in errors] if errors else []
                })

                print(f"[BACKFILL] {subdomain}: ✓ Completed (errors: {len(errors)})")

            await engine.dispose()

        except Exception as e:
            print(f"[BACKFILL] {subdomain}: ✗ Error: {e}")
            results.append({
                "tenant_id": str(tenant_id),
                "subdomain": subdomain,
                "status": "error",
                "error": str(e)
            })

    successful = sum(1 for r in results if r["status"] == "success")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    failed = sum(1 for r in results if r["status"] == "error")

    return {
        "total": len(tenants),
        "successful": successful,
        "skipped": skipped,
        "failed": failed,
        "results": results
    }
```

Then run:

```bash
curl -X POST http://localhost:8000/api/v1/migrations/backfill-all-rbac
```

### Option 3: Manual SQL for Single Tenant

If you need to backfill just one tenant (like "abihan") manually:

```bash
psql -U postgres -d talentflow_trail -c "SET search_path TO abihan, public;" -f - <<EOF
-- Run the RBAC seeding SQL directly
-- (copy from app/routers/migrations.py constants: RBAC_SEED_PERMISSIONS, RBAC_SEED_ROLES, etc.)
\i /path/to/rbac_seed.sql
EOF
```

---

## Summary

### What Was Fixed

✅ **Signup flow** now seeds RBAC data automatically
✅ **Provisioning flow** already had RBAC seeding (from previous fix)
✅ **Detailed logging** shows exactly what's being seeded
✅ **Test endpoint** available for manual seeding
✅ **Verification scripts** created for quick checks

### What You Need to Do

1. **Restart backend server** (code changes require restart)
2. **Backfill existing tenants** using test endpoint or backfill endpoint
3. **Test new tenant creation** to confirm it works
4. **Verify "abihan" tenant** has RBAC data after backfill

### Quick Commands

```bash
# 1. Restart backend
sudo systemctl restart talentflow-backend

# 2. Backfill existing tenant "abihan"
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_abihan&schema_name=abihan"

# 3. Verify
./verify_tenant_seeding.sh

# 4. Create new test tenant
# (Use frontend or API)
```

---

## Expected Logs After Fix

When you create a new tenant after restarting, you should see:

```
[SIGNUP] Creating tables for tenant_SUBDOMAIN.SUBDOMAIN
[SIGNUP] Created 62 tables
[SIGNUP] Seeding RBAC data for tenant_SUBDOMAIN.SUBDOMAIN
[SIGNUP] RBAC seeding completed: 6 components
[SIGNUP]   [1] ✓ rbac_permissions_seed: created
[SIGNUP]       24 default permissions seeded
[SIGNUP]   [2] ✓ rbac_roles_seed: created
[SIGNUP]       4 default roles seeded (Admin, Recruiter, Billing Manager, Viewer)
[SIGNUP]   [3] ✓ rbac_fix_system_roles: updated
[SIGNUP]   [4] ✓ rbac_role_permissions_seed: created
[SIGNUP] Seeding master data for tenant_SUBDOMAIN.SUBDOMAIN
[SIGNUP] Master data seeding completed: 3 components
[SIGNUP]   [1] ✓ master_experience_levels: created
[SIGNUP]   [2] ✓ master_education_levels: created
[SIGNUP]   [3] ✓ master_industry_types: created
[SIGNUP] Copying admin user
[SIGNUP] Admin copy result: created
```

If you see this, **RBAC seeding is working!** ✅

---

## Files Modified

1. **`app/routers/signup.py`** (lines 608-651)
   - Added `seed_rbac_data()` call after table creation
   - Added `seed_master_data()` call after RBAC seeding
   - Added detailed logging for each component

2. **Created verification tools**:
   - `check_tenant_rbac.sql` - SQL verification script
   - `verify_tenant_seeding.sh` - Bash verification script
   - `docs/SIGNUP_RBAC_FIX.md` - This documentation

---

## Support

If you still see 0 roles after:
1. Restarting backend
2. Creating new tenant
3. Checking logs

Then share:
- Full backend logs from tenant creation
- Output of `./verify_tenant_seeding.sh`
- Output of test endpoint: `curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_SUBDOMAIN&schema_name=SUBDOMAIN"`
