#!/usr/bin/env python3
"""
Add must_have_comments and nice_to_have_comments columns to job_descriptions table for all tenants.

This script directly adds the columns if they don't exist.

Usage:
    python add_jd_comments_columns.py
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


async def add_jd_comments_columns_to_tenant(database_name: str, schema_name: str) -> tuple[bool, str]:
    """
    Add must_have_comments and nice_to_have_comments columns to job_descriptions table.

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

            # Check if must_have_comments exists
            check_query = text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema
                AND table_name = 'job_descriptions'
                AND column_name IN ('must_have_comments', 'nice_to_have_comments')
            """)

            result = await conn.execute(check_query, {"schema": schema_name})
            existing_columns = {row[0] for row in result.fetchall()}

            columns_added = []

            # Add must_have_comments if missing
            if 'must_have_comments' not in existing_columns:
                await conn.execute(text("""
                    ALTER TABLE job_descriptions
                    ADD COLUMN must_have_comments JSONB DEFAULT '[]'::jsonb
                """))
                columns_added.append('must_have_comments')

            # Add nice_to_have_comments if missing
            if 'nice_to_have_comments' not in existing_columns:
                await conn.execute(text("""
                    ALTER TABLE job_descriptions
                    ADD COLUMN nice_to_have_comments JSONB DEFAULT '[]'::jsonb
                """))
                columns_added.append('nice_to_have_comments')

            if not columns_added:
                return True, "Columns already exist"

            return True, f"Added columns: {', '.join(columns_added)}"

    except Exception as e:
        return False, str(e)[:200]
    finally:
        if engine:
            await engine.dispose()


async def main():
    """Add JD comment columns to all active tenants."""
    print("=" * 80)
    print("TalentFlow - Add JD Comments Columns to All Tenants")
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

                success, message = await add_jd_comments_columns_to_tenant(
                    database_name,
                    schema_name
                )

                if success:
                    if "already exist" in message:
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
