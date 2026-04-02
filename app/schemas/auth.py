"""
Authentication Schemas
"""
from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import Optional, Union
from uuid import UUID
from datetime import datetime
from enum import Enum
from app.models.user import UserRole


class LoginErrorCode(str, Enum):
    """Error codes for login failures"""
    USER_NOT_FOUND = "user_not_found"
    INVALID_PASSWORD = "invalid_password"
    ACCOUNT_INACTIVE = "account_inactive"
    TENANT_NOT_FOUND = "tenant_not_found"
    TENANT_NOT_CONFIGURED = "tenant_not_configured"
    DATABASE_ERROR = "database_error"
    MULTIPLE_TENANTS = "multiple_tenants"  # User exists in multiple tenants


class TenantOption(BaseModel):
    """Tenant option for multi-tenant users"""
    tenant_id: str
    tenant_name: str
    subdomain: str


class LoginError(BaseModel):
    """Login error with code and message"""
    code: LoginErrorCode
    message: str
    tenants: Optional[list[TenantOption]] = None  # Available tenants if MULTIPLE_TENANTS error
    tenant_id: Optional[str] = None  # Set when tenant is resolved, used for audit logging


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    subdomain: Optional[str] = Field(None, description="Tenant subdomain (optional, required if user exists in multiple tenants)")


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class PermissionsResponse(BaseModel):
    # Legacy permissions (backward compatibility)
    can_create_jd: bool
    can_manage_jd: bool
    can_upload_resumes: bool
    can_view_resumes: bool
    can_access_internal_db: bool
    can_create_assessments: bool
    can_view_analytics: bool
    can_manage_settings: bool
    can_manage_users: bool
    can_manage_roles: Optional[bool] = False
    # RBAC03: Billing permissions
    can_view_billing: Optional[bool] = False
    can_view_invoices: Optional[bool] = False
    can_view_usage: Optional[bool] = False

    # Granular permissions - Job Descriptions
    can_read_jd: Optional[bool] = False  # Frontend expects this (maps to can_view_jd)
    can_view_jd: Optional[bool] = False
    can_update_jd: Optional[bool] = False
    can_delete_jd: Optional[bool] = False
    can_archive_jd: Optional[bool] = False
    can_disable_jd: Optional[bool] = False

    # Granular permissions - Resumes
    can_view_resumes_granular: Optional[bool] = False
    can_create_resumes: Optional[bool] = False
    can_update_resumes: Optional[bool] = False
    can_delete_resumes: Optional[bool] = False

    # Granular permissions - Internal Database
    can_view_internal_db: Optional[bool] = False
    can_create_internal_db: Optional[bool] = False
    can_update_internal_db: Optional[bool] = False
    can_delete_internal_db: Optional[bool] = False

    # Granular permissions - Assessments
    can_view_assessments: Optional[bool] = False
    can_update_assessments: Optional[bool] = False
    can_delete_assessments: Optional[bool] = False
    can_view_hr_question_bank: Optional[bool] = False
    can_create_hr_question_bank: Optional[bool] = False
    can_update_hr_question_bank: Optional[bool] = False
    can_delete_hr_question_bank: Optional[bool] = False

    # Granular permissions - Analytics
    can_view_analytics_granular: Optional[bool] = False
    can_export_analytics: Optional[bool] = False

    # Granular permissions - Settings
    can_view_settings: Optional[bool] = False
    can_update_settings: Optional[bool] = False
    can_delete_settings: Optional[bool] = False

    # Granular permissions - Users
    can_view_users: Optional[bool] = False
    can_create_users: Optional[bool] = False
    can_update_users: Optional[bool] = False
    can_delete_users: Optional[bool] = False

    # Granular permissions - Roles
    can_view_roles: Optional[bool] = False
    can_create_roles: Optional[bool] = False
    can_update_roles: Optional[bool] = False
    can_delete_roles: Optional[bool] = False

    # Granular permissions - Billing
    can_view_billing_granular: Optional[bool] = False
    can_manage_billing: Optional[bool] = False
    can_update_billing: Optional[bool] = False

    # Granular permissions - Invoices
    can_view_invoices_granular: Optional[bool] = False
    can_create_invoices: Optional[bool] = False
    can_update_invoices: Optional[bool] = False
    can_delete_invoices: Optional[bool] = False

    # Granular permissions - Usage
    can_view_usage_granular: Optional[bool] = False
    can_manage_usage: Optional[bool] = False

    # RBAC06: Feature flags permissions
    can_view_scoring: Optional[bool] = False  # View scoring results
    can_run_scoring: Optional[bool] = False
    can_run_ai_interviews: Optional[bool] = False
    can_view_ai_interviews: Optional[bool] = False
    can_create_ai_interviews: Optional[bool] = False
    can_update_ai_interviews: Optional[bool] = False
    can_share_ai_interviews: Optional[bool] = False
    can_invite_ai_interviews: Optional[bool] = False
    can_publish_ai_interviews: Optional[bool] = False
    can_archive_ai_interviews: Optional[bool] = False
    can_delete_ai_interviews: Optional[bool] = False
    can_view_ai_match: Optional[bool] = False  # View AI match results
    can_run_ai_match: Optional[bool] = False
    can_bulk_operations: Optional[bool] = False
    can_export: Optional[bool] = False
    can_api_access: Optional[bool] = False

    # Granular View Permissions — Billing & Settings sidebar visibility
    can_view_current_plan: Optional[bool] = False
    can_view_payment_methods: Optional[bool] = False
    can_view_billing_history: Optional[bool] = False
    can_view_refund_history: Optional[bool] = False
    can_view_dispute_history: Optional[bool] = False
    can_view_permissions_roles: Optional[bool] = False
    can_view_api_management: Optional[bool] = False
    can_view_branding: Optional[bool] = False
    can_view_security_settings: Optional[bool] = False

    # Granular Action Permissions — Billing
    can_upgrade_plan: Optional[bool] = False
    can_export_usage: Optional[bool] = False
    can_add_payment_method: Optional[bool] = False
    can_edit_payment_method: Optional[bool] = False
    can_delete_payment_method: Optional[bool] = False

    # Granular Action Permissions — Settings
    can_manage_permissions_roles: Optional[bool] = False
    can_manage_api_management: Optional[bool] = False
    can_manage_branding: Optional[bool] = False
    can_manage_security_settings: Optional[bool] = False

    # Teams
    can_view_teams: Optional[bool] = False
    can_create_teams: Optional[bool] = False
    can_update_teams: Optional[bool] = False
    can_delete_teams: Optional[bool] = False
    can_view_team_usage: Optional[bool] = False
    can_download_assessment_pdf: Optional[bool] = False


class UserResponse(BaseModel):
    id: UUID
    user_display_id: Optional[str] = None  # Human-readable ID e.g. US-01
    tenant_id: UUID
    email: str
    name: str
    role: str  # Changed from UserRole to str to support custom roles from RBAC
    role_display: Optional[str] = None  # Display name for frontend (e.g., "Owner" for tenant_admin)
    phone: Optional[str] = None
    avatar_url: Optional[str] = None
    is_active: bool
    permissions: PermissionsResponse
    last_login: Optional[datetime] = None
    created_at: datetime
    # Subscription info
    plan_id: Optional[int] = None
    is_trial: Optional[bool] = None
    # UI control flags
    can_upgrade_plan: bool = False  # Only tenant admins can upgrade plan
    # RBAC: Permission IDs and codes assigned to user
    permission_ids: Optional[list[int]] = None  # List of permission IDs from user_permissions table
    permission_codes: Optional[list[str]] = None  # List of permission code strings (e.g. 'my_resumes:delete')
    can_manage_billing: bool = False  # Only tenant admins can manage billing
    # Tenant info
    tenant_name: Optional[str] = None
    # Tenant status info (for suspension/expiry display)
    tenant_status: Optional[str] = None
    suspension_reason: Optional[str] = None
    suspension_notes: Optional[str] = None
    suspended_at: Optional[datetime] = None
    tenant_subdomain: Optional[str] = None
    tenant_admin_email: Optional[str] = None  # Tenant admin email — shown to non-admin users when subscription expires
    must_reset_password: bool = False  # True for invited users who haven't set a password yet

    class Config:
        from_attributes = True

    @field_validator('role', mode='before')
    @classmethod
    def normalize_role(cls, v):
        """Convert UserRole enum to string if needed, to support both system and custom roles"""
        if hasattr(v, 'value'):
            return v.value
        return str(v) if v else "standard_user"


class LoginResponse(BaseModel):
    user: UserResponse
    tenant_name: str
    tokens: TokenResponse
    # Pending payment info - if set, frontend should redirect to payment page
    pending_payment: Optional[bool] = False
    pending_payment_redirect: Optional[str] = None  # Full redirect URL with query params
    # First-time login flag - if True, frontend must redirect to /reset-password
    must_reset_password: bool = False


# Union type for login result - either success response or error
LoginResult = Union[LoginResponse, LoginError]


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    name: str = Field(..., min_length=2, max_length=255)
    role: UserRole = UserRole.VIEWER
    phone: Optional[str] = None


class UserUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=255)
    phone: Optional[str] = None
    role: Optional[UserRole] = None
    is_active: Optional[bool] = None
    # Permission overrides
    can_create_jd: Optional[bool] = None
    can_manage_jd: Optional[bool] = None
    can_upload_resumes: Optional[bool] = None
    can_view_resumes: Optional[bool] = None
    can_access_internal_db: Optional[bool] = None
    can_create_assessments: Optional[bool] = None
    can_view_analytics: Optional[bool] = None
    # Feature flags
    can_view_scoring: Optional[bool] = None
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
    can_view_ai_match: Optional[bool] = None
    can_run_ai_match: Optional[bool] = None
    can_bulk_operations: Optional[bool] = None
    can_export: Optional[bool] = None
    can_api_access: Optional[bool] = None
    # Granular View Permissions — Billing & Settings sidebar visibility
    can_view_current_plan: Optional[bool] = None
    can_view_payment_methods: Optional[bool] = None
    can_view_billing_history: Optional[bool] = None
    can_view_refund_history: Optional[bool] = None
    can_view_dispute_history: Optional[bool] = None
    can_view_permissions_roles: Optional[bool] = None
    can_view_api_management: Optional[bool] = None
    can_view_branding: Optional[bool] = None
    can_view_security_settings: Optional[bool] = None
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


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    """Optional body for logout — used to pass inactivity metadata for audit logging."""
    logout_type: Optional[str] = "manual"  # "manual" | "inactivity"
    inactive_duration_seconds: Optional[int] = None
    configured_timeout_minutes: Optional[int] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=6)


class SetPasswordRequest(BaseModel):
    """Used by invited users to set their first password after invite-based login."""
    new_password: str = Field(..., min_length=6)
    confirm_password: str = Field(..., min_length=6)


# Password Reset Schemas
class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ForgotPasswordResponse(BaseModel):
    message: str
    email: str
    expires_in_minutes: int = 10


class VerifyResetOTPRequest(BaseModel):
    email: EmailStr
    otp_code: str = Field(..., min_length=6, max_length=6, pattern=r'^\d{6}$')


class VerifyResetOTPResponse(BaseModel):
    success: bool
    message: str
    reset_token: Optional[str] = None


class ResetPasswordRequest(BaseModel):
    reset_token: str
    new_password: str = Field(..., min_length=8)


class ResetPasswordResponse(BaseModel):
    success: bool
    message: str


# 2FA Login Schemas
class TwoFactorRequiredResponse(BaseModel):
    """Response when 2FA is required during login"""
    requires_2fa: bool = True
    temp_token: str  # Temporary token to complete 2FA verification
    message: str = "Two-factor authentication required"
    user_email: str  # For display purposes


class Verify2FALoginRequest(BaseModel):
    """Request to verify 2FA code during login"""
    temp_token: str
    otp_code: str = Field(..., min_length=6, max_length=6, pattern=r'^\d{6}$')
