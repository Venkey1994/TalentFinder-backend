-- Migration: Add assessment exit time tracking
-- Purpose: Track when candidates exit/abandon assessments before completion
-- Date: 2026-02-06

-- Add exited_at column to assessment_attempts table
ALTER TABLE assessment_attempts
ADD COLUMN IF NOT EXISTS exited_at TIMESTAMP WITH TIME ZONE;

-- Add comment for documentation
COMMENT ON COLUMN assessment_attempts.exited_at IS
'Timestamp when candidate exited/abandoned the assessment before completion. NULL if assessment was completed normally.';

-- Create index for querying abandoned assessments
CREATE INDEX IF NOT EXISTS ix_assessment_attempts_exited_at
ON assessment_attempts(exited_at)
WHERE exited_at IS NOT NULL;

-- Create index for finding active/abandoned attempts
CREATE INDEX IF NOT EXISTS ix_assessment_attempts_status
ON assessment_attempts(started_at, completed_at, exited_at);
