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
    password: str
    name: str
    role: str = "recruiter"  # Accept any role string (from RBAC or legacy)
    phone: Optional[str] = None
    # RBAC integration: Accept role_id and permission_ids from frontend
    role_id: Optional[int] = None  # RBAC role ID
    permission_ids: Optional[List[int]] = None  # List of RBAC permission IDs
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
    can_run_scoring: bool = False
    can_run_ai_interviews: bool = False
    can_run_ai_match: bool = False
    can_bulk_operations: bool = False
    can_export: bool = False
    can_api_access: bool = False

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
    can_run_scoring: Optional[bool] = None
    can_run_ai_interviews: Optional[bool] = None
    can_run_ai_match: Optional[bool] = None
    can_bulk_operations: Optional[bool] = None
    can_export: Optional[bool] = None
    can_api_access: Optional[bool] = None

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
