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
    # Keep custom roles as-is, only normalize known roles
    role_str = (user.get("role") or "recruiter").lower()
    if role_str == "admin":
        role_str = "tenant_admin"
    # Don't default unknown roles to recruiter - keep custom role names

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


@router.get("/available-roles")
async def get_available_roles(
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all available roles for user creation.
    Fetches roles from RBAC system and includes legacy roles as fallback.
    """
    from sqlalchemy import text

    roles = []

    # Try to fetch roles from RBAC system
    try:
        result = await db.execute(text("""
            SELECT id, code, name, description, is_system, is_default
            FROM roles
            ORDER BY is_default DESC, is_system DESC, name ASC
        """))
        rbac_roles = result.fetchall()

        for role in rbac_roles:
            roles.append({
                "id": role[0],
                "code": role[1],
                "name": role[2],
                "description": role[3],
                "is_system": role[4],
                "is_default": role[5],
            })

        print(f"[DEBUG] Found {len(roles)} roles from RBAC")

    except Exception as e:
        print(f"[DEBUG] Error fetching RBAC roles: {e}")

    # If no RBAC roles found, return legacy roles
    if not roles:
        roles = [
            {
                "id": None,
                "code": "tenant_admin",
                "name": "Admin",
                "description": "Full access to all features",
                "is_system": True,
                "is_default": False,
            },
            {
                "id": None,
                "code": "recruiter",
                "name": "Recruiter",
                "description": "Can manage jobs and resumes",
                "is_system": True,
                "is_default": True,
            },
            {
                "id": None,
                "code": "viewer",
                "name": "Viewer",
                "description": "Read-only access",
                "is_system": True,
                "is_default": False,
            },
        ]

    return {"roles": roles, "total": len(roles)}


@router.get("/role-permissions/{role_id}")
async def get_role_permissions(
    role_id: int,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the actual permissions for a specific role from RBAC.
    Returns both RBAC permission codes and mapped legacy boolean permissions.
    """
    from sqlalchemy import text

    # RBAC permission code to legacy boolean field mapping
    RBAC_TO_LEGACY_MAP = {
        "jd:create": "can_create_jd",
        "jd:read": "can_manage_jd",
        "jd:update": "can_manage_jd",
        "jd:delete": "can_manage_jd",
        "resumes:create": "can_upload_resumes",
        "resumes:upload": "can_upload_resumes",
        "resumes:read": "can_view_resumes",
        "resumes:update": "can_upload_resumes",
        "resumes:delete": "can_upload_resumes",
        "internal_db:read": "can_access_internal_db",
        "internal_db:access": "can_access_internal_db",
        "assessments:create": "can_create_assessments",
        "assessments:read": "can_create_assessments",
        "assessments:update": "can_create_assessments",
        "assessments:delete": "can_create_assessments",
        "analytics:read": "can_view_analytics",
        "analytics:view": "can_view_analytics",
        "settings:read": "can_manage_settings",
        "settings:update": "can_manage_settings",
        "settings:manage": "can_manage_settings",
        "users:create": "can_manage_users",
        "users:read": "can_manage_users",
        "users:update": "can_manage_users",
        "users:delete": "can_manage_users",
        "users:manage": "can_manage_users",
    }

    # Initialize all permissions as False
    legacy_permissions = {
        'can_create_jd': False,
        'can_manage_jd': False,
        'can_upload_resumes': False,
        'can_view_resumes': False,
        'can_access_internal_db': False,
        'can_create_assessments': False,
        'can_view_analytics': False,
        'can_manage_settings': False,
        'can_manage_users': False,
    }

    permission_codes = []

    try:
        # Fetch role info
        role_result = await db.execute(text("""
            SELECT id, code, name FROM roles WHERE id = :role_id
        """), {"role_id": role_id})
        role = role_result.fetchone()

        if not role:
            return {
                "role_id": role_id,
                "role_code": None,
                "role_name": None,
                "permission_codes": [],
                "legacy_permissions": legacy_permissions,
            }

        # Fetch permissions for this role
        result = await db.execute(text("""
            SELECT p.code, p.name
            FROM role_permissions rp
            JOIN permissions p ON rp.permission_id = p.id
            WHERE rp.role_id = :role_id
        """), {"role_id": role_id})

        permissions = result.fetchall()
        permission_codes = [p[0] for p in permissions]

        print(f"[DEBUG] Role {role[1]} has permissions: {permission_codes}")

        # Map RBAC permissions to legacy booleans
        for perm_code in permission_codes:
            legacy_field = RBAC_TO_LEGACY_MAP.get(perm_code)
            if legacy_field:
                legacy_permissions[legacy_field] = True

    except Exception as e:
        print(f"[DEBUG] Error fetching role permissions: {e}")

    return {
        "role_id": role_id,
        "role_code": role[1] if role else None,
        "role_name": role[2] if role else None,
        "permission_codes": permission_codes,
        "legacy_permissions": legacy_permissions,
    }


@router.get("", response_model=List[UserResponse])
async def list_users(
    role: Optional[str] = None,  # Changed from UserRole to str for dynamic roles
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
        role=role,  # Already a string or None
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
