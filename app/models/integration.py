"""
Integration Model
Stores third-party integration configurations for tenants
"""
from sqlalchemy import Column, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.models.tenant_user import TenantBase


class Integration(TenantBase):
    """
    Integration model for tenant-isolated databases.
    Stores third-party integration configurations and connection status.
    """
    __tablename__ = "integrations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    integration_type = Column(String(50), nullable=False)  # slack, google-calendar, linkedin, etc.
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    icon = Column(String(50), nullable=True)  # Emoji or icon identifier
    category = Column(String(50), nullable=True)  # Communication, Scheduling, Sourcing, etc.
    is_connected = Column(Boolean, default=False)
    config = Column(JSONB, default={})  # Integration-specific configuration
    connected_at = Column(DateTime, nullable=True)
    connected_by = Column(UUID(as_uuid=True), nullable=True)  # User who connected
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    def to_dict(self):
        """Convert to dictionary for API response"""
        return {
            'id': str(self.id),
            'tenant_id': str(self.tenant_id),
            'integration_type': self.integration_type,
            'name': self.name,
            'description': self.description,
            'icon': self.icon,
            'category': self.category,
            'is_connected': self.is_connected,
            'config': self.config or {},
            'connected_at': self.connected_at.isoformat() if self.connected_at else None,
            'connected_by': str(self.connected_by) if self.connected_by else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


# Default integrations to seed for new tenants
DEFAULT_INTEGRATIONS = [
    {
        'integration_type': 'slack',
        'name': 'Slack',
        'description': 'Get notifications and updates in Slack',
        'icon': '💬',
        'category': 'Communication',
    },
    {
        'integration_type': 'google-calendar',
        'name': 'Google Calendar',
        'description': 'Sync interviews with Google Calendar',
        'icon': '📅',
        'category': 'Scheduling',
    },
    {
        'integration_type': 'linkedin',
        'name': 'LinkedIn',
        'description': 'Import candidate profiles from LinkedIn',
        'icon': '💼',
        'category': 'Sourcing',
    },
    {
        'integration_type': 'greenhouse',
        'name': 'Greenhouse',
        'description': 'Sync with Greenhouse ATS',
        'icon': '🌱',
        'category': 'ATS',
    },
    {
        'integration_type': 'workday',
        'name': 'Workday',
        'description': 'Connect to Workday HCM',
        'icon': '☀️',
        'category': 'HCM',
    },
    {
        'integration_type': 'zapier',
        'name': 'Zapier',
        'description': 'Connect to 5000+ apps via Zapier',
        'icon': '⚡',
        'category': 'Automation',
    },
    {
        'integration_type': 'microsoft-teams',
        'name': 'Microsoft Teams',
        'description': 'Get notifications in Microsoft Teams',
        'icon': '💜',
        'category': 'Communication',
    },
    {
        'integration_type': 'outlook-calendar',
        'name': 'Outlook Calendar',
        'description': 'Sync interviews with Outlook Calendar',
        'icon': '📆',
        'category': 'Scheduling',
    },
]
