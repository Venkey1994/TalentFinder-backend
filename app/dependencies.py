"""
FastAPI Dependencies
Multi-tenant database support with PS04 Status Enforcement
"""
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Callable, Optional
from uuid import UUID
from dataclasses import dataclass
from datetime import datetime

from app.database import get_db
from app.config import settings
from app.models.user import User, UserRole
from app.models.tenant_user import TenantUser
from app.tenant_db import TenantDatabaseManager
from app.models.tenant import TenantStatus

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login/form")


@dataclass
class TenantContext:
    """
    Holds tenant database info for current request.
    Used for routing to correct tenant database/schema.
    """
    tenant_id: UUID
    tenant_subdomain: Optional[str] = None
    database_name: Optional[str] = None
    schema_name: Optional[str] = None
    database_host: Optional[str] = None
    database_port: Optional[int] = None
    isolation_type: Optional[str] = None  # 'DATABASE' or 'SCHEMA'


@dataclass
class CurrentUser:
    """Represents current authenticated user (tenant admin or regular user)"""
    id: UUID
    tenant_id: UUID
    email: str
    name: str
    role: str
    is_tenant_admin: bool  # True if logged in via tenants table
    # Permissions
    can_create_jd: bool = True
    can_manage_jd: bool = True
    can_upload_resumes: bool = True
    can_view_resumes: bool = True
    can_access_internal_db: bool = True
    can_create_assessments: bool = True
    can_view_analytics: bool = True
    can_manage_settings: bool = True
    can_manage_users: bool = True
    # Tenant database info
    database_name: Optional[str] = None
    database_host: Optional[str] = None
    database_port: Optional[int] = None
    schema_name: Optional[str] = None
    isolation_type: Optional[str] = None
    tenant_subdomain: Optional[str] = None
    # Usage tracking API key
    api_key: Optional[str] = None

    def to_tenant_context(self) -> TenantContext:
        """Convert to TenantContext for database routing"""
        return TenantContext(
            tenant_id=self.tenant_id,
            tenant_subdomain=self.tenant_subdomain,
            database_name=self.database_name,
            schema_name=self.schema_name,
            database_host=self.database_host,
            database_port=self.database_port,
            isolation_type=self.isolation_type,
        )


# ==========================================
# PS04: TENANT STATUS ENFORCEMENT
# ==========================================

class TenantSuspendedException(HTTPException):
    """Exception raised when tenant account is suspended (PS04)"""
    def __init__(self, reason: str = None, suspended_at: datetime = None):
        detail = {
            "error": "TENANT_SUSPENDED",
            "message": "Your organization's account has been suspended.",
            "reason": reason or "Please contact your administrator or support for more information.",
            "suspended_at": suspended_at.isoformat() if suspended_at else None,
            "action_required": "Contact support to resolve the suspension and restore access.",
            "support_email": settings.SUPPORT_EMAIL if hasattr(settings, 'SUPPORT_EMAIL') else "support@talentflow.com"
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Tenant-Status": "SUSPENDED"}
        )


class TenantExpiredException(HTTPException):
    """Exception raised when tenant plan has expired (PS04)"""
    def __init__(self, expired_at: datetime = None):
        detail = {
            "error": "TENANT_EXPIRED",
            "message": "Your organization's subscription plan has expired.",
            "expired_at": expired_at.isoformat() if expired_at else None,
            "action_required": "Please renew your subscription to restore access to platform features.",
            "renewal_instructions": "Visit your billing settings or contact sales to renew your plan.",
            "support_email": settings.SUPPORT_EMAIL if hasattr(settings, 'SUPPORT_EMAIL') else "support@talentflow.com"
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Tenant-Status": "EXPIRED"}
        )


class TenantInactiveException(HTTPException):
    """Exception raised when tenant is in non-active state (PS04)"""
    def __init__(self, tenant_status: str):
        detail = {
            "error": "TENANT_INACTIVE",
            "message": f"Your organization's account is currently {tenant_status.lower()}.",
            "status": tenant_status,
            "action_required": "Please wait for account activation or contact support.",
            "support_email": settings.SUPPORT_EMAIL if hasattr(settings, 'SUPPORT_EMAIL') else "support@talentflow.com"
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Tenant-Status": tenant_status}
        )


async def log_blocked_access_audit(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    tenant_status: str,
    action_attempted: str = None,
    request_path: str = None,
    ip_address: str = None,
    user_agent: str = None,
):
    """
    Log blocked access attempt to audit log (PS04 Requirement).
    Logs include: Tenant ID, User ID, feature/action attempted, status, timestamp.
    """
    try:
        from app.models.audit import AuditLog, AuditAction

        # Determine the appropriate audit action
        if tenant_status == TenantStatus.SUSPENDED.value or tenant_status == "SUSPENDED":
            audit_action = AuditAction.ACCESS_BLOCKED_SUSPENDED
        elif tenant_status == TenantStatus.EXPIRED.value or tenant_status == "EXPIRED":
            audit_action = AuditAction.ACCESS_BLOCKED_EXPIRED
        else:
            audit_action = AuditAction.ACCESS_BLOCKED_INACTIVE

        audit_log = AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=audit_action,
            entity_type="tenant",
            entity_id=tenant_id,
            details={
                "tenant_status": tenant_status,
                "action_attempted": action_attempted or request_path,
                "request_path": request_path,
                "blocked_at": datetime.utcnow().isoformat(),
                "reason": f"Access denied due to tenant status: {tenant_status}",
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(audit_log)
        await db.commit()
        print(f"[PS04] Blocked access logged: tenant={tenant_id}, user={user_id}, status={tenant_status}")
    except Exception as e:
        print(f"[PS04] Failed to log blocked access audit: {e}")
        # Don't raise - logging failure shouldn't block the status check


def check_tenant_status_and_raise(
    tenant,
    user_id: UUID = None,
    db: AsyncSession = None,
    request_path: str = None,
):
    """
    Check tenant status and raise appropriate exception if not active (PS04).
    This is the core enforcement function called on every authenticated request.
    """
    tenant_status = tenant.status if hasattr(tenant.status, 'value') else tenant.status
    status_value = tenant_status.value if hasattr(tenant_status, 'value') else str(tenant_status)

    # Active tenants have full access
    if status_value == TenantStatus.ACTIVE.value or status_value == "ACTIVE":
        return  # Access granted

    # Suspended tenants - block with suspension reason
    if status_value == TenantStatus.SUSPENDED.value or status_value == "SUSPENDED":
        reason_text = None
        if hasattr(tenant, 'suspension_reason') and tenant.suspension_reason:
            reason_map = {
                "POLICY_VIOLATION": "Account suspended due to policy violation.",
                "NON_PAYMENT": "Account suspended due to payment issues. Please update your payment method.",
                "SECURITY_CONCERN": "Account suspended for security review.",
                "ABUSE": "Account suspended due to terms of service violation.",
                "REQUESTED_BY_TENANT": "Account suspended at your organization's request.",
                "OTHER": "Account suspended. Please contact support for details.",
            }
            reason_val = tenant.suspension_reason.value if hasattr(tenant.suspension_reason, 'value') else str(tenant.suspension_reason)
            reason_text = reason_map.get(reason_val, tenant.suspension_notes or "Please contact support.")

        raise TenantSuspendedException(
            reason=reason_text,
            suspended_at=tenant.suspended_at if hasattr(tenant, 'suspended_at') else None
        )

    # Expired tenants - block with renewal instructions
    if status_value == TenantStatus.EXPIRED.value or status_value == "EXPIRED":
        raise TenantExpiredException(
            expired_at=tenant.expired_at if hasattr(tenant, 'expired_at') else None
        )

    # Other inactive states (PENDING_ACTIVATION, PROVISIONING, DELETED, FAILED)
    raise TenantInactiveException(tenant_status=status_value)


async def get_token_payload(token: str = Depends(oauth2_scheme)) -> dict:
    """Extract and validate JWT token payload"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        if payload.get("sub") is None:
            raise credentials_exception
        return payload
    except JWTError:
        raise credentials_exception


async def get_current_user(
    payload: dict = Depends(get_token_payload),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """
    Get current authenticated user.
    Supports both tenant admin login and regular user login.
    ALWAYS reads database config from tenants table (not JWT token).
    """
    user_id = payload.get("sub")
    tenant_id = payload.get("tenant_id")

    # ALWAYS fetch current database config from tenants table
    from app.models.tenant import Tenant
    tenant_result = await db.execute(
        select(Tenant).where(Tenant.id == UUID(tenant_id))
    )
    tenant = tenant_result.scalar_one_or_none()

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tenant not found",
        )

    # PS04: Check tenant status BEFORE allowing any access
    # This enforces status check on every authenticated request
    tenant_status = tenant.status.value if hasattr(tenant.status, 'value') else str(tenant.status)
    if tenant_status != TenantStatus.ACTIVE.value and tenant_status != "ACTIVE":
        # Log blocked access attempt
        await log_blocked_access_audit(
            db=db,
            tenant_id=tenant.id,
            user_id=UUID(user_id) if user_id else tenant.id,
            tenant_status=tenant_status,
            action_attempted="authenticated_request",
        )
        # Raise appropriate exception based on status
        check_tenant_status_and_raise(tenant)

    # Use database config from tenants table (not JWT token)
    db_name = tenant.database_name
    db_host = tenant.database_host or settings.DATABASE_HOST
    # Override localhost with configured host
    if db_host == "localhost" or db_host == "127.0.0.1":
        db_host = settings.DATABASE_HOST
    db_port = tenant.database_port or settings.DATABASE_PORT
    schema_name = tenant.schema_name
    # Use SCHEMA isolation when schema_name exists (tables are in schema)
    isolation_type = "SCHEMA" if schema_name else (tenant.isolation_type or "DATABASE")

    print(f"[AUTH] Tenant {tenant_id}: db_name={db_name}, schema_name={schema_name}, isolation_type={isolation_type}")

    # If user_id == tenant_id, this is a tenant admin login
    if user_id == tenant_id:
        return CurrentUser(
            id=tenant.id,
            tenant_id=tenant.id,
            email=tenant.admin_email,
            name=tenant.admin_name or tenant.name,
            role="tenant_admin",
            is_tenant_admin=True,
            can_create_jd=True,
            can_manage_jd=True,
            can_upload_resumes=True,
            can_view_resumes=True,
            can_access_internal_db=True,
            can_create_assessments=True,
            can_view_analytics=True,
            can_manage_settings=True,
            can_manage_users=True,
            database_name=db_name,
            database_host=db_host,
            database_port=db_port,
            schema_name=schema_name,
            isolation_type=isolation_type,
            api_key=tenant.api_key,
        )

    # Regular user login - get user from tenant's database
    if db_name:
        # Use proper isolation method based on isolation_type
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=db_name,
            schema_name=schema_name,
            database_host=db_host,
            database_port=db_port,
            isolation_type=isolation_type or "SCHEMA"
        ) as tenant_db:
            result = await tenant_db.execute(
                select(TenantUser).where(TenantUser.id == UUID(user_id), TenantUser.is_active == True)
            )
            tenant_user = result.scalar_one_or_none()

        if not tenant_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )

        # Get permissions from JSON or defaults
        perms = tenant_user.permissions or tenant_user.get_default_permissions()

        # Map tenant role to main role format (normalize to lowercase)
        role_str = tenant_user.role if isinstance(tenant_user.role, str) else tenant_user.role.value
        role_str = role_str.lower() if role_str else "recruiter"
        if role_str == "admin":
            role_str = "tenant_admin"
        elif role_str not in ["tenant_admin", "recruiter", "viewer"]:
            role_str = "recruiter"

        return CurrentUser(
            id=tenant_user.id,
            tenant_id=UUID(tenant_id),  # Use tenant_id from token
            email=tenant_user.email,
            name=tenant_user.full_name,
            role=role_str,
            is_tenant_admin=False,
            can_create_jd=perms.get('can_create_jd', False),
            can_manage_jd=perms.get('can_manage_jd', False),
            can_upload_resumes=perms.get('can_upload_resumes', False),
            can_view_resumes=perms.get('can_view_resumes', True),
            can_access_internal_db=perms.get('can_access_internal_db', False),
            can_create_assessments=perms.get('can_create_assessments', False),
            can_view_analytics=perms.get('can_view_analytics', False),
            can_manage_settings=perms.get('can_manage_settings', False),
            can_manage_users=perms.get('can_manage_users', False),
            database_name=db_name,
            database_host=db_host,
            database_port=db_port,
            schema_name=schema_name,
            isolation_type=isolation_type,
            api_key=tenant.api_key,  # Use tenant from earlier query
        )
    else:
        # Fallback to main database
        result = await db.execute(
            select(User).where(User.id == UUID(user_id), User.is_active == True)
        )
        user = result.scalar_one_or_none()

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )

        # Get tenant's API key for usage tracking
        from app.models.tenant import Tenant
        tenant_result = await db.execute(
            select(Tenant).where(Tenant.id == user.tenant_id)
        )
        tenant = tenant_result.scalar_one_or_none()
        tenant_api_key = tenant.api_key if tenant else None

        return CurrentUser(
            id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            name=user.name,
            role=user.role,
            is_tenant_admin=False,
            can_create_jd=user.can_create_jd,
            can_manage_jd=user.can_manage_jd,
            can_upload_resumes=user.can_upload_resumes,
            can_view_resumes=user.can_view_resumes,
            can_access_internal_db=user.can_access_internal_db,
            can_create_assessments=user.can_create_assessments,
            can_view_analytics=user.can_view_analytics,
            can_manage_settings=user.can_manage_settings,
            can_manage_users=user.can_manage_users,
            database_name=db_name,
            database_host=db_host,
            database_port=db_port,
            api_key=tenant_api_key,
        )


async def get_tenant_db(
    current_user: CurrentUser = Depends(get_current_user),
) -> AsyncSession:
    """
    Get database session for current tenant.
    Uses tenant-specific database if available.
    For SCHEMA isolation, sets search_path to tenant's schema.
    """
    if current_user.database_name:
        # Use get_tenant_session_with_schema which handles both DATABASE and SCHEMA isolation
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as session:
            yield session
    else:
        # Fallback to main database
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            yield session


def require_permission(permission: str) -> Callable:
    """
    Dependency factory to require a specific permission.
    """
    async def permission_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        # Tenant admin has all permissions
        if current_user.is_tenant_admin:
            return current_user

        if not getattr(current_user, permission, False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission.replace('can_', '').replace('_', ' ')}",
            )
        return current_user

    return permission_checker


def require_tenant_admin(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency to require tenant admin role.
    """
    if current_user.role != "tenant_admin" and not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant admin access required",
        )
    return current_user


def require_rbac_permission(permission_code: str) -> Callable:
    """
    Dependency factory to require a specific RBAC permission.
    Falls back to legacy permission checking if RBAC tables are not set up.
    Uses tenant database for RBAC checks.

    Usage:
        @router.get("/items")
        async def list_items(
            current_user: CurrentUser = Depends(require_rbac_permission("items:read"))
        ):
            ...
    """
    async def permission_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        # Tenant admin has all permissions
        if current_user.is_tenant_admin:
            return current_user

        # Try RBAC permission check first using tenant database
        try:
            from app.services.rbac import RBACService

            # Use tenant database for RBAC checks
            if current_user.database_name:
                async with TenantDatabaseManager.get_tenant_session(
                    current_user.database_name,
                    current_user.database_host,
                    current_user.database_port
                ) as tenant_db:
                    # Check if user has this permission via RBAC
                    has_permission = await RBACService.check_user_permission(
                        tenant_db, current_user.id, permission_code
                    )

                    if has_permission:
                        return current_user

                    # Get user's roles to check if they have any RBAC roles assigned
                    user_roles = await RBACService.get_user_roles(
                        tenant_db, current_user.id
                    )

                    # If user has RBAC roles but doesn't have permission, deny
                    if user_roles:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Permission denied: {permission_code}",
                        )

            # Fall back to legacy permission check if no RBAC roles or no tenant database
            legacy_permission = _map_rbac_to_legacy_permission(permission_code)
            if legacy_permission and getattr(current_user, legacy_permission, False):
                return current_user

            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission_code}",
            )

        except ImportError:
            # RBAC service not available, use legacy permissions
            legacy_permission = _map_rbac_to_legacy_permission(permission_code)
            if legacy_permission and getattr(current_user, legacy_permission, False):
                return current_user

            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission_code}",
            )

    return permission_checker


def _map_rbac_to_legacy_permission(permission_code: str) -> Optional[str]:
    """Map RBAC permission code to legacy boolean permission field"""
    mapping = {
        # Job Descriptions
        "jd:create": "can_create_jd",
        "jd:read": "can_manage_jd",
        "jd:update": "can_manage_jd",
        "jd:delete": "can_manage_jd",
        # Resumes
        "resumes:create": "can_upload_resumes",
        "resumes:read": "can_view_resumes",
        "resumes:update": "can_upload_resumes",
        "resumes:delete": "can_upload_resumes",
        # Internal Database
        "internal_db:read": "can_access_internal_db",
        # Assessments
        "assessments:create": "can_create_assessments",
        "assessments:read": "can_create_assessments",
        "assessments:update": "can_create_assessments",
        "assessments:delete": "can_create_assessments",
        # Analytics
        "analytics:read": "can_view_analytics",
        # Settings
        "settings:read": "can_manage_settings",
        "settings:update": "can_manage_settings",
        # Users
        "users:create": "can_manage_users",
        "users:read": "can_manage_users",
        "users:update": "can_manage_users",
        "users:delete": "can_manage_users",
        # Roles - requires user management permission
        "roles:create": "can_manage_users",
        "roles:read": "can_manage_users",
        "roles:update": "can_manage_users",
        "roles:delete": "can_manage_users",
    }
    return mapping.get(permission_code)


# ==========================================
# PS06: READ-ONLY MODE ENFORCEMENT
# ==========================================

class ReadOnlyModeException(HTTPException):
    """Exception raised when tenant is in read-only mode (PS06)"""
    def __init__(self, violations: dict = None, action_attempted: str = None):
        violation_msgs = []
        if violations:
            for key, val in violations.items():
                if isinstance(val, dict):
                    violation_msgs.append(f"{key}: {val.get('current', 0)}/{val.get('limit', 0)}")
                else:
                    violation_msgs.append(f"{key}: {val}")

        detail = {
            "error": "READ_ONLY_MODE",
            "message": "Your account is in read-only mode due to usage exceeding plan limits.",
            "action_attempted": action_attempted,
            "violations": violations or {},
            "action_required": "Please reduce your usage to comply with your current plan limits.",
            "instructions": violation_msgs or ["Contact support for assistance."],
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Read-Only-Mode": "true"}
        )


async def check_read_only_mode(
    current_user: CurrentUser,
    action_type: str = "upload",
) -> bool:
    """
    Check if tenant is in read-only mode and should block the action.
    Returns True if action should be blocked.

    Usage in endpoints:
        from app.dependencies import check_read_only_mode, ReadOnlyModeException

        @router.post("/upload")
        async def upload_resume(..., current_user: CurrentUser = Depends(get_current_user)):
            if await check_read_only_mode(current_user, "resume_upload"):
                raise ReadOnlyModeException(action_attempted="resume_upload")
    """
    try:
        from app.tenant_db import TenantDatabaseManager
        from sqlalchemy import text

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            result = await tenant_db.execute(
                text("""
                    SELECT is_read_only, read_only_reason, read_only_violations
                    FROM company_settings LIMIT 1
                """)
            )
            row = result.fetchone()

            if row and row[0] == "true":
                return True

        return False

    except Exception as e:
        print(f"[PS06] Error checking read-only mode: {e}")
        return False


async def enforce_read_only_check(
    current_user: CurrentUser,
    action_type: str,
    landlord_db: AsyncSession = None,
):
    """
    Enforce read-only check and raise exception if blocked (PS06 Requirement).
    Logs blocked action for audit.

    Usage in endpoints:
        @router.post("/upload")
        async def upload_resume(
            ...,
            current_user: CurrentUser = Depends(get_current_user),
            db: AsyncSession = Depends(get_db)
        ):
            await enforce_read_only_check(current_user, "resume_upload", db)
            # ... proceed with upload
    """
    try:
        from app.tenant_db import TenantDatabaseManager
        from sqlalchemy import text

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            result = await tenant_db.execute(
                text("""
                    SELECT is_read_only, read_only_reason, read_only_violations
                    FROM company_settings LIMIT 1
                """)
            )
            row = result.fetchone()

            if row and row[0] == "true":
                violations = row[2] if row[2] else {}

                # Log blocked action to audit
                if landlord_db:
                    from app.services.plan_downgrade import log_blocked_action_audit
                    await log_blocked_action_audit(
                        db=landlord_db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.user_id,
                        action_attempted=action_type,
                        violations=violations,
                    )

                raise ReadOnlyModeException(
                    violations=violations,
                    action_attempted=action_type
                )

    except ReadOnlyModeException:
        raise
    except Exception as e:
        print(f"[PS06] Error in read-only enforcement: {e}")
        # Don't block on check failure - log and continue
