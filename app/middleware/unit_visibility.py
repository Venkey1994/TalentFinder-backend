"""
UN06: Unit & Usage Visibility Controls

Role-based access control for unit pool visibility and usage data.

Visibility Rules:
- Tenant Admin: Full visibility (all unit data, all users, all details)
- Standard User: Own consumption + team summary only
- Billing Manager: Billing summaries only (no user-level details)
"""
from typing import Optional, Dict, List, Any
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func

from app.models.unit_pool import UnitConsumptionLog
from app.dependencies import CurrentUser


class VisibilityLevel:
    """UN06 AC1: Visibility levels by role"""
    FULL = "FULL"                    # Tenant Admin: Full visibility
    OWN_AND_TEAM = "OWN_AND_TEAM"    # Standard User: Own + team summary
    BILLING_ONLY = "BILLING_ONLY"    # Billing Manager: Aggregated billing data
    NONE = "NONE"                    # No access


def get_visibility_level(user_role: str) -> str:
    """
    UN06 AC1: Determine visibility level based on user role.

    Args:
        user_role: User's role (tenant_admin, standard_user, billing_manager, recruiter, etc.)

    Returns:
        VisibilityLevel constant
    """
    role_lower = user_role.lower() if user_role else ""

    # Tenant Admin: Full visibility
    if role_lower in ["tenant_admin", "admin", "owner"]:
        return VisibilityLevel.FULL

    # JD02B: Recruiter - Full visibility to units (needed for scoring/assessment workflows)
    # Recruiters need to see available units to perform their work effectively
    if role_lower in ["recruiter"]:
        return VisibilityLevel.FULL

    # Billing Manager: Billing summaries only
    if role_lower in ["billing_manager", "finance"]:
        return VisibilityLevel.BILLING_ONLY

    # Standard User: Own consumption + team summary
    if role_lower in ["standard_user", "user", "member"]:
        return VisibilityLevel.OWN_AND_TEAM

    # Viewer: Own and team visibility (read-only)
    if role_lower in ["viewer"]:
        return VisibilityLevel.OWN_AND_TEAM

    # Default: No access
    return VisibilityLevel.NONE


def can_view_full_pool_status(user_role: str) -> bool:
    """
    UN06 AC1: Check if user can view full tenant pool status.

    Only Tenant Admin can view:
    - Total allocated units
    - Total consumed units
    - Available units
    - Billing cycle details

    Args:
        user_role: User's role

    Returns:
        True if user can view full pool status
    """
    visibility = get_visibility_level(user_role)
    return visibility == VisibilityLevel.FULL


def can_view_user_level_consumption(user_role: str, viewing_user_id: UUID, target_user_id: UUID) -> bool:
    """
    UN06 AC1 & AC4: Check if user can view another user's consumption details.

    Rules:
    - Tenant Admin: Can view all users
    - Standard User: Can view only their own consumption
    - Billing Manager: Cannot view user-level details

    Args:
        user_role: Viewer's role
        viewing_user_id: ID of user requesting the view
        target_user_id: ID of user whose data is being viewed

    Returns:
        True if user can view the target user's consumption
    """
    visibility = get_visibility_level(user_role)

    # Tenant Admin: Full visibility
    if visibility == VisibilityLevel.FULL:
        return True

    # Standard User: Only own consumption
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        return viewing_user_id == target_user_id

    # Billing Manager: No user-level access
    if visibility == VisibilityLevel.BILLING_ONLY:
        return False

    return False


def can_view_team_summary(user_role: str) -> bool:
    """
    UN06 AC1 & AC5: Check if user can view team-level summaries.

    Rules:
    - Tenant Admin: Yes (all teams)
    - Standard User: Yes (own team only)
    - Billing Manager: No (only tenant-wide billing summaries)

    Args:
        user_role: User's role

    Returns:
        True if user can view team summaries
    """
    visibility = get_visibility_level(user_role)
    return visibility in [VisibilityLevel.FULL, VisibilityLevel.OWN_AND_TEAM]


def can_view_billing_summary(user_role: str) -> bool:
    """
    UN06 AC1: Check if user can view billing summaries.

    Rules:
    - Tenant Admin: Yes
    - Standard User: No
    - Billing Manager: Yes

    Args:
        user_role: User's role

    Returns:
        True if user can view billing summaries
    """
    visibility = get_visibility_level(user_role)
    return visibility in [VisibilityLevel.FULL, VisibilityLevel.BILLING_ONLY]


def filter_pool_status(pool_status: Dict, user_role: str) -> Dict:
    """
    UN06 AC1 & AC4: Filter pool status based on user role.

    Tenant Admin: Full details
    Standard User: Hidden (returns empty/restricted message)
    Billing Manager: Aggregated billing view only

    Args:
        pool_status: Full pool status dict
        user_role: User's role

    Returns:
        Filtered pool status based on role
    """
    visibility = get_visibility_level(user_role)

    # Tenant Admin: Full visibility
    if visibility == VisibilityLevel.FULL:
        return pool_status

    # Billing Manager: Billing summary only (no detailed consumption tracking)
    if visibility == VisibilityLevel.BILLING_ONLY:
        return {
            unit_type: {
                "unit_type": data["unit_type"],
                "unit_name": data["unit_name"],
                "total_allocated": data["total_allocated"],
                "total_consumed": data["total_consumed"],
                "usage_percentage": data["usage_percentage"],
                "billing_cycle_start": data.get("billing_cycle_start"),
                "billing_cycle_end": data.get("billing_cycle_end"),
                # Hide granular details
                "available_units": "*** RESTRICTED ***",
                "last_consumption_at": None,
                "subscription_type": data.get("subscription_type"),
            }
            for unit_type, data in pool_status.items()
        }

    # Standard User: No access to pool status
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        return {
            "error": "INSUFFICIENT_PERMISSIONS",
            "message": "Standard users cannot view tenant-wide unit pool status. View your own consumption via /consumption-history instead.",
        }

    # Default: No access
    return {
        "error": "FORBIDDEN",
        "message": "You do not have permission to view unit pool status.",
    }


def filter_consumption_logs(
    logs: List[Dict],
    user_role: str,
    viewing_user_id: UUID,
    team_id: Optional[UUID] = None,
) -> List[Dict]:
    """
    UN06 AC1, AC4, AC5: Filter consumption logs based on user role.

    Tenant Admin: All logs
    Standard User: Only own consumption
    Billing Manager: No access to consumption logs (use summaries instead)

    Args:
        logs: Full consumption logs
        user_role: User's role
        viewing_user_id: ID of user viewing the logs
        team_id: Optional team ID for team filtering

    Returns:
        Filtered logs based on role
    """
    visibility = get_visibility_level(user_role)

    # Tenant Admin: Full visibility
    if visibility == VisibilityLevel.FULL:
        return logs

    # Standard User: Only own consumption
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        return [
            log for log in logs
            if log.get("user_id") == str(viewing_user_id)
        ]

    # Billing Manager: No access to detailed consumption logs
    if visibility == VisibilityLevel.BILLING_ONLY:
        return []

    # Default: No access
    return []


def filter_usage_summary(
    summary: Dict,
    user_role: str,
    viewing_user_id: UUID,
) -> Dict:
    """
    UN06 AC1 & AC4: Filter usage summary based on user role.

    Tenant Admin: Full aggregated summary
    Standard User: Not applicable (redirected to own consumption)
    Billing Manager: Billing-focused summary (no user details)

    Args:
        summary: Full usage summary
        user_role: User's role
        viewing_user_id: ID of user viewing the summary

    Returns:
        Filtered summary based on role
    """
    visibility = get_visibility_level(user_role)

    # Tenant Admin: Full visibility
    if visibility == VisibilityLevel.FULL:
        return summary

    # Billing Manager: Billing summary (remove sensitive operational details)
    if visibility == VisibilityLevel.BILLING_ONLY:
        return {
            "period": summary.get("period"),
            "by_type": summary.get("by_type"),
            "current_balances": {
                unit_type: {
                    "total_allocated": data.get("total_allocated"),
                    "total_consumed": data.get("total_consumed"),
                    "usage_percentage": data.get("usage_percentage"),
                }
                for unit_type, data in summary.get("current_balances", {}).items()
            },
            "note": "Detailed operational data hidden for billing role",
        }

    # Standard User: Not allowed (should use own consumption endpoint)
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        return {
            "error": "INSUFFICIENT_PERMISSIONS",
            "message": "Standard users cannot view tenant-wide usage summary. View your own consumption via /consumption-history instead.",
        }

    # Default: No access
    return {
        "error": "FORBIDDEN",
        "message": "You do not have permission to view usage summary.",
    }


async def log_data_access(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    user_role: str,
    data_scope: str,
    endpoint: str,
    filters_applied: Optional[Dict] = None,
):
    """
    UN06 AC6: Audit log for unit and usage data access.

    Logs:
    - Tenant ID
    - User ID
    - Role
    - Data scope accessed (pool_status, consumption_history, usage_summary)
    - Timestamp
    - Filters applied (if any)

    Args:
        db: Database session
        tenant_id: Tenant ID
        user_id: User ID accessing the data
        user_role: User's role
        data_scope: Type of data accessed (pool_status, consumption_history, etc.)
        endpoint: API endpoint accessed
        filters_applied: Optional dict of filters (unit_type, date_range, etc.)
    """
    from app.models.unit_pool import UnitAdjustmentLog

    # Log as a special "DATA_ACCESS" adjustment entry
    # (reusing existing audit table for simplicity)
    log = UnitAdjustmentLog(
        tenant_id=tenant_id,
        unit_type="N/A",  # Not applicable for access logs
        action_type="DATA_ACCESS",
        units_amount=0,  # Not applicable
        balance_before=0,
        balance_after=0,
        actor_type="USER",
        actor_id=user_id,
        actor_email=None,  # Will be populated if available
        actor_name=None,
        reason=f"Unit data access: {data_scope}",
        notes=f"Endpoint: {endpoint}, Role: {user_role}, Filters: {filters_applied or 'None'}",
        reference_type="data_access",
        reference_id=str(user_id),
    )
    db.add(log)
    await db.flush()


def check_tenant_status_for_visibility(tenant_status: str) -> tuple[bool, Optional[str]]:
    """
    UN06 AC7: Enforce tenant status restrictions on data visibility.

    SUSPENDED or EXPIRED tenants:
    - Cannot view unit pool data
    - Get clear error message

    Args:
        tenant_status: Tenant's current status

    Returns:
        Tuple of (is_allowed, error_message)
    """
    if tenant_status in ["SUSPENDED", "Suspended"]:
        return False, "Your organization's account is suspended. Unit data access is restricted. Please contact support."

    if tenant_status in ["EXPIRED", "Expired"]:
        return False, "Your organization's subscription has expired. Unit data access is restricted. Please renew to continue."

    # ACTIVE, TRIAL: Allowed
    return True, None


# Helper function to aggregate team-level summary
async def get_team_consumption_summary(
    db: AsyncSession,
    tenant_id: UUID,
    team_id: UUID,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
) -> Dict:
    """
    UN06 AC5: Get team-level consumption summary for Standard Users.

    Returns aggregated team consumption without exposing individual user details.

    Args:
        db: Database session
        tenant_id: Tenant ID
        team_id: Team ID
        start_date: Optional start date filter
        end_date: Optional end date filter

    Returns:
        Team consumption summary
    """
    # Build query for team consumption
    query = select(
        UnitConsumptionLog.unit_type,
        func.sum(UnitConsumptionLog.units_consumed).label("total_consumed"),
        func.count(UnitConsumptionLog.id).label("consumption_count"),
    ).where(
        and_(
            UnitConsumptionLog.tenant_id == tenant_id,
            UnitConsumptionLog.status == "SUCCESS",
            # TODO: Add team_id filter when team structure is implemented
            # For now, this is a placeholder for team filtering
        )
    )

    if start_date:
        query = query.where(UnitConsumptionLog.created_at >= start_date)
    if end_date:
        query = query.where(UnitConsumptionLog.created_at <= end_date)

    query = query.group_by(UnitConsumptionLog.unit_type)

    result = await db.execute(query)
    rows = result.all()

    return {
        "team_id": str(team_id),
        "by_type": {
            row.unit_type: {
                "total_consumed": float(row.total_consumed or 0),
                "consumption_count": row.consumption_count,
            }
            for row in rows
        },
        "note": "Team summary does not expose individual user consumption",
    }
