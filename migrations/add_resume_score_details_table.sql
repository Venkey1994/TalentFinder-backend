-- Migration: Add resume_score_details table for detailed criterion-level scoring
-- This table stores the 10-criteria breakdown (like DevRMS ApplicationScore)
--
-- Run this in each tenant schema (tenant_xxx)

CREATE TABLE IF NOT EXISTS resume_score_details (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resume_score_id UUID NOT NULL REFERENCES resume_scores(id) ON DELETE CASCADE,

    -- Criterion Information
    criterion_name VARCHAR(100) NOT NULL,  -- e.g., "Job Title Match", "Must Have Skills"
    criterion_type VARCHAR(20) NOT NULL,   -- "essential" or "preferred"

    -- Scoring (0-10 scale like DevRMS)
    score DECIMAL(4, 2) NOT NULL,          -- 0.00 to 10.00
    eligible BOOLEAN DEFAULT FALSE,         -- True if score >= 7

    -- AI Reasoning
    reasoning TEXT,                         -- AI-generated explanation for the score

    -- Additional metadata (JSON for flexibility)
    evidence JSONB DEFAULT '{}',            -- Specific evidence from resume
    skill_breakdown JSONB DEFAULT '{}',     -- Detailed skill-by-skill scores

    created_at TIMESTAMP DEFAULT NOW(),

    CONSTRAINT resume_score_details_resume_score_fkey
        FOREIGN KEY (resume_score_id)
        REFERENCES resume_scores(id)
        ON DELETE CASCADE
);

-- Create index for faster queries
CREATE INDEX IF NOT EXISTS idx_resume_score_details_score_id
    ON resume_score_details(resume_score_id);

CREATE INDEX IF NOT EXISTS idx_resume_score_details_criterion_type
    ON resume_score_details(criterion_type);

-- Comments
COMMENT ON TABLE resume_score_details IS 'Detailed scoring breakdown for each evaluation criterion (DevRMS 10-criteria system)';
COMMENT ON COLUMN resume_score_details.criterion_name IS 'Name of evaluation criterion (e.g., Job Title Match, Must Have Skills)';
COMMENT ON COLUMN resume_score_details.criterion_type IS 'Type: essential (must-have) or preferred (nice-to-have)';
COMMENT ON COLUMN resume_score_details.score IS 'Score 0-10, where 7+ is passing/eligible';
COMMENT ON COLUMN resume_score_details.eligible IS 'True if score >= 7 (passing threshold)';
COMMENT ON COLUMN resume_score_details.reasoning IS 'AI-generated explanation for the score';
COMMENT ON COLUMN resume_score_details.evidence IS 'JSON with specific evidence from resume (e.g., years of experience, certifications)';
COMMENT ON COLUMN resume_score_details.skill_breakdown IS 'JSON with skill-by-skill scores for skills criteria';
