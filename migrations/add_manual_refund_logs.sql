-- Manual Refund & Correction Logging Migration
-- Run this migration on all existing tenant databases

-- Create manual_refund_logs table
CREATE TABLE IF NOT EXISTS manual_refund_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,

    -- Refund details
    unit_type VARCHAR(10) NOT NULL,  -- RS, AS, AIU
    units_refunded NUMERIC(10, 2) NOT NULL,
    reason TEXT NOT NULL,  -- Required: Reason for refund

    -- BI Staff info (from Control Plane)
    bi_staff_id UUID NOT NULL,
    bi_staff_email VARCHAR(255) NOT NULL,
    bi_staff_name VARCHAR(255),

    -- Balance tracking
    balance_before NUMERIC(10, 2) NOT NULL,
    balance_after NUMERIC(10, 2) NOT NULL,

    -- Acknowledgement tracking
    acknowledgement_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_ACKNOWLEDGEMENT',
    acknowledgement_reference VARCHAR(100),  -- External reference (ticket ID, etc.)
    acknowledged_at TIMESTAMP,
    acknowledged_by_user_id UUID,  -- Tenant user who acknowledged
    acknowledged_by_email VARCHAR(255),
    acknowledged_by_name VARCHAR(255),
    acknowledgement_notes TEXT,  -- Tenant's notes on acknowledgement

    -- Reference to adjustment log (links to UnitAdjustmentLog for audit trail)
    adjustment_log_id UUID,

    -- Correction tracking (for immutability - corrections reference original)
    is_correction BOOLEAN DEFAULT FALSE,
    corrects_refund_id UUID,  -- Original refund being corrected
    correction_reason TEXT,  -- Why correction was needed

    -- Request metadata (from Control Plane)
    request_ip VARCHAR(50),
    request_id VARCHAR(100),  -- For request tracing

    -- Timestamps (immutable - created_at only, no updated_at)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create indexes for manual_refund_logs
CREATE INDEX IF NOT EXISTS ix_manual_refund_tenant_date ON manual_refund_logs(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_manual_refund_bi_staff ON manual_refund_logs(bi_staff_id, created_at);
CREATE INDEX IF NOT EXISTS ix_manual_refund_status ON manual_refund_logs(acknowledgement_status, created_at);
CREATE INDEX IF NOT EXISTS ix_manual_refund_correction ON manual_refund_logs(corrects_refund_id) WHERE corrects_refund_id IS NOT NULL;

-- Add comment for documentation
COMMENT ON TABLE manual_refund_logs IS 'Manual Refund & Correction Logging: Immutable log of manual refunds by BI Staff. Supports tenant acknowledgement tracking and audit trail.';
COMMENT ON COLUMN manual_refund_logs.acknowledgement_status IS 'PENDING_ACKNOWLEDGEMENT, ACKNOWLEDGED, or AUTO_ACKNOWLEDGED';
COMMENT ON COLUMN manual_refund_logs.is_correction IS 'True if this record corrects a previous refund';
COMMENT ON COLUMN manual_refund_logs.corrects_refund_id IS 'Reference to the original refund being corrected (immutability pattern)';
