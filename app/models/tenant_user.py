"""
Tenant User Model
This model is used for tenant-isolated databases where users table has different schema
"""
from sqlalchemy import Column, String, Boolean, DateTime, Text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import declarative_base
from datetime import datetime
import uuid
import enum

# Separate Base for tenant models to avoid table name conflicts
TenantBase = declarative_base()


class TenantUserRole(str, enum.Enum):
    ADMIN = "admin"
    RECRUITER = "recruiter"
    VIEWER = "viewer"


class TenantUser(TenantBase):
    """
    User model for tenant-isolated databases.
    This differs from the main User model - no tenant_id, uses full_name, permissions as JSON.
    """
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)  # Column name in tenant DB
    full_name = Column(String(255), nullable=False)
    avatar_url = Column(Text)
    phone = Column(String(50))
    job_title = Column(String(255))
    department = Column(String(255))

    # Role as plain string (not enum)
    role = Column(String(50), nullable=False, default='recruiter')

    # Permissions as JSON
    permissions = Column(JSONB, default={})

    # Status
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    verification_token = Column(String(255))

    # Login tracking
    last_login = Column(DateTime)

    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def name(self):
        """Alias for full_name to maintain API compatibility"""
        return self.full_name

    @property
    def permissions_dict(self):
        """Return permissions as a dictionary"""
        if self.permissions:
            return self.permissions
        # Default permissions based on role
        return self.get_default_permissions()

    def get_default_permissions(self):
        """Get default permissions based on role"""
        role_str = self.role.lower() if isinstance(self.role, str) else self.role.value
        if role_str == "admin":
            return {
                'can_create_jd': True,
                'can_manage_jd': True,
                'can_upload_resumes': True,
                'can_view_resumes': True,
                'can_access_internal_db': True,
                'can_create_assessments': True,
                'can_view_analytics': True,
                'can_manage_settings': True,
                'can_manage_users': True,
            }
        elif role_str == "recruiter":
            return {
                'can_create_jd': True,
                'can_manage_jd': True,
                'can_upload_resumes': True,
                'can_view_resumes': True,
                'can_access_internal_db': True,
                'can_create_assessments': True,
                'can_view_analytics': True,
                'can_manage_settings': False,
                'can_manage_users': False,
            }
        else:  # viewer
            return {
                'can_create_jd': False,
                'can_manage_jd': False,
                'can_upload_resumes': False,
                'can_view_resumes': True,
                'can_access_internal_db': False,
                'can_create_assessments': False,
                'can_view_analytics': True,
                'can_manage_settings': False,
                'can_manage_users': False,
            }
