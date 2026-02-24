"""Add missing AuditAction enum values for PS04 tenant status enforcement

Revision ID: add_ps04_audit_enums
Revises: 0ea97a0c893b
Create Date: 2026-01-19

This migration adds the following enum values to the 'auditaction' PostgreSQL ENUM:
- access_blocked_suspended
- access_blocked_expired
- access_blocked_inactive

These values are required for PS04 (Tenant Status Enforcement) audit logging.
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'add_ps04_audit_enums'
down_revision = '0ea97a0c893b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add missing AuditAction enum values for PS04 tenant status enforcement."""

    # PostgreSQL allows adding values to an ENUM type using ALTER TYPE
    # Note: In PostgreSQL, you cannot add enum values inside a transaction with
    # DDL statements, so we commit after each addition.

    # List of new enum values to add
    new_values = [
        'access_blocked_suspended',
        'access_blocked_expired',
        'access_blocked_inactive',
    ]

    for value in new_values:
        # Check if value already exists before adding, and skip entirely if the
        # type doesn't exist (this DB uses String columns for audit actions).
        op.execute(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_type WHERE typname = 'auditaction'
                ) THEN
                    -- Type does not exist; nothing to do.
                    RETURN;
                END IF;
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
    """
    Note: PostgreSQL does not support removing values from an ENUM type.
    To truly downgrade, you would need to:
    1. Create a new enum without these values
    2. Update all references
    3. Drop the old enum
    4. Rename the new enum

    For simplicity, we leave the enum values in place during downgrade.
    They won't cause issues if unused.
    """
    pass
