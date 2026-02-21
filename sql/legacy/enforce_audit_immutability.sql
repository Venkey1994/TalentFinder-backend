-- Immutable Audit Record Enforcement Migration
-- This migration adds database-level triggers to prevent UPDATE/DELETE on audit tables
-- Run on BOTH landlord database and tenant databases as applicable

-- =============================================================================
-- IMMUTABILITY ENFORCEMENT FUNCTION
-- =============================================================================
-- This function raises an exception when UPDATE or DELETE is attempted

CREATE OR REPLACE FUNCTION prevent_audit_modification()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: UPDATE operations are not permitted on immutable audit table %. Audit records cannot be modified. Create a correction record instead.', TG_TABLE_NAME;
    ELSIF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: DELETE operations are not permitted on immutable audit table %. Audit records must be retained for compliance.', TG_TABLE_NAME;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- =============================================================================
-- AUDIT MODIFICATION ATTEMPT LOGGING FUNCTION
-- =============================================================================
-- Logs any attempt to modify audit records (for security monitoring)

CREATE TABLE IF NOT EXISTS audit_modification_attempts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    table_name VARCHAR(100) NOT NULL,
    operation VARCHAR(20) NOT NULL,  -- UPDATE, DELETE
    record_id UUID,
    attempted_by VARCHAR(255),  -- From session if available
    attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    client_ip VARCHAR(50),
    details JSONB DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS ix_audit_mod_attempts_table ON audit_modification_attempts(table_name, attempted_at);
CREATE INDEX IF NOT EXISTS ix_audit_mod_attempts_date ON audit_modification_attempts(attempted_at);

COMMENT ON TABLE audit_modification_attempts IS 'Logs all attempts to modify immutable audit records for security monitoring and compliance.';

-- Function to log modification attempts before blocking
CREATE OR REPLACE FUNCTION log_and_prevent_audit_modification()
RETURNS TRIGGER AS $$
DECLARE
    record_uuid UUID;
    attempt_details JSONB;
BEGIN
    -- Get the record ID
    IF TG_OP = 'UPDATE' THEN
        record_uuid := OLD.id;
        attempt_details := jsonb_build_object(
            'operation', 'UPDATE',
            'old_data_sample', to_jsonb(OLD)::text,
            'new_data_sample', to_jsonb(NEW)::text
        );
    ELSIF TG_OP = 'DELETE' THEN
        record_uuid := OLD.id;
        attempt_details := jsonb_build_object(
            'operation', 'DELETE',
            'deleted_data_sample', to_jsonb(OLD)::text
        );
    END IF;

    -- Log the attempt
    INSERT INTO audit_modification_attempts (table_name, operation, record_id, attempted_at, details)
    VALUES (TG_TABLE_NAME, TG_OP, record_uuid, CURRENT_TIMESTAMP, attempt_details);

    -- Raise exception to block the operation
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: UPDATE operations are not permitted on immutable audit table %. Record ID: %. This attempt has been logged.', TG_TABLE_NAME, record_uuid;
    ELSIF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: DELETE operations are not permitted on immutable audit table %. Record ID: %. This attempt has been logged.', TG_TABLE_NAME, record_uuid;
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- =============================================================================
-- APPLY TRIGGERS TO CONSENT AUDIT TABLES (Tenant Database)
-- =============================================================================

-- Candidate Consent Logs - Immutable
DROP TRIGGER IF EXISTS prevent_consent_log_modification ON candidate_consent_logs;
CREATE TRIGGER prevent_consent_log_modification
    BEFORE UPDATE OR DELETE ON candidate_consent_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- Consent Audit Logs - Immutable
DROP TRIGGER IF EXISTS prevent_consent_audit_modification ON consent_audit_logs;
CREATE TRIGGER prevent_consent_audit_modification
    BEFORE UPDATE OR DELETE ON consent_audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- =============================================================================
-- APPLY TRIGGERS TO UNIT POOL AUDIT TABLES (Tenant Database)
-- =============================================================================

-- Unit Transaction Logs - Immutable
DROP TRIGGER IF EXISTS prevent_unit_transaction_modification ON unit_transaction_logs;
CREATE TRIGGER prevent_unit_transaction_modification
    BEFORE UPDATE OR DELETE ON unit_transaction_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- Manual Refund Logs - Immutable (corrections create new records)
DROP TRIGGER IF EXISTS prevent_refund_log_modification ON manual_refund_logs;
CREATE TRIGGER prevent_refund_log_modification
    BEFORE UPDATE OR DELETE ON manual_refund_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- =============================================================================
-- APPLY TRIGGERS TO FEATURE USAGE TABLES (Tenant Database)
-- =============================================================================

-- Resume Scoring Usage Logs - Immutable
DROP TRIGGER IF EXISTS prevent_rs_usage_modification ON resume_scoring_usage_logs;
CREATE TRIGGER prevent_rs_usage_modification
    BEFORE UPDATE OR DELETE ON resume_scoring_usage_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- Assessment Usage Logs - Immutable
DROP TRIGGER IF EXISTS prevent_as_usage_modification ON assessment_usage_logs;
CREATE TRIGGER prevent_as_usage_modification
    BEFORE UPDATE OR DELETE ON assessment_usage_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- AI Interview Usage Logs - Immutable
DROP TRIGGER IF EXISTS prevent_aiu_usage_modification ON ai_interview_usage_logs;
CREATE TRIGGER prevent_aiu_usage_modification
    BEFORE UPDATE OR DELETE ON ai_interview_usage_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- =============================================================================
-- AUDIT CORRECTION RECORDS TABLE
-- =============================================================================
-- When a correction is needed, create a new record linking to the original

CREATE TABLE IF NOT EXISTS audit_corrections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Reference to original record
    original_table VARCHAR(100) NOT NULL,
    original_record_id UUID NOT NULL,

    -- Correction details
    correction_type VARCHAR(50) NOT NULL,  -- DATA_ERROR, SYSTEM_ERROR, COMPLIANCE_UPDATE, REVERSAL
    correction_reason TEXT NOT NULL,

    -- What was corrected
    field_corrected VARCHAR(100),
    original_value TEXT,
    corrected_value TEXT,

    -- Full correction data (for complex corrections)
    correction_data JSONB DEFAULT '{}',

    -- Actor information
    corrected_by_id UUID,
    corrected_by_email VARCHAR(255) NOT NULL,
    corrected_by_name VARCHAR(255),
    corrected_by_role VARCHAR(50),

    -- Context
    ip_address VARCHAR(50),
    user_agent TEXT,

    -- Approval (for sensitive corrections)
    requires_approval BOOLEAN DEFAULT FALSE,
    approved_by_id UUID,
    approved_by_email VARCHAR(255),
    approved_at TIMESTAMP,
    approval_notes TEXT,

    -- Timestamps (immutable - created_at only)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- Make audit_corrections itself immutable
DROP TRIGGER IF EXISTS prevent_audit_correction_modification ON audit_corrections;
CREATE TRIGGER prevent_audit_correction_modification
    BEFORE UPDATE OR DELETE ON audit_corrections
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

CREATE INDEX IF NOT EXISTS ix_audit_corrections_original ON audit_corrections(original_table, original_record_id);
CREATE INDEX IF NOT EXISTS ix_audit_corrections_date ON audit_corrections(created_at);
CREATE INDEX IF NOT EXISTS ix_audit_corrections_type ON audit_corrections(correction_type, created_at);

COMMENT ON TABLE audit_corrections IS 'Immutable log of corrections to audit records. Original records are never modified; corrections create new linked records.';

-- =============================================================================
-- COMPLIANCE METADATA TABLE
-- =============================================================================
-- Tracks compliance-related metadata for audit records

CREATE TABLE IF NOT EXISTS compliance_metadata (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Reference
    record_table VARCHAR(100) NOT NULL,
    record_id UUID NOT NULL,

    -- Compliance flags
    gdpr_applicable BOOLEAN DEFAULT FALSE,
    dpdp_applicable BOOLEAN DEFAULT FALSE,  -- India's DPDP Act
    ccpa_applicable BOOLEAN DEFAULT FALSE,
    hipaa_applicable BOOLEAN DEFAULT FALSE,

    -- Data subject info (for GDPR/DPDP requests)
    data_subject_email VARCHAR(255),
    data_subject_type VARCHAR(50),  -- CANDIDATE, TENANT_USER, etc.

    -- Retention
    retention_period_days INTEGER DEFAULT 2555,  -- ~7 years default
    retention_expires_at TIMESTAMP,
    retention_hold BOOLEAN DEFAULT FALSE,  -- Legal hold
    retention_hold_reason TEXT,

    -- Export/Access requests
    last_exported_at TIMESTAMP,
    export_count INTEGER DEFAULT 0,

    -- Timestamps
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- Make compliance_metadata immutable (use corrections for updates)
DROP TRIGGER IF EXISTS prevent_compliance_metadata_modification ON compliance_metadata;
CREATE TRIGGER prevent_compliance_metadata_modification
    BEFORE UPDATE OR DELETE ON compliance_metadata
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

CREATE INDEX IF NOT EXISTS ix_compliance_meta_record ON compliance_metadata(record_table, record_id);
CREATE INDEX IF NOT EXISTS ix_compliance_meta_subject ON compliance_metadata(data_subject_email);
CREATE INDEX IF NOT EXISTS ix_compliance_meta_retention ON compliance_metadata(retention_expires_at) WHERE NOT retention_hold;

COMMENT ON TABLE compliance_metadata IS 'Compliance metadata for audit records. Supports GDPR, DPDP, CCPA, and other regulatory requirements.';

-- =============================================================================
-- COMMENTS FOR DOCUMENTATION
-- =============================================================================

COMMENT ON FUNCTION prevent_audit_modification() IS 'Prevents UPDATE and DELETE operations on immutable audit tables.';
COMMENT ON FUNCTION log_and_prevent_audit_modification() IS 'Logs modification attempts and prevents UPDATE/DELETE on immutable audit tables.';
