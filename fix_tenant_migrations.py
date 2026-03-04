"""
Fix missing columns for all tenant schemas by running alembic upgrade head.
Addresses:
  - audit_logs missing: actor_role, module_type, session_start_time, etc.
  - users missing: can_archive_jd, can_disable_jd
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy import create_engine, text, pool
from alembic.config import Config
from alembic import command
from app.config import settings


def get_sync_url(db_name: str) -> str:
    base = str(settings.DATABASE_URL).replace('+asyncpg', '').replace('postgresql+asyncpg', 'postgresql')
    parts = base.rsplit('/', 1)
    return f"{parts[0]}/{db_name}"


def get_all_tenants():
    engine = create_engine(get_sync_url(settings.DATABASE_NAME))
    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT database_name, schema_name, subdomain
            FROM tenants
            WHERE status NOT IN ('DELETED')
              AND database_name IS NOT NULL
              AND schema_name IS NOT NULL
            ORDER BY database_name, schema_name
        """))
        tenants = [
            {"database_name": row[0], "schema_name": row[1], "subdomain": row[2]}
            for row in result
        ]
    engine.dispose()
    return tenants


def migrate_tenant(database_name: str, schema_name: str, subdomain: str) -> bool:
    print(f"\n{'='*60}")
    print(f"Migrating: {subdomain} | DB={database_name} | Schema={schema_name}")
    print(f"{'='*60}")

    os.environ['TENANT_DATABASE'] = database_name
    os.environ['TENANT_SCHEMA'] = schema_name

    alembic_cfg = Config(str(Path(__file__).parent / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(Path(__file__).parent / "alembic"))

    try:
        command.upgrade(alembic_cfg, "head")
        print(f"✅ Successfully migrated {subdomain} ({schema_name})")
        return True
    except Exception as e:
        print(f"❌ Error migrating {subdomain} ({schema_name}): {e}")
        return False
    finally:
        os.environ.pop('TENANT_DATABASE', None)
        os.environ.pop('TENANT_SCHEMA', None)


def main():
    print("=" * 60)
    print("TENANT SCHEMA MIGRATION FIX")
    print("Fixing: actor_role/module_type in audit_logs")
    print("Fixing: can_archive_jd/can_disable_jd in users")
    print("=" * 60)

    tenants = get_all_tenants()
    print(f"\nFound {len(tenants)} tenant(s)")

    success_count = 0
    fail_count = 0
    failed = []

    for t in tenants:
        ok = migrate_tenant(t["database_name"], t["schema_name"], t["subdomain"])
        if ok:
            success_count += 1
        else:
            fail_count += 1
            failed.append(f"{t['subdomain']} ({t['database_name']}/{t['schema_name']})")

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Total:   {len(tenants)}")
    print(f"✅ OK:   {success_count}")
    print(f"❌ Fail: {fail_count}")
    if failed:
        print("\nFailed:")
        for f in failed:
            print(f"  - {f}")
    print("=" * 60)


if __name__ == "__main__":
    main()
