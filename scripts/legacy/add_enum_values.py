"""
Script to add missing AuditAction enum values to PostgreSQL.
This is a one-time fix for the PS04 tenant status enforcement audit logging.
"""
import psycopg2
from app.config import settings

def add_enum_values():
    """Add missing enum values to the auditaction PostgreSQL ENUM type."""

    # Connect using psycopg2 directly
    conn = psycopg2.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        database=settings.DATABASE_NAME,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
    )

    # Need autocommit for ALTER TYPE
    conn.autocommit = True

    cursor = conn.cursor()

    new_values = [
        'access_blocked_suspended',
        'access_blocked_expired',
        'access_blocked_inactive',
    ]

    for value in new_values:
        try:
            # Check if value already exists
            cursor.execute("""
                SELECT 1 FROM pg_enum
                WHERE enumlabel = %s
                AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
            """, (value,))

            exists = cursor.fetchone()

            if not exists:
                print(f"Adding enum value: {value}")
                cursor.execute(f"ALTER TYPE auditaction ADD VALUE '{value}'")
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
