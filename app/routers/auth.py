"""
Authentication Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing_extensions import Annotated

from app.database import get_db, AsyncSessionLocal
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    LoginError,
    LoginErrorCode,
    TokenResponse,
    UserResponse,
    RefreshTokenRequest,
    ChangePasswordRequest,
    SetPasswordRequest,
    PermissionsResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    VerifyResetOTPRequest,
    VerifyResetOTPResponse,
    ResetPasswordRequest,
    ResetPasswordResponse,
    TwoFactorRequiredResponse,
    Verify2FALoginRequest,
    LogoutRequest,
)
from app.services.auth import AuthService
from app.services.password_reset import PasswordResetService
from app.services.email import send_password_reset_otp, verify_password_reset_otp
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_current_user, get_tenant_db, CurrentUser, get_client_ip
from app.utils.privacy import mask_email
from app.tenant_db import TenantDatabaseManager
from app.config import settings
from app.models.user import User
import re
import json
from sqlalchemy import text as sql_text_import

router = APIRouter()


# Module-level cache: schemas whose user_sessions table is confirmed ready for INSERT.
# Without this cache, every login issues 11 DDL statements (CREATE TABLE + 9 ALTER ADD
# COLUMN + 1 ALTER DROP NOT NULL) on user_sessions, each taking AccessExclusiveLock.
# Concurrent logins then serialize on those locks and each login sees multi-second
# delays. We cache per (engine URL, schema) — same pattern as audit._entity_id_migrated.
_user_sessions_ready: set = set()


async def get_location_from_ip(ip_address: str) -> str:
    """Get location from IP address using free geolocation API"""
    import httpx

    if not ip_address or ip_address in ['127.0.0.1', 'localhost', '::1']:
        return "Local Network"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # Using ip-api.com (free, no API key needed)
            response = await client.get(f"http://ip-api.com/json/{ip_address}?fields=city,regionName,country,status")
            if response.status_code == 200:
                data = response.json()
                if data.get("status") == "success":
                    city = data.get("city", "")
                    region = data.get("regionName", "")
                    country = data.get("country", "")

                    # Build location string
                    parts = [p for p in [city, region, country] if p]
                    if parts:
                        return ", ".join(parts)
    except Exception as e:
        print(f"[SESSION] IP geolocation error: {e}")

    return "Unknown Location"


async def create_user_session(
    tenant_db,
    user_id: str,
    refresh_token: str,
    ip_address: str = None,
    user_agent: str = None,
    expires_at = None
):
    """Create a new session record for a user after login"""
    from sqlalchemy import text
    from datetime import datetime, timedelta
    import uuid

    print(f"[SESSION] Creating session for user_id: {user_id}, IP: {ip_address}")

    # Parse user agent to get device info
    device_info = parse_user_agent_for_device(user_agent) if user_agent else "Unknown Device"
    print(f"[SESSION] Device info: {device_info}")

    # Skip the blocking geo-IP lookup on the login path — it calls an external HTTP API
    # (ip-api.com) with a 5-second timeout, adding up to 5s to every login on a slow
    # network. Location is non-critical for session records and can be resolved lazily
    # on session-listing UI if we ever need it.
    location = "Unknown Location"

    # Run all DDL and DML in a single transaction to preserve the search_path.
    # SQLAlchemy releases the connection back to the pool after each commit(), which
    # loses the tenant search_path set by get_tenant_session_with_schema(). By keeping
    # everything in one transaction we stay on the same connection throughout.
    session_id = uuid.uuid4()

    # Per-schema cache: schema_key identifies this engine+schema. If we've already
    # ensured user_sessions is ready for INSERT on this worker, skip all 11 DDLs.
    try:
        _engine = tenant_db.sync_session.get_bind()
        _url_key = str(_engine.url)
    except Exception:
        _url_key = "default"
    try:
        _sp = await tenant_db.execute(text("SELECT current_schema()"))
        _schema = _sp.scalar() or "public"
    except Exception:
        _schema = "unknown"
    schema_key = f"{_url_key}#{_schema}"

    try:
        if schema_key not in _user_sessions_ready:
            await tenant_db.execute(text("""
                CREATE TABLE IF NOT EXISTS user_sessions (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    user_id UUID NOT NULL,
                    refresh_token VARCHAR(512),
                    is_valid BOOLEAN DEFAULT true,
                    device_info VARCHAR(255),
                    ip_address VARCHAR(50),
                    location VARCHAR(255),
                    user_agent TEXT,
                    is_current BOOLEAN DEFAULT false,
                    last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """))

            # Ensure all expected columns exist (handles tables created before migrations added new columns).
            expected_columns = [
                ("refresh_token", "VARCHAR(512)"),
                ("is_valid", "BOOLEAN DEFAULT true"),
                ("device_info", "VARCHAR(255)"),
                ("ip_address", "VARCHAR(50)"),
                ("location", "VARCHAR(255)"),
                ("user_agent", "TEXT"),
                ("is_current", "BOOLEAN DEFAULT false"),
                ("last_active_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
                ("expires_at", "TIMESTAMP"),
            ]
            for col_name, col_def in expected_columns:
                await tenant_db.execute(text(f"ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))

            # Ensure refresh_token is nullable — older schemas created it with NOT NULL,
            # which causes IntegrityError when a session is recorded without a token
            # (e.g. set-password / account-activation flow).
            await tenant_db.execute(text(
                "ALTER TABLE user_sessions ALTER COLUMN refresh_token DROP NOT NULL"
            ))
            _user_sessions_ready.add(schema_key)

        now = tz_now()
        insert_sql = text("""
            INSERT INTO user_sessions (
                id, user_id, refresh_token, is_valid, device_info,
                ip_address, location, user_agent, is_current, last_active_at, expires_at, created_at
            ) VALUES (
                :id, :user_id, :refresh_token, true, :device_info,
                :ip_address, :location, :user_agent, true, :last_active_at, :expires_at, :created_at
            )
            RETURNING id
        """)
        await tenant_db.execute(insert_sql, {
            "id": session_id,
            "user_id": uuid.UUID(user_id) if isinstance(user_id, str) else user_id,
            "refresh_token": refresh_token[:100] if refresh_token else None,
            "device_info": device_info,
            "ip_address": ip_address,
            "location": location,
            "user_agent": user_agent[:500] if user_agent else None,
            "last_active_at": now,
            "expires_at": expires_at or (now + timedelta(days=30)),
            "created_at": now,
        })
        await tenant_db.commit()
        print(f"[SESSION] Successfully created session {session_id} for user {user_id}")
        return session_id
    except Exception as e:
        print(f"[SESSION] Error creating session: {e}")
        import traceback
        traceback.print_exc()
        try:
            await tenant_db.rollback()
        except:
            pass
        return None


async def ensure_sessions_table_exists(tenant_db):
    """Create user_sessions table if it doesn't exist in current schema"""
    from sqlalchemy import text

    # Use CREATE TABLE IF NOT EXISTS - this is schema-aware when search_path is set
    create_sql = text("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL,
            refresh_token VARCHAR(512),
            is_valid BOOLEAN DEFAULT true,
            device_info VARCHAR(255),
            ip_address VARCHAR(50),
            location VARCHAR(255),
            user_agent TEXT,
            is_current BOOLEAN DEFAULT false,
            last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    try:
        await tenant_db.execute(create_sql)
        await tenant_db.commit()
        print("[SESSION] Table user_sessions ensured to exist")
    except Exception as e:
        print(f"[SESSION] Table creation error: {e}")
        import traceback
        traceback.print_exc()
        # Try to rollback and continue
        try:
            await tenant_db.rollback()
        except:
            pass

    # Ensure location column exists (may be missing on tables created before this column was added)
    try:
        alter_sql = text(
            "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS location VARCHAR(255)"
        )
        await tenant_db.execute(alter_sql)
        await tenant_db.commit()
    except Exception:
        try:
            await tenant_db.rollback()
        except:
            pass


def parse_user_agent_for_device(user_agent: str) -> str:
    """Parse user agent string to extract device info"""
    if not user_agent:
        return "Unknown Device"

    browser = "Unknown"
    os_info = "Unknown"

    # Detect browser
    if "Chrome" in user_agent and "Edg" not in user_agent:
        browser = "Chrome"
    elif "Firefox" in user_agent:
        browser = "Firefox"
    elif "Safari" in user_agent and "Chrome" not in user_agent:
        browser = "Safari"
    elif "Edg" in user_agent:
        browser = "Edge"
    elif "MSIE" in user_agent or "Trident" in user_agent:
        browser = "Internet Explorer"

    # Detect OS
    if "Windows" in user_agent:
        os_info = "Windows"
    elif "Mac OS X" in user_agent or "Macintosh" in user_agent:
        os_info = "macOS"
    elif "Linux" in user_agent:
        os_info = "Linux"
    elif "Android" in user_agent:
        os_info = "Android"
    elif "iPhone" in user_agent:
        os_info = "iOS"
    elif "iPad" in user_agent:
        os_info = "iPadOS"

    return f"{browser} on {os_info}"


async def invalidate_user_session(tenant_db, user_id: str, refresh_token: str = None):
    """Invalidate a user's session on logout"""
    from sqlalchemy import text

    if refresh_token:
        # Invalidate specific session by token
        sql = text("""
            UPDATE user_sessions
            SET is_valid = false
            WHERE user_id = :user_id
              AND refresh_token LIKE :token_pattern
        """)
        await tenant_db.execute(sql, {
            "user_id": user_id,
            "token_pattern": f"{refresh_token[:50]}%"
        })
    else:
        # Invalidate all sessions for user
        sql = text("""
            UPDATE user_sessions
            SET is_valid = false
            WHERE user_id = :user_id AND is_valid = true
        """)
        await tenant_db.execute(sql, {"user_id": user_id})

    await tenant_db.commit()


def create_temp_2fa_token(user_id: str, tenant_id: str, email: str, login_response_json: str) -> str:
    """Create a temporary token for 2FA verification that encodes the pending login response"""
    from jose import jwt
    from datetime import datetime, timedelta
    from app.config import settings

    expire = tz_now() + timedelta(minutes=5)  # 5 minute expiry
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "email": email,
        "login_data": login_response_json,
        "exp": expire,
        "type": "2fa_temp",
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_temp_2fa_token(token: str) -> dict:
    """Decode and validate a temporary 2FA token"""
    from jose import jwt, JWTError
    from app.config import settings

    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        if payload.get("type") != "2fa_temp":
            return None
        return payload
    except JWTError:
        return None


async def check_user_2fa_status(tenant, user_id) -> tuple:
    """
    Check if user has 2FA enabled.
    Returns (two_factor_enabled, two_factor_secret)
    """
    from sqlalchemy import text

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant.database_name,
            tenant.schema_name,
            tenant.database_host,
            tenant.database_port,
            tenant.isolation_type or "DATABASE"
        ) as tenant_db:
            sql = text("""
                SELECT two_factor_enabled, two_factor_secret
                FROM user_settings
                WHERE user_id = :user_id
            """)
            result = await tenant_db.execute(sql, {"user_id": user_id})
            row = result.fetchone()

            if row and row[0]:  # two_factor_enabled is True
                return (True, row[1])
            return (False, None)
    except Exception as e:
        print(f"[2FA] Error checking 2FA status: {e}")
        return (False, None)


@router.get("/validate-subdomain/{subdomain}")
async def validate_subdomain(
    subdomain: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Public endpoint: verify that a subdomain exists in the tenants table.
    Called by Next.js middleware on every subdomain request to gate access.
    Returns 200 if the org exists, 404 if not found. No status check.
    """
    from app.models.tenant import Tenant
    from sqlalchemy import select

    if not subdomain or len(subdomain) < 1:
        raise HTTPException(status_code=400, detail="Invalid subdomain")

    result = await db.execute(
        select(Tenant.id, Tenant.name, Tenant.subdomain).where(
            Tenant.subdomain == subdomain.lower()
        )
    )
    row = result.fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Organization not found")

    return {"valid": True, "tenant_name": row.name, "subdomain": row.subdomain}


@router.post("/login")
async def login(
    request: LoginRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Login with email and password.
    Returns user info, tenant info, and JWT tokens.
    Optional subdomain parameter to specify which tenant to login to (required if user exists in multiple tenants).
    Subdomain is also auto-detected from the Host header (e.g. acme.talentflow.io → 'acme').
    """
    # Resolve subdomain: body takes priority, then fall back to Host header
    subdomain = request.subdomain
    if not subdomain:
        host = req.headers.get("host", "")
        hostname = host.split(":")[0]  # strip port
        base = settings.BASE_DOMAIN
        # Match: acme.talentflow.io but NOT talentflow.io or www.talentflow.io
        if hostname and hostname not in (base, f"www.{base}") and hostname.endswith(f".{base}"):
            subdomain = hostname[: -(len(base) + 1)]  # strip ".talentflow.io"

    auth_service = AuthService(db)
    result = await auth_service.login(request.email.lower(), request.password, subdomain=subdomain)

    # Check if result is a LoginError
    if isinstance(result, LoginError):
        # Log failed login to the tenant's audit log when tenant is known
        if result.tenant_id:
            try:
                from sqlalchemy import text
                tenant_cfg = await db.execute(
                    text("""
                        SELECT database_name, schema_name, database_host, database_port, isolation_type
                        FROM tenants WHERE id = :tenant_id
                    """),
                    {"tenant_id": result.tenant_id},
                )
                tenant_row = tenant_cfg.fetchone()
                if tenant_row and tenant_row.database_name:
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=tenant_row.database_name,
                        schema_name=tenant_row.schema_name,
                        database_host=tenant_row.database_host,
                        database_port=tenant_row.database_port,
                        isolation_type=tenant_row.isolation_type or "DATABASE",
                    ) as tenant_db:
                        await log_audit(
                            db=tenant_db,
                            tenant_id=result.tenant_id,
                            user_id=None,
                            action=AuditAction.LOGIN_FAILED,
                            entity_type="user",
                            details={
                                "reason": result.code.value,
                                "error_message": result.message,
                                "email": mask_email(request.email),
                            },
                            ip_address=get_client_ip(req),
                            user_agent=req.headers.get("user-agent"),
                            actor_role="anonymous",
                            error_origin="TENANT",
                            error_code=result.code.value,
                            auto_commit=True,
                        )
            except Exception:
                pass  # Don't fail login on audit error

        # Always show a generic error — never expose org-specific details
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    # Log successful login to tenant database
    # Use a fresh session — the shared `db` session may have been held open for
    # the duration of the auth flow (tenant DB calls, etc.) and could be killed
    # by idle_in_transaction_session_timeout before we get here.
    login_session_start = tz_now()
    try:
        from sqlalchemy import text
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as fresh_db:
            tenant_result = await fresh_db.execute(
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
                    entity_type="user_session",
                    entity_id=result.user.id,
                    details={
                        "login_method": "password",
                        "email": mask_email(request.email),
                        # TC1: Mark invite-flow logins so they're distinguishable in audit trail
                        "invite_flow": result.must_reset_password,
                        "is_first_login": result.must_reset_password,
                    },
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role=result.user.role,
                    module_type="AUTHENTICATION",
                    session_start_time=login_session_start,
                )
                print(f"[AUDIT] Successfully logged login for {request.email} to tenant DB")
        else:
            print(f"[AUDIT] Tenant not found for audit logging: {result.user.tenant_id}")
    except Exception as e:
        print(f"[AUDIT] Failed to log login: {e}")
        import traceback
        traceback.print_exc()

    # Check if user has 2FA enabled BEFORE logging successful login
    # Use a FRESH session to avoid "connection is closed" errors when the
    # audit-log exception handler above called db.rollback() and invalidated
    # the underlying asyncpg connection on the shared `db` session.
    try:
        from sqlalchemy import text as sql_text
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as fresh_db:
            tenant_result = await fresh_db.execute(
                sql_text("""
                    SELECT id, database_name, schema_name, database_host, database_port, isolation_type
                    FROM tenants WHERE id = :tenant_id
                """),
                {"tenant_id": result.user.tenant_id}
            )
            tenant_row = tenant_result.fetchone()

        if tenant_row:
            from types import SimpleNamespace
            tenant_for_2fa = SimpleNamespace(
                id=tenant_row[0],
                database_name=tenant_row[1],
                schema_name=tenant_row[2],
                database_host=tenant_row[3],
                database_port=tenant_row[4],
                isolation_type=tenant_row[5]
            )

            two_factor_enabled, two_factor_secret = await check_user_2fa_status(tenant_for_2fa, result.user.id)

            if two_factor_enabled and two_factor_secret:
                print(f"[2FA] User {result.user.email} has 2FA enabled, requiring OTP verification")

                # Store the login response as JSON to return after 2FA verification
                login_response_dict = {
                    "user": result.user.model_dump(mode='json'),
                    "tenant_name": result.tenant_name,
                    "tokens": result.tokens.model_dump(),
                    "pending_payment": result.pending_payment,
                    "pending_payment_redirect": result.pending_payment_redirect,
                }

                temp_token = create_temp_2fa_token(
                    user_id=str(result.user.id),
                    tenant_id=str(result.user.tenant_id),
                    email=result.user.email,
                    login_response_json=json.dumps(login_response_dict)
                )

                return TwoFactorRequiredResponse(
                    requires_2fa=True,
                    temp_token=temp_token,
                    message="Two-factor authentication required",
                    user_email=result.user.email
                )
    except Exception as e:
        print(f"[2FA] Error checking 2FA status: {e}")
        import traceback
        traceback.print_exc()
        # Continue with normal login if 2FA check fails

    # Create session record for the user
    # Use a fresh session — prior exception handlers may have rolled back `db`
    # and left the asyncpg connection in a closed state.
    try:
        from sqlalchemy import text as sql_text
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as fresh_db2:
            tenant_result = await fresh_db2.execute(
                sql_text("""
                    SELECT database_name, schema_name, database_host, database_port, isolation_type
                    FROM tenants WHERE id = :tenant_id
                """),
                {"tenant_id": result.user.tenant_id}
            )
            tenant_row = tenant_result.fetchone()

        if tenant_row:
            db_name, schema_name, db_host, db_port, isolation_type = tenant_row
            # Determine isolation type: use explicit value, or infer from schema_name
            # If schema_name exists and is not 'public', use SCHEMA isolation
            # Otherwise use DATABASE isolation (tables go in public schema)
            if not isolation_type:
                isolation_type = "SCHEMA" if (schema_name and schema_name != 'public') else "DATABASE"
            print(f"[SESSION] Tenant DB config: db={db_name}, schema={schema_name}, isolation={isolation_type}")
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                db_name, schema_name, db_host, db_port, isolation_type
            ) as tenant_db:
                await create_user_session(
                    tenant_db=tenant_db,
                    user_id=str(result.user.id),
                    refresh_token=result.tokens.refresh_token,
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                )
    except Exception as e:
        print(f"[SESSION] Failed to create session record: {e}")
        # Don't fail login if session creation fails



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
    result = await auth_service.login(form_data.username.lower(), form_data.password)

    # Check if result is a LoginError
    if isinstance(result, LoginError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=result.message,
        )

    # Log successful login to tenant database
    login_session_start = tz_now()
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
                    details={"login_method": "form", "email": mask_email(form_data.username)},
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role=result.user.role,
                    session_start_time=login_session_start,
                )
    except Exception as e:
        print(f"[AUDIT] Failed to log form login: {e}")

    return result


@router.post("/verify-2fa-login", response_model=LoginResponse)
async def verify_2fa_login(
    request: Verify2FALoginRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Verify 2FA OTP code during login process.
    After successful password authentication, if user has 2FA enabled,
    they receive a temporary token. This endpoint verifies the OTP and
    returns the full login response.
    """
    # Decode the temporary token
    payload = decode_temp_2fa_token(request.temp_token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired verification token. Please login again.",
        )

    user_id = payload.get("sub")
    tenant_id = payload.get("tenant_id")
    email = payload.get("email")
    login_data_json = payload.get("login_data")

    if not all([user_id, tenant_id, login_data_json]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid verification token data",
        )

    # Get tenant info to verify 2FA
    try:
        from sqlalchemy import text as sql_text
        tenant_result = await db.execute(
            sql_text("""
                SELECT id, database_name, schema_name, database_host, database_port, isolation_type
                FROM tenants WHERE id = :tenant_id
            """),
            {"tenant_id": tenant_id}
        )
        tenant_row = tenant_result.fetchone()

        if not tenant_row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant not found",
            )

        # Determine isolation type
        db_name_2fa = tenant_row[1]
        schema_name_2fa = tenant_row[2]
        db_host_2fa = tenant_row[3]
        db_port_2fa = tenant_row[4]
        isolation_type_2fa = tenant_row[5]
        if not isolation_type_2fa:
            isolation_type_2fa = "SCHEMA" if (schema_name_2fa and schema_name_2fa != 'public') else "DATABASE"

        # Get 2FA secret from user_settings
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            db_name_2fa, schema_name_2fa, db_host_2fa, db_port_2fa, isolation_type_2fa
        ) as tenant_db:
            sql = sql_text("""
                SELECT two_factor_secret
                FROM user_settings
                WHERE user_id = :user_id AND two_factor_enabled = true
            """)
            result = await tenant_db.execute(sql, {"user_id": user_id})
            row = result.fetchone()

            if not row or not row[0]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="2FA is not enabled for this user",
                )

            # Verify the OTP code
            try:
                import pyotp
                totp = pyotp.TOTP(row[0])
                if not totp.verify(request.otp_code):
                    # Log failed 2FA attempt
                    try:
                        await log_audit(
                            db=tenant_db,
                            tenant_id=tenant_id,
                            user_id=user_id,
                            action=AuditAction.LOGIN_FAILED,
                            entity_type="user",
                            details={"reason": "invalid_2fa_code"},
                            ip_address=get_client_ip(req),
                            user_agent=req.headers.get("user-agent"),
                            auto_commit=True,
                            actor_role="user",
                            error_origin="TENANT",
                            error_code="invalid_2fa_code",
                        )
                    except Exception:
                        pass

                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid verification code",
                    )
            except ImportError:
                raise HTTPException(
                    status_code=status.HTTP_501_NOT_IMPLEMENTED,
                    detail="2FA module not available",
                )

            # OTP verified - parse the stored login response
            login_data = json.loads(login_data_json)

            # Log successful 2FA verification
            login_session_start = tz_now()
            try:
                await log_audit(
                    db=tenant_db,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    action=AuditAction.LOGIN,
                    entity_type="user",
                    entity_id=user_id,
                    details={"2fa_verified": True},
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role="user",
                    session_start_time=login_session_start,
                )
            except Exception as e:
                print(f"[AUDIT] Failed to log 2FA login: {e}")

            # Create session record for 2FA login
            try:
                await create_user_session(
                    tenant_db=tenant_db,
                    user_id=user_id,
                    refresh_token=login_data["tokens"]["refresh_token"],
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                )
            except Exception as e:
                print(f"[SESSION] Failed to create session for 2FA login: {e}")

        from uuid import UUID

        # Reconstruct the LoginResponse from stored data
        return LoginResponse(
            user=UserResponse(**login_data["user"]),
            tenant_name=login_data["tenant_name"],
            tokens=TokenResponse(**login_data["tokens"]),
            pending_payment=login_data.get("pending_payment", False),
            pending_payment_redirect=login_data.get("pending_payment_redirect"),
        )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[2FA] Error verifying 2FA login: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to verify 2FA code",
        )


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
        # Token is invalid or expired — try to decode without exp verification
        # so we can still record the session termination in the audit trail.
        try:
            from jose import jwt as _jwt
            _payload = _jwt.decode(
                request.refresh_token,
                settings.JWT_SECRET_KEY,
                algorithms=[settings.JWT_ALGORITHM],
                options={"verify_exp": False},
            )
            if _payload and _payload.get("type") == "refresh":
                _user_id = _payload.get("sub")
                _tenant_id = _payload.get("tenant_id")
                _db_name = _payload.get("db_name")
                _schema = _payload.get("schema_name")
                _db_host = _payload.get("db_host") or settings.DATABASE_HOST
                _db_port = _payload.get("db_port") or settings.DATABASE_PORT
                _iso = _payload.get("isolation_type") or "DATABASE"
                if _db_name and _tenant_id:
                    _termination_time = tz_now()
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        _db_name, _schema, _db_host, _db_port, _iso
                    ) as _audit_db:
                        await log_audit(
                            db=_audit_db,
                            tenant_id=_tenant_id,
                            user_id=_user_id,
                            action=AuditAction.LOGOUT,
                            entity_type="user_session",
                            details={"reason": "token_expired", "auto_terminated": True},
                            auto_commit=True,
                            actor_role="system",
                            module_type="AUTHENTICATION",
                            session_end_time=_termination_time,
                            interruption_time=_termination_time,
                            error_origin="SYSTEM",
                            error_code="token_expired",
                        )
        except Exception:
            pass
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
    body: LogoutRequest = None,
):
    """
    Logout current user and invalidate tokens.
    Accepts optional body with logout_type and inactivity metadata for audit logging.
    """
    # Parse optional body (defaults to manual logout if no body provided)
    logout_type = "manual"
    audit_details: dict = {"logout_type": "manual", "sessions_invalidated": "all"}
    if body:
        logout_type = body.logout_type or "manual"
        audit_details["logout_type"] = logout_type
        if logout_type == "inactivity":
            if body.inactive_duration_seconds is not None:
                audit_details["inactive_duration_seconds"] = body.inactive_duration_seconds
            if body.configured_timeout_minutes is not None:
                audit_details["configured_timeout_minutes"] = body.configured_timeout_minutes

    # Determine isolation type
    isolation_type = current_user.isolation_type
    if not isolation_type:
        isolation_type = "SCHEMA" if (current_user.schema_name and current_user.schema_name != 'public') else "DATABASE"

    # Log logout to tenant database and invalidate session
    try:
        if current_user.database_name:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                current_user.database_name,
                current_user.schema_name,
                current_user.database_host,
                current_user.database_port,
                isolation_type
            ) as tenant_db:
                # Fetch session start time before invalidating
                logout_time = tz_now()
                session_start = None
                session_duration = None
                try:
                    from sqlalchemy import text as _text
                    sess_row = await tenant_db.execute(
                        _text("""
                            SELECT created_at FROM user_sessions
                            WHERE user_id = :user_id AND is_valid = true
                            ORDER BY created_at DESC LIMIT 1
                        """),
                        {"user_id": str(current_user.id)}
                    )
                    sess = sess_row.fetchone()
                    if sess and sess.created_at:
                        session_start = sess.created_at
                        session_duration = int((logout_time - session_start).total_seconds())
                except Exception as e:
                    print(f"[SESSION] Could not fetch session start time for duration: {e}")

                # Log audit with full metadata (includes inactivity details when applicable)
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.LOGOUT,
                    entity_type="user",
                    entity_id=current_user.id,
                    details=audit_details,
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role=current_user.role,
                    session_start_time=session_start,
                    session_end_time=logout_time,
                    total_session_duration=session_duration,
                )

                # Invalidate ALL sessions for the user on logout
                # (We can't match specific session since we store refresh_token but have access_token)
                try:
                    await invalidate_user_session(
                        tenant_db=tenant_db,
                        user_id=str(current_user.id),
                        refresh_token=None  # None = invalidate all sessions
                    )
                    print(f"[SESSION] Invalidated all sessions for user {current_user.id}")
                except Exception as e:
                    print(f"[SESSION] Failed to invalidate session: {e}")
    except Exception as e:
        print(f"[AUDIT] Failed to log logout: {e}")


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

    # Get plan_id and tenant status info from tenant record
    plan_id = None
    is_trial = None
    tenant_name = None
    tenant_status = None
    suspension_reason = None
    suspension_notes = None
    suspended_at = None
    tenant_subdomain = None
    tenant_admin_email = None

    try:
        # Use a fresh session to avoid sharing connection state with get_current_user's session
        async with AsyncSessionLocal() as fresh_db:
            result = await fresh_db.execute(
                text("""
                    SELECT plan_id, status, suspension_reason, suspension_notes, suspended_at, subdomain, name, admin_email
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
            tenant_subdomain = row[5]
            tenant_name = row[6]
            tenant_admin_email = row[7]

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
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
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

    # Fetch must_reset_password for this user from the tenant DB
    user_must_reset_password = False
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            mrp_result = await tenant_db.execute(
                text("SELECT COALESCE(must_reset_password, false) FROM users WHERE id = CAST(:uid AS uuid)"),
                {"uid": str(current_user.id)},
            )
            mrp_row = mrp_result.fetchone()
            if mrp_row:
                user_must_reset_password = bool(mrp_row[0])
    except Exception as e:
        print(f"[AUTH] Error fetching must_reset_password: {e}")

    # Fetch user's RBAC permission codes from user_permissions table
    user_permission_codes: list[str] = []
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            perm_result = await tenant_db.execute(
                text("""
                    SELECT p.code FROM permissions p
                    JOIN user_permissions up ON p.id = up.permission_id
                    WHERE up.user_id = CAST(:uid AS uuid)
                """),
                {"uid": str(current_user.id)},
            )
            user_permission_codes = [row[0] for row in perm_result.fetchall()]
    except Exception as e:
        print(f"[AUTH] Error fetching user permission codes: {e}")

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
            can_archive_jd=getattr(current_user, 'can_archive_jd', False),
            can_disable_jd=getattr(current_user, 'can_disable_jd', False),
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
            can_view_scoring=getattr(current_user, 'can_view_scoring', False),
            can_run_scoring=getattr(current_user, 'can_run_scoring', False),
            can_view_hr_question_bank=getattr(current_user, 'can_view_hr_question_bank', False),
            can_create_hr_question_bank=getattr(current_user, 'can_create_hr_question_bank', False),
            can_update_hr_question_bank=getattr(current_user, 'can_update_hr_question_bank', False),
            can_delete_hr_question_bank=getattr(current_user, 'can_delete_hr_question_bank', False),
            can_view_ai_interviews=getattr(current_user, 'can_view_ai_interviews', False),
            can_create_ai_interviews=getattr(current_user, 'can_create_ai_interviews', False),
            can_update_ai_interviews=getattr(current_user, 'can_update_ai_interviews', False),
            can_share_ai_interviews=getattr(current_user, 'can_share_ai_interviews', False),
            can_invite_ai_interviews=getattr(current_user, 'can_invite_ai_interviews', False),
            can_publish_ai_interviews=getattr(current_user, 'can_publish_ai_interviews', False),
            can_archive_ai_interviews=getattr(current_user, 'can_archive_ai_interviews', False),
            can_delete_ai_interviews=getattr(current_user, 'can_delete_ai_interviews', False),
            can_run_ai_interviews=getattr(current_user, 'can_run_ai_interviews', False),
            can_view_ai_match=getattr(current_user, 'can_view_ai_match', False),
            can_run_ai_match=getattr(current_user, 'can_run_ai_match', False),
            can_bulk_operations=getattr(current_user, 'can_bulk_operations', False),
            can_export=getattr(current_user, 'can_export', False),
            can_api_access=getattr(current_user, 'can_api_access', False),
            # Granular View Permissions — Billing & Settings sidebar visibility
            can_view_current_plan=getattr(current_user, 'can_view_current_plan', False),
            can_view_payment_methods=getattr(current_user, 'can_view_payment_methods', False),
            can_view_billing_history=getattr(current_user, 'can_view_billing_history', False),
            can_view_refund_history=getattr(current_user, 'can_view_refund_history', False),
            can_view_dispute_history=getattr(current_user, 'can_view_dispute_history', False),
            can_view_general_settings=getattr(current_user, 'can_view_general_settings', False),
            can_view_permissions_roles=getattr(current_user, 'can_view_permissions_roles', False),
            can_view_api_management=getattr(current_user, 'can_view_api_management', False),
            can_view_branding=getattr(current_user, 'can_view_branding', False),
            can_view_security_settings=getattr(current_user, 'can_view_security_settings', False),
            # Granular Action Permissions — Billing
            # tenant_admin bypasses all — use computed value for upgrade/billing
            can_upgrade_plan=can_upgrade_plan,
            can_export_usage=getattr(current_user, 'can_export_usage', False),
            can_add_payment_method=getattr(current_user, 'can_add_payment_method', False),
            can_edit_payment_method=getattr(current_user, 'can_edit_payment_method', False),
            can_delete_payment_method=getattr(current_user, 'can_delete_payment_method', False),
            # Granular Action Permissions — Settings
            can_manage_permissions_roles=getattr(current_user, 'can_manage_permissions_roles', False),
            can_manage_api_management=getattr(current_user, 'can_manage_api_management', False),
            can_manage_branding=getattr(current_user, 'can_manage_branding', False),
            can_manage_security_settings=getattr(current_user, 'can_manage_security_settings', False),
            # Teams
            can_view_teams=getattr(current_user, 'can_view_teams', False),
            can_create_teams=getattr(current_user, 'can_create_teams', False),
            can_update_teams=getattr(current_user, 'can_update_teams', False),
            can_delete_teams=getattr(current_user, 'can_delete_teams', False),
            can_view_team_usage=getattr(current_user, 'can_view_team_usage', False),
        ),
        last_login=None,  # CurrentUser doesn't track this
        created_at=tz_now(),  # Placeholder
        plan_id=plan_id,
        is_trial=is_trial,
        can_upgrade_plan=can_upgrade_plan,
        can_manage_billing=can_manage_billing_flag,
        # Tenant status info for frontend display
        tenant_name=tenant_name,
        tenant_status=tenant_status,
        suspension_reason=suspension_reason,
        suspension_notes=suspension_notes,
        suspended_at=suspended_at,
        tenant_subdomain=tenant_subdomain,
        tenant_admin_email=tenant_admin_email,
        must_reset_password=user_must_reset_password,
        permission_codes=user_permission_codes if user_permission_codes else None,
    )


# ❌ REMOVED: /permission-version endpoint (was being called too frequently, causing performance issues)
# The frontend now uses event-driven permission updates instead of polling
# @router.get("/permission-version")
# async def get_permission_version(...):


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
            details={"changed_by": "self", "requires_relogin": False},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role=current_user.role,
        )
    except Exception:
        pass

    return {"message": "Password changed successfully"}


@router.post("/set-password")
async def set_password(
    request: SetPasswordRequest,
    req: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Set a new password for invited users (must_reset_password flow).
    Requires a valid Bearer token (user is already authenticated with temp password).
    Clears the must_reset_password flag after successfully updating the password.
    """
    # AL05: Capture session start for audit timing
    session_start = tz_now()

    if request.new_password != request.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords do not match",
        )

    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Not a tenant user",
        )

    from app.tenant_db import TenantDatabaseManager
    from sqlalchemy import text
    from app.services.auth import AuthService

    auth_service = AuthService(db)
    new_hash = auth_service.hash_password(request.new_password)

    try:
        async with TenantDatabaseManager.get_tenant_session(
            current_user.database_name,
            current_user.database_host,
            current_user.database_port,
        ) as tenant_db:
            if current_user.schema_name:
                await tenant_db.execute(
                    text(f'SET search_path TO "{current_user.schema_name}", public')
                )

            # Ensure column exists
            await tenant_db.execute(text(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS must_reset_password BOOLEAN DEFAULT FALSE"
            ))

            # Detect password column
            pwd_col_result = await tenant_db.execute(text("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'users'
                AND column_name IN ('password', 'password_hash', 'hashed_password')
                LIMIT 1
            """))
            pwd_col_row = pwd_col_result.fetchone()
            pwd_col = pwd_col_row[0] if pwd_col_row else "password"

            # Update password and clear flag
            await tenant_db.execute(
                text(f"UPDATE users SET {pwd_col} = :hash, must_reset_password = false WHERE id = :uid"),
                {"hash": new_hash, "uid": current_user.id},
            )
            # Also update the other password column if it exists
            try:
                await tenant_db.execute(
                    text("UPDATE users SET password_hash = :hash WHERE id = :uid"),
                    {"hash": new_hash, "uid": current_user.id},
                )
            except Exception:
                pass
            try:
                await tenant_db.execute(
                    text("UPDATE users SET password = :hash WHERE id = :uid"),
                    {"hash": new_hash, "uid": current_user.id},
                )
            except Exception:
                pass

            await tenant_db.commit()

            # TC2/TC3/TC4: Log audit entries and create session on successful activation
            try:
                session_end = tz_now()
                _duration = int((session_end - session_start).total_seconds())
                # PII compliance (TC6): no email or personal data stored in audit details.
                # Identity is captured via user_id / actor_role / tenant_id columns.
                _details = {
                    "activation_status": "ACTIVATED",
                    "role": str(current_user.role),
                    "user_display_id": getattr(current_user, "user_display_id", None),
                    "password_setup_method": "invite_flow",
                }

                # TC2: ACTIVATE_LOGIN — password was set successfully
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.ACTIVATE_LOGIN,
                    entity_type="user_session",
                    entity_id=current_user.id,
                    details=_details,
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    units_consumed=0,       # TC: units_deducted = 0 (no unit cost for activation)
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="AUTHENTICATION",
                    session_start_time=session_start,
                    interruption_time=None,  # TC12: NULL on success
                    session_end_time=session_end,
                    total_session_duration=_duration,
                    error_origin="NONE",     # TC: error_origin = NONE on success
                    error_code=None,
                    refund_flag="NO",        # TC: refund_flag = NO on success
                )

                # TC3: USER_ACTIVATE — account fully activated (must_reset_password cleared)
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.USER_ACTIVATE,
                    entity_type="user",
                    entity_id=current_user.id,
                    details=_details,
                    ip_address=get_client_ip(req),
                    user_agent=req.headers.get("user-agent"),
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="AUTHENTICATION",
                )

                # TC4: Create a fresh login session record now that the account is activated
                try:
                    await create_user_session(
                        tenant_db=tenant_db,
                        user_id=str(current_user.id),
                        refresh_token=None,  # no new token issued at activation; existing token carries over
                        ip_address=get_client_ip(req),
                        user_agent=req.headers.get("user-agent"),
                    )
                except Exception as _sess_e:
                    print(f"[AUDIT] Failed to create session on activation: {_sess_e}")

            except Exception as _audit_e:
                print(f"[AUDIT] Failed to log activate_login audit: {_audit_e}")

    except HTTPException:
        raise
    except Exception as e:
        print(f"[SET-PASSWORD] Error: {e}")

        # TC5: Log ACTIVATE_LOGIN failure audit — write to tenant DB (not landlord DB)
        try:
            session_end = tz_now()
            err_name = type(e).__name__.lower()
            if any(kw in err_name for kw in ("database", "sql", "asyncpg", "operational")):
                error_code = "SYSTEM_DATABASE_FAILURE"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            from sqlalchemy import text as _text
            from app.database import AsyncSessionLocal
            async with AsyncSessionLocal() as _fresh_db:
                _tcfg = await _fresh_db.execute(
                    _text("""
                        SELECT database_name, schema_name, database_host, database_port, isolation_type
                        FROM tenants WHERE id = :tid
                    """),
                    {"tid": str(current_user.tenant_id)},
                )
                _trow = _tcfg.fetchone()

            if _trow and _trow[0]:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    _trow[0], _trow[1], _trow[2], _trow[3], _trow[4] or "DATABASE"
                ) as _fail_tenant_db:
                    await log_audit(
                        db=_fail_tenant_db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.ACTIVATE_LOGIN,
                        entity_type="user_session",
                        entity_id=current_user.id,
                        # PII compliance (TC6): no email stored in details
                        details={
                            "activation_status": "FAILED",
                            "error_classification": error_code,
                        },
                        ip_address=get_client_ip(req),
                        user_agent=req.headers.get("user-agent"),
                        units_consumed=0,         # TC: units_deducted = 0
                        auto_commit=True,
                        actor_role=current_user.role,
                        module_type="AUTHENTICATION",
                        session_start_time=session_start,
                        interruption_time=session_end,  # TC12: set to failure timestamp
                        session_end_time=session_end,
                        total_session_duration=int((session_end - session_start).total_seconds()),
                        error_origin="SYSTEM",           # TC: error_origin = SYSTEM on failure
                        error_code=error_code,           # TC: SYSTEM_UNEXPECTED_EXCEPTION or SYSTEM_DATABASE_FAILURE
                        refund_flag="YES",               # TC: refund_flag = YES on system error
                    )
        except Exception:
            pass  # Don't fail the error response if audit logging fails

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update password. Please try again.",
        )

    return {"message": "Password updated successfully"}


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
                details={"reason": "rate_limited"},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role="anonymous",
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
        ip_address = get_client_ip(req)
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
                    details={"user_type": user_type},
                    ip_address=ip_address,
                    user_agent=user_agent,
                    actor_role="anonymous",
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
                details={"reason": "invalid_otp"},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role="anonymous",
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
            details={"verification_method": "otp", "email": mask_email(email)},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role="anonymous",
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
                details={"reason": "password_update_failed"},
                ip_address=get_client_ip(req),
                user_agent=req.headers.get("user-agent"),
                actor_role="anonymous",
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
            details={"user_type": user_type},
            ip_address=get_client_ip(req),
            user_agent=req.headers.get("user-agent"),
            actor_role="anonymous",
        )
    except Exception:
        pass

    return ResetPasswordResponse(
        success=True,
        message="Password has been reset successfully. You can now login with your new password."
    )
