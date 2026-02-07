# ⚠️ MIGRATION REQUIRED - READ THIS FIRST

## Critical Information

**Before deploying the audit logging code changes, you MUST run a database migration.**

---

## Why Migration is Needed?

Your `audit_logs` table uses PostgreSQL native ENUM types for the `action` column. We've added **14 new enum values** for comprehensive failure logging.

**Without this migration, the application will crash with:**
```
ERROR: invalid input value for enum auditaction: "addon_purchase_failed"
```

---

## Quick Start

### 1. Check Current Status
```bash
cd /root/staging/talentflow-data-plane-backend
python verify_audit_enum_migration.py
```

**If all checks pass:** ✅ You're good to deploy!
**If checks fail:** ⬇️ Continue to step 2

### 2. Run the Migration

#### Update Revision Chain
```bash
# Find your latest migration
alembic heads

# Edit the migration file
nano alembic/versions/2026_02_07_add_audit_failure_actions.py

# Update this line:
down_revision = 'your_latest_revision_id'  # Replace with actual revision
```

#### Run Migration
```bash
# Run on landlord database
alembic upgrade head

# For tenant databases (if using multi-tenant isolation)
# Run for each tenant database or use your migration script
```

### 3. Verify Migration
```bash
python verify_audit_enum_migration.py
```

**Expected:** All checks should pass ✅

---

## What Gets Added?

### New Enum Values (14 total)

**Phase 1 - Addon/Purchase Failures:**
- `addon_purchase_failed`
- `seats_purchase_failed`
- `usage_recording_failed`
- `usage_recorded`
- `addon_purchase`

**Phase 2 - Signup/Payment Failures:**
- `tenant_signup_failed`
- `signup_email_verification`
- `signup_email_verification_failed`
- `signup_registration_completed`
- `signup_registration_failed`
- `plan_selection_failed`
- `subscription_activation_failed`
- `resource_provisioning_failed`
- `payment_processing_error`

---

## Migration Impact

| Aspect | Impact |
|--------|--------|
| **Downtime** | None - enum additions are fast |
| **Duration** | ~30 seconds for all 14 values |
| **Rollback** | Not recommended (destructive) |
| **Risk** | Very Low - additive change only |
| **Reversibility** | Difficult (enum removal requires type recreation) |

---

## Deployment Order

**CRITICAL:** Follow this order:

1. ✅ **Run database migration FIRST**
2. ✅ **Verify migration succeeded**
3. ✅ **Deploy application code**

**DO NOT deploy code before migration!**

---

## Quick Migration (Manual)

If you prefer SQL over Alembic:

```sql
-- Connect to database
\c your_database_name

-- Add enum values (one transaction is fine)
BEGIN;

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

COMMIT;

-- Verify
SELECT enumlabel FROM pg_enum
WHERE enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
AND enumlabel LIKE '%_failed%';
```

---

## Troubleshooting

### "invalid input value for enum auditaction"
**Cause:** Migration not run
**Fix:** Run the migration

### "enum value already exists"
**Cause:** Migration run twice (harmless)
**Fix:** None needed, this is safe

### Application crashes after deployment
**Cause:** Migration not run before code deployment
**Fix:**
1. Rollback code deployment
2. Run migration
3. Redeploy code

---

## Documentation

For detailed information, see:
- **Migration Guide:** `MIGRATION_GUIDE_AUDIT_LOGGING.md`
- **Audit Implementation:** `COMPLETE_AUDIT_LOGGING_IMPLEMENTATION.md`
- **Phase 1 Details:** `AUDIT_LOGGING_COMPREHENSIVE_FIX.md`
- **Phase 2 Details:** `AUDIT_LOGGING_PHASE_2_COMPLETE.md`

---

## Verification Script

**File:** `verify_audit_enum_migration.py`

**What it checks:**
- ✅ All 14 enum values exist in database
- ✅ Can insert audit logs with new values
- ✅ Migration is complete and working

**Run it:**
```bash
python verify_audit_enum_migration.py
```

---

## Support

**Before asking for help:**
1. Run `verify_audit_enum_migration.py`
2. Check the output - it tells you what's missing
3. Review `MIGRATION_GUIDE_AUDIT_LOGGING.md`

**If still stuck:**
- Check Alembic logs
- Verify database connectivity
- Ensure you have ALTER TYPE permissions

---

## Summary Checklist

- [ ] Read this document
- [ ] Update migration revision chain
- [ ] Run `verify_audit_enum_migration.py` (check status)
- [ ] Run migration on all databases
- [ ] Run `verify_audit_enum_migration.py` (verify)
- [ ] Deploy application code
- [ ] Monitor for errors
- [ ] Mark deployment complete

---

## Final Notes

✅ **Migration is required** - Do not skip this step
✅ **Migration is safe** - Additive change only
✅ **Migration is fast** - ~30 seconds total
✅ **Verification provided** - Easy to confirm success
✅ **Documented** - Comprehensive guides included

**Questions?** See `MIGRATION_GUIDE_AUDIT_LOGGING.md`

**Ready?** Run `python verify_audit_enum_migration.py` to check status!
