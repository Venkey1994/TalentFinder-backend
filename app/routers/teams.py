"""
Team Management Router
Teams are stored in tenant schemas (not landlord database)
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, text
from typing import List, Optional, Dict
from uuid import UUID, uuid4
from datetime import datetime
import json

from app.dependencies import get_current_user, CurrentUser, get_tenant_db, get_client_ip
from app.services.audit import log_audit
from app.models.audit import AuditAction
from pydantic import BaseModel, Field

router = APIRouter()


# ============================================
# Helpers
# ============================================

async def log_team_history(
    db: AsyncSession,
    tenant_id,
    team_id,
    team_name: str,
    event_type: str,
    actor_id=None,
    actor_name: str = None,
    target_user_id=None,
    target_user_name: str = None,
    details: dict = None,
):
    """Insert a record into team_history table."""
    try:
        async with db.begin_nested():  # SAVEPOINT — failure only rolls back this block
            await db.execute(
                text("""
                    INSERT INTO team_history
                        (id, tenant_id, team_id, team_name, event_type, actor_id, actor_name,
                         target_user_id, target_user_name, details, event_at)
                    VALUES
                        (:id, :tenant_id, :team_id, :team_name, :event_type, :actor_id, :actor_name,
                         :target_user_id, :target_user_name, CAST(:details AS jsonb), NOW())
                """),
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id) if tenant_id else None,
                    "team_id": str(team_id) if team_id else None,
                    "team_name": team_name,
                    "event_type": event_type,
                    "actor_id": str(actor_id) if actor_id else None,
                    "actor_name": actor_name,
                    "target_user_id": str(target_user_id) if target_user_id else None,
                    "target_user_name": target_user_name,
                    "details": json.dumps(details) if details else None,
                }
            )
    except Exception as e:
        print(f"[TEAM HISTORY] Warning: could not log history: {e}")


# ============================================
# Schemas
# ============================================

class TeamMemberResponse(BaseModel):
    id: str
    name: str
    email: str
    initials: str
    avatar_url: Optional[str] = None
    role: Optional[str] = None

    class Config:
        from_attributes = True


class TeamResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    member_count: int
    active_jobs_count: int
    resumes_count: int
    members: List[TeamMemberResponse]
    created_at: datetime
    updated_at: datetime
    team_lead: Optional[TeamMemberResponse] = None

    class Config:
        from_attributes = True


class TeamStatsResponse(BaseModel):
    total_teams: int
    total_members: int
    avg_members_per_team: float
    pending_invitations: int


class CreateTeamRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    member_ids: Optional[List[str]] = Field(default_factory=list)
    team_lead_id: Optional[str] = None


class UpdateTeamRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    member_ids: Optional[List[str]] = None
    team_lead_id: Optional[str] = None


class AddMembersRequest(BaseModel):
    member_ids: List[str] = Field(..., min_items=1)


# ============================================
# Helper Functions
# ============================================

def get_user_initials(name: str) -> str:
    """Generate initials from user name"""
    if not name:
        return "NA"
    parts = name.split()
    if len(parts) >= 2:
        return f"{parts[0][0]}{parts[1][0]}".upper()
    elif len(parts) == 1:
        return parts[0][:2].upper()
    return "NA"


async def fetch_users_by_ids(db: AsyncSession, user_ids: List[UUID]) -> Dict[UUID, dict]:
    """Fetch users from tenant database by IDs"""
    if not user_ids:
        return {}

    # Use parameterized query to prevent SQL injection
    placeholders = ', '.join([f':uid_{i}' for i in range(len(user_ids))])
    params = {f'uid_{i}': str(uid) for i, uid in enumerate(user_ids)}

    query = text(f"""
        SELECT id, email, name, role, phone, avatar_url, is_active,
               last_login, permissions, created_at, updated_at
        FROM users
        WHERE id IN ({placeholders})
    """)

    result = await db.execute(query, params)
    rows = result.fetchall()

    users_dict = {}
    for row in rows:
        users_dict[row.id] = {
            'id': row.id,
            'email': row.email,
            'name': row.name,
            'role': row.role,
            'phone': row.phone,
            'avatar_url': row.avatar_url,
            'is_active': row.is_active,
            'last_login': row.last_login,
            'permissions': row.permissions,
            'created_at': row.created_at,
            'updated_at': row.updated_at,
        }

    return users_dict


async def get_team_member_ids(db: AsyncSession, team_id: UUID) -> List[UUID]:
    """Get all member IDs for a team from team_members table"""
    result = await db.execute(
        text("SELECT user_id FROM team_members WHERE team_id = :team_id"),
        {"team_id": team_id}
    )
    return [row[0] for row in result.fetchall()]


async def get_team_active_jobs_count(db: AsyncSession, member_ids: List[UUID]) -> int:
    """Get count of active (published) job descriptions created by team members"""
    if not member_ids:
        return 0

    try:
        placeholders = ', '.join([f':uid_{i}' for i in range(len(member_ids))])
        params = {f'uid_{i}': str(uid) for i, uid in enumerate(member_ids)}

        result = await db.execute(
            text(f"""
                SELECT COUNT(*) FROM job_descriptions
                WHERE created_by IN ({placeholders})
                AND status = 'published'
            """),
            params
        )
        return result.scalar() or 0
    except Exception as e:
        print(f"[TEAMS] Error counting active jobs: {e}")
        return 0


async def get_team_resumes_count(db: AsyncSession, member_ids: List[UUID]) -> int:
    """Get count of resumes uploaded by team members"""
    if not member_ids:
        return 0

    try:
        placeholders = ', '.join([f':uid_{i}' for i in range(len(member_ids))])
        params = {f'uid_{i}': str(uid) for i, uid in enumerate(member_ids)}

        result = await db.execute(
            text(f"""
                SELECT COUNT(*) FROM resumes
                WHERE uploaded_by IN ({placeholders})
                AND is_active = true
            """),
            params
        )
        return result.scalar() or 0
    except Exception as e:
        print(f"[TEAMS] Error counting resumes: {e}")
        return 0


async def format_team_response(team_row: dict, db: AsyncSession) -> dict:
    """Format team row to response dict"""
    team_id = team_row['id']

    # Get member IDs
    member_ids = await get_team_member_ids(db, team_id)

    # Collect all user IDs we need to fetch
    all_user_ids = list(member_ids)
    if team_row.get('team_lead_id') and team_row['team_lead_id'] not in all_user_ids:
        all_user_ids.append(team_row['team_lead_id'])

    # Fetch all users
    users_dict = await fetch_users_by_ids(db, all_user_ids)

    # Build members data
    members_data = []
    for user_id in member_ids:
        user = users_dict.get(user_id)
        if user:
            members_data.append({
                "id": str(user['id']),
                "name": user['name'] or '',
                "email": user['email'],
                "initials": get_user_initials(user['name'] or ''),
                "avatar_url": user.get('avatar_url'),
                "role": user.get('role'),
            })

    # Build team lead data
    team_lead_data = None
    if team_row.get('team_lead_id'):
        team_lead_user = users_dict.get(team_row['team_lead_id'])
        if team_lead_user:
            team_lead_data = {
                "id": str(team_lead_user['id']),
                "name": team_lead_user['name'] or '',
                "email": team_lead_user['email'],
                "initials": get_user_initials(team_lead_user['name'] or ''),
                "avatar_url": team_lead_user.get('avatar_url'),
                "role": team_lead_user.get('role'),
            }

    # Get actual team metrics
    active_jobs_count = await get_team_active_jobs_count(db, member_ids)
    resumes_count = await get_team_resumes_count(db, member_ids)

    return {
        "id": str(team_row['id']),
        "name": team_row['name'],
        "description": team_row.get('description') or "",
        "member_count": len(members_data),
        "active_jobs_count": active_jobs_count,
        "resumes_count": resumes_count,
        "members": members_data,
        "created_at": team_row['created_at'],
        "updated_at": team_row['updated_at'],
        "team_lead": team_lead_data,
    }


# ============================================
# Endpoints
# ============================================

@router.get("/stats", response_model=TeamStatsResponse)
async def get_team_stats(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get team statistics for the current tenant"""
    is_admin = current_user.is_tenant_admin
    can_view = is_admin or getattr(current_user, 'can_view_teams', False)
    if not can_view:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Teams access not permitted")

    try:
        # Count total teams (admin sees all, others see only their teams)
        if is_admin:
            result = await db.execute(
                text("SELECT COUNT(*) FROM teams WHERE tenant_id = :tenant_id AND is_active = true"),
                {"tenant_id": current_user.tenant_id}
            )
            total_teams = result.scalar() or 0

            result = await db.execute(
                text("SELECT id FROM teams WHERE tenant_id = :tenant_id AND is_active = true"),
                {"tenant_id": current_user.tenant_id}
            )
        else:
            # Recruiter with can_view_teams: only teams they are a member of
            result = await db.execute(
                text("""
                    SELECT COUNT(DISTINCT t.id) FROM teams t
                    JOIN team_members tm ON tm.team_id = t.id
                    WHERE t.tenant_id = :tenant_id AND t.is_active = true
                    AND tm.user_id = :user_id
                """),
                {"tenant_id": current_user.tenant_id, "user_id": current_user.id}
            )
            total_teams = result.scalar() or 0

            result = await db.execute(
                text("""
                    SELECT DISTINCT t.id FROM teams t
                    JOIN team_members tm ON tm.team_id = t.id
                    WHERE t.tenant_id = :tenant_id AND t.is_active = true
                    AND tm.user_id = :user_id
                """),
                {"tenant_id": current_user.tenant_id, "user_id": current_user.id}
            )
        team_ids = [row[0] for row in result.fetchall()]

        # Count total members using parameterized query
        total_members = 0
        if team_ids:
            placeholders = ', '.join([f':tid_{i}' for i in range(len(team_ids))])
            params = {f'tid_{i}': str(tid) for i, tid in enumerate(team_ids)}
            result = await db.execute(
                text(f"SELECT COUNT(*) FROM team_members WHERE team_id IN ({placeholders})"),
                params
            )
            total_members = result.scalar() or 0

        avg_members = total_members / total_teams if total_teams > 0 else 0

        return {
            "total_teams": total_teams,
            "total_members": total_members,
            "avg_members_per_team": round(avg_members, 1),
            "pending_invitations": 0,
        }
    except Exception as e:
        print(f"[TEAMS] Error fetching team stats: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch team statistics"
        )


@router.get("", response_model=List[TeamResponse])
async def get_teams(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get all teams for the current tenant"""
    is_admin = current_user.is_tenant_admin
    can_view = is_admin or getattr(current_user, 'can_view_teams', False)
    if not can_view:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Teams access not permitted")

    try:
        if is_admin:
            result = await db.execute(
                text("""
                    SELECT id, tenant_id, name, description, team_lead_id,
                           is_active, created_by, created_at, updated_at
                    FROM teams
                    WHERE tenant_id = :tenant_id AND is_active = true
                    ORDER BY created_at DESC
                """),
                {"tenant_id": current_user.tenant_id}
            )
        else:
            # Recruiter with can_view_teams: only teams they are a member of
            result = await db.execute(
                text("""
                    SELECT DISTINCT t.id, t.tenant_id, t.name, t.description, t.team_lead_id,
                           t.is_active, t.created_by, t.created_at, t.updated_at
                    FROM teams t
                    JOIN team_members tm ON tm.team_id = t.id
                    WHERE t.tenant_id = :tenant_id AND t.is_active = true
                    AND tm.user_id = :user_id
                    ORDER BY t.created_at DESC
                """),
                {"tenant_id": current_user.tenant_id, "user_id": current_user.id}
            )
        rows = result.fetchall()

        formatted_teams = []
        for row in rows:
            team_dict = {
                'id': row[0],
                'tenant_id': row[1],
                'name': row[2],
                'description': row[3],
                'team_lead_id': row[4],
                'is_active': row[5],
                'created_by': row[6],
                'created_at': row[7],
                'updated_at': row[8],
            }
            formatted_team = await format_team_response(team_dict, db)
            formatted_teams.append(formatted_team)

        return formatted_teams
    except Exception as e:
        print(f"[TEAMS] Error fetching teams: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch teams"
        )


class TeamHistoryEntry(BaseModel):
    id: str
    team_id: str
    team_name: str
    event_type: str
    actor_id: Optional[str] = None
    actor_name: Optional[str] = None
    target_user_id: Optional[str] = None
    target_user_name: Optional[str] = None
    details: Optional[dict] = None
    event_at: datetime


@router.get("/history")
async def get_teams_history(
    limit: int = 20,
    offset: int = 0,
    event_type: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get all team activity history with pagination — tenant admin only."""
    if not current_user.is_tenant_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    try:
        where = "WHERE tenant_id = :tenant_id"
        params: dict = {"tenant_id": current_user.tenant_id}
        if event_type and event_type != "ALL":
            where += " AND event_type = :event_type"
            params["event_type"] = event_type

        count_result = await db.execute(
            text(f"SELECT COUNT(*) FROM team_history {where}"), params
        )
        total = count_result.scalar() or 0

        params["limit"] = limit
        params["offset"] = offset
        result = await db.execute(
            text(f"""
                SELECT id, team_id, team_name, event_type, actor_id, actor_name,
                       target_user_id, target_user_name, details, event_at
                FROM team_history {where}
                ORDER BY event_at DESC
                LIMIT :limit OFFSET :offset
            """),
            params,
        )
        rows = result.fetchall()
        items = [
            TeamHistoryEntry(
                id=str(r[0]),
                team_id=str(r[1]),
                team_name=r[2],
                event_type=r[3],
                actor_id=str(r[4]) if r[4] else None,
                actor_name=r[5],
                target_user_id=str(r[6]) if r[6] else None,
                target_user_name=r[7],
                details=r[8],
                event_at=r[9],
            )
            for r in rows
        ]
        return {"items": items, "total": total, "limit": limit, "offset": offset}
    except Exception as e:
        print(f"[TEAMS] Error fetching history: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/{team_id}", response_model=TeamResponse)
async def get_team(
    team_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get a single team by ID"""
    is_admin = current_user.is_tenant_admin
    can_view = is_admin or getattr(current_user, 'can_view_teams', False)
    if not can_view:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Teams access not permitted")

    try:
        result = await db.execute(
            text("""
                SELECT id, tenant_id, name, description, team_lead_id,
                       is_active, created_by, created_at, updated_at
                FROM teams
                WHERE id = :team_id AND tenant_id = :tenant_id AND is_active = true
            """),
            {"team_id": team_id, "tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Non-admin: verify they are a member of this team
        if not is_admin:
            member_check = await db.execute(
                text("SELECT 1 FROM team_members WHERE team_id = :team_id AND user_id = :user_id"),
                {"team_id": team_id, "user_id": current_user.id}
            )
            if not member_check.fetchone():
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this team")

        team_dict = {
            'id': row[0],
            'tenant_id': row[1],
            'name': row[2],
            'description': row[3],
            'team_lead_id': row[4],
            'is_active': row[5],
            'created_by': row[6],
            'created_at': row[7],
            'updated_at': row[8],
        }
        return await format_team_response(team_dict, db)
    except HTTPException:
        raise
    except Exception as e:
        print(f"[TEAMS] Error fetching team: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch team"
        )


@router.post("", response_model=TeamResponse, status_code=status.HTTP_201_CREATED)
async def create_team(
    request: CreateTeamRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Create a new team (tenant admin only)"""
    try:
        # Check if user can create teams
        if not current_user.is_tenant_admin and not getattr(current_user, 'can_create_teams', False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to create teams"
            )

        # Validate team lead is in member list if provided
        if request.team_lead_id and request.member_ids:
            if request.team_lead_id not in request.member_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Team lead must be a member of the team"
                )

        # Check no member is already in another team
        if request.member_ids:
            conflict_result = await db.execute(
                text("""
                    SELECT tm.user_id, u.full_name, t.name AS team_name
                    FROM team_members tm
                    JOIN users u ON u.id = tm.user_id
                    JOIN teams t ON t.id = tm.team_id
                    WHERE tm.user_id = ANY(:user_ids) AND t.is_active = true
                    LIMIT 1
                """),
                {"user_ids": [UUID(m) for m in request.member_ids]}
            )
            conflict = conflict_result.fetchone()
            if conflict:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{conflict[1] or conflict[0]} is already a member of team '{conflict[2]}'. A user can only belong to one team."
                )

        # Create team
        result = await db.execute(
            text("""
                INSERT INTO teams (id, tenant_id, name, description, team_lead_id, created_by, is_active, created_at, updated_at)
                VALUES (:id, :tenant_id, :name, :description, :team_lead_id, :created_by, true, NOW(), NOW())
                RETURNING id, tenant_id, name, description, team_lead_id, is_active, created_by, created_at, updated_at
            """),
            {
                "id": uuid4(),
                "tenant_id": current_user.tenant_id,
                "name": request.name,
                "description": request.description,
                "team_lead_id": UUID(request.team_lead_id) if request.team_lead_id else None,
                "created_by": current_user.id,
            }
        )
        row = result.fetchone()
        team_id = row[0]

        # Add members
        if request.member_ids:
            for member_id in request.member_ids:
                await db.execute(
                    text("""
                        INSERT INTO team_members (team_id, user_id, added_at)
                        VALUES (:team_id, :user_id, NOW())
                    """),
                    {"team_id": team_id, "user_id": UUID(member_id)}
                )

        await db.commit()

        # Log audit
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_CREATED,
            entity_type="team",
            entity_id=team_id,
            details={
                "team_name": request.name,
                "member_count": len(request.member_ids) if request.member_ids else 0,
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Log team history
        await log_team_history(db, current_user.tenant_id, team_id, request.name,
                               "TEAM_CREATED", current_user.id, current_user.name,
                               details={"member_count": len(request.member_ids) if request.member_ids else 0})
        if request.member_ids:
            # Fetch member names for history
            member_rows = await db.execute(
                text("SELECT id, full_name FROM users WHERE id = ANY(:ids)"),
                {"ids": [UUID(m) for m in request.member_ids]}
            )
            member_names = {str(r[0]): r[1] for r in member_rows.fetchall()}
            for mid in request.member_ids:
                await log_team_history(db, current_user.tenant_id, team_id, request.name,
                                       "MEMBER_ADDED", current_user.id, current_user.name,
                                       target_user_id=UUID(mid),
                                       target_user_name=member_names.get(mid, mid))
        await db.commit()

        # Return formatted team
        team_dict = {
            'id': row[0],
            'tenant_id': row[1],
            'name': row[2],
            'description': row[3],
            'team_lead_id': row[4],
            'is_active': row[5],
            'created_by': row[6],
            'created_at': row[7],
            'updated_at': row[8],
        }
        return await format_team_response(team_dict, db)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[TEAMS] Error creating team: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.put("/{team_id}", response_model=TeamResponse)
async def update_team(
    team_id: UUID,
    request: UpdateTeamRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update a team"""
    if not current_user.is_tenant_admin and not getattr(current_user, 'can_update_teams', False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to edit teams")
    try:
        # Check team exists
        result = await db.execute(
            text("""
                SELECT id, tenant_id, name, description, team_lead_id,
                       is_active, created_by, created_at, updated_at
                FROM teams
                WHERE id = :team_id AND tenant_id = :tenant_id AND is_active = true
            """),
            {"team_id": team_id, "tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Build update query dynamically
        updates = []
        params = {"team_id": team_id}

        if request.name is not None:
            updates.append("name = :name")
            params["name"] = request.name
        if request.description is not None:
            updates.append("description = :description")
            params["description"] = request.description
        if request.team_lead_id is not None:
            updates.append("team_lead_id = :team_lead_id")
            params["team_lead_id"] = UUID(request.team_lead_id) if request.team_lead_id else None

        updates.append("updated_at = NOW()")

        if updates:
            await db.execute(
                text(f"UPDATE teams SET {', '.join(updates)} WHERE id = :team_id"),
                params
            )

        # Update members if provided
        if request.member_ids is not None:
            # Check none of the new members are already in a DIFFERENT team
            if request.member_ids:
                conflict_result = await db.execute(
                    text("""
                        SELECT tm.user_id, u.full_name, t.name AS team_name
                        FROM team_members tm
                        JOIN users u ON u.id = tm.user_id
                        JOIN teams t ON t.id = tm.team_id
                        WHERE tm.user_id = ANY(:user_ids) AND tm.team_id != :team_id AND t.is_active = true
                        LIMIT 1
                    """),
                    {"user_ids": [UUID(m) for m in request.member_ids], "team_id": team_id}
                )
                conflict = conflict_result.fetchone()
                if conflict:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"{conflict[1] or conflict[0]} is already a member of team '{conflict[2]}'. A user can only belong to one team."
                    )

            # Remove existing members
            await db.execute(
                text("DELETE FROM team_members WHERE team_id = :team_id"),
                {"team_id": team_id}
            )

            # Add new members
            for member_id in request.member_ids:
                await db.execute(
                    text("""
                        INSERT INTO team_members (team_id, user_id, added_at)
                        VALUES (:team_id, :user_id, NOW())
                    """),
                    {"team_id": team_id, "user_id": UUID(member_id)}
                )

        await db.commit()

        # Log audit
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_UPDATED,
            entity_type="team",
            entity_id=team_id,
            details={"team_name": request.name or row[2]},
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Log team history
        team_name_now = request.name or row[2]
        await log_team_history(db, current_user.tenant_id, team_id, team_name_now,
                               "TEAM_UPDATED", current_user.id, current_user.name)
        if request.member_ids is not None:
            member_rows = await db.execute(
                text("SELECT id, full_name FROM users WHERE id = ANY(:ids)"),
                {"ids": [UUID(m) for m in request.member_ids]}
            )
            member_names = {str(r[0]): r[1] for r in member_rows.fetchall()}
            for mid in request.member_ids:
                await log_team_history(db, current_user.tenant_id, team_id, team_name_now,
                                       "MEMBER_ADDED", current_user.id, current_user.name,
                                       target_user_id=UUID(mid),
                                       target_user_name=member_names.get(mid, mid))
        await db.commit()

        # Fetch updated team
        result = await db.execute(
            text("""
                SELECT id, tenant_id, name, description, team_lead_id,
                       is_active, created_by, created_at, updated_at
                FROM teams WHERE id = :team_id
            """),
            {"team_id": team_id}
        )
        updated_row = result.fetchone()
        team_dict = {
            'id': updated_row[0],
            'tenant_id': updated_row[1],
            'name': updated_row[2],
            'description': updated_row[3],
            'team_lead_id': updated_row[4],
            'is_active': updated_row[5],
            'created_by': updated_row[6],
            'created_at': updated_row[7],
            'updated_at': updated_row[8],
        }
        return await format_team_response(team_dict, db)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[TEAMS] Error updating team: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.delete("/{team_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_team(
    team_id: UUID,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Soft delete a team"""
    if not current_user.is_tenant_admin and not getattr(current_user, 'can_delete_teams', False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to delete teams")
    try:
        # Check team exists
        result = await db.execute(
            text("SELECT name FROM teams WHERE id = :team_id AND tenant_id = :tenant_id AND is_active = true"),
            {"team_id": team_id, "tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        team_name = row[0]

        # Soft delete and remove members so they can be assigned elsewhere
        await db.execute(
            text("UPDATE teams SET is_active = false, updated_at = NOW() WHERE id = :team_id"),
            {"team_id": team_id}
        )
        await db.execute(
            text("DELETE FROM team_members WHERE team_id = :team_id"),
            {"team_id": team_id}
        )

        await db.commit()

        # Log audit
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_DELETED,
            entity_type="team",
            entity_id=team_id,
            details={"team_name": team_name},
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Log team history
        await log_team_history(db, current_user.tenant_id, team_id, team_name,
                               "TEAM_DELETED", current_user.id, current_user.name)
        await db.commit()

        return None
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[TEAMS] Error deleting team: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.post("/{team_id}/members", response_model=TeamResponse)
async def add_team_members(
    team_id: UUID,
    request: AddMembersRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Add members to a team"""
    if not current_user.is_tenant_admin and not getattr(current_user, 'can_update_teams', False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to modify team members")
    try:
        # Check team exists
        result = await db.execute(
            text("""
                SELECT id, tenant_id, name, description, team_lead_id,
                       is_active, created_by, created_at, updated_at
                FROM teams
                WHERE id = :team_id AND tenant_id = :tenant_id AND is_active = true
            """),
            {"team_id": team_id, "tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Add members
        for member_id in request.member_ids:
            # Check if already in this team
            check_result = await db.execute(
                text("SELECT 1 FROM team_members WHERE team_id = :team_id AND user_id = :user_id"),
                {"team_id": team_id, "user_id": UUID(member_id)}
            )
            if check_result.fetchone():
                continue  # Skip if already a member of THIS team

            # Check if already in another active team
            other_team_result = await db.execute(
                text("""
                    SELECT t.name FROM team_members tm
                    JOIN teams t ON t.id = tm.team_id
                    WHERE tm.user_id = :user_id AND tm.team_id != :team_id AND t.is_active = true
                    LIMIT 1
                """),
                {"user_id": UUID(member_id), "team_id": team_id}
            )
            other_team = other_team_result.fetchone()
            if other_team:
                user_info = await db.execute(
                    text("SELECT full_name FROM users WHERE id = :uid"),
                    {"uid": UUID(member_id)}
                )
                urow = user_info.fetchone()
                uname = urow[0] if urow else member_id
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{uname} is already a member of team '{other_team[0]}'. A user can only belong to one team."
                )

            await db.execute(
                text("""
                    INSERT INTO team_members (team_id, user_id, added_at)
                    VALUES (:team_id, :user_id, NOW())
                """),
                {"team_id": team_id, "user_id": UUID(member_id)}
            )

        # Update team timestamp
        await db.execute(
            text("UPDATE teams SET updated_at = NOW() WHERE id = :team_id"),
            {"team_id": team_id}
        )

        await db.commit()

        # Log audit
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_MEMBERS_ADDED,
            entity_type="team",
            entity_id=team_id,
            details={
                "team_name": row[2],
                "members_added": len(request.member_ids)
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Log team history
        member_rows = await db.execute(
            text("SELECT id, full_name FROM users WHERE id = ANY(:ids)"),
            {"ids": [UUID(m) for m in request.member_ids]}
        )
        member_names = {str(r[0]): r[1] for r in member_rows.fetchall()}
        for mid in request.member_ids:
            await log_team_history(db, current_user.tenant_id, team_id, row[2],
                                   "MEMBER_ADDED", current_user.id, current_user.name,
                                   target_user_id=UUID(mid),
                                   target_user_name=member_names.get(mid, mid))
        await db.commit()

        # Fetch updated team
        result = await db.execute(
            text("""
                SELECT id, tenant_id, name, description, team_lead_id,
                       is_active, created_by, created_at, updated_at
                FROM teams WHERE id = :team_id
            """),
            {"team_id": team_id}
        )
        updated_row = result.fetchone()
        team_dict = {
            'id': updated_row[0],
            'tenant_id': updated_row[1],
            'name': updated_row[2],
            'description': updated_row[3],
            'team_lead_id': updated_row[4],
            'is_active': updated_row[5],
            'created_by': updated_row[6],
            'created_at': updated_row[7],
            'updated_at': updated_row[8],
        }
        return await format_team_response(team_dict, db)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[TEAMS] Error adding team members: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.delete("/{team_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_team_member(
    team_id: UUID,
    member_id: UUID,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Remove a member from a team"""
    if not current_user.is_tenant_admin and not getattr(current_user, 'can_update_teams', False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to modify team members")
    try:
        # Check team exists
        result = await db.execute(
            text("SELECT name, team_lead_id FROM teams WHERE id = :team_id AND tenant_id = :tenant_id AND is_active = true"),
            {"team_id": team_id, "tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        team_name = row[0]
        team_lead_id = row[1]

        # Remove member
        await db.execute(
            text("DELETE FROM team_members WHERE team_id = :team_id AND user_id = :user_id"),
            {"team_id": team_id, "user_id": member_id}
        )

        # If team lead was removed, clear team lead
        if team_lead_id == member_id:
            await db.execute(
                text("UPDATE teams SET team_lead_id = NULL, updated_at = NOW() WHERE id = :team_id"),
                {"team_id": team_id}
            )
        else:
            await db.execute(
                text("UPDATE teams SET updated_at = NOW() WHERE id = :team_id"),
                {"team_id": team_id}
            )

        await db.commit()

        # Log audit
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_MEMBER_REMOVED,
            entity_type="team",
            entity_id=team_id,
            details={"team_name": team_name, "member_id": str(member_id)},
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Log team history — fetch removed member name
        removed_user = await db.execute(
            text("SELECT full_name FROM users WHERE id = :id"), {"id": member_id}
        )
        removed_name = (removed_user.fetchone() or [str(member_id)])[0]
        await log_team_history(db, current_user.tenant_id, team_id, team_name,
                               "MEMBER_REMOVED", current_user.id, current_user.name,
                               target_user_id=member_id, target_user_name=removed_name)
        await db.commit()

        return None
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[TEAMS] Error removing team member: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


# ============================================
# Teams History (Tenant Admin only)
# ============================================

