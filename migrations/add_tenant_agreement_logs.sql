-- Tenant Agreement Acceptance Logging Migration
-- Run this migration on the LANDLORD database (not tenant databases)
-- These tables store agreement acceptance logs across all tenants

-- =============================================================================
-- Create tenant_agreement_logs table
-- =============================================================================
-- Immutable log of tenant agreement acceptance during signup, plan activation, etc.

CREATE TABLE IF NOT EXISTS tenant_agreement_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Tenant identification (nullable for pre-signup)
    tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL,
    pending_registration_id UUID,  -- For pre-signup tracking

    -- User who accepted
    user_id UUID,
    user_email VARCHAR(255) NOT NULL,
    user_name VARCHAR(255),

    -- Agreement details
    agreement_type VARCHAR(50) NOT NULL,  -- TERMS_OF_SERVICE, PRIVACY_POLICY, etc.
    agreement_version VARCHAR(50) NOT NULL,  -- e.g., "v2.1", "2024-01-15"
    agreement_status VARCHAR(20) NOT NULL,  -- ACCEPT, DECLINE, REVOKE
    agreement_action VARCHAR(20) NOT NULL,  -- ACCEPT, DECLINE, REVOKE

    -- Agreement document reference
    agreement_document_id UUID,
    agreement_document_url TEXT,
    agreement_hash VARCHAR(64),  -- SHA-256 hash for verification

    -- Context
    context_type VARCHAR(50),  -- signup, plan_activation, plan_upgrade, renewal
    context_reference_id UUID,
    context_reference_type VARCHAR(50),

    -- Client information
    ip_address VARCHAR(50) NOT NULL,
    user_agent TEXT,
    device_type VARCHAR(50),
    browser_name VARCHAR(50),
    browser_version VARCHAR(50),
    os_name VARCHAR(50),
    os_version VARCHAR(50),
    screen_resolution VARCHAR(50),
    device_fingerprint VARCHAR(255),

    -- Session/Request tracking
    session_id VARCHAR(255),
    request_id VARCHAR(100),

    -- Audit reference
    audit_log_id UUID,

    -- Agreement text snapshot
    agreement_text_snapshot TEXT,

    -- Timestamps (immutable - created_at only)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- Create indexes
CREATE INDEX IF NOT EXISTS ix_agreement_tenant_type ON tenant_agreement_logs(tenant_id, agreement_type);
CREATE INDEX IF NOT EXISTS ix_agreement_tenant_date ON tenant_agreement_logs(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_agreement_type_version ON tenant_agreement_logs(agreement_type, agreement_version);
CREATE INDEX IF NOT EXISTS ix_agreement_user ON tenant_agreement_logs(user_email, created_at);
CREATE INDEX IF NOT EXISTS ix_agreement_pending_reg ON tenant_agreement_logs(pending_registration_id);

-- =============================================================================
-- Create agreement_audit_logs table
-- =============================================================================
-- Tracks access to agreement logs for compliance

CREATE TABLE IF NOT EXISTS agreement_audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID,

    -- Action details
    action VARCHAR(50) NOT NULL,  -- AGREEMENT_ACCEPT, AGREEMENT_DECLINE, AGREEMENT_LOGS_VIEWED
    agreement_log_id UUID,

    -- Actor information
    actor_type VARCHAR(50) NOT NULL,  -- TENANT_USER, SYSTEM, BI_STAFF
    actor_id UUID,
    actor_email VARCHAR(255),
    actor_name VARCHAR(255),
    actor_role VARCHAR(50),

    -- Context
    agreement_type VARCHAR(50),
    agreement_version VARCHAR(50),
    ip_address VARCHAR(50),
    user_agent TEXT,

    -- Additional details
    details JSONB DEFAULT '{}',

    -- Timestamp (immutable)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- Create indexes
CREATE INDEX IF NOT EXISTS ix_agreement_audit_tenant_date ON agreement_audit_logs(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_agreement_audit_action ON agreement_audit_logs(action, created_at);

-- =============================================================================
-- Create agreement_versions table (optional - for version management)
-- =============================================================================
-- Tracks agreement document versions

CREATE TABLE IF NOT EXISTS agreement_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Agreement identification
    agreement_type VARCHAR(50) NOT NULL,
    version VARCHAR(50) NOT NULL,

    -- Document content
    title VARCHAR(255) NOT NULL,
    summary TEXT,
    content TEXT,
    content_hash VARCHAR(64),

    -- Document URL (if stored externally)
    document_url TEXT,

    -- Status
    is_active BOOLEAN DEFAULT TRUE,
    effective_date TIMESTAMP NOT NULL,
    supersedes_version VARCHAR(50),

    -- Metadata
    created_by UUID,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create indexes
CREATE INDEX IF NOT EXISTS ix_agreement_version_type_active ON agreement_versions(agreement_type, is_active);
CREATE INDEX IF NOT EXISTS ix_agreement_version_effective ON agreement_versions(agreement_type, effective_date);

-- =============================================================================
-- Add comments for documentation
-- =============================================================================
COMMENT ON TABLE tenant_agreement_logs IS 'Tenant Agreement Acceptance Logging: Immutable log of agreement acceptance during signup, plan activation, and renewals. Supports regulatory audits, subscription validation, and dispute resolution.';
COMMENT ON COLUMN tenant_agreement_logs.agreement_type IS 'TERMS_OF_SERVICE, PRIVACY_POLICY, DATA_PROCESSING, SUBSCRIPTION_AGREEMENT, SLA, ACCEPTABLE_USE, GDPR_CONSENT, BILLING_TERMS';
COMMENT ON COLUMN tenant_agreement_logs.agreement_status IS 'ACCEPT, DECLINE, or REVOKE';

COMMENT ON TABLE agreement_audit_logs IS 'Audit log for agreement-related actions. Tracks who accessed agreement data for compliance.';
COMMENT ON TABLE agreement_versions IS 'Tracks agreement document versions for reference and update detection.';

-- =============================================================================
-- Insert default agreement versions (optional)
-- =============================================================================
INSERT INTO agreement_versions (agreement_type, version, title, summary, effective_date, is_active)
VALUES
    ('TERMS_OF_SERVICE', 'v1.0', 'Terms of Service', 'Initial terms of service', CURRENT_TIMESTAMP, TRUE),
    ('PRIVACY_POLICY', 'v1.0', 'Privacy Policy', 'Initial privacy policy', CURRENT_TIMESTAMP, TRUE)
ON CONFLICT DO NOTHING;
