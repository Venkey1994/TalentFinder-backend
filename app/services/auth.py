"""
Authentication Service
"""
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID
import jwt
import bcrypt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, text
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.user import User, UserSession
from app.models.tenant import Tenant
from app.models.tenant_user import TenantUser
from app.schemas.auth import LoginResponse, TokenResponse, UserResponse, PermissionsResponse
from app.tenant_db import TenantDatabaseManager


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        """Verify password using bcrypt directly"""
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
    ) -> str:
        expire = datetime.utcnow() + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
        payload = {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "exp": expire,
            "type": "access",
            "db_name": database_name,
            "db_host": database_host,
            "db_port": database_port,
        }
        return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    def create_refresh_token(
        self,
        user_id: UUID,
        tenant_id: UUID,
        database_name: str = None,
        database_host: str = None,
        database_port: int = None,
    ) -> str:
        expire = datetime.utcnow() + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
        payload = {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "exp": expire,
            "type": "refresh",
            "db_name": database_name,
            "db_host": database_host,
            "db_port": database_port,
        }
        return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    def decode_token(self, token: str) -> Optional[dict]:
        try:
            payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
            return payload
        except jwt.ExpiredSignatureError:
            return None
        except jwt.InvalidTokenError:
            return None

    async def get_user_by_email(self, email: str) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.email == email, User.is_active == True)
        )
        return result.scalar_one_or_none()

    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.id == user_id, User.is_active == True)
        )
        return result.scalar_one_or_none()

    async def get_tenant_by_admin_email(self, email: str) -> Optional[Tenant]:
        """Get tenant by admin_email for tenant login.
        If multiple tenants have the same admin_email, returns the most recently created one.
        """
        result = await self.db.execute(
            select(Tenant)
            .where(Tenant.admin_email == email)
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

    async def login(self, email: str, password: str) -> Optional[LoginResponse]:
        """
        Login with email + password.
        1. Find tenant by admin_email → check tenant password first
        2. If tenant admin, authenticate directly
        3. Otherwise, try users table in tenant DB
        """
        import json

        print(f"[DEBUG] Login - Looking up tenant for email: {email}")

        # Step 1: Find tenant by admin_email
        tenant = await self.get_tenant_by_admin_email(email)

        if not tenant:
            print(f"[DEBUG] Login - No tenant found for email: {email}")
            return None

        if not tenant.database_name:
            print(f"[DEBUG] Login - Tenant has no database configured")
            return None

        print(f"[DEBUG] Login - Found tenant: {tenant.name}")
        print(f"[DEBUG] Login - database_name: {tenant.database_name}, schema_name: {tenant.schema_name}")

        # Step 2: Check if this is tenant admin login (email matches admin_email)
        if email.lower() == tenant.admin_email.lower() and tenant.password:
            print(f"[DEBUG] Login - Checking tenant admin password")
            if self.verify_password(password, tenant.password):
                print(f"[DEBUG] Login - Tenant admin authenticated successfully")

                # Create tokens for tenant admin (use tenant.id as user_id for admin detection)
                access_token = self.create_access_token(
                    tenant.id,  # Use tenant.id as user_id so get_current_user can detect admin
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                )
                refresh_token = self.create_refresh_token(
                    tenant.id,  # Use tenant.id as user_id
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                )

                return LoginResponse(
                    user=UserResponse(
                        id=tenant.id,  # Use tenant.id for admin user
                        tenant_id=tenant.id,
                        email=tenant.admin_email,
                        name=tenant.admin_name or tenant.name,
                        role="tenant_admin",
                        phone=tenant.phone_number,
                        avatar_url=None,
                        is_active=True,
                        permissions=PermissionsResponse(
                            can_create_jd=True,
                            can_manage_jd=True,
                            can_upload_resumes=True,
                            can_view_resumes=True,
                            can_access_internal_db=True,
                            can_create_assessments=True,
                            can_view_analytics=True,
                            can_manage_settings=True,
                            can_manage_users=True,
                        ),
                        last_login=datetime.utcnow(),
                        created_at=tenant.created_at,
                    ),
                    tenant_name=tenant.display_name or tenant.name,
                    tokens=TokenResponse(
                        access_token=access_token,
                        refresh_token=refresh_token,
                        token_type="bearer",
                        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                    ),
                )
            else:
                print(f"[DEBUG] Login - Tenant admin password mismatch")
                return None

        # Step 2: Connect to tenant DB (get_tenant_db) and query users table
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

                # Query user with password_hash column
                user_row = None
                try:
                    sql = text("""
                        SELECT id, email, password_hash, full_name, avatar_url, phone,
                               role, permissions, is_active, last_login, created_at
                        FROM users
                        WHERE email = :email AND is_active = true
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
                    return None

                # Verify password
                stored_password = user_row[2]
                if not stored_password:
                    print(f"[DEBUG] Login - No password stored for user")
                    return None

                if not self.verify_password(password, stored_password):
                    print(f"[DEBUG] Login - Password mismatch")
                    return None

                print(f"[DEBUG] Login - User authenticated successfully")

                # Create tokens
                user_id = user_row[0]
                access_token = self.create_access_token(
                    user_id,
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                )
                refresh_token = self.create_refresh_token(
                    user_id,
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                )

                # Update last login
                try:
                    await tenant_db.execute(
                        text("UPDATE users SET last_login = :now WHERE id = :id"),
                        {"now": datetime.utcnow(), "id": user_id}
                    )
                    await tenant_db.commit()
                except Exception:
                    pass

                # Parse permissions
                perms = user_row[7] if user_row[7] else {}
                if isinstance(perms, str):
                    perms = json.loads(perms)

                # Map role
                role_str = (user_row[6] or 'recruiter').lower()
                if role_str == "admin":
                    role_str = "tenant_admin"
                elif role_str not in ["tenant_admin", "recruiter", "viewer"]:
                    role_str = "recruiter"

                return LoginResponse(
                    user=UserResponse(
                        id=user_id,
                        tenant_id=tenant.id,
                        email=user_row[1],
                        name=user_row[3] or user_row[1],
                        role=role_str,
                        phone=user_row[5],
                        avatar_url=user_row[4],
                        is_active=user_row[8],
                        permissions=PermissionsResponse(
                            can_create_jd=perms.get('can_create_jd', False),
                            can_manage_jd=perms.get('can_manage_jd', False),
                            can_upload_resumes=perms.get('can_upload_resumes', False),
                            can_view_resumes=perms.get('can_view_resumes', True),
                            can_access_internal_db=perms.get('can_access_internal_db', False),
                            can_create_assessments=perms.get('can_create_assessments', False),
                            can_view_analytics=perms.get('can_view_analytics', False),
                            can_manage_settings=perms.get('can_manage_settings', False),
                            can_manage_users=perms.get('can_manage_users', False),
                        ),
                        last_login=user_row[9],
                        created_at=user_row[10],
                    ),
                    tenant_name=tenant.display_name or tenant.name,
                    tokens=TokenResponse(
                        access_token=access_token,
                        refresh_token=refresh_token,
                        token_type="bearer",
                        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                    ),
                )
        except Exception as e:
            print(f"[DEBUG] Login - Error: {e}")
            return None

    async def refresh_tokens(self, refresh_token: str) -> Optional[TokenResponse]:
        payload = self.decode_token(refresh_token)
        if not payload or payload.get("type") != "refresh":
            return None

        user_id = UUID(payload.get("sub"))

        # Verify session exists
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

        # Create new tokens
        new_access_token = self.create_access_token(user.id, user.tenant_id)
        new_refresh_token = self.create_refresh_token(user.id, user.tenant_id)

        # Invalidate old session and create new one
        session.is_valid = False
        new_session = UserSession(
            user_id=user.id,
            refresh_token=new_refresh_token,
            expires_at=datetime.utcnow() + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS),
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
        """
        from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession as AS
        from sqlalchemy.orm import sessionmaker

        try:
            # Connect to tenant database to get admin user ID
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
            engine = create_async_engine(tenant_url)
            async_session = sessionmaker(engine, class_=AS, expire_on_commit=False)

            async with async_session() as session:
                result = await session.execute(
                    text("SELECT id FROM users WHERE email = :email LIMIT 1"),
                    {"email": tenant.admin_email}
                )
                row = result.fetchone()
                if not row:
                    await engine.dispose()
                    return {}

                user_id = row[0]

            await engine.dispose()

            # Create tokens
            access_token = self.create_access_token(
                user_id=user_id,
                tenant_id=tenant.id,
                database_name=tenant.database_name,
                database_host=settings.DATABASE_HOST,
                database_port=settings.DATABASE_PORT,
            )
            refresh_token = self.create_refresh_token(
                user_id=user_id,
                tenant_id=tenant.id,
                database_name=tenant.database_name,
                database_host=settings.DATABASE_HOST,
                database_port=settings.DATABASE_PORT,
            )

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
            }

        except Exception as e:
            print(f"[AUTH] Error creating tokens for tenant admin: {e}")
            return {}
