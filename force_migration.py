"""
Force migration script - adds missing columns to all tables
"""
import asyncio
import asyncpg

# Database connection details
DATABASE_HOST = "143.1.1.102"
DATABASE_PORT = 5432
DATABASE_USER = "talentflow"
DATABASE_PASSWORD = "test1234"
DATABASE_NAME = "talentflow_trail"  # Tenant database

# All ALTER statements needed
ALTER_STATEMENTS = [
    # assessments table
    "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS tenant_id UUID",
    # assessment_invitations table
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS tenant_id UUID",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS invited_by UUID",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS invitation_link TEXT",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_accepted BOOLEAN DEFAULT FALSE",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_accepted_at TIMESTAMP",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_ip VARCHAR(50)",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_status VARCHAR(20) DEFAULT 'none'",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_reason TEXT",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_by UUID",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_at TIMESTAMP",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_by UUID",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_at TIMESTAMP",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_rejection_reason TEXT",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE",
    "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS errors JSONB DEFAULT '[]'",
]

async def run_migration():
    print("=" * 60)
    print("FORCE MIGRATION - Adding missing columns")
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

        # Run all ALTER statements
        print("\nRunning ALTER statements on public schema...")
        for stmt in ALTER_STATEMENTS:
            try:
                await conn.execute(stmt)
                print(f"  OK: {stmt[:60]}...")
            except Exception as e:
                print(f"  SKIP: {stmt[:40]}... ({e})")

        # Also check for schema-based tables (if using SCHEMA isolation)
        schemas_query = """
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name NOT IN ('information_schema', 'pg_catalog', 'pg_toast', 'public')
            AND schema_name NOT LIKE 'pg_%'
        """
        schemas = await conn.fetch(schemas_query)

        for schema in schemas:
            schema_name = schema['schema_name']
            print(f"\nRunning ALTER statements on schema: {schema_name}")

            for stmt in ALTER_STATEMENTS:
                # Replace table name with schema-qualified name
                schema_stmt = stmt.replace("ALTER TABLE ", f'ALTER TABLE "{schema_name}".')
                try:
                    await conn.execute(schema_stmt)
                    print(f"  OK: {schema_stmt[:60]}...")
                except Exception as e:
                    print(f"  SKIP: {schema_stmt[:50]}... ({str(e)[:30]})")

        await conn.close()
        print("\n" + "=" * 60)
        print("MIGRATION COMPLETE")
        print("Please restart your backend server now!")
        print("=" * 60)

    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(run_migration())
