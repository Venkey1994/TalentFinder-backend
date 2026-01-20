"""Fix audit_logs created_at column to use TIMESTAMP WITH TIME ZONE

Revision ID: fix_audit_logs_tz
Revises: 3c0e4b6afb0f
Create Date: 2026-01-20

This migration fixes the timezone-aware datetime issue where the frontend sends
timezone-aware datetimes but the database column was TIMESTAMP WITHOUT TIME ZONE.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'fix_audit_logs_tz'
down_revision = '3c0e4b6afb0f'  # Points to the merge_heads migration
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Check if audit_logs table exists before attempting to alter it
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if 'audit_logs' in inspector.get_table_names():
        # Alter the created_at column to use TIMESTAMP WITH TIME ZONE
        # This is safe because PostgreSQL will convert existing values
        op.execute("""
            ALTER TABLE audit_logs
            ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
            USING created_at AT TIME ZONE 'UTC'
        """)
        print("[MIGRATION] Updated audit_logs.created_at to TIMESTAMP WITH TIME ZONE")

    # Also fix the audit_modification_attempts table if it exists
    if 'audit_modification_attempts' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE audit_modification_attempts
            ALTER COLUMN attempted_at TYPE TIMESTAMP WITH TIME ZONE
            USING attempted_at AT TIME ZONE 'UTC'
        """)
        print("[MIGRATION] Updated audit_modification_attempts.attempted_at to TIMESTAMP WITH TIME ZONE")

    # Also fix the audit_corrections table if it exists
    if 'audit_corrections' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE audit_corrections
            ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
            USING created_at AT TIME ZONE 'UTC'
        """)
        # Also fix approved_at if it exists
        columns = [col['name'] for col in inspector.get_columns('audit_corrections')]
        if 'approved_at' in columns:
            op.execute("""
                ALTER TABLE audit_corrections
                ALTER COLUMN approved_at TYPE TIMESTAMP WITH TIME ZONE
                USING approved_at AT TIME ZONE 'UTC'
            """)
        print("[MIGRATION] Updated audit_corrections timestamps to TIMESTAMP WITH TIME ZONE")

    # Also fix the compliance_metadata table if it exists
    if 'compliance_metadata' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE compliance_metadata
            ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
            USING created_at AT TIME ZONE 'UTC'
        """)
        # Also fix retention_expires_at and last_exported_at if they exist
        columns = [col['name'] for col in inspector.get_columns('compliance_metadata')]
        if 'retention_expires_at' in columns:
            op.execute("""
                ALTER TABLE compliance_metadata
                ALTER COLUMN retention_expires_at TYPE TIMESTAMP WITH TIME ZONE
                USING retention_expires_at AT TIME ZONE 'UTC'
            """)
        if 'last_exported_at' in columns:
            op.execute("""
                ALTER TABLE compliance_metadata
                ALTER COLUMN last_exported_at TYPE TIMESTAMP WITH TIME ZONE
                USING last_exported_at AT TIME ZONE 'UTC'
            """)
        print("[MIGRATION] Updated compliance_metadata timestamps to TIMESTAMP WITH TIME ZONE")


def downgrade() -> None:
    # Revert to TIMESTAMP WITHOUT TIME ZONE
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if 'audit_logs' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE audit_logs
            ALTER COLUMN created_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)

    if 'audit_modification_attempts' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE audit_modification_attempts
            ALTER COLUMN attempted_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)

    if 'audit_corrections' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE audit_corrections
            ALTER COLUMN created_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)
        op.execute("""
            ALTER TABLE audit_corrections
            ALTER COLUMN approved_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)

    if 'compliance_metadata' in inspector.get_table_names():
        op.execute("""
            ALTER TABLE compliance_metadata
            ALTER COLUMN created_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)
        op.execute("""
            ALTER TABLE compliance_metadata
            ALTER COLUMN retention_expires_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)
        op.execute("""
            ALTER TABLE compliance_metadata
            ALTER COLUMN last_exported_at TYPE TIMESTAMP WITHOUT TIME ZONE
        """)
