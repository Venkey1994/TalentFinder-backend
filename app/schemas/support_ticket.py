"""
Support Ticket Schemas
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, Field
from enum import Enum


class TicketCategory(str, Enum):
    RESUME_UPLOAD = "resume-upload"
    JOB_POSTING = "job-posting"
    CANDIDATE_MANAGEMENT = "candidate-management"
    ASSESSMENT = "assessment"
    BILLING = "billing"
    TECHNICAL = "technical"
    FEATURE_REQUEST = "feature-request"
    OTHER = "other"


class TicketPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(str, Enum):
    OPEN = "open"
    IN_PROGRESS = "in-progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


# Response models
class TicketResponseItem(BaseModel):
    """A single response/message in a ticket conversation"""
    id: str
    from_type: str  # 'user' or 'support'
    message: str
    timestamp: str
    agent_name: Optional[str] = None

    class Config:
        from_attributes = True


class TicketAttachmentItem(BaseModel):
    """Attachment file info"""
    id: str
    file_name: str
    file_size: Optional[str] = None
    file_url: Optional[str] = None

    class Config:
        from_attributes = True


class SupportTicketResponse(BaseModel):
    """Response model for a single support ticket"""
    id: str
    ticket_number: str
    title: str
    description: str
    category: str
    priority: str
    status: str
    assigned_agent: Optional[str] = None
    created_at: str
    updated_at: str
    responses: List[TicketResponseItem] = []
    attachments: List[TicketAttachmentItem] = []

    class Config:
        from_attributes = True


class SupportTicketListResponse(BaseModel):
    """Response model for paginated support tickets"""
    items: List[SupportTicketResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class TicketStatsResponse(BaseModel):
    """Response model for ticket statistics"""
    open_tickets: int
    in_progress_tickets: int
    resolved_tickets: int
    closed_tickets: int
    total_tickets: int


# Request models
class CreateTicketRequest(BaseModel):
    """Request to create a new support ticket"""
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1)
    category: TicketCategory = TicketCategory.TECHNICAL
    priority: TicketPriority = TicketPriority.MEDIUM


class UpdateTicketRequest(BaseModel):
    """Request to update a support ticket"""
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, min_length=1)
    category: Optional[TicketCategory] = None
    priority: Optional[TicketPriority] = None
    status: Optional[TicketStatus] = None
    assigned_agent: Optional[str] = None


class CreateTicketResponseRequest(BaseModel):
    """Request to add a response to a ticket"""
    message: str = Field(..., min_length=1)


class TicketFilterParams(BaseModel):
    """Filter parameters for listing tickets"""
    status: Optional[TicketStatus] = None
    priority: Optional[TicketPriority] = None
    category: Optional[TicketCategory] = None
    search: Optional[str] = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
