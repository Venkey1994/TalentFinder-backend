# Alembic Data Seeding Guide

## Overview

The TalentFlow backend now includes **automatic data seeding** through Alembic migrations. When you run migrations on tenant databases/schemas, master data and RBAC data will be automatically populated.

## What Gets Seeded

### Migration 1: Master Data (`01e917b5314c_seed_master_data.py`)
- **6 Experience Levels**: Entry, Junior, Mid, Senior, Architect, Management
- **7 Education Levels**: Diploma, Associate, Bachelor's, Master's, Doctorate, No Formal Education, Other
- **8 Industry Types**: IT, Finance, Healthcare, Manufacturing, Retail, Education, Consulting, Other

### Migration 2: RBAC Data (`4d3402a42cb5_seed_rbac_data.py`)
- **24 Permissions** across modules: JD, Resumes, Internal DB, Assessments, Analytics, Settings, Users, Roles
- **4 Default Roles**:
  - **Admin** (priority 100): Full access - 24 permissions
  - **Recruiter** (priority 50, default): 14 permissions
  - **Billing Manager** (priority 40): Specialized role
  - **Viewer** (priority 10): Read-only - 3 permissions
- **Role-Permission Mappings**: Automatic assignment of permissions to each role
- **Database Constraint**: Ensures unique constraint on `role_permissions(role_id, permission_id)`

## Features

### ✅ Idempotent Migrations
- Safe to run multiple times
- Uses `ON CONFLICT DO UPDATE` for upserts
- Won't duplicate data if run again

### ✅ Automatic Constraint Management
- Adds required unique constraints automatically
- No manual database fixes needed

### ✅ Works for All Tenants
- New tenants: Data seeded during initial migration
- Existing tenants: Data seeded when upgrading

## Usage

### For New Tenants

When provisioning a new tenant, the system automatically runs migrations which will seed all data:

```bash
# System automatically runs these during tenant provisioning
TENANT_DATABASE=talentflow_trail TENANT_SCHEMA=tenant_xxx alembic upgrade head
```

### For Existing Tenants

To seed data for existing tenants, run migrations on each tenant:

```bash
# Activate virtual environment
source venv/bin/activate

# Run migration for a specific tenant
TENANT_DATABASE=talentflow_trail TENANT_SCHEMA=tenant_xxx alembic upgrade head
```

### For All Active Tenants (Bulk Update)

Use the provided Python scripts to migrate all tenants at once:

```bash
# Option 1: Use the old manual seeders (still works)
python seed_tenant_master_data.py
python seed_rbac_data.py

# Option 2: Run migrations for all tenants programmatically
# Create a script like this:

```python
import asyncio
from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
import subprocess
import os

async def migrate_all_tenants():
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Tenant).where(Tenant.status == 'ACTIVE'))
        tenants = result.scalars().all()

        for tenant in tenants:
            print(f"Migrating {tenant.name}...")
            env = os.environ.copy()
            env['TENANT_DATABASE'] = tenant.database_name
            if tenant.schema_name:
                env['TENANT_SCHEMA'] = tenant.schema_name

            subprocess.run(['alembic', 'upgrade', 'head'], env=env)
            print(f"✓ {tenant.name} migrated")

asyncio.run(migrate_all_tenants())
```

## Verification

After running migrations, verify the data:

```bash
# Check migration version
TENANT_DATABASE=talentflow_trail TENANT_SCHEMA=tenant_xxx alembic current

# Check seeded data
PGPASSWORD=test1234 psql -h HOST -p 5432 -U USER -d DATABASE << 'EOF'
SET search_path TO tenant_xxx, public;

-- Check master data counts
SELECT
    (SELECT COUNT(*) FROM master_experience_levels) as experience_levels,
    (SELECT COUNT(*) FROM master_education_levels) as education_levels,
    (SELECT COUNT(*) FROM master_industry_types) as industry_types;

-- Check RBAC data counts
SELECT
    (SELECT COUNT(*) FROM permissions) as permissions,
    (SELECT COUNT(*) FROM roles) as roles,
    (SELECT COUNT(*) FROM role_permissions) as role_permissions;
EOF
```

Expected counts:
- Experience levels: **6**
- Education levels: **7**
- Industry types: **8**
- Permissions: **24**
- Roles: **4**
- Role-permissions: **~41** (varies based on role configurations)

## Migration Files

| File | Revision ID | Description |
|------|-------------|-------------|
| `2026_01_13_1707-01e917b5314c_seed_master_data.py` | `01e917b5314c` | Seeds master data tables |
| `2026_01_13_1707-4d3402a42cb5_seed_rbac_data.py` | `4d3402a42cb5` | Seeds RBAC (roles & permissions) |

## Rollback

If you need to remove seeded data:

```bash
# Downgrade to before seeding migrations
TENANT_DATABASE=talentflow_trail TENANT_SCHEMA=tenant_xxx alembic downgrade 0ea97a0c893b
```

**Warning**: This will delete all seeded master data and RBAC data.

## Adding New Master Data

To add new values (e.g., new industry types):

1. Edit the migration file: `alembic/versions/2026_01_13_1707-01e917b5314c_seed_master_data.py`
2. Add new INSERT values with unique codes
3. Run migration again (idempotent - won't duplicate existing data)

Example:
```python
conn.execute(text("""
    INSERT INTO master_industry_types (code, label, sort_order, is_active) VALUES
    ('real_estate', 'Real Estate', 8, true),
    ('automotive', 'Automotive', 9, true)
    ON CONFLICT (code) DO UPDATE SET
        label = EXCLUDED.label,
        sort_order = EXCLUDED.sort_order,
        is_active = EXCLUDED.is_active
"""))
```

## Adding New Permissions

To add new permissions:

1. Edit: `alembic/versions/2026_01_13_1707-4d3402a42cb5_seed_rbac_data.py`
2. Add new permission in the INSERT statement
3. Optionally assign to roles in the role-permission mapping section
4. Run migration

Example:
```python
('reports:create', 'Create Reports', 'Generate custom reports', 'reports', 'create', TRUE),
('reports:read', 'View Reports', 'View generated reports', 'reports', 'read', TRUE)
```

## Integration with Tenant Provisioning

The tenant provisioning system (`app/tenant_db.py`) automatically runs these migrations when:
- Creating a new tenant database/schema
- Running auto-migrations for existing tenants

No additional configuration needed!

## Troubleshooting

### Issue: "there is no unique or exclusion constraint matching the ON CONFLICT specification"

**Solution**: The RBAC migration automatically adds the required constraint. Run the migration again.

### Issue: Data already exists

**Solution**: Migrations are idempotent. They will UPDATE existing data rather than fail.

### Issue: Migration stuck on specific tenant

**Solution**: Check tenant database connectivity and schema name:
```bash
# Test connection
PGPASSWORD=xxx psql -h HOST -p 5432 -U USER -d DATABASE -c "SET search_path TO tenant_xxx; SELECT 1;"
```

## Best Practices

1. **Always test migrations on a dev/staging tenant first**
2. **Backup database before running migrations on production**
3. **Run migrations during maintenance windows for production**
4. **Verify data after migration using the verification queries**
5. **Keep migration files in version control**
6. **Never edit existing migration files after they've been deployed**

## Future Enhancements

- Add more master data categories (e.g., job types, skills, locations)
- Add more granular permissions (e.g., export, import, bulk operations)
- Add custom role templates
- Add migration for default settings/configurations

## Support

For issues or questions:
- Check logs: migrations output detailed progress messages
- Review the migration files directly
- Contact the development team

---

**Last Updated**: 2026-01-13
**Migration Version**: `4d3402a42cb5`
