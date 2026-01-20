"""
Script to seed RBAC data (roles and permissions) into ALL tenant databases
Run with: python seed_rbac_data.py
"""
import asyncio
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.config import settings

async def seed_rbac_for_tenant(tenant: Tenant) -> bool:
    """Seed RBAC data for a single tenant with proper constraint handling"""
    database_name = tenant.database_name
    schema_name = tenant.schema_name

    try:
        # Connect to tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url)

        async with engine.begin() as conn:
            # Set search_path for SCHEMA isolation
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Add unique constraint if it doesn't exist
            await conn.execute(text("""
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint
                        WHERE conname = 'role_permissions_role_id_permission_id_key'
                    ) THEN
                        ALTER TABLE role_permissions
                        ADD CONSTRAINT role_permissions_role_id_permission_id_key
                        UNIQUE (role_id, permission_id);
                    END IF;
                END $$;
            """))
            print(f"  [RBAC-SEED] Ensured unique constraint on role_permissions")

            # Seed Default Permissions
            await conn.execute(text("""
                INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
                -- Job Descriptions
                ('jd:create', 'Create Job Description', 'Create new job descriptions', 'jd', 'create', TRUE),
                ('jd:read', 'View Job Description', 'View job descriptions', 'jd', 'read', TRUE),
                ('jd:update', 'Update Job Description', 'Edit existing job descriptions', 'jd', 'update', TRUE),
                ('jd:delete', 'Delete Job Description', 'Delete job descriptions', 'jd', 'delete', TRUE),
                -- Resumes
                ('resumes:create', 'Upload Resumes', 'Upload and create resume records', 'resumes', 'create', TRUE),
                ('resumes:read', 'View Resumes', 'View resume details', 'resumes', 'read', TRUE),
                ('resumes:update', 'Update Resumes', 'Edit resume information', 'resumes', 'update', TRUE),
                ('resumes:delete', 'Delete Resumes', 'Delete resumes from system', 'resumes', 'delete', TRUE),
                -- Internal Database
                ('internal_db:read', 'Access Internal Database', 'Access internal candidate database', 'internal_db', 'read', TRUE),
                -- Assessments
                ('assessments:create', 'Create Assessments', 'Create new assessments', 'assessments', 'create', TRUE),
                ('assessments:read', 'View Assessments', 'View assessment details', 'assessments', 'read', TRUE),
                ('assessments:update', 'Update Assessments', 'Edit assessments', 'assessments', 'update', TRUE),
                ('assessments:delete', 'Delete Assessments', 'Delete assessments', 'assessments', 'delete', TRUE),
                -- Analytics
                ('analytics:read', 'View Analytics', 'Access analytics dashboard', 'analytics', 'read', TRUE),
                -- Settings
                ('settings:read', 'View Settings', 'View system settings', 'settings', 'read', TRUE),
                ('settings:update', 'Update Settings', 'Modify system settings', 'settings', 'update', TRUE),
                -- Users
                ('users:create', 'Create Users', 'Invite and create new users', 'users', 'create', TRUE),
                ('users:read', 'View Users', 'View user list and details', 'users', 'read', TRUE),
                ('users:update', 'Update Users', 'Edit user information', 'users', 'update', TRUE),
                ('users:delete', 'Delete Users', 'Remove users from system', 'users', 'delete', TRUE),
                -- Roles
                ('roles:create', 'Create Roles', 'Create custom roles', 'roles', 'create', TRUE),
                ('roles:read', 'View Roles', 'View role list and permissions', 'roles', 'read', TRUE),
                ('roles:update', 'Update Roles', 'Modify role permissions', 'roles', 'update', TRUE),
                ('roles:delete', 'Delete Roles', 'Delete custom roles', 'roles', 'delete', TRUE),
                -- Billing (RBAC03)
                ('billing:read', 'View Billing', 'View billing information', 'billing', 'read', TRUE),
                ('billing:update', 'Manage Billing', 'Manage billing settings', 'billing', 'update', TRUE),
                -- Invoices
                ('invoices:read', 'View Invoices', 'View invoice history', 'invoices', 'read', TRUE),
                -- Usage
                ('usage:read', 'View Usage', 'View usage statistics', 'usage', 'read', TRUE)
                ON CONFLICT (code) DO NOTHING
            """))
            print(f"  [RBAC-SEED] ✓ Seeded 28 permissions")

            # Seed Default Roles
            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority)
                VALUES ('viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10)
                ON CONFLICT (code) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
                SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', FALSE, TRUE, 50, id
                FROM roles WHERE code = 'viewer'
                ON CONFLICT (code) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority)
                VALUES ('billing_manager', 'Billing Manager', 'Read-only access to billing, invoices, and usage', TRUE, FALSE, 40)
                ON CONFLICT (code) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
                SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, id
                FROM roles WHERE code = 'recruiter'
                ON CONFLICT (code) DO NOTHING
            """))
            print(f"  [RBAC-SEED] ✓ Seeded 4 roles (admin, recruiter, billing_manager, viewer)")

            # Assign Permissions to Roles
            await conn.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
                ON CONFLICT (role_id, permission_id) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p
                WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db')
                ON CONFLICT (role_id, permission_id) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p
                WHERE r.code = 'viewer' AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics')
                ON CONFLICT (role_id, permission_id) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p
                WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
                ON CONFLICT (role_id, permission_id) DO NOTHING
            """))
            print(f"  [RBAC-SEED] ✓ Assigned permissions to all roles")

        await engine.dispose()
        return True

    except Exception as e:
        print(f"  [RBAC-SEED] Error: {e}")
        return False


async def seed_rbac_all_tenants():
    """Seed RBAC data into all tenant databases"""

    # Get all tenants from landlord database
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.status == 'ACTIVE')
        )
        tenants = result.scalars().all()

        print(f"[RBAC-SEED] Found {len(tenants)} active tenant(s)")

        for tenant in tenants:
            print(f"\n[RBAC-SEED] Processing tenant: {tenant.name} (ID: {tenant.id})")
            print(f"[RBAC-SEED] Database: {tenant.database_name}, Schema: {tenant.schema_name}")

            try:
                success = await seed_rbac_for_tenant(tenant)
                if success:
                    print(f"[RBAC-SEED] ✅ Tenant {tenant.name} completed successfully!")
                else:
                    print(f"[RBAC-SEED] ❌ Failed to seed RBAC data for tenant {tenant.name}")

            except Exception as e:
                print(f"[RBAC-SEED] ❌ Error seeding tenant {tenant.name}: {e}")
                continue

        print(f"\n[RBAC-SEED] ✅ RBAC data seeding complete for all tenants!")

if __name__ == "__main__":
    asyncio.run(seed_rbac_all_tenants())
