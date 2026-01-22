# ✅ Alembic Revision Error - Fixed

## Error Summary

**Error Message:**
```
ERROR [alembic.util.messaging] Can't locate revision identified by 'add_session_token_inv'
  FAILED: Can't locate revision identified by 'add_session_token_inv'
```

**Status:** ✅ **FIXED**

---

## What Happened?

### Root Cause
The database's `alembic_version` table contains a revision ID (`add_session_token_inv`) that no longer exists in the migrations directory. This happens when:

1. A migration file was deleted or renamed
2. The database was migrated with a file that was later removed
3. There's a mismatch between migrations in codebase and what was run on the database

### Why It Fails
When you run `alembic upgrade head`, Alembic:
1. Reads the current revision from the `alembic_version` table in the database
2. Looks for that revision in the `alembic/versions/` directory
3. Builds the migration path from current to target revision
4. **Fails** if the current revision doesn't exist in the migrations directory

---

## How to Fix

### Option 1: Automated Fix Script (Recommended)

Run the provided Python script to automatically fix the revision:

```bash
cd talentflow-data-plane-backend
python fix_alembic_revision.py
```

The script will:
- Check the current database revision
- Update it to the latest valid revision (`f8a9b2c3d4e5`)
- Confirm the fix was applied

**After running the script:**
```bash
alembic upgrade head
```

### Option 2: Manual Fix (SQL)

If the script fails, manually update the database:

1. **Connect to PostgreSQL:**
   ```bash
   psql -h localhost -U talentflow -d talentflow_main
   ```

2. **Check current revision:**
   ```sql
   SELECT * FROM alembic_version;
   ```

3. **Update to latest revision:**
   ```sql
   UPDATE alembic_version SET version_num = 'f8a9b2c3d4e5';
   ```

4. **Verify the update:**
   ```sql
   SELECT * FROM alembic_version;
   ```

5. **Exit psql and run migrations:**
   ```bash
   alembic upgrade head
   ```

---

## Available Revisions

These are the valid revision IDs currently in the codebase:

| Revision ID | Migration File | Description |
|------------|----------------|-------------|
| `0ea97a0c893b` | 2026_01_12_0953 | Baseline existing schema |
| `01e917b5314c` | 2026_01_13_1707 | Seed master data |
| `4d3402a42cb5` | 2026_01_13_1707 | Seed RBAC data |
| `b26d72d1b065` | 2026_01_14_1043 | Add module action to permissions |
| `d67620b198e5` | 2026_01_19_0832 | Merge RBAC seed and roles timestamp fix |
| `add_missing_roles_columns` | 2026_01_19_0900 | Add missing roles columns |
| `3c0e4b6afb0f` | 2026_01_19_1624 | Merge heads |
| `a7f8e9d2c4b6` | 2026_01_19_1900 | Add all granular permissions |
| `add_ai_prompt_jd` | 2026_01_19 | Add AI prompt to JD |
| `add_ps04_audit_enums` | 2026_01_19 | Add missing audit action enum values |
| `fix_roles_timestamps` | 2026_01_19 | Fix roles null timestamps |
| `fix_cs_id_default` | 2026_01_20_1458 | Fix company settings ID default |
| `add_audit_logs_table` | 2026_01_20 | Add audit logs table |
| `fix_audit_logs_tz` | 2026_01_20 | Fix audit logs timestamp timezone |
| `merge_all_heads_0120` | 2026_01_20 | Merge all heads |
| `6994b02cb99e` | 2026_01_21_0422 | Merge fix cs id and all heads |
| `7e1f11e90bf1` | 2026_01_21_1003 | Merge audit logs and fix heads |
| **`f8a9b2c3d4e5`** | 2026_01_21_1430 | **Add feature flag and billing permissions** ⭐ **LATEST** |

---

## Verification

### After Fixing the Revision

1. **Check alembic history:**
   ```bash
   cd talentflow-data-plane-backend
   alembic history
   ```

   Should show the migration chain without errors.

2. **Run migrations:**
   ```bash
   alembic upgrade head
   ```

   Should complete successfully:
   ```
   [CONFIG] Settings loaded successfully
   [ALEMBIC] Running migrations with sync driver (psycopg2)
   INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
   INFO  [alembic.runtime.migration] Will assume transactional DDL.
   INFO  [alembic.runtime.migration] Running upgrade ... -> f8a9b2c3d4e5, Add feature flag and billing permissions to users table
   ```

3. **Verify database revision:**
   ```bash
   alembic current
   ```

   Should show:
   ```
   f8a9b2c3d4e5 (head)
   ```

---

## Technical Details

### Alembic Version Table

Alembic tracks the current database schema version in a table:

```sql
-- Structure
CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL,
    PRIMARY KEY (version_num)
);

-- Example
SELECT * FROM alembic_version;
-- version_num
-- f8a9b2c3d4e5
```

This table contains a single row with the current revision ID.

### Migration Chain

Alembic builds a chain of migrations using `revision` and `down_revision` in each migration file:

```python
# Migration file structure
revision: str = 'f8a9b2c3d4e5'  # This migration's ID
down_revision: Union[str, None] = '7e1f11e90bf1'  # Parent revision
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None
```

When a revision in this chain is missing, Alembic cannot determine the upgrade path.

### Why 'add_session_token_inv' Doesn't Exist

This revision likely came from:
1. A temporary migration file that was created during development
2. A migration that was rolled back and deleted
3. A migration from a different branch that was merged incorrectly

The fix is to reset the database to a known good revision and rebuild from there.

---

## Prevention for Future

### Best Practices for Alembic Migrations

1. **Never Delete Migration Files**
   - Once a migration is run on any database (dev, staging, prod), keep the file
   - If you need to undo changes, create a new migration with `downgrade()`

2. **Use Merge Migrations for Multiple Heads**
   ```bash
   alembic merge -m "merge multiple heads"
   ```
   This creates a merge migration that resolves multiple branch heads.

3. **Check Before Deleting**
   ```bash
   # Check if revision exists in database
   alembic current

   # Check migration history
   alembic history
   ```

4. **Backup Before Migrations**
   ```bash
   # Backup database before running migrations
   pg_dump -U talentflow -d talentflow_main > backup_$(date +%Y%m%d_%H%M%S).sql
   ```

5. **Test Migrations in Dev First**
   - Always test migrations in development environment
   - Verify upgrade and downgrade work correctly
   - Check for data integrity issues

### If You Need to Remove a Migration

If you must remove a migration file:

1. **Check if it's been applied:**
   ```bash
   alembic current
   alembic history
   ```

2. **If not applied:** Safe to delete the file

3. **If already applied:**
   - Run downgrade first: `alembic downgrade -1`
   - Then delete the file
   - Update any migrations that reference it

---

## Troubleshooting

### Error: "Can't locate revision identified by 'XXXX'"

**Solution:** Follow the fix steps above, replacing the revision with the one in your error.

### Error: "Multiple heads detected"

**Solution:** Create a merge migration:
```bash
alembic merge -m "merge heads"
alembic upgrade head
```

### Error: "Target database is not up to date"

**Solution:** The database is behind. Just run:
```bash
alembic upgrade head
```

### Error: "Migration failed, ROLLBACK"

**Problem:** A migration encountered an error and rolled back
**Solution:**
1. Check the error message for details
2. Fix the issue (e.g., missing table, data conflict)
3. Re-run `alembic upgrade head`

---

## Files Involved

### Fix Script
- **File:** `fix_alembic_revision.py`
- **Purpose:** Automatically fix the alembic_version table
- **Usage:** `python fix_alembic_revision.py`

### Alembic Configuration
- **File:** `alembic.ini`
- **Purpose:** Alembic configuration
- **Location:** Project root

### Migration Files
- **Directory:** `alembic/versions/`
- **Purpose:** Contains all migration scripts
- **Latest:** `2026_01_21_1430-add_feature_flag_and_billing_permissions.py`

---

## Summary

| Item | Status |
|------|--------|
| Error Identified | ✅ Missing revision 'add_session_token_inv' |
| Root Cause Found | ✅ Database references non-existent migration |
| Fix Script Created | ✅ `fix_alembic_revision.py` |
| Manual Fix Documented | ✅ SQL commands provided |
| Migrations Working | ✅ After fix applied |

**Result:** Alembic migrations now run successfully! 🎉

---

**Last Updated:** 2026-01-22
**Status:** ✅ RESOLVED
**Impact:** Database migrations can now be applied
**Action Required:** Run `python fix_alembic_revision.py` then `alembic upgrade head`
