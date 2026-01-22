"""
User Management Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, List, Dict, Any
from uuid import UUID
import httpx

from app.database import get_db
from app.schemas.auth import UserResponse, PermissionsResponse
from app.schemas.user import UserCreate, UserUpdate
from app.services.user import UserService
from app.services.tenant_user import TenantUserService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_current_user, require_permission, require_rbac_permission, get_tenant_db, CurrentUser
from app.models.user import User, UserRole
from app.config import settings
from app.services.email import (
    send_user_limit_reached_notification,
    send_user_limit_approaching_notification,
)
from app.services.tenant_admin import (
    validate_tenant_admin_deactivation,
    validate_tenant_admin_role_change,
    TenantAdminService,
)
from app.services.activity_logging import log_user_created, log_user_updated

router = APIRouter()

# External Admin API URL
ADMIN_API_URL = settings.ADMIN_API_URL


# ============================================
# Email Validation for Multi-Tenant Users
# ============================================

@router.get("/check-email/{email}", status_code=status.HTTP_200_OK)
async def check_email_availability(
    email: str,
    current_user: CurrentUser = Depends(get_current_user),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Check if email exists in other tenants.
    Returns warning if email is already used in another organization.
    Used for real-time validation during user creation.
    """
    from app.services.auth import AuthService

    auth_service = AuthService(main_db)

    # Find all tenants where this email exists
    matching_tenants = await auth_service._find_all_tenants_by_user_email(email)

    # Filter out current tenant
    other_tenants = [
        t for t in matching_tenants
        if str(t.id) != str(current_user.tenant_id)
    ]

    if other_tenants:
        return {
            "available": True,  # Can still create, but with warning
            "exists_in_other_tenants": True,
            "warning": f"This email is already registered in {len(other_tenants)} other organization(s). The user will need to select the correct organization during login.",
            "other_tenants": [
                {
                    "tenant_name": t.name,
                    "subdomain": t.subdomain
                }
                for t in other_tenants
            ]
        }

    return {
        "available": True,
        "exists_in_other_tenants": False,
        "warning": None
    }


# ============================================
# Admin API User Sync (Control Plane Integration)
# ============================================

async def notify_admin_api_user_created(
    tenant_id: UUID,
    user_id: str,
    email: str,
    role: str,
    created_by: str,
    metadata: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """
    Notify Admin API when a user is created.
    POST /api/v1/external/users/{tenant_id}/users/created
    """
    if not ADMIN_API_URL:
        print("[USER-SYNC] Admin API URL not configured, skipping user created notification")
        return None

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            payload = {
                "user_id": str(user_id),
                "email": email,
                "role": role,
                "created_by": created_by,
                "metadata": metadata or {},
            }

            print(f"[USER-SYNC] Notifying Admin API of user creation: {email}")
            response = await client.post(
                f"{ADMIN_API_URL}/external/users/{tenant_id}/users/created",
                json=payload,
            )

            if response.status_code == 200:
                result = response.json()
                print(f"[USER-SYNC] User creation recorded: current={result.get('current_count')}, max={result.get('max_seats')}, remaining={result.get('remaining')}")
                return result
            else:
                print(f"[USER-SYNC] Admin API returned {response.status_code}: {response.text}")
                return None

    except Exception as e:
        print(f"[USER-SYNC] Error notifying Admin API of user creation: {e}")
        return None


async def notify_admin_api_user_deleted(
    tenant_id: UUID,
    user_id: str,
    email: str,
    deleted_by: str,
    reason: str = None,
) -> Dict[str, Any]:
    """
    Notify Admin API when a user is deleted/deactivated.
    POST /api/v1/external/users/{tenant_id}/users/deleted
    """
    if not ADMIN_API_URL:
        print("[USER-SYNC] Admin API URL not configured, skipping user deleted notification")
        return None

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            payload = {
                "user_id": str(user_id),
                "email": email,
                "deleted_by": deleted_by,
                "reason": reason or "User deactivated",
            }

            print(f"[USER-SYNC] Notifying Admin API of user deletion: {email}")
            response = await client.post(
                f"{ADMIN_API_URL}/external/users/{tenant_id}/users/deleted",
                json=payload,
            )

            if response.status_code == 200:
                result = response.json()
                print(f"[USER-SYNC] User deletion recorded: current={result.get('current_count')}, remaining={result.get('remaining')}")
                return result
            else:
                print(f"[USER-SYNC] Admin API returned {response.status_code}: {response.text}")
                return None

    except Exception as e:
        print(f"[USER-SYNC] Error notifying Admin API of user deletion: {e}")
        return None


async def get_admin_api_user_status(tenant_id: UUID) -> Dict[str, Any]:
    """
    Get user status from Admin API.
    GET /api/v1/external/users/{tenant_id}/users/status
    """
    if not ADMIN_API_URL:
        return None

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/users/{tenant_id}/users/status",
            )

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[USER-SYNC] Admin API status returned {response.status_code}")
                return None

    except Exception as e:
        print(f"[USER-SYNC] Error getting user status from Admin API: {e}")
        return None


# ============================================
# User Limit Enforcement (RBAC01)
# ============================================

async def get_user_limits(
    tenant_db: AsyncSession,
    main_db: AsyncSession,
    tenant_id: UUID,
) -> Dict[str, Any]:
    """
    Get current active user count and maximum allowed users from Control Plane API.
    Returns {"current": int, "max": int, "plan_name": str}
    """
    # Get active user count from tenant DB
    try:
        result = await tenant_db.execute(
            text("SELECT COUNT(*) FROM users WHERE is_active = true")
        )
        active_count = result.scalar() or 0
    except Exception as e:
        print(f"[DEBUG] Error getting active user count: {e}")
        # Rollback to clear failed transaction state
        await tenant_db.rollback()
        active_count = 0

    # Fetch max_seats from Control Plane API
    max_seats = -1  # Default to unlimited if API fails
    plan_name = "Unknown"
    is_unlimited = False

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            # Call Control Plane API to get quota status
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status"
            )

            if response.status_code == 200:
                data = response.json()
                quota_data = data.get("data", data)
                quotas = quota_data.get("quotas", {})

                print(f"[USER-LIMITS] Control Plane response: {data}")

                # Try multiple ways to get seat limit:
                # 1. max_seats in quotas object (Control Plane API format)
                if "max_seats" in quotas:
                    seats_quota = quotas["max_seats"]
                    subscription = seats_quota.get("subscription", {})
                    raw_limit = subscription.get("limit", -1)
                    is_unlimited = raw_limit == "unlimited" or raw_limit == -1
                    max_seats = -1 if is_unlimited else int(raw_limit) if isinstance(raw_limit, (int, float)) else -1
                    print(f"[USER-LIMITS] Got max_seats from quotas: {max_seats}")

                # 2. Direct max_seats field in quota_data
                elif "max_seats" in quota_data and not isinstance(quota_data["max_seats"], dict):
                    raw_limit = quota_data["max_seats"]
                    is_unlimited = raw_limit == "unlimited" or raw_limit == -1
                    max_seats = -1 if is_unlimited else int(raw_limit) if isinstance(raw_limit, (int, float)) else -1
                    print(f"[USER-LIMITS] Got max_seats direct: {max_seats}")

                # 3. max_users field
                elif "max_users" in quota_data:
                    raw_limit = quota_data["max_users"]
                    is_unlimited = raw_limit == "unlimited" or raw_limit == -1
                    max_seats = -1 if is_unlimited else int(raw_limit) if isinstance(raw_limit, (int, float)) else -1
                    print(f"[USER-LIMITS] Got max_users: {max_seats}")

                else:
                    print(f"[USER-LIMITS] No seat limit found. Keys: {list(quota_data.keys())}, quotas: {list(quotas.keys())}")

                # Get plan name from response
                plan_name = (
                    quota_data.get("plan_name") or
                    quota_data.get("subscription", {}).get("plan_name") or
                    quota_data.get("plan", {}).get("name") or
                    "Unknown"
                )

            else:
                print(f"[USER-LIMITS] Control Plane API returned status {response.status_code}")

    except httpx.TimeoutException:
        print(f"[USER-LIMITS] Control Plane API timeout for tenant {tenant_id}")
    except Exception as e:
        print(f"[USER-LIMITS] Error fetching from Control Plane API: {e}")

    return {
        "current": active_count,
        "max": max_seats,
        "plan_name": plan_name,
        "remaining": max(0, max_seats - active_count) if max_seats != -1 else -1,
        "is_unlimited": max_seats == -1 or is_unlimited,
    }


async def check_user_limit(
    tenant_db: AsyncSession,
    main_db: AsyncSession,
    tenant_id: UUID,
    current_user: CurrentUser,
    request: Request,
    action: str = "create",
) -> Dict[str, Any]:
    """
    Check if adding/activating a user would exceed the plan limit.
    Returns limit info and raises HTTPException if limit exceeded.
    """
    limits = await get_user_limits(tenant_db, main_db, tenant_id)

    # Unlimited plan - no restrictions
    if limits["is_unlimited"]:
        return limits

    current_count = limits["current"]
    max_users = limits["max"]

    # Calculate percentage used
    percentage_used = int((current_count / max_users) * 100) if max_users > 0 else 0

    # Check if limit would be exceeded by adding one more user
    if current_count >= max_users:
        # Log audit for limit exceeded
        try:
            await log_audit(
                db=main_db,
                tenant_id=tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_LIMIT_EXCEEDED,
                entity_type="user",
                entity_id=None,
                details={
                    "action_attempted": action,
                    "current_users": current_count,
                    "max_users": max_users,
                    "plan_name": limits["plan_name"],
                },
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
        except Exception as e:
            print(f"[DEBUG] Failed to log USER_LIMIT_EXCEEDED audit: {e}")

        # Send notification to admin
        try:
            send_user_limit_reached_notification(
                to_email=current_user.email,
                admin_name=current_user.name or current_user.email,
                company_name=limits["plan_name"],
                current_users=current_count,
                max_users=max_users,
                plan_name=limits["plan_name"],
            )
        except Exception as e:
            print(f"[DEBUG] Failed to send user limit notification: {e}")

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "USER_LIMIT_EXCEEDED",
                "message": f"Your plan allows a maximum of {max_users} users. You currently have {current_count} active users.",
                "current_users": current_count,
                "max_users": max_users,
                "plan_name": limits["plan_name"],
                "action_required": "Deactivate existing users or upgrade your plan to add more team members.",
            }
        )

    # Check if approaching limit (80%) and send warning
    if percentage_used >= 80 and action == "create":
        try:
            # Log approaching limit
            await log_audit(
                db=main_db,
                tenant_id=tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_LIMIT_APPROACHING,
                entity_type="user",
                entity_id=None,
                details={
                    "current_users": current_count,
                    "max_users": max_users,
                    "percentage_used": percentage_used,
                    "remaining_seats": max_users - current_count,
                },
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )

            # Send approaching limit notification
            send_user_limit_approaching_notification(
                to_email=current_user.email,
                admin_name=current_user.name or current_user.email,
                company_name=limits["plan_name"],
                current_users=current_count,
                max_users=max_users,
                plan_name=limits["plan_name"],
                percentage_used=percentage_used,
            )
        except Exception as e:
            print(f"[DEBUG] Failed to send approaching limit notification: {e}")

    return limits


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
            # Legacy permissions (backward compatibility)
            "can_create_jd": perms.get('can_create_jd', False),
            "can_manage_jd": perms.get('can_manage_jd', False),
            "can_upload_resumes": perms.get('can_upload_resumes', False),
            "can_view_resumes": perms.get('can_view_resumes', False),
            "can_access_internal_db": perms.get('can_access_internal_db', False),
            "can_create_assessments": perms.get('can_create_assessments', False),
            "can_view_analytics": perms.get('can_view_analytics', False),
            "can_manage_settings": perms.get('can_manage_settings', False),
            "can_manage_users": perms.get('can_manage_users', False),
            "can_manage_roles": perms.get('can_manage_roles', False),
            "can_view_billing": perms.get('can_view_billing', False),
            "can_view_invoices": perms.get('can_view_invoices', False),
            "can_view_usage": perms.get('can_view_usage', False),

            # Granular permissions - Job Descriptions
            "can_view_jd": perms.get('can_view_jd', False),
            "can_update_jd": perms.get('can_update_jd', False),
            "can_delete_jd": perms.get('can_delete_jd', False),

            # Granular permissions - Resumes
            "can_view_resumes_granular": perms.get('can_view_resumes_granular', False),
            "can_create_resumes": perms.get('can_create_resumes', False),
            "can_update_resumes": perms.get('can_update_resumes', False),
            "can_delete_resumes": perms.get('can_delete_resumes', False),

            # Granular permissions - Internal Database
            "can_view_internal_db": perms.get('can_view_internal_db', False),
            "can_create_internal_db": perms.get('can_create_internal_db', False),
            "can_update_internal_db": perms.get('can_update_internal_db', False),
            "can_delete_internal_db": perms.get('can_delete_internal_db', False),

            # Granular permissions - Assessments
            "can_view_assessments": perms.get('can_view_assessments', False),
            "can_update_assessments": perms.get('can_update_assessments', False),
            "can_delete_assessments": perms.get('can_delete_assessments', False),

            # Granular permissions - Analytics
            "can_view_analytics_granular": perms.get('can_view_analytics_granular', False),
            "can_export_analytics": perms.get('can_export_analytics', False),

            # Granular permissions - Settings
            "can_view_settings": perms.get('can_view_settings', False),
            "can_update_settings": perms.get('can_update_settings', False),
            "can_delete_settings": perms.get('can_delete_settings', False),

            # Granular permissions - Users
            "can_view_users": perms.get('can_view_users', False),
            "can_create_users": perms.get('can_create_users', False),
            "can_update_users": perms.get('can_update_users', False),
            "can_delete_users": perms.get('can_delete_users', False),

            # Granular permissions - Roles
            "can_view_roles": perms.get('can_view_roles', False),
            "can_create_roles": perms.get('can_create_roles', False),
            "can_update_roles": perms.get('can_update_roles', False),
            "can_delete_roles": perms.get('can_delete_roles', False),

            # Granular permissions - Billing
            "can_view_billing_granular": perms.get('can_view_billing_granular', False),
            "can_manage_billing": perms.get('can_manage_billing', False),
            "can_update_billing": perms.get('can_update_billing', False),

            # Granular permissions - Invoices
            "can_view_invoices_granular": perms.get('can_view_invoices_granular', False),
            "can_create_invoices": perms.get('can_create_invoices', False),
            "can_update_invoices": perms.get('can_update_invoices', False),
            "can_delete_invoices": perms.get('can_delete_invoices', False),

            # Granular permissions - Usage
            "can_view_usage_granular": perms.get('can_view_usage_granular', False),
            "can_manage_usage": perms.get('can_manage_usage', False),

            # Feature Flags
            "can_run_scoring": perms.get('can_run_scoring', False),
            "can_run_ai_interviews": perms.get('can_run_ai_interviews', False),
            "can_run_ai_match": perms.get('can_run_ai_match', False),
            "can_bulk_operations": perms.get('can_bulk_operations', False),
            "can_export": perms.get('can_export', False),
            "can_api_access": perms.get('can_api_access', False),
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
        "roles:create": "can_manage_roles",
        "roles:read": "can_manage_roles",
        "roles:update": "can_manage_roles",
        "roles:delete": "can_manage_roles",
        "roles:manage": "can_manage_roles",
        # RBAC03: Billing Manager permissions
        "billing:read": "can_view_billing",
        "billing:update": "can_manage_billing",
        "invoices:read": "can_view_invoices",
        "usage:read": "can_view_usage",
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
        'can_manage_roles': False,
        # RBAC03: Billing Manager permissions
        'can_view_billing': False,
        'can_manage_billing': False,
        'can_view_invoices': False,
        'can_view_usage': False,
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


# ============================================
# User Count Visibility (RBAC01)
# NOTE: These endpoints MUST be defined before /{user_id} to avoid route conflicts
# ============================================

@router.get("/limits")
@router.get("/limits/status")
async def get_user_limits_status(
    req: Request,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get current user count and plan limits (RBAC01 Requirement).
    Returns visibility into active user count vs subscription plan limits.
    Fetches data from Admin API when available for accurate seat tracking.
    """
    # Try to get status from Admin API first (source of truth for seat limits)
    admin_status = await get_admin_api_user_status(current_user.tenant_id)

    if admin_status and admin_status.get("success"):
        # Use Admin API data - no hardcoded fallbacks
        data = admin_status.get("data", admin_status)
        current_users = data.get("current_count", 0)
        max_users = data.get("max_seats", -1)  # Default to unlimited if not provided
        is_unlimited = max_users == -1 or max_users == "unlimited"
        if is_unlimited:
            max_users = -1
        remaining = data.get("remaining", max(0, max_users - current_users) if max_users != -1 else -1)
        warning_level = data.get("warning_level")

        if is_unlimited:
            percentage_used = 0
            status_level = "healthy"
        else:
            percentage_used = int((current_users / max_users) * 100) if max_users > 0 else 0
            if warning_level == "exceeded" or percentage_used >= 100:
                status_level = "exceeded"
            elif warning_level == "warning" or percentage_used >= 80:
                status_level = "warning"
            else:
                status_level = "healthy"

        return {
            "current_users": current_users,
            "max_users": max_users if not is_unlimited else "Unlimited",
            "remaining_seats": remaining if not is_unlimited else "Unlimited",
            "percentage_used": percentage_used,
            "is_unlimited": is_unlimited,
            "plan_name": data.get("plan_name", "Unknown"),
            "status": status_level,
            "can_add_users": is_unlimited or current_users < max_users,
            "source": "admin_api",
        }

    # Fallback to local data
    limits = await get_user_limits(db, main_db, current_user.tenant_id)

    # Calculate percentage
    if limits["is_unlimited"]:
        percentage_used = 0
        status_level = "healthy"
    else:
        percentage_used = int((limits["current"] / limits["max"]) * 100) if limits["max"] > 0 else 0
        if percentage_used >= 100:
            status_level = "exceeded"
        elif percentage_used >= 80:
            status_level = "warning"
        else:
            status_level = "healthy"

    # Log audit for checking user count
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_COUNT_CHECK,
            entity_type="user_limits",
            entity_id=None,
            details={
                "current_users": limits["current"],
                "max_users": limits["max"],
                "percentage_used": percentage_used,
            },
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass

    return {
        "current_users": limits["current"],
        "max_users": limits["max"] if not limits["is_unlimited"] else "Unlimited",
        "remaining_seats": limits["remaining"] if not limits["is_unlimited"] else "Unlimited",
        "percentage_used": percentage_used,
        "is_unlimited": limits["is_unlimited"],
        "plan_name": limits["plan_name"],
        "status": status_level,
        "can_add_users": limits["is_unlimited"] or limits["current"] < limits["max"],
        "source": "local",
    }


@router.get("/count")
async def get_active_user_count(
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get simple active user count (RBAC01).
    Lightweight endpoint for quick user count checks.
    """
    try:
        result = await db.execute(
            text("SELECT COUNT(*) FROM users WHERE is_active = true")
        )
        active_count = result.scalar() or 0
    except Exception as e:
        print(f"[DEBUG] Error getting active user count: {e}")
        active_count = 0

    return {"active_users": active_count}


@router.get("", response_model=List[UserResponse])
async def list_users(
    role: Optional[str] = None,  # Changed from UserRole to str for dynamic roles
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_rbac_permission("users:read")),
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
    current_user: CurrentUser = Depends(require_rbac_permission("users:read")),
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
    current_user: CurrentUser = Depends(require_rbac_permission("users:create")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Create a new user within the tenant.
    Enforces user limit based on subscription plan (RBAC01).
    Supports RBAC permission system - converts permission_ids to legacy booleans.
    """
    # RBAC01: Check user limit before creating
    await check_user_limit(
        tenant_db=db,
        main_db=main_db,
        tenant_id=current_user.tenant_id,
        current_user=current_user,
        request=req,
        action="create",
    )

    user_service = TenantUserService(db)

    # Check if email already exists
    existing = await user_service.get_user_by_email(request.email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    # RBAC Integration: If role_id OR role is provided, fetch permissions
    # Case 1: role_id is provided - fetch role code and permissions
    # Case 2: role is provided but role_id is not - lookup role_id from role code, then fetch permissions
    if request.role_id or request.role:
        from sqlalchemy import text
        try:
            # If role_id is provided, use it directly
            if request.role_id:
                # Fetch role code
                result = await db.execute(
                    text("SELECT code FROM roles WHERE id = :role_id"),
                    {"role_id": request.role_id}
                )
                role_row = result.fetchone()
                if role_row:
                    request.role = role_row[0]
                    print(f"[DEBUG] Set role to '{request.role}' from role_id {request.role_id}")
                else:
                    print(f"[DEBUG] Role with id {request.role_id} not found, defaulting to 'recruiter'")
            # If role is provided but role_id is not, lookup role_id from role code
            elif request.role:
                result = await db.execute(
                    text("SELECT id, code FROM roles WHERE code = :role_code"),
                    {"role_code": request.role}
                )
                role_row = result.fetchone()
                if role_row:
                    request.role_id = role_row[0]
                    request.role = role_row[1]
                    print(f"[DEBUG] Found role_id {request.role_id} for role '{request.role}'")
                else:
                    print(f"[DEBUG] Role '{request.role}' not found in roles table")

            # Auto-fetch permissions for this role (if we have a role_id)
            if request.role_id:
                perm_result = await db.execute(
                    text("""
                        SELECT p.id FROM permissions p
                        JOIN role_permissions rp ON p.id = rp.permission_id
                        WHERE rp.role_id = :role_id
                    """),
                    {"role_id": request.role_id}
                )
                role_permission_ids = [row[0] for row in perm_result.fetchall()]
                print(f"[DEBUG] Auto-fetched {len(role_permission_ids)} permissions for role '{request.role}'")

                # GRANULAR PERMISSIONS LOGIC:
                # If permission_ids is provided, use ONLY those (custom granular selection)
                # Do NOT merge with role defaults - this allows selecting only specific permissions
                if request.permission_ids:
                    # Use ONLY the manually selected permissions (custom granular selection)
                    # This allows users to select ONLY JD permissions without getting role defaults
                    print(f"[DEBUG] Using {len(request.permission_ids)} custom granular permissions (no merge with role defaults)")
                else:
                    # No manual selection, use role's default permissions
                    request.permission_ids = role_permission_ids
                    print(f"[DEBUG] Using role's default {len(role_permission_ids)} permissions")
        except Exception as e:
            print(f"[DEBUG] Error fetching role/permissions: {e}")
            # Rollback to clear failed transaction state
            await db.rollback()

    # RBAC Integration: Convert permission_ids to legacy booleans if provided
    if request.permission_ids:
        from sqlalchemy import text
        import json

        # FIX: Don't reset ALL permissions to False - instead, initialize with role defaults
        # This ensures role-based permissions (like billing_manager's billing access) are preserved
        role_str = request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else "recruiter"
        role_str = role_str.lower()

        # Initialize permissions based on role defaults (including granular permissions)
        if role_str == "billing_manager":
            # Billing Manager defaults - preserve billing permissions
            # Legacy
            request.can_create_jd = False
            request.can_manage_jd = False
            request.can_upload_resumes = False
            request.can_view_resumes = False
            request.can_access_internal_db = False
            request.can_create_assessments = False
            request.can_view_analytics = True
            request.can_manage_settings = False
            request.can_manage_users = False
            request.can_manage_roles = False
            request.can_view_billing = True
            request.can_view_invoices = True
            request.can_view_usage = True
            # Granular
            request.can_view_jd = False
            request.can_update_jd = False
            request.can_delete_jd = False
            request.can_update_resumes = False
            request.can_delete_resumes = False
            request.can_view_assessments = False
            request.can_update_assessments = False
            request.can_delete_assessments = False
            request.can_view_settings = False
            request.can_update_settings = False
            request.can_view_users = False
            request.can_create_users = False
            request.can_update_users = False
            request.can_delete_users = False
            request.can_view_roles = False
            request.can_create_roles = False
            request.can_update_roles = False
            request.can_delete_roles = False
            request.can_manage_billing = False

        elif role_str == "tenant_admin" or role_str == "admin":
            # Admin gets all permissions
            # Legacy
            request.can_create_jd = True
            request.can_manage_jd = True
            request.can_upload_resumes = True
            request.can_view_resumes = True
            request.can_access_internal_db = True
            request.can_create_assessments = True
            request.can_view_analytics = True
            request.can_manage_settings = True
            request.can_manage_users = True
            request.can_manage_roles = True
            request.can_view_billing = True
            request.can_view_invoices = True
            request.can_view_usage = True
            # Granular
            request.can_view_jd = True
            request.can_update_jd = True
            request.can_delete_jd = True
            request.can_update_resumes = True
            request.can_delete_resumes = True
            request.can_view_assessments = True
            request.can_update_assessments = True
            request.can_delete_assessments = True
            request.can_view_settings = True
            request.can_update_settings = True
            request.can_view_users = True
            request.can_create_users = True
            request.can_update_users = True
            request.can_delete_users = True
            request.can_view_roles = True
            request.can_create_roles = True
            request.can_update_roles = True
            request.can_delete_roles = True
            request.can_manage_billing = True

        else:
            # For other roles (recruiter, viewer, standard_user), reset to False
            # These roles don't have implicit permissions that need preserving
            # Legacy
            request.can_create_jd = False
            request.can_manage_jd = False
            request.can_upload_resumes = False
            request.can_view_resumes = False
            request.can_access_internal_db = False
            request.can_create_assessments = False
            request.can_view_analytics = False
            request.can_manage_settings = False
            request.can_manage_users = False
            request.can_manage_roles = False
            request.can_view_billing = False
            request.can_view_invoices = False
            request.can_view_usage = False
            # Granular
            request.can_view_jd = False
            request.can_update_jd = False
            request.can_delete_jd = False
            request.can_update_resumes = False
            request.can_delete_resumes = False
            request.can_view_assessments = False
            request.can_update_assessments = False
            request.can_delete_assessments = False
            request.can_view_settings = False
            request.can_update_settings = False
            request.can_view_users = False
            request.can_create_users = False
            request.can_update_users = False
            request.can_delete_users = False
            request.can_view_roles = False
            request.can_create_roles = False
            request.can_update_roles = False
            request.can_delete_roles = False
            request.can_manage_billing = False

        # Fetch permission codes for the selected permission IDs
        permissions = []
        try:
            result = await db.execute(
                text("SELECT id, code FROM permissions WHERE id = ANY(:perm_ids)"),
                {"perm_ids": request.permission_ids}
            )
            permissions = result.fetchall()
        except Exception as e:
            print(f"[DEBUG] Error fetching permission codes: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

        # Map RBAC permissions to GRANULAR booleans (these ADD to role defaults, not replace)
        for perm_id, perm_code in permissions:
            # ========== Job Descriptions ==========
            if perm_code == 'jd:create':
                request.can_create_jd = True
            elif perm_code == 'jd:read':
                request.can_view_jd = True
            elif perm_code == 'jd:update':
                request.can_update_jd = True
            elif perm_code == 'jd:delete':
                request.can_delete_jd = True

            # ========== Resumes ==========
            elif perm_code == 'resumes:create' or perm_code == 'resumes:upload':
                request.can_create_resumes = True
                request.can_upload_resumes = True
            elif perm_code == 'resumes:read':
                request.can_view_resumes_granular = True
                request.can_view_resumes = True
            elif perm_code == 'resumes:update':
                request.can_update_resumes = True
            elif perm_code == 'resumes:delete':
                request.can_delete_resumes = True

            # ========== Internal Database ==========
            elif perm_code == 'internal_db:read':
                request.can_view_internal_db = True
            elif perm_code == 'internal_db:create':
                request.can_create_internal_db = True
            elif perm_code == 'internal_db:update':
                request.can_update_internal_db = True
            elif perm_code == 'internal_db:delete':
                request.can_delete_internal_db = True

            # ========== Assessments ==========
            elif perm_code == 'assessments:create':
                request.can_create_assessments = True
            elif perm_code == 'assessments:read':
                request.can_view_assessments = True
            elif perm_code == 'assessments:update':
                request.can_update_assessments = True
            elif perm_code == 'assessments:delete':
                request.can_delete_assessments = True

            # ========== Analytics ==========
            elif perm_code == 'analytics:read':
                request.can_view_analytics_granular = True
                request.can_view_analytics = True
            elif perm_code == 'analytics:export':
                request.can_export_analytics = True
            elif perm_code.startswith('analytics:'):
                request.can_view_analytics = True

            # ========== Settings ==========
            elif perm_code == 'settings:read':
                request.can_view_settings = True
            elif perm_code == 'settings:update':
                request.can_update_settings = True
            elif perm_code == 'settings:delete':
                request.can_delete_settings = True
            elif perm_code == 'settings:manage':
                request.can_view_settings = True
                request.can_update_settings = True
                request.can_delete_settings = True

            # ========== Users (GRANULAR) ==========
            elif perm_code == 'users:read':
                request.can_view_users = True
            elif perm_code == 'users:create':
                request.can_create_users = True
            elif perm_code == 'users:update':
                request.can_update_users = True
            elif perm_code == 'users:delete':
                request.can_delete_users = True
            elif perm_code == 'users:manage':
                request.can_view_users = True
                request.can_create_users = True
                request.can_update_users = True
                request.can_delete_users = True

            # ========== Roles (GRANULAR) ==========
            elif perm_code == 'roles:read':
                request.can_view_roles = True
            elif perm_code == 'roles:create':
                request.can_create_roles = True
            elif perm_code == 'roles:update':
                request.can_update_roles = True
            elif perm_code == 'roles:delete':
                request.can_delete_roles = True
            elif perm_code == 'roles:manage':
                request.can_view_roles = True
                request.can_create_roles = True
                request.can_update_roles = True
                request.can_delete_roles = True

            # ========== Billing & Subscriptions ==========
            elif perm_code == 'billing:read':
                request.can_view_billing_granular = True
                request.can_view_billing = True
            elif perm_code == 'billing:update':
                request.can_update_billing = True
            elif perm_code == 'billing:manage':
                request.can_view_billing_granular = True
                request.can_update_billing = True
                request.can_manage_billing = True
                request.can_view_billing = True

            # ========== Invoices & Payments ==========
            elif perm_code == 'invoices:read':
                request.can_view_invoices_granular = True
                request.can_view_invoices = True
            elif perm_code == 'invoices:create':
                request.can_create_invoices = True
            elif perm_code == 'invoices:update':
                request.can_update_invoices = True
            elif perm_code == 'invoices:delete':
                request.can_delete_invoices = True

            # ========== Usage & Quotas ==========
            elif perm_code == 'usage:read':
                request.can_view_usage_granular = True
                request.can_view_usage = True
            elif perm_code == 'usage:manage':
                request.can_manage_usage = True

        # ========== LEGACY PERMISSION CONSOLIDATION ==========
        # Only set legacy "manage" permissions to True if user has ALL CRUD operations
        # This ensures granular control - partial permissions don't grant "manage" access

        # Job Descriptions: Set can_manage_jd ONLY if user has ALL CRUD (create, read, update, delete)
        if request.can_create_jd and request.can_view_jd and request.can_update_jd and request.can_delete_jd:
            request.can_manage_jd = True
        # Otherwise keep whatever was set by role defaults (don't override)

        # Users: Set can_manage_users ONLY if user has ALL CRUD
        if request.can_view_users and request.can_create_users and request.can_update_users and request.can_delete_users:
            request.can_manage_users = True
        # Otherwise keep whatever was set by role defaults

        # Roles: Set can_manage_roles ONLY if user has ALL CRUD
        if request.can_view_roles and request.can_create_roles and request.can_update_roles and request.can_delete_roles:
            request.can_manage_roles = True
        # Otherwise keep whatever was set by role defaults

        # Settings: Set can_manage_settings ONLY if user has ALL operations (read, update, delete)
        if request.can_view_settings and request.can_update_settings and request.can_delete_settings:
            request.can_manage_settings = True
        # Otherwise keep whatever was set by role defaults

        # Internal Database: Set can_access_internal_db ONLY if user has ALL CRUD
        if request.can_view_internal_db and request.can_create_internal_db and request.can_update_internal_db and request.can_delete_internal_db:
            request.can_access_internal_db = True
        # Otherwise keep whatever was set by role defaults

    user = await user_service.create_user(data=request)

    # RBAC Integration: Create user_roles entry if role_id is provided
    if request.role_id:
        from sqlalchemy import text
        try:
            await db.execute(
                text("""
                    INSERT INTO user_roles (user_id, role_id, assigned_at, is_active)
                    VALUES (:user_id, :role_id, NOW(), true)
                    ON CONFLICT DO NOTHING
                """),
                {"user_id": user.get("id"), "role_id": request.role_id}
            )
            await db.commit()
            print(f"[DEBUG] Created user_role assignment: user={user.get('email')}, role_id={request.role_id}")
        except Exception as e:
            print(f"[DEBUG] Failed to create user_role assignment: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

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

    # Notify Admin API of user creation (async, don't block on failure)
    try:
        role_str = request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else "recruiter"
        await notify_admin_api_user_created(
            tenant_id=current_user.tenant_id,
            user_id=str(user.get("id")),
            email=request.email,
            role=role_str,
            created_by=current_user.email,
            metadata={"name": request.name},
        )
    except Exception as e:
        print(f"[USER-SYNC] Failed to notify Admin API of user creation: {e}")

    # Log to local audit trail
    role_str_log = request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else "recruiter"
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_CREATE,
            entity_type="user",
            entity_id=user.get("id"),
            details={
                "email": request.email,
                "name": request.name,
                "role": role_str_log,
            },
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
            auto_commit=True,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log user creation: {e}")

    # Log activity to control plane (fire-and-forget)
    log_user_created(
        tenant_id=current_user.tenant_id,
        admin_user_id=current_user.id,
        admin_email=current_user.email,
        new_user_id=str(user.get("id")),
        new_user_email=request.email,
        role=role_str_log,
    )

    return dict_to_response(user, current_user.tenant_id)


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: UUID,
    request: UserUpdate,
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("users:update")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Update a user's information and permissions.
    RBAC02: Validates role changes to ensure at least one Tenant Admin remains.

    PERMISSION LOGIC:
    - If permission_ids is explicitly provided → use those permissions
    - If permission_ids is NOT provided AND role is being changed → use new role's default permissions
    - If permission_ids is NOT provided AND role is NOT being changed → preserve existing permissions
    """
    # Fetch existing user to check if role is being changed
    user_service = TenantUserService(db)
    existing_user = await user_service.get_user_by_id(user_id=user_id)

    if not existing_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Determine if role is being changed
    is_role_changing = False
    if request.role or request.role_id:
        new_role = None
        if request.role:
            new_role = request.role.value if hasattr(request.role, 'value') else str(request.role)
        # Compare with existing role
        existing_role = existing_user.get("role", "").lower()
        if new_role and new_role.lower() != existing_role:
            is_role_changing = True
            print(f"[DEBUG] Role is changing from '{existing_role}' to '{new_role}'")
        else:
            print(f"[DEBUG] Role is NOT changing (current: '{existing_role}')")

    # RBAC Integration: If role_id OR role is provided, fetch permissions
    # Case 1: role_id is provided - fetch role code and permissions
    # Case 2: role is provided but role_id is not - lookup role_id from role code, then fetch permissions
    if request.role_id or request.role:
        from sqlalchemy import text
        try:
            # If role_id is provided, use it directly
            if request.role_id:
                # Fetch role code
                result = await db.execute(
                    text("SELECT code FROM roles WHERE id = :role_id"),
                    {"role_id": request.role_id}
                )
                role_row = result.fetchone()
                if role_row:
                    request.role = role_row[0]
                    print(f"[DEBUG] Set role to '{request.role}' from role_id {request.role_id}")
                else:
                    print(f"[DEBUG] Role with id {request.role_id} not found")
            # If role is provided but role_id is not, lookup role_id from role code
            elif request.role:
                # Handle enum or string
                role_code = request.role.value if hasattr(request.role, 'value') else str(request.role)
                result = await db.execute(
                    text("SELECT id, code FROM roles WHERE code = :role_code"),
                    {"role_code": role_code}
                )
                role_row = result.fetchone()
                if role_row:
                    request.role_id = role_row[0]
                    request.role = role_row[1]
                    print(f"[DEBUG] Found role_id {request.role_id} for role '{request.role}'")
                else:
                    print(f"[DEBUG] Role '{role_code}' not found in roles table")

            # Auto-fetch permissions for this role (if we have a role_id)
            if request.role_id:
                perm_result = await db.execute(
                    text("""
                        SELECT p.id FROM permissions p
                        JOIN role_permissions rp ON p.id = rp.permission_id
                        WHERE rp.role_id = :role_id
                    """),
                    {"role_id": request.role_id}
                )
                role_permission_ids = [row[0] for row in perm_result.fetchall()]
                print(f"[DEBUG] Auto-fetched {len(role_permission_ids)} permissions for role '{request.role}'")

                # GRANULAR PERMISSIONS LOGIC FOR UPDATE:
                # If permission_ids is explicitly provided, use ONLY those (custom granular selection)
                # If role is changing and no permission_ids → use new role defaults
                # If role is NOT changing and no permission_ids → preserve existing permissions
                if request.permission_ids is not None:
                    # Use ONLY the manually selected permissions (custom granular selection)
                    # This allows users to select ONLY JD permissions without getting role defaults
                    print(f"[DEBUG] Using {len(request.permission_ids)} explicitly provided permissions (no merge with role defaults)")
                elif is_role_changing:
                    # Role is changing and no custom permissions provided → use new role's defaults
                    request.permission_ids = role_permission_ids
                    print(f"[DEBUG] Role changing: Using new role's default {len(role_permission_ids)} permissions")
                else:
                    # Role NOT changing and no custom permissions provided → preserve existing permissions
                    # Don't set permission_ids, let update logic skip permission update
                    print(f"[DEBUG] Role NOT changing and no permission_ids provided: Preserving existing user permissions")
        except Exception as e:
            print(f"[DEBUG] Error fetching role/permissions: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

    # RBAC02: If role is being changed, validate it won't leave tenant without admin
    if request.role:
        new_role = request.role.value if hasattr(request.role, 'value') else str(request.role)
        is_valid, error_message = await validate_tenant_admin_role_change(
            tenant_db=db,
            main_db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=user_id,
            new_role=new_role,
            current_user_id=current_user.id,
            request=req,
        )
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "LAST_ADMIN_ROLE_CHANGE_BLOCKED",
                    "message": error_message,
                }
            )

    # RBAC Integration: Convert permission_ids to legacy booleans if explicitly provided
    # If permission_ids is None, skip this block to preserve existing permissions
    if request.permission_ids is not None:
        from sqlalchemy import text

        # FIX: Don't reset ALL permissions to False - instead, initialize with role defaults
        # This ensures role-based permissions (like billing_manager's billing access) are preserved
        role_str = request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else "recruiter"
        role_str = role_str.lower()

        # Initialize permissions based on role defaults (including granular permissions)
        if role_str == "billing_manager":
            # Billing Manager defaults - preserve billing permissions
            # Legacy
            request.can_create_jd = False
            request.can_manage_jd = False
            request.can_upload_resumes = False
            request.can_view_resumes = False
            request.can_access_internal_db = False
            request.can_create_assessments = False
            request.can_view_analytics = True
            request.can_manage_settings = False
            request.can_manage_users = False
            request.can_manage_roles = False
            request.can_view_billing = True
            request.can_view_invoices = True
            request.can_view_usage = True
            # Granular
            request.can_view_jd = False
            request.can_update_jd = False
            request.can_delete_jd = False
            request.can_update_resumes = False
            request.can_delete_resumes = False
            request.can_view_assessments = False
            request.can_update_assessments = False
            request.can_delete_assessments = False
            request.can_view_settings = False
            request.can_update_settings = False
            request.can_view_users = False
            request.can_create_users = False
            request.can_update_users = False
            request.can_delete_users = False
            request.can_view_roles = False
            request.can_create_roles = False
            request.can_update_roles = False
            request.can_delete_roles = False
            request.can_manage_billing = False

        elif role_str == "tenant_admin" or role_str == "admin":
            # Admin gets all permissions
            # Legacy
            request.can_create_jd = True
            request.can_manage_jd = True
            request.can_upload_resumes = True
            request.can_view_resumes = True
            request.can_access_internal_db = True
            request.can_create_assessments = True
            request.can_view_analytics = True
            request.can_manage_settings = True
            request.can_manage_users = True
            request.can_manage_roles = True
            request.can_view_billing = True
            request.can_view_invoices = True
            request.can_view_usage = True
            # Granular
            request.can_view_jd = True
            request.can_update_jd = True
            request.can_delete_jd = True
            request.can_update_resumes = True
            request.can_delete_resumes = True
            request.can_view_assessments = True
            request.can_update_assessments = True
            request.can_delete_assessments = True
            request.can_view_settings = True
            request.can_update_settings = True
            request.can_view_users = True
            request.can_create_users = True
            request.can_update_users = True
            request.can_delete_users = True
            request.can_view_roles = True
            request.can_create_roles = True
            request.can_update_roles = True
            request.can_delete_roles = True
            request.can_manage_billing = True

        else:
            # For other roles (recruiter, viewer, standard_user), reset to False
            # These roles don't have implicit permissions that need preserving
            # Legacy
            request.can_create_jd = False
            request.can_manage_jd = False
            request.can_upload_resumes = False
            request.can_view_resumes = False
            request.can_access_internal_db = False
            request.can_create_assessments = False
            request.can_view_analytics = False
            request.can_manage_settings = False
            request.can_manage_users = False
            request.can_manage_roles = False
            request.can_view_billing = False
            request.can_view_invoices = False
            request.can_view_usage = False
            # Granular
            request.can_view_jd = False
            request.can_update_jd = False
            request.can_delete_jd = False
            request.can_update_resumes = False
            request.can_delete_resumes = False
            request.can_view_assessments = False
            request.can_update_assessments = False
            request.can_delete_assessments = False
            request.can_view_settings = False
            request.can_update_settings = False
            request.can_view_users = False
            request.can_create_users = False
            request.can_update_users = False
            request.can_delete_users = False
            request.can_view_roles = False
            request.can_create_roles = False
            request.can_update_roles = False
            request.can_delete_roles = False
            request.can_manage_billing = False

        # Fetch permission codes for the selected permission IDs
        permissions = []
        try:
            result = await db.execute(
                text("SELECT id, code FROM permissions WHERE id = ANY(:perm_ids)"),
                {"perm_ids": request.permission_ids}
            )
            permissions = result.fetchall()
        except Exception as e:
            print(f"[DEBUG] Error fetching permission codes: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

        # Map RBAC permissions to GRANULAR booleans (these ADD to role defaults, not replace)
        for perm_id, perm_code in permissions:
            # ========== Job Descriptions ==========
            if perm_code == 'jd:create':
                request.can_create_jd = True
            elif perm_code == 'jd:read':
                request.can_view_jd = True
            elif perm_code == 'jd:update':
                request.can_update_jd = True
            elif perm_code == 'jd:delete':
                request.can_delete_jd = True

            # ========== Resumes ==========
            elif perm_code == 'resumes:create' or perm_code == 'resumes:upload':
                request.can_create_resumes = True
                request.can_upload_resumes = True
            elif perm_code == 'resumes:read':
                request.can_view_resumes_granular = True
                request.can_view_resumes = True
            elif perm_code == 'resumes:update':
                request.can_update_resumes = True
            elif perm_code == 'resumes:delete':
                request.can_delete_resumes = True

            # ========== Internal Database ==========
            elif perm_code == 'internal_db:read':
                request.can_view_internal_db = True
            elif perm_code == 'internal_db:create':
                request.can_create_internal_db = True
            elif perm_code == 'internal_db:update':
                request.can_update_internal_db = True
            elif perm_code == 'internal_db:delete':
                request.can_delete_internal_db = True

            # ========== Assessments ==========
            elif perm_code == 'assessments:create':
                request.can_create_assessments = True
            elif perm_code == 'assessments:read':
                request.can_view_assessments = True
            elif perm_code == 'assessments:update':
                request.can_update_assessments = True
            elif perm_code == 'assessments:delete':
                request.can_delete_assessments = True

            # ========== Analytics ==========
            elif perm_code == 'analytics:read':
                request.can_view_analytics_granular = True
                request.can_view_analytics = True
            elif perm_code == 'analytics:export':
                request.can_export_analytics = True
            elif perm_code.startswith('analytics:'):
                request.can_view_analytics = True

            # ========== Settings ==========
            elif perm_code == 'settings:read':
                request.can_view_settings = True
            elif perm_code == 'settings:update':
                request.can_update_settings = True
            elif perm_code == 'settings:delete':
                request.can_delete_settings = True
            elif perm_code == 'settings:manage':
                request.can_view_settings = True
                request.can_update_settings = True
                request.can_delete_settings = True

            # ========== Users (GRANULAR) ==========
            elif perm_code == 'users:read':
                request.can_view_users = True
            elif perm_code == 'users:create':
                request.can_create_users = True
            elif perm_code == 'users:update':
                request.can_update_users = True
            elif perm_code == 'users:delete':
                request.can_delete_users = True
            elif perm_code == 'users:manage':
                request.can_view_users = True
                request.can_create_users = True
                request.can_update_users = True
                request.can_delete_users = True

            # ========== Roles (GRANULAR) ==========
            elif perm_code == 'roles:read':
                request.can_view_roles = True
            elif perm_code == 'roles:create':
                request.can_create_roles = True
            elif perm_code == 'roles:update':
                request.can_update_roles = True
            elif perm_code == 'roles:delete':
                request.can_delete_roles = True
            elif perm_code == 'roles:manage':
                request.can_view_roles = True
                request.can_create_roles = True
                request.can_update_roles = True
                request.can_delete_roles = True

            # ========== Billing & Subscriptions ==========
            elif perm_code == 'billing:read':
                request.can_view_billing_granular = True
                request.can_view_billing = True
            elif perm_code == 'billing:update':
                request.can_update_billing = True
            elif perm_code == 'billing:manage':
                request.can_view_billing_granular = True
                request.can_update_billing = True
                request.can_manage_billing = True
                request.can_view_billing = True

            # ========== Invoices & Payments ==========
            elif perm_code == 'invoices:read':
                request.can_view_invoices_granular = True
                request.can_view_invoices = True
            elif perm_code == 'invoices:create':
                request.can_create_invoices = True
            elif perm_code == 'invoices:update':
                request.can_update_invoices = True
            elif perm_code == 'invoices:delete':
                request.can_delete_invoices = True

            # ========== Usage & Quotas ==========
            elif perm_code == 'usage:read':
                request.can_view_usage_granular = True
                request.can_view_usage = True
            elif perm_code == 'usage:manage':
                request.can_manage_usage = True

        # ========== LEGACY PERMISSION CONSOLIDATION ==========
        # Only set legacy "manage" permissions to True if user has ALL CRUD operations
        # This ensures granular control - partial permissions don't grant "manage" access

        # Job Descriptions: Set can_manage_jd ONLY if user has ALL CRUD (create, read, update, delete)
        if request.can_create_jd and request.can_view_jd and request.can_update_jd and request.can_delete_jd:
            request.can_manage_jd = True
        # Otherwise keep whatever was set by role defaults (don't override)

        # Users: Set can_manage_users ONLY if user has ALL CRUD
        if request.can_view_users and request.can_create_users and request.can_update_users and request.can_delete_users:
            request.can_manage_users = True
        # Otherwise keep whatever was set by role defaults

        # Roles: Set can_manage_roles ONLY if user has ALL CRUD
        if request.can_view_roles and request.can_create_roles and request.can_update_roles and request.can_delete_roles:
            request.can_manage_roles = True
        # Otherwise keep whatever was set by role defaults

        # Settings: Set can_manage_settings ONLY if user has ALL operations (read, update, delete)
        if request.can_view_settings and request.can_update_settings and request.can_delete_settings:
            request.can_manage_settings = True
        # Otherwise keep whatever was set by role defaults

        # Internal Database: Set can_access_internal_db ONLY if user has ALL CRUD
        if request.can_view_internal_db and request.can_create_internal_db and request.can_update_internal_db and request.can_delete_internal_db:
            request.can_access_internal_db = True
        # Otherwise keep whatever was set by role defaults

    # user_service already declared at the beginning of function
    user = await user_service.update_user(
        user_id=user_id,
        data=request,
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # RBAC Integration: Update user_roles if role_id is provided
    if request.role_id:
        from sqlalchemy import text
        try:
            # Delete old role assignments
            await db.execute(
                text("DELETE FROM user_roles WHERE user_id = :user_id"),
                {"user_id": user_id}
            )
            # Insert new role assignment
            await db.execute(
                text("""
                    INSERT INTO user_roles (user_id, role_id, assigned_at, is_active)
                    VALUES (:user_id, :role_id, NOW(), true)
                """),
                {"user_id": user_id, "role_id": request.role_id}
            )
            await db.commit()
            print(f"[DEBUG] Updated user_role assignment: user_id={user_id}, role_id={request.role_id}")
        except Exception as e:
            print(f"[DEBUG] Failed to update user_role assignment: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

    # Log to local audit trail (tenant database)
    try:
        update_data = request.model_dump(exclude_unset=True)
        if "password" in update_data:
            update_data["password"] = "***"  # Don't log password
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_UPDATE,
            entity_type="user",
            entity_id=user_id,
            details={"updated_fields": list(update_data.keys()), "email": user.get("email")},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
            auto_commit=True,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log user update: {e}")

    # Log activity (fire-and-forget, won't block or affect transaction)
    log_user_updated(
        tenant_id=current_user.tenant_id,
        admin_user_id=current_user.id,
        admin_email=current_user.email,
        updated_user_id=str(user_id),
        updated_user_email=user.get("email"),
        changes=list(update_data.keys()),
    )

    return dict_to_response(user, current_user.tenant_id)


@router.post("/{user_id}/deactivate", status_code=status.HTTP_200_OK)
async def deactivate_user_post(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_permission("can_manage_users")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Deactivate a user (soft delete) - POST method for frontend compatibility.
    RBAC02: Ensures at least one Tenant Admin remains active.
    """
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate yourself",
        )

    # RBAC02: Validate that this won't leave tenant without an admin
    is_valid, error_message = await validate_tenant_admin_deactivation(
        tenant_db=db,
        main_db=main_db,
        tenant_id=current_user.tenant_id,
        user_id=user_id,
        current_user_id=current_user.id,
        request=req,
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "LAST_ADMIN_DEACTIVATION_BLOCKED",
                "message": error_message,
            }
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

    # Notify Admin API of user deactivation (async, don't block on failure)
    try:
        await notify_admin_api_user_deleted(
            tenant_id=current_user.tenant_id,
            user_id=str(user_id),
            email=user_info.get("email") if user_info else "",
            deleted_by=current_user.email,
            reason="User deactivated by admin",
        )
    except Exception as e:
        print(f"[USER-SYNC] Failed to notify Admin API of user deactivation: {e}")

    return {"message": "User deactivated successfully"}


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_user(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("users:delete")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Deactivate a user (soft delete) - DELETE method.
    RBAC02: Ensures at least one Tenant Admin remains active.
    """
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate yourself",
        )

    # RBAC02: Validate that this won't leave tenant without an admin
    is_valid, error_message = await validate_tenant_admin_deactivation(
        tenant_db=db,
        main_db=main_db,
        tenant_id=current_user.tenant_id,
        user_id=user_id,
        current_user_id=current_user.id,
        request=req,
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "LAST_ADMIN_DEACTIVATION_BLOCKED",
                "message": error_message,
            }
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

    # Notify Admin API of user deactivation (async, don't block on failure)
    try:
        await notify_admin_api_user_deleted(
            tenant_id=current_user.tenant_id,
            user_id=str(user_id),
            email=user_info.get("email") if user_info else "",
            deleted_by=current_user.email,
            reason="User deactivated by admin",
        )
    except Exception as e:
        print(f"[USER-SYNC] Failed to notify Admin API of user deactivation: {e}")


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
    Enforces user limit based on subscription plan (RBAC01).
    """
    # RBAC01: Check user limit before activating
    await check_user_limit(
        tenant_db=db,
        main_db=main_db,
        tenant_id=current_user.tenant_id,
        current_user=current_user,
        request=req,
        action="activate",
    )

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

    # Notify Admin API of user reactivation (counts as adding a user for seats)
    try:
        role_str = user_info.get("role", "recruiter") if user_info else "recruiter"
        await notify_admin_api_user_created(
            tenant_id=current_user.tenant_id,
            user_id=str(user_id),
            email=user_info.get("email") if user_info else "",
            role=role_str,
            created_by=current_user.email,
            metadata={"reactivated": True, "name": user_info.get("full_name") if user_info else ""},
        )
    except Exception as e:
        print(f"[USER-SYNC] Failed to notify Admin API of user reactivation: {e}")

    return {"message": "User activated successfully"}
