"""
Check what columns exist in the users table for a specific tenant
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

async def check_columns(database_name: str, schema_name: str):
    """Check columns in users table"""
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=database_name
    )

    print(f'\nChecking users table in {database_name}.{schema_name}')
    print('='*60)

    await conn.execute(f'SET search_path TO {schema_name}')

    # Get all columns
    columns = await conn.fetch('''
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'users' AND table_schema = $1
        ORDER BY ordinal_position
    ''', schema_name)

    print(f'\nFound {len(columns)} columns:\n')

    boolean_columns = []
    for col in columns:
        col_name = col['column_name']
        if col_name.startswith('can_'):
            boolean_columns.append(col_name)
            print(f'  ✓ {col_name}: {col["data_type"]}')

    print(f'\nTotal boolean permission columns: {len(boolean_columns)}')

    # Check which columns are missing from the query
    expected_columns = [
        'can_create_jd', 'can_manage_jd', 'can_upload_resumes', 'can_view_resumes',
        'can_access_internal_db', 'can_create_assessments', 'can_view_analytics',
        'can_manage_settings', 'can_manage_users',
        'can_view_billing', 'can_view_invoices', 'can_view_usage',
        'can_manage_roles', 'can_view_jd', 'can_update_jd', 'can_delete_jd',
        'can_create_resumes', 'can_update_resumes', 'can_delete_resumes',
        'can_view_resumes_granular', 'can_view_assessments', 'can_update_assessments',
        'can_delete_assessments', 'can_view_analytics_granular', 'can_export_analytics',
        'can_view_settings', 'can_update_settings', 'can_delete_settings',
        'can_view_users', 'can_create_users', 'can_update_users', 'can_delete_users',
        'can_view_roles', 'can_create_roles', 'can_update_roles', 'can_delete_roles',
        'can_view_billing_granular', 'can_update_billing', 'can_manage_billing',
        'can_view_invoices_granular', 'can_create_invoices', 'can_update_invoices',
        'can_delete_invoices', 'can_view_usage_granular', 'can_manage_usage',
        'can_view_internal_db', 'can_create_internal_db', 'can_update_internal_db',
        'can_delete_internal_db'
    ]

    missing = []
    for expected in expected_columns:
        if expected not in boolean_columns:
            missing.append(expected)

    if missing:
        print(f'\n❌ MISSING COLUMNS ({len(missing)}):')
        for col in missing:
            print(f'   - {col}')
    else:
        print('\n✅ All expected columns exist!')

    await conn.close()

async def main():
    # Check Abihan tenant (where user bfb567b3-cc82-42ff-9b15-e2e9968ba0c6 exists)
    await check_columns('talentflow_trail', 'tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a')

if __name__ == "__main__":
    asyncio.run(main())
