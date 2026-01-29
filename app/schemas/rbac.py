"""
RBAC Schemas - Pydantic schemas for Role-Based Access Control
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from uuid import UUID


# ============================================
# Permission Schemas
# ============================================

class PermissionBase(BaseModel):
    code: str
    name: str
    description: Optional[str] = None
    module: str
    action: str


class PermissionResponse(PermissionBase):
    id: int
    is_system: bool

    class Config:
        from_attributes = True


class PermissionListResponse(BaseModel):
    permissions: List[PermissionResponse]
    total: int


# ============================================
# Role Schemas
# ============================================

class RoleBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    code: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    priority: int = Field(default=0, ge=0, le=100)
    parent_role_id: Optional[int] = None


class RoleCreate(RoleBase):
    permission_ids: List[int] = Field(default_factory=list)


class RoleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=100)
    parent_role_id: Optional[int] = None
    permission_ids: Optional[List[int]] = None


class RolePermissionResponse(BaseModel):
    id: int
    code: str
    name: str
    module: str
    action: str

    class Config:
        from_attributes = True


class RoleResponse(BaseModel):
    id: int
    tenant_id: Optional[UUID]
    code: str
    name: str
    description: Optional[str]
    is_system: bool
    is_default: bool
    priority: int
    parent_role_id: Optional[int]
    parent_role_name: Optional[str] = None
    created_by: Optional[UUID] = None  # NULL = seeded role, UUID = custom role
    permissions: List[RolePermissionResponse] = []
    user_count: int = 0
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class RoleListItem(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str]
    is_system: bool
    is_default: bool
    priority: int
    parent_role_id: Optional[int]
    parent_role_name: Optional[str] = None
    created_by: Optional[UUID] = None  # NULL = seeded role (visible to all), UUID = custom role (owner-specific)
    permission_count: int = 0
    user_count: int = 0

    class Config:
        from_attributes = True


class RoleListResponse(BaseModel):
    roles: List[RoleListItem]
    total: int


# ============================================
# User Role Schemas
# ============================================

class UserRoleAssignment(BaseModel):
    role_ids: List[int] = Field(..., min_items=1)
    expires_at: Optional[datetime] = None


class UserRoleResponse(BaseModel):
    id: int
    role_id: int
    role_code: str
    role_name: str
    assigned_at: datetime
    expires_at: Optional[datetime]
    is_active: bool

    class Config:
        from_attributes = True


class UserRolesResponse(BaseModel):
    user_id: UUID
    roles: List[UserRoleResponse]
    effective_permissions: List[str]


# ============================================
# Audit Log Schemas
# ============================================

class AuditLogEntry(BaseModel):
    """Audit log entry for RBAC operations - uses main audit_logs table"""
    id: str  # Can be UUID string or int
    action: str
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    entity_name: Optional[str] = None
    changes: Optional[dict] = None
    performed_by: Optional[str] = None  # UUID string
    performed_by_name: Optional[str] = None
    performed_at: Optional[str] = None  # ISO datetime string
    ip_address: Optional[str] = None

    class Config:
        from_attributes = True


class AuditLogResponse(BaseModel):
    logs: List[dict]  # Accept list of dicts for flexibility
    total: int
    page: int
    page_size: int


# ============================================
# Permission Check Schemas
# ============================================

class PermissionCheckRequest(BaseModel):
    permission_codes: List[str]


class PermissionCheckResponse(BaseModel):
    user_id: UUID
    permissions: dict  # {permission_code: bool}
    roles: List[str]  # List of role codes user has
