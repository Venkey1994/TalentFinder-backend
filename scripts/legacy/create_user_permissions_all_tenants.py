"""
Create user_permissions table in ALL tenant databases
This table stores individual user permission assignments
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

async def create_user_permissions_for_tenant(tenant_name: str, database_name: str, schema_name: str):
    """Create user_permissions table in a single tenant schema"""
    try:
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=database_name
        )

        print(f'\n[{tenant_name}] Creating user_permissions table in schema: {schema_name}...')

        # Set schema search path
        await conn.execute(f'SET search_path TO {schema_name}')

        # Create user_permissions table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS user_permissions (
                user_id UUID NOT NULL,
                permission_id INTEGER NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                PRIMARY KEY (user_id, permission_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE
            )
        ''')
        print(f'  ✅ Table created')

        # Create indexes
        await conn.execute('''
            CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id
            ON user_permissions(user_id)
        ''')
        await conn.execute('''
            CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id
            ON user_permissions(permission_id)
        ''')
        print(f'  ✅ Indexes created')

        # Count existing rows
        count = await conn.fetchval('SELECT COUNT(*) FROM user_permissions')
        print(f'  ℹ️  Current rows: {count}')

        await conn.close()
        return True

    except Exception as e:
        print(f'  ❌ Error: {e}')
        return False

async def main():
    """Find all tenants and create table in each"""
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
        print('⚠️  No active tenants found!')
        await landlord_conn.close()
        return

    print(f'Found {len(tenants)} active tenants:\n')
    for tenant in tenants:
        print(f'  - {tenant["name"]} ({tenant["subdomain"]}) → {tenant["database_name"]}/{tenant["schema_name"]}')

    await landlord_conn.close()

    print('\n' + '='*60)
    print('Creating user_permissions table in each tenant database...')
    print('='*60)

    # Create table in each tenant schema
    success_count = 0
    fail_count = 0

    for tenant in tenants:
        tenant_name = tenant['name']
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        success = await create_user_permissions_for_tenant(tenant_name, database_name, schema_name)
        if success:
            success_count += 1
        else:
            fail_count += 1

    print('\n' + '='*60)
    print('Migration Summary:')
    print(f'  ✅ Success: {success_count}')
    print(f'  ❌ Failed: {fail_count}')
    print('='*60)

if __name__ == "__main__":
    asyncio.run(main())
