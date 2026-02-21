-- Add nice_to_have_comments column to both tables
ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT '[]'::jsonb;
ALTER TABLE job_description_versions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT '[]'::jsonb;
