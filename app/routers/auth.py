"""
Authentication Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta
from typing_extensions import Annotated

from app.database import get_db
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    TokenResponse,
    UserResponse,
    RefreshTokenRequest,
    ChangePasswordRequest,
    PermissionsResponse,
)
from app.services.auth import AuthService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_current_user, CurrentUser
from app.models.user import User

router = APIRouter()


@router.post("/login", response_model=LoginResponse)
async def login(
    request: LoginRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Login with email and password.
    Returns user info, tenant info, and JWT tokens.
    """
    auth_service = AuthService(db)
    result = await auth_service.login(request.email, request.password)

    if not result:
        # Log failed login attempt
        try:
            await log_audit(
                db=db,
                tenant_id=None,  # Unknown at this point
                user_id=None,
                action=AuditAction.LOGIN_FAILED,
                entity_type="user",
                details={"email": request.email, "reason": "Invalid credentials"},
                ip_address=req.client.host if req.client else None,
                user_agent=req.headers.get("user-agent"),
            )
        except Exception:
            pass  # Don't fail login on audit error
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    # Log successful login
    try:
        await log_audit(
            db=db,
            tenant_id=result.get("tenant", {}).get("id") or result.get("user", {}).get("tenant_id"),
            user_id=result.get("user", {}).get("id"),
            action=AuditAction.LOGIN,
            entity_type="user",
            entity_id=result.get("user", {}).get("id"),
            details={"email": request.email},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass  # Don't fail login on audit error

    return result


@router.post("/login/form", response_model=LoginResponse)
async def login_form(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: AsyncSession = Depends(get_db),
):
    """
    OAuth2 compatible login endpoint.
    """
    auth_service = AuthService(db)
    result = await auth_service.login(form_data.username, form_data.password)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    return result


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Refresh access token using refresh token.
    """
    auth_service = AuthService(db)
    tokens = await auth_service.refresh_tokens(request.refresh_token)

    if not tokens:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    return tokens


@router.post("/logout")
async def logout(
    req: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Logout current user and invalidate tokens.
    """
    # Log logout
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.LOGOUT,
            entity_type="user",
            entity_id=current_user.id,
            details={"email": current_user.email},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass  # Don't fail logout on audit error

    # For tenant users, we just clear the token on client side
    # For main DB users, we can invalidate the session
    if not current_user.is_tenant_admin and not current_user.database_name:
        auth_service = AuthService(db)
        await auth_service.logout(current_user.id)
    return {"message": "Successfully logged out"}


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current authenticated user info.
    """
    from datetime import datetime
    from sqlalchemy import text

    # Get plan_id from tenant record
    plan_id = None
    is_trial = None
    try:
        result = await db.execute(
            text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
            {"tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()
        if row:
            plan_id = row[0]
            is_trial = plan_id == 1 if plan_id else True
    except Exception as e:
        print(f"[AUTH] Error fetching plan_id: {e}")

    return UserResponse(
        id=current_user.id,
        tenant_id=current_user.tenant_id,
        email=current_user.email,
        name=current_user.name,
        role=current_user.role,
        phone=None,  # CurrentUser doesn't have phone
        avatar_url=None,  # CurrentUser doesn't have avatar_url
        is_active=True,  # If we got here, user is active
        permissions=PermissionsResponse(
            can_create_jd=current_user.can_create_jd,
            can_manage_jd=current_user.can_manage_jd,
            can_upload_resumes=current_user.can_upload_resumes,
            can_view_resumes=current_user.can_view_resumes,
            can_access_internal_db=current_user.can_access_internal_db,
            can_create_assessments=current_user.can_create_assessments,
            can_view_analytics=current_user.can_view_analytics,
            can_manage_settings=current_user.can_manage_settings,
            can_manage_users=current_user.can_manage_users,
        ),
        last_login=None,  # CurrentUser doesn't track this
        created_at=datetime.utcnow(),  # Placeholder
        plan_id=plan_id,
        is_trial=is_trial,
    )


@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    req: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Change current user's password.
    """
    # TODO: Implement password change for tenant users
    if current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Password change not yet implemented for tenant users",
        )

    auth_service = AuthService(db)
    success = await auth_service.change_password(
        current_user.id,
        request.current_password,
        request.new_password,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    # Log password change
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.PASSWORD_CHANGE,
            entity_type="user",
            entity_id=current_user.id,
            details={"email": current_user.email},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass

    return {"message": "Password changed successfully"}
