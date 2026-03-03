"""Add can_view_teams column to users table

Revision ID: add_can_view_teams
Revises: merge_audit_upload_feb28
Create Date: 2026-02-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_can_view_teams'
down_revision: Union[str, None] = 'merge_audit_upload_feb28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()

    col_exists = connection.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'users' AND column_name = 'can_view_teams')"
    )).scalar()

    if not col_exists:
        op.add_column('users', sa.Column('can_view_teams', sa.Boolean(), server_default='false', nullable=False))
        print("[ADD] Column 'can_view_teams' added to users table")

        # Grant can_view_teams = true for all existing tenant_admin users
        columns = [row[0] for row in connection.execute(
            sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'users'")
        ).fetchall()]
        if 'role' in columns:
            connection.execute(sa.text(
                "UPDATE users SET can_view_teams = true WHERE role = 'tenant_admin'"
            ))
            print("[BACKFILL] Granted can_view_teams to tenant_admin users")

            # Sync to JSONB permissions column if present
            if 'permissions' in columns:
                connection.execute(sa.text(
                    "UPDATE users SET permissions = permissions || "
                    "jsonb_build_object('can_view_teams', can_view_teams) "
                    "WHERE NOT (permissions ? 'can_view_teams')"
                ))
                print("[SYNC] Synced can_view_teams to JSONB permissions column")
    else:
        print("[SKIP] Column 'can_view_teams' already exists in users table")


def downgrade() -> None:
    op.drop_column('users', 'can_view_teams')
    print("[DROP] Column 'can_view_teams' removed from users table")
