"""
Backfill script that handles both schema-based and database-based multi-tenancy.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine, text, select
from app.config import settings


def get_base_url():
    """Get base database URL without database name"""
    url = settings.DATABASE_URL.replace('postgresql+asyncpg://', 'postgresql://')
    # Extract everything before the last /
    parts = url.rsplit('/', 1)
    return parts[0]


def backfill_in_schema(conn, schema_name, tenant_name):
    """Backfill for a specific schema"""
    print(f"\n  Processing schema: {schema_name} ({tenant_name})")

    # Set search path to the tenant schema
    conn.execute(text(f'SET search_path TO "{schema_name}"'))
    conn.commit()

    # Check if tables exist
    result = conn.execute(text("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = :schema
        AND table_name IN ('assessments', 'job_descriptions')
    """), {'schema': schema_name})
    tables = [row[0] for row in result.fetchall()]

    if 'job_descriptions' not in tables and 'assessments' not in tables:
        print(f"    ⚠️  No relevant tables found")
        return 0, 0

    jd_updated = 0
    assessment_updated = 0

    # Backfill job_descriptions
    if 'job_descriptions' in tables:
        # Get column names
        result = conn.execute(text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = :schema AND table_name = 'job_descriptions'
        """), {'schema': schema_name})
        columns = [row[0] for row in result.fetchall()]

        # Check if job_id column exists
        has_job_id = 'job_id' in columns

        if has_job_id:
            # Get all JDs ordered by creation date
            result = conn.execute(text("""
                SELECT id, job_id FROM job_descriptions
                ORDER BY created_at ASC
            """))
            jds = result.fetchall()

            sequence = 1
            for jd_id, current_job_id in jds:
                if not current_job_id or current_job_id == '':
                    new_job_id = f"JD-{str(sequence).zfill(3)}"
                    conn.execute(text("""
                        UPDATE job_descriptions SET job_id = :job_id WHERE id = :id
                    """), {'job_id': new_job_id, 'id': jd_id})
                    jd_updated += 1
                sequence += 1

    # Backfill assessments
    if 'assessments' in tables:
        # Get column names
        result = conn.execute(text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = :schema AND table_name = 'assessments'
        """), {'schema': schema_name})
        columns = [row[0] for row in result.fetchall()]

        # Check if sequence_number column exists
        has_sequence_number = 'sequence_number' in columns

        if has_sequence_number:
            # Get all assessments ordered by creation date
            result = conn.execute(text("""
                SELECT id, sequence_number FROM assessments
                ORDER BY created_at ASC
            """))
            assessments = result.fetchall()

            sequence = 1
            for assessment_id, current_seq in assessments:
                if current_seq is None:
                    conn.execute(text("""
                        UPDATE assessments SET sequence_number = :seq WHERE id = :id
                    """), {'seq': sequence, 'id': assessment_id})
                    assessment_updated += 1
                sequence += 1

    conn.commit()

    if jd_updated > 0 or assessment_updated > 0:
        print(f"    ✅ Updated {jd_updated} JDs, {assessment_updated} assessments")
    else:
        print(f"    ℹ️  No updates needed")

    return jd_updated, assessment_updated


def main():
    base_url = get_base_url()

    # Connect to main database to get tenant info
    main_db = settings.DATABASE_URL.replace('postgresql+asyncpg://', 'postgresql://')
    engine = create_engine(main_db)

    print("\n" + "=" * 70)
    print("Multi-Tenant Short ID Backfill Script")
    print("=" * 70)

    with engine.connect() as conn:
        # Get all tenants
        result = conn.execute(text("""
            SELECT id, name, database_name, isolation_type
            FROM tenants
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()

        print(f"\nFound {len(tenants)} tenants")

        total_jd = 0
        total_assessment = 0

        # Group tenants by database
        db_tenants = {}
        for tenant_id, tenant_name, db_name, isolation_type in tenants:
            if db_name not in db_tenants:
                db_tenants[db_name] = []
            db_tenants[db_name].append((tenant_id, tenant_name, isolation_type))

        # Process each database
        for db_name, tenant_list in db_tenants.items():
            print(f"\n{'=' * 70}")
            print(f"Database: {db_name}")
            print(f"{'=' * 70}")

            # Connect to the tenant database
            tenant_url = f"{base_url}/{db_name}"
            tenant_engine = create_engine(tenant_url)

            with tenant_engine.connect() as tenant_conn:
                for tenant_id, tenant_name, isolation_type in tenant_list:
                    if isolation_type == 'SCHEMA':
                        # Schema-based tenant - use tenant_<uuid> format
                        schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"
                        jd, asmt = backfill_in_schema(tenant_conn, schema_name, tenant_name)
                        total_jd += jd
                        total_assessment += asmt
                    elif isolation_type == 'DATABASE':
                        # Database-based tenant - use public schema
                        jd, asmt = backfill_in_schema(tenant_conn, 'public', tenant_name)
                        total_jd += jd
                        total_assessment += asmt

            tenant_engine.dispose()

    engine.dispose()

    print("\n" + "=" * 70)
    print("✅ BACKFILL COMPLETE!")
    print("=" * 70)
    print(f"\nTotal Summary:")
    print(f"  • Job Descriptions: {total_jd} updated")
    print(f"  • Assessments: {total_assessment} updated")
    print(f"\n🎉 All existing records now have proper short IDs!")
    print(f"\nYou can now restart the backend server.\n")


if __name__ == "__main__":
    print("\n⚠️  This will update short IDs across ALL tenant databases")
    response = input("Proceed? (yes/no): ")
    if response.lower() == 'yes':
        main()
    else:
        print("Cancelled.")
