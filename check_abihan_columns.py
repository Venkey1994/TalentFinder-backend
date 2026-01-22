"""
Check the exact columns in Abihan tenant's users table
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

    print(f'Checking columns in {schema_name}.users table\n')

    # Get all columns
    columns = await conn.fetch('''
        SELECT
            column_name,
            data_type,
            column_default,
            is_nullable
        FROM information_schema.columns
        WHERE table_schema = $1 AND table_name = 'users'
        ORDER BY ordinal_position
    ''', schema_name)

    print(f'Found {len(columns)} columns:\n')

    # Check for specific columns we care about
    column_names = [col['column_name'] for col in columns]

    print('Password-related columns:')
    for col in ['password', 'password_hash']:
        if col in column_names:
            print(f'  ✓ {col} EXISTS')
        else:
            print(f'  ✗ {col} MISSING')

    print('\nPermission columns starting with can_create:')
    for col_name in column_names:
        if col_name.startswith('can_create'):
            print(f'  ✓ {col_name}')

    print('\nAll permission columns (can_*):')
    perm_cols = [c for c in column_names if c.startswith('can_')]
    print(f'  Total: {len(perm_cols)} columns')
    for col in sorted(perm_cols):
        print(f'  - {col}')

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
