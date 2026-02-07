"""Add immutability triggers to core audit tables

Revision ID: core_audit_imm_feb26
Revises: [previous_revision]
Create Date: 2026-02-07 15:30:00.000000

Adds database-level immutability enforcement to:
- audit_logs
- unit_consumption_logs
- unit_adjustment_logs

Creates the log_and_prevent_audit_modification() function and
audit_modification_attempts table, then applies triggers.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'core_audit_imm_feb26'
down_revision = None  # Separate branch, merged via cf479b68b0be
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Add immutability triggers to core audit tables.

    Creates the required function and logging table first,
    then applies triggers to audit tables that exist.
    """
    conn = op.get_bind()

    # 1. Create audit_modification_attempts table (for logging tamper attempts)
    op.execute("""
        CREATE TABLE IF NOT EXISTS audit_modification_attempts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            table_name VARCHAR(100) NOT NULL,
            operation VARCHAR(20) NOT NULL,
            record_id UUID,
            attempted_by VARCHAR(255),
            attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
            client_ip VARCHAR(50),
            details JSONB DEFAULT '{}'
        );
    """)

    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_audit_mod_attempts_table
        ON audit_modification_attempts(table_name, attempted_at);
    """)

    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_audit_mod_attempts_date
        ON audit_modification_attempts(attempted_at);
    """)

    print("[MIGRATION] Created audit_modification_attempts table")

    # 2. Create the immutability enforcement function
    op.execute("""
        CREATE OR REPLACE FUNCTION log_and_prevent_audit_modification()
        RETURNS TRIGGER AS $$
        DECLARE
            record_uuid UUID;
            attempt_details JSONB;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                record_uuid := OLD.id;
                attempt_details := jsonb_build_object(
                    'operation', 'UPDATE',
                    'old_data_sample', to_jsonb(OLD)::text,
                    'new_data_sample', to_jsonb(NEW)::text
                );
            ELSIF TG_OP = 'DELETE' THEN
                record_uuid := OLD.id;
                attempt_details := jsonb_build_object(
                    'operation', 'DELETE',
                    'deleted_data_sample', to_jsonb(OLD)::text
                );
            END IF;

            INSERT INTO audit_modification_attempts (table_name, operation, record_id, attempted_at, details)
            VALUES (TG_TABLE_NAME, TG_OP, record_uuid, CURRENT_TIMESTAMP, attempt_details);

            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: UPDATE operations are not permitted on immutable audit table %. Record ID: %. This attempt has been logged.', TG_TABLE_NAME, record_uuid;
            ELSIF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: DELETE operations are not permitted on immutable audit table %. Record ID: %. This attempt has been logged.', TG_TABLE_NAME, record_uuid;
            END IF;

            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
    """)

    print("[MIGRATION] Created log_and_prevent_audit_modification() function")

    # 3. Apply triggers to each audit table (only if table exists)
    tables_and_triggers = [
        ('audit_logs', 'prevent_audit_log_modification'),
        ('unit_consumption_logs', 'prevent_unit_consumption_modification'),
        ('unit_adjustment_logs', 'prevent_unit_adjustment_modification'),
    ]

    for table_name, trigger_name in tables_and_triggers:
        # Check if table exists
        result = conn.execute(sa.text(
            "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = :tbl)"
        ), {"tbl": table_name})
        table_exists = result.scalar()

        if table_exists:
            op.execute(f"""
                DROP TRIGGER IF EXISTS {trigger_name} ON {table_name};
            """)

            op.execute(f"""
                CREATE TRIGGER {trigger_name}
                    BEFORE UPDATE OR DELETE ON {table_name}
                    FOR EACH ROW
                    EXECUTE FUNCTION log_and_prevent_audit_modification();
            """)

            op.execute(f"""
                COMMENT ON TRIGGER {trigger_name} ON {table_name} IS
                    'Prevents modification of {table_name} records. Immutable for compliance.';
            """)

            print(f"[MIGRATION] Applied immutability trigger to {table_name}")
        else:
            print(f"[MIGRATION] Skipped {table_name} (table does not exist yet)")

    print("[MIGRATION] Core audit tables now have immutability triggers")


def downgrade() -> None:
    """
    Remove immutability triggers (Emergency only - not recommended).

    This should only be used if you need to perform a critical data migration.
    After migration, re-run upgrade() to restore protection.
    """
    conn = op.get_bind()

    tables_and_triggers = [
        ('audit_logs', 'prevent_audit_log_modification'),
        ('unit_consumption_logs', 'prevent_unit_consumption_modification'),
        ('unit_adjustment_logs', 'prevent_unit_adjustment_modification'),
    ]

    for table_name, trigger_name in tables_and_triggers:
        result = conn.execute(sa.text(
            "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = :tbl)"
        ), {"tbl": table_name})
        if result.scalar():
            op.execute(f"DROP TRIGGER IF EXISTS {trigger_name} ON {table_name};")

    op.execute("DROP FUNCTION IF EXISTS log_and_prevent_audit_modification() CASCADE;")
    op.execute("DROP TABLE IF EXISTS audit_modification_attempts;")

    print("[MIGRATION] WARNING: Immutability triggers removed from core audit tables")
    print("[MIGRATION] Re-run upgrade() immediately after data migration")
