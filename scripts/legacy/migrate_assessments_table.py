"""
Migration script to add missing columns to assessments table in all tenant schemas.
Run this once to fix existing tenant databases.
"""
import psycopg2
import os
from dotenv import load_dotenv

load_dotenv()

# Database connection settings from .env
DATABASE_HOST = os.getenv("DATABASE_HOST", "localhost")
DATABASE_PORT = os.getenv("DATABASE_PORT", "5432")
DATABASE_USER = os.getenv("DATABASE_USER", "talentflow")
DATABASE_PASSWORD = os.getenv("DATABASE_PASSWORD", "test1234")
CONTROL_DATABASE = os.getenv("DATABASE_NAME", "talentflow_landlord")


def get_all_tenant_schemas():
    """Get all tenant schemas from control database"""
    conn = psycopg2.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        dbname=CONTROL_DATABASE
    )
    cursor = conn.cursor()

    # Get all SCHEMA type tenants with their database names
    cursor.execute("""
        SELECT id, subdomain, database_name, schema_name
        FROM tenants
        WHERE isolation_type = 'SCHEMA' AND schema_name IS NOT NULL
    """)
    tenants = cursor.fetchall()

    cursor.close()
    conn.close()

    return tenants


def migrate_assessments_table(schema_name: str, cursor):
    """Add missing columns to assessments table"""

    # List of columns to add with their definitions
    columns_to_add = [
        ("tenant_id", "UUID"),
        ("jd_id", "UUID REFERENCES job_descriptions(id) ON DELETE CASCADE"),
        ("jd_version", "INTEGER DEFAULT 1"),
        ("created_by", "UUID REFERENCES users(id)"),
        ("jd_experience_level", "VARCHAR(50)"),
        ("jd_complexity", "VARCHAR(50)"),
        ("jd_primary_domain", "VARCHAR(100)"),
        ("jd_skill_depth", "JSONB DEFAULT '[]'"),
        ("jd_coding_required", "BOOLEAN DEFAULT FALSE"),
        ("jd_supported_languages", "JSONB DEFAULT '[]'"),
        ("hr_enabled", "BOOLEAN DEFAULT TRUE"),
        ("hr_percentage", "INTEGER DEFAULT 0"),
        ("hr_topics", "JSONB DEFAULT '[]'"),
        ("technical_enabled", "BOOLEAN DEFAULT TRUE"),
        ("technical_percentage", "INTEGER DEFAULT 0"),
        ("technical_topics", "JSONB DEFAULT '[]'"),
        ("coding_enabled", "BOOLEAN DEFAULT FALSE"),
        ("coding_percentage", "INTEGER DEFAULT 0"),
        ("coding_topics", "JSONB DEFAULT '[]'"),
        ("coding_languages", "JSONB DEFAULT '[]'"),
        ("proctoring_enabled", "BOOLEAN DEFAULT TRUE"),
        ("published_at", "TIMESTAMP"),
    ]

    # Set search path to the schema
    cursor.execute(f"SET search_path TO {schema_name}")

    # Check if assessments table exists
    cursor.execute("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_schema = %s AND table_name = 'assessments'
        )
    """, (schema_name,))

    if not cursor.fetchone()[0]:
        print(f"  [SKIP] assessments table does not exist in {schema_name}")
        return 0

    added_count = 0

    for col_name, col_def in columns_to_add:
        # Check if column exists
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.columns
                WHERE table_schema = %s
                AND table_name = 'assessments'
                AND column_name = %s
            )
        """, (schema_name, col_name))

        exists = cursor.fetchone()[0]

        if not exists:
            try:
                # Handle special cases for foreign key columns
                if "REFERENCES" in col_def:
                    # Check if referenced table exists
                    ref_table = col_def.split("REFERENCES ")[1].split("(")[0].strip()
                    cursor.execute("""
                        SELECT EXISTS (
                            SELECT FROM information_schema.tables
                            WHERE table_schema = %s AND table_name = %s
                        )
                    """, (schema_name, ref_table))

                    if not cursor.fetchone()[0]:
                        # Referenced table doesn't exist, add column without FK
                        simple_def = col_def.split(" REFERENCES")[0]
                        cursor.execute(f"ALTER TABLE assessments ADD COLUMN IF NOT EXISTS {col_name} {simple_def}")
                        print(f"  [ADD] {col_name} (without FK - {ref_table} not found)")
                    else:
                        cursor.execute(f"ALTER TABLE assessments ADD COLUMN IF NOT EXISTS {col_name} {col_def}")
                        print(f"  [ADD] {col_name}")
                else:
                    cursor.execute(f"ALTER TABLE assessments ADD COLUMN IF NOT EXISTS {col_name} {col_def}")
                    print(f"  [ADD] {col_name}")
                added_count += 1
            except Exception as e:
                print(f"  [ERROR] Failed to add {col_name}: {e}")

    return added_count


def migrate_assessment_attempts_table(schema_name: str, cursor):
    """Add missing columns to assessment_attempts table"""

    # List of columns to add with their definitions
    columns_to_add = [
        ("questions_generated_at", "TIMESTAMP"),
    ]

    # Set search path to the schema
    cursor.execute(f"SET search_path TO {schema_name}")

    # Check if assessment_attempts table exists
    cursor.execute("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_schema = %s AND table_name = 'assessment_attempts'
        )
    """, (schema_name,))

    if not cursor.fetchone()[0]:
        print(f"  [SKIP] assessment_attempts table does not exist in {schema_name}")
        return 0

    added_count = 0

    for col_name, col_def in columns_to_add:
        # Check if column exists
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.columns
                WHERE table_schema = %s
                AND table_name = 'assessment_attempts'
                AND column_name = %s
            )
        """, (schema_name, col_name))

        exists = cursor.fetchone()[0]

        if not exists:
            try:
                cursor.execute(f"ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS {col_name} {col_def}")
                print(f"  [ADD] assessment_attempts.{col_name}")
                added_count += 1
            except Exception as e:
                print(f"  [ERROR] Failed to add {col_name}: {e}")

    return added_count


def run_migration():
    """Run migration on all tenant schemas"""
    print("=" * 60)
    print("ASSESSMENTS TABLE MIGRATION")
    print("=" * 60)

    # Get all tenant schemas
    tenants = get_all_tenant_schemas()
    print(f"\nFound {len(tenants)} tenant schemas to migrate")

    if not tenants:
        print("No tenants found. Exiting.")
        return

    total_added = 0

    # Group tenants by database
    tenants_by_db = {}
    for tenant_id, subdomain, db_name, schema_name in tenants:
        if db_name not in tenants_by_db:
            tenants_by_db[db_name] = []
        tenants_by_db[db_name].append((tenant_id, subdomain, schema_name))

    # Process each database
    for db_name, db_tenants in tenants_by_db.items():
        print(f"\n--- Database: {db_name} ({len(db_tenants)} tenants) ---")

        try:
            conn = psycopg2.connect(
                host=DATABASE_HOST,
                port=DATABASE_PORT,
                user=DATABASE_USER,
                password=DATABASE_PASSWORD,
                dbname=db_name
            )
            conn.autocommit = True
            cursor = conn.cursor()

            for tenant_id, subdomain, schema_name in db_tenants:
                print(f"\n[{schema_name}] {subdomain}")

                try:
                    # Migrate assessments table
                    added = migrate_assessments_table(schema_name, cursor)
                    total_added += added
                    if added == 0:
                        print(f"  [OK] assessments: No columns needed")
                    else:
                        print(f"  [OK] assessments: Added {added} columns")

                    # Migrate assessment_attempts table
                    added2 = migrate_assessment_attempts_table(schema_name, cursor)
                    total_added += added2
                    if added2 == 0:
                        print(f"  [OK] assessment_attempts: No columns needed")
                    else:
                        print(f"  [OK] assessment_attempts: Added {added2} columns")
                except Exception as e:
                    print(f"  [ERROR] Migration failed: {e}")

            cursor.close()
            conn.close()

        except Exception as e:
            print(f"  [ERROR] Cannot connect to database {db_name}: {e}")

    print("\n" + "=" * 60)
    print(f"MIGRATION COMPLETE - Added {total_added} columns across all schemas")
    print("=" * 60)


if __name__ == "__main__":
    run_migration()
