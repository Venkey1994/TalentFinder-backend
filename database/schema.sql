-- TalentFlow PostgreSQL Schema
-- Database: configured via DATABASE_NAME env var
-- Host: configured via DATABASE_HOST env var
-- User: configured via DATABASE_USER env var
-- Password: configured via DATABASE_PASSWORD env var

-- Enable UUID extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";  -- For pgvector (embeddings)

-- =====================================================
-- TENANT & USER MANAGEMENT
-- =====================================================

-- Tenants (Companies)
CREATE TABLE tenants (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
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
CREATE TABLE plans (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(100) NOT NULL,
    description TEXT,
    resume_upload_limit INTEGER NOT NULL DEFAULT 100,
    resume_scoring_limit INTEGER NOT NULL DEFAULT 50,
    assessment_limit INTEGER NOT NULL DEFAULT 20,
    ai_interview_limit INTEGER DEFAULT NULL, -- NULL = unlimited
    job_posting_limit INTEGER NOT NULL DEFAULT 10,
    storage_limit_gb DECIMAL(10,2) NOT NULL DEFAULT 5.0,
    max_file_size_mb INTEGER NOT NULL DEFAULT 10,
    virus_scan_enabled BOOLEAN DEFAULT TRUE,
    price_monthly DECIMAL(10,2),
    price_yearly DECIMAL(10,2),
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Tenant Subscriptions
CREATE TABLE subscriptions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plan_id UUID NOT NULL REFERENCES plans(id),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'suspended', 'cancelled')),
    start_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    end_date TIMESTAMP,
    renewal_date TIMESTAMP,
    -- Current usage
    resume_uploads_used INTEGER DEFAULT 0,
    resume_scoring_used INTEGER DEFAULT 0,
    assessments_used INTEGER DEFAULT 0,
    ai_interviews_used INTEGER DEFAULT 0,
    job_postings_used INTEGER DEFAULT 0,
    storage_used_mb DECIMAL(10,2) DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- User Roles Enum
CREATE TYPE user_role AS ENUM ('tenant_admin', 'recruiter', 'viewer');

-- Users
CREATE TABLE users (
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
CREATE TABLE user_sessions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(255) NOT NULL,
    refresh_token_hash VARCHAR(255),
    device_info TEXT,
    ip_address VARCHAR(50),
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- JOB DESCRIPTIONS
-- =====================================================

CREATE TYPE jd_status AS ENUM ('draft', 'published', 'archived', 'disabled');
CREATE TYPE job_level AS ENUM ('junior', 'mid', 'senior', 'architect', 'lead', 'manager');
CREATE TYPE creation_method AS ENUM ('manual', 'ai_generated');

-- Job Descriptions
CREATE TABLE job_descriptions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    created_by UUID NOT NULL REFERENCES users(id),

    -- Basic Info
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    department VARCHAR(100),
    location VARCHAR(255),
    employment_type VARCHAR(50), -- full-time, part-time, contract
    remote_type VARCHAR(50), -- remote, hybrid, onsite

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
    compensation_type VARCHAR(20), -- hourly, daily, monthly, yearly

    -- Additional
    assessment_guidance TEXT,
    internal_comments TEXT,
    must_have_comments JSONB DEFAULT '[]', -- JD16: Must-Have Comments for scoring guidance
    coding_required BOOLEAN DEFAULT FALSE,
    supported_languages JSONB DEFAULT '[]', -- for coding assessment
    allow_overqualified BOOLEAN DEFAULT TRUE,

    -- Metadata
    creation_method creation_method DEFAULT 'manual',
    status jd_status DEFAULT 'draft',
    creation_stage VARCHAR(20) DEFAULT 'create', -- JD draft stage: create, extract, review
    published_at TIMESTAMP,

    -- Vector embedding for AI Talent Match
    embedding vector(1536),

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- JD Locations (Multiple locations per JD)
CREATE TABLE jd_locations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    location VARCHAR(255) NOT NULL,
    city VARCHAR(100),
    state VARCHAR(100),
    country VARCHAR(100),
    is_primary BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- JD16: JD Version History
-- Stores snapshots of JDs at time of publish for version tracking
CREATE TABLE jd_versions (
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

-- =====================================================
-- RESUMES & FOLDERS
-- =====================================================

CREATE TYPE resume_source AS ENUM ('manual_upload', 'bulk_upload', 'api_import', 'ai_match');

-- User Folders (My Resumes)
CREATE TABLE folders (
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
CREATE TABLE resumes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    uploaded_by UUID NOT NULL REFERENCES users(id),
    folder_id UUID REFERENCES folders(id) ON DELETE SET NULL,

    -- Candidate Info
    candidate_name VARCHAR(255),
    email VARCHAR(255),
    phone VARCHAR(50),
    current_title VARCHAR(255),
    current_company VARCHAR(255),
    previous_company VARCHAR(255),

    -- Parsed Data
    skills JSONB DEFAULT '[]',
    education JSONB DEFAULT '[]',
    experience_years DECIMAL(4,1),
    certifications JSONB DEFAULT '[]',
    "references" JSONB DEFAULT '[]',  -- References (quoted because it's a SQL keyword)
    location VARCHAR(255),
    notice_period VARCHAR(50),

    -- File Info
    file_name VARCHAR(255) NOT NULL,
    file_path TEXT NOT NULL,
    file_size_kb INTEGER,
    file_type VARCHAR(20),

    -- Text & Embedding
    extracted_text TEXT,
    embedding vector(1536),

    -- Metadata
    source resume_source DEFAULT 'manual_upload',
    version INTEGER DEFAULT 1,
    parent_resume_id UUID REFERENCES resumes(id), -- For versioning
    is_duplicate BOOLEAN DEFAULT FALSE,
    duplicate_of UUID REFERENCES resumes(id),

    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Resume Upload Batches (for tracking bulk uploads)
CREATE TABLE resume_upload_batches (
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
    source VARCHAR(50), -- my-resumes, internal-db
    status VARCHAR(20) DEFAULT 'processing' CHECK (status IN ('processing', 'completed', 'failed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

-- Upload Batch Items
CREATE TABLE resume_upload_items (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    batch_id UUID NOT NULL REFERENCES resume_upload_batches(id) ON DELETE CASCADE,
    resume_id UUID REFERENCES resumes(id),
    file_name VARCHAR(255) NOT NULL,
    status VARCHAR(20) DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'completed', 'duplicated', 'versioned', 'error')),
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

-- AI Talent Match Sessions
CREATE TABLE ai_talent_match_sessions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id),
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    total_matches INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'processing' CHECK (status IN ('processing', 'completed', 'failed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

-- AI Talent Match Results
CREATE TABLE ai_talent_match_results (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id UUID NOT NULL REFERENCES ai_talent_match_sessions(id) ON DELETE CASCADE,
    resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
    similarity_score DECIMAL(5,4) NOT NULL, -- Cosine similarity 0-1
    rank INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- RESUME SCORING
-- =====================================================

CREATE TYPE match_status AS ENUM ('excellent', 'partial', 'no_match');

-- Resume Scoring Results
CREATE TABLE resume_scores (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
    scored_by UUID NOT NULL REFERENCES users(id),

    -- Scoring Results
    overall_score DECIMAL(5,2), -- 0-100
    match_status match_status NOT NULL,

    -- Detailed Scores
    score_breakdown JSONB DEFAULT '{}', -- Contains all category scores
    ai_summary TEXT,
    strengths JSONB DEFAULT '[]',
    gaps JSONB DEFAULT '[]',

    -- Unit tracking
    unit_consumed BOOLEAN DEFAULT TRUE,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(jd_id, resume_id) -- One score per resume per JD
);

-- Bulk Scoring Jobs
CREATE TABLE bulk_scoring_jobs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    initiated_by UUID NOT NULL REFERENCES users(id),
    total_resumes INTEGER NOT NULL,
    completed INTEGER DEFAULT 0,
    failed INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'queued' CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
    estimated_completion TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

-- Bulk Scoring Job Items
CREATE TABLE bulk_scoring_items (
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

CREATE TYPE assessment_status AS ENUM ('draft', 'published', 'closed', 'archived');

-- Assessment Definitions
CREATE TABLE assessments (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    created_by UUID NOT NULL REFERENCES users(id),

    title VARCHAR(255) NOT NULL,
    description TEXT,

    -- Duration is FIXED at 30 minutes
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
    coding_languages JSONB DEFAULT '[]', -- Supported: java, python, c, cpp, php, etc.

    -- Metadata
    status assessment_status DEFAULT 'draft',
    published_at TIMESTAMP,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    -- Constraint: percentages must sum to 100
    CONSTRAINT valid_percentages CHECK (
        (CASE WHEN hr_enabled THEN hr_percentage ELSE 0 END +
         CASE WHEN technical_enabled THEN technical_percentage ELSE 0 END +
         CASE WHEN coding_enabled THEN coding_percentage ELSE 0 END) = 100
    )
);

-- Assessment Invitations
CREATE TYPE invitation_status AS ENUM ('pending', 'sent', 'opened', 'started', 'completed', 'expired', 'abandoned');

CREATE TABLE assessment_invitations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    invited_by UUID NOT NULL REFERENCES users(id),

    -- Candidate Info
    candidate_name VARCHAR(255) NOT NULL,
    candidate_email VARCHAR(255) NOT NULL,
    resume_id UUID REFERENCES resumes(id),

    -- Invitation
    invitation_token UUID DEFAULT uuid_generate_v4(),
    invitation_link TEXT,
    status invitation_status DEFAULT 'pending',

    -- Timestamps
    sent_at TIMESTAMP,
    opened_at TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    expires_at TIMESTAMP,

    -- Consent
    consent_accepted BOOLEAN DEFAULT FALSE,
    consent_accepted_at TIMESTAMP,
    consent_ip VARCHAR(50),

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Assessment Attempts (Actual Test Sessions)
CREATE TABLE assessment_attempts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    invitation_id UUID NOT NULL REFERENCES assessment_invitations(id) ON DELETE CASCADE,
    assessment_id UUID NOT NULL REFERENCES assessments(id),

    -- Generated Questions (AI generates at start)
    questions JSONB DEFAULT '[]',

    -- Answers
    answers JSONB DEFAULT '[]',

    -- Progress
    current_section VARCHAR(20), -- hr, technical, coding
    current_question INTEGER DEFAULT 0,
    auto_saved_at TIMESTAMP,

    -- Timing
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    time_spent_seconds INTEGER,

    -- Results
    hr_score DECIMAL(5,2),
    technical_score DECIMAL(5,2),
    coding_score DECIMAL(5,2),
    overall_score DECIMAL(5,2),
    passed BOOLEAN,

    -- AI Evaluation
    ai_evaluation JSONB DEFAULT '{}',

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Assessment Questions (Generated per attempt)
CREATE TYPE question_type AS ENUM ('mcq', 'text', 'coding');

CREATE TABLE assessment_questions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    attempt_id UUID NOT NULL REFERENCES assessment_attempts(id) ON DELETE CASCADE,
    section VARCHAR(20) NOT NULL, -- hr, technical, coding
    question_type question_type NOT NULL,
    sequence INTEGER NOT NULL,

    question_text TEXT NOT NULL,
    options JSONB, -- For MCQ
    correct_answer TEXT, -- For MCQ
    coding_language VARCHAR(20), -- For coding questions
    coding_starter_code TEXT,
    test_cases JSONB,

    -- Candidate Response
    candidate_answer TEXT,
    code_output TEXT,

    -- Scoring
    score DECIMAL(4,2), -- 0-10
    ai_feedback TEXT,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- AUDIT & LOGGING
-- =====================================================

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

CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id),
    action audit_action NOT NULL,

    -- Related entities
    entity_type VARCHAR(50),
    entity_id UUID,

    -- Details
    details JSONB DEFAULT '{}',
    ip_address VARCHAR(50),
    user_agent TEXT,

    -- Unit consumption
    units_consumed INTEGER DEFAULT 0,
    unit_type VARCHAR(50), -- resume_scoring, assessment

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =====================================================
-- INDEXES
-- =====================================================

-- Tenants
CREATE INDEX idx_tenants_email ON tenants(email);

-- Users
CREATE INDEX idx_users_tenant ON users(tenant_id);
CREATE INDEX idx_users_email ON users(email);

-- JD
CREATE INDEX idx_jd_tenant ON job_descriptions(tenant_id);
CREATE INDEX idx_jd_status ON job_descriptions(status);
CREATE INDEX idx_jd_created_by ON job_descriptions(created_by);
CREATE INDEX idx_jd_locations_jd_id ON jd_locations(jd_id);

-- JD Versions (JD16: Version History)
CREATE INDEX idx_jd_versions_jd_id ON jd_versions(jd_id);
CREATE INDEX idx_jd_versions_tenant ON jd_versions(tenant_id);
CREATE INDEX idx_jd_versions_published_at ON jd_versions(published_at DESC);

-- Resumes
CREATE INDEX idx_resumes_tenant ON resumes(tenant_id);
CREATE INDEX idx_resumes_folder ON resumes(folder_id);
CREATE INDEX idx_resumes_uploaded_by ON resumes(uploaded_by);
CREATE INDEX idx_resumes_email ON resumes(email);
CREATE INDEX idx_resumes_phone ON resumes(phone);

-- Vector indexes for similarity search
CREATE INDEX idx_jd_embedding ON job_descriptions USING ivfflat (embedding vector_cosine_ops);
CREATE INDEX idx_resume_embedding ON resumes USING ivfflat (embedding vector_cosine_ops);

-- Scores
CREATE INDEX idx_scores_jd ON resume_scores(jd_id);
CREATE INDEX idx_scores_resume ON resume_scores(resume_id);
CREATE INDEX idx_scores_status ON resume_scores(match_status);

-- Assessments
CREATE INDEX idx_assessments_tenant ON assessments(tenant_id);
CREATE INDEX idx_assessments_jd ON assessments(jd_id);
CREATE INDEX idx_invitations_assessment ON assessment_invitations(assessment_id);
CREATE INDEX idx_invitations_email ON assessment_invitations(candidate_email);
CREATE INDEX idx_invitations_token ON assessment_invitations(invitation_token);

-- Audit
CREATE INDEX idx_audit_tenant ON audit_logs(tenant_id);
CREATE INDEX idx_audit_user ON audit_logs(user_id);
CREATE INDEX idx_audit_action ON audit_logs(action);
CREATE INDEX idx_audit_created ON audit_logs(created_at);

-- =====================================================
-- TRIGGERS
-- =====================================================

-- Update timestamp trigger function
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Apply to tables
CREATE TRIGGER update_tenants_updated_at BEFORE UPDATE ON tenants FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER update_subscriptions_updated_at BEFORE UPDATE ON subscriptions FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER update_users_updated_at BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER update_jd_updated_at BEFORE UPDATE ON job_descriptions FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER update_folders_updated_at BEFORE UPDATE ON folders FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER update_resumes_updated_at BEFORE UPDATE ON resumes FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER update_assessments_updated_at BEFORE UPDATE ON assessments FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- =====================================================
-- INITIAL DATA
-- =====================================================

-- Insert default plan
INSERT INTO plans (name, description, resume_upload_limit, resume_scoring_limit, assessment_limit, job_posting_limit, storage_limit_gb)
VALUES
    ('Starter', 'Perfect for small teams', 100, 50, 20, 5, 5),
    ('Professional', 'For growing businesses', 500, 200, 100, 25, 25),
    ('Enterprise', 'Unlimited power', 10000, 5000, 2000, 100, 100);
