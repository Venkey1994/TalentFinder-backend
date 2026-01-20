#!/usr/bin/env python3
"""
Test script to manually run RBAC seeding for debugging.
Run this from the project root with your tenant details.
"""
import asyncio
import sys
from app.routers.migrations import seed_rbac_data

async def test_seeding(database_name: str, schema_name: str = None):
    print(f"\n{'='*60}")
    print(f"Testing RBAC Seeding")
    print(f"Database: {database_name}")
    print(f"Schema: {schema_name or 'public'}")
    print(f"{'='*60}\n")

    try:
        results = await seed_rbac_data(database_name, schema_name)

        print(f"\n{'='*60}")
        print(f"Results: {len(results)} components")
        print(f"{'='*60}\n")

        for idx, result in enumerate(results, 1):
            print(f"[{idx}] {result.name}")
            print(f"    Status: {result.status}")
            print(f"    Message: {result.message}")
            if result.status == "error":
                print(f"    ⚠️  ERROR DETECTED!")
            print()

        errors = [r for r in results if r.status == "error"]
        if errors:
            print(f"\n❌ SEEDING FAILED WITH {len(errors)} ERRORS")
            return False
        else:
            print(f"\n✅ SEEDING COMPLETED SUCCESSFULLY")
            return True

    except Exception as e:
        print(f"\n❌ EXCEPTION OCCURRED: {e}")
        import traceback
        traceback.print_exc()
        return False

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python test_rbac_seeding.py <database_name> [schema_name]")
        print("Example: python test_rbac_seeding.py tenant_testcorp testcorp")
        sys.exit(1)

    db_name = sys.argv[1]
    schema = sys.argv[2] if len(sys.argv) > 2 else None

    success = asyncio.run(test_seeding(db_name, schema))
    sys.exit(0 if success else 1)
