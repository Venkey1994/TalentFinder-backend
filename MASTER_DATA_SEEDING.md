# Master Data Automatic Seeding

## Overview
Master data (Experience Levels, Education Levels, and Industry Types) is now automatically seeded for all new tenants during the database provisioning process.

## What Was Changed

### 1. Created Master Data Seeder Utility
- **File**: `app/utils/master_data_seeder.py`
- Contains two functions:
  - `seed_master_data_in_database()` - For DATABASE isolation mode
  - `seed_master_data_in_schema()` - For SCHEMA isolation mode

### 2. Integrated into Tenant Provisioning
- **File**: `app/tenant_db.py`
- Added import: `from app.utils.master_data_seeder import seed_master_data_in_schema, seed_master_data_in_database`
- Calls seeding functions in:
  - `run_auto_migration()` - Line 640 (DATABASE isolation)
  - `run_schema_migration()` - Line 1215 (SCHEMA isolation)

## Master Data Included

### Experience Levels (6 options)
- Entry Level (0-2 Years)
- Junior Level (2-4 Years)
- Mid Level (5-7 Years)
- Senior Level (7-10 Years)
- Architect Level (10+ Years)
- Management Level (10+ Years)

### Education Levels (7 options)
- Diploma
- Associate Degree
- Bachelor's Degree
- Master's Degree
- Doctorate / PhD
- No Formal Education
- Other

### Industry Types (8 options)
- Information Technology
- Finance & Banking
- Healthcare & Medical
- Manufacturing
- Retail & E-commerce
- Education
- Consulting
- Other

## How It Works

1. **New Tenant Creation**: When a new tenant database or schema is provisioned, the master data seeding function is called automatically
2. **Duplicate Prevention**: The seeder checks if data already exists (by counting rows in master_experience_levels table) before seeding
3. **Non-Breaking**: If seeding fails, it logs a warning but doesn't block tenant provisioning
4. **Existing Tenants**: Already have the data from the one-time seeding script run on 2026-01-09

## Existing Tenants

All existing tenants already have master data seeded as of 2026-01-09:
- Chandra
- Venky infotech
- xmediasolu
- xmediasolcorp
- BAC
- xmediasolutions
- xmediasolution
- New company
- xmedia
- KanimozhiK
- Test Gowtham

## Future Tenants

All future tenants will automatically receive master data during their database/schema provisioning without any manual intervention required.

## API Endpoint

Users can access master data through:
- `GET /api/v1/master-data/all` - Returns all master data for dropdowns
- `GET /api/v1/master-data/experience-levels` - Experience levels only
- `GET /api/v1/master-data/education-levels` - Education levels only
- `GET /api/v1/master-data/industry-types` - Industry types only

## Manual Seeding (If Needed)

If you need to manually seed master data for a specific tenant or all tenants, use:

```bash
# Seed all active tenants
source venv/bin/activate && python seed_tenant_master_data.py

# Verify data
source venv/bin/activate && python verify_master_data.py
```

## Modifying Master Data

To update or add new master data options:

1. Update the values in `app/utils/master_data_seeder.py`
2. Update the `SCHEMA_VERSION` in `app/tenant_db.py` to trigger re-migration (only if you want to update existing tenants)
3. Run the manual seeding script if needed for existing tenants

## Notes

- Master data tables are tenant-specific (each tenant has their own copy)
- The seeding is idempotent (safe to run multiple times)
- Seeding happens automatically during tenant provisioning
- No user action required for future tenants
