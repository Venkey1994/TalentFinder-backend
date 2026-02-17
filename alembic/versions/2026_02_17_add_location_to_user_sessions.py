"""Add missing columns to user_sessions table

The user_sessions table may have been created dynamically at runtime
before the migration ran, missing columns. This migration ensures all
expected columns exist regardless of creation order.

Revision ID: add_location_user_sessions
Revises: 9c8a5260da05
Create Date: 2026-02-17

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_location_user_sessions'
down_revision: Union[str, None] = '9c8a5260da05'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check if user_sessions table exists
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_name = 'user_sessions'
        )
    """))
    if not result.scalar():
        return  # Table doesn't exist yet, nothing to fix

    # Get existing columns
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'user_sessions'
    """))
    existing_columns = {row[0] for row in result}

    # All columns that should exist on user_sessions
    expected_columns = {
        "refresh_token": sa.Column("refresh_token", sa.String(512), nullable=True),
        "is_valid": sa.Column("is_valid", sa.Boolean(), server_default="true", nullable=False),
        "device_info": sa.Column("device_info", sa.String(255), nullable=True),
        "ip_address": sa.Column("ip_address", sa.String(50), nullable=True),
        "location": sa.Column("location", sa.String(255), nullable=True),
        "user_agent": sa.Column("user_agent", sa.Text(), nullable=True),
        "is_current": sa.Column("is_current", sa.Boolean(), server_default="false", nullable=False),
        "last_active_at": sa.Column("last_active_at", sa.TIMESTAMP(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=True),
        "expires_at": sa.Column("expires_at", sa.TIMESTAMP(), nullable=True),
    }

    for col_name, col_def in expected_columns.items():
        if col_name not in existing_columns:
            op.add_column("user_sessions", col_def)
            print(f"  [OK] Added missing '{col_name}' column to user_sessions")
        else:
            print(f"  [SKIP] '{col_name}' already exists")


def downgrade() -> None:
    # Only drop columns that this migration may have added
    for col_name in ["location", "user_agent"]:
        try:
            op.drop_column("user_sessions", col_name)
        except Exception:
            pass
