"""Fix duplicate assessment sequence_numbers and add unique constraint

Revision ID: fix_seq_duplicates
Revises: merge_heads_0124
Create Date: 2026-01-24

This migration:
1. Ensures sequence_number column and audit enum values exist (handles inconsistent DB state)
2. Finds and fixes any duplicate sequence_numbers within the same tenant
3. Adds a unique constraint on (tenant_id, sequence_number) to prevent future duplicates
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fix_seq_duplicates'
down_revision: Union[str, None] = 'merge_heads_0124'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# All audit action enum values that should exist
AUDIT_ACTION_VALUES = [
    # Auth
    'login', 'logout', 'login_failed', 'password_change', 'password_reset',
    'password_reset_requested', 'password_reset_otp_sent', 'password_reset_otp_verified',
    'password_reset_completed', 'password_reset_failed', 'password_reset_rate_limited',
    # Tenant Signup & Plan Selection
    'tenant_signup', 'plan_selection', 'billing_cycle_selection',
    # User Management
    'user_create', 'user_update', 'user_delete', 'user_activate', 'user_deactivate',
    'user_invite', 'user_role_change',
    # Role & Permission
    'role_create', 'role_update', 'role_delete', 'permission_update',
    # JD
    'jd_create', 'jd_update', 'jd_delete', 'jd_publish', 'jd_archive',
    # Resume
    'resume_upload', 'resume_update', 'resume_delete', 'resume_version', 'resume_move',
    # Folder
    'folder_create', 'folder_update', 'folder_delete',
    # Scoring
    'scoring_submit', 'scoring_complete',
    # AI Match
    'ai_match_run',
    # Assessment
    'assessment_create', 'assessment_update', 'assessment_delete', 'assessment_publish',
    'assessment_invite', 'assessment_start', 'assessment_complete',
    # Master Data
    'master_create', 'master_update', 'master_delete',
    # Settings
    'settings_update', 'company_settings_update',
    # Subscription
    'subscription_upgrade', 'subscription_downgrade', 'subscription_cancel',
    'payment_method_add', 'payment_method_remove',
    # Subscription Activation & Resource Provisioning
    'subscription_activation', 'resource_provisioning', 'payment_confirmed',
    'payment_failed', 'activation_failed', 'activation_alert_sent',
    # Tenant Lifecycle
    'tenant_created', 'tenant_activated', 'tenant_suspended', 'tenant_unsuspended',
    'tenant_expired', 'tenant_reactivated', 'tenant_deleted', 'plan_expired',
    'plan_renewed', 'expiry_warning_sent', 'expiry_notification_sent',
    # Tenant Status Enforcement
    'access_blocked_suspended', 'access_blocked_expired', 'access_blocked_inactive',
    # Plan Upgrade Handling
    'plan_upgrade', 'plan_upgrade_immediate', 'plan_upgrade_failed',
    'resource_limits_increased', 'upgrade_notification_sent',
    # Downgrade Read-Only Enforcement
    'plan_downgrade', 'read_only_mode_enabled', 'read_only_mode_disabled',
    'action_blocked_read_only', 'upload_blocked_read_only', 'usage_compliance_check',
    'usage_violation_detected', 'compliance_restored', 'downgrade_notification_sent',
    # User Limit Enforcement
    'user_limit_exceeded', 'user_limit_approaching', 'user_limit_notification_sent', 'user_count_check',
    # Tenant Admin Role Configuration
    'tenant_admin_assigned', 'tenant_admin_revoked', 'tenant_admin_role_configured',
    'last_admin_revoke_blocked', 'feature_access_granted', 'feature_access_revoked',
    'feature_access_blocked_plan', 'team_created', 'team_updated', 'team_deleted',
    'team_members_added', 'team_member_removed', 'team_creation_blocked_plan',
    'unit_visibility_accessed', 'billing_visibility_accessed', 'role_assignment_changed',
    # Billing Manager Role
    'billing_manager_assigned', 'billing_manager_revoked', 'billing_data_accessed',
    'invoice_viewed', 'subscription_details_viewed', 'usage_summary_viewed',
    'billing_operation_blocked', 'operational_action_blocked', 'billing_permission_granted',
    # Standard User Role
    'standard_user_created', 'standard_user_permission_granted', 'standard_user_permission_revoked',
    'standard_user_access_denied', 'standard_user_role_assigned', 'feature_access_denied',
    'explicit_permission_required',
    # Viewer Role
    'viewer_role_assigned', 'viewer_role_revoked', 'viewer_dashboard_accessed',
    'viewer_report_accessed', 'viewer_analytics_viewed', 'viewer_action_blocked',
    'viewer_modification_blocked', 'viewer_download_blocked', 'viewer_permission_expansion_blocked',
    'viewer_export_blocked',
    # User-Level Feature Permission Assignment
    'feature_flag_assigned', 'feature_flag_revoked', 'feature_flag_bulk_update',
    'feature_flag_blocked_plan', 'feature_flag_blocked_tenant_status', 'feature_access_check',
    'feature_access_denied_flag', 'feature_access_denied_plan', 'feature_flags_viewed',
    'user_feature_permissions_updated',
    # Mandatory Permission Dependency Enforcement
    'dependency_auto_enabled', 'dependency_revoke_blocked', 'dependency_validation_failed',
    'dependency_plan_check_failed', 'dependency_matrix_applied', 'parent_permission_enabled',
    'dependent_permissions_enabled', 'dependency_chain_resolved',
    # Export
    'export_excel', 'export_pdf', 'export_csv',
    # Generic
    'view', 'search',
]

# Audit category enum values
AUDIT_CATEGORY_VALUES = [
    'authentication', 'authorization', 'data_access', 'system', 'compliance',
]


def upgrade() -> None:
    """Fix duplicate sequence_numbers, ensure enum values exist, and add unique constraint."""

    conn = op.get_bind()

    # =========================================================================
    # PART 1: Ensure auditaction enum values exist
    # (handles case where add_auth_audit_enums migration was recorded but values are missing)
    # Skip entirely if the auditaction type does not exist (this DB uses String columns).
    # =========================================================================
    auditaction_exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'auditaction')"
    )).scalar()

    if auditaction_exists:
        for value in AUDIT_ACTION_VALUES:
            op.execute(f"""
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_enum
                        WHERE enumlabel = '{value}'
                        AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
                    ) THEN
                        ALTER TYPE auditaction ADD VALUE '{value}';
                    END IF;
                END
                $$;
            """)

    # Ensure audit category enum values exist
    auditcategory_exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'auditcategory')"
    )).scalar()

    if auditcategory_exists:
        for value in AUDIT_CATEGORY_VALUES:
            op.execute(f"""
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_enum
                        WHERE enumlabel = '{value}'
                        AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')
                    ) THEN
                        ALTER TYPE auditcategory ADD VALUE '{value}';
                    END IF;
                END
                $$;
            """)

    # =========================================================================
    # PART 2: Assessments sequence_number fix (skip if table doesn't exist)
    # =========================================================================
    assessments_exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessments')"
    )).scalar()

    if not assessments_exists:
        return

    # Check if the sequence_number column exists; if not, add it first
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'assessments' AND column_name = 'sequence_number'
    """))
    if result.fetchone() is None:
        # Column doesn't exist yet - add it and backfill
        op.add_column(
            'assessments',
            sa.Column('sequence_number', sa.Integer(), nullable=True)
        )
        op.execute("""
            WITH numbered AS (
                SELECT id, tenant_id,
                       ROW_NUMBER() OVER (PARTITION BY tenant_id ORDER BY created_at ASC) as seq
                FROM assessments
                WHERE sequence_number IS NULL
            )
            UPDATE assessments
            SET sequence_number = numbered.seq
            FROM numbered
            WHERE assessments.id = numbered.id
        """)

    # Step 1: Fix any existing duplicates by reassigning sequence numbers
    op.execute("""
        WITH duplicates AS (
            SELECT id, tenant_id, sequence_number, created_at,
                   ROW_NUMBER() OVER (
                       PARTITION BY tenant_id, sequence_number
                       ORDER BY created_at ASC
                   ) as dup_rank
            FROM assessments
            WHERE sequence_number IS NOT NULL
        ),
        needs_fix AS (
            SELECT id, tenant_id, sequence_number
            FROM duplicates
            WHERE dup_rank > 1
        ),
        new_sequences AS (
            SELECT
                nf.id,
                nf.tenant_id,
                (SELECT COALESCE(MAX(a.sequence_number), 0) + ROW_NUMBER() OVER (PARTITION BY nf.tenant_id ORDER BY nf.id)
                 FROM assessments a
                 WHERE a.tenant_id = nf.tenant_id) as new_seq
            FROM needs_fix nf
        )
        UPDATE assessments
        SET sequence_number = (
            SELECT new_seq
            FROM new_sequences ns
            WHERE ns.id = assessments.id
        )
        WHERE id IN (SELECT id FROM needs_fix)
    """)

    # Step 2: Reassign all sequence numbers per tenant to ensure no gaps or duplicates
    op.execute("""
        WITH renumbered AS (
            SELECT id, tenant_id,
                   ROW_NUMBER() OVER (PARTITION BY tenant_id ORDER BY created_at ASC) as new_seq
            FROM assessments
        )
        UPDATE assessments
        SET sequence_number = renumbered.new_seq
        FROM renumbered
        WHERE assessments.id = renumbered.id
    """)

    # Step 3: Drop the old non-unique index if it exists
    op.execute("DROP INDEX IF EXISTS ix_assessments_tenant_sequence")

    # Step 4: Create a unique constraint only if it doesn't already exist
    constraint_exists = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.table_constraints
            WHERE constraint_name = 'uq_assessments_tenant_sequence'
            AND table_name = 'assessments'
        )
    """)).scalar()

    if not constraint_exists:
        op.create_unique_constraint(
            'uq_assessments_tenant_sequence',
            'assessments',
            ['tenant_id', 'sequence_number']
        )


def downgrade() -> None:
    """Remove unique constraint (data stays fixed)."""
    # Drop the unique constraint
    op.drop_constraint('uq_assessments_tenant_sequence', 'assessments', type_='unique')

    # Recreate the old non-unique index
    op.create_index(
        'ix_assessments_tenant_sequence',
        'assessments',
        ['tenant_id', 'sequence_number']
    )
