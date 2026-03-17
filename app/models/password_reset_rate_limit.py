"""
Password Reset Rate Limit Model
Tracks password reset attempts to prevent abuse
"""
from sqlalchemy import Column, String, Integer, DateTime
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.database import TenantBase as Base


class PasswordResetRateLimit(Base):
    __tablename__ = "password_reset_rate_limits"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, index=True)
    attempts = Column(Integer, default=0)
    window_start = Column(DateTime, nullable=False)
    last_attempt_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=tz_now)

    def __repr__(self):
        return f"<PasswordResetRateLimit {self.email} attempts={self.attempts}>"
