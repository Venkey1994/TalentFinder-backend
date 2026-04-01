"""
User Schemas
"""
from datetime import datetime
from typing import Optional, List, Union
from uuid import UUID
from pydantic import BaseModel, EmailStr, field_validator

from app.models.user import UserRole


class UserCreate(BaseModel):
    email: EmailStr
    password: Optional[str] = None  # If None, backend generates temp password and emails the user
    name: str
    role: str = "standard_user"  # RBAC04: Default to standard_user (zero implicit permissions)
    phone: Optional[str] = None
    # RBAC integration: Accept role_id and permission_ids from frontend
    role_id: Optional[int] = None  # RBAC role ID
    permission_ids: Optional[List[int]] = None  # List of RBAC permission IDs
    permission_codes: Optional[List[str]] = None  # List of RBAC permission codes
    # Legacy boolean permissions (will be auto-populated from RBAC if role_id/permission_ids provided)
    can_create_jd: bool = False
    can_manage_jd: bool = False
    can_upload_resumes: bool = True
    can_view_resumes: bool = True
    can_access_internal_db: bool = False
    can_create_assessments: bool = False
    can_view_analytics: bool = False
    can_manage_settings: bool = False
    can_manage_users: bool = False
    # RBAC03: Billing permissions
    can_view_billing: bool = False
    can_view_invoices: bool = False
    can_view_usage: bool = False
    # RBAC06: Feature flags permissions
    can_view_scoring: bool = False  # View scoring results
    can_run_scoring: bool = False
    can_run_ai_interviews: bool = False
    can_view_ai_interviews: bool = False
    can_create_ai_interviews: bool = False
    can_update_ai_interviews: bool = False
    can_share_ai_interviews: bool = False
    can_invite_ai_interviews: bool = False
    can_publish_ai_interviews: bool = False
    can_archive_ai_interviews: bool = False
    can_delete_ai_interviews: bool = False
    can_view_ai_match: bool = False  # View AI match results
    can_run_ai_match: bool = False
    can_bulk_operations: bool = False
    can_export: bool = False
    can_api_access: bool = False

    # Granular permissions (RBAC)
    can_manage_roles: bool = False
    can_view_jd: bool = False
    can_update_jd: bool = False
    can_delete_jd: bool = False
    can_archive_jd: bool = False
    can_disable_jd: bool = False
    can_create_resumes: bool = False
    can_update_resumes: bool = False
    can_delete_resumes: bool = False
    can_view_resumes_granular: bool = False
    can_view_assessments: bool = False
    can_update_assessments: bool = False
    can_delete_assessments: bool = False
    can_view_hr_question_bank: bool = False
    can_create_hr_question_bank: bool = False
    can_update_hr_question_bank: bool = False
    can_delete_hr_question_bank: bool = False
    can_view_analytics_granular: bool = False
    can_export_analytics: bool = False
    can_view_settings: bool = False
    can_update_settings: bool = False
    can_delete_settings: bool = False
    can_view_users: bool = False
    can_create_users: bool = False
    can_update_users: bool = False
    can_delete_users: bool = False
    can_view_roles: bool = False
    can_create_roles: bool = False
    can_update_roles: bool = False
    can_delete_roles: bool = False
    can_view_billing_granular: bool = False
    can_update_billing: bool = False
    can_manage_billing: bool = False
    can_view_invoices_granular: bool = False
    can_create_invoices: bool = False
    can_update_invoices: bool = False
    can_delete_invoices: bool = False
    can_view_usage_granular: bool = False
    can_manage_usage: bool = False
    can_view_internal_db: bool = False
    can_create_internal_db: bool = False
    can_update_internal_db: bool = False
    can_delete_internal_db: bool = False
    # Granular Billing & Settings view/action permissions
    can_view_current_plan: bool = False
    can_view_payment_methods: bool = False
    can_view_billing_history: bool = False
    can_view_refund_history: bool = False
    can_view_dispute_history: bool = False
    can_view_permissions_roles: bool = False
    can_view_api_management: bool = False
    can_view_branding: bool = False
    can_view_security_settings: bool = False
    can_upgrade_plan: bool = False
    can_export_usage: bool = False
    can_add_payment_method: bool = False
    can_edit_payment_method: bool = False
    can_delete_payment_method: bool = False
    can_manage_permissions_roles: bool = False
    can_manage_api_management: bool = False
    can_manage_branding: bool = False
    can_manage_security_settings: bool = False
    # ✅ GRANULAR PERMISSIONS: Dashboard and Support (default for all users)
    can_view_dashboard: bool = True
    can_view_support: bool = True
    # Teams
    can_view_teams: bool = False
    can_create_teams: bool = False
    can_update_teams: bool = False
    can_delete_teams: bool = False
    can_view_team_usage: bool = False
    can_download_assessment_pdf: bool = False
    must_reset_password: bool = False  # True for invite-created users (no password supplied)

    @field_validator('email', mode='before')
    @classmethod
    def clean_duplicate_domain(cls, v):
        """
        Clean email if it has duplicate domain (e.g., user@domain.com@domain.com).
        This happens when frontend appends domain to username that already includes @domain.
        Runs BEFORE EmailStr validation to prevent validation errors.
        """
        if not v or not isinstance(v, str):
            return v

        # Count @ symbols
        at_count = v.count('@')

        # If multiple @ symbols, clean it
        if at_count > 1:
            # Split by @ and take first two parts (username@domain)
            parts = v.split('@')
            if len(parts) >= 2:
                # Reconstruct as username@domain (taking first and last valid part)
                cleaned = f"{parts[0]}@{parts[-1]}"
                print(f"[VALIDATOR] Cleaned duplicate domain: {v} -> {cleaned}")
                return cleaned

        return v

    @field_validator('role', mode='before')
    @classmethod
    def normalize_role(cls, v):
        """Convert UserRole enum to string if needed"""
        if hasattr(v, 'value'):
            return v.value
        return str(v).lower() if v else "recruiter"


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    password: Optional[str] = None
    name: Optional[str] = None
    role: Optional[str] = None  # Accept any role string
    phone: Optional[str] = None
    avatar_url: Optional[str] = None
    is_active: Optional[bool] = None
    # RBAC integration: Accept role_id and permission_ids from frontend
    role_id: Optional[int] = None  # RBAC role ID
    permission_ids: Optional[List[int]] = None  # List of RBAC permission IDs
    permission_codes: Optional[List[str]] = None  # List of RBAC permission codes
    # Legacy boolean permissions (will be auto-populated from RBAC if role_id/permission_ids provided)
    can_create_jd: Optional[bool] = None
    can_manage_jd: Optional[bool] = None
    can_upload_resumes: Optional[bool] = None
    can_view_resumes: Optional[bool] = None
    can_access_internal_db: Optional[bool] = None
    can_create_assessments: Optional[bool] = None
    can_view_analytics: Optional[bool] = None
    can_manage_settings: Optional[bool] = None
    can_manage_users: Optional[bool] = None
    # RBAC03: Billing permissions
    can_view_billing: Optional[bool] = None
    can_view_invoices: Optional[bool] = None
    can_view_usage: Optional[bool] = None
    # RBAC06: Feature flags permissions
    can_view_scoring: Optional[bool] = None  # View scoring results
    can_run_scoring: Optional[bool] = None
    can_run_ai_interviews: Optional[bool] = None
    can_view_ai_interviews: Optional[bool] = None
    can_create_ai_interviews: Optional[bool] = None
    can_update_ai_interviews: Optional[bool] = None
    can_share_ai_interviews: Optional[bool] = None
    can_invite_ai_interviews: Optional[bool] = None
    can_publish_ai_interviews: Optional[bool] = None
    can_archive_ai_interviews: Optional[bool] = None
    can_delete_ai_interviews: Optional[bool] = None
    can_view_ai_match: Optional[bool] = None  # View AI match results
    can_run_ai_match: Optional[bool] = None
    can_bulk_operations: Optional[bool] = None
    can_export: Optional[bool] = None
    can_api_access: Optional[bool] = None

    # Granular permissions (RBAC)
    can_manage_roles: Optional[bool] = None
    can_view_jd: Optional[bool] = None
    can_update_jd: Optional[bool] = None
    can_delete_jd: Optional[bool] = None
    can_archive_jd: Optional[bool] = None
    can_disable_jd: Optional[bool] = None
    can_create_resumes: Optional[bool] = None
    can_update_resumes: Optional[bool] = None
    can_delete_resumes: Optional[bool] = None
    can_view_resumes_granular: Optional[bool] = None
    can_view_assessments: Optional[bool] = None
    can_update_assessments: Optional[bool] = None
    can_delete_assessments: Optional[bool] = None
    can_view_hr_question_bank: Optional[bool] = None
    can_create_hr_question_bank: Optional[bool] = None
    can_update_hr_question_bank: Optional[bool] = None
    can_delete_hr_question_bank: Optional[bool] = None
    can_view_analytics_granular: Optional[bool] = None
    can_export_analytics: Optional[bool] = None
    can_view_settings: Optional[bool] = None
    can_update_settings: Optional[bool] = None
    can_delete_settings: Optional[bool] = None
    can_view_users: Optional[bool] = None
    can_create_users: Optional[bool] = None
    can_update_users: Optional[bool] = None
    can_delete_users: Optional[bool] = None
    can_view_roles: Optional[bool] = None
    can_create_roles: Optional[bool] = None
    can_update_roles: Optional[bool] = None
    can_delete_roles: Optional[bool] = None
    can_view_billing_granular: Optional[bool] = None
    can_update_billing: Optional[bool] = None
    can_manage_billing: Optional[bool] = None
    can_view_invoices_granular: Optional[bool] = None
    can_create_invoices: Optional[bool] = None
    can_update_invoices: Optional[bool] = None
    can_delete_invoices: Optional[bool] = None
    can_view_usage_granular: Optional[bool] = None
    can_manage_usage: Optional[bool] = None
    can_view_internal_db: Optional[bool] = None
    # Granular Billing/Settings View Permissions
    can_view_current_plan: Optional[bool] = None
    can_view_payment_methods: Optional[bool] = None
    can_view_billing_history: Optional[bool] = None
    can_view_refund_history: Optional[bool] = None
    can_view_dispute_history: Optional[bool] = None
    can_view_general_settings: Optional[bool] = None
    can_view_permissions_roles: Optional[bool] = None
    can_view_api_management: Optional[bool] = None
    can_view_branding: Optional[bool] = None
    can_view_security_settings: Optional[bool] = None
    can_create_internal_db: Optional[bool] = None
    can_update_internal_db: Optional[bool] = None
    can_delete_internal_db: Optional[bool] = None
    # Granular Action Permissions — Billing
    can_upgrade_plan: Optional[bool] = None
    can_export_usage: Optional[bool] = None
    can_add_payment_method: Optional[bool] = None
    can_edit_payment_method: Optional[bool] = None
    can_delete_payment_method: Optional[bool] = None
    # Granular Action Permissions — Settings
    can_manage_permissions_roles: Optional[bool] = None
    can_manage_api_management: Optional[bool] = None
    can_manage_branding: Optional[bool] = None
    can_manage_security_settings: Optional[bool] = None
    # ✅ GRANULAR PERMISSIONS: Dashboard and Support (default for all users)
    can_view_dashboard: Optional[bool] = None
    can_view_support: Optional[bool] = None
    # Teams
    can_view_teams: Optional[bool] = None
    can_create_teams: Optional[bool] = None
    can_update_teams: Optional[bool] = None
    can_delete_teams: Optional[bool] = None
    can_view_team_usage: Optional[bool] = None
    can_download_assessment_pdf: Optional[bool] = None

    @field_validator('role', mode='before')
    @classmethod
    def normalize_role(cls, v):
        """Convert UserRole enum to string if needed"""
        if v is None:
            return None
        if hasattr(v, 'value'):
            return v.value
        return str(v).lower()


class UserListResponse(BaseModel):
    id: UUID
    user_display_id: Optional[str] = None  # Human-readable ID e.g. US-01
    email: str
    name: str
    role: str  # Return string to support dynamic roles
    phone: Optional[str]
    avatar_url: Optional[str]
    is_active: bool
    last_login: Optional[datetime]
    created_at: datetime

    class Config:
        from_attributes = True

    @field_validator('role', mode='before')
    @classmethod
    def normalize_role(cls, v):
        """Convert UserRole enum to string if needed"""
        if hasattr(v, 'value'):
            return v.value
        return str(v) if v else "recruiter"


class UserListPaginated(BaseModel):
    items: List[UserListResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
