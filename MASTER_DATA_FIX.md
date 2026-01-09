# Master Data Seeding Fix

## Problem
Users were getting "InFailedSQLTransactionError: current transaction is aborted, commands ignored until end of transaction block" errors when updating job descriptions. This was caused by:

1. Master data tables (`master_experience_levels`, `master_education_levels`, `master_industry_types`) were not being created during tenant schema migrations
2. The master data seeding function was trying to insert data into non-existent tables
3. When the seeding function tried to check if data exists (`SELECT COUNT(*)`), it failed because the table didn't exist
4. This failure aborted the transaction, causing all subsequent database operations to fail

## Root Cause
The issue had two parts:

### Part 1: Tables Not Created
The migration code didn't include CREATE TABLE statements for the master data tables. When tenants were provisioned, these tables were never created.

### Part 2: Seeding in Failed Transaction
Even after we added the seeding logic, it was running in the SAME transaction as the migration. If any migration statement failed (even silently), the transaction would be aborted, and the seeding would fail with the "transaction is aborted" error.

## Solution

### Fix 1: Added CREATE TABLE Statements
Added CREATE TABLE IF NOT EXISTS statements for all three master data tables in both isolation modes:
- `app/tenant_db.py` line 432-467 (DATABASE isolation)
- `app/tenant_db.py` line 1049-1085 (SCHEMA isolation)

Tables created:
```sql
CREATE TABLE IF NOT EXISTS master_experience_levels (...)
CREATE TABLE IF NOT EXISTS master_education_levels (...)
CREATE TABLE IF NOT EXISTS master_industry_types (...)
```

### Fix 2: Separate Transaction for Seeding
Modified the seeding to run in a SEPARATE transaction AFTER the migration completes:
- `app/tenant_db.py` line 641-647 (DATABASE isolation)
- `app/tenant_db.py` line 1218-1224 (SCHEMA isolation)

Before:
```python
async with engine.begin() as conn:
    # ... migration statements ...
    await seed_master_data_in_schema(conn, schema_name)  # Same transaction!
```

After:
```python
async with engine.begin() as conn:
    # ... migration statements ...

# Seed in SEPARATE transaction
try:
    async with engine.begin() as conn2:
        await seed_master_data_in_schema(conn2, schema_name)
except Exception as seed_error:
    print(f"[MASTER-DATA] Failed to seed master data (non-fatal): {seed_error}")
```

## Files Modified
1. `app/tenant_db.py` - Added CREATE TABLE statements and fixed transaction handling
2. `app/utils/master_data_seeder.py` - Seeding utility (created earlier)

## Testing
Verified with `test_jd_update.py`:
- Before fix: "InFailedSQLTransactionError"
- After fix: "✓ Update successful!" and "Master education levels count: 7"

## Impact
- **Existing tenants**: Already have master data from manual seeding on 2026-01-09
- **New tenants**: Will automatically get master data tables created and seeded during provisioning
- **Bug fixed**: Job description updates now work without transaction errors

## Deployment
1. Changes applied: 2026-01-09 09:22:00
2. Backend service restarted
3. All systems operational

## Notes
- The master data seeding is idempotent (checks if data exists before inserting)
- If seeding fails, it logs a warning but doesn't block tenant provisioning
- Schema version remains at 5 (not bumped to avoid triggering migrations on all existing tenants)
