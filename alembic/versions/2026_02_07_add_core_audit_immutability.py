"""Add immutability triggers to core audit tables

Revision ID: 2026_02_07_core_audit_immutability
Revises: [previous_revision]
Create Date: 2026-02-07 15:30:00.000000

Adds database-level immutability enforcement to:
- audit_logs
- unit_consumption_logs
- unit_adjustment_logs

These triggers prevent UPDATE and DELETE operations, logging all attempts
to audit_modification_attempts table.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '2026_02_07_core_audit_immutability'
down_revision = None  # Set to previous migration
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Add immutability triggers to core audit tables.

    Note: This assumes the log_and_prevent_audit_modification() function
    and audit_modification_attempts table already exist from the
    enforce_audit_immutability.sql migration.
    """

    # Trigger for audit_logs
    op.execute("""
        DROP TRIGGER IF EXISTS prevent_audit_log_modification ON audit_logs;
    """)

    op.execute("""
        CREATE TRIGGER prevent_audit_log_modification
            BEFORE UPDATE OR DELETE ON audit_logs
            FOR EACH ROW
            EXECUTE FUNCTION log_and_prevent_audit_modification();
    """)

    op.execute("""
        COMMENT ON TRIGGER prevent_audit_log_modification ON audit_logs IS
            'Prevents modification of audit_logs records. All audit records are immutable for compliance.';
    """)

    # Trigger for unit_consumption_logs
    op.execute("""
        DROP TRIGGER IF EXISTS prevent_unit_consumption_modification ON unit_consumption_logs;
    """)

    op.execute("""
        CREATE TRIGGER prevent_unit_consumption_modification
            BEFORE UPDATE OR DELETE ON unit_consumption_logs
            FOR EACH ROW
            EXECUTE FUNCTION log_and_prevent_audit_modification();
    """)

    op.execute("""
        COMMENT ON TRIGGER prevent_unit_consumption_modification ON unit_consumption_logs IS
            'Prevents modification of unit consumption records. Critical for billing accuracy and audit compliance.';
    """)

    # Trigger for unit_adjustment_logs
    op.execute("""
        DROP TRIGGER IF EXISTS prevent_unit_adjustment_modification ON unit_adjustment_logs;
    """)

    op.execute("""
        CREATE TRIGGER prevent_unit_adjustment_modification
            BEFORE UPDATE OR DELETE ON unit_adjustment_logs
            FOR EACH ROW
            EXECUTE FUNCTION log_and_prevent_audit_modification();
    """)

    op.execute("""
        COMMENT ON TRIGGER prevent_unit_adjustment_modification ON unit_adjustment_logs IS
            'Prevents modification of unit adjustment records. Ensures admin actions are permanently logged.';
    """)

    print("[MIGRATION] ✅ Core audit tables now have immutability triggers")
    print("[MIGRATION] Protected tables: audit_logs, unit_consumption_logs, unit_adjustment_logs")


def downgrade() -> None:
    """
    Remove immutability triggers (Emergency only - not recommended).

    This should only be used if you need to perform a critical data migration.
    After migration, re-run upgrade() to restore protection.
    """

    op.execute("""
        DROP TRIGGER IF EXISTS prevent_audit_log_modification ON audit_logs;
    """)

    op.execute("""
        DROP TRIGGER IF EXISTS prevent_unit_consumption_modification ON unit_consumption_logs;
    """)

    op.execute("""
        DROP TRIGGER IF EXISTS prevent_unit_adjustment_modification ON unit_adjustment_logs;
    """)

    print("[MIGRATION] ⚠️  WARNING: Immutability triggers removed from core audit tables")
    print("[MIGRATION] ⚠️  These tables are now vulnerable to modification")
    print("[MIGRATION] ⚠️  Re-run upgrade() immediately after data migration")
