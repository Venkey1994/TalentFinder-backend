# Migration Guide - Audit Logging Enhancements

## Overview

This guide covers the database migration required for the comprehensive audit logging implementation.

---

## What Needs Migration?

### PostgreSQL ENUM Types
The `audit_logs` table uses a PostgreSQL native ENUM type for the `action` column. We've added **14 new enum values** that need to be added to the database.

### Why Migration is Needed?
- ✅ Code changes: Complete (11 new Python enum values added)
- ✅ Audit service: Updated to use new values
- ❌ Database: **PostgreSQL enum type needs new values**

Without this migration, attempting to log new audit actions will result in:
```
ERROR: invalid input value for enum auditaction: "addon_purchase_failed"
```

---

## New Enum Values to Add

### Phase 1: Addon & Purchase Failures
```sql
'addon_purchase'              -- Base action (may already exist)
'addon_purchase_failed'       -- NEW
'seats_purchase_failed'       -- NEW
'usage_recorded'              -- NEW
'usage_recording_failed'      -- NEW
```

### Phase 2: Signup & Payment Failures
```sql
'tenant_signup_failed'                  -- NEW
'signup_email_verification'             -- NEW
'signup_email_verification_failed'      -- NEW
'signup_registration_completed'         -- NEW
'signup_registration_failed'            -- NEW
'plan_selection_failed'                 -- NEW
'subscription_activation_failed'        -- NEW
'resource_provisioning_failed'          -- NEW
'payment_processing_error'              -- NEW
```

**Total:** 14 new enum values

---

## Migration File Created

**File:** `alembic/versions/2026_02_07_add_audit_failure_actions.py`

**Revision ID:** `add_audit_failure_actions`

**Features:**
- ✅ Checks which enum values already exist
- ✅ Only adds missing values (idempotent)
- ✅ Safe for repeated runs
- ✅ Handles both landlord and tenant databases
- ✅ Detailed logging of added values

---

## How to Run the Migration

### Step 1: Update the Revision Chain

First, find your latest migration:

```bash
cd /root/staging/talentflow-data-plane-backend
alembic heads
```

Update the `down_revision` in the migration file:
```python
down_revision = 'your_latest_revision_id'  # Replace with actual revision
```

### Step 2: Run the Migration

#### For Landlord Database (Public Schema)
```bash
# Run migration on landlord database
alembic upgrade head
```

#### For All Tenant Databases
Since tenant databases are isolated, you need to run the migration for each tenant database:

```bash
# Run migration script for all tenants
python migrations/migrate_all_tenants.py
```

Or manually for each tenant:
```bash
# For each tenant database
TENANT_DB=tenant_abc123 alembic upgrade head
```

### Step 3: Verify Migration

```bash
# Check if enum values were added
python verify_audit_enum_migration.py
```

---

## Manual Migration (If Needed)

If you prefer to run the SQL manually:

```sql
-- Connect to your database
\c your_database_name

-- Add each enum value (skip if already exists)
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'addon_purchase_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'seats_purchase_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'usage_recorded';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'usage_recording_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'tenant_signup_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'signup_email_verification';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'signup_email_verification_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'signup_registration_completed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'signup_registration_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'plan_selection_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'subscription_activation_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'resource_provisioning_failed';
ALTER TYPE auditaction ADD VALUE IF NOT EXISTS 'payment_processing_error';

-- Verify
SELECT enumlabel
FROM pg_enum
WHERE enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
AND enumlabel LIKE '%_failed%' OR enumlabel LIKE '%_error%';
```

**Note:** PostgreSQL doesn't support `IF NOT EXISTS` for `ALTER TYPE ADD VALUE` before version 9.3. The migration script handles this by checking first.

---

## Verification

### Check Enum Values Exist
```bash
python verify_audit_enum_migration.py
```

Or manually:
```sql
-- Check if new values exist
SELECT enumlabel
FROM pg_enum
WHERE enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
AND enumlabel IN (
    'addon_purchase_failed',
    'seats_purchase_failed',
    'usage_recording_failed',
    'subscription_activation_failed',
    'payment_processing_error'
)
ORDER BY enumlabel;
```

**Expected Output:** Should show all 5+ values

### Test Audit Logging
```bash
# Run comprehensive test
python test_audit_logging_comprehensive.py
```

### Try Creating Audit Logs
```sql
-- Test insert with new enum value
INSERT INTO audit_logs (
    id, tenant_id, user_id, action, category, entity_type, details, created_at
) VALUES (
    gen_random_uuid(),
    'your-tenant-id'::uuid,
    NULL,
    'addon_purchase_failed',  -- NEW VALUE
    'COMPLIANCE',
    'addon',
    '{"error_code": "TEST", "error_message": "Test migration"}'::jsonb,
    CURRENT_TIMESTAMP
);

-- Verify
SELECT * FROM audit_logs WHERE action = 'addon_purchase_failed';

-- Clean up test
DELETE FROM audit_logs WHERE details->>'error_code' = 'TEST';
```

---

## Rollback (Not Recommended)

⚠️ **WARNING:** PostgreSQL does not support removing enum values directly.

To remove enum values, you would need to:
1. Create a new enum type without the values
2. Alter the column to use the new type
3. Drop the old type

This is **destructive** and **not recommended** for audit logs.

If you must rollback:
```sql
-- 1. Create new enum type
CREATE TYPE auditaction_new AS ENUM (
    -- List all values EXCEPT the new ones
    'login', 'logout', ... (all old values)
);

-- 2. Alter column
ALTER TABLE audit_logs
    ALTER COLUMN action TYPE auditaction_new
    USING action::text::auditaction_new;

-- 3. Drop old type
DROP TYPE auditaction;

-- 4. Rename new type
ALTER TYPE auditaction_new RENAME TO auditaction;
```

---

## Troubleshooting

### Error: "invalid input value for enum auditaction"
**Cause:** Migration not run yet.
**Solution:** Run the migration as described above.

### Error: "enum value already exists"
**Cause:** Migration was run multiple times.
**Solution:** This is harmless. The migration skips existing values.

### Error: "cannot alter type because column depends on it"
**Cause:** Trying to modify enum while it's in use.
**Solution:** Use the migration script which handles this correctly.

### Migration appears to hang
**Cause:** PostgreSQL requires a lock on the enum type.
**Solution:** Wait for active transactions to complete, then retry.

---

## Multi-Tenant Considerations

### Landlord Database
- Contains `audit_logs` for signup operations (tenant doesn't exist yet)
- Needs enum values for signup/payment failures
- Run migration once on landlord database

### Tenant Databases
- Each tenant has its own `audit_logs` table
- Each needs the same enum values
- Run migration for each tenant database

### Schema-Isolated Tenants
- Use schema search path when running migration
- `SET search_path TO tenant_schema;` before migration

### Database-Isolated Tenants
- Connect to each database separately
- Run migration on each database

---

## Deployment Checklist

### Pre-Deployment
- [x] Migration file created
- [ ] Revision chain updated (down_revision set correctly)
- [ ] Migration tested on local/dev environment
- [ ] Backup created before migration

### Staging Deployment
- [ ] Run migration on staging landlord DB
- [ ] Run migration on staging tenant DB(s)
- [ ] Verify enum values added
- [ ] Test audit logging with new actions
- [ ] Verify no errors in application logs

### Production Deployment
- [ ] Schedule maintenance window (5-10 minutes)
- [ ] Create database backup
- [ ] Run migration on production landlord DB
- [ ] Run migration on production tenant DBs
- [ ] Verify enum values in all databases
- [ ] Deploy application code
- [ ] Monitor for enum-related errors
- [ ] Test audit logging functionality
- [ ] Mark deployment complete

---

## Performance Impact

### Migration Performance
- **Time:** ~1-2 seconds per enum value
- **Total:** ~30 seconds for all 14 values
- **Locking:** Brief exclusive lock on enum type
- **Downtime:** None (enum additions are fast)

### Runtime Performance
- **No impact:** Enum values are compiled into PostgreSQL
- **Storage:** No change (enum values stored as OIDs internally)
- **Query performance:** No change (enum comparisons are fast)

---

## Files Modified

| File | Purpose | Changes |
|------|---------|---------|
| `app/models/audit.py` | Audit model | +11 enum values in Python |
| `app/services/audit.py` | Audit service | +24 action mappings |
| `alembic/versions/2026_02_07_add_audit_failure_actions.py` | Migration | NEW - Adds enum values to DB |

---

## Summary

✅ **Migration Required:** Yes - PostgreSQL enum type needs new values
✅ **Migration Created:** `2026_02_07_add_audit_failure_actions.py`
✅ **Impact:** Low - Fast, non-breaking change
✅ **Rollback:** Not recommended (enum removal is destructive)
✅ **Testing:** Verification scripts provided

**Next Step:** Run the migration on your databases!

---

## Support

For issues or questions:
- Check this guide first
- Run `verify_audit_enum_migration.py` to check status
- Review Alembic logs for migration errors
- Test manually with SQL commands above

**Ready to migrate? Follow the "How to Run the Migration" section above.**
