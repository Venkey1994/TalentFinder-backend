-- Candidate Consent Logging Migration
-- Run this migration on all existing tenant databases

-- =============================================================================
-- Create candidate_consent_logs table
-- =============================================================================
-- This table stores immutable consent records with all required attributes:
-- - Tenant ID, candidate ID, feature name, consent status, timestamp
-- - IP address, device/browser identifier
-- - Audit log reference
-- - No updated_at column - records are immutable

CREATE TABLE IF NOT EXISTS candidate_consent_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,

    -- Candidate identification
    candidate_id UUID,  -- Resume ID if available
    candidate_email VARCHAR(255) NOT NULL,
    candidate_name VARCHAR(255),

    -- Feature and context
    feature_name VARCHAR(50) NOT NULL,  -- ASSESSMENT, AI_INTERVIEW
    feature_context_id UUID,  -- Assessment ID or AI Interview session ID
    feature_context_type VARCHAR(50),  -- assessment_invitation, ai_interview_session
    invitation_id UUID,  -- Link to invitation if applicable

    -- Consent details
    consent_status BOOLEAN NOT NULL,  -- True = accepted, False = declined
    consent_action VARCHAR(20) NOT NULL,  -- ACCEPT or DECLINE
    terms_version VARCHAR(50),  -- Version of terms accepted
    proctoring_consent BOOLEAN,  -- Separate proctoring consent if applicable
    data_processing_consent BOOLEAN,  -- GDPR data processing consent

    -- Client information (for audit trail)
    ip_address VARCHAR(50) NOT NULL,
    user_agent TEXT,  -- Full user agent string
    device_type VARCHAR(50),  -- desktop, mobile, tablet
    browser_name VARCHAR(50),  -- Chrome, Firefox, Safari, etc.
    browser_version VARCHAR(50),
    os_name VARCHAR(50),  -- Windows, macOS, Linux, iOS, Android
    os_version VARCHAR(50),
    screen_resolution VARCHAR(50),  -- e.g., "1920x1080"
    device_fingerprint VARCHAR(255),  -- Browser fingerprint if available

    -- Audit reference
    audit_log_id UUID,  -- Link to consent_audit_logs entry

    -- Request metadata
    request_id VARCHAR(100),  -- For request tracing
    session_id VARCHAR(255),  -- Browser session ID if available

    -- Consent text snapshot (what the candidate agreed to)
    consent_text_snapshot TEXT,

    -- Timestamps (immutable - created_at only)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- Create indexes for candidate_consent_logs
CREATE INDEX IF NOT EXISTS ix_consent_tenant_candidate ON candidate_consent_logs(tenant_id, candidate_email);
CREATE INDEX IF NOT EXISTS ix_consent_tenant_feature ON candidate_consent_logs(tenant_id, feature_name, created_at);
CREATE INDEX IF NOT EXISTS ix_consent_invitation ON candidate_consent_logs(invitation_id, feature_name);
CREATE INDEX IF NOT EXISTS ix_consent_date_range ON candidate_consent_logs(tenant_id, created_at);

-- =============================================================================
-- Create consent_audit_logs table
-- =============================================================================
-- Tracks access and actions on consent data for compliance reporting

CREATE TABLE IF NOT EXISTS consent_audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,

    -- Action details
    action VARCHAR(50) NOT NULL,  -- CONSENT_GIVEN, CONSENT_DECLINED, CONSENT_VIEWED, CONSENT_EXPORTED
    consent_log_id UUID,  -- Reference to CandidateConsentLog

    -- Actor information
    actor_type VARCHAR(50) NOT NULL,  -- CANDIDATE, TENANT_USER, SYSTEM, BI_STAFF
    actor_id UUID,
    actor_email VARCHAR(255),
    actor_name VARCHAR(255),
    actor_role VARCHAR(50),  -- For tenant users

    -- Context
    feature_name VARCHAR(50),
    candidate_email VARCHAR(255),
    ip_address VARCHAR(50),
    user_agent TEXT,

    -- Additional details
    details JSONB DEFAULT '{}',

    -- Timestamp (immutable)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- Create indexes for consent_audit_logs
CREATE INDEX IF NOT EXISTS ix_consent_audit_tenant_date ON consent_audit_logs(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_consent_audit_action ON consent_audit_logs(action, created_at);

-- =============================================================================
-- Add comments for documentation
-- =============================================================================
COMMENT ON TABLE candidate_consent_logs IS 'Candidate Consent Logging: Immutable log of candidate consent for Assessment and AI Interview features. Used for regulatory audits, compliance reviews, and dispute resolution.';
COMMENT ON COLUMN candidate_consent_logs.consent_status IS 'True = consent accepted, False = consent declined';
COMMENT ON COLUMN candidate_consent_logs.consent_action IS 'ACCEPT or DECLINE - for audit clarity';
COMMENT ON COLUMN candidate_consent_logs.feature_name IS 'ASSESSMENT or AI_INTERVIEW';

COMMENT ON TABLE consent_audit_logs IS 'Audit log for consent-related actions. Tracks who accessed/viewed consent data for compliance.';
COMMENT ON COLUMN consent_audit_logs.action IS 'CONSENT_GIVEN, CONSENT_DECLINED, CONSENT_LOGS_VIEWED, CONSENT_DETAIL_VIEWED, CONSENT_EXPORTED';
