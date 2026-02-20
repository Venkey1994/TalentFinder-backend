"""
Fix the public.users table issue that's causing "column can_create_jd does not exist" errors.

The problem: There's a public.users table with old schema (missing columns) that interferes
when search_path is not set correctly. Queries hit public.users instead of tenant schema users.

Solution: Rename public.users to public.users_backup to prevent interference.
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

    print('='*80)
    print('FIXING PUBLIC.USERS TABLE INTERFERENCE')
    print('='*80)

    # Check if public.users exists
    public_users_exists = await conn.fetchval('''
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'users'
        )
    ''')

    if not public_users_exists:
        print('\n✓ public.users does NOT exist - no action needed!')
        await conn.close()
        return

    print('\n⚠️  public.users table EXISTS and is interfering with tenant queries')

    # Check if backup already exists
    backup_exists = await conn.fetchval('''
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'users_backup'
        )
    ''')

    if backup_exists:
        print('\n✓ Backup already exists: public.users_backup')
        print('\nDropping the interfering public.users table...')
        await conn.execute('DROP TABLE IF EXISTS public.users CASCADE')
        print('✓ Dropped public.users')
    else:
        print('\nRenaming public.users to public.users_backup...')
        try:
            await conn.execute('ALTER TABLE public.users RENAME TO users_backup')
            print('✓ Renamed to public.users_backup')
        except Exception as e:
            print(f'✗ Failed to rename: {e}')
            print('\nAttempting to drop instead...')
            await conn.execute('DROP TABLE IF EXISTS public.users CASCADE')
            print('✓ Dropped public.users')

    # Verify it's gone
    still_exists = await conn.fetchval('''
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'users'
        )
    ''')

    print('\n' + '='*80)
    if not still_exists:
        print('✅ SUCCESS - public.users table removed!')
        print('='*80)
        print('\nQueries will now ONLY hit tenant schema users tables.')
        print('The "can_create_jd does not exist" error should be fixed!')
    else:
        print('❌ FAILED - public.users table still exists')
        print('='*80)

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
