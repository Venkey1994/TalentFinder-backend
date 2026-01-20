"""
RBAC Models - Role-Based Access Control
Supports dynamic roles, permissions, and user-role assignments
"""
from sqlalchemy import Column, String, Boolean, ForeignKey, DateTime, Text, Integer, JSON, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid

from app.database import Base


class Permission(Base):
    """
    Permission model - represents individual permissions
    Permissions are system-defined and cannot be modified by tenants
    """
    __tablename__ = "permissions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(100), unique=True, nullable=False)  # e.g., "jd:create"
    name = Column(String(255), nullable=False)
    description = Column(Text)
    module = Column(String(50), nullable=False)  # e.g., "jd", "resumes", "users"
    action = Column(String(50), nullable=False)  # e.g., "create", "read", "update", "delete"
    is_system = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    role_permissions = relationship("RolePermission", back_populates="permission", cascade="all, delete-orphan")


class Role(Base):
    """
    Role model - represents roles that can be assigned to users
    Supports role hierarchy via parent_role_id
    Stored in tenant database (no tenant_id needed)
    """
    __tablename__ = "roles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(100), nullable=False, unique=True)  # e.g., "admin", "recruiter", "custom_role"
    name = Column(String(255), nullable=False)
    description = Column(Text)
    is_system = Column(Boolean, default=False)  # System roles cannot be deleted
    is_default = Column(Boolean, default=False)  # Default role for new users
    priority = Column(Integer, default=0)  # Higher priority = more permissions in conflicts
    parent_role_id = Column(Integer, ForeignKey("roles.id", ondelete="SET NULL"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    role_permissions = relationship("RolePermission", back_populates="role", cascade="all, delete-orphan")
    user_roles = relationship("UserRole", back_populates="role", cascade="all, delete-orphan")
    parent_role = relationship("Role", remote_side=[id], backref="child_roles")

    def get_all_permissions(self, db_session=None):
        """
        Get all permissions for this role including inherited permissions from parent roles.
        Returns list of permission codes.
        """
        permissions = set()

        # Add direct permissions
        for rp in self.role_permissions:
            permissions.add(rp.permission.code)

        # Add inherited permissions from parent role
        if self.parent_role:
            parent_perms = self.parent_role.get_all_permissions(db_session)
            permissions.update(parent_perms)

        return list(permissions)


class RolePermission(Base):
    """
    Junction table for Role-Permission many-to-many relationship
    """
    __tablename__ = "role_permissions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    permission_id = Column(Integer, ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False)
    granted_by = Column(UUID(as_uuid=True))
    granted_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    role = relationship("Role", back_populates="role_permissions")
    permission = relationship("Permission", back_populates="role_permissions")

    # Unique constraint to prevent duplicate role-permission assignments
    __table_args__ = (
        UniqueConstraint('role_id', 'permission_id', name='uq_role_permission'),
    )


class UserRole(Base):
    """
    Junction table for User-Role many-to-many relationship
    Supports role expiration and multiple roles per user
    """
    __tablename__ = "user_roles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(UUID(as_uuid=True), nullable=False)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    assigned_by = Column(UUID(as_uuid=True))
    assigned_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime)  # Optional expiration for temporary role assignments
    is_active = Column(Boolean, default=True)

    # Relationships
    role = relationship("Role", back_populates="user_roles")


class RBACAuditLog(Base):
    """
    Audit log for RBAC changes - tracks all permission and role modifications
    Stored in tenant database (no tenant_id needed)
    """
    __tablename__ = "rbac_audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    action = Column(String(50), nullable=False)  # e.g., "role_created", "permission_granted"
    entity_type = Column(String(50), nullable=False)  # e.g., "role", "user_role", "role_permission"
    entity_id = Column(String(100), nullable=False)  # ID of the affected entity
    entity_name = Column(String(255))  # Name for readability
    changes = Column(JSON)  # JSON object with before/after values
    performed_by = Column(UUID(as_uuid=True), nullable=False)
    performed_by_name = Column(String(255))
    performed_at = Column(DateTime, default=datetime.utcnow)
    ip_address = Column(String(50))
    user_agent = Column(Text)


# Permission codes as constants for easy reference
class PermissionCodes:
    # Job Descriptions
    JD_CREATE = "jd:create"
    JD_READ = "jd:read"
    JD_UPDATE = "jd:update"
    JD_DELETE = "jd:delete"

    # Resumes
    RESUMES_CREATE = "resumes:create"
    RESUMES_READ = "resumes:read"
    RESUMES_UPDATE = "resumes:update"
    RESUMES_DELETE = "resumes:delete"

    # Internal Database
    INTERNAL_DB_READ = "internal_db:read"

    # Assessments
    ASSESSMENTS_CREATE = "assessments:create"
    ASSESSMENTS_READ = "assessments:read"
    ASSESSMENTS_UPDATE = "assessments:update"
    ASSESSMENTS_DELETE = "assessments:delete"

    # Analytics
    ANALYTICS_READ = "analytics:read"

    # Settings
    SETTINGS_READ = "settings:read"
    SETTINGS_UPDATE = "settings:update"

    # Users
    USERS_CREATE = "users:create"
    USERS_READ = "users:read"
    USERS_UPDATE = "users:update"
    USERS_DELETE = "users:delete"

    # Roles
    ROLES_CREATE = "roles:create"
    ROLES_READ = "roles:read"
    ROLES_UPDATE = "roles:update"
    ROLES_DELETE = "roles:delete"


# Module definitions for frontend grouping
PERMISSION_MODULES = {
    "jd": "Job Descriptions",
    "resumes": "Resumes",
    "internal_db": "Internal Database",
    "assessments": "Assessments",
    "analytics": "Analytics",
    "settings": "Settings",
    "users": "Users",
    "roles": "Roles",
}
