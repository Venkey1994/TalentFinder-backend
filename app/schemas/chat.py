"""
Chat Schemas for API Request/Response
"""
from datetime import datetime
from typing import Optional, List, Dict, Any
from uuid import UUID
from pydantic import BaseModel, Field


# ============================================================================
# Channel Schemas
# ============================================================================

class ChannelMemberInfo(BaseModel):
    """Member info for channel response"""
    id: UUID
    user_id: UUID
    name: str
    email: str
    initials: str
    role: str  # 'admin' or 'member'
    is_online: bool = False
    joined_at: datetime

    class Config:
        from_attributes = True


class CreateChannelRequest(BaseModel):
    """Request to create a new channel"""
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    type: str = Field(default='channel')  # 'channel' or 'direct'
    is_private: bool = False
    member_ids: Optional[List[UUID]] = None


class UpdateChannelRequest(BaseModel):
    """Request to update a channel"""
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    is_private: Optional[bool] = None


class ChannelResponse(BaseModel):
    """Channel response"""
    id: UUID
    name: str
    description: Optional[str]
    type: str
    is_private: bool
    created_by: UUID
    created_by_name: Optional[str] = None
    member_count: int = 0
    unread_count: int = 0
    last_message: Optional[str] = None
    last_message_by: Optional[str] = None
    last_message_at: Optional[datetime] = None
    members: List[ChannelMemberInfo] = []
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ChannelListResponse(BaseModel):
    """List of channels response"""
    channels: List[ChannelResponse]
    direct_messages: List[ChannelResponse]
    total_unread: int


# ============================================================================
# Message Schemas
# ============================================================================

class ReactionInfo(BaseModel):
    """Reaction info for message"""
    emoji: str
    count: int
    users: List[str]  # User names
    user_ids: List[UUID]


class MessageResponse(BaseModel):
    """Message response"""
    id: UUID
    channel_id: UUID
    user_id: UUID
    user_name: str
    user_initials: str
    content: str
    message_type: str
    reply_to_id: Optional[UUID] = None
    reply_to_preview: Optional[str] = None
    is_pinned: bool
    is_edited: bool
    is_deleted: bool
    reactions: List[ReactionInfo] = []
    metadata: Optional[Dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CreateMessageRequest(BaseModel):
    """Request to create a new message"""
    content: str = Field(..., min_length=1, max_length=10000)
    message_type: str = Field(default='text')
    reply_to_id: Optional[UUID] = None
    metadata: Optional[Dict[str, Any]] = None


class UpdateMessageRequest(BaseModel):
    """Request to update a message"""
    content: str = Field(..., min_length=1, max_length=10000)


class MessageListResponse(BaseModel):
    """List of messages response"""
    messages: List[MessageResponse]
    has_more: bool
    total: int


# ============================================================================
# Reaction Schemas
# ============================================================================

class AddReactionRequest(BaseModel):
    """Request to add a reaction"""
    emoji: str = Field(..., min_length=1, max_length=50)


class RemoveReactionRequest(BaseModel):
    """Request to remove a reaction"""
    emoji: str = Field(..., min_length=1, max_length=50)


# ============================================================================
# Member Schemas
# ============================================================================

class AddMembersRequest(BaseModel):
    """Request to add members to a channel"""
    user_ids: List[UUID]


class RemoveMemberRequest(BaseModel):
    """Request to remove a member from a channel"""
    user_id: UUID


class UpdateMemberRoleRequest(BaseModel):
    """Request to update a member's role"""
    user_id: UUID
    role: str = Field(..., pattern='^(admin|member)$')


# ============================================================================
# WebSocket Schemas
# ============================================================================

class WebSocketMessage(BaseModel):
    """WebSocket message format"""
    type: str  # 'message', 'typing', 'presence', 'reaction', 'channel_update'
    channel_id: Optional[UUID] = None
    data: Dict[str, Any]


class TypingIndicator(BaseModel):
    """Typing indicator"""
    channel_id: UUID
    user_id: UUID
    user_name: str
    is_typing: bool
