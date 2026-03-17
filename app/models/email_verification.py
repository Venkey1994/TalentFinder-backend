"""
Email Verification Model
Stores OTP codes for email verification during signup
"""
from sqlalchemy import Column, String, Integer, DateTime, Boolean
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime, timedelta
from app.utils.tz import tz_now
import uuid

from app.database import TenantBase as Base


class EmailVerification(Base):
    __tablename__ = "email_verifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, index=True)
    otp_code = Column(String(10), nullable=False)
    verification_type = Column(String(20), default='signup', nullable=False, index=True)

    # Tracking
    attempts = Column(Integer, default=0)
    max_attempts = Column(Integer, default=5)

    # Status
    is_verified = Column(Boolean, default=False)
    is_expired = Column(Boolean, default=False)

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    expires_at = Column(DateTime, nullable=False)
    verified_at = Column(DateTime, nullable=True)

    # Additional info
    full_name = Column(String(255), nullable=True)
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)

    def is_valid(self) -> bool:
        """Check if OTP is still valid (not expired and attempts not exceeded)"""
        if self.is_expired or self.is_verified:
            return False
        if tz_now() > self.expires_at:
            return False
        if self.attempts >= self.max_attempts:
            return False
        return True

    def __repr__(self):
        return f"<EmailVerification {self.email} expires={self.expires_at}>"
