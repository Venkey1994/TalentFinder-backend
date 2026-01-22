-- Migration: Add Additional Resume Sections
-- Run this on TENANT databases
-- Adds support for: projects, publications, awards, hobbies, references,
-- volunteer_experience, achievements, social links, and additional content

-- Add new columns to resumes table for comprehensive resume parsing
ALTER TABLE resumes
ADD COLUMN IF NOT EXISTS projects JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS publications JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS awards JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS hobbies JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS "references" JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS volunteer_experience JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS achievements JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS linkedin_url VARCHAR(500),
ADD COLUMN IF NOT EXISTS github_url VARCHAR(500),
ADD COLUMN IF NOT EXISTS portfolio_url VARCHAR(500),
ADD COLUMN IF NOT EXISTS objective TEXT,
ADD COLUMN IF NOT EXISTS additional_info TEXT;

-- Add GIN indexes for JSONB columns for faster search
CREATE INDEX IF NOT EXISTS idx_resumes_projects ON resumes USING gin(projects);
CREATE INDEX IF NOT EXISTS idx_resumes_awards ON resumes USING gin(awards);
CREATE INDEX IF NOT EXISTS idx_resumes_achievements ON resumes USING gin(achievements);

-- Comments for documentation
COMMENT ON COLUMN resumes.projects IS 'AI-extracted projects: [{name, description, technologies, url, duration}]';
COMMENT ON COLUMN resumes.publications IS 'AI-extracted publications: [{title, journal, date, url, description}]';
COMMENT ON COLUMN resumes.awards IS 'AI-extracted awards: [{name, issuer, date, description}]';
COMMENT ON COLUMN resumes.hobbies IS 'AI-extracted hobbies/interests list';
COMMENT ON COLUMN resumes."references" IS 'AI-extracted references: [{name, title, company, contact}]';
COMMENT ON COLUMN resumes.volunteer_experience IS 'AI-extracted volunteer work: [{role, organization, duration, description}]';
COMMENT ON COLUMN resumes.achievements IS 'AI-extracted standalone achievements list';
COMMENT ON COLUMN resumes.linkedin_url IS 'LinkedIn profile URL extracted from resume';
COMMENT ON COLUMN resumes.github_url IS 'GitHub profile URL extracted from resume';
COMMENT ON COLUMN resumes.portfolio_url IS 'Portfolio/website URL extracted from resume';
COMMENT ON COLUMN resumes.objective IS 'Career objective if separate from professional summary';
COMMENT ON COLUMN resumes.additional_info IS 'Any other content not fitting standard categories';
