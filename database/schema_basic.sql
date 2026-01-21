-- TalentFlow PostgreSQL Schema (Without pgvector)
-- Database: configured via DATABASE_NAME env var
-- Host: configured via DATABASE_HOST env var
-- User: configured via DATABASE_USER env var
-- Password: configured via DATABASE_PASSWORD env var

-- Enable UUID extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- Note: pgvector extension requires server installation
-- Run: apt install postgresql-17-pgvector (on PostgreSQL server)
-- CREATE EXTENSION IF NOT EXISTS "vector";

-- =====================================================
-- TENANT & USER MANAGEMENT
-- =====================================================

-- Tenants (Companies)
CREATE TABLE IF NOT EXISTS tenants (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    domain VARCHAR(255),
    phone VARCHAR(50),
    company_size VARCHAR(50),
    industry VARCHAR(100),
    logo_url TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    registration_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Subscription Plans
CREATE TABLE IF NOT EXISTS plans (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(100) NOT NULL,
    description TEXT,
    resume_upload_limit INTEGER NOT NULL DEFAULT 100,
    resume_scoring_units INTEGER NOT NULL DEFAULT 50,
    assessment_units INTEGER NOT NULL DEFAULT 20,
    job_posting_limit INTEGER NOT NULL DEFAULT 10,
    storage_limit_gb DECIMAL(10,2) NOT NULL DEFAULT 5.0,
    max_file_size_mb INTEGER NOT NULL DEFAULT 10,
    price_monthly DECIMAL(10,2),
    price_yearly DECIMAL(10,2),
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Tenant Subscriptions
CREATE TABLE IF NOT EXISTS subscriptions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plan_id UUID NOT NULL REFERENCES plans(id),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'suspended', 'cancelled')),
    start_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    end_date TIMESTAMP,
    renewal_date TIMESTAMP,
    -- Units allocation
    resume_scoring_units INTEGER DEFAULT 0,
    resume_scoring_used INTEGER DEFAULT 0,
    assessment_units INTEGER DEFAULT 0,
    assessment_used INTEGER DEFAULT 0,
    storage_used_mb DECIMAL(10,2) DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- User Roles Enum
DO $$ BEGIN
    CREATE TYPE user_role AS ENUM ('tenant_admin', 'recruiter', 'viewer');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Users
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    email VARCHAR(255) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    name VARCHAR(255) NOT NULL,
    role user_role NOT NULL DEFAULT 'viewer',
    phone VARCHAR(50),
    avatar_url TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    last_login TIMESTAMP,
    -- Permissions
    can_create_jd BOOLEAN DEFAULT FALSE,
    can_manage_jd BOOLEAN DEFAULT FALSE,
    can_upload_resumes BOOLEAN DEFAULT FALSE,
    can_view_resumes BOOLEAN DEFAULT FALSE,
    can_access_internal_db BOOLEAN DEFAULT FALSE,
    can_create_assessments BOOLEAN DEFAULT FALSE,
    can_view_analytics BOOLEAN DEFAULT FALSE,
    can_manage_settings BOOLEAN DEFAULT FALSE,
    can_manage_users BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(tenant_id, email)
);

-- User Sessions (JWT)
CREATE TABLE IF NOT EXISTS user_sessions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    refresh_token TEXT NOT NULL,
    device_info TEXT,
    ip_address VARCHAR(50),
    is_valid BOOLEAN DEFAULT TRUE,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- JOB DESCRIPTIONS
-- =====================================================

DO $$ BEGIN
    CREATE TYPE jd_status AS ENUM ('draft', 'published', 'archived', 'disabled');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE job_level AS ENUM ('junior', 'mid', 'senior', 'architect', 'lead', 'manager');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE creation_method AS ENUM ('manual', 'ai_generated');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Job Descriptions
CREATE TABLE IF NOT EXISTS job_descriptions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    created_by UUID NOT NULL REFERENCES users(id),

    -- Basic Info
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    department VARCHAR(100),
    location VARCHAR(255),
    employment_type VARCHAR(50),
    remote_type VARCHAR(50),

    -- LLM Extracted Parameters
    must_have_skills JSONB DEFAULT '[]',
    nice_to_have_skills JSONB DEFAULT '[]',
    education_requirements JSONB DEFAULT '{}',
    certifications JSONB DEFAULT '[]',
    experience_min INTEGER,
    experience_max INTEGER,
    domain_keywords JSONB DEFAULT '[]',
    job_level job_level,
    industry_type VARCHAR(100),

    -- Salary
    salary_min DECIMAL(12,2),
    salary_max DECIMAL(12,2),
    salary_currency VARCHAR(10) DEFAULT 'USD',
    compensation_type VARCHAR(20),

    -- Additional
    assessment_guidance TEXT,
    internal_comments TEXT,
    coding_required BOOLEAN DEFAULT FALSE,
    supported_languages JSONB DEFAULT '[]',
    allow_overqualified BOOLEAN DEFAULT TRUE,

    -- Metadata
    creation_method creation_method DEFAULT 'manual',
    status jd_status DEFAULT 'draft',
    published_at TIMESTAMP,

    -- Vector embedding for AI Talent Match (nullable without pgvector)
    -- embedding vector(1536),

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- JD Locations
CREATE TABLE IF NOT EXISTS jd_locations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    location VARCHAR(255) NOT NULL,
    city VARCHAR(100),
    state VARCHAR(100),
    country VARCHAR(100),
    is_primary BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- RESUMES & FOLDERS
-- =====================================================

DO $$ BEGIN
    CREATE TYPE resume_source AS ENUM ('manual_upload', 'bulk_upload', 'api_import', 'ai_match');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- User Folders
CREATE TABLE IF NOT EXISTS folders (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    parent_id UUID REFERENCES folders(id) ON DELETE CASCADE,
    resume_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Resumes
CREATE TABLE IF NOT EXISTS resumes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    uploaded_by UUID NOT NULL REFERENCES users(id),
    folder_id UUID REFERENCES folders(id) ON DELETE SET NULL,

    -- Candidate Info
    candidate_name VARCHAR(255),
    candidate_email VARCHAR(255),
    phone VARCHAR(50),
    current_title VARCHAR(255),
    current_company VARCHAR(255),
    previous_company VARCHAR(255),

    -- Parsed Data
    skills JSONB DEFAULT '[]',
    education JSONB DEFAULT '[]',
    experience_years DECIMAL(4,1),
    certifications JSONB DEFAULT '[]',
    location VARCHAR(255),
    notice_period VARCHAR(50),

    -- File Info
    file_name VARCHAR(255) NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER,
    file_type VARCHAR(20),
    file_hash VARCHAR(64),

    -- Text & Embedding
    extracted_text TEXT,
    -- embedding vector(1536),

    -- Metadata
    source resume_source DEFAULT 'manual_upload',
    status VARCHAR(20) DEFAULT 'processing',
    version INTEGER DEFAULT 1,
    parent_resume_id UUID REFERENCES resumes(id),
    is_duplicate BOOLEAN DEFAULT FALSE,
    duplicate_of UUID REFERENCES resumes(id),

    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Resume Upload Batches
CREATE TABLE IF NOT EXISTS resume_upload_batches (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    uploaded_by UUID NOT NULL REFERENCES users(id),
    batch_name VARCHAR(255),
    total_files INTEGER NOT NULL,
    completed INTEGER DEFAULT 0,
    pending INTEGER DEFAULT 0,
    duplicates INTEGER DEFAULT 0,
    versions INTEGER DEFAULT 0,
    errors INTEGER DEFAULT 0,
    source VARCHAR(50),
    status VARCHAR(20) DEFAULT 'processing' CHECK (status IN ('processing', 'completed', 'failed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

-- Upload Batch Items
CREATE TABLE IF NOT EXISTS resume_upload_items (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    batch_id UUID NOT NULL REFERENCES resume_upload_batches(id) ON DELETE CASCADE,
    resume_id UUID REFERENCES resumes(id),
    file_name VARCHAR(255) NOT NULL,
    status VARCHAR(20) DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'completed', 'duplicated', 'versioned', 'discarded', 'error')),
    error_message TEXT,
    candidate_name VARCHAR(255),
    existing_location TEXT,
    version_info TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMP
);

-- =====================================================
-- AI TALENT MATCH
-- =====================================================

CREATE TABLE IF NOT EXISTS ai_talent_match_sessions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_by UUID NOT NULL REFERENCES users(id),
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    total_matches INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'processing' CHECK (status IN ('processing', 'completed', 'failed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_talent_match_results (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id UUID NOT NULL REFERENCES ai_talent_match_sessions(id) ON DELETE CASCADE,
    resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
    similarity_score DECIMAL(5,4) NOT NULL,
    rank INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- RESUME SCORING
-- =====================================================

DO $$ BEGIN
    CREATE TYPE match_status AS ENUM ('excellent', 'good', 'fair', 'poor', 'no_match');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS resume_scores (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,

    -- Scoring Results
    overall_score DECIMAL(5,2),
    match_status match_status NOT NULL,

    -- Detailed Scores
    skill_scores JSONB DEFAULT '{}',
    education_score DECIMAL(5,2),
    experience_score DECIMAL(5,2),
    ai_summary TEXT,
    strengths JSONB DEFAULT '[]',
    gaps JSONB DEFAULT '[]',

    -- Unit tracking
    unit_consumed BOOLEAN DEFAULT TRUE,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(jd_id, resume_id)
);

CREATE TABLE IF NOT EXISTS bulk_scoring_jobs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    initiated_by UUID REFERENCES users(id),
    total_resumes INTEGER NOT NULL,
    completed INTEGER DEFAULT 0,
    failed INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'queued' CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
    estimated_completion TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bulk_scoring_items (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    job_id UUID NOT NULL REFERENCES bulk_scoring_jobs(id) ON DELETE CASCADE,
    resume_id UUID NOT NULL REFERENCES resumes(id),
    score_id UUID REFERENCES resume_scores(id),
    status VARCHAR(20) DEFAULT 'queued' CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMP
);

-- =====================================================
-- ASSESSMENTS
-- =====================================================

DO $$ BEGIN
    CREATE TYPE assessment_status AS ENUM ('draft', 'published', 'closed', 'archived');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS assessments (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    created_by UUID NOT NULL REFERENCES users(id),

    title VARCHAR(255) NOT NULL,
    description TEXT,
    duration_minutes INTEGER DEFAULT 30,

    -- Section Configuration
    hr_enabled BOOLEAN DEFAULT TRUE,
    hr_percentage INTEGER DEFAULT 0,
    hr_topics JSONB DEFAULT '[]',

    technical_enabled BOOLEAN DEFAULT TRUE,
    technical_percentage INTEGER DEFAULT 0,
    technical_topics JSONB DEFAULT '[]',

    coding_enabled BOOLEAN DEFAULT FALSE,
    coding_percentage INTEGER DEFAULT 0,
    coding_topics JSONB DEFAULT '[]',
    coding_languages JSONB DEFAULT '[]',

    -- Metadata
    status assessment_status DEFAULT 'draft',
    published_at TIMESTAMP,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

DO $$ BEGIN
    CREATE TYPE invitation_status AS ENUM ('pending', 'sent', 'opened', 'started', 'completed', 'expired', 'abandoned');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS assessment_invitations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    candidate_name VARCHAR(255) NOT NULL,
    candidate_email VARCHAR(255) NOT NULL,
    resume_id UUID REFERENCES resumes(id),
    invitation_token VARCHAR(255) DEFAULT uuid_generate_v4()::text,
    invitation_link TEXT,
    status invitation_status DEFAULT 'pending',
    sent_at TIMESTAMP,
    opened_at TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    expires_at TIMESTAMP,
    consent_accepted BOOLEAN DEFAULT FALSE,
    consent_accepted_at TIMESTAMP,
    consent_ip VARCHAR(50),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS assessment_attempts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    invitation_id UUID NOT NULL REFERENCES assessment_invitations(id) ON DELETE CASCADE,
    current_section VARCHAR(20),
    current_question INTEGER DEFAULT 0,
    auto_saved_at TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    time_spent_seconds INTEGER,
    hr_score DECIMAL(5,2),
    technical_score DECIMAL(5,2),
    coding_score DECIMAL(5,2),
    total_score DECIMAL(5,2),
    percentage DECIMAL(5,2),
    passed BOOLEAN,
    ai_evaluation JSONB DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

DO $$ BEGIN
    CREATE TYPE question_type AS ENUM ('mcq', 'text', 'code');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS assessment_questions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    attempt_id UUID NOT NULL REFERENCES assessment_attempts(id) ON DELETE CASCADE,
    section VARCHAR(20) NOT NULL,
    question_type question_type NOT NULL,
    sequence INTEGER DEFAULT 0,
    question_text TEXT NOT NULL,
    options JSONB,
    correct_answer TEXT,
    coding_language VARCHAR(20),
    coding_starter_code TEXT,
    test_cases JSONB,
    candidate_answer TEXT,
    code_output TEXT,
    score DECIMAL(4,2),
    max_score DECIMAL(4,2) DEFAULT 10,
    is_correct BOOLEAN,
    ai_feedback TEXT,
    answered_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- AUDIT & LOGGING
-- =====================================================

DO $$ BEGIN
    CREATE TYPE audit_action AS ENUM (
        'login', 'logout',
        'jd_create', 'jd_update', 'jd_publish', 'jd_archive',
        'resume_upload', 'resume_delete', 'resume_version',
        'folder_create', 'folder_delete',
        'scoring_submit', 'scoring_complete',
        'ai_match_run',
        'assessment_create', 'assessment_publish', 'assessment_invite',
        'assessment_start', 'assessment_complete',
        'export_excel', 'export_pdf'
    );
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id),
    action audit_action NOT NULL,
    entity_type VARCHAR(50),
    entity_id UUID,
    details JSONB DEFAULT '{}',
    ip_address VARCHAR(50),
    user_agent TEXT,
    units_consumed INTEGER DEFAULT 0,
    unit_type VARCHAR(50),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- INDEXES
-- =====================================================

CREATE INDEX IF NOT EXISTS idx_tenants_email ON tenants(email);
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users(tenant_id);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_jd_tenant ON job_descriptions(tenant_id);
CREATE INDEX IF NOT EXISTS idx_jd_status ON job_descriptions(status);
CREATE INDEX IF NOT EXISTS idx_jd_created_by ON job_descriptions(created_by);
CREATE INDEX IF NOT EXISTS idx_resumes_tenant ON resumes(tenant_id);
CREATE INDEX IF NOT EXISTS idx_resumes_folder ON resumes(folder_id);
CREATE INDEX IF NOT EXISTS idx_resumes_uploaded_by ON resumes(uploaded_by);
CREATE INDEX IF NOT EXISTS idx_resumes_email ON resumes(candidate_email);
CREATE INDEX IF NOT EXISTS idx_scores_jd ON resume_scores(jd_id);
CREATE INDEX IF NOT EXISTS idx_scores_resume ON resume_scores(resume_id);
CREATE INDEX IF NOT EXISTS idx_scores_status ON resume_scores(match_status);
CREATE INDEX IF NOT EXISTS idx_assessments_tenant ON assessments(tenant_id);
CREATE INDEX IF NOT EXISTS idx_assessments_jd ON assessments(jd_id);
CREATE INDEX IF NOT EXISTS idx_invitations_assessment ON assessment_invitations(assessment_id);
CREATE INDEX IF NOT EXISTS idx_invitations_email ON assessment_invitations(candidate_email);
CREATE INDEX IF NOT EXISTS idx_invitations_token ON assessment_invitations(invitation_token);
CREATE INDEX IF NOT EXISTS idx_audit_tenant ON audit_logs(tenant_id);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_logs(action);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at);

-- =====================================================
-- TRIGGERS
-- =====================================================

CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS update_tenants_updated_at ON tenants;
CREATE TRIGGER update_tenants_updated_at BEFORE UPDATE ON tenants FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS update_subscriptions_updated_at ON subscriptions;
CREATE TRIGGER update_subscriptions_updated_at BEFORE UPDATE ON subscriptions FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS update_users_updated_at ON users;
CREATE TRIGGER update_users_updated_at BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS update_jd_updated_at ON job_descriptions;
CREATE TRIGGER update_jd_updated_at BEFORE UPDATE ON job_descriptions FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS update_folders_updated_at ON folders;
CREATE TRIGGER update_folders_updated_at BEFORE UPDATE ON folders FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS update_resumes_updated_at ON resumes;
CREATE TRIGGER update_resumes_updated_at BEFORE UPDATE ON resumes FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS update_assessments_updated_at ON assessments;
CREATE TRIGGER update_assessments_updated_at BEFORE UPDATE ON assessments FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- =====================================================
-- INITIAL DATA
-- =====================================================

-- Insert default plans
INSERT INTO plans (name, description, resume_scoring_units, assessment_units, job_posting_limit, storage_limit_gb)
VALUES
    ('Free Trial', 'Free trial with limited features', 10, 5, 2, 1),
    ('Starter', 'Perfect for small teams', 50, 20, 5, 5),
    ('Professional', 'For growing businesses', 200, 100, 25, 25),
    ('Enterprise', 'Unlimited power', 5000, 2000, 100, 100)
ON CONFLICT DO NOTHING;

-- Insert demo tenant
INSERT INTO tenants (id, name, email, industry, company_size)
VALUES ('11111111-1111-1111-1111-111111111111', 'Demo Company', 'admin@demo.com', 'Technology', '50-200')
ON CONFLICT (email) DO NOTHING;

-- Insert demo subscription
INSERT INTO subscriptions (tenant_id, plan_id, resume_scoring_units, assessment_units)
SELECT '11111111-1111-1111-1111-111111111111', id, 100, 50
FROM plans WHERE name = 'Professional'
ON CONFLICT DO NOTHING;

-- Insert demo admin user (password: admin123)
INSERT INTO users (
    id, tenant_id, email, password_hash, name, role,
    can_create_jd, can_manage_jd, can_upload_resumes, can_view_resumes,
    can_access_internal_db, can_create_assessments, can_view_analytics,
    can_manage_settings, can_manage_users
)
VALUES (
    '22222222-2222-2222-2222-222222222222',
    '11111111-1111-1111-1111-111111111111',
    'admin@demo.com',
    '$2b$12$LQv3c1yqBWVHxkd0LHAkCOYz6TtxMQJqhN8/X4.V4E9zVX1M9VV3e',
    'Demo Admin',
    'tenant_admin',
    TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE
)
ON CONFLICT (tenant_id, email) DO NOTHING;
