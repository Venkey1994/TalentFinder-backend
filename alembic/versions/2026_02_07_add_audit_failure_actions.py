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
down_revision = 'core_audit_imm_feb26'  # Update this to match your latest migration
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Add new audit action enum values for failure logging.

    These enum values enable comprehensive audit logging for:
    - Failed addon/seat purchases
    - Failed usage recording
    - Failed payment processing
    - Failed subscription activation
    - Signup failures
    """

    # Get database connection
    conn = op.get_bind()

    # List of new enum values to add (Phase 1 + Phase 2)
    new_enum_values = [
        # Phase 1: Addon & Purchase Failures
        'addon_purchase_failed',
        'seats_purchase_failed',
        'usage_recorded',
        'usage_recording_failed',
        'addon_purchase',  # Make sure base action exists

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

    # Check which values already exist
    existing_values_result = conn.execute(sa.text("""
        SELECT e.enumlabel
        FROM pg_type t
        JOIN pg_enum e ON t.oid = e.enumtypid
        WHERE t.typname = 'auditaction'
    """))
    existing_values = {row[0] for row in existing_values_result}

    # Add only new values
    added_count = 0
    for enum_value in new_enum_values:
        if enum_value not in existing_values:
            try:
                conn.execute(sa.text(f"ALTER TYPE auditaction ADD VALUE '{enum_value}'"))
                conn.commit()
                print(f"[MIGRATION] ✅ Added enum value: {enum_value}")
                added_count += 1
            except Exception as e:
                print(f"[MIGRATION] ⚠️  Failed to add {enum_value}: {e}")
        else:
            print(f"[MIGRATION] ℹ️  Enum value already exists: {enum_value}")

    if added_count > 0:
        print(f"[MIGRATION] ✅ Added {added_count} new audit action enum values")
    else:
        print(f"[MIGRATION] ℹ️  All enum values already exist, no changes needed")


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
    print("[MIGRATION] ⚠️  Downgrade not supported for enum values")
    print("[MIGRATION] To remove enum values, manual intervention is required")
    pass
