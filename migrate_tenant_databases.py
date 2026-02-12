"""
Migrate all tenant databases by fetching tenant info from control plane
"""
import asyncio
import subprocess
import os
import sys
from sqlalchemy import create_engine, text
from app.config import settings

async def get_all_tenants():
    """Get all tenants from control plane"""
    # Control plane database URL (landlord database)
    control_plane_url = settings.DATABASE_URL_SYNC

    engine = create_engine(control_plane_url)

    with engine.connect() as conn:
        # Get all active tenants with their database info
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

def run_migration_on_tenant(tenant):
    """Run alembic migration on a specific tenant database"""
    print(f"\n{'='*60}")
    print(f"Migrating: {tenant['database_name']}")
    print(f"  Host: {tenant['database_host']}")
    print(f"  Port: {tenant['database_port']}")
    print(f"{'='*60}")

    # Build database URL for this tenant
    user = settings.DATABASE_USER
    password = settings.DATABASE_PASSWORD
    host = tenant['database_host'] or settings.DATABASE_HOST
    port = tenant['database_port'] or settings.DATABASE_PORT
    db_name = tenant['database_name']

    db_url = f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{db_name}"

    # Set environment variable
    env = os.environ.copy()
    env['DATABASE_URL'] = db_url

    try:
        # Run alembic upgrade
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
        print(f"✅ Successfully migrated {db_name}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"❌ Error migrating {db_name}:")
        print(e.stdout)
        print(e.stderr)
        return False

async def main():
    print("="*60)
    print("TENANT DATABASE MIGRATION TOOL")
    print("="*60)

    # Get all tenants
    print("\nFetching all tenants from control plane...")
    tenants = await get_all_tenants()

    if not tenants:
        print("⚠️  No active tenants found!")
        return

    print(f"\nFound {len(tenants)} active tenant(s):")
    for tenant in tenants:
        print(f"  - {tenant['database_name']} (Status: {tenant['status']})")

    # Confirm (skip if --yes flag provided)
    auto_confirm = '--yes' in sys.argv or '-y' in sys.argv
    if not auto_confirm:
        response = input(f"\nProceed with migrating {len(tenants)} tenant database(s)? [y/N]: ")
        if response.lower() != 'y':
            print("Migration cancelled.")
            return
    else:
        print(f"\nAuto-confirming migration of {len(tenants)} tenant database(s) (--yes flag provided)")

    # Migrate each tenant
    success_count = 0
    fail_count = 0

    for tenant in tenants:
        if run_migration_on_tenant(tenant):
            success_count += 1
        else:
            fail_count += 1

    # Summary
    print("\n" + "="*60)
    print("MIGRATION SUMMARY")
    print("="*60)
    print(f"Total tenants: {len(tenants)}")
    print(f"✅ Successful: {success_count}")
    print(f"❌ Failed: {fail_count}")
    print("="*60)

if __name__ == "__main__":
    asyncio.run(main())
