"""Add chat tables for team communication

Revision ID: add_chat_tables
Revises: add_embedding_metadata
Create Date: 2026-01-30

This migration creates tables for the team chat feature:
- chat_channels: Channels/rooms for group conversations
- chat_channel_members: Channel membership with roles
- chat_messages: Chat messages
- chat_message_reactions: Emoji reactions on messages
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'add_chat_tables'
down_revision: Union[str, None] = 'add_embedding_metadata'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # If chat_channels already exists (created by baseline), all chat tables exist - skip
    if conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'chat_channels')")).scalar():
        return

    # Create chat_channels table
    op.create_table(
        'chat_channels',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('type', sa.String(20), nullable=False, server_default='channel'),  # 'channel' or 'direct'
        sa.Column('is_private', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('is_active', sa.Boolean, nullable=False, server_default='true'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )

    # Create indexes for chat_channels
    op.create_index('ix_chat_channels_tenant_id', 'chat_channels', ['tenant_id'])
    op.create_index('ix_chat_channels_type', 'chat_channels', ['type'])
    op.create_index('ix_chat_channels_created_by', 'chat_channels', ['created_by'])

    # Create chat_channel_members table
    op.create_table(
        'chat_channel_members',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('channel_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('chat_channels.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('role', sa.String(20), nullable=False, server_default='member'),  # 'admin', 'member'
        sa.Column('is_muted', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('last_read_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('joined_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )

    # Create unique constraint for channel membership
    op.create_unique_constraint('uq_chat_channel_members', 'chat_channel_members', ['channel_id', 'user_id'])
    op.create_index('ix_chat_channel_members_user_id', 'chat_channel_members', ['user_id'])
    op.create_index('ix_chat_channel_members_channel_id', 'chat_channel_members', ['channel_id'])

    # Create chat_messages table
    op.create_table(
        'chat_messages',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('channel_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('chat_channels.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('content', sa.Text, nullable=False),
        sa.Column('message_type', sa.String(20), nullable=False, server_default='text'),  # 'text', 'file', 'system'
        sa.Column('reply_to_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('chat_messages.id', ondelete='SET NULL'), nullable=True),
        sa.Column('is_pinned', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('is_edited', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('is_deleted', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('metadata', postgresql.JSONB, nullable=True),  # For file attachments, mentions, etc.
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )

    # Create indexes for chat_messages
    op.create_index('ix_chat_messages_channel_id', 'chat_messages', ['channel_id'])
    op.create_index('ix_chat_messages_user_id', 'chat_messages', ['user_id'])
    op.create_index('ix_chat_messages_created_at', 'chat_messages', ['created_at'])
    op.create_index('ix_chat_messages_channel_created', 'chat_messages', ['channel_id', 'created_at'])

    # Create chat_message_reactions table
    op.create_table(
        'chat_message_reactions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('message_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('chat_messages.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('emoji', sa.String(50), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )

    # Create unique constraint for reactions (one emoji per user per message)
    op.create_unique_constraint('uq_chat_message_reactions', 'chat_message_reactions', ['message_id', 'user_id', 'emoji'])
    op.create_index('ix_chat_message_reactions_message_id', 'chat_message_reactions', ['message_id'])


def downgrade() -> None:
    op.drop_table('chat_message_reactions')
    op.drop_table('chat_messages')
    op.drop_table('chat_channel_members')
    op.drop_table('chat_channels')
