"""
FastAPI Dependencies
Multi-tenant database support with PS04 Status Enforcement
"""
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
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
        # Standardized error format for UI
        detail = {
            "error_code": "SUBSCRIPTION_INACTIVE",
            "message": "Your subscription is inactive. Please renew to continue.",
            # Additional context for detailed UI handling
            "status": "SUSPENDED",
            "reason": reason or "Account suspended. Please contact support.",
            "suspended_at": suspended_at.isoformat() if suspended_at else None,
            "action_required": "contact_support",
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
        # Standardized error format for UI
        detail = {
            "error_code": "SUBSCRIPTION_INACTIVE",
            "message": "Your subscription is inactive. Please renew to continue.",
            # Additional context for detailed UI handling
            "status": "EXPIRED",
            "expired_at": expired_at.isoformat() if expired_at else None,
            "action_required": "renew_subscription",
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
        # Standardized error format for UI
        detail = {
            "error_code": "SUBSCRIPTION_INACTIVE",
            "message": "Your subscription is inactive. Please renew to continue.",
            # Additional context for detailed UI handling
            "status": tenant_status,
            "action_required": "wait_activation" if tenant_status in ["PENDING_ACTIVATION", "PROVISIONING"] else "contact_support",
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
    Uses raw SQL with explicit public schema to avoid ORM schema issues.
    """
    try:
        from sqlalchemy import text
        import json
        import uuid as uuid_module

        # Determine the appropriate audit action based on tenant status
        # These enum values are added via migration: add_ps04_audit_enums
        if tenant_status == TenantStatus.SUSPENDED.value or tenant_status == "SUSPENDED":
            audit_action = "access_blocked_suspended"
        elif tenant_status == TenantStatus.EXPIRED.value or tenant_status == "EXPIRED":
            audit_action = "access_blocked_expired"
        else:
            audit_action = "access_blocked_inactive"

        details = {
            "tenant_status": tenant_status,
            "action_attempted": action_attempted or request_path,
            "request_path": request_path,
            "blocked_at": datetime.utcnow().isoformat(),
            "reason": f"Access denied due to tenant status: {tenant_status}",
        }

        # Use raw SQL with explicit public schema to avoid ORM issues
        # Include category column which is NOT NULL in the database
        await db.execute(
            text("""
                INSERT INTO public.audit_logs
                (id, tenant_id, user_id, action, category, entity_type, entity_id, details, ip_address, user_agent, created_at)
                VALUES (:id, :tenant_id, :user_id, :action, :category, :entity_type, :entity_id, CAST(:details AS jsonb), :ip_address, :user_agent, :created_at)
            """),
            {
                "id": uuid_module.uuid4(),
                "tenant_id": tenant_id,
                "user_id": user_id,
                "action": audit_action,
                "category": "security",
                "entity_type": "tenant",
                "entity_id": tenant_id,
                "details": json.dumps(details),
                "ip_address": ip_address,
                "user_agent": user_agent,
                "created_at": datetime.utcnow(),
            }
        )
        await db.commit()
        print(f"[PS04] Blocked access logged: tenant={tenant_id}, user={user_id}, status={tenant_status}")
    except Exception as e:
        print(f"[PS04] Failed to log blocked access audit: {e}")
        # Rollback to prevent PendingRollbackError in subsequent operations
        try:
            await db.rollback()
        except Exception:
            pass
        # Don't raise - logging failure shouldn't block the status check


def check_tenant_status_and_raise(
    tenant,
    user_id: UUID = None,
    db: AsyncSession = None,
    request_path: str = None,
    tenant_status: str = None,
    suspension_reason: str = None,
    suspension_notes: str = None,
    suspended_at: datetime = None,
    expired_at: datetime = None,
):
    """
    Check tenant status and raise appropriate exception if not active (PS04).
    This is the core enforcement function called on every authenticated request.

    IMPORTANT: All tenant attributes (suspension_reason, suspended_at, etc.) must be
    passed as parameters to avoid lazy-loading issues that cause MissingGreenlet errors.
    Do NOT access tenant.attribute inside this sync function.
    """
    # Use pre-extracted tenant_status to avoid lazy-loading issues
    if tenant_status is None:
        try:
            tenant_status = tenant.status if hasattr(tenant.status, 'value') else tenant.status
        except Exception:
            # If we can't access tenant.status (lazy-loading issue), treat as inactive
            raise TenantInactiveException(tenant_status="UNKNOWN")
    status_value = tenant_status.value if hasattr(tenant_status, 'value') else str(tenant_status)

    # Active tenants have full access
    if status_value == TenantStatus.ACTIVE.value or status_value == "ACTIVE":
        return  # Access granted

    # Suspended tenants - block with suspension reason
    if status_value == TenantStatus.SUSPENDED.value or status_value == "SUSPENDED":
        reason_text = None
        if suspension_reason:
            reason_map = {
                "POLICY_VIOLATION": "Account suspended due to policy violation.",
                "NON_PAYMENT": "Account suspended due to payment issues. Please update your payment method.",
                "SECURITY_CONCERN": "Account suspended for security review.",
                "ABUSE": "Account suspended due to terms of service violation.",
                "REQUESTED_BY_TENANT": "Account suspended at your organization's request.",
                "OTHER": "Account suspended. Please contact support for details.",
            }
            reason_val = suspension_reason.value if hasattr(suspension_reason, 'value') else str(suspension_reason)
            reason_text = reason_map.get(reason_val, suspension_notes or "Please contact support.")

        raise TenantSuspendedException(
            reason=reason_text,
            suspended_at=suspended_at
        )

    # Expired tenants - block with renewal instructions
    if status_value == TenantStatus.EXPIRED.value or status_value == "EXPIRED":
        raise TenantExpiredException(
            expired_at=expired_at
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
    request: Request,
    payload: dict = Depends(get_token_payload),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """
    Get current authenticated user.
    Supports both tenant admin login and regular user login.
    ALWAYS reads database config from tenants table (not JWT token).
    Uses request.state caching to avoid duplicate DB calls per request.
    """
    # Check for cached user in request.state (avoid duplicate DB calls)
    if hasattr(request.state, '_current_user'):
        return request.state._current_user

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
    # IMPORTANT: Extract ALL tenant attributes here (in async context) to avoid lazy-loading
    # issues in the sync check_tenant_status_and_raise function
    tenant_status = tenant.status.value if hasattr(tenant.status, 'value') else str(tenant.status)
    suspension_reason = None
    suspension_notes = None
    suspended_at = None
    expired_at = None
    try:
        if hasattr(tenant, 'suspension_reason') and tenant.suspension_reason:
            suspension_reason = tenant.suspension_reason.value if hasattr(tenant.suspension_reason, 'value') else str(tenant.suspension_reason)
        if hasattr(tenant, 'suspension_notes'):
            suspension_notes = tenant.suspension_notes
        if hasattr(tenant, 'suspended_at'):
            suspended_at = tenant.suspended_at
        if hasattr(tenant, 'expired_at'):
            expired_at = tenant.expired_at
    except Exception as e:
        print(f"[PS04] Warning extracting tenant attributes: {e}")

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
        # Pass all pre-extracted attributes to avoid lazy-loading in sync function
        check_tenant_status_and_raise(
            tenant,
            tenant_status=tenant_status,
            suspension_reason=suspension_reason,
            suspension_notes=suspension_notes,
            suspended_at=suspended_at,
            expired_at=expired_at,
        )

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

    # SECURITY CHECK: Validate tenant isolation (database_name + schema_name must be unique)
    # For SCHEMA isolation: multiple tenants can share database_name if schema_name is unique
    # For DATABASE isolation: database_name must be unique
    if db_name:
        if schema_name:
            # SCHEMA isolation - check that (database_name, schema_name) is unique
            shared_check = await db.execute(
                text("""
                    SELECT COUNT(*) FROM tenants
                    WHERE database_name = :db_name
                      AND schema_name = :schema_name
                      AND id != :tenant_id
                      AND status != 'DELETED'
                """),
                {"db_name": db_name, "schema_name": schema_name, "tenant_id": UUID(tenant_id)}
            )
        else:
            # DATABASE isolation - check that database_name is unique
            shared_check = await db.execute(
                text("""
                    SELECT COUNT(*) FROM tenants
                    WHERE database_name = :db_name
                      AND id != :tenant_id
                      AND status != 'DELETED'
                """),
                {"db_name": db_name, "tenant_id": UUID(tenant_id)}
            )
        shared_count = shared_check.scalar() or 0
        if shared_count > 0:
            isolation_key = f"{db_name}.{schema_name}" if schema_name else db_name
            print(f"[SECURITY WARNING] Tenant {tenant_id} shares isolation key '{isolation_key}' with {shared_count} other tenant(s)! This is a data isolation issue.")
            # Raise error to prevent data leakage
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "TENANT_ISOLATION_VIOLATION",
                    "message": "Database configuration error detected. Please contact support.",
                    "tenant_id": str(tenant_id),
                }
            )

    print(f"[AUTH] Tenant {tenant_id}: db_name={db_name}, schema_name={schema_name}, isolation_type={isolation_type}")

    # If user_id == tenant_id, this is a tenant admin login
    if user_id == tenant_id:
        current_user = CurrentUser(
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
        request.state._current_user = current_user
        return current_user

    # Regular user login - get user from tenant's database
    if db_name:
        # Use proper isolation method based on isolation_type
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=db_name,
            schema_name=schema_name,
            database_host=db_host,
            database_port=db_port,
            isolation_type=isolation_type or "DATABASE"  # Fixed: was "SCHEMA" causing data leakage
        ) as tenant_db:
            try:
                print(f"[AUTH] Looking up user {user_id} in {db_name}.{schema_name or 'public'}")
                result = await tenant_db.execute(
                    select(TenantUser).where(TenantUser.id == UUID(user_id), TenantUser.is_active == True)
                )
                tenant_user = result.scalar_one_or_none()
                if tenant_user:
                    print(f"[AUTH] Found user: {tenant_user.email}")
                else:
                    # Try to find user without is_active check to diagnose
                    check_result = await tenant_db.execute(
                        text("SELECT id, email, is_active FROM users WHERE id = :user_id"),
                        {"user_id": user_id}
                    )
                    check_row = check_result.fetchone()
                    if check_row:
                        print(f"[AUTH] User exists but is_active={check_row[2]}: {check_row[1]}")
                    else:
                        print(f"[AUTH] User {user_id} NOT found in users table")
            except Exception as e:
                print(f"[AUTH] Error looking up user: {e}")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"User lookup failed: {str(e)}",
                )

        if not tenant_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive",
            )

        # Get permissions from JSON merged with defaults
        # Start with defaults, then override with user's explicit permissions
        default_perms = tenant_user.get_default_permissions()
        user_perms = tenant_user.permissions or {}
        perms = {**default_perms, **user_perms}  # User perms override defaults

        # Map tenant role to main role format (normalize to lowercase)
        role_str = tenant_user.role if isinstance(tenant_user.role, str) else tenant_user.role.value
        role_str = role_str.lower() if role_str else "recruiter"
        if role_str == "admin":
            role_str = "tenant_admin"
        elif role_str not in ["tenant_admin", "recruiter", "viewer"]:
            role_str = "recruiter"

        current_user = CurrentUser(
            id=tenant_user.id,
            tenant_id=UUID(tenant_id),  # Use tenant_id from token
            email=tenant_user.email,
            name=tenant_user.full_name,
            role=role_str,
            is_tenant_admin=(role_str == "tenant_admin"),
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
        request.state._current_user = current_user
        return current_user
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

        # Check if user is tenant admin based on role
        user_role = (user.role or "").lower()

        current_user = CurrentUser(
            id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            name=user.name,
            role=user.role,
            is_tenant_admin=(user_role in ["tenant_admin", "admin"]),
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
        request.state._current_user = current_user
        return current_user


async def get_tenant_db(
    current_user: CurrentUser = Depends(get_current_user),
) -> AsyncSession:
    """
    Get database session for current tenant.
    Uses tenant-specific database if available.
    For SCHEMA isolation, sets search_path to tenant's schema.

    SECURITY: This function MUST NOT fall back to main database for tenant data.
    Tenant-specific data (JDs, resumes, users, etc.) must only be accessed from
    the tenant's dedicated database to ensure proper data isolation.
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
        # SECURITY FIX: Do NOT fall back to main database for tenant data
        # This prevents cross-tenant data leakage for new tenants without database setup
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "TENANT_DATABASE_NOT_CONFIGURED",
                "message": "Your organization's database is not yet configured. Please contact support.",
                "tenant_id": str(current_user.tenant_id),
            }
        )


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

        # Recruiters have implicit assessment permissions
        role = (current_user.role or "").lower()
        if permission == "can_create_assessments" and role == "recruiter":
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


# ==========================================
# RBAC03: BILLING MANAGER ROLE CHECKS
# ==========================================

def is_billing_manager(current_user: CurrentUser) -> bool:
    """
    Check if current user is a Billing Manager (RBAC03).
    """
    role = (current_user.role or "").lower()
    return role == "billing_manager"


# ==========================================
# RBAC05: VIEWER ROLE (READ-ONLY) CHECKS
# ==========================================

def is_viewer(current_user: CurrentUser) -> bool:
    """
    Check if current user is a Viewer (RBAC05).
    Viewers have read-only access to reports/dashboards only.
    """
    role = (current_user.role or "").lower()
    return role == "viewer"


class ViewerActionBlockedException(HTTPException):
    """Exception for blocking operational actions by Viewer role (RBAC05)"""
    def __init__(self, action: str, action_type: str = "operational"):
        detail = {
            "error": "VIEWER_ACTION_BLOCKED",
            "message": f"Viewer role does not have permission to perform {action}.",
            "role": "viewer",
            "action_type": action_type,
            "action_attempted": action,
            "access_level": "read_only",
            "help_text": "Viewers have read-only access to reports and dashboards only. Contact your administrator for elevated access.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Viewer-Blocked": "true", "X-Action-Type": action_type}
        )


class ViewerDownloadBlockedException(HTTPException):
    """Exception for blocking data download/export by Viewer role (RBAC05)"""
    def __init__(self, export_type: str):
        detail = {
            "error": "VIEWER_EXPORT_BLOCKED",
            "message": f"Viewer role is not permitted to export data as {export_type}.",
            "role": "viewer",
            "export_type": export_type,
            "access_level": "read_only",
            "help_text": "Data export requires elevated permissions. Contact your administrator to request export access.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Viewer-Blocked": "true", "X-Export-Blocked": "true"}
        )


class ViewerPermissionExpansionBlockedException(HTTPException):
    """Exception for blocking permission expansion for Viewer role (RBAC05)"""
    def __init__(self):
        detail = {
            "error": "VIEWER_PERMISSION_EXPANSION_BLOCKED",
            "message": "Viewer role cannot be granted additional feature-level permissions.",
            "role": "viewer",
            "access_level": "read_only",
            "help_text": "To grant additional permissions, the user must be assigned a different role (e.g., Recruiter, Standard User).",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Viewer-Blocked": "true", "X-Permission-Expansion-Blocked": "true"}
        )


def block_viewer_operation(operation: str, operation_type: str = "operational"):
    """
    Dependency factory to block Viewer from performing any operational actions (RBAC05).
    Viewers are strictly read-only - no create, update, delete, or execute actions.

    Usage:
        @router.post("/resumes")
        async def upload_resume(
            current_user: CurrentUser = Depends(block_viewer_operation("resume_upload", "create"))
        ):
            ...
    """
    async def operation_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        if is_viewer(current_user):
            raise ViewerActionBlockedException(
                action=operation,
                action_type=operation_type
            )
        return current_user

    return operation_checker


def block_viewer_download(export_type: str = "data"):
    """
    Dependency factory to block Viewer from downloading/exporting data (RBAC05).
    Unless explicitly allowed by policy, viewers cannot export data.

    Usage:
        @router.get("/resumes/export")
        async def export_resumes(
            current_user: CurrentUser = Depends(block_viewer_download("Excel"))
        ):
            ...
    """
    async def download_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        if is_viewer(current_user):
            # Check if viewer has explicit export permission (policy override)
            permissions = getattr(current_user, 'permissions', {})
            if isinstance(permissions, dict) and permissions.get('can_export', False):
                return current_user  # Policy allows export
            raise ViewerDownloadBlockedException(export_type=export_type)
        return current_user

    return download_checker


def require_viewer_access(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency for viewer-accessible read-only endpoints (RBAC05).
    Allows viewers to access read-only reports and dashboards.
    """
    # All authenticated users can access viewer endpoints
    # (Viewer role has minimum read-only access)
    return current_user


# ==========================================
# RBAC04: STANDARD USER ROLE CHECKS
# ==========================================

def is_standard_user(current_user: CurrentUser) -> bool:
    """
    Check if current user is a Standard User (RBAC04).
    Standard Users have ZERO implicit permissions.
    """
    role = (current_user.role or "").lower()
    return role == "standard_user"


def check_explicit_permission(current_user: CurrentUser, permission: str) -> bool:
    """
    Check if Standard User has explicit permission granted (RBAC04).
    Standard Users ONLY get access if explicitly granted.
    Returns True if permission is granted, False otherwise.
    """
    # Non-standard users use normal permission checks
    if not is_standard_user(current_user):
        return True

    # Standard users need explicit permission
    permissions = getattr(current_user, 'permissions', {})
    if isinstance(permissions, dict):
        return permissions.get(permission, False)

    # Check direct attributes
    if hasattr(current_user, permission):
        return getattr(current_user, permission, False)

    return False


class StandardUserAccessDenied(HTTPException):
    """Exception for Standard User access denial with clear messaging (RBAC04)"""
    def __init__(self, feature: str, permission_required: str):
        detail = {
            "error": "ACCESS_DENIED",
            "message": f"You do not have permission to access {feature}.",
            "role": "standard_user",
            "permission_required": permission_required,
            "action_required": "Contact your Tenant Admin to request access to this feature.",
            "help_text": "Standard Users require explicit permission grants for all platform features.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Permission-Required": permission_required}
        )


def require_explicit_permission(permission: str, feature_name: str = None):
    """
    Dependency factory to require explicit permission for Standard Users (RBAC04).
    Standard Users have ZERO implicit permissions - everything must be explicitly granted.

    Usage:
        @router.post("/resumes")
        async def upload_resume(
            current_user: CurrentUser = Depends(require_explicit_permission("can_upload_resumes", "Resume Upload"))
        ):
            ...
    """
    async def permission_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        # Tenant admin has all permissions
        if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
            return current_user

        # For Standard Users, check explicit permission
        if is_standard_user(current_user):
            if not check_explicit_permission(current_user, permission):
                raise StandardUserAccessDenied(
                    feature=feature_name or permission.replace("can_", "").replace("_", " ").title(),
                    permission_required=permission
                )

        # For other roles, check the permission attribute
        if hasattr(current_user, permission):
            if not getattr(current_user, permission, False):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Permission denied: {permission} required",
                )

        return current_user

    return permission_checker


def require_billing_manager(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency to require billing manager role (RBAC03).
    """
    if not is_billing_manager(current_user) and not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Billing manager or tenant admin access required",
        )
    return current_user


# ==========================================
# ASSESSMENT ACCESS CONTROL
# ==========================================

class AssessmentAccessDeniedException(HTTPException):
    """Exception raised when non-recruiter/admin tries to access assessments"""
    def __init__(self, role: str):
        detail = {
            "error": "ASSESSMENT_ACCESS_DENIED",
            "message": "You do not have permission to access assessments.",
            "role": role,
            "allowed_roles": ["tenant_admin", "recruiter"],
            "action_required": "Contact your Tenant Admin to request Recruiter access for assessment management.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Assessment-Access-Denied": "true"}
        )


def require_assessment_access(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency to require assessment access - only Recruiter and Tenant Admin.
    Blocks Viewer, Billing Manager, and Standard User roles from accessing assessments.
    """
    # Tenant admin always has access
    if current_user.is_tenant_admin:
        return current_user

    role = (current_user.role or "").lower()

    # Allow tenant_admin and recruiter roles
    if role in ["tenant_admin", "admin", "recruiter"]:
        return current_user

    # Block all other roles
    raise AssessmentAccessDeniedException(role=role)


def block_billing_manager_operation(operation: str):
    """
    Dependency factory to block Billing Manager from performing operational actions (RBAC03).
    Use this on endpoints that should be blocked for billing_manager role.

    Usage:
        @router.post("/resumes")
        async def upload_resume(
            current_user: CurrentUser = Depends(block_billing_manager_operation("resume_upload"))
        ):
            ...
    """
    async def operation_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        if is_billing_manager(current_user):
            # Check if user has explicit permission override
            permissions = getattr(current_user, 'permissions', {})
            if isinstance(permissions, dict):
                # Map operation to permission
                permission_map = {
                    "resume_upload": "can_upload_resumes",
                    "jd_create": "can_create_jd",
                    "assessment_create": "can_create_assessments",
                    "user_manage": "can_manage_users",
                    "settings_manage": "can_manage_settings",
                }
                perm_key = permission_map.get(operation)
                if perm_key and permissions.get(perm_key, False):
                    return current_user  # Explicit permission granted

            # Block the operation
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "OPERATION_BLOCKED",
                    "message": f"Billing Manager does not have access to {operation.replace('_', ' ')}.",
                    "role": "billing_manager",
                    "operation_attempted": operation,
                    "action_required": "Contact your Tenant Admin to request access to this feature.",
                }
            )
        return current_user

    return operation_checker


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


# ==========================================
# RBAC06: FEATURE FLAG ENFORCEMENT
# ==========================================

class FeatureAccessDeniedException(HTTPException):
    """Exception raised when user doesn't have feature access (RBAC06)"""
    def __init__(self, feature: str, reason: str = None, plan_issue: bool = False):
        detail = {
            "error": "FEATURE_ACCESS_DENIED",
            "message": f"You do not have access to the '{feature}' feature.",
            "feature": feature,
            "reason": reason or "Feature not enabled for your account",
            "plan_issue": plan_issue,
            "action_required": "Contact your Tenant Admin to request access to this feature." if not plan_issue
                             else "This feature is not available in your current plan. Contact support to upgrade.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Feature-Blocked": feature}
        )


def require_feature_flag(feature_code: str, feature_name: str = None):
    """
    Dependency factory to require a specific feature flag (RBAC06).
    Checks both plan availability and user permission.
    Changes take effect immediately without requiring re-login.

    Usage:
        from app.dependencies import require_feature_flag

        @router.post("/resumes/upload")
        async def upload_resume(
            current_user: CurrentUser = Depends(require_feature_flag("resume_upload", "Resume Upload"))
        ):
            ...
    """
    async def feature_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        # Tenant admin has all features
        if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
            return current_user

        try:
            from app.services.feature_permissions import FeatureFlag, check_feature_access
            from app.database import AsyncSessionLocal

            # Validate feature code
            try:
                feature = FeatureFlag(feature_code)
            except ValueError:
                # Unknown feature, allow access (fail open for undefined features)
                return current_user

            # Get database sessions for feature check
            async with AsyncSessionLocal() as main_db:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as tenant_db:
                    has_access, reason = await check_feature_access(
                        tenant_db=tenant_db,
                        main_db=main_db,
                        user_id=current_user.id,
                        tenant_id=current_user.tenant_id,
                        feature=feature,
                    )

                    if not has_access:
                        plan_issue = "plan" in reason.lower() if reason else False
                        raise FeatureAccessDeniedException(
                            feature=feature_name or feature_code,
                            reason=reason,
                            plan_issue=plan_issue,
                        )

            return current_user

        except FeatureAccessDeniedException:
            raise
        except ImportError:
            # Feature permissions service not available, allow access
            print(f"[RBAC06] Feature permissions service not available, allowing access")
            return current_user
        except Exception as e:
            # On error, allow access (fail open)
            print(f"[RBAC06] Error checking feature access: {e}")
            return current_user

    return feature_checker


async def check_feature_access_for_user(
    current_user: CurrentUser,
    feature_code: str,
) -> tuple:
    """
    Check if user has access to a feature. Returns (has_access, reason).
    Use this for conditional logic without blocking.

    Usage:
        has_access, reason = await check_feature_access_for_user(current_user, "ai_interview")
        if not has_access:
            return {"message": reason, "available": False}
    """
    # Tenant admin has all features
    if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
        return (True, "Admin access")

    try:
        from app.services.feature_permissions import FeatureFlag, check_feature_access
        from app.database import AsyncSessionLocal

        try:
            feature = FeatureFlag(feature_code)
        except ValueError:
            return (True, "Unknown feature")

        async with AsyncSessionLocal() as main_db:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                database_name=current_user.database_name,
                schema_name=current_user.schema_name,
                database_host=current_user.database_host,
                database_port=current_user.database_port,
                isolation_type=current_user.isolation_type or "DATABASE",
            ) as tenant_db:
                return await check_feature_access(
                    tenant_db=tenant_db,
                    main_db=main_db,
                    user_id=current_user.id,
                    tenant_id=current_user.tenant_id,
                    feature=feature,
                )

    except Exception as e:
        print(f"[RBAC06] Error in feature access check: {e}")
        return (True, "Check failed, access granted")


def get_user_enabled_features(current_user: CurrentUser) -> list:
    """
    Get list of enabled feature codes for a user.
    Use for UI to show/hide features dynamically.

    Note: This is a synchronous helper that reads from current_user.
    For fresh data, use the async service methods.
    """
    if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
        # Admin has all features
        from app.services.feature_permissions import FeatureFlag
        return [f.value for f in FeatureFlag]

    enabled = []
    # Check permission attributes
    permission_to_feature = {
        "can_upload_resumes": "resume_upload",
        "can_access_internal_db": "resume_database_access",
        "can_run_scoring": "resume_scoring",
        "can_create_assessments": "assessment",
        "can_run_ai_interviews": "ai_interview",
        "can_api_access": "api_access",
        "can_view_analytics": "reporting",
        "can_create_jd": "jd_create",
        "can_manage_jd": "jd_manage",
        "can_run_ai_match": "ai_talent_match",
        "can_bulk_operations": "bulk_operations",
        "can_export": "export_data",
    }

    for perm, feature in permission_to_feature.items():
        if getattr(current_user, perm, False):
            enabled.append(feature)

    return enabled


class FeatureFlagInfo:
    """Helper class for feature flag information in responses"""
    def __init__(self, current_user: CurrentUser):
        self.enabled_features = get_user_enabled_features(current_user)
        self.is_admin = current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]

    def has_feature(self, feature_code: str) -> bool:
        return self.is_admin or feature_code in self.enabled_features

    def to_dict(self) -> dict:
        return {
            "enabled_features": self.enabled_features,
            "is_admin": self.is_admin,
            "feature_count": len(self.enabled_features),
        }


# ==========================================
# RBAC07: DEPENDENCY ENFORCEMENT HELPERS
# ==========================================

class DependencyRevocationBlockedException(HTTPException):
    """Exception when trying to revoke a permission that is a dependency of an enabled permission (RBAC07)"""
    def __init__(self, feature: str, blocking_parents: list):
        parent_names = ", ".join(p.get("name", p.get("code", "Unknown")) for p in blocking_parents)
        detail = {
            "error": "DEPENDENCY_REVOCATION_BLOCKED",
            "message": f"Cannot disable '{feature}' because it is required by: {parent_names}",
            "feature": feature,
            "blocked_by": blocking_parents,
            "action_required": "Disable the parent permissions first before disabling this dependency.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Dependency-Blocked": "true"}
        )


class DependencyPlanBlockedException(HTTPException):
    """Exception when enabling a feature whose dependencies are not in plan (RBAC07)"""
    def __init__(self, feature: str, missing_deps: list, plan_name: str):
        dep_names = ", ".join(d if isinstance(d, str) else d.get("name", d.get("code", "Unknown")) for d in missing_deps)
        detail = {
            "error": "DEPENDENCY_PLAN_BLOCKED",
            "message": f"Cannot enable '{feature}' - required dependencies not available in {plan_name} plan: {dep_names}",
            "feature": feature,
            "missing_dependencies": missing_deps,
            "plan_name": plan_name,
            "action_required": "Upgrade to a plan that includes all required features.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Dependency-Plan-Blocked": "true"}
        )


def get_feature_dependencies(feature_code: str) -> dict:
    """
    Get dependency information for a feature (RBAC07).
    Returns dict with dependencies and dependent parents.
    """
    try:
        from app.services.feature_permissions import (
            FeatureFlag,
            get_dependency_info,
        )
        feature = FeatureFlag(feature_code)
        return get_dependency_info(feature)
    except ValueError:
        return {
            "feature": feature_code,
            "requires": [],
            "required_by": [],
            "has_dependencies": False,
            "is_dependency": False,
        }
    except Exception as e:
        print(f"[RBAC07] Error getting feature dependencies: {e}")
        return {
            "feature": feature_code,
            "requires": [],
            "required_by": [],
            "has_dependencies": False,
            "is_dependency": False,
        }


async def validate_feature_dependencies(
    feature_code: str,
    enabled: bool,
    current_user: CurrentUser,
) -> tuple:
    """
    Validate if a feature can be enabled/disabled based on dependencies (RBAC07).
    Returns (is_valid, message, auto_enable_deps).

    For enabling: checks if all dependencies are in plan, returns deps to auto-enable.
    For disabling: checks if any parent permissions are enabled and would block.
    """
    try:
        from app.services.feature_permissions import (
            FeatureFlag,
            FeaturePermissionService,
            get_all_dependencies,
            get_dependent_parents,
            FEATURE_METADATA,
        )
        from app.database import AsyncSessionLocal

        feature = FeatureFlag(feature_code)

        async with AsyncSessionLocal() as main_db:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                database_name=current_user.database_name,
                schema_name=current_user.schema_name,
                database_host=current_user.database_host,
                database_port=current_user.database_port,
                isolation_type=current_user.isolation_type or "DATABASE",
            ) as tenant_db:
                service = FeaturePermissionService(tenant_db, main_db)
                plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
                plan_features = service.get_plan_features(plan_id)

                if enabled:
                    # Check dependencies for enabling
                    dependencies = get_all_dependencies(feature)
                    missing_in_plan = [d for d in dependencies if d not in plan_features]
                    if missing_in_plan:
                        return (
                            False,
                            f"Dependencies not in plan: {', '.join(d.value for d in missing_in_plan)}",
                            [],
                        )
                    return (True, "OK", [d.value for d in dependencies])
                else:
                    # Check blocking parents for disabling
                    user_flags = await service.get_user_feature_flags(current_user.id)
                    parents = get_dependent_parents(feature)
                    blocking = [p for p in parents if user_flags.get(p.value, False)]
                    if blocking:
                        blocking_info = [
                            {"code": p.value, "name": FEATURE_METADATA.get(p, {}).get("name", p.value)}
                            for p in blocking
                        ]
                        return (
                            False,
                            f"Blocked by: {', '.join(b['name'] for b in blocking_info)}",
                            blocking_info,
                        )
                    return (True, "OK", [])

    except ValueError:
        return (True, "Unknown feature", [])
    except Exception as e:
        print(f"[RBAC07] Error validating dependencies: {e}")
        return (True, "Validation skipped", [])
"""
FastAPI Dependencies
Multi-tenant database support with PS04 Status Enforcement
"""
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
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
    Uses raw SQL with explicit public schema to avoid ORM schema issues.
    """
    try:
        from sqlalchemy import text
        import json
        import uuid as uuid_module

        # Determine the appropriate audit action
        if tenant_status == TenantStatus.SUSPENDED.value or tenant_status == "SUSPENDED":
            audit_action = "access_blocked_suspended"
        elif tenant_status == TenantStatus.EXPIRED.value or tenant_status == "EXPIRED":
            audit_action = "access_blocked_expired"
        else:
            audit_action = "access_blocked_inactive"

        details = {
            "tenant_status": tenant_status,
            "action_attempted": action_attempted or request_path,
            "request_path": request_path,
            "blocked_at": datetime.utcnow().isoformat(),
            "reason": f"Access denied due to tenant status: {tenant_status}",
        }

        # Use raw SQL with explicit public schema to avoid ORM issues
        # Include category column which is NOT NULL in the database
        await db.execute(
            text("""
                INSERT INTO public.audit_logs
                (id, tenant_id, user_id, action, category, entity_type, entity_id, details, ip_address, user_agent, created_at)
                VALUES (:id, :tenant_id, :user_id, :action, :category, :entity_type, :entity_id, CAST(:details AS jsonb), :ip_address, :user_agent, :created_at)
            """),
            {
                "id": uuid_module.uuid4(),
                "tenant_id": tenant_id,
                "user_id": user_id,
                "action": audit_action,
                "category": "security",
                "entity_type": "tenant",
                "entity_id": tenant_id,
                "details": json.dumps(details),
                "ip_address": ip_address,
                "user_agent": user_agent,
                "created_at": datetime.utcnow(),
            }
        )
        await db.commit()
        print(f"[PS04] Blocked access logged: tenant={tenant_id}, user={user_id}, status={tenant_status}")
    except Exception as e:
        print(f"[PS04] Failed to log blocked access audit: {e}")
        # Rollback to prevent PendingRollbackError in subsequent operations
        try:
            await db.rollback()
        except Exception:
            pass
        # Don't raise - logging failure shouldn't block the status check


def check_tenant_status_and_raise(
    tenant,
    user_id: UUID = None,
    db: AsyncSession = None,
    request_path: str = None,
    tenant_status: str = None,
):
    """
    Check tenant status and raise appropriate exception if not active (PS04).
    This is the core enforcement function called on every authenticated request.
    """
    # Use pre-extracted tenant_status to avoid lazy-loading issues
    if tenant_status is None:
        try:
            tenant_status = tenant.status if hasattr(tenant.status, 'value') else tenant.status
        except Exception:
            # If we can't access tenant.status (lazy-loading issue), treat as inactive
            raise TenantInactiveException(tenant_status="UNKNOWN")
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
    request: Request,
    payload: dict = Depends(get_token_payload),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """
    Get current authenticated user.
    Supports both tenant admin login and regular user login.
    ALWAYS reads database config from tenants table (not JWT token).
    Uses request.state caching to avoid duplicate DB calls per request.
    """
    # Check for cached user in request.state (avoid duplicate DB calls)
    if hasattr(request.state, '_current_user'):
        return request.state._current_user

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
        # Raise appropriate exception based on status (pass pre-extracted status to avoid lazy-loading)
        check_tenant_status_and_raise(tenant, tenant_status=tenant_status)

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

    # SECURITY CHECK: Validate tenant isolation (database_name + schema_name must be unique)
    # For SCHEMA isolation: multiple tenants can share database_name if schema_name is unique
    # For DATABASE isolation: database_name must be unique
    if db_name:
        if schema_name:
            # SCHEMA isolation - check that (database_name, schema_name) is unique
            shared_check = await db.execute(
                text("""
                    SELECT COUNT(*) FROM tenants
                    WHERE database_name = :db_name
                      AND schema_name = :schema_name
                      AND id != :tenant_id
                      AND status != 'DELETED'
                """),
                {"db_name": db_name, "schema_name": schema_name, "tenant_id": UUID(tenant_id)}
            )
        else:
            # DATABASE isolation - check that database_name is unique
            shared_check = await db.execute(
                text("""
                    SELECT COUNT(*) FROM tenants
                    WHERE database_name = :db_name
                      AND id != :tenant_id
                      AND status != 'DELETED'
                """),
                {"db_name": db_name, "tenant_id": UUID(tenant_id)}
            )
        shared_count = shared_check.scalar() or 0
        if shared_count > 0:
            isolation_key = f"{db_name}.{schema_name}" if schema_name else db_name
            print(f"[SECURITY WARNING] Tenant {tenant_id} shares isolation key '{isolation_key}' with {shared_count} other tenant(s)! This is a data isolation issue.")
            # Raise error to prevent data leakage
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "TENANT_ISOLATION_VIOLATION",
                    "message": "Database configuration error detected. Please contact support.",
                    "tenant_id": str(tenant_id),
                }
            )

    print(f"[AUTH] Tenant {tenant_id}: db_name={db_name}, schema_name={schema_name}, isolation_type={isolation_type}")

    # If user_id == tenant_id, this is a tenant admin login
    if user_id == tenant_id:
        current_user = CurrentUser(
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
        request.state._current_user = current_user
        return current_user

    # Regular user login - get user from tenant's database
    if db_name:
        # Use proper isolation method based on isolation_type
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=db_name,
            schema_name=schema_name,
            database_host=db_host,
            database_port=db_port,
            isolation_type=isolation_type or "DATABASE"  # Fixed: was "SCHEMA" causing data leakage
        ) as tenant_db:
            try:
                print(f"[AUTH] Looking up user {user_id} in {db_name}.{schema_name or 'public'}")
                result = await tenant_db.execute(
                    select(TenantUser).where(TenantUser.id == UUID(user_id), TenantUser.is_active == True)
                )
                tenant_user = result.scalar_one_or_none()
                if tenant_user:
                    print(f"[AUTH] Found user: {tenant_user.email}")
                else:
                    # Try to find user without is_active check to diagnose
                    check_result = await tenant_db.execute(
                        text("SELECT id, email, is_active FROM users WHERE id = :user_id"),
                        {"user_id": user_id}
                    )
                    check_row = check_result.fetchone()
                    if check_row:
                        print(f"[AUTH] User exists but is_active={check_row[2]}: {check_row[1]}")
                    else:
                        print(f"[AUTH] User {user_id} NOT found in users table")
            except Exception as e:
                print(f"[AUTH] Error looking up user: {e}")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"User lookup failed: {str(e)}",
                )

        if not tenant_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive",
            )

        # Get permissions from JSON merged with defaults
        # Start with defaults, then override with user's explicit permissions
        default_perms = tenant_user.get_default_permissions()
        user_perms = tenant_user.permissions or {}
        perms = {**default_perms, **user_perms}  # User perms override defaults

        # Map tenant role to main role format (normalize to lowercase)
        role_str = tenant_user.role if isinstance(tenant_user.role, str) else tenant_user.role.value
        role_str = role_str.lower() if role_str else "recruiter"
        if role_str == "admin":
            role_str = "tenant_admin"
        elif role_str not in ["tenant_admin", "recruiter", "viewer"]:
            role_str = "recruiter"

        current_user = CurrentUser(
            id=tenant_user.id,
            tenant_id=UUID(tenant_id),  # Use tenant_id from token
            email=tenant_user.email,
            name=tenant_user.full_name,
            role=role_str,
            is_tenant_admin=(role_str == "tenant_admin"),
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
        request.state._current_user = current_user
        return current_user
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

        # Check if user is tenant admin based on role
        user_role = (user.role or "").lower()

        current_user = CurrentUser(
            id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            name=user.name,
            role=user.role,
            is_tenant_admin=(user_role in ["tenant_admin", "admin"]),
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
        request.state._current_user = current_user
        return current_user


async def get_tenant_db(
    current_user: CurrentUser = Depends(get_current_user),
) -> AsyncSession:
    """
    Get database session for current tenant.
    Uses tenant-specific database if available.
    For SCHEMA isolation, sets search_path to tenant's schema.

    SECURITY: This function MUST NOT fall back to main database for tenant data.
    Tenant-specific data (JDs, resumes, users, etc.) must only be accessed from
    the tenant's dedicated database to ensure proper data isolation.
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
        # SECURITY FIX: Do NOT fall back to main database for tenant data
        # This prevents cross-tenant data leakage for new tenants without database setup
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "TENANT_DATABASE_NOT_CONFIGURED",
                "message": "Your organization's database is not yet configured. Please contact support.",
                "tenant_id": str(current_user.tenant_id),
            }
        )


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

        # Recruiters have implicit assessment permissions
        role = (current_user.role or "").lower()
        if permission == "can_create_assessments" and role == "recruiter":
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


# ==========================================
# RBAC03: BILLING MANAGER ROLE CHECKS
# ==========================================

def is_billing_manager(current_user: CurrentUser) -> bool:
    """
    Check if current user is a Billing Manager (RBAC03).
    """
    role = (current_user.role or "").lower()
    return role == "billing_manager"


# ==========================================
# RBAC05: VIEWER ROLE (READ-ONLY) CHECKS
# ==========================================

def is_viewer(current_user: CurrentUser) -> bool:
    """
    Check if current user is a Viewer (RBAC05).
    Viewers have read-only access to reports/dashboards only.
    """
    role = (current_user.role or "").lower()
    return role == "viewer"


class ViewerActionBlockedException(HTTPException):
    """Exception for blocking operational actions by Viewer role (RBAC05)"""
    def __init__(self, action: str, action_type: str = "operational"):
        detail = {
            "error": "VIEWER_ACTION_BLOCKED",
            "message": f"Viewer role does not have permission to perform {action}.",
            "role": "viewer",
            "action_type": action_type,
            "action_attempted": action,
            "access_level": "read_only",
            "help_text": "Viewers have read-only access to reports and dashboards only. Contact your administrator for elevated access.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Viewer-Blocked": "true", "X-Action-Type": action_type}
        )


class ViewerDownloadBlockedException(HTTPException):
    """Exception for blocking data download/export by Viewer role (RBAC05)"""
    def __init__(self, export_type: str):
        detail = {
            "error": "VIEWER_EXPORT_BLOCKED",
            "message": f"Viewer role is not permitted to export data as {export_type}.",
            "role": "viewer",
            "export_type": export_type,
            "access_level": "read_only",
            "help_text": "Data export requires elevated permissions. Contact your administrator to request export access.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Viewer-Blocked": "true", "X-Export-Blocked": "true"}
        )


class ViewerPermissionExpansionBlockedException(HTTPException):
    """Exception for blocking permission expansion for Viewer role (RBAC05)"""
    def __init__(self):
        detail = {
            "error": "VIEWER_PERMISSION_EXPANSION_BLOCKED",
            "message": "Viewer role cannot be granted additional feature-level permissions.",
            "role": "viewer",
            "access_level": "read_only",
            "help_text": "To grant additional permissions, the user must be assigned a different role (e.g., Recruiter, Standard User).",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Viewer-Blocked": "true", "X-Permission-Expansion-Blocked": "true"}
        )


def block_viewer_operation(operation: str, operation_type: str = "operational"):
    """
    Dependency factory to block Viewer from performing any operational actions (RBAC05).
    Viewers are strictly read-only - no create, update, delete, or execute actions.

    Usage:
        @router.post("/resumes")
        async def upload_resume(
            current_user: CurrentUser = Depends(block_viewer_operation("resume_upload", "create"))
        ):
            ...
    """
    async def operation_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        if is_viewer(current_user):
            raise ViewerActionBlockedException(
                action=operation,
                action_type=operation_type
            )
        return current_user

    return operation_checker


def block_viewer_download(export_type: str = "data"):
    """
    Dependency factory to block Viewer from downloading/exporting data (RBAC05).
    Unless explicitly allowed by policy, viewers cannot export data.

    Usage:
        @router.get("/resumes/export")
        async def export_resumes(
            current_user: CurrentUser = Depends(block_viewer_download("Excel"))
        ):
            ...
    """
    async def download_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        if is_viewer(current_user):
            # Check if viewer has explicit export permission (policy override)
            permissions = getattr(current_user, 'permissions', {})
            if isinstance(permissions, dict) and permissions.get('can_export', False):
                return current_user  # Policy allows export
            raise ViewerDownloadBlockedException(export_type=export_type)
        return current_user

    return download_checker


def require_viewer_access(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency for viewer-accessible read-only endpoints (RBAC05).
    Allows viewers to access read-only reports and dashboards.
    """
    # All authenticated users can access viewer endpoints
    # (Viewer role has minimum read-only access)
    return current_user


# ==========================================
# RBAC04: STANDARD USER ROLE CHECKS
# ==========================================

def is_standard_user(current_user: CurrentUser) -> bool:
    """
    Check if current user is a Standard User (RBAC04).
    Standard Users have ZERO implicit permissions.
    """
    role = (current_user.role or "").lower()
    return role == "standard_user"


def check_explicit_permission(current_user: CurrentUser, permission: str) -> bool:
    """
    Check if Standard User has explicit permission granted (RBAC04).
    Standard Users ONLY get access if explicitly granted.
    Returns True if permission is granted, False otherwise.
    """
    # Non-standard users use normal permission checks
    if not is_standard_user(current_user):
        return True

    # Standard users need explicit permission
    permissions = getattr(current_user, 'permissions', {})
    if isinstance(permissions, dict):
        return permissions.get(permission, False)

    # Check direct attributes
    if hasattr(current_user, permission):
        return getattr(current_user, permission, False)

    return False


class StandardUserAccessDenied(HTTPException):
    """Exception for Standard User access denial with clear messaging (RBAC04)"""
    def __init__(self, feature: str, permission_required: str):
        detail = {
            "error": "ACCESS_DENIED",
            "message": f"You do not have permission to access {feature}.",
            "role": "standard_user",
            "permission_required": permission_required,
            "action_required": "Contact your Tenant Admin to request access to this feature.",
            "help_text": "Standard Users require explicit permission grants for all platform features.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Permission-Required": permission_required}
        )


def require_explicit_permission(permission: str, feature_name: str = None):
    """
    Dependency factory to require explicit permission for Standard Users (RBAC04).
    Standard Users have ZERO implicit permissions - everything must be explicitly granted.

    Usage:
        @router.post("/resumes")
        async def upload_resume(
            current_user: CurrentUser = Depends(require_explicit_permission("can_upload_resumes", "Resume Upload"))
        ):
            ...
    """
    async def permission_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        # Tenant admin has all permissions
        if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
            return current_user

        # For Standard Users, check explicit permission
        if is_standard_user(current_user):
            if not check_explicit_permission(current_user, permission):
                raise StandardUserAccessDenied(
                    feature=feature_name or permission.replace("can_", "").replace("_", " ").title(),
                    permission_required=permission
                )

        # For other roles, check the permission attribute
        if hasattr(current_user, permission):
            if not getattr(current_user, permission, False):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Permission denied: {permission} required",
                )

        return current_user

    return permission_checker


def require_billing_manager(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency to require billing manager role (RBAC03).
    """
    if not is_billing_manager(current_user) and not current_user.is_tenant_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Billing manager or tenant admin access required",
        )
    return current_user


# ==========================================
# ASSESSMENT ACCESS CONTROL
# ==========================================

class AssessmentAccessDeniedException(HTTPException):
    """Exception raised when non-recruiter/admin tries to access assessments"""
    def __init__(self, role: str):
        detail = {
            "error": "ASSESSMENT_ACCESS_DENIED",
            "message": "You do not have permission to access assessments.",
            "role": role,
            "allowed_roles": ["tenant_admin", "recruiter"],
            "action_required": "Contact your Tenant Admin to request Recruiter access for assessment management.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Assessment-Access-Denied": "true"}
        )


def require_assessment_access(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Dependency to require assessment access - only Recruiter and Tenant Admin.
    Blocks Viewer, Billing Manager, and Standard User roles from accessing assessments.
    """
    # Tenant admin always has access
    if current_user.is_tenant_admin:
        return current_user

    role = (current_user.role or "").lower()

    # Allow tenant_admin and recruiter roles
    if role in ["tenant_admin", "admin", "recruiter"]:
        return current_user

    # Block all other roles
    raise AssessmentAccessDeniedException(role=role)


def block_billing_manager_operation(operation: str):
    """
    Dependency factory to block Billing Manager from performing operational actions (RBAC03).
    Use this on endpoints that should be blocked for billing_manager role.

    Usage:
        @router.post("/resumes")
        async def upload_resume(
            current_user: CurrentUser = Depends(block_billing_manager_operation("resume_upload"))
        ):
            ...
    """
    async def operation_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        if is_billing_manager(current_user):
            # Check if user has explicit permission override
            permissions = getattr(current_user, 'permissions', {})
            if isinstance(permissions, dict):
                # Map operation to permission
                permission_map = {
                    "resume_upload": "can_upload_resumes",
                    "jd_create": "can_create_jd",
                    "assessment_create": "can_create_assessments",
                    "user_manage": "can_manage_users",
                    "settings_manage": "can_manage_settings",
                }
                perm_key = permission_map.get(operation)
                if perm_key and permissions.get(perm_key, False):
                    return current_user  # Explicit permission granted

            # Block the operation
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "OPERATION_BLOCKED",
                    "message": f"Billing Manager does not have access to {operation.replace('_', ' ')}.",
                    "role": "billing_manager",
                    "operation_attempted": operation,
                    "action_required": "Contact your Tenant Admin to request access to this feature.",
                }
            )
        return current_user

    return operation_checker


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


# ==========================================
# RBAC06: FEATURE FLAG ENFORCEMENT
# ==========================================

class FeatureAccessDeniedException(HTTPException):
    """Exception raised when user doesn't have feature access (RBAC06)"""
    def __init__(self, feature: str, reason: str = None, plan_issue: bool = False):
        detail = {
            "error": "FEATURE_ACCESS_DENIED",
            "message": f"You do not have access to the '{feature}' feature.",
            "feature": feature,
            "reason": reason or "Feature not enabled for your account",
            "plan_issue": plan_issue,
            "action_required": "Contact your Tenant Admin to request access to this feature." if not plan_issue
                             else "This feature is not available in your current plan. Contact support to upgrade.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Feature-Blocked": feature}
        )


def require_feature_flag(feature_code: str, feature_name: str = None):
    """
    Dependency factory to require a specific feature flag (RBAC06).
    Checks both plan availability and user permission.
    Changes take effect immediately without requiring re-login.

    Usage:
        from app.dependencies import require_feature_flag

        @router.post("/resumes/upload")
        async def upload_resume(
            current_user: CurrentUser = Depends(require_feature_flag("resume_upload", "Resume Upload"))
        ):
            ...
    """
    async def feature_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
        # Tenant admin has all features
        if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
            return current_user

        try:
            from app.services.feature_permissions import FeatureFlag, check_feature_access
            from app.database import AsyncSessionLocal

            # Validate feature code
            try:
                feature = FeatureFlag(feature_code)
            except ValueError:
                # Unknown feature, allow access (fail open for undefined features)
                return current_user

            # Get database sessions for feature check
            async with AsyncSessionLocal() as main_db:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as tenant_db:
                    has_access, reason = await check_feature_access(
                        tenant_db=tenant_db,
                        main_db=main_db,
                        user_id=current_user.id,
                        tenant_id=current_user.tenant_id,
                        feature=feature,
                    )

                    if not has_access:
                        plan_issue = "plan" in reason.lower() if reason else False
                        raise FeatureAccessDeniedException(
                            feature=feature_name or feature_code,
                            reason=reason,
                            plan_issue=plan_issue,
                        )

            return current_user

        except FeatureAccessDeniedException:
            raise
        except ImportError:
            # Feature permissions service not available, allow access
            print(f"[RBAC06] Feature permissions service not available, allowing access")
            return current_user
        except Exception as e:
            # On error, allow access (fail open)
            print(f"[RBAC06] Error checking feature access: {e}")
            return current_user

    return feature_checker


async def check_feature_access_for_user(
    current_user: CurrentUser,
    feature_code: str,
) -> tuple:
    """
    Check if user has access to a feature. Returns (has_access, reason).
    Use this for conditional logic without blocking.

    Usage:
        has_access, reason = await check_feature_access_for_user(current_user, "ai_interview")
        if not has_access:
            return {"message": reason, "available": False}
    """
    # Tenant admin has all features
    if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
        return (True, "Admin access")

    try:
        from app.services.feature_permissions import FeatureFlag, check_feature_access
        from app.database import AsyncSessionLocal

        try:
            feature = FeatureFlag(feature_code)
        except ValueError:
            return (True, "Unknown feature")

        async with AsyncSessionLocal() as main_db:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                database_name=current_user.database_name,
                schema_name=current_user.schema_name,
                database_host=current_user.database_host,
                database_port=current_user.database_port,
                isolation_type=current_user.isolation_type or "DATABASE",
            ) as tenant_db:
                return await check_feature_access(
                    tenant_db=tenant_db,
                    main_db=main_db,
                    user_id=current_user.id,
                    tenant_id=current_user.tenant_id,
                    feature=feature,
                )

    except Exception as e:
        print(f"[RBAC06] Error in feature access check: {e}")
        return (True, "Check failed, access granted")


def get_user_enabled_features(current_user: CurrentUser) -> list:
    """
    Get list of enabled feature codes for a user.
    Use for UI to show/hide features dynamically.

    Note: This is a synchronous helper that reads from current_user.
    For fresh data, use the async service methods.
    """
    if current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]:
        # Admin has all features
        from app.services.feature_permissions import FeatureFlag
        return [f.value for f in FeatureFlag]

    enabled = []
    # Check permission attributes
    permission_to_feature = {
        "can_upload_resumes": "resume_upload",
        "can_access_internal_db": "resume_database_access",
        "can_run_scoring": "resume_scoring",
        "can_create_assessments": "assessment",
        "can_run_ai_interviews": "ai_interview",
        "can_api_access": "api_access",
        "can_view_analytics": "reporting",
        "can_create_jd": "jd_create",
        "can_manage_jd": "jd_manage",
        "can_run_ai_match": "ai_talent_match",
        "can_bulk_operations": "bulk_operations",
        "can_export": "export_data",
    }

    for perm, feature in permission_to_feature.items():
        if getattr(current_user, perm, False):
            enabled.append(feature)

    return enabled


class FeatureFlagInfo:
    """Helper class for feature flag information in responses"""
    def __init__(self, current_user: CurrentUser):
        self.enabled_features = get_user_enabled_features(current_user)
        self.is_admin = current_user.is_tenant_admin or (current_user.role or "").lower() in ["admin", "tenant_admin"]

    def has_feature(self, feature_code: str) -> bool:
        return self.is_admin or feature_code in self.enabled_features

    def to_dict(self) -> dict:
        return {
            "enabled_features": self.enabled_features,
            "is_admin": self.is_admin,
            "feature_count": len(self.enabled_features),
        }


# ==========================================
# RBAC07: DEPENDENCY ENFORCEMENT HELPERS
# ==========================================

class DependencyRevocationBlockedException(HTTPException):
    """Exception when trying to revoke a permission that is a dependency of an enabled permission (RBAC07)"""
    def __init__(self, feature: str, blocking_parents: list):
        parent_names = ", ".join(p.get("name", p.get("code", "Unknown")) for p in blocking_parents)
        detail = {
            "error": "DEPENDENCY_REVOCATION_BLOCKED",
            "message": f"Cannot disable '{feature}' because it is required by: {parent_names}",
            "feature": feature,
            "blocked_by": blocking_parents,
            "action_required": "Disable the parent permissions first before disabling this dependency.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Dependency-Blocked": "true"}
        )


class DependencyPlanBlockedException(HTTPException):
    """Exception when enabling a feature whose dependencies are not in plan (RBAC07)"""
    def __init__(self, feature: str, missing_deps: list, plan_name: str):
        dep_names = ", ".join(d if isinstance(d, str) else d.get("name", d.get("code", "Unknown")) for d in missing_deps)
        detail = {
            "error": "DEPENDENCY_PLAN_BLOCKED",
            "message": f"Cannot enable '{feature}' - required dependencies not available in {plan_name} plan: {dep_names}",
            "feature": feature,
            "missing_dependencies": missing_deps,
            "plan_name": plan_name,
            "action_required": "Upgrade to a plan that includes all required features.",
        }
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
            headers={"X-Dependency-Plan-Blocked": "true"}
        )


def get_feature_dependencies(feature_code: str) -> dict:
    """
    Get dependency information for a feature (RBAC07).
    Returns dict with dependencies and dependent parents.
    """
    try:
        from app.services.feature_permissions import (
            FeatureFlag,
            get_dependency_info,
        )
        feature = FeatureFlag(feature_code)
        return get_dependency_info(feature)
    except ValueError:
        return {
            "feature": feature_code,
            "requires": [],
            "required_by": [],
            "has_dependencies": False,
            "is_dependency": False,
        }
    except Exception as e:
        print(f"[RBAC07] Error getting feature dependencies: {e}")
        return {
            "feature": feature_code,
            "requires": [],
            "required_by": [],
            "has_dependencies": False,
            "is_dependency": False,
        }


async def validate_feature_dependencies(
    feature_code: str,
    enabled: bool,
    current_user: CurrentUser,
) -> tuple:
    """
    Validate if a feature can be enabled/disabled based on dependencies (RBAC07).
    Returns (is_valid, message, auto_enable_deps).

    For enabling: checks if all dependencies are in plan, returns deps to auto-enable.
    For disabling: checks if any parent permissions are enabled and would block.
    """
    try:
        from app.services.feature_permissions import (
            FeatureFlag,
            FeaturePermissionService,
            get_all_dependencies,
            get_dependent_parents,
            FEATURE_METADATA,
        )
        from app.database import AsyncSessionLocal

        feature = FeatureFlag(feature_code)

        async with AsyncSessionLocal() as main_db:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                database_name=current_user.database_name,
                schema_name=current_user.schema_name,
                database_host=current_user.database_host,
                database_port=current_user.database_port,
                isolation_type=current_user.isolation_type or "DATABASE",
            ) as tenant_db:
                service = FeaturePermissionService(tenant_db, main_db)
                plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
                plan_features = service.get_plan_features(plan_id)

                if enabled:
                    # Check dependencies for enabling
                    dependencies = get_all_dependencies(feature)
                    missing_in_plan = [d for d in dependencies if d not in plan_features]
                    if missing_in_plan:
                        return (
                            False,
                            f"Dependencies not in plan: {', '.join(d.value for d in missing_in_plan)}",
                            [],
                        )
                    return (True, "OK", [d.value for d in dependencies])
                else:
                    # Check blocking parents for disabling
                    user_flags = await service.get_user_feature_flags(current_user.id)
                    parents = get_dependent_parents(feature)
                    blocking = [p for p in parents if user_flags.get(p.value, False)]
                    if blocking:
                        blocking_info = [
                            {"code": p.value, "name": FEATURE_METADATA.get(p, {}).get("name", p.value)}
                            for p in blocking
                        ]
                        return (
                            False,
                            f"Blocked by: {', '.join(b['name'] for b in blocking_info)}",
                            blocking_info,
                        )
                    return (True, "OK", [])

    except ValueError:
        return (True, "Unknown feature", [])
    except Exception as e:
        print(f"[RBAC07] Error validating dependencies: {e}")
        return (True, "Validation skipped", [])
