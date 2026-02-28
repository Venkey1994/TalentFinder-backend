"""
Super Admin User Model
For managing cross-tenant operations like unit pool adjustments
"""
from sqlalchemy import Column, String, Boolean, Integer, DateTime, Enum as SQLEnum
from datetime import datetime
from app.utils.tz import tz_now
import enum

from app.database import Base


class AdminRole(str, enum.Enum):
    """Admin user roles"""
    SUPERADMIN = "SUPERADMIN"  # Full system access, can manage all tenants
    ADMIN = "ADMIN"            # Administrative access
    SUPPORT = "SUPPORT"        # Support team access


class AdminUser(Base):
    """
    Super Admin users who can manage the entire platform
    Stored in landlord database (talentflow_landlord.admin_users)
    """
    __tablename__ = "admin_users"

    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(100), nullable=False)
    role = Column(String(20), nullable=False)  # SUPERADMIN, ADMIN, SUPPORT
    is_active = Column(Boolean, default=True, nullable=False)
    is_locked = Column(Boolean, default=False, nullable=False)

    # Security tracking
    last_login_at = Column(DateTime)
    last_login_ip = Column(String(45))
    failed_login_attempts = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime)
    password_changed_at = Column(DateTime)
    must_change_password = Column(Boolean, default=False, nullable=False)

    # Session management
    session_timeout_hours = Column(Integer, default=8, nullable=False)
    mfa_enabled = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime, default=tz_now, nullable=False)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now, nullable=False)
