"""
TalentFlow Demo Data Seed Script
Run this to create demo users and tenant for testing Sprint 1

Requires .env file with database configuration.
"""
import asyncio
import bcrypt
import os
import sys
from uuid import uuid4
from datetime import datetime
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text

# Add app directory to path for config import
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.config import settings

# Database connection - uses environment variables from .env
# Override database name for tenant database if specified
TENANT_DB_NAME = os.getenv("SEED_DATABASE_NAME", "talentflow_recruiter")
DATABASE_URL = settings.get_tenant_database_url(TENANT_DB_NAME)

def hash_password(password: str) -> str:
    """Hash password using bcrypt"""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

async def seed_database():
    """Seed the database with demo data"""

    engine = create_async_engine(DATABASE_URL, echo=True)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        try:
            # 1. Create Demo Tenant
            tenant_id = uuid4()
            print(f"\n[1/3] Creating demo tenant: {tenant_id}")

            await session.execute(text("""
                INSERT INTO tenants (id, name, email, is_active, created_at, updated_at)
                VALUES (:id, :name, :email, :is_active, :created_at, :updated_at)
                ON CONFLICT (email) DO UPDATE SET name = :name, updated_at = :updated_at
            """), {
                "id": str(tenant_id),
                "name": "TalentFlow Demo Company",
                "email": "demo@talentflow.com",
                "is_active": True,
                "created_at": datetime.utcnow(),
                "updated_at": datetime.utcnow()
            })

            # Clean up existing demo users first (to avoid duplicates)
            print("\n[1.5/3] Cleaning up existing demo users...")
            await session.execute(text("""
                DELETE FROM users WHERE email IN ('admin@demo.com', 'demo@talentflow.com', 'viewer@talentflow.com')
            """))

            # Get the tenant_id we just created or updated
            result = await session.execute(text("""
                SELECT id FROM tenants WHERE email = 'demo@talentflow.com' LIMIT 1
            """))
            row = result.fetchone()
            if row:
                tenant_id = row[0]
                print(f"  Using existing tenant: {tenant_id}")

            # 2. Create Demo Users
            demo_users = [
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id),
                    "email": "admin@demo.com",
                    "password": "admin123",
                    "name": "Admin User",
                    "role": "tenant_admin",
                    "can_create_jd": True,
                    "can_manage_jd": True,
                    "can_upload_resumes": True,
                    "can_view_resumes": True,
                    "can_access_internal_db": True,
                    "can_create_assessments": True,
                    "can_view_analytics": True,
                    "can_manage_settings": True,
                    "can_manage_users": True,
                },
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id),
                    "email": "demo@talentflow.com",
                    "password": "demo123",
                    "name": "Demo Recruiter",
                    "role": "recruiter",
                    "can_create_jd": True,
                    "can_manage_jd": True,
                    "can_upload_resumes": True,
                    "can_view_resumes": True,
                    "can_access_internal_db": True,
                    "can_create_assessments": True,
                    "can_view_analytics": True,
                    "can_manage_settings": False,
                    "can_manage_users": False,
                },
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id),
                    "email": "viewer@talentflow.com",
                    "password": "viewer123",
                    "name": "Viewer User",
                    "role": "viewer",
                    "can_create_jd": False,
                    "can_manage_jd": False,
                    "can_upload_resumes": False,
                    "can_view_resumes": True,
                    "can_access_internal_db": False,
                    "can_create_assessments": False,
                    "can_view_analytics": True,
                    "can_manage_settings": False,
                    "can_manage_users": False,
                },
            ]

            print(f"\n[2/3] Creating {len(demo_users)} demo users...")

            for user in demo_users:
                password_hash = hash_password(user["password"])
                print(f"  - Creating user: {user['email']} (role: {user['role']})")

                await session.execute(text("""
                    INSERT INTO users (
                        id, tenant_id, email, password_hash, name, role,
                        is_active, can_create_jd, can_manage_jd, can_upload_resumes,
                        can_view_resumes, can_access_internal_db, can_create_assessments,
                        can_view_analytics, can_manage_settings, can_manage_users,
                        created_at, updated_at
                    ) VALUES (
                        :id, :tenant_id, :email, :password_hash, :name, :role,
                        :is_active, :can_create_jd, :can_manage_jd, :can_upload_resumes,
                        :can_view_resumes, :can_access_internal_db, :can_create_assessments,
                        :can_view_analytics, :can_manage_settings, :can_manage_users,
                        :created_at, :updated_at
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        password_hash = :password_hash,
                        name = :name,
                        role = :role
                """), {
                    "id": user["id"],
                    "tenant_id": user["tenant_id"],
                    "email": user["email"],
                    "password_hash": password_hash,
                    "name": user["name"],
                    "role": user["role"],
                    "is_active": True,
                    "can_create_jd": user["can_create_jd"],
                    "can_manage_jd": user["can_manage_jd"],
                    "can_upload_resumes": user["can_upload_resumes"],
                    "can_view_resumes": user["can_view_resumes"],
                    "can_access_internal_db": user["can_access_internal_db"],
                    "can_create_assessments": user["can_create_assessments"],
                    "can_view_analytics": user["can_view_analytics"],
                    "can_manage_settings": user["can_manage_settings"],
                    "can_manage_users": user["can_manage_users"],
                    "created_at": datetime.utcnow(),
                    "updated_at": datetime.utcnow()
                })

            # 3. Commit all changes
            await session.commit()
            print(f"\n[3/3] Demo data seeded successfully!")

            print("\n" + "="*60)
            print("DEMO ACCOUNTS CREATED:")
            print("="*60)
            print("| Email                    | Password   | Role         |")
            print("|--------------------------|------------|--------------|")
            print("| admin@demo.com           | admin123   | Tenant Admin |")
            print("| demo@talentflow.com      | demo123    | Recruiter    |")
            print("| viewer@talentflow.com    | viewer123  | Viewer       |")
            print("="*60)

        except Exception as e:
            await session.rollback()
            print(f"\nError seeding database: {e}")
            raise
        finally:
            await engine.dispose()

if __name__ == "__main__":
    print("\n" + "="*60)
    print("TalentFlow Demo Data Seed Script")
    print("="*60)
    asyncio.run(seed_database())
