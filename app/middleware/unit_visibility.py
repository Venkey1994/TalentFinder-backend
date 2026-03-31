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
from sqlalchemy import select, and_, func, text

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

    # JD02B: Recruiter - Own+team visibility (AC2/AC5: recruiters see own team usage, not all teams)
    if role_lower in ["recruiter"]:
        return VisibilityLevel.OWN_AND_TEAM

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
    import logging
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
    try:
        async with db.begin_nested():
            db.add(log)
            await db.flush()
    except Exception as exc:
        logging.warning(
            "[LOG_DATA_ACCESS] Audit log skipped (table missing or DB error): %s", exc
        )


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


# Helper function to get user's current team
async def get_user_team(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
) -> Optional[Dict]:
    """
    Team-Level Usage Visibility: Get user's current team membership.

    IMPORTANT: Must be called with a tenant DB session (get_tenant_db),
    since teams/team_members tables are in tenant schemas.

    Args:
        db: Tenant database session (NOT landlord DB)
        tenant_id: Tenant ID
        user_id: User ID

    Returns:
        Dict with team_id and team_name if user is in a team, None otherwise
    """
    from app.models.team import Team, team_members

    try:
        query = select(
            Team.id,
            Team.name,
        ).select_from(
            team_members.join(Team, team_members.c.team_id == Team.id)
        ).where(
            and_(
                team_members.c.user_id == user_id,
                Team.tenant_id == tenant_id,
                Team.is_active == True,
            )
        ).limit(1)  # User can be in multiple teams, get primary/first

        result = await db.execute(query)
        row = result.first()

        if row:
            return {
                "team_id": row.id,
                "team_name": row.name,
            }
    except Exception as e:
        print(f"[TEAM-LOOKUP] Warning: Failed to look up user team: {e}")
    return None


# Helper function to get all user's teams
async def get_user_teams(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
) -> List[Dict]:
    """
    Team-Level Usage Visibility: Get all teams a user belongs to.

    IMPORTANT: Must be called with a tenant DB session (get_tenant_db),
    since teams/team_members tables are in tenant schemas.

    Args:
        db: Tenant database session (NOT landlord DB)
        tenant_id: Tenant ID
        user_id: User ID

    Returns:
        List of dicts with team_id and team_name
    """
    from app.models.team import Team, team_members

    try:
        query = select(
            Team.id,
            Team.name,
        ).select_from(
            team_members.join(Team, team_members.c.team_id == Team.id)
        ).where(
            and_(
                team_members.c.user_id == user_id,
                Team.tenant_id == tenant_id,
                Team.is_active == True,
            )
        )

        result = await db.execute(query)
        rows = result.all()

        return [{"team_id": row.id, "team_name": row.name} for row in rows]
    except Exception as e:
        print(f"[TEAM-LOOKUP] Warning: Failed to look up user teams: {e}")
        return []


# Helper function to check if user can view a specific team's data
async def can_user_view_team(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    user_role: str,
    target_team_id: UUID,
) -> bool:
    """
    Team-Level Usage Visibility: Check if user can view a specific team's usage data.

    Rules:
    - Tenant Admin: Can view all teams
    - Standard User/Viewer: Can only view teams they belong to
    - Billing Manager: Cannot view team-level details

    Args:
        db: Database session
        tenant_id: Tenant ID
        user_id: User ID
        user_role: User's role
        target_team_id: Team ID to check access for

    Returns:
        True if user can view the team's data
    """
    visibility = get_visibility_level(user_role)

    # Tenant Admin/Recruiter: Full visibility
    if visibility == VisibilityLevel.FULL:
        return True

    # Billing Manager: No team-level visibility
    if visibility == VisibilityLevel.BILLING_ONLY:
        return False

    # Standard User/Viewer: Check if user is in the team
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        user_teams = await get_user_teams(db, tenant_id, user_id)
        return any(t["team_id"] == target_team_id for t in user_teams)

    return False


# Helper function to aggregate team-level summary
async def get_team_consumption_summary(
    db: AsyncSession,
    tenant_id: UUID,
    team_id: UUID,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    include_team_name: bool = True,
    tenant_db: Optional[AsyncSession] = None,
) -> Dict:
    """
    Team-Level Usage Visibility: Get team-level consumption summary.

    Returns aggregated team consumption without exposing individual user details.
    Uses team_id stored in consumption logs for historical accuracy.

    Args:
        db: Landlord database session (for consumption logs)
        tenant_id: Tenant ID
        team_id: Team ID
        start_date: Optional start date filter
        end_date: Optional end date filter
        include_team_name: Whether to include team name in response
        tenant_db: Tenant database session (for team tables). Falls back to db if not provided.

    Returns:
        Team consumption summary with by_type breakdown
    """
    from app.models.team import Team

    # Get team name for response (teams are in tenant schema)
    team_name = None
    if include_team_name:
        team_session = tenant_db or db
        team_query = select(Team.name).where(Team.id == team_id)
        team_result = await team_session.execute(team_query)
        team_name = team_result.scalar_one_or_none()

    # Get team member IDs first — needed for consumption query and JD/assessment counts.
    # Filter by member user_ids rather than team_id in the log, because some actions
    # (e.g. Resume Upload) are logged without team_id context.
    BILLABLE_UNIT_TYPES = ['RS', 'AS', 'AIU', 'RU']
    member_ids = []
    jds_created = 0
    assessments_created = 0
    seats_used = 0
    rows = []

    from app.models.team import team_members

    creation_session = tenant_db or db

    # Step 1: Get team member IDs (isolated try-except — must not corrupt session state)
    # AC6: Use historical membership from team_history when date range is provided.
    # Falls back to current team_members if no history exists (pre-tracking teams).
    try:
        if start_date and end_date:
            from sqlalchemy import text as _hist_text
            hist_result = await creation_session.execute(_hist_text("""
                SELECT DISTINCT th.target_user_id AS user_id
                FROM team_history th
                WHERE th.team_id = :team_id
                  AND th.event_type = 'MEMBER_ADDED'
                  AND th.event_at <= :end_date
                  AND NOT EXISTS (
                    SELECT 1 FROM team_history tr
                    WHERE tr.team_id = :team_id
                      AND tr.target_user_id = th.target_user_id
                      AND tr.event_type = 'MEMBER_REMOVED'
                      AND tr.event_at < :start_date
                  )
            """), {"team_id": team_id, "start_date": start_date, "end_date": end_date})
            hist_rows = hist_result.all()
            if hist_rows:
                member_ids = [row[0] for row in hist_rows]
                print(f"[TEAM-USAGE] team={team_id} → {len(member_ids)} historical members (AC6)")
            else:
                member_ids_query = select(team_members.c.user_id).where(
                    team_members.c.team_id == team_id
                )
                member_ids_result = await creation_session.execute(member_ids_query)
                member_ids = [row[0] for row in member_ids_result.all()]
                print(f"[TEAM-USAGE] team={team_id} → {len(member_ids)} members (fallback, no history)")
        else:
            member_ids_query = select(team_members.c.user_id).where(
                team_members.c.team_id == team_id
            )
            member_ids_result = await creation_session.execute(member_ids_query)
            member_ids = [row[0] for row in member_ids_result.all()]
            print(f"[TEAM-USAGE] team={team_id} → {len(member_ids)} members")
    except Exception as e:
        print(f"[TEAM-USAGE] ERROR: Failed to get member IDs for team {team_id}: {e}")
        try:
            await creation_session.rollback()
        except Exception:
            pass

    # Step 2: Count JDs and Assessments (separate try-except — failure rolls back so
    # tenant_db remains usable for the next team in the loop)
    if member_ids:
        try:
            from app.models.job_description import JobDescription
            from app.models.assessment import Assessment

            jd_count_query = select(func.count(JobDescription.id)).where(
                JobDescription.created_by.in_(member_ids)
            )
            if start_date:
                jd_count_query = jd_count_query.where(JobDescription.created_at >= start_date)
            if end_date:
                jd_count_query = jd_count_query.where(JobDescription.created_at <= end_date)
            jd_result = await creation_session.execute(jd_count_query)
            jds_created = jd_result.scalar() or 0

            as_count_query = select(func.count(Assessment.id)).where(
                Assessment.created_by.in_(member_ids)
            )
            if start_date:
                as_count_query = as_count_query.where(Assessment.created_at >= start_date)
            if end_date:
                as_count_query = as_count_query.where(Assessment.created_at <= end_date)
            as_result = await creation_session.execute(as_count_query)
            assessments_created = as_result.scalar() or 0
        except Exception as e:
            print(f"[TEAM-USAGE] Warning: Failed to count JDs/Assessments for team {team_id}: {e}")
            # Rollback tenant_db so the session is clean for the next team in the loop
            try:
                await creation_session.rollback()
            except Exception:
                pass

    # Query audit_logs (tenant schema) — unit_consumption_logs (landlord) may be empty.
    # This mirrors the fallback used in the consumption-history endpoint.
    if member_ids:
        from sqlalchemy import text as _text
        member_id_strs = [str(uid) for uid in member_ids]
        where_parts = [
            "a.user_id::text = ANY(:member_ids)",
            "a.units_consumed > 0",
            "a.unit_type IS NOT NULL",
            "a.action NOT LIKE '%_failed'",
            "a.action NOT IN ('quota_exhausted', 'user_limit_exceeded')",
        ]
        params: dict = {"member_ids": member_id_strs}
        if start_date:
            where_parts.append("a.created_at >= :start_date")
            params["start_date"] = start_date
        if end_date:
            where_parts.append("a.created_at <= :end_date")
            params["end_date"] = end_date
        audit_sql = _text(
            "SELECT a.unit_type, COUNT(a.id) AS consumption_count,"
            " COALESCE(SUM(a.units_consumed), 0) AS total_consumed"
            " FROM audit_logs a"
            f" WHERE {' AND '.join(where_parts)}"
            " GROUP BY a.unit_type"
        )
        audit_result = await creation_session.execute(audit_sql, params)
        rows = audit_result.all()
        print(f"[TEAM-USAGE] team={team_id} audit_logs rows={len(rows)}")

    # Separate billable rows from system rows (max_seats etc.)
    by_type = {}
    for row in rows:
        unit_type_val = row[0]
        consumption_count_val = row[1]
        total_consumed_val = float(row[2] or 0)
        if unit_type_val == "max_seats":
            seats_used = consumption_count_val
        elif unit_type_val in BILLABLE_UNIT_TYPES:
            by_type[unit_type_val] = {
                "total_consumed": total_consumed_val,
                "consumption_count": consumption_count_val,
            }

    return {
        "team_id": str(team_id),
        "team_name": team_name,  # Clear User-Facing Indicator
        "reporting_scope": "team",  # Clear User-Facing Indicator
        "period": {
            "start": start_date.isoformat() if start_date else None,
            "end": end_date.isoformat() if end_date else None,
        },
        "by_type": by_type,
        "jds_created": jds_created,
        "assessments_created": assessments_created,
        "seats_used": seats_used,
        "note": "Team summary does not expose individual user consumption",
    }


# Helper function to get all teams' consumption summary (for Tenant Admin)
async def get_all_teams_consumption_summary(
    db: AsyncSession,
    tenant_id: UUID,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    tenant_db: Optional[AsyncSession] = None,
) -> List[Dict]:
    """
    Team-Level Usage Visibility: Get consumption summary for all teams (Tenant Admin only).

    Returns aggregated consumption for each team in the tenant.

    Args:
        db: Landlord database session (for consumption logs)
        tenant_id: Tenant ID
        start_date: Optional start date filter
        end_date: Optional end date filter
        tenant_db: Tenant database session (for team tables). Falls back to db if not provided.

    Returns:
        List of team consumption summaries
    """
    from app.models.team import Team

    # Get all active teams (teams are in tenant schema)
    team_session = tenant_db or db
    teams_query = select(Team.id, Team.name).where(
        and_(
            Team.tenant_id == tenant_id,
            Team.is_active == True,
        )
    )
    teams_result = await team_session.execute(teams_query)
    teams = teams_result.all()

    summaries = []
    for team in teams:
        summary = await get_team_consumption_summary(
            db=db,
            tenant_id=tenant_id,
            team_id=team.id,
            start_date=start_date,
            end_date=end_date,
            include_team_name=False,
            tenant_db=tenant_db,  # Must forward so member_ids can be fetched from tenant schema
        )
        summary["team_name"] = team.name
        summaries.append(summary)

    return summaries


# Helper function to log team membership history
async def log_team_membership_change(
    db: AsyncSession,
    tenant_id: UUID,
    team_id: UUID,
    team_name: str,
    user_id: UUID,
    event_type: str,  # JOINED or LEFT
    changed_by: Optional[UUID] = None,
):
    """
    Team-Level Usage Visibility: Log team membership change for historical accuracy.

    Args:
        db: Database session
        tenant_id: Tenant ID
        team_id: Team ID
        team_name: Team name at time of event
        user_id: User ID
        event_type: JOINED or LEFT
        changed_by: User ID who made the change
    """
    from app.models.team import TeamMembershipHistory

    history = TeamMembershipHistory(
        tenant_id=tenant_id,
        team_id=team_id,
        team_name=team_name,
        user_id=user_id,
        event_type=event_type,
        changed_by=changed_by,
    )
    db.add(history)
    await db.flush()
