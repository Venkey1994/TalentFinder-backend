"""
Test script to verify owner-specific role visibility
Run with: python test_owner_specific_roles.py
"""
import asyncio
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.config import settings
import uuid


async def test_owner_specific_roles():
    """Test that roles are properly filtered by owner"""

    print("\n" + "="*80)
    print("TESTING OWNER-SPECIFIC ROLES")
    print("="*80 + "\n")

    # Get first active tenant
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.status == 'ACTIVE').limit(1)
        )
        tenant = result.scalar_one_or_none()

        if not tenant:
            print("❌ No active tenant found!")
            return

        print(f"Testing with tenant: {tenant.name}")
        print(f"Database: {tenant.database_name}")
        print(f"Schema: {tenant.schema_name}\n")

    # Connect to tenant database
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
    engine = create_async_engine(tenant_url)

    async with engine.begin() as conn:
        # Set schema
        if tenant.schema_name:
            await conn.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))

        # TEST 1: Check seeded roles (should have created_by = NULL)
        print("TEST 1: Checking Seeded Roles")
        print("-" * 80)
        result = await conn.execute(text("""
            SELECT id, code, name, created_by, is_system
            FROM roles
            WHERE created_by IS NULL
            ORDER BY priority DESC
        """))
        seeded_roles = result.fetchall()

        print(f"Found {len(seeded_roles)} seeded roles (visible to ALL owners):")
        for role in seeded_roles:
            print(f"  ✓ {role.name} ({role.code}) - System: {role.is_system}")

        if len(seeded_roles) == 0:
            print("  ⚠️  WARNING: No seeded roles found! Run seed_rbac_data.py first")
        print()

        # TEST 2: Create test owners (get existing users or create dummy UUIDs)
        print("TEST 2: Getting Test Owners")
        print("-" * 80)
        result = await conn.execute(text("""
            SELECT id, full_name, email
            FROM users
            WHERE is_tenant_admin = FALSE
            LIMIT 2
        """))
        users = result.fetchall()

        if len(users) < 2:
            print("  ⚠️  Not enough users found. Using dummy UUIDs for testing")
            owner_a_id = uuid.uuid4()
            owner_b_id = uuid.uuid4()
            print(f"  Owner A (dummy): {owner_a_id}")
            print(f"  Owner B (dummy): {owner_b_id}")
        else:
            owner_a_id = users[0].id
            owner_b_id = users[1].id
            print(f"  Owner A: {users[0].full_name} ({users[0].email})")
            print(f"  Owner B: {users[1].full_name} ({users[1].email})")
        print()

        # TEST 3: Create custom role for Owner A
        print("TEST 3: Creating Custom Role for Owner A")
        print("-" * 80)

        # Check if role already exists
        result = await conn.execute(text("""
            SELECT id FROM roles WHERE code = 'test_sales_rep_a'
        """))
        existing = result.scalar_one_or_none()

        if existing:
            print("  ℹ️  Test role already exists, deleting first...")
            await conn.execute(text("DELETE FROM roles WHERE code = 'test_sales_rep_a'"))

        await conn.execute(text("""
            INSERT INTO roles (code, name, description, created_by, is_system, is_default, priority)
            VALUES ('test_sales_rep_a', 'Sales Rep (Owner A)', 'Custom role for Owner A', :owner_id, FALSE, FALSE, 30)
        """), {"owner_id": owner_a_id})
        print("  ✓ Created custom role 'test_sales_rep_a' for Owner A")
        print()

        # TEST 4: Create custom role for Owner B
        print("TEST 4: Creating Custom Role for Owner B")
        print("-" * 80)

        # Check if role already exists
        result = await conn.execute(text("""
            SELECT id FROM roles WHERE code = 'test_manager_b'
        """))
        existing = result.scalar_one_or_none()

        if existing:
            print("  ℹ️  Test role already exists, deleting first...")
            await conn.execute(text("DELETE FROM roles WHERE code = 'test_manager_b'"))

        await conn.execute(text("""
            INSERT INTO roles (code, name, description, created_by, is_system, is_default, priority)
            VALUES ('test_manager_b', 'Manager (Owner B)', 'Custom role for Owner B', :owner_id, FALSE, FALSE, 35)
        """), {"owner_id": owner_b_id})
        print("  ✓ Created custom role 'test_manager_b' for Owner B")
        print()

        # TEST 5: Verify Owner A's view (seeded + their custom roles)
        print("TEST 5: Owner A's View")
        print("-" * 80)
        result = await conn.execute(text("""
            SELECT id, code, name, created_by
            FROM roles
            WHERE created_by IS NULL OR created_by = :owner_id
            ORDER BY priority DESC, name
        """), {"owner_id": owner_a_id})
        owner_a_roles = result.fetchall()

        print(f"Owner A can see {len(owner_a_roles)} roles:")
        for role in owner_a_roles:
            role_type = "Seeded" if role.created_by is None else "Custom"
            print(f"  • {role.name} ({role.code}) - {role_type}")

        # Verify Owner A sees their custom role
        owner_a_codes = [r.code for r in owner_a_roles]
        if 'test_sales_rep_a' in owner_a_codes:
            print("  ✓ Owner A can see their custom role (test_sales_rep_a)")
        else:
            print("  ❌ ERROR: Owner A cannot see their custom role!")

        # Verify Owner A does NOT see Owner B's role
        if 'test_manager_b' not in owner_a_codes:
            print("  ✓ Owner A CANNOT see Owner B's custom role (test_manager_b) - CORRECT!")
        else:
            print("  ❌ ERROR: Owner A can see Owner B's role - WRONG!")
        print()

        # TEST 6: Verify Owner B's view (seeded + their custom roles)
        print("TEST 6: Owner B's View")
        print("-" * 80)
        result = await conn.execute(text("""
            SELECT id, code, name, created_by
            FROM roles
            WHERE created_by IS NULL OR created_by = :owner_id
            ORDER BY priority DESC, name
        """), {"owner_id": owner_b_id})
        owner_b_roles = result.fetchall()

        print(f"Owner B can see {len(owner_b_roles)} roles:")
        for role in owner_b_roles:
            role_type = "Seeded" if role.created_by is None else "Custom"
            print(f"  • {role.name} ({role.code}) - {role_type}")

        # Verify Owner B sees their custom role
        owner_b_codes = [r.code for r in owner_b_roles]
        if 'test_manager_b' in owner_b_codes:
            print("  ✓ Owner B can see their custom role (test_manager_b)")
        else:
            print("  ❌ ERROR: Owner B cannot see their custom role!")

        # Verify Owner B does NOT see Owner A's role
        if 'test_sales_rep_a' not in owner_b_codes:
            print("  ✓ Owner B CANNOT see Owner A's custom role (test_sales_rep_a) - CORRECT!")
        else:
            print("  ❌ ERROR: Owner B can see Owner A's role - WRONG!")
        print()

        # TEST 7: Summary
        print("TEST 7: Summary")
        print("-" * 80)
        result = await conn.execute(text("""
            SELECT
                COUNT(*) FILTER (WHERE created_by IS NULL) as seeded_count,
                COUNT(*) FILTER (WHERE created_by IS NOT NULL) as custom_count,
                COUNT(*) as total_count
            FROM roles
        """))
        counts = result.fetchone()

        print(f"  Total Roles: {counts.total_count}")
        print(f"  Seeded Roles (visible to all): {counts.seeded_count}")
        print(f"  Custom Roles (owner-specific): {counts.custom_count}")
        print()

        # Clean up test roles
        print("Cleaning up test roles...")
        await conn.execute(text("""
            DELETE FROM roles WHERE code IN ('test_sales_rep_a', 'test_manager_b')
        """))
        print("  ✓ Test roles deleted")

    await engine.dispose()

    print("\n" + "="*80)
    print("✅ TESTING COMPLETE!")
    print("="*80 + "\n")


if __name__ == "__main__":
    asyncio.run(test_owner_specific_roles())
