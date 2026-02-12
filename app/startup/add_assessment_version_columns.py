"""
Auto-migration for assessment_version_history.coding_languages column.

This migration:
1. Checks if coding_languages column exists in assessment_version_history
2. Adds it if missing
3. Runs automatically for all tenants at application startup

This ensures backward compatibility when deploying code with new model fields.
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from typing import Optional

from app.config import settings


async def add_coding_languages_column_to_tenant(
    database_name: str,
    schema_name: Optional[str] = None,
    tenant_subdomain: str = "unknown"
) -> bool:
    """
    Add missing coding_languages column to assessment_version_history table.

    Args:
        database_name: The tenant's database name
        schema_name: The tenant's schema name (if using schema isolation)
        tenant_subdomain: Tenant subdomain for logging

    Returns:
        bool: True if successful, False otherwise
    """
    schema_prefix = f'"{schema_name}".' if schema_name else ""

    try:
        # Create engine for tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=2, max_overflow=2)

        async with engine.begin() as conn:
            # Check if table exists first
            table_check_query = f"""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = '{schema_name or "public"}'
            AND table_name = 'assessment_version_history';
            """

            result = await conn.execute(text(table_check_query))
            table_exists = result.scalar() is not None

            if not table_exists:
                print(f"[MIGRATION] {tenant_subdomain}: assessment_version_history table doesn't exist, skipping ⏭️")
                return True

            # Check if column exists
            check_query = f"""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = '{schema_name or "public"}'
            AND table_name = 'assessment_version_history'
            AND column_name = 'coding_languages';
            """

            result = await conn.execute(text(check_query))
            exists = result.scalar() is not None

            if exists:
                print(f"[MIGRATION] {tenant_subdomain}: coding_languages column already exists ✓")
                return True

            # Add the column
            alter_query = f"""
            ALTER TABLE {schema_prefix}assessment_version_history
            ADD COLUMN IF NOT EXISTS coding_languages JSONB;
            """

            await conn.execute(text(alter_query))
            print(f"[MIGRATION] {tenant_subdomain}: Added coding_languages column ✅")
            return True

        await engine.dispose()

    except Exception as e:
        print(f"[MIGRATION] {tenant_subdomain}: Failed to add coding_languages column - {e}")
        return False


async def migrate_all_tenants_assessment_columns():
    """
    Run coding_languages column migration for all active tenants.
    Called automatically at application startup.
    """
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select

    print("\n" + "=" * 80)
    print("[STARTUP] 🔄 ASSESSMENT VERSION HISTORY COLUMN MIGRATION")
    print("=" * 80)
    print("[STARTUP] Adding missing coding_languages column to all tenants...")

    success_count = 0
    failed_count = 0

    try:
        async with AsyncSessionLocal() as db:
            # Get all active tenants
            result = await db.execute(
                select(Tenant).where(Tenant.status == "ACTIVE")
            )
            tenants = result.scalars().all()

            print(f"[STARTUP] Found {len(tenants)} active tenants")

            for tenant in tenants:
                try:
                    db_name = tenant.database_name
                    schema_name = tenant.schema_name if tenant.isolation_type == "SCHEMA" else None

                    if db_name:
                        success = await add_coding_languages_column_to_tenant(
                            database_name=db_name,
                            schema_name=schema_name,
                            tenant_subdomain=tenant.subdomain
                        )

                        if success:
                            success_count += 1
                        else:
                            failed_count += 1

                except Exception as e:
                    failed_count += 1
                    print(f"[STARTUP] Error migrating {tenant.subdomain}: {e}")

            print("\n" + "=" * 80)
            print(f"[STARTUP] ✅ ASSESSMENT COLUMN MIGRATION COMPLETE")
            print(f"[STARTUP]    Success: {success_count}, Failed: {failed_count}")
            print("=" * 80 + "\n")

    except Exception as e:
        print(f"[STARTUP] ❌ Migration error: {e}")
        import traceback
        traceback.print_exc()
