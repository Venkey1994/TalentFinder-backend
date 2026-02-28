"""
Chat Router - API endpoints for team chat functionality
"""
from datetime import datetime
from app.utils.tz import tz_now
from typing import Optional, List, Dict, Any
from uuid import UUID
import logging
import json

from fastapi import APIRouter, Depends, HTTPException, status, WebSocket, WebSocketDisconnect, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_tenant_db, get_current_user, CurrentUser
from app.services.chat import ChatService
from app.services.notification import NotificationService
from app.services.websocket_manager import ws_manager
from app.schemas.chat import (
    CreateChannelRequest, UpdateChannelRequest, ChannelResponse, ChannelListResponse,
    CreateMessageRequest, UpdateMessageRequest, MessageResponse, MessageListResponse,
    AddReactionRequest, AddMembersRequest, RemoveMemberRequest, UpdateMemberRoleRequest
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])


# ============================================================================
# WebSocket Connection Manager
# ============================================================================

class ConnectionManager:
    """Manages WebSocket connections for real-time chat"""

    def __init__(self):
        # Map of channel_id -> list of (user_id, websocket)
        self.channel_connections: Dict[str, List[tuple]] = {}
        # Map of user_id -> websocket
        self.user_connections: Dict[str, WebSocket] = {}

    async def connect(self, websocket: WebSocket, user_id: str, channel_id: str = None):
        await websocket.accept()
        self.user_connections[user_id] = websocket
        if channel_id:
            if channel_id not in self.channel_connections:
                self.channel_connections[channel_id] = []
            self.channel_connections[channel_id].append((user_id, websocket))

    def disconnect(self, user_id: str, channel_id: str = None):
        if user_id in self.user_connections:
            del self.user_connections[user_id]
        if channel_id and channel_id in self.channel_connections:
            self.channel_connections[channel_id] = [
                (uid, ws) for uid, ws in self.channel_connections[channel_id]
                if uid != user_id
            ]

    async def broadcast_to_channel(self, channel_id: str, message: dict, exclude_user: str = None):
        """Broadcast a message to all users in a channel"""
        if channel_id not in self.channel_connections:
            return
        for user_id, websocket in self.channel_connections[channel_id]:
            if user_id != exclude_user:
                try:
                    await websocket.send_json(message)
                except Exception as e:
                    logger.error(f"Error broadcasting to user {user_id}: {e}")

    async def send_to_user(self, user_id: str, message: dict):
        """Send a message to a specific user"""
        if user_id in self.user_connections:
            try:
                await self.user_connections[user_id].send_json(message)
            except Exception as e:
                logger.error(f"Error sending to user {user_id}: {e}")

    def is_user_connected_to_channel(self, user_id: str, channel_id: str) -> bool:
        """Check if a user is currently connected to a channel via WebSocket"""
        if channel_id not in self.channel_connections:
            return False
        return any(uid == user_id for uid, _ in self.channel_connections[channel_id])


manager = ConnectionManager()


# ============================================================================
# Channel Endpoints
# ============================================================================

@router.get("/channels", response_model=ChannelListResponse)
async def list_channels(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List all channels for the current user"""
    service = ChatService(db)
    return await service.list_channels(current_user.tenant_id, current_user.id)


@router.post("/channels", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED)
async def create_channel(
    request: CreateChannelRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new channel.
    - Direct messages (type='direct'): All authenticated users can create
    - Channels (type='channel'): Only tenant_admin and team_leads can create
    """
    service = ChatService(db)

    # Direct messages can be created by anyone
    if request.type != 'direct':
        # Check permission for regular channels
        can_create, error = await service.can_create_channel(current_user.id, current_user.role)
        if not can_create:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=error
            )

    return await service.create_channel(current_user.tenant_id, current_user.id, request)


@router.get("/channels/{channel_id}", response_model=ChannelResponse)
async def get_channel(
    channel_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get channel details"""
    service = ChatService(db)
    channel = await service.get_channel(channel_id, current_user.id)
    if not channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel not found"
        )
    return channel


@router.put("/channels/{channel_id}", response_model=ChannelResponse)
async def update_channel(
    channel_id: UUID,
    request: UpdateChannelRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update a channel (admin or creator only)"""
    service = ChatService(db)

    if not await service.can_manage_channel(current_user.id, current_user.role, channel_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to manage this channel"
        )

    channel = await service.update_channel(channel_id, request)
    if not channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel not found"
        )

    # Broadcast channel update
    await manager.broadcast_to_channel(
        str(channel_id),
        {"type": "channel_update", "channel": channel.model_dump(mode='json')}
    )

    return channel


@router.delete("/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(
    channel_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Delete a channel (admin or creator only)"""
    service = ChatService(db)

    if not await service.can_manage_channel(current_user.id, current_user.role, channel_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to delete this channel"
        )

    await service.delete_channel(channel_id)

    # Broadcast channel deletion
    await manager.broadcast_to_channel(
        str(channel_id),
        {"type": "channel_deleted", "channel_id": str(channel_id)}
    )


# ============================================================================
# Message Endpoints
# ============================================================================

@router.get("/channels/{channel_id}/messages", response_model=MessageListResponse)
async def list_messages(
    channel_id: UUID,
    limit: int = Query(default=50, le=100),
    before: Optional[datetime] = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List messages in a channel"""
    service = ChatService(db)

    # Mark as read
    await service.mark_as_read(channel_id, current_user.id)

    # Also mark in-app chat notifications for this channel as read
    try:
        notification_service = NotificationService(db)
        await notification_service.mark_channel_notifications_read(
            current_user.tenant_id, current_user.id, channel_id
        )
    except Exception:
        pass  # Non-critical

    return await service.list_messages(channel_id, limit, before)


@router.post("/channels/{channel_id}/messages", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def create_message(
    channel_id: UUID,
    request: CreateMessageRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Send a message to a channel"""
    service = ChatService(db)

    # Check if user is a member
    if not await service.is_channel_member(current_user.id, channel_id):
        # Auto-join public channels
        channel = await service.get_channel(channel_id, current_user.id)
        if channel and not channel.is_private:
            await service.add_members(channel_id, [current_user.id])
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not a member of this channel"
            )

    message = await service.create_message(channel_id, current_user.id, request)

    # Mark sender's chat notifications for this channel as read (they're actively viewing it)
    try:
        notification_service_for_sender = NotificationService(db)
        await notification_service_for_sender.mark_channel_notifications_read(
            current_user.tenant_id, current_user.id, channel_id
        )
    except Exception:
        pass  # Non-critical

    # Broadcast message to channel
    await manager.broadcast_to_channel(
        str(channel_id),
        {"type": "message", "message": message.model_dump(mode='json')},
        exclude_user=str(current_user.id)
    )

    # Create notifications for all channel members (except sender)
    try:
        channel = await service.get_channel(channel_id, current_user.id)
        if channel:
            notification_service = NotificationService(db)
            sender_name = message.user_name or "Someone"

            # Truncate message content for notification
            preview = request.content[:100] + "..." if len(request.content) > 100 else request.content

            # Determine notification title based on channel type
            if channel.type == 'direct':
                title = f"New message from {sender_name}"
            else:
                title = f"New message in #{channel.name}"

            # Create notification for each member except sender and users actively viewing the channel
            for member in channel.members:
                if member.user_id != current_user.id and not manager.is_user_connected_to_channel(str(member.user_id), str(channel_id)):
                    notification_id = await notification_service.create_notification(
                        tenant_id=current_user.tenant_id,
                        user_id=member.user_id,
                        title=title,
                        message=f"{sender_name}: {preview}",
                        type="info",
                        category="chat",
                        action_label="View Message",
                        action_url=f"/organization/team-chat?channel={channel_id}",
                        entity_type="chat_message",
                        entity_id=message.id,
                    )

                    # Broadcast real-time notification via WebSocket
                    if notification_id:
                        await ws_manager.broadcast_notification(
                            str(member.user_id),
                            {
                                "id": str(notification_id),
                                "type": "info",
                                "category": "chat",
                                "title": title,
                                "message": f"{sender_name}: {preview}",
                                "action_label": "View Message",
                                "action_url": f"/organization/team-chat?channel={channel_id}",
                                "entity_type": "chat_message",
                                "entity_id": str(message.id),
                                "is_read": False,
                                "created_at": tz_now().isoformat(),
                                "time_ago": "just now"
                            }
                        )
    except Exception as e:
        # Don't fail the message if notification fails
        logger.error(f"Failed to create chat notification: {e}")

    return message


@router.put("/messages/{message_id}", response_model=MessageResponse)
async def update_message(
    message_id: UUID,
    request: UpdateMessageRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update a message (owner only)"""
    service = ChatService(db)
    message = await service.update_message(message_id, current_user.id, request)
    if not message:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found or you don't have permission to edit it"
        )

    # Broadcast message update
    await manager.broadcast_to_channel(
        str(message.channel_id),
        {"type": "message_update", "message": message.model_dump(mode='json')}
    )

    return message


@router.delete("/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(
    message_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Delete a message (owner or admin only)"""
    service = ChatService(db)

    # Get message to find channel
    message = await service.get_message(message_id)
    if not message:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found"
        )

    if not await service.delete_message(message_id, current_user.id, current_user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to delete this message"
        )

    # Broadcast message deletion
    await manager.broadcast_to_channel(
        str(message.channel_id),
        {"type": "message_deleted", "message_id": str(message_id), "channel_id": str(message.channel_id)}
    )


@router.post("/messages/{message_id}/pin", response_model=MessageResponse)
async def pin_message(
    message_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Pin a message"""
    service = ChatService(db)
    message = await service.get_message(message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    if not await service.can_manage_channel(current_user.id, current_user.role, message.channel_id):
        raise HTTPException(status_code=403, detail="Only channel admins can pin messages")

    await service.pin_message(message_id, True)
    return await service.get_message(message_id)


@router.delete("/messages/{message_id}/pin", response_model=MessageResponse)
async def unpin_message(
    message_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Unpin a message"""
    service = ChatService(db)
    message = await service.get_message(message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    if not await service.can_manage_channel(current_user.id, current_user.role, message.channel_id):
        raise HTTPException(status_code=403, detail="Only channel admins can unpin messages")

    await service.pin_message(message_id, False)
    return await service.get_message(message_id)


# ============================================================================
# Reaction Endpoints
# ============================================================================

@router.post("/messages/{message_id}/reactions", status_code=status.HTTP_201_CREATED)
async def add_reaction(
    message_id: UUID,
    request: AddReactionRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Add a reaction to a message"""
    service = ChatService(db)
    message = await service.get_message(message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    await service.add_reaction(message_id, current_user.id, request.emoji)

    # Broadcast reaction
    await manager.broadcast_to_channel(
        str(message.channel_id),
        {
            "type": "reaction_add",
            "message_id": str(message_id),
            "user_id": str(current_user.id),
            "emoji": request.emoji
        }
    )

    return {"status": "ok"}


@router.delete("/messages/{message_id}/reactions/{emoji}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_reaction(
    message_id: UUID,
    emoji: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Remove a reaction from a message"""
    service = ChatService(db)
    message = await service.get_message(message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    await service.remove_reaction(message_id, current_user.id, emoji)

    # Broadcast reaction removal
    await manager.broadcast_to_channel(
        str(message.channel_id),
        {
            "type": "reaction_remove",
            "message_id": str(message_id),
            "user_id": str(current_user.id),
            "emoji": emoji
        }
    )


# ============================================================================
# Member Endpoints
# ============================================================================

@router.post("/channels/{channel_id}/members", status_code=status.HTTP_201_CREATED)
async def add_members(
    channel_id: UUID,
    request: AddMembersRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Add members to a channel"""
    service = ChatService(db)

    if not await service.can_manage_channel(current_user.id, current_user.role, channel_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to add members to this channel"
        )

    await service.add_members(channel_id, request.user_ids)

    # Broadcast member addition
    await manager.broadcast_to_channel(
        str(channel_id),
        {"type": "members_added", "channel_id": str(channel_id), "user_ids": [str(uid) for uid in request.user_ids]}
    )

    return {"status": "ok", "added": len(request.user_ids)}


@router.delete("/channels/{channel_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    channel_id: UUID,
    user_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Remove a member from a channel"""
    service = ChatService(db)

    # Users can remove themselves, admins can remove anyone
    if user_id != current_user.id:
        if not await service.can_manage_channel(current_user.id, current_user.role, channel_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to remove members from this channel"
            )

    await service.remove_member(channel_id, user_id)

    # Broadcast member removal
    await manager.broadcast_to_channel(
        str(channel_id),
        {"type": "member_removed", "channel_id": str(channel_id), "user_id": str(user_id)}
    )


@router.put("/channels/{channel_id}/members/{user_id}/role")
async def update_member_role(
    channel_id: UUID,
    user_id: UUID,
    request: UpdateMemberRoleRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update a member's role in a channel"""
    service = ChatService(db)

    if not await service.can_manage_channel(current_user.id, current_user.role, channel_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to manage this channel"
        )

    await service.update_member_role(channel_id, user_id, request.role)
    return {"status": "ok"}


@router.post("/channels/{channel_id}/join", status_code=status.HTTP_201_CREATED)
async def join_channel(
    channel_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Join a public channel"""
    service = ChatService(db)
    channel = await service.get_channel(channel_id, current_user.id)

    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found")

    if channel.is_private:
        raise HTTPException(status_code=403, detail="Cannot join private channel without invitation")

    await service.add_members(channel_id, [current_user.id])
    return {"status": "ok"}


@router.post("/channels/{channel_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_channel(
    channel_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Leave a channel"""
    service = ChatService(db)
    await service.remove_member(channel_id, current_user.id)


@router.post("/channels/{channel_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_channel_read(
    channel_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Mark all messages in a channel as read"""
    service = ChatService(db)
    await service.mark_as_read(channel_id, current_user.id)

    # Also mark any unread chat notifications for this channel as read
    try:
        notification_service = NotificationService(db)
        await notification_service.mark_channel_notifications_read(
            current_user.tenant_id, current_user.id, channel_id
        )
    except Exception as e:
        logger.error(f"Failed to mark channel notifications as read: {e}")


# ============================================================================
# WebSocket Endpoint
# ============================================================================

@router.websocket("/ws/{channel_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    channel_id: str,
    token: str = Query(...),
):
    """
    WebSocket endpoint for real-time chat.
    Connect with: ws://host/api/chat/ws/{channel_id}?token={jwt_token}
    """
    # TODO: Validate token and get user
    # For now, accept connection and extract user from token
    try:
        # Simple token validation using AuthService
        from app.services.auth import AuthService
        auth_service = AuthService(None)  # DB not needed for token decode
        payload = auth_service.decode_token(token)
        if not payload:
            await websocket.close(code=4001, reason="Invalid token")
            return
        user_id = payload.get("sub")
        if not user_id:
            await websocket.close(code=4001, reason="Invalid token")
            return
    except Exception as e:
        logger.error(f"WebSocket auth error: {e}")
        await websocket.close(code=4001, reason="Authentication failed")
        return

    await manager.connect(websocket, user_id, channel_id)

    try:
        while True:
            data = await websocket.receive_json()
            message_type = data.get("type")

            if message_type == "typing":
                # Broadcast typing indicator
                await manager.broadcast_to_channel(
                    channel_id,
                    {
                        "type": "typing",
                        "user_id": user_id,
                        "is_typing": data.get("is_typing", True)
                    },
                    exclude_user=user_id
                )
            elif message_type == "ping":
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        manager.disconnect(user_id, channel_id)
        # Broadcast user left
        await manager.broadcast_to_channel(
            channel_id,
            {"type": "presence", "user_id": user_id, "status": "offline"}
        )
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        manager.disconnect(user_id, channel_id)


# ============================================================================
# Permission Check Endpoint
# ============================================================================

@router.get("/permissions")
async def get_chat_permissions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get current user's chat permissions"""
    service = ChatService(db)
    can_create, _ = await service.can_create_channel(current_user.id, current_user.role)

    return {
        "can_create_channel": can_create,
        "role": current_user.role,
    }
