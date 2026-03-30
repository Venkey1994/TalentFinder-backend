-- Migration: Add Unit Pool Tables for PS02 Resource Provisioning
-- Date: 2026-01-09
-- Description: Creates unit pool tables for tracking Resume Scoring (RS), Assessment (AS), and AI Interview (AIU) units
--              Required for PS02: Subscription Activation & Resource Provisioning

-- ============================================
-- Unit Pool Tables
-- ============================================

-- Create tenant_unit_pools table
CREATE TABLE IF NOT EXISTS tenant_unit_pools (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,
    total_allocated NUMERIC(10, 2) NOT NULL DEFAULT 0,
    total_consumed NUMERIC(10, 2) NOT NULL DEFAULT 0,
    total_adjusted NUMERIC(10, 2) NOT NULL DEFAULT 0,
    addon_units_allocated NUMERIC(10, 2) NOT NULL DEFAULT 0,
    addon_units_consumed NUMERIC(10, 2) NOT NULL DEFAULT 0,
    addon_units_expired NUMERIC(10, 2) NOT NULL DEFAULT 0,
    available_units NUMERIC(10, 2) NOT NULL DEFAULT 0,
    plan_id UUID,
    billing_cycle_start TIMESTAMP,
    billing_cycle_end TIMESTAMP,
    subscription_type VARCHAR(20) DEFAULT 'MONTHLY',
    allocation_type VARCHAR(20),
    expiry_date TIMESTAMP,
    rollover_allowed BOOLEAN DEFAULT FALSE,
    last_reset_at TIMESTAMP,
    last_consumption_at TIMESTAMP,
    last_adjustment_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_available_units_non_negative CHECK (available_units >= 0)
);

-- Create unit_consumption_logs table
CREATE TABLE IF NOT EXISTS unit_consumption_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,
    units_consumed NUMERIC(10, 2) NOT NULL DEFAULT 1.0,
    status VARCHAR(30) NOT NULL,
    user_id UUID NOT NULL,
    user_email VARCHAR(255),
    user_name VARCHAR(255),
    entity_type VARCHAR(50),
    entity_id UUID,
    entity_name VARCHAR(255),
    job_description_id UUID,
    candidate_id UUID,
    balance_before NUMERIC(10, 2),
    balance_after NUMERIC(10, 2),
    ip_address VARCHAR(50),
    user_agent VARCHAR(500),
    request_id VARCHAR(100),
    failure_reason TEXT,
    plan_id INTEGER,
    plan_name VARCHAR(100),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create unit_adjustment_logs table
CREATE TABLE IF NOT EXISTS unit_adjustment_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,
    action_type VARCHAR(20) NOT NULL,
    units_amount NUMERIC(10, 2) NOT NULL,
    balance_before NUMERIC(10, 2) NOT NULL,
    balance_after NUMERIC(10, 2) NOT NULL,
    actor_type VARCHAR(20) NOT NULL,
    actor_id UUID,
    actor_email VARCHAR(255),
    actor_name VARCHAR(255),
    reason VARCHAR(100) NOT NULL,
    notes TEXT,
    reference_type VARCHAR(50),
    reference_id VARCHAR(100),
    ip_address VARCHAR(50),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create unit_pool_summaries table
CREATE TABLE IF NOT EXISTS unit_pool_summaries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,
    summary_date TIMESTAMP NOT NULL,
    units_consumed INTEGER DEFAULT 0,
    units_adjusted INTEGER DEFAULT 0,
    consumption_count INTEGER DEFAULT 0,
    blocked_attempts INTEGER DEFAULT 0,
    closing_balance INTEGER DEFAULT 0,
    top_users JSONB,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create unit_addons table
CREATE TABLE IF NOT EXISTS unit_addons (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,
    requested_units NUMERIC(10, 2) NOT NULL,
    approved_units NUMERIC(10, 2),
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    unit_price NUMERIC(10, 2),
    total_amount NUMERIC(10, 2),
    valid_from TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    valid_until TIMESTAMP NOT NULL,
    expired_at TIMESTAMP,
    requested_by UUID NOT NULL,
    requested_by_email VARCHAR(255),
    requested_by_name VARCHAR(255),
    request_reason TEXT,
    approved_by UUID,
    approved_by_email VARCHAR(255),
    approved_by_name VARCHAR(255),
    approval_notes TEXT,
    approved_at TIMESTAMP,
    rejected_at TIMESTAMP,
    applied_to_pool BOOLEAN DEFAULT FALSE,
    applied_at TIMESTAMP,
    adjustment_log_id UUID,
    payment_reference VARCHAR(100),
    invoice_id VARCHAR(100),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ============================================
-- Create Indexes
-- ============================================

CREATE UNIQUE INDEX IF NOT EXISTS ix_tenant_unit_pools_tenant_type ON tenant_unit_pools(tenant_id, unit_type);
CREATE INDEX IF NOT EXISTS ix_consumption_tenant_date ON unit_consumption_logs(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_consumption_user_date ON unit_consumption_logs(user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_consumption_type_status ON unit_consumption_logs(unit_type, status);
CREATE INDEX IF NOT EXISTS ix_adjustment_tenant_date ON unit_adjustment_logs(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_adjustment_actor ON unit_adjustment_logs(actor_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS ix_summary_tenant_date ON unit_pool_summaries(tenant_id, summary_date);
CREATE INDEX IF NOT EXISTS ix_summary_type_date ON unit_pool_summaries(unit_type, summary_date);
CREATE INDEX IF NOT EXISTS ix_addons_tenant_status ON unit_addons(tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_addons_status_created ON unit_addons(status, created_at);
