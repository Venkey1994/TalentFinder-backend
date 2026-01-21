"""
Authentication Schemas
"""
from pydantic import BaseModel, EmailStr, Field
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


class LoginError(BaseModel):
    """Login error with code and message"""
    code: LoginErrorCode
    message: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class PermissionsResponse(BaseModel):
    can_create_jd: bool
    can_manage_jd: bool
    can_upload_resumes: bool
    can_view_resumes: bool
    can_access_internal_db: bool
    can_create_assessments: bool
    can_view_analytics: bool
    can_manage_settings: bool
    can_manage_users: bool
    # RBAC03: Billing permissions
    can_view_billing: Optional[bool] = False
    can_view_invoices: Optional[bool] = False
    can_view_usage: Optional[bool] = False
    # RBAC06: Feature flags permissions
    can_run_scoring: Optional[bool] = False
    can_run_ai_interviews: Optional[bool] = False
    can_run_ai_match: Optional[bool] = False
    can_bulk_operations: Optional[bool] = False
    can_export: Optional[bool] = False
    can_api_access: Optional[bool] = False


class UserResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    email: str
    name: str
    role: UserRole
    phone: Optional[str] = None
    avatar_url: Optional[str] = None
    is_active: bool
    permissions: PermissionsResponse
    last_login: Optional[datetime] = None
    created_at: datetime
    # Subscription info
    plan_id: Optional[int] = None
    is_trial: Optional[bool] = None

    class Config:
        from_attributes = True


class LoginResponse(BaseModel):
    user: UserResponse
    tenant_name: str
    tokens: TokenResponse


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


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=6)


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
