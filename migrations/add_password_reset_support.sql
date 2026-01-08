-- Migration: Add password reset support
-- Date: 2026-01-08
-- Description: Creates email_verifications table (if not exists) with verification_type and creates password_reset_rate_limits table
-- Apply to: talentflow_landlord (main DB) and talentflow_trail (if needed)

-- Create email_verifications table (if it doesn't exist)
CREATE TABLE IF NOT EXISTS email_verifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL,
    otp_code VARCHAR(10) NOT NULL,
    attempts INTEGER DEFAULT 0,
    max_attempts INTEGER DEFAULT 5,
    is_verified BOOLEAN DEFAULT FALSE,
    is_expired BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT NOW(),
    expires_at TIMESTAMP NOT NULL,
    verified_at TIMESTAMP,
    full_name VARCHAR(255),
    ip_address VARCHAR(50),
    user_agent VARCHAR(500)
);

-- Add verification_type column if table already exists but column doesn't
ALTER TABLE email_verifications
ADD COLUMN IF NOT EXISTS verification_type VARCHAR(20) DEFAULT 'signup' NOT NULL;

-- Create indexes
CREATE INDEX IF NOT EXISTS idx_email_verifications_email
ON email_verifications(email);

CREATE INDEX IF NOT EXISTS idx_email_verifications_type
ON email_verifications(verification_type);

-- Create password_reset_rate_limits table
CREATE TABLE IF NOT EXISTS password_reset_rate_limits (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL,
    attempts INTEGER DEFAULT 0,
    window_start TIMESTAMP NOT NULL,
    last_attempt_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Create indexes on password_reset_rate_limits
CREATE INDEX IF NOT EXISTS idx_password_reset_rate_limits_email
ON password_reset_rate_limits(email);

CREATE INDEX IF NOT EXISTS idx_password_reset_rate_limits_created_at
ON password_reset_rate_limits(created_at);
