#!/usr/bin/env python3
"""
Add missing columns to resumes table in all tenant databases.
Runs automatically on startup and can also be run manually.
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def add_missing_columns_to_tenant(tenant_id: str, subdomain: str, database_name: str, schema_name: str = None) -> bool:
    """Add missing columns to resumes table for a single tenant"""
    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, echo=False)

        async with engine.begin() as conn:
            if schema_name:
                await conn.execute(text(f'SET search_path TO {schema_name}, public'))

            # Check if resumes table exists
            result = await conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_schema = :schema
                    AND table_name = 'resumes'
                )
            """), {"schema": schema_name or 'public'})
            table_exists = result.scalar()

            if not table_exists:
                print(f"  ⚠️  Resumes table doesn't exist in {subdomain}, skipping")
                await engine.dispose()
                return True

            # List of columns to add (column_name, data_type, default_value)
            columns_to_add = [
                ('references', 'JSONB', "'{}'::jsonb"),  # JSONB array for references
            ]

            columns_added = []
            columns_existed = []

            for column_name, data_type, default_value in columns_to_add:
                # Check if column exists
                result = await conn.execute(text("""
                    SELECT EXISTS (
                        SELECT FROM information_schema.columns
                        WHERE table_schema = :schema
                        AND table_name = 'resumes'
                        AND column_name = :column_name
                    )
                """), {"schema": schema_name or 'public', "column_name": column_name})

                column_exists = result.scalar()

                if not column_exists:
                    # Add the column (quote column name in case it's a reserved keyword)
                    await conn.execute(text(f"""
                        ALTER TABLE resumes
                        ADD COLUMN "{column_name}" {data_type} DEFAULT {default_value}
                    """))
                    columns_added.append(column_name)
                else:
                    columns_existed.append(column_name)

            if columns_added:
                print(f"  ✅ Added columns to {subdomain}: {', '.join(columns_added)}")
            if columns_existed:
                print(f"  ✓  Already exists in {subdomain}: {', '.join(columns_existed)}")

        await engine.dispose()
        return True

    except Exception as e:
        print(f"  ❌ Error migrating {subdomain}: {e}")
        return False


async def migrate_all_tenants():
    """Add missing columns to all tenant databases"""
    print("\n" + "="*80)
    print("ADDING MISSING COLUMNS TO RESUMES TABLE IN ALL TENANTS")
    print("="*80 + "\n")

    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()

    print(f"Found {len(tenants)} active tenants\n")

    success_count = 0
    fail_count = 0

    for i, tenant in enumerate(tenants, 1):
        print(f"[{i}/{len(tenants)}] Processing: {tenant.subdomain}")
        print(f"     Database: {tenant.database_name}.{tenant.schema_name or 'public'}")

        success = await add_missing_columns_to_tenant(
            tenant.id,
            tenant.subdomain,
            tenant.database_name,
            tenant.schema_name
        )

        if success:
            success_count += 1
        else:
            fail_count += 1

        print()

    print("="*80)
    print("MIGRATION COMPLETE")
    print("="*80)
    print(f"✅ Success: {success_count}")
    print(f"❌ Failed: {fail_count}")
    print()


if __name__ == "__main__":
    asyncio.run(migrate_all_tenants())
