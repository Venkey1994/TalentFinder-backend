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
    LoginError,
    LoginErrorCode,
    TokenResponse,
    UserResponse,
    RefreshTokenRequest,
    ChangePasswordRequest,
    PermissionsResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    VerifyResetOTPRequest,
    VerifyResetOTPResponse,
    ResetPasswordRequest,
    ResetPasswordResponse,
)
from app.services.auth import AuthService
from app.services.password_reset import PasswordResetService
from app.services.email import send_password_reset_otp, verify_password_reset_otp
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_current_user, get_tenant_db, CurrentUser
from app.services.activity_logging import log_login, log_logout, log_activity_async
from app.tenant_db import TenantDatabaseManager


def log_login_failed(email: str, reason: str, error_message: str, ip_address: str = None):
    """Log failed login attempt to control plane (fire-and-forget)"""
    # For failed logins, we don't have tenant_id - use a placeholder UUID
    from uuid import UUID
    placeholder_tenant = UUID("00000000-0000-0000-0000-000000000000")
    log_activity_async(
        tenant_id=placeholder_tenant,
        user_id=None,
        user_email=email,
        activity_type="USER_LOGIN_FAILED",
        metadata={
            "reason": reason,
            "error_message": error_message,
        },
        ip_address=ip_address,
    )
from app.models.user import User
import re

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
    Optional subdomain parameter to specify which tenant to login to (required if user exists in multiple tenants).
    """
    auth_service = AuthService(db)
    result = await auth_service.login(request.email, request.password, subdomain=request.subdomain)

    # Check if result is a LoginError
    if isinstance(result, LoginError):
        # Log failed login attempt
        try:
            await log_audit(
                db=db,
                tenant_id=None,  # Unknown at this point
                user_id=None,
                action=AuditAction.LOGIN_FAILED,
                entity_type="user",
                details={
                    "email": request.email,
                    "reason": result.code.value,
                    "error_message": result.message
                },
                ip_address=req.client.host if req.client else None,
                user_agent=req.headers.get("user-agent"),
            )
        except Exception:
            pass  # Don't fail login on audit error

        # Log failed login to control plane (fire-and-forget)
        log_login_failed(
            email=request.email,
            reason=result.code.value,
            error_message=result.message,
            ip_address=req.client.host if req.client else None,
        )

        # Return user-friendly error message based on error code
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=result.message,
        )

    # Log successful login to tenant database
    try:
        from sqlalchemy import text
        # Get tenant database connection info from landlord DB
        tenant_result = await db.execute(
            text("""
                SELECT database_name, schema_name, database_host, database_port, isolation_type
                FROM tenants WHERE id = :tenant_id
            """),
            {"tenant_id": result.user.tenant_id}
        )
        tenant_row = tenant_result.fetchone()

        if tenant_row:
            db_name, schema_name, db_host, db_port, isolation_type = tenant_row
            # Use tenant database session for audit logging
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                db_name, schema_name, db_host, db_port, isolation_type or "DATABASE"
            ) as tenant_db:
                await log_audit(
                    db=tenant_db,
                    tenant_id=result.user.tenant_id,
                    user_id=result.user.id,
                    action=AuditAction.LOGIN,
                    entity_type="user",
                    entity_id=result.user.id,
                    details={"email": request.email},
                    ip_address=req.client.host if req.client else None,
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                )
                print(f"[AUDIT] Successfully logged login for {request.email} to tenant DB")
        else:
            print(f"[AUDIT] Tenant not found for audit logging: {result.user.tenant_id}")
    except Exception as e:
        print(f"[AUDIT] Failed to log login: {e}")
        import traceback
        traceback.print_exc()

    # Log activity to control plane (fire-and-forget)
    log_login(
        tenant_id=result.user.tenant_id,
        user_id=result.user.id,
        user_email=result.user.email,
        ip_address=req.client.host if req.client else None,
    )

    return result


@router.post("/login/form", response_model=LoginResponse)
async def login_form(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    OAuth2 compatible login endpoint.
    """
    auth_service = AuthService(db)
    result = await auth_service.login(form_data.username, form_data.password)

    # Check if result is a LoginError
    if isinstance(result, LoginError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=result.message,
        )

    # Log successful login to tenant database
    try:
        from sqlalchemy import text
        tenant_result = await db.execute(
            text("""
                SELECT database_name, schema_name, database_host, database_port, isolation_type
                FROM tenants WHERE id = :tenant_id
            """),
            {"tenant_id": result.user.tenant_id}
        )
        tenant_row = tenant_result.fetchone()

        if tenant_row:
            db_name, schema_name, db_host, db_port, isolation_type = tenant_row
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                db_name, schema_name, db_host, db_port, isolation_type or "DATABASE"
            ) as tenant_db:
                await log_audit(
                    db=tenant_db,
                    tenant_id=result.user.tenant_id,
                    user_id=result.user.id,
                    action=AuditAction.LOGIN,
                    entity_type="user",
                    entity_id=result.user.id,
                    details={"email": form_data.username},
                    ip_address=req.client.host if req.client else None,
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                )
    except Exception as e:
        print(f"[AUDIT] Failed to log form login: {e}")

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
    # Log logout to tenant database
    try:
        if current_user.database_name:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                current_user.database_name,
                current_user.schema_name,
                current_user.database_host,
                current_user.database_port,
                current_user.isolation_type or "DATABASE"
            ) as tenant_db:
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.LOGOUT,
                    entity_type="user",
                    entity_id=current_user.id,
                    details={"email": current_user.email},
                    ip_address=req.client.host if req.client else None,
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                )
    except Exception as e:
        print(f"[AUDIT] Failed to log logout: {e}")

    # Log activity to control plane (fire-and-forget)
    log_logout(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        user_email=current_user.email,
    )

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
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get current authenticated user info.
    """
    from datetime import datetime
    from sqlalchemy import text

    # Get plan_id and tenant status info from tenant record
    plan_id = None
    is_trial = None
    tenant_status = None
    suspension_reason = None
    suspension_notes = None
    suspended_at = None

    try:
        result = await db.execute(
            text("""
                SELECT plan_id, status, suspension_reason, suspension_notes, suspended_at
                FROM tenants WHERE id = :tenant_id
            """),
            {"tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()
        if row:
            plan_id = row[0]
            is_trial = plan_id == 1 if plan_id else True
            tenant_status = row[1]
            db_suspension_reason = row[2]
            suspension_notes = row[3]
            suspended_at = row[4]

            # Map suspension reason code to user-friendly message
            if tenant_status == "SUSPENDED" and db_suspension_reason:
                reason_map = {
                    "POLICY_VIOLATION": "Your account has been suspended due to a policy violation. Please contact support for more information.",
                    "NON_PAYMENT": "Your account has been suspended due to payment issues. Please update your payment method to restore access.",
                    "SECURITY_CONCERN": "Your account has been suspended for security review. Our team is investigating and will contact you shortly.",
                    "ABUSE": "Your account has been suspended due to a terms of service violation. Please contact support for details.",
                    "REQUESTED_BY_TENANT": "Your account has been suspended at your organization's request. Please contact your administrator.",
                    "OTHER": "Your account has been suspended. Please contact support for assistance.",
                }
                suspension_reason = reason_map.get(db_suspension_reason, db_suspension_reason)

                # If suspension_notes contains a custom message from control plane, use it
                if suspension_notes:
                    suspension_reason = f"{suspension_reason} Reason: {suspension_notes}"
    except Exception as e:
        print(f"[AUTH] Error fetching tenant info: {e}")

    # Suspension reason is read from local DB (synced by control plane when tenant is suspended)

    # Only tenant admins can upgrade plan and manage billing
    can_upgrade_plan = current_user.is_tenant_admin or current_user.role.lower() == "admin"
    can_manage_billing_flag = current_user.is_tenant_admin or current_user.role.lower() == "admin"

    # Get display name for role
    from app.utils.role_utils import get_role_display_name

    # Check if user has a custom role assigned in user_roles table
    custom_role_name = None
    custom_role_code = None
    try:
        # Query user_roles to find custom role (must use tenant_db - table is in tenant schema)
        result = await tenant_db.execute(
            text("""
                SELECT r.code, r.name
                FROM user_roles ur
                JOIN roles r ON ur.role_id = r.id
                WHERE ur.user_id = CAST(:user_id AS UUID) AND ur.is_active = true
                ORDER BY ur.assigned_at DESC
                LIMIT 1
            """),
            {"user_id": str(current_user.id)}
        )
        role_row = result.fetchone()
        if role_row:
            custom_role_code = role_row[0]
            custom_role_name = role_row[1]
            print(f"[AUTH] User has custom role: {custom_role_code} ({custom_role_name})")
    except Exception as e:
        print(f"[AUTH] Error fetching custom role: {e}")

    # Use custom role if available, otherwise use base role
    final_role = custom_role_code if custom_role_code else current_user.role
    role_display = custom_role_name if custom_role_name else get_role_display_name(current_user.role)

    # Build full permissions response with ALL granular permissions
    return UserResponse(
        id=current_user.id,
        tenant_id=current_user.tenant_id,
        email=current_user.email,
        name=current_user.name,
        role=final_role,  # Use custom role if available
        role_display=role_display,
        phone=None,  # CurrentUser doesn't have phone
        avatar_url=None,  # CurrentUser doesn't have avatar_url
        is_active=True,  # If we got here, user is active
        permissions=PermissionsResponse(
            # Legacy permissions
            can_create_jd=current_user.can_create_jd,
            can_manage_jd=current_user.can_manage_jd,
            can_upload_resumes=current_user.can_upload_resumes,
            can_view_resumes=current_user.can_view_resumes,
            can_access_internal_db=current_user.can_access_internal_db,
            can_create_assessments=current_user.can_create_assessments,
            can_view_analytics=current_user.can_view_analytics,
            can_manage_settings=current_user.can_manage_settings,
            can_manage_users=current_user.can_manage_users,
            can_manage_roles=getattr(current_user, 'can_manage_roles', False),
            can_view_billing=getattr(current_user, 'can_view_billing', False),
            can_view_invoices=getattr(current_user, 'can_view_invoices', False),
            can_view_usage=getattr(current_user, 'can_view_usage', False),
            # Granular permissions - Job Descriptions
            can_read_jd=getattr(current_user, 'can_view_jd', False),  # Frontend expects can_read_jd
            can_view_jd=getattr(current_user, 'can_view_jd', False),
            can_update_jd=getattr(current_user, 'can_update_jd', False),
            can_delete_jd=getattr(current_user, 'can_delete_jd', False),
            # Granular permissions - Resumes
            can_view_resumes_granular=getattr(current_user, 'can_view_resumes_granular', False),
            can_create_resumes=getattr(current_user, 'can_create_resumes', False),
            can_update_resumes=getattr(current_user, 'can_update_resumes', False),
            can_delete_resumes=getattr(current_user, 'can_delete_resumes', False),
            # Granular permissions - Internal Database
            can_view_internal_db=getattr(current_user, 'can_view_internal_db', False),
            can_create_internal_db=getattr(current_user, 'can_create_internal_db', False),
            can_update_internal_db=getattr(current_user, 'can_update_internal_db', False),
            can_delete_internal_db=getattr(current_user, 'can_delete_internal_db', False),
            # Granular permissions - Assessments
            can_view_assessments=getattr(current_user, 'can_view_assessments', False),
            can_update_assessments=getattr(current_user, 'can_update_assessments', False),
            can_delete_assessments=getattr(current_user, 'can_delete_assessments', False),
            # Granular permissions - Analytics
            can_view_analytics_granular=getattr(current_user, 'can_view_analytics_granular', False),
            can_export_analytics=getattr(current_user, 'can_export_analytics', False),
            # Granular permissions - Settings
            can_view_settings=getattr(current_user, 'can_view_settings', False),
            can_update_settings=getattr(current_user, 'can_update_settings', False),
            can_delete_settings=getattr(current_user, 'can_delete_settings', False),
            # Granular permissions - Users
            can_view_users=getattr(current_user, 'can_view_users', False),
            can_create_users=getattr(current_user, 'can_create_users', False),
            can_update_users=getattr(current_user, 'can_update_users', False),
            can_delete_users=getattr(current_user, 'can_delete_users', False),
            # Granular permissions - Roles
            can_view_roles=getattr(current_user, 'can_view_roles', False),
            can_create_roles=getattr(current_user, 'can_create_roles', False),
            can_update_roles=getattr(current_user, 'can_update_roles', False),
            can_delete_roles=getattr(current_user, 'can_delete_roles', False),
            # Granular permissions - Billing
            can_view_billing_granular=getattr(current_user, 'can_view_billing_granular', False),
            can_manage_billing=getattr(current_user, 'can_manage_billing', False),
            can_update_billing=getattr(current_user, 'can_update_billing', False),
            # Granular permissions - Invoices
            can_view_invoices_granular=getattr(current_user, 'can_view_invoices_granular', False),
            can_create_invoices=getattr(current_user, 'can_create_invoices', False),
            can_update_invoices=getattr(current_user, 'can_update_invoices', False),
            can_delete_invoices=getattr(current_user, 'can_delete_invoices', False),
            # Granular permissions - Usage
            can_view_usage_granular=getattr(current_user, 'can_view_usage_granular', False),
            can_manage_usage=getattr(current_user, 'can_manage_usage', False),
            # Feature flags permissions
            can_run_scoring=getattr(current_user, 'can_run_scoring', False),
            can_run_ai_interviews=getattr(current_user, 'can_run_ai_interviews', False),
            can_run_ai_match=getattr(current_user, 'can_run_ai_match', False),
            can_bulk_operations=getattr(current_user, 'can_bulk_operations', False),
            can_export=getattr(current_user, 'can_export', False),
            can_api_access=getattr(current_user, 'can_api_access', False),
        ),
        last_login=None,  # CurrentUser doesn't track this
        created_at=datetime.utcnow(),  # Placeholder
        plan_id=plan_id,
        is_trial=is_trial,
        can_upgrade_plan=can_upgrade_plan,
        can_manage_billing=can_manage_billing_flag,
        # Tenant status info for frontend display
        tenant_status=tenant_status,
        suspension_reason=suspension_reason,
        suspension_notes=suspension_notes,
        suspended_at=suspended_at,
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


# ============================================
# Password Reset Endpoints
# ============================================

@router.post("/forgot-password", response_model=ForgotPasswordResponse)
async def forgot_password(
    request: ForgotPasswordRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Request password reset - sends OTP to email if user exists.
    For security, always returns success even if email doesn't exist.
    """
    email = request.email.lower()

    # Initialize services
    reset_service = PasswordResetService(db)

    # Check rate limiting
    is_allowed, error_message = await reset_service.check_rate_limit(email)
    if not is_allowed:
        # Log rate limit
        try:
            await log_audit(
                db=db,
                tenant_id=None,
                user_id=None,
                action=AuditAction.PASSWORD_RESET_RATE_LIMITED,
                entity_type="user",
                details={"email": email, "reason": "rate_limited"},
                ip_address=req.client.host if req.client else None,
                user_agent=req.headers.get("user-agent"),
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=error_message,
        )

    # Find user by email (tenant admin or regular user)
    user_type, user_data = await reset_service.find_user_by_email(email)

    # For security, always return success even if email doesn't exist
    # This prevents email enumeration attacks
    if user_type and user_data:
        # User found - send OTP
        full_name = user_data.get('full_name', '')
        ip_address = req.client.host if req.client else None
        user_agent = req.headers.get("user-agent")

        success, message = await send_password_reset_otp(
            db=db,
            email=email,
            full_name=full_name,
            ip_address=ip_address,
            user_agent=user_agent,
        )

        if success:
            # Log OTP sent
            try:
                await log_audit(
                    db=db,
                    tenant_id=user_data.get('tenant_id'),
                    user_id=user_data.get('user_id'),
                    action=AuditAction.PASSWORD_RESET_OTP_SENT,
                    entity_type="user",
                    details={"email": email, "user_type": user_type},
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
            except Exception:
                pass

    # Always return success message (security best practice)
    return ForgotPasswordResponse(
        message="If an account exists with that email, you will receive a password reset code shortly.",
        email=email,
        expires_in_minutes=10
    )


@router.post("/verify-reset-otp", response_model=VerifyResetOTPResponse)
async def verify_reset_otp(
    request: VerifyResetOTPRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Verify OTP code for password reset.
    Returns a short-lived reset token if OTP is valid.
    """
    email = request.email.lower()
    otp_code = request.otp_code.strip()

    # Initialize services
    reset_service = PasswordResetService(db)

    # Find user to get tenant_id for audit logging
    user_type, user_data = await reset_service.find_user_by_email(email)
    tenant_id = user_data.get('tenant_id') if user_data else None
    user_id = user_data.get('user_id') if user_data else None

    # Verify OTP
    success, message = await verify_password_reset_otp(db, email, otp_code)

    if not success:
        # Log failed verification
        try:
            await log_audit(
                db=db,
                tenant_id=tenant_id,
                user_id=user_id,
                action=AuditAction.PASSWORD_RESET_FAILED,
                entity_type="user",
                details={"email": email, "reason": "invalid_otp"},
                ip_address=req.client.host if req.client else None,
                user_agent=req.headers.get("user-agent"),
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message,
        )

    # Generate short-lived reset token (15 minutes)
    reset_token = reset_service.create_reset_token(email)

    # Log successful OTP verification
    try:
        await log_audit(
            db=db,
            tenant_id=tenant_id,
            user_id=user_id,
            action=AuditAction.PASSWORD_RESET_OTP_VERIFIED,
            entity_type="user",
            details={"email": email},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass

    return VerifyResetOTPResponse(
        success=True,
        message="OTP verified successfully",
        reset_token=reset_token
    )


@router.post("/reset-password", response_model=ResetPasswordResponse)
async def reset_password(
    request: ResetPasswordRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Reset password using the reset token and new password.
    """
    # Initialize services
    reset_service = PasswordResetService(db)
    auth_service = AuthService(db)

    # Decode and validate reset token
    email = reset_service.decode_reset_token(request.reset_token)
    if not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired reset token",
        )

    # Validate password strength
    password = request.new_password
    if len(password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long",
        )

    # Check password complexity
    if not re.search(r'[A-Z]', password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one uppercase letter",
        )
    if not re.search(r'[a-z]', password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one lowercase letter",
        )
    if not re.search(r'[0-9]', password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one number",
        )
    if not re.search(r'[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]', password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one special character",
        )

    # Find user
    user_type, user_data = await reset_service.find_user_by_email(email)
    if not user_type or not user_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Hash the new password
    new_password_hash = auth_service.hash_password(password)

    # Reset the password
    success = await reset_service.reset_user_password(
        email=email,
        new_password_hash=new_password_hash,
        user_type=user_type,
        user_data=user_data
    )

    if not success:
        # Log failure
        try:
            await log_audit(
                db=db,
                tenant_id=user_data.get('tenant_id'),
                user_id=user_data.get('user_id'),
                action=AuditAction.PASSWORD_RESET_FAILED,
                entity_type="user",
                details={"email": email, "reason": "password_update_failed"},
                ip_address=req.client.host if req.client else None,
                user_agent=req.headers.get("user-agent"),
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to reset password",
        )

    # Log successful password reset
    try:
        await log_audit(
            db=db,
            tenant_id=user_data.get('tenant_id'),
            user_id=user_data.get('user_id'),
            action=AuditAction.PASSWORD_RESET_COMPLETED,
            entity_type="user",
            details={"email": email, "user_type": user_type},
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
        )
    except Exception:
        pass

    return ResetPasswordResponse(
        success=True,
        message="Password has been reset successfully. You can now login with your new password."
    )
