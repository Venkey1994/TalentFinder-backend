"""Add user_sessions table for active session tracking

Revision ID: 8a9b7c6d5e4f
Revises:
Create Date: 2026-02-06

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


# revision identifiers, used by Alembic.
revision = 'add_user_sessions'
down_revision = 'add_user_col_prefs'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create user_sessions table for tracking active login sessions"""
    # Check if table already exists (may have been created dynamically)
    conn = op.get_bind()
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_name = 'user_sessions'
        )
    """))
    table_exists = result.scalar()

    if not table_exists:
        op.create_table(
            'user_sessions',
            sa.Column('id', UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
            sa.Column('user_id', UUID(as_uuid=True), nullable=False),
            sa.Column('refresh_token', sa.String(512), nullable=True),
            sa.Column('is_valid', sa.Boolean(), server_default='true', nullable=False),
            sa.Column('device_info', sa.String(255), nullable=True),
            sa.Column('ip_address', sa.String(50), nullable=True),
            sa.Column('location', sa.String(255), nullable=True),
            sa.Column('user_agent', sa.Text(), nullable=True),
            sa.Column('is_current', sa.Boolean(), server_default='false', nullable=False),
            sa.Column('last_active_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
            sa.Column('expires_at', sa.TIMESTAMP(), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        )

    # Create indexes if they don't exist
    try:
        op.create_index('idx_user_sessions_user_id', 'user_sessions', ['user_id'])
    except Exception:
        pass  # Index may already exist

    try:
        op.create_index('idx_user_sessions_is_valid', 'user_sessions', ['is_valid'])
    except Exception:
        pass  # Index may already exist


def downgrade() -> None:
    """Drop user_sessions table"""
    try:
        op.drop_index('idx_user_sessions_is_valid', table_name='user_sessions')
    except Exception:
        pass
    try:
        op.drop_index('idx_user_sessions_user_id', table_name='user_sessions')
    except Exception:
        pass
    try:
        op.drop_table('user_sessions')
    except Exception:
        pass
