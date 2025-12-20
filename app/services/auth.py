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
        """Get tenant by admin_email for tenant login"""
        result = await self.db.execute(
            select(Tenant).where(Tenant.admin_email == email)
        )
        return result.scalar_one_or_none()

    async def get_tenant_by_subdomain(self, subdomain: str) -> Optional[Tenant]:
        """Get tenant by subdomain"""
        result = await self.db.execute(
            select(Tenant).where(Tenant.subdomain == subdomain.lower())
        )
        return result.scalar_one_or_none()

    async def _login_tenant_user(self, email: str, password: str) -> Optional[LoginResponse]:
        """
        Search for user across all tenant databases and authenticate.
        Used when email is not a tenant admin email.
        """
        import json

        # Get all active tenants with databases
        result = await self.db.execute(
            select(Tenant).where(Tenant.database_name.isnot(None))
        )
        tenants = result.scalars().all()

        for tenant in tenants:
            try:
                async with TenantDatabaseManager.get_tenant_session(
                    tenant.database_name,
                    tenant.database_host,
                    tenant.database_port,
                ) as tenant_db:
                    # Try to find user in this tenant's database
                    user_row = None
                    password_col = None

                    for pwd_col in ['password_hash', 'hashed_password', 'password']:
                        try:
                            sql = text(f"""
                                SELECT id, email, {pwd_col}, full_name, avatar_url, phone,
                                       role, permissions, is_active, last_login, created_at
                                FROM users
                                WHERE email = :email AND is_active = true
                                LIMIT 1
                            """)
                            result = await tenant_db.execute(sql, {"email": email})
                            user_row = result.fetchone()
                            if user_row:
                                password_col = pwd_col
                                print(f"[DEBUG] Login - Found user in tenant {tenant.name} with column {pwd_col}")
                                break
                        except Exception:
                            continue

                    if not user_row:
                        continue  # User not in this tenant, try next

                    # Verify password
                    stored_password = user_row[2]
                    if not stored_password:
                        continue

                    if not self.verify_password(password, stored_password):
                        print(f"[DEBUG] Login - Password mismatch for user in tenant {tenant.name}")
                        return None  # Wrong password

                    print(f"[DEBUG] Login - User authenticated in tenant {tenant.name}")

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
                print(f"[DEBUG] Login - Error checking tenant {tenant.name}: {e}")
                continue

        print(f"[DEBUG] Login - User not found in any tenant database")
        return None

    async def login(self, email: str, password: str) -> Optional[LoginResponse]:
        """
        Login with email + password.
        1. Find tenant by admin_email in landlord DB
        2. Verify password
        3. If not tenant admin, check tenant's users table
        """
        # Step 1: Find tenant by admin email
        tenant = await self.get_tenant_by_admin_email(email)

        # If not a tenant admin, search for user in all tenant databases
        if not tenant:
            print(f"[DEBUG] Login - Not a tenant admin, searching tenant databases for: {email}")
            return await self._login_tenant_user(email, password)

        print(f"[DEBUG] Login - Found tenant: {tenant.name} (ID: {tenant.id})")

        # Step 2: Check if this is tenant admin login
        if tenant.admin_email and tenant.admin_email.lower() == email.lower():
            # Verify tenant admin password
            password_match = False
            if tenant.password:
                # Try plain text comparison first
                if tenant.password == password:
                    password_match = True
                # Try bcrypt hash comparison
                elif tenant.password.startswith('$2'):
                    password_match = self.verify_password(password, tenant.password)

            if password_match:
                print(f"[DEBUG] Login - Tenant admin login successful")
                # Create tokens with tenant database info
                access_token = self.create_access_token(
                    tenant.id,
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                )
                refresh_token = self.create_refresh_token(
                    tenant.id,
                    tenant.id,
                    database_name=tenant.database_name,
                    database_host=tenant.database_host,
                    database_port=tenant.database_port,
                )

                return LoginResponse(
                    user=UserResponse(
                        id=tenant.id,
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

        # Step 3: Try user login from tenant's database
        if not tenant.database_name:
            print(f"[DEBUG] Login - Tenant has no database configured")
            return None

        try:
            async with TenantDatabaseManager.get_tenant_session(
                tenant.database_name,
                tenant.database_host,
                tenant.database_port,
            ) as tenant_db:
                # Use raw SQL to handle varying schemas
                user_row = None
                password_col = None

                # Check which password columns exist and get user
                for pwd_col in ['password_hash', 'hashed_password', 'password']:
                    try:
                        sql = text(f"""
                            SELECT id, email, {pwd_col}, full_name, avatar_url, phone,
                                   role, permissions, is_active, last_login, created_at
                            FROM users
                            WHERE email = :email AND is_active = true
                            LIMIT 1
                        """)
                        result = await tenant_db.execute(sql, {"email": email})
                        user_row = result.fetchone()
                        if user_row:
                            password_col = pwd_col
                            print(f"[DEBUG] Login - Found user with password column: {pwd_col}")
                            break
                    except Exception as e:
                        print(f"[DEBUG] Login - Column {pwd_col} failed: {e}")
                        continue

                if not user_row:
                    print(f"[DEBUG] Login - User not found in tenant database")
                    return None

                # Verify password
                stored_password = user_row[2]
                print(f"[DEBUG] Login - Stored password starts with: {stored_password[:10] if stored_password else 'NULL'}...")

                if not stored_password:
                    print(f"[DEBUG] Login - No password stored for user")
                    return None

                if not self.verify_password(password, stored_password):
                    print(f"[DEBUG] Login - Password verification failed")
                    return None

                print(f"[DEBUG] Login - Password verified successfully!")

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
                    import json
                    perms = json.loads(perms)

                # Map role (handle uppercase/lowercase variants)
                role_str = (user_row[6] or 'recruiter').lower()
                if role_str == "admin":
                    role_str = "tenant_admin"
                elif role_str not in ["tenant_admin", "recruiter", "viewer"]:
                    role_str = "tenant_admin"  # Default to tenant_admin for unknown roles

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
