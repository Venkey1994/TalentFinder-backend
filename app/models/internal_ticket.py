"""
Internal Support Ticket Models

These tickets are raised by internal users (non-admin) to their tenant_admin.
Different from external support tickets which go to the control plane super admin.
"""
from sqlalchemy import Column, String, Text, DateTime, ForeignKey, Enum, Boolean
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase as Base


class InternalTicketCategory(str, enum.Enum):
    ACCOUNT_ACCESS = "account-access"
    PERMISSION_REQUEST = "permission-request"
    FEATURE_QUESTION = "feature-question"
    BUG_REPORT = "bug-report"
    GENERAL_INQUIRY = "general-inquiry"
    OTHER = "other"


class InternalTicketPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class InternalTicketStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in-progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class InternalSupportTicket(Base):
    """
    Internal support tickets raised by users to their tenant_admin.
    """
    __tablename__ = "internal_support_tickets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_number = Column(String(20), unique=True, nullable=False)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)

    # User who created the ticket (non-admin user)
    created_by_id = Column(UUID(as_uuid=True), nullable=False)
    created_by_name = Column(String(255))
    created_by_email = Column(String(255))

    # Admin who handles the ticket (tenant_admin)
    assigned_to_id = Column(UUID(as_uuid=True))
    assigned_to_name = Column(String(255))

    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    category = Column(String(50), nullable=False, default="general-inquiry")
    priority = Column(String(20), nullable=False, default="medium")
    status = Column(String(20), nullable=False, default="open")

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)


class InternalTicketResponse(Base):
    """
    Responses/messages in an internal ticket conversation.
    """
    __tablename__ = "internal_ticket_responses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("internal_support_tickets.id", ondelete="CASCADE"), nullable=False)

    # Who sent this response
    user_id = Column(UUID(as_uuid=True), nullable=False)
    user_name = Column(String(255))
    user_role = Column(String(50))  # 'user' or 'admin'

    message = Column(Text, nullable=False)
    created_at = Column(DateTime, default=tz_now)
