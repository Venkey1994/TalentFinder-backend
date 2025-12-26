"""
Support Tickets Router

Stores tickets locally AND forwards to Superadmin API.
Flow: Frontend -> Local Backend -> Local DB + Superadmin API
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, desc
from sqlalchemy.orm import selectinload
from typing import Optional, List
from uuid import UUID
from datetime import datetime
import uuid as uuid_module
import math
import httpx
import os

from app.database import get_db
from app.dependencies import get_current_user, CurrentUser
from app.models.support_ticket import SupportTicket, TicketResponse, TicketAttachment
from app.schemas.support_ticket import (
    SupportTicketResponse,
    SupportTicketListResponse,
    TicketStatsResponse,
    TicketResponseItem,
    TicketAttachmentItem,
    CreateTicketRequest,
    UpdateTicketRequest,
    CreateTicketResponseRequest,
    TicketStatus,
    TicketPriority,
    TicketCategory,
)

router = APIRouter()

# Superadmin API configuration
SUPERADMIN_API_URL = os.getenv("SUPERADMIN_API_URL", "http://192.168.1.101:8000/api/v1")


async def forward_to_superadmin(
    method: str,
    endpoint: str,
    tenant_id: str,
    token: str,
    json_data: dict = None,
) -> dict:
    """
    Forward request to Superadmin API.
    URL format: {SUPERADMIN_API_URL}/{tenant_id}/support-tickets{endpoint}
    """
    url = f"{SUPERADMIN_API_URL}/{tenant_id}/support-tickets{endpoint}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            if method == "GET":
                response = await client.get(url, headers=headers)
            elif method == "POST":
                response = await client.post(url, headers=headers, json=json_data or {})
            elif method == "PUT":
                response = await client.put(url, headers=headers, json=json_data or {})
            elif method == "DELETE":
                response = await client.delete(url, headers=headers)
            else:
                return {"error": f"Unsupported method: {method}"}

            if response.status_code >= 400:
                print(f"[Superadmin API] Error {response.status_code}: {response.text}")
                return {"error": response.text, "status_code": response.status_code}

            return response.json() if response.text else {}
    except httpx.RequestError as e:
        print(f"[Superadmin API] Request error: {e}")
        return {"error": str(e)}
    except Exception as e:
        print(f"[Superadmin API] Unexpected error: {e}")
        return {"error": str(e)}


def generate_ticket_number() -> str:
    """Generate a unique ticket number"""
    now = datetime.utcnow()
    return f"TF-{now.year}-{uuid_module.uuid4().hex[:6].upper()}"


def format_datetime(dt: datetime) -> str:
    """Format datetime to ISO string"""
    if dt:
        return dt.isoformat() + "Z"
    return ""


def ticket_to_response(ticket: SupportTicket, responses: List[TicketResponse] = None, attachments: List[TicketAttachment] = None) -> SupportTicketResponse:
    """Convert SupportTicket model to response schema"""
    response_items = []
    if responses:
        for r in responses:
            response_items.append(TicketResponseItem(
                id=str(r.id),
                from_type=r.from_type,
                message=r.message,
                timestamp=format_datetime(r.created_at),
                agent_name=r.agent_name,
            ))

    attachment_items = []
    if attachments:
        for a in attachments:
            attachment_items.append(TicketAttachmentItem(
                id=str(a.id),
                file_name=a.file_name,
                file_size=a.file_size,
                file_url=a.file_url,
            ))

    return SupportTicketResponse(
        id=str(ticket.id),
        ticket_number=ticket.ticket_number,
        title=ticket.title,
        description=ticket.description,
        category=ticket.category,
        priority=ticket.priority,
        status=ticket.status,
        assigned_agent=ticket.assigned_agent,
        created_at=format_datetime(ticket.created_at),
        updated_at=format_datetime(ticket.updated_at),
        responses=response_items,
        attachments=attachment_items,
    )


@router.get("", response_model=SupportTicketListResponse)
async def list_tickets(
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
    List all support tickets for the current tenant.
    """
    try:
        # Base query - filter by tenant
        query = select(SupportTicket).where(
            SupportTicket.tenant_id == current_user.tenant_id
        )

        # Apply filters
        if status_filter and status_filter != "all":
            query = query.where(SupportTicket.status == status_filter)
        if priority and priority != "all":
            query = query.where(SupportTicket.priority == priority)
        if category and category != "all":
            query = query.where(SupportTicket.category == category)
        if search:
            search_term = f"%{search}%"
            query = query.where(
                or_(
                    SupportTicket.title.ilike(search_term),
                    SupportTicket.ticket_number.ilike(search_term),
                    SupportTicket.description.ilike(search_term),
                )
            )

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await db.execute(count_query)
        total = total_result.scalar() or 0

        # Apply pagination and ordering
        query = query.order_by(desc(SupportTicket.updated_at))
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await db.execute(query)
        tickets = result.scalars().all()

        # Get responses and attachments for each ticket
        items = []
        for ticket in tickets:
            # Get responses
            resp_result = await db.execute(
                select(TicketResponse)
                .where(TicketResponse.ticket_id == ticket.id)
                .order_by(TicketResponse.created_at)
            )
            responses = resp_result.scalars().all()

            # Get attachments
            attach_result = await db.execute(
                select(TicketAttachment)
                .where(TicketAttachment.ticket_id == ticket.id)
            )
            attachments = attach_result.scalars().all()

            items.append(ticket_to_response(ticket, responses, attachments))

        total_pages = math.ceil(total / page_size) if total > 0 else 1

        return SupportTicketListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )
    except Exception as e:
        error_str = str(e).lower()
        print(f"[DEBUG] Error fetching support tickets: {e}")
        # If table doesn't exist, return empty list
        if "support_tickets" in error_str and ("does not exist" in error_str or "relation" in error_str):
            return SupportTicketListResponse(
                items=[],
                total=0,
                page=page,
                page_size=page_size,
                total_pages=1,
            )
        raise


@router.get("/stats", response_model=TicketStatsResponse)
async def get_ticket_stats(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get ticket statistics for the current tenant.
    """
    try:
        # Count by status
        open_result = await db.execute(
            select(func.count()).where(
                SupportTicket.tenant_id == current_user.tenant_id,
                SupportTicket.status == "open"
            )
        )
        open_count = open_result.scalar() or 0

        in_progress_result = await db.execute(
            select(func.count()).where(
                SupportTicket.tenant_id == current_user.tenant_id,
                SupportTicket.status == "in-progress"
            )
        )
        in_progress_count = in_progress_result.scalar() or 0

        resolved_result = await db.execute(
            select(func.count()).where(
                SupportTicket.tenant_id == current_user.tenant_id,
                SupportTicket.status == "resolved"
            )
        )
        resolved_count = resolved_result.scalar() or 0

        closed_result = await db.execute(
            select(func.count()).where(
                SupportTicket.tenant_id == current_user.tenant_id,
                SupportTicket.status == "closed"
            )
        )
        closed_count = closed_result.scalar() or 0

        total = open_count + in_progress_count + resolved_count + closed_count

        return TicketStatsResponse(
            open_tickets=open_count,
            in_progress_tickets=in_progress_count,
            resolved_tickets=resolved_count,
            closed_tickets=closed_count,
            total_tickets=total,
        )
    except Exception as e:
        error_str = str(e).lower()
        print(f"[DEBUG] Error fetching ticket stats: {e}")
        # If table doesn't exist, return zeros
        if "support_tickets" in error_str and ("does not exist" in error_str or "relation" in error_str):
            return TicketStatsResponse(
                open_tickets=0,
                in_progress_tickets=0,
                resolved_tickets=0,
                closed_tickets=0,
                total_tickets=0,
            )
        raise


@router.get("/{ticket_id}", response_model=SupportTicketResponse)
async def get_ticket(
    ticket_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a specific support ticket with all responses.
    """
    result = await db.execute(
        select(SupportTicket).where(
            SupportTicket.id == ticket_id,
            SupportTicket.tenant_id == current_user.tenant_id,
        )
    )
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    # Get responses
    resp_result = await db.execute(
        select(TicketResponse)
        .where(TicketResponse.ticket_id == ticket.id)
        .order_by(TicketResponse.created_at)
    )
    responses = resp_result.scalars().all()

    # Get attachments
    attach_result = await db.execute(
        select(TicketAttachment)
        .where(TicketAttachment.ticket_id == ticket.id)
    )
    attachments = attach_result.scalars().all()

    return ticket_to_response(ticket, responses, attachments)


@router.post("", response_model=SupportTicketResponse, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    request: CreateTicketRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new support ticket.
    Stores locally AND forwards to Superadmin API.
    """
    ticket = SupportTicket(
        ticket_number=generate_ticket_number(),
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        title=request.title,
        description=request.description,
        category=request.category.value,
        priority=request.priority.value,
        status="open",
    )

    db.add(ticket)
    await db.flush()

    # Create initial response with the description
    initial_response = TicketResponse(
        ticket_id=ticket.id,
        from_type="user",
        message=request.description,
    )
    db.add(initial_response)

    await db.commit()
    await db.refresh(ticket)

    # Forward to Superadmin API
    auth_header = http_request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else ""

    superadmin_result = await forward_to_superadmin(
        method="POST",
        endpoint="",
        tenant_id=str(current_user.tenant_id),
        token=token,
        json_data={
            "title": request.title,
            "description": request.description,
            "category": request.category.value,
            "priority": request.priority.value,
            "local_ticket_id": str(ticket.id),  # Reference to local ticket
            "ticket_number": ticket.ticket_number,
        },
    )

    if "error" in superadmin_result:
        print(f"[Support Tickets] Warning: Failed to sync with superadmin: {superadmin_result}")
    else:
        print(f"[Support Tickets] Successfully synced ticket {ticket.ticket_number} with superadmin")

    # Get responses
    resp_result = await db.execute(
        select(TicketResponse)
        .where(TicketResponse.ticket_id == ticket.id)
        .order_by(TicketResponse.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses, [])


@router.put("/{ticket_id}", response_model=SupportTicketResponse)
async def update_ticket(
    ticket_id: UUID,
    request: UpdateTicketRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Update a support ticket (status, priority, etc.).
    """
    result = await db.execute(
        select(SupportTicket).where(
            SupportTicket.id == ticket_id,
            SupportTicket.tenant_id == current_user.tenant_id,
        )
    )
    ticket = result.scalar_one_or_none()

    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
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
    if request.assigned_agent is not None:
        ticket.assigned_agent = request.assigned_agent

    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Forward to Superadmin API
    auth_header = http_request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else ""

    update_data = {}
    if request.title is not None:
        update_data["title"] = request.title
    if request.description is not None:
        update_data["description"] = request.description
    if request.category is not None:
        update_data["category"] = request.category.value
    if request.priority is not None:
        update_data["priority"] = request.priority.value
    if request.status is not None:
        update_data["status"] = request.status.value

    if update_data:
        await forward_to_superadmin(
            method="PUT",
            endpoint=f"/{ticket_id}",
            tenant_id=str(current_user.tenant_id),
            token=token,
            json_data=update_data,
        )

    # Get responses
    resp_result = await db.execute(
        select(TicketResponse)
        .where(TicketResponse.ticket_id == ticket.id)
        .order_by(TicketResponse.created_at)
    )
    responses = resp_result.scalars().all()

    # Get attachments
    attach_result = await db.execute(
        select(TicketAttachment)
        .where(TicketAttachment.ticket_id == ticket.id)
    )
    attachments = attach_result.scalars().all()

    return ticket_to_response(ticket, responses, attachments)


@router.post("/{ticket_id}/responses", response_model=SupportTicketResponse)
async def add_response(
    ticket_id: UUID,
    request: CreateTicketResponseRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Add a response/reply to a ticket.
    Stores locally AND forwards to Superadmin API.
    """
    result = await db.execute(
        select(SupportTicket).where(
            SupportTicket.id == ticket_id,
            SupportTicket.tenant_id == current_user.tenant_id,
        )
    )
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
    response = TicketResponse(
        ticket_id=ticket.id,
        from_type="user",
        message=request.message,
    )
    db.add(response)

    # Update ticket's updated_at
    ticket.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(ticket)

    # Forward to Superadmin API
    auth_header = http_request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else ""

    await forward_to_superadmin(
        method="POST",
        endpoint=f"/{ticket_id}/responses",
        tenant_id=str(current_user.tenant_id),
        token=token,
        json_data={"message": request.message},
    )

    # Get all responses
    resp_result = await db.execute(
        select(TicketResponse)
        .where(TicketResponse.ticket_id == ticket.id)
        .order_by(TicketResponse.created_at)
    )
    responses = resp_result.scalars().all()

    # Get attachments
    attach_result = await db.execute(
        select(TicketAttachment)
        .where(TicketAttachment.ticket_id == ticket.id)
    )
    attachments = attach_result.scalars().all()

    return ticket_to_response(ticket, responses, attachments)


@router.post("/{ticket_id}/close", response_model=SupportTicketResponse)
async def close_ticket(
    ticket_id: UUID,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Close a support ticket.
    Stores locally AND forwards to Superadmin API.
    """
    result = await db.execute(
        select(SupportTicket).where(
            SupportTicket.id == ticket_id,
            SupportTicket.tenant_id == current_user.tenant_id,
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

    # Forward to Superadmin API
    auth_header = http_request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else ""

    await forward_to_superadmin(
        method="POST",
        endpoint=f"/{ticket_id}/close",
        tenant_id=str(current_user.tenant_id),
        token=token,
    )

    # Get responses
    resp_result = await db.execute(
        select(TicketResponse)
        .where(TicketResponse.ticket_id == ticket.id)
        .order_by(TicketResponse.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses, [])


@router.post("/{ticket_id}/reopen", response_model=SupportTicketResponse)
async def reopen_ticket(
    ticket_id: UUID,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Reopen a resolved or closed ticket.
    Stores locally AND forwards to Superadmin API.
    """
    result = await db.execute(
        select(SupportTicket).where(
            SupportTicket.id == ticket_id,
            SupportTicket.tenant_id == current_user.tenant_id,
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

    # Forward to Superadmin API
    auth_header = http_request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else ""

    await forward_to_superadmin(
        method="POST",
        endpoint=f"/{ticket_id}/reopen",
        tenant_id=str(current_user.tenant_id),
        token=token,
    )

    # Get responses
    resp_result = await db.execute(
        select(TicketResponse)
        .where(TicketResponse.ticket_id == ticket.id)
        .order_by(TicketResponse.created_at)
    )
    responses = resp_result.scalars().all()

    return ticket_to_response(ticket, responses, [])
