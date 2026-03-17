"""
Team Management Router
Teams are stored in tenant schemas (not landlord database)
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, text
from typing import List, Optional, Dict
from uuid import UUID
from datetime import datetime

from app.dependencies import get_current_user, CurrentUser, get_tenant_db, get_client_ip
from app.services.audit import log_audit
from app.models.audit import AuditAction
from pydantic import BaseModel, Field

router = APIRouter()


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
        # Check if user is tenant admin
        if not current_user.is_tenant_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only tenant administrators can create teams"
            )

        # Validate team lead is in member list if provided
        if request.team_lead_id and request.member_ids:
            if request.team_lead_id not in request.member_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Team lead must be a member of the team"
                )

        # Create team
        result = await db.execute(
            text("""
                INSERT INTO teams (id, tenant_id, name, description, team_lead_id, created_by, is_active, created_at, updated_at)
                VALUES (gen_random_uuid(), :tenant_id, :name, :description, :team_lead_id, :created_by, true, NOW(), NOW())
                RETURNING id, tenant_id, name, description, team_lead_id, is_active, created_by, created_at, updated_at
            """),
            {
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
    if not current_user.is_tenant_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only tenant administrators can modify teams")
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
    if not current_user.is_tenant_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only tenant administrators can delete teams")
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

        # Soft delete
        await db.execute(
            text("UPDATE teams SET is_active = false, updated_at = NOW() WHERE id = :team_id"),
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
    if not current_user.is_tenant_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only tenant administrators can modify team members")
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
            # Check if already exists
            check_result = await db.execute(
                text("SELECT 1 FROM team_members WHERE team_id = :team_id AND user_id = :user_id"),
                {"team_id": team_id, "user_id": UUID(member_id)}
            )
            if check_result.fetchone():
                continue  # Skip if already a member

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
    if not current_user.is_tenant_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only tenant administrators can modify team members")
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
