"""
WebSocket Connection Manager

Manages WebSocket connections for real-time notifications.
Each user can have multiple connections (multiple tabs/devices).
"""
from fastapi import WebSocket
from starlette.websockets import WebSocketState
from typing import Dict, List, Set
from uuid import UUID
import json
import asyncio


class ConnectionManager:
    """Manages WebSocket connections for all users."""

    def __init__(self):
        # Map of user_id -> set of WebSocket connections
        self._connections: Dict[str, Set[WebSocket]] = {}
        # Map of tenant_id -> set of user_ids (for tenant-wide broadcasts)
        self._tenant_users: Dict[str, Set[str]] = {}
        # Lock for thread-safe operations
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, user_id: str, tenant_id: str):
        """Accept and register a new WebSocket connection for a user."""
        await websocket.accept()
        await self.register(websocket, user_id, tenant_id)

    async def register(self, websocket: WebSocket, user_id: str, tenant_id: str):
        """Register an already-accepted WebSocket connection for a user."""
        async with self._lock:
            if user_id not in self._connections:
                self._connections[user_id] = set()
            self._connections[user_id].add(websocket)
            if tenant_id not in self._tenant_users:
                self._tenant_users[tenant_id] = set()
            self._tenant_users[tenant_id].add(user_id)
        print(f"[WebSocket] User {user_id} connected. Total connections for user: {len(self._connections[user_id])}")

    async def disconnect(self, websocket: WebSocket, user_id: str, tenant_id: str = None):
        """Remove a WebSocket connection for a user."""
        async with self._lock:
            if user_id in self._connections:
                self._connections[user_id].discard(websocket)
                if not self._connections[user_id]:
                    del self._connections[user_id]
                    # Remove from tenant mapping when user has no more connections
                    if tenant_id and tenant_id in self._tenant_users:
                        self._tenant_users[tenant_id].discard(user_id)
                        if not self._tenant_users[tenant_id]:
                            del self._tenant_users[tenant_id]
        print(f"[WebSocket] User {user_id} disconnected.")

    async def send_to_user(self, user_id: str, message: dict):
        """Send a message to all connections of a specific user."""
        if user_id not in self._connections:
            print(f"[WebSocket] User {user_id} not connected, skipping notification")
            return

        dead_connections = set()
        for websocket in self._connections[user_id]:
            try:
                # Check if WebSocket is still connected before sending
                if websocket.client_state == WebSocketState.CONNECTED:
                    await websocket.send_json(message)
                    print(f"[WebSocket] Sent message to user {user_id}: {message.get('type')}")
                else:
                    print(f"[WebSocket] WebSocket for user {user_id} is not connected (state: {websocket.client_state})")
                    dead_connections.add(websocket)
            except Exception as e:
                print(f"[WebSocket] Failed to send to user {user_id}: {e}")
                dead_connections.add(websocket)

        # Clean up dead connections
        if dead_connections:
            async with self._lock:
                for ws in dead_connections:
                    self._connections[user_id].discard(ws)
                if user_id in self._connections and not self._connections[user_id]:
                    del self._connections[user_id]

    async def send_to_users(self, user_ids: List[str], message: dict):
        """Send a message to multiple users."""
        for user_id in user_ids:
            await self.send_to_user(user_id, message)

    async def send_to_tenant(self, tenant_id: str, message: dict):
        """Send a message to all connected users of a tenant."""
        user_ids = list(self._tenant_users.get(tenant_id, set()))
        if not user_ids:
            print(f"[WebSocket] No connected users for tenant {tenant_id}, skipping")
            return
        print(f"[WebSocket] Sending '{message.get('type')}' to {len(user_ids)} user(s) in tenant {tenant_id}")
        await self.send_to_users(user_ids, message)

    async def broadcast_notification(self, user_id: str, notification_data: dict):
        """Broadcast a new notification to a user."""
        message = {
            "type": "new_notification",
            "data": notification_data
        }
        await self.send_to_user(user_id, message)

    async def broadcast_notification_count(self, user_id: str, count: int):
        """Broadcast updated notification count to a user."""
        message = {
            "type": "notification_count",
            "data": {"unread_count": count}
        }
        await self.send_to_user(user_id, message)

    async def broadcast_permissions_updated(self, user_id: str):
        """Tell a user's browser to immediately re-fetch permissions (no logout needed)."""
        await self.send_to_user(user_id, {"type": "permissions_updated"})

    def get_connected_users(self) -> List[str]:
        """Get list of all connected user IDs."""
        return list(self._connections.keys())

    def is_user_connected(self, user_id: str) -> bool:
        """Check if a user has any active connections."""
        return user_id in self._connections and len(self._connections[user_id]) > 0


# Global instance
ws_manager = ConnectionManager()
