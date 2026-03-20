"""
RBAC Models - Role-Based Access Control
Supports dynamic roles, permissions, and user-role assignments
"""
from sqlalchemy import Column, String, Boolean, ForeignKey, DateTime, Text, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from datetime import datetime
from app.utils.tz import tz_now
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
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    role_permissions = relationship("RolePermission", back_populates="permission", cascade="all, delete-orphan")


class Role(Base):
    """
    Role model - represents roles that can be assigned to users
    Supports role hierarchy via parent_role_id
    Stored in tenant database (no tenant_id needed)

    Visibility rules:
    - Seeded roles (created_by=NULL): Visible to ALL owners
    - Custom roles (created_by=UUID): Only visible to the owner who created them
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
    created_by = Column(UUID(as_uuid=True), nullable=True, index=True)  # NULL = seeded role (visible to all), UUID = custom role (visible to creator only)
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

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
    granted_at = Column(DateTime, default=tz_now)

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
    assigned_at = Column(DateTime, default=tz_now)
    expires_at = Column(DateTime)  # Optional expiration for temporary role assignments
    is_active = Column(Boolean, default=True)

    # Relationships
    role = relationship("Role", back_populates="user_roles")


# NOTE: RBACAuditLog has been removed - RBAC audit logs now use the main audit_logs table
# with action filters: role_create, role_update, role_delete, user_role_change, permission_update


# Permission codes as constants for easy reference
class PermissionCodes:
    # Job Descriptions
    JD_CREATE = "jd:create"
    JD_READ = "jd:read"
    JD_UPDATE = "jd:update"
    JD_DELETE = "jd:delete"
    JD_ARCHIVE = "jd:archive"
    JD_DISABLE = "jd:disable"

    # Resume Scoring
    SCORING_READ = "scoring:read"
    SCORING_SCORE = "scoring:score"
    SCORING_EXPORT = "scoring:export"
    SCORING_DOWNLOAD = "scoring:download"
    SCORING_DELETE = "scoring:delete"

    # AI Talent Match
    AI_MATCH_READ = "ai_match:read"
    AI_MATCH_RUN = "ai_match:run"
    AI_MATCH_APPLY = "ai_match:apply"
    AI_MATCH_DELETE = "ai_match:delete"
    AI_MATCH_EXPORT = "ai_match:export"

    # My Resumes
    MY_RESUMES_READ = "my_resumes:read"
    MY_RESUMES_UPLOAD = "my_resumes:upload"
    MY_RESUMES_DELETE = "my_resumes:delete"
    MY_RESUMES_ARCHIVE = "my_resumes:archive"
    MY_RESUMES_APPLY_ASSESSMENT = "my_resumes:apply_assessment"

    # Internal Database
    INTERNAL_DB_READ = "internal_db:read"
    INTERNAL_DB_UPLOAD = "internal_db:upload"
    INTERNAL_DB_DELETE = "internal_db:delete"
    INTERNAL_DB_ARCHIVE = "internal_db:archive"
    INTERNAL_DB_APPLY_ASSESSMENT = "internal_db:apply_assessment"

    # Resumes (Legacy)
    RESUMES_CREATE = "resumes:create"
    RESUMES_READ = "resumes:read"
    RESUMES_UPDATE = "resumes:update"
    RESUMES_DELETE = "resumes:delete"

    # Assessments
    ASSESSMENTS_CREATE = "assessments:create"
    ASSESSMENTS_READ = "assessments:read"
    ASSESSMENTS_UPDATE = "assessments:update"
    ASSESSMENTS_DELETE = "assessments:delete"
    ASSESSMENTS_ARCHIVE = "assessments:archive"
    ASSESSMENTS_INVITE = "assessments:invite"
    ASSESSMENTS_REVIEW = "assessments:review"
    ASSESSMENTS_EXPORT = "assessments:export"

    # Analytics
    ANALYTICS_READ = "analytics:read"

    # Billing
    BILLING_READ = "billing:read"
    CURRENT_PLAN_READ = "current_plan:read"
    CURRENT_PLAN_UPGRADE = "current_plan:upgrade"
    USAGE_READ = "usage:read"
    USAGE_UPGRADE = "usage:upgrade"
    USAGE_EXPORT = "usage:export"
    PAYMENT_METHODS_READ = "payment_methods:read"
    PAYMENT_METHODS_CREATE = "payment_methods:create"
    PAYMENT_METHODS_UPDATE = "payment_methods:update"
    PAYMENT_METHODS_DELETE = "payment_methods:delete"
    BILLING_HISTORY_VIEW = "billing_history:view"
    REFUND_HISTORY_VIEW = "refund_history:view"
    DISPUTE_HISTORY_VIEW = "dispute_history:view"

    # Settings
    SETTINGS_READ = "settings:read"
    SETTINGS_UPDATE = "settings:update"
    GENERAL_SETTINGS_READ = "general_settings:read"
    GENERAL_SETTINGS_UPDATE = "general_settings:update"
    PERMISSIONS_ROLES_READ = "permissions_roles:read"
    PERMISSIONS_ROLES_UPDATE = "permissions_roles:update"
    API_MANAGEMENT_READ = "api_management:read"
    API_MANAGEMENT_UPDATE = "api_management:update"
    BRANDING_READ = "branding:read"
    BRANDING_UPDATE = "branding:update"

    # Support
    SUPPORT_READ = "support:read"
    SECURITY_SETTINGS_READ = "security_settings:read"
    SECURITY_SETTINGS_UPDATE = "security_settings:update"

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

    # Teams (CRUD)
    TEAMS_CREATE = "teams:create"
    TEAMS_READ = "teams:read"
    TEAMS_UPDATE = "teams:update"
    TEAMS_DELETE = "teams:delete"
    TEAMS_VIEW = "teams:view"

    # Team Usage
    TEAM_USAGE_READ = "team_usage:read"

    # Analytics
    ANALYTICS_EXPORT = "analytics:export"


# Module definitions for frontend grouping
PERMISSION_MODULES = {
    "jd": "Job Descriptions",
    "scoring": "Resume Scoring",
    "ai_match": "AI Talent Match",
    "my_resumes": "My Resumes",
    "internal_db": "Internal Database",
    "resumes": "Resumes",
    "assessments": "Assessments",
    "analytics": "Analytics",
    "billing": "Billing",
    "current_plan": "Current Plan",
    "usage": "Usage & Quotas",
    "payment_methods": "Payment Methods",
    "billing_history": "Billing History",
    "refund_history": "Refund History",
    "dispute_history": "Dispute History",
    "settings": "Settings",
    "general_settings": "General Settings",
    "permissions_roles": "Permissions & Roles",
    "api_management": "API Management",
    "branding": "Branding & White Label",
    "support": "Support",
    "security_settings": "Security Settings",
    "users": "Users",
    "roles": "Roles",
    "teams": "Teams",
    "team_usage": "Team Usage",
}
