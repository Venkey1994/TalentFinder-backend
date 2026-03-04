"""Seed teams:view permission into permissions table

Revision ID: seed_teams_view_perm
Revises: add_can_view_teams
Create Date: 2026-02-28
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'seed_teams_view_perm'
down_revision: Union[str, None] = 'add_can_view_teams'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check if permissions table exists in current schema context
    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'permissions')"
    )).scalar():
        print("[MIGRATION] Permissions table does not exist, skipping teams:view seed")
        return

    conn.execute(text("""
        INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
        ('teams:view', 'View Teams', 'View teams the user is a member of', 'teams', 'view', TRUE)
        ON CONFLICT (code) DO NOTHING
    """))
    print("[MIGRATION] Seeded teams:view permission")


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("""
        DELETE FROM role_permissions WHERE permission_id IN (
            SELECT id FROM permissions WHERE code = 'teams:view'
        )
    """))
    conn.execute(text("DELETE FROM permissions WHERE code = 'teams:view'"))
    print("[MIGRATION] Removed teams:view permission")
