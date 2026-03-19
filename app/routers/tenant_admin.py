"""
Tenant Admin Router (RBAC02)
Endpoints for Tenant Admin role functionality including:
- Feature access control
- Unit visibility and consumption metrics
- Billing visibility
- Team management
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List, Dict, Any
from uuid import UUID
from pydantic import BaseModel

from app.database import get_db
from app.dependencies import (
    get_current_user, require_tenant_admin, get_tenant_db, CurrentUser,
    ViewerPermissionExpansionBlockedException, get_client_ip,
)
from app.services.tenant_admin import TenantAdminService, PLAN_FEATURES
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()


# ============================================
# Response Models
# ============================================

class PlanFeaturesResponse(BaseModel):
    """Response for plan features"""
    plan_id: int
    plan_name: str
    features: List[str]
    teams_enabled: bool
    max_teams: int
    max_team_size: int


class ConsumptionMetricsResponse(BaseModel):
    """Response for consumption metrics"""
    resume_uploads: Dict[str, Any]
    resume_scoring: Dict[str, Any]
    assessments: Dict[str, Any]
    ai_interviews: Dict[str, Any]
    storage_gb: Dict[str, Any]
    seats: Dict[str, Any]


class BillingVisibilityResponse(BaseModel):
    """Response for billing visibility"""
    plan_id: int
    plan_name: str
    subscription_status: str
    plan_start_date: Optional[str]
    plan_expiry_date: Optional[str]
    trial_start_date: Optional[str]
    trial_end_date: Optional[str]
    payment_status: str
    resource_limits: Dict[str, Any]


class TeamCreateRequest(BaseModel):
    """Request to create a team"""
    name: str
    description: Optional[str] = None


class TeamResponse(BaseModel):
    """Response for team operations"""
    id: Optional[str] = None
    name: str
    description: Optional[str] = None
    member_count: int = 0
    is_active: bool = True
    created_at: Optional[str] = None


class TenantAdminInfo(BaseModel):
    """Response for Tenant Admin info"""
    id: str
    email: str
    full_name: Optional[str]
    role: str
    is_active: bool


# ============================================
# Plan Features Endpoints
# ============================================

@router.get("/plan-features", response_model=PlanFeaturesResponse)
async def get_plan_features(
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get features available in the tenant's current plan (RBAC02).
    Returns list of available features and team capabilities.
    """
    service = TenantAdminService(db, main_db)
    features = await service.get_plan_features(current_user.tenant_id)

    return PlanFeaturesResponse(
        plan_id=features.get("plan_id", 1),
        plan_name=features.get("plan_name", "Free Trial"),
        features=features.get("features", []),
        teams_enabled=features.get("teams_enabled", False),
        max_teams=features.get("max_teams", 0),
        max_team_size=features.get("max_team_size", 0),
    )


@router.get("/feature-check/{feature}")
async def check_feature_availability(
    feature: str,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Check if a specific feature is available in the tenant's plan.
    """
    service = TenantAdminService(db, main_db)
    is_available = await service.is_feature_available(feature, current_user.tenant_id)
    plan_features = await service.get_plan_features(current_user.tenant_id)

    return {
        "feature": feature,
        "is_available": is_available,
        "plan_name": plan_features.get("plan_name", "Free Trial"),
        "available_features": plan_features.get("features", []),
    }


# ============================================
# Unit Visibility Endpoints
# ============================================

@router.get("/consumption-metrics", response_model=ConsumptionMetricsResponse)
async def get_consumption_metrics(
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get unit consumption metrics for the Tenant Admin dashboard (RBAC02).
    Shows shared unit pools and consumption for the tenant.
    """
    service = TenantAdminService(db, main_db)
    metrics = await service.get_consumption_metrics(current_user.tenant_id)

    # Log audit for accessing unit visibility
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.UNIT_VISIBILITY_ACCESSED,
            entity_type="consumption_metrics",
            entity_id=None,
            details={"viewed_metrics": list(metrics.keys())},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    return ConsumptionMetricsResponse(**metrics)


@router.get("/usage-summary")
async def get_usage_summary(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get a quick usage summary for the Tenant Admin.
    """
    service = TenantAdminService(db, main_db)
    metrics = await service.get_consumption_metrics(current_user.tenant_id)

    # Calculate overall health status
    critical_count = 0
    warning_count = 0

    for key, value in metrics.items():
        if isinstance(value.get("percentage"), int):
            if value["percentage"] >= 100:
                critical_count += 1
            elif value["percentage"] >= 80:
                warning_count += 1

    if critical_count > 0:
        status = "critical"
        message = f"{critical_count} resource(s) at or over limit"
    elif warning_count > 0:
        status = "warning"
        message = f"{warning_count} resource(s) approaching limit"
    else:
        status = "healthy"
        message = "All resources within normal limits"

    return {
        "status": status,
        "message": message,
        "critical_count": critical_count,
        "warning_count": warning_count,
        "metrics_summary": {
            key: {
                "used": value.get("used", 0),
                "limit": value.get("limit", 0),
                "status": "critical" if isinstance(value.get("percentage"), int) and value["percentage"] >= 100
                         else "warning" if isinstance(value.get("percentage"), int) and value["percentage"] >= 80
                         else "healthy"
            }
            for key, value in metrics.items()
        }
    }


# ============================================
# Billing Visibility Endpoints
# ============================================

@router.get("/billing-info", response_model=BillingVisibilityResponse)
async def get_billing_info(
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get billing and subscription details visible to Tenant Admin (RBAC02).
    Includes plan info, billing cycle, resource limits, and expiry dates.
    """
    service = TenantAdminService(db, main_db)
    billing = await service.get_billing_visibility(current_user.tenant_id)

    # Log audit for accessing billing visibility
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.BILLING_VISIBILITY_ACCESSED,
            entity_type="billing_info",
            entity_id=None,
            details={"plan_id": billing.get("plan_id"), "plan_name": billing.get("plan_name")},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    return BillingVisibilityResponse(**billing)


# ============================================
# Team Management Endpoints
# ============================================

@router.get("/teams")
async def list_teams(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    List all teams in the tenant.
    Teams are only available if enabled in the tenant's plan.
    """
    service = TenantAdminService(db, main_db)
    teams_enabled, max_teams, max_team_size = await service.is_teams_enabled(current_user.tenant_id)

    if not teams_enabled:
        return {
            "teams_enabled": False,
            "message": "Team management is not available in your current plan. Upgrade to Professional or higher.",
            "teams": [],
        }

    # Get teams from database
    from sqlalchemy import text
    try:
        result = await db.execute(
            text("""
                SELECT id, name, description, is_active, created_at,
                       (SELECT COUNT(*) FROM team_members WHERE team_id = teams.id) as member_count
                FROM teams
                WHERE is_active = true
                ORDER BY created_at DESC
            """)
        )
        rows = result.fetchall()
        teams = [
            {
                "id": str(row[0]),
                "name": row[1],
                "description": row[2],
                "is_active": row[3],
                "created_at": row[4].isoformat() if row[4] else None,
                "member_count": row[5] or 0,
            }
            for row in rows
        ]
    except Exception as e:
        # Teams table may not exist
        print(f"[DEBUG] Error listing teams: {e}")
        teams = []

    current_count = len(teams)

    return {
        "teams_enabled": True,
        "max_teams": max_teams if max_teams != -1 else "Unlimited",
        "max_team_size": max_team_size if max_team_size != -1 else "Unlimited",
        "current_count": current_count,
        "can_create_more": max_teams == -1 or current_count < max_teams,
        "teams": teams,
    }


@router.post("/teams", response_model=TeamResponse, status_code=status.HTTP_201_CREATED)
async def create_team(
    team_data: TeamCreateRequest,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Create a new team (RBAC02).
    Only available if team creation is enabled in the tenant's plan.
    """
    service = TenantAdminService(db, main_db)

    # Validate team creation is allowed
    is_valid, error_message = await service.validate_team_creation(current_user.tenant_id)
    if not is_valid:
        # Log blocked action
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.TEAM_CREATION_BLOCKED_PLAN,
                entity_type="team",
                entity_id=None,
                details={"team_name": team_data.name, "reason": error_message},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "TEAM_CREATION_BLOCKED",
                "message": error_message,
            }
        )

    # Create team
    from sqlalchemy import text
    import uuid
    try:
        team_id = uuid.uuid4()
        await db.execute(
            text("""
                INSERT INTO teams (id, name, description, is_active, created_at, created_by)
                VALUES (:id, :name, :description, true, NOW(), :created_by)
            """),
            {
                "id": team_id,
                "name": team_data.name,
                "description": team_data.description,
                "created_by": current_user.id,
            }
        )
        await db.commit()

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.TEAM_CREATED,
                entity_type="team",
                entity_id=team_id,
                details={"team_name": team_data.name},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return TeamResponse(
            id=str(team_id),
            name=team_data.name,
            description=team_data.description,
            member_count=0,
            is_active=True,
        )
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error creating team: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create team. The teams feature may not be fully configured.",
        )


@router.delete("/teams/{team_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_team(
    team_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Delete a team (soft delete).
    """
    from sqlalchemy import text
    try:
        # Fetch team name before soft-delete for audit metadata
        _team_row = (await db.execute(
            text("SELECT name FROM teams WHERE id = :team_id AND is_active = true"),
            {"team_id": team_id}
        )).fetchone()
        _team_name = _team_row.name if _team_row else None

        result = await db.execute(
            text("UPDATE teams SET is_active = false WHERE id = :team_id"),
            {"team_id": team_id}
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Team not found",
            )

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.TEAM_DELETED,
                entity_type="team",
                entity_id=team_id,
                details={"team_id": str(team_id), "team_name": _team_name},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error deleting team: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete team",
        )


# ============================================
# Tenant Admin Info Endpoints
# ============================================

@router.get("/admins", response_model=List[TenantAdminInfo])
async def list_tenant_admins(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all Tenant Admins for the current tenant.
    """
    service = TenantAdminService(db)
    admins = await service.get_tenant_admins()

    return [
        TenantAdminInfo(
            id=str(admin["id"]),
            email=admin["email"],
            full_name=admin.get("full_name"),
            role=admin["role"],
            is_active=admin["is_active"],
        )
        for admin in admins
    ]


@router.get("/admin-count")
async def get_admin_count(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get count of active Tenant Admins.
    """
    service = TenantAdminService(db)
    count = await service.get_tenant_admin_count()

    return {
        "admin_count": count,
        "has_minimum": count >= 1,
        "message": "At least one Tenant Admin is required" if count < 1 else None,
    }


# ============================================
# Role Assignment Endpoints
# ============================================

@router.post("/assign-admin/{user_id}")
async def assign_tenant_admin_role(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Assign Tenant Admin role to a user (RBAC02).
    """
    from sqlalchemy import text

    try:
        # Update user role
        result = await db.execute(
            text("UPDATE users SET role = 'tenant_admin' WHERE id = :uid AND is_active = true"),
            {"uid": user_id}
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or already inactive",
            )

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.TENANT_ADMIN_ASSIGNED,
                entity_type="user",
                entity_id=user_id,
                details={"assigned_by": str(current_user.id)},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return {"message": "Tenant Admin role assigned successfully", "user_id": str(user_id)}

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error assigning admin role: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to assign Tenant Admin role",
        )


@router.post("/revoke-admin/{user_id}")
async def revoke_tenant_admin_role(
    user_id: UUID,
    new_role: str = "recruiter",
    req: Request = None,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Revoke Tenant Admin role from a user (RBAC02).
    Cannot revoke from the last Tenant Admin.
    """
    from sqlalchemy import text
    from app.services.tenant_admin import validate_tenant_admin_role_change

    # Prevent self-revocation
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot revoke your own Tenant Admin role",
        )

    # Validate this won't leave tenant without admin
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
                "error": "LAST_ADMIN_REVOKE_BLOCKED",
                "message": error_message,
            }
        )

    try:
        # Update user role
        result = await db.execute(
            text("UPDATE users SET role = :new_role WHERE id = :uid AND is_active = true"),
            {"uid": user_id, "new_role": new_role}
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or already inactive",
            )

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.TENANT_ADMIN_REVOKED,
                entity_type="user",
                entity_id=user_id,
                details={"new_role": new_role, "revoked_by": str(current_user.id)},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent") if req else None,
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return {"message": "Tenant Admin role revoked successfully", "user_id": str(user_id), "new_role": new_role}

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error revoking admin role: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to revoke Tenant Admin role",
        )


# ============================================
# Feature Permission Assignment (RBAC03)
# ============================================

class FeaturePermissionRequest(BaseModel):
    """Request to grant/revoke feature permissions"""
    permissions: Dict[str, bool]  # e.g., {"can_upload_resumes": true, "can_create_jd": false}


@router.get("/users/{user_id}/permissions")
async def get_user_permissions(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a user's current permissions (RBAC03).
    """
    from sqlalchemy import text

    try:
        result = await db.execute(
            text("SELECT role, permissions, full_name, email FROM users WHERE id = :uid"),
            {"uid": user_id}
        )
        row = result.fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        role = row[0] or "viewer"
        permissions = row[1] or {}

        # Get default permissions for role
        from app.models.tenant_user import TenantUser
        default_perms = TenantUser(role=role).get_default_permissions()

        # Merge with explicit permissions
        effective_perms = {**default_perms, **permissions}

        return {
            "user_id": str(user_id),
            "full_name": row[2],
            "email": row[3],
            "role": role,
            "default_permissions": default_perms,
            "explicit_permissions": permissions,
            "effective_permissions": effective_perms,
        }
    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error getting user permissions: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get user permissions",
        )


@router.put("/users/{user_id}/permissions")
async def update_user_permissions(
    user_id: UUID,
    permission_data: FeaturePermissionRequest,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Update a user's explicit permissions (RBAC03).
    Allows Tenant Admin to grant operational access to Billing Manager or other roles.
    """
    from sqlalchemy import text
    import json

    # Validate permissions are allowed
    allowed_permissions = {
        "can_create_jd", "can_manage_jd", "can_upload_resumes", "can_view_resumes",
        "can_access_internal_db", "can_create_assessments", "can_view_analytics",
        "can_manage_settings", "can_manage_users", "can_view_billing",
        "can_view_invoices", "can_view_usage",
    }

    invalid_perms = set(permission_data.permissions.keys()) - allowed_permissions
    if invalid_perms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid permission keys: {', '.join(invalid_perms)}",
        )

    try:
        # Get current user info
        result = await db.execute(
            text("SELECT role, permissions, email FROM users WHERE id = :uid AND is_active = true"),
            {"uid": user_id}
        )
        row = result.fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or inactive",
            )

        current_role = (row[0] or "").lower()
        current_perms = row[1] or {}
        user_email = row[2]

        # RBAC05: Block permission expansion for Viewer role
        if current_role == "viewer":
            # Check if any permissions are being granted (set to True)
            granting_permissions = [k for k, v in permission_data.permissions.items() if v is True]
            if granting_permissions:
                # Log blocked permission expansion attempt
                try:
                    await log_audit(
                        db=main_db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.VIEWER_PERMISSION_EXPANSION_BLOCKED,
                        entity_type="user",
                        entity_id=user_id,
                        details={
                            "user_email": user_email,
                            "attempted_permissions": granting_permissions,
                            "blocked_reason": "Viewer role cannot be granted additional feature-level permissions",
                        },
                        ip_address=get_client_ip(req),
                        user_agent=req.headers.get("user-agent"),
                        actor_role=current_user.role,
                    )
                except Exception:
                    pass

                raise ViewerPermissionExpansionBlockedException()

        # Merge new permissions with existing
        updated_perms = {**current_perms, **permission_data.permissions}

        # Update permissions
        await db.execute(
            text("UPDATE users SET permissions = :perms::jsonb WHERE id = :uid"),
            {"uid": user_id, "perms": json.dumps(updated_perms)}
        )
        await db.commit()

        # Log audit
        try:
            # Determine which permissions were granted vs revoked
            granted = [k for k, v in permission_data.permissions.items() if v]
            revoked = [k for k, v in permission_data.permissions.items() if not v]

            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FEATURE_ACCESS_GRANTED if granted else AuditAction.FEATURE_ACCESS_REVOKED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "user_email": user_email,
                    "user_role": current_role,
                    "permissions_granted": granted,
                    "permissions_revoked": revoked,
                    "updated_by": str(current_user.id),
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception as e:
            print(f"[DEBUG] Failed to log permission update audit: {e}")

        return {
            "message": "Permissions updated successfully",
            "user_id": str(user_id),
            "role": current_role,
            "updated_permissions": updated_perms,
        }

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error updating permissions: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update permissions",
        )


@router.post("/assign-billing-manager/{user_id}")
async def assign_billing_manager_role(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Assign Billing Manager role to a user (RBAC03).
    """
    from sqlalchemy import text
    import json

    try:
        # Update user role and set default billing manager permissions
        default_billing_perms = {
            "can_create_jd": False,
            "can_manage_jd": False,
            "can_upload_resumes": False,
            "can_view_resumes": False,
            "can_access_internal_db": False,
            "can_create_assessments": False,
            "can_view_analytics": True,
            "can_manage_settings": False,
            "can_manage_users": False,
            "can_view_billing": True,
            "can_view_invoices": True,
            "can_view_usage": True,
        }

        result = await db.execute(
            text("""
                UPDATE users
                SET role = 'billing_manager', permissions = :perms::jsonb
                WHERE id = :uid AND is_active = true
            """),
            {"uid": user_id, "perms": json.dumps(default_billing_perms)}
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or already inactive",
            )

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.BILLING_MANAGER_ASSIGNED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "assigned_by": str(current_user.id),
                    "default_permissions": default_billing_perms,
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return {
            "message": "Billing Manager role assigned successfully",
            "user_id": str(user_id),
            "permissions": default_billing_perms,
        }

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error assigning billing manager role: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to assign Billing Manager role",
        )


# ============================================
# Viewer Role Management (RBAC05)
# ============================================

@router.post("/assign-viewer/{user_id}")
async def assign_viewer_role(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Assign Viewer role to a user (RBAC05).
    Viewer role provides read-only access to reports and dashboards only.
    No feature-level permission expansion is supported for this role.
    """
    from sqlalchemy import text
    import json

    try:
        # Viewer has read-only default permissions (cannot be expanded)
        viewer_permissions = {
            "can_create_jd": False,
            "can_manage_jd": False,
            "can_upload_resumes": False,
            "can_view_resumes": True,  # Read-only view access
            "can_access_internal_db": False,
            "can_create_assessments": False,
            "can_view_analytics": True,  # Read-only analytics access
            "can_manage_settings": False,
            "can_manage_users": False,
            "can_view_billing": False,
            "can_view_invoices": False,
            "can_view_usage": False,
            "can_export": False,  # Viewers cannot export by default
        }

        result = await db.execute(
            text("""
                UPDATE users
                SET role = 'viewer', permissions = :perms::jsonb
                WHERE id = :uid AND is_active = true
            """),
            {"uid": user_id, "perms": json.dumps(viewer_permissions)}
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or already inactive",
            )

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.VIEWER_ROLE_ASSIGNED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "assigned_by": str(current_user.id),
                    "access_level": "read_only",
                    "note": "Read-only access to reports and dashboards only. No permission expansion allowed.",
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return {
            "message": "Viewer role assigned successfully",
            "user_id": str(user_id),
            "permissions": viewer_permissions,
            "access_level": "read_only",
            "note": "This user now has read-only access. Additional permissions cannot be granted to viewers.",
        }

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error assigning viewer role: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to assign Viewer role",
        )


# ============================================
# Standard User Management (RBAC04)
# ============================================

@router.post("/assign-standard-user/{user_id}")
async def assign_standard_user_role(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Assign Standard User role to a user (RBAC04).
    Standard Users have ZERO implicit permissions - all access must be explicitly granted.
    """
    from sqlalchemy import text
    import json

    try:
        # Standard User has ZERO default permissions
        zero_permissions = {
            "can_create_jd": False,
            "can_manage_jd": False,
            "can_upload_resumes": False,
            "can_view_resumes": False,
            "can_access_internal_db": False,
            "can_create_assessments": False,
            "can_view_analytics": False,
            "can_manage_settings": False,
            "can_manage_users": False,
            "can_view_billing": False,
            "can_view_invoices": False,
            "can_view_usage": False,
            "can_run_ai_interviews": False,
            "can_run_scoring": False,
        }

        result = await db.execute(
            text("""
                UPDATE users
                SET role = 'standard_user', permissions = :perms::jsonb
                WHERE id = :uid AND is_active = true
            """),
            {"uid": user_id, "perms": json.dumps(zero_permissions)}
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or already inactive",
            )

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.STANDARD_USER_ROLE_ASSIGNED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "assigned_by": str(current_user.id),
                    "note": "Zero default permissions - all access requires explicit grant",
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return {
            "message": "Standard User role assigned successfully",
            "user_id": str(user_id),
            "permissions": zero_permissions,
            "note": "This user now has zero implicit permissions. Grant specific permissions as needed.",
        }

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[DEBUG] Error assigning standard user role: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to assign Standard User role",
        )


@router.get("/available-roles")
async def list_available_roles(
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    List all available roles that can be assigned to users.
    """
    return {
        "roles": [
            {
                "code": "tenant_admin",
                "name": "Tenant Admin",
                "description": "Full administrative control over the tenant",
                "default_permissions": "All permissions granted",
                "is_admin": True,
            },
            {
                "code": "recruiter",
                "name": "Recruiter",
                "description": "Standard recruiter with access to JD, resumes, and assessments",
                "default_permissions": "JD, resume, assessment access",
                "is_admin": False,
            },
            {
                "code": "viewer",
                "name": "Viewer",
                "description": "Read-only access to reports and dashboards. No permission expansion allowed.",
                "default_permissions": "View resumes and analytics only (cannot be modified)",
                "is_admin": False,
                "is_read_only": True,
                "permission_expansion_blocked": True,
            },
            {
                "code": "billing_manager",
                "name": "Billing Manager",
                "description": "Read-only access to billing and subscription information",
                "default_permissions": "View billing, invoices, and usage only",
                "is_admin": False,
            },
            {
                "code": "standard_user",
                "name": "Standard User",
                "description": "Default role with ZERO implicit permissions. All access must be explicitly granted.",
                "default_permissions": "None - requires explicit permission grants",
                "is_admin": False,
                "is_default": True,
            },
        ],
        "default_role": "standard_user",
        "note": "Standard User is the recommended default role for new users to enforce least-privilege access.",
    }


@router.get("/available-permissions")
async def list_available_permissions(
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    List all available permissions that can be granted to users.
    """
    return {
        "permissions": [
            {"code": "can_create_jd", "name": "Create JD", "module": "Job Descriptions", "description": "Create new job descriptions"},
            {"code": "can_manage_jd", "name": "Manage JD", "module": "Job Descriptions", "description": "Edit and delete job descriptions"},
            {"code": "can_upload_resumes", "name": "Upload Resumes", "module": "Resumes", "description": "Upload new resumes"},
            {"code": "can_view_resumes", "name": "View Resumes", "module": "Resumes", "description": "View and search resumes"},
            {"code": "can_access_internal_db", "name": "Internal Database", "module": "Resumes", "description": "Access internal resume database"},
            {"code": "can_create_assessments", "name": "Create Assessments", "module": "Assessments", "description": "Create and manage assessments"},
            {"code": "can_view_analytics", "name": "View Analytics", "module": "Analytics", "description": "View reports and analytics"},
            {"code": "can_manage_settings", "name": "Manage Settings", "module": "Settings", "description": "Modify company settings"},
            {"code": "can_manage_users", "name": "Manage Users", "module": "Users", "description": "Create and manage users"},
            {"code": "can_view_billing", "name": "View Billing", "module": "Billing", "description": "View billing information"},
            {"code": "can_view_invoices", "name": "View Invoices", "module": "Billing", "description": "View invoice history"},
            {"code": "can_view_usage", "name": "View Usage", "module": "Usage", "description": "View usage metrics"},
            {"code": "can_run_scoring", "name": "Run Scoring", "module": "AI Features", "description": "Run resume scoring"},
            {"code": "can_run_ai_interviews", "name": "AI Interviews", "module": "AI Features", "description": "Conduct AI interviews"},
        ],
        "modules": [
            {"code": "jd", "name": "Job Descriptions"},
            {"code": "resumes", "name": "Resumes"},
            {"code": "assessments", "name": "Assessments"},
            {"code": "analytics", "name": "Analytics"},
            {"code": "settings", "name": "Settings"},
            {"code": "users", "name": "User Management"},
            {"code": "billing", "name": "Billing"},
            {"code": "ai", "name": "AI Features"},
        ],
    }


# ============================================
# User-Level Feature Permission Assignment (RBAC06)
# ============================================

class FeatureFlagRequest(BaseModel):
    """Request to assign a single feature flag"""
    feature: str  # Feature code (e.g., "resume_upload", "ai_interview")
    enabled: bool


class BulkFeatureFlagRequest(BaseModel):
    """Request to bulk assign feature flags"""
    features: Dict[str, bool]  # e.g., {"resume_upload": true, "ai_interview": false}


@router.get("/users/{user_id}/feature-flags")
async def get_user_feature_flags(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get feature flags for a user (RBAC06).
    Returns list of enabled feature codes for the user.
    Frontend expects: { enabled_features: string[] }
    """
    from app.services.feature_permissions import FeaturePermissionService

    service = FeaturePermissionService(db, main_db)
    result = await service.get_user_feature_permissions_detail(user_id, current_user.tenant_id)

    # Log audit
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.FEATURE_FLAGS_VIEWED,
            entity_type="user",
            entity_id=user_id,
            details={"viewed_by": str(current_user.id)},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    # Transform response to match frontend expectations
    # Frontend expects: { enabled_features: string[] }
    enabled_features = [
        feature["feature_code"]
        for feature in result.get("features", [])
        if feature.get("enabled_for_user", False)
    ]

    return {
        "enabled_features": enabled_features
    }


@router.post("/users/{user_id}/feature-flags")
async def assign_user_feature_flag(
    user_id: UUID,
    flag_data: FeatureFlagRequest,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Assign or revoke a single feature flag for a user (RBAC06).
    Feature must be available in the tenant's plan.
    Changes take effect immediately.
    """
    from app.services.feature_permissions import FeaturePermissionService, FeatureFlag

    # Validate feature code
    try:
        feature = FeatureFlag(flag_data.feature)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_FEATURE",
                "message": f"Invalid feature code: {flag_data.feature}",
                "valid_features": [f.value for f in FeatureFlag],
            }
        )

    service = FeaturePermissionService(db, main_db)
    success, message, details = await service.assign_feature_flag(
        user_id=user_id,
        feature=feature,
        enabled=flag_data.enabled,
        tenant_id=current_user.tenant_id,
        acting_admin_id=current_user.id,
    )

    if not success:
        # Determine appropriate audit action for failure
        if "plan" in message.lower():
            audit_action = AuditAction.FEATURE_FLAG_BLOCKED_PLAN
        elif "suspended" in message.lower() or "expired" in message.lower():
            audit_action = AuditAction.FEATURE_FLAG_BLOCKED_TENANT_STATUS
        else:
            audit_action = AuditAction.FEATURE_ACCESS_DENIED

        # Log blocked action
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=audit_action,
                entity_type="user",
                entity_id=user_id,
                details={
                    "feature": flag_data.feature,
                    "enabled": flag_data.enabled,
                    "error": message,
                    **details,
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "FEATURE_FLAG_BLOCKED",
                "message": message,
                "details": details,
            }
        )

    # Log successful assignment
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.FEATURE_FLAG_ASSIGNED if flag_data.enabled else AuditAction.FEATURE_FLAG_REVOKED,
            entity_type="user",
            entity_id=user_id,
            details={
                "feature": flag_data.feature,
                "enabled": flag_data.enabled,
                "acting_admin": str(current_user.id),
                **details,
            },
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    return {
        "success": True,
        "message": message,
        "user_id": str(user_id),
        "feature": flag_data.feature,
        "enabled": flag_data.enabled,
        "effective_immediately": True,
    }


@router.put("/users/{user_id}/feature-flags")
async def bulk_assign_user_feature_flags(
    user_id: UUID,
    flag_data: BulkFeatureFlagRequest,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Bulk assign or revoke multiple feature flags for a user (RBAC06).
    All features must be available in the tenant's plan.
    Changes take effect immediately.
    """
    from app.services.feature_permissions import FeaturePermissionService

    service = FeaturePermissionService(db, main_db)
    success, message, details = await service.bulk_assign_feature_flags(
        user_id=user_id,
        feature_flags=flag_data.features,
        tenant_id=current_user.tenant_id,
        acting_admin_id=current_user.id,
    )

    if not success:
        # Log blocked action
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FEATURE_FLAG_BLOCKED_PLAN,
                entity_type="user",
                entity_id=user_id,
                details={
                    "features": flag_data.features,
                    "error": message,
                    **details,
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "FEATURE_FLAGS_BLOCKED",
                "message": message,
                "details": details,
            }
        )

    # Log successful bulk update
    try:
        await log_audit(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.FEATURE_FLAG_BULK_UPDATE,
            entity_type="user",
            entity_id=user_id,
            details={
                "features_updated": flag_data.features,
                "acting_admin": str(current_user.id),
                **details,
            },
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    return {
        "success": True,
        "message": message,
        "user_id": str(user_id),
        "features_updated": details.get("updated_features", []),
        "effective_immediately": True,
    }


@router.get("/feature-flags/available")
async def get_available_feature_flags(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get all available feature flags with plan availability (RBAC06).
    Shows which features are available in the current plan.
    """
    from app.services.feature_permissions import (
        FeaturePermissionService,
        FeatureFlag,
        FEATURE_METADATA,
        PLAN_FEATURES,
    )

    service = FeaturePermissionService(db, main_db)
    plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
    plan_features = service.get_plan_features(plan_id)
    plan_info = PLAN_FEATURES.get(plan_id, {})

    features = []
    for feature in FeatureFlag:
        metadata = FEATURE_METADATA.get(feature, {})
        features.append({
            "code": feature.value,
            "name": metadata.get("name", feature.value),
            "description": metadata.get("description", ""),
            "category": metadata.get("category", "Other"),
            "icon": metadata.get("icon", ""),
            "available_in_plan": feature in plan_features,
        })

    # Group by category
    categories = {}
    for feat in features:
        cat = feat["category"]
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(feat)

    return {
        "plan_id": plan_id,
        "plan_name": plan_info.get("name", "Unknown"),
        "all_features": features,  # All features with availability info (frontend expects this)
        "available_features": [f["code"] for f in features if f["available_in_plan"]],  # Feature codes available in plan
        "feature_details": [f for f in features if f["available_in_plan"]],  # Details of features in plan
        "features_by_category": categories,
        "total_features": len(features),
        "available_in_plan": len([f for f in features if f["available_in_plan"]]),
    }


@router.get("/feature-flags/check/{feature}")
async def check_feature_access(
    feature: str,
    user_id: Optional[UUID] = None,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Check if a feature is accessible for the current user or a specified user (RBAC06).
    Returns detailed access information including plan and permission status.
    """
    from app.services.feature_permissions import FeaturePermissionService, FeatureFlag

    # Validate feature code
    try:
        feature_enum = FeatureFlag(feature)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_FEATURE",
                "message": f"Invalid feature code: {feature}",
                "valid_features": [f.value for f in FeatureFlag],
            }
        )

    target_user_id = user_id or current_user.id
    service = FeaturePermissionService(db, main_db)

    # Get plan info
    plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
    in_plan = service.is_feature_in_plan(feature_enum, plan_id)

    # Check user access
    has_access, reason = await service.check_user_feature_access(
        target_user_id,
        feature_enum,
        current_user.tenant_id,
    )

    return {
        "feature": feature,
        "user_id": str(target_user_id),
        "has_access": has_access,
        "reason": reason,
        "available_in_plan": in_plan,
        "plan_id": plan_id,
    }


@router.get("/users/{user_id}/feature-summary")
async def get_user_feature_summary(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get a summary of enabled features for a user (RBAC06).
    Shows count of enabled features and quick overview.
    """
    from app.services.feature_permissions import FeaturePermissionService

    service = FeaturePermissionService(db, main_db)
    detail = await service.get_user_feature_permissions_detail(user_id, current_user.tenant_id)

    enabled_features = [f for f in detail["features"] if f["enabled_for_user"]]
    available_features = [f for f in detail["features"] if f["available_in_plan"]]

    return {
        "user_id": str(user_id),
        "user_email": detail.get("user_email"),
        "user_name": detail.get("user_name"),
        "user_role": detail.get("user_role"),
        "plan_name": detail.get("plan_name"),
        "total_features": len(detail["features"]),
        "available_in_plan": len(available_features),
        "enabled_for_user": len(enabled_features),
        "enabled_features": [f["feature_code"] for f in enabled_features],
        "available_features": [f["feature_code"] for f in available_features],
    }


@router.post("/users/{user_id}/reset-feature-flags")
async def reset_user_feature_flags(
    user_id: UUID,
    req: Request,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Reset all feature flags for a user to default (disabled) state (RBAC06).
    Useful for enforcing least-privilege access.
    """
    from sqlalchemy import text
    import json
    from app.services.feature_permissions import FEATURE_TO_PERMISSION_MAP

    try:
        # Get user info
        result = await db.execute(
            text("SELECT role, email, permissions FROM users WHERE id = :user_id AND is_active = true"),
            {"user_id": user_id}
        )
        row = result.fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found or inactive",
            )

        user_role = row[0]
        user_email = row[1]
        current_perms = row[2] or {}

        # Reset all feature flags to False
        for perm_key in FEATURE_TO_PERMISSION_MAP.values():
            current_perms[perm_key] = False

        # Save
        await db.execute(
            text("UPDATE users SET permissions = :perms::jsonb WHERE id = :user_id"),
            {"user_id": user_id, "perms": json.dumps(current_perms)}
        )
        await db.commit()

        # Log audit
        try:
            await log_audit(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.USER_FEATURE_PERMISSIONS_UPDATED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "action": "reset_all_feature_flags",
                    "user_email": user_email,
                    "user_role": user_role,
                    "reset_by": str(current_user.id),
                },
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role=current_user.role,
            )
        except Exception:
            pass

        return {
            "success": True,
            "message": "All feature flags reset to default (disabled)",
            "user_id": str(user_id),
            "user_email": user_email,
            "effective_immediately": True,
        }

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        print(f"[RBAC06] Error resetting feature flags: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to reset feature flags",
        )


# ============================================
# Mandatory Permission Dependency Enforcement (RBAC07)
# ============================================

@router.get("/dependencies/matrix")
async def get_dependency_matrix(
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get the full permission dependency matrix (RBAC07).
    Shows which features require which dependencies.
    This is a system-level configuration that cannot be overridden by Tenant Admins.
    """
    from app.services.feature_permissions import (
        FeatureFlag,
        PERMISSION_DEPENDENCIES,
        REVERSE_DEPENDENCIES,
        FEATURE_METADATA,
        FeaturePermissionService,
    )

    service = FeaturePermissionService(db, main_db)
    plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
    plan_features = service.get_plan_features(plan_id)

    # Build dependency matrix with plan availability
    matrix = []
    for parent, dependencies in PERMISSION_DEPENDENCIES.items():
        parent_in_plan = parent in plan_features
        deps_status = []
        all_deps_available = True

        for dep in dependencies:
            dep_in_plan = dep in plan_features
            if not dep_in_plan:
                all_deps_available = False
            deps_status.append({
                "code": dep.value,
                "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
                "available_in_plan": dep_in_plan,
            })

        matrix.append({
            "parent": {
                "code": parent.value,
                "name": FEATURE_METADATA.get(parent, {}).get("name", parent.value),
                "available_in_plan": parent_in_plan,
            },
            "requires": deps_status,
            "can_be_enabled": parent_in_plan and all_deps_available,
            "blocked_reason": None if (parent_in_plan and all_deps_available) else
                             "Parent not in plan" if not parent_in_plan else
                             "Some dependencies not in plan",
        })

    # Also show reverse dependencies
    reverse_matrix = []
    for dep, parents in REVERSE_DEPENDENCIES.items():
        reverse_matrix.append({
            "feature": {
                "code": dep.value,
                "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
            },
            "required_by": [
                {
                    "code": p.value,
                    "name": FEATURE_METADATA.get(p, {}).get("name", p.value),
                }
                for p in parents
            ],
        })

    return {
        "dependencies": matrix,
        "reverse_dependencies": reverse_matrix,
        "plan_id": plan_id,
        "note": "This is a system-level configuration that cannot be overridden by Tenant Admins.",
        "enforcement_rules": [
            "When enabling a parent permission, all dependencies are auto-enabled",
            "Dependencies cannot be disabled while parent permission remains enabled",
            "All dependencies must be available in the plan to enable the parent",
        ],
    }


@router.get("/dependencies/{feature}")
async def get_feature_dependencies(
    feature: str,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get dependencies for a specific feature (RBAC07).
    Shows what will be auto-enabled when this feature is enabled.
    """
    from app.services.feature_permissions import (
        FeatureFlag,
        get_dependency_info,
        get_all_dependencies,
        FeaturePermissionService,
    )

    # Validate feature code
    try:
        feature_enum = FeatureFlag(feature)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_FEATURE",
                "message": f"Invalid feature code: {feature}",
                "valid_features": [f.value for f in FeatureFlag],
            }
        )

    service = FeaturePermissionService(db, main_db)
    plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
    plan_features = service.get_plan_features(plan_id)

    dep_info = get_dependency_info(feature_enum)
    all_deps = get_all_dependencies(feature_enum)

    # Check plan availability
    feature_in_plan = feature_enum in plan_features
    all_deps_in_plan = all(d in plan_features for d in all_deps)

    return {
        **dep_info,
        "available_in_plan": feature_in_plan,
        "all_dependencies_in_plan": all_deps_in_plan,
        "can_be_enabled": feature_in_plan and all_deps_in_plan,
        "plan_id": plan_id,
        "auto_enable_note": f"Enabling '{feature}' will automatically enable: {', '.join(d.value for d in all_deps)}" if all_deps else None,
    }


class DependencyValidationRequest(BaseModel):
    """Request to validate feature changes for dependency rules"""
    features: Dict[str, bool]  # Features to enable/disable


@router.post("/dependencies/validate")
async def validate_feature_changes(
    req_body: DependencyValidationRequest,
    req: Request,
    user_id: Optional[UUID] = None,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Validate proposed feature changes against dependency rules (RBAC07).
    Returns what will be auto-enabled and if any changes are blocked.
    Does not modify permissions - only validates.
    """
    from app.services.feature_permissions import (
        FeatureFlag,
        FeaturePermissionService,
        get_all_dependencies,
        get_dependent_parents,
        FEATURE_METADATA,
    )

    service = FeaturePermissionService(db, main_db)
    plan_id = await service.get_tenant_plan_id(current_user.tenant_id)
    plan_features = service.get_plan_features(plan_id)

    target_user_id = user_id or current_user.id
    current_flags = await service.get_user_feature_flags(target_user_id)

    features_to_enable = []
    features_to_disable = []
    invalid_features = []

    for feature_code, enabled in req_body.features.items():
        try:
            feature = FeatureFlag(feature_code)
            if enabled:
                features_to_enable.append(feature)
            else:
                features_to_disable.append(feature)
        except ValueError:
            invalid_features.append(feature_code)

    # Check what will be auto-enabled
    auto_enabled = []
    for feature in features_to_enable:
        deps = get_all_dependencies(feature)
        for dep in deps:
            # Will be auto-enabled if not already enabled and not in enable list
            already_enabled = current_flags.get(dep.value, False)
            explicitly_enabling = dep in features_to_enable
            if not already_enabled and not explicitly_enabling:
                auto_enabled.append({
                    "feature": dep.value,
                    "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
                    "required_by": feature.value,
                })

    # Check what revocations are blocked
    blocked_revocations = []
    for feature in features_to_disable:
        parents = get_dependent_parents(feature)
        for parent in parents:
            # Parent will block if: currently enabled AND not being disabled
            parent_enabled = current_flags.get(parent.value, False)
            parent_being_disabled = parent in features_to_disable
            parent_being_enabled = parent in features_to_enable

            if (parent_enabled and not parent_being_disabled) or parent_being_enabled:
                blocked_revocations.append({
                    "feature": feature.value,
                    "name": FEATURE_METADATA.get(feature, {}).get("name", feature.value),
                    "blocked_by": parent.value,
                    "blocked_by_name": FEATURE_METADATA.get(parent, {}).get("name", parent.value),
                })

    # Check plan availability
    plan_blocked = []
    for feature in features_to_enable:
        if feature not in plan_features:
            plan_blocked.append({
                "feature": feature.value,
                "name": FEATURE_METADATA.get(feature, {}).get("name", feature.value),
                "reason": "Not available in plan",
            })
        # Also check dependencies
        deps = get_all_dependencies(feature)
        for dep in deps:
            if dep not in plan_features:
                plan_blocked.append({
                    "feature": dep.value,
                    "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
                    "reason": f"Required by {feature.value}, not available in plan",
                })

    is_valid = len(blocked_revocations) == 0 and len(plan_blocked) == 0 and len(invalid_features) == 0

    return {
        "valid": is_valid,
        "user_id": str(target_user_id),
        "proposed_changes": {
            "enable": [f.value for f in features_to_enable],
            "disable": [f.value for f in features_to_disable],
        },
        "auto_enabled_dependencies": auto_enabled,
        "blocked_revocations": blocked_revocations,
        "plan_blocked": plan_blocked,
        "invalid_features": invalid_features,
        "message": "Validation passed" if is_valid else "Some changes are blocked",
        "can_proceed": is_valid,
    }


@router.get("/users/{user_id}/dependencies/status")
async def get_user_dependency_status(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_db),
):
    """
    Get dependency status for a user's current permissions (RBAC07).
    Shows which permissions are locked due to dependencies.
    """
    from app.services.feature_permissions import (
        FeatureFlag,
        FeaturePermissionService,
        get_dependent_parents,
        FEATURE_METADATA,
    )

    service = FeaturePermissionService(db, main_db)
    user_flags = await service.get_user_feature_flags(user_id)

    # Build status for each feature
    feature_status = []
    for feature in FeatureFlag:
        enabled = user_flags.get(feature.value, False)
        parents = get_dependent_parents(feature)

        # Check if any parent is enabled (which would lock this feature)
        locking_parents = [p for p in parents if user_flags.get(p.value, False)]

        feature_status.append({
            "feature": feature.value,
            "name": FEATURE_METADATA.get(feature, {}).get("name", feature.value),
            "enabled": enabled,
            "can_be_disabled": len(locking_parents) == 0,
            "locked_by": [
                {"code": p.value, "name": FEATURE_METADATA.get(p, {}).get("name", p.value)}
                for p in locking_parents
            ] if locking_parents else None,
            "locked_reason": f"Required by: {', '.join(FEATURE_METADATA.get(p, {}).get('name', p.value) for p in locking_parents)}" if locking_parents else None,
        })

    locked_features = [f for f in feature_status if f["locked_by"]]

    return {
        "user_id": str(user_id),
        "features": feature_status,
        "locked_count": len(locked_features),
        "locked_features": locked_features,
        "note": "Locked features cannot be disabled until their parent permissions are disabled first.",
    }
