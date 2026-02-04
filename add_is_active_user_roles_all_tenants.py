"""
Add is_active column to user_roles table in ALL tenant schemas.
This fixes the error: column ur.is_active does not exist
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

# Database connection from environment
DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')
LANDLORD_DB = os.getenv('DATABASE_NAME', 'talentflow_landlord')


async def add_is_active_column(tenant_name: str, database_name: str, schema_name: str):
    """Add is_active column to user_roles table in a single tenant schema"""
    try:
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=database_name
        )

        print(f'\n[{tenant_name}] Processing schema: {schema_name}...')

        # Set schema search path
        await conn.execute(f'SET search_path TO "{schema_name}", public')

        # Check if column already exists
        column_exists = await conn.fetchval('''
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = $1
                AND table_name = 'user_roles'
                AND column_name = 'is_active'
            )
        ''', schema_name)

        if column_exists:
            print(f'  [SKIP] is_active column already exists')
        else:
            # Add is_active column with default value true
            await conn.execute('''
                ALTER TABLE user_roles
                ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE
            ''')
            print(f'  [OK] Added is_active column to user_roles')

        # Verify the column exists now
        columns = await conn.fetch('''
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = $1 AND table_name = 'user_roles'
            ORDER BY ordinal_position
        ''', schema_name)
        col_names = [c['column_name'] for c in columns]
        print(f'  [INFO] user_roles columns: {", ".join(col_names)}')

        await conn.close()
        return True

    except Exception as e:
        print(f'  [ERROR] {e}')
        return False


async def main():
    """Find all tenants and add column to each"""
    # Connect to landlord database
    landlord_conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=LANDLORD_DB
    )

    print(f'Connected to landlord database: {LANDLORD_DB}')
    print('Finding all tenant databases...\n')

    # Get all active tenants
    tenants = await landlord_conn.fetch('''
        SELECT id, name, database_name, schema_name, subdomain, status
        FROM tenants
        WHERE status IN ('ACTIVE', 'TRIAL') AND isolation_type = 'SCHEMA'
        ORDER BY created_at DESC
    ''')

    if not tenants:
        print('[WARNING] No active tenants found!')
        await landlord_conn.close()
        return

    print(f'Found {len(tenants)} active tenants:\n')
    for tenant in tenants:
        print(f'  - {tenant["name"]} ({tenant["subdomain"]}) -> {tenant["database_name"]}/{tenant["schema_name"]}')

    await landlord_conn.close()

    print('\n' + '='*60)
    print('Adding is_active column to user_roles in each tenant...')
    print('='*60)

    # Process each tenant schema
    success_count = 0
    fail_count = 0

    for tenant in tenants:
        tenant_name = tenant['name']
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        success = await add_is_active_column(tenant_name, database_name, schema_name)
        if success:
            success_count += 1
        else:
            fail_count += 1

    print('\n' + '='*60)
    print('Migration Summary:')
    print(f'  [SUCCESS] {success_count}')
    print(f'  [FAILED] {fail_count}')
    print('='*60)


if __name__ == "__main__":
    asyncio.run(main())
