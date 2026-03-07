"""
WebSocket Router

Handles WebSocket connections for real-time notifications.
"""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, Query
from starlette.websockets import WebSocketState
from app.services.websocket_manager import ws_manager
from app.dependencies import get_current_user_ws
import json
import asyncio

router = APIRouter()


@router.websocket("/ws/notifications")
async def websocket_notifications(
    websocket: WebSocket,
    token: str = Query(..., description="JWT token for authentication"),
):
    """
    WebSocket endpoint for real-time notifications.

    Connect with: ws://localhost:8001/api/v1/ws/notifications?token=<jwt_token>

    Messages sent to client:
    - {"type": "new_notification", "data": {...}} - New notification received
    - {"type": "notification_count", "data": {"unread_count": N}} - Updated count
    - {"type": "connected", "data": {"message": "..."}} - Connection confirmed
    - {"type": "pong"} - Response to ping (keepalive)
    """
    user_id = None
    tenant_id = None

    try:
        # Accept the connection first (required before sending close code)
        await websocket.accept()

        # Authenticate the WebSocket connection
        user = await get_current_user_ws(token)
        if not user:
            print(f"[WebSocket] Authentication failed for token")
            await websocket.close(code=4001, reason="Authentication failed")
            return

        user_id = str(user.id)
        tenant_id = str(user.tenant_id)
        print(f"[WebSocket] User {user_id} authenticated")

        # Register the connection (already accepted)
        await ws_manager.register(websocket, user_id, tenant_id)

        # Send connection confirmation
        try:
            if websocket.client_state == WebSocketState.CONNECTED:
                await websocket.send_json({
                    "type": "connected",
                    "data": {"message": "WebSocket connected for real-time notifications"}
                })
        except Exception as e:
            print(f"[WebSocket] Failed to send connection confirmation to user {user_id}: {e}")
            # Client already disconnected, cleanup will happen in finally block
            raise WebSocketDisconnect

        # Keep connection alive and handle incoming messages
        while True:
            try:
                # Use receive() to handle all message types including disconnect
                message = await websocket.receive()

                if message["type"] == "websocket.disconnect":
                    close_code = message.get("code", "unknown")
                    print(f"[WebSocket] Received disconnect from user {user_id} — close code: {close_code}")
                    break

                if message["type"] == "websocket.receive":
                    data = message.get("text", "")
                    if data:
                        try:
                            parsed = json.loads(data)
                            if parsed.get("type") == "ping":
                                if websocket.client_state == WebSocketState.CONNECTED:
                                    try:
                                        await websocket.send_json({"type": "pong"})
                                    except Exception as e:
                                        print(f"[WebSocket] Failed to send pong to user {user_id}: {e}")
                                        break
                        except json.JSONDecodeError:
                            pass

            except WebSocketDisconnect:
                print(f"[WebSocket] WebSocketDisconnect for user {user_id}")
                break
            except Exception as e:
                print(f"[WebSocket] Error in message loop for user {user_id}: {e}")
                break

    except WebSocketDisconnect:
        print(f"[WebSocket] Connection closed for user {user_id}")
    except Exception as e:
        print(f"[WebSocket] Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        if user_id:
            await ws_manager.disconnect(websocket, user_id, tenant_id)
            print(f"[WebSocket] Cleaned up connection for user {user_id}")
