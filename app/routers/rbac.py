"""
RBAC Router - API endpoints for Role-Based Access Control
All data stored in tenant database
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional
from uuid import UUID

from app.dependencies import get_current_user, CurrentUser, require_tenant_admin, require_rbac_permission, get_tenant_db, get_client_ip
from app.services.rbac import RBACService
from app.schemas.rbac import (
    PermissionResponse, PermissionListResponse,
    RoleCreate, RoleUpdate, RoleResponse, RoleListItem, RoleListResponse,
    UserRoleAssignment, UserRolesResponse, UserRoleResponse,
    AuditLogResponse,
    PermissionCheckRequest, PermissionCheckResponse
)
from app.models.rbac import PERMISSION_MODULES

router = APIRouter()


# ============================================
# Permission Endpoints
# ============================================

@router.get("/permissions", response_model=PermissionListResponse)
async def list_permissions(
    module: Optional[str] = None,
    current_user: CurrentUser = Depends(require_rbac_permission("roles:read")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """
    Get all available permissions.
    Optionally filter by module (jd, resumes, users, etc.)
    """
    if module:
        permissions = await RBACService.get_permissions_by_module(db, module)
    else:
        permissions = await RBACService.get_all_permissions(db)

    return PermissionListResponse(
        permissions=[PermissionResponse.model_validate(p) for p in permissions],
        total=len(permissions)
    )


@router.get("/permissions/modules")
async def list_permission_modules(
    current_user: CurrentUser = Depends(require_rbac_permission("roles:read"))
):
    """Get list of permission modules with display names"""
    return PERMISSION_MODULES


# ============================================
# Role Endpoints
# ============================================

@router.get("/roles", response_model=RoleListResponse)
async def list_roles(
    current_user: CurrentUser = Depends(require_rbac_permission("roles:read")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """
    Get roles visible to the current owner:
    - All seeded roles (admin, recruiter, billing_manager, viewer)
    - Custom roles created by this owner only
    """
    roles = await RBACService.get_roles(db, current_user_id=current_user.id)
    return RoleListResponse(roles=roles, total=len(roles))


@router.get("/roles/{role_id}", response_model=RoleResponse)
async def get_role(
    role_id: int,
    current_user: CurrentUser = Depends(require_rbac_permission("roles:read")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Get a specific role with its permissions"""
    role = await RBACService.get_role_by_id(db, role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )

    # Get parent role name
    parent_name = None
    if role.parent_role_id:
        parent_role = await RBACService.get_role_by_id(db, role.parent_role_id)
        if parent_role:
            parent_name = parent_role.name

    # Build response
    permissions = [
        {
            "id": rp.permission.id,
            "code": rp.permission.code,
            "name": rp.permission.name,
            "module": rp.permission.module,
            "action": rp.permission.action,
        }
        for rp in role.role_permissions
    ]

    return RoleResponse(
        id=role.id,
        tenant_id=None,
        code=role.code,
        name=role.name,
        description=role.description,
        is_system=role.is_system,
        is_default=role.is_default,
        priority=role.priority,
        parent_role_id=role.parent_role_id,
        parent_role_name=parent_name,
        created_by=role.created_by,
        permissions=permissions,
        user_count=len([ur for ur in role.user_roles if ur.is_active]),
        created_at=role.created_at,
        updated_at=role.updated_at,
    )


@router.post("/roles", response_model=RoleResponse, status_code=status.HTTP_201_CREATED)
async def create_role(
    role_data: RoleCreate,
    request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("roles:create")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Create a new role (tenant admin only)"""
    from app.utils.tz import tz_now
    session_start = tz_now()

    try:
        print(f"[ROLE-DEBUG] Starting create_role for code={role_data.code!r}")
        role_dict = await RBACService.create_role(
            db,
            role_data,
            current_user.id,
            current_user.name,
            tenant_id=current_user.tenant_id,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            actor_role=current_user.role,
            session_start_time=session_start,
        )
        print(f"[ROLE-DEBUG] create_role returned role_dict id={role_dict.get('id')}")

        try:
            response = RoleResponse(
                id=role_dict["id"],
                tenant_id=None,
                code=role_dict["code"],
                name=role_dict["name"],
                description=role_dict["description"],
                is_system=role_dict["is_system"],
                is_default=role_dict["is_default"],
                priority=role_dict["priority"],
                parent_role_id=role_dict["parent_role_id"],
                created_by=current_user.id,
                permissions=[],
                user_count=0,
                created_at=role_dict["created_at"],
                updated_at=role_dict["updated_at"],
            )
        except Exception as resp_err:
            import traceback
            print(f"[CREATE ROLE RESPONSE ERROR] role_dict={role_dict}, err={type(resp_err).__name__}: {resp_err}")
            traceback.print_exc()
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to serialize role response")
        print(f"[ROLE-DEBUG] Returning 201 for code={role_data.code!r}")
        return response
    except ValueError as e:
        print(f"[ROLE-DEBUG ValueError] type={type(e).__name__}, msg={str(e)[:200]}")
        # TENANT classification: business rule violation (duplicate role code)
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction
            session_end = tz_now()
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ROLE_CREATE,
                entity_type="role",
                details={
                    "role_code": role_data.code,
                    "error_classification": "TENANT_DUPLICATE_ROLE_CODE",
                    "error_message": type(e).__name__,
                    "units_deducted": 0,
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="TENANT",
                error_code="TENANT_DUPLICATE_ROLE_CODE",
                refund_flag="NO",
            )
        except Exception:
            pass
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        print(f"[CREATE ROLE ERROR] {type(e).__name__}: {e}")
        traceback.print_exc()
        # AL03: Log system failure audit
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction

            session_end = tz_now()
            err_name = type(e).__name__.lower()
            err_module = getattr(type(e), '__module__', '') or ''
            err_str = str(e).lower()
            _db_keywords = ("database", "sql", "asyncpg", "operational", "connection", "disconnect", "postgres", "timeout")
            if (
                any(kw in err_name for kw in _db_keywords)
                or any(kw in err_module for kw in ("asyncpg", "sqlalchemy", "psycopg"))
                or any(kw in err_str for kw in ("connection", "database", "deadlock", "timeout"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            _audit_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ROLE_CREATE,
                entity_type="role",
                details={
                    "role_code": role_data.code,
                    "error_classification": error_code,
                    "error_message": type(e).__name__,  # Class name only — no stack trace or PII
                    "units_deducted": 0,  # RBAC operations are never billable
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,  # DB failure = session interrupted by system
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="NO",  # RBAC never consumes units — nothing to refund
            )
            # Atomicity: open a fresh session so a dead main session doesn't drop the audit row
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as fresh_db:
                    await log_audit(db=fresh_db, **_audit_kwargs)
            except Exception:
                # Fall back to original session — retry/rollback handles aborted-state recovery
                await log_audit(db=db, **_audit_kwargs)
        except Exception:
            pass  # Don't fail the error response if audit logging fails

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create role"
        )


@router.put("/roles/{role_id}", response_model=RoleResponse)
async def update_role(
    role_id: int,
    role_data: RoleUpdate,
    request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("roles:update")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Update an existing role (tenant admin only)"""
    from app.utils.tz import tz_now
    session_start = tz_now()

    # TC3: Subscription limits check — verify tenant is active and plan allows RBAC customization
    _subscription_check: dict = {"checked": False}
    try:
        from app.database import AsyncSessionLocal
        from app.services.feature_permissions import FeaturePermissionService
        async with AsyncSessionLocal() as _landlord_db:
            _fp = FeaturePermissionService(tenant_db=db, main_db=_landlord_db)
            _tenant_status, _suspension_reason = await _fp.get_tenant_status(current_user.tenant_id)
            _plan_id = await _fp.get_tenant_plan_id(current_user.tenant_id)
        _rbac_allowed = _tenant_status == "ACTIVE"
        _subscription_check = {
            "checked": True,
            "tenant_status": _tenant_status,
            "plan_id": _plan_id,
            "rbac_customization_allowed": _rbac_allowed,
        }
        print(f"[RBAC] Subscription check: status={_tenant_status}, plan_id={_plan_id}, rbac_allowed={_rbac_allowed}")
        if not _rbac_allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role permission update not allowed: tenant status is {_tenant_status}"
            )
    except HTTPException:
        raise
    except Exception as _sub_e:
        # Fail open — don't block legitimate admins if check itself fails
        _subscription_check = {"checked": False, "error": str(_sub_e)}
        print(f"[RBAC] Subscription check failed (fail-open): {_sub_e}")

    # TC1: Error code classifier — only approved SYSTEM error codes may be written
    _VALID_SYSTEM_ERROR_CODES = frozenset({"SYSTEM_DATABASE_FAILURE", "SYSTEM_UNEXPECTED_EXCEPTION"})

    def _classify_error_code(code: str) -> str:
        if code not in _VALID_SYSTEM_ERROR_CODES:
            print(f"[AUDIT] ⚠️ Invalid system error_code '{code}' — coercing to SYSTEM_UNEXPECTED_EXCEPTION")
            return "SYSTEM_UNEXPECTED_EXCEPTION"
        return code

    try:
        role_dict = await RBACService.update_role(
            db,
            role_id,
            role_data,
            current_user.id,
            current_user.name,
            tenant_id=current_user.tenant_id,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            actor_role=current_user.role,
            session_start_time=session_start,
            subscription_check=_subscription_check,
        )

        if not role_dict:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Role not found"
            )

        # Reload role with permissions for full response
        role = await RBACService.get_role_by_id(db, role_id)

        permissions = []
        user_count = 0
        if role:
            permissions = [
                {
                    "id": rp.permission.id,
                    "code": rp.permission.code,
                    "name": rp.permission.name,
                    "module": rp.permission.module,
                    "action": rp.permission.action,
                }
                for rp in role.role_permissions
            ]
            user_count = len([ur for ur in role.user_roles if ur.is_active])

        return RoleResponse(
            id=role_dict["id"],
            tenant_id=None,
            code=role_dict["code"],
            name=role_dict["name"],
            description=role_dict["description"],
            is_system=role_dict["is_system"],
            is_default=role_dict["is_default"],
            priority=role_dict["priority"],
            parent_role_id=role_dict["parent_role_id"],
            created_by=role.created_by if role else None,
            permissions=permissions,
            user_count=user_count,
            created_at=role_dict["created_at"],
            updated_at=role_dict["updated_at"],
        )
    except ValueError as e:
        # TENANT classification: business rule violation (invalid permission assignment)
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction
            session_end = tz_now()
            # ValueError is only raised by validate_role_permissions → always a permission update
            _tenant_fail_details = {
                "action_type": "UPDATE_PERMISSION",
                "role_id": role_id,
                "error_classification": "TENANT_INVALID_PERMISSION_ASSIGNMENT",
                "error_message": type(e).__name__,
                "units_deducted": 0,
            }
            _tenant_fail_entry = await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ROLE_UPDATE,
                entity_type="ROLE_PERMISSION",
                entity_id=None,
                details=_tenant_fail_details,
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="TENANT",
                error_code="TENANT_INVALID_PERMISSION_ASSIGNMENT",
                refund_flag="NO",
            )
            if _tenant_fail_entry is not None:
                print(f"[AUDIT] ✅ Failure audit created: role_update TENANT entity_type=ROLE_PERMISSION, id={_tenant_fail_entry.id}")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — role_update TENANT INSERT failed silently for role {role_id}")
        except Exception as _val_audit_e:
            print(f"[AUDIT] ⚠️ Failed to write TENANT failure audit for role_update: {_val_audit_e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        # AL06: Log system failure audit (SYSTEM_DATABASE_FAILURE or SYSTEM_UNEXPECTED_EXCEPTION)
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction

            session_end = tz_now()
            err_name = type(e).__name__.lower()
            err_module = getattr(type(e), '__module__', '') or ''
            err_str = str(e).lower()
            _db_keywords = ("database", "sql", "asyncpg", "operational", "connection", "disconnect", "postgres", "timeout")
            if (
                any(kw in err_name for kw in _db_keywords)
                or any(kw in err_module for kw in ("asyncpg", "sqlalchemy", "psycopg"))
                or any(kw in err_str for kw in ("connection", "database", "deadlock", "timeout"))
            ):
                error_code = _classify_error_code("SYSTEM_DATABASE_FAILURE")
            else:
                error_code = _classify_error_code("SYSTEM_UNEXPECTED_EXCEPTION")

            # Classify entity_type and action_type based on whether the request was a permission update
            _sys_is_perm_update = role_data.permission_ids is not None
            _sys_entity_type = "ROLE_PERMISSION" if _sys_is_perm_update else "role"
            _sys_fail_details = {
                "role_id": role_id,
                "error_classification": error_code,
                "error_code_recorded": error_code,   # explicit mirror for audit detail query validation
                "error_message": type(e).__name__,   # class name only — no stack trace or PII
                "units_deducted": 0,                 # RBAC operations are never billable
                "subscription_limits_check": _subscription_check,
            }
            if _sys_is_perm_update:
                _sys_fail_details["action_type"] = "UPDATE_PERMISSION"

            _audit_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ROLE_UPDATE,
                entity_type=_sys_entity_type,
                entity_id=None,  # role.id is integer, not UUID — stored in details instead
                details=_sys_fail_details,
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,  # system failure = session interrupted by system
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="NO",  # RBAC never consumes units — nothing to refund
            )
            # Atomicity: open a fresh session so a dead main session doesn't drop the audit row
            _sys_fail_entry = None
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as fresh_db:
                    _sys_fail_entry = await log_audit(db=fresh_db, **_audit_kwargs)
            except Exception as _fresh_db_e:
                print(f"[AUDIT] Fresh-session audit write failed ({_fresh_db_e}), falling back to main session")
                # Fall back to original session — retry/rollback handles aborted-state recovery
                _sys_fail_entry = await log_audit(db=db, **_audit_kwargs)
            if _sys_fail_entry is not None:
                print(f"[AUDIT] ✅ Failure audit created: role_update {error_code} "
                      f"entity_type={_sys_entity_type} error_origin=SYSTEM, id={_sys_fail_entry.id}")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — role_update {error_code} INSERT failed silently for role {role_id}")
        except Exception as _sys_audit_e:
            print(f"[AUDIT] ⚠️ Failed to write SYSTEM failure audit for role_update: {_sys_audit_e}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update role"
        )


@router.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(
    role_id: int,
    request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("roles:delete")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Delete a role (tenant admin only, system roles cannot be deleted)"""
    from app.utils.tz import tz_now
    session_start = tz_now()

    try:
        deleted = await RBACService.delete_role(
            db,
            role_id,
            current_user.id,
            current_user.name,
            tenant_id=current_user.tenant_id,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            actor_role=current_user.role,
            session_start_time=session_start,
        )

        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Role not found"
            )
    except ValueError as e:
        # TENANT classification: business rule violation (attempt to delete a system role)
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction
            session_end = tz_now()
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ROLE_DELETE,
                entity_type="role",
                entity_id=None,
                details={
                    "role_id": role_id,
                    "error_classification": "TENANT_SYSTEM_ROLE_PROTECTED",
                    "error_message": type(e).__name__,
                    "units_deducted": 0,
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="TENANT",
                error_code="TENANT_SYSTEM_ROLE_PROTECTED",
                refund_flag="NO",
            )
        except Exception:
            pass
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        # SYSTEM classification: infrastructure/DB failure during role deletion
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction
            session_end = tz_now()
            err_name = type(e).__name__.lower()
            err_module = getattr(type(e), '__module__', '') or ''
            err_str = str(e).lower()
            _db_keywords = ("database", "sql", "asyncpg", "operational", "connection", "disconnect", "postgres", "timeout")
            if (
                any(kw in err_name for kw in _db_keywords)
                or any(kw in err_module for kw in ("asyncpg", "sqlalchemy", "psycopg"))
                or any(kw in err_str for kw in ("connection", "database", "deadlock", "timeout"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            _audit_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ROLE_DELETE,
                entity_type="role",
                entity_id=None,
                details={
                    "role_id": role_id,
                    "error_classification": error_code,
                    "error_message": type(e).__name__,
                    "units_deducted": 0,
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="NO",
            )
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as fresh_db:
                    await log_audit(db=fresh_db, **_audit_kwargs)
            except Exception:
                await log_audit(db=db, **_audit_kwargs)
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete role"
        )


# ============================================
# User Role Endpoints
# ============================================

@router.get("/users/{user_id}/roles", response_model=UserRolesResponse)
async def get_user_roles(
    user_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Get roles assigned to a user"""
    user_roles = await RBACService.get_user_roles(db, user_id)
    permissions = await RBACService.get_user_permissions(db, user_id)

    roles = [
        UserRoleResponse(
            id=ur.id,
            role_id=ur.role_id,
            role_code=ur.role.code,
            role_name=ur.role.name,
            assigned_at=ur.assigned_at,
            expires_at=ur.expires_at,
            is_active=ur.is_active,
        )
        for ur in user_roles
    ]

    return UserRolesResponse(
        user_id=user_id,
        roles=roles,
        effective_permissions=list(permissions)
    )


@router.put("/users/{user_id}/roles", response_model=UserRolesResponse)
async def assign_user_roles(
    user_id: UUID,
    assignment: UserRoleAssignment,
    request: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Assign roles to a user (replaces existing roles)"""
    from app.utils.tz import tz_now
    session_start = tz_now()

    try:
        # ✅ AUTO-SYNC: Role tags are now automatically synced in assign_roles_to_user
        user_roles = await RBACService.assign_roles_to_user(
            db,
            user_id,
            assignment.role_ids,
            current_user.id,
            current_user.name,
            assignment.expires_at,
            tenant_id=current_user.tenant_id,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            actor_role=current_user.role,
            session_start_time=session_start,
        )

        # ⚠️ DISABLED: Don't auto-sync permissions from role
        # The role is just a label/tag, permissions are managed separately
        # Admins manually select which permissions to enable for each user
        print(f"\n[ROLE ASSIGNMENT] Role assigned with automatic tag sync")
        print(f"[ROLE ASSIGNMENT] Permissions must be set manually through Edit User page\n")

        # Reload to get full role data
        user_roles = await RBACService.get_user_roles(db, user_id)
        permissions = await RBACService.get_user_permissions(db, user_id)

        roles = [
            UserRoleResponse(
                id=ur.id,
                role_id=ur.role_id,
                role_code=ur.role.code,
                role_name=ur.role.name,
                assigned_at=ur.assigned_at,
                expires_at=ur.expires_at,
                is_active=ur.is_active,
            )
            for ur in user_roles
        ]

        return UserRolesResponse(
            user_id=user_id,
            roles=roles,
            effective_permissions=list(permissions)
        )
    except HTTPException:
        raise
    except Exception as e:
        # AL06: Log system failure audit
        try:
            from app.services.audit import log_audit
            from app.models.audit import AuditAction

            session_end = tz_now()
            err_name = type(e).__name__.lower()
            err_module = getattr(type(e), '__module__', '') or ''
            err_str = str(e).lower()
            _db_keywords = ("database", "sql", "asyncpg", "operational", "connection", "disconnect", "postgres", "timeout")
            if (
                any(kw in err_name for kw in _db_keywords)
                or any(kw in err_module for kw in ("asyncpg", "sqlalchemy", "psycopg"))
                or any(kw in err_str for kw in ("connection", "database", "deadlock", "timeout"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            _audit_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_ROLE_CHANGE,
                entity_type="user_role_assignment",
                entity_id=None,  # display ID not generated for error path
                details={
                    "target_user_id": str(user_id),
                    "role_ids": assignment.role_ids,
                    "error_classification": error_code,
                    "error_message": type(e).__name__,  # Class name only — no stack trace or PII
                    "units_deducted": 0,  # RBAC operations are never billable
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RBAC",
                session_start_time=session_start,
                session_end_time=session_end,
                interruption_time=session_end,  # DB failure = session interrupted by system
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="NO",  # RBAC never consumes units — nothing to refund
            )
            # Atomicity: open a fresh session so a dead main session doesn't drop the audit row
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as fresh_db:
                    await log_audit(db=fresh_db, **_audit_kwargs)
            except Exception:
                # Fall back to original session — retry/rollback handles aborted-state recovery
                await log_audit(db=db, **_audit_kwargs)
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to assign roles"
        )


# ============================================
# Permission Check Endpoints
# ============================================

@router.get("/me/permissions")
async def get_my_permissions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Get current user's effective permissions"""
    # Tenant admin has all permissions
    if current_user.is_tenant_admin:
        all_permissions = await RBACService.get_all_permissions(db)
        return {
            "user_id": str(current_user.id),
            "is_tenant_admin": True,
            "permissions": [p.code for p in all_permissions],
            "roles": ["tenant_admin"]
        }

    # Get from RBAC tables
    permissions = await RBACService.get_user_permissions(db, current_user.id)
    user_roles = await RBACService.get_user_roles(db, current_user.id)

    # If no RBAC roles, fall back to legacy permissions
    if not user_roles:
        legacy_perms = []
        if current_user.can_create_jd:
            legacy_perms.append("jd:create")
        if current_user.can_manage_jd:
            legacy_perms.extend(["jd:read", "jd:update", "jd:delete"])
        if current_user.can_upload_resumes:
            legacy_perms.append("resumes:create")
        if current_user.can_view_resumes:
            legacy_perms.append("resumes:read")
        if current_user.can_access_internal_db:
            legacy_perms.append("internal_db:read")
        if current_user.can_create_assessments:
            legacy_perms.extend(["assessments:create", "assessments:read", "assessments:update"])
        if current_user.can_view_analytics:
            legacy_perms.append("analytics:read")
        if current_user.can_manage_settings:
            legacy_perms.extend(["settings:read", "settings:update"])
        if current_user.can_manage_users:
            legacy_perms.extend(["users:read", "users:create", "users:update", "users:delete"])

        return {
            "user_id": str(current_user.id),
            "is_tenant_admin": False,
            "permissions": list(set(legacy_perms)),
            "roles": [current_user.role],
            "legacy_mode": True
        }

    return {
        "user_id": str(current_user.id),
        "is_tenant_admin": False,
        "permissions": list(permissions),
        "roles": [ur.role.code for ur in user_roles]
    }


@router.post("/check-permissions", response_model=PermissionCheckResponse)
async def check_permissions(
    request: PermissionCheckRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Check if current user has specific permissions"""
    user_permissions = await RBACService.get_user_permissions(db, current_user.id)

    # Tenant admin has all permissions
    if current_user.is_tenant_admin:
        result = {code: True for code in request.permission_codes}
    else:
        result = {code: code in user_permissions for code in request.permission_codes}

    user_roles = await RBACService.get_user_roles(db, current_user.id)

    return PermissionCheckResponse(
        user_id=current_user.id,
        permissions=result,
        roles=[ur.role.code for ur in user_roles] if user_roles else [current_user.role]
    )


# ============================================
# Audit Log Endpoints
# ============================================

@router.get("/audit-logs", response_model=AuditLogResponse)
async def get_audit_logs(
    page: int = 1,
    page_size: int = 50,
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    action: Optional[str] = None,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db)
):
    """Get RBAC audit logs (tenant admin only) - filtered from main audit_logs table"""
    logs, total = await RBACService.get_audit_logs(
        db,
        tenant_id=current_user.tenant_id,
        page=page,
        page_size=page_size,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action
    )

    # logs is now a list of dicts, return directly
    return AuditLogResponse(
        logs=logs,
        total=total,
        page=page,
        page_size=page_size
    )


# ============================================
# Admin Utility Endpoints
# ============================================

@router.post("/admin/sync-all-user-permissions")
async def sync_all_user_permissions(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db)
):
    """
    Admin endpoint to sync all users' role-based permissions to boolean columns.
    This is needed when:
    1. Upgrading from old system to new RBAC system
    2. Roles were assigned before the auto-sync feature was deployed
    3. Manual fix needed for any permission sync issues
    """
    from sqlalchemy import select

    print("\n" + "=" * 80)
    print("ADMIN: SYNCING ALL USER PERMISSIONS")
    print("=" * 80)

    # Get all users with active role assignments
    result = await db.execute(
        select(UserRole.user_id)
        .where(UserRole.is_active == True)
        .distinct()
    )
    user_ids = [row[0] for row in result.fetchall()]

    print(f"\n Found {len(user_ids)} users with active role assignments")

    if not user_ids:
        return {
            "success": True,
            "message": "No users with role assignments to sync",
            "users_synced": 0
        }

    # Sync each user
    synced_count = 0
    errors = []

    for user_id in user_ids:
        try:
            print(f"\n Syncing user {user_id}...")
            await RBACService.sync_user_permissions_to_columns(db, user_id)
            synced_count += 1
        except Exception as e:
            error_msg = f"Failed to sync user {user_id}: {str(e)}"
            print(f"   ❌ {error_msg}")
            errors.append(error_msg)

    print("\n" + "=" * 80)
    print(f"SYNC COMPLETE: {synced_count}/{len(user_ids)} users synced")
    print("=" * 80 + "\n")

    return {
        "success": True,
        "message": f"Successfully synced {synced_count} users",
        "users_synced": synced_count,
        "total_users": len(user_ids),
        "errors": errors if errors else None
    }


@router.post("/admin/sync-all-role-tags")
async def sync_all_role_tags(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db)
):
    """
    Admin endpoint to sync all users' role tags (users.role column).
    This fixes the role tag display in the UI when:
    1. Users have no role tag displayed
    2. Role tags are outdated after role code changes
    3. Tags are inconsistent after migrations
    """
    from sqlalchemy import select, text

    print("\n" + "=" * 80)
    print("ADMIN: SYNCING ALL USER ROLE TAGS")
    print("=" * 80)

    # Get all users with active role assignments
    result = await db.execute(
        select(UserRole.user_id)
        .where(UserRole.is_active == True)
        .distinct()
    )
    user_ids = [row[0] for row in result.fetchall()]

    print(f"\n Found {len(user_ids)} users with active role assignments")

    if not user_ids:
        return {
            "success": True,
            "message": "No users with role assignments to sync",
            "users_synced": 0
        }

    # Sync each user's role tag
    synced_count = 0
    errors = []

    for user_id in user_ids:
        try:
            # Get user's primary (first) active role
            user_roles = await RBACService.get_user_roles(db, user_id)
            if user_roles and len(user_roles) > 0:
                primary_role_code = user_roles[0].role.code
                primary_role_name = user_roles[0].role.name

                # Update users.role column
                await db.execute(
                    text("UPDATE users SET role = :role WHERE id = :user_id"),
                    {"role": primary_role_code, "user_id": user_id}
                )

                print(f"   ✓ User {user_id}: {primary_role_name} ({primary_role_code})")
                synced_count += 1
        except Exception as e:
            error_msg = f"Failed to sync user {user_id}: {str(e)}"
            print(f"   ❌ {error_msg}")
            errors.append(error_msg)

    await db.commit()

    print("\n" + "=" * 80)
    print(f"SYNC COMPLETE: {synced_count}/{len(user_ids)} role tags synced")
    print("=" * 80 + "\n")

    return {
        "success": True,
        "message": f"Successfully synced role tags for {synced_count} users",
        "users_synced": synced_count,
        "total_users": len(user_ids),
        "errors": errors if errors else None
    }
