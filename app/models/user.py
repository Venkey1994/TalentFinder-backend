"""
User and Session Models
"""
from sqlalchemy import Column, String, Boolean, ForeignKey, DateTime, Text, Enum
from sqlalchemy.dialects.postgresql import UUID, ENUM as PG_ENUM
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class UserRole(str, enum.Enum):
    TENANT_ADMIN = "tenant_admin"
    RECRUITER = "recruiter"
    VIEWER = "viewer"
    BILLING_MANAGER = "billing_manager"  # RBAC03
    STANDARD_USER = "standard_user"  # RBAC04 - Default role with no implicit permissions


# PostgreSQL enum type matching database
# Note: billing_manager and standard_user roles are stored as string in tenant DB
user_role_enum = PG_ENUM('tenant_admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user', name='user_role', create_type=False)


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Note: No ForeignKey to tenants.id because in schema-based multi-tenancy,
    # the tenants table is in the landlord database, not in tenant schemas
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    email = Column(String(255), nullable=False)
    password_hash = Column(String(255), nullable=False)
    name = Column(String(255), nullable=False)
    # Use PostgreSQL enum type matching database
    role = Column(user_role_enum, nullable=False, default='viewer')
    phone = Column(String(50))
    avatar_url = Column(Text)
    is_active = Column(Boolean, default=True)
    last_login = Column(DateTime)

    # Permissions
    can_create_jd = Column(Boolean, default=False)
    can_manage_jd = Column(Boolean, default=False)
    can_upload_resumes = Column(Boolean, default=False)
    can_view_resumes = Column(Boolean, default=False)
    can_access_internal_db = Column(Boolean, default=False)
    can_create_assessments = Column(Boolean, default=False)
    can_view_analytics = Column(Boolean, default=False)
    can_manage_settings = Column(Boolean, default=False)
    can_manage_users = Column(Boolean, default=False)
    # Billing permissions (RBAC03)
    can_view_billing = Column(Boolean, default=False)
    can_view_invoices = Column(Boolean, default=False)
    can_view_usage = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def permissions(self):
        """Return permissions as a nested object for API response"""
        return {
            'can_create_jd': self.can_create_jd,
            'can_manage_jd': self.can_manage_jd,
            'can_upload_resumes': self.can_upload_resumes,
            'can_view_resumes': self.can_view_resumes,
            'can_access_internal_db': self.can_access_internal_db,
            'can_create_assessments': self.can_create_assessments,
            'can_view_analytics': self.can_view_analytics,
            'can_manage_settings': self.can_manage_settings,
            'can_manage_users': self.can_manage_users,
            'can_view_billing': self.can_view_billing,
            'can_view_invoices': self.can_view_invoices,
            'can_view_usage': self.can_view_usage,
        }

    # Relationships (removed back_populates to Tenant since it uses different DB)
    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")

    def set_permissions_for_role(self):
        """Set default permissions based on role"""
        role_str = self.role.lower() if isinstance(self.role, str) else self.role.value
        if role_str == "tenant_admin":
            self.can_create_jd = True
            self.can_manage_jd = True
            self.can_upload_resumes = True
            self.can_view_resumes = True
            self.can_access_internal_db = True
            self.can_create_assessments = True
            self.can_view_analytics = True
            self.can_manage_settings = True
            self.can_manage_users = True
            self.can_view_billing = True
            self.can_view_invoices = True
            self.can_view_usage = True
        elif role_str == "recruiter":
            self.can_create_jd = True
            self.can_manage_jd = True
            self.can_upload_resumes = True
            self.can_view_resumes = True
            self.can_access_internal_db = True
            self.can_create_assessments = True
            self.can_view_analytics = True
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_view_billing = False
            self.can_view_invoices = False
            self.can_view_usage = False
        elif role_str == "billing_manager":
            # RBAC03: Billing Manager has read-only billing access, no operational capabilities
            self.can_create_jd = False
            self.can_manage_jd = False
            self.can_upload_resumes = False
            self.can_view_resumes = False
            self.can_access_internal_db = False
            self.can_create_assessments = False
            self.can_view_analytics = True  # Can view usage analytics
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_view_billing = True
            self.can_view_invoices = True
            self.can_view_usage = True
        elif role_str == "standard_user":
            # RBAC04: Standard User has ZERO implicit permissions
            # All access must be explicitly granted by Tenant Admin
            self.can_create_jd = False
            self.can_manage_jd = False
            self.can_upload_resumes = False
            self.can_view_resumes = False
            self.can_access_internal_db = False
            self.can_create_assessments = False
            self.can_view_analytics = False
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_view_billing = False
            self.can_view_invoices = False
            self.can_view_usage = False
        else:  # viewer
            self.can_create_jd = False
            self.can_manage_jd = False
            self.can_upload_resumes = False
            self.can_view_resumes = True
            self.can_access_internal_db = False
            self.can_create_assessments = False
            self.can_view_analytics = True
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_view_billing = False
            self.can_view_invoices = False
            self.can_view_usage = False


class UserSession(Base):
    __tablename__ = "user_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    refresh_token = Column(String(512), nullable=False)  # Store full token for comparison
    is_valid = Column(Boolean, default=True)
    device_info = Column(Text)
    ip_address = Column(String(50))
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="sessions")
