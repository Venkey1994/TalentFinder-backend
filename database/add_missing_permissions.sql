-- ============================================
-- Migration: Add Missing Permissions for Frontend
-- Run this SQL on your tenant database to add all required permissions
-- ============================================

-- Job Description - Additional permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('jd:archive', 'Archive Job Description', 'Archive job descriptions', 'jd', 'archive', TRUE),
('jd:disable', 'Disable Job Description', 'Disable job descriptions', 'jd', 'disable', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Resume Scoring permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('scoring:read', 'View Resume Scoring', 'View resume scoring results', 'scoring', 'read', TRUE),
('scoring:score', 'Score Resumes', 'Run resume scoring', 'scoring', 'score', TRUE),
('scoring:export', 'Export Scores', 'Export scoring results', 'scoring', 'export', TRUE),
('scoring:download', 'Download Scorecard', 'Download resume scorecards', 'scoring', 'download', TRUE),
('scoring:delete', 'Delete Scores', 'Delete scoring results', 'scoring', 'delete', TRUE)
ON CONFLICT (code) DO NOTHING;

-- AI Talent Match permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('ai_match:read', 'View AI Talent Match', 'View AI talent matching results', 'ai_match', 'read', TRUE),
('ai_match:run', 'Run AI Match', 'Run AI talent matching', 'ai_match', 'run', TRUE),
('ai_match:apply', 'Apply for Job', 'Apply candidates for jobs via AI match', 'ai_match', 'apply', TRUE),
('ai_match:delete', 'Delete AI Match Results', 'Delete AI matching results', 'ai_match', 'delete', TRUE),
('ai_match:export', 'Export AI Match Results', 'Export AI matching results', 'ai_match', 'export', TRUE)
ON CONFLICT (code) DO NOTHING;

-- My Resumes permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('my_resumes:read', 'View My Resumes', 'View uploaded resumes', 'my_resumes', 'read', TRUE),
('my_resumes:upload', 'Upload Resumes', 'Upload resumes to My Resumes', 'my_resumes', 'upload', TRUE),
('my_resumes:delete', 'Delete My Resumes', 'Delete resumes from My Resumes', 'my_resumes', 'delete', TRUE),
('my_resumes:archive', 'Archive My Resumes', 'Archive resumes in My Resumes', 'my_resumes', 'archive', TRUE),
('my_resumes:apply_assessment', 'Apply to Assessment', 'Apply resumes to assessments', 'my_resumes', 'apply_assessment', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Internal Database - Additional permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('internal_db:upload', 'Upload to Internal DB', 'Upload resumes to internal database', 'internal_db', 'upload', TRUE),
('internal_db:delete', 'Delete from Internal DB', 'Delete resumes from internal database', 'internal_db', 'delete', TRUE),
('internal_db:archive', 'Archive in Internal DB', 'Archive resumes in internal database', 'internal_db', 'archive', TRUE),
('internal_db:apply_assessment', 'Apply Internal DB to Assessment', 'Apply internal DB resumes to assessments', 'internal_db', 'apply_assessment', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Assessments - Additional permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('assessments:archive', 'Archive Assessments', 'Archive assessments', 'assessments', 'archive', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Billing permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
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
('dispute_history:view', 'View Dispute History', 'View dispute history', 'dispute_history', 'view', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Settings - Additional permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('general_settings:read', 'View General Settings', 'View general settings', 'general_settings', 'read', TRUE),
('general_settings:update', 'Update General Settings', 'Manage general settings', 'general_settings', 'update', TRUE),
('permissions_roles:read', 'View Permissions & Roles', 'View permissions and roles settings', 'permissions_roles', 'read', TRUE),
('permissions_roles:update', 'Manage Permissions & Roles', 'Manage permissions and roles', 'permissions_roles', 'update', TRUE),
('api_management:read', 'View API Management', 'View API management settings', 'api_management', 'read', TRUE),
('api_management:update', 'Manage APIs', 'Manage API settings', 'api_management', 'update', TRUE),
('branding:read', 'View Branding', 'View branding and white label settings', 'branding', 'read', TRUE),
('branding:update', 'Manage Branding', 'Manage branding and white label settings', 'branding', 'update', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Support permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('support:read', 'View Support', 'View support settings', 'support', 'read', TRUE),
('security_settings:read', 'View Security Settings', 'View security settings', 'security_settings', 'read', TRUE),
('security_settings:update', 'Manage Security Settings', 'Manage security settings', 'security_settings', 'update', TRUE)
ON CONFLICT (code) DO NOTHING;

-- ============================================
-- Re-assign all permissions to Admin role
-- ============================================
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
ON CONFLICT (role_id, permission_id) DO NOTHING;

-- Verify: Count all permissions
SELECT COUNT(*) as total_permissions FROM permissions;

-- Verify: List all permission codes
SELECT code, name, module, action FROM permissions ORDER BY module, action;
