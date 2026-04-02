"""
User Management Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text, select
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
from app.dependencies import (
    get_current_user,
    require_permission,
    require_rbac_permission,
    get_tenant_db,
    CurrentUser,
    ViewerPermissionExpansionBlockedException,
    get_client_ip,
)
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
from app.services.websocket_manager import ws_manager

router = APIRouter()

# External Admin API URL
ADMIN_API_URL = settings.ADMIN_API_URL


# ============================================
# Permission Dependency Helper
# ============================================
# Module-level cache: all permission id↔code mappings, populated once per process
_all_permissions_cache: Optional[dict] = None  # {code: id}

_KNOWN_PERMISSION_DEFINITIONS: Dict[str, Dict[str, str]] = {
    "hr_question_bank:read": {
        "name": "View HR Question Bank",
        "description": "View HR question bank",
        "module": "hr_question_bank",
        "action": "read",
    },
    "hr_question_bank:create": {
        "name": "Create HR Question",
        "description": "Create HR question bank entries",
        "module": "hr_question_bank",
        "action": "create",
    },
    "hr_question_bank:update": {
        "name": "Update HR Question",
        "description": "Update HR question bank entries",
        "module": "hr_question_bank",
        "action": "update",
    },
    "hr_question_bank:delete": {
        "name": "Delete HR Question",
        "description": "Delete HR question bank entries",
        "module": "hr_question_bank",
        "action": "delete",
    },
    "ai_interviews:run": {
        "name": "Run AI Interviews",
        "description": "Legacy AI interview feature access",
        "module": "ai_interview",
        "action": "run",
    },
    "ai_interview:read": {
        "name": "View AI Interviews",
        "description": "View AI interview configurations and details",
        "module": "ai_interview",
        "action": "read",
    },
    "ai_interview:create": {
        "name": "Create AI Interviews",
        "description": "Create AI interview configurations",
        "module": "ai_interview",
        "action": "create",
    },
    "ai_interview:update": {
        "name": "Update AI Interviews",
        "description": "Edit AI interview configurations",
        "module": "ai_interview",
        "action": "update",
    },
    "ai_interview:share": {
        "name": "Share AI Interviews",
        "description": "Share AI interview links",
        "module": "ai_interview",
        "action": "share",
    },
    "ai_interview:invite": {
        "name": "Invite to AI Interviews",
        "description": "Invite candidates to AI interviews",
        "module": "ai_interview",
        "action": "invite",
    },
    "ai_interview:publish": {
        "name": "Publish AI Interviews",
        "description": "Publish AI interview configurations",
        "module": "ai_interview",
        "action": "publish",
    },
    "ai_interview:archive": {
        "name": "Archive AI Interviews",
        "description": "Archive AI interview configurations",
        "module": "ai_interview",
        "action": "archive",
    },
    "ai_interview:delete": {
        "name": "Delete AI Interviews",
        "description": "Delete AI interview configurations",
        "module": "ai_interview",
        "action": "delete",
    },
}


async def _get_all_permissions_cached(db: AsyncSession) -> dict:
    """Returns {code: id} for all permissions. Fetches from DB once then caches."""
    global _all_permissions_cache
    if _all_permissions_cache is None:
        from sqlalchemy import text as _text
        result = await db.execute(_text("SELECT id, code FROM permissions"))
        _all_permissions_cache = {row[1]: row[0] for row in result.fetchall()}
        print(f"[PERM CACHE] Cached {len(_all_permissions_cache)} permission code→id mappings")
    return _all_permissions_cache


async def _ensure_known_permissions_exist(db: AsyncSession, permission_codes: List[str]) -> None:
    """Backfill newer RBAC permission rows for tenants that missed a seed/migration."""
    global _all_permissions_cache

    requested_known = [code for code in permission_codes if code in _KNOWN_PERMISSION_DEFINITIONS]
    if not requested_known:
        return

    existing_result = await db.execute(
        text("SELECT code FROM permissions WHERE code = ANY(:codes)"),
        {"codes": requested_known}
    )
    existing_codes = {row[0] for row in existing_result.fetchall()}
    missing_codes = [code for code in requested_known if code not in existing_codes]
    if not missing_codes:
        return

    print(f"[PERMISSION BACKFILL] Missing known permissions detected: {missing_codes}")
    for code in missing_codes:
        meta = _KNOWN_PERMISSION_DEFINITIONS[code]
        await db.execute(
            text("""
                INSERT INTO permissions (code, name, description, module, action, is_system)
                SELECT :insert_code, :insert_name, :insert_description, :insert_module, :insert_action, TRUE
                WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE code = :exists_code)
            """),
            {
                "insert_code": code,
                "insert_name": meta["name"],
                "insert_description": meta["description"],
                "insert_module": meta["module"],
                "insert_action": meta["action"],
                "exists_code": code,
            }
        )

    await db.commit()
    _all_permissions_cache = None
    print(f"[PERMISSION BACKFILL] Inserted missing permissions: {missing_codes}")


async def _resolve_permission_ids_from_codes(db: AsyncSession, permission_codes: List[str]) -> List[int]:
    """Resolve permission codes to IDs, backfilling known newer codes when needed."""
    if not permission_codes:
        return []

    deduped_codes = list(dict.fromkeys(permission_codes))
    await _ensure_known_permissions_exist(db, deduped_codes)
    result = await db.execute(
        text("SELECT id, code FROM permissions WHERE code = ANY(:codes)"),
        {"codes": deduped_codes}
    )
    id_by_code = {row[1]: row[0] for row in result.fetchall()}
    missing_codes = [code for code in deduped_codes if code not in id_by_code]
    if missing_codes:
        print(f"[PERMISSION RESOLVE] Unresolved permission codes: {missing_codes}")
    return [id_by_code[code] for code in deduped_codes if code in id_by_code]


async def apply_permission_dependencies(permission_ids: List[int], db: AsyncSession) -> List[int]:
    """
    Apply automatic permission dependencies based on business rules.

    Rules:
    1. Resume Scoring enabled → Auto-enable Resume Upload + Resume Database Access
    2. Resume Database Access enabled → Auto-enable My Resumes (view own uploads)
    3. Internal DB access grants Resume viewing

    Args:
        permission_ids: List of permission IDs selected by user
        db: Database session

    Returns:
        Extended list of permission IDs with dependencies included
    """
    from sqlalchemy import text

    if not permission_ids:
        return permission_ids

    # Convert to set for efficient lookup and modification
    perm_set = set(permission_ids)

    try:
        # Use cached permission mappings — avoids two DB queries per call
        all_code_to_id = await _get_all_permissions_cached(db)
        id_to_code = {v: k for k, v in all_code_to_id.items()}
        code_to_id = {code: id for id, code in id_to_code.items() if id in perm_set}

        # Track which permissions were originally selected (only codes for selected IDs)
        selected_codes = {id_to_code[id] for id in perm_set if id in id_to_code}

        # Rule 1: Resume Scoring → Resume Upload + Resume Database Access
        # Note: Resume scoring is handled via can_run_scoring boolean field
        # This rule will be applied when that boolean is set

        # Rule 2: Resume Database Access → My Resumes (own uploads)
        if 'internal_db:read' in selected_codes:
            # Auto-enable resumes:read (view own uploaded resumes)
            if 'resumes:read' in all_code_to_id:
                perm_set.add(all_code_to_id['resumes:read'])
                print(f"[PERMISSION DEPENDENCY] internal_db:read → auto-enabled resumes:read (My Resumes)")

        # Rule 3: Internal DB Create → needs Internal DB Read
        if 'internal_db:create' in selected_codes:
            if 'internal_db:read' in all_code_to_id:
                perm_set.add(all_code_to_id['internal_db:read'])
                print(f"[PERMISSION DEPENDENCY] internal_db:create → auto-enabled internal_db:read")

        # Rule 4: Internal DB Delete → needs Internal DB Read
        if 'internal_db:delete' in selected_codes:
            if 'internal_db:read' in all_code_to_id:
                perm_set.add(all_code_to_id['internal_db:read'])
                print(f"[PERMISSION DEPENDENCY] internal_db:delete → auto-enabled internal_db:read")

        # Rule 5: Resume Update → needs Resume Read
        if 'resumes:update' in selected_codes:
            if 'resumes:read' in all_code_to_id:
                perm_set.add(all_code_to_id['resumes:read'])
                print(f"[PERMISSION DEPENDENCY] resumes:update → auto-enabled resumes:read")

        # Rule 6: Resume Delete → needs Resume Read
        if 'resumes:delete' in selected_codes:
            if 'resumes:read' in all_code_to_id:
                perm_set.add(all_code_to_id['resumes:read'])
                print(f"[PERMISSION DEPENDENCY] resumes:delete → auto-enabled resumes:read")

        # Rule 7: JD Update → needs JD Read
        if 'jd:update' in selected_codes:
            if 'jd:read' in all_code_to_id:
                perm_set.add(all_code_to_id['jd:read'])
                print(f"[PERMISSION DEPENDENCY] jd:update → auto-enabled jd:read")

        # Rule 8: JD Delete → needs JD Read
        if 'jd:delete' in selected_codes:
            if 'jd:read' in all_code_to_id:
                perm_set.add(all_code_to_id['jd:read'])
                print(f"[PERMISSION DEPENDENCY] jd:delete → auto-enabled jd:read")

        # Rule 9: Assessment Update → needs Assessment Read
        if 'assessments:update' in selected_codes:
            if 'assessments:read' in all_code_to_id:
                perm_set.add(all_code_to_id['assessments:read'])
                print(f"[PERMISSION DEPENDENCY] assessments:update → auto-enabled assessments:read")

        # Rule 10: Assessment Delete → needs Assessment Read
        if 'assessments:delete' in selected_codes:
            if 'assessments:read' in all_code_to_id:
                perm_set.add(all_code_to_id['assessments:read'])
                print(f"[PERMISSION DEPENDENCY] assessments:delete → auto-enabled assessments:read")

        return list(perm_set)

    except Exception as e:
        print(f"[PERMISSION DEPENDENCY] Error applying dependencies: {e}")
        # Return original list if dependency resolution fails
        return permission_ids


# ============================================
# Email Validation for Multi-Tenant Users
# ============================================

@router.get("/check-email/{email}", status_code=status.HTTP_200_OK)
async def check_email_availability(
    email: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if the email address is already registered in this tenant.
    Any email domain is accepted.
    """
    if "@" not in email:
        return {"available": False, "error": "Invalid email format"}

    try:
        from app.services.tenant_user import TenantUserService
        user_service = TenantUserService(db)
        existing = await user_service.get_user_by_email(email)
        if existing:
            return {"available": False, "error": "This email is already registered"}
    except Exception as e:
        print(f"[CHECK-EMAIL] Error checking email availability: {e}")
        return {"available": True, "error": None}  # fail open - don't block user creation

    return {"available": True, "error": None}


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
    force_sync: bool = False,
) -> Dict[str, Any]:
    """
    Record user creation in Admin API via /external/usage/record.
    This increments the max_seats usage count by 1.

    Uses the single source of truth endpoint: PUT /external/usage/record
    """
    if not ADMIN_API_URL:
        print("[USER-SYNC] Admin API URL not configured, skipping user created notification")
        return None

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            # Use /external/usage/record to increment max_seats count by 1
            payload = {
                "tenant_id": str(tenant_id),
                "quota_type": "max_seats",
                "amount": 1,  # Increment by 1 for new user
                "operation_type": "user_created",
                "metadata": {
                    "user_id": str(user_id),
                    "email": email,
                    "role": role,
                    "created_by": created_by,
                    **(metadata or {}),
                }
            }

            print(f"[USER-SYNC] Recording user creation via /external/usage/record: {email}")
            response = await client.put(
                f"{ADMIN_API_URL}/external/usage/record",
                json=payload,
            )

            if response.status_code == 200:
                result = response.json()
                print(f"[USER-SYNC] User creation recorded successfully: {result}")
                return result
            elif response.status_code == 402:
                # Quota exceeded
                error_data = response.json()
                print(f"[USER-SYNC] User limit exceeded: {error_data}")
                return {"error": "USER_LIMIT_EXCEEDED", "detail": error_data}
            else:
                print(f"[USER-SYNC] Admin API returned {response.status_code}: {response.text}")
                return None

    except Exception as e:
        print(f"[USER-SYNC] Error recording user creation: {e}")
        return None


async def notify_admin_api_user_deleted(
    tenant_id: UUID,
    user_id: str,
    email: str,
    deleted_by: str,
    reason: str = None,
) -> Dict[str, Any]:
    """
    Record user deletion in Admin API via /external/usage/record.
    This decrements the max_seats usage count by 1.

    Uses the single source of truth endpoint: PUT /external/usage/record
    """
    if not ADMIN_API_URL:
        print("[USER-SYNC] Admin API URL not configured, skipping user deleted notification")
        return None

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            # Use /external/usage/record to decrement max_seats count by 1
            payload = {
                "tenant_id": str(tenant_id),
                "quota_type": "max_seats",
                "amount": -1,  # Decrement by 1 for deleted user
                "operation_type": "user_deleted",
                "metadata": {
                    "user_id": str(user_id),
                    "email": email,
                    "deleted_by": deleted_by,
                    "reason": reason or "User deactivated",
                }
            }

            print(f"[USER-SYNC] Recording user deletion via /external/usage/record: {email}")
            response = await client.put(
                f"{ADMIN_API_URL}/external/usage/record",
                json=payload,
            )

            if response.status_code == 200:
                result = response.json()
                print(f"[USER-SYNC] User deletion recorded successfully: {result}")
                return result
            else:
                print(f"[USER-SYNC] Admin API returned {response.status_code}: {response.text}")
                return None

    except Exception as e:
        print(f"[USER-SYNC] Error recording user deletion: {e}")
        return None


async def set_admin_api_user_count(tenant_id: UUID, count: int, reason: str = "sync") -> Dict[str, Any]:
    """
    Set user count directly on Admin API for sync purposes.
    POST /api/v1/external/users/{tenant_id}/users/set-count

    This endpoint should bypass limit checks and set the count directly.
    Used for reconciliation when local DB has more users than Admin API knows about.
    """
    if not ADMIN_API_URL:
        print("[USER-SYNC] Admin API URL not configured, skipping set count")
        return None

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            payload = {
                "count": count,
                "reason": reason,
            }

            print(f"[USER-SYNC] Setting Admin API user count to {count} for tenant {tenant_id}")
            response = await client.post(
                f"{ADMIN_API_URL}/external/users/{tenant_id}/users/set-count",
                json=payload,
            )

            if response.status_code == 200:
                result = response.json()
                print(f"[USER-SYNC] User count set successfully: {result}")
                return result
            else:
                print(f"[USER-SYNC] Admin API set-count returned {response.status_code}: {response.text}")
                return None

    except Exception as e:
        print(f"[USER-SYNC] Error setting Admin API user count: {e}")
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
    Get current user count and maximum allowed users from /quota-status API.
    The Admin API /quota-status endpoint is the SINGLE SOURCE OF TRUTH for quota data
    including subscription limits, used counts, and addon credits.
    Returns {"current": int, "max": int, "plan_name": str, "remaining": int, "is_unlimited": bool}
    """
    # Defaults - fallback to local count + unlimited if API fails
    max_seats = -1
    plan_name = "Unknown"
    is_unlimited = False
    active_count = 0
    remaining = -1
    api_success = False

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            # Call Control Plane API /quota-status - single source of truth
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status"
            )

            if response.status_code == 200:
                data = response.json()
                quota_data = data.get("data", data)
                quotas = quota_data.get("quotas", {})

                print(f"[USER-LIMITS] Control Plane /quota-status response for tenant {tenant_id}: quotas keys={list(quotas.keys())}")

                if "max_seats" in quotas:
                    seats_quota = quotas["max_seats"]
                    subscription = seats_quota.get("subscription", {})
                    addon = seats_quota.get("addon", {})

                    # Get subscription limit
                    raw_limit = subscription.get("limit", -1)
                    is_unlimited = raw_limit == "unlimited" or raw_limit == -1

                    if is_unlimited:
                        sub_limit = -1
                    elif isinstance(raw_limit, (int, float)):
                        sub_limit = int(raw_limit)
                    elif isinstance(raw_limit, str) and raw_limit.isdigit():
                        sub_limit = int(raw_limit)
                    else:
                        sub_limit = -1

                    # Get addon purchased seats
                    addon_purchased = addon.get("total_purchased", 0)
                    if isinstance(addon_purchased, str) and addon_purchased.isdigit():
                        addon_purchased = int(addon_purchased)
                    elif not isinstance(addon_purchased, (int, float)):
                        addon_purchased = 0

                    # Total max = subscription limit + addon purchased
                    max_seats = -1 if is_unlimited else sub_limit + int(addon_purchased)

                    # Get used count from API (source of truth)
                    api_used = subscription.get("used", 0)
                    if isinstance(api_used, str) and api_used.isdigit():
                        api_used = int(api_used)
                    elif isinstance(api_used, (int, float)):
                        api_used = int(api_used)
                    else:
                        api_used = 0
                    active_count = api_used

                    # Get total_remaining from API (accounts for subscription + addon)
                    total_remaining = seats_quota.get("total_remaining")
                    if total_remaining is not None:
                        if isinstance(total_remaining, str) and total_remaining.lower() == "unlimited":
                            remaining = -1
                        elif isinstance(total_remaining, (int, float)):
                            remaining = int(total_remaining)
                        elif isinstance(total_remaining, str) and total_remaining.lstrip('-').isdigit():
                            remaining = int(total_remaining)
                        else:
                            remaining = max(0, max_seats - active_count) if max_seats != -1 else -1
                    else:
                        remaining = max(0, max_seats - active_count) if max_seats != -1 else -1

                    api_success = True
                    print(f"[USER-LIMITS] /quota-status: used={active_count}, sub_limit={sub_limit}, addon={addon_purchased}, max_seats={max_seats}, remaining={remaining}, unlimited={is_unlimited}")

                else:
                    print(f"[USER-LIMITS] No max_seats in quotas. Keys: {list(quotas.keys())}")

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

    # Fallback to local DB count if API failed
    if not api_success:
        print(f"[USER-LIMITS] API unavailable, falling back to local DB count for tenant {tenant_id}")
        try:
            result = await tenant_db.execute(
                text("SELECT COUNT(*) FROM users WHERE is_active = true")
            )
            active_count = result.scalar() or 0
        except Exception as e:
            print(f"[USER-LIMITS] Error getting local active user count: {e}")
            await tenant_db.rollback()
            active_count = 0
        remaining = max(0, max_seats - active_count) if max_seats != -1 else -1

    return {
        "current": active_count,
        "max": max_seats,
        "plan_name": plan_name,
        "remaining": remaining if max_seats != -1 else -1,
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

    # For activate/deactivate actions, ALWAYS use local DB count (source of truth)
    # The Admin API count might be stale due to async updates or network issues
    if action in ["activate", "deactivate"]:
        try:
            result = await tenant_db.execute(
                text("SELECT COUNT(*) FROM users WHERE is_active = true")
            )
            local_active_count = result.scalar() or 0
            print(f"[USER-LIMITS] Using LOCAL count for {action}: {local_active_count} active users")
            current_count = local_active_count
        except Exception as e:
            print(f"[USER-LIMITS] Error getting local count, falling back to API count: {e}")
            current_count = limits["current"]
    else:
        current_count = limits["current"]

    max_users = limits["max"]

    # Calculate percentage used
    percentage_used = int((current_count / max_users) * 100) if max_users > 0 else 0

    # Check if limit would be exceeded by adding one more user
    if current_count >= max_users:
        # Log audit for limit exceeded
        try:
            await log_audit(
                db=tenant_db,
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
                    "balance_before": limits.get("remaining", 0),
                    "balance_after": limits.get("remaining", 0),
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                units_consumed=0,
                unit_type="max_seats",
                actor_role=current_user.role,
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

        # Calculate how many users need to be deactivated
        users_to_deactivate = current_count - max_users

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "USER_LIMIT_EXCEEDED",
                "message": f"Your plan allows a maximum of {max_users} users. You currently have {current_count} active users.",
                "current_users": current_count,
                "max_users": max_users,
                "plan_name": limits["plan_name"],
                "action_required": f"Deactivate {users_to_deactivate} user(s) or upgrade your plan to add more team members.",
                "users_to_deactivate": users_to_deactivate,
            }
        )

    # Check if approaching limit (80%) and send warning
    if percentage_used >= 80 and action == "create":
        try:
            # Log approaching limit
            await log_audit(
                db=tenant_db,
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
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                actor_role=current_user.role,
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
    """Convert user dict to UserResponse-compatible dict - reads from permissions JSONB column"""

    # Get role (no normalization - keep as-is)
    role_str = (user.get("role") or "recruiter").lower()

    # Get display name for role
    from app.utils.role_utils import get_role_display_name
    role_display = get_role_display_name(role_str)

    # Get permissions from JSONB column OR fallback to boolean columns
    permissions_json = user.get("permissions", {})
    if isinstance(permissions_json, str):
        import json
        try:
            permissions_json = json.loads(permissions_json)
        except:
            permissions_json = {}

    # Helper function to safely get boolean value - check JSONB first, then column
    def get_bool(key: str) -> bool:
        # First check permissions JSONB column
        if key in permissions_json:
            val = permissions_json[key]
            return bool(val) if val is not None else False
        # Fallback to boolean column
        val = user.get(key)
        return bool(val) if val is not None else False

    return {
        "id": user.get("id"),
        "user_display_id": user.get("user_display_id"),
        "tenant_id": tenant_id,
        "email": user.get("email"),
        "name": user.get("full_name") or user.get("email"),
        "role": role_str,
        "role_display": role_display,
        "phone": user.get("phone"),
        "avatar_url": user.get("avatar_url"),
        "is_active": user.get("is_active", True),
        "permissions": {
            # JD permissions - from boolean columns
            "can_create_jd": get_bool('can_create_jd'),
            "can_view_jd": get_bool('can_view_jd'),
            "can_update_jd": get_bool('can_update_jd'),
            "can_delete_jd": get_bool('can_delete_jd'),
            # Legacy fields for backward compatibility
            "can_manage_jd": get_bool('can_update_jd') or get_bool('can_delete_jd'),

            # Resumes permissions - from boolean columns
            "can_create_resumes": get_bool('can_create_resumes'),
            "can_view_resumes": get_bool('can_view_resumes'),
            "can_view_resumes_granular": get_bool('can_view_resumes'),
            "can_update_resumes": get_bool('can_update_resumes'),
            "can_delete_resumes": get_bool('can_delete_resumes'),
            # Legacy field for backward compatibility
            "can_upload_resumes": get_bool('can_create_resumes'),

            # Users permissions - from boolean columns
            "can_create_users": get_bool('can_create_users'),
            "can_view_users": get_bool('can_view_users'),
            "can_update_users": get_bool('can_update_users'),
            "can_delete_users": get_bool('can_delete_users'),
            # Legacy field for backward compatibility
            "can_manage_users": get_bool('can_create_users') or get_bool('can_update_users') or get_bool('can_delete_users'),

            # Assessments permissions - from boolean columns
            "can_create_assessments": get_bool('can_create_assessments'),
            "can_view_assessments": get_bool('can_view_assessments'),
            "can_update_assessments": get_bool('can_update_assessments'),
            "can_delete_assessments": get_bool('can_delete_assessments'),
            "can_download_assessment_pdf": get_bool('can_download_assessment_pdf'),
            "can_view_hr_question_bank": get_bool('can_view_hr_question_bank'),
            "can_create_hr_question_bank": get_bool('can_create_hr_question_bank'),
            "can_update_hr_question_bank": get_bool('can_update_hr_question_bank'),
            "can_delete_hr_question_bank": get_bool('can_delete_hr_question_bank'),

            # Roles permissions - from boolean columns
            "can_create_roles": get_bool('can_create_roles'),
            "can_view_roles": get_bool('can_view_roles'),
            "can_update_roles": get_bool('can_update_roles'),
            "can_delete_roles": get_bool('can_delete_roles'),
            # Legacy field for backward compatibility
            "can_manage_roles": get_bool('can_create_roles') or get_bool('can_update_roles') or get_bool('can_delete_roles'),

            # Settings permissions - from boolean columns
            "can_view_settings": get_bool('can_view_settings'),
            "can_update_settings": get_bool('can_update_settings'),
            "can_delete_settings": get_bool('can_delete_settings'),
            # Legacy field for backward compatibility
            "can_manage_settings": get_bool('can_manage_settings'),

            # Analytics permissions - from boolean columns
            "can_view_analytics_granular": get_bool('can_view_analytics_granular'),
            "can_export_analytics": get_bool('can_export_analytics'),
            # Legacy field for backward compatibility
            "can_view_analytics": get_bool('can_view_analytics_granular'),

            # Billing permissions - from boolean columns
            "can_view_billing_granular": get_bool('can_view_billing_granular'),
            "can_update_billing": get_bool('can_update_billing'),
            # Legacy fields for backward compatibility
            "can_view_billing": get_bool('can_view_billing_granular'),
            "can_manage_billing": get_bool('can_update_billing'),

            # Invoices permissions - from boolean columns
            "can_create_invoices": get_bool('can_create_invoices'),
            "can_view_invoices_granular": get_bool('can_view_invoices_granular'),
            "can_update_invoices": get_bool('can_update_invoices'),
            "can_delete_invoices": get_bool('can_delete_invoices'),
            # Legacy field for backward compatibility
            "can_view_invoices": get_bool('can_view_invoices_granular'),

            # Usage permissions - from boolean columns
            "can_view_usage_granular": get_bool('can_view_usage_granular'),
            "can_manage_usage": get_bool('can_manage_usage'),
            # Legacy field for backward compatibility
            "can_view_usage": get_bool('can_view_usage_granular'),

            # Internal DB permissions - from boolean columns
            "can_view_internal_db": get_bool('can_view_internal_db'),
            "can_create_internal_db": get_bool('can_create_internal_db'),
            "can_update_internal_db": get_bool('can_update_internal_db'),
            "can_delete_internal_db": get_bool('can_delete_internal_db'),
            # Legacy field for backward compatibility
            "can_access_internal_db": get_bool('can_access_internal_db'),

            # Feature Flags - from boolean columns
            "can_view_scoring": get_bool('can_view_scoring'),
            "can_run_scoring": get_bool('can_run_scoring'),
            "can_run_ai_interviews": get_bool('can_run_ai_interviews'),
            "can_view_ai_interviews": get_bool('can_view_ai_interviews'),
            "can_create_ai_interviews": get_bool('can_create_ai_interviews'),
            "can_update_ai_interviews": get_bool('can_update_ai_interviews'),
            "can_share_ai_interviews": get_bool('can_share_ai_interviews'),
            "can_invite_ai_interviews": get_bool('can_invite_ai_interviews'),
            "can_publish_ai_interviews": get_bool('can_publish_ai_interviews'),
            "can_archive_ai_interviews": get_bool('can_archive_ai_interviews'),
            "can_delete_ai_interviews": get_bool('can_delete_ai_interviews'),
            "can_view_ai_match": get_bool('can_view_ai_match'),
            "can_run_ai_match": get_bool('can_run_ai_match'),
            "can_bulk_operations": get_bool('can_bulk_operations'),
            "can_export": get_bool('can_export'),
            "can_api_access": get_bool('can_api_access'),

            # Granular billing section view permissions
            "can_view_current_plan": get_bool('can_view_current_plan'),
            "can_view_payment_methods": get_bool('can_view_payment_methods'),
            "can_view_billing_history": get_bool('can_view_billing_history'),
            "can_view_refund_history": get_bool('can_view_refund_history'),
            "can_view_dispute_history": get_bool('can_view_dispute_history'),

            # Granular settings section view permissions
            "can_view_general_settings": get_bool('can_view_general_settings'),
            "can_view_permissions_roles": get_bool('can_view_permissions_roles'),
            "can_view_api_management": get_bool('can_view_api_management'),
            "can_view_branding": get_bool('can_view_branding'),
            "can_view_security_settings": get_bool('can_view_security_settings'),

            # Granular Action Permissions — Billing
            "can_upgrade_plan": get_bool('can_upgrade_plan'),
            "can_export_usage": get_bool('can_export_usage'),
            "can_add_payment_method": get_bool('can_add_payment_method'),
            "can_edit_payment_method": get_bool('can_edit_payment_method'),
            "can_delete_payment_method": get_bool('can_delete_payment_method'),

            # Granular Action Permissions — Settings
            "can_manage_permissions_roles": get_bool('can_manage_permissions_roles'),
            "can_manage_api_management": get_bool('can_manage_api_management'),
            "can_manage_branding": get_bool('can_manage_branding'),
            "can_manage_security_settings": get_bool('can_manage_security_settings'),

            # Teams
            "can_view_teams": get_bool('can_view_teams'),
            "can_create_teams": get_bool('can_create_teams'),
            "can_update_teams": get_bool('can_update_teams'),
            "can_delete_teams": get_bool('can_delete_teams'),
            "can_view_team_usage": get_bool('can_view_team_usage'),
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
        "assessments:download_pdf": "can_download_assessment_pdf",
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

    Architecture:
    - Local DB is source of truth for current_users (accurate count)
    - Admin API is source of truth for max_seats (quota/limit)
    """
    # Always get current user count from local DB for accuracy
    try:
        result = await db.execute(
            text("SELECT COUNT(*) FROM users WHERE is_active = true")
        )
        current_users = result.scalar() or 0
    except Exception as e:
        print(f"[DEBUG] Error getting local user count: {e}")
        current_users = 0

    # Get max_seats from Admin API quota-status (includes subscription + addon credits)
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{current_user.tenant_id}/quota-status"
            )
            if response.status_code == 200:
                quota_data = response.json()
                api_data = quota_data.get("data", quota_data)

                # Get max_seats quota which includes subscription + addon
                max_seats_quota = api_data.get("quotas", {}).get("max_seats", {})
                subscription = max_seats_quota.get("subscription", {})
                addon = max_seats_quota.get("addon", {})

                # Subscription limit
                sub_limit = subscription.get("limit", 0)
                # Addon purchased
                addon_purchased = addon.get("total_purchased", 0)

                # Total max = subscription limit + addon purchased
                max_users = sub_limit + addon_purchased if sub_limit != -1 else -1

                # Total remaining from API (subscription remaining + addon remaining)
                total_remaining = max_seats_quota.get("total_remaining", 0)
                if isinstance(total_remaining, str) and total_remaining.lower() == "unlimited":
                    total_remaining = -1

                plan_name = api_data.get("plan_name", "Unknown")
                is_unlimited = max_users == -1 or sub_limit == -1

                print(f"[LIMITS] Quota: sub_limit={sub_limit}, addon_purchased={addon_purchased}, max_users={max_users}, current={current_users}, remaining={total_remaining}")

                # Use total_remaining from API as it accounts for addon credits
                remaining = total_remaining if not is_unlimited else -1

                if is_unlimited:
                    percentage_used = 0
                    status_level = "healthy"
                else:
                    percentage_used = int((current_users / max_users) * 100) if max_users > 0 else 0
                    if percentage_used >= 100:
                        status_level = "exceeded"
                    elif percentage_used >= 80:
                        status_level = "warning"
                    else:
                        status_level = "healthy"

                return {
                    "tenant_id": str(current_user.tenant_id),
                    "current_users": current_users,
                    "max_users": max_users if not is_unlimited else "Unlimited",
                    "available_slots": remaining if not is_unlimited else "Unlimited",
                    "remaining_seats": remaining if not is_unlimited else "Unlimited",
                    "usage_percentage": percentage_used,
                    "percentage_used": percentage_used,
                    "is_unlimited": is_unlimited,
                    "is_at_limit": not is_unlimited and current_users >= max_users,
                    "approaching_limit": not is_unlimited and percentage_used >= 80 and percentage_used < 100,
                    "plan_name": plan_name,
                    "status": status_level,
                    "can_add_users": is_unlimited or remaining > 0,
                    "source": "admin_api_quota_status",
                    "addon_seats": addon_purchased,
                }

    except Exception as e:
        print(f"[LIMITS] Error fetching from Admin API: {e}")

    # Fallback to local data when Admin API unavailable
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
            db=db,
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
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    return {
        "tenant_id": str(current_user.tenant_id),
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

    return {
        "tenant_id": str(current_user.tenant_id),
        "active_users": active_count,
    }


@router.post("/sync")
async def sync_users_with_admin_api(
    current_user: CurrentUser = Depends(require_rbac_permission("users:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Sync local users with Admin API to reconcile user counts.

    This endpoint:
    1. Gets Admin API's current max_seats usage
    2. Counts local active users from DB
    3. If mismatch, calls /external/usage/record to sync the difference
    4. Returns sync result

    Uses Admin API's /external/usage/record endpoint which is the single source of truth.
    """
    tenant_id = current_user.tenant_id
    print(f"[USER-SYNC] Starting sync for tenant: {tenant_id}")

    # 1. Get Admin API quota status to get current max_seats.used
    admin_count = 0
    max_seats = -1
    plan_name = "Unknown"

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status"
            )
            if response.status_code == 200:
                data = response.json()
                api_data = data.get("data", data)
                # Get max_seats from quotas
                max_seats_quota = api_data.get("quotas", {}).get("max_seats", {})
                admin_count = max_seats_quota.get("subscription", {}).get("used", 0)
                max_seats = max_seats_quota.get("subscription", {}).get("limit", -1)
                plan_name = api_data.get("plan_name", "Unknown")
                print(f"[USER-SYNC] Admin API quota-status: used={admin_count}, limit={max_seats}")
            else:
                print(f"[USER-SYNC] Admin API quota-status returned {response.status_code}")
    except Exception as e:
        print(f"[USER-SYNC] Error getting Admin API status: {e}")

    print(f"[USER-SYNC] Admin API reports {admin_count} users, max_seats={max_seats} for tenant {tenant_id}")

    # 2. Get local count
    try:
        result = await db.execute(text("SELECT COUNT(*) FROM users WHERE is_active = true"))
        local_count = result.scalar() or 0
        print(f"[USER-SYNC] Local DB has {local_count} active users for tenant {tenant_id}")
    except Exception as e:
        print(f"[USER-SYNC] Error getting local user count: {e}")
        return {
            "success": False,
            "error": str(e),
            "tenant_id": str(tenant_id),
            "local_count": 0,
            "admin_count": admin_count,
            "max_seats": max_seats,
            "synced": False,
        }

    # 3. If counts match, nothing to do
    if local_count == admin_count:
        print(f"[USER-SYNC] Counts already in sync for tenant {tenant_id}")
        return {
            "success": True,
            "tenant_id": str(tenant_id),
            "local_count": local_count,
            "admin_count": admin_count,
            "max_seats": max_seats,
            "plan_name": plan_name,
            "synced_users": 0,
            "synced": True,
            "message": f"Counts already in sync. Local: {local_count}, Admin: {admin_count}",
        }

    # 4. Sync using /external/usage/record
    difference = local_count - admin_count
    print(f"[USER-SYNC] Count mismatch detected. Local: {local_count}, Admin: {admin_count}, Difference: {difference}")

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            payload = {
                "tenant_id": str(tenant_id),
                "quota_type": "max_seats",
                "amount": difference,  # Positive to add, negative to subtract
                "operation_type": "user_sync",
                "metadata": {
                    "sync_reason": "data_plane_sync",
                    "local_count": local_count,
                    "admin_count_before": admin_count,
                }
            }
            print(f"[USER-SYNC] Calling /external/usage/record with payload: {payload}")

            response = await client.put(
                f"{ADMIN_API_URL}/external/usage/record",
                json=payload,
            )

            if response.status_code == 200:
                result_data = response.json()
                print(f"[USER-SYNC] Successfully synced via /external/usage/record: {result_data}")
                return {
                    "success": True,
                    "tenant_id": str(tenant_id),
                    "local_count": local_count,
                    "admin_count": local_count,  # Now synced
                    "max_seats": max_seats,
                    "plan_name": plan_name,
                    "synced_users": abs(difference),
                    "synced": True,
                    "sync_method": "usage_record",
                    "message": f"Sync complete. Admin API count updated from {admin_count} to {local_count}",
                }
            elif response.status_code == 402:
                # Quota exceeded
                error_data = response.json()
                print(f"[USER-SYNC] Quota exceeded: {error_data}")
                return {
                    "success": False,
                    "error": "QUOTA_EXCEEDED",
                    "tenant_id": str(tenant_id),
                    "local_count": local_count,
                    "admin_count": admin_count,
                    "max_seats": max_seats,
                    "plan_name": plan_name,
                    "synced": False,
                    "message": f"Cannot sync: Would exceed quota limit of {max_seats} seats. Please upgrade your plan.",
                    "upgrade_required": True,
                }
            else:
                error_text = response.text
                print(f"[USER-SYNC] /external/usage/record failed: {response.status_code} - {error_text}")
                return {
                    "success": False,
                    "error": f"Admin API error: {response.status_code}",
                    "tenant_id": str(tenant_id),
                    "local_count": local_count,
                    "admin_count": admin_count,
                    "max_seats": max_seats,
                    "synced": False,
                    "message": f"Failed to sync with Admin API: {error_text}",
                }

    except Exception as e:
        print(f"[USER-SYNC] Error calling /external/usage/record: {e}")
        return {
            "success": False,
            "error": str(e),
            "tenant_id": str(tenant_id),
            "local_count": local_count,
            "admin_count": admin_count,
            "max_seats": max_seats,
            "synced": False,
            "message": f"Failed to sync: {str(e)}",
        }


# Keep old fallback code for backwards compatibility but it won't be reached
async def _legacy_sync_users(tenant_id, current_user, db, local_count, admin_count, max_seats, plan_name):
    """Legacy sync method - kept for reference but not used."""
    synced_users = 0
    limit_exceeded = False

    if local_count > admin_count:
        try:
            users_result = await db.execute(
                text("SELECT id, email, role, full_name FROM users WHERE is_active = true")
            )
            users = users_result.fetchall()

            for user in users:
                sync_result = await notify_admin_api_user_created(
                    tenant_id=tenant_id,
                    user_id=str(user.id),
                    email=user.email,
                    role=user.role or "recruiter",
                    created_by=current_user.email,
                    metadata={"name": user.full_name, "sync": True}
                )
                if sync_result:
                    if sync_result.get("error") == "USER_LIMIT_EXCEEDED":
                        limit_exceeded = True
                        break
                    synced_users += 1

            print(f"[USER-SYNC] Synced {synced_users} users to Admin API for tenant {tenant_id}")
        except Exception as e:
            print(f"[USER-SYNC] Error syncing users: {e}")
            return {
                "success": False,
                "error": str(e),
                "tenant_id": str(tenant_id),
                "local_count": local_count,
                "admin_count": admin_count,
                "max_seats": max_seats,
                "synced_users": synced_users,
                "synced": False,
            }

    # 6. Check if sync was blocked by limit
    if limit_exceeded:
        return {
            "success": False,
            "error": "USER_LIMIT_EXCEEDED",
            "tenant_id": str(tenant_id),
            "local_count": local_count,
            "admin_count": admin_count,
            "max_seats": max_seats,
            "plan_name": plan_name,
            "synced_users": synced_users,
            "synced": False,
            "message": f"Cannot sync: Plan limit is {max_seats} seats but local DB has {local_count} users. Please upgrade your plan or remove excess users.",
            "upgrade_required": True,
        }

    return {
        "success": True,
        "tenant_id": str(tenant_id),
        "local_count": local_count,
        "admin_count": admin_count,
        "max_seats": max_seats,
        "plan_name": plan_name,
        "synced_users": synced_users,
        "synced": True,
        "sync_method": "individual",
        "message": f"Sync complete for tenant {tenant_id}. Local: {local_count}, Admin API: {admin_count}, Synced: {synced_users} users",
    }


@router.get("", response_model=List[UserResponse])
async def list_users(
    role: Optional[str] = None,
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    ✅ OPTIMIZED: List all users with batched queries (no N+1 problem)

    Performance:
    - Before: 600+ queries for 100 users (10-15 seconds)
    - After: 5-6 queries for 100 users (200-500ms)

    SECURITY: Only returns users from the current admin's tenant.
    """
    from sqlalchemy import text

    print(f"\n[LIST USERS OPTIMIZED] Admin: {current_user.email} (Tenant: {current_user.tenant_id})")

    # ============================================================================
    # STEP 1: Fetch users (1 query)
    # ============================================================================
    user_service = TenantUserService(db)
    users = await user_service.list_users(
        role=role,
        search=search,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )

    if not users:
        print("[LIST USERS OPTIMIZED] No users found")
        return []

    user_ids = [str(u['id']) for u in users]
    print(f"[LIST USERS OPTIMIZED] Fetched {len(users)} users")

    # ============================================================================
    # STEP 2: Fetch ALL user permissions at once (1 query)
    # ============================================================================
    user_perms_result = await db.execute(
        text("""
            SELECT user_id::text, permission_id
            FROM user_permissions
            WHERE user_id::text = ANY(:user_ids)
        """),
        {"user_ids": user_ids}
    )
    user_perms_map = {}
    for row in user_perms_result.fetchall():
        user_id = row[0]
        perm_id = row[1]
        if user_id not in user_perms_map:
            user_perms_map[user_id] = []
        user_perms_map[user_id].append(perm_id)

    print(f"[LIST USERS OPTIMIZED] Fetched direct permissions for {len(user_perms_map)} users")

    # ============================================================================
    # STEP 3: Fetch ALL user roles at once with JOIN (1 query)
    # ============================================================================
    user_roles_result = await db.execute(
        text("""
            SELECT ur.user_id::text, ur.role_id, r.code, r.name
            FROM user_roles ur
            JOIN roles r ON ur.role_id = r.id
            WHERE ur.user_id::text = ANY(:user_ids) AND ur.is_active = true
        """),
        {"user_ids": user_ids}
    )
    user_roles_map = {}
    role_ids = []
    for row in user_roles_result.fetchall():
        user_id = row[0]
        role_id = row[1]
        role_code = row[2]
        role_name = row[3]
        user_roles_map[user_id] = {
            'role_id': role_id,
            'code': role_code,
            'name': role_name
        }
        role_ids.append(role_id)

    print(f"[LIST USERS OPTIMIZED] Fetched roles for {len(user_roles_map)} users")

    # ============================================================================
    # STEP 4: Fetch ALL role permissions at once (1 query)
    # ============================================================================
    role_perms_map = {}
    if role_ids:
        role_perms_result = await db.execute(
            text("""
                SELECT role_id, permission_id
                FROM role_permissions
                WHERE role_id = ANY(:role_ids)
            """),
            {"role_ids": role_ids}
        )
        for row in role_perms_result.fetchall():
            role_id = row[0]
            perm_id = row[1]
            if role_id not in role_perms_map:
                role_perms_map[role_id] = []
            role_perms_map[role_id].append(perm_id)

        print(f"[LIST USERS OPTIMIZED] Fetched role permissions for {len(role_ids)} roles")

    # ============================================================================
    # STEP 5: Fetch ALL permission codes at once (1 query)
    # ============================================================================
    all_perm_ids = set()
    for perms in user_perms_map.values():
        all_perm_ids.update(perms)
    for perms in role_perms_map.values():
        all_perm_ids.update(perms)

    perm_codes_map = {}
    if all_perm_ids:
        perm_codes_result = await db.execute(
            text("SELECT id, code FROM permissions WHERE id = ANY(:perm_ids)"),
            {"perm_ids": list(all_perm_ids)}
        )
        perm_codes_map = {row[0]: row[1] for row in perm_codes_result.fetchall()}

        print(f"[LIST USERS OPTIMIZED] Fetched {len(perm_codes_map)} unique permission codes")

    # ============================================================================
    # STEP 6: Build responses (NO MORE QUERIES - just data assembly)
    # ============================================================================
    result = []
    permission_mapping = {
        "jd:create": "can_create_jd",
        "jd:read": "can_view_jd",
        "jd:update": "can_update_jd",
        "jd:delete": "can_delete_jd",
        "resumes:create": "can_create_resumes",
        "resumes:read": "can_view_resumes_granular",
        "resumes:update": "can_update_resumes",
        "resumes:delete": "can_delete_resumes",
        "internal_db:create": "can_create_internal_db",
        "internal_db:read": "can_view_internal_db",
        "internal_db:update": "can_update_internal_db",
        "internal_db:delete": "can_delete_internal_db",
        "assessments:create": "can_create_assessments",
        "assessments:read": "can_view_assessments",
        "assessments:update": "can_update_assessments",
        "assessments:delete": "can_delete_assessments",
        "assessments:download_pdf": "can_download_assessment_pdf",
        "hr_question_bank:read": "can_view_hr_question_bank",
        "hr_question_bank:create": "can_create_hr_question_bank",
        "hr_question_bank:update": "can_update_hr_question_bank",
        "hr_question_bank:delete": "can_delete_hr_question_bank",
        "analytics:read": "can_view_analytics_granular",
        "analytics:export": "can_export_analytics",
        "settings:read": "can_view_settings",
        "settings:update": "can_update_settings",
        "settings:delete": "can_delete_settings",
        "users:create": "can_create_users",
        "users:read": "can_view_users",
        "users:update": "can_update_users",
        "users:delete": "can_delete_users",
        "roles:create": "can_create_roles",
        "roles:read": "can_view_roles",
        "roles:update": "can_update_roles",
        "roles:delete": "can_delete_roles",
        "billing:read": "can_view_billing_granular",
        "billing:manage": "can_manage_billing",
        "billing:update": "can_update_billing",
        "invoices:read": "can_view_invoices_granular",
        "invoices:create": "can_create_invoices",
        "invoices:update": "can_update_invoices",
        "invoices:delete": "can_delete_invoices",
        "usage:read": "can_view_usage_granular",
        "usage:manage": "can_manage_usage",
        "scoring:read": "can_view_scoring",
        "scoring:score": "can_run_scoring",
        "ai_interviews:run": "can_run_ai_interviews",
        "ai_interview:read": "can_view_ai_interviews",
        "ai_interview:create": "can_create_ai_interviews",
        "ai_interview:update": "can_update_ai_interviews",
        "ai_interview:share": "can_share_ai_interviews",
        "ai_interview:invite": "can_invite_ai_interviews",
        "ai_interview:publish": "can_publish_ai_interviews",
        "ai_interview:archive": "can_archive_ai_interviews",
        "ai_interview:delete": "can_delete_ai_interviews",
        "ai_match:read": "can_view_ai_match",
        "ai_match:run": "can_run_ai_match",
        "bulk_operations:execute": "can_bulk_operations",
        "export:execute": "can_export",
        "api:access": "can_api_access",
        "teams:view": "can_view_teams",
    }

    for user in users:
        user_id = str(user['id'])
        user_response = dict_to_response(user, current_user.tenant_id)

        # Get permissions for this user
        direct_perm_ids = user_perms_map.get(user_id, [])
        role_info = user_roles_map.get(user_id)
        role_perm_ids = []

        # Override role if user has custom role assigned
        if role_info:
            role_perm_ids = role_perms_map.get(role_info['role_id'], [])

            # Check if custom role or system role
            system_roles = ['tenant_admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user']
            if role_info['code'] not in system_roles:
                # Custom role - show it in response
                user['role'] = role_info['code']
                user_response = dict_to_response(user, current_user.tenant_id)

            user_response['role_id'] = role_info['role_id']

        # ✅ FIX: Use ONLY custom permissions if they exist, otherwise fall back to role defaults
        if direct_perm_ids:
            # User has custom permissions - use ONLY those (not role defaults)
            permission_ids = direct_perm_ids
        else:
            # No custom permissions - fall back to role defaults
            permission_ids = role_perm_ids
        user_response['permission_ids'] = permission_ids

        # Map permission codes to boolean fields
        for perm_id in permission_ids:
            perm_code = perm_codes_map.get(perm_id)
            if perm_code and perm_code in permission_mapping:
                field_name = permission_mapping[perm_code]
                user_response["permissions"][field_name] = True

                # Set legacy fields for backward compatibility
                if perm_code in ["jd:update", "jd:delete"]:
                    user_response["permissions"]["can_manage_jd"] = True
                if perm_code == "resumes:create":
                    user_response["permissions"]["can_upload_resumes"] = True
                    user_response["permissions"]["can_view_resumes"] = True
                if perm_code == "resumes:read":
                    user_response["permissions"]["can_view_resumes"] = True
                if perm_code in ["users:create", "users:update", "users:delete"]:
                    user_response["permissions"]["can_manage_users"] = True

        result.append(user_response)

    print(f"\n[LIST USERS OPTIMIZED] ✅ Returning {len(result)} users with 5-6 total queries")
    print(f"[LIST USERS OPTIMIZED] ✅ Performance: ~{len(result) * 6} queries avoided (N+1 fixed!)\n")

    return result


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("users:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific user by ID.
    Includes permission_ids array for editing user permissions.
    """
    from sqlalchemy import text

    user_service = TenantUserService(db)
    user = await user_service.get_user_by_id(user_id=user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Fetch custom role from user_roles table for display
    try:
        role_check = await db.execute(
            text("SELECT role_id FROM user_roles WHERE user_id = :user_id AND is_active = true"),
            {"user_id": str(user_id)}
        )
        role_ids = [row[0] for row in role_check.fetchall()]

        if role_ids:
            # Get role code and name
            role_info_result = await db.execute(
                text("SELECT code, name FROM roles WHERE id = :role_id"),
                {"role_id": role_ids[0]}
            )
            role_info_row = role_info_result.fetchone()
            if role_info_row:
                custom_role_code = role_info_row[0]
                custom_role_name = role_info_row[1]
                print(f"[GET USER] User has custom role: {custom_role_code} ({custom_role_name})")

                # Check if this is a system role or custom role
                system_roles = ['tenant_admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user']
                if custom_role_code not in system_roles:
                    # Custom role - show it in the response (don't modify database)
                    user['role'] = custom_role_code
                    print(f"[GET USER] Showing custom role '{custom_role_code}' in response")
                else:
                    # System role - ensure database is in sync
                    current_role = user.get('role', '').lower()
                    if current_role != custom_role_code.lower() and custom_role_code != 'standard_user':
                        print(f"[GET USER] Syncing system role: {current_role} → {custom_role_code}")
                        await db.execute(
                            text("UPDATE users SET role = :role WHERE id = :user_id"),
                            {"role": custom_role_code, "user_id": user_id}
                        )
                        await db.commit()
                        user = await user_service.get_user_by_id(user_id=user_id)
    except Exception as role_check_error:
        print(f"[GET USER] ⚠️  Failed to fetch/update role: {role_check_error}")

    # Fetch user's assigned permission IDs from user_permissions table
    print(f"[GET USER] Fetching permission_ids for user: {user_id}")
    try:
        # Check search_path first
        path_result = await db.execute(text("SHOW search_path"))
        current_path = path_result.scalar()
        print(f"[GET USER] Current search_path: {current_path}")

        # IMPORTANT: For editing, return ONLY custom user permissions (not role defaults)
        # This allows users to customize/remove permissions that come from role defaults
        # If we merge role permissions here, removed permissions will appear to "come back"
        perm_result = await db.execute(
            text("""
                SELECT DISTINCT permission_id
                FROM user_permissions
                WHERE user_id = :user_id
            """),
            {"user_id": str(user_id)}
        )
        permission_ids = [row[0] for row in perm_result.fetchall()]
        print(f"[GET USER] ✓ Found {len(permission_ids)} custom permission IDs (user_permissions only): {permission_ids}")

        # Also log role permissions separately for debugging
        try:
            role_perms_result = await db.execute(
                text("""
                    SELECT DISTINCT rp.permission_id
                    FROM user_roles ur
                    JOIN role_permissions rp ON ur.role_id = rp.role_id
                    WHERE ur.user_id = :user_id AND ur.is_active = true
                """),
                {"user_id": str(user_id)}
            )
            role_perm_ids = [row[0] for row in role_perms_result.fetchall()]
            print(f"[GET USER] Role provides {len(role_perm_ids)} default permissions (not included in edit response)")
        except:
            pass
    except Exception as e:
        print(f"[GET USER] ❌ Error fetching user permission IDs: {e}")
        import traceback
        traceback.print_exc()
        permission_ids = []

    # Convert to response and add permission_ids and role_id
    response = dict_to_response(user, current_user.tenant_id)
    response["permission_ids"] = permission_ids

    # Add role_id if user has a role assigned (from user_roles table)
    response["role_id"] = user.get("role_id")

    # ✅ CRITICAL FIX: Build permissions object from permission_ids (not boolean columns)
    if permission_ids:
        try:
            # Get permission codes for these IDs
            perm_codes_result = await db.execute(
                text("SELECT id, code FROM permissions WHERE id = ANY(:perm_ids)"),
                {"perm_ids": permission_ids}
            )
            perm_codes = {row[0]: row[1] for row in perm_codes_result.fetchall()}

            # Map permission codes to boolean fields
            permission_mapping = {
                "jd:create": "can_create_jd",
                "jd:read": "can_view_jd",
                "jd:update": "can_update_jd",
                "jd:delete": "can_delete_jd",
                "resumes:create": "can_create_resumes",
                "resumes:read": "can_view_resumes_granular",
                "resumes:update": "can_update_resumes",
                "resumes:delete": "can_delete_resumes",
                "internal_db:create": "can_create_internal_db",
                "internal_db:read": "can_view_internal_db",
                "internal_db:delete": "can_delete_internal_db",
                "assessments:create": "can_create_assessments",
                "assessments:read": "can_view_assessments",
                "assessments:update": "can_update_assessments",
                "assessments:delete": "can_delete_assessments",
                "assessments:download_report": "can_download_assessment_pdf",
                "hr_question_bank:read": "can_view_hr_question_bank",
                "hr_question_bank:create": "can_create_hr_question_bank",
                "hr_question_bank:update": "can_update_hr_question_bank",
                "hr_question_bank:delete": "can_delete_hr_question_bank",
                "analytics:read": "can_view_analytics_granular",
                "analytics:export": "can_export_analytics",
                "settings:read": "can_view_settings",
                "settings:update": "can_update_settings",
                "settings:delete": "can_delete_settings",
                "users:create": "can_create_users",
                "users:read": "can_view_users",
                "users:update": "can_update_users",
                "users:delete": "can_delete_users",
                "roles:create": "can_create_roles",
                "roles:read": "can_view_roles",
                "roles:update": "can_update_roles",
                "roles:delete": "can_delete_roles",
                "usage:read": "can_view_usage_granular",
                "usage:manage": "can_manage_usage",
                "scoring:read": "can_view_scoring",
                "scoring:score": "can_run_scoring",
                "ai_interviews:run": "can_run_ai_interviews",
                "ai_interview:read": "can_view_ai_interviews",
                "ai_interview:create": "can_create_ai_interviews",
                "ai_interview:update": "can_update_ai_interviews",
                "ai_interview:share": "can_share_ai_interviews",
                "ai_interview:invite": "can_invite_ai_interviews",
                "ai_interview:publish": "can_publish_ai_interviews",
                "ai_interview:archive": "can_archive_ai_interviews",
                "ai_interview:delete": "can_delete_ai_interviews",
                "ai_match:read": "can_view_ai_match",
                "ai_match:run": "can_run_ai_match",
                "bulk_operations:execute": "can_bulk_operations",
                "export:execute": "can_export",
                "api:access": "can_api_access",
                "teams:view": "can_view_teams",
            }

            # Update permissions object based on actual permission_ids
            for perm_id, perm_code in perm_codes.items():
                if perm_code in permission_mapping:
                    field_name = permission_mapping[perm_code]
                    response["permissions"][field_name] = True

                    # Also set legacy fields
                    if perm_code == "jd:update" or perm_code == "jd:delete":
                        response["permissions"]["can_manage_jd"] = True
                    if perm_code == "resumes:create":
                        response["permissions"]["can_upload_resumes"] = True
                        response["permissions"]["can_view_resumes"] = True
                    if perm_code == "resumes:read":
                        response["permissions"]["can_view_resumes"] = True
                    if perm_code in ["users:create", "users:update", "users:delete"]:
                        response["permissions"]["can_manage_users"] = True
        except Exception as e:
            print(f"[GET USER] ⚠️  Failed to build permissions from IDs: {e}")

    print(f"[GET USER] Response - permission_ids: {response.get('permission_ids')}, role_id: {response.get('role_id')}")

    return response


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
    # AL04: Capture session start for audit timing
    from app.utils.tz import tz_now
    session_start = tz_now()

    # Clean email if it has duplicate domain (e.g., user@domain.com@domain.com)
    # This happens when frontend appends domain to a username that already includes it
    if request.email and request.email.count('@') > 1:
        # Get tenant's domain to identify duplicate
        from app.models.tenant import Tenant
        tenant_result = await main_db.execute(
            select(Tenant).where(Tenant.id == current_user.tenant_id)
        )
        tenant = tenant_result.scalar_one_or_none()

        if tenant:
            # Determine tenant's email domain
            tenant_domain = tenant.custom_domain if tenant.custom_domain else f"{tenant.subdomain}.com" if tenant.subdomain else None

            if tenant_domain:
                # Check if email ends with @domain@domain pattern
                duplicate_pattern = f"@{tenant_domain}@{tenant_domain}"
                if request.email.endswith(duplicate_pattern):
                    # Remove the duplicate domain suffix
                    request.email = request.email.replace(duplicate_pattern, f"@{tenant_domain}")
                    print(f"[DEBUG] Cleaned duplicate domain from email: {request.email}")

                # Also handle case where user typed full email as username
                # e.g., "user@domain.com" becomes "user@domain.com@domain.com"
                # Split by @ and take first two parts
                parts = request.email.split('@')
                if len(parts) > 2:
                    # Reconstruct as username@domain
                    request.email = f"{parts[0]}@{tenant_domain}"
                    print(f"[DEBUG] Reconstructed email from multiple @ symbols: {request.email}")

    # Resolve permission codes from the newer grouped permissions UI.
    # This also backfills missing known permission rows for older tenants.
    if request.permission_codes is not None:
        resolved_ids = await _resolve_permission_ids_from_codes(db, request.permission_codes)
        request.permission_ids = resolved_ids
        print(f"[CREATE USER] Resolved {len(request.permission_codes)} permission codes → {len(resolved_ids)} permission IDs")

    # RBAC01: Check user limit before creating
    user_limits_info = await check_user_limit(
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
                    role_code = role_row[0]

                    # Check if this is a system role (enum value) or custom role
                    system_roles = ['tenant_admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user']
                    if role_code in system_roles:
                        # System role - use it directly
                        request.role = role_code
                        print(f"[DEBUG] Set role to system role '{request.role}' from role_id {request.role_id}")
                    else:
                        # Custom role - use standard_user as base, store custom role in user_roles table
                        request.role = 'standard_user'
                        print(f"[DEBUG] Custom role '{role_code}' detected, set base role to 'standard_user', will store role_id {request.role_id} in user_roles")
                else:
                    print(f"[DEBUG] Role with id {request.role_id} not found, defaulting to 'standard_user'")
                    request.role = 'standard_user'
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
            request.can_download_assessment_pdf = True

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

        # ✅ ENFORCE MANDATORY PERMISSIONS (cannot be removed)
        from app.config.mandatory_permissions import get_mandatory_permissions

        # Get user's current/new role
        user_role_code = request.role if request.role else existing_user.get("role", "standard_user")
        if hasattr(user_role_code, 'value'):
            user_role_code = user_role_code.value
        user_role_code = str(user_role_code).lower()

        # Get mandatory permissions for this role
        mandatory_perms = get_mandatory_permissions(user_role_code)

        # Convert mandatory permission codes to IDs
        if mandatory_perms:
            try:
                mandatory_result = await db.execute(
                    text("SELECT id FROM permissions WHERE code = ANY(:codes)"),
                    {"codes": mandatory_perms}
                )
                mandatory_perm_ids = [row[0] for row in mandatory_result.fetchall()]

                # Merge mandatory permission IDs with requested permissions (ensuring no duplicates)
                if request.permission_ids:
                    request.permission_ids = list(set(request.permission_ids + mandatory_perm_ids))
                else:
                    request.permission_ids = mandatory_perm_ids

                print(f"[MANDATORY PERMS] Auto-added mandatory permissions for {user_role_code}: {mandatory_perms}")
            except Exception as e:
                print(f"[MANDATORY PERMS] Warning: Could not add mandatory permissions: {e}")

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

        # ========== CRITICAL FIX: Reset all permissions to False BEFORE applying permission_ids ==========
        # This ensures that when a permission is REMOVED from permission_ids, it gets set to False
        # Without this, removed permissions keep their old values!
        print(f"[PERMISSION RESET] Resetting all permissions to False before applying permission_ids")

        # Reset all permissions (legacy + granular + feature flags)
        request.can_create_jd = False
        request.can_manage_jd = False
        request.can_upload_resumes = False
        request.can_view_resumes = False
        request.can_access_internal_db = False
        request.can_create_assessments = False
        request.can_view_analytics = False
        request.can_manage_settings = False
        request.can_manage_users = False
        request.can_view_billing = False
        request.can_view_invoices = False
        request.can_view_usage = False
        request.can_manage_roles = False
        request.can_view_jd = False
        request.can_update_jd = False
        request.can_delete_jd = False
        request.can_create_resumes = False
        request.can_update_resumes = False
        request.can_delete_resumes = False
        request.can_view_resumes_granular = False
        request.can_view_assessments = False
        request.can_update_assessments = False
        request.can_delete_assessments = False
        request.can_view_analytics_granular = False
        request.can_export_analytics = False
        request.can_view_settings = False
        request.can_update_settings = False
        request.can_delete_settings = False
        request.can_view_users = False
        request.can_create_users = False
        request.can_update_users = False
        request.can_delete_users = False
        request.can_view_roles = False
        request.can_create_roles = False
        request.can_update_roles = False
        request.can_delete_roles = False
        request.can_view_billing_granular = False
        request.can_update_billing = False
        request.can_manage_billing = False
        request.can_view_invoices_granular = False
        request.can_create_invoices = False
        request.can_update_invoices = False
        request.can_delete_invoices = False
        request.can_view_usage_granular = False
        request.can_manage_usage = False
        request.can_view_internal_db = False
        request.can_create_internal_db = False
        request.can_update_internal_db = False
        request.can_delete_internal_db = False
        request.can_view_scoring = False
        request.can_run_scoring = False
        request.can_run_ai_interviews = False
        request.can_view_ai_interviews = False
        request.can_create_ai_interviews = False
        request.can_update_ai_interviews = False
        request.can_share_ai_interviews = False
        request.can_invite_ai_interviews = False
        request.can_publish_ai_interviews = False
        request.can_archive_ai_interviews = False
        request.can_delete_ai_interviews = False
        request.can_view_hr_question_bank = False
        request.can_create_hr_question_bank = False
        request.can_update_hr_question_bank = False
        request.can_delete_hr_question_bank = False
        request.can_view_ai_match = False
        request.can_run_ai_match = False
        request.can_bulk_operations = False
        request.can_export = False
        request.can_api_access = False
        request.can_view_teams = False
        request.can_create_teams = False
        request.can_update_teams = False
        request.can_delete_teams = False
        request.can_view_team_usage = False
        request.can_download_assessment_pdf = False

        print(f"[PERMISSION RESET] ✅ All permissions reset complete, now applying permission_ids")

        # Map RBAC permissions to GRANULAR booleans
        for perm_id, perm_code in permissions:
            # ========== Job Descriptions ==========
            if perm_code == 'jd:create':
                request.can_create_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:read':
                request.can_view_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:update':
                request.can_update_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:delete':
                request.can_delete_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:archive':
                request.can_archive_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:disable':
                request.can_disable_jd = True
                request.can_manage_jd = True
            elif perm_code in ('jd:export', 'jd:invite', 'jd:add_applicants', 'jd:duplicate'):
                request.can_manage_jd = True

            # ========== Resumes ==========
            elif perm_code in ('resumes:create', 'resumes:upload'):
                request.can_create_resumes = True
                request.can_upload_resumes = True
            elif perm_code == 'resumes:read':
                request.can_view_resumes_granular = True
                request.can_view_resumes = True
            elif perm_code == 'resumes:update':
                request.can_update_resumes = True
            elif perm_code == 'resumes:delete':
                request.can_delete_resumes = True

            # ========== My Resumes ==========
            elif perm_code == 'my_resumes:read':
                request.can_view_resumes = True
            elif perm_code == 'my_resumes:upload':
                request.can_upload_resumes = True
            elif perm_code == 'my_resumes:delete':
                request.can_delete_resumes = True
            elif perm_code == 'my_resumes:assessment':
                request.can_view_assessments = True
            elif perm_code == 'my_resumes:ai_match':
                request.can_view_ai_match = True
            elif perm_code in ('my_resumes:archive', 'my_resumes:apply_job', 'my_resumes:share'):
                request.can_view_resumes = True

            # ========== Internal Database ==========
            elif perm_code == 'internal_db:read':
                request.can_view_internal_db = True
                request.can_access_internal_db = True
            elif perm_code in ('internal_db:create', 'internal_db:upload'):
                request.can_create_internal_db = True
                request.can_access_internal_db = True
            elif perm_code in ('internal_db:update', 'internal_db:archive'):
                request.can_update_internal_db = True
                request.can_access_internal_db = True
            elif perm_code == 'internal_db:delete':
                request.can_delete_internal_db = True
                request.can_access_internal_db = True
            elif perm_code in ('internal_db:apply_job', 'internal_db:share'):
                request.can_view_internal_db = True
                request.can_access_internal_db = True
            elif perm_code == 'internal_db:assessment':
                request.can_view_assessments = True
            elif perm_code == 'internal_db:ai_match':
                request.can_view_ai_match = True

            # ========== Assessments ==========
            elif perm_code == 'assessments:create':
                request.can_create_assessments = True
            elif perm_code == 'assessments:read':
                request.can_view_assessments = True
            elif perm_code == 'assessments:update':
                request.can_update_assessments = True
            elif perm_code == 'assessments:delete':
                request.can_delete_assessments = True
            elif perm_code in ('assessments:archive', 'assessments:edit_question'):
                request.can_update_assessments = True
            elif perm_code in ('assessments:invite', 'assessments:share'):
                request.can_create_assessments = True
            elif perm_code in ('assessments:review', 'assessments:export'):
                request.can_view_assessments = True
            elif perm_code in ('assessments:download_report', 'assessments:batch_download', 'assessments:download_pdf'):
                request.can_download_assessment_pdf = True
            elif perm_code == 'hr_question_bank:read':
                request.can_view_hr_question_bank = True
            elif perm_code == 'hr_question_bank:create':
                request.can_create_hr_question_bank = True
            elif perm_code == 'hr_question_bank:update':
                request.can_update_hr_question_bank = True
            elif perm_code == 'hr_question_bank:delete':
                request.can_delete_hr_question_bank = True
            elif perm_code == 'assessments:add_question':
                request.can_create_assessments = True
            elif perm_code == 'assessments:delete_question':
                request.can_delete_assessments = True

            # ========== Analytics ==========
            elif perm_code == 'analytics:read':
                request.can_view_analytics_granular = True
                request.can_view_analytics = True
            elif perm_code == 'analytics:export':
                request.can_export_analytics = True
            elif perm_code == 'analytics:custom_reports':
                request.can_view_analytics_granular = True
                request.can_view_analytics = True
            elif perm_code.startswith('analytics:'):
                request.can_view_analytics = True

            # ========== Settings ==========
            elif perm_code in ('settings:read', 'general_settings:read'):
                request.can_view_settings = True
                request.can_manage_settings = True
            elif perm_code in ('settings:update', 'general_settings:update'):
                request.can_update_settings = True
                request.can_manage_settings = True
            elif perm_code == 'settings:delete':
                request.can_delete_settings = True
                request.can_manage_settings = True
            elif perm_code == 'settings:manage':
                request.can_view_settings = True
                request.can_update_settings = True
                request.can_delete_settings = True
                request.can_manage_settings = True

            # ========== Users (GRANULAR) ==========
            elif perm_code == 'users:read':
                request.can_view_users = True
                request.can_manage_users = True
            elif perm_code == 'users:create':
                request.can_create_users = True
                request.can_manage_users = True
            elif perm_code == 'users:update':
                request.can_update_users = True
                request.can_manage_users = True
            elif perm_code == 'users:delete':
                request.can_delete_users = True
                request.can_manage_users = True
            elif perm_code == 'users:manage':
                request.can_view_users = True
                request.can_create_users = True
                request.can_update_users = True
                request.can_delete_users = True
                request.can_manage_users = True

            # ========== Roles (GRANULAR) ==========
            elif perm_code == 'roles:read':
                request.can_view_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
            elif perm_code == 'roles:create':
                request.can_create_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
            elif perm_code == 'roles:update':
                request.can_update_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
            elif perm_code == 'roles:delete':
                request.can_delete_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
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
            elif perm_code in ('billing:upgrade', 'current_plan:upgrade', 'usage:upgrade'):
                request.can_upgrade_plan = True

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
            elif perm_code == 'usage:export':
                request.can_export_usage = True

            # ========== Resume Scoring ==========
            elif perm_code in ('scoring:read', 'scoring:export', 'scoring:download', 'scoring:delete', 'scoring:invite'):
                request.can_view_scoring = True
            elif perm_code == 'scoring:score':
                request.can_run_scoring = True

            # ========== AI Talent Match ==========
            elif perm_code in ('ai_match:read', 'ai_match:delete', 'ai_match:export'):
                request.can_view_ai_match = True
            elif perm_code in ('ai_match:run', 'ai_match:apply', 'ai_match:score'):
                request.can_run_ai_match = True

            # ========== AI Interviews ==========
            elif perm_code == 'ai_interviews:run':
                request.can_run_ai_interviews = True
            elif perm_code == 'ai_interview:read':
                request.can_view_ai_interviews = True
            elif perm_code == 'ai_interview:create':
                request.can_create_ai_interviews = True
            elif perm_code == 'ai_interview:update':
                request.can_update_ai_interviews = True
            elif perm_code == 'ai_interview:share':
                request.can_share_ai_interviews = True
            elif perm_code == 'ai_interview:invite':
                request.can_invite_ai_interviews = True
            elif perm_code == 'ai_interview:publish':
                request.can_publish_ai_interviews = True
            elif perm_code == 'ai_interview:archive':
                request.can_archive_ai_interviews = True
            elif perm_code == 'ai_interview:delete':
                request.can_delete_ai_interviews = True

            # ========== Other Features ==========
            elif perm_code == 'bulk_operations:execute':
                request.can_bulk_operations = True
            elif perm_code == 'export:execute':
                request.can_export = True
            elif perm_code == 'api:access':
                request.can_api_access = True

            # ========== Teams ==========
            elif perm_code in ('teams:view', 'teams:read'):
                request.can_view_teams = True
            elif perm_code == 'teams:export':
                request.can_export = True
                request.can_view_teams = True
            elif perm_code == 'teams:create':
                request.can_create_teams = True
                request.can_view_teams = True
            elif perm_code == 'teams:update':
                request.can_update_teams = True
                request.can_view_teams = True
            elif perm_code == 'teams:delete':
                request.can_delete_teams = True
                request.can_view_teams = True
            elif perm_code in ('teams:view_reports', 'team_usage:read'):
                request.can_view_team_usage = True
                request.can_view_teams = True

            # ========== Granular Billing & Settings View/Action Permissions ==========
            elif perm_code == 'current_plan:read':
                request.can_view_current_plan = True
            elif perm_code == 'payment_methods:read':
                request.can_view_payment_methods = True
            elif perm_code in ('billing_history:read', 'billing_history:view'):
                request.can_view_billing_history = True
            elif perm_code in ('refund_history:read', 'refund_history:view'):
                request.can_view_refund_history = True
            elif perm_code in ('dispute_history:read', 'dispute_history:view'):
                request.can_view_dispute_history = True
            elif perm_code == 'permissions_roles:read':
                request.can_view_permissions_roles = True
            elif perm_code == 'permissions_roles:update':
                request.can_manage_permissions_roles = True
                request.can_view_permissions_roles = True
            elif perm_code == 'api_management:read':
                request.can_view_api_management = True
            elif perm_code == 'api_management:update':
                request.can_manage_api_management = True
                request.can_view_api_management = True
            elif perm_code == 'branding:read':
                request.can_view_branding = True
            elif perm_code == 'branding:update':
                request.can_manage_branding = True
                request.can_view_branding = True
            elif perm_code == 'security_settings:read':
                request.can_view_security_settings = True
            elif perm_code == 'security_settings:update':
                request.can_manage_security_settings = True
                request.can_view_security_settings = True
            elif perm_code == 'payment_methods:create':
                request.can_add_payment_method = True
            elif perm_code == 'payment_methods:update':
                request.can_edit_payment_method = True
            elif perm_code == 'payment_methods:delete':
                request.can_delete_payment_method = True
            elif perm_code == 'settings:permissions_roles':
                request.can_manage_permissions_roles = True
            elif perm_code == 'settings:api_management':
                request.can_manage_api_management = True
            elif perm_code == 'settings:branding':
                request.can_manage_branding = True
            elif perm_code == 'support:security_settings':
                request.can_manage_security_settings = True
            elif perm_code == 'support:read':
                pass  # Support access is universal; no dedicated boolean needed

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

    # Generate a temporary password if admin didn't supply one (invite flow)
    invite_flow = not request.password
    if invite_flow:
        import secrets, string as _string
        alphabet = _string.ascii_letters + _string.digits + "!@#$%"
        request.password = ''.join(secrets.choice(alphabet) for _ in range(12))
        request.must_reset_password = True  # Force recruiter to set their own password on first login

    temp_password_plain = request.password  # keep plain copy for invite email before hashing

    user = await user_service.create_user(data=request, tenant_id=current_user.tenant_id)

    # --- Invite flow: send welcome email ---
    if invite_flow:
        # Get tenant subdomain for the workspace URL and send invite email
        try:
            from app.models.tenant import Tenant as _Tenant
            _tenant_result = await main_db.execute(
                select(_Tenant).where(_Tenant.id == current_user.tenant_id)
            )
            _tenant = _tenant_result.scalar_one_or_none()
            is_dev = settings.ENVIRONMENT == "development" or settings.ENVIRONMENT == "local" or "localhost" in (settings.FRONTEND_URL or "")
            if is_dev:
                # Local dev: use localhost with ?org= query param
                frontend = (settings.FRONTEND_URL or "http://localhost:3000").rstrip("/")
                workspace_url = (
                    f"{frontend}/login?org={_tenant.subdomain}"
                    if _tenant and _tenant.subdomain
                    else f"{frontend}/login"
                )
            else:
                # Production: use real subdomain URL
                base_domain = settings.BASE_DOMAIN
                workspace_url = (
                    f"https://{_tenant.subdomain}.{base_domain}/login"
                    if _tenant and _tenant.subdomain
                    else f"https://{base_domain}/login"
                )
            from app.services.email import send_user_invite_email
            _invite_ok, _invite_msg = send_user_invite_email(
                to_email=request.email,
                full_name=request.name,
                temp_password=temp_password_plain,
                workspace_url=workspace_url,
                org_name=_tenant.name if _tenant else "Your Organization",
            )
            if not _invite_ok:
                raise RuntimeError(_invite_msg)
        except Exception as _e:
            _invite_ok = False
            _invite_error_msg = str(_e)
            print(f"[INVITE] Failed to send invite email to {request.email}: {_e}")

        # AL04: Log USER_INVITE audit
        try:
            _invite_end = tz_now()
            _invite_duration = int((_invite_end - session_start).total_seconds())
            _invite_error_origin = "NONE" if _invite_ok else "SYSTEM"
            _invite_error_code = None if _invite_ok else "SYSTEM_PROVIDER_API_ERROR"

            # Build human-readable entity_id: INV-{invited_user_display_id}
            from app.utils.entity_display_id import build_audit_entity_id as _build_eid
            _invited_display_id = user.get("user_display_id")
            _invite_entity_id = await _build_eid(
                db, current_user.tenant_id, "user_invitation",
                user_display_id=_invited_display_id,
            )

            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_INVITE,
                entity_type="user_invitation",
                entity_id=_invite_entity_id,
                details={
                    "role": request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else None,
                    "invite_status": "INVITE_SENT" if _invite_ok else "INVITE_FAILED",
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="USER_MANAGEMENT",
                session_start_time=session_start,
                interruption_time=_invite_end if not _invite_ok else None,  # Set only on system failure
                session_end_time=_invite_end,
                total_session_duration=_invite_duration,
                error_origin=_invite_error_origin,
                error_code=_invite_error_code,
                refund_flag="YES" if _invite_error_origin == "SYSTEM" else "NO",
            )
        except Exception as _audit_e:
            print(f"[AUDIT] Failed to log invite audit: {_audit_e}")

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

            # ✅ AUTO-SYNC: Sync permissions to boolean columns immediately after role assignment
            try:
                from app.services.rbac import RBACService
                await RBACService.sync_user_permissions_to_columns(db, user.get("id"))
                await db.commit()
                print(f"[AUTO-SYNC] ✅ Synced permissions for new user: {user.get('email')}")
            except Exception as sync_err:
                print(f"[AUTO-SYNC] ⚠️ Failed to sync permissions for new user: {sync_err}")
                # Don't fail user creation if sync fails - user is already created
                await db.rollback()
        except Exception as e:
            print(f"[DEBUG] Failed to create user_role assignment: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

    # RBAC Integration: Create user_permissions entries if permission_ids is provided
    if request.permission_ids:
        from sqlalchemy import text
        try:
            from app.services.rbac import RBACService
            await RBACService.ensure_user_permissions_table(db)

            # Special Rule: If can_run_scoring is enabled, auto-add Resume Upload + Resume Database Access
            permission_ids_to_apply = list(request.permission_ids)
            if hasattr(request, 'can_run_scoring') and request.can_run_scoring:
                # Fetch IDs for resumes:create and internal_db:read
                scoring_deps_result = await db.execute(
                    text("SELECT id FROM permissions WHERE code IN ('resumes:create', 'internal_db:read')")
                )
                scoring_dep_ids = [row[0] for row in scoring_deps_result.fetchall()]
                permission_ids_to_apply.extend(scoring_dep_ids)
                print(f"[PERMISSION DEPENDENCY] can_run_scoring=True → auto-enabled resumes:create + internal_db:read")

            # ✅ ENFORCE MANDATORY PERMISSIONS (cannot be removed)
            from app.config.mandatory_permissions import get_mandatory_permissions

            # Get user's role code
            role_code = request.role if hasattr(request, 'role') and request.role else "standard_user"
            if hasattr(role_code, 'value'):
                role_code = role_code.value

            # Get mandatory permissions for this role
            mandatory_perms = get_mandatory_permissions(role_code)

            # Get mandatory permission IDs
            if mandatory_perms:
                mandatory_perms_result = await db.execute(
                    text("SELECT id FROM permissions WHERE code = ANY(:perm_codes)"),
                    {"perm_codes": mandatory_perms}
                )
                mandatory_perm_ids = [row[0] for row in mandatory_perms_result.fetchall()]

                # Add mandatory permissions to the list
                permission_ids_to_apply.extend(mandatory_perm_ids)
                permission_ids_to_apply = list(set(permission_ids_to_apply))  # Deduplicate
                print(f"[MANDATORY PERMS] Auto-added mandatory permissions for new user {role_code}: {mandatory_perms}")

            # Apply permission dependencies before creating entries
            extended_permission_ids = await apply_permission_dependencies(permission_ids_to_apply, db)
            print(f"[DEBUG] Permission dependencies applied: {len(request.permission_ids) if request.permission_ids else 0} → {len(extended_permission_ids)} permissions (with mandatory)")

            if extended_permission_ids:
                await db.execute(
                    text("""
                        INSERT INTO user_permissions (user_id, permission_id)
                        SELECT :user_id, unnest(CAST(:perm_ids AS int[]))
                        ON CONFLICT DO NOTHING
                    """),
                    {"user_id": str(user.get("id")), "perm_ids": list(extended_permission_ids)}
                )
            await db.commit()
            print(f"[DEBUG] Created user_permissions: user={user.get('email')}, {len(extended_permission_ids)} permissions assigned")

            # ✅ AUTO-SYNC: Sync permissions again after custom permissions are added
            try:
                from app.services.rbac import RBACService
                await RBACService.sync_user_permissions_to_columns(db, user.get("id"))
                await db.commit()
                print(f"[AUTO-SYNC] ✅ Re-synced permissions after custom permissions added for user: {user.get('email')}")
            except Exception as sync_err:
                print(f"[AUTO-SYNC] ⚠️ Failed to re-sync permissions: {sync_err}")
                # Don't fail user creation if sync fails
                await db.rollback()
        except Exception as e:
            print(f"[DEBUG] Failed to create user_permissions: {e}")
            # Rollback to clear failed transaction state
            await db.rollback()

    # Log audit (single entry covering both creation and seat consumption)
    try:
        _create_end = tz_now()
        _role_str = request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else None
        _audit_details = {
            "role": _role_str,
            "balance_before": user_limits_info.get("remaining", None) if user_limits_info and not user_limits_info.get("is_unlimited") else None,
            "balance_after": max(0, (user_limits_info.get("remaining", 1) or 1) - 1) if user_limits_info and not user_limits_info.get("is_unlimited") and user_limits_info.get("remaining") is not None else None,
        }
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_CREATE,
            entity_type="user",
            entity_id=user.get("user_display_id"),
            details=_audit_details,
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            units_consumed=1,
            unit_type="max_seats",
            auto_commit=True,
            actor_role=current_user.role,
            module_type="USER_MANAGEMENT",
            session_start_time=session_start,
            session_end_time=_create_end,
            total_session_duration=int((_create_end - session_start).total_seconds()),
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

    # Re-fetch user from DB to reflect final state after all sync operations.
    # The `user` variable may be stale if sync_user_permissions_to_columns overwrote
    # boolean columns after the initial create_user service call.
    try:
        new_user_id = user.get("id")
        if new_user_id:
            fresh_user = await user_service.get_user_by_id(new_user_id)
            if fresh_user:
                user = fresh_user
                print(f"[CREATE USER] ✅ Re-fetched user from DB for accurate response")
    except Exception as refetch_err:
        print(f"[CREATE USER] ⚠️ Failed to re-fetch user after sync: {refetch_err}")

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
    # ============================================================================
    # TENANT ISOLATION: Verify admin can only update users in their own tenant
    # THIS RUNS ON EVERY EDIT - MULTIPLE TIMES IS OK!
    # ============================================================================
    print(f"\n{'='*80}")
    print(f"[UPDATE USER - TENANT ISOLATION CHECK] (Edit #{req.headers.get('x-request-id', 'N/A')})")
    print(f"{'='*80}")
    print(f"Admin Details:")
    print(f"  • Admin User ID: {current_user.id}")
    print(f"  • Admin Email: {current_user.email}")
    print(f"  • Admin Tenant ID: {current_user.tenant_id}")
    print(f"  • Admin Role: {current_user.role}")
    print(f"\nTarget User:")
    print(f"  • User ID to Update: {user_id}")
    print(f"\nTenant Database Context:")
    print(f"  • Database Name: {current_user.database_name}")
    print(f"  • Schema Name: {current_user.schema_name}")
    print(f"  • Isolation Type: {current_user.isolation_type}")
    print(f"{'='*80}")

    # VERIFY SEARCH PATH IS SET CORRECTLY FOR THIS REQUEST
    from sqlalchemy import text
    try:
        verify_result = await db.execute(text("SHOW search_path"))
        current_search_path = verify_result.scalar()
        print(f"[SEARCH PATH VERIFICATION] ✅ Current search_path: {current_search_path}")
        print(f"[SEARCH PATH VERIFICATION] ✅ Expected schema: {current_user.schema_name}")

        # Confirm search_path matches expected schema
        if current_user.schema_name and current_user.schema_name not in current_search_path:
            print(f"[SEARCH PATH ERROR] ❌ search_path does NOT contain expected schema!")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "SCHEMA_MISMATCH",
                    "message": "Database schema mismatch. Please try again.",
                    "expected_schema": current_user.schema_name,
                    "actual_search_path": current_search_path,
                }
            )
        else:
            print(f"[SEARCH PATH VERIFICATION] ✅ Schema matches! Safe to proceed.")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[SEARCH PATH WARNING] Could not verify search_path: {e}")

    print(f"{'='*80}\n")

    # Fetch existing user - this will ONLY find users in the admin's tenant
    # because get_tenant_db sets the search_path to the admin's tenant schema
    user_service = TenantUserService(db)
    existing_user = await user_service.get_user_by_id(user_id=user_id)

    if not existing_user:
        print(f"\n{'='*80}")
        print(f"[UPDATE USER ERROR - USER NOT FOUND]")
        print(f"{'='*80}")
        print(f"❌ User {user_id} NOT FOUND in tenant {current_user.tenant_id}")
        print(f"   Schema: {current_user.schema_name}")
        print(f"   Database: {current_user.database_name}")
        print(f"\nPossible Reasons:")
        print(f"  1. User belongs to a DIFFERENT tenant")
        print(f"  2. User was DELETED")
        print(f"  3. User ID is INVALID")
        print(f"  4. Database schema is INCORRECT")
        print(f"{'='*80}\n")

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "USER_NOT_FOUND_IN_TENANT",
                "message": f"User not found in your organization. You can only update users that belong to your organization.",
                "user_id": str(user_id),
                "admin_tenant_id": str(current_user.tenant_id),
                "admin_email": current_user.email,
            }
        )

    # User found - log success
    print(f"\n{'='*80}")
    print(f"[UPDATE USER - TENANT VALIDATION SUCCESS]")
    print(f"{'='*80}")
    print(f"✅ User FOUND in tenant {current_user.tenant_id}")
    print(f"   User Email: {existing_user.get('email')}")
    print(f"   User Role: {existing_user.get('role')}")
    print(f"   User Active: {existing_user.get('is_active')}")
    print(f"{'='*80}\n")

    # Resolve permission codes from the newer grouped permissions UI.
    # This also backfills missing known permission rows for older tenants.
    if request.permission_codes is not None:
        resolved_ids = await _resolve_permission_ids_from_codes(db, request.permission_codes)
        request.permission_ids = resolved_ids
        print(f"[UPDATE USER] Resolved {len(request.permission_codes)} permission codes → {len(resolved_ids)} permission IDs")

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
                    role_code = role_row[0]

                    # Check if this is a system role (enum value) or custom role
                    system_roles = ['tenant_admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user']
                    if role_code in system_roles:
                        # System role - use it directly
                        request.role = role_code
                        print(f"[DEBUG] Set role to system role '{request.role}' from role_id {request.role_id}")
                        print(f"[DEBUG] model_fields_set after assignment: {request.model_fields_set}")
                    else:
                        # Custom role - use standard_user as base, store custom role in user_roles table
                        request.role = 'standard_user'
                        print(f"[DEBUG] Custom role '{role_code}' detected, set base role to 'standard_user', will store role_id {request.role_id} in user_roles")
                        print(f"[DEBUG] model_fields_set after assignment: {request.model_fields_set}")
                else:
                    print(f"[DEBUG] Role with id {request.role_id} not found")
                    request.role = 'standard_user'
                    print(f"[DEBUG] model_fields_set after assignment: {request.model_fields_set}")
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
                    print(f"[DEBUG] model_fields_set after assignment: {request.model_fields_set}")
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

                    # RBAC05: Block operational permission assignment to Viewer role
                    role_str = request.role.value if hasattr(request.role, 'value') else str(request.role) if request.role else existing_user.get("role", "")
                    if role_str.lower() == "viewer" and request.permission_ids:
                        # Check if any non-read permissions are being assigned
                        perm_check = await db.execute(
                            text("""
                                SELECT p.id, p.action FROM permissions p
                                WHERE p.id = ANY(:perm_ids)
                            """),
                            {"perm_ids": request.permission_ids}
                        )
                        non_read_perms = [row for row in perm_check.fetchall() if row[1] != 'read']

                        if non_read_perms:
                            print(f"[RBAC05] Blocked: Attempting to assign {len(non_read_perms)} non-read permissions to Viewer")
                            raise ViewerPermissionExpansionBlockedException()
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
            current_user_role=current_user.role,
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

        # ✅ ENFORCE MANDATORY PERMISSIONS (cannot be removed)
        from app.config.mandatory_permissions import get_mandatory_permissions

        # Get user's current/new role
        user_role_code = request.role if request.role else existing_user.get("role", "standard_user")
        if hasattr(user_role_code, 'value'):
            user_role_code = user_role_code.value
        user_role_code = str(user_role_code).lower()

        # Get mandatory permissions for this role
        mandatory_perms = get_mandatory_permissions(user_role_code)

        # Convert mandatory permission codes to IDs
        if mandatory_perms:
            try:
                mandatory_result = await db.execute(
                    text("SELECT id FROM permissions WHERE code = ANY(:codes)"),
                    {"codes": mandatory_perms}
                )
                mandatory_perm_ids = [row[0] for row in mandatory_result.fetchall()]

                # Merge mandatory permission IDs with requested permissions (ensuring no duplicates)
                if request.permission_ids:
                    request.permission_ids = list(set(request.permission_ids + mandatory_perm_ids))
                else:
                    request.permission_ids = mandatory_perm_ids

                print(f"[MANDATORY PERMS] Auto-added mandatory permissions for {user_role_code}: {mandatory_perms}")
            except Exception as e:
                print(f"[MANDATORY PERMS] Warning: Could not add mandatory permissions: {e}")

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

        # ========== CRITICAL FIX: Reset all permissions to False BEFORE applying permission_ids ==========
        # This ensures that when a permission is REMOVED from permission_ids, it gets set to False
        # Without this, removed permissions keep their old values!
        print(f"[PERMISSION RESET] Resetting all permissions to False before applying permission_ids")

        # Reset all permissions (legacy + granular + feature flags)
        request.can_create_jd = False
        request.can_manage_jd = False
        request.can_upload_resumes = False
        request.can_view_resumes = False
        request.can_access_internal_db = False
        request.can_create_assessments = False
        request.can_view_analytics = False
        request.can_manage_settings = False
        request.can_manage_users = False
        request.can_view_billing = False
        request.can_view_invoices = False
        request.can_view_usage = False
        request.can_manage_roles = False
        request.can_view_jd = False
        request.can_update_jd = False
        request.can_delete_jd = False
        request.can_archive_jd = False
        request.can_disable_jd = False
        request.can_create_resumes = False
        request.can_update_resumes = False
        request.can_delete_resumes = False
        request.can_view_resumes_granular = False
        request.can_view_assessments = False
        request.can_update_assessments = False
        request.can_delete_assessments = False
        request.can_view_analytics_granular = False
        request.can_export_analytics = False
        request.can_view_settings = False
        request.can_update_settings = False
        request.can_delete_settings = False
        request.can_view_users = False
        request.can_create_users = False
        request.can_update_users = False
        request.can_delete_users = False
        request.can_view_roles = False
        request.can_create_roles = False
        request.can_update_roles = False
        request.can_delete_roles = False
        request.can_view_billing_granular = False
        request.can_update_billing = False
        request.can_manage_billing = False
        request.can_view_invoices_granular = False
        request.can_create_invoices = False
        request.can_update_invoices = False
        request.can_delete_invoices = False
        request.can_view_usage_granular = False
        request.can_manage_usage = False
        request.can_view_internal_db = False
        request.can_create_internal_db = False
        request.can_update_internal_db = False
        request.can_delete_internal_db = False
        request.can_view_scoring = False
        request.can_run_scoring = False
        request.can_run_ai_interviews = False
        request.can_view_ai_interviews = False
        request.can_create_ai_interviews = False
        request.can_update_ai_interviews = False
        request.can_share_ai_interviews = False
        request.can_invite_ai_interviews = False
        request.can_publish_ai_interviews = False
        request.can_archive_ai_interviews = False
        request.can_delete_ai_interviews = False
        request.can_view_hr_question_bank = False
        request.can_create_hr_question_bank = False
        request.can_update_hr_question_bank = False
        request.can_delete_hr_question_bank = False
        request.can_view_ai_match = False
        request.can_run_ai_match = False
        request.can_bulk_operations = False
        request.can_export = False
        request.can_api_access = False
        request.can_view_teams = False
        request.can_download_assessment_pdf = False
        # Granular View Permissions — Billing & Settings sidebar visibility
        request.can_view_current_plan = False
        request.can_view_payment_methods = False
        request.can_view_billing_history = False
        request.can_view_refund_history = False
        request.can_view_dispute_history = False
        request.can_view_permissions_roles = False
        request.can_view_api_management = False
        request.can_view_branding = False
        request.can_view_security_settings = False
        # Granular Action Permissions — Billing
        request.can_upgrade_plan = False
        request.can_export_usage = False
        request.can_add_payment_method = False
        request.can_edit_payment_method = False
        request.can_delete_payment_method = False
        # Granular Action Permissions — Settings
        request.can_manage_permissions_roles = False
        request.can_manage_api_management = False
        request.can_manage_branding = False
        request.can_manage_security_settings = False
        request.can_create_teams = False
        request.can_update_teams = False
        request.can_delete_teams = False
        request.can_view_team_usage = False

        print(f"[PERMISSION RESET] ✅ All permissions reset complete, now applying permission_ids")

        # Map RBAC permissions to GRANULAR booleans
        for perm_id, perm_code in permissions:
            # ========== Job Descriptions ==========
            if perm_code == 'jd:create':
                request.can_create_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:read':
                request.can_view_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:update':
                request.can_update_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:delete':
                request.can_delete_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:archive':
                request.can_archive_jd = True
                request.can_manage_jd = True
            elif perm_code == 'jd:disable':
                request.can_disable_jd = True
                request.can_manage_jd = True
            elif perm_code in ('jd:export', 'jd:invite', 'jd:add_applicants', 'jd:duplicate'):
                request.can_manage_jd = True

            # ========== Resumes ==========
            elif perm_code in ('resumes:create', 'resumes:upload'):
                request.can_create_resumes = True
                request.can_upload_resumes = True
            elif perm_code == 'resumes:read':
                request.can_view_resumes_granular = True
                request.can_view_resumes = True
            elif perm_code == 'resumes:update':
                request.can_update_resumes = True
            elif perm_code == 'resumes:delete':
                request.can_delete_resumes = True

            # ========== My Resumes ==========
            elif perm_code == 'my_resumes:read':
                request.can_view_resumes = True
            elif perm_code == 'my_resumes:upload':
                request.can_upload_resumes = True
            elif perm_code == 'my_resumes:delete':
                request.can_delete_resumes = True
            elif perm_code == 'my_resumes:assessment':
                request.can_view_assessments = True
            elif perm_code == 'my_resumes:ai_match':
                request.can_view_ai_match = True
            elif perm_code in ('my_resumes:archive', 'my_resumes:apply_job', 'my_resumes:share'):
                request.can_view_resumes = True

            # ========== Internal Database ==========
            elif perm_code == 'internal_db:read':
                request.can_view_internal_db = True
                request.can_access_internal_db = True
            elif perm_code in ('internal_db:create', 'internal_db:upload'):
                request.can_create_internal_db = True
                request.can_access_internal_db = True
            elif perm_code in ('internal_db:update', 'internal_db:archive'):
                request.can_update_internal_db = True
                request.can_access_internal_db = True
            elif perm_code == 'internal_db:delete':
                request.can_delete_internal_db = True
                request.can_access_internal_db = True
            elif perm_code in ('internal_db:apply_job', 'internal_db:share'):
                request.can_view_internal_db = True
                request.can_access_internal_db = True
            elif perm_code == 'internal_db:assessment':
                request.can_view_assessments = True
            elif perm_code == 'internal_db:ai_match':
                request.can_view_ai_match = True

            # ========== Assessments ==========
            elif perm_code == 'assessments:create':
                request.can_create_assessments = True
            elif perm_code == 'assessments:read':
                request.can_view_assessments = True
            elif perm_code == 'assessments:update':
                request.can_update_assessments = True
            elif perm_code == 'assessments:delete':
                request.can_delete_assessments = True
            elif perm_code in ('assessments:archive', 'assessments:edit_question'):
                request.can_update_assessments = True
            elif perm_code in ('assessments:invite', 'assessments:share'):
                request.can_create_assessments = True
            elif perm_code in ('assessments:review', 'assessments:export'):
                request.can_view_assessments = True
            elif perm_code in ('assessments:download_report', 'assessments:batch_download', 'assessments:download_pdf'):
                request.can_download_assessment_pdf = True
            elif perm_code == 'hr_question_bank:read':
                request.can_view_hr_question_bank = True
            elif perm_code == 'hr_question_bank:create':
                request.can_create_hr_question_bank = True
            elif perm_code == 'hr_question_bank:update':
                request.can_update_hr_question_bank = True
            elif perm_code == 'hr_question_bank:delete':
                request.can_delete_hr_question_bank = True
            elif perm_code == 'assessments:add_question':
                request.can_create_assessments = True
            elif perm_code == 'assessments:delete_question':
                request.can_delete_assessments = True

            # ========== Analytics ==========
            elif perm_code == 'analytics:read':
                request.can_view_analytics_granular = True
                request.can_view_analytics = True
            elif perm_code == 'analytics:export':
                request.can_export_analytics = True
            elif perm_code == 'analytics:custom_reports':
                request.can_view_analytics_granular = True
                request.can_view_analytics = True
            elif perm_code.startswith('analytics:'):
                request.can_view_analytics = True

            # ========== Settings ==========
            elif perm_code in ('settings:read', 'general_settings:read'):
                request.can_view_settings = True
                request.can_manage_settings = True
            elif perm_code in ('settings:update', 'general_settings:update'):
                request.can_update_settings = True
                request.can_manage_settings = True
            elif perm_code == 'settings:delete':
                request.can_delete_settings = True
                request.can_manage_settings = True
            elif perm_code == 'settings:manage':
                request.can_view_settings = True
                request.can_update_settings = True
                request.can_delete_settings = True
                request.can_manage_settings = True

            # ========== Users (GRANULAR) ==========
            elif perm_code == 'users:read':
                request.can_view_users = True
                request.can_manage_users = True
            elif perm_code == 'users:create':
                request.can_create_users = True
                request.can_manage_users = True
            elif perm_code == 'users:update':
                request.can_update_users = True
                request.can_manage_users = True
            elif perm_code == 'users:delete':
                request.can_delete_users = True
                request.can_manage_users = True
            elif perm_code == 'users:manage':
                request.can_view_users = True
                request.can_create_users = True
                request.can_update_users = True
                request.can_delete_users = True
                request.can_manage_users = True

            # ========== Roles (GRANULAR) ==========
            elif perm_code == 'roles:read':
                request.can_view_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
            elif perm_code == 'roles:create':
                request.can_create_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
            elif perm_code == 'roles:update':
                request.can_update_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
            elif perm_code == 'roles:delete':
                request.can_delete_roles = True
                request.can_manage_roles = True
                request.can_manage_users = True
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
            elif perm_code in ('billing:upgrade', 'current_plan:upgrade', 'usage:upgrade'):
                request.can_upgrade_plan = True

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
            elif perm_code == 'usage:export':
                request.can_export_usage = True

            # ========== Resume Scoring ==========
            elif perm_code in ('scoring:read', 'scoring:export', 'scoring:download', 'scoring:delete', 'scoring:invite'):
                request.can_view_scoring = True
            elif perm_code == 'scoring:score':
                request.can_run_scoring = True

            # ========== AI Talent Match ==========
            elif perm_code in ('ai_match:read', 'ai_match:delete', 'ai_match:export'):
                request.can_view_ai_match = True
            elif perm_code in ('ai_match:run', 'ai_match:apply', 'ai_match:score'):
                request.can_run_ai_match = True

            # ========== AI Interviews ==========
            elif perm_code == 'ai_interviews:run':
                request.can_run_ai_interviews = True
            elif perm_code == 'ai_interview:read':
                request.can_view_ai_interviews = True
            elif perm_code == 'ai_interview:create':
                request.can_create_ai_interviews = True
            elif perm_code == 'ai_interview:update':
                request.can_update_ai_interviews = True
            elif perm_code == 'ai_interview:share':
                request.can_share_ai_interviews = True
            elif perm_code == 'ai_interview:invite':
                request.can_invite_ai_interviews = True
            elif perm_code == 'ai_interview:publish':
                request.can_publish_ai_interviews = True
            elif perm_code == 'ai_interview:archive':
                request.can_archive_ai_interviews = True
            elif perm_code == 'ai_interview:delete':
                request.can_delete_ai_interviews = True

            # ========== Other Features ==========
            elif perm_code == 'bulk_operations:execute':
                request.can_bulk_operations = True
            elif perm_code == 'export:execute':
                request.can_export = True
            elif perm_code == 'api:access':
                request.can_api_access = True

            # ========== Teams ==========
            elif perm_code in ('teams:view', 'teams:read'):
                request.can_view_teams = True
            elif perm_code == 'teams:export':
                request.can_export = True
                request.can_view_teams = True
            elif perm_code == 'teams:create':
                request.can_create_teams = True
                request.can_view_teams = True
            elif perm_code == 'teams:update':
                request.can_update_teams = True
                request.can_view_teams = True
            elif perm_code == 'teams:delete':
                request.can_delete_teams = True
                request.can_view_teams = True
            elif perm_code in ('teams:view_reports', 'team_usage:read'):
                request.can_view_team_usage = True
                request.can_view_teams = True

            # ========== Granular Billing & Settings View/Action Permissions ==========
            elif perm_code == 'current_plan:read':
                request.can_view_current_plan = True
            elif perm_code == 'payment_methods:read':
                request.can_view_payment_methods = True
            elif perm_code in ('billing_history:read', 'billing_history:view'):
                request.can_view_billing_history = True
            elif perm_code in ('refund_history:read', 'refund_history:view'):
                request.can_view_refund_history = True
            elif perm_code in ('dispute_history:read', 'dispute_history:view'):
                request.can_view_dispute_history = True
            elif perm_code == 'permissions_roles:read':
                request.can_view_permissions_roles = True
            elif perm_code == 'permissions_roles:update':
                request.can_manage_permissions_roles = True
                request.can_view_permissions_roles = True
            elif perm_code == 'api_management:read':
                request.can_view_api_management = True
            elif perm_code == 'api_management:update':
                request.can_manage_api_management = True
                request.can_view_api_management = True
            elif perm_code == 'branding:read':
                request.can_view_branding = True
            elif perm_code == 'branding:update':
                request.can_manage_branding = True
                request.can_view_branding = True
            elif perm_code == 'security_settings:read':
                request.can_view_security_settings = True
            elif perm_code == 'security_settings:update':
                request.can_manage_security_settings = True
                request.can_view_security_settings = True
            elif perm_code == 'payment_methods:create':
                request.can_add_payment_method = True
            elif perm_code == 'payment_methods:update':
                request.can_edit_payment_method = True
            elif perm_code == 'payment_methods:delete':
                request.can_delete_payment_method = True
            elif perm_code == 'settings:permissions_roles':
                request.can_manage_permissions_roles = True
            elif perm_code == 'settings:api_management':
                request.can_manage_api_management = True
            elif perm_code == 'settings:branding':
                request.can_manage_branding = True
            elif perm_code == 'support:security_settings':
                request.can_manage_security_settings = True
            elif perm_code == 'support:read':
                pass  # Support access is universal; no dedicated boolean needed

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

        # CRITICAL: Mark all permission booleans as "set" in Pydantic's field tracking.
        # The router sets these fields via direct assignment (request.can_create_jd = False),
        # but Pydantic's model_dump(exclude_unset=True) in the service ignores fields that
        # weren't present in the original HTTP request body. Without this, the DB retains
        # stale values from before the permission update (e.g. can_create_jd stays True
        # for a recruiter even after the admin removes jd:create).
        request.__pydantic_fields_set__.update([
            'can_create_jd', 'can_manage_jd', 'can_view_jd', 'can_update_jd', 'can_delete_jd',
            'can_archive_jd', 'can_disable_jd',
            'can_upload_resumes', 'can_view_resumes', 'can_create_resumes', 'can_view_resumes_granular',
            'can_update_resumes', 'can_delete_resumes',
            'can_access_internal_db', 'can_view_internal_db', 'can_create_internal_db',
            'can_update_internal_db', 'can_delete_internal_db',
            'can_create_assessments', 'can_view_assessments', 'can_update_assessments', 'can_delete_assessments',
            'can_view_hr_question_bank', 'can_create_hr_question_bank', 'can_update_hr_question_bank', 'can_delete_hr_question_bank',
            'can_view_analytics', 'can_view_analytics_granular', 'can_export_analytics',
            'can_manage_settings', 'can_view_settings', 'can_update_settings', 'can_delete_settings',
            'can_manage_users', 'can_view_users', 'can_create_users', 'can_update_users', 'can_delete_users',
            'can_manage_roles', 'can_view_roles', 'can_create_roles', 'can_update_roles', 'can_delete_roles',
            'can_view_billing', 'can_view_billing_granular', 'can_update_billing', 'can_manage_billing',
            'can_view_invoices', 'can_view_invoices_granular', 'can_create_invoices',
            'can_update_invoices', 'can_delete_invoices',
            'can_view_usage', 'can_view_usage_granular', 'can_manage_usage',
            'can_view_scoring', 'can_run_scoring', 'can_run_ai_interviews',
            'can_view_ai_interviews', 'can_create_ai_interviews', 'can_update_ai_interviews',
            'can_share_ai_interviews', 'can_invite_ai_interviews', 'can_publish_ai_interviews',
            'can_archive_ai_interviews', 'can_delete_ai_interviews',
            'can_view_ai_match', 'can_run_ai_match',
            'can_bulk_operations', 'can_export', 'can_api_access',
            'can_view_teams', 'can_create_teams', 'can_update_teams', 'can_delete_teams', 'can_view_team_usage',
            'can_download_assessment_pdf',
            'can_view_current_plan', 'can_view_payment_methods', 'can_view_billing_history',
            'can_view_refund_history', 'can_view_dispute_history',
            'can_view_permissions_roles', 'can_view_api_management', 'can_view_branding',
            'can_view_security_settings',
            'can_upgrade_plan', 'can_export_usage',
            'can_add_payment_method', 'can_edit_payment_method', 'can_delete_payment_method',
            'can_manage_permissions_roles', 'can_manage_api_management',
            'can_manage_branding', 'can_manage_security_settings',
        ])

    # user_service already declared at the beginning of function
    print(f"[UPDATE USER] Calling update_user service for user_id: {user_id}")
    print(f"[UPDATE USER] request.role = {getattr(request, 'role', 'NOT SET')}")
    print(f"[UPDATE USER] request.model_fields_set = {request.model_fields_set}")
    print(f"[UPDATE USER] 'role' in model_fields_set = {'role' in request.model_fields_set}")
    print(f"[UPDATE USER] request.can_view_scoring = {getattr(request, 'can_view_scoring', 'NOT SET')}")
    print(f"[UPDATE USER] request.permission_ids = {getattr(request, 'permission_ids', 'NOT SET')}")
    user = await user_service.update_user(
        user_id=user_id,
        data=request,
    )

    if not user:
        print(f"[UPDATE USER ERROR] ❌ Update returned None - user not found after update")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # ============================================================================
    # SUCCESS: User updated successfully in correct tenant schema
    # ============================================================================
    print(f"\n{'='*80}")
    print(f"[UPDATE USER SUCCESS] ✅ User updated successfully!")
    print(f"{'='*80}")
    print(f"  • User ID: {user.get('id')}")
    print(f"  • User Email: {user.get('email')}")
    print(f"  • User Role: {user.get('role')}")
    print(f"  • Tenant ID: {current_user.tenant_id}")
    print(f"  • Schema: {current_user.schema_name}")
    print(f"  • Can be edited multiple times: YES ✅")
    print(f"{'='*80}\n")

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

            # ✅ AUTO-SYNC: Only sync here if permission_ids are NOT also being updated.
            # If permission_ids are provided, the sync will run after that block (avoid double sync).
            if request.permission_ids is None:
                try:
                    from app.services.rbac import RBACService
                    await RBACService.sync_user_permissions_to_columns(db, user_id)
                    await db.commit()
                    print(f"[AUTO-SYNC] ✅ Synced permissions after role update for user: {user_id}")
                except Exception as sync_err:
                    print(f"[AUTO-SYNC] ⚠️ Failed to sync permissions after role update: {sync_err}")
                    await db.rollback()
        except Exception as e:
            print(f"[DEBUG] Failed to update user_role assignment: {e}")
            # Rollback to clear failed transaction state for existing tenants
            await db.rollback()

    # RBAC Integration: Update user_permissions table if permission_ids is provided
    if request.permission_ids is not None:
        from sqlalchemy import text
        from app.utils.tz import tz_now as _tz_now

        # Classifier: permission assignment audits accept ONLY "NONE" (success) or "SYSTEM" (failure).
        # Any other value indicates a programming error — coerce and warn rather than silently persist bad data.
        _PERM_AUDIT_VALID_ERROR_ORIGINS = frozenset({"NONE", "SYSTEM"})

        def _perm_audit_error_origin(value: str) -> str:
            if value not in _PERM_AUDIT_VALID_ERROR_ORIGINS:
                print(f"[AUDIT] ⚠️ Invalid error_origin '{value}' for permission assignment audit — "
                      f"must be NONE or SYSTEM. Coercing to SYSTEM.")
                return "SYSTEM"
            return value

        _perm_update_start = _tz_now()
        try:
            from app.services.rbac import RBACService
            await RBACService.ensure_user_permissions_table(db)

            # Special Rule: If can_run_scoring is enabled, auto-add Resume Upload + Resume Database Access
            permission_ids_to_apply = list(request.permission_ids)
            if hasattr(request, 'can_run_scoring') and request.can_run_scoring:
                # Fetch IDs for resumes:create and internal_db:read
                scoring_deps_result = await db.execute(
                    text("SELECT id FROM permissions WHERE code IN ('resumes:create', 'internal_db:read')")
                )
                scoring_dep_ids = [row[0] for row in scoring_deps_result.fetchall()]
                permission_ids_to_apply.extend(scoring_dep_ids)
                print(f"[PERMISSION DEPENDENCY] can_run_scoring=True → auto-enabled resumes:create + internal_db:read")

            # ✅ NEW: Apply permission cascading (remove child permissions when parent removed)
            from app.services.permission_cascading import (
                validate_and_cascade_permissions,
                get_permission_codes_from_ids,
                get_permission_ids_from_codes
            )

            # Get current permissions
            current_perms_result = await db.execute(
                text("""
                    SELECT p.code FROM user_permissions up
                    JOIN permissions p ON up.permission_id = p.id
                    WHERE up.user_id = :user_id
                """),
                {"user_id": str(user_id)}
            )
            current_perm_codes = [row[0] for row in current_perms_result.fetchall()]

            # Get new permission codes
            new_perm_codes = await get_permission_codes_from_ids(db, permission_ids_to_apply)

            # Apply cascading rules
            final_perm_codes, warnings = validate_and_cascade_permissions(new_perm_codes, current_perm_codes)
            if warnings:
                for warning in warnings:
                    print(f"[PERMISSION CASCADE] {warning}")

            # ✅ ENFORCE MANDATORY PERMISSIONS (cannot be removed)
            from app.config.mandatory_permissions import get_mandatory_permissions

            # Get user's role
            user_role_result = await db.execute(
                text("""
                    SELECT r.code FROM user_roles ur
                    JOIN roles r ON ur.role_id = r.id
                    WHERE ur.user_id = :user_id AND ur.is_active = true
                    LIMIT 1
                """),
                {"user_id": str(user_id)}
            )
            user_role_row = user_role_result.fetchone()
            user_role_code = user_role_row[0] if user_role_row else "standard_user"

            # Get mandatory permissions for this role
            mandatory_perms = get_mandatory_permissions(user_role_code)

            # Ensure mandatory permissions are included
            mandatory_count_before = len(final_perm_codes)
            final_perm_codes = list(set(final_perm_codes) | set(mandatory_perms))
            mandatory_count_after = len(final_perm_codes)

            if mandatory_count_after > mandatory_count_before:
                added_mandatory = set(mandatory_perms) - set(final_perm_codes)
                print(f"[MANDATORY PERMS] Auto-added mandatory permissions for {user_role_code}: {mandatory_perms}")

            # Convert back to IDs
            final_permission_ids = await get_permission_ids_from_codes(db, final_perm_codes)

            # Apply permission dependencies before updating
            extended_permission_ids = await apply_permission_dependencies(final_permission_ids, db)
            print(f"[DEBUG] Permission dependencies applied: {len(request.permission_ids)} → {len(extended_permission_ids)} permissions (with cascading)")

            # Delete old permission assignments
            await db.execute(
                text("DELETE FROM user_permissions WHERE user_id = :user_id"),
                {"user_id": str(user_id)}
            )

            # Insert new permission assignments — single bulk INSERT instead of N individual queries
            if extended_permission_ids:
                await db.execute(
                    text("""
                        INSERT INTO user_permissions (user_id, permission_id)
                        SELECT :user_id, unnest(CAST(:perm_ids AS int[]))
                        ON CONFLICT DO NOTHING
                    """),
                    {"user_id": str(user_id), "perm_ids": list(extended_permission_ids)}
                )

            await db.commit()
            print(f"[DEBUG] Updated user_permissions: user_id={user_id}, {len(extended_permission_ids)} permissions assigned")

            # ✅ AUTO-SYNC: Sync permissions to boolean columns immediately after permission change
            _db_cache_synced = False
            _db_cache_sync_error = None
            try:
                from app.services.rbac import RBACService
                await RBACService.sync_user_permissions_to_columns(db, user_id)
                await db.commit()
                _db_cache_synced = True
                print(f"[AUTO-SYNC] ✅ Synced permissions after permission update for user: {user_id}")
            except Exception as sync_err:
                _db_cache_sync_error = str(sync_err)
                print(f"[AUTO-SYNC] ⚠️ Failed to sync permissions after permission update: {sync_err}")
                # Don't fail update if sync fails
                await db.rollback()

            # ✅ Push instant permission update to the user's active WebSocket session(s)
            _ws_push_sent = False
            _ws_push_error = None
            try:
                await ws_manager.send_to_user(str(user_id), {
                    "type": "permissions_updated",
                    "data": {"message": "Your permissions have been updated"}
                })
                _ws_push_sent = True
                print(f"[WebSocket] Pushed permissions_updated to user {user_id}")
            except Exception as ws_err:
                _ws_push_error = str(ws_err)
                print(f"[WebSocket] Failed to push permissions_updated to user {user_id}: {ws_err}")

            # Audit: PERMISSION_UPDATE — tenant admin assigned permissions to user-role mapping
            # Includes all three inheritance recalculation layers for full traceability.
            try:
                from app.services.permission_cascading import get_permission_codes_from_ids

                # Layer 1 diff: net change requested by admin (after cascade + mandatory enforcement)
                _perms_added = sorted(set(final_perm_codes) - set(current_perm_codes))
                _perms_removed = sorted(set(current_perm_codes) - set(final_perm_codes))

                # Layer 2: dependency auto-added by apply_permission_dependencies
                _dep_extra_ids = set(extended_permission_ids) - set(final_permission_ids)
                _dep_auto_added = []
                if _dep_extra_ids:
                    _dep_auto_added = sorted(
                        await get_permission_codes_from_ids(db, list(_dep_extra_ids))
                    )

                # Layer 3: cascade warnings from validate_and_cascade_permissions
                _cascade_warnings = warnings if warnings else []

                _perm_audit_entry = await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.PERMISSION_UPDATE,
                    entity_type="USER_ROLE_ASSIGNMENT",
                    entity_id=str(user_id),
                    details={
                        "action_type": "ASSIGN",
                        "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                        "target_role": user_role_code,
                        # Net diff (direct + inherited)
                        "permissions_added": _perms_added,
                        "permissions_removed": _perms_removed,
                        "total_permissions_after": len(extended_permission_ids),
                        # Inheritance Layer 1: cascade rules (parent→child, dependency enforcement)
                        "cascade_warnings": _cascade_warnings,
                        # Inheritance Layer 2: business rule dependencies auto-resolved
                        "dependency_auto_added": _dep_auto_added,
                        # Inheritance Layer 3: mandatory baseline permissions enforced by role
                        "mandatory_permissions_enforced": sorted(mandatory_perms),
                        "update_result": "success",
                        # Billing impact — permission assignment never consumes units
                        "units_deducted": 0,
                        # Access cache refresh status
                        "access_cache_refresh": {
                            "db_columns_synced": _db_cache_synced,
                            "db_sync_error": _db_cache_sync_error,
                            "websocket_push_sent": _ws_push_sent,
                            "websocket_push_error": _ws_push_error,
                            "cache_refresh_status": "success" if (_db_cache_synced and _ws_push_sent) else (
                                "partial" if (_db_cache_synced or _ws_push_sent) else "failed"
                            ),
                        },
                    },
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="RBAC",
                    units_consumed=0,
                    error_origin=_perm_audit_error_origin("NONE"),
                    refund_flag="NO",
                )
                # Validate audit entry was actually persisted — log_audit returns None on DB failure
                if _perm_audit_entry is not None:
                    print(f"[AUDIT] ✅ Audit entry created in audit_logs: action=permission_update, "
                          f"id={_perm_audit_entry.id}, +{len(_perms_added)} -{len(_perms_removed)} for user {user_id}")
                else:
                    print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — permission_update INSERT failed silently for user {user_id}. "
                          f"Check [AUDIT-ERROR] logs above for root cause.")

                # Fire DEPENDENCY_CHAIN_RESOLVED if any inheritance recalculation occurred
                if _cascade_warnings or _dep_auto_added:
                    try:
                        _dep_audit_entry = await log_audit(
                            db=db,
                            tenant_id=current_user.tenant_id,
                            user_id=current_user.id,
                            action=AuditAction.DEPENDENCY_CHAIN_RESOLVED,
                            entity_type="USER_ROLE_ASSIGNMENT",
                            entity_id=str(user_id),
                            details={
                                "action_type": "ASSIGN",
                                "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                                "target_role": user_role_code,
                                "cascade_rules_applied": _cascade_warnings,
                                "dependency_rules_auto_added": _dep_auto_added,
                                "inheritance_recalculated": True,
                            },
                            ip_address=get_client_ip(req),
                            user_agent=req.headers.get("user-agent"),
                            auto_commit=True,
                            actor_role=current_user.role,
                            module_type="RBAC",
                            units_consumed=0,
                            error_origin=_perm_audit_error_origin("NONE"),
                            refund_flag="NO",
                        )
                        if _dep_audit_entry is not None:
                            print(f"[AUDIT] ✅ Audit entry created in audit_logs: action=dependency_chain_resolved, "
                                  f"id={_dep_audit_entry.id} for user {user_id}")
                        else:
                            print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — dependency_chain_resolved INSERT failed silently for user {user_id}")
                    except Exception as _dep_audit_e:
                        print(f"[AUDIT] Failed to log dependency_chain_resolved: {_dep_audit_e}")

            except Exception as _perm_audit_e:
                print(f"[AUDIT] Failed to log permission_update: {_perm_audit_e}")

        except Exception as e:
            print(f"[DEBUG] Failed to update user_permissions: {e}")
            # Rollback to clear failed transaction state
            await db.rollback()

            # Failure audit — write AFTER rollback so the session is clean.
            # auto_commit=True makes this its own atomic transaction, independent
            # of the failed permission-update transaction.
            _perm_fail_time = _tz_now()
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.PERMISSION_UPDATE,
                    entity_type="USER_ROLE_ASSIGNMENT",
                    entity_id=str(user_id),
                    details={
                        "action_type": "ASSIGN",
                        "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                        "update_result": "failed",
                        "failure_reason": str(e),
                        # Billing impact — no units consumed even on failure
                        "units_deducted": 0,
                    },
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="RBAC",
                    units_consumed=0,
                    session_start_time=_perm_update_start,
                    interruption_time=_perm_fail_time,
                    session_end_time=_perm_fail_time,
                    error_origin=_perm_audit_error_origin("SYSTEM"),
                    error_code="PERMISSION_UPDATE_DB_FAILURE",
                    refund_flag="NO",
                )
                print(f"[AUDIT] ✅ Failure audit created: permission_update error_origin=SYSTEM for user {user_id}")
            except Exception as _fail_audit_e:
                print(f"[AUDIT] ⚠️ Failed to write failure audit for permission_update: {_fail_audit_e}")

            # ✅ CRITICAL: Raise HTTP 500 so the frontend knows the permission update failed.
            # Without this, the endpoint returns 200 OK even though permissions were NOT saved,
            # causing the UI to silently "succeed" and show stale role-default permissions on next open.
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "PERMISSION_UPDATE_FAILED",
                    "message": "Failed to save permissions. Please try again.",
                },
            )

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
            details={"updated_fields": list(update_data.keys())},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log user update: {e}")

    # Log role change separately if role was changed
    if is_role_changing:
        try:
            old_role = existing_user.get("role", "")
            new_role = user.get("role", "")
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_ROLE_CHANGE,
                entity_type="user",
                entity_id=user_id,
                details={
                    "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                    "old_role": old_role,
                    "new_role": new_role,
                    "changed_by_id": str(current_user.id),
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
            )
            print(f"[AUDIT] ✅ Logged role change: {old_role} → {new_role} for user {user.get('email')}")
        except Exception as e:
            print(f"[AUDIT] Failed to log role change: {e}")

    # Re-fetch user from DB to reflect final state after all sync operations.
    # The `user` variable captured earlier may be stale (sync_user_permissions_to_columns
    # can overwrite boolean columns after update_user service runs).
    try:
        fresh_user = await user_service.get_user_by_id(user_id)
        if fresh_user:
            user = fresh_user
            print(f"[UPDATE USER] ✅ Re-fetched user from DB for accurate response")
    except Exception as refetch_err:
        print(f"[UPDATE USER] ⚠️ Failed to re-fetch user after sync: {refetch_err}")
        # Fall back to pre-sync user data

    # Fetch updated permission_ids to include in response (like GET endpoint does)
    print(f"[UPDATE USER] Fetching updated permission_ids for response...")
    try:
        perm_result = await db.execute(
            text("""
                SELECT permission_id FROM user_permissions
                WHERE user_id = :user_id
            """),
            {"user_id": str(user_id)}
        )
        updated_permission_ids = [row[0] for row in perm_result.fetchall()]
        print(f"[UPDATE USER] ✓ Returning {len(updated_permission_ids)} permission IDs in response")
    except Exception as e:
        print(f"[UPDATE USER] ❌ Error fetching permission IDs for response: {e}")
        updated_permission_ids = []

    response = dict_to_response(user, current_user.tenant_id)
    response["permission_ids"] = updated_permission_ids
    return response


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
    from app.utils.tz import tz_now
    session_start = tz_now()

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
        current_user_role=current_user.role,
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "LAST_ADMIN_DEACTIVATION_BLOCKED",
                "message": error_message,
            }
        )

    try:
        user_service = TenantUserService(db)

        # Get user info before deactivation for audit
        user_info = await user_service.get_user_by_id(user_id=user_id)

        success = await user_service.delete_user(user_id=user_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        # Verify deactivation was applied in DB (is_active = false)
        from sqlalchemy import text as _text
        _verify_row = await db.execute(
            _text("SELECT is_active FROM users WHERE id = :id"),
            {"id": user_id},
        )
        _verify = _verify_row.fetchone()
        _is_active_in_db = _verify[0] if _verify else None
        _deactivation_verified = _is_active_in_db is False
        if _deactivation_verified:
            print(f"[USER] ✅ DEACTIVE status enforced: user {user_id} is_active={_is_active_in_db} in DB (status=DEACTIVE confirmed)")
        else:
            print(f"[USER] ⚠️ DEACTIVE status NOT confirmed in DB for user {user_id}: is_active={_is_active_in_db}")

        # TC2+TC3: Access revocation — invalidate all active sessions so tokens stop working immediately
        _sessions_revoked = 0
        _sessions_remaining_active = None
        try:
            _revoke_result = await main_db.execute(
                _text("UPDATE user_sessions SET is_valid = false WHERE user_id = :uid AND is_valid = true"),
                {"uid": user_id},
            )
            _sessions_revoked = _revoke_result.rowcount or 0
            await main_db.commit()
            print(f"[USER] ✅ Revoked {_sessions_revoked} active session(s) for deactivated user {user_id}")
            # TC3: Verify no active sessions remain after revocation
            _check_result = await main_db.execute(
                _text("SELECT COUNT(*) FROM user_sessions WHERE user_id = :uid AND is_valid = true"),
                {"uid": user_id},
            )
            _sessions_remaining_active = _check_result.scalar() or 0
            if _sessions_remaining_active == 0:
                print(f"[USER] ✅ Session invalidation verified: 0 active sessions remain for user {user_id}")
            else:
                print(f"[USER] ⚠️ Session invalidation incomplete: {_sessions_remaining_active} active session(s) still remain for user {user_id}")
        except Exception as _rev_e:
            print(f"[USER] ⚠️ Failed to revoke/verify sessions for user {user_id}: {_rev_e}")

        # Log audit
        session_end = tz_now()
        _deactivate_audit = await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_DEACTIVATE,
            entity_type="USER",
            entity_id=user_id,
            details={
                "action_type": "DEACTIVATE",
                "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                "target_user_role": user_info.get("role") if user_info else None,
                "old_status": "ACTIVE",
                "new_status": "DEACTIVE",
                "deactivation_verified": _deactivation_verified,
                "is_active_in_db": _is_active_in_db,
                "session_invalidation": {
                    "sessions_revoked": _sessions_revoked,
                    "sessions_remaining_active": _sessions_remaining_active,
                    "invalidation_verified": _sessions_remaining_active == 0 if _sessions_remaining_active is not None else None,
                },
                "units_deducted": -1,
            },
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
            module_type="USER_MANAGEMENT",
            units_consumed=-1,
            unit_type="max_seats",
            session_start_time=session_start,
            session_end_time=session_end,
            total_session_duration=int((session_end - session_start).total_seconds()),
            error_origin="NONE",
            error_code=None,
            refund_flag="YES",
        )
        if _deactivate_audit is not None:
            print(f"[AUDIT] ✅ Audit entry created in audit_logs: action=user_deactivate, id={_deactivate_audit.id}")
        else:
            print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — user_deactivate INSERT failed silently for user {user_id}")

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

    except HTTPException:
        raise
    except Exception as e:
        # AL08: Log system failure audit
        try:
            session_end = tz_now()
            err_name = type(e).__name__.lower()
            err_module = (type(e).__module__ or "").lower()
            err_str = str(e).lower()
            if (
                any(kw in err_name for kw in ("database", "sql", "asyncpg", "operational"))
                or any(kw in err_module for kw in ("asyncpg", "sqlalchemy"))
                or any(kw in err_str for kw in ("deadlock", "unique constraint", "foreign key"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"
            print(f"[USER] error_code classified as: {error_code} "
                  f"(exception={type(e).__name__}, module={type(e).__module__})")

            _deactivate_fail_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_DEACTIVATE,
                entity_type="USER",
                entity_id=user_id,
                details={
                    "action_type": "DEACTIVATE",
                    "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                    "error_classification": error_code,
                    "error_code_recorded": error_code,
                    "error_message": type(e).__name__,
                    "units_deducted": 0,
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="USER_MANAGEMENT",
                units_consumed=0,
                session_start_time=session_start,
                interruption_time=session_end,
                session_end_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="NO",
            )
            _deactivate_fail_entry = None
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                ) as fresh_db:
                    _deactivate_fail_entry = await log_audit(db=fresh_db, **_deactivate_fail_kwargs)
            except Exception as _fresh_e:
                print(f"[AUDIT] ⚠️ Fresh session failed for deactivate failure audit: {_fresh_e}")
                _deactivate_fail_entry = await log_audit(db=db, **_deactivate_fail_kwargs)
            if _deactivate_fail_entry is not None:
                print(f"[AUDIT] ✅ Failure audit created: user_deactivate {error_code}, id={_deactivate_fail_entry.id}")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — user_deactivate failure INSERT failed silently for user {user_id}")
        except Exception as _audit_fail_e:
            print(f"[AUDIT] ⚠️ Failed to log deactivate failure audit: {_audit_fail_e}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to deactivate user",
        )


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
    from app.utils.tz import tz_now
    session_start = tz_now()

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
        current_user_role=current_user.role,
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "LAST_ADMIN_DEACTIVATION_BLOCKED",
                "message": error_message,
            }
        )

    try:
        user_service = TenantUserService(db)

        # Get user info before deactivation for audit
        user_info = await user_service.get_user_by_id(user_id=user_id)

        success = await user_service.delete_user(user_id=user_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        # Verify deactivation was applied in DB (is_active = false)
        from sqlalchemy import text as _text
        _verify_row = await db.execute(
            _text("SELECT is_active FROM users WHERE id = :id"),
            {"id": user_id},
        )
        _verify = _verify_row.fetchone()
        _is_active_in_db = _verify[0] if _verify else None
        _deactivation_verified = _is_active_in_db is False
        if _deactivation_verified:
            print(f"[USER] ✅ DEACTIVE status enforced: user {user_id} is_active={_is_active_in_db} in DB (status=DEACTIVE confirmed)")
        else:
            print(f"[USER] ⚠️ DEACTIVE status NOT confirmed in DB for user {user_id}: is_active={_is_active_in_db}")

        # TC2+TC3: Access revocation — invalidate all active sessions so tokens stop working immediately
        _sessions_revoked = 0
        _sessions_remaining_active = None
        try:
            _revoke_result = await main_db.execute(
                _text("UPDATE user_sessions SET is_valid = false WHERE user_id = :uid AND is_valid = true"),
                {"uid": user_id},
            )
            _sessions_revoked = _revoke_result.rowcount or 0
            await main_db.commit()
            print(f"[USER] ✅ Revoked {_sessions_revoked} active session(s) for deactivated user {user_id}")
            # TC3: Verify no active sessions remain after revocation
            _check_result = await main_db.execute(
                _text("SELECT COUNT(*) FROM user_sessions WHERE user_id = :uid AND is_valid = true"),
                {"uid": user_id},
            )
            _sessions_remaining_active = _check_result.scalar() or 0
            if _sessions_remaining_active == 0:
                print(f"[USER] ✅ Session invalidation verified: 0 active sessions remain for user {user_id}")
            else:
                print(f"[USER] ⚠️ Session invalidation incomplete: {_sessions_remaining_active} active session(s) still remain for user {user_id}")
        except Exception as _rev_e:
            print(f"[USER] ⚠️ Failed to revoke/verify sessions for user {user_id}: {_rev_e}")

        # Log audit
        session_end = tz_now()
        _deactivate_audit = await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_DEACTIVATE,
            entity_type="USER",
            entity_id=user_id,
            details={
                "action_type": "DEACTIVATE",
                "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                "target_user_role": user_info.get("role") if user_info else None,
                "old_status": "ACTIVE",
                "new_status": "DEACTIVE",
                "deactivation_verified": _deactivation_verified,
                "is_active_in_db": _is_active_in_db,
                "session_invalidation": {
                    "sessions_revoked": _sessions_revoked,
                    "sessions_remaining_active": _sessions_remaining_active,
                    "invalidation_verified": _sessions_remaining_active == 0 if _sessions_remaining_active is not None else None,
                },
                "units_deducted": -1,
            },
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
            module_type="USER_MANAGEMENT",
            units_consumed=-1,
            unit_type="max_seats",
            session_start_time=session_start,
            session_end_time=session_end,
            total_session_duration=int((session_end - session_start).total_seconds()),
            error_origin="NONE",
            error_code=None,
            refund_flag="YES",
        )
        if _deactivate_audit is not None:
            print(f"[AUDIT] ✅ Audit entry created in audit_logs: action=user_deactivate, id={_deactivate_audit.id}")
        else:
            print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — user_deactivate INSERT failed silently for user {user_id}")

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

    except HTTPException:
        raise
    except Exception as e:
        # AL08: Log system failure audit
        try:
            session_end = tz_now()
            err_name = type(e).__name__.lower()
            err_module = (type(e).__module__ or "").lower()
            err_str = str(e).lower()
            if (
                any(kw in err_name for kw in ("database", "sql", "asyncpg", "operational"))
                or any(kw in err_module for kw in ("asyncpg", "sqlalchemy"))
                or any(kw in err_str for kw in ("deadlock", "unique constraint", "foreign key"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"
            print(f"[USER] error_code classified as: {error_code} "
                  f"(exception={type(e).__name__}, module={type(e).__module__})")

            _deactivate_fail_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_DEACTIVATE,
                entity_type="USER",
                entity_id=user_id,
                details={
                    "action_type": "DEACTIVATE",
                    "target_user_id": user_info.get("user_display_id") or str(user_id) if user_info else str(user_id),
                    "error_classification": error_code,
                    "error_code_recorded": error_code,
                    "error_message": type(e).__name__,
                    "units_deducted": 0,
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="USER_MANAGEMENT",
                units_consumed=0,
                session_start_time=session_start,
                interruption_time=session_end,
                session_end_time=session_end,
                total_session_duration=int((session_end - session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="NO",
            )
            _deactivate_fail_entry = None
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                ) as fresh_db:
                    _deactivate_fail_entry = await log_audit(db=fresh_db, **_deactivate_fail_kwargs)
            except Exception as _fresh_e:
                print(f"[AUDIT] ⚠️ Fresh session failed for deactivate failure audit: {_fresh_e}")
                _deactivate_fail_entry = await log_audit(db=db, **_deactivate_fail_kwargs)
            if _deactivate_fail_entry is not None:
                print(f"[AUDIT] ✅ Failure audit created: user_deactivate {error_code}, id={_deactivate_fail_entry.id}")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — user_deactivate failure INSERT failed silently for user {user_id}")
        except Exception as _audit_fail_e:
            print(f"[AUDIT] ⚠️ Failed to log deactivate failure audit: {_audit_fail_e}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to deactivate user",
        )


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
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.USER_ACTIVATE,
            entity_type="user",
            entity_id=user_id,
            details={
                "target_user_email": user_info.get("email") if user_info else None,
                "target_user_name": user_info.get("full_name") if user_info else None,
                "target_user_role": user_info.get("role") if user_info else None,
                "old_status": "inactive",
                "new_status": "active",
                "activated_by_id": str(current_user.id),
                "activated_by_email": current_user.email,
                "activated_by_name": current_user.name or current_user.email,
            },
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
            units_consumed=1,
            unit_type="max_seats",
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


@router.post("/sync-all-permissions")
async def sync_all_user_permissions(
    current_user: CurrentUser = Depends(require_rbac_permission("users:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Sync permissions to boolean columns for ALL users in the tenant.

    This is useful when:
    - RBAC roles have been updated and existing users need re-sync
    - Boolean columns are out of sync with RBAC permissions
    - After migrating or updating permission system

    Only users with users:update permission can trigger this.
    """
    from app.services.rbac import RBACService
    from sqlalchemy import select, text
    from app.models.user import User

    print(f"\n{'='*80}")
    print(f"[BULK SYNC] Starting permission sync for all users in tenant {current_user.tenant_id}")
    print(f"[BULK SYNC] Initiated by: {current_user.email}")
    print(f"{'='*80}\n")

    # Get all active users in the tenant
    result = await db.execute(
        select(User.id, User.email).where(User.is_active == True)
    )
    users = result.fetchall()

    if not users:
        print(f"[BULK SYNC] No active users found")
        return {
            "success": True,
            "message": "No active users to sync",
            "total_users": 0,
            "synced": 0,
            "failed": 0,
        }

    print(f"[BULK SYNC] Found {len(users)} active users to sync")

    synced_count = 0
    failed_count = 0
    failed_users = []

    for user_id, user_email in users:
        try:
            await RBACService.sync_user_permissions_to_columns(db, user_id)
            synced_count += 1
            print(f"[BULK SYNC] ✅ Synced: {user_email}")
        except Exception as e:
            failed_count += 1
            failed_users.append({"email": user_email, "error": str(e)})
            print(f"[BULK SYNC] ❌ Failed: {user_email} - {str(e)}")

    await db.commit()

    print(f"\n{'='*80}")
    print(f"[BULK SYNC] Complete!")
    print(f"[BULK SYNC] Total: {len(users)} | Synced: {synced_count} | Failed: {failed_count}")
    print(f"{'='*80}\n")

    return {
        "success": True,
        "message": f"Synced {synced_count} of {len(users)} users",
        "total_users": len(users),
        "synced": synced_count,
        "failed": failed_count,
        "failed_users": failed_users if failed_users else None,
    }
