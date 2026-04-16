"""
Password Reset Service
Handles password reset functionality for both tenant admins and regular users
"""
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, Tuple, Dict
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, text, delete
from jose import jwt

from sqlalchemy import func

from app.config import settings
from app.models.tenant import Tenant
from app.models.password_reset_rate_limit import PasswordResetRateLimit
from app.tenant_db import TenantDatabaseManager


class PasswordResetService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def check_rate_limit(self, email: str) -> Tuple[bool, Optional[str]]:
        """
        Check if email has exceeded rate limit (3 requests per hour).
        Returns (is_allowed, error_message)
        """
        now = tz_now()
        one_hour_ago = now - timedelta(hours=1)

        # Find existing rate limit record for this email
        result = await self.db.execute(
            select(PasswordResetRateLimit)
            .where(PasswordResetRateLimit.email == email.lower())
            .where(PasswordResetRateLimit.window_start > one_hour_ago)
        )
        rate_limit = result.scalar_one_or_none()

        if rate_limit:
            if rate_limit.attempts >= 3:
                # Calculate remaining time
                retry_after = int((rate_limit.window_start + timedelta(hours=1) - now).total_seconds() / 60)
                return False, f"Too many password reset requests. Please try again in {retry_after} minutes."

            # Update attempts
            rate_limit.attempts += 1
            rate_limit.last_attempt_at = now
            await self.db.commit()
        else:
            # Create new rate limit record
            new_rate_limit = PasswordResetRateLimit(
                email=email.lower(),
                attempts=1,
                window_start=now,
                last_attempt_at=now
            )
            self.db.add(new_rate_limit)
            await self.db.commit()

        return True, None

    async def cleanup_old_rate_limits(self):
        """Clean up rate limit records older than 24 hours"""
        cutoff = tz_now() - timedelta(hours=24)
        await self.db.execute(
            delete(PasswordResetRateLimit)
            .where(PasswordResetRateLimit.created_at < cutoff)
        )
        await self.db.commit()

    async def find_user_by_email(self, email: str) -> Tuple[Optional[str], Optional[Dict]]:
        """
        Find user by email (tenant admin or regular user).
        Returns (user_type, user_data) where user_type is 'tenant_admin' or 'tenant_user'
        user_data contains: tenant_id, tenant info, and other relevant data
        """
        # Step 1: Check if email is a tenant admin (case-insensitive)
        result = await self.db.execute(
            select(Tenant)
            .where(func.lower(Tenant.admin_email) == email.lower())
            .order_by(Tenant.created_at.desc())
            .limit(1)
        )
        tenant = result.scalar_one_or_none()

        if tenant and tenant.password:
            return 'tenant_admin', {
                'tenant_id': tenant.id,
                'tenant': tenant,
                'email': email
            }

        # Step 2: Search all tenant databases for regular user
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
            t = Tenant()
            t.id = row[0]
            t.name = row[1]
            t.subdomain = row[2]
            t.status = row[3]
            t.isolation_type = row[4]
            t.database_name = row[5]
            t.schema_name = row[6]
            t.database_host = row[7]
            t.database_port = row[8]
            tenants.append(t)

        # Search each tenant DB for user
        for t in tenants:
            try:
                async with TenantDatabaseManager.get_tenant_session(
                    t.database_name,
                    t.database_host,
                    t.database_port,
                ) as tenant_db:
                    # Set search_path if schema_name is configured
                    if t.schema_name:
                        await tenant_db.execute(text(f'SET search_path TO "{t.schema_name}", public'))

                    # Check if user exists (case-insensitive)
                    sql = text("""
                        SELECT id, email, full_name
                        FROM users
                        WHERE LOWER(email) = LOWER(:email) AND is_active = true
                        LIMIT 1
                    """)
                    check_result = await tenant_db.execute(sql, {"email": email})
                    user_row = check_result.fetchone()

                    if user_row:
                        return 'tenant_user', {
                            'tenant_id': t.id,
                            'tenant': t,
                            'user_id': user_row[0],
                            'email': user_row[1],
                            'full_name': user_row[2]
                        }
            except Exception as e:
                print(f"[DEBUG] Error checking tenant {t.name}: {e}")
                continue

        return None, None

    async def _detect_password_column(self, tenant_db: AsyncSession, schema_name: str = None) -> str:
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

            # Prefer password_hash, then hashed_password, then password
            if 'password_hash' in cols:
                return 'password_hash'
            elif 'hashed_password' in cols:
                return 'hashed_password'
            elif 'password' in cols:
                return 'password'
        except Exception as e:
            print(f"[DEBUG] Error detecting password column: {e}")

        return 'password'  # Default fallback

    async def reset_user_password(
        self,
        email: str,
        new_password_hash: str,
        user_type: str,
        user_data: Dict
    ) -> bool:
        """
        Reset password for tenant admin or regular user.
        Returns True if successful, False otherwise.
        """
        try:
            if user_type == 'tenant_admin':
                # Update tenant admin password in landlord DB
                tenant = user_data['tenant']
                await self.db.execute(
                    update(Tenant)
                    .where(Tenant.id == tenant.id)
                    .values(password=new_password_hash)
                )
                await self.db.commit()
                print(f"[DEBUG] Password reset successful for tenant admin: {email}")
                return True

            elif user_type == 'tenant_user':
                # Update regular user password in tenant DB
                tenant = user_data['tenant']
                user_id = user_data['user_id']

                async with TenantDatabaseManager.get_tenant_session(
                    tenant.database_name,
                    tenant.database_host,
                    tenant.database_port,
                ) as tenant_db:
                    # Set search_path if schema_name is configured
                    if tenant.schema_name:
                        await tenant_db.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))

                    # Detect password column
                    pwd_column = await self._detect_password_column(tenant_db, tenant.schema_name)

                    # Update password
                    sql = text(f"""
                        UPDATE users
                        SET {pwd_column} = :password_hash
                        WHERE id = :user_id
                    """)
                    await tenant_db.execute(sql, {
                        "password_hash": new_password_hash,
                        "user_id": user_id
                    })
                    await tenant_db.commit()
                    print(f"[DEBUG] Password reset successful for tenant user: {email}")
                    return True

        except Exception as e:
            print(f"[DEBUG] Error resetting password: {e}")
            return False

        return False

    def create_reset_token(self, email: str) -> str:
        """
        Create a short-lived JWT token for password reset (15 minutes).
        """
        expire = tz_now() + timedelta(minutes=15)
        payload = {
            "email": email,
            "type": "password_reset",
            "exp": expire
        }
        return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    def decode_reset_token(self, token: str) -> Optional[str]:
        """
        Decode and validate reset token.
        Returns email if valid, None otherwise.
        """
        try:
            payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
            if payload.get("type") != "password_reset":
                return None
            return payload.get("email")
        except Exception as e:
            print(f"[DEBUG] Error decoding reset token: {e}")
            return None
