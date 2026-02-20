"""
Check which permission boolean columns actually exist in the users table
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


async def main():
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database='talentflow_trail'
    )

    schema_name = 'tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a'

    print("=" * 80)
    print("CHECKING ACTUAL PERMISSION COLUMNS IN USERS TABLE")
    print("=" * 80)

    # Get all can_* columns
    columns = await conn.fetch("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = $1
          AND table_name = 'users'
          AND column_name LIKE 'can_%'
        ORDER BY column_name
    """, schema_name)

    print(f"\nFound {len(columns)} permission columns in users table:\n")
    for col in columns:
        print(f"  ✓ {col['column_name']:<35} ({col['data_type']})")

    # List of columns we're trying to use in login
    expected_columns = [
        'can_create_jd', 'can_view_jd', 'can_update_jd', 'can_delete_jd',
        'can_create_resumes', 'can_view_resumes', 'can_update_resumes', 'can_delete_resumes',
        'can_create_users', 'can_view_users', 'can_update_users', 'can_delete_users',
        'can_create_assessments', 'can_view_assessments', 'can_update_assessments', 'can_delete_assessments',
        'can_create_roles', 'can_view_roles', 'can_update_roles', 'can_delete_roles',
        'can_view_settings', 'can_update_settings',
        'can_view_analytics_granular',
        'can_view_billing_granular', 'can_update_billing',
        'can_create_invoices', 'can_view_invoices_granular', 'can_update_invoices',
        'can_view_usage_granular', 'can_update_usage',
        'can_view_internal_db'
    ]

    existing_column_names = [col['column_name'] for col in columns]

    print("\n" + "=" * 80)
    print("CHECKING WHICH COLUMNS WE'RE TRYING TO USE EXIST")
    print("=" * 80)

    missing = []
    for col in expected_columns:
        if col in existing_column_names:
            print(f"  ✓ {col:<35} EXISTS")
        else:
            print(f"  ✗ {col:<35} MISSING")
            missing.append(col)

    if missing:
        print("\n" + "=" * 80)
        print("❌ MISSING COLUMNS:")
        print("=" * 80)
        for col in missing:
            print(f"  - {col}")
        print("\nThese columns need to be added to the users table!")
    else:
        print("\n✅ All expected permission columns exist!")

    await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
