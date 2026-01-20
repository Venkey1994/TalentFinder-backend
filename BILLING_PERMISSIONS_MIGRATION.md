# Billing Permissions Migration Guide

This document explains how to add the billing permission columns (`can_view_billing`, `can_view_invoices`, `can_view_usage`) to existing tenant databases.

## What Was Changed

### 1. User Model Updated (`app/models/user.py`)
Added three new permission columns to the `User` model:
- `can_view_billing` - Permission to view billing information
- `can_view_invoices` - Permission to view invoices
- `can_view_usage` - Permission to view usage data

These columns are now included in:
- The model definition
- The `permissions` property
- The `set_permissions_for_role()` method for all roles

### 2. Migration SQL Updated (`app/routers/migrations.py`)
The `users` table creation SQL in `MIGRATION_TABLES` now includes all permission columns, so **new tenants** will automatically have these columns.

### 3. Migration Endpoint Created
A new API endpoint `/api/v1/migrations/billing-permissions` was added to migrate **existing tenants**.

---

## Migration Methods

You have **three options** to migrate existing tenants:

### Option 1: Batch Migration Script (Recommended for Multiple Tenants)

Use the standalone Python script to migrate **all existing tenants** at once:

```bash
# Navigate to the project directory
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend

# Run the migration script
python migrate_billing_permissions.py
```

The script will:
1. Fetch all tenants from the landlord database
2. Show you how many tenants will be migrated
3. Ask for confirmation
4. Migrate each tenant and show progress
5. Display a summary of results

**Example Output:**
```
================================================================================
BILLING PERMISSIONS MIGRATION SCRIPT
================================================================================

This script will add billing permission columns to all tenant databases:
  - can_view_billing
  - can_view_invoices
  - can_view_usage

Fetching all tenants...
Found 5 tenant(s)

Proceed with migration for 5 tenant(s)? (yes/no): yes

Starting migration...

[1/5] Migrating: Acme Corp (tenant_acme)
  ✓ Added column: can_view_billing
  ✓ Added column: can_view_invoices
  ✓ Added column: can_view_usage

[2/5] Migrating: TechStart Inc (tenant_techstart)
  - Column already exists: can_view_billing
  ✓ Added column: can_view_invoices
  ✓ Added column: can_view_usage

...

================================================================================
MIGRATION SUMMARY
================================================================================

Total tenants: 5
Successful: 5
Failed: 0

✓ Successfully migrated:
  - Acme Corp (3 added, 0 existed)
  - TechStart Inc (2 added, 1 existed)
  ...
```

---

### Option 2: API Endpoint (For Single Tenant)

Use the REST API to migrate a **specific tenant**:

#### By Tenant ID:
```bash
curl -X POST "http://localhost:8000/api/v1/migrations/billing-permissions" \
  -H "Content-Type: application/json" \
  -d '{
    "tenant_id": "f8b26d56-d347-4c2c-a114-2f47a3b73a63"
  }'
```

#### By Database Name:
```bash
curl -X POST "http://localhost:8000/api/v1/migrations/billing-permissions" \
  -H "Content-Type: application/json" \
  -d '{
    "database_name": "tenant_acme"
  }'
```

#### Response:
```json
{
  "success": true,
  "database_name": "tenant_acme",
  "tables": [
    {
      "name": "users.can_view_billing",
      "status": "created",
      "message": "Column can_view_billing added successfully"
    },
    {
      "name": "users.can_view_invoices",
      "status": "created",
      "message": "Column can_view_invoices added successfully"
    },
    {
      "name": "users.can_view_usage",
      "status": "created",
      "message": "Column can_view_usage added successfully"
    }
  ],
  "message": "Billing permissions migration completed successfully",
  "timestamp": "2026-01-19T05:30:00.000000"
}
```

---

### Option 3: Manual SQL (If you prefer direct database access)

If you want to run SQL directly on a tenant database:

```sql
-- Connect to the tenant database
-- For database-based isolation:
\c tenant_acme

-- For schema-based isolation:
SET search_path TO "tenant_acme_schema", public;

-- Add the missing columns
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_billing BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_invoices BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_usage BOOLEAN DEFAULT FALSE;
```

---

## Verification

After migration, verify the columns were added:

### Using SQL:
```sql
SELECT column_name, data_type, column_default
FROM information_schema.columns
WHERE table_name = 'users'
  AND column_name IN ('can_view_billing', 'can_view_invoices', 'can_view_usage');
```

### Expected Result:
```
    column_name     | data_type | column_default
--------------------+-----------+----------------
 can_view_billing   | boolean   | false
 can_view_invoices  | boolean   | false
 can_view_usage     | boolean   | false
```

---

## Impact on Existing Users

After migration:
- **All existing users** will have these columns set to `FALSE` by default
- **Billing Manager role** users will need their permissions updated (can be done via the UI or API)
- **Tenant Admin role** users should have these set to `TRUE` (can update manually or via role assignment)

---

## Future Tenants

**New tenants** created after this change will automatically have these columns because the migration SQL in `app/routers/migrations.py` has been updated.

---

## Rollback (If Needed)

If you need to remove these columns:

```sql
ALTER TABLE users DROP COLUMN IF EXISTS can_view_billing;
ALTER TABLE users DROP COLUMN IF EXISTS can_view_invoices;
ALTER TABLE users DROP COLUMN IF EXISTS can_view_usage;
```

⚠️ **Warning**: Rollback will delete these columns and their data permanently.

---

## Support

If you encounter any issues during migration:
1. Check the error messages in the migration output
2. Verify database connectivity
3. Ensure the `users` table exists in the tenant database
4. Check that you have ALTER TABLE permissions on the database

For schema-based isolation, make sure the `schema_name` is correctly set in the tenants table.
