-- JD16: JD Version History Migration
-- Run this migration to add version history support for Job Descriptions

-- Add missing columns to job_descriptions table if they don't exist
DO $$
BEGIN
    -- Add must_have_comments column
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'job_descriptions' AND column_name = 'must_have_comments'
    ) THEN
        ALTER TABLE job_descriptions ADD COLUMN must_have_comments JSONB DEFAULT '[]';
    END IF;

    -- Add creation_stage column
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'job_descriptions' AND column_name = 'creation_stage'
    ) THEN
        ALTER TABLE job_descriptions ADD COLUMN creation_stage VARCHAR(20) DEFAULT 'create';
    END IF;
END $$;

-- Create jd_versions table if it doesn't exist
CREATE TABLE IF NOT EXISTS jd_versions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    -- Version Info
    version_number INTEGER NOT NULL,
    published_by UUID NOT NULL REFERENCES users(id),
    published_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Snapshot of all JD fields at time of publish
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    department VARCHAR(100),
    location VARCHAR(255),
    employment_type VARCHAR(50),
    remote_type VARCHAR(50),

    -- Skills and Requirements
    must_have_skills JSONB DEFAULT '[]',
    nice_to_have_skills JSONB DEFAULT '[]',
    education_requirements JSONB DEFAULT '{}',
    certifications JSONB DEFAULT '[]',
    experience_min INTEGER,
    experience_max INTEGER,
    domain_keywords JSONB DEFAULT '[]',
    job_level VARCHAR(50),
    industry_type VARCHAR(100),

    -- Salary
    salary_min DECIMAL(12,2),
    salary_max DECIMAL(12,2),
    salary_currency VARCHAR(10) DEFAULT 'USD',
    compensation_type VARCHAR(20),

    -- Additional
    assessment_guidance TEXT,
    internal_comments TEXT,
    must_have_comments JSONB DEFAULT '[]',
    coding_required BOOLEAN DEFAULT FALSE,
    supported_languages JSONB DEFAULT '[]',
    allow_overqualified BOOLEAN DEFAULT TRUE,

    -- Locations snapshot (stored as JSON)
    locations_snapshot JSONB DEFAULT '[]',

    -- Metadata
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    -- Ensure unique version numbers per JD
    UNIQUE(jd_id, version_number)
);

-- Create indexes for better query performance
CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON jd_versions(jd_id);
CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant ON jd_versions(tenant_id);
CREATE INDEX IF NOT EXISTS idx_jd_versions_published_at ON jd_versions(published_at DESC);

-- Create initial versions for existing published JDs that don't have versions
INSERT INTO jd_versions (
    jd_id, tenant_id, version_number, published_by, published_at,
    title, description, department, location, employment_type, remote_type,
    must_have_skills, nice_to_have_skills, education_requirements, certifications,
    experience_min, experience_max, domain_keywords, job_level, industry_type,
    salary_min, salary_max, salary_currency, compensation_type,
    assessment_guidance, internal_comments, must_have_comments,
    coding_required, supported_languages, allow_overqualified,
    locations_snapshot
)
SELECT
    jd.id, jd.tenant_id, 1, jd.created_by, COALESCE(jd.published_at, jd.created_at),
    jd.title, jd.description, jd.department, jd.location, jd.employment_type, jd.remote_type,
    jd.must_have_skills, jd.nice_to_have_skills, jd.education_requirements, jd.certifications,
    jd.experience_min, jd.experience_max, jd.domain_keywords, jd.job_level, jd.industry_type,
    jd.salary_min, jd.salary_max, jd.salary_currency, jd.compensation_type,
    jd.assessment_guidance, jd.internal_comments, COALESCE(jd.must_have_comments, '[]'),
    jd.coding_required, jd.supported_languages, jd.allow_overqualified,
    '[]'::jsonb
FROM job_descriptions jd
WHERE jd.status = 'published'
  AND NOT EXISTS (
    SELECT 1 FROM jd_versions v WHERE v.jd_id = jd.id
  );

-- Log migration success
DO $$
BEGIN
    RAISE NOTICE 'JD16: JD Version History migration completed successfully';
END $$;
