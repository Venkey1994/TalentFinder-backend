"""
Migration script - Add columns for parallel question generation feature
Adds:
- questions_generated_at column to assessment_attempts
- Updates status column to allow longer values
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
SCHEMA_NAME = os.getenv('TENANT_SCHEMA_NAME', 'tenant_a963f6d5_9f21_4b3e_bbfd_3950dfcaa432')


async def run_migration():
    print("=" * 60)
    print("MIGRATION - Parallel Question Generation Feature")
    print("=" * 60)

    try:
        # Connect directly to the tenant database
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=DATABASE_NAME
        )

        print(f"\nConnected to database: {DATABASE_NAME}")
        print(f"Target schema: {SCHEMA_NAME}")

        # Migration statements
        MIGRATION_STATEMENTS = [
            # Add questions_generated_at column
            f'''
            ALTER TABLE "{SCHEMA_NAME}".assessment_attempts
            ADD COLUMN IF NOT EXISTS questions_generated_at TIMESTAMP
            ''',

            # Update status column to allow longer values (30 chars)
            f'''
            ALTER TABLE "{SCHEMA_NAME}".assessment_attempts
            ALTER COLUMN status TYPE VARCHAR(30)
            ''',

            # Update default value for status
            f'''
            ALTER TABLE "{SCHEMA_NAME}".assessment_attempts
            ALTER COLUMN status SET DEFAULT 'pending_system_check'
            ''',

            # Add index on status for cleanup job performance
            f'''
            CREATE INDEX IF NOT EXISTS idx_attempts_status
            ON "{SCHEMA_NAME}".assessment_attempts(status)
            ''',

            # Add index on created_at for cleanup job performance
            f'''
            CREATE INDEX IF NOT EXISTS idx_attempts_created_at
            ON "{SCHEMA_NAME}".assessment_attempts(created_at)
            ''',
        ]

        print("\nRunning migrations...")
        for i, stmt in enumerate(MIGRATION_STATEMENTS):
            try:
                await conn.execute(stmt)
                print(f"  [{i+1}/{len(MIGRATION_STATEMENTS)}] Success")
            except Exception as e:
                error_msg = str(e)
                if "already exists" in error_msg.lower() or "does not exist" in error_msg.lower():
                    print(f"  [{i+1}/{len(MIGRATION_STATEMENTS)}] Skipped (already applied or not needed)")
                else:
                    print(f"  [{i+1}/{len(MIGRATION_STATEMENTS)}] Error: {e}")

        # Verify the changes
        print("\nVerifying migration...")
        columns = await conn.fetch(f'''
            SELECT column_name, data_type, character_maximum_length
            FROM information_schema.columns
            WHERE table_schema = '{SCHEMA_NAME}'
            AND table_name = 'assessment_attempts'
            AND column_name IN ('status', 'questions_generated_at')
        ''')

        for col in columns:
            print(f"  - {col['column_name']}: {col['data_type']}", end="")
            if col['character_maximum_length']:
                print(f"({col['character_maximum_length']})")
            else:
                print()

        await conn.close()
        print("\n" + "=" * 60)
        print("MIGRATION COMPLETE")
        print("=" * 60)

    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(run_migration())
