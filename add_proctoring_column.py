#!/usr/bin/env python3
"""
Add proctoring_enabled column to assessments table for all tenants.

This script directly adds the column if it doesn't exist, bypassing the Alembic
migration system to avoid conflicts with historical migration states.

Usage:
    python add_proctoring_column.py
"""
import asyncio
import sys
import os

# Add the project root to the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from sqlalchemy import select
from app.config import settings


async def add_proctoring_column_to_tenant(database_name: str, schema_name: str) -> tuple[bool, str]:
    """
    Add proctoring_enabled column to assessments table in a specific tenant schema.

    Returns:
        tuple[bool, str]: (success, message)
    """
    engine = None
    try:
        # Build connection URL for the specific tenant database
        # Use the database host from settings
        db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"

        engine = create_async_engine(db_url, echo=False)

        async with engine.begin() as conn:
            # Set the search path to the tenant schema
            await conn.execute(text(f"SET search_path TO {schema_name}"))

            # Check if the column already exists
            check_query = text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema
                AND table_name = 'assessments'
                AND column_name = 'proctoring_enabled'
            """)

            result = await conn.execute(check_query, {"schema": schema_name})
            exists = result.fetchone() is not None

            if exists:
                return True, "Column already exists"

            # Add the column
            await conn.execute(text("""
                ALTER TABLE assessments
                ADD COLUMN proctoring_enabled BOOLEAN
            """))

            # Set default value for existing rows
            await conn.execute(text("""
                UPDATE assessments
                SET proctoring_enabled = true
                WHERE proctoring_enabled IS NULL
            """))

            # Make the column non-nullable with server default
            await conn.execute(text("""
                ALTER TABLE assessments
                ALTER COLUMN proctoring_enabled SET NOT NULL,
                ALTER COLUMN proctoring_enabled SET DEFAULT true
            """))

            return True, "Column added successfully"

    except Exception as e:
        return False, str(e)[:200]
    finally:
        if engine:
            await engine.dispose()


async def main():
    """Add proctoring_enabled column to all active tenants."""
    print("=" * 80)
    print("TalentFlow - Add proctoring_enabled Column to All Tenants")
    print("=" * 80)
    print()

    results = {
        "total": 0,
        "success": 0,
        "already_exists": 0,
        "failed": 0,
        "errors": []
    }

    try:
        async with AsyncSessionLocal() as db:
            # Get all active tenants with database configuration
            result = await db.execute(
                select(Tenant).where(
                    Tenant.status == "ACTIVE",
                    Tenant.database_name.isnot(None),
                    Tenant.schema_name.isnot(None)
                )
            )
            tenants = result.scalars().all()

            results["total"] = len(tenants)
            print(f"Found {len(tenants)} active tenants")
            print()

            for tenant in tenants:
                subdomain = tenant.subdomain
                database_name = tenant.database_name
                schema_name = tenant.schema_name

                print(f"[{subdomain}] Processing {database_name}.{schema_name}...", end=" ")

                success, message = await add_proctoring_column_to_tenant(
                    database_name,
                    schema_name
                )

                if success:
                    if message == "Column already exists":
                        results["already_exists"] += 1
                        print(f"✓ {message}")
                    else:
                        results["success"] += 1
                        print(f"✓ {message}")
                else:
                    results["failed"] += 1
                    results["errors"].append(f"{subdomain}: {message}")
                    print(f"✗ FAILED: {message}")

    except Exception as e:
        print(f"ERROR: {e}")
        results["errors"].append(str(e))

    # Print summary
    print()
    print("=" * 80)
    print("RESULTS")
    print("=" * 80)
    print(f"Total tenants: {results['total']}")
    print(f"✓ Successfully added: {results['success']}")
    print(f"✓ Already exists: {results['already_exists']}")
    print(f"✗ Failed: {results['failed']}")

    if results['errors']:
        print()
        print("ERRORS:")
        for error in results['errors']:
            print(f"  - {error}")

    print("=" * 80)

    # Exit with appropriate code
    sys.exit(0 if results['failed'] == 0 else 1)


if __name__ == "__main__":
    asyncio.run(main())
