-- Immutable Audit Record Enforcement Migration - LANDLORD DATABASE
-- This migration adds database-level triggers to prevent UPDATE/DELETE on audit tables
-- Run on LANDLORD database only

-- =============================================================================
-- IMMUTABILITY ENFORCEMENT FUNCTION
-- =============================================================================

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
-- AUDIT MODIFICATION ATTEMPT LOGGING
-- =============================================================================

CREATE TABLE IF NOT EXISTS audit_modification_attempts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    table_name VARCHAR(100) NOT NULL,
    operation VARCHAR(20) NOT NULL,
    record_id UUID,
    attempted_by VARCHAR(255),
    attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    client_ip VARCHAR(50),
    details JSONB DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS ix_audit_mod_attempts_table ON audit_modification_attempts(table_name, attempted_at);
CREATE INDEX IF NOT EXISTS ix_audit_mod_attempts_date ON audit_modification_attempts(attempted_at);

CREATE OR REPLACE FUNCTION log_and_prevent_audit_modification()
RETURNS TRIGGER AS $$
DECLARE
    record_uuid UUID;
    attempt_details JSONB;
BEGIN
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

    INSERT INTO audit_modification_attempts (table_name, operation, record_id, attempted_at, details)
    VALUES (TG_TABLE_NAME, TG_OP, record_uuid, CURRENT_TIMESTAMP, attempt_details);

    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: UPDATE operations are not permitted on immutable audit table %. Record ID: %. This attempt has been logged.', TG_TABLE_NAME, record_uuid;
    ELSIF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'IMMUTABILITY_VIOLATION: DELETE operations are not permitted on immutable audit table %. Record ID: %. This attempt has been logged.', TG_TABLE_NAME, record_uuid;
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- =============================================================================
-- APPLY TRIGGERS TO AGREEMENT AUDIT TABLES (Landlord Database)
-- =============================================================================

-- Tenant Agreement Logs - Immutable
DROP TRIGGER IF EXISTS prevent_agreement_log_modification ON tenant_agreement_logs;
CREATE TRIGGER prevent_agreement_log_modification
    BEFORE UPDATE OR DELETE ON tenant_agreement_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- Agreement Audit Logs - Immutable
DROP TRIGGER IF EXISTS prevent_agreement_audit_modification ON agreement_audit_logs;
CREATE TRIGGER prevent_agreement_audit_modification
    BEFORE UPDATE OR DELETE ON agreement_audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

-- =============================================================================
-- AUDIT CORRECTION RECORDS TABLE (Landlord)
-- =============================================================================

CREATE TABLE IF NOT EXISTS audit_corrections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    original_table VARCHAR(100) NOT NULL,
    original_record_id UUID NOT NULL,
    correction_type VARCHAR(50) NOT NULL,
    correction_reason TEXT NOT NULL,
    field_corrected VARCHAR(100),
    original_value TEXT,
    corrected_value TEXT,
    correction_data JSONB DEFAULT '{}',
    corrected_by_id UUID,
    corrected_by_email VARCHAR(255) NOT NULL,
    corrected_by_name VARCHAR(255),
    corrected_by_role VARCHAR(50),
    ip_address VARCHAR(50),
    user_agent TEXT,
    requires_approval BOOLEAN DEFAULT FALSE,
    approved_by_id UUID,
    approved_by_email VARCHAR(255),
    approved_at TIMESTAMP,
    approval_notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

DROP TRIGGER IF EXISTS prevent_audit_correction_modification ON audit_corrections;
CREATE TRIGGER prevent_audit_correction_modification
    BEFORE UPDATE OR DELETE ON audit_corrections
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

CREATE INDEX IF NOT EXISTS ix_audit_corrections_original ON audit_corrections(original_table, original_record_id);
CREATE INDEX IF NOT EXISTS ix_audit_corrections_date ON audit_corrections(created_at);

-- =============================================================================
-- COMPLIANCE METADATA TABLE (Landlord)
-- =============================================================================

CREATE TABLE IF NOT EXISTS compliance_metadata (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    record_table VARCHAR(100) NOT NULL,
    record_id UUID NOT NULL,
    gdpr_applicable BOOLEAN DEFAULT FALSE,
    dpdp_applicable BOOLEAN DEFAULT FALSE,
    ccpa_applicable BOOLEAN DEFAULT FALSE,
    hipaa_applicable BOOLEAN DEFAULT FALSE,
    data_subject_email VARCHAR(255),
    data_subject_type VARCHAR(50),
    retention_period_days INTEGER DEFAULT 2555,
    retention_expires_at TIMESTAMP,
    retention_hold BOOLEAN DEFAULT FALSE,
    retention_hold_reason TEXT,
    last_exported_at TIMESTAMP,
    export_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

DROP TRIGGER IF EXISTS prevent_compliance_metadata_modification ON compliance_metadata;
CREATE TRIGGER prevent_compliance_metadata_modification
    BEFORE UPDATE OR DELETE ON compliance_metadata
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

CREATE INDEX IF NOT EXISTS ix_compliance_meta_record ON compliance_metadata(record_table, record_id);
CREATE INDEX IF NOT EXISTS ix_compliance_meta_subject ON compliance_metadata(data_subject_email);
