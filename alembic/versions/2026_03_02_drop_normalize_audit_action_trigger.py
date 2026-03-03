"""Drop normalize_audit_action trigger that uppercases action and breaks lowercase inserts

Revision ID: drop_normalize_audit_trigger
Revises: convert_audit_enums_to_varchar
Create Date: 2026-03-02

The trigger normalize_audit_action() was added to normalize lowercase action values
to uppercase for the old uppercase auditaction enum. However:
- It uppercases the action value and then tries to cast to auditaction enum
- Uppercase values (e.g. PAYMENT_ORDER_CREATED) may not exist in the enum
- audit_logs.action is now varchar — no enum normalization is needed
- The code already sends lowercase action values consistently

Removing the trigger fixes: invalid input value for enum auditaction: "PAYMENT_ORDER_CREATED"
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'drop_normalize_audit_trigger'
down_revision = 'convert_audit_enums_to_varchar'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Drop the trigger first, then the function
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS audit_log_normalize_action ON public.audit_logs"
    ))
    print("[MIGRATION] Dropped trigger audit_log_normalize_action")

    conn.execute(sa.text(
        "DROP FUNCTION IF EXISTS normalize_audit_action()"
    ))
    print("[MIGRATION] Dropped function normalize_audit_action")
    print("[MIGRATION] Audit action normalization trigger removed — inserts now use raw action values")


def downgrade() -> None:
    """Recreate the trigger and function (for rollback if needed)."""
    conn = op.get_bind()
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION normalize_audit_action()
        RETURNS TRIGGER AS $$
        BEGIN
            IF NEW.action::text != UPPER(NEW.action::text) THEN
                NEW.action = UPPER(NEW.action::text)::auditaction;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER audit_log_normalize_action
        BEFORE INSERT ON public.audit_logs
        FOR EACH ROW EXECUTE FUNCTION normalize_audit_action()
    """))
    print("[MIGRATION] Recreated normalize_audit_action trigger (downgrade)")
