"""
Team Management Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, text
from typing import List, Optional, Dict
from uuid import UUID
from datetime import datetime

from app.database import get_db
from app.dependencies import get_current_user, CurrentUser, get_tenant_db
from app.models.team import Team, team_members
from app.models.user import User
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.tenant_admin import TenantAdminService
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
    parts = name.split()
    if len(parts) >= 2:
        return f"{parts[0][0]}{parts[1][0]}".upper()
    elif len(parts) == 1:
        return parts[0][:2].upper()
    return "NA"


async def fetch_users_by_ids(tenant_db: AsyncSession, user_ids: List[UUID]) -> Dict[UUID, dict]:
    """Fetch users from tenant database by IDs using raw SQL with actual tenant schema columns"""
    if not user_ids:
        return {}

    # Use text() to query only columns that exist in tenant DB
    # Tenant schema uses: full_name (not name), and permissions JSONB (not individual boolean columns)
    from sqlalchemy import text

    user_ids_str = ','.join([f"'{str(uid)}'" for uid in user_ids])
    query = text(f"""
        SELECT id, email, full_name, role, phone, avatar_url, is_active,
               last_login, permissions, created_at, updated_at
        FROM users
        WHERE id IN ({user_ids_str})
    """)

    result = await tenant_db.execute(query)
    rows = result.fetchall()

    # Convert rows to dict
    users_dict = {}
    for row in rows:
        users_dict[row.id] = {
            'id': row.id,
            'email': row.email,
            'name': row.full_name,  # Map full_name to name for consistency
            'role': row.role,
            'phone': row.phone,
            'avatar_url': row.avatar_url,
            'is_active': row.is_active,
            'last_login': row.last_login,
            'permissions': row.permissions,  # JSONB permissions object
            'created_at': row.created_at,
            'updated_at': row.updated_at,
        }

    return users_dict


async def get_team_member_ids(landlord_db: AsyncSession, team_id: UUID) -> List[UUID]:
    """Get all member IDs for a team from team_members table"""
    query = select(team_members.c.user_id).where(team_members.c.team_id == team_id)
    result = await landlord_db.execute(query)
    return [row[0] for row in result.fetchall()]


async def format_team_response(
    team: Team,
    landlord_db: AsyncSession,
    tenant_db: AsyncSession
) -> dict:
    """Format team object to response dict by manually fetching users"""
    # Get member IDs from team_members table
    member_ids = await get_team_member_ids(landlord_db, team.id)

    # Collect all user IDs we need to fetch (members + team lead)
    all_user_ids = list(member_ids)
    if team.team_lead_id and team.team_lead_id not in all_user_ids:
        all_user_ids.append(team.team_lead_id)

    # Fetch all users in one query from tenant database
    users_dict = await fetch_users_by_ids(tenant_db, all_user_ids)

    # Build members data
    members_data = []
    for user_id in member_ids:
        user = users_dict.get(user_id)
        if user:
            members_data.append({
                "id": str(user['id']),
                "name": user['name'],
                "email": user['email'],
                "initials": get_user_initials(user['name']),
                "avatar_url": user.get('avatar_url'),
                "role": user.get('role'),
            })

    # Build team lead data
    team_lead_data = None
    if team.team_lead_id:
        team_lead_user = users_dict.get(team.team_lead_id)
        if team_lead_user:
            team_lead_data = {
                "id": str(team_lead_user['id']),
                "name": team_lead_user['name'],
                "email": team_lead_user['email'],
                "initials": get_user_initials(team_lead_user['name']),
                "avatar_url": team_lead_user.get('avatar_url'),
                "role": team_lead_user.get('role'),
            }

    return {
        "id": str(team.id),
        "name": team.name,
        "description": team.description or "",
        "member_count": len(members_data),
        "active_jobs_count": 0,  # TODO: Calculate from job_descriptions
        "resumes_count": 0,  # TODO: Calculate from resumes
        "members": members_data,
        "created_at": team.created_at,
        "updated_at": team.updated_at,
        "team_lead": team_lead_data,
    }


# ============================================
# Endpoints
# ============================================

@router.get("/stats", response_model=TeamStatsResponse)
async def get_team_stats(
    current_user: CurrentUser = Depends(get_current_user),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Get team statistics for the current tenant
    """
    try:
        # Count total teams
        total_teams_query = select(func.count(Team.id)).where(
            and_(Team.tenant_id == current_user.tenant_id, Team.is_active == True)
        )
        total_teams_result = await landlord_db.execute(total_teams_query)
        total_teams = total_teams_result.scalar() or 0

        # Get all team IDs
        teams_query = select(Team.id).where(
            and_(Team.tenant_id == current_user.tenant_id, Team.is_active == True)
        )
        teams_result = await landlord_db.execute(teams_query)
        team_ids = [row[0] for row in teams_result.fetchall()]

        # Count total members across all teams
        total_members = 0
        if team_ids:
            members_query = select(func.count(team_members.c.user_id)).where(
                team_members.c.team_id.in_(team_ids)
            )
            members_result = await landlord_db.execute(members_query)
            total_members = members_result.scalar() or 0

        avg_members = total_members / total_teams if total_teams > 0 else 0

        return {
            "total_teams": total_teams,
            "total_members": total_members,
            "avg_members_per_team": round(avg_members, 1),
            "pending_invitations": 0,  # TODO: Implement invitations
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all teams for the current tenant
    """
    try:
        # Query teams from landlord DB (no joins)
        query = select(Team).where(
            and_(Team.tenant_id == current_user.tenant_id, Team.is_active == True)
        )
        result = await landlord_db.execute(query)
        teams = result.scalars().all()

        # Format each team by fetching users from tenant DB
        formatted_teams = []
        for team in teams:
            formatted_team = await format_team_response(team, landlord_db, tenant_db)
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a single team by ID
    """
    try:
        query = select(Team).where(
            and_(
                Team.id == team_id,
                Team.tenant_id == current_user.tenant_id,
                Team.is_active == True
            )
        )
        result = await landlord_db.execute(query)
        team = result.scalar_one_or_none()

        if not team:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        formatted_team = await format_team_response(team, landlord_db, tenant_db)
        return formatted_team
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new team (tenant admin only)
    """
    try:
        # Check if user is tenant admin
        if current_user.role != 'tenant_admin':
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only tenant administrators can create teams"
            )

        # RBAC02 Task #15: Validate team limit enforcement
        tenant_admin_service = TenantAdminService(tenant_db, landlord_db)
        is_valid, error_message = await tenant_admin_service.validate_team_creation(current_user.tenant_id)

        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=error_message
            )

        # Validate team lead is in member list if provided
        if request.team_lead_id and request.member_ids:
            if request.team_lead_id not in request.member_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Team lead must be a member of the team"
                )

        # Create team
        team = Team(
            tenant_id=current_user.tenant_id,
            name=request.name,
            description=request.description,
            team_lead_id=UUID(request.team_lead_id) if request.team_lead_id else None,
            created_by=current_user.id,
        )

        landlord_db.add(team)
        await landlord_db.flush()

        # Add members
        if request.member_ids:
            for member_id in request.member_ids:
                insert_stmt = team_members.insert().values(
                    team_id=team.id,
                    user_id=UUID(member_id),
                    added_at=datetime.utcnow()
                )
                await landlord_db.execute(insert_stmt)

        await landlord_db.commit()

        # Log audit - use tenant_db for audit logs (stored in tenant schema)
        await log_audit(
            db=tenant_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_CREATED,
            entity_type="team",
            entity_id=team.id,
            details={
                "team_name": team.name,
                "member_count": len(request.member_ids) if request.member_ids else 0,
            },
            ip_address=http_request.client.host if http_request.client else None,
            user_agent=http_request.headers.get("user-agent"),
        )

        # Return formatted team
        formatted_team = await format_team_response(team, landlord_db, tenant_db)
        return formatted_team
    except HTTPException:
        raise
    except Exception as e:
        await landlord_db.rollback()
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update a team
    """
    try:
        # Get team
        query = select(Team).where(
            and_(
                Team.id == team_id,
                Team.tenant_id == current_user.tenant_id,
                Team.is_active == True
            )
        )
        result = await landlord_db.execute(query)
        team = result.scalar_one_or_none()

        if not team:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Update fields
        if request.name is not None:
            team.name = request.name
        if request.description is not None:
            team.description = request.description
        if request.team_lead_id is not None:
            team.team_lead_id = UUID(request.team_lead_id) if request.team_lead_id else None

        team.updated_at = datetime.utcnow()

        # Update members if provided
        if request.member_ids is not None:
            # Remove existing members
            delete_stmt = team_members.delete().where(team_members.c.team_id == team_id)
            await landlord_db.execute(delete_stmt)

            # Add new members
            for member_id in request.member_ids:
                insert_stmt = team_members.insert().values(
                    team_id=team.id,
                    user_id=UUID(member_id),
                    added_at=datetime.utcnow()
                )
                await landlord_db.execute(insert_stmt)

        await landlord_db.commit()

        # Log audit
        await log_audit(
            db=tenant_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_UPDATED,
            entity_type="team",
            entity_id=team.id,
            details={"team_name": team.name},
            ip_address=http_request.client.host if http_request.client else None,
            user_agent=http_request.headers.get("user-agent"),
        )

        # Return formatted team
        formatted_team = await format_team_response(team, landlord_db, tenant_db)
        return formatted_team
    except HTTPException:
        raise
    except Exception as e:
        await landlord_db.rollback()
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Soft delete a team
    """
    try:
        # Get team
        query = select(Team).where(
            and_(
                Team.id == team_id,
                Team.tenant_id == current_user.tenant_id,
                Team.is_active == True
            )
        )
        result = await landlord_db.execute(query)
        team = result.scalar_one_or_none()

        if not team:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Soft delete
        team.is_active = False
        team.updated_at = datetime.utcnow()

        await landlord_db.commit()

        # Log audit
        await log_audit(
            db=tenant_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_DELETED,
            entity_type="team",
            entity_id=team.id,
            details={"team_name": team.name},
            ip_address=http_request.client.host if http_request.client else None,
            user_agent=http_request.headers.get("user-agent"),
        )

        return None
    except HTTPException:
        raise
    except Exception as e:
        await landlord_db.rollback()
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Add members to a team
    """
    try:
        # Get team
        query = select(Team).where(
            and_(
                Team.id == team_id,
                Team.tenant_id == current_user.tenant_id,
                Team.is_active == True
            )
        )
        result = await landlord_db.execute(query)
        team = result.scalar_one_or_none()

        if not team:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Add members
        from app.middleware.unit_visibility import log_team_membership_change

        for member_id in request.member_ids:
            # Check if already exists
            check_query = select(team_members).where(
                and_(
                    team_members.c.team_id == team_id,
                    team_members.c.user_id == UUID(member_id)
                )
            )
            check_result = await landlord_db.execute(check_query)
            if check_result.fetchone():
                continue  # Skip if already a member

            insert_stmt = team_members.insert().values(
                team_id=team.id,
                user_id=UUID(member_id),
                added_at=datetime.utcnow()
            )
            await landlord_db.execute(insert_stmt)

            # Team-Level Usage Visibility: Log membership history
            await log_team_membership_change(
                db=tenant_db,
                tenant_id=current_user.tenant_id,
                team_id=team.id,
                team_name=team.name,
                user_id=UUID(member_id),
                event_type="JOINED",
                changed_by=current_user.id,
            )

        team.updated_at = datetime.utcnow()
        await landlord_db.commit()

        # Log audit
        await log_audit(
            db=tenant_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_MEMBERS_ADDED,
            entity_type="team",
            entity_id=team.id,
            details={
                "team_name": team.name,
                "members_added": len(request.member_ids)
            },
            ip_address=http_request.client.host if http_request.client else None,
            user_agent=http_request.headers.get("user-agent"),
        )

        # Return formatted team
        formatted_team = await format_team_response(team, landlord_db, tenant_db)
        return formatted_team
    except HTTPException:
        raise
    except Exception as e:
        await landlord_db.rollback()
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
    landlord_db: AsyncSession = Depends(get_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Remove a member from a team
    """
    try:
        # Get team
        query = select(Team).where(
            and_(
                Team.id == team_id,
                Team.tenant_id == current_user.tenant_id,
                Team.is_active == True
            )
        )
        result = await landlord_db.execute(query)
        team = result.scalar_one_or_none()

        if not team:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found"
            )

        # Remove member
        delete_stmt = team_members.delete().where(
            and_(
                team_members.c.team_id == team_id,
                team_members.c.user_id == member_id
            )
        )
        await landlord_db.execute(delete_stmt)

        # Team-Level Usage Visibility: Log membership history
        from app.middleware.unit_visibility import log_team_membership_change
        await log_team_membership_change(
            db=tenant_db,
            tenant_id=current_user.tenant_id,
            team_id=team.id,
            team_name=team.name,
            user_id=member_id,
            event_type="LEFT",
            changed_by=current_user.id,
        )

        # If team lead was removed, clear team lead
        if team.team_lead_id == member_id:
            team.team_lead_id = None

        team.updated_at = datetime.utcnow()
        await landlord_db.commit()

        # Log audit
        await log_audit(
            db=tenant_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.TEAM_MEMBER_REMOVED,
            entity_type="team",
            entity_id=team.id,
            details={"team_name": team.name, "member_id": str(member_id)},
            ip_address=http_request.client.host if http_request.client else None,
            user_agent=http_request.headers.get("user-agent"),
        )

        return None
    except HTTPException:
        raise
    except Exception as e:
        await landlord_db.rollback()
        print(f"[TEAMS] Error removing team member: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
