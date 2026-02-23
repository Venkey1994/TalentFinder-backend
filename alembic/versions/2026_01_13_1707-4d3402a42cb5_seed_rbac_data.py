"""seed_rbac_data

Revision ID: 4d3402a42cb5
Revises: b26d72d1b065
Create Date: 2026-01-13 17:07:58.098258

This migration seeds RBAC (Role-Based Access Control) data:
- 60 Permissions (JD, Resumes, Assessments, Analytics, Settings, Users, Roles, Internal DB, Billing, Invoices, Usage, Scoring, My Resumes, AI Match, Billing History, Permissions/Roles, API Management, Security Settings, Current Plan, Refund/Dispute History, General Settings, Branding, Support)
- 4 Default Roles (Admin, Recruiter, Billing Manager, Viewer)
- Role-Permission Mappings

This migration is idempotent - safe to run multiple times.
It also ensures the required unique constraint exists on role_permissions table.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = '4d3402a42cb5'
down_revision: Union[str, None] = 'add_missing_roles_columns'  # Runs after adding is_default and parent_role_id columns
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Seed RBAC data"""

    conn = op.get_bind()

    # Check if permissions/roles tables exist; if not, skip seeding
    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'permissions')"
    )).scalar():
        print("[MIGRATION] Permissions table does not exist yet, skipping RBAC seed")
        return

    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'roles')"
    )).scalar():
        print("[MIGRATION] Roles table does not exist yet, skipping RBAC seed")
        return

    print("[MIGRATION] Seeding RBAC data...")

    # Ensure unique constraint exists on role_permissions
    print("[MIGRATION] Ensuring unique constraint on role_permissions...")
    conn.execute(text("""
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

    # 1. Seed Permissions
    print("[MIGRATION] Seeding permissions...")
    conn.execute(text("""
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
        ('support:read', 'Access Support', 'Access support and help resources', 'support', 'read', TRUE)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            module = EXCLUDED.module,
            action = EXCLUDED.action,
            is_system = EXCLUDED.is_system
    """))
    print("[MIGRATION] Seeded 60 permissions (32 new permissions added)")

    # 2. Seed Roles
    print("[MIGRATION] Seeding roles...")

    # Note: Using INSERT ... WHERE NOT EXISTS to avoid conflicts with both code and name unique constraints.
    # The database may have existing roles with similar names but different codes (e.g., 'ADMIN' vs 'admin').

    # Viewer role (lowest priority)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        SELECT 'viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10
        WHERE NOT EXISTS (SELECT 1 FROM roles WHERE code = 'viewer' OR name = 'Viewer')
    """))

    # Recruiter role (inherits from Viewer)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
        SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', FALSE, FALSE, 50, v.id
        FROM roles v
        WHERE v.code = 'viewer'
          AND NOT EXISTS (SELECT 1 FROM roles WHERE code = 'recruiter' OR name = 'Recruiter')
    """))

    # Billing Manager role (specialized role)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        SELECT 'billing_manager', 'Billing Manager', 'Read-only access to billing, invoices, and usage', TRUE, FALSE, 40
        WHERE NOT EXISTS (SELECT 1 FROM roles WHERE code = 'billing_manager' OR name = 'Billing Manager')
    """))

    # RBAC04: Standard User role (default role with zero implicit permissions)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        SELECT 'standard_user', 'Standard User', 'Base role with zero implicit permissions - all features must be explicitly granted', TRUE, TRUE, 20
        WHERE NOT EXISTS (SELECT 1 FROM roles WHERE code = 'standard_user' OR name = 'Standard User')
    """))

    # Admin role (highest priority, inherits from Recruiter)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
        SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, r.id
        FROM roles r
        WHERE r.code = 'recruiter'
          AND NOT EXISTS (SELECT 1 FROM roles WHERE code = 'admin' OR name = 'Admin')
    """))
    print("[MIGRATION] Seeded 5 roles: admin, recruiter, viewer, billing_manager, standard_user (skipped any that already exist)")

    # 3. Assign Permissions to Roles
    print("[MIGRATION] Assigning permissions to roles...")

    # Note: Using LOWER() to handle both lowercase ('admin') and uppercase ('ADMIN') role codes
    # Admin/SUPERADMIN gets all permissions
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE LOWER(r.code) IN ('admin', 'superadmin')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # Recruiter gets JD, Resumes, Assessments, Analytics, Internal DB permissions
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE LOWER(r.code) = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # Viewer/ReadOnly gets read-only permissions for JD, Resumes, Analytics
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE LOWER(r.code) IN ('viewer', 'readonly') AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # Billing Manager gets billing, invoices, usage read permissions
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE LOWER(r.code) = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # RBAC04: standard_user gets ZERO permissions by default (explicit grant required)
    # No permissions assigned - users must be explicitly granted permissions
    print("[MIGRATION] Assigned permissions to roles (standard_user: 0 by design)")

    print("[MIGRATION] RBAC data seeding complete!")


def downgrade() -> None:
    """Remove seeded RBAC data"""

    conn = op.get_bind()

    print("[MIGRATION] Removing RBAC data...")

    # Delete in reverse order
    conn.execute(text("""
        DELETE FROM role_permissions
        WHERE role_id IN (SELECT id FROM roles WHERE code IN ('admin', 'recruiter', 'billing_manager', 'viewer'))
    """))

    conn.execute(text("DELETE FROM roles WHERE code IN ('admin', 'recruiter', 'billing_manager', 'viewer')"))

    conn.execute(text("""
        DELETE FROM permissions WHERE code IN (
            'jd:create', 'jd:read', 'jd:update', 'jd:delete',
            'resumes:create', 'resumes:read', 'resumes:update', 'resumes:delete',
            'internal_db:read',
            'assessments:create', 'assessments:read', 'assessments:update', 'assessments:delete',
            'analytics:read',
            'settings:read', 'settings:update',
            'users:create', 'users:read', 'users:update', 'users:delete',
            'roles:create', 'roles:read', 'roles:update', 'roles:delete',
            'billing:read', 'billing:update',
            'invoices:read',
            'usage:read'
        )
    """))

    print("[MIGRATION] RBAC data removed")
