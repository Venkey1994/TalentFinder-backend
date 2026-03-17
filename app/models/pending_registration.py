"""
Pending Registration Model
Stores registration data temporarily until email verification is complete
"""
from sqlalchemy import Column, String, DateTime, Boolean, Text
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime, timedelta
from app.utils.tz import tz_now
import uuid

from app.database import TenantBase as Base


class PendingRegistration(Base):
    __tablename__ = "pending_registrations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, unique=True, index=True)

    # Registration data
    company_name = Column(String(255), nullable=False)
    subdomain = Column(String(100), nullable=False)
    full_name = Column(String(255), nullable=False)
    phone_number = Column(String(50), nullable=True)
    password = Column(Text, nullable=False)  # Will be hashed

    # Consent
    terms_accepted = Column(Boolean, default=False)
    privacy_accepted = Column(Boolean, default=False)

    # Plan selection
    plan_id = Column(String(50), nullable=True)
    payment_method_id = Column(String(255), nullable=True)

    # Tracking
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    expires_at = Column(DateTime, nullable=False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Set expiration to 24 hours from creation
        if not self.expires_at:
            self.expires_at = tz_now() + timedelta(hours=24)

    def is_expired(self) -> bool:
        """Check if registration data has expired"""
        return tz_now() > self.expires_at

    def __repr__(self):
        return f"<PendingRegistration {self.email} company={self.company_name}>"
