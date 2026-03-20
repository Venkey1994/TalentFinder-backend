"""seed_rbac_data

Revision ID: 4d3402a42cb5
Revises: add_missing_roles_columns
Create Date: 2026-01-13 17:07:58.098258
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord


revision: str = '4d3402a42cb5'
down_revision: Union[str, None] = 'add_missing_roles_columns'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, s):
    print(f"[MIGRATION] Seeding RBAC data in schema: {s}")

    # Ensure unique constraint on role_permissions
    has_constraint = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM pg_constraint c "
        "JOIN pg_namespace n ON c.connamespace = n.oid "
        "WHERE c.conname = 'role_permissions_role_id_permission_id_key' "
        "AND n.nspname = :s)"
    ), {"s": s}).scalar()
    if not has_constraint:
        conn.execute(text(f"""
            ALTER TABLE "{s}".role_permissions
            ADD CONSTRAINT role_permissions_role_id_permission_id_key
            UNIQUE (role_id, permission_id)
        """))

    # 1. Seed permissions
    conn.execute(text(f"""
        INSERT INTO "{s}".permissions (code, name, description, module, action, is_system) VALUES
        ('jd:create','Create Job Description','Create new job descriptions','jd','create',TRUE),
        ('jd:read','View Job Description','View job descriptions','jd','read',TRUE),
        ('jd:update','Update Job Description','Edit existing job descriptions','jd','update',TRUE),
        ('jd:delete','Delete Job Description','Delete job descriptions','jd','delete',TRUE),
        ('resumes:create','Upload Resumes','Upload and create resume records','resumes','create',TRUE),
        ('resumes:read','View Resumes','View resume details','resumes','read',TRUE),
        ('resumes:update','Update Resumes','Edit resume information','resumes','update',TRUE),
        ('resumes:delete','Delete Resumes','Delete resumes from system','resumes','delete',TRUE),
        ('internal_db:read','Access Internal Database','Access internal candidate database','internal_db','read',TRUE),
        ('assessments:create','Create Assessments','Create new assessments','assessments','create',TRUE),
        ('assessments:read','View Assessments','View assessment details','assessments','read',TRUE),
        ('assessments:update','Update Assessments','Edit assessments','assessments','update',TRUE),
        ('assessments:delete','Delete Assessments','Delete assessments','assessments','delete',TRUE),
        ('assessments:archive','Archive Assessments','Archive assessments','assessments','archive',TRUE),
        ('assessments:invite','Invite to Assessments','Send assessment invitations to candidates','assessments','invite',TRUE),
        ('assessments:review','Review Assessments','Review assessment results and candidate submissions','assessments','review',TRUE),
        ('assessments:export','Export Assessments','Export assessment data and results','assessments','export',TRUE),
        ('analytics:read','View Analytics','Access analytics dashboard','analytics','read',TRUE),
        ('settings:read','View Settings','View system settings','settings','read',TRUE),
        ('settings:update','Update Settings','Modify system settings','settings','update',TRUE),
        ('users:create','Create Users','Invite and create new users','users','create',TRUE),
        ('users:read','View Users','View user list and details','users','read',TRUE),
        ('users:update','Update Users','Edit user information','users','update',TRUE),
        ('users:delete','Delete Users','Remove users from system','users','delete',TRUE),
        ('roles:create','Create Roles','Create custom roles','roles','create',TRUE),
        ('roles:read','View Roles','View role list and permissions','roles','read',TRUE),
        ('roles:update','Update Roles','Modify role permissions','roles','update',TRUE),
        ('roles:delete','Delete Roles','Delete custom roles','roles','delete',TRUE),
        ('billing:read','View Billing','View billing information','billing','read',TRUE),
        ('billing:update','Manage Billing','Manage billing settings','billing','update',TRUE),
        ('invoices:read','View Invoices','View invoice history','invoices','read',TRUE),
        ('usage:read','View Usage','View usage statistics','usage','read',TRUE),
        ('scoring:read','View Scoring Results','View resume scoring results','scoring','read',TRUE),
        ('scoring:score','Score Resumes','Run resume scoring operations','scoring','score',TRUE),
        ('scoring:export','Export Scoring Data','Export scoring results','scoring','export',TRUE),
        ('scoring:download','Download Scoring Results','Download scoring reports','scoring','download',TRUE),
        ('scoring:delete','Delete Scoring Results','Delete scoring data','scoring','delete',TRUE),
        ('my_resumes:upload','Upload My Resumes','Upload resumes to personal database','my_resumes','upload',TRUE),
        ('internal_db:upload','Upload to Internal DB','Upload candidates to internal database','internal_db','upload',TRUE),
        ('ai_match:read','View AI Match Results','View AI talent matching results','ai_match','read',TRUE),
        ('ai_match:run','Run AI Match','Execute AI talent matching','ai_match','run',TRUE),
        ('ai_match:delete','Delete AI Match Results','Delete AI matching data','ai_match','delete',TRUE),
        ('billing_history:view','View Billing History','View billing transaction history','billing_history','view',TRUE),
        ('permissions_roles:read','View Permissions & Roles','View permissions and roles configuration','permissions_roles','read',TRUE),
        ('permissions_roles:update','Update Permissions & Roles','Modify permissions and roles','permissions_roles','update',TRUE),
        ('api_management:read','View API Settings','View API management settings','api_management','read',TRUE),
        ('api_management:update','Update API Settings','Modify API management configuration','api_management','update',TRUE),
        ('security_settings:read','View Security Settings','View security configuration settings','security_settings','read',TRUE),
        ('security_settings:update','Update Security Settings','Modify security configuration','security_settings','update',TRUE),
        ('ai_match:apply','Apply AI Match','Apply AI matching to candidates','ai_match','apply',TRUE),
        ('ai_match:export','Export AI Match Results','Export AI matching data','ai_match','export',TRUE),
        ('current_plan:read','View Current Plan','View current subscription plan details','current_plan','read',TRUE),
        ('current_plan:upgrade','Upgrade Plan','Upgrade subscription plan','current_plan','upgrade',TRUE),
        ('refund_history:view','View Refund History','View refund transaction history','refund_history','view',TRUE),
        ('dispute_history:view','View Dispute History','View payment dispute history','dispute_history','view',TRUE),
        ('general_settings:read','View General Settings','View general application settings','general_settings','read',TRUE),
        ('general_settings:update','Update General Settings','Modify general application settings','general_settings','update',TRUE),
        ('branding:read','View Branding','View branding and customization settings','branding','read',TRUE),
        ('branding:update','Update Branding','Modify branding and customization','branding','update',TRUE),
        ('support:read','Access Support','Access support and help resources','support','read',TRUE)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            module = EXCLUDED.module,
            action = EXCLUDED.action,
            is_system = EXCLUDED.is_system
    """))

    # 2. Seed roles
    conn.execute(text(f"""
        INSERT INTO "{s}".roles (code, name, description, is_system, is_default, priority)
        SELECT 'viewer','Viewer','Read-only access to view data',FALSE,FALSE,10
        WHERE NOT EXISTS (SELECT 1 FROM "{s}".roles WHERE code='viewer' OR name='Viewer')
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".roles (code, name, description, is_system, is_default, priority, parent_role_id)
        SELECT 'recruiter','Recruiter','Can manage job descriptions, resumes, and assessments',FALSE,FALSE,50,v.id
        FROM "{s}".roles v WHERE v.code='viewer'
        AND NOT EXISTS (SELECT 1 FROM "{s}".roles WHERE code='recruiter' OR name='Recruiter')
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".roles (code, name, description, is_system, is_default, priority)
        SELECT 'billing_manager','Billing Manager','Read-only access to billing, invoices, and usage',TRUE,FALSE,40
        WHERE NOT EXISTS (SELECT 1 FROM "{s}".roles WHERE code='billing_manager' OR name='Billing Manager')
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".roles (code, name, description, is_system, is_default, priority)
        SELECT 'standard_user','Standard User','Base role with zero implicit permissions - all features must be explicitly granted',TRUE,TRUE,20
        WHERE NOT EXISTS (SELECT 1 FROM "{s}".roles WHERE code='standard_user' OR name='Standard User')
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".roles (code, name, description, is_system, is_default, priority, parent_role_id)
        SELECT 'admin','Admin','Full access to all features and settings',TRUE,FALSE,100,r.id
        FROM "{s}".roles r WHERE r.code='recruiter'
        AND NOT EXISTS (SELECT 1 FROM "{s}".roles WHERE code='admin' OR name='Admin')
    """))

    # 3. Assign permissions to roles
    conn.execute(text(f"""
        INSERT INTO "{s}".role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM "{s}".roles r, "{s}".permissions p
        WHERE LOWER(r.code) IN ('admin','superadmin')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM "{s}".roles r, "{s}".permissions p
        WHERE LOWER(r.code)='recruiter' AND p.module IN ('jd','resumes','assessments','analytics','internal_db')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM "{s}".roles r, "{s}".permissions p
        WHERE LOWER(r.code) IN ('viewer','readonly') AND p.action='read' AND p.module IN ('jd','resumes','analytics')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    conn.execute(text(f"""
        INSERT INTO "{s}".role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM "{s}".roles r, "{s}".permissions p
        WHERE LOWER(r.code)='billing_manager' AND p.action='read' AND p.module IN ('billing','invoices','usage')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    print(f"[MIGRATION] ✅ RBAC data seeded in {s}")


def upgrade() -> None:
    conn = op.get_bind()
    print("[MIGRATION] Seeding RBAC data...")
    run_per_schema(conn, _process_schema, anchor_table="permissions")
    print("[MIGRATION] RBAC data seeding complete!")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "permissions"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f"""
                DELETE FROM "{schema}".role_permissions
                WHERE role_id IN (SELECT id FROM "{schema}".roles WHERE code IN ('admin','recruiter','billing_manager','viewer'))
            """))
            conn.execute(text(f"DELETE FROM \"{schema}\".roles WHERE code IN ('admin','recruiter','billing_manager','viewer')"))
            conn.execute(text(f"""
                DELETE FROM "{schema}".permissions WHERE code IN (
                    'jd:create','jd:read','jd:update','jd:delete',
                    'resumes:create','resumes:read','resumes:update','resumes:delete',
                    'internal_db:read','assessments:create','assessments:read',
                    'assessments:update','assessments:delete','analytics:read',
                    'settings:read','settings:update','users:create','users:read',
                    'users:update','users:delete','roles:create','roles:read',
                    'roles:update','roles:delete','billing:read','billing:update',
                    'invoices:read','usage:read'
                )
            """))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  Downgrade error in schema {schema}: {e}")
