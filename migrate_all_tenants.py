#!/usr/bin/env python3
"""
Run Alembic migrations for all active tenants.

This script runs the proctoring_enabled migration (and any other pending migrations)
for all existing tenants in the system.

Usage:
    python migrate_all_tenants.py
"""
import asyncio
import sys
import os

# Add the project root to the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.alembic_runner import run_all_tenant_migrations


async def main():
    """Run migrations for all tenants."""
    print("=" * 80)
    print("TalentFlow - Migrate All Tenants")
    print("=" * 80)
    print()
    print("This will run all pending migrations for all active tenants.")
    print("Migration: add_proctoring_enabled to assessments table")
    print()

    # Run migrations
    results = await run_all_tenant_migrations()

    # Print results
    print()
    print("=" * 80)
    print("MIGRATION RESULTS")
    print("=" * 80)
    print(f"Total tenants: {results['total']}")
    print(f"✓ Successful: {results['success']}")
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
