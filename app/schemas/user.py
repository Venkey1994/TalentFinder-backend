"""
User Schemas
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, EmailStr

from app.models.user import UserRole


class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: str
    role: UserRole = UserRole.RECRUITER
    phone: Optional[str] = None
    can_create_jd: bool = False
    can_manage_jd: bool = False
    can_upload_resumes: bool = True
    can_view_resumes: bool = True
    can_access_internal_db: bool = False
    can_create_assessments: bool = False
    can_view_analytics: bool = False
    can_manage_settings: bool = False
    can_manage_users: bool = False


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    password: Optional[str] = None
    name: Optional[str] = None
    role: Optional[UserRole] = None
    phone: Optional[str] = None
    avatar_url: Optional[str] = None
    is_active: Optional[bool] = None
    can_create_jd: Optional[bool] = None
    can_manage_jd: Optional[bool] = None
    can_upload_resumes: Optional[bool] = None
    can_view_resumes: Optional[bool] = None
    can_access_internal_db: Optional[bool] = None
    can_create_assessments: Optional[bool] = None
    can_view_analytics: Optional[bool] = None
    can_manage_settings: Optional[bool] = None
    can_manage_users: Optional[bool] = None


class UserListResponse(BaseModel):
    id: UUID
    email: str
    name: str
    role: UserRole
    phone: Optional[str]
    avatar_url: Optional[str]
    is_active: bool
    last_login: Optional[datetime]
    created_at: datetime

    class Config:
        from_attributes = True


class UserListPaginated(BaseModel):
    items: List[UserListResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
