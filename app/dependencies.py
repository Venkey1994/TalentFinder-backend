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
from app.utils.tz import tz_now

from app.database import get_db
from app.config import settings
from app.models.user import User, UserRole
from app.models.tenant_user import TenantUser
from app.tenant_db import TenantDatabaseManager
from app.models.tenant import TenantStatus

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login/form")


def normalize_ip(ip: str) -> str:
    """
    Normalize an IP address by stripping IPv6-mapped IPv4 prefix.
    e.g. '::ffff:192.168.1.1' -> '192.168.1.1'
         '::ffff:127.0.0.1'   -> '127.0.0.1'
    """
    if ip and ip.startswith("::ffff:"):
        return ip[7:]  # Strip '::ffff:' prefix (7 chars)
    return ip


def get_client_ip(request: Request) -> str:
    """
    Get the real client IP address, considering proxy headers.
    Use this consistently across all audit/activity logging.
    Normalizes IPv6-mapped IPv4 addresses to plain IPv4.
    """
    ip = None

    # Check for X-Forwarded-For header (common when behind proxy/load balancer)
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        # X-Forwarded-For can contain multiple IPs, first one is the client
        ip = forwarded_for.split(",")[0].strip()
    elif request.headers.get("x-real-ip"):
        # Check for X-Real-IP header
        ip = request.headers.get("x-real-ip").strip()
    elif request.client:
        # Fall back to direct client IP
        ip = request.client.host

    if not ip:
        return "unknown"

    return normalize_ip(ip)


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
    # Legacy Permissions (backward compatibility)
    can_create_jd: bool = True
    can_manage_jd: bool = True
    can_upload_resumes: bool = True
    can_view_resumes: bool = True
    can_access_internal_db: bool = True
    can_create_assessments: bool = True
    can_view_analytics: bool = True
    can_manage_settings: bool = True
    can_manage_users: bool = True
    can_manage_roles: bool = False
    # Billing permissions
    can_view_billing: bool = False
    can_view_invoices: bool = False
    can_view_usage: bool = False
    # Granular permissions - Job Descriptions
    can_view_jd: bool = False
    can_update_jd: bool = False
    can_delete_jd: bool = False
    can_archive_jd: bool = False
    can_disable_jd: bool = False
    # Granular permissions - Resumes
    can_view_resumes_granular: bool = False
    can_create_resumes: bool = False
    can_update_resumes: bool = False
    can_delete_resumes: bool = False
    # Granular permissions - Internal Database
    can_view_internal_db: bool = False
    can_create_internal_db: bool = False
    can_update_internal_db: bool = False
    can_delete_internal_db: bool = False
    # Granular permissions - Assessments
    can_view_assessments: bool = False
    can_update_assessments: bool = False
    can_delete_assessments: bool = False
    can_view_hr_question_bank: bool = False
    can_create_hr_question_bank: bool = False
    can_update_hr_question_bank: bool = False
    can_delete_hr_question_bank: bool = False
    # Granular permissions - Analytics
    can_view_analytics_granular: bool = False
    can_export_analytics: bool = False
    # Granular permissions - Settings
    can_view_settings: bool = False
    can_update_settings: bool = False
    can_delete_settings: bool = False
    # Granular permissions - Users
    can_view_users: bool = False
    can_create_users: bool = False
    can_update_users: bool = False
    can_delete_users: bool = False
    # Granular permissions - Roles
    can_view_roles: bool = False
    can_create_roles: bool = False
    can_update_roles: bool = False
    can_delete_roles: bool = False
    # Granular permissions - Billing
    can_view_billing_granular: bool = False
    can_manage_billing: bool = False
    can_update_billing: bool = False
    # Granular permissions - Invoices
    can_view_invoices_granular: bool = False
    can_create_invoices: bool = False
    can_update_invoices: bool = False
    can_delete_invoices: bool = False
    # Granular permissions - Usage
    can_view_usage_granular: bool = False
    can_manage_usage: bool = False
    # Feature flags permissions - GRANULAR (VIEW + RUN)
    can_view_scoring: bool = False  # NEW: View resume scoring page/results
    can_run_scoring: bool = False   # Run scoring operations
    can_view_ai_interviews: bool = False
    can_create_ai_interviews: bool = False
    can_update_ai_interviews: bool = False
    can_share_ai_interviews: bool = False
    can_invite_ai_interviews: bool = False
    can_publish_ai_interviews: bool = False
    can_archive_ai_interviews: bool = False
    can_delete_ai_interviews: bool = False
    can_run_ai_interviews: bool = False
    can_view_ai_match: bool = False  # NEW: View AI talent match page/results
    can_run_ai_match: bool = False   # Run AI match operations
    can_bulk_operations: bool = False
    can_export: bool = False
    can_api_access: bool = False
    # Granular View Permissions — Billing & Settings sidebar visibility
    can_view_current_plan: bool = False
    can_view_payment_methods: bool = False
    can_view_billing_history: bool = False
    can_view_refund_history: bool = False
    can_view_dispute_history: bool = False
    can_view_permissions_roles: bool = False
    can_view_api_management: bool = False
    can_view_branding: bool = False
    can_view_security_settings: bool = False
    # Granular Action Permissions — Billing
    can_upgrade_plan: bool = False
    can_export_usage: bool = False
    can_add_payment_method: bool = False
    can_edit_payment_method: bool = False
    can_delete_payment_method: bool = False
    # Granular View Permissions — Settings sidebar
    can_view_general_settings: bool = False
    # Granular Action Permissions — Settings
    can_manage_permissions_roles: bool = False
    can_manage_api_management: bool = False
    can_manage_branding: bool = False
    can_manage_security_settings: bool = False
    # Granular permissions - Teams
    can_view_teams: bool = False
    can_create_teams: bool = False
    can_update_teams: bool = False
    can_delete_teams: bool = False
    # Granular permissions - Team Usage
    can_view_team_usage: bool = False
    # User display ID (human-readable, e.g. US-01)
    user_display_id: Optional[str] = None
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


class TenantPendingPaymentException(HTTPException):
    """Exception raised when tenant has pending payment (allows redirect to payment page)"""
    def __init__(self, tenant_id: str = None, plan_id: int = None, plan_name: str = None):
        # Special error format that tells frontend to redirect to payment completion
        detail = {
            "error_code": "PAYMENT_PENDING",
            "message": "Please complete your payment to activate your account.",
            "status": "PENDING_PAYMENT",
            "action_required": "complete_payment",
            "redirect_to": "/complete-payment",
            "tenant_id": tenant_id,
            "plan_id": plan_id,
            "plan_name": plan_name,
            "support_email": settings.SUPPORT_EMAIL if hasattr(settings, 'SUPPORT_EMAIL') else "support@talentflow.com"
        }
        super().__init__(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,  # 402 Payment Required
            detail=detail,
            headers={"X-Tenant-Status": "PENDING_PAYMENT", "X-Payment-Required": "true"}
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
            "blocked_at": tz_now().isoformat(),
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
                "id": str(uuid_module.uuid4()),
                "tenant_id": str(tenant_id) if tenant_id else None,
                "user_id": str(user_id) if user_id else None,
                "action": audit_action,
                "category": "security",
                "entity_type": "tenant",
                "entity_id": str(tenant_id) if tenant_id else None,
                "details": json.dumps(details),
                "ip_address": ip_address,
                "user_agent": user_agent,
                "created_at": tz_now(),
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
            # Map enum values to friendly messages
            reason_map = {
                "POLICY_VIOLATION": "Account suspended due to policy violation.",
                "NON_PAYMENT": "Account suspended due to payment issues. Please update your payment method.",
                "SECURITY_CONCERN": "Account suspended for security review.",
                "ABUSE": "Account suspended due to terms of service violation.",
                "REQUESTED_BY_TENANT": "Account suspended at your organization's request.",
                "OTHER": "Account suspended. Please contact support for details.",
            }
            reason_val = suspension_reason.value if hasattr(suspension_reason, 'value') else str(suspension_reason)
            # If reason is an enum value, map it; otherwise use the reason directly (already friendly)
            reason_text = reason_map.get(reason_val) or reason_val
        else:
            # No suspension_reason set - use notes or default message
            reason_text = suspension_notes or "Please contact support."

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


@dataclass
class WebSocketUser:
    """Minimal user info for WebSocket connections."""
    id: UUID
    tenant_id: UUID
    name: str
    email: str
    role: str


async def get_current_user_ws(token: str) -> Optional[WebSocketUser]:
    """
    Authenticate a WebSocket connection using a JWT token.
    Returns minimal user info needed for WebSocket operations.
    Returns None if authentication fails (instead of raising exception).
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        user_id = payload.get("sub")
        tenant_id = payload.get("tenant_id")

        if not user_id or not tenant_id:
            return None

        return WebSocketUser(
            id=UUID(user_id),
            tenant_id=UUID(tenant_id),
            name=payload.get("name", "User"),
            email=payload.get("email", ""),
            role=payload.get("role", "user"),
        )
    except JWTError as e:
        print(f"[WebSocket Auth] JWT error: {e}")
        return None
    except Exception as e:
        print(f"[WebSocket Auth] Error: {e}")
        return None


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

    # For SUSPENDED tenants, use the suspension_reason from local DB
    # The control plane should sync this when suspending a tenant

    if tenant_status != TenantStatus.ACTIVE.value and tenant_status != "ACTIVE":
        # IMPORTANT: Allow access to subscription-related endpoints for expired/inactive users
        # so they can renew their subscription
        allowed_paths_for_inactive = [
            "/subscription/",      # All subscription endpoints (select-plan, queued-upgrades, etc.)
            "/addons/",            # Plan settings, free trial info
            "/settings/company-settings",  # Get expired plan details for renewal
            "/usage/quota-status", # Show plan details and expiration date for expired users
            "/auth/me",            # User info needed for renewal
            "/auth/logout",        # Allow logout
        ]
        request_path = request.url.path
        is_allowed_path = any(allowed_path in request_path for allowed_path in allowed_paths_for_inactive)

        if is_allowed_path:
            print(f"[AUTH] Tenant status is {tenant_status}, but allowing access to {request_path} for renewal")
            # Skip tenant status check - allow access for subscription management
            pass  # Continue to return CurrentUser without blocking
        else:
            # Check if this is a pending payment situation
            # For PENDING status, check if user selected a paid plan but payment is incomplete
            print(f"[AUTH] Tenant status is {tenant_status}, checking for pending payment...")
            if tenant_status in ["PENDING", "PENDING_ACTIVATION", "PROVISIONING"]:
                try:
                    # Check company_settings for pending payment using direct asyncpg connection
                    # (avoids triggering auto-migrations which can cause timeouts)
                    if tenant.database_name:
                        print(f"[AUTH] Checking company_settings in {tenant.database_name}.{tenant.schema_name}")
                        import asyncpg

                        db_host = tenant.database_host or settings.DATABASE_HOST
                        db_port = tenant.database_port or settings.DATABASE_PORT

                        try:
                            conn = await asyncpg.connect(
                                host=db_host,
                                port=db_port,
                                user=settings.DATABASE_USER,
                                password=settings.DATABASE_PASSWORD,
                                database=tenant.database_name,
                                timeout=5,  # Short timeout
                            )
                            try:
                                # Set search_path for schema isolation
                                if tenant.schema_name:
                                    await conn.execute(f'SET search_path TO "{tenant.schema_name}", public')

                                # Check if company_settings table exists and query it
                                payment_row = await conn.fetchrow("""
                                    SELECT selected_plan_id, selected_plan_name, payment_status
                                    FROM company_settings LIMIT 1
                                """)
                                print(f"[AUTH] company_settings row: {payment_row}")

                                if payment_row:
                                    selected_plan_id = payment_row['selected_plan_id']
                                    selected_plan_name = payment_row['selected_plan_name']
                                    payment_status = payment_row['payment_status']
                                    print(f"[AUTH] Payment check: plan_id={selected_plan_id}, plan_name={selected_plan_name}, payment_status={payment_status}")

                                    if payment_status == 'pending' and selected_plan_id:
                                        # User has a pending payment - allow them to complete it
                                        print(f"[AUTH] Tenant {tenant.id} has pending payment for plan {selected_plan_id}")
                                        raise TenantPendingPaymentException(
                                            tenant_id=str(tenant.id),
                                            plan_id=selected_plan_id,
                                            plan_name=selected_plan_name,
                                        )
                                else:
                                    print(f"[AUTH] No company_settings row found")
                                    # Fallback: Check tenant's plan_id from tenants table
                                    # If plan_id > 1 and status is PENDING, assume pending payment
                                    tenant_plan_id = tenant.plan_id if hasattr(tenant, 'plan_id') else None
                                    print(f"[AUTH] Fallback check - tenant.plan_id: {tenant_plan_id}")
                                    if tenant_plan_id and tenant_plan_id > 1:
                                        # Paid plan selected but status is PENDING = pending payment
                                        print(f"[AUTH] Tenant {tenant.id} has paid plan {tenant_plan_id} but status PENDING - treating as pending payment")
                                        raise TenantPendingPaymentException(
                                            tenant_id=str(tenant.id),
                                            plan_id=tenant_plan_id,
                                            plan_name=None,  # Unknown
                                        )
                            finally:
                                await conn.close()
                        except TenantPendingPaymentException:
                            raise  # Re-raise pending payment exception
                        except asyncpg.exceptions.UndefinedTableError:
                            print(f"[AUTH] company_settings table doesn't exist yet")
                        except asyncpg.exceptions.UndefinedColumnError as col_err:
                            print(f"[AUTH] company_settings missing column: {col_err}")
                        except Exception as conn_err:
                            print(f"[AUTH] Database connection error: {conn_err}")
                    else:
                        print(f"[AUTH] Tenant has no database_name configured")
                except TenantPendingPaymentException:
                    raise  # Re-raise the pending payment exception
                except Exception as e:
                    print(f"[AUTH] Error checking pending payment: {e}")
                    import traceback
                    traceback.print_exc()
                    # Continue with normal status check if payment check fails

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
    # Use SCHEMA isolation only when a real tenant schema exists (not "public").
    # schema_name="public" means the tenant uses DATABASE isolation with tables in the
    # default public schema — it should NOT trigger SCHEMA mode, which would keep the
    # connection on the shared/main database instead of the tenant's dedicated database.
    _is_real_schema = schema_name and schema_name.lower() != "public"
    isolation_type = "SCHEMA" if _is_real_schema else (tenant.isolation_type or "DATABASE")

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

    # print(f"[AUTH] Tenant {tenant_id}: db_name={db_name}, schema_name={schema_name}, isolation_type={isolation_type}")

    # If user_id == tenant_id, this is a tenant admin login
    if user_id == tenant_id:
        current_user = CurrentUser(
            id=tenant.id,
            tenant_id=tenant.id,
            email=tenant.admin_email,
            name=tenant.admin_name,
            role="tenant_admin",
            is_tenant_admin=True,
            # Legacy permissions - tenant admin has all
            can_create_jd=True,
            can_manage_jd=True,
            can_upload_resumes=True,
            can_view_resumes=True,
            can_access_internal_db=True,
            can_create_assessments=True,
            can_view_analytics=True,
            can_manage_settings=True,
            can_manage_users=True,
            can_manage_roles=True,
            # Billing permissions
            can_view_billing=True,
            can_view_invoices=True,
            can_view_usage=True,
            # Granular permissions - Job Descriptions
            can_view_jd=True,
            can_update_jd=True,
            can_delete_jd=True,
            can_archive_jd=True,
            can_disable_jd=True,
            # Granular permissions - Resumes
            can_view_resumes_granular=True,
            can_create_resumes=True,
            can_update_resumes=True,
            can_delete_resumes=True,
            # Granular permissions - Internal Database
            can_view_internal_db=True,
            can_create_internal_db=True,
            can_update_internal_db=True,
            can_delete_internal_db=True,
            # Granular permissions - Assessments
            can_view_assessments=True,
            can_update_assessments=True,
            can_delete_assessments=True,
            can_view_hr_question_bank=True,
            can_create_hr_question_bank=True,
            can_update_hr_question_bank=True,
            can_delete_hr_question_bank=True,
            # Granular permissions - Analytics
            can_view_analytics_granular=True,
            can_export_analytics=True,
            # Granular permissions - Settings
            can_view_settings=True,
            can_update_settings=True,
            can_delete_settings=True,
            # Granular permissions - Users
            can_view_users=True,
            can_create_users=True,
            can_update_users=True,
            can_delete_users=True,
            # Granular permissions - Roles
            can_view_roles=True,
            can_create_roles=True,
            can_update_roles=True,
            can_delete_roles=True,
            # Granular permissions - Billing
            can_view_billing_granular=True,
            can_manage_billing=True,
            can_update_billing=True,
            # Granular permissions - Invoices
            can_view_invoices_granular=True,
            can_create_invoices=True,
            can_update_invoices=True,
            can_delete_invoices=True,
            # Granular permissions - Usage
            can_view_usage_granular=True,
            can_manage_usage=True,
            # Feature flags - GRANULAR (VIEW + RUN)
            can_view_scoring=True,  # NEW: View resume scoring
            can_run_scoring=True,
            can_view_ai_interviews=True,
            can_create_ai_interviews=True,
            can_update_ai_interviews=True,
            can_share_ai_interviews=True,
            can_invite_ai_interviews=True,
            can_publish_ai_interviews=True,
            can_archive_ai_interviews=True,
            can_delete_ai_interviews=True,
            can_run_ai_interviews=True,
            can_view_ai_match=True,  # NEW: View AI talent match
            can_run_ai_match=True,
            can_bulk_operations=True,
            can_export=True,
            can_api_access=True,
            # Granular View Permissions — Billing & Settings sidebar visibility
            can_view_current_plan=True,
            can_view_payment_methods=True,
            can_view_billing_history=True,
            can_view_refund_history=True,
            can_view_dispute_history=True,
            can_view_permissions_roles=True,
            can_view_api_management=True,
            can_view_branding=True,
            can_view_security_settings=True,
            can_view_general_settings=True,
            # Granular Action Permissions — Billing
            can_upgrade_plan=True,
            can_export_usage=True,
            can_add_payment_method=True,
            can_edit_payment_method=True,
            can_delete_payment_method=True,
            # Granular Action Permissions — Settings
            can_manage_permissions_roles=True,
            can_manage_api_management=True,
            can_manage_branding=True,
            can_manage_security_settings=True,
            # Granular permissions - Teams
            can_view_teams=True,
            can_create_teams=True,
            can_update_teams=True,
            can_delete_teams=True,
            can_view_team_usage=True,
            user_display_id=None,
            database_name=db_name,
            database_host=db_host,
            database_port=db_port,
            schema_name=schema_name,
            isolation_type=isolation_type,
            api_key=None,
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
                # print(f"[AUTH] Looking up user {user_id} in {db_name}.{schema_name or 'public'}")
                # Use raw SQL to ensure we get ALL columns including granular permissions
                # IMPORTANT: Use schema-qualified table name for SCHEMA isolation
                table_name = f'"{schema_name}".users' if schema_name else "users"
                query = f"""
                    SELECT * FROM {table_name}
                    WHERE id = :user_id AND is_active = true
                """
                # print(f"[AUTH] Executing query: {query}")
                result = await tenant_db.execute(
                    text(query),
                    {"user_id": user_id}
                )
                row = result.fetchone()
                if row:
                    # Convert row to TenantUser object manually to ensure ALL columns are loaded
                    from app.models.tenant_user import TenantUser
                    tenant_user = TenantUser()
                    # Map all columns from row to object
                    # Skip properties that don't have setters (like 'name' which is a @property)
                    # Also skip computed properties that aren't actual database columns
                    readonly_properties = {'name', 'permissions_dict'}  # Known read-only properties
                    for key in row._mapping.keys():
                        if key in readonly_properties:
                            continue  # Skip known read-only properties
                        try:
                            setattr(tenant_user, key, row._mapping[key])
                        except AttributeError as e:
                            # Skip read-only properties (catch both error message formats)
                            error_msg = str(e).lower()
                            if 'has no setter' in error_msg or "can't set attribute" in error_msg:
                                print(f"[AUTH] Skipping read-only property: {key}")
                            else:
                                raise

                    # Debug: Show which permission columns were loaded (disabled for performance)
                    # perm_columns = [k for k in row._mapping.keys() if k.startswith('can_')]
                    # print(f"[AUTH] Found user: {tenant_user.email} with {len(row._mapping.keys())} total columns")
                    # print(f"[AUTH] Loaded {len(perm_columns)} permission columns: {', '.join(perm_columns[:10])}...")
                else:
                    tenant_user = None
                    print(f"[AUTH] User {user_id} NOT found or inactive in users table")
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

        # Map tenant role to main role format (normalize to lowercase)
        role_str = tenant_user.role if isinstance(tenant_user.role, str) else tenant_user.role.value
        role_str = role_str.lower() if role_str else "recruiter"
        # Valid roles: tenant_admin (full access), admin, recruiter, viewer, billing_manager (RBAC-controlled)
        if role_str not in ["tenant_admin", "admin", "recruiter", "viewer", "billing_manager"]:
            role_str = "recruiter"

        # DEBUG: Log what we're reading from database (disabled for performance)
        # print(f"\n{'='*80}")
        # print(f"[DEBUG AUTH] User: {tenant_user.email}, Role: {role_str}")
        # print(f"[DEBUG AUTH] Reading granular permissions from DB columns:")
        # can_view_jd_val = getattr(tenant_user, 'can_view_jd', None)
        # can_update_jd_val = getattr(tenant_user, 'can_update_jd', None)
        # can_delete_jd_val = getattr(tenant_user, 'can_delete_jd', None)
        # can_create_jd_val = getattr(tenant_user, 'can_create_jd', None)
        # print(f"[DEBUG AUTH]   can_view_jd = {can_view_jd_val} (type: {type(can_view_jd_val)})")
        # print(f"[DEBUG AUTH]   can_update_jd = {can_update_jd_val} (type: {type(can_update_jd_val)})")
        # print(f"[DEBUG AUTH]   can_delete_jd = {can_delete_jd_val} (type: {type(can_delete_jd_val)})")
        # print(f"[DEBUG AUTH]   can_create_jd = {can_create_jd_val} (type: {type(can_create_jd_val)})")
        # print(f"{'='*80}\n")

        # Determine if user is tenant_admin (gets full access); 'admin' is a legacy alias
        is_tenant_admin = role_str in ("tenant_admin", "admin")

        user_permission_codes: set[str] = set()
        if not is_tenant_admin:
            try:
                from app.services.rbac import RBACService
                await RBACService.ensure_user_permissions_table(db)
                perm_result = await db.execute(
                    text("""
                        SELECT p.code
                        FROM user_permissions up
                        JOIN permissions p ON up.permission_id = p.id
                        WHERE up.user_id = :user_id
                    """),
                    {"user_id": str(tenant_user.id)},
                )
                user_permission_codes = {row[0] for row in perm_result.fetchall()}
            except Exception as perm_err:
                print(f"[AUTH] Could not load user_permissions fallback for {tenant_user.id}: {perm_err}")
                # CRITICAL: Reset the landlord DB session after the failure.
                # ensure_user_permissions_table() tries to CREATE TABLE with FK to `permissions`
                # which doesn't exist in the landlord DB, causing a transaction-aborted state.
                # Without this rollback, ALL subsequent DB queries in this request fail with
                # "current transaction is aborted", breaking every regular-user API request.
                try:
                    await db.rollback()
                except Exception:
                    pass

        permission_code_fallbacks: dict[str, tuple[str, ...]] = {
            "can_view_hr_question_bank": ("hr_question_bank:read",),
            "can_create_hr_question_bank": ("hr_question_bank:create",),
            "can_update_hr_question_bank": ("hr_question_bank:update",),
            "can_delete_hr_question_bank": ("hr_question_bank:delete",),
            "can_view_ai_interviews": ("ai_interview:read",),
            "can_create_ai_interviews": ("ai_interview:create",),
            "can_update_ai_interviews": ("ai_interview:update",),
            "can_share_ai_interviews": ("ai_interview:share",),
            "can_invite_ai_interviews": ("ai_interview:invite",),
            "can_publish_ai_interviews": ("ai_interview:publish",),
            "can_archive_ai_interviews": ("ai_interview:archive",),
            "can_delete_ai_interviews": ("ai_interview:delete",),
            "can_run_ai_interviews": ("ai_interviews:run",),
        }

        # For tenant_admin: ALL permissions = True (bypass RBAC)
        # For other roles: read synced DB columns first, then fall back to user_permissions
        def get_permission(attr_name: str, default: bool = False) -> bool:
            if is_tenant_admin:
                return True  # tenant_admin has ALL permissions
            column_value = getattr(tenant_user, attr_name, default)
            if column_value:
                return True
            fallback_codes = permission_code_fallbacks.get(attr_name)
            if fallback_codes and user_permission_codes:
                return any(code in user_permission_codes for code in fallback_codes)
            return bool(column_value)

        # Read permissions directly from database columns (not from JSON)
        # Use getattr with default False for safety
        current_user = CurrentUser(
            id=tenant_user.id,
            tenant_id=UUID(tenant_id),  # Use tenant_id from token
            email=tenant_user.email,
            name=tenant_user.full_name,
            role=role_str,
            is_tenant_admin=is_tenant_admin,
            # Legacy permissions - tenant_admin gets ALL, others read from DB
            can_create_jd=get_permission('can_create_jd'),
            can_manage_jd=get_permission('can_manage_jd'),
            can_upload_resumes=get_permission('can_upload_resumes'),
            can_view_resumes=get_permission('can_view_resumes', True),
            can_access_internal_db=get_permission('can_access_internal_db'),
            can_create_assessments=get_permission('can_create_assessments'),
            can_view_analytics=get_permission('can_view_analytics'),
            can_manage_settings=get_permission('can_manage_settings'),
            can_manage_users=get_permission('can_manage_users'),
            can_manage_roles=get_permission('can_manage_roles'),
            # Billing permissions - tenant_admin gets ALL, others read from DB
            can_view_billing=get_permission('can_view_billing'),
            can_view_invoices=get_permission('can_view_invoices'),
            can_view_usage=get_permission('can_view_usage'),
            # Granular permissions - Job Descriptions - tenant_admin gets ALL
            can_view_jd=get_permission('can_view_jd'),
            can_update_jd=get_permission('can_update_jd'),
            can_delete_jd=get_permission('can_delete_jd'),
            can_archive_jd=get_permission('can_archive_jd'),
            can_disable_jd=get_permission('can_disable_jd'),
            # Granular permissions - Resumes - tenant_admin gets ALL
            can_view_resumes_granular=get_permission('can_view_resumes_granular'),
            can_create_resumes=get_permission('can_create_resumes'),
            can_update_resumes=get_permission('can_update_resumes'),
            can_delete_resumes=get_permission('can_delete_resumes'),
            # Granular permissions - Internal Database - tenant_admin gets ALL
            can_view_internal_db=get_permission('can_view_internal_db'),
            can_create_internal_db=get_permission('can_create_internal_db'),
            can_update_internal_db=get_permission('can_update_internal_db'),
            can_delete_internal_db=get_permission('can_delete_internal_db'),
            # Granular permissions - Assessments - tenant_admin gets ALL
            can_view_assessments=get_permission('can_view_assessments'),
            can_update_assessments=get_permission('can_update_assessments'),
            can_delete_assessments=get_permission('can_delete_assessments'),
            can_view_hr_question_bank=get_permission('can_view_hr_question_bank'),
            can_create_hr_question_bank=get_permission('can_create_hr_question_bank'),
            can_update_hr_question_bank=get_permission('can_update_hr_question_bank'),
            can_delete_hr_question_bank=get_permission('can_delete_hr_question_bank'),
            # Granular permissions - Analytics - tenant_admin gets ALL
            can_view_analytics_granular=get_permission('can_view_analytics_granular'),
            can_export_analytics=get_permission('can_export_analytics'),
            # Granular permissions - Settings - tenant_admin gets ALL
            can_view_settings=get_permission('can_view_settings'),
            can_update_settings=get_permission('can_update_settings'),
            can_delete_settings=get_permission('can_delete_settings'),
            # Granular permissions - Users - tenant_admin gets ALL
            can_view_users=get_permission('can_view_users'),
            can_create_users=get_permission('can_create_users'),
            can_update_users=get_permission('can_update_users'),
            can_delete_users=get_permission('can_delete_users'),
            # Granular permissions - Roles - tenant_admin gets ALL
            can_view_roles=get_permission('can_view_roles'),
            can_create_roles=get_permission('can_create_roles'),
            can_update_roles=get_permission('can_update_roles'),
            can_delete_roles=get_permission('can_delete_roles'),
            # Granular permissions - Billing - tenant_admin gets ALL
            can_view_billing_granular=get_permission('can_view_billing_granular'),
            can_manage_billing=get_permission('can_manage_billing'),
            can_update_billing=get_permission('can_update_billing'),
            # Granular permissions - Invoices - tenant_admin gets ALL
            can_view_invoices_granular=get_permission('can_view_invoices_granular'),
            can_create_invoices=get_permission('can_create_invoices'),
            can_update_invoices=get_permission('can_update_invoices'),
            can_delete_invoices=get_permission('can_delete_invoices'),
            # Granular permissions - Usage - tenant_admin gets ALL
            can_view_usage_granular=get_permission('can_view_usage_granular'),
            can_manage_usage=get_permission('can_manage_usage'),
            # Feature flags permissions - tenant_admin gets ALL - GRANULAR (VIEW + RUN)
            can_view_scoring=get_permission('can_view_scoring'),  # NEW: View resume scoring
            can_run_scoring=get_permission('can_run_scoring'),
            can_view_ai_interviews=get_permission('can_view_ai_interviews'),
            can_create_ai_interviews=get_permission('can_create_ai_interviews'),
            can_update_ai_interviews=get_permission('can_update_ai_interviews'),
            can_share_ai_interviews=get_permission('can_share_ai_interviews'),
            can_invite_ai_interviews=get_permission('can_invite_ai_interviews'),
            can_publish_ai_interviews=get_permission('can_publish_ai_interviews'),
            can_archive_ai_interviews=get_permission('can_archive_ai_interviews'),
            can_delete_ai_interviews=get_permission('can_delete_ai_interviews'),
            can_run_ai_interviews=get_permission('can_run_ai_interviews'),
            can_view_ai_match=get_permission('can_view_ai_match'),  # NEW: View AI talent match
            can_run_ai_match=get_permission('can_run_ai_match'),
            can_bulk_operations=get_permission('can_bulk_operations'),
            can_export=get_permission('can_export'),
            can_api_access=get_permission('can_api_access'),
            # Granular View Permissions — Billing & Settings sidebar visibility
            can_view_current_plan=get_permission('can_view_current_plan'),
            can_view_payment_methods=get_permission('can_view_payment_methods'),
            can_view_billing_history=get_permission('can_view_billing_history'),
            can_view_refund_history=get_permission('can_view_refund_history'),
            can_view_dispute_history=get_permission('can_view_dispute_history'),
            can_view_permissions_roles=get_permission('can_view_permissions_roles'),
            can_view_api_management=get_permission('can_view_api_management'),
            can_view_branding=get_permission('can_view_branding'),
            can_view_security_settings=get_permission('can_view_security_settings'),
            # Granular Action Permissions — Billing
            can_upgrade_plan=get_permission('can_upgrade_plan'),
            can_export_usage=get_permission('can_export_usage'),
            can_add_payment_method=get_permission('can_add_payment_method'),
            can_edit_payment_method=get_permission('can_edit_payment_method'),
            can_delete_payment_method=get_permission('can_delete_payment_method'),
            # Granular View Permissions — Settings sidebar
            can_view_general_settings=get_permission('can_view_general_settings'),
            # Granular Action Permissions — Settings
            can_manage_permissions_roles=get_permission('can_manage_permissions_roles'),
            can_manage_api_management=get_permission('can_manage_api_management'),
            can_manage_branding=get_permission('can_manage_branding'),
            can_manage_security_settings=get_permission('can_manage_security_settings'),
            # Granular permissions - Teams
            can_view_teams=get_permission('can_view_teams'),
            can_create_teams=get_permission('can_create_teams'),
            can_update_teams=get_permission('can_update_teams'),
            can_delete_teams=get_permission('can_delete_teams'),
            can_view_team_usage=get_permission('can_view_team_usage'),
            user_display_id=getattr(tenant_user, 'user_display_id', None),
            database_name=db_name,
            database_host=db_host,
            database_port=db_port,
            schema_name=schema_name,
            isolation_type=isolation_type,
            api_key=None,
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
        tenant_api_key = None

        # Check if user is tenant admin based on role
        user_role = (user.role or "").lower()

        current_user = CurrentUser(
            id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            name=user.full_name,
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
            user_display_id=getattr(user, 'user_display_id', None),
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


async def log_permission_denied_audit(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    permission: str,
    request_path: str = None,
    ip_address: str = None,
    user_agent: str = None,
):
    """
    Log permission denied (403) attempt to audit log.
    Ensures all RBAC bypass attempts are recorded for security auditing.
    """
    try:
        import json
        import uuid as uuid_module

        details = {
            "permission_required": permission,
            "request_path": request_path,
            "denied_at": tz_now().isoformat(),
            "reason": f"User lacks required permission: {permission}",
        }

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
                "action": "permission_denied",
                "category": "security",
                "entity_type": "user",
                "entity_id": user_id,
                "details": json.dumps(details),
                "ip_address": ip_address,
                "user_agent": user_agent,
                "created_at": tz_now(),
            }
        )
        await db.commit()
        print(f"[RBAC] Permission denied logged: tenant={tenant_id}, user={user_id}, permission={permission}")
    except Exception as e:
        print(f"[RBAC] Failed to log permission denied audit: {e}")
        try:
            await db.rollback()
        except Exception:
            pass


async def _query_user_permission_columns(
    current_user: CurrentUser,
    permissions: list[str],
) -> bool:
    """
    Query the latest boolean permission columns from the tenant users table.
    Uses schema-aware tenant sessions so checks work for both DATABASE and SCHEMA isolation.
    Returns True if any requested permission column is truthy.
    """
    if not current_user.database_name or not permissions:
        return False

    table_name = f'"{current_user.schema_name}".users' if current_user.schema_name else "users"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            for permission in permissions:
                try:
                    result = await tenant_db.execute(
                        text(f"SELECT {permission} FROM {table_name} WHERE id = :user_id"),
                        {"user_id": current_user.id}
                    )
                    row = result.fetchone()
                    if row and row[0]:
                        return True
                except Exception:
                    # Column might not exist yet on older tenant schemas.
                    continue
    except Exception:
        return False

    return False


def require_permission(permission: str) -> Callable:
    """
    Dependency factory to require a specific permission.
    ✅ UPDATED: Now checks GRANULAR columns from DATABASE, not cached JWT!
    """
    async def permission_checker(
        request: Request,
        current_user: CurrentUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> CurrentUser:
        # Tenant admin has all permissions
        if current_user.is_tenant_admin:
            return current_user

        # Recruiters have implicit assessment permissions
        role = (current_user.role or "").lower()
        if permission == "can_create_assessments" and role == "recruiter":
            return current_user

        # ✅ NEW: Query DATABASE for latest permission value (not JWT)
        # This ensures we check the GRANULAR column that was synced by RBAC
        permission_value = await _query_user_permission_columns(current_user, [permission])
        if not permission_value:
            # Fall back to current request user snapshot if DB lookup fails or schema is old.
            permission_value = getattr(current_user, permission, False)

        if not permission_value:
            await log_permission_denied_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                permission=permission,
                request_path=str(request.url.path),
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission.replace('can_', '').replace('_', ' ')}",
            )
        return current_user

    return permission_checker


def require_any_permission(permissions: list) -> Callable:
    """
    Dependency factory to require ANY of the specified permissions.
    Useful for backward compatibility - allows either specific permission OR manage permission.

    Example:
        require_any_permission(["can_view_users", "can_manage_users"])
        This allows users with EITHER can_view_users OR can_manage_users
    """
    async def permission_checker(
        request: Request,
        current_user: CurrentUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> CurrentUser:
        # Tenant admin has all permissions
        if current_user.is_tenant_admin:
            return current_user

        # Check if user has ANY of the specified permissions
        for permission in permissions:
            if getattr(current_user, permission, False):
                return current_user

        # None of the permissions matched
        permission_names = [p.replace('can_', '').replace('_', ' ') for p in permissions]
        await log_permission_denied_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            permission=f"any_of:[{', '.join(permissions)}]",
            request_path=str(request.url.path),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission denied: requires one of [{', '.join(permission_names)}]",
        )

    return permission_checker


async def require_tenant_admin(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """
    Dependency to require tenant admin role.
    """
    if current_user.role != "tenant_admin" and not current_user.is_tenant_admin:
        await log_permission_denied_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            permission="tenant_admin_role",
            request_path=str(request.url.path),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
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


def block_billing_manager_write(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Block Billing Manager from ALL write operations (POST/PUT/DELETE/PATCH).
    Billing Manager has READ-ONLY access to billing data.

    Use this dependency on ALL write endpoints to enforce RBAC03.
    """
    if is_billing_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "WRITE_OPERATION_BLOCKED",
                "message": "Billing Manager role has read-only access. Write operations are not permitted.",
                "role": "billing_manager",
                "action_required": "Contact your Tenant Admin if you need write access to this resource.",
            }
        )
    return current_user


def block_billing_manager_operational(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """
    Block Billing Manager from operational access (JD, Resumes, Assessments, Users, Settings).
    Billing Manager should ONLY access billing, invoices, and usage data.

    Use this dependency on operational endpoints to enforce RBAC03.
    """
    if is_billing_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "OPERATIONAL_ACCESS_DENIED",
                "message": "Billing Manager does not have access to operational features (Job Descriptions, Resumes, Assessments, Users, Settings).",
                "role": "billing_manager",
                "allowed_access": ["Billing", "Invoices", "Usage Statistics"],
                "action_required": "Contact your Tenant Admin to request operational access.",
            }
        )
    return current_user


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
            # Audit log: permission denied (viewer blocked)
            try:
                if current_user.database_name:
                    from app.services.audit import log_audit
                    from app.models.audit import AuditAction
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=current_user.database_name,
                        database_host=current_user.database_host,
                        database_port=current_user.database_port,
                        schema_name=getattr(current_user, 'schema_name', None),
                    ) as audit_db:
                        await log_audit(
                            db=audit_db,
                            tenant_id=current_user.tenant_id,
                            user_id=current_user.id,
                            action=AuditAction.VIEWER_ACTION_BLOCKED,
                            entity_type=operation,
                            details={
                                "action_attempted": operation,
                                "action_type": operation_type,
                                "role": "viewer",
                                "reason": "Viewer role does not have permission",
                            },
                            auto_commit=True,
                            actor_role=current_user.role,
                        )
            except Exception:
                pass  # Don't block the error response if audit fails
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
            # Audit log: viewer download blocked
            try:
                if current_user.database_name:
                    from app.services.audit import log_audit
                    from app.models.audit import AuditAction
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=current_user.database_name,
                        database_host=current_user.database_host,
                        database_port=current_user.database_port,
                        schema_name=getattr(current_user, 'schema_name', None),
                    ) as audit_db:
                        await log_audit(
                            db=audit_db,
                            tenant_id=current_user.tenant_id,
                            user_id=current_user.id,
                            action=AuditAction.VIEWER_DOWNLOAD_BLOCKED,
                            entity_type="export",
                            details={
                                "export_type": export_type,
                                "role": "viewer",
                                "reason": "Viewer role cannot export data",
                            },
                            auto_commit=True,
                            actor_role=current_user.role,
                        )
            except Exception:
                pass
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


async def require_assessment_access(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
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
    try:
        await log_permission_denied_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            permission="assessment_access",
            request_path=str(request.url.path),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except Exception:
        pass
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
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                    database_host=current_user.database_host,
                    database_port=current_user.database_port,
                    isolation_type=current_user.isolation_type or "DATABASE",
                ) as tenant_db:
                    # Check if user has this permission via RBAC
                    has_permission = await RBACService.check_user_permission(
                        tenant_db, current_user.id, permission_code
                    )

                    if has_permission:
                        # ✅ NEW: Check permission dependencies
                        from app.services.permission_dependencies import (
                            get_missing_dependencies,
                            get_friendly_error_message
                        )

                        # Get user's all permissions for dependency check
                        user_permissions = await RBACService.get_user_permissions(
                            tenant_db, current_user.id
                        )

                        missing_deps = get_missing_dependencies(permission_code, user_permissions)
                        if missing_deps:
                            error_msg = get_friendly_error_message(permission_code, missing_deps)

                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail={
                                    "error": "MISSING_DEPENDENCIES",
                                    "message": error_msg,
                                    "permission": permission_code,
                                    "missing_dependencies": missing_deps,
                                }
                            )

                        return current_user

                    # Get user's roles to check if they have any RBAC roles assigned
                    user_roles = await RBACService.get_user_roles(
                        tenant_db, current_user.id
                    )

                    # If user has RBAC roles but doesn't have the specific permission,
                    # still check legacy boolean columns before denying.
                    # This handles cases where RBAC assignment is incomplete but the
                    # user's boolean columns (set via the permission apply loop) allow access.
                    if user_roles:
                        permission_list = _map_rbac_to_legacy_permission(permission_code)
                        if permission_list:
                            for perm in permission_list:
                                if getattr(current_user, perm, False):
                                    return current_user  # Legacy boolean allows access
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Permission denied: {permission_code}",
                        )

            # Fall back to legacy permission check if no RBAC roles or no tenant database
            # ✅ IMPORTANT: Query database for latest permission value, don't use JWT token
            # ✅ UPDATED: Check ALL possible permissions (granular + legacy)
            permission_list = _map_rbac_to_legacy_permission(permission_code)
            permission_value = False

            if permission_list and current_user.database_name:
                # Query database for current permission value (not cached in JWT)
                # Check ALL permissions in the list (granular first, then legacy)
                permission_value = await _query_user_permission_columns(current_user, permission_list)
            elif permission_list:
                # Fallback to JWT token value if no database connection
                # Check ALL permissions in the list
                for perm in permission_list:
                    if getattr(current_user, perm, False):
                        permission_value = True
                        break

            # DEBUG: Disabled for performance
            # print(f"\n[DEBUG PERMISSION CHECK]")
            # print(f"  Permission code: {permission_code}")
            # print(f"  Mapped to: {legacy_permission}")
            # print(f"  User: {current_user.email}")
            # print(f"  Value from database: {permission_value}")
            # print(f"  Has permission: {bool(permission_value)}\n")

            if permission_list and permission_value:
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


def _map_rbac_to_legacy_permission(permission_code: str) -> Optional[list]:
    """
    Map RBAC permission code to list of possible permission fields (granular + legacy).
    Returns a list to check multiple alternatives (granular first, then legacy fallback).
    """
    mapping = {
        # Job Descriptions - Check granular first, then legacy
        "jd:create": ["can_create_jd", "can_manage_jd"],
        "jd:read": ["can_view_jd", "can_manage_jd"],
        "jd:update": ["can_update_jd", "can_manage_jd"],
        "jd:delete": ["can_delete_jd", "can_manage_jd"],
        "jd:archive": ["can_archive_jd"],
        "jd:disable": ["can_disable_jd"],
        # Resumes - Check granular first, then legacy
        "resumes:create": ["can_create_resumes", "can_upload_resumes"],
        "resumes:read": ["can_view_resumes_granular", "can_view_resumes"],
        "resumes:update": ["can_update_resumes", "can_upload_resumes"],
        "resumes:delete": ["can_delete_resumes", "can_upload_resumes"],
        # Internal Database - Check granular first, then legacy
        "internal_db:create": ["can_create_internal_db", "can_access_internal_db"],
        "internal_db:read": ["can_view_internal_db", "can_access_internal_db"],
        "internal_db:update": ["can_update_internal_db", "can_access_internal_db"],
        "internal_db:delete": ["can_delete_internal_db", "can_access_internal_db"],
        # Assessments - Check granular first, then legacy
        "assessments:create": ["can_create_assessments"],
        "assessments:read": ["can_view_assessments", "can_create_assessments"],
        "assessments:update": ["can_update_assessments", "can_create_assessments"],
        "assessments:delete": ["can_delete_assessments", "can_create_assessments"],
        "assessments:add_question": ["can_update_assessments", "can_create_assessments"],
        "assessments:review": ["can_view_assessments", "can_create_assessments"],
        "assessments:archive": ["can_update_assessments", "can_create_assessments"],
        "hr_question_bank:read": ["can_view_hr_question_bank", "can_view_assessments", "can_create_assessments"],
        "hr_question_bank:create": ["can_create_hr_question_bank", "can_update_assessments", "can_create_assessments"],
        "hr_question_bank:update": ["can_update_hr_question_bank", "can_update_assessments", "can_create_assessments"],
        "hr_question_bank:delete": ["can_delete_hr_question_bank", "can_delete_assessments", "can_create_assessments"],
        # Analytics - Check granular first, then legacy
        "analytics:read": ["can_view_analytics_granular", "can_view_analytics"],
        "analytics:export": ["can_export_analytics", "can_view_analytics"],
        # Settings - Check granular first, then legacy
        "settings:read": ["can_view_settings", "can_manage_settings"],
        "settings:update": ["can_update_settings", "can_manage_settings"],
        "settings:delete": ["can_delete_settings", "can_manage_settings"],
        # Users - Check granular first, then legacy
        "users:create": ["can_create_users", "can_manage_users"],
        "users:read": ["can_view_users", "can_manage_users"],
        "users:update": ["can_update_users", "can_manage_users"],
        "users:delete": ["can_delete_users", "can_manage_users"],
        # Roles - Check granular first, then legacy
        "roles:create": ["can_create_roles", "can_manage_users"],
        "roles:read": ["can_view_roles", "can_manage_users"],
        "roles:update": ["can_update_roles", "can_manage_users"],
        "roles:delete": ["can_delete_roles", "can_manage_users"],
        # Billing - Check granular first, then legacy
        "billing:read": ["can_view_billing_granular", "can_view_billing"],
        "billing:update": ["can_update_billing", "can_view_billing"],
        "billing:manage": ["can_manage_billing", "can_view_billing"],
        # Invoices - Check granular first, then legacy
        "invoices:create": ["can_create_invoices", "can_view_invoices"],
        "invoices:read": ["can_view_invoices_granular", "can_view_invoices"],
        "invoices:update": ["can_update_invoices", "can_view_invoices"],
        "invoices:delete": ["can_delete_invoices", "can_view_invoices"],
        # Usage - Check granular first, then legacy
        "usage:read": ["can_view_usage_granular", "can_view_usage"],
        "usage:manage": ["can_manage_usage", "can_view_usage"],
        # AI Interviews
        "ai_interviews:run": ["can_run_ai_interviews"],
        "ai_interview:read": ["can_view_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:create": ["can_create_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:update": ["can_update_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:share": ["can_share_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:invite": ["can_invite_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:publish": ["can_publish_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:archive": ["can_archive_ai_interviews", "can_run_ai_interviews"],
        "ai_interview:delete": ["can_delete_ai_interviews", "can_run_ai_interviews"],
        # Scoring
        "scoring:read": ["can_view_scoring", "can_run_scoring"],
        "scoring:run": ["can_run_scoring"],
        "scoring:score": ["can_run_scoring"],
        # AI Talent Match
        "ai_match:read": ["can_view_ai_match", "can_run_ai_match"],
        "ai_match:run": ["can_run_ai_match"],
        "ai_match:score": ["can_run_ai_match"],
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
            # Check if is_read_only column exists first
            column_check = await tenant_db.execute(
                text("""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_name = 'company_settings' AND column_name = 'is_read_only'
                """)
            )
            has_readonly_column = column_check.fetchone() is not None

            if not has_readonly_column:
                # Column doesn't exist yet - not in read-only mode
                return False

            # Check if columns exist first
            schema = current_user.schema_name if current_user.isolation_type == "SCHEMA" else "public"
            check_result = await tenant_db.execute(
                text("""
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = :schema AND table_name = 'company_settings'
                    AND column_name = 'is_read_only'
                """),
                {"schema": schema}
            )
            column_exists = check_result.scalar() is not None

            if not column_exists:
                # Columns don't exist yet, return False (not in read-only mode)
                return False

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
            # Check if is_read_only column exists first
            column_check = await tenant_db.execute(
                text("""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_name = 'company_settings' AND column_name = 'is_read_only'
                """)
            )
            has_readonly_column = column_check.fetchone() is not None

            if not has_readonly_column:
                # Column doesn't exist yet - skip read-only enforcement
                return

            # Check if columns exist first
            schema = current_user.schema_name if current_user.isolation_type == "SCHEMA" else "public"
            check_result = await tenant_db.execute(
                text("""
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = :schema AND table_name = 'company_settings'
                    AND column_name = 'is_read_only'
                """),
                {"schema": schema}
            )
            column_exists = check_result.scalar() is not None

            if not column_exists:
                # Columns don't exist yet, skip check
                return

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
