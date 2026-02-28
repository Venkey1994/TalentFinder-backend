"""
Auto-migration: add bounced_at column to assessment_invitations.

Runs automatically at startup for all active tenants.
Safe to run multiple times (IF NOT EXISTS guard).
"""
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from app.config import settings


async def add_bounced_at_to_tenant(database_name: str, schema_name: str | None, tenant_subdomain: str) -> bool:
    schema_prefix = f'"{schema_name}".' if schema_name else ""
    schema_for_query = schema_name or "public"

    try:
        url = (
            f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}"
            f"@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        )
        engine = create_async_engine(url, pool_size=2, max_overflow=2)

        async with engine.begin() as conn:
            # Skip if table doesn't exist yet
            result = await conn.execute(text(f"""
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = '{schema_for_query}'
                AND table_name = 'assessment_invitations'
            """))
            if not result.scalar():
                return True

            # Add bounced_at column if missing
            result = await conn.execute(text(f"""
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = '{schema_for_query}'
                AND table_name = 'assessment_invitations'
                AND column_name = 'bounced_at'
            """))
            if result.scalar():
                print(f"[MIGRATION] {tenant_subdomain}: bounced_at already exists ✓")
            else:
                await conn.execute(text(f"""
                    ALTER TABLE {schema_prefix}assessment_invitations
                    ADD COLUMN IF NOT EXISTS bounced_at TIMESTAMP
                """))
                print(f"[MIGRATION] {tenant_subdomain}: Added bounced_at column ✅")

            # Fix any lowercase 'bounced' values written by earlier buggy code
            fix_result = await conn.execute(text(f"""
                UPDATE {schema_prefix}assessment_invitations
                SET status = 'BOUNCED'
                WHERE status = 'bounced'
            """))
            if fix_result.rowcount > 0:
                print(f"[MIGRATION] {tenant_subdomain}: Fixed {fix_result.rowcount} lowercase 'bounced' → 'BOUNCED' ✅")

        await engine.dispose()
        return True

    except Exception as e:
        print(f"[MIGRATION] {tenant_subdomain}: Failed to add bounced_at — {e}")
        return False


async def migrate_all_tenants_bounced_at():
    """Called at startup — adds bounced_at to all active tenant schemas."""
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select

    print("[STARTUP] Adding bounced_at column to assessment_invitations for all tenants...")
    success = failed = 0

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Tenant).where(Tenant.status == "ACTIVE"))
            tenants = result.scalars().all()

        for tenant in tenants:
            try:
                db_name = tenant.database_name
                schema_name = tenant.schema_name if tenant.isolation_type == "SCHEMA" else None
                if db_name:
                    ok = await add_bounced_at_to_tenant(db_name, schema_name, tenant.subdomain)
                    if ok:
                        success += 1
                    else:
                        failed += 1
            except Exception as e:
                failed += 1
                print(f"[STARTUP] Error migrating {tenant.subdomain}: {e}")

        print(f"[STARTUP] bounced_at migration done — success: {success}, failed: {failed}")

    except Exception as e:
        print(f"[STARTUP] bounced_at migration error: {e}")
