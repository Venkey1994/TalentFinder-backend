"""Enforce admin_name NOT NULL on tenants table

Revision ID: enforce_admin_name_not_null
Revises: merge_audit_scoring_mar02
Create Date: 2026-03-02

Problem: tenants.admin_name is nullable. When admin_name is NULL,
get_current_user() falls back to tenant.name (company name) for the
admin's display name. This causes the tenant_admin to appear in
unit consumption logs under the company name (e.g. "Trail") rather
than their personal name — making them invisible in Team Usage views.

Fix:
1. Backfill NULL admin_name rows using the local part of admin_email
   (e.g. "john.smith@acme.com" → "john.smith"). Better than company
   name and ensures no row is left blank.
2. ALTER COLUMN admin_name SET NOT NULL so this cannot happen again.
"""
from alembic import op
import sqlalchemy as sa


revision = 'enforce_admin_name_not_null'
down_revision = 'merge_audit_scoring_mar02'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Step 1: Backfill NULL / empty admin_name rows with the local part
    # of admin_email (everything before the '@').
    result = conn.execute(sa.text(
        "SELECT COUNT(*) FROM tenants WHERE admin_name IS NULL OR admin_name = ''"
    ))
    null_count = result.scalar()
    print(f"[MIGRATION] Found {null_count} tenant(s) with NULL/empty admin_name — backfilling")

    conn.execute(sa.text("""
        UPDATE tenants
        SET admin_name = split_part(admin_email, '@', 1)
        WHERE (admin_name IS NULL OR admin_name = '')
          AND admin_email IS NOT NULL
          AND admin_email != ''
    """))

    # Catch any remaining rows where admin_email is also NULL (edge case)
    conn.execute(sa.text("""
        UPDATE tenants
        SET admin_name = name
        WHERE (admin_name IS NULL OR admin_name = '')
    """))

    print("[MIGRATION] Backfill complete")

    # Step 2: Enforce NOT NULL
    conn.execute(sa.text(
        "ALTER TABLE tenants ALTER COLUMN admin_name SET NOT NULL"
    ))
    print("[MIGRATION] tenants.admin_name is now NOT NULL")


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text(
        "ALTER TABLE tenants ALTER COLUMN admin_name DROP NOT NULL"
    ))
    print("[MIGRATION] tenants.admin_name constraint removed (downgrade)")
