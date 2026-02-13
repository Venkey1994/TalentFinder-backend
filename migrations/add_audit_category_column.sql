-- Add category column to audit_logs table for existing tenants
-- This migration adds the category column that was missing from the original schema

ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS category VARCHAR(50) NOT NULL DEFAULT 'DATA_ACCESS';

-- Create index on category for better query performance
CREATE INDEX IF NOT EXISTS idx_audit_logs_category ON audit_logs(category);

-- Comment explaining the column
COMMENT ON COLUMN audit_logs.category IS 'Audit category: DATA_ACCESS, AUTHENTICATION, SYSTEM_OPERATIONS, etc.';
