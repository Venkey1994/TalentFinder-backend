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
    full_name = Column(String(255), nullable=False)
    # Use PostgreSQL enum type matching database
    role = Column(user_role_enum, nullable=False, default='viewer')
    phone = Column(String(50))
    avatar_url = Column(Text)
    is_active = Column(Boolean, default=True)
    last_login = Column(DateTime)

    # ========================================================================
    # LEGACY PERMISSIONS (Kept for backward compatibility)
    # ========================================================================
    can_create_jd = Column(Boolean, default=False)
    can_manage_jd = Column(Boolean, default=False)
    can_upload_resumes = Column(Boolean, default=False)
    can_view_resumes = Column(Boolean, default=False)
    can_access_internal_db = Column(Boolean, default=False)
    can_create_assessments = Column(Boolean, default=False)
    can_view_analytics = Column(Boolean, default=False)
    can_manage_settings = Column(Boolean, default=False)
    can_manage_users = Column(Boolean, default=False)
    can_manage_roles = Column(Boolean, default=False)
    can_view_billing = Column(Boolean, default=False)
    can_view_invoices = Column(Boolean, default=False)
    can_view_usage = Column(Boolean, default=False)

    # ========================================================================
    # GRANULAR PERMISSIONS - Full CRUD Control for Every Resource
    # ========================================================================

    # Job Descriptions (JD)
    can_view_jd = Column(Boolean, default=False)
    can_update_jd = Column(Boolean, default=False)
    can_delete_jd = Column(Boolean, default=False)

    # Resumes
    can_view_resumes_granular = Column(Boolean, default=False)  # Separate from legacy
    can_create_resumes = Column(Boolean, default=False)
    can_update_resumes = Column(Boolean, default=False)
    can_delete_resumes = Column(Boolean, default=False)

    # Internal Database
    can_view_internal_db = Column(Boolean, default=False)
    can_create_internal_db = Column(Boolean, default=False)
    can_update_internal_db = Column(Boolean, default=False)
    can_delete_internal_db = Column(Boolean, default=False)

    # Assessments
    can_view_assessments = Column(Boolean, default=False)
    can_update_assessments = Column(Boolean, default=False)
    can_delete_assessments = Column(Boolean, default=False)

    # Analytics
    can_view_analytics_granular = Column(Boolean, default=False)  # Separate from legacy
    can_export_analytics = Column(Boolean, default=False)

    # Settings
    can_view_settings = Column(Boolean, default=False)
    can_update_settings = Column(Boolean, default=False)
    can_delete_settings = Column(Boolean, default=False)

    # Users
    can_view_users = Column(Boolean, default=False)
    can_create_users = Column(Boolean, default=False)
    can_update_users = Column(Boolean, default=False)
    can_delete_users = Column(Boolean, default=False)

    # Roles
    can_view_roles = Column(Boolean, default=False)
    can_create_roles = Column(Boolean, default=False)
    can_update_roles = Column(Boolean, default=False)
    can_delete_roles = Column(Boolean, default=False)

    # Billing & Subscriptions
    can_view_billing_granular = Column(Boolean, default=False)  # Separate from legacy
    can_manage_billing = Column(Boolean, default=False)
    can_update_billing = Column(Boolean, default=False)

    # Invoices & Payments
    can_view_invoices_granular = Column(Boolean, default=False)  # Separate from legacy
    can_create_invoices = Column(Boolean, default=False)
    can_update_invoices = Column(Boolean, default=False)
    can_delete_invoices = Column(Boolean, default=False)

    # Usage & Quotas
    can_view_usage_granular = Column(Boolean, default=False)  # Separate from legacy
    can_manage_usage = Column(Boolean, default=False)

    # ========================================================================
    # FEATURE FLAGS - Control access to advanced features
    # ========================================================================
    can_run_scoring = Column(Boolean, default=False)
    can_run_ai_interviews = Column(Boolean, default=False)
    can_run_ai_match = Column(Boolean, default=False)
    can_bulk_operations = Column(Boolean, default=False)
    can_export = Column(Boolean, default=False)
    can_api_access = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def permissions(self):
        """Return ALL permissions (legacy + granular) as API response"""
        return {
            # ========== Legacy fields (backward compatibility) ==========
            'can_create_jd': self.can_create_jd,
            'can_manage_jd': self.can_manage_jd,
            'can_upload_resumes': self.can_upload_resumes,
            'can_view_resumes': self.can_view_resumes,
            'can_access_internal_db': self.can_access_internal_db,
            'can_create_assessments': self.can_create_assessments,
            'can_view_analytics': self.can_view_analytics,
            'can_manage_settings': self.can_manage_settings,
            'can_manage_users': self.can_manage_users,
            'can_manage_roles': self.can_manage_roles,
            'can_view_billing': self.can_view_billing,
            'can_view_invoices': self.can_view_invoices,
            'can_view_usage': self.can_view_usage,

            # ========== Granular Permissions - Full CRUD ==========
            # Job Descriptions
            'can_view_jd': self.can_view_jd,
            'can_update_jd': self.can_update_jd,
            'can_delete_jd': self.can_delete_jd,

            # Resumes
            'can_view_resumes_granular': self.can_view_resumes_granular,
            'can_create_resumes': self.can_create_resumes,
            'can_update_resumes': self.can_update_resumes,
            'can_delete_resumes': self.can_delete_resumes,

            # Internal Database
            'can_view_internal_db': self.can_view_internal_db,
            'can_create_internal_db': self.can_create_internal_db,
            'can_update_internal_db': self.can_update_internal_db,
            'can_delete_internal_db': self.can_delete_internal_db,

            # Assessments
            'can_view_assessments': self.can_view_assessments,
            'can_update_assessments': self.can_update_assessments,
            'can_delete_assessments': self.can_delete_assessments,

            # Analytics
            'can_view_analytics_granular': self.can_view_analytics_granular,
            'can_export_analytics': self.can_export_analytics,

            # Settings
            'can_view_settings': self.can_view_settings,
            'can_update_settings': self.can_update_settings,
            'can_delete_settings': self.can_delete_settings,

            # Users
            'can_view_users': self.can_view_users,
            'can_create_users': self.can_create_users,
            'can_update_users': self.can_update_users,
            'can_delete_users': self.can_delete_users,

            # Roles
            'can_view_roles': self.can_view_roles,
            'can_create_roles': self.can_create_roles,
            'can_update_roles': self.can_update_roles,
            'can_delete_roles': self.can_delete_roles,

            # Billing & Subscriptions
            'can_view_billing_granular': self.can_view_billing_granular,
            'can_manage_billing': self.can_manage_billing,
            'can_update_billing': self.can_update_billing,

            # Invoices & Payments
            'can_view_invoices_granular': self.can_view_invoices_granular,
            'can_create_invoices': self.can_create_invoices,
            'can_update_invoices': self.can_update_invoices,
            'can_delete_invoices': self.can_delete_invoices,

            # Usage & Quotas
            'can_view_usage_granular': self.can_view_usage_granular,
            'can_manage_usage': self.can_manage_usage,

            # ========== Feature Flags ==========
            'can_run_scoring': self.can_run_scoring,
            'can_run_ai_interviews': self.can_run_ai_interviews,
            'can_run_ai_match': self.can_run_ai_match,
            'can_bulk_operations': self.can_bulk_operations,
            'can_export': self.can_export,
            'can_api_access': self.can_api_access,
        }

    # Relationships (removed back_populates to Tenant since it uses different DB)
    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")

    def set_permissions_for_role(self):
        """Set default permissions based on role - includes granular permissions"""
        role_str = self.role.lower() if isinstance(self.role, str) else self.role.value

        if role_str == "tenant_admin":
            # Tenant Admin - Full access to EVERYTHING
            # Legacy permissions
            self.can_create_jd = True
            self.can_manage_jd = True
            self.can_upload_resumes = True
            self.can_view_resumes = True
            self.can_access_internal_db = True
            self.can_create_assessments = True
            self.can_view_analytics = True
            self.can_manage_settings = True
            self.can_manage_users = True
            self.can_manage_roles = True
            self.can_view_billing = True
            self.can_view_invoices = True
            self.can_view_usage = True

            # Granular permissions - ALL TRUE
            # Job Descriptions
            self.can_view_jd = True
            self.can_update_jd = True
            self.can_delete_jd = True
            # Resumes
            self.can_view_resumes_granular = True
            self.can_create_resumes = True
            self.can_update_resumes = True
            self.can_delete_resumes = True
            # Internal Database
            self.can_view_internal_db = True
            self.can_create_internal_db = True
            self.can_update_internal_db = True
            self.can_delete_internal_db = True
            # Assessments
            self.can_view_assessments = True
            self.can_update_assessments = True
            self.can_delete_assessments = True
            # Analytics
            self.can_view_analytics_granular = True
            self.can_export_analytics = True
            # Settings
            self.can_view_settings = True
            self.can_update_settings = True
            self.can_delete_settings = True
            # Users
            self.can_view_users = True
            self.can_create_users = True
            self.can_update_users = True
            self.can_delete_users = True
            # Roles
            self.can_view_roles = True
            self.can_create_roles = True
            self.can_update_roles = True
            self.can_delete_roles = True
            # Billing & Subscriptions
            self.can_view_billing_granular = True
            self.can_manage_billing = True
            self.can_update_billing = True
            # Invoices & Payments
            self.can_view_invoices_granular = True
            self.can_create_invoices = True
            self.can_update_invoices = True
            self.can_delete_invoices = True
            # Usage & Quotas
            self.can_view_usage_granular = True
            self.can_manage_usage = True

            # Feature Flags - ALL TRUE for tenant admin
            self.can_run_scoring = True
            self.can_run_ai_interviews = True
            self.can_run_ai_match = True
            self.can_bulk_operations = True
            self.can_export = True
            self.can_api_access = True

        elif role_str == "recruiter":
            # Recruiter - Full operational access, no admin/billing
            # Legacy permissions
            self.can_create_jd = True
            self.can_manage_jd = True
            self.can_upload_resumes = True
            self.can_view_resumes = True
            self.can_access_internal_db = True
            self.can_create_assessments = True
            self.can_view_analytics = True
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_manage_roles = False
            self.can_view_billing = False
            self.can_view_invoices = False
            self.can_view_usage = False
            # Granular permissions
            # Job Descriptions
            self.can_view_jd = True
            self.can_update_jd = True
            self.can_delete_jd = True
            # Resumes
            self.can_view_resumes_granular = True
            self.can_create_resumes = True
            self.can_update_resumes = True
            self.can_delete_resumes = True
            # Internal Database
            self.can_view_internal_db = True
            self.can_create_internal_db = True
            self.can_update_internal_db = True
            self.can_delete_internal_db = True
            # Assessments
            self.can_view_assessments = True
            self.can_update_assessments = True
            self.can_delete_assessments = True
            # Analytics
            self.can_view_analytics_granular = True
            self.can_export_analytics = True
            # Settings
            self.can_view_settings = False
            self.can_update_settings = False
            self.can_delete_settings = False
            # Users
            self.can_view_users = False
            self.can_create_users = False
            self.can_update_users = False
            self.can_delete_users = False
            # Roles
            self.can_view_roles = False
            self.can_create_roles = False
            self.can_update_roles = False
            self.can_delete_roles = False
            # Billing
            self.can_view_billing_granular = False
            self.can_manage_billing = False
            self.can_update_billing = False
            # Invoices
            self.can_view_invoices_granular = False
            self.can_create_invoices = False
            self.can_update_invoices = False
            self.can_delete_invoices = False
            # Usage
            self.can_view_usage_granular = False
            self.can_manage_usage = False

            # Feature Flags - Operational features only
            self.can_run_scoring = True
            self.can_run_ai_interviews = True
            self.can_run_ai_match = True
            self.can_bulk_operations = True
            self.can_export = True
            self.can_api_access = False  # No API access by default

        elif role_str == "billing_manager":
            # Billing Manager - Read-only billing access, analytics
            # Legacy permissions
            self.can_create_jd = False
            self.can_manage_jd = False
            self.can_upload_resumes = False
            self.can_view_resumes = False
            self.can_access_internal_db = False
            self.can_create_assessments = False
            self.can_view_analytics = True
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_manage_roles = False
            self.can_view_billing = True
            self.can_view_invoices = True
            self.can_view_usage = True
            # Granular permissions
            # Job Descriptions
            self.can_view_jd = False
            self.can_update_jd = False
            self.can_delete_jd = False
            # Resumes
            self.can_view_resumes_granular = False
            self.can_create_resumes = False
            self.can_update_resumes = False
            self.can_delete_resumes = False
            # Internal Database
            self.can_view_internal_db = False
            self.can_create_internal_db = False
            self.can_update_internal_db = False
            self.can_delete_internal_db = False
            # Assessments
            self.can_view_assessments = False
            self.can_update_assessments = False
            self.can_delete_assessments = False
            # Analytics
            self.can_view_analytics_granular = True
            self.can_export_analytics = True
            # Settings
            self.can_view_settings = False
            self.can_update_settings = False
            self.can_delete_settings = False
            # Users
            self.can_view_users = False
            self.can_create_users = False
            self.can_update_users = False
            self.can_delete_users = False
            # Roles
            self.can_view_roles = False
            self.can_create_roles = False
            self.can_update_roles = False
            self.can_delete_roles = False
            # Billing
            self.can_view_billing_granular = True
            self.can_manage_billing = False  # Can view but not manage
            self.can_update_billing = False
            # Invoices
            self.can_view_invoices_granular = True
            self.can_create_invoices = False
            self.can_update_invoices = False
            self.can_delete_invoices = False
            # Usage
            self.can_view_usage_granular = True
            self.can_manage_usage = False

            # Feature Flags - Analytics/reporting features only
            self.can_run_scoring = False
            self.can_run_ai_interviews = False
            self.can_run_ai_match = False
            self.can_bulk_operations = False
            self.can_export = True  # Can export reports
            self.can_api_access = False

        elif role_str == "standard_user":
            # Standard User - ZERO implicit permissions
            # All permissions must be explicitly granted
            self._set_all_permissions_false()

        else:  # viewer
            # Viewer - Read-only access to core features
            # Legacy permissions
            self.can_create_jd = False
            self.can_manage_jd = False
            self.can_upload_resumes = False
            self.can_view_resumes = True
            self.can_access_internal_db = False
            self.can_create_assessments = False
            self.can_view_analytics = True
            self.can_manage_settings = False
            self.can_manage_users = False
            self.can_manage_roles = False
            self.can_view_billing = False
            self.can_view_invoices = False
            self.can_view_usage = False
            # Granular permissions
            # Job Descriptions
            self.can_view_jd = True
            self.can_update_jd = False
            self.can_delete_jd = False
            # Resumes
            self.can_view_resumes_granular = True
            self.can_create_resumes = False
            self.can_update_resumes = False
            self.can_delete_resumes = False
            # Internal Database
            self.can_view_internal_db = False
            self.can_create_internal_db = False
            self.can_update_internal_db = False
            self.can_delete_internal_db = False
            # Assessments
            self.can_view_assessments = True
            self.can_update_assessments = False
            self.can_delete_assessments = False
            # Analytics
            self.can_view_analytics_granular = True
            self.can_export_analytics = False
            # Settings
            self.can_view_settings = False
            self.can_update_settings = False
            self.can_delete_settings = False
            # Users
            self.can_view_users = False
            self.can_create_users = False
            self.can_update_users = False
            self.can_delete_users = False
            # Roles
            self.can_view_roles = False
            self.can_create_roles = False
            self.can_update_roles = False
            self.can_delete_roles = False
            # Billing
            self.can_view_billing_granular = False
            self.can_manage_billing = False
            self.can_update_billing = False
            # Invoices
            self.can_view_invoices_granular = False
            self.can_create_invoices = False
            self.can_update_invoices = False
            self.can_delete_invoices = False
            # Usage
            self.can_view_usage_granular = False
            self.can_manage_usage = False

            # Feature Flags - Read-only features
            self.can_run_scoring = False
            self.can_run_ai_interviews = False
            self.can_run_ai_match = False
            self.can_bulk_operations = False
            self.can_export = False
            self.can_api_access = False

    def _set_all_permissions_false(self):
        """Helper method to set ALL permissions to False"""
        # ========== Legacy permissions ==========
        self.can_create_jd = False
        self.can_manage_jd = False
        self.can_upload_resumes = False
        self.can_view_resumes = False
        self.can_access_internal_db = False
        self.can_create_assessments = False
        self.can_view_analytics = False
        self.can_manage_settings = False
        self.can_manage_users = False
        self.can_manage_roles = False
        self.can_view_billing = False
        self.can_view_invoices = False
        self.can_view_usage = False

        # ========== Granular permissions ==========
        # Job Descriptions
        self.can_view_jd = False
        self.can_update_jd = False
        self.can_delete_jd = False

        # Resumes
        self.can_view_resumes_granular = False
        self.can_create_resumes = False
        self.can_update_resumes = False
        self.can_delete_resumes = False

        # Internal Database
        self.can_view_internal_db = False
        self.can_create_internal_db = False
        self.can_update_internal_db = False
        self.can_delete_internal_db = False

        # Assessments
        self.can_view_assessments = False
        self.can_update_assessments = False
        self.can_delete_assessments = False

        # Analytics
        self.can_view_analytics_granular = False
        self.can_export_analytics = False

        # Settings
        self.can_view_settings = False
        self.can_update_settings = False
        self.can_delete_settings = False

        # Users
        self.can_view_users = False
        self.can_create_users = False
        self.can_update_users = False
        self.can_delete_users = False

        # Roles
        self.can_view_roles = False
        self.can_create_roles = False
        self.can_update_roles = False
        self.can_delete_roles = False

        # Billing & Subscriptions
        self.can_view_billing_granular = False
        self.can_manage_billing = False
        self.can_update_billing = False

        # Invoices & Payments
        self.can_view_invoices_granular = False
        self.can_create_invoices = False
        self.can_update_invoices = False
        self.can_delete_invoices = False

        # Usage & Quotas
        self.can_view_usage_granular = False
        self.can_manage_usage = False

        # ========== Feature Flags ==========
        self.can_run_scoring = False
        self.can_run_ai_interviews = False
        self.can_run_ai_match = False
        self.can_bulk_operations = False
        self.can_export = False
        self.can_api_access = False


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
