"""
Notification Schemas for API requests/responses
"""
from datetime import datetime
from typing import Optional, List, Any, Dict
from uuid import UUID
from pydantic import BaseModel, Field
from enum import Enum


class NotificationType(str, Enum):
    SUCCESS = "success"
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class NotificationCategory(str, Enum):
    RESUME = "resume"
    ASSESSMENT = "assessment"
    CANDIDATE = "candidate"
    TEAM = "team"
    SYSTEM = "system"
    BILLING = "billing"
    JOB = "job"
    CHAT = "chat"


# Request Schemas
class CreateNotificationRequest(BaseModel):
    """Request to create a notification"""
    user_id: UUID
    type: NotificationType = NotificationType.INFO
    category: NotificationCategory = NotificationCategory.SYSTEM
    title: str = Field(..., max_length=255)
    message: str
    action_label: Optional[str] = Field(None, max_length=100)
    action_url: Optional[str] = Field(None, max_length=500)
    entity_type: Optional[str] = Field(None, max_length=50)
    entity_id: Optional[UUID] = None
    extra_data: Optional[Dict[str, Any]] = None
    expires_at: Optional[datetime] = None


class CreateBulkNotificationRequest(BaseModel):
    """Request to create notifications for multiple users"""
    user_ids: List[UUID]
    type: NotificationType = NotificationType.INFO
    category: NotificationCategory = NotificationCategory.SYSTEM
    title: str = Field(..., max_length=255)
    message: str
    action_label: Optional[str] = Field(None, max_length=100)
    action_url: Optional[str] = Field(None, max_length=500)
    entity_type: Optional[str] = Field(None, max_length=50)
    entity_id: Optional[UUID] = None
    extra_data: Optional[Dict[str, Any]] = None


# Response Schemas
class NotificationResponse(BaseModel):
    """Single notification response"""
    id: UUID
    type: str
    category: str
    title: str
    message: str
    action_label: Optional[str] = None
    action_url: Optional[str] = None
    entity_type: Optional[str] = None
    entity_id: Optional[UUID] = None
    is_read: bool
    read_at: Optional[datetime] = None
    extra_data: Optional[Dict[str, Any]] = None
    created_at: datetime
    time_ago: str  # Human-readable time (e.g., "2m ago")

    class Config:
        from_attributes = True


class NotificationListResponse(BaseModel):
    """List of notifications with counts"""
    notifications: List[NotificationResponse]
    total: int
    unread_count: int
    has_more: bool


class NotificationCountResponse(BaseModel):
    """Notification count summary"""
    total: int
    unread: int
    by_category: Dict[str, int]


class MarkReadRequest(BaseModel):
    """Request to mark notifications as read"""
    notification_ids: List[UUID]


class MarkReadResponse(BaseModel):
    """Response after marking notifications as read"""
    marked_count: int
    unread_remaining: int


class WelcomeNotificationRequest(BaseModel):
    """Request to ensure welcome notification exists"""
    plan_name: Optional[str] = None
    is_trial: bool = False
    days_remaining: Optional[int] = None
    plan_tier: Optional[str] = None
    billing_period: Optional[str] = None


class QuotaStatusItem(BaseModel):
    """Single quota type status"""
    total_remaining: int = 0
    total_limit: int = 0
    is_unlimited: bool = False


class CheckStatusRequest(BaseModel):
    """Request to check subscription/quota status and create notifications"""
    plan_name: Optional[str] = None
    is_trial: bool = False
    subscription_status: Optional[str] = None
    plan_expiry_date: Optional[str] = None
    trial_end_date: Optional[str] = None
    quotas: Optional[Dict[str, QuotaStatusItem]] = None
