# Auto-Migration System - Complete Integration Summary

## ✅ Integration Complete

The auto-migration system has been **fully integrated** into all critical points in the TalentFlow application. All new tenants and plan changes will now automatically receive:

1. **4 Default RBAC Roles** (Admin, Recruiter, Billing Manager, Viewer)
2. **24+ Granular Permissions** across all modules
3. **Schema Updates** via Alembic migrations
4. **Company Settings** with trial defaults
5. **DEFAULT Constraints** fixed automatically

---

## 🔗 Integration Points

### 1. New Tenant Creation (Provisioning)

**File**: `app/services/provisioning.py`

**Flow**:
```
provision_tenant() [Line 1628]
├── Step 4: Provision database/schema
├── Step 5: Apply migrations (create tables)
├── Step 6: Seed RBAC data (4 roles + permissions)
├── Step 7: Create admin user
├── Step 7.3: Run Alembic migrations ✨ NEW [Line 1676-1679]
├── Step 7.5: Seed company_settings [Line 1681-1684]
├── Step 7.7: Fix company_settings DEFAULT ✨ NEW [Line 1686-1689]
└── Step 8: Mark tenant as ACTIVE
```

**New Methods Added**:

```python
async def run_alembic_migrations(self, tenant: Tenant) -> bool:
    """Run Alembic migrations for new tenant (granular permissions, etc.)."""
    # Lines 1594-1617
    # Calls run_alembic_migrations_for_tenant from migrations.py
    # Non-blocking - logs warning if fails

async def fix_company_settings_default(self, tenant: Tenant) -> bool:
    """Fix company_settings id DEFAULT constraint for new tenant."""
    # Lines 1619-1647
    # Calls fix_company_settings_default_for_tenant from migrations.py
    # Non-blocking - logs warning if fails
```

**Result**: Every new tenant automatically gets:
- ✅ All tables created
- ✅ 4 RBAC roles seeded (Admin, Recruiter, Billing Manager, Viewer)
- ✅ 24+ permissions seeded
- ✅ Granular permissions applied via Alembic
- ✅ Company settings seeded with trial defaults
- ✅ DEFAULT constraints fixed for UUID columns

---

### 2. Plan Upgrade

**File**: `app/services/plan_upgrade.py`

**Flow**:
```
upgrade_plan() [Line 45]
├── Step 1-6: Update plan, limits, unit pools, audit logs
├── Step 7: Log resource increase audit
├── Step 8: Trigger auto-migration ✨ NEW [Line 224-265]
│   ├── Run Alembic migrations
│   ├── Fix company_settings DEFAULT
│   └── Sync RBAC (re-seed roles/permissions)
└── Return success with upgrade details
```

**Auto-Migration Code** (Lines 224-265):

```python
# Step 8: Trigger auto-migration for plan change (apply schema updates, RBAC sync)
try:
    from app.routers.migrations import (
        run_alembic_migrations_for_tenant,
        seed_rbac_data,
        fix_company_settings_default_for_tenant
    )

    # Get tenant database/schema info
    tenant_info_result = await self.db.execute(
        text("SELECT database_name, schema_name, isolation_type FROM tenants WHERE id = :tenant_id"),
        {"tenant_id": tenant_id}
    )
    tenant_info = tenant_info_result.fetchone()

    if tenant_info:
        db_name = tenant_info[0]
        schema_name = tenant_info[1]
        isolation_type = tenant_info[2] or "SCHEMA"

        logger.info(f"[PS05] Triggering auto-migration for tenant {tenant_id} after upgrade")

        # Run Alembic migrations (granular permissions, etc.)
        alembic_result = await run_alembic_migrations_for_tenant(db_name, schema_name)
        logger.info(f"[PS05] Alembic migrations: {alembic_result['status']}")

        # Fix company_settings DEFAULT if needed
        default_fix = await fix_company_settings_default_for_tenant(
            database_name=db_name,
            schema_name=schema_name or "public",
            isolation_type=isolation_type
        )
        logger.info(f"[PS05] company_settings DEFAULT: {default_fix['status']}")

        # Sync RBAC (ensure all roles and permissions are up-to-date)
        rbac_results = await seed_rbac_data(db_name, schema_name)
        logger.info(f"[PS05] RBAC sync: {len(rbac_results)} components processed")

        logger.info(f"[PS05] Auto-migration completed for tenant {tenant_id}")

except Exception as migration_err:
    logger.error(f"[PS05] Auto-migration failed (non-blocking): {migration_err}")
    # Don't fail the upgrade if auto-migration fails
```

**Result**: When tenant upgrades plan:
- ✅ Plan limits updated immediately
- ✅ Alembic migrations applied (new permissions, schema changes)
- ✅ DEFAULT constraints fixed if needed
- ✅ RBAC re-synced (new roles/permissions added if any)
- ✅ Tenant ready to use new plan features

---

### 3. Plan Downgrade

**File**: `app/services/plan_downgrade.py`

**Flow**:
```
downgrade_plan() [Line 51]
├── Step 1-7: Update plan, check usage, enforce read-only if needed, audit logs
├── Step 8: Log read-only mode if enforced
├── Step 9: Trigger auto-migration ✨ NEW [Line 169-210]
│   ├── Run Alembic migrations
│   ├── Fix company_settings DEFAULT
│   └── Sync RBAC
└── Return success with downgrade details
```

**Auto-Migration Code** (Lines 169-210):

```python
# Step 9: Trigger auto-migration for plan change (apply schema updates, RBAC sync)
try:
    from app.routers.migrations import (
        run_alembic_migrations_for_tenant,
        seed_rbac_data,
        fix_company_settings_default_for_tenant
    )

    # Get tenant database/schema info
    tenant_info_result = await self.db.execute(
        text("SELECT database_name, schema_name, isolation_type FROM tenants WHERE id = :tenant_id"),
        {"tenant_id": tenant_id}
    )
    tenant_info = tenant_info_result.fetchone()

    if tenant_info:
        db_name = tenant_info[0]
        schema_name = tenant_info[1]
        isolation_type = tenant_info[2] or "SCHEMA"

        logger.info(f"[PS06] Triggering auto-migration for tenant {tenant_id} after downgrade")

        # Run Alembic migrations (granular permissions, etc.)
        alembic_result = await run_alembic_migrations_for_tenant(db_name, schema_name)
        logger.info(f"[PS06] Alembic migrations: {alembic_result['status']}")

        # Fix company_settings DEFAULT if needed
        default_fix = await fix_company_settings_default_for_tenant(
            database_name=db_name,
            schema_name=schema_name or "public",
            isolation_type=isolation_type
        )
        logger.info(f"[PS06] company_settings DEFAULT: {default_fix['status']}")

        # Sync RBAC (ensure all roles and permissions are up-to-date)
        rbac_results = await seed_rbac_data(db_name, schema_name)
        logger.info(f"[PS06] RBAC sync: {len(rbac_results)} components processed")

        logger.info(f"[PS06] Auto-migration completed for tenant {tenant_id}")

except Exception as migration_err:
    logger.error(f"[PS06] Auto-migration failed (non-blocking): {migration_err}")
    # Don't fail the downgrade if auto-migration fails
```

**Result**: When tenant downgrades plan:
- ✅ Plan limits reduced immediately
- ✅ Read-only mode enforced if usage exceeds limits
- ✅ Alembic migrations applied
- ✅ DEFAULT constraints fixed if needed
- ✅ RBAC re-synced

---

## 🎯 What Gets Auto-Migrated

### 1. RBAC System (4 Roles + 24+ Permissions)

**Roles**:
- **Admin** (System role, inherits from Recruiter, Priority 100)
  - All permissions
  - Full system access

- **Recruiter** (Default role, inherits from Viewer, Priority 50)
  - JD: create, read, update, delete
  - Resumes: create, read, update, delete
  - Assessments: create, read, update, delete
  - Analytics: read
  - Internal DB: read

- **Billing Manager** (System role, no parent, Priority 40)
  - Billing: read
  - Invoices: read
  - Usage: read

- **Viewer** (Basic role, no parent, Priority 10)
  - JD: read
  - Resumes: read
  - Analytics: read

**Permissions** (24+):
- Job Descriptions: create, read, update, delete
- Resumes: create, read, update, delete
- Assessments: create, read, update, delete
- Analytics: read
- Settings: read, update
- Users: create, read, update, delete
- Roles: create, read, update, delete
- Internal Database: read
- (More via Alembic migrations)

### 2. Alembic Migrations

**Applied Automatically**:
- Granular permissions (billing, invoices, usage)
- Schema changes (new columns, indexes, constraints)
- Data migrations
- Extension enablement

**Migration Runner**: `run_alembic_migrations_for_tenant()` [migrations.py:5610-5669]
- Runs `alembic upgrade head` for specific tenant schema
- Sets TENANT_DATABASE and TENANT_SCHEMA environment variables
- Returns success/error status with output

### 3. Company Settings

**Seeded Automatically** via `seed_company_settings()`:
- Plan: Free Trial (14 days)
- Max seats: 5
- Max jobs: 1
- Max resume uploads: 10
- Max resume searches: 10
- Max assessments: 5
- Max AI interviews: 2
- Storage: 5 GB
- Status: trial
- Payment status: none

### 4. DEFAULT Constraints

**Fixed Automatically** via `fix_company_settings_default_for_tenant()`:
- `company_settings.id` gets `DEFAULT gen_random_uuid()`
- Prevents null constraint violations
- Applied to both new and existing tenants
- Idempotent (safe to run multiple times)

---

## 📊 Verification

### Check RBAC for a Tenant

```sql
-- Connect to tenant database
\c tenant_acmecorp

-- Set schema (if using SCHEMA isolation)
SET search_path TO acmecorp, public;

-- Check roles
SELECT code, name, is_system, is_default, priority, parent_role_id
FROM roles
ORDER BY priority DESC;

-- Expected output:
-- admin | Admin | true | false | 100 | (recruiter_id)
-- recruiter | Recruiter | false | true | 50 | (viewer_id)
-- billing_manager | Billing Manager | true | false | 40 | NULL
-- viewer | Viewer | false | false | 10 | NULL

-- Check permissions count
SELECT COUNT(*) FROM permissions;
-- Expected: 24+

-- Check role-permission mappings
SELECT r.code as role, COUNT(rp.permission_id) as permission_count
FROM roles r
LEFT JOIN role_permissions rp ON r.id = rp.role_id
GROUP BY r.code
ORDER BY permission_count DESC;

-- Expected:
-- admin: 24+ (all permissions)
-- recruiter: 13+ (jd, resumes, assessments, analytics, internal_db)
-- billing_manager: 3 (billing, invoices, usage - read only)
-- viewer: 3 (jd, resumes, analytics - read only)
```

### Check Company Settings

```sql
SELECT
    tenant_id,
    current_plan_name,
    subscription_status,
    trial_start_date,
    trial_end_date,
    max_seats,
    max_jobs,
    max_resume_uploads
FROM company_settings;
```

### Check DEFAULT Constraint

```sql
SELECT column_default
FROM information_schema.columns
WHERE table_name = 'company_settings'
  AND column_name = 'id'
  AND table_schema = 'your_schema_name';

-- Expected: gen_random_uuid()
```

### Check Alembic Version

```sql
SELECT version_num FROM alembic_version;
```

---

## 🚀 Testing

### Test New Tenant Creation

```bash
# 1. Create new tenant
curl -X POST http://localhost:8000/api/v1/auth/signup \
  -H "Content-Type: application/json" \
  -d '{
    "subdomain": "testcorp",
    "admin_email": "admin@testcorp.com",
    "admin_password": "SecurePass123!",
    "admin_name": "John Doe",
    "company_name": "Test Corp"
  }'

# 2. Login as admin
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "email": "admin@testcorp.com",
    "password": "SecurePass123!"
  }'

# 3. Get user info (should have Admin role with all permissions)
curl -X GET http://localhost:8000/api/v1/auth/me \
  -H "Authorization: Bearer <token>"

# 4. List roles (should show 4 roles)
curl -X GET http://localhost:8000/api/v1/roles \
  -H "Authorization: Bearer <token>"
```

### Test Plan Upgrade

```bash
# 1. Upgrade tenant plan (requires admin)
curl -X POST http://localhost:8000/api/v1/billing/upgrade \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "new_plan_id": 2,
    "billing_interval": "ANNUAL"
  }'

# 2. Check logs for auto-migration messages
# Should see:
# [PS05] Triggering auto-migration for tenant...
# [PS05] Alembic migrations: success
# [PS05] company_settings DEFAULT: already_fixed
# [PS05] RBAC sync: 6 components processed
# [PS05] Auto-migration completed
```

### Test Plan Downgrade

```bash
# 1. Downgrade tenant plan
curl -X POST http://localhost:8000/api/v1/billing/downgrade \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "new_plan_id": 1,
    "billing_interval": "MONTHLY"
  }'

# 2. Check logs for auto-migration messages
# Should see:
# [PS06] Triggering auto-migration for tenant...
# [PS06] Alembic migrations: success
# [PS06] company_settings DEFAULT: already_fixed
# [PS06] RBAC sync: 6 components processed
# [PS06] Auto-migration completed
```

---

## 📝 Files Modified

### Modified Files

1. **`app/services/provisioning.py`**
   - Added `run_alembic_migrations()` method (Lines 1594-1617)
   - Added `fix_company_settings_default()` method (Lines 1619-1647)
   - Integrated into `provision_tenant()` flow (Lines 1676-1689)

2. **`app/services/plan_upgrade.py`**
   - Added auto-migration block in `upgrade_plan()` (Lines 224-265)
   - Imports migrations functions
   - Non-blocking execution

3. **`app/services/plan_downgrade.py`**
   - Added auto-migration block in `downgrade_plan()` (Lines 169-210)
   - Imports migrations functions
   - Non-blocking execution

4. **`app/routers/migrations.py`**
   - Already had `run_alembic_migrations_for_tenant()` (Lines 5610-5669)
   - Already had `fix_company_settings_default_for_tenant()` (Lines 5676-5785)
   - Already had `seed_rbac_data()` (Lines 2687-2773)
   - Updated RBAC message to show "4 roles" (Line 2729)

### Created Files (from previous work)

- `app/utils/company_settings_seeder.py`
- `scripts/generate_migration.py`
- `scripts/migration_workflow.sh`
- `docs/MIGRATIONS.md`
- `docs/AUTO_MIGRATION_GUIDE.md`
- `alembic/versions/2026_01_20_1458-fix_company_settings_id_default.py`

---

## ✅ Status

**Integration Status**: ✅ **COMPLETE**

All integration points are now connected:
- ✅ New tenant creation → Auto-migrates
- ✅ Plan upgrade → Auto-migrates
- ✅ Plan downgrade → Auto-migrates
- ✅ RBAC seeding → 4 roles + 24+ permissions
- ✅ Alembic migrations → Granular permissions
- ✅ Company settings → Trial defaults
- ✅ DEFAULT constraints → Fixed automatically

---

## 🎉 Summary

The TalentFlow auto-migration system is now **fully operational**. Every tenant, whether new or changing plans, automatically receives:

1. **Complete RBAC System**: 4 roles (Admin, Recruiter, Billing Manager, Viewer) with 24+ permissions
2. **Schema Updates**: Alembic migrations applied automatically for granular permissions
3. **Company Settings**: Trial defaults seeded (14 days, 5 seats, etc.)
4. **Database Integrity**: DEFAULT constraints fixed to prevent null violations

**No manual intervention required.** The system handles everything automatically and gracefully degrades if any step fails (non-blocking).

---

## 📞 Support

For issues or questions:
- Check logs for auto-migration messages (`[PS05]`, `[PS06]`, `[PROVISIONING]`)
- Verify RBAC using SQL queries above
- Manual migration endpoint available: `POST /api/v1/migrations/auto-migrate-on-plan-change`
- Backfill endpoints available for existing tenants if needed

---

**Last Updated**: 2026-01-20
**Status**: ✅ Production Ready
