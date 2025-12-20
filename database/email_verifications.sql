-- Email Verifications Table
-- Database: talentflow_landlord
-- This table stores OTP codes for email verification during signup

-- Enable UUID extension if not exists
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Email Verifications
CREATE TABLE IF NOT EXISTS email_verifications (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email VARCHAR(255) NOT NULL,
    otp_code VARCHAR(10) NOT NULL,

    -- Tracking
    attempts INTEGER DEFAULT 0,
    max_attempts INTEGER DEFAULT 5,

    -- Status
    is_verified BOOLEAN DEFAULT FALSE,
    is_expired BOOLEAN DEFAULT FALSE,

    -- Timestamps
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL,
    verified_at TIMESTAMP,

    -- Additional info
    full_name VARCHAR(255),
    ip_address VARCHAR(50),
    user_agent VARCHAR(500)
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_email_verifications_email ON email_verifications(email);
CREATE INDEX IF NOT EXISTS idx_email_verifications_created_at ON email_verifications(created_at);
CREATE INDEX IF NOT EXISTS idx_email_verifications_is_verified ON email_verifications(is_verified);

-- Cleanup old records (optional - can be run periodically)
-- DELETE FROM email_verifications WHERE created_at < NOW() - INTERVAL '7 days';
