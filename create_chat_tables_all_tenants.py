"""
Create chat tables in ALL tenant databases
This creates the tables for team chat functionality:
- chat_channels: Channels/rooms for conversations
- chat_channel_members: Channel membership with roles
- chat_messages: Chat messages
- chat_message_reactions: Emoji reactions on messages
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


async def create_chat_tables_for_tenant(tenant_name: str, database_name: str, schema_name: str):
    """Create chat tables in a single tenant schema"""
    try:
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=database_name
        )

        print(f'\n[{tenant_name}] Creating chat tables in schema: {schema_name}...')

        # Set schema search path
        await conn.execute(f'SET search_path TO "{schema_name}", public')

        # 1. Create chat_channels table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS chat_channels (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                name VARCHAR(255) NOT NULL,
                description TEXT,
                type VARCHAR(20) NOT NULL DEFAULT 'channel',
                is_private BOOLEAN NOT NULL DEFAULT FALSE,
                created_by UUID NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
        ''')
        print(f'  [OK] chat_channels table created')

        # Create indexes for chat_channels
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_channels_tenant_id ON chat_channels(tenant_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_channels_type ON chat_channels(type)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_channels_created_by ON chat_channels(created_by)')
        print(f'  [OK] chat_channels indexes created')

        # 2. Create chat_channel_members table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS chat_channel_members (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                channel_id UUID NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
                user_id UUID NOT NULL,
                role VARCHAR(20) NOT NULL DEFAULT 'member',
                is_muted BOOLEAN NOT NULL DEFAULT FALSE,
                last_read_at TIMESTAMP WITH TIME ZONE,
                joined_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
        ''')
        print(f'  [OK] chat_channel_members table created')

        # Create unique constraint and indexes
        await conn.execute('''
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint WHERE conname = 'uq_chat_channel_members'
                ) THEN
                    ALTER TABLE chat_channel_members
                    ADD CONSTRAINT uq_chat_channel_members UNIQUE (channel_id, user_id);
                END IF;
            END $$;
        ''')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_channel_members_user_id ON chat_channel_members(user_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_channel_members_channel_id ON chat_channel_members(channel_id)')
        print(f'  [OK] chat_channel_members indexes created')

        # 3. Create chat_messages table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS chat_messages (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                channel_id UUID NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
                user_id UUID NOT NULL,
                content TEXT NOT NULL,
                message_type VARCHAR(20) NOT NULL DEFAULT 'text',
                reply_to_id UUID REFERENCES chat_messages(id) ON DELETE SET NULL,
                is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
                is_edited BOOLEAN NOT NULL DEFAULT FALSE,
                is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
                metadata JSONB,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
        ''')
        print(f'  [OK] chat_messages table created')

        # Create indexes for chat_messages
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_messages_channel_id ON chat_messages(channel_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_messages_user_id ON chat_messages(user_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_messages_created_at ON chat_messages(created_at)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_messages_channel_created ON chat_messages(channel_id, created_at)')
        print(f'  [OK] chat_messages indexes created')

        # 4. Create chat_message_reactions table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS chat_message_reactions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
                user_id UUID NOT NULL,
                emoji VARCHAR(50) NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
        ''')
        print(f'  [OK] chat_message_reactions table created')

        # Create unique constraint and index
        await conn.execute('''
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint WHERE conname = 'uq_chat_message_reactions'
                ) THEN
                    ALTER TABLE chat_message_reactions
                    ADD CONSTRAINT uq_chat_message_reactions UNIQUE (message_id, user_id, emoji);
                END IF;
            END $$;
        ''')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_chat_message_reactions_message_id ON chat_message_reactions(message_id)')
        print(f'  [OK] chat_message_reactions indexes created')

        # 5. Create notifications table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS notifications (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL,
                type VARCHAR(20) NOT NULL DEFAULT 'info',
                category VARCHAR(50) NOT NULL DEFAULT 'system',
                title VARCHAR(255) NOT NULL,
                message TEXT NOT NULL,
                action_label VARCHAR(100),
                action_url VARCHAR(500),
                entity_type VARCHAR(50),
                entity_id UUID,
                is_read BOOLEAN NOT NULL DEFAULT FALSE,
                read_at TIMESTAMP WITH TIME ZONE,
                extra_data JSONB,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                expires_at TIMESTAMP WITH TIME ZONE
            )
        ''')
        print(f'  [OK] notifications table created')

        # Create indexes for notifications
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_notifications_tenant_id ON notifications(tenant_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_notifications_user_id ON notifications(user_id)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_notifications_user_unread ON notifications(user_id, is_read)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_notifications_user_created ON notifications(user_id, created_at)')
        await conn.execute('CREATE INDEX IF NOT EXISTS ix_notifications_tenant_user ON notifications(tenant_id, user_id)')
        print(f'  [OK] notifications indexes created')

        # Count existing data
        channels_count = await conn.fetchval('SELECT COUNT(*) FROM chat_channels')
        messages_count = await conn.fetchval('SELECT COUNT(*) FROM chat_messages')
        notifications_count = await conn.fetchval('SELECT COUNT(*) FROM notifications')
        print(f'  [INFO] Current data: {channels_count} channels, {messages_count} messages, {notifications_count} notifications')

        await conn.close()
        return True

    except Exception as e:
        print(f'  [ERROR] {e}')
        return False


async def main():
    """Find all tenants and create chat tables in each"""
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
    print('Creating chat tables in each tenant database...')
    print('='*60)

    # Create tables in each tenant schema
    success_count = 0
    fail_count = 0

    for tenant in tenants:
        tenant_name = tenant['name']
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        success = await create_chat_tables_for_tenant(tenant_name, database_name, schema_name)
        if success:
            success_count += 1
        else:
            fail_count += 1

    print('\n' + '='*60)
    print('Chat Tables Migration Summary:')
    print(f'  [SUCCESS] {success_count}')
    print(f'  [FAILED] {fail_count}')
    print('='*60)


if __name__ == "__main__":
    asyncio.run(main())
