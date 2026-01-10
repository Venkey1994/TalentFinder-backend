-- Resume Scoring Usage Logging Migration
-- Adds overall_score column to unit_consumption_logs for scoring result tracking

-- Add overall_score column to store scoring result
ALTER TABLE unit_consumption_logs
ADD COLUMN IF NOT EXISTS overall_score NUMERIC(5, 2);

-- Add comment for documentation
COMMENT ON COLUMN unit_consumption_logs.overall_score IS 'Resume Scoring Usage Logging: Stores the overall score (0-100) for RS unit type consumption';

-- Create index for filtering by score in reporting
CREATE INDEX IF NOT EXISTS ix_consumption_score ON unit_consumption_logs(overall_score)
WHERE unit_type = 'RS' AND overall_score IS NOT NULL;

-- Backfill existing RS records with scores from resume_scores table (optional)
-- This updates existing consumption logs with their corresponding scores
-- Run this manually if historical data alignment is needed:
--
-- UPDATE unit_consumption_logs ucl
-- SET overall_score = rs.overall_score
-- FROM resume_scores rs
-- WHERE ucl.entity_id = rs.resume_id
--   AND ucl.job_description_id = rs.job_description_id
--   AND ucl.unit_type = 'RS'
--   AND ucl.status = 'SUCCESS'
--   AND ucl.overall_score IS NULL;
