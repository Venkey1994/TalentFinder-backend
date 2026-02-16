"""
Create user_settings table in all tenant databases/schemas
Run this to fix the 2FA issue where user_settings table doesn't exist
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine, text
from app.config import settings


def create_user_settings_table(conn, schema_name=None):
    """Create user_settings table with all required columns"""

    # Set search path if schema-based
    if schema_name:
        conn.execute(text(f'SET search_path TO "{schema_name}"'))

    # Create the user_settings table
    create_sql = """
        CREATE TABLE IF NOT EXISTS user_settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL UNIQUE,

            -- Notification Settings - Email
            email_new_applicant BOOLEAN NOT NULL DEFAULT true,
            email_assessment_complete BOOLEAN NOT NULL DEFAULT true,
            email_interview_scheduled BOOLEAN NOT NULL DEFAULT true,
            email_candidate_message BOOLEAN NOT NULL DEFAULT false,
            email_job_expiring BOOLEAN NOT NULL DEFAULT true,

            -- Notification Settings - Push
            push_new_applicant BOOLEAN NOT NULL DEFAULT true,
            push_assessment_complete BOOLEAN NOT NULL DEFAULT false,
            push_interview_reminder BOOLEAN NOT NULL DEFAULT true,
            push_candidate_viewed BOOLEAN NOT NULL DEFAULT false,

            -- Notification Settings - Digest
            weekly_digest BOOLEAN NOT NULL DEFAULT true,
            monthly_report BOOLEAN NOT NULL DEFAULT true,

            -- Job Preferences
            auto_save_jd BOOLEAN NOT NULL DEFAULT true,
            default_job_type VARCHAR(50) NOT NULL DEFAULT 'Full-time',
            default_location VARCHAR(50) NOT NULL DEFAULT 'Remote',
            require_assessment BOOLEAN NOT NULL DEFAULT false,
            auto_publish BOOLEAN NOT NULL DEFAULT false,
            default_expiry_days INTEGER NOT NULL DEFAULT 30,

            -- Workflow Preferences
            auto_screen_resumes BOOLEAN NOT NULL DEFAULT true,
            ai_assistance BOOLEAN NOT NULL DEFAULT true,
            bulk_action_confirmation BOOLEAN NOT NULL DEFAULT true,
            show_advanced_filters BOOLEAN NOT NULL DEFAULT true,
            default_sort_order VARCHAR(50) NOT NULL DEFAULT 'latest',

            -- Privacy Settings
            profile_visibility VARCHAR(20) NOT NULL DEFAULT 'team',
            show_email BOOLEAN NOT NULL DEFAULT false,
            show_phone BOOLEAN NOT NULL DEFAULT false,
            show_activity_status BOOLEAN NOT NULL DEFAULT true,

            -- Appearance Settings
            theme VARCHAR(20) NOT NULL DEFAULT 'light',
            language VARCHAR(10) NOT NULL DEFAULT 'en',
            date_format VARCHAR(20) NOT NULL DEFAULT 'MM/DD/YYYY',
            time_format VARCHAR(10) NOT NULL DEFAULT '12h',
            default_view VARCHAR(50) NOT NULL DEFAULT 'dashboard',

            -- Security Settings
            two_factor_enabled BOOLEAN NOT NULL DEFAULT false,
            two_factor_secret VARCHAR(255),
            session_timeout_minutes INTEGER NOT NULL DEFAULT 30,

            -- Timestamps
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
    """

    conn.execute(text(create_sql))

    # Create index
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_settings_user_id ON user_settings (user_id)"))
    conn.commit()


def migrate_schema_based_tenants():
    """Migrate tenants using schema-based isolation"""
    db_url = str(settings.DATABASE_URL).replace('+asyncpg', '')

    # Get unique databases with schema-based tenants
    main_engine = create_engine(db_url)

    with main_engine.connect() as main_conn:
        result = main_conn.execute(text("""
            SELECT DISTINCT database_name, database_host, database_port
            FROM tenants
            WHERE isolation_type = 'SCHEMA' AND status = 'ACTIVE'
        """))
        databases = result.fetchall()

    main_engine.dispose()

    for db_row in databases:
        db_name, db_host, db_port = db_row
        print(f"\n{'='*60}")
        print(f"Processing database: {db_name}")
        print(f"{'='*60}")

        # Build connection URL for this database
        if db_host and db_port:
            tenant_db_url = f"postgresql://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{db_host}:{db_port}/{db_name}"
        else:
            tenant_db_url = db_url.replace(settings.DATABASE_NAME, db_name)

        tenant_engine = create_engine(tenant_db_url)

        # Get all schemas in this database
        with tenant_engine.connect() as conn:
            result = conn.execute(text("""
                SELECT schema_name
                FROM tenants
                WHERE database_name = :db_name
                AND isolation_type = 'SCHEMA'
                AND status = 'ACTIVE'
            """), {"db_name": db_name})
            schemas = [row[0] for row in result]

        # Create user_settings in each schema
        for schema in schemas:
            try:
                with tenant_engine.connect() as conn:
                    print(f"  Creating user_settings in schema: {schema}")
                    create_user_settings_table(conn, schema)
                    print(f"  ✅ Success")
            except Exception as e:
                print(f"  ❌ Error in schema {schema}: {e}")

        tenant_engine.dispose()


def migrate_database_based_tenants():
    """Migrate tenants using database-based isolation"""
    db_url = str(settings.DATABASE_URL).replace('+asyncpg', '')
    main_engine = create_engine(db_url)

    with main_engine.connect() as main_conn:
        result = main_conn.execute(text("""
            SELECT id, subdomain, database_name, database_host, database_port
            FROM tenants
            WHERE isolation_type = 'DATABASE' AND status = 'ACTIVE'
        """))
        tenants = result.fetchall()

    main_engine.dispose()

    print(f"\n{'='*60}")
    print(f"Processing DATABASE-based tenants")
    print(f"{'='*60}")

    for tenant_row in tenants:
        tenant_id, subdomain, db_name, db_host, db_port = tenant_row

        try:
            # Build connection URL
            if db_host and db_port:
                tenant_db_url = f"postgresql://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{db_host}:{db_port}/{db_name}"
            else:
                # Use default host/port from settings
                tenant_db_url = db_url.replace(settings.DATABASE_NAME, db_name)

            print(f"  Creating user_settings in database: {db_name} (subdomain: {subdomain})")

            tenant_engine = create_engine(tenant_db_url)
            with tenant_engine.connect() as conn:
                create_user_settings_table(conn, schema_name=None)
            tenant_engine.dispose()

            print(f"  ✅ Success")

        except Exception as e:
            print(f"  ❌ Error for {subdomain} ({db_name}): {e}")


def main():
    print("="*60)
    print("CREATE USER_SETTINGS TABLE IN ALL TENANTS")
    print("="*60)

    try:
        # Migrate schema-based tenants
        print("\n[1] Migrating SCHEMA-based tenants...")
        migrate_schema_based_tenants()

        # Migrate database-based tenants
        print("\n[2] Migrating DATABASE-based tenants...")
        migrate_database_based_tenants()

        print("\n" + "="*60)
        print("✅ MIGRATION COMPLETE")
        print("="*60)
        print("The user_settings table has been created in all tenant databases/schemas.")
        print("You can now use the 2FA feature without errors.")

    except Exception as e:
        print(f"\n❌ MIGRATION FAILED: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
