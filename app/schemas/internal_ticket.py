"""
Internal Support Ticket Schemas

Pydantic models for internal ticket requests and responses.
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, Field
from enum import Enum


class InternalTicketCategory(str, Enum):
    ACCOUNT_ACCESS = "account-access"
    PERMISSION_REQUEST = "permission-request"
    FEATURE_QUESTION = "feature-question"
    BUG_REPORT = "bug-report"
    GENERAL_INQUIRY = "general-inquiry"
    OTHER = "other"


class InternalTicketPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class InternalTicketStatus(str, Enum):
    OPEN = "open"
    IN_PROGRESS = "in-progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


# User info for responses
class UserInfo(BaseModel):
    id: str
    name: str
    email: Optional[str] = None

    class Config:
        from_attributes = True


# Response item in conversation
class InternalTicketResponseItem(BaseModel):
    """A single response/message in an internal ticket conversation"""
    id: str
    user_id: str
    user_name: Optional[str] = None
    user_role: str  # 'user' or 'admin'
    message: str
    created_at: str

    class Config:
        from_attributes = True


# Full internal ticket response
class InternalTicketResponse(BaseModel):
    """Response model for a single internal support ticket"""
    id: str
    ticket_number: str
    title: str
    description: str
    category: str
    priority: str
    status: str
    created_by: UserInfo
    assigned_to: Optional[UserInfo] = None
    created_at: str
    updated_at: str
    responses: List[InternalTicketResponseItem] = []

    class Config:
        from_attributes = True


# List response with pagination
class InternalTicketListResponse(BaseModel):
    """Response model for paginated internal tickets"""
    items: List[InternalTicketResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


# Stats response
class InternalTicketStatsResponse(BaseModel):
    """Response model for internal ticket statistics"""
    open_tickets: int
    in_progress_tickets: int
    resolved_tickets: int
    closed_tickets: int
    total_tickets: int


# Admin stats response (includes more details)
class InternalTicketAdminStatsResponse(BaseModel):
    """Response model for admin viewing team ticket statistics"""
    open_tickets: int
    in_progress_tickets: int
    resolved_tickets: int
    closed_tickets: int
    total_tickets: int
    unassigned_tickets: int
    tickets_by_category: dict


# Request models
class CreateInternalTicketRequest(BaseModel):
    """Request to create a new internal support ticket"""
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1)
    category: InternalTicketCategory = InternalTicketCategory.GENERAL_INQUIRY
    priority: InternalTicketPriority = InternalTicketPriority.MEDIUM


class UpdateInternalTicketRequest(BaseModel):
    """Request to update an internal support ticket (admin only for most fields)"""
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, min_length=1)
    category: Optional[InternalTicketCategory] = None
    priority: Optional[InternalTicketPriority] = None
    status: Optional[InternalTicketStatus] = None


class CreateInternalTicketResponseRequest(BaseModel):
    """Request to add a response to an internal ticket"""
    message: str = Field(..., min_length=1)


class AssignInternalTicketRequest(BaseModel):
    """Request to assign an internal ticket to an admin (self-assign)"""
    pass  # Admin assigns to themselves


class InternalTicketFilterParams(BaseModel):
    """Filter parameters for listing internal tickets"""
    status: Optional[InternalTicketStatus] = None
    priority: Optional[InternalTicketPriority] = None
    category: Optional[InternalTicketCategory] = None
    search: Optional[str] = None
    created_by_id: Optional[str] = None  # Filter by creator (for admin view)
    assigned_to_me: Optional[bool] = None  # Filter by assigned to current admin
    unassigned: Optional[bool] = None  # Filter unassigned tickets
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
