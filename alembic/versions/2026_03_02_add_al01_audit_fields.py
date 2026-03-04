"""Add AL01 AC2 mandatory audit fields

Revision ID: add_al01_audit_fields
Revises: 02313a101f5f
Create Date: 2026-03-02

Adds 9 columns to audit_logs for AL01 centralized audit logging:
- actor_role, module_type (context)
- session_start_time, interruption_time, session_end_time, total_session_duration (session tracking)
- error_origin, error_code (error tracking)
- refund_flag (billing reconciliation)
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_al01_audit_fields'
down_revision = '02313a101f5f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add AL01 AC2 mandatory columns to audit_logs."""
    conn = op.get_bind()

    # Check if the audit_logs table exists before adding columns
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_name = 'audit_logs')"
    ))
    if not result.scalar():
        print("[MIGRATION] audit_logs table does not exist, skipping")
        return

    columns_to_add = [
        ("actor_role", "VARCHAR(50)", None),
        ("module_type", "VARCHAR(50)", None),
        ("session_start_time", "TIMESTAMP WITH TIME ZONE", None),
        ("interruption_time", "TIMESTAMP WITH TIME ZONE", None),
        ("session_end_time", "TIMESTAMP WITH TIME ZONE", None),
        ("total_session_duration", "INTEGER", None),
        ("error_origin", "VARCHAR(20)", "'NONE'"),
        ("error_code", "VARCHAR(100)", None),
        ("refund_flag", "VARCHAR(3)", "'NO'"),
    ]

    for col_name, col_type, default_val in columns_to_add:
        # Check if column already exists (idempotent)
        exists = conn.execute(sa.text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'audit_logs' AND column_name = :col)"
        ), {"col": col_name}).scalar()

        if not exists:
            default_clause = f" DEFAULT {default_val}" if default_val else ""
            conn.execute(sa.text(
                f"ALTER TABLE audit_logs ADD COLUMN {col_name} {col_type}{default_clause}"
            ))
            print(f"[MIGRATION] Added column audit_logs.{col_name}")
        else:
            print(f"[MIGRATION] Column audit_logs.{col_name} already exists, skipping")


def downgrade() -> None:
    """Remove AL01 AC2 columns from audit_logs."""
    columns = [
        "actor_role", "module_type", "session_start_time", "interruption_time",
        "session_end_time", "total_session_duration", "error_origin",
        "error_code", "refund_flag",
    ]
    for col in columns:
        op.drop_column("audit_logs", col)
