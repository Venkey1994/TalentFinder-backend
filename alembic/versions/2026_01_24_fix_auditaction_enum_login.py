"""Fix auditaction enum - add LOGIN value

Revision ID: fix_audit_login_enum
Revises: add_auth_audit_enums
Create Date: 2026-01-24

Adds missing LOGIN enum value and ensures all authentication-related
values exist in the auditaction PostgreSQL enum.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'fix_audit_login_enum'
down_revision = 'add_auth_audit_enums'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add missing enum values to auditaction."""

    conn = op.get_bind()
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'auditaction')"
    )).scalar():
        return

    # Values that might be missing - include both lowercase and uppercase variants
    # to handle any code paths that might use either
    enum_values = [
        # Lowercase (used by Python code directly)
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
        # Uppercase variants (used by PYTHON_TO_PG_ACTION_MAP)
        'LOGIN',
        'LOGIN_SUCCESS',
        'LOGOUT',
        'LOGIN_FAILED',
        'PASSWORD_CHANGED',
        'PASSWORD_RESET_COMPLETED',
        'PASSWORD_RESET_REQUESTED',
    ]

    for value in enum_values:
        # Use DO block to safely add value only if it doesn't exist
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


def downgrade() -> None:
    """PostgreSQL does not support removing enum values."""
    pass
