-- Feature-Level Unit Deduction Recording Migration
-- Adds audit_log_id column to unit_consumption_logs for audit entry association

-- Add audit_log_id column to link deduction records to audit entries
ALTER TABLE unit_consumption_logs
ADD COLUMN IF NOT EXISTS audit_log_id UUID;

-- Add comment for documentation
COMMENT ON COLUMN unit_consumption_logs.audit_log_id IS 'Feature-Level Unit Deduction Recording: Links deduction record to corresponding audit_logs entry';

-- Create index for efficient lookups by audit_log_id
CREATE INDEX IF NOT EXISTS ix_consumption_audit_log ON unit_consumption_logs(audit_log_id)
WHERE audit_log_id IS NOT NULL;
