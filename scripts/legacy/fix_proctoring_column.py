#!/usr/bin/env python3
"""
Fix proctoring_enabled column to be non-nullable with default value for all tenants.

This ensures the column has the correct constraints as specified in the migration.

Usage:
    python fix_proctoring_column.py
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from sqlalchemy import select
from app.config import settings


async def fix_proctoring_column_for_tenant(database_name: str, schema_name: str) -> tuple[bool, str]:
    """
    Fix proctoring_enabled column constraints in a specific tenant schema.

    Returns:
        tuple[bool, str]: (success, message)
    """
    engine = None
    try:
        db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(db_url, echo=False)

        async with engine.begin() as conn:
            # Set the search path to the tenant schema
            await conn.execute(text(f"SET search_path TO {schema_name}"))

            # Check column properties
            check_query = text("""
                SELECT column_name, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = :schema
                AND table_name = 'assessments'
                AND column_name = 'proctoring_enabled'
            """)

            result = await conn.execute(check_query, {"schema": schema_name})
            row = result.fetchone()

            if not row:
                return False, "Column does not exist"

            is_nullable = row[1]
            has_default = row[2] is not None

            if is_nullable == "NO" and has_default:
                return True, "Already configured correctly"

            # Set default value for any NULL rows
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

            return True, "Fixed: added NOT NULL and DEFAULT constraints"

    except Exception as e:
        return False, str(e)[:200]
    finally:
        if engine:
            await engine.dispose()


async def main():
    """Fix proctoring_enabled column for all active tenants."""
    print("=" * 80)
    print("TalentFlow - Fix proctoring_enabled Column Constraints")
    print("=" * 80)
    print()

    results = {
        "total": 0,
        "success": 0,
        "already_correct": 0,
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

                success, message = await fix_proctoring_column_for_tenant(
                    database_name,
                    schema_name
                )

                if success:
                    if "Already configured" in message:
                        results["already_correct"] += 1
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
    print(f"✓ Fixed: {results['success']}")
    print(f"✓ Already correct: {results['already_correct']}")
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
