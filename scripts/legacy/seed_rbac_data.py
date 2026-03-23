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
                ('assessments:archive', 'Archive Assessments', 'Archive assessments', 'assessments', 'archive', TRUE),
                ('assessments:invite', 'Invite to Assessments', 'Send assessment invitations to candidates', 'assessments', 'invite', TRUE),
                ('assessments:review', 'Review Assessments', 'Review assessment results and candidate submissions', 'assessments', 'review', TRUE),
                ('assessments:export', 'Export Assessments', 'Export assessment data and results', 'assessments', 'export', TRUE),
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
                ('usage:read', 'View Usage', 'View usage statistics', 'usage', 'read', TRUE),
                -- Scoring
                ('scoring:read', 'View Scoring Results', 'View resume scoring results', 'scoring', 'read', TRUE),
                ('scoring:score', 'Score Resumes', 'Run resume scoring operations', 'scoring', 'score', TRUE),
                ('scoring:export', 'Export Scoring Data', 'Export scoring results', 'scoring', 'export', TRUE),
                ('scoring:download', 'Download Scoring Results', 'Download scoring reports', 'scoring', 'download', TRUE),
                ('scoring:delete', 'Delete Scoring Results', 'Delete scoring data', 'scoring', 'delete', TRUE),
                -- My Resumes
                ('my_resumes:upload', 'Upload My Resumes', 'Upload resumes to personal database', 'my_resumes', 'upload', TRUE),
                -- Internal Database Upload
                ('internal_db:upload', 'Upload to Internal DB', 'Upload candidates to internal database', 'internal_db', 'upload', TRUE),
                -- AI Match
                ('ai_match:read', 'View AI Match Results', 'View AI talent matching results', 'ai_match', 'read', TRUE),
                ('ai_match:run', 'Run AI Match', 'Execute AI talent matching', 'ai_match', 'run', TRUE),
                ('ai_match:delete', 'Delete AI Match Results', 'Delete AI matching data', 'ai_match', 'delete', TRUE),
                -- Billing History
                ('billing_history:view', 'View Billing History', 'View billing transaction history', 'billing_history', 'view', TRUE),
                -- Permissions & Roles Management
                ('permissions_roles:read', 'View Permissions & Roles', 'View permissions and roles configuration', 'permissions_roles', 'read', TRUE),
                ('permissions_roles:update', 'Update Permissions & Roles', 'Modify permissions and roles', 'permissions_roles', 'update', TRUE),
                -- API Management
                ('api_management:read', 'View API Settings', 'View API management settings', 'api_management', 'read', TRUE),
                ('api_management:update', 'Update API Settings', 'Modify API management configuration', 'api_management', 'update', TRUE),
                -- Security Settings
                ('security_settings:read', 'View Security Settings', 'View security configuration settings', 'security_settings', 'read', TRUE),
                ('security_settings:update', 'Update Security Settings', 'Modify security configuration', 'security_settings', 'update', TRUE),
                -- AI Match Additional
                ('ai_match:apply', 'Apply AI Match', 'Apply AI matching to candidates', 'ai_match', 'apply', TRUE),
                ('ai_match:export', 'Export AI Match Results', 'Export AI matching data', 'ai_match', 'export', TRUE),
                -- Current Plan
                ('current_plan:read', 'View Current Plan', 'View current subscription plan details', 'current_plan', 'read', TRUE),
                ('current_plan:upgrade', 'Upgrade Plan', 'Upgrade subscription plan', 'current_plan', 'upgrade', TRUE),
                -- Refund History
                ('refund_history:view', 'View Refund History', 'View refund transaction history', 'refund_history', 'view', TRUE),
                -- Dispute History
                ('dispute_history:view', 'View Dispute History', 'View payment dispute history', 'dispute_history', 'view', TRUE),
                -- General Settings
                ('general_settings:read', 'View General Settings', 'View general application settings', 'general_settings', 'read', TRUE),
                ('general_settings:update', 'Update General Settings', 'Modify general application settings', 'general_settings', 'update', TRUE),
                -- Branding
                ('branding:read', 'View Branding', 'View branding and customization settings', 'branding', 'read', TRUE),
                ('branding:update', 'Update Branding', 'Modify branding and customization', 'branding', 'update', TRUE),
                -- Support
                ('support:read', 'Access Support', 'Access support and help resources', 'support', 'read', TRUE),
                -- Teams (CRUD + reports)
                ('teams:view', 'View Teams', 'View teams list and details', 'teams', 'view', TRUE),
                ('teams:create', 'Create Teams', 'Create new teams', 'teams', 'create', TRUE),
                ('teams:read', 'Read Teams', 'List and view all teams', 'teams', 'read', TRUE),
                ('teams:update', 'Update Teams', 'Edit team details and member assignments', 'teams', 'update', TRUE),
                ('teams:delete', 'Delete Teams', 'Delete teams', 'teams', 'delete', TRUE),
                ('teams:view_reports', 'View Team Reports', 'View usage and performance reports for teams', 'teams', 'view_reports', TRUE),
                ('teams:export', 'Export Teams', 'Export team data', 'teams', 'export', TRUE),
                -- Team Usage
                ('team_usage:read', 'View Team Usage', 'View team usage statistics and reports', 'team_usage', 'read', TRUE),
                -- Analytics (additional)
                ('analytics:export', 'Export Analytics', 'Export analytics data and reports', 'analytics', 'export', TRUE),
                ('analytics:custom_reports', 'Custom Reports', 'Access and create custom analytics reports', 'analytics', 'custom_reports', TRUE),
                -- Job Description (additional)
                ('jd:invite', 'Invite to Job', 'Invite candidates to a job description', 'jd', 'invite', TRUE),
                ('jd:add_applicants', 'Add Applicants', 'Add applicants to a job description', 'jd', 'add_applicants', TRUE),
                -- Resume Scoring (additional)
                ('scoring:invite', 'Invite for Scoring', 'Invite candidates for resume scoring', 'scoring', 'invite', TRUE),
                -- AI Talent Match (additional)
                ('ai_match:score', 'Score Resumes (AI Match)', 'Run resume scoring from AI Talent Match', 'ai_match', 'score', TRUE),
                -- My Resumes (additional actions)
                ('my_resumes:read', 'View My Resumes', 'View personal resume list and details', 'my_resumes', 'read', TRUE),
                ('my_resumes:delete', 'Delete My Resumes', 'Delete resumes from personal database', 'my_resumes', 'delete', TRUE),
                ('my_resumes:archive', 'Archive My Resumes', 'Archive resumes in personal database', 'my_resumes', 'archive', TRUE),
                ('my_resumes:apply_job', 'Apply Resume to Job', 'Apply a resume to a job posting', 'my_resumes', 'apply_job', TRUE),
                ('my_resumes:assessment', 'Send Resume for Assessment', 'Send a resume for assessment', 'my_resumes', 'assessment', TRUE),
                ('my_resumes:ai_match', 'Run AI Match on Resume', 'Run AI Talent Match on a resume', 'my_resumes', 'ai_match', TRUE),
                ('my_resumes:share', 'Share Resume', 'Share a resume externally', 'my_resumes', 'share', TRUE),
                -- Internal Database (additional actions)
                ('internal_db:archive', 'Archive Internal Resume', 'Archive an internal DB resume', 'internal_db', 'archive', TRUE),
                ('internal_db:delete', 'Delete Internal Resume', 'Delete an internal DB resume', 'internal_db', 'delete', TRUE),
                ('internal_db:apply_job', 'Apply Internal Resume to Job', 'Apply an internal DB resume to a job posting', 'internal_db', 'apply_job', TRUE),
                ('internal_db:assessment', 'Send Internal Resume for Assessment', 'Send an internal DB resume for assessment', 'internal_db', 'assessment', TRUE),
                ('internal_db:ai_match', 'Run AI Match on Internal Resume', 'Run AI Talent Match on an internal DB resume', 'internal_db', 'ai_match', TRUE),
                ('internal_db:share', 'Share Internal Resume', 'Share an internal DB resume externally', 'internal_db', 'share', TRUE),
                -- Assessment (additional actions)
                ('assessments:share', 'Share Assessment', 'Share an assessment link with candidates', 'assessments', 'share', TRUE),
                ('assessments:download_report', 'Download Assessment Report', 'Download an individual assessment report', 'assessments', 'download_report', TRUE),
                ('assessments:batch_download', 'Batch Download Reports', 'Batch download multiple assessment reports', 'assessments', 'batch_download', TRUE),
                ('assessments:add_question', 'Add Assessment Question', 'Add a question to an assessment', 'assessments', 'add_question', TRUE),
                ('assessments:edit_question', 'Edit Assessment Question', 'Edit a question in an assessment', 'assessments', 'edit_question', TRUE),
                ('assessments:delete_question', 'Delete Assessment Question', 'Delete a question from an assessment', 'assessments', 'delete_question', TRUE),
                -- AI Interview
                ('ai_interview:read', 'View AI Interviews', 'View AI interview list and details', 'ai_interview', 'read', TRUE),
                ('ai_interview:create', 'Create AI Interview', 'Create a new AI interview', 'ai_interview', 'create', TRUE),
                ('ai_interview:update', 'Edit AI Interview', 'Edit an existing AI interview', 'ai_interview', 'update', TRUE),
                ('ai_interview:share', 'Share AI Interview', 'Share an AI interview link with candidates', 'ai_interview', 'share', TRUE),
                -- Subscription / Billing (additional)
                ('billing:upgrade', 'Upgrade Plan', 'Upgrade subscription plan', 'billing', 'upgrade', TRUE),
                ('usage:upgrade', 'Upgrade Usage', 'Upgrade usage limits', 'usage', 'upgrade', TRUE),
                ('usage:export', 'Export Usage', 'Export usage data', 'usage', 'export', TRUE),
                ('payment_methods:read', 'View Payment Methods', 'View saved payment methods', 'payment_methods', 'read', TRUE),
                ('payment_methods:create', 'Add Payment Method', 'Add a new payment method', 'payment_methods', 'create', TRUE),
                ('payment_methods:update', 'Edit Payment Method', 'Edit a saved payment method', 'payment_methods', 'update', TRUE),
                ('payment_methods:delete', 'Delete Payment Method', 'Delete a saved payment method', 'payment_methods', 'delete', TRUE),
                ('billing_history:read', 'View Billing History', 'View billing transaction history', 'billing_history', 'read', TRUE),
                ('refund_history:read', 'View Refund History', 'View refund transaction history', 'refund_history', 'read', TRUE),
                ('dispute_history:read', 'View Dispute History', 'View payment dispute history', 'dispute_history', 'read', TRUE),
                -- Settings (additional)
                ('permissions_roles:read', 'View Permissions & Roles', 'View permissions and roles configuration', 'permissions_roles', 'read', TRUE),
                ('api_management:read', 'View API Settings', 'View API management settings', 'api_management', 'read', TRUE),
                ('branding:read', 'View Branding', 'View branding and customization settings', 'branding', 'read', TRUE),
                ('security_settings:read', 'View Security Settings', 'View security configuration settings', 'security_settings', 'read', TRUE)
                ON CONFLICT (code) DO NOTHING
            """))
            print(f"  [RBAC-SEED] ✓ Seeded permissions")

            # Seed Default Roles
            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority)
                VALUES ('viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10)
                ON CONFLICT (code) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
                SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', TRUE, FALSE, 50, id
                FROM roles WHERE code = 'viewer'
                ON CONFLICT (code) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority)
                VALUES ('billing_manager', 'Billing Manager', 'Read-only access to billing, invoices, and usage', TRUE, FALSE, 40)
                ON CONFLICT (code) DO NOTHING
            """))

            # RBAC04: Standard User - Default role with zero implicit permissions
            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority)
                VALUES ('standard_user', 'Standard User', 'Base role with zero implicit permissions - all features must be explicitly granted', TRUE, TRUE, 20)
                ON CONFLICT (code) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
                SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, id
                FROM roles WHERE code = 'recruiter'
                ON CONFLICT (code) DO NOTHING
            """))
            print(f"  [RBAC-SEED] ✓ Seeded 5 roles (admin, recruiter, billing_manager, viewer, standard_user)")

            # Assign Permissions to Roles
            await conn.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
                ON CONFLICT (role_id, permission_id) DO NOTHING
            """))

            await conn.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p
                WHERE r.code = 'recruiter' AND p.module IN (
                    'jd', 'resumes', 'assessments', 'analytics', 'internal_db',
                    'scoring', 'ai_match', 'my_resumes', 'ai_interview', 'teams'
                ) AND p.code NOT IN (
                    'assessments:delete_question',
                    'teams:delete', 'teams:view_reports', 'teams:export'
                )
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

            # RBAC04: standard_user gets ZERO permissions by default (explicit grant required)
            # No permissions assigned - users must be explicitly granted permissions
            print(f"  [RBAC-SEED] ✓ Assigned permissions to all roles (standard_user: 0 by design)")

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
