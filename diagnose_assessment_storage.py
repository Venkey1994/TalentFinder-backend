"""
Diagnose where assessments are actually stored vs where PDF export is looking
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
import uuid

# The assessment ID that PDF export is trying to find
missing_assessment_id = "8e8a7d4c-25d2-4412-a319-360493dad4ea"
tenant_id = "5159ef6b-61b5-4aec-ab9d-eb1e0549b8de"


async def diagnose():
    """Check all possible locations where assessment might be stored"""

    # Check 1: Landlord database
    print("="*70)
    print("CHECK 1: Landlord Database (talentflow_landlord_stg)")
    print("="*70)
    landlord_url = settings.DATABASE_URL
    engine = create_async_engine(landlord_url, echo=False)

    async with engine.begin() as conn:
        try:
            result = await conn.execute(text("""
                SELECT id, tenant_id, title, created_at
                FROM assessments
                WHERE id = :assessment_id
            """), {"assessment_id": uuid.UUID(missing_assessment_id)})
            row = result.fetchone()
            if row:
                print(f"✓ FOUND in LANDLORD database!")
                print(f"  ID: {row.id}")
                print(f"  Tenant ID: {row.tenant_id}")
                print(f"  Title: {row.title}")
            else:
                print(f"✗ NOT in landlord database")
        except Exception as e:
            print(f"✗ Error checking landlord: {e}")

    await engine.dispose()

    # Check 2: Shared database public schema
    print("\n" + "="*70)
    print("CHECK 2: Shared Database - Public Schema")
    print("="*70)
    shared_url = settings.get_tenant_database_url(settings.SHARED_DATABASE_NAME)
    engine = create_async_engine(shared_url, echo=False)

    async with engine.begin() as conn:
        try:
            await conn.execute(text("SET search_path TO public"))
            result = await conn.execute(text("""
                SELECT id, tenant_id, title, created_at
                FROM assessments
                WHERE id = :assessment_id
            """), {"assessment_id": uuid.UUID(missing_assessment_id)})
            row = result.fetchone()
            if row:
                print(f"✓ FOUND in PUBLIC schema of shared database!")
                print(f"  ID: {row.id}")
                print(f"  Tenant ID: {row.tenant_id}")
                print(f"  Title: {row.title}")
            else:
                print(f"✗ NOT in public schema of shared database")
        except Exception as e:
            print(f"✗ Error checking public schema: {e}")

    # Check 3: All tenant schemas in shared database
    print("\n" + "="*70)
    print("CHECK 3: All Tenant Schemas in Shared Database")
    print("="*70)

    async with engine.begin() as conn:
        result = await conn.execute(text("""
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name LIKE 'tenant_%'
            ORDER BY schema_name
        """))
        schemas = [row[0] for row in result]

        print(f"Checking {len(schemas)} tenant schemas...")
        found_in_any = False

        for schema_name in schemas:
            try:
                await conn.execute(text(f"SET search_path TO {schema_name}"))
                result = await conn.execute(text("""
                    SELECT id, tenant_id, title, created_at
                    FROM assessments
                    WHERE id = :assessment_id
                """), {"assessment_id": uuid.UUID(missing_assessment_id)})

                row = result.fetchone()
                if row:
                    print(f"\n✓✓✓ FOUND in schema: {schema_name} ✓✓✓")
                    print(f"  ID: {row.id}")
                    print(f"  Tenant ID: {row.tenant_id}")
                    print(f"  Title: {row.title}")
                    print(f"  Created: {row.created_at}")
                    print(f"\n  Expected tenant: {tenant_id}")
                    print(f"  Actual tenant:   {row.tenant_id}")
                    print(f"  MATCH: {'YES' if str(row.tenant_id) == tenant_id else 'NO - DIFFERENT TENANT!'}")
                    found_in_any = True
                    break
            except Exception as e:
                continue

        if not found_in_any:
            print(f"\n✗ NOT FOUND in any tenant schema")

    # Check 4: Show WHERE the PDF service is looking
    print("\n" + "="*70)
    print("CHECK 4: Where PDF Export Service Is Looking")
    print("="*70)
    print(f"PDF export service is configured to look in:")
    print(f"  Database: {settings.SHARED_DATABASE_NAME}")
    print(f"  Expected schema for tenant {tenant_id}:")
    print(f"    tenant_{tenant_id.replace('-', '_')}")

    # Check if that schema exists and has assessments table
    async with engine.begin() as conn:
        schema_name = f"tenant_{tenant_id.replace('-', '_')}"
        result = await conn.execute(text("""
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.schemata
                WHERE schema_name = :schema_name
            )
        """), {"schema_name": schema_name})

        schema_exists = result.scalar()
        print(f"  Schema exists: {schema_exists}")

        if schema_exists:
            await conn.execute(text(f"SET search_path TO {schema_name}"))
            result = await conn.execute(text("""
                SELECT COUNT(*) as count
                FROM assessments
            """))
            count = result.scalar()
            print(f"  Total assessments in schema: {count}")

    await engine.dispose()

    print("\n" + "="*70)
    print("SUMMARY")
    print("="*70)
    print(f"Assessment {missing_assessment_id} search complete.")
    print("Check above to see where it was found (if anywhere).")


if __name__ == "__main__":
    asyncio.run(diagnose())
