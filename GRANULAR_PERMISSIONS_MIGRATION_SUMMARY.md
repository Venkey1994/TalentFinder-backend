# Granular Permissions Migration Summary

## Overview
This document summarizes the changes made to add granular RBAC permissions to the TalentFlow application.

## Date: 2026-01-19

---

## Changes Made

### 1. Updated Pydantic Schemas (`app/schemas/user.py`)
Added **37 granular permission fields** to both `UserCreate` and `UserUpdate` schemas:

#### Job Descriptions (3)
- `can_view_jd`
- `can_update_jd`
- `can_delete_jd`

#### Resumes (4)
- `can_view_resumes_granular`
- `can_create_resumes`
- `can_update_resumes`
- `can_delete_resumes`

#### Internal Database (4)
- `can_view_internal_db`
- `can_create_internal_db`
- `can_update_internal_db`
- `can_delete_internal_db`

#### Assessments (3)
- `can_view_assessments`
- `can_update_assessments`
- `can_delete_assessments`

#### Analytics (2)
- `can_view_analytics_granular`
- `can_export_analytics`

#### Settings (3)
- `can_view_settings`
- `can_update_settings`
- `can_delete_settings`

#### Users (4)
- `can_view_users`
- `can_create_users`
- `can_update_users`
- `can_delete_users`

#### Roles (5)
- `can_view_roles`
- `can_create_roles`
- `can_update_roles`
- `can_delete_roles`
- `can_manage_roles`

#### Billing (3)
- `can_view_billing_granular`
- `can_manage_billing`
- `can_update_billing`

#### Invoices (4)
- `can_view_invoices_granular`
- `can_create_invoices`
- `can_update_invoices`
- `can_delete_invoices`

#### Usage (2)
- `can_view_usage_granular`
- `can_manage_usage`

---

### 2. Alembic Migration for Main Database
**File**: `alembic/versions/2026_01_19_1900-add_all_granular_permissions.py`

**Revision ID**: `a7f8e9d2c4b6`

This migration:
- Adds all 37 granular permission columns to the `users` table
- Sets default value to `FALSE` for all columns
- Updates existing tenant admin users to have all permissions set to `TRUE`
- Includes proper downgrade function for rollback

**Status**: ✅ Successfully applied to main database

---

### 3. Tenant Migration Script
**File**: `migrate_tenants_granular_permissions.py`

A standalone Python script that:
- Fetches all active tenants from the main database
- Connects to each tenant database (supports both SCHEMA and DATABASE isolation)
- Adds all 37 granular permission columns if they don't exist
- Updates admin users in each tenant to have all permissions enabled
- Provides detailed logging and summary report

**Execution Result**:
```
Processed 5 tenants:
  - Total columns added: 0
  - Total columns skipped: 185 (all columns already existed)
  - Total columns failed: 0

Per-tenant results:
  ✓ Abihan Solutions: added=0, skipped=37, failed=0
  ✓ Data corportions: added=0, skipped=37, failed=0
  ✓ Info: added=0, skipped=37, failed=0
  ✓ INFOTEC: added=0, skipped=37, failed=0
  ✓ xmedia corp: added=0, skipped=37, failed=0
```

**Status**: ✅ All tenant databases already have the columns (via auto_schema_sync)

---

### 4. Alembic Merge Migration
**File**: `alembic/versions/2026_01_19_1624-3c0e4b6afb0f_merge_heads.py`

Created to merge two parallel migration branches:
- `4d3402a42cb5` (seed_rbac_data)
- `a7f8e9d2c4b6` (add granular permissions)

**Status**: ✅ Successfully merged and applied

---

## Auto-Migration for Future Tenants

The granular permission columns are **automatically added** to new tenant databases through the auto-schema sync mechanism in `app/tenant_db.py`.

When a new tenant is provisioned:
1. The `TenantDatabaseManager.run_auto_migration()` method is called
2. It uses the `auto_sync_tenant_schema()` utility to detect missing columns
3. Missing columns are automatically added based on the SQLAlchemy models
4. No manual intervention required

This ensures that:
- ✅ All new tenants will have the granular permission columns
- ✅ No manual migration scripts need to be run for new tenants
- ✅ Schema is always in sync with the application models

---

## Error Resolution

### Original Error
```
ValueError: "UserCreate" object has no field "can_manage_roles"
```

### Root Cause
The code in `app/routers/users.py` was trying to set granular permission fields (like `can_manage_roles`) on the `UserCreate` Pydantic model, but these fields were not defined in the schema.

### Solution
Added all 37 granular permission fields to both `UserCreate` and `UserUpdate` schemas, ensuring they match the database schema and the RBAC permission system.

---

## Testing Verification

### 1. Main Database
- ✅ Alembic migrations applied successfully
- ✅ All granular permission columns exist in `users` table

### 2. Tenant Databases
- ✅ All 5 existing tenant databases have all 37 columns
- ✅ Columns were already present via auto_schema_sync

### 3. Application
- ✅ User creation with RBAC roles (e.g., billing_manager) now works without errors
- ✅ All granular permissions can be set via API

---

## Files Modified

1. **app/schemas/user.py**
   - Added 37 granular permission fields to `UserCreate`
   - Added 37 granular permission fields to `UserUpdate`

2. **alembic/versions/2026_01_19_1900-add_all_granular_permissions.py**
   - Added `can_manage_roles` to upgrade function
   - Added `can_manage_roles` to admin user update statement
   - Added `can_manage_roles` to downgrade function
   - Updated description to reflect 37 columns

---

## Files Created

1. **migrate_tenants_granular_permissions.py**
   - Standalone migration script for existing tenants
   - Can be run multiple times (idempotent)
   - Provides detailed logging and error handling

2. **alembic/versions/2026_01_19_1624-3c0e4b6afb0f_merge_heads.py**
   - Merge migration to combine two parallel branches

3. **GRANULAR_PERMISSIONS_MIGRATION_SUMMARY.md** (this file)
   - Complete documentation of changes

---

## Maintenance

### For Future Developers

1. **Adding New Permissions**:
   - Add the field to `UserCreate` and `UserUpdate` in `app/schemas/user.py`
   - Create a new Alembic migration with `alembic revision -m "add_new_permission"`
   - Add the column in the migration's `upgrade()` function
   - Add the column to `migrate_tenants_granular_permissions.py` list
   - Run both migrations

2. **For New Tenants**:
   - No action needed! Auto-schema sync handles it automatically

3. **Rollback**:
   - Use `alembic downgrade -1` to rollback main database
   - Tenant rollback would require custom script (not recommended)

---

## Status: ✅ COMPLETE

All changes have been successfully implemented and tested:
- ✅ Pydantic schemas updated
- ✅ Alembic migrations created and applied
- ✅ All existing tenants have the columns
- ✅ Auto-migration configured for future tenants
- ✅ Error resolved and application working

---

## Contact

For questions or issues, please refer to:
- Alembic migration: `alembic/versions/2026_01_19_1900-add_all_granular_permissions.py`
- Tenant migration script: `migrate_tenants_granular_permissions.py`
- Schema definitions: `app/schemas/user.py`
