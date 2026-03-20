"""Add view permissions for scoring and AI match

Revision ID: add_view_perms_scoring_match
Revises:
Create Date: 2026-02-10

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord, get_columns


# revision identifiers, used by Alembic.
revision = 'add_view_perms_scoring_match'
down_revision = 'f9e7d8c6b5a4'  # Latest revision: add_dashboard_support_permissions
branch_labels = None
depends_on = None


def _process_schema(conn, s):
    columns = get_columns(conn, s, "users")
    if not columns:
        return

    # Add can_view_scoring if missing
    if 'can_view_scoring' not in columns:
        conn.execute(text(
            f'ALTER TABLE "{s}".users ADD COLUMN can_view_scoring BOOLEAN NOT NULL DEFAULT false'
        ))

    # Add can_view_ai_match if missing
    if 'can_view_ai_match' not in columns:
        conn.execute(text(
            f'ALTER TABLE "{s}".users ADD COLUMN can_view_ai_match BOOLEAN NOT NULL DEFAULT false'
        ))

    # Re-fetch columns after potential additions
    columns = get_columns(conn, s, "users")

    has_role_column = 'role' in columns
    has_run_scoring = 'can_run_scoring' in columns
    has_run_ai_match = 'can_run_ai_match' in columns

    if has_role_column:
        # Tenant database: grant VIEW permissions to tenant_admin users
        conn.execute(text(
            f"UPDATE \"{s}\".users SET can_view_scoring = true, can_view_ai_match = true "
            f"WHERE role = 'tenant_admin'"
        ))

        if has_run_scoring:
            conn.execute(text(
                f'UPDATE "{s}".users SET can_view_scoring = true WHERE can_run_scoring = true'
            ))

        if has_run_ai_match:
            conn.execute(text(
                f'UPDATE "{s}".users SET can_view_ai_match = true WHERE can_run_ai_match = true'
            ))

        if 'permissions' in columns:
            conn.execute(text(
                f"""UPDATE "{s}".users
                SET permissions = permissions ||
                    jsonb_build_object(
                        'can_view_scoring', can_view_scoring,
                        'can_view_ai_match', can_view_ai_match
                    )
                WHERE NOT (permissions ? 'can_view_scoring' AND permissions ? 'can_view_ai_match')"""
            ))

    print(f"[MIGRATION] ✅ add_view_perms_scoring_match applied in {s}")


def upgrade():
    """Add can_view_scoring and can_view_ai_match columns to users table"""
    conn = op.get_bind()
    run_per_schema(conn, _process_schema, anchor_table="users")
    print("[MIGRATION] Migration completed successfully")


def downgrade():
    """Remove can_view_scoring and can_view_ai_match columns"""
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "users"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS can_view_ai_match'))
            conn.execute(text(f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS can_view_scoring'))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
    print("[MIGRATION] Removed view permissions for scoring and AI match")
