"""
Notification Model for User Notifications
"""
from datetime import datetime
from typing import Optional
from uuid import UUID
from sqlalchemy import Column, String, Text, Boolean, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID as PGUUID, JSONB
from sqlalchemy.sql import func

from app.models.tenant_user import TenantBase


class Notification(TenantBase):
    """User notification model"""
    __tablename__ = "notifications"

    id = Column(PGUUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    tenant_id = Column(PGUUID(as_uuid=True), nullable=False, index=True)
    user_id = Column(PGUUID(as_uuid=True), nullable=False, index=True)

    # Notification content
    type = Column(String(20), nullable=False, default='info')  # 'success', 'error', 'warning', 'info'
    category = Column(String(50), nullable=False, default='system')  # 'resume', 'assessment', 'candidate', 'team', 'system'
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)

    # Action/Link
    action_label = Column(String(100), nullable=True)  # e.g., "View Results", "Review Application"
    action_url = Column(String(500), nullable=True)  # e.g., "/recruitment/resume-scoring?id=xxx"

    # Related entity (optional)
    entity_type = Column(String(50), nullable=True)  # 'resume', 'assessment', 'job_description', 'candidate', 'user'
    entity_id = Column(PGUUID(as_uuid=True), nullable=True)

    # Status
    is_read = Column(Boolean, nullable=False, default=False)
    read_at = Column(DateTime(timezone=True), nullable=True)

    # Extra data for additional context
    extra_data = Column(JSONB, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)  # Optional expiry

    __table_args__ = (
        Index('ix_notifications_user_unread', 'user_id', 'is_read'),
        Index('ix_notifications_user_created', 'user_id', 'created_at'),
        Index('ix_notifications_tenant_user', 'tenant_id', 'user_id'),
    )
