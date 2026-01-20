#!/usr/bin/env python3
"""
Migration script to add granular permission columns to ALL tenant databases.
This script applies the same migration that was created for the main database
to all existing tenant databases (both DATABASE and SCHEMA isolation types).
"""
import asyncio
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings
from app.tenant_db import TenantDatabaseManager


# List of all granular permission columns to add
GRANULAR_PERMISSION_COLUMNS = [
    # Job Descriptions (3)
    ('can_view_jd', 'BOOLEAN', 'FALSE'),
    ('can_update_jd', 'BOOLEAN', 'FALSE'),
    ('can_delete_jd', 'BOOLEAN', 'FALSE'),

    # Resumes (4)
    ('can_view_resumes_granular', 'BOOLEAN', 'FALSE'),
    ('can_create_resumes', 'BOOLEAN', 'FALSE'),
    ('can_update_resumes', 'BOOLEAN', 'FALSE'),
    ('can_delete_resumes', 'BOOLEAN', 'FALSE'),

    # Internal Database (4)
    ('can_view_internal_db', 'BOOLEAN', 'FALSE'),
    ('can_create_internal_db', 'BOOLEAN', 'FALSE'),
    ('can_update_internal_db', 'BOOLEAN', 'FALSE'),
    ('can_delete_internal_db', 'BOOLEAN', 'FALSE'),

    # Assessments (3)
    ('can_view_assessments', 'BOOLEAN', 'FALSE'),
    ('can_update_assessments', 'BOOLEAN', 'FALSE'),
    ('can_delete_assessments', 'BOOLEAN', 'FALSE'),

    # Analytics (2)
    ('can_view_analytics_granular', 'BOOLEAN', 'FALSE'),
    ('can_export_analytics', 'BOOLEAN', 'FALSE'),

    # Settings (3)
    ('can_view_settings', 'BOOLEAN', 'FALSE'),
    ('can_update_settings', 'BOOLEAN', 'FALSE'),
    ('can_delete_settings', 'BOOLEAN', 'FALSE'),

    # Users (4)
    ('can_view_users', 'BOOLEAN', 'FALSE'),
    ('can_create_users', 'BOOLEAN', 'FALSE'),
    ('can_update_users', 'BOOLEAN', 'FALSE'),
    ('can_delete_users', 'BOOLEAN', 'FALSE'),

    # Roles (5)
    ('can_view_roles', 'BOOLEAN', 'FALSE'),
    ('can_create_roles', 'BOOLEAN', 'FALSE'),
    ('can_update_roles', 'BOOLEAN', 'FALSE'),
    ('can_delete_roles', 'BOOLEAN', 'FALSE'),
    ('can_manage_roles', 'BOOLEAN', 'FALSE'),

    # Billing (3)
    ('can_view_billing_granular', 'BOOLEAN', 'FALSE'),
    ('can_manage_billing', 'BOOLEAN', 'FALSE'),
    ('can_update_billing', 'BOOLEAN', 'FALSE'),

    # Invoices (4)
    ('can_view_invoices_granular', 'BOOLEAN', 'FALSE'),
    ('can_create_invoices', 'BOOLEAN', 'FALSE'),
    ('can_update_invoices', 'BOOLEAN', 'FALSE'),
    ('can_delete_invoices', 'BOOLEAN', 'FALSE'),

    # Usage (2)
    ('can_view_usage_granular', 'BOOLEAN', 'FALSE'),
    ('can_manage_usage', 'BOOLEAN', 'FALSE'),
]


async def get_all_tenants():
    """Get all active tenants from the main database"""
    main_engine = create_async_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
    )

    async with main_engine.begin() as conn:
        result = await conn.execute(
            text("""
                SELECT id, name, database_name, schema_name, isolation_type, status
                FROM tenants
                WHERE status IN ('ACTIVE', 'PROVISIONING')
                ORDER BY name
            """)
        )
        rows = result.fetchall()

        tenants = [{
            "id": row[0],
            "name": row[1],
            "database_name": row[2],
            "schema_name": row[3],
            "isolation_type": row[4],
            "status": row[5],
        } for row in rows]

    await main_engine.dispose()
    return tenants


async def check_column_exists(conn, schema_name: str, column_name: str) -> bool:
    """Check if a column exists in the users table"""
    try:
        result = await conn.execute(
            text("""
                SELECT EXISTS (
                    SELECT 1
                    FROM information_schema.columns
                    WHERE table_schema = :schema
                    AND table_name = 'users'
                    AND column_name = :column
                )
            """),
            {"schema": schema_name, "column": column_name}
        )
        return result.scalar()
    except Exception as e:
        print(f"[ERROR] Failed to check column existence: {e}")
        return False


async def add_columns_to_tenant(tenant: dict):
    """Add granular permission columns to a tenant database"""
    database_name = tenant["database_name"]
    schema_name = tenant["schema_name"]
    isolation_type = tenant["isolation_type"]

    print(f"\n{'='*80}")
    print(f"Processing Tenant: {tenant['name']}")
    print(f"  - Database: {database_name}")
    print(f"  - Schema: {schema_name}")
    print(f"  - Isolation: {isolation_type}")
    print(f"{'='*80}")

    # Get tenant database connection
    engine = await TenantDatabaseManager.get_engine(database_name)

    async with engine.begin() as conn:
        # Set the search path if using schema isolation
        if isolation_type == "SCHEMA" and schema_name:
            await conn.execute(text(f"SET search_path TO {schema_name}, public"))
            print(f"[INFO] Set search_path to: {schema_name}, public")

        columns_added = 0
        columns_skipped = 0
        columns_failed = 0

        # Add each column
        for column_name, column_type, default_value in GRANULAR_PERMISSION_COLUMNS:
            # Check if column already exists
            exists = await check_column_exists(conn, schema_name or 'public', column_name)

            if exists:
                print(f"  [SKIP] Column '{column_name}' already exists")
                columns_skipped += 1
                continue

            try:
                # Add the column
                sql = text(f"""
                    ALTER TABLE users
                    ADD COLUMN {column_name} {column_type}
                    DEFAULT {default_value}
                    NOT NULL
                """)
                await conn.execute(sql)
                print(f"  [SUCCESS] Added column: {column_name}")
                columns_added += 1

            except Exception as e:
                print(f"  [ERROR] Failed to add column '{column_name}': {e}")
                columns_failed += 1
                # Continue with other columns

        # Update admin users to have all permissions
        if columns_added > 0:
            try:
                update_sql = text("""
                    UPDATE users
                    SET
                        can_view_jd = TRUE,
                        can_update_jd = TRUE,
                        can_delete_jd = TRUE,
                        can_view_resumes_granular = TRUE,
                        can_create_resumes = TRUE,
                        can_update_resumes = TRUE,
                        can_delete_resumes = TRUE,
                        can_view_internal_db = TRUE,
                        can_create_internal_db = TRUE,
                        can_update_internal_db = TRUE,
                        can_delete_internal_db = TRUE,
                        can_view_assessments = TRUE,
                        can_update_assessments = TRUE,
                        can_delete_assessments = TRUE,
                        can_view_analytics_granular = TRUE,
                        can_export_analytics = TRUE,
                        can_view_settings = TRUE,
                        can_update_settings = TRUE,
                        can_delete_settings = TRUE,
                        can_view_users = TRUE,
                        can_create_users = TRUE,
                        can_update_users = TRUE,
                        can_delete_users = TRUE,
                        can_view_roles = TRUE,
                        can_create_roles = TRUE,
                        can_update_roles = TRUE,
                        can_delete_roles = TRUE,
                        can_manage_roles = TRUE,
                        can_view_billing_granular = TRUE,
                        can_manage_billing = TRUE,
                        can_update_billing = TRUE,
                        can_view_invoices_granular = TRUE,
                        can_create_invoices = TRUE,
                        can_update_invoices = TRUE,
                        can_delete_invoices = TRUE,
                        can_view_usage_granular = TRUE,
                        can_manage_usage = TRUE
                    WHERE role IN ('tenant_admin', 'admin') AND is_active = TRUE
                """)
                result = await conn.execute(update_sql)
                admin_count = result.rowcount
                print(f"  [SUCCESS] Updated {admin_count} admin users with full permissions")
            except Exception as e:
                print(f"  [WARNING] Failed to update admin permissions: {e}")

        print(f"\n  Summary:")
        print(f"    - Columns added: {columns_added}")
        print(f"    - Columns skipped (already exist): {columns_skipped}")
        print(f"    - Columns failed: {columns_failed}")

        return {
            "tenant_name": tenant['name'],
            "added": columns_added,
            "skipped": columns_skipped,
            "failed": columns_failed,
        }


async def main():
    """Main migration function"""
    print("="*80)
    print("GRANULAR PERMISSIONS MIGRATION FOR ALL TENANTS")
    print("="*80)
    print("\nThis script will add 37 granular permission columns to the users table")
    print("in ALL existing tenant databases.\n")

    # Get all tenants
    print("[STEP 1] Fetching all active tenants...")
    tenants = await get_all_tenants()
    print(f"[SUCCESS] Found {len(tenants)} tenants to process\n")

    if not tenants:
        print("[INFO] No tenants found. Migration complete.")
        return

    # Process each tenant
    print("[STEP 2] Adding columns to each tenant database...")
    results = []

    for tenant in tenants:
        try:
            result = await add_columns_to_tenant(tenant)
            results.append(result)
        except Exception as e:
            print(f"\n[ERROR] Failed to process tenant {tenant['name']}: {e}")
            results.append({
                "tenant_name": tenant['name'],
                "added": 0,
                "skipped": 0,
                "failed": len(GRANULAR_PERMISSION_COLUMNS),
                "error": str(e)
            })

    # Summary
    print("\n" + "="*80)
    print("MIGRATION SUMMARY")
    print("="*80)

    total_added = sum(r['added'] for r in results)
    total_skipped = sum(r['skipped'] for r in results)
    total_failed = sum(r['failed'] for r in results)

    print(f"\nProcessed {len(tenants)} tenants:")
    print(f"  - Total columns added: {total_added}")
    print(f"  - Total columns skipped: {total_skipped}")
    print(f"  - Total columns failed: {total_failed}")

    print("\nPer-tenant results:")
    for result in results:
        status = "✓" if result['failed'] == 0 else "✗"
        print(f"  {status} {result['tenant_name']}: "
              f"added={result['added']}, skipped={result['skipped']}, failed={result['failed']}")
        if 'error' in result:
            print(f"      Error: {result['error']}")

    print("\n" + "="*80)
    if total_failed == 0:
        print("✓ Migration completed successfully for all tenants!")
    else:
        print(f"⚠ Migration completed with {total_failed} failures")
    print("="*80)


if __name__ == "__main__":
    asyncio.run(main())
