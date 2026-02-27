"""Add bounced_at and email_read_at to assessment_invitations

bounced_at  – stamped when IMAP bounce monitor detects an NDR for this invitation
email_read_at – stamped when the 1×1 tracking pixel fires (email opened in client)

Revision ID: add_bounced_at_email_read_at
Revises: add_action_permission_cols
Create Date: 2026-02-27

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'add_bounced_at_email_read_at'
down_revision: Union[str, None] = 'add_action_permission_cols'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Skip entirely if the table doesn't exist in this DB/schema
    table_exists = conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_name = 'assessment_invitations'
        )
    """)).scalar()
    if not table_exists:
        return

    conn.execute(text("""
        ALTER TABLE assessment_invitations
        ADD COLUMN IF NOT EXISTS email_read_at TIMESTAMP,
        ADD COLUMN IF NOT EXISTS bounced_at    TIMESTAMP
    """))
    print("[MIGRATION] Added email_read_at and bounced_at to assessment_invitations")


def downgrade() -> None:
    conn = op.get_bind()

    table_exists = conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_name = 'assessment_invitations'
        )
    """)).scalar()
    if not table_exists:
        return

    conn.execute(text("""
        ALTER TABLE assessment_invitations
        DROP COLUMN IF EXISTS bounced_at,
        DROP COLUMN IF EXISTS email_read_at
    """))
