"""add_identity_columns_to_ai_interview

Revision ID: add_identity_cols
Revises: add_dl_pdf_col_users
Create Date: 2026-03-10

Adds identity_name, identity_verified, identity_photo_path columns
to ai_interview_sessions table across all tenant schemas.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers
revision: str = "add_identity_cols"
down_revision: Union[str, None] = "add_dl_pdf_col_users"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ai_interview_sessions"


def _get_tenant_schemas(connection) -> list[str]:
    """Get all tenant schemas that have the ai_interview_sessions table."""
    result = connection.execute(
        text(
            "SELECT table_schema FROM information_schema.tables "
            "WHERE table_name = :tbl AND table_schema NOT IN ('information_schema', 'pg_catalog')"
        ),
        {"tbl": TABLE},
    )
    return [row[0] for row in result]


def upgrade() -> None:
    connection = op.get_bind()
    schemas = _get_tenant_schemas(connection)

    for schema in schemas:
        # Add identity_name
        connection.execute(
            text(
                f'ALTER TABLE "{schema}"."{TABLE}" '
                f"ADD COLUMN IF NOT EXISTS identity_name VARCHAR(255)"
            )
        )
        # Add identity_verified
        connection.execute(
            text(
                f'ALTER TABLE "{schema}"."{TABLE}" '
                f"ADD COLUMN IF NOT EXISTS identity_verified BOOLEAN DEFAULT FALSE"
            )
        )
        # Add identity_photo_path
        connection.execute(
            text(
                f'ALTER TABLE "{schema}"."{TABLE}" '
                f"ADD COLUMN IF NOT EXISTS identity_photo_path TEXT"
            )
        )


def downgrade() -> None:
    connection = op.get_bind()
    schemas = _get_tenant_schemas(connection)

    for schema in schemas:
        connection.execute(
            text(
                f'ALTER TABLE "{schema}"."{TABLE}" '
                f"DROP COLUMN IF EXISTS identity_name, "
                f"DROP COLUMN IF EXISTS identity_verified, "
                f"DROP COLUMN IF EXISTS identity_photo_path"
            )
        )
