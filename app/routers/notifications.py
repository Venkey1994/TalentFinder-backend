"""
Notification API Router
"""
from typing import Optional, List
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_tenant_db, get_current_user, CurrentUser
from app.services.notification import NotificationService
from app.schemas.notification import (
    NotificationListResponse,
    NotificationCountResponse,
    MarkReadRequest,
    MarkReadResponse,
    CreateNotificationRequest,
    WelcomeNotificationRequest,
    CheckStatusRequest,
)
from app.services.websocket_manager import ws_manager

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=NotificationListResponse)
async def list_notifications(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    unread_only: bool = Query(False),
    category: Optional[str] = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get notifications for the current user.

    - **limit**: Maximum number of notifications to return (1-100)
    - **offset**: Number of notifications to skip for pagination
    - **unread_only**: If true, only return unread notifications
    - **category**: Filter by category (resume, assessment, candidate, team, system, billing, job)
    """
    service = NotificationService(db)
    return await service.get_notifications(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
        unread_only=unread_only,
        category=category,
    )


@router.get("/count", response_model=NotificationCountResponse)
async def get_notification_counts(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get notification count summary for the current user.

    Returns total count, unread count, and counts by category.
    """
    service = NotificationService(db)
    return await service.get_notification_counts(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )


@router.post("/mark-read", response_model=MarkReadResponse)
async def mark_notifications_read(
    request: MarkReadRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Mark specific notifications as read.

    - **notification_ids**: List of notification IDs to mark as read
    """
    service = NotificationService(db)
    marked_count, unread_remaining = await service.mark_as_read(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        notification_ids=request.notification_ids,
    )
    return MarkReadResponse(
        marked_count=marked_count,
        unread_remaining=unread_remaining,
    )


@router.post("/mark-all-read")
async def mark_all_notifications_read(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Mark all notifications as read for the current user.
    """
    service = NotificationService(db)
    marked_count = await service.mark_all_as_read(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )
    return {
        "marked_count": marked_count,
        "message": f"Marked {marked_count} notifications as read",
    }


@router.delete("/{notification_id}")
async def delete_notification(
    notification_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a specific notification.
    """
    service = NotificationService(db)
    deleted = await service.delete_notification(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        notification_id=notification_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    return {"message": "Notification deleted"}


@router.post("/welcome")
async def ensure_welcome_notification(
    request: WelcomeNotificationRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Ensure welcome notification exists for the current user (idempotent).
    Called by the frontend on first dashboard login after signup.
    Returns { status: "created" } or { status: "already_exists" }.
    """
    service = NotificationService(db)
    notification_id = await service.ensure_welcome_notification(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        request=request,
    )
    if notification_id:
        # Broadcast via WebSocket for real-time bell icon update
        await ws_manager.broadcast_notification(
            user_id=str(current_user.id),
            notification_data={
                "id": str(notification_id),
                "title": "Welcome to TalentFlow!",
                "type": "success",
                "category": "system",
            }
        )
        return {"status": "created", "id": str(notification_id)}
    return {"status": "already_exists"}


@router.post("/check-status")
async def check_status_notifications(
    request: CheckStatusRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check subscription and quota status, create notifications as needed (idempotent).
    Handles: pre-expiry warnings, expired alerts, quota exhausted, quota low.
    Called by the frontend on each dashboard session.
    """
    service = NotificationService(db)
    created = await service.check_status_notifications(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        request=request,
    )
    # Broadcast via WebSocket for each created notification
    for notif in created:
        await ws_manager.broadcast_notification(
            user_id=str(current_user.id),
            notification_data={
                "id": notif["id"],
                "type": "warning" if "low" in notif["type"] or "pre_expiry" in notif["type"] else "error",
                "category": "billing",
            }
        )
    return {"status": "ok", "created": created, "count": len(created)}


# Admin endpoint for creating notifications (internal use)
@router.post("/create", include_in_schema=False)
async def create_notification(
    request: CreateNotificationRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a notification (admin/system use only).
    Typically called from other services, not directly by users.
    """
    # Only tenant_admin can create notifications for others
    if current_user.role != 'tenant_admin' and request.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot create notifications for other users",
        )

    service = NotificationService(db)
    notification_id = await service.create_notification(
        tenant_id=current_user.tenant_id,
        user_id=request.user_id,
        title=request.title,
        message=request.message,
        type=request.type.value,
        category=request.category.value,
        action_label=request.action_label,
        action_url=request.action_url,
        entity_type=request.entity_type,
        entity_id=request.entity_id,
        extra_data=request.extra_data,
        expires_at=request.expires_at,
    )
    return {"id": notification_id, "message": "Notification created"}
