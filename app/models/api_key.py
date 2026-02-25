"""
API Key Model
Stores API keys for tenant access
"""
from sqlalchemy import Column, String, DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.models.tenant_user import TenantBase


class ApiKey(TenantBase):
    """
    API key model for tenant-isolated databases.
    Stores API keys with hashed values and metadata.
    """
    __tablename__ = "api_keys"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    key_hash = Column(String(255), nullable=False)  # SHA-256 hash of the full key
    key_prefix = Column(String(20), nullable=False)  # First 8 chars for display (e.g., tf_prod_xx)
    status = Column(String(20), default='active')  # active, revoked
    last_used_at = Column(DateTime, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)  # User who created the key
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=tz_now)

    def to_dict(self):
        """Convert to dictionary for API response"""
        return {
            'id': str(self.id),
            'tenant_id': str(self.tenant_id),
            'name': self.name,
            'key_prefix': self.key_prefix,
            'status': self.status,
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
            'created_by': str(self.created_by) if self.created_by else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }
