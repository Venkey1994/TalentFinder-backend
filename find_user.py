"""
Find which tenant schema contains the user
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

USER_ID = 'bfb567b3-cc82-42ff-9b15-e2e9968ba0c6'

async def main():
    # Connect to landlord
    landlord_conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=LANDLORD_DB
    )

    print(f'Searching for user {USER_ID}...\n')

    # Get all tenants
    tenants = await landlord_conn.fetch('''
        SELECT id, name, database_name, schema_name
        FROM tenants
        WHERE status IN ('ACTIVE', 'TRIAL') AND isolation_type = 'SCHEMA'
    ''')

    await landlord_conn.close()

    # Search each tenant
    for tenant in tenants:
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        tenant_name = tenant['name']

        try:
            conn = await asyncpg.connect(
                host=DATABASE_HOST,
                port=DATABASE_PORT,
                user=DATABASE_USER,
                password=DATABASE_PASSWORD,
                database=database_name
            )

            await conn.execute(f'SET search_path TO {schema_name}')

            # Check if user exists
            result = await conn.fetchrow(
                'SELECT id, email, full_name, role FROM users WHERE id = $1',
                USER_ID
            )

            if result:
                print(f'✅ FOUND IN: {tenant_name}')
                print(f'   Database: {database_name}')
                print(f'   Schema: {schema_name}')
                print(f'   Email: {result["email"]}')
                print(f'   Name: {result["full_name"]}')
                print(f'   Role: {result["role"]}')

                # Check permissions
                perm_count = await conn.fetchval(
                    'SELECT COUNT(*) FROM user_permissions WHERE user_id = $1',
                    USER_ID
                )
                print(f'   Permissions: {perm_count}')
                break

            await conn.close()

        except Exception as e:
            print(f'❌ Error checking {tenant_name}: {e}')
    else:
        print(f'\n❌ User {USER_ID} NOT FOUND in any tenant!')

if __name__ == "__main__":
    asyncio.run(main())
