-- Add Immutability Triggers to Core Audit Tables
-- This migration adds database-level immutability enforcement to the main audit tables
-- Run on BOTH landlord database AND tenant databases

-- =============================================================================
-- CORE AUDIT TABLES IMMUTABILITY ENFORCEMENT
-- =============================================================================
-- These are the most critical audit tables that were missing triggers

-- Apply to Main Audit Logs Table
DROP TRIGGER IF EXISTS prevent_audit_log_modification ON audit_logs;
CREATE TRIGGER prevent_audit_log_modification
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

COMMENT ON TRIGGER prevent_audit_log_modification ON audit_logs IS
    'Prevents modification of audit_logs records. All audit records are immutable for compliance.';

-- Apply to Unit Consumption Logs
DROP TRIGGER IF EXISTS prevent_unit_consumption_modification ON unit_consumption_logs;
CREATE TRIGGER prevent_unit_consumption_modification
    BEFORE UPDATE OR DELETE ON unit_consumption_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

COMMENT ON TRIGGER prevent_unit_consumption_modification ON unit_consumption_logs IS
    'Prevents modification of unit consumption records. Critical for billing accuracy and audit compliance.';

-- Apply to Unit Adjustment Logs
DROP TRIGGER IF EXISTS prevent_unit_adjustment_modification ON unit_adjustment_logs;
CREATE TRIGGER prevent_unit_adjustment_modification
    BEFORE UPDATE OR DELETE ON unit_adjustment_logs
    FOR EACH ROW
    EXECUTE FUNCTION log_and_prevent_audit_modification();

COMMENT ON TRIGGER prevent_unit_adjustment_modification ON unit_adjustment_logs IS
    'Prevents modification of unit adjustment records. Ensures admin actions are permanently logged.';

-- =============================================================================
-- VERIFICATION QUERY
-- =============================================================================
-- Run this to verify triggers are applied:
-- SELECT trigger_name, event_manipulation, event_object_table
-- FROM information_schema.triggers
-- WHERE trigger_name LIKE 'prevent_%_modification'
-- ORDER BY event_object_table;

-- =============================================================================
-- ROLLBACK (Emergency Only - Not Recommended)
-- =============================================================================
-- Only use if you need to temporarily disable immutability for data migration
-- DROP TRIGGER IF EXISTS prevent_audit_log_modification ON audit_logs;
-- DROP TRIGGER IF EXISTS prevent_unit_consumption_modification ON unit_consumption_logs;
-- DROP TRIGGER IF EXISTS prevent_unit_adjustment_modification ON unit_adjustment_logs;
