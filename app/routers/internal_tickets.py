"""
Internal Support Tickets Router

Handles tickets raised by internal users (non-admin) to their tenant_admin.
Different from external support tickets which go to the control plane super admin.

Access control:
- Non-admin users: Can create tickets, view their own tickets, add responses
- tenant_admin: Can view all team tickets, assign, change status, close tickets
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, desc, and_, text
from typing import Optional, List
from uuid import UUID
from datetime import datetime
import uuid as uuid_module
import math
import json

from app.database import get_db
from app.dependencies import get_current_user, get_tenant_db, CurrentUser
from app.models.internal_ticket import InternalSupportTicket, InternalTicketResponse as InternalTicketResponseModel
from app.schemas.internal_ticket import (
    InternalTicketResponse,
    InternalTicketListResponse,
    InternalTicketStatsResponse,
    InternalTicketAdminStatsResponse,
    InternalTicketResponseItem,
    UserInfo,
    CreateInternalTicketRequest,
    UpdateInternalTicketRequest,
    CreateInternalTicketResponseRequest,
    InternalTicketStatus,
    InternalTicketPriority,
    InternalTicketCategory,
)
from app.services.notification import NotificationService
from app.services.websocket_manager import ws_manager

router = APIRouter()


# =============================================================================
# NOTIFICATION HELPERS
# =============================================================================

async def notify_admins_new_ticket(
    tenant_db: AsyncSession,
    tenant_id: UUID,
    ticket: InternalSupportTicket,
    creator_name: str,
):
    """
    Notify all tenant_admins when a new internal ticket is created.
    """
    try:
        print(f"[INTERNAL TICKETS] === NEW TICKET NOTIFICATION ===")
        print(f"[INTERNAL TICKETS] Starting notification for new ticket {ticket.ticket_number}")
        print(f"[INTERNAL TICKETS] Tenant ID: {tenant_id}")
        print(f"[INTERNAL TICKETS] Creator: {creator_name}")

        # Test database connection
        test_result = await tenant_db.execute(text("SELECT 1"))
        print(f"[INTERNAL TICKETS] Database connection OK: {test_result.scalar()}")

        # Find all tenant_admins
        result = await tenant_db.execute(
            text("""
                SELECT id FROM users
                WHERE role = 'tenant_admin' AND is_active = true
            """)
        )
        rows = result.fetchall()
        admin_ids = [row[0] for row in rows]

        print(f"[INTERNAL TICKETS] Found {len(admin_ids)} admin(s) to notify")

        if not admin_ids:
            print(f"[INTERNAL TICKETS] No active admins found for tenant {tenant_id}")
            return

        for admin_id in admin_ids:
            try:
                # Insert notification directly
                await tenant_db.execute(
                    text("""
                        INSERT INTO notifications (
                            tenant_id, user_id, type, category, title, message,
                            action_label, action_url, entity_type, entity_id, extra_data
                        ) VALUES (
                            :tenant_id, :user_id, :type, :category, :title, :message,
                            :action_label, :action_url, :entity_type, :entity_id, CAST(:extra_data AS jsonb)
                        )
                    """),
                    {
                        "tenant_id": tenant_id,
                        "user_id": admin_id,
                        "type": "info",
                        "category": "team",
                        "title": "New Team Support Request",
                        "message": f"{creator_name} submitted a help request: {ticket.title}",
                        "action_label": "View Request",
                        "action_url": f"/organization/internal-tickets?ticket={ticket.id}",
                        "entity_type": "internal_ticket",
                        "entity_id": ticket.id,
                        "extra_data": json.dumps({"ticket_number": ticket.ticket_number, "category": ticket.category, "priority": ticket.priority}),
                    }
                )
                print(f"[INTERNAL TICKETS] Created notification for admin {admin_id}")
            except Exception as insert_err:
                print(f"[INTERNAL TICKETS] Failed to create notification for admin {admin_id}: {insert_err}")

        await tenant_db.commit()
        print(f"[INTERNAL TICKETS] Commit successful for admin notifications")

        # Verify notifications were created
        verify_result = await tenant_db.execute(
            text("""
                SELECT COUNT(*) FROM notifications
                WHERE entity_id = :entity_id AND entity_type = 'internal_ticket'
            """),
            {"entity_id": ticket.id}
        )
        count = verify_result.scalar()
        print(f"[INTERNAL TICKETS] VERIFIED: {count} notification(s) created for ticket {ticket.ticket_number}")

        # Broadcast via WebSocket for real-time updates
        for admin_id in admin_ids:
            await ws_manager.broadcast_notification(
                str(admin_id),
                {
                    "title": "New Team Support Request",
                    "message": f"{creator_name} submitted a help request: {ticket.title}",
                    "type": "info",
                    "action_url": f"/organization/internal-tickets?ticket={ticket.id}",
                    "ticket_number": ticket.ticket_number,
                }
            )
        print(f"[INTERNAL TICKETS] WebSocket broadcast sent to {len(admin_ids)} admin(s)")

        print(f"[INTERNAL TICKETS] Successfully notified {len(admin_ids)} admin(s) about ticket {ticket.ticket_number}")
    except Exception as e:
        print(f"[INTERNAL TICKETS] FAILED to notify admins: {e}")
        import traceback
        traceback.print_exc()


async def notify_user_admin_response(
    tenant_db: AsyncSession,
    tenant_id: UUID,
    ticket: InternalSupportTicket,
    admin_name: str,
):
    """
    Notify the ticket creator when an admin responds.
    """
    try:
        print(f"[INTERNAL TICKETS] === ADMIN RESPONSE NOTIFICATION ===")
        print(f"[INTERNAL TICKETS] Ticket ID: {ticket.id}")
        print(f"[INTERNAL TICKETS] Created By ID: {ticket.created_by_id}")
        print(f"[INTERNAL TICKETS] Tenant ID: {tenant_id}")
        print(f"[INTERNAL TICKETS] Admin Name: {admin_name}")
        await tenant_db.execute(
            text("""
                INSERT INTO notifications (
                    tenant_id, user_id, type, category, title, message,
                    action_label, action_url, entity_type, entity_id, extra_data
                ) VALUES (
                    :tenant_id, :user_id, :type, :category, :title, :message,
                    :action_label, :action_url, :entity_type, :entity_id, CAST(:extra_data AS jsonb)
                )
            """),
            {
                "tenant_id": tenant_id,
                "user_id": ticket.created_by_id,
                "type": "info",
                "category": "team",
                "title": "Admin Responded to Your Request",
                "message": f"{admin_name} replied to your help request: {ticket.title}",
                "action_label": "View Response",
                "action_url": f"/help-desk?ticket={ticket.id}",
                "entity_type": "internal_ticket",
                "entity_id": ticket.id,
                "extra_data": json.dumps({"ticket_number": ticket.ticket_number}),
            }
        )
        await tenant_db.commit()
        print(f"[INTERNAL TICKETS] Commit successful for admin response notification")

        # Verify notification was created
        verify_result = await tenant_db.execute(
            text("""
                SELECT id FROM notifications
                WHERE entity_id = :entity_id AND entity_type = 'internal_ticket' AND user_id = :user_id
                ORDER BY created_at DESC LIMIT 1
            """),
            {"entity_id": ticket.id, "user_id": ticket.created_by_id}
        )
        row = verify_result.fetchone()
        if row:
            print(f"[INTERNAL TICKETS] VERIFIED: Admin response notification created with ID {row[0]}")
        else:
            print(f"[INTERNAL TICKETS] WARNING: Could not verify admin response notification")

        # Broadcast via WebSocket for real-time updates
        await ws_manager.broadcast_notification(
            str(ticket.created_by_id),
            {
                "title": "Admin Responded to Your Request",
                "message": f"{admin_name} replied to your help request: {ticket.title}",
                "type": "info",
                "action_url": f"/help-desk?ticket={ticket.id}",
                "ticket_number": ticket.ticket_number,
            }
        )
        print(f"[INTERNAL TICKETS] WebSocket broadcast sent to user {ticket.created_by_id}")

        print(f"[INTERNAL TICKETS] Successfully notified user {ticket.created_by_id} about admin response")
    except Exception as e:
        print(f"[INTERNAL TICKETS] FAILED to notify user: {e}")
        import traceback
        traceback.print_exc()


async def notify_admins_user_response(
    tenant_db: AsyncSession,
    tenant_id: UUID,
    ticket: InternalSupportTicket,
    user_name: str,
):
    """
    Notify admin(s) when a user responds to their ticket.
    If ticket is assigned, notify the assigned admin. Otherwise notify all admins.
    """
    try:
        print(f"[INTERNAL TICKETS] === USER RESPONSE NOTIFICATION ===")
        print(f"[INTERNAL TICKETS] Ticket ID: {ticket.id}")
        print(f"[INTERNAL TICKETS] Assigned To: {ticket.assigned_to_id}")
        print(f"[INTERNAL TICKETS] User Name: {user_name}")

        admin_ids = []

        # If ticket is assigned, notify the assigned admin
        if ticket.assigned_to_id:
            admin_ids = [ticket.assigned_to_id]
            print(f"[INTERNAL TICKETS] Notifying assigned admin: {ticket.assigned_to_id}")
        else:
            # Otherwise notify all tenant_admins
            result = await tenant_db.execute(
                text("""
                    SELECT id FROM users
                    WHERE role = 'tenant_admin' AND is_active = true
                """)
            )
            rows = result.fetchall()
            admin_ids = [row[0] for row in rows]
            print(f"[INTERNAL TICKETS] Notifying all admins: {len(admin_ids)} admin(s)")

        if not admin_ids:
            print(f"[INTERNAL TICKETS] No admins to notify")
            return

        for admin_id in admin_ids:
            try:
                await tenant_db.execute(
                    text("""
                        INSERT INTO notifications (
                            tenant_id, user_id, type, category, title, message,
                            action_label, action_url, entity_type, entity_id, extra_data
                        ) VALUES (
                            :tenant_id, :user_id, :type, :category, :title, :message,
                            :action_label, :action_url, :entity_type, :entity_id, CAST(:extra_data AS jsonb)
                        )
                    """),
                    {
                        "tenant_id": tenant_id,
                        "user_id": admin_id,
                        "type": "info",
                        "category": "team",
                        "title": "New Reply on Support Request",
                        "message": f"{user_name} replied to their request: {ticket.title}",
                        "action_label": "View Request",
                        "action_url": f"/organization/internal-tickets?ticket={ticket.id}",
                        "entity_type": "internal_ticket",
                        "entity_id": ticket.id,
                        "extra_data": json.dumps({"ticket_number": ticket.ticket_number}),
                    }
                )
                print(f"[INTERNAL TICKETS] Created notification for admin {admin_id}")
            except Exception as insert_err:
                print(f"[INTERNAL TICKETS] Failed to create notification for admin {admin_id}: {insert_err}")

        await tenant_db.commit()

        # Broadcast via WebSocket for real-time updates
        for admin_id in admin_ids:
            await ws_manager.broadcast_notification(
                str(admin_id),
                {
                    "title": "New Reply on Support Request",
                    "message": f"{user_name} replied to their request: {ticket.title}",
                    "type": "info",
                    "action_url": f"/organization/internal-tickets?ticket={ticket.id}",
                    "ticket_number": ticket.ticket_number,
                }
            )
        print(f"[INTERNAL TICKETS] WebSocket broadcast sent to {len(admin_ids)} admin(s)")

        print(f"[INTERNAL TICKETS] Successfully notified admin(s) about user response")
    except Exception as e:
        print(f"[INTERNAL TICKETS] FAILED to notify admins about user response: {e}")
        import traceback
        traceback.print_exc()


async def notify_user_ticket_status_change(
    tenant_db: AsyncSession,
    tenant_id: UUID,
    ticket: InternalSupportTicket,
    new_status: str,
    admin_name: str,
):
    """
    Notify the ticket creator when ticket status changes.
    """
    try:
        print(f"[INTERNAL TICKETS] === STATUS CHANGE NOTIFICATION ===")
        print(f"[INTERNAL TICKETS] Ticket ID: {ticket.id}")
        print(f"[INTERNAL TICKETS] Ticket Number: {ticket.ticket_number}")
        print(f"[INTERNAL TICKETS] Created By ID: {ticket.created_by_id}")
        print(f"[INTERNAL TICKETS] Tenant ID: {tenant_id}")
        print(f"[INTERNAL TICKETS] New Status: {new_status}")
        print(f"[INTERNAL TICKETS] Admin Name: {admin_name}")

        status_messages = {
            "in-progress": f"{admin_name} is now working on your request",
            "resolved": f"Your request has been resolved by {admin_name}",
            "closed": f"Your request has been closed by {admin_name}",
            "open": f"Your request has been reopened by {admin_name}",
        }

        message = status_messages.get(new_status, f"Your request status changed to {new_status}")
        title = f"Request {new_status.replace('-', ' ').title()}"
        notif_type = "success" if new_status == "resolved" else "info"

        await tenant_db.execute(
            text("""
                INSERT INTO notifications (
                    tenant_id, user_id, type, category, title, message,
                    action_label, action_url, entity_type, entity_id, extra_data
                ) VALUES (
                    :tenant_id, :user_id, :type, :category, :title, :message,
                    :action_label, :action_url, :entity_type, :entity_id, CAST(:extra_data AS jsonb)
                )
            """),
            {
                "tenant_id": tenant_id,
                "user_id": ticket.created_by_id,
                "type": notif_type,
                "category": "team",
                "title": title,
                "message": f"{message}: {ticket.title}",
                "action_label": "View Request",
                "action_url": f"/help-desk?ticket={ticket.id}",
                "entity_type": "internal_ticket",
                "entity_id": ticket.id,
                "extra_data": json.dumps({"ticket_number": ticket.ticket_number, "status": new_status}),
            }
        )
        await tenant_db.commit()
        print(f"[INTERNAL TICKETS] Commit successful - notification inserted")

        # Verify the notification was created
        verify_result = await tenant_db.execute(
            text("""
                SELECT id, user_id, title, message FROM notifications
                WHERE entity_id = :entity_id AND entity_type = 'internal_ticket'
                ORDER BY created_at DESC LIMIT 1
            """),
            {"entity_id": ticket.id}
        )
        row = verify_result.fetchone()
        if row:
            print(f"[INTERNAL TICKETS] VERIFIED: Notification created with ID {row[0]} for user {row[1]}")
        else:
            print(f"[INTERNAL TICKETS] WARNING: Could not verify notification was created")

        # Broadcast via WebSocket for real-time updates
        await ws_manager.broadcast_notification(
            str(ticket.created_by_id),
            {
                "title": title,
                "message": f"{message}: {ticket.title}",
                "type": notif_type,
                "action_url": f"/help-desk?ticket={ticket.id}",
                "ticket_number": ticket.ticket_number,
                "status": new_status,
            }
        )
        print(f"[INTERNAL TICKETS] WebSocket broadcast sent to user {ticket.created_by_id}")

        print(f"[INTERNAL TICKETS] Successfully notified user about status change to {new_status}")
    except Exception as e:
        print(f"[INTERNAL TICKETS] FAILED to notify user about status change: {e}")
        import traceback
        traceback.print_exc()


def generate_ticket_number() -> str:
    """Generate a unique internal ticket number"""
    now = datetime.utcnow()
    return f"INT-{now.year}-{uuid_module.uuid4().hex[:6].upper()}"


def format_datetime(dt: datetime) -> str:
    """Format datetime to ISO string"""
    if dt:
        return dt.isoformat() + "Z"
    return ""


def ticket_to_response(
    ticket: InternalSupportTicket,
    responses: List[InternalTicketResponseModel] = None
) -> InternalTicketResponse:
    """Convert InternalSupportTicket model to response schema"""
    response_items = []
    if responses:
        for r in responses:
            response_items.append(InternalTicketResponseItem(
                id=str(r.id),
                user_id=str(r.user_id),
                user_name=r.user_name,
                user_role=r.user_role or "user",
                message=r.message,
                created_at=format_datetime(r.created_at),
            ))

    created_by = UserInfo(
        id=str(ticket.created_by_id),
        name=ticket.created_by_name or "Unknown",
        email=ticket.created_by_email,
    )

    assigned_to = None
    if ticket.assigned_to_id:
        assigned_to = UserInfo(
            id=str(ticket.assigned_to_id),
            name=ticket.assigned_to_name or "Admin",
        )

    return InternalTicketResponse(
        id=str(ticket.id),
        ticket_number=ticket.ticket_number,
        title=ticket.title,
        description=ticket.description,
        category=ticket.category,
        priority=ticket.priority,
        status=ticket.status,
        created_by=created_by,
        assigned_to=assigned_to,
        created_at=format_datetime(ticket.created_at),
        updated_at=format_datetime(ticket.updated_at),
        responses=response_items,
    )


# =============================================================================
# USER ENDPOINTS (for non-admin users)
# =============================================================================

@router.get("", response_model=InternalTicketListResponse)
async def list_my_tickets(
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List internal tickets.
    - Non-admin users: See only their own tickets
    - tenant_admin: See all team tickets
    """
    try:
        # Base query - filter by tenant
        query = select(InternalSupportTicket).where(
            InternalSupportTicket.tenant_id == current_user.tenant_id
        )

        # Non-admin users only see their own tickets
        if not current_user.is_tenant_admin:
            query = query.where(InternalSupportTicket.created_by_id == current_user.id)

        # Apply filters
        if status_filter and status_filter != "all":
            query = query.where(InternalSupportTicket.status == status_filter)
        if priority and priority != "all":
            query = query.where(InternalSupportTicket.priority == priority)
        if category and category != "all":
            query = query.where(InternalSupportTicket.category == category)
        if search:
            search_term = f"%{search}%"
            query = query.where(
                or_(
                    InternalSupportTicket.title.ilike(search_term),
                    InternalSupportTicket.ticket_number.ilike(search_term),
                    InternalSupportTicket.description.ilike(search_term),
                )
            )

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await db.execute(count_query)
        total = total_result.scalar() or 0

        # Apply pagination and ordering
        query = query.order_by(desc(InternalSupportTicket.updated_at))
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await db.execute(query)
        tickets = result.scalars().all()

        # Get responses for each ticket
        items = []
        for ticket in tickets:
            resp_result = await db.execute(
                select(InternalTicketResponseModel)
                .where(InternalTicketResponseModel.ticket_id == ticket.id)
                .order_by(InternalTicketResponseModel.created_at)
            )
            responses = resp_result.scalars().all()
            items.append(ticket_to_response(ticket, responses))

        total_pages = math.ceil(total / page_size) if total > 0 else 1

        return InternalTicketListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )
    except Exception as e:
        error_str = str(e).lower()
        print(f"[DEBUG] Error fetching internal tickets: {e}")
        if "internal_support_tickets" in error_str and ("does not exist" in error_str or "relation" in error_str):
            return InternalTicketListResponse(
                items=[],
                total=0,
                page=page,
                page_size=page_size,
                total_pages=1,
            )
        raise


@router.get("/stats", response_model=InternalTicketStatsResponse)
async def get_my_ticket_stats(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get ticket statistics.
    - Non-admin users: Stats for their own tickets
    - tenant_admin: Stats for all team tickets
    """
    try:
        # Base filter
        base_filter = [InternalSupportTicket.tenant_id == current_user.tenant_id]
        if not current_user.is_tenant_admin:
            base_filter.append(InternalSupportTicket.created_by_id == current_user.id)

        # Count by status
        open_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "open")
            )
        )
        open_count = open_result.scalar() or 0

        in_progress_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "in-progress")
            )
        )
        in_progress_count = in_progress_result.scalar() or 0

        resolved_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "resolved")
            )
        )
        resolved_count = resolved_result.scalar() or 0

        closed_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "closed")
            )
        )
        closed_count = closed_result.scalar() or 0

        total = open_count + in_progress_count + resolved_count + closed_count

        return InternalTicketStatsResponse(
            open_tickets=open_count,
            in_progress_tickets=in_progress_count,
            resolved_tickets=resolved_count,
            closed_tickets=closed_count,
            total_tickets=total,
        )
    except Exception as e:
        error_str = str(e).lower()
        print(f"[DEBUG] Error fetching internal ticket stats: {e}")
        if "internal_support_tickets" in error_str and ("does not exist" in error_str or "relation" in error_str):
            return InternalTicketStatsResponse(
                open_tickets=0,
                in_progress_tickets=0,
                resolved_tickets=0,
                closed_tickets=0,
                total_tickets=0,
            )
        raise


@router.get("/{ticket_id}", response_model=InternalTicketResponse)
async def get_ticket(
    ticket_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a specific internal ticket with all responses.
    - Non-admin users: Can only view their own tickets
    - tenant_admin: Can view any ticket in their tenant
    """
    query = select(InternalSupportTicket).where(
        InternalSupportTicket.id == ticket_id,
        InternalSupportTicket.tenant_id == current_user.tenant_id,
    )

    # Non-admin users can only see their own tickets
    if not current_user.is_tenant_admin:
        query = query.where(InternalSupportTicket.created_by_id == current_user.id)

    result = await db.execute(query)
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


@router.post("", response_model=InternalTicketResponse, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    request: CreateInternalTicketRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new internal support ticket.
    Only non-admin users can create internal tickets (to request help from admin).
    tenant_admin should use the external Support Tickets instead.
    """
    # Prevent tenant_admin from creating internal tickets
    if current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators should use Support Tickets to contact platform support",
        )

    ticket = InternalSupportTicket(
        ticket_number=generate_ticket_number(),
        tenant_id=current_user.tenant_id,
        created_by_id=current_user.id,
        created_by_name=current_user.name,
        created_by_email=current_user.email,
        title=request.title,
        description=request.description,
        category=request.category.value,
        priority=request.priority.value,
        status="open",
    )

    db.add(ticket)
    await db.flush()

    # Create initial response with the description
    initial_response = InternalTicketResponseModel(
        ticket_id=ticket.id,
        user_id=current_user.id,
        user_name=current_user.name,
        user_role="user",
        message=request.description,
    )
    db.add(initial_response)

    await db.commit()
    await db.refresh(ticket)

    # Send notification to all tenant admins
    await notify_admins_new_ticket(
        tenant_db=tenant_db,
        tenant_id=current_user.tenant_id,
        ticket=ticket,
        creator_name=current_user.name,
    )

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


@router.post("/{ticket_id}/responses", response_model=InternalTicketResponse)
async def add_response(
    ticket_id: UUID,
    request: CreateInternalTicketResponseRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Add a response/reply to a ticket.
    - Non-admin users: Can only respond to their own tickets
    - tenant_admin: Can respond to any ticket in their tenant
    """
    query = select(InternalSupportTicket).where(
        InternalSupportTicket.id == ticket_id,
        InternalSupportTicket.tenant_id == current_user.tenant_id,
    )

    if not current_user.is_tenant_admin:
        query = query.where(InternalSupportTicket.created_by_id == current_user.id)

    result = await db.execute(query)
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    if ticket.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot add response to a closed ticket",
        )

    # Create response
    user_role = "admin" if current_user.is_tenant_admin else "user"
    response = InternalTicketResponseModel(
        ticket_id=ticket.id,
        user_id=current_user.id,
        user_name=current_user.name,
        user_role=user_role,
        message=request.message,
    )
    db.add(response)

    # Update ticket's updated_at
    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Send notification to user if admin is responding
    if current_user.is_tenant_admin and ticket.created_by_id != current_user.id:
        await notify_user_admin_response(
            tenant_db=tenant_db,
            tenant_id=current_user.tenant_id,
            ticket=ticket,
            admin_name=current_user.name,
        )

    # Send notification to admin(s) if user is responding
    if not current_user.is_tenant_admin:
        await notify_admins_user_response(
            tenant_db=tenant_db,
            tenant_id=current_user.tenant_id,
            ticket=ticket,
            user_name=current_user.name,
        )

    # Get all responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


# =============================================================================
# ADMIN ENDPOINTS (for tenant_admin only)
# =============================================================================

@router.get("/admin/all", response_model=InternalTicketListResponse)
async def admin_list_all_tickets(
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    created_by_id: Optional[str] = None,
    assigned_to_me: Optional[bool] = None,
    unassigned: Optional[bool] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Admin endpoint to list all internal tickets from team members.
    Only accessible by tenant_admin.
    """
    if not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can access this endpoint",
        )

    try:
        # Base query - all tickets in tenant
        query = select(InternalSupportTicket).where(
            InternalSupportTicket.tenant_id == current_user.tenant_id
        )

        # Apply filters
        if status_filter and status_filter != "all":
            query = query.where(InternalSupportTicket.status == status_filter)
        if priority and priority != "all":
            query = query.where(InternalSupportTicket.priority == priority)
        if category and category != "all":
            query = query.where(InternalSupportTicket.category == category)
        if created_by_id:
            query = query.where(InternalSupportTicket.created_by_id == UUID(created_by_id))
        if assigned_to_me:
            query = query.where(InternalSupportTicket.assigned_to_id == current_user.id)
        if unassigned:
            query = query.where(InternalSupportTicket.assigned_to_id == None)
        if search:
            search_term = f"%{search}%"
            query = query.where(
                or_(
                    InternalSupportTicket.title.ilike(search_term),
                    InternalSupportTicket.ticket_number.ilike(search_term),
                    InternalSupportTicket.description.ilike(search_term),
                    InternalSupportTicket.created_by_name.ilike(search_term),
                )
            )

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await db.execute(count_query)
        total = total_result.scalar() or 0

        # Apply pagination and ordering
        query = query.order_by(desc(InternalSupportTicket.updated_at))
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await db.execute(query)
        tickets = result.scalars().all()

        # Get responses for each ticket
        items = []
        for ticket in tickets:
            resp_result = await db.execute(
                select(InternalTicketResponseModel)
                .where(InternalTicketResponseModel.ticket_id == ticket.id)
                .order_by(InternalTicketResponseModel.created_at)
            )
            responses = resp_result.scalars().all()
            items.append(ticket_to_response(ticket, responses))

        total_pages = math.ceil(total / page_size) if total > 0 else 1

        return InternalTicketListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )
    except Exception as e:
        error_str = str(e).lower()
        print(f"[DEBUG] Error fetching admin internal tickets: {e}")
        if "internal_support_tickets" in error_str and ("does not exist" in error_str or "relation" in error_str):
            return InternalTicketListResponse(
                items=[],
                total=0,
                page=page,
                page_size=page_size,
                total_pages=1,
            )
        raise


@router.get("/admin/stats", response_model=InternalTicketAdminStatsResponse)
async def admin_get_ticket_stats(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Admin endpoint to get comprehensive ticket statistics.
    Only accessible by tenant_admin.
    """
    if not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can access this endpoint",
        )

    try:
        base_filter = [InternalSupportTicket.tenant_id == current_user.tenant_id]

        # Count by status
        open_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "open")
            )
        )
        open_count = open_result.scalar() or 0

        in_progress_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "in-progress")
            )
        )
        in_progress_count = in_progress_result.scalar() or 0

        resolved_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "resolved")
            )
        )
        resolved_count = resolved_result.scalar() or 0

        closed_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.status == "closed")
            )
        )
        closed_count = closed_result.scalar() or 0

        # Unassigned tickets
        unassigned_result = await db.execute(
            select(func.count()).where(
                and_(*base_filter, InternalSupportTicket.assigned_to_id == None)
            )
        )
        unassigned_count = unassigned_result.scalar() or 0

        # Tickets by category
        category_result = await db.execute(
            select(InternalSupportTicket.category, func.count())
            .where(and_(*base_filter))
            .group_by(InternalSupportTicket.category)
        )
        tickets_by_category = {row[0]: row[1] for row in category_result.all()}

        total = open_count + in_progress_count + resolved_count + closed_count

        return InternalTicketAdminStatsResponse(
            open_tickets=open_count,
            in_progress_tickets=in_progress_count,
            resolved_tickets=resolved_count,
            closed_tickets=closed_count,
            total_tickets=total,
            unassigned_tickets=unassigned_count,
            tickets_by_category=tickets_by_category,
        )
    except Exception as e:
        error_str = str(e).lower()
        print(f"[DEBUG] Error fetching admin internal ticket stats: {e}")
        if "internal_support_tickets" in error_str and ("does not exist" in error_str or "relation" in error_str):
            return InternalTicketAdminStatsResponse(
                open_tickets=0,
                in_progress_tickets=0,
                resolved_tickets=0,
                closed_tickets=0,
                total_tickets=0,
                unassigned_tickets=0,
                tickets_by_category={},
            )
        raise


@router.post("/{ticket_id}/assign", response_model=InternalTicketResponse)
async def assign_ticket(
    ticket_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Assign a ticket to the current admin (self-assign).
    Only accessible by tenant_admin.
    """
    if not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can assign tickets",
        )

    result = await db.execute(
        select(InternalSupportTicket).where(
            InternalSupportTicket.id == ticket_id,
            InternalSupportTicket.tenant_id == current_user.tenant_id,
        )
    )
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    # Assign to current admin
    ticket.assigned_to_id = current_user.id
    ticket.assigned_to_name = current_user.name

    # Update status to in-progress if currently open
    old_status = ticket.status
    if ticket.status == "open":
        ticket.status = "in-progress"

    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Notify user if status changed
    if old_status != ticket.status:
        await notify_user_ticket_status_change(
            tenant_db=tenant_db,
            tenant_id=current_user.tenant_id,
            ticket=ticket,
            new_status=ticket.status,
            admin_name=current_user.name,
        )

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


@router.put("/{ticket_id}", response_model=InternalTicketResponse)
async def update_ticket(
    ticket_id: UUID,
    request: UpdateInternalTicketRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Update a ticket (status, priority, etc.).
    - Non-admin users: Can only update title/description of their own tickets
    - tenant_admin: Can update any field of any ticket
    """
    query = select(InternalSupportTicket).where(
        InternalSupportTicket.id == ticket_id,
        InternalSupportTicket.tenant_id == current_user.tenant_id,
    )

    if not current_user.is_tenant_admin:
        query = query.where(InternalSupportTicket.created_by_id == current_user.id)

    result = await db.execute(query)
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    # Non-admin can only update title and description
    if not current_user.is_tenant_admin:
        if request.status is not None or request.priority is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can change status or priority",
            )

    # Update fields if provided
    if request.title is not None:
        ticket.title = request.title
    if request.description is not None:
        ticket.description = request.description
    if request.category is not None:
        ticket.category = request.category.value
    if request.priority is not None:
        ticket.priority = request.priority.value
    if request.status is not None:
        ticket.status = request.status.value

    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


@router.post("/{ticket_id}/close", response_model=InternalTicketResponse)
async def close_ticket(
    ticket_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Close an internal support ticket.
    Only accessible by tenant_admin.
    """
    if not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can close tickets",
        )

    result = await db.execute(
        select(InternalSupportTicket).where(
            InternalSupportTicket.id == ticket_id,
            InternalSupportTicket.tenant_id == current_user.tenant_id,
        )
    )
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    ticket.status = "closed"
    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Notify user
    await notify_user_ticket_status_change(
        tenant_db=tenant_db,
        tenant_id=current_user.tenant_id,
        ticket=ticket,
        new_status="closed",
        admin_name=current_user.name,
    )

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


@router.post("/{ticket_id}/resolve", response_model=InternalTicketResponse)
async def resolve_ticket(
    ticket_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Mark a ticket as resolved.
    Only accessible by tenant_admin.
    """
    if not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can resolve tickets",
        )

    result = await db.execute(
        select(InternalSupportTicket).where(
            InternalSupportTicket.id == ticket_id,
            InternalSupportTicket.tenant_id == current_user.tenant_id,
        )
    )
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    ticket.status = "resolved"
    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Notify user
    await notify_user_ticket_status_change(
        tenant_db=tenant_db,
        tenant_id=current_user.tenant_id,
        ticket=ticket,
        new_status="resolved",
        admin_name=current_user.name,
    )

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)


@router.post("/{ticket_id}/reopen", response_model=InternalTicketResponse)
async def reopen_ticket(
    ticket_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Reopen a resolved or closed ticket.
    Only accessible by tenant_admin.
    """
    if not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can reopen tickets",
        )

    result = await db.execute(
        select(InternalSupportTicket).where(
            InternalSupportTicket.id == ticket_id,
            InternalSupportTicket.tenant_id == current_user.tenant_id,
        )
    )
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    if ticket.status not in ["resolved", "closed"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only resolved or closed tickets can be reopened",
        )

    ticket.status = "open"
    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Notify user
    await notify_user_ticket_status_change(
        tenant_db=tenant_db,
        tenant_id=current_user.tenant_id,
        ticket=ticket,
        new_status="open",
        admin_name=current_user.name,
    )

    # Get responses
    resp_result = await db.execute(
        select(InternalTicketResponseModel)
        .where(InternalTicketResponseModel.ticket_id == ticket.id)
        .order_by(InternalTicketResponseModel.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses)
