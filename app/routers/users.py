"""
User Management Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List, Dict, Any
from uuid import UUID

from app.database import get_db
from app.schemas.auth import UserResponse, PermissionsResponse
from app.schemas.user import UserCreate, UserUpdate
from app.services.user import UserService
from app.services.tenant_user import TenantUserService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser
from app.models.user import User, UserRole

router = APIRouter()


def dict_to_response(user: Dict[str, Any], tenant_id: UUID) -> Dict[str, Any]:
    """Convert user dict to UserResponse-compatible dict"""
    perms = user.get("permissions", {})
    if not perms:
        perms = {}

    # Map tenant role back to main role format (handle uppercase)
    role_str = (user.get("role") or "recruiter").lower()
    if role_str == "admin":
        role_str = "tenant_admin"
    elif role_str not in ["tenant_admin", "recruiter", "viewer"]:
        role_str = "recruiter"  # Default to recruiter for unknown roles

    return {
        "id": user.get("id"),
        "tenant_id": tenant_id,
        "email": user.get("email"),
        "name": user.get("full_name") or user.get("email"),
        "role": role_str,
        "phone": user.get("phone"),
        "avatar_url": user.get("avatar_url"),
        "is_active": user.get("is_active", True),
        "permissions": {
            "can_create_jd": perms.get('can_create_jd', False),
            "can_manage_jd": perms.get('can_manage_jd', False),
            "can_upload_resumes": perms.get('can_upload_resumes', False),
            "can_view_resumes": perms.get('can_view_resumes', True),
            "can_access_internal_db": perms.get('can_access_internal_db', False),
            "can_create_assessments": perms.get('can_create_assessments', False),
            "can_view_analytics": perms.get('can_view_analytics', False),
            "can_manage_settings": perms.get('can_manage_settings', False),
            "can_manage_users": perms.get('can_manage_users', False),
        },
        "last_login": user.get("last_login"),
        "created_at": user.get("created_at"),
    }


@router.get("", response_model=List[UserResponse])
async def list_users(
    role: Optional[UserRole] = None,
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all users for the tenant.
    Only accessible by users with user management permission.
    """
    # Use TenantUserService for tenant databases
    user_service = TenantUserService(db)
    users = await user_service.list_users(
        role=role.value if role else None,
        search=search,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )
    # Convert user dicts to UserResponse format
    return [dict_to_response(u, current_user.tenant_id) for u in users]


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific user by ID.
    """
    user_service = TenantUserService(db)
    user = await user_service.get_user_by_id(user_id=user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return dict_to_response(user, current_user.tenant_id)


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    request: UserCreate,
    req: Request,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Create a new user within the tenant.
    """
    user_service = TenantUserService(db)

    # Check if email already exists
    existing = await user_service.get_user_by_email(request.email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    user = await user_service.create_user(data=request)

    # Log audit
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_CREATE,
            entity_type="user",
            entity_id=user.get("id"),
            details={"email": request.email, "name": request.name, "role": request.role.value if request.role else None},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception as e:
        print(f"[DEBUG] Failed to log audit for user_create: {e}")

    return dict_to_response(user, current_user.tenant_id)


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: UUID,
    request: UserUpdate,
    req: Request,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Update a user's information and permissions.
    """
    user_service = TenantUserService(db)
    user = await user_service.update_user(
        user_id=user_id,
        data=request,
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Log audit
    try:
        update_data = request.model_dump(exclude_unset=True)
        if "password" in update_data:
            update_data["password"] = "***"  # Don't log password
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_UPDATE,
            entity_type="user",
            entity_id=user_id,
            details={"updated_fields": list(update_data.keys()), "email": user.get("email")},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass

    return dict_to_response(user, current_user.tenant_id)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_user(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Deactivate a user (soft delete).
    """
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate yourself",
        )

    user_service = TenantUserService(db)

    # Get user info before deactivation for audit
    user_info = await user_service.get_user_by_id(user_id=user_id)

    success = await user_service.delete_user(user_id=user_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Log audit
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_DEACTIVATE,
            entity_type="user",
            entity_id=user_id,
            details={"email": user_info.get("email") if user_info else None},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass


@router.post("/{user_id}/activate")
async def activate_user(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Reactivate a deactivated user.
    """
    user_service = TenantUserService(db)
    success = await user_service.activate_user(user_id=user_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Get user info for audit
    user_info = await user_service.get_user_by_id(user_id=user_id)

    # Log audit
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_ACTIVATE,
            entity_type="user",
            entity_id=user_id,
            details={"email": user_info.get("email") if user_info else None},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass

    return {"message": "User activated successfully"}
