"""
Create teams tables in ALL tenant databases
This creates the tables for team management functionality:
- teams: Team information with team lead reference
- team_members: Team membership (many-to-many)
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


async def create_teams_tables_for_tenant(tenant_name: str, database_name: str, schema_name: str):
    """Create teams tables in a single tenant schema"""
    try:
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=database_name
        )

        print(f'\n[{tenant_name}] Creating teams tables in schema: {schema_name}...')

        # Set schema search path
        await conn.execute(f'SET search_path TO "{schema_name}", public')

        # 1. Create teams table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS teams (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                name VARCHAR(255) NOT NULL,
                description TEXT,
                team_lead_id UUID,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_by UUID,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
        ''')
        print(f'  [OK] teams table created')

        # Create indexes for teams
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_teams_tenant_id ON teams(tenant_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_teams_team_lead_id ON teams(team_lead_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_teams_is_active ON teams(is_active)')
        print(f'  [OK] teams indexes created')

        # 2. Create team_members table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS team_members (
                team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                user_id UUID NOT NULL,
                added_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                PRIMARY KEY (team_id, user_id)
            )
        ''')
        print(f'  [OK] team_members table created')

        # Create indexes for team_members
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_team_members_user_id ON team_members(user_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_team_members_team_id ON team_members(team_id)')
        print(f'  [OK] team_members indexes created')

        # Count existing data
        teams_count = await conn.fetchval('SELECT COUNT(*) FROM teams')
        members_count = await conn.fetchval('SELECT COUNT(*) FROM team_members')
        print(f'  [INFO] Current data: {teams_count} teams, {members_count} team members')

        await conn.close()
        return True

    except Exception as e:
        print(f'  [ERROR] {e}')
        return False


async def main():
    """Find all tenants and create teams tables in each"""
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
    print('Creating teams tables in each tenant database...')
    print('='*60)

    # Create tables in each tenant schema
    success_count = 0
    fail_count = 0

    for tenant in tenants:
        tenant_name = tenant['name']
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        success = await create_teams_tables_for_tenant(tenant_name, database_name, schema_name)
        if success:
            success_count += 1
        else:
            fail_count += 1

    print('\n' + '='*60)
    print('Teams Tables Migration Summary:')
    print(f'  [SUCCESS] {success_count}')
    print(f'  [FAILED] {fail_count}')
    print('='*60)


if __name__ == "__main__":
    asyncio.run(main())
