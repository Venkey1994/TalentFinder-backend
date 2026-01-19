"""seed_rbac_data

Revision ID: 4d3402a42cb5
Revises: b26d72d1b065
Create Date: 2026-01-13 17:07:58.098258

This migration seeds RBAC (Role-Based Access Control) data:
- 28 Permissions (JD, Resumes, Assessments, Analytics, Settings, Users, Roles, Internal DB, Billing, Invoices, Usage)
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
down_revision: Union[str, None] = 'b26d72d1b065'  # Runs after add_module_action_to_permissions
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Seed RBAC data"""

    conn = op.get_bind()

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
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            module = EXCLUDED.module,
            action = EXCLUDED.action,
            is_system = EXCLUDED.is_system
    """))
    print("[MIGRATION] ✓ Seeded 28 permissions")

    # 2. Seed Roles
    print("[MIGRATION] Seeding roles...")

    # Viewer role (lowest priority)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        VALUES ('viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            is_system = EXCLUDED.is_system,
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority
    """))

    # Recruiter role (inherits from Viewer)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
        SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', FALSE, TRUE, 50, id
        FROM roles WHERE code = 'viewer'
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            is_system = EXCLUDED.is_system,
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority,
            parent_role_id = EXCLUDED.parent_role_id
    """))

    # Billing Manager role (specialized role)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        VALUES ('billing_manager', 'Billing Manager', 'Read-only access to billing, invoices, and usage', TRUE, FALSE, 40)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            is_system = EXCLUDED.is_system,
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority
    """))

    # Admin role (highest priority, inherits from Recruiter)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
        SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, id
        FROM roles WHERE code = 'recruiter'
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            is_system = EXCLUDED.is_system,
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority,
            parent_role_id = EXCLUDED.parent_role_id
    """))
    print("[MIGRATION] ✓ Seeded 4 roles (admin, recruiter, billing_manager, viewer)")

    # 3. Assign Permissions to Roles
    print("[MIGRATION] Assigning permissions to roles...")

    # Admin gets all permissions
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # Recruiter gets JD, Resumes, Assessments, Analytics, Internal DB permissions
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # Viewer gets read-only permissions for JD, Resumes, Analytics
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE r.code = 'viewer' AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))

    # Billing Manager gets billing, invoices, usage read permissions
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    print("[MIGRATION] ✓ Assigned permissions to all roles")

    print("[MIGRATION] ✅ RBAC data seeding complete!")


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
