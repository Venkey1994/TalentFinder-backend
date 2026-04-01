"""
User and Session Models
"""
from sqlalchemy import Column, String, Boolean, ForeignKey, DateTime, Text, Enum
from sqlalchemy.dialects.postgresql import UUID, ENUM as PG_ENUM
from sqlalchemy.orm import relationship
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import Base, TenantBase


class UserRole(str, enum.Enum):
    TENANT_ADMIN = "tenant_admin"
    ADMIN = "admin"  # Legacy alias for tenant_admin — stored in some tenant DBs
    RECRUITER = "recruiter"
    VIEWER = "viewer"
    BILLING_MANAGER = "billing_manager"  # RBAC03
    STANDARD_USER = "standard_user"  # RBAC04 - Default role with no implicit permissions


# PostgreSQL enum type matching database
# Note: billing_manager and standard_user roles are stored as string in tenant DB
# 'admin' is a legacy value present in some tenant schemas (alias for tenant_admin)
user_role_enum = PG_ENUM('tenant_admin', 'admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user', name='user_role', create_type=False)


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Note: No ForeignKey to tenants.id because in schema-based multi-tenancy,
    # the tenants table is in the landlord database, not in tenant schemas
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    user_display_id = Column(String(20), nullable=True)  # Human-readable ID e.g. US-01
    email = Column(String(255), nullable=False)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(255), nullable=False)
    # Use PostgreSQL enum type matching database
    role = Column(user_role_enum, nullable=False, default='viewer')
    phone = Column(String(50))
    avatar_url = Column(Text)
    is_active = Column(Boolean, default=True)
    last_login = Column(DateTime)
    must_reset_password = Column(Boolean, default=False)  # True for invite-created users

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
    can_archive_jd = Column(Boolean, default=False)
    can_disable_jd = Column(Boolean, default=False)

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
    can_download_assessment_pdf = Column(Boolean, default=False)
    can_view_hr_question_bank = Column(Boolean, default=False)
    can_create_hr_question_bank = Column(Boolean, default=False)
    can_update_hr_question_bank = Column(Boolean, default=False)
    can_delete_hr_question_bank = Column(Boolean, default=False)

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

    # Granular Billing/Settings View Permissions
    can_view_current_plan = Column(Boolean, default=False)
    can_view_payment_methods = Column(Boolean, default=False)
    can_view_billing_history = Column(Boolean, default=False)
    can_view_refund_history = Column(Boolean, default=False)
    can_view_dispute_history = Column(Boolean, default=False)
    can_view_general_settings = Column(Boolean, default=False)
    can_view_permissions_roles = Column(Boolean, default=False)
    can_view_api_management = Column(Boolean, default=False)
    can_view_branding = Column(Boolean, default=False)
    can_view_security_settings = Column(Boolean, default=False)

    # Granular Action Permissions — Billing
    can_upgrade_plan = Column(Boolean, default=False)         # Current Plan + Usage: Upgrade
    can_export_usage = Column(Boolean, default=False)         # Usage & Quotas: Export
    can_add_payment_method = Column(Boolean, default=False)   # Payment Methods: Add
    can_edit_payment_method = Column(Boolean, default=False)  # Payment Methods: Edit / Set Default
    can_delete_payment_method = Column(Boolean, default=False) # Payment Methods: Delete

    # Granular Action Permissions — Settings
    can_manage_permissions_roles = Column(Boolean, default=False)  # Permissions & Roles: Manage
    can_manage_api_management = Column(Boolean, default=False)     # API Management: Manage
    can_manage_branding = Column(Boolean, default=False)           # Branding & White Label: Manage
    can_manage_security_settings = Column(Boolean, default=False)  # Security Settings: Manage

    # ========================================================================
    # FEATURE FLAGS - Control access to advanced features
    # ========================================================================
    can_view_scoring = Column(Boolean, default=False)  # View resume scoring page/results
    can_run_scoring = Column(Boolean, default=False)   # Run scoring operations
    can_run_ai_interviews = Column(Boolean, default=False)
    can_view_ai_interviews = Column(Boolean, default=False)
    can_create_ai_interviews = Column(Boolean, default=False)
    can_update_ai_interviews = Column(Boolean, default=False)
    can_share_ai_interviews = Column(Boolean, default=False)
    can_invite_ai_interviews = Column(Boolean, default=False)
    can_publish_ai_interviews = Column(Boolean, default=False)
    can_archive_ai_interviews = Column(Boolean, default=False)
    can_delete_ai_interviews = Column(Boolean, default=False)
    can_view_ai_match = Column(Boolean, default=False)  # View AI talent match page/results
    can_run_ai_match = Column(Boolean, default=False)   # Run AI match operations
    can_bulk_operations = Column(Boolean, default=False)
    can_export = Column(Boolean, default=False)
    can_api_access = Column(Boolean, default=False)

    # ========================================================================
    # DEFAULT PERMISSIONS - Dashboard and Support (always visible)
    # ========================================================================
    can_view_dashboard = Column(Boolean, default=True)  # Default enabled for all users
    can_view_support = Column(Boolean, default=True)    # Default enabled for all users

    # Teams
    can_view_teams = Column(Boolean, default=False)
    can_create_teams = Column(Boolean, default=False)
    can_update_teams = Column(Boolean, default=False)
    can_delete_teams = Column(Boolean, default=False)
    can_view_team_usage = Column(Boolean, default=False)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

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
            'can_download_assessment_pdf': self.can_download_assessment_pdf,
            'can_view_hr_question_bank': self.can_view_hr_question_bank,
            'can_create_hr_question_bank': self.can_create_hr_question_bank,
            'can_update_hr_question_bank': self.can_update_hr_question_bank,
            'can_delete_hr_question_bank': self.can_delete_hr_question_bank,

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

            # Granular Billing/Settings View Permissions
            'can_view_current_plan': self.can_view_current_plan,
            'can_view_payment_methods': self.can_view_payment_methods,
            'can_view_billing_history': self.can_view_billing_history,
            'can_view_refund_history': self.can_view_refund_history,
            'can_view_dispute_history': self.can_view_dispute_history,
            'can_view_general_settings': self.can_view_general_settings,
            'can_view_permissions_roles': self.can_view_permissions_roles,
            'can_view_api_management': self.can_view_api_management,
            'can_view_branding': self.can_view_branding,
            'can_view_security_settings': self.can_view_security_settings,

            # Granular Action Permissions — Billing
            'can_upgrade_plan': self.can_upgrade_plan,
            'can_export_usage': self.can_export_usage,
            'can_add_payment_method': self.can_add_payment_method,
            'can_edit_payment_method': self.can_edit_payment_method,
            'can_delete_payment_method': self.can_delete_payment_method,

            # Granular Action Permissions — Settings
            'can_manage_permissions_roles': self.can_manage_permissions_roles,
            'can_manage_api_management': self.can_manage_api_management,
            'can_manage_branding': self.can_manage_branding,
            'can_manage_security_settings': self.can_manage_security_settings,

            # ========== Feature Flags ==========
            'can_view_scoring': self.can_view_scoring,
            'can_run_scoring': self.can_run_scoring,
            'can_run_ai_interviews': self.can_run_ai_interviews,
            'can_view_ai_interviews': self.can_view_ai_interviews,
            'can_create_ai_interviews': self.can_create_ai_interviews,
            'can_update_ai_interviews': self.can_update_ai_interviews,
            'can_share_ai_interviews': self.can_share_ai_interviews,
            'can_invite_ai_interviews': self.can_invite_ai_interviews,
            'can_publish_ai_interviews': self.can_publish_ai_interviews,
            'can_archive_ai_interviews': self.can_archive_ai_interviews,
            'can_delete_ai_interviews': self.can_delete_ai_interviews,
            'can_view_ai_match': self.can_view_ai_match,
            'can_run_ai_match': self.can_run_ai_match,
            'can_bulk_operations': self.can_bulk_operations,
            'can_export': self.can_export,
            'can_api_access': self.can_api_access,

            # ========== Default Permissions ==========
            'can_view_dashboard': self.can_view_dashboard,
            'can_view_support': self.can_view_support,

            # Teams
            'can_view_teams': self.can_view_teams,
            'can_create_teams': self.can_create_teams,
            'can_update_teams': self.can_update_teams,
            'can_delete_teams': self.can_delete_teams,
            'can_view_team_usage': self.can_view_team_usage,
        }

    # Note: UserSession is on TenantBase — no ORM relationship across registries

    def set_permissions_for_role(self):
        """
        Set default permissions based on role.

        IMPORTANT BEHAVIOR:
        - tenant_admin: Gets ALL permissions (full access bypass)
        - All other roles (recruiter, viewer, billing_manager, standard_user):
          NO AUTOMATIC PERMISSIONS - must be explicitly assigned

        This ensures:
        1. Tenant admin always has full access
        2. Non-admin users ONLY get permissions explicitly granted to them
        3. Frontend receives EXACTLY what was assigned, no role-based defaults
        """
        role_str = self.role.lower() if isinstance(self.role, str) else self.role.value

        if role_str in ("tenant_admin", "admin"):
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
            self.can_download_assessment_pdf = True
            self.can_view_hr_question_bank = True
            self.can_create_hr_question_bank = True
            self.can_update_hr_question_bank = True
            self.can_delete_hr_question_bank = True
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

            # Granular Billing/Settings View Permissions
            self.can_view_current_plan = True
            self.can_view_payment_methods = True
            self.can_view_billing_history = True
            self.can_view_refund_history = True
            self.can_view_dispute_history = True
            self.can_view_general_settings = True
            self.can_view_permissions_roles = True
            self.can_view_api_management = True
            self.can_view_branding = True
            self.can_view_security_settings = True

            # Granular Action Permissions — Billing
            self.can_upgrade_plan = True
            self.can_export_usage = True
            self.can_add_payment_method = True
            self.can_edit_payment_method = True
            self.can_delete_payment_method = True

            # Granular Action Permissions — Settings
            self.can_manage_permissions_roles = True
            self.can_manage_api_management = True
            self.can_manage_branding = True
            self.can_manage_security_settings = True

            # Feature Flags - ALL TRUE for tenant admin
            self.can_view_scoring = True
            self.can_run_scoring = True
            self.can_run_ai_interviews = True
            self.can_view_ai_interviews = True
            self.can_create_ai_interviews = True
            self.can_update_ai_interviews = True
            self.can_share_ai_interviews = True
            self.can_invite_ai_interviews = True
            self.can_publish_ai_interviews = True
            self.can_archive_ai_interviews = True
            self.can_delete_ai_interviews = True
            self.can_view_ai_match = True
            self.can_run_ai_match = True
            self.can_bulk_operations = True
            self.can_export = True
            self.can_api_access = True

            # Default Permissions - Always TRUE
            self.can_view_dashboard = True
            self.can_view_support = True

            # Teams
            self.can_view_teams = True
            self.can_create_teams = True
            self.can_update_teams = True
            self.can_delete_teams = True
            self.can_view_team_usage = True

        else:
            # All other roles (recruiter, viewer, billing_manager, standard_user):
            # NO AUTOMATIC PERMISSIONS - must be explicitly assigned
            # This ensures the frontend shows ONLY what was explicitly granted
            # Users with these roles start with zero permissions
            # Permissions must be assigned via User Management UI or API
            self._set_all_permissions_false()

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
        self.can_download_assessment_pdf = False
        self.can_view_hr_question_bank = False
        self.can_create_hr_question_bank = False
        self.can_update_hr_question_bank = False
        self.can_delete_hr_question_bank = False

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

        # Granular Billing/Settings View Permissions
        self.can_view_current_plan = False
        self.can_view_payment_methods = False
        self.can_view_billing_history = False
        self.can_view_refund_history = False
        self.can_view_dispute_history = False
        self.can_view_general_settings = False
        self.can_view_permissions_roles = False
        self.can_view_api_management = False
        self.can_view_branding = False
        self.can_view_security_settings = False

        # Granular Action Permissions — Billing
        self.can_upgrade_plan = False
        self.can_export_usage = False
        self.can_add_payment_method = False
        self.can_edit_payment_method = False
        self.can_delete_payment_method = False

        # Granular Action Permissions — Settings
        self.can_manage_permissions_roles = False
        self.can_manage_api_management = False
        self.can_manage_branding = False
        self.can_manage_security_settings = False

        # ========== Feature Flags ==========
        self.can_view_scoring = False
        self.can_run_scoring = False
        self.can_run_ai_interviews = False
        self.can_view_ai_interviews = False
        self.can_create_ai_interviews = False
        self.can_update_ai_interviews = False
        self.can_share_ai_interviews = False
        self.can_invite_ai_interviews = False
        self.can_publish_ai_interviews = False
        self.can_archive_ai_interviews = False
        self.can_delete_ai_interviews = False
        self.can_view_ai_match = False
        self.can_run_ai_match = False
        self.can_bulk_operations = False
        self.can_export = False
        self.can_api_access = False

        # ========== Default Permissions (always TRUE for all users) ==========
        self.can_view_dashboard = True
        self.can_view_support = True

        # Teams - default False for non-admins (must be explicitly granted)
        self.can_view_teams = False
        self.can_create_teams = False
        self.can_update_teams = False
        self.can_delete_teams = False
        self.can_view_team_usage = False

        # ✅ GRANULAR PERMISSIONS: Set 4 default minimum permissions for any role
        self.can_view_jd = True          # View JD (minimum default)
        self.can_view_resumes = True     # View resumes (minimum default) - set legacy field
        self.can_view_resumes_granular = True  # View resumes (granular) - set granular field too


class UserSession(TenantBase):
    __tablename__ = "user_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), nullable=False)  # No FK — users table is in a different registry
    refresh_token = Column(String(512), nullable=False)  # Store full token for comparison
    is_valid = Column(Boolean, default=True)
    device_info = Column(Text)
    ip_address = Column(String(50))
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=tz_now)
