"""Add audit failure action enum values

Revision ID: add_audit_failure_actions
Revises: core_audit_imm_feb26
Create Date: 2026-02-07 16:00:00.000000

Adds new audit action enum values for comprehensive failure logging:
- Phase 1: Addon/seat purchase and usage recording failures
- Phase 2: Signup, payment processing, and billing operation failures
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_audit_failure_actions'
down_revision = 'core_audit_imm_feb26'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Add new audit action enum values for failure logging.

    Uses ALTER TYPE ADD VALUE IF NOT EXISTS which requires
    running outside a transaction block.
    """
    # List of new enum values to add
    new_enum_values = [
        # Phase 1: Addon & Purchase Failures
        'addon_purchase_failed',
        'seats_purchase_failed',
        'usage_recorded',
        'usage_recording_failed',
        'addon_purchase',

        # Phase 2: Signup & Registration Failures
        'tenant_signup_failed',
        'signup_email_verification',
        'signup_email_verification_failed',
        'signup_registration_completed',
        'signup_registration_failed',

        # Phase 2: Plan Selection Failures
        'plan_selection_failed',

        # Phase 2: Payment & Subscription Failures
        'subscription_activation_failed',
        'resource_provisioning_failed',
        'payment_processing_error',
    ]

    # Check if enum type exists first
    conn = op.get_bind()
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_type WHERE typname = 'auditaction'
        )
    """))
    if not result.scalar():
        print("[MIGRATION] auditaction enum type does not exist, skipping")
        return

    # ALTER TYPE ADD VALUE cannot run inside a transaction block.
    # We need to commit the current transaction, run the ALTER TYPE
    # commands in autocommit mode, then continue.
    conn.execute(sa.text("COMMIT"))

    for enum_value in new_enum_values:
        try:
            conn.execute(sa.text(
                f"ALTER TYPE auditaction ADD VALUE IF NOT EXISTS '{enum_value}'"
            ))
            print(f"[MIGRATION] Added enum value: {enum_value}")
        except Exception as e:
            print(f"[MIGRATION] Skipped {enum_value}: {e}")

    # Start a new transaction for Alembic to continue
    conn.execute(sa.text("BEGIN"))

    print("[MIGRATION] Audit failure action enum values added")


def downgrade() -> None:
    """
    Downgrade not supported for PostgreSQL enum values.

    PostgreSQL does not support removing enum values directly.
    To remove values, you would need to:
    1. Create a new enum type without the values
    2. Alter the column to use the new type
    3. Drop the old type

    This is destructive and not recommended for audit logs.
    """
    print("[MIGRATION] WARNING: Downgrade not supported for enum values")
    print("[MIGRATION] To remove enum values, manual intervention is required")
    pass
