-- Migration: Add Team-Level Usage Visibility Fields
-- Date: 2026-01-10
-- Description: Adds team_id and team_name to unit_consumption_logs for team-based usage reporting
--              Creates team_membership_history table for historical team assignment tracking
--
-- Sprint Backlog: Team-Level Usage Visibility
-- - Team-Based Usage Scoping
-- - Team Member Visibility
-- - Historical Data Consistency

-- ============================================
-- Add team columns to unit_consumption_logs
-- ============================================

-- Add team_id column for team-based filtering
ALTER TABLE unit_consumption_logs
ADD COLUMN IF NOT EXISTS team_id UUID;

-- Add team_name column for denormalized team name (historical accuracy)
ALTER TABLE unit_consumption_logs
ADD COLUMN IF NOT EXISTS team_name VARCHAR(255);

-- Create index for team-based queries
CREATE INDEX IF NOT EXISTS ix_consumption_team_date ON unit_consumption_logs(team_id, created_at);

-- ============================================
-- Create team_membership_history table
-- ============================================

CREATE TABLE IF NOT EXISTS team_membership_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id UUID NOT NULL,  -- No FK since users are in tenant DB

    -- Team name at time of event (denormalized for historical accuracy)
    team_name VARCHAR(255) NOT NULL,

    -- Event type: JOINED or LEFT
    event_type VARCHAR(20) NOT NULL,

    -- Timestamp of the event
    event_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Actor who made the change (for audit)
    changed_by UUID
);

-- Create indexes for team membership history queries
CREATE INDEX IF NOT EXISTS ix_team_history_tenant ON team_membership_history(tenant_id);
CREATE INDEX IF NOT EXISTS ix_team_history_team ON team_membership_history(team_id);
CREATE INDEX IF NOT EXISTS ix_team_history_user ON team_membership_history(user_id);
CREATE INDEX IF NOT EXISTS ix_team_history_event_at ON team_membership_history(event_at);

-- ============================================
-- Comments
-- ============================================

COMMENT ON COLUMN unit_consumption_logs.team_id IS 'Team ID at time of consumption for historical team-based reporting';
COMMENT ON COLUMN unit_consumption_logs.team_name IS 'Team name at time of consumption (denormalized for historical accuracy)';
COMMENT ON TABLE team_membership_history IS 'Tracks team membership changes for historical usage report accuracy';
