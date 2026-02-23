"""Add authentication AuditAction and AuditCategory enum values

Revision ID: add_auth_audit_enums
Revises: merge_all_heads_final
Create Date: 2026-01-23

This migration adds:
1. Authentication-related enum values to the 'auditaction' PostgreSQL ENUM
2. Category values to the 'auditcategory' PostgreSQL ENUM
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_auth_audit_enums'
down_revision = 'merge_all_heads_final'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add AuditAction and AuditCategory enum values."""

    conn = op.get_bind()
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'auditaction')"
    )).scalar():
        return

    # List of authentication enum values to add to auditaction
    auth_values = [
        'login',
        'logout',
        'login_failed',
        'password_change',
        'password_reset',
        'password_reset_requested',
        'password_reset_otp_sent',
        'password_reset_otp_verified',
        'password_reset_completed',
        'password_reset_failed',
        'password_reset_rate_limited',
    ]

    for value in auth_values:
        # Check if value already exists before adding
        op.execute(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_enum
                    WHERE enumlabel = '{value}'
                    AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
                ) THEN
                    ALTER TYPE auditaction ADD VALUE '{value}';
                END IF;
            END
            $$;
        """)

    # List of category values to add to auditcategory
    category_values = [
        'authentication',
        'authorization',
        'data_access',
        'system',
        'compliance',
    ]

    for value in category_values:
        # Check if value already exists before adding
        op.execute(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_enum
                    WHERE enumlabel = '{value}'
                    AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')
                ) THEN
                    ALTER TYPE auditcategory ADD VALUE '{value}';
                END IF;
            END
            $$;
        """)


def downgrade() -> None:
    """
    Note: PostgreSQL does not support removing values from an ENUM type.
    The enum values will remain in place during downgrade.
    """
    pass
