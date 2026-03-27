"""add_introduction_video_url_to_ai_interview

Revision ID: add_intro_video_col
Revises: add_identity_cols, add_user_agent_user_sessions, 44108f9f8ab2
Create Date: 2026-03-16

Adds introduction_video_url column to ai_interview_sessions table
across all tenant schemas. Also merges existing heads.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers
revision: str = "add_intro_video_col"
down_revision: Union[str, Sequence[str]] = (
    "add_identity_cols",
    "add_user_agent_user_sessions",
    "44108f9f8ab2",
)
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
        connection.execute(
            text(
                f'ALTER TABLE "{schema}"."{TABLE}" '
                f"ADD COLUMN IF NOT EXISTS introduction_video_url VARCHAR(500)"
            )
        )


def downgrade() -> None:
    connection = op.get_bind()
    schemas = _get_tenant_schemas(connection)

    for schema in schemas:
        connection.execute(
            text(
                f'ALTER TABLE "{schema}"."{TABLE}" '
                f"DROP COLUMN IF EXISTS introduction_video_url"
            )
        )
