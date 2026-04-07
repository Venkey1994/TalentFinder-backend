"""
User Settings Router
Handles user-specific settings and preferences
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy import text
from datetime import datetime
from typing import Optional
from pydantic import BaseModel
from uuid import UUID
import hashlib

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager
from app.services.auth import AuthService
from app.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


# ========================================================================
# Pydantic Models
# ========================================================================

class UserProfileResponse(BaseModel):
    """User profile response"""
    id: UUID
    email: str
    full_name: str
    phone: Optional[str] = None
    job_title: Optional[str] = None
    department: Optional[str] = None
    avatar_url: Optional[str] = None
    role: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class UserProfileUpdate(BaseModel):
    """User profile update request"""
    full_name: Optional[str] = None
    phone: Optional[str] = None
    job_title: Optional[str] = None
    department: Optional[str] = None
    avatar_url: Optional[str] = None


class UserSettingsResponse(BaseModel):
    """User settings response"""
    id: Optional[UUID] = None
    user_id: UUID
    # Notification Settings
    email_new_applicant: bool = True
    email_assessment_complete: bool = True
    email_interview_scheduled: bool = True
    email_candidate_message: bool = False
    email_job_expiring: bool = True
    push_new_applicant: bool = True
    push_assessment_complete: bool = False
    push_interview_reminder: bool = True
    push_candidate_viewed: bool = False
    weekly_digest: bool = True
    monthly_report: bool = True
    # Job Preferences
    auto_save_jd: bool = True
    default_job_type: str = 'Full-time'
    default_location: str = 'Remote'
    require_assessment: bool = False
    auto_publish: bool = False
    default_expiry_days: int = 30
    # Workflow Preferences
    auto_screen_resumes: bool = True
    ai_assistance: bool = True
    bulk_action_confirmation: bool = True
    show_advanced_filters: bool = True
    default_sort_order: str = 'latest'
    # Privacy Settings
    profile_visibility: str = 'team'
    show_email: bool = False
    show_phone: bool = False
    show_activity_status: bool = True
    # Appearance Settings
    theme: str = 'light'
    language: str = 'en'
    date_format: str = 'MM/DD/YYYY'
    time_format: str = '12h'
    default_view: str = 'dashboard'
    # Security Settings
    two_factor_enabled: bool = False
    session_timeout_minutes: int = 30
    # Timestamps
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class UserSettingsUpdate(BaseModel):
    """User settings update request"""
    # Notification Settings
    email_new_applicant: Optional[bool] = None
    email_assessment_complete: Optional[bool] = None
    email_interview_scheduled: Optional[bool] = None
    email_candidate_message: Optional[bool] = None
    email_job_expiring: Optional[bool] = None
    push_new_applicant: Optional[bool] = None
    push_assessment_complete: Optional[bool] = None
    push_interview_reminder: Optional[bool] = None
    push_candidate_viewed: Optional[bool] = None
    weekly_digest: Optional[bool] = None
    monthly_report: Optional[bool] = None
    # Job Preferences
    auto_save_jd: Optional[bool] = None
    default_job_type: Optional[str] = None
    default_location: Optional[str] = None
    require_assessment: Optional[bool] = None
    auto_publish: Optional[bool] = None
    default_expiry_days: Optional[int] = None
    # Workflow Preferences
    auto_screen_resumes: Optional[bool] = None
    ai_assistance: Optional[bool] = None
    bulk_action_confirmation: Optional[bool] = None
    show_advanced_filters: Optional[bool] = None
    default_sort_order: Optional[str] = None
    # Privacy Settings
    profile_visibility: Optional[str] = None
    show_email: Optional[bool] = None
    show_phone: Optional[bool] = None
    show_activity_status: Optional[bool] = None
    # Appearance Settings
    theme: Optional[str] = None
    language: Optional[str] = None
    date_format: Optional[str] = None
    time_format: Optional[str] = None
    default_view: Optional[str] = None
    # Security Settings
    session_timeout_minutes: Optional[int] = None


class ChangePasswordRequest(BaseModel):
    """Change password request"""
    current_password: str
    new_password: str


class Enable2FARequest(BaseModel):
    """Enable 2FA request"""
    verification_code: str


class Enable2FAResponse(BaseModel):
    """Enable 2FA response"""
    success: bool
    secret: Optional[str] = None
    qr_code_url: Optional[str] = None
    message: str


class Disable2FARequest(BaseModel):
    """Disable 2FA request - requires OTP confirmation"""
    verification_code: str


# ========================================================================
# Helper Functions
# ========================================================================

async def ensure_user_settings_table(tenant_db):
    """Create user_settings table if it doesn't exist"""
    create_sql = text("""
        CREATE TABLE IF NOT EXISTS user_settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL UNIQUE,
            email_new_applicant BOOLEAN DEFAULT true,
            email_assessment_complete BOOLEAN DEFAULT true,
            email_interview_scheduled BOOLEAN DEFAULT true,
            email_candidate_message BOOLEAN DEFAULT false,
            email_job_expiring BOOLEAN DEFAULT true,
            push_new_applicant BOOLEAN DEFAULT true,
            push_assessment_complete BOOLEAN DEFAULT false,
            push_interview_reminder BOOLEAN DEFAULT true,
            push_candidate_viewed BOOLEAN DEFAULT false,
            weekly_digest BOOLEAN DEFAULT true,
            monthly_report BOOLEAN DEFAULT true,
            auto_save_jd BOOLEAN DEFAULT true,
            default_job_type VARCHAR(50) DEFAULT 'Full-time',
            default_location VARCHAR(50) DEFAULT 'Remote',
            require_assessment BOOLEAN DEFAULT false,
            auto_publish BOOLEAN DEFAULT false,
            default_expiry_days INTEGER DEFAULT 30,
            auto_screen_resumes BOOLEAN DEFAULT true,
            ai_assistance BOOLEAN DEFAULT true,
            bulk_action_confirmation BOOLEAN DEFAULT true,
            show_advanced_filters BOOLEAN DEFAULT true,
            default_sort_order VARCHAR(50) DEFAULT 'latest',
            profile_visibility VARCHAR(20) DEFAULT 'team',
            show_email BOOLEAN DEFAULT false,
            show_phone BOOLEAN DEFAULT false,
            show_activity_status BOOLEAN DEFAULT true,
            theme VARCHAR(20) DEFAULT 'light',
            language VARCHAR(10) DEFAULT 'en',
            date_format VARCHAR(20) DEFAULT 'MM/DD/YYYY',
            time_format VARCHAR(10) DEFAULT '12h',
            default_view VARCHAR(50) DEFAULT 'dashboard',
            two_factor_enabled BOOLEAN DEFAULT false,
            two_factor_secret VARCHAR(255),
            session_timeout_minutes INTEGER DEFAULT 30,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await tenant_db.execute(create_sql)
    await tenant_db.commit()


# ========================================================================
# Profile Endpoints
# ========================================================================

@router.get("/profile", response_model=UserProfileResponse)
async def get_user_profile(
    current_user: CurrentUser = Depends(get_current_user),
):
    """Get current user's profile"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            sql = text("""
                SELECT id, email, full_name, phone, job_title, department,
                       avatar_url, role, created_at, updated_at
                FROM users
                WHERE id = :user_id
                LIMIT 1
            """)
            result = await tenant_db.execute(sql, {"user_id": current_user.id})
            row = result.fetchone()

            if row:
                return UserProfileResponse(
                    id=row[0],
                    email=row[1],
                    full_name=row[2],
                    phone=row[3],
                    job_title=row[4],
                    department=row[5],
                    avatar_url=row[6],
                    role=row[7],
                    created_at=row[8],
                    updated_at=row[9],
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User profile not found"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error getting user profile: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get user profile: {str(e)}"
        )


@router.put("/profile", response_model=UserProfileResponse)
async def update_user_profile(
    profile_data: UserProfileUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Update current user's profile"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Build dynamic update query
            update_fields = []
            params = {"user_id": current_user.id}

            if profile_data.full_name is not None:
                update_fields.append("full_name = :full_name")
                params["full_name"] = profile_data.full_name
            if profile_data.phone is not None:
                update_fields.append("phone = :phone")
                params["phone"] = profile_data.phone
            if profile_data.job_title is not None:
                update_fields.append("job_title = :job_title")
                params["job_title"] = profile_data.job_title
            if profile_data.department is not None:
                update_fields.append("department = :department")
                params["department"] = profile_data.department
            if profile_data.avatar_url is not None:
                update_fields.append("avatar_url = :avatar_url")
                params["avatar_url"] = profile_data.avatar_url

            if not update_fields:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No fields to update"
                )

            update_fields.append("updated_at = CURRENT_TIMESTAMP")

            sql = text(f"""
                UPDATE users
                SET {', '.join(update_fields)}
                WHERE id = :user_id
                RETURNING id, email, full_name, phone, job_title, department,
                          avatar_url, role, created_at, updated_at
            """)

            result = await tenant_db.execute(sql, params)
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return UserProfileResponse(
                    id=row[0],
                    email=row[1],
                    full_name=row[2],
                    phone=row[3],
                    job_title=row[4],
                    department=row[5],
                    avatar_url=row[6],
                    role=row[7],
                    created_at=row[8],
                    updated_at=row[9],
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating user profile: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update user profile: {str(e)}"
        )


# ========================================================================
# Settings Endpoints
# ========================================================================

@router.get("", response_model=UserSettingsResponse)
async def get_user_settings(
    current_user: CurrentUser = Depends(get_current_user),
):
    """Get current user's settings"""
    if not current_user.database_name:
        # Return default settings
        return UserSettingsResponse(user_id=current_user.id)

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_user_settings_table(tenant_db)

            sql = text("""
                SELECT id, user_id, email_new_applicant, email_assessment_complete,
                       email_interview_scheduled, email_candidate_message, email_job_expiring,
                       push_new_applicant, push_assessment_complete, push_interview_reminder,
                       push_candidate_viewed, weekly_digest, monthly_report,
                       auto_save_jd, default_job_type, default_location, require_assessment,
                       auto_publish, default_expiry_days, auto_screen_resumes, ai_assistance,
                       bulk_action_confirmation, show_advanced_filters, default_sort_order,
                       profile_visibility, show_email, show_phone, show_activity_status,
                       theme, language, date_format, time_format, default_view,
                       two_factor_enabled, session_timeout_minutes, created_at, updated_at
                FROM user_settings
                WHERE user_id = :user_id
                LIMIT 1
            """)
            result = await tenant_db.execute(sql, {"user_id": current_user.id})
            row = result.fetchone()

            if row:
                return UserSettingsResponse(
                    id=row[0],
                    user_id=row[1],
                    email_new_applicant=row[2],
                    email_assessment_complete=row[3],
                    email_interview_scheduled=row[4],
                    email_candidate_message=row[5],
                    email_job_expiring=row[6],
                    push_new_applicant=row[7],
                    push_assessment_complete=row[8],
                    push_interview_reminder=row[9],
                    push_candidate_viewed=row[10],
                    weekly_digest=row[11],
                    monthly_report=row[12],
                    auto_save_jd=row[13],
                    default_job_type=row[14],
                    default_location=row[15],
                    require_assessment=row[16],
                    auto_publish=row[17],
                    default_expiry_days=row[18],
                    auto_screen_resumes=row[19],
                    ai_assistance=row[20],
                    bulk_action_confirmation=row[21],
                    show_advanced_filters=row[22],
                    default_sort_order=row[23],
                    profile_visibility=row[24],
                    show_email=row[25],
                    show_phone=row[26],
                    show_activity_status=row[27],
                    theme=row[28],
                    language=row[29],
                    date_format=row[30],
                    time_format=row[31],
                    default_view=row[32],
                    two_factor_enabled=row[33],
                    session_timeout_minutes=row[34],
                    created_at=row[35],
                    updated_at=row[36],
                )
            else:
                # Create default settings
                insert_sql = text("""
                    INSERT INTO user_settings (id, user_id)
                    VALUES (gen_random_uuid(), :user_id)
                    RETURNING id, user_id, created_at, updated_at
                """)
                result = await tenant_db.execute(insert_sql, {"user_id": current_user.id})
                row = result.fetchone()
                await tenant_db.commit()

                return UserSettingsResponse(
                    id=row[0] if row else None,
                    user_id=current_user.id,
                    created_at=row[2] if row else None,
                    updated_at=row[3] if row else None,
                )

    except Exception as e:
        print(f"[DEBUG] Error getting user settings: {e}")
        # Return default settings on error
        return UserSettingsResponse(user_id=current_user.id)


@router.put("", response_model=UserSettingsResponse)
async def update_user_settings(
    settings_data: UserSettingsUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Update current user's settings"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_user_settings_table(tenant_db)

            # Build dynamic update/insert query
            update_fields = []
            insert_columns = ["user_id"]
            insert_values = [":user_id"]
            params = {"user_id": current_user.id}

            field_mapping = {
                'email_new_applicant': settings_data.email_new_applicant,
                'email_assessment_complete': settings_data.email_assessment_complete,
                'email_interview_scheduled': settings_data.email_interview_scheduled,
                'email_candidate_message': settings_data.email_candidate_message,
                'email_job_expiring': settings_data.email_job_expiring,
                'push_new_applicant': settings_data.push_new_applicant,
                'push_assessment_complete': settings_data.push_assessment_complete,
                'push_interview_reminder': settings_data.push_interview_reminder,
                'push_candidate_viewed': settings_data.push_candidate_viewed,
                'weekly_digest': settings_data.weekly_digest,
                'monthly_report': settings_data.monthly_report,
                'auto_save_jd': settings_data.auto_save_jd,
                'default_job_type': settings_data.default_job_type,
                'default_location': settings_data.default_location,
                'require_assessment': settings_data.require_assessment,
                'auto_publish': settings_data.auto_publish,
                'default_expiry_days': settings_data.default_expiry_days,
                'auto_screen_resumes': settings_data.auto_screen_resumes,
                'ai_assistance': settings_data.ai_assistance,
                'bulk_action_confirmation': settings_data.bulk_action_confirmation,
                'show_advanced_filters': settings_data.show_advanced_filters,
                'default_sort_order': settings_data.default_sort_order,
                'profile_visibility': settings_data.profile_visibility,
                'show_email': settings_data.show_email,
                'show_phone': settings_data.show_phone,
                'show_activity_status': settings_data.show_activity_status,
                'theme': settings_data.theme,
                'language': settings_data.language,
                'date_format': settings_data.date_format,
                'time_format': settings_data.time_format,
                'default_view': settings_data.default_view,
                'session_timeout_minutes': settings_data.session_timeout_minutes,
            }

            for field, value in field_mapping.items():
                if value is not None:
                    update_fields.append(f"{field} = :{field}")
                    insert_columns.append(field)
                    insert_values.append(f":{field}")
                    params[field] = value

            update_fields.append("updated_at = CURRENT_TIMESTAMP")

            # Use upsert
            sql = text(f"""
                INSERT INTO user_settings (id, {', '.join(insert_columns)})
                VALUES (gen_random_uuid(), {', '.join(insert_values)})
                ON CONFLICT (user_id) DO UPDATE SET
                    {', '.join(update_fields)}
                RETURNING id, user_id, email_new_applicant, email_assessment_complete,
                       email_interview_scheduled, email_candidate_message, email_job_expiring,
                       push_new_applicant, push_assessment_complete, push_interview_reminder,
                       push_candidate_viewed, weekly_digest, monthly_report,
                       auto_save_jd, default_job_type, default_location, require_assessment,
                       auto_publish, default_expiry_days, auto_screen_resumes, ai_assistance,
                       bulk_action_confirmation, show_advanced_filters, default_sort_order,
                       profile_visibility, show_email, show_phone, show_activity_status,
                       theme, language, date_format, time_format, default_view,
                       two_factor_enabled, session_timeout_minutes, created_at, updated_at
            """)

            result = await tenant_db.execute(sql, params)
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return UserSettingsResponse(
                    id=row[0],
                    user_id=row[1],
                    email_new_applicant=row[2],
                    email_assessment_complete=row[3],
                    email_interview_scheduled=row[4],
                    email_candidate_message=row[5],
                    email_job_expiring=row[6],
                    push_new_applicant=row[7],
                    push_assessment_complete=row[8],
                    push_interview_reminder=row[9],
                    push_candidate_viewed=row[10],
                    weekly_digest=row[11],
                    monthly_report=row[12],
                    auto_save_jd=row[13],
                    default_job_type=row[14],
                    default_location=row[15],
                    require_assessment=row[16],
                    auto_publish=row[17],
                    default_expiry_days=row[18],
                    auto_screen_resumes=row[19],
                    ai_assistance=row[20],
                    bulk_action_confirmation=row[21],
                    show_advanced_filters=row[22],
                    default_sort_order=row[23],
                    profile_visibility=row[24],
                    show_email=row[25],
                    show_phone=row[26],
                    show_activity_status=row[27],
                    theme=row[28],
                    language=row[29],
                    date_format=row[30],
                    time_format=row[31],
                    default_view=row[32],
                    two_factor_enabled=row[33],
                    session_timeout_minutes=row[34],
                    created_at=row[35],
                    updated_at=row[36],
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update settings"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating user settings: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update user settings: {str(e)}"
        )


# ========================================================================
# Password Change Endpoint
# ========================================================================

async def _invalidate_all_user_sessions(tenant_db, user_id: str) -> None:
    """Invalidate all sessions for a user after password change"""
    try:
        sql = text("""
            UPDATE user_sessions
            SET is_valid = false
            WHERE user_id = :user_id AND is_valid = true
        """)
        await tenant_db.execute(sql, {"user_id": user_id})
        await tenant_db.commit()
        print(f"[DEBUG] Invalidated all sessions for user {user_id}")
    except Exception as e:
        print(f"[DEBUG] Error invalidating sessions (non-critical): {e}")


async def _detect_password_column(tenant_db, schema_name: str = None) -> str:
    """Detect which password column exists in the users table"""
    table_schema = schema_name if schema_name else 'public'
    try:
        result = await tenant_db.execute(text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = :schema
            AND table_name = 'users'
            AND column_name IN ('password_hash', 'hashed_password', 'password')
        """), {"schema": table_schema})
        cols = [row[0] for row in result.fetchall()]
        print(f"[DEBUG] Password change - Found password columns: {cols}")

        # Prefer password_hash, then hashed_password, then password
        if 'password_hash' in cols:
            return 'password_hash'
        elif 'hashed_password' in cols:
            return 'hashed_password'
        elif 'password' in cols:
            return 'password'
    except Exception as e:
        print(f"[DEBUG] Password change - Error detecting password column: {e}")

    return 'password'  # Default fallback


@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Change current user's password"""
    auth_service = AuthService(db)

    # Check if user is a tenant admin (password stored in tenants table)
    if current_user.is_tenant_admin:
        print(f"[DEBUG] Password change - User is tenant admin, checking tenants table")
        try:
            # Get current password from tenants table
            sql = text("SELECT password FROM tenants WHERE id = :tenant_id")
            result = await db.execute(sql, {"tenant_id": current_user.tenant_id})
            row = result.fetchone()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Tenant not found"
                )

            if not row[0]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No password set for this account"
                )

            # Verify current password
            if not auth_service.verify_password(request.current_password, row[0]):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Current password is incorrect"
                )

            # Hash new password
            new_password_hash = auth_service.hash_password(request.new_password)

            # Update password in tenants table (landlord DB)
            update_sql = text("""
                UPDATE tenants
                SET password = :password, updated_at = CURRENT_TIMESTAMP
                WHERE id = :tenant_id
            """)
            await db.execute(update_sql, {
                "password": new_password_hash,
                "tenant_id": current_user.tenant_id
            })
            await db.commit()

            # Also update the users table in tenant DB so subdomain login works
            if current_user.database_name:
                try:
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=current_user.database_name,
                        schema_name=current_user.schema_name,
                        database_host=current_user.database_host,
                        database_port=current_user.database_port,
                        isolation_type=current_user.isolation_type or "SCHEMA"
                    ) as tenant_db:
                        pwd_column = await _detect_password_column(tenant_db, current_user.schema_name)
                        await tenant_db.execute(
                            text(f"UPDATE users SET {pwd_column} = :password, updated_at = CURRENT_TIMESTAMP WHERE id = :user_id"),
                            {"password": new_password_hash, "user_id": current_user.id}
                        )
                        await tenant_db.commit()
                except Exception as e:
                    print(f"[DEBUG] Error updating tenant admin password in users table (non-critical): {e}")

            # Invalidate all sessions for tenant admin (sessions are in tenant DB)
            if current_user.database_name:
                try:
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=current_user.database_name,
                        schema_name=current_user.schema_name,
                        database_host=current_user.database_host,
                        database_port=current_user.database_port,
                        isolation_type=current_user.isolation_type or "SCHEMA"
                    ) as tenant_db:
                        await _invalidate_all_user_sessions(tenant_db, str(current_user.id))
                except Exception as e:
                    print(f"[DEBUG] Error invalidating tenant admin sessions (non-critical): {e}")

            return {"message": "Password changed successfully"}

        except HTTPException:
            raise
        except Exception as e:
            print(f"[DEBUG] Error changing tenant admin password: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to change password: {str(e)}"
            )

    # Regular user - password stored in tenant's users table
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Detect the correct password column name
            pwd_column = await _detect_password_column(tenant_db, current_user.schema_name)
            print(f"[DEBUG] Password change - Using password column: {pwd_column}")

            # Get current password hash
            sql = text(f"SELECT {pwd_column} FROM users WHERE id = :user_id")
            result = await tenant_db.execute(sql, {"user_id": current_user.id})
            row = result.fetchone()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="User not found"
                )

            if not row[0]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No password set for this account"
                )

            # Verify current password
            if not auth_service.verify_password(request.current_password, row[0]):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Current password is incorrect"
                )

            # Hash new password
            new_password_hash = auth_service.hash_password(request.new_password)

            # Update password using the same column name
            update_sql = text(f"""
                UPDATE users
                SET {pwd_column} = :password, updated_at = CURRENT_TIMESTAMP
                WHERE id = :user_id
            """)
            await tenant_db.execute(update_sql, {
                "password": new_password_hash,
                "user_id": current_user.id
            })
            await tenant_db.commit()

            # Invalidate all user sessions after password change
            await _invalidate_all_user_sessions(tenant_db, str(current_user.id))

            return {"message": "Password changed successfully"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error changing password: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to change password: {str(e)}"
        )


# ========================================================================
# 2FA Endpoints
# ========================================================================

@router.post("/enable-2fa")
async def enable_2fa(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Enable two-factor authentication for current user.
    Returns a secret key and QR code URL for authenticator app setup.
    """
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        import pyotp
        import secrets

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_user_settings_table(tenant_db)

            # Generate secret
            secret = pyotp.random_base32()

            # Store secret (but don't enable 2FA yet - that happens after verification)
            sql = text("""
                INSERT INTO user_settings (user_id, two_factor_secret)
                VALUES (:user_id, :secret)
                ON CONFLICT (user_id) DO UPDATE SET
                    two_factor_secret = :secret,
                    updated_at = CURRENT_TIMESTAMP
            """)
            await tenant_db.execute(sql, {
                "user_id": current_user.id,
                "secret": secret
            })
            await tenant_db.commit()

            # Generate provisioning URI for QR code
            totp = pyotp.TOTP(secret)
            provisioning_uri = totp.provisioning_uri(
                name=current_user.email,
                issuer_name="TalentFlow"
            )

            return {
                "success": True,
                "secret": secret,
                "qr_code_url": provisioning_uri,
                "message": "Scan the QR code with your authenticator app, then verify with a code"
            }

    except ImportError:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="2FA module not installed. Please install pyotp."
        )
    except Exception as e:
        print(f"[DEBUG] Error enabling 2FA: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to enable 2FA: {str(e)}"
        )


@router.post("/verify-2fa")
async def verify_2fa(
    request: Enable2FARequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Verify 2FA code and enable 2FA for the user"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        import pyotp

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Get stored secret
            sql = text("""
                SELECT two_factor_secret FROM user_settings
                WHERE user_id = :user_id
            """)
            result = await tenant_db.execute(sql, {"user_id": current_user.id})
            row = result.fetchone()

            if not row or not row[0]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="2FA setup not initiated. Please call enable-2fa first."
                )

            # Verify code
            totp = pyotp.TOTP(row[0])
            if not totp.verify(request.verification_code):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid verification code"
                )

            # Enable 2FA
            update_sql = text("""
                UPDATE user_settings
                SET two_factor_enabled = true, updated_at = CURRENT_TIMESTAMP
                WHERE user_id = :user_id
            """)
            await tenant_db.execute(update_sql, {"user_id": current_user.id})
            await tenant_db.commit()

            return {
                "success": True,
                "message": "Two-factor authentication enabled successfully"
            }

    except ImportError:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="2FA module not installed"
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error verifying 2FA: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to verify 2FA: {str(e)}"
        )


@router.post("/disable-2fa")
async def disable_2fa(
    request: Disable2FARequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Disable two-factor authentication for current user - requires OTP verification"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        import pyotp

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Get stored secret to verify OTP
            sql = text("""
                SELECT two_factor_secret, two_factor_enabled FROM user_settings
                WHERE user_id = :user_id
            """)
            result = await tenant_db.execute(sql, {"user_id": current_user.id})
            row = result.fetchone()

            if not row or not row[0]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="2FA is not enabled for this account"
                )

            if not row[1]:  # two_factor_enabled is False
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="2FA is not currently enabled"
                )

            # Verify OTP code before disabling
            totp = pyotp.TOTP(row[0])
            if not totp.verify(request.verification_code):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid verification code"
                )

            # OTP verified - now disable 2FA
            update_sql = text("""
                UPDATE user_settings
                SET two_factor_enabled = false,
                    two_factor_secret = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE user_id = :user_id
            """)
            await tenant_db.execute(update_sql, {"user_id": current_user.id})
            await tenant_db.commit()

            return {
                "success": True,
                "message": "Two-factor authentication disabled"
            }

    except ImportError:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="2FA module not installed"
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error disabling 2FA: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to disable 2FA: {str(e)}"
        )
