"""Ensure unit pool tables exist for pre-existing tenants

Revision ID: ensure_unit_pool_tables
Revises: f9e7d8c6b5a4
Create Date: 2026-02-11

Tenants provisioned before the unit pool feature was added are missing these
tables. This migration creates them with IF NOT EXISTS so it is safe to run
on both old and new tenants.

Tables created:
- tenant_unit_pools
- unit_consumption_logs
- unit_adjustment_logs
- unit_pool_summaries
- unit_addons
- manual_refund_logs
- candidate_consent_logs
- consent_audit_logs
- team_membership_history
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'ensure_unit_pool_tables'
down_revision = 'f9e7d8c6b5a4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create unit pool and related tables if they don't exist."""
    conn = op.get_bind()

    # ── tenant_unit_pools ──
    conn.execute(sa.text("""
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
        )
    """))
    conn.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_tenant_unit_pools_tenant_type "
        "ON tenant_unit_pools(tenant_id, unit_type)"
    ))

    # ── unit_consumption_logs ──
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS unit_consumption_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            unit_type VARCHAR(10) NOT NULL,
            units_consumed NUMERIC(10, 2) NOT NULL DEFAULT 1.0,
            status VARCHAR(30) NOT NULL,
            user_id UUID NOT NULL,
            user_email VARCHAR(255),
            user_name VARCHAR(255),
            team_id UUID,
            team_name VARCHAR(255),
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
            overall_score NUMERIC(5, 2),
            audit_log_id UUID,
            control_plane_consumption_id VARCHAR(255),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consumption_tenant_date ON unit_consumption_logs(tenant_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consumption_user_date ON unit_consumption_logs(user_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consumption_type_status ON unit_consumption_logs(unit_type, status)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consumption_team_date ON unit_consumption_logs(team_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consumption_score ON unit_consumption_logs(overall_score) WHERE unit_type = 'RS' AND overall_score IS NOT NULL"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consumption_audit_log ON unit_consumption_logs(audit_log_id) WHERE audit_log_id IS NOT NULL"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_unit_consumption_cp_id ON unit_consumption_logs(control_plane_consumption_id)"))

    # ── unit_adjustment_logs ──
    conn.execute(sa.text("""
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
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_adjustment_tenant_date ON unit_adjustment_logs(tenant_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_adjustment_actor ON unit_adjustment_logs(actor_id, created_at)"))

    # ── unit_pool_summaries ──
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS unit_pool_summaries (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            unit_type VARCHAR(10) NOT NULL,
            summary_date TIMESTAMP NOT NULL,
            units_consumed INTEGER DEFAULT 0,
            units_adjusted INTEGER DEFAULT 0,
            consumption_count INTEGER DEFAULT 0,
            blocked_attempts INTEGER DEFAULT 0,
            opening_balance INTEGER DEFAULT 0,
            closing_balance INTEGER DEFAULT 0,
            top_users JSONB,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(sa.text("CREATE UNIQUE INDEX IF NOT EXISTS ix_summary_tenant_date ON unit_pool_summaries(tenant_id, summary_date)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_summary_type_date ON unit_pool_summaries(unit_type, summary_date)"))

    # ── unit_addons ──
    conn.execute(sa.text("""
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
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_addons_tenant_status ON unit_addons(tenant_id, status)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_addons_status_created ON unit_addons(status, created_at)"))

    # ── manual_refund_logs ──
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS manual_refund_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            unit_type VARCHAR(10) NOT NULL,
            units_refunded NUMERIC(10, 2) NOT NULL,
            reason TEXT NOT NULL,
            bi_staff_id UUID NOT NULL,
            bi_staff_email VARCHAR(255) NOT NULL,
            bi_staff_name VARCHAR(255),
            balance_before NUMERIC(10, 2) NOT NULL,
            balance_after NUMERIC(10, 2) NOT NULL,
            acknowledgement_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_ACKNOWLEDGEMENT',
            acknowledgement_reference VARCHAR(100),
            acknowledged_at TIMESTAMP,
            acknowledged_by_user_id UUID,
            acknowledged_by_email VARCHAR(255),
            acknowledged_by_name VARCHAR(255),
            acknowledgement_notes TEXT,
            adjustment_log_id UUID,
            is_correction BOOLEAN DEFAULT FALSE,
            corrects_refund_id UUID,
            correction_reason TEXT,
            request_ip VARCHAR(50),
            request_id VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_manual_refund_tenant_date ON manual_refund_logs(tenant_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_manual_refund_bi_staff ON manual_refund_logs(bi_staff_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_manual_refund_status ON manual_refund_logs(acknowledgement_status, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_manual_refund_correction ON manual_refund_logs(corrects_refund_id) WHERE corrects_refund_id IS NOT NULL"))

    # ── candidate_consent_logs ──
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS candidate_consent_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            candidate_id UUID,
            candidate_email VARCHAR(255) NOT NULL,
            candidate_name VARCHAR(255),
            feature_name VARCHAR(50) NOT NULL,
            feature_context_id UUID,
            feature_context_type VARCHAR(50),
            invitation_id UUID,
            consent_status BOOLEAN NOT NULL,
            consent_action VARCHAR(20) NOT NULL,
            terms_version VARCHAR(50),
            proctoring_consent BOOLEAN,
            data_processing_consent BOOLEAN,
            ip_address VARCHAR(50) NOT NULL,
            user_agent TEXT,
            device_type VARCHAR(50),
            browser_name VARCHAR(50),
            browser_version VARCHAR(50),
            os_name VARCHAR(50),
            os_version VARCHAR(50),
            screen_resolution VARCHAR(50),
            device_fingerprint VARCHAR(255),
            audit_log_id UUID,
            request_id VARCHAR(100),
            session_id VARCHAR(255),
            consent_text_snapshot TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consent_tenant_candidate ON candidate_consent_logs(tenant_id, candidate_email)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consent_tenant_feature ON candidate_consent_logs(tenant_id, feature_name, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consent_invitation ON candidate_consent_logs(invitation_id, feature_name)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consent_date_range ON candidate_consent_logs(tenant_id, created_at)"))

    # ── consent_audit_logs ──
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS consent_audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            action VARCHAR(50) NOT NULL,
            consent_log_id UUID,
            actor_type VARCHAR(50) NOT NULL,
            actor_id UUID,
            actor_email VARCHAR(255),
            actor_name VARCHAR(255),
            actor_role VARCHAR(50),
            feature_name VARCHAR(50),
            candidate_email VARCHAR(255),
            ip_address VARCHAR(50),
            user_agent TEXT,
            details JSONB DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consent_audit_tenant_date ON consent_audit_logs(tenant_id, created_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_consent_audit_action ON consent_audit_logs(action, created_at)"))

    # ── team_membership_history ──
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS team_membership_history (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            team_id UUID NOT NULL,
            user_id UUID NOT NULL,
            team_name VARCHAR(255) NOT NULL,
            event_type VARCHAR(20) NOT NULL,
            event_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
            changed_by UUID,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_team_membership_user ON team_membership_history(user_id, event_at)"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_team_membership_team ON team_membership_history(team_id, event_at)"))

    print("[MIGRATION] Ensured all unit pool and related tables exist")


def downgrade() -> None:
    """No downgrade - these tables may contain data and should not be dropped."""
    pass
