#!/usr/bin/env python3
"""
Run Data Retention Compliance Migration for All Tenants

This script runs the data retention compliance migration that:
1. Removes CASCADE deletes from JD → Assessment
2. Removes CASCADE deletes from Assessment → Invitations → Attempts → Results
3. Preserves historical data when parent records are deleted

Usage:
    python3 run_data_retention_migration.py
"""
import asyncio
import sys
import os

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.alembic_runner import run_all_tenant_migrations, run_landlord_migrations


async def main():
    """Run migrations for landlord and all tenant schemas."""

    print("=" * 80)
    print("DATA RETENTION COMPLIANCE MIGRATION")
    print("=" * 80)
    print()
    print("This migration will:")
    print("  ✓ Make JD and Assessment independent (deleting JD preserves assessments)")
    print("  ✓ Preserve historical results (deleting assessment preserves attempts/results)")
    print("  ✓ Change CASCADE deletes to SET NULL for compliance")
    print()
    print("=" * 80)
    print()

    # Step 1: Run landlord migrations
    print("[STEP 1/2] Running migrations on landlord database...")
    print("-" * 80)
    try:
        run_landlord_migrations()
        print("✓ Landlord migrations complete")
    except Exception as e:
        print(f"✗ Landlord migration failed: {e}")
        print("Continuing with tenant migrations...")

    print()

    # Step 2: Run tenant migrations
    print("[STEP 2/2] Running migrations for all active tenants...")
    print("-" * 80)

    results = await run_all_tenant_migrations()

    print()
    print("=" * 80)
    print("MIGRATION RESULTS")
    print("=" * 80)
    print(f"Total tenants: {results['total']}")
    print(f"✓ Successful: {results['success']}")
    print(f"✗ Failed: {results['failed']}")

    if results['errors']:
        print()
        print("Errors:")
        for error in results['errors']:
            print(f"  - {error}")

    print()
    print("=" * 80)

    if results['failed'] > 0:
        print("⚠ Some migrations failed. Please check the errors above.")
        return 1
    else:
        print("✓ All migrations completed successfully!")
        return 0


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
