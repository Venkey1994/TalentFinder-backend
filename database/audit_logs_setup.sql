-- Audit Logs Setup Script
-- Run this in your MAIN database (not tenant database)

-- Drop old enum type if exists and recreate with all values
DO $$
BEGIN
    -- Check if audit_logs table exists and drop it first
    DROP TABLE IF EXISTS audit_logs CASCADE;

    -- Drop old enum if exists
    DROP TYPE IF EXISTS audit_action CASCADE;
END $$;

-- Create the complete audit_action enum
CREATE TYPE audit_action AS ENUM (
    -- Auth
    'login', 'logout', 'login_failed', 'password_change', 'password_reset',

    -- User Management
    'user_create', 'user_update', 'user_delete', 'user_activate', 'user_deactivate',
    'user_invite', 'user_role_change',

    -- Role & Permission
    'role_create', 'role_update', 'role_delete', 'permission_update',

    -- JD
    'jd_create', 'jd_update', 'jd_delete', 'jd_publish', 'jd_archive',

    -- Resume
    'resume_upload', 'resume_update', 'resume_delete', 'resume_version', 'resume_move',

    -- Folder
    'folder_create', 'folder_update', 'folder_delete',

    -- Scoring
    'scoring_submit', 'scoring_complete',

    -- AI Match
    'ai_match_run',

    -- Assessment
    'assessment_create', 'assessment_update', 'assessment_delete', 'assessment_publish',
    'assessment_invite', 'assessment_start', 'assessment_complete',

    -- Master Data
    'master_create', 'master_update', 'master_delete',

    -- Settings
    'settings_update', 'company_settings_update',

    -- Subscription
    'subscription_upgrade', 'subscription_downgrade', 'subscription_cancel',
    'payment_method_add', 'payment_method_remove',

    -- Export
    'export_excel', 'export_pdf', 'export_csv',

    -- Generic
    'view', 'search'
);

-- Create audit_logs table
CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id),
    action audit_action NOT NULL,

    -- Related entities
    entity_type VARCHAR(50),
    entity_id UUID,

    -- Details
    details JSONB DEFAULT '{}',
    ip_address VARCHAR(50),
    user_agent TEXT,

    -- Unit consumption
    units_consumed INTEGER DEFAULT 0,
    unit_type VARCHAR(50),

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create indexes
CREATE INDEX idx_audit_tenant ON audit_logs(tenant_id);
CREATE INDEX idx_audit_user ON audit_logs(user_id);
CREATE INDEX idx_audit_action ON audit_logs(action);
CREATE INDEX idx_audit_created ON audit_logs(created_at);
CREATE INDEX idx_audit_entity ON audit_logs(entity_type, entity_id);

-- Verify
SELECT 'audit_logs table created successfully' as status;
