"""
Run RBAC04 Migration for All Databases - Simple Version

This script adds the standard_user role to all active databases using direct SQL.
"""
import psycopg2
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

DB_HOST = os.getenv('DATABASE_HOST', 'localhost')
DB_PORT = os.getenv('DATABASE_PORT', '5432')
DB_USER = os.getenv('DATABASE_USER', 'postgres')
DB_PASSWORD = os.getenv('DATABASE_PASSWORD', '')
DB_NAME_LANDLORD = os.getenv('DATABASE_NAME', 'talentflow_landlord')
DB_NAME_SHARED = os.getenv('SHARED_DATABASE_NAME', 'talentflow_shared')


def run_migration_for_schema(conn, schema_name, database_label):
    """Run migration for a specific schema"""
    print(f"\n{'='*80}")
    print(f"[RBAC04] Processing: {database_label} (schema: {schema_name})")
    print(f"{'='*80}")

    cursor = conn.cursor()

    # Set search path
    if schema_name != "public":
        cursor.execute(f"SET search_path TO {schema_name}, public")

    # Check if roles table exists
    cursor.execute("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = %s AND table_name = 'roles'
        )
    """, (schema_name,))

    table_exists = cursor.fetchone()[0]
    if not table_exists:
        print(f"  [SKIP] roles table does not exist")
        return False

    # Step 1: Check if standard_user already exists
    cursor.execute("SELECT code FROM roles WHERE code = 'standard_user'")
    exists = cursor.fetchone()

    if exists:
        print(f"  [EXISTS] standard_user role already exists, updating settings...")
    else:
        print(f"  [CREATE] Adding standard_user role...")

    # Step 2: Insert or update standard_user role
    cursor.execute("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        VALUES ('standard_user', 'Standard User',
                'Base role with zero implicit permissions - all features must be explicitly granted',
                TRUE, TRUE, 20)
        ON CONFLICT (code) DO UPDATE SET
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority,
            description = EXCLUDED.description
    """)
    print(f"  ✓ standard_user role added/updated (is_default=TRUE, priority=20)")

    # Step 3: Update recruiter to NOT be default
    cursor.execute("""
        UPDATE roles
        SET is_default = FALSE
        WHERE code = 'recruiter'
    """)
    updated_count = cursor.rowcount
    if updated_count > 0:
        print(f"  ✓ recruiter role updated (is_default=FALSE)")

    # Step 4: Verify standard_user has zero permissions
    cursor.execute("""
        SELECT COUNT(*) FROM role_permissions rp
        JOIN roles r ON rp.role_id = r.id
        WHERE r.code = 'standard_user'
    """)
    permission_count = cursor.fetchone()[0]

    if permission_count > 0:
        print(f"  ⚠️ Warning: standard_user has {permission_count} permissions (should be 0)")
        cursor.execute("""
            DELETE FROM role_permissions
            WHERE role_id = (SELECT id FROM roles WHERE code = 'standard_user')
        """)
        print(f"  ✓ Removed {permission_count} permissions from standard_user")
    else:
        print(f"  ✓ Verified standard_user has 0 permissions (by design)")

    # Step 5: Show current roles
    cursor.execute("""
        SELECT code, name, is_default, priority
        FROM roles
        ORDER BY priority
    """)

    print(f"\n  Current Roles:")
    print(f"  {'-'*70}")
    for row in cursor.fetchall():
        default_marker = " ← DEFAULT" if row[2] else ""
        print(f"    {row[0]:20} | {row[1]:20} | Priority: {row[3]:3}{default_marker}")
    print(f"  {'-'*70}")

    conn.commit()
    return True


def main():
    """Run migration for all databases"""
    print("\n" + "="*80)
    print("RBAC04 MIGRATION: Adding Standard User Role to All Databases")
    print("="*80)

    success_count = 0
    skip_count = 0
    error_count = 0

    # Connect to landlord database
    try:
        conn_landlord = psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            database=DB_NAME_LANDLORD
        )

        # 1. Process landlord database (public schema)
        try:
            if run_migration_for_schema(conn_landlord, "public", "Landlord (public)"):
                success_count += 1
            else:
                skip_count += 1
        except Exception as e:
            error_count += 1
            print(f"  ❌ ERROR: {e}")
            conn_landlord.rollback()

        # 2. Get all tenant schemas
        cursor = conn_landlord.cursor()
        cursor.execute("""
            SELECT id, name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
        """)
        tenants = cursor.fetchall()
        print(f"\n[RBAC04] Found {len(tenants)} active tenant(s)")

        # 3. Process each tenant schema
        for tenant_id, tenant_name, schema_name in tenants:
            try:
                if run_migration_for_schema(conn_landlord, schema_name, f"Tenant: {tenant_name}"):
                    success_count += 1
                else:
                    skip_count += 1
            except Exception as e:
                error_count += 1
                print(f"  ❌ ERROR: {e}")
                conn_landlord.rollback()

        conn_landlord.close()

    except Exception as e:
        print(f"\n❌ Failed to connect to landlord database: {e}")
        return

    # 4. Process shared database
    try:
        conn_shared = psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            database=DB_NAME_SHARED
        )

        try:
            if run_migration_for_schema(conn_shared, "public", "Shared Database"):
                success_count += 1
            else:
                skip_count += 1
        except Exception as e:
            error_count += 1
            print(f"  ❌ ERROR: {e}")
            conn_shared.rollback()

        conn_shared.close()

    except Exception as e:
        print(f"\n⚠️ Shared database not available or error: {e}")

    # Summary
    print("\n" + "="*80)
    print("RBAC04 MIGRATION SUMMARY")
    print("="*80)
    total = success_count + skip_count + error_count
    print(f"  Total schemas processed: {total}")
    print(f"  ✅ Successful: {success_count}")
    print(f"  ⏭️  Skipped: {skip_count}")
    print(f"  ❌ Errors: {error_count}")
    print("="*80)

    if error_count == 0:
        print("\n✅ RBAC04 Migration completed successfully!")
        print("   New users will now default to 'standard_user' with zero permissions.")
        print("   Tenant admins must explicitly grant permissions to users.")
    else:
        print(f"\n⚠️ Migration completed with {error_count} error(s). Please review above.")

    print("\n")


if __name__ == "__main__":
    main()
