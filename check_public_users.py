"""
Check if there's a users table in the public schema that might be interfering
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

    print('Checking for users table in public schema...\n')

    # Check if users table exists in public schema
    public_users = await conn.fetch('''
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'users'
    ''')

    if public_users:
        print('✓ public.users table EXISTS')

        # Get columns from public.users
        columns = await conn.fetch('''
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'users'
            ORDER BY ordinal_position
        ''')

        column_names = [col['column_name'] for col in columns]
        print(f'  Total columns: {len(column_names)}\n')

        # Check for permission columns
        perm_cols = [c for c in column_names if c.startswith('can_')]
        print(f'  Permission columns (can_*): {len(perm_cols)}')

        # Check for specific columns
        if 'can_create_jd' in column_names:
            print('  ✓ can_create_jd EXISTS')
        else:
            print('  ✗ can_create_jd MISSING')

        if 'can_update_jd' in column_names:
            print('  ✓ can_update_jd EXISTS')
        else:
            print('  ✗ can_update_jd MISSING')

        print('\n  All columns:')
        for col in sorted(column_names):
            print(f'    - {col}')
    else:
        print('✗ public.users table DOES NOT EXIST')

    print('\n' + '='*80)
    print('Checking search_path behavior...')
    print('='*80 + '\n')

    # Test what happens with default search_path
    print('1. Default search_path:')
    result = await conn.fetchval('SHOW search_path')
    print(f'   {result}')

    # Try to query users without schema qualification
    try:
        count = await conn.fetchval('SELECT COUNT(*) FROM users')
        print(f'   ✓ SELECT FROM users works (found {count} users)')
        print('   → This means queries will hit public.users by default!')
    except Exception as e:
        print(f'   ✗ SELECT FROM users fails: {e}')
        print('   → Queries need explicit schema or search_path set')

    # Set search_path and try again
    print('\n2. After setting search_path to tenant schema:')
    await conn.execute('SET search_path TO "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public')
    result = await conn.fetchval('SHOW search_path')
    print(f'   {result}')

    try:
        count = await conn.fetchval('SELECT COUNT(*) FROM users')
        print(f'   ✓ SELECT FROM users works (found {count} users)')
        print('   → Now queries hit the tenant schema!')
    except Exception as e:
        print(f'   ✗ SELECT FROM users fails: {e}')

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
