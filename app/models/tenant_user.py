"""
Tenant User Model
This model is used for tenant-isolated databases where users table has different schema
"""
from sqlalchemy import Column, String, Boolean, DateTime, Text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase


class TenantUserRole(str, enum.Enum):
    ADMIN = "admin"
    RECRUITER = "recruiter"
    VIEWER = "viewer"
    BILLING_MANAGER = "billing_manager"  # RBAC03
    STANDARD_USER = "standard_user"  # RBAC04 - Default role with no implicit permissions


class TenantUser(TenantBase):
    """
    User model for tenant-isolated databases.
    This differs from the main User model - no tenant_id, uses full_name, permissions as JSON.
    """
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, unique=True)
    password = Column(String(255), nullable=False)  # Password column in tenant DB
    full_name = Column(String(255), nullable=False)
    avatar_url = Column(Text)
    phone = Column(String(50))
    job_title = Column(String(255))
    department = Column(String(255))

    # Role as plain string (not enum)
    role = Column(String(50), nullable=False, default='recruiter')

    # Permissions as JSON (legacy, for backward compatibility)
    permissions = Column(JSONB, default={})

    # Legacy Permissions (boolean columns - backward compatibility)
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

    # RBAC03: Billing permissions
    can_view_billing = Column(Boolean, default=False)
    can_view_invoices = Column(Boolean, default=False)
    can_view_usage = Column(Boolean, default=False)

    # Granular permissions - Job Descriptions
    can_view_jd = Column(Boolean, default=False)
    can_update_jd = Column(Boolean, default=False)
    can_delete_jd = Column(Boolean, default=False)
    can_archive_jd = Column(Boolean, default=False)
    can_disable_jd = Column(Boolean, default=False)

    # Granular permissions - Resumes
    can_view_resumes_granular = Column(Boolean, default=False)
    can_create_resumes = Column(Boolean, default=False)
    can_update_resumes = Column(Boolean, default=False)
    can_delete_resumes = Column(Boolean, default=False)

    # Granular permissions - Internal Database
    can_view_internal_db = Column(Boolean, default=False)
    can_create_internal_db = Column(Boolean, default=False)
    can_update_internal_db = Column(Boolean, default=False)
    can_delete_internal_db = Column(Boolean, default=False)

    # Granular permissions - Assessments
    can_view_assessments = Column(Boolean, default=False)
    can_update_assessments = Column(Boolean, default=False)
    can_delete_assessments = Column(Boolean, default=False)
    can_download_assessment_pdf = Column(Boolean, default=False)
    can_view_hr_question_bank = Column(Boolean, default=False)
    can_create_hr_question_bank = Column(Boolean, default=False)
    can_update_hr_question_bank = Column(Boolean, default=False)
    can_delete_hr_question_bank = Column(Boolean, default=False)

    # Granular permissions - Analytics
    can_view_analytics_granular = Column(Boolean, default=False)
    can_export_analytics = Column(Boolean, default=False)

    # Granular permissions - Settings
    can_view_settings = Column(Boolean, default=False)
    can_update_settings = Column(Boolean, default=False)
    can_delete_settings = Column(Boolean, default=False)

    # Granular permissions - Users
    can_view_users = Column(Boolean, default=False)
    can_create_users = Column(Boolean, default=False)
    can_update_users = Column(Boolean, default=False)
    can_delete_users = Column(Boolean, default=False)

    # Granular permissions - Roles
    can_view_roles = Column(Boolean, default=False)
    can_create_roles = Column(Boolean, default=False)
    can_update_roles = Column(Boolean, default=False)
    can_delete_roles = Column(Boolean, default=False)

    # Granular permissions - Billing
    can_view_billing_granular = Column(Boolean, default=False)
    can_manage_billing = Column(Boolean, default=False)
    can_update_billing = Column(Boolean, default=False)

    # Granular permissions - Invoices
    can_view_invoices_granular = Column(Boolean, default=False)
    can_create_invoices = Column(Boolean, default=False)
    can_update_invoices = Column(Boolean, default=False)
    can_delete_invoices = Column(Boolean, default=False)

    # Granular permissions - Usage
    can_view_usage_granular = Column(Boolean, default=False)
    can_manage_usage = Column(Boolean, default=False)

    # Granular permissions - Teams
    can_view_teams = Column(Boolean, default=False)
    can_create_teams = Column(Boolean, default=False)
    can_update_teams = Column(Boolean, default=False)
    can_delete_teams = Column(Boolean, default=False)

    # Granular permissions - Team Usage
    can_view_team_usage = Column(Boolean, default=False)

    # RBAC06: Feature flags permissions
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

    # Status
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    verification_token = Column(String(255))

    # Login tracking
    last_login = Column(DateTime)

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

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
                'can_view_billing': True,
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
                'can_view_billing': False,
            }
        elif role_str == "billing_manager":
            # RBAC03: Billing Manager - read-only billing access, no operational capabilities
            return {
                'can_create_jd': False,
                'can_manage_jd': False,
                'can_upload_resumes': False,
                'can_view_resumes': False,
                'can_access_internal_db': False,
                'can_create_assessments': False,
                'can_view_analytics': True,  # Can view usage analytics
                'can_manage_settings': False,
                'can_manage_users': False,
                'can_view_billing': True,  # Core permission for Billing Manager
                'can_view_invoices': True,
                'can_view_usage': True,
            }
        elif role_str == "standard_user":
            # RBAC04: Standard User - ZERO implicit permissions
            # All access must be explicitly granted by Tenant Admin
            return {
                'can_create_jd': False,
                'can_manage_jd': False,
                'can_upload_resumes': False,
                'can_view_resumes': False,
                'can_access_internal_db': False,
                'can_create_assessments': False,
                'can_view_analytics': False,
                'can_manage_settings': False,
                'can_manage_users': False,
                'can_view_billing': False,
                'can_view_invoices': False,
                'can_view_usage': False,
                'can_run_ai_interviews': False,
                'can_run_scoring': False,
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
                'can_view_billing': False,
            }
