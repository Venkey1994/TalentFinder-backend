"""
Comprehensive tenant migration & auto-heal script.

Runs ALL migration steps for every tenant (or a single tenant), ensuring
a fully working schema regardless of how the tenant was originally created.

Steps per tenant:
  1. run_migrations()          — CREATE TABLE IF NOT EXISTS (174 tables + indexes + catch-up columns)
  2. seed_rbac_data()          — 4 roles, permissions, role_permissions (ON CONFLICT DO NOTHING)
  3. seed_master_data()        — experience levels, education levels, industry types
  4. Alembic stamp + migrate   — versioned schema changes
  5. copy_tenant_admin_to_users() — admin user with both password + password_hash
  6. fix_id_defaults()         — ensure all UUID id columns have DEFAULT gen_random_uuid()

Every operation is idempotent — safe to run repeatedly.

Examples:
    python scripts/migrate_tenants.py --all
    python scripts/migrate_tenants.py --all --dry-run
    python scripts/migrate_tenants.py --subdomain sarathi
    python scripts/migrate_tenants.py --database talentflow_shared_stg --schema tenant_xxx
    python scripts/migrate_tenants.py --tenant-id 84b9c5a5-27e2-4360-a13a-8463017fd9a2
"""
import argparse
import asyncio
import sys
import time
from pathlib import Path
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant


async def ensure_candidates_table(database_name: str, schema_name: Optional[str] = None) -> bool:
    """
    Ensure the `candidates` table exists in the tenant schema.
    This table is created by an Alembic migration that iterates all schemas,
    which can miss newly-created tenants. This is a direct catch-up.
    """
    target_schema = schema_name or "public"
    url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
    engine = create_async_engine(url, pool_size=1, max_overflow=0)
    try:
        q = f'"{target_schema}".'
        async with engine.begin() as conn:
            await conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {q}entity_display_id_sequences (
                    tenant_id UUID NOT NULL,
                    prefix VARCHAR(20) NOT NULL,
                    last_seq INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (tenant_id, prefix)
                )
            """))
            await conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {q}candidates (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    tenant_id UUID NOT NULL,
                    email VARCHAR(255) NOT NULL,
                    name VARCHAR(255),
                    phone VARCHAR(50),
                    cid_seq_no INTEGER NOT NULL,
                    cid VARCHAR(20) NOT NULL,
                    first_seen_in VARCHAR(50),
                    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    CONSTRAINT uq_candidates_tenant_email UNIQUE (tenant_id, email),
                    CONSTRAINT uq_candidates_tenant_cid_seq UNIQUE (tenant_id, cid_seq_no)
                )
            """))
            await conn.execute(text(f'CREATE INDEX IF NOT EXISTS ix_candidates_tenant_id ON {q}candidates (tenant_id)'))
            await conn.execute(text(f'CREATE INDEX IF NOT EXISTS ix_candidates_tenant_cid ON {q}candidates (tenant_id, cid)'))
            # Add candidate_id columns to dependent tables (idempotent)
            for table in ("assessment_invitations", "ai_interview_sessions", "ai_interview_invitations", "resumes"):
                try:
                    await conn.execute(text(f'ALTER TABLE {q}{table} ADD COLUMN IF NOT EXISTS candidate_id UUID'))
                    await conn.execute(text(f'CREATE INDEX IF NOT EXISTS ix_{table}_candidate_id ON {q}{table} (candidate_id)'))
                except Exception:
                    pass  # Table may not exist
        return True
    except Exception as e:
        print(f"  [WARN] ensure_candidates_table failed: {e}")
        return False
    finally:
        await engine.dispose()


async def fix_id_defaults(database_name: str, schema_name: Optional[str] = None) -> int:
    """
    Ensure all UUID 'id' columns have DEFAULT gen_random_uuid().
    Returns the number of columns fixed.
    """
    target_schema = schema_name or "public"
    db_host = settings.DATABASE_HOST
    db_port = settings.DATABASE_PORT
    url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{db_host}:{db_port}/{database_name}"
    engine = create_async_engine(url, pool_size=1, max_overflow=0)

    fixed = 0
    try:
        # First ensure pgcrypto is in public schema
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto SCHEMA public"))
            await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp" SCHEMA public'))

        async with engine.begin() as conn:
            result = await conn.execute(text("""
                SELECT table_schema, table_name
                FROM information_schema.columns
                WHERE column_name = 'id'
                  AND data_type = 'uuid'
                  AND (column_default IS NULL OR column_default NOT LIKE '%%gen_random_uuid%%')
                  AND table_schema = :schema
            """), {"schema": target_schema})
            rows = result.fetchall()

            for row in rows:
                tbl_schema, tbl_name = row[0], row[1]
                try:
                    await conn.execute(text(
                        f'ALTER TABLE "{tbl_schema}"."{tbl_name}" ALTER COLUMN id SET DEFAULT gen_random_uuid()'
                    ))
                    fixed += 1
                except Exception as e:
                    print(f"  [WARN] Could not fix {tbl_schema}.{tbl_name}.id: {e}")
    finally:
        await engine.dispose()

    return fixed


async def migrate_one_tenant(
    database_name: str,
    schema_name: Optional[str],
    admin_email: Optional[str] = None,
    admin_name: Optional[str] = None,
    password_hash: Optional[str] = None,
    tenant_id: Optional[str] = None,
    dry_run: bool = False,
) -> dict:
    """
    Run the full migration pipeline for a single tenant.
    Returns a dict with step results.
    """
    label = f"{database_name}.{schema_name or 'public'}"
    result = {"tenant": label, "steps": {}, "success": True}

    if dry_run:
        print(f"  [DRY-RUN] Would migrate: {label}")
        return result

    from app.routers.migrations import (
        run_migrations,
        seed_rbac_data,
        seed_master_data,
        copy_tenant_admin_to_users,
        run_alembic_migrations_for_tenant,
    )

    # Step 1: Create/update all tables + catch-up columns
    print(f"  [1/6] Creating tables...")
    try:
        tables = await run_migrations(database_name, schema_name)
        created = sum(1 for t in tables if hasattr(t, "status") and t.status == "created")
        existed = sum(1 for t in tables if hasattr(t, "status") and t.status == "exists")
        failed = sum(1 for t in tables if hasattr(t, "status") and t.status == "error")
        result["steps"]["tables"] = {"created": created, "existed": existed, "failed": failed}
        print(f"         {created} created, {existed} existed, {failed} failed")
    except Exception as e:
        result["steps"]["tables"] = {"error": str(e)[:100]}
        result["success"] = False
        print(f"         ERROR: {e}")

    # Step 2: Seed RBAC
    print(f"  [2/6] Seeding RBAC...")
    try:
        rbac = await seed_rbac_data(database_name, schema_name)
        result["steps"]["rbac"] = {"components": len(rbac)}
        print(f"         {len(rbac)} components")
    except Exception as e:
        result["steps"]["rbac"] = {"error": str(e)[:100]}
        print(f"         ERROR: {e}")

    # Step 3: Seed master data
    print(f"  [3/6] Seeding master data...")
    try:
        master = await seed_master_data(database_name, schema_name)
        result["steps"]["master_data"] = {"records": len(master)}
        print(f"         {len(master)} records")
    except Exception as e:
        result["steps"]["master_data"] = {"error": str(e)[:100]}
        print(f"         ERROR: {e}")

    # Step 4: Alembic migrations
    # Do NOT stamp unconditionally — stamping at head skips pending migrations
    # that create tables like `candidates`. The Alembic migrations themselves
    # are idempotent (use IF NOT EXISTS / column_exists checks), so running
    # upgrade head from scratch is safe.
    print(f"  [4/6] Running Alembic migrations...")
    try:
        alembic_result = await run_alembic_migrations_for_tenant(database_name, schema_name)
        result["steps"]["alembic"] = alembic_result
        print(f"         {alembic_result.get('status', 'unknown')} — {alembic_result.get('message', '')[:120]}")
    except Exception as e:
        result["steps"]["alembic"] = {"error": str(e)[:100]}
        print(f"         ERROR: {e}")

    # Step 4.5: Ensure candidates table (Alembic's multi-schema iteration can miss new tenants)
    print(f"  [4.5/6] Ensuring candidates table...")
    try:
        ok = await ensure_candidates_table(database_name, schema_name)
        result["steps"]["candidates_table"] = {"status": "ok" if ok else "warn"}
        print(f"         {'ok' if ok else 'warn'}")
    except Exception as e:
        result["steps"]["candidates_table"] = {"error": str(e)[:100]}
        print(f"         ERROR: {e}")

    # Step 5: Create admin user ONLY if not exists (never override existing data)
    if admin_email and password_hash:
        print(f"  [5/6] Checking admin user: {admin_email}")
        try:
            db_host = settings.DATABASE_HOST
            db_port = settings.DATABASE_PORT
            check_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{db_host}:{db_port}/{database_name}"
            check_engine = create_async_engine(check_url, pool_size=1, max_overflow=0)
            try:
                async with check_engine.connect() as conn:
                    if schema_name:
                        await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                    user_check = await conn.execute(
                        text("SELECT id FROM users WHERE email = :email LIMIT 1"),
                        {"email": admin_email},
                    )
                    existing_user = user_check.fetchone()
            finally:
                await check_engine.dispose()

            if existing_user:
                result["steps"]["admin_user"] = {"status": "exists", "message": "Admin user already exists — not modified"}
                print(f"         Already exists — skipped (no override)")
            else:
                admin_result = await copy_tenant_admin_to_users(
                    database_name=database_name,
                    schema_name=schema_name,
                    admin_email=admin_email,
                    admin_name=admin_name or "Admin",
                    password_hash=password_hash,
                    tenant_id=tenant_id,
                )
                result["steps"]["admin_user"] = {"status": admin_result.status, "message": admin_result.message}
                print(f"         Created: {admin_result.message}")
        except Exception as e:
            result["steps"]["admin_user"] = {"error": str(e)[:100]}
            print(f"         ERROR: {e}")
    else:
        print(f"  [5/6] Skipped admin user (no credentials in landlord DB)")
        result["steps"]["admin_user"] = {"status": "skipped"}

    # Step 6: Fix id defaults
    print(f"  [6/6] Fixing UUID id defaults...")
    try:
        fixed_count = await fix_id_defaults(database_name, schema_name)
        result["steps"]["id_defaults"] = {"fixed": fixed_count}
        print(f"         {fixed_count} columns fixed")
    except Exception as e:
        result["steps"]["id_defaults"] = {"error": str(e)[:100]}
        print(f"         ERROR: {e}")

    return result


async def get_all_tenants() -> list[Tenant]:
    """Get all provisioned tenants from landlord DB."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(
                Tenant.database_name != None,
                Tenant.status != "DELETED",
            )
        )
        return result.scalars().all()


async def get_tenant_by_subdomain(subdomain: str) -> Optional[Tenant]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.subdomain == subdomain.lower())
        )
        return result.scalar_one_or_none()


async def get_tenant_by_id(tenant_id: str) -> Optional[Tenant]:
    from uuid import UUID
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.id == UUID(tenant_id))
        )
        return result.scalar_one_or_none()


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Comprehensive tenant migration & auto-heal",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Steps run per tenant:
  1. CREATE TABLE IF NOT EXISTS  (174 tables + indexes + catch-up ALTER columns)
  2. Seed RBAC                   (roles, permissions, role_permissions)
  3. Seed master data            (experience levels, education levels, etc.)
  4. Alembic migrations          (versioned schema changes)
  5. Admin user                  (copy from landlord DB with password + password_hash)
  6. Fix UUID id defaults        (ensure gen_random_uuid() on all id columns)
""",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="migrate ALL provisioned tenants")
    group.add_argument("--subdomain", help="migrate one tenant by subdomain")
    group.add_argument("--tenant-id", help="migrate one tenant by UUID")
    group.add_argument("--database", help="migrate by database name (use with --schema)")
    parser.add_argument("--schema", help="schema name (for --database mode)")
    parser.add_argument("--dry-run", action="store_true", help="show what would be done without executing")
    args = parser.parse_args()

    start = time.time()
    results = []

    if args.all:
        tenants = await get_all_tenants()
        print(f"\n{'=' * 70}")
        print(f"  COMPREHENSIVE MIGRATION — {len(tenants)} tenants")
        print(f"{'=' * 70}\n")

        success_count = 0
        fail_count = 0

        for i, tenant in enumerate(tenants, 1):
            db_name = tenant.database_name
            schema_name = tenant.schema_name if getattr(tenant, "isolation_type", None) == "SCHEMA" else None
            print(f"\n[{i}/{len(tenants)}] {tenant.subdomain} ({db_name}.{schema_name or 'public'})")
            print(f"  Status: {tenant.status}")

            r = await migrate_one_tenant(
                database_name=db_name,
                schema_name=schema_name,
                admin_email=tenant.admin_email,
                admin_name=tenant.admin_name,
                password_hash=tenant.password,
                tenant_id=str(tenant.id),
                dry_run=args.dry_run,
            )
            results.append(r)
            if r["success"]:
                success_count += 1
            else:
                fail_count += 1

        elapsed = time.time() - start
        print(f"\n{'=' * 70}")
        print(f"  DONE — {success_count} succeeded, {fail_count} failed ({elapsed:.1f}s)")
        print(f"{'=' * 70}\n")
        return 0 if fail_count == 0 else 1

    # Single tenant mode
    tenant = None
    if args.subdomain:
        tenant = await get_tenant_by_subdomain(args.subdomain)
        if not tenant:
            print(f"[ERROR] Tenant not found for subdomain: {args.subdomain}")
            return 2
    elif args.tenant_id:
        tenant = await get_tenant_by_id(args.tenant_id)
        if not tenant:
            print(f"[ERROR] Tenant not found for id: {args.tenant_id}")
            return 2

    if tenant:
        if not tenant.database_name:
            print(f"[ERROR] Tenant has no database assigned")
            return 2
        db_name = tenant.database_name
        schema_name = tenant.schema_name if getattr(tenant, "isolation_type", None) == "SCHEMA" else None
        print(f"\nMigrating: {tenant.subdomain} ({db_name}.{schema_name or 'public'})")
        r = await migrate_one_tenant(
            database_name=db_name,
            schema_name=schema_name,
            admin_email=tenant.admin_email,
            admin_name=tenant.admin_name,
            password_hash=tenant.password,
            tenant_id=str(tenant.id),
            dry_run=args.dry_run,
        )
        elapsed = time.time() - start
        print(f"\nDone ({elapsed:.1f}s)")
        return 0 if r["success"] else 1

    # --database mode (no landlord lookup)
    if not args.database:
        print("[ERROR] Provide --database")
        return 2
    print(f"\nMigrating: {args.database}.{args.schema or 'public'}")
    r = await migrate_one_tenant(
        database_name=args.database,
        schema_name=args.schema,
        dry_run=args.dry_run,
    )
    elapsed = time.time() - start
    print(f"\nDone ({elapsed:.1f}s)")
    return 0 if r["success"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
