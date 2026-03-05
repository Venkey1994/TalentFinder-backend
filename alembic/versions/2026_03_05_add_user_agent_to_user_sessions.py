"""Add user_agent column to user_sessions table

The previous migration (add_location_user_sessions) used information_schema
without filtering by table_schema, so it could see user_agent from another
tenant schema and incorrectly skip adding it to the current schema.

Revision ID: add_user_agent_user_sessions
Revises: a7fc001650ef
Create Date: 2026-03-05

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_user_agent_user_sessions'
down_revision: Union[str, None] = 'a7fc001650ef'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Get the current schema from search_path (schema-aware check)
    result = conn.execute(sa.text("SELECT current_schema()"))
    current_schema = result.scalar()

    # Check if user_sessions table exists in the current schema
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_schema = :schema
            AND table_name = 'user_sessions'
        )
    """), {"schema": current_schema})
    if not result.scalar():
        return  # Table doesn't exist in this schema, skip

    # Check if user_agent column exists in the current schema specifically
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT FROM information_schema.columns
            WHERE table_schema = :schema
            AND table_name = 'user_sessions'
            AND column_name = 'user_agent'
        )
    """), {"schema": current_schema})
    if result.scalar():
        print(f"  [SKIP] 'user_agent' already exists in {current_schema}.user_sessions")
        return

    # Add the missing column
    conn.execute(sa.text(
        "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS user_agent TEXT"
    ))
    print(f"  [OK] Added 'user_agent' column to {current_schema}.user_sessions")


def downgrade() -> None:
    try:
        op.drop_column("user_sessions", "user_agent")
    except Exception:
        pass
