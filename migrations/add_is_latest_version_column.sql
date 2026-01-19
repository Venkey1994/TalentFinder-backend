-- Migration: Add is_latest_version column to resumes table
-- Date: 2026-01-06
-- Description: Adds is_latest_version boolean column for resume versioning support

-- Add column if not exists
ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE;

-- Create index for better query performance
CREATE INDEX IF NOT EXISTS idx_resumes_is_latest_version ON resumes(is_latest_version);
CREATE INDEX IF NOT EXISTS idx_resumes_parent_version ON resumes(parent_resume_id, is_latest_version);
