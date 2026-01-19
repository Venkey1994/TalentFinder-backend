-- Migration: Add job_id column to job_descriptions table
-- This column stores a human-readable Job ID (auto-generated like JD-001, JD-002)

ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS job_id VARCHAR(20);
CREATE INDEX IF NOT EXISTS ix_job_descriptions_job_id ON job_descriptions(job_id);
