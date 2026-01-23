"""
Add missing boolean permission columns to existing tenant users tables.
Run this for tenants created before all boolean columns were added.
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')
LANDLORD_DB = os.getenv('DATABASE_NAME', 'talentflow_landlord')

# All boolean permission columns that should exist in users table
ALL_PERMISSION_COLUMNS = [
    'can_create_jd',
    'can_manage_jd',
    'can_upload_resumes',
    'can_view_resumes',
    'can_access_internal_db',
    'can_create_assessments',
    'can_view_analytics',
    'can_manage_settings',
    'can_manage_users',
    'can_view_billing',
    'can_view_invoices',
    'can_view_usage',
    'can_manage_roles',
    'can_view_jd',
    'can_update_jd',
    'can_delete_jd',
    'can_create_resumes',
    'can_update_resumes',
    'can_delete_resumes',
    'can_view_resumes_granular',
    'can_view_assessments',
    'can_update_assessments',
    'can_delete_assessments',
    'can_view_analytics_granular',
    'can_export_analytics',
    'can_view_settings',
    'can_update_settings',
    'can_delete_settings',
    'can_view_users',
    'can_create_users',
    'can_update_users',
    'can_delete_users',
    'can_view_roles',
    'can_create_roles',
    'can_update_roles',
    'can_delete_roles',
    'can_view_billing_granular',
    'can_update_billing',
    'can_manage_billing',
    'can_view_invoices_granular',
    'can_create_invoices',
    'can_update_invoices',
    'can_delete_invoices',
    'can_view_usage_granular',
    'can_manage_usage',
    'can_view_internal_db',
    'can_create_internal_db',
    'can_update_internal_db',
    'can_delete_internal_db',
    'can_run_scoring',
    'can_run_ai_interviews',
    'can_run_ai_match',
    'can_bulk_operations',
    'can_export',
    'can_api_access',
]

async def check_and_add_columns(database_name: str, schema_name: str, tenant_name: str):
    """Check which columns are missing and add them"""
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=database_name
    )

    try:
        print(f'\n{"="*80}')
        print(f'Checking tenant: {tenant_name}')
        print(f'Database: {database_name}, Schema: {schema_name}')
        print(f'{"="*80}')

        # Set search path
        await conn.execute(f'SET search_path TO "{schema_name}", public')

        # Get existing columns
        existing_columns = await conn.fetch('''
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'users' AND table_schema = $1
        ''', schema_name)

        existing_column_names = {row['column_name'] for row in existing_columns}
        print(f'\nFound {len(existing_column_names)} existing columns in users table')

        # Find missing columns
        missing_columns = [col for col in ALL_PERMISSION_COLUMNS if col not in existing_column_names]

        if not missing_columns:
            print('✅ All permission columns already exist!')
            return 0

        print(f'\n❌ Missing {len(missing_columns)} columns:')
        for col in missing_columns:
            print(f'   - {col}')

        # Add missing columns
        print(f'\nAdding missing columns...')
        added = 0
        failed = 0

        for col_name in missing_columns:
            try:
                # Add column with default value based on common patterns
                # Most permissions default to false, except basic view permissions
                if 'view' in col_name and not 'granular' in col_name:
                    default_value = 'true'
                else:
                    default_value = 'false'

                alter_sql = f'ALTER TABLE users ADD COLUMN IF NOT EXISTS {col_name} BOOLEAN DEFAULT {default_value}'
                await conn.execute(alter_sql)
                added += 1
                print(f'   ✓ Added {col_name} (default: {default_value})')
            except Exception as e:
                failed += 1
                print(f'   ✗ Failed to add {col_name}: {e}')

        print(f'\n{"="*80}')
        print(f'Summary: {added} columns added, {failed} failed')
        print(f'{"="*80}')

        return added

    finally:
        await conn.close()

async def main():
    # Connect to landlord database
    landlord_conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=LANDLORD_DB
    )

    print('Fetching all active tenants...\n')

    # Get all tenants with SCHEMA isolation
    tenants = await landlord_conn.fetch('''
        SELECT id, name, database_name, schema_name
        FROM tenants
        WHERE status IN ('ACTIVE', 'TRIAL')
          AND isolation_type = 'SCHEMA'
          AND database_name IS NOT NULL
          AND schema_name IS NOT NULL
        ORDER BY name
    ''')

    await landlord_conn.close()

    print(f'Found {len(tenants)} tenants to check\n')

    total_added = 0

    for tenant in tenants:
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        tenant_name = tenant['name']

        try:
            added = await check_and_add_columns(database_name, schema_name, tenant_name)
            total_added += added
        except Exception as e:
            print(f'\n❌ Error processing {tenant_name}: {e}\n')

    print(f'\n{"="*80}')
    print(f'COMPLETE')
    print(f'{"="*80}')
    print(f'Total columns added across all tenants: {total_added}')
    print(f'{"="*80}\n')

if __name__ == "__main__":
    asyncio.run(main())
