"""
Create user_permissions table in tenant database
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
DATABASE_NAME = os.getenv('TENANT_DATABASE_NAME', 'talentflow_trail_stg')

async def create_user_permissions_table():
    """Create user_permissions table and indexes"""
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=DATABASE_NAME
    )

    print(f'Connected to database: {DATABASE_NAME}')
    print('Creating user_permissions table...')

    try:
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
        print('  ✅ user_permissions table created successfully')

        # Create indexes for performance
        await conn.execute('''
            CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id
            ON user_permissions(user_id)
        ''')
        print('  ✅ Created index: idx_user_permissions_user_id')

        await conn.execute('''
            CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id
            ON user_permissions(permission_id)
        ''')
        print('  ✅ Created index: idx_user_permissions_permission_id')

        # Check if table exists and show structure
        result = await conn.fetch('''
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_name = 'user_permissions'
            ORDER BY ordinal_position
        ''')

        print('\nTable structure:')
        for row in result:
            print(f'  - {row["column_name"]}: {row["data_type"]}')

        # Count existing rows
        count = await conn.fetchval('SELECT COUNT(*) FROM user_permissions')
        print(f'\nCurrent rows in user_permissions: {count}')

    except Exception as e:
        print(f'  ❌ Error: {e}')
        raise

    await conn.close()
    print('\n✅ Migration completed successfully!')

if __name__ == "__main__":
    asyncio.run(create_user_permissions_table())
