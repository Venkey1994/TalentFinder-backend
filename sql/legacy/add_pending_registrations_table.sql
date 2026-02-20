-- Migration: Add pending_registrations table
-- Purpose: Store registration data persistently to survive backend restarts
-- Date: 2026-01-08

-- Create pending_registrations table
CREATE TABLE IF NOT EXISTS pending_registrations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL UNIQUE,

    -- Registration data
    company_name VARCHAR(255) NOT NULL,
    subdomain VARCHAR(100) NOT NULL,
    full_name VARCHAR(255) NOT NULL,
    phone_number VARCHAR(50),
    password TEXT NOT NULL,

    -- Consent
    terms_accepted BOOLEAN DEFAULT FALSE,
    privacy_accepted BOOLEAN DEFAULT FALSE,

    -- Plan selection
    plan_id VARCHAR(50),
    payment_method_id VARCHAR(255),

    -- Tracking
    ip_address VARCHAR(50),
    user_agent VARCHAR(500),

    -- Timestamps
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL
);

-- Create index on email for faster lookups
CREATE INDEX IF NOT EXISTS idx_pending_registrations_email ON pending_registrations(email);

-- Create index on expires_at for cleanup queries
CREATE INDEX IF NOT EXISTS idx_pending_registrations_expires_at ON pending_registrations(expires_at);

-- Migration complete
