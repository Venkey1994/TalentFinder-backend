"""
Run data-plane Alembic migrations for tenant targets.

Examples:
    python scripts/migrate_tenants.py --all
    python scripts/migrate_tenants.py --subdomain sarathi
    python scripts/migrate_tenants.py --database bion_tenant_acme
    python scripts/migrate_tenants.py --database talentflow_trail_stg --schema tenant_xxx
"""
import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.alembic_runner import run_all_tenant_migrations, run_tenant_migrations
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant


async def resolve_tenant_by_subdomain(subdomain: str) -> Tenant | None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.subdomain == subdomain.lower())
        )
        return result.scalar_one_or_none()


def run_one(database_name: str, schema_name: str | None) -> None:
    if schema_name and schema_name.lower() != "public":
        print(f"[MIGRATE] Running tenant migration for {database_name}.{schema_name}")
        run_tenant_migrations(database_name, schema_name)
    else:
        print(f"[MIGRATE] Running tenant migration for {database_name}.public")
        run_tenant_migrations(database_name, "public")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Run tenant Alembic migrations")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="migrate all active tenants")
    group.add_argument("--subdomain", help="migrate one tenant by subdomain")
    group.add_argument("--database", help="migrate one tenant by database name")
    parser.add_argument("--schema", help="tenant schema name when using shared schema isolation")
    args = parser.parse_args()

    if args.all:
        results = await run_all_tenant_migrations()
        print(results)
        return 0 if results.get("failed", 0) == 0 else 1

    if args.subdomain:
        tenant = await resolve_tenant_by_subdomain(args.subdomain)
        if not tenant:
            print(f"[MIGRATE] Tenant not found for subdomain: {args.subdomain}")
            return 2
        if not tenant.database_name:
            print(f"[MIGRATE] Tenant {args.subdomain} has no database_name")
            return 2
        run_one(tenant.database_name, tenant.schema_name)
        return 0

    run_one(args.database, args.schema)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
