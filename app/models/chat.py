"""
Chat Models for Team Communication
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from sqlalchemy import Column, String, Text, Boolean, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID as PGUUID, JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.models.tenant_user import TenantBase


class ChatChannel(TenantBase):
    """Chat channel/room model"""
    __tablename__ = "chat_channels"

    id = Column(PGUUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    tenant_id = Column(PGUUID(as_uuid=True), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    type = Column(String(20), nullable=False, default='channel')  # 'channel' or 'direct'
    is_private = Column(Boolean, nullable=False, default=False)
    created_by = Column(PGUUID(as_uuid=True), nullable=False, index=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    members = relationship("ChatChannelMember", back_populates="channel", cascade="all, delete-orphan")
    messages = relationship("ChatMessage", back_populates="channel", cascade="all, delete-orphan")


class ChatChannelMember(TenantBase):
    """Channel membership model"""
    __tablename__ = "chat_channel_members"

    id = Column(PGUUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    channel_id = Column(PGUUID(as_uuid=True), ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(PGUUID(as_uuid=True), nullable=False, index=True)
    role = Column(String(20), nullable=False, default='member')  # 'admin', 'member'
    is_muted = Column(Boolean, nullable=False, default=False)
    last_read_at = Column(DateTime(timezone=True), nullable=True)
    joined_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    channel = relationship("ChatChannel", back_populates="members")

    __table_args__ = (
        Index('ix_chat_channel_members_channel_user', 'channel_id', 'user_id', unique=True),
    )


class ChatMessage(TenantBase):
    """Chat message model"""
    __tablename__ = "chat_messages"

    id = Column(PGUUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    channel_id = Column(PGUUID(as_uuid=True), ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(PGUUID(as_uuid=True), nullable=False, index=True)
    content = Column(Text, nullable=False)
    message_type = Column(String(20), nullable=False, default='text')  # 'text', 'file', 'system'
    reply_to_id = Column(PGUUID(as_uuid=True), ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True)
    is_pinned = Column(Boolean, nullable=False, default=False)
    is_edited = Column(Boolean, nullable=False, default=False)
    is_deleted = Column(Boolean, nullable=False, default=False)
    message_metadata = Column(JSONB, nullable=True)  # For file attachments, mentions, etc. (renamed from 'metadata' to avoid SQLAlchemy conflict)
    message_metadata = Column('metadata', JSONB, nullable=True)  # For file attachments, mentions, etc.
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    channel = relationship("ChatChannel", back_populates="messages")
    reactions = relationship("ChatMessageReaction", back_populates="message", cascade="all, delete-orphan")
    reply_to = relationship("ChatMessage", remote_side=[id], foreign_keys=[reply_to_id])

    __table_args__ = (
        Index('ix_chat_messages_channel_created', 'channel_id', 'created_at'),
    )


class ChatMessageReaction(TenantBase):
    """Message reaction model"""
    __tablename__ = "chat_message_reactions"

    id = Column(PGUUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    message_id = Column(PGUUID(as_uuid=True), ForeignKey("chat_messages.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(PGUUID(as_uuid=True), nullable=False)
    emoji = Column(String(50), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    message = relationship("ChatMessage", back_populates="reactions")

    __table_args__ = (
        Index('ix_chat_message_reactions_unique', 'message_id', 'user_id', 'emoji', unique=True),
    )
