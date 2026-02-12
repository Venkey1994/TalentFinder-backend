"""
Comprehensive migration script for view permissions (can_view_scoring, can_view_ai_match)
Handles BOTH:
1. Dedicated tenant databases (via Alembic)
2. Tenant schemas in shared databases (via direct SQL)
"""
import asyncio
import subprocess
import os
import sys
from sqlalchemy import create_engine, text
from app.config import settings

# Databases with tenant schemas
DATABASES_WITH_SCHEMAS = ['talentflow_shared', 'talentflow_trail']


async def get_dedicated_tenant_databases():
    """Get all tenants with dedicated databases from control plane"""
    control_plane_url = settings.DATABASE_URL_SYNC
    engine = create_engine(control_plane_url)

    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT
                id,
                database_name,
                database_host,
                database_port,
                status
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY database_name
        """))
        tenants = []
        for row in result:
            tenants.append({
                'id': str(row[0]),
                'database_name': row[1],
                'database_host': row[2],
                'database_port': row[3],
                'status': row[4]
            })

    engine.dispose()
    return tenants


def migrate_dedicated_database_via_alembic(tenant):
    """Run Alembic migration on a dedicated tenant database"""
    print(f"\n{'='*60}")
    print(f"📦 Migrating dedicated database: {tenant['database_name']}")
    print(f"{'='*60}")

    # Build database URL
    user = settings.DATABASE_USER
    password = settings.DATABASE_PASSWORD
    host = tenant['database_host'] or settings.DATABASE_HOST
    port = tenant['database_port'] or settings.DATABASE_PORT
    db_name = tenant['database_name']

    db_url = f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{db_name}"

    # Set environment variable for Alembic
    env = os.environ.copy()
    env['DATABASE_URL'] = db_url

    try:
        # Run alembic upgrade to head
        result = subprocess.run(
            ['alembic', 'upgrade', 'head'],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            cwd='/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend'
        )
        print(result.stdout)
        if result.stderr:
            print("STDERR:", result.stderr)
        print(f"✅ Successfully migrated {db_name} via Alembic")
        return True
    except subprocess.CalledProcessError as e:
        print(f"❌ Error migrating {db_name}:")
        print(e.stdout)
        print(e.stderr)
        return False


def migrate_tenant_schema_via_sql(database_name, schema_name):
    """Run direct SQL migration on a tenant schema"""
    print(f"  → Migrating schema: {schema_name}")

    db_url = settings.get_tenant_database_url(database_name, sync=True)
    engine = create_engine(db_url)

    try:
        with engine.connect() as conn:
            # 1. Add columns if they don't exist
            conn.execute(text(f"""
                ALTER TABLE "{schema_name}".users
                ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE
            """))

            conn.execute(text(f"""
                ALTER TABLE "{schema_name}".users
                ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE
            """))

            # 2. Grant permissions to tenant admins
            result = conn.execute(text(f"""
                UPDATE "{schema_name}".users
                SET can_view_scoring = true, can_view_ai_match = true
                WHERE role = 'tenant_admin'
                AND (can_view_scoring = false OR can_view_ai_match = false)
            """))
            admin_count = result.rowcount

            # 3. Grant view_scoring to users with run_scoring
            result = conn.execute(text(f"""
                UPDATE "{schema_name}".users
                SET can_view_scoring = true
                WHERE can_run_scoring = true AND can_view_scoring = false
            """))
            scoring_count = result.rowcount

            # 4. Grant view_ai_match to users with run_ai_match
            result = conn.execute(text(f"""
                UPDATE "{schema_name}".users
                SET can_view_ai_match = true
                WHERE can_run_ai_match = true AND can_view_ai_match = false
            """))
            match_count = result.rowcount

            # 5. Sync to JSONB permissions column
            result = conn.execute(text(f"""
                UPDATE "{schema_name}".users
                SET permissions = permissions ||
                    jsonb_build_object(
                        'can_view_scoring', can_view_scoring,
                        'can_view_ai_match', can_view_ai_match
                    )
                WHERE NOT (permissions ? 'can_view_scoring' AND permissions ? 'can_view_ai_match')
            """))
            jsonb_count = result.rowcount

            conn.commit()

            print(f"    ✓ Columns added")
            print(f"    ✓ Granted to {admin_count} admin(s)")
            print(f"    ✓ Granted view_scoring to {scoring_count} user(s)")
            print(f"    ✓ Granted view_ai_match to {match_count} user(s)")
            print(f"    ✓ Synced JSONB for {jsonb_count} user(s)")

            return True

    except Exception as e:
        print(f"    ❌ Error: {e}")
        return False
    finally:
        engine.dispose()


async def main():
    print("="*70)
    print("VIEW PERMISSIONS MIGRATION - COMPREHENSIVE")
    print("Adding: can_view_scoring, can_view_ai_match")
    print("="*70)

    total_success = 0
    total_failed = 0

    # ========== PART 1: Migrate tenant schemas via SQL ==========
    print("\n" + "="*70)
    print("PART 1: TENANT SCHEMAS (Direct SQL)")
    print("="*70)

    for database_name in DATABASES_WITH_SCHEMAS:
        print(f"\n📦 Processing {database_name}...")

        # Get all tenant schemas
        db_url = settings.get_tenant_database_url(database_name, sync=True)
        engine = create_engine(db_url)

        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT schema_name
                    FROM information_schema.schemata
                    WHERE schema_name LIKE 'tenant_%'
                    ORDER BY schema_name
                """))
                schemas = [row[0] for row in result]
        finally:
            engine.dispose()

        print(f"   Found {len(schemas)} tenant schema(s)")

        for schema_name in schemas:
            if migrate_tenant_schema_via_sql(database_name, schema_name):
                total_success += 1
            else:
                total_failed += 1

    # ========== PART 2: Migrate dedicated databases via Alembic ==========
    print("\n" + "="*70)
    print("PART 2: DEDICATED TENANT DATABASES (Alembic)")
    print("="*70)

    print("\nFetching dedicated tenant databases from control plane...")
    tenants = await get_dedicated_tenant_databases()

    if tenants:
        print(f"Found {len(tenants)} dedicated tenant database(s):")
        for tenant in tenants:
            print(f"  - {tenant['database_name']}")

        # Confirm
        auto_confirm = '--yes' in sys.argv or '-y' in sys.argv
        if not auto_confirm:
            response = input(f"\nProceed with Alembic migration on {len(tenants)} database(s)? [y/N]: ")
            if response.lower() != 'y':
                print("Alembic migration cancelled.")
                tenants = []
        else:
            print(f"\nAuto-confirming Alembic migration (--yes flag provided)")

        for tenant in tenants:
            if migrate_dedicated_database_via_alembic(tenant):
                total_success += 1
            else:
                total_failed += 1
    else:
        print("⚠️  No dedicated tenant databases found")

    # ========== SUMMARY ==========
    print("\n" + "="*70)
    print("MIGRATION COMPLETE")
    print("="*70)
    print(f"✅ Successful: {total_success}")
    print(f"❌ Failed: {total_failed}")
    print("="*70)
    print("\n📝 What was migrated:")
    print("  1. Added can_view_scoring and can_view_ai_match columns")
    print("  2. Granted permissions to tenant_admin users")
    print("  3. Granted permissions to users with RUN permissions")
    print("  4. Synced boolean columns to JSONB permissions column")
    print("="*70)


if __name__ == "__main__":
    asyncio.run(main())
