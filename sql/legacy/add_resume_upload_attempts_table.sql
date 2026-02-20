-- Migration: Create resume_upload_attempts table
-- Date: 2026-01-05
-- Feature: Resume Upload File Rule Enforcement - Audit Logging (AC7)

CREATE TABLE IF NOT EXISTS resume_upload_attempts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    user_id UUID NOT NULL,
    user_email VARCHAR(255),
    user_name VARCHAR(255),
    upload_type VARCHAR(20) NOT NULL,
    batch_id UUID,
    file_name VARCHAR(255) NOT NULL,
    file_size INTEGER NOT NULL,
    file_type VARCHAR(20),
    content_type VARCHAR(100),
    validation_status VARCHAR(30) NOT NULL,
    rejection_reason TEXT,
    validation_details JSONB,
    resume_id UUID,
    ip_address VARCHAR(50),
    user_agent VARCHAR(500),
    tenant_status VARCHAR(20),
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_resume_upload_attempts_tenant_id ON resume_upload_attempts (tenant_id);
CREATE INDEX IF NOT EXISTS ix_resume_upload_attempts_user_id ON resume_upload_attempts (user_id);
CREATE INDEX IF NOT EXISTS ix_resume_upload_attempts_created_at ON resume_upload_attempts (created_at);
