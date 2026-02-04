-- RBAC Schema Migration for TalentFlow (Tenant Database)
-- Run this in each tenant's database
-- Creates tables for dynamic role-based access control

-- ============================================
-- PERMISSIONS TABLE (Global permission definitions)
-- ============================================
CREATE TABLE IF NOT EXISTS permissions (
    id SERIAL PRIMARY KEY,
    code VARCHAR(100) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    module VARCHAR(50) NOT NULL,
    action VARCHAR(50) NOT NULL,
    is_system BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_permissions_module ON permissions(module);
CREATE INDEX IF NOT EXISTS idx_permissions_code ON permissions(code);

-- ============================================
-- ROLES TABLE (Tenant-specific roles)
-- ============================================
CREATE TABLE IF NOT EXISTS roles (
    id SERIAL PRIMARY KEY,
    code VARCHAR(100) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    is_system BOOLEAN DEFAULT FALSE,
    is_default BOOLEAN DEFAULT FALSE,
    priority INTEGER DEFAULT 0,
    parent_role_id INTEGER REFERENCES roles(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_roles_code ON roles(code);
CREATE INDEX IF NOT EXISTS idx_roles_parent ON roles(parent_role_id);

-- ============================================
-- ROLE_PERMISSIONS (Many-to-Many)
-- ============================================
CREATE TABLE IF NOT EXISTS role_permissions (
    id SERIAL PRIMARY KEY,
    role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id INTEGER NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    granted_by UUID,
    granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(role_id, permission_id)
);

CREATE INDEX IF NOT EXISTS idx_role_permissions_role ON role_permissions(role_id);
CREATE INDEX IF NOT EXISTS idx_role_permissions_permission ON role_permissions(permission_id);

-- ============================================
-- USER_ROLES (Many-to-Many - links to tenant_users)
-- ============================================
CREATE TABLE IF NOT EXISTS user_roles (
    id SERIAL PRIMARY KEY,
    user_id UUID NOT NULL,
    role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    assigned_by UUID,
    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE,
    UNIQUE(user_id, role_id)
);

CREATE INDEX IF NOT EXISTS idx_user_roles_user ON user_roles(user_id);
CREATE INDEX IF NOT EXISTS idx_user_roles_role ON user_roles(role_id);
CREATE INDEX IF NOT EXISTS idx_user_roles_active ON user_roles(user_id, is_active);

-- ============================================
-- RBAC AUDIT LOG
-- ============================================
CREATE TABLE IF NOT EXISTS rbac_audit_log (
    id SERIAL PRIMARY KEY,
    action VARCHAR(50) NOT NULL,
    entity_type VARCHAR(50) NOT NULL,
    entity_id VARCHAR(100) NOT NULL,
    entity_name VARCHAR(255),
    changes JSONB,
    performed_by UUID NOT NULL,
    performed_by_name VARCHAR(255),
    performed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    ip_address VARCHAR(50),
    user_agent TEXT
);

CREATE INDEX IF NOT EXISTS idx_rbac_audit_entity ON rbac_audit_log(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_rbac_audit_user ON rbac_audit_log(performed_by);
CREATE INDEX IF NOT EXISTS idx_rbac_audit_date ON rbac_audit_log(performed_at);

-- ============================================
-- SEED DEFAULT PERMISSIONS
-- ============================================
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
-- Job Descriptions
('jd:create', 'Create Job Description', 'Create new job descriptions', 'jd', 'create', TRUE),
('jd:read', 'View Job Description', 'View job descriptions', 'jd', 'read', TRUE),
('jd:update', 'Update Job Description', 'Edit existing job descriptions', 'jd', 'update', TRUE),
('jd:delete', 'Delete Job Description', 'Delete job descriptions', 'jd', 'delete', TRUE),
('jd:archive', 'Archive Job Description', 'Archive job descriptions', 'jd', 'archive', TRUE),
('jd:disable', 'Disable Job Description', 'Disable job descriptions', 'jd', 'disable', TRUE),

-- Resume Scoring
('scoring:read', 'View Resume Scoring', 'View resume scoring results', 'scoring', 'read', TRUE),
('scoring:score', 'Score Resumes', 'Run resume scoring', 'scoring', 'score', TRUE),
('scoring:export', 'Export Scores', 'Export scoring results', 'scoring', 'export', TRUE),
('scoring:download', 'Download Scorecard', 'Download resume scorecards', 'scoring', 'download', TRUE),
('scoring:delete', 'Delete Scores', 'Delete scoring results', 'scoring', 'delete', TRUE),

-- AI Talent Match
('ai_match:read', 'View AI Talent Match', 'View AI talent matching results', 'ai_match', 'read', TRUE),
('ai_match:run', 'Run AI Match', 'Run AI talent matching', 'ai_match', 'run', TRUE),
('ai_match:apply', 'Apply for Job', 'Apply candidates for jobs via AI match', 'ai_match', 'apply', TRUE),
('ai_match:delete', 'Delete AI Match Results', 'Delete AI matching results', 'ai_match', 'delete', TRUE),
('ai_match:export', 'Export AI Match Results', 'Export AI matching results', 'ai_match', 'export', TRUE),

-- My Resumes
('my_resumes:read', 'View My Resumes', 'View uploaded resumes', 'my_resumes', 'read', TRUE),
('my_resumes:upload', 'Upload Resumes', 'Upload resumes to My Resumes', 'my_resumes', 'upload', TRUE),
('my_resumes:delete', 'Delete My Resumes', 'Delete resumes from My Resumes', 'my_resumes', 'delete', TRUE),
('my_resumes:archive', 'Archive My Resumes', 'Archive resumes in My Resumes', 'my_resumes', 'archive', TRUE),
('my_resumes:apply_assessment', 'Apply to Assessment', 'Apply resumes to assessments', 'my_resumes', 'apply_assessment', TRUE),

-- Internal Database
('internal_db:read', 'Access Internal Database', 'Access internal candidate database', 'internal_db', 'read', TRUE),
('internal_db:upload', 'Upload to Internal DB', 'Upload resumes to internal database', 'internal_db', 'upload', TRUE),
('internal_db:delete', 'Delete from Internal DB', 'Delete resumes from internal database', 'internal_db', 'delete', TRUE),
('internal_db:archive', 'Archive in Internal DB', 'Archive resumes in internal database', 'internal_db', 'archive', TRUE),
('internal_db:apply_assessment', 'Apply Internal DB to Assessment', 'Apply internal DB resumes to assessments', 'internal_db', 'apply_assessment', TRUE),

-- Resumes (Legacy - keep for backward compatibility)
('resumes:create', 'Upload Resumes', 'Upload and create resume records', 'resumes', 'create', TRUE),
('resumes:read', 'View Resumes', 'View resume details', 'resumes', 'read', TRUE),
('resumes:update', 'Update Resumes', 'Edit resume information', 'resumes', 'update', TRUE),
('resumes:delete', 'Delete Resumes', 'Delete resumes from system', 'resumes', 'delete', TRUE),

-- Assessments
('assessments:create', 'Create Assessments', 'Create new assessments', 'assessments', 'create', TRUE),
('assessments:read', 'View Assessments', 'View assessment details', 'assessments', 'read', TRUE),
('assessments:update', 'Update Assessments', 'Edit assessments', 'assessments', 'update', TRUE),
('assessments:delete', 'Delete Assessments', 'Delete assessments', 'assessments', 'delete', TRUE),
('assessments:archive', 'Archive Assessments', 'Archive assessments', 'assessments', 'archive', TRUE),

-- Analytics
('analytics:read', 'View Analytics', 'Access analytics dashboard', 'analytics', 'read', TRUE),

-- Billing
('billing:read', 'View Billing', 'View billing information', 'billing', 'read', TRUE),
('current_plan:read', 'View Current Plan', 'View current subscription plan', 'current_plan', 'read', TRUE),
('current_plan:upgrade', 'Upgrade Plan', 'Upgrade subscription plan', 'current_plan', 'upgrade', TRUE),
('usage:read', 'View Usage', 'View usage and quotas', 'usage', 'read', TRUE),
('usage:upgrade', 'Upgrade Usage', 'Upgrade usage limits', 'usage', 'upgrade', TRUE),
('usage:export', 'Export Usage', 'Export usage data', 'usage', 'export', TRUE),
('payment_methods:read', 'View Payment Methods', 'View payment methods', 'payment_methods', 'read', TRUE),
('payment_methods:create', 'Add Payment Method', 'Add new payment methods', 'payment_methods', 'create', TRUE),
('payment_methods:update', 'Update Payment Method', 'Update payment methods', 'payment_methods', 'update', TRUE),
('payment_methods:delete', 'Delete Payment Method', 'Delete payment methods', 'payment_methods', 'delete', TRUE),
('billing_history:view', 'View Billing History', 'View billing history', 'billing_history', 'view', TRUE),
('refund_history:view', 'View Refund History', 'View refund history', 'refund_history', 'view', TRUE),
('dispute_history:view', 'View Dispute History', 'View dispute history', 'dispute_history', 'view', TRUE),

-- Settings
('settings:read', 'View Settings', 'View system settings', 'settings', 'read', TRUE),
('settings:update', 'Update Settings', 'Modify system settings', 'settings', 'update', TRUE),
('general_settings:read', 'View General Settings', 'View general settings', 'general_settings', 'read', TRUE),
('general_settings:update', 'Update General Settings', 'Manage general settings', 'general_settings', 'update', TRUE),
('permissions_roles:read', 'View Permissions & Roles', 'View permissions and roles settings', 'permissions_roles', 'read', TRUE),
('permissions_roles:update', 'Manage Permissions & Roles', 'Manage permissions and roles', 'permissions_roles', 'update', TRUE),
('api_management:read', 'View API Management', 'View API management settings', 'api_management', 'read', TRUE),
('api_management:update', 'Manage APIs', 'Manage API settings', 'api_management', 'update', TRUE),
('branding:read', 'View Branding', 'View branding and white label settings', 'branding', 'read', TRUE),
('branding:update', 'Manage Branding', 'Manage branding and white label settings', 'branding', 'update', TRUE),

-- Support
('support:read', 'View Support', 'View support settings', 'support', 'read', TRUE),
('security_settings:read', 'View Security Settings', 'View security settings', 'security_settings', 'read', TRUE),
('security_settings:update', 'Manage Security Settings', 'Manage security settings', 'security_settings', 'update', TRUE),

-- Users
('users:create', 'Create Users', 'Invite and create new users', 'users', 'create', TRUE),
('users:read', 'View Users', 'View user list and details', 'users', 'read', TRUE),
('users:update', 'Update Users', 'Edit user information', 'users', 'update', TRUE),
('users:delete', 'Delete Users', 'Remove users from system', 'users', 'delete', TRUE),

-- Roles
('roles:create', 'Create Roles', 'Create custom roles', 'roles', 'create', TRUE),
('roles:read', 'View Roles', 'View role list and permissions', 'roles', 'read', TRUE),
('roles:update', 'Update Roles', 'Modify role permissions', 'roles', 'update', TRUE),
('roles:delete', 'Delete Roles', 'Delete custom roles', 'roles', 'delete', TRUE)
ON CONFLICT (code) DO NOTHING;

-- ============================================
-- SEED DEFAULT ROLES
-- ============================================

-- Create Viewer role first (lowest priority, no parent) - NOT system, can be edited
INSERT INTO roles (code, name, description, is_system, is_default, priority)
VALUES ('viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10)
ON CONFLICT (code) DO NOTHING;

-- Create Recruiter role (medium priority, inherits from Viewer) - NOT system, can be edited
INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', FALSE, TRUE, 50, id
FROM roles WHERE code = 'viewer'
ON CONFLICT (code) DO NOTHING;

-- Create Admin role (highest priority, inherits from Recruiter) - IS system, cannot be edited
INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, id
FROM roles WHERE code = 'recruiter'
ON CONFLICT (code) DO NOTHING;

-- Fix: Make recruiter and viewer roles editable (for existing databases)
UPDATE roles SET is_system = FALSE WHERE code IN ('recruiter', 'viewer');

-- ============================================
-- ASSIGN PERMISSIONS TO DEFAULT ROLES
-- ============================================

-- Admin gets all permissions
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
ON CONFLICT (role_id, permission_id) DO NOTHING;

-- Recruiter gets JD, Resumes, Assessments, Analytics, Internal DB permissions
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p
WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db')
ON CONFLICT (role_id, permission_id) DO NOTHING;

-- Viewer gets read-only permissions for JD, Resumes, Analytics
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p
WHERE r.code = 'viewer' AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics')
ON CONFLICT (role_id, permission_id) DO NOTHING;
