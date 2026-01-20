"""
Script to add missing auditcategory enum value to PostgreSQL.
"""
import psycopg2
from app.config import settings

def add_enum_values():
    """Add missing enum value to the auditcategory PostgreSQL ENUM type."""

    conn = psycopg2.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        database=settings.DATABASE_NAME,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
    )

    conn.autocommit = True
    cursor = conn.cursor()

    # First, let's see what values already exist in auditcategory
    cursor.execute("""
        SELECT enumlabel FROM pg_enum
        WHERE enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')
        ORDER BY enumsortorder
    """)
    existing = cursor.fetchall()
    print(f"Existing auditcategory values: {[e[0] for e in existing]}")

    # Add 'security' if it doesn't exist
    value = 'security'
    try:
        cursor.execute("""
            SELECT 1 FROM pg_enum
            WHERE enumlabel = %s
            AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')
        """, (value,))

        exists = cursor.fetchone()

        if not exists:
            print(f"Adding enum value: {value}")
            cursor.execute(f"ALTER TYPE auditcategory ADD VALUE '{value}'")
            print(f"  Successfully added: {value}")
        else:
            print(f"Enum value already exists: {value}")

    except Exception as e:
        print(f"Error adding enum value {value}: {e}")

    cursor.close()
    conn.close()
    print("\nDone!")

if __name__ == "__main__":
    add_enum_values()
