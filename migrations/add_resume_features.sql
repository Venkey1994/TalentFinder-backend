-- Migration: Add Resume Features
-- Run this on TENANT databases
-- Based on RESUME_FEATURES_IMPLEMENTATION.md

-- Enable pgvector extension (run as superuser if needed)
-- CREATE EXTENSION IF NOT EXISTS vector;

-- Add new columns to resumes table
ALTER TABLE resumes
ADD COLUMN IF NOT EXISTS professional_summary TEXT,
ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS experience JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS embedding JSONB,
ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE;

-- Update status column to allow new values
-- ALTER TABLE resumes ALTER COLUMN status TYPE VARCHAR(20);

-- Add index for embedding search (when using pgvector)
-- CREATE INDEX IF NOT EXISTS idx_resumes_embedding ON resumes USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- Update AI Talent Match Sessions table
ALTER TABLE ai_talent_match_sessions
ADD COLUMN IF NOT EXISTS search_query TEXT,
ADD COLUMN IF NOT EXISTS min_similarity DECIMAL(3,2) DEFAULT 0.5,
ADD COLUMN IF NOT EXISTS max_results INTEGER DEFAULT 50,
ADD COLUMN IF NOT EXISTS shortlisted INTEGER DEFAULT 0,
ADD COLUMN IF NOT EXISTS rejected INTEGER DEFAULT 0,
ADD COLUMN IF NOT EXISTS error_message TEXT;

-- Rename user_id to run_by if exists (for tenant DB compatibility)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'ai_talent_match_sessions' AND column_name = 'user_id') THEN
        ALTER TABLE ai_talent_match_sessions RENAME COLUMN user_id TO run_by;
    END IF;
END $$;

-- Drop tenant_id foreign key if exists (for multi-db architecture)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.table_constraints
               WHERE constraint_name = 'ai_talent_match_sessions_tenant_id_fkey') THEN
        ALTER TABLE ai_talent_match_sessions DROP CONSTRAINT ai_talent_match_sessions_tenant_id_fkey;
    END IF;
END $$;

-- Update AI Talent Match Results table
ALTER TABLE ai_talent_match_results
ADD COLUMN IF NOT EXISTS ai_score DECIMAL(5,2),
ADD COLUMN IF NOT EXISTS final_score DECIMAL(5,2),
ADD COLUMN IF NOT EXISTS match_reasons JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS concerns JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS recommendation TEXT,
ADD COLUMN IF NOT EXISTS candidate_name VARCHAR(255),
ADD COLUMN IF NOT EXISTS candidate_title VARCHAR(255),
ADD COLUMN IF NOT EXISTS candidate_skills JSONB,
ADD COLUMN IF NOT EXISTS experience_years DECIMAL(4,1),
ADD COLUMN IF NOT EXISTS status VARCHAR(20) DEFAULT 'pending',
ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT NOW();

-- Create indexes for better query performance
CREATE INDEX IF NOT EXISTS idx_resumes_tenant_active ON resumes(tenant_id, is_active);
CREATE INDEX IF NOT EXISTS idx_resumes_status ON resumes(status);
CREATE INDEX IF NOT EXISTS idx_resumes_skills ON resumes USING gin(skills);
CREATE INDEX IF NOT EXISTS idx_resumes_experience ON resumes(experience_years);

CREATE INDEX IF NOT EXISTS idx_match_sessions_tenant ON ai_talent_match_sessions(tenant_id);
CREATE INDEX IF NOT EXISTS idx_match_sessions_jd ON ai_talent_match_sessions(jd_id);
CREATE INDEX IF NOT EXISTS idx_match_sessions_status ON ai_talent_match_sessions(status);

CREATE INDEX IF NOT EXISTS idx_match_results_session ON ai_talent_match_results(session_id);
CREATE INDEX IF NOT EXISTS idx_match_results_resume ON ai_talent_match_results(resume_id);
CREATE INDEX IF NOT EXISTS idx_match_results_status ON ai_talent_match_results(status);

-- Grant necessary permissions
-- GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO talentflow;

COMMENT ON COLUMN resumes.embedding IS 'Vector embedding for similarity search (1536 dimensions for text-embedding-3-large). Stored as JSONB until pgvector is set up.';
COMMENT ON COLUMN resumes.professional_summary IS 'AI-extracted professional summary from resume';
COMMENT ON COLUMN resumes.technical_skills IS 'AI-extracted technical/hard skills';
COMMENT ON COLUMN resumes.soft_skills IS 'AI-extracted soft skills';
COMMENT ON COLUMN resumes.experience IS 'AI-extracted work experience history';
COMMENT ON COLUMN ai_talent_match_results.ai_score IS 'AI evaluation score 0-100 from Gemini';
COMMENT ON COLUMN ai_talent_match_results.final_score IS 'Weighted final score: 40% similarity + 60% AI score';
