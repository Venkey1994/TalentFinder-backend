"""
Authentication Service
"""
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional
from uuid import UUID
from jose import jwt, JWTError
import bcrypt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, text, func
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.user import User, UserSession
from app.models.tenant import Tenant, TenantStatus
from app.models.tenant_user import TenantUser
from app.schemas.auth import LoginResponse, TokenResponse, UserResponse, PermissionsResponse, LoginError, LoginErrorCode, LoginResult
from app.tenant_db import TenantDatabaseManager


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        """Verify password using bcrypt directly"""
        print(f"[DEBUG] Login - plain_password: {plain_password}")
        print(f"[DEBUG] Login - hashed_password: {hashed_password}")

        try:
            return bcrypt.checkpw(
                plain_password.encode('utf-8'),
                hashed_password.encode('utf-8')
            )
        except Exception:
            return False

    def hash_password(self, password: str) -> str:
        """Hash password using bcrypt directly"""
        salt = bcrypt.gensalt()
        return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

    def create_access_token(
        self,
        user_id: UUID,
        tenant_id: UUID,
        database_name: str = None,
        database_host: str = None,
        database_port: int = None,
        schema_name: str = None,
        isolation_type: str = None,
        permission_version: int = None,
    ) -> str:
        expire = tz_now() + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
        payload = {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "exp": expire,
            "type": "access",
            "db_name": database_name,
            "db_host": database_host,
            "db_port": database_port,
            "schema_name": schema_name,
            "isolation_type": isolation_type,
            "permission_version": permission_version,  # ✅ NEW: Track permission version for cache invalidation
        }
        return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    def create_refresh_token(
        self,
        user_id: UUID,
        tenant_id: UUID,
        database_name: str = None,
        database_host: str = None,
        database_port: int = None,
        schema_name: str = None,
        isolation_type: str = None,
        permission_version: int = None,
    ) -> str:
        expire = tz_now() + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
        payload = {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "exp": expire,
            "type": "refresh",
            "db_name": database_name,
            "db_host": database_host,
            "db_port": database_port,
            "schema_name": schema_name,
            "isolation_type": isolation_type,
            "permission_version": permission_version,  # ✅ NEW: Track permission version for cache invalidation
        }
        return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    def decode_token(self, token: str) -> Optional[dict]:
        try:
            payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
            return payload
        except JWTError:
            return None

    async def get_user_by_email(self, email: str) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(func.lower(User.email) == email.lower(), User.is_active == True)
        )
        return result.scalar_one_or_none()

    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.id == user_id, User.is_active == True)
        )
        return result.scalar_one_or_none()

    async def get_user_permission_version(self, tenant_db: AsyncSession, user_id: UUID) -> int:
        """
        Get the current permission version for a user.
        Used for frontend cache invalidation - version increments when permissions change.

        Args:
            tenant_db: Tenant database session
            user_id: User ID to get version for

        Returns:
            Maximum version across all active user_roles for this user (default 1 if no roles)
        """
        try:
            # Check if version column exists first
            column_check = await tenant_db.execute(
                text("""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_name = 'user_roles' AND column_name = 'version'
                """)
            )
            has_version_column = column_check.fetchone() is not None

            if not has_version_column:
                # Version column doesn't exist yet - return default
                return 1

            # Get max version from all active roles for this user
            result = await tenant_db.execute(
                text("""
                    SELECT COALESCE(MAX(version), 1) as max_version
                    FROM user_roles
                    WHERE user_id = :user_id AND is_active = true
                """),
                {"user_id": user_id}
            )
            row = result.fetchone()
            version = row[0] if row else 1
            return version
        except Exception as e:
            print(f"[AUTH] Error getting permission version: {e}")
            return 1  # Default to 1 if error

    async def get_tenant_by_admin_email(self, email: str) -> Optional[Tenant]:
        """Get tenant by admin_email for tenant login (case-insensitive).
        If multiple tenants have the same admin_email, returns the most recently created one.
        """
        result = await self.db.execute(
            select(Tenant)
            .where(func.lower(Tenant.admin_email) == email.lower())
            .order_by(Tenant.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_tenant_by_subdomain(self, subdomain: str) -> Optional[Tenant]:
        """Get tenant by subdomain"""
        result = await self.db.execute(
            select(Tenant).where(Tenant.subdomain == subdomain.lower())
        )
        return result.scalar_one_or_none()

    def _check_pending_payment(self, tenant: Tenant) -> bool:
        """Check if tenant has pending payment (paid plan selected but status is not ACTIVE)"""
        if not tenant:
            return False
        # Get status as string for comparison
        tenant_status = str(tenant.status) if tenant.status else ""
        # Handle both enum value (e.g., "PENDING_ACTIVATION") and enum repr (e.g., "TenantStatus.PENDING_ACTIVATION")
        tenant_status_upper = tenant_status.upper()

        # Check if status indicates pending/provisioning state (not yet active)
        pending_statuses = ["PENDING", "PENDING_ACTIVATION", "PROVISIONING"]
        is_pending = any(s in tenant_status_upper for s in pending_statuses)

        if is_pending:
            plan_id = getattr(tenant, 'plan_id', None)
            if plan_id and plan_id > 1:
                print(f"[LOGIN] Tenant {tenant.id} has pending payment - plan_id={plan_id}, status={tenant_status}")
                return True
        return False

    def _get_pending_payment_redirect(self, tenant: Tenant) -> Optional[str]:
        """Get the pending payment redirect URL for a tenant"""
        if not tenant:
            return None
        plan_id = getattr(tenant, 'plan_id', None)
        return f"/complete-payment?tenant_id={tenant.id}&plan_id={plan_id}"

    async def _find_tenant_by_user_email(self, email: str) -> Optional[Tenant]:
        """
        Search all tenants to find one that has a user with the given email.
        Used for non-admin user login.
        Returns the first matching tenant found.
        """
        # Get all active tenants with databases
        # Use raw SQL to handle PostgreSQL enum type properly
        result = await self.db.execute(
            text("""
                SELECT * FROM tenants
                WHERE database_name IS NOT NULL
                AND status::text IN ('ACTIVE', 'PROVISIONING')
            """)
        )
        rows = result.fetchall()

        # Convert rows to Tenant objects
        tenants = []
        for row in rows:
            tenant = Tenant()
            tenant.id = row[0]
            tenant.name = row[1]
            tenant.subdomain = row[2]
            tenant.status = row[3]
            tenant.isolation_type = row[4]
            tenant.database_name = row[5]
            tenant.schema_name = row[6]
            tenant.database_host = row[7]
            tenant.database_port = row[8]
            tenants.append(tenant)

        for tenant in tenants:
            try:
                async with TenantDatabaseManager.get_tenant_session(
                    tenant.database_name,
                    tenant.database_host,
                    tenant.database_port,
                ) as tenant_db:
                    # Set search_path if schema_name is configured
                    if tenant.schema_name:
                        await tenant_db.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))

                    # Check if user exists in this tenant's users table (case-insensitive)
                    sql = text("SELECT 1 FROM users WHERE LOWER(email) = LOWER(:email) AND is_active = true LIMIT 1")
                    check_result = await tenant_db.execute(sql, {"email": email})
                    if check_result.fetchone():
                        print(f"[DEBUG] Found user {email} in tenant: {tenant.name}")
                        return tenant
            except Exception as e:
                print(f"[DEBUG] Error checking tenant {tenant.name}: {e}")
                continue

        return None

    async def _find_all_tenants_by_user_email(self, email: str) -> list[Tenant]:
        """
        Search all tenants to find ALL tenants that have a user with the given email.
        Used to detect multi-tenant users and return all tenant options.
        """
        # Get all active tenants with databases
        result = await self.db.execute(
            text("""
                SELECT * FROM tenants
                WHERE database_name IS NOT NULL
                AND status::text IN ('ACTIVE', 'PROVISIONING')
            """)
        )
        rows = result.fetchall()

        # Convert rows to Tenant objects
        all_tenants = []
        for row in rows:
            tenant = Tenant()
            tenant.id = row[0]
            tenant.name = row[1]
            tenant.subdomain = row[2]
            tenant.status = row[3]
            tenant.isolation_type = row[4]
            tenant.database_name = row[5]
            tenant.schema_name = row[6]
            tenant.database_host = row[7]
            tenant.database_port = row[8]
            all_tenants.append(tenant)

        matching_tenants = []
        for tenant in all_tenants:
            try:
                async with TenantDatabaseManager.get_tenant_session(
                    tenant.database_name,
                    tenant.database_host,
                    tenant.database_port,
                ) as tenant_db:
                    # Set search_path if schema_name is configured
                    if tenant.schema_name:
                        await tenant_db.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))

                    # Check if user exists in this tenant's users table (case-insensitive)
                    sql = text("SELECT 1 FROM users WHERE LOWER(email) = LOWER(:email) AND is_active = true LIMIT 1")
                    check_result = await tenant_db.execute(sql, {"email": email})
                    if check_result.fetchone():
                        print(f"[DEBUG] Found user {email} in tenant: {tenant.name}")
                        matching_tenants.append(tenant)
            except Exception as e:
                print(f"[DEBUG] Error checking tenant {tenant.name}: {e}")
                continue

        return matching_tenants

    async def _detect_password_column(self, tenant_db: AsyncSession, schema_name: str = None) -> str:
        """
        Detect which password column(s) exist in the users table.
        Returns a SQL expression (may be a COALESCE if multiple columns exist)
        so that whichever column has an actual hash value is used.
        """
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
            print(f"[DEBUG] Login - Found password columns: {cols}")

            # Build a COALESCE expression so the first non-NULL hash wins,
            # regardless of which column was populated during user creation.
            candidates = []
            for preferred in ('password_hash', 'hashed_password', 'password'):
                if preferred in cols:
                    candidates.append(preferred)

            if len(candidates) > 1:
                expr = f"COALESCE({', '.join(candidates)})"
                print(f"[DEBUG] Login - Using COALESCE expression: {expr}")
                return expr
            elif len(candidates) == 1:
                return candidates[0]
        except Exception as e:
            print(f"[DEBUG] Login - Error detecting password column: {e}")

        return 'password'  # Default fallback

    async def login(self, email: str, password: str, subdomain: Optional[str] = None) -> LoginResult:
        """
        Login with email + password.
        1. Find tenant by admin_email - check tenant password first
        2. If subdomain provided, find tenant by subdomain
        3. If not found, search all tenants for user with this email
        4. Authenticate against tenant DB users table

        Args:
            email: User email
            password: User password
            subdomain: Optional tenant subdomain (required if user exists in multiple tenants)

        Returns LoginResponse on success, LoginError on failure with specific error code.
        """
        import json

        print(f"[DEBUG] Login - Looking up tenant for email: {email}, subdomain: {subdomain}")

        # Step 1: If subdomain provided, find tenant by subdomain first
        if subdomain:
            tenant = await self.get_tenant_by_subdomain(subdomain)
            if not tenant:
                print(f"[DEBUG] Login - Tenant not found for subdomain: {subdomain}")
                return LoginError(
                    code=LoginErrorCode.TENANT_NOT_FOUND,
                    message=f"No tenant found with subdomain '{subdomain}'"
                )
            print(f"[DEBUG] Login - Found tenant by subdomain: {tenant.name}")
        else:
            # Step 2: Find tenant by admin_email (for tenant admins)
            tenant = await self.get_tenant_by_admin_email(email)

        is_tenant_admin_login = False

        # If found as tenant admin AND has password set, authenticate as tenant admin
        if tenant and tenant.password and not subdomain:
            print(f"[DEBUG] Login - Found tenant admin with password: {email}")
            print(f"[DEBUG] Login - Authenticating against tenants.password")

            # Verify password against tenant.password
            if not self.verify_password(password, tenant.password):
                print(f"[DEBUG] Login - Tenant admin password mismatch")
                return LoginError(
                    code=LoginErrorCode.INVALID_PASSWORD,
                    message="Invalid email or password",
                    tenant_id=str(tenant.id),
                )

            print(f"[DEBUG] Login - Tenant admin authenticated successfully")
            is_tenant_admin_login = True

        if not tenant:
            print(f"[DEBUG] Login - No tenant admin found for email: {email}, searching all tenants...")
            # Step 3: Search all tenants for a user with this email
            # First check if user exists in multiple tenants
            all_matching_tenants = await self._find_all_tenants_by_user_email(email)

            if len(all_matching_tenants) > 1:
                # User exists in multiple tenants - return list and ask them to choose
                print(f"[DEBUG] Login - User {email} exists in {len(all_matching_tenants)} tenants")
                from app.schemas.auth import TenantOption
                tenant_options = [
                    TenantOption(
                        tenant_id=str(t.id),
                        tenant_name=t.name,
                        subdomain=t.subdomain
                    )
                    for t in all_matching_tenants
                ]
                return LoginError(
                    code=LoginErrorCode.MULTIPLE_TENANTS,
                    message=f"Your email exists in {len(all_matching_tenants)} organizations. Please select one or login with subdomain.",
                    tenants=tenant_options
                )
            elif len(all_matching_tenants) == 1:
                # User exists in only one tenant - use it
                tenant = all_matching_tenants[0]
            else:
                # User doesn't exist in any tenant
                tenant = None

        if not tenant:
            print(f"[DEBUG] Login - No tenant found for email: {email}")
            return LoginError(
                code=LoginErrorCode.USER_NOT_FOUND,
                message="Invalid email or password"
            )

        if not tenant.database_name:
            print(f"[DEBUG] Login - Tenant has no database configured")
            return LoginError(
                code=LoginErrorCode.TENANT_NOT_CONFIGURED,
                message="Your account is being set up. Please try again in a few moments.",
                tenant_id=str(tenant.id),
            )

        print(f"[DEBUG] Login - Found tenant: {tenant.name}")
        print(f"[DEBUG] Login - database_name: {tenant.database_name}, schema_name: {tenant.schema_name}")

        # Step 2: Connect to tenant DB and query users table for authentication
        try:
            async with TenantDatabaseManager.get_tenant_session(
                tenant.database_name,
                tenant.database_host,
                tenant.database_port,
            ) as tenant_db:
                # Set search_path if schema_name is configured (for schema-based isolation)
                if tenant.schema_name:
                    try:
                        await tenant_db.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
                        print(f"[DEBUG] Login - Set search_path to schema: {tenant.schema_name}")
                    except Exception as e:
                        print(f"[DEBUG] Login - Error setting search_path: {e}")

                # Query user (with or without password depending on tenant admin status)
                user_row = None
                try:
                    # For tenant admins, we just need user info (already authenticated)
                    # For regular users, we need password to verify
                    if is_tenant_admin_login:
                        # Tenant admin - just get user info + boolean permission columns
                        # Note: no is_active filter — we check it explicitly below to give the right error
                        sql = text(f"""
                            SELECT id, email, full_name, avatar_url, phone,
                                   role, is_active, last_login, created_at,
                                   can_create_jd, can_view_jd, can_update_jd, can_delete_jd,
                                   can_create_resumes, can_view_resumes, can_update_resumes, can_delete_resumes,
                                   can_create_users, can_view_users, can_update_users, can_delete_users,
                                   can_create_assessments, can_view_assessments, can_update_assessments, can_delete_assessments,
                                   can_create_roles, can_view_roles, can_update_roles, can_delete_roles,
                                   can_view_settings, can_update_settings,
                                   can_view_analytics_granular,
                                   can_view_billing_granular, can_update_billing,
                                   can_create_invoices, can_view_invoices_granular, can_update_invoices,
                                   can_view_usage_granular, can_manage_usage,
                                   can_view_internal_db,
                                   can_view_scoring, can_run_scoring, can_run_ai_interviews,
                                   can_view_ai_match, can_run_ai_match, can_bulk_operations,
                                   can_export, can_api_access,
                                   can_archive_jd, can_disable_jd,
                                   COALESCE(must_reset_password, false) as must_reset_password
                            FROM users
                            WHERE LOWER(email) = LOWER(:email)
                            LIMIT 1
                        """)
                        result = await tenant_db.execute(sql, {"email": email})
                        user_row = result.fetchone()
                        if user_row:
                            print(f"[DEBUG] Login - Found tenant admin user record in {tenant.database_name}.{tenant.schema_name or 'public'}")
                    else:
                        # Regular user - need to verify password + get boolean permission columns
                        # Note: no is_active filter — we check it explicitly below to give the right error
                        pwd_column = await self._detect_password_column(tenant_db, tenant.schema_name)
                        print(f"[DEBUG] Login - Using password column: {pwd_column}")

                        sql = text(f"""
                            SELECT id, email, {pwd_column} as password_hash, full_name, avatar_url, phone,
                                   role, is_active, last_login, created_at,
                                   can_create_jd, can_view_jd, can_update_jd, can_delete_jd,
                                   can_create_resumes, can_view_resumes, can_update_resumes, can_delete_resumes,
                                   can_create_users, can_view_users, can_update_users, can_delete_users,
                                   can_create_assessments, can_view_assessments, can_update_assessments, can_delete_assessments,
                                   can_create_roles, can_view_roles, can_update_roles, can_delete_roles,
                                   can_view_settings, can_update_settings,
                                   can_view_analytics_granular,
                                   can_view_billing_granular, can_update_billing,
                                   can_create_invoices, can_view_invoices_granular, can_update_invoices,
                                   can_view_usage_granular, can_manage_usage,
                                   can_view_internal_db,
                                   can_view_scoring, can_run_scoring, can_run_ai_interviews,
                                   can_view_ai_match, can_run_ai_match, can_bulk_operations,
                                   can_export, can_api_access,
                                   can_archive_jd, can_disable_jd,
                                   COALESCE(must_reset_password, false) as must_reset_password
                            FROM users
                            WHERE LOWER(email) = LOWER(:email)
                            LIMIT 1
                        """)
                        result = await tenant_db.execute(sql, {"email": email})
                        user_row = result.fetchone()
                        if user_row:
                            print(f"[DEBUG] Login - Found user in {tenant.database_name}.{tenant.schema_name or 'public'}")
                except Exception as e:
                    print(f"[DEBUG] Login - Query error: {e}")
                    await tenant_db.rollback()

                if not user_row:
                    print(f"[DEBUG] Login - User not found in users table")
                    return LoginError(
                        code=LoginErrorCode.USER_NOT_FOUND,
                        message="Invalid email or password",
                        tenant_id=str(tenant.id),
                    )

                # Verify password (skip if already authenticated as tenant admin)
                if not is_tenant_admin_login:
                    stored_password = user_row[2]
                    if not stored_password:
                        print(f"[DEBUG] Login - No password stored for user")
                        return LoginError(
                            code=LoginErrorCode.INVALID_PASSWORD,
                            message="Invalid email or password",
                            tenant_id=str(tenant.id),
                        )

                    if not self.verify_password(password, stored_password):
                        print(f"[DEBUG] Login - Password mismatch")
                        return LoginError(
                            code=LoginErrorCode.INVALID_PASSWORD,
                            message="Invalid email or password",
                            tenant_id=str(tenant.id),
                        )

                    print(f"[DEBUG] Login - User authenticated successfully")

                # Parse user data based on login type (indices differ due to password column)
                if is_tenant_admin_login:
                    # Tenant admin: id, email, full_name, avatar_url, phone, role, is_active, last_login, created_at, + 31 permission columns
                    user_id = user_row[0]
                    user_email = user_row[1]
                    user_full_name = user_row[2]
                    user_avatar_url = user_row[3]
                    user_phone = user_row[4]
                    user_role = user_row[5]
                    user_is_active = user_row[6]
                    user_last_login = user_row[7]
                    user_created_at = user_row[8]
                    # Permission boolean columns (31 total)
                    can_create_jd = user_row[9]
                    can_view_jd = user_row[10]
                    can_update_jd = user_row[11]
                    can_delete_jd = user_row[12]
                    can_create_resumes = user_row[13]
                    can_view_resumes = user_row[14]
                    can_update_resumes = user_row[15]
                    can_delete_resumes = user_row[16]
                    can_create_users = user_row[17]
                    can_view_users = user_row[18]
                    can_update_users = user_row[19]
                    can_delete_users = user_row[20]
                    can_create_assessments = user_row[21]
                    can_view_assessments = user_row[22]
                    can_update_assessments = user_row[23]
                    can_delete_assessments = user_row[24]
                    can_create_roles = user_row[25]
                    can_view_roles = user_row[26]
                    can_update_roles = user_row[27]
                    can_delete_roles = user_row[28]
                    can_view_settings = user_row[29]
                    can_update_settings = user_row[30]
                    can_view_analytics_granular = user_row[31]
                    can_view_billing_granular = user_row[32]
                    can_update_billing = user_row[33]
                    can_create_invoices = user_row[34]
                    can_view_invoices_granular = user_row[35]
                    can_update_invoices = user_row[36]
                    can_view_usage_granular = user_row[37]
                    can_manage_usage = user_row[38]
                    can_view_internal_db = user_row[39]
                    # Feature permission columns (8 total)
                    can_view_scoring = user_row[40]
                    can_run_scoring = user_row[41]
                    can_run_ai_interviews = user_row[42]
                    can_view_ai_match = user_row[43]
                    can_run_ai_match = user_row[44]
                    can_bulk_operations = user_row[45]
                    can_export = user_row[46]
                    can_api_access = user_row[47]
                    # JD action permissions
                    can_archive_jd = user_row[48]
                    can_disable_jd = user_row[49]
                    user_must_reset_password = bool(user_row[50])
                else:
                    # Regular user: id, email, password_hash, full_name, avatar_url, phone, role, is_active, last_login, created_at, + 31 permission columns
                    user_id = user_row[0]
                    user_email = user_row[1]
                    # user_row[2] is password_hash
                    user_full_name = user_row[3]
                    user_avatar_url = user_row[4]
                    user_phone = user_row[5]
                    user_role = user_row[6]
                    user_is_active = user_row[7]
                    user_last_login = user_row[8]
                    user_created_at = user_row[9]
                    # Permission boolean columns (31 total)
                    can_create_jd = user_row[10]
                    can_view_jd = user_row[11]
                    can_update_jd = user_row[12]
                    can_delete_jd = user_row[13]
                    can_create_resumes = user_row[14]
                    can_view_resumes = user_row[15]
                    can_update_resumes = user_row[16]
                    can_delete_resumes = user_row[17]
                    can_create_users = user_row[18]
                    can_view_users = user_row[19]
                    can_update_users = user_row[20]
                    can_delete_users = user_row[21]
                    can_create_assessments = user_row[22]
                    can_view_assessments = user_row[23]
                    can_update_assessments = user_row[24]
                    can_delete_assessments = user_row[25]
                    can_create_roles = user_row[26]
                    can_view_roles = user_row[27]
                    can_update_roles = user_row[28]
                    can_delete_roles = user_row[29]
                    can_view_settings = user_row[30]
                    can_update_settings = user_row[31]
                    can_view_analytics_granular = user_row[32]
                    can_view_billing_granular = user_row[33]
                    can_update_billing = user_row[34]
                    can_create_invoices = user_row[35]
                    can_view_invoices_granular = user_row[36]
                    can_update_invoices = user_row[37]
                    can_view_usage_granular = user_row[38]
                    can_manage_usage = user_row[39]
                    can_view_internal_db = user_row[40]
                    # Feature permission columns (8 total)
                    can_view_scoring = user_row[41]
                    can_run_scoring = user_row[42]
                    can_run_ai_interviews = user_row[43]
                    can_view_ai_match = user_row[44]
                    can_run_ai_match = user_row[45]
                    can_bulk_operations = user_row[46]
                    can_export = user_row[47]
                    can_api_access = user_row[48]
                    # JD action permissions
                    can_archive_jd = user_row[49]
                    can_disable_jd = user_row[50]
                    user_must_reset_password = bool(user_row[51])

                # ✅ NEW: Get permission version for cache invalidation
                permission_version = await self.get_user_permission_version(tenant_db, user_id)

                # Create tokens with schema info for proper isolation
                access_token = self.create_access_token(
                    user_id,
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                    schema_name=tenant.schema_name,
                    isolation_type=tenant.isolation_type,
                    permission_version=permission_version,
                )
                refresh_token = self.create_refresh_token(
                    user_id,
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                    schema_name=tenant.schema_name,
                    isolation_type=tenant.isolation_type,
                    permission_version=permission_version,
                )

                # Update last login
                try:
                    await tenant_db.execute(
                        text("UPDATE users SET last_login = :now WHERE id = :id"),
                        {"now": tz_now(), "id": user_id}
                    )
                    await tenant_db.commit()
                except Exception:
                    pass

                # Map role
                role_str = (user_role or 'recruiter').lower()
                # Valid roles: tenant_admin (full access), admin, recruiter, viewer, billing_manager (RBAC-controlled)
                if role_str not in ["tenant_admin", "admin", "recruiter", "viewer", "billing_manager"]:
                    role_str = "recruiter"

                print(f"[LOGIN] Reading permissions from boolean columns (NOT from permissions JSONB)")
                print(f"[LOGIN] can_view_jd={can_view_jd}, can_create_jd={can_create_jd}")

                # Get display name for role (e.g., "Owner" for tenant_admin)
                from app.utils.role_utils import get_role_display_name
                role_display = get_role_display_name(role_str)

                return LoginResponse(
                    user=UserResponse(
                        id=user_id,
                        tenant_id=tenant.id,
                        email=user_email,
                        name=user_full_name or user_email,
                        role=role_str,
                        role_display=role_display,
                        phone=user_phone,
                        avatar_url=user_avatar_url,
                        is_active=user_is_active,
                        permissions=PermissionsResponse(
                            # JD permissions - from boolean columns
                            can_create_jd=can_create_jd or False,
                            can_view_jd=can_view_jd or False,
                            can_update_jd=can_update_jd or False,
                            can_delete_jd=can_delete_jd or False,
                            can_archive_jd=can_archive_jd or False,
                            can_disable_jd=can_disable_jd or False,
                            # Legacy field for backward compatibility
                            can_manage_jd=(can_update_jd or can_delete_jd) or False,

                            # Resumes permissions - from boolean columns
                            can_create_resumes=can_create_resumes or False,
                            can_view_resumes=can_view_resumes or False,
                            can_view_resumes_granular=can_view_resumes or False,
                            can_update_resumes=can_update_resumes or False,
                            can_delete_resumes=can_delete_resumes or False,
                            # Legacy field for backward compatibility
                            can_upload_resumes=can_create_resumes or False,

                            # Users permissions - from boolean columns
                            can_create_users=can_create_users or False,
                            can_view_users=can_view_users or False,
                            can_update_users=can_update_users or False,
                            can_delete_users=can_delete_users or False,
                            # Legacy field for backward compatibility
                            can_manage_users=(can_create_users or can_update_users or can_delete_users) or False,

                            # Assessments permissions - from boolean columns
                            can_create_assessments=can_create_assessments or False,
                            can_view_assessments=can_view_assessments or False,
                            can_update_assessments=can_update_assessments or False,
                            can_delete_assessments=can_delete_assessments or False,

                            # Roles permissions - from boolean columns
                            can_create_roles=can_create_roles or False,
                            can_view_roles=can_view_roles or False,
                            can_update_roles=can_update_roles or False,
                            can_delete_roles=can_delete_roles or False,
                            # Legacy field for backward compatibility
                            can_manage_roles=(can_create_roles or can_update_roles or can_delete_roles) or False,

                            # Settings permissions - from boolean columns
                            can_view_settings=can_view_settings or False,
                            can_update_settings=can_update_settings or False,
                            # Legacy field for backward compatibility
                            can_manage_settings=(can_update_settings) or False,

                            # Analytics permissions - from boolean columns
                            can_view_analytics_granular=can_view_analytics_granular or False,
                            # Legacy field for backward compatibility
                            can_view_analytics=can_view_analytics_granular or False,

                            # Billing permissions - from boolean columns
                            can_view_billing_granular=can_view_billing_granular or False,
                            can_update_billing=can_update_billing or False,
                            # Legacy field for backward compatibility
                            can_view_billing=can_view_billing_granular or False,
                            can_manage_billing=can_update_billing or False,

                            # Invoices permissions - from boolean columns
                            can_create_invoices=can_create_invoices or False,
                            can_view_invoices_granular=can_view_invoices_granular or False,
                            can_update_invoices=can_update_invoices or False,
                            # Legacy field for backward compatibility
                            can_view_invoices=can_view_invoices_granular or False,

                            # Usage permissions - from boolean columns
                            can_view_usage_granular=can_view_usage_granular or False,
                            can_manage_usage=can_manage_usage or False,
                            # Legacy field for backward compatibility
                            can_view_usage=can_view_usage_granular or False,

                            # Internal DB permissions - from boolean columns
                            can_view_internal_db=can_view_internal_db or False,
                            # Legacy field for backward compatibility
                            can_access_internal_db=can_view_internal_db or False,

                            # Feature permissions - from boolean columns
                            can_view_scoring=can_view_scoring or False,
                            can_run_scoring=can_run_scoring or False,
                            can_run_ai_interviews=can_run_ai_interviews or False,
                            can_view_ai_match=can_view_ai_match or False,
                            can_run_ai_match=can_run_ai_match or False,
                            can_bulk_operations=can_bulk_operations or False,
                            can_export=can_export or False,
                            can_api_access=can_api_access or False,
                        ),
                        last_login=user_last_login,
                        created_at=user_created_at,
                        tenant_subdomain=tenant.subdomain,
                    ),
                    tenant_name=tenant.display_name or tenant.name,
                    tokens=TokenResponse(
                        access_token=access_token,
                        refresh_token=refresh_token,
                        token_type="bearer",
                        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                    ),
                    # Check for pending payment - tenant has paid plan but status is PENDING
                    pending_payment=self._check_pending_payment(tenant),
                    pending_payment_redirect=self._get_pending_payment_redirect(tenant) if self._check_pending_payment(tenant) else None,
                    must_reset_password=user_must_reset_password,
                )
        except Exception as e:
            print(f"[DEBUG] Login - Error: {e}")
            return LoginError(
                code=LoginErrorCode.DATABASE_ERROR,
                message="Unable to process login. Please try again later."
            )

    async def refresh_tokens(self, refresh_token: str) -> Optional[TokenResponse]:
        payload = self.decode_token(refresh_token)
        if not payload or payload.get("type") != "refresh":
            return None

        user_id = UUID(payload.get("sub"))
        tenant_id = UUID(payload.get("tenant_id"))
        db_name = payload.get("db_name")
        db_host = payload.get("db_host") or settings.DATABASE_HOST
        db_port = payload.get("db_port") or settings.DATABASE_PORT
        schema_name = payload.get("schema_name")
        isolation_type = payload.get("isolation_type")

        # Override localhost with configured host
        if db_host == "localhost" or db_host == "127.0.0.1":
            db_host = settings.DATABASE_HOST

        # For tenant users (with db_name), skip session validation
        # Tenant users authenticate against tenant database, not main user_sessions table
        if db_name:
            # ✅ NEW: Get current permission version
            permission_version = 1
            try:
                async with TenantDatabaseManager.get_tenant_session(
                    db_name, db_host, db_port
                ) as tenant_db:
                    if schema_name:
                        await tenant_db.execute(text(f'SET search_path TO "{schema_name}", public'))
                    permission_version = await self.get_user_permission_version(tenant_db, user_id)
            except Exception as e:
                print(f"[AUTH] Error getting permission version during refresh: {e}")

            # Just create new tokens - the JWT itself is the validation
            new_access_token = self.create_access_token(
                user_id, tenant_id,
                database_name=db_name,
                database_host=db_host,
                database_port=db_port,
                schema_name=schema_name,
                isolation_type=isolation_type,
                permission_version=permission_version,
            )
            new_refresh_token = self.create_refresh_token(
                user_id, tenant_id,
                database_name=db_name,
                database_host=db_host,
                database_port=db_port,
                schema_name=schema_name,
                isolation_type=isolation_type,
                permission_version=permission_version,
            )

            return TokenResponse(
                access_token=new_access_token,
                refresh_token=new_refresh_token,
                token_type="bearer",
                expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            )

        # For main database users, verify session exists
        result = await self.db.execute(
            select(UserSession).where(
                UserSession.refresh_token == refresh_token,
                UserSession.is_valid == True,
            )
        )
        session = result.scalar_one_or_none()
        if not session:
            return None

        user = await self.get_user_by_id(user_id)
        if not user:
            return None

        # Create new tokens (for main database users - no permission versioning)
        # Main database users don't have tenant RBAC, so permission_version defaults to None
        new_access_token = self.create_access_token(user.id, user.tenant_id, permission_version=None)
        new_refresh_token = self.create_refresh_token(user.id, user.tenant_id, permission_version=None)

        # Invalidate old session and create new one
        session.is_valid = False
        new_session = UserSession(
            user_id=user.id,
            refresh_token=new_refresh_token,
            expires_at=tz_now() + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS),
        )
        self.db.add(new_session)
        await self.db.commit()

        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
            expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    async def logout(self, user_id: UUID) -> None:
        await self.db.execute(
            update(UserSession).where(
                UserSession.user_id == user_id,
                UserSession.is_valid == True,
            ).values(is_valid=False)
        )
        await self.db.commit()

    async def change_password(
        self, user_id: UUID, current_password: str, new_password: str
    ) -> bool:
        user = await self.get_user_by_id(user_id)
        if not user:
            return False

        if not self.verify_password(current_password, user.password_hash):
            return False

        hashed = self.hash_password(new_password)
        await self.db.execute(
            update(User).where(User.id == user_id).values(password_hash=hashed)
        )
        await self.db.commit()
        return True

    async def create_tokens_for_tenant_admin(self, tenant: Tenant) -> dict:
        """
        Create access and refresh tokens for a newly provisioned tenant's admin user.
        Queries the admin user from the tenant database.
        Handles both DATABASE and SCHEMA isolation modes.
        """
        from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession as AS
        from sqlalchemy.orm import sessionmaker

        try:
            # Connect to tenant database to get admin user ID
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
            engine = create_async_engine(tenant_url, connect_args={"prepared_statement_cache_size": 0})
            async_session = sessionmaker(engine, class_=AS, expire_on_commit=False)

            async with async_session() as session:
                # For SCHEMA isolation, set search_path to tenant's schema first
                if tenant.schema_name:
                    await session.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))

                result = await session.execute(
                    text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email) LIMIT 1"),
                    {"email": tenant.admin_email}
                )
                row = result.fetchone()
                if not row:
                    await engine.dispose()
                    print(f"[AUTH] User not found for email {tenant.admin_email} in schema {tenant.schema_name}")
                    return {}

                user_id = row[0]

            await engine.dispose()

            # ✅ NEW: Get permission version for new tenant admin
            permission_version = 1  # Default for new users
            try:
                async with TenantDatabaseManager.get_tenant_session(
                    tenant.database_name,
                    settings.DATABASE_HOST,
                    settings.DATABASE_PORT
                ) as tenant_db:
                    if tenant.schema_name:
                        await tenant_db.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
                    permission_version = await self.get_user_permission_version(tenant_db, user_id)
            except Exception as e:
                print(f"[AUTH] Could not get permission version for new tenant admin: {e}")

            # Create tokens - include isolation_type and schema_name for proper tenant isolation
            access_token = self.create_access_token(
                user_id=user_id,
                tenant_id=tenant.id,
                database_name=tenant.database_name,
                database_host=settings.DATABASE_HOST,
                database_port=settings.DATABASE_PORT,
                schema_name=tenant.schema_name,
                isolation_type=tenant.isolation_type or "DATABASE",
                permission_version=permission_version,
            )
            refresh_token = self.create_refresh_token(
                user_id=user_id,
                tenant_id=tenant.id,
                database_name=tenant.database_name,
                database_host=settings.DATABASE_HOST,
                database_port=settings.DATABASE_PORT,
                schema_name=tenant.schema_name,
                isolation_type=tenant.isolation_type or "DATABASE",
                permission_version=permission_version,
            )

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
            }

        except Exception as e:
            print(f"[AUTH] Error creating tokens for tenant admin: {e}")
            return {}
