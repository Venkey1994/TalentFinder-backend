"""
Chat Service for Team Communication
Handles channels, messages, and real-time features
"""
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple
from uuid import UUID
import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text, select, and_, or_, func, desc
from sqlalchemy.orm import selectinload

from app.schemas.chat import (
    CreateChannelRequest, UpdateChannelRequest, ChannelResponse, ChannelMemberInfo,
    CreateMessageRequest, UpdateMessageRequest, MessageResponse, ReactionInfo,
    ChannelListResponse, MessageListResponse
)

logger = logging.getLogger(__name__)


class ChatService:
    """Service for chat operations"""

    def __init__(self, db: AsyncSession):
        self.db = db

    # =========================================================================
    # Permission Checks
    # =========================================================================

    async def can_create_channel(self, user_id: UUID, user_role: str) -> Tuple[bool, str]:
        """
        Check if user can create channels.
        Only tenant_admin and team_lead (assigned in teams table) can create channels.
        """
        # Normalize role to lowercase for comparison
        role_lower = user_role.lower() if user_role else ""

        # Tenant admin can always create
        if role_lower == 'tenant_admin':
            return True, ""

        # Check if user is assigned as team_lead_id in any team (tenant database)
        try:
            result = await self.db.execute(
                text("""
                    SELECT COUNT(*) FROM teams
                    WHERE team_lead_id = :user_id AND is_active = true
                """),
                {"user_id": user_id}
            )
            is_team_lead = (result.scalar() or 0) > 0
            if is_team_lead:
                return True, ""
        except Exception as e:
            logger.error(f"Error checking team lead status: {e}")

        return False, "Only administrators and team leads can create channels"

    async def can_manage_channel(self, user_id: UUID, user_role: str, channel_id: UUID) -> bool:
        """Check if user can manage (edit/delete) a channel"""
        # Tenant admin can manage any channel
        if user_role == 'tenant_admin':
            return True

        # Check if user is channel creator or admin
        result = await self.db.execute(
            text("""
                SELECT created_by FROM chat_channels WHERE id = :channel_id
            """),
            {"channel_id": channel_id}
        )
        row = result.fetchone()
        if row and row[0] == user_id:
            return True

        # Check if user is channel admin
        result = await self.db.execute(
            text("""
                SELECT role FROM chat_channel_members
                WHERE channel_id = :channel_id AND user_id = :user_id
            """),
            {"channel_id": channel_id, "user_id": user_id}
        )
        row = result.fetchone()
        if row and row[0] == 'admin':
            return True

        return False

    async def is_channel_member(self, user_id: UUID, channel_id: UUID) -> bool:
        """Check if user is a member of the channel"""
        result = await self.db.execute(
            text("""
                SELECT 1 FROM chat_channel_members
                WHERE channel_id = :channel_id AND user_id = :user_id
            """),
            {"channel_id": channel_id, "user_id": user_id}
        )
        return result.fetchone() is not None

    # =========================================================================
    # Channel Operations
    # =========================================================================

    async def create_channel(
        self,
        tenant_id: UUID,
        user_id: UUID,
        request: CreateChannelRequest
    ) -> ChannelResponse:
        """Create a new channel"""
        # Create channel
        result = await self.db.execute(
            text("""
                INSERT INTO chat_channels (tenant_id, name, description, type, is_private, created_by)
                VALUES (:tenant_id, :name, :description, :type, :is_private, :created_by)
                RETURNING id, name, description, type, is_private, created_by, is_active, created_at, updated_at
            """),
            {
                "tenant_id": tenant_id,
                "name": request.name,
                "description": request.description,
                "type": request.type,
                "is_private": request.is_private,
                "created_by": user_id,
            }
        )
        row = result.fetchone()
        channel_id = row[0]

        # Add creator as admin member
        await self.db.execute(
            text("""
                INSERT INTO chat_channel_members (channel_id, user_id, role)
                VALUES (:channel_id, :user_id, 'admin')
            """),
            {"channel_id": channel_id, "user_id": user_id}
        )

        # Add other members if provided
        if request.member_ids:
            for member_id in request.member_ids:
                if member_id != user_id:  # Don't add creator twice
                    await self.db.execute(
                        text("""
                            INSERT INTO chat_channel_members (channel_id, user_id, role)
                            VALUES (:channel_id, :user_id, 'member')
                            ON CONFLICT (channel_id, user_id) DO NOTHING
                        """),
                        {"channel_id": channel_id, "user_id": member_id}
                    )

        await self.db.commit()

        # Return full channel response
        return await self.get_channel(channel_id, user_id)

    async def get_channel(self, channel_id: UUID, user_id: UUID) -> Optional[ChannelResponse]:
        """Get channel details"""
        result = await self.db.execute(
            text("""
                SELECT
                    c.id, c.name, c.description, c.type, c.is_private,
                    c.created_by, c.is_active, c.created_at, c.updated_at,
                    u.full_name as created_by_name
                FROM chat_channels c
                LEFT JOIN users u ON c.created_by = u.id
                WHERE c.id = :channel_id AND c.is_active = true
            """),
            {"channel_id": channel_id}
        )
        row = result.fetchone()
        if not row:
            return None

        # Get members
        members = await self._get_channel_members(channel_id)

        # Get unread count for user
        unread_count = await self._get_unread_count(channel_id, user_id)

        # Get last message
        last_msg = await self._get_last_message(channel_id)

        channel_name = row[1]
        channel_type = row[3]

        # For DM channels, use the other participant's name as the channel name
        if channel_type == 'direct':
            # Find the other participant (not the current user)
            other_members = [m for m in members if m.user_id != user_id]
            if other_members:
                channel_name = other_members[0].name
                # Reorder members so the other person is first (for display)
                members = other_members + [m for m in members if m.user_id == user_id]
            else:
                # If no other member found, try to get current user's name
                current_members = [m for m in members if m.user_id == user_id]
                if current_members:
                    channel_name = current_members[0].name

        return ChannelResponse(
            id=row[0],
            name=channel_name,
            description=row[2],
            type=channel_type,
            is_private=row[4],
            created_by=row[5],
            is_active=row[6],
            created_at=row[7],
            updated_at=row[8],
            created_by_name=row[9],
            member_count=len(members),
            members=members,
            unread_count=unread_count,
            last_message=last_msg.get('content') if last_msg else None,
            last_message_by=last_msg.get('user_name') if last_msg else None,
            last_message_at=last_msg.get('created_at') if last_msg else None,
        )

    async def list_channels(self, tenant_id: UUID, user_id: UUID) -> ChannelListResponse:
        """List all channels for user"""
        # Get channels user is a member of
        result = await self.db.execute(
            text("""
                SELECT DISTINCT c.id, c.type
                FROM chat_channels c
                JOIN chat_channel_members cm ON c.id = cm.channel_id
                WHERE c.tenant_id = :tenant_id
                    AND c.is_active = true
                    AND cm.user_id = :user_id
                ORDER BY c.type, c.id
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        rows = result.fetchall()

        channels = []
        direct_messages = []
        total_unread = 0

        for row in rows:
            channel = await self.get_channel(row[0], user_id)
            if channel:
                total_unread += channel.unread_count
                if channel.type == 'direct':
                    direct_messages.append(channel)
                else:
                    channels.append(channel)

        # Also get public channels user is not a member of
        result = await self.db.execute(
            text("""
                SELECT c.id
                FROM chat_channels c
                WHERE c.tenant_id = :tenant_id
                    AND c.is_active = true
                    AND c.is_private = false
                    AND c.type = 'channel'
                    AND c.id NOT IN (
                        SELECT channel_id FROM chat_channel_members WHERE user_id = :user_id
                    )
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        public_channels = result.fetchall()
        for row in public_channels:
            channel = await self.get_channel(row[0], user_id)
            if channel:
                channels.append(channel)

        return ChannelListResponse(
            channels=channels,
            direct_messages=direct_messages,
            total_unread=total_unread
        )

    async def update_channel(
        self,
        channel_id: UUID,
        request: UpdateChannelRequest
    ) -> Optional[ChannelResponse]:
        """Update a channel"""
        updates = []
        params = {"channel_id": channel_id}

        if request.name is not None:
            updates.append("name = :name")
            params["name"] = request.name
        if request.description is not None:
            updates.append("description = :description")
            params["description"] = request.description
        if request.is_private is not None:
            updates.append("is_private = :is_private")
            params["is_private"] = request.is_private

        if updates:
            updates.append("updated_at = now()")
            await self.db.execute(
                text(f"""
                    UPDATE chat_channels
                    SET {', '.join(updates)}
                    WHERE id = :channel_id
                """),
                params
            )
            await self.db.commit()

        return await self.get_channel(channel_id, UUID('00000000-0000-0000-0000-000000000000'))

    async def delete_channel(self, channel_id: UUID) -> bool:
        """Soft delete a channel"""
        await self.db.execute(
            text("""
                UPDATE chat_channels
                SET is_active = false, updated_at = now()
                WHERE id = :channel_id
            """),
            {"channel_id": channel_id}
        )
        await self.db.commit()
        return True

    # =========================================================================
    # Message Operations
    # =========================================================================

    async def create_message(
        self,
        channel_id: UUID,
        user_id: UUID,
        request: CreateMessageRequest
    ) -> MessageResponse:
        """Create a new message"""
        result = await self.db.execute(
            text("""
                INSERT INTO chat_messages (channel_id, user_id, content, message_type, reply_to_id, metadata)
                VALUES (:channel_id, :user_id, :content, :message_type, :reply_to_id, :metadata)
                RETURNING id, channel_id, user_id, content, message_type, reply_to_id,
                          is_pinned, is_edited, is_deleted, metadata, created_at, updated_at
            """),
            {
                "channel_id": channel_id,
                "user_id": user_id,
                "content": request.content,
                "message_type": request.message_type,
                "reply_to_id": request.reply_to_id,
                "message_metadata": request.metadata,  # Note: renamed from 'metadata' to avoid SQLAlchemy conflict
            }
        )
        row = result.fetchone()
        await self.db.commit()

        return await self.get_message(row[0])

    async def get_message(self, message_id: UUID) -> Optional[MessageResponse]:
        """Get a single message"""
        result = await self.db.execute(
            text("""
                SELECT
                    m.id, m.channel_id, m.user_id, m.content, m.message_type,
                    m.reply_to_id, m.is_pinned, m.is_edited, m.is_deleted,
                    m.message_metadata, m.created_at, m.updated_at,
                    u.full_name as user_name
                FROM chat_messages m
                LEFT JOIN users u ON m.user_id = u.id
                WHERE m.id = :message_id
            """),
            {"message_id": message_id}
        )
        row = result.fetchone()
        if not row:
            return None

        # Get reactions
        reactions = await self._get_message_reactions(message_id)

        # Get reply preview if exists
        reply_preview = None
        if row[5]:  # reply_to_id
            reply_result = await self.db.execute(
                text("SELECT content FROM chat_messages WHERE id = :id"),
                {"id": row[5]}
            )
            reply_row = reply_result.fetchone()
            if reply_row:
                reply_preview = reply_row[0][:100] + "..." if len(reply_row[0]) > 100 else reply_row[0]

        user_name = row[12] or "Unknown"
        initials = "".join([n[0].upper() for n in user_name.split()[:2]]) if user_name else "?"

        return MessageResponse(
            id=row[0],
            channel_id=row[1],
            user_id=row[2],
            content=row[3] if not row[8] else "[Message deleted]",
            message_type=row[4],
            reply_to_id=row[5],
            reply_to_preview=reply_preview,
            is_pinned=row[6],
            is_edited=row[7],
            is_deleted=row[8],
            metadata=row[9],
            created_at=row[10],
            updated_at=row[11],
            user_name=user_name,
            user_initials=initials,
            reactions=reactions,
        )

    async def list_messages(
        self,
        channel_id: UUID,
        limit: int = 50,
        before: Optional[datetime] = None
    ) -> MessageListResponse:
        """List messages in a channel with pagination"""
        params = {"channel_id": channel_id, "limit": limit + 1}
        where_clause = "WHERE m.channel_id = :channel_id"

        if before:
            where_clause += " AND m.created_at < :before"
            params["before"] = before

        result = await self.db.execute(
            text(f"""
                SELECT m.id
                FROM chat_messages m
                {where_clause}
                ORDER BY m.created_at DESC
                LIMIT :limit
            """),
            params
        )
        rows = result.fetchall()

        has_more = len(rows) > limit
        message_ids = [row[0] for row in rows[:limit]]

        messages = []
        for msg_id in reversed(message_ids):  # Reverse to get chronological order
            msg = await self.get_message(msg_id)
            if msg:
                messages.append(msg)

        # Get total count
        count_result = await self.db.execute(
            text("SELECT COUNT(*) FROM chat_messages WHERE channel_id = :channel_id"),
            {"channel_id": channel_id}
        )
        total = count_result.scalar() or 0

        return MessageListResponse(
            messages=messages,
            has_more=has_more,
            total=total
        )

    async def update_message(
        self,
        message_id: UUID,
        user_id: UUID,
        request: UpdateMessageRequest
    ) -> Optional[MessageResponse]:
        """Update a message (only owner can update)"""
        # Verify ownership
        result = await self.db.execute(
            text("SELECT user_id FROM chat_messages WHERE id = :id"),
            {"id": message_id}
        )
        row = result.fetchone()
        if not row or row[0] != user_id:
            return None

        await self.db.execute(
            text("""
                UPDATE chat_messages
                SET content = :content, is_edited = true, updated_at = now()
                WHERE id = :message_id
            """),
            {"message_id": message_id, "content": request.content}
        )
        await self.db.commit()

        return await self.get_message(message_id)

    async def delete_message(self, message_id: UUID, user_id: UUID, user_role: str) -> bool:
        """Soft delete a message (owner or admin can delete)"""
        # Check if user is owner or admin
        result = await self.db.execute(
            text("SELECT user_id, channel_id FROM chat_messages WHERE id = :id"),
            {"id": message_id}
        )
        row = result.fetchone()
        if not row:
            return False

        if row[0] != user_id and user_role != 'tenant_admin':
            # Check if user is channel admin
            admin_result = await self.db.execute(
                text("""
                    SELECT 1 FROM chat_channel_members
                    WHERE channel_id = :channel_id AND user_id = :user_id AND role = 'admin'
                """),
                {"channel_id": row[1], "user_id": user_id}
            )
            if not admin_result.fetchone():
                return False

        await self.db.execute(
            text("""
                UPDATE chat_messages
                SET is_deleted = true, updated_at = now()
                WHERE id = :message_id
            """),
            {"message_id": message_id}
        )
        await self.db.commit()
        return True

    async def pin_message(self, message_id: UUID, pinned: bool) -> bool:
        """Pin or unpin a message"""
        await self.db.execute(
            text("""
                UPDATE chat_messages
                SET is_pinned = :pinned, updated_at = now()
                WHERE id = :message_id
            """),
            {"message_id": message_id, "pinned": pinned}
        )
        await self.db.commit()
        return True

    # =========================================================================
    # Reaction Operations
    # =========================================================================

    async def add_reaction(self, message_id: UUID, user_id: UUID, emoji: str) -> bool:
        """Add a reaction to a message"""
        try:
            await self.db.execute(
                text("""
                    INSERT INTO chat_message_reactions (message_id, user_id, emoji)
                    VALUES (:message_id, :user_id, :emoji)
                    ON CONFLICT (message_id, user_id, emoji) DO NOTHING
                """),
                {"message_id": message_id, "user_id": user_id, "emoji": emoji}
            )
            await self.db.commit()
            return True
        except Exception as e:
            logger.error(f"Error adding reaction: {e}")
            return False

    async def remove_reaction(self, message_id: UUID, user_id: UUID, emoji: str) -> bool:
        """Remove a reaction from a message"""
        await self.db.execute(
            text("""
                DELETE FROM chat_message_reactions
                WHERE message_id = :message_id AND user_id = :user_id AND emoji = :emoji
            """),
            {"message_id": message_id, "user_id": user_id, "emoji": emoji}
        )
        await self.db.commit()
        return True

    # =========================================================================
    # Member Operations
    # =========================================================================

    async def add_members(self, channel_id: UUID, user_ids: List[UUID]) -> bool:
        """Add members to a channel"""
        for user_id in user_ids:
            await self.db.execute(
                text("""
                    INSERT INTO chat_channel_members (channel_id, user_id, role)
                    VALUES (:channel_id, :user_id, 'member')
                    ON CONFLICT (channel_id, user_id) DO NOTHING
                """),
                {"channel_id": channel_id, "user_id": user_id}
            )
        await self.db.commit()
        return True

    async def remove_member(self, channel_id: UUID, user_id: UUID) -> bool:
        """Remove a member from a channel"""
        await self.db.execute(
            text("""
                DELETE FROM chat_channel_members
                WHERE channel_id = :channel_id AND user_id = :user_id
            """),
            {"channel_id": channel_id, "user_id": user_id}
        )
        await self.db.commit()
        return True

    async def update_member_role(self, channel_id: UUID, user_id: UUID, role: str) -> bool:
        """Update a member's role in a channel"""
        await self.db.execute(
            text("""
                UPDATE chat_channel_members
                SET role = :role
                WHERE channel_id = :channel_id AND user_id = :user_id
            """),
            {"channel_id": channel_id, "user_id": user_id, "role": role}
        )
        await self.db.commit()
        return True

    async def mark_as_read(self, channel_id: UUID, user_id: UUID) -> bool:
        """Mark channel as read for user"""
        await self.db.execute(
            text("""
                UPDATE chat_channel_members
                SET last_read_at = now()
                WHERE channel_id = :channel_id AND user_id = :user_id
            """),
            {"channel_id": channel_id, "user_id": user_id}
        )
        await self.db.commit()
        return True

    # =========================================================================
    # Helper Methods
    # =========================================================================

    async def _get_channel_members(self, channel_id: UUID) -> List[ChannelMemberInfo]:
        """Get members of a channel"""
        result = await self.db.execute(
            text("""
                SELECT
                    cm.id, cm.user_id, cm.role, cm.joined_at,
                    u.full_name, u.email
                FROM chat_channel_members cm
                LEFT JOIN users u ON cm.user_id = u.id
                WHERE cm.channel_id = :channel_id
                ORDER BY cm.role DESC, u.full_name
            """),
            {"channel_id": channel_id}
        )
        rows = result.fetchall()

        members = []
        for row in rows:
            name = row[4] or "Unknown"
            initials = "".join([n[0].upper() for n in name.split()[:2]]) if name and name != "Unknown" else "?"
            members.append(ChannelMemberInfo(
                id=row[0],
                user_id=row[1],
                role=row[2],
                joined_at=row[3],
                name=name,
                email=row[5] or "",
                initials=initials,
                is_online=False,  # TODO: Implement presence
            ))
        return members

    async def _get_unread_count(self, channel_id: UUID, user_id: UUID) -> int:
        """Get unread message count for user in channel (excludes user's own messages)"""
        result = await self.db.execute(
            text("""
                SELECT
                    (SELECT COUNT(*) FROM chat_messages
                     WHERE channel_id = :channel_id
                       AND user_id != :user_id
                       AND created_at > COALESCE(
                           (SELECT last_read_at FROM chat_channel_members
                            WHERE channel_id = :channel_id AND user_id = :user_id),
                           '1970-01-01'
                       )
                    )
            """),
            {"channel_id": channel_id, "user_id": user_id}
        )
        return result.scalar() or 0

    async def _get_last_message(self, channel_id: UUID) -> Optional[Dict]:
        """Get the last message in a channel"""
        result = await self.db.execute(
            text("""
                SELECT m.content, m.created_at, u.full_name
                FROM chat_messages m
                LEFT JOIN users u ON m.user_id = u.id
                WHERE m.channel_id = :channel_id AND m.is_deleted = false
                ORDER BY m.created_at DESC
                LIMIT 1
            """),
            {"channel_id": channel_id}
        )
        row = result.fetchone()
        if row:
            return {
                "content": row[0][:50] + "..." if len(row[0]) > 50 else row[0],
                "created_at": row[1],
                "user_name": row[2] or "Unknown"
            }
        return None

    async def _get_message_reactions(self, message_id: UUID) -> List[ReactionInfo]:
        """Get reactions for a message"""
        result = await self.db.execute(
            text("""
                SELECT r.emoji, u.full_name, r.user_id
                FROM chat_message_reactions r
                LEFT JOIN users u ON r.user_id = u.id
                WHERE r.message_id = :message_id
                ORDER BY r.emoji, r.created_at
            """),
            {"message_id": message_id}
        )
        rows = result.fetchall()

        # Group by emoji
        reactions_map: Dict[str, ReactionInfo] = {}
        for row in rows:
            emoji = row[0]
            if emoji not in reactions_map:
                reactions_map[emoji] = ReactionInfo(
                    emoji=emoji,
                    count=0,
                    users=[],
                    user_ids=[]
                )
            reactions_map[emoji].count += 1
            reactions_map[emoji].users.append(row[1] or "Unknown")
            reactions_map[emoji].user_ids.append(row[2])

        return list(reactions_map.values())


# Singleton instance for WebSocket manager
chat_service_instance: Optional[ChatService] = None
