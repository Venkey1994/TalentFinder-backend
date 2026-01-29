"""Schema sync - ensure complete database state

Revision ID: schema_sync_complete
Revises: 1a400b181424
Create Date: 2026-01-28

This migration ensures the database schema is fully synchronized with the application models.
It is IDEMPOTENT - safe to run on any database state (new, existing, or inconsistent).

Fixes issues where migrations were recorded as applied but actual schema changes were missing.
This can happen due to:
- Transaction rollbacks during migration
- Database restores from older backups
- Manual alembic_version table manipulation

This migration checks and fixes:
1. All auditaction enum values
2. All auditcategory enum values
3. assessments.sequence_number column
4. Unique constraint on assessments(tenant_id, sequence_number)
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'schema_sync_complete'
down_revision: Union[str, None] = '1a400b181424'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# =============================================================================
# COMPLETE LIST OF ENUM VALUES (extracted from app/models/audit.py)
# =============================================================================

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
    # Subscription Activation & Resource Provisioning (PS02)
    'subscription_activation', 'resource_provisioning', 'payment_confirmed',
    'payment_failed', 'activation_failed', 'activation_alert_sent',
    # Tenant Lifecycle (PS03)
    'tenant_created', 'tenant_activated', 'tenant_suspended', 'tenant_unsuspended',
    'tenant_expired', 'tenant_reactivated', 'tenant_deleted', 'plan_expired',
    'plan_renewed', 'expiry_warning_sent', 'expiry_notification_sent',
    # Tenant Status Enforcement (PS04)
    'access_blocked_suspended', 'access_blocked_expired', 'access_blocked_inactive',
    # Plan Upgrade Handling (PS05)
    'plan_upgrade', 'plan_upgrade_immediate', 'plan_upgrade_failed',
    'resource_limits_increased', 'upgrade_notification_sent',
    # Downgrade Read-Only Enforcement (PS06)
    'plan_downgrade', 'read_only_mode_enabled', 'read_only_mode_disabled',
    'action_blocked_read_only', 'upload_blocked_read_only', 'usage_compliance_check',
    'usage_violation_detected', 'compliance_restored', 'downgrade_notification_sent',
    # User Limit Enforcement (RBAC01)
    'user_limit_exceeded', 'user_limit_approaching', 'user_limit_notification_sent', 'user_count_check',
    # Tenant Admin Role Configuration (RBAC02)
    'tenant_admin_assigned', 'tenant_admin_revoked', 'tenant_admin_role_configured',
    'last_admin_revoke_blocked', 'feature_access_granted', 'feature_access_revoked',
    'feature_access_blocked_plan', 'team_created', 'team_updated', 'team_deleted',
    'team_members_added', 'team_member_removed', 'team_creation_blocked_plan',
    'unit_visibility_accessed', 'billing_visibility_accessed', 'role_assignment_changed',
    # Billing Manager Role (RBAC03)
    'billing_manager_assigned', 'billing_manager_revoked', 'billing_data_accessed',
    'invoice_viewed', 'subscription_details_viewed', 'usage_summary_viewed',
    'billing_operation_blocked', 'operational_action_blocked', 'billing_permission_granted',
    # Standard User Role (RBAC04)
    'standard_user_created', 'standard_user_permission_granted', 'standard_user_permission_revoked',
    'standard_user_access_denied', 'standard_user_role_assigned', 'feature_access_denied',
    'explicit_permission_required',
    # Viewer Role - Read-Only Access (RBAC05)
    'viewer_role_assigned', 'viewer_role_revoked', 'viewer_dashboard_accessed',
    'viewer_report_accessed', 'viewer_analytics_viewed', 'viewer_action_blocked',
    'viewer_modification_blocked', 'viewer_download_blocked', 'viewer_permission_expansion_blocked',
    'viewer_export_blocked',
    # User-Level Feature Permission Assignment (RBAC06)
    'feature_flag_assigned', 'feature_flag_revoked', 'feature_flag_bulk_update',
    'feature_flag_blocked_plan', 'feature_flag_blocked_tenant_status', 'feature_access_check',
    'feature_access_denied_flag', 'feature_access_denied_plan', 'feature_flags_viewed',
    'user_feature_permissions_updated',
    # Mandatory Permission Dependency Enforcement (RBAC07)
    'dependency_auto_enabled', 'dependency_revoke_blocked', 'dependency_validation_failed',
    'dependency_plan_check_failed', 'dependency_matrix_applied', 'parent_permission_enabled',
    'dependent_permissions_enabled', 'dependency_chain_resolved',
    # Export
    'export_excel', 'export_pdf', 'export_csv',
    # Generic
    'view', 'search',
]

AUDIT_CATEGORY_VALUES = [
    'authentication', 'authorization', 'data_access', 'system', 'compliance',
]


def add_enum_value_if_missing(conn, enum_name: str, value: str) -> None:
    """Add a value to a PostgreSQL enum if it doesn't already exist."""
    # Check if enum type exists first
    result = conn.execute(sa.text(
        "SELECT 1 FROM pg_type WHERE typname = :enum_name"
    ), {"enum_name": enum_name})

    if result.fetchone() is None:
        # Enum doesn't exist - skip (will be created by SQLAlchemy on first use)
        return

    # Check if value exists
    result = conn.execute(sa.text("""
        SELECT 1 FROM pg_enum
        WHERE enumlabel = :value
        AND enumtypid = (SELECT oid FROM pg_type WHERE typname = :enum_name)
    """), {"value": value, "enum_name": enum_name})

    if result.fetchone() is None:
        # Value doesn't exist - add it
        # Note: ALTER TYPE ... ADD VALUE cannot be in a transaction in some PG versions
        # Using DO block with exception handling for safety
        conn.execute(sa.text(f"""
            DO $$
            BEGIN
                ALTER TYPE {enum_name} ADD VALUE '{value}';
            EXCEPTION
                WHEN duplicate_object THEN
                    -- Value already exists, ignore
                    NULL;
            END
            $$;
        """))


def column_exists(conn, table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table."""
    result = conn.execute(sa.text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_name = :table_name AND column_name = :column_name
    """), {"table_name": table_name, "column_name": column_name})
    return result.fetchone() is not None


def index_exists(conn, index_name: str) -> bool:
    """Check if an index exists."""
    result = conn.execute(sa.text("""
        SELECT 1 FROM pg_indexes WHERE indexname = :index_name
    """), {"index_name": index_name})
    return result.fetchone() is not None


def constraint_exists(conn, constraint_name: str) -> bool:
    """Check if a constraint exists."""
    result = conn.execute(sa.text("""
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = :constraint_name
    """), {"constraint_name": constraint_name})
    return result.fetchone() is not None


def upgrade() -> None:
    """Ensure database schema is fully synchronized with application models."""

    conn = op.get_bind()

    # =========================================================================
    # PART 1: Ensure all auditaction enum values exist
    # =========================================================================
    print("[SCHEMA-SYNC] Checking auditaction enum values...")
    for value in AUDIT_ACTION_VALUES:
        add_enum_value_if_missing(conn, 'auditaction', value)
    print(f"[SCHEMA-SYNC] Verified {len(AUDIT_ACTION_VALUES)} auditaction values")

    # =========================================================================
    # PART 2: Ensure all auditcategory enum values exist
    # =========================================================================
    print("[SCHEMA-SYNC] Checking auditcategory enum values...")
    for value in AUDIT_CATEGORY_VALUES:
        add_enum_value_if_missing(conn, 'auditcategory', value)
    print(f"[SCHEMA-SYNC] Verified {len(AUDIT_CATEGORY_VALUES)} auditcategory values")

    # =========================================================================
    # PART 3: Ensure assessments.sequence_number column exists
    # =========================================================================
    print("[SCHEMA-SYNC] Checking assessments.sequence_number column...")
    if not column_exists(conn, 'assessments', 'sequence_number'):
        print("[SCHEMA-SYNC] Adding missing sequence_number column...")
        op.add_column(
            'assessments',
            sa.Column('sequence_number', sa.Integer(), nullable=True)
        )
        # Backfill existing rows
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
        print("[SCHEMA-SYNC] sequence_number column added and backfilled")
    else:
        print("[SCHEMA-SYNC] sequence_number column already exists")

    # =========================================================================
    # PART 4: Ensure unique constraint on assessments(tenant_id, sequence_number)
    # =========================================================================
    print("[SCHEMA-SYNC] Checking unique constraint on assessments...")

    # Drop old non-unique index if it exists
    if index_exists(conn, 'ix_assessments_tenant_sequence'):
        print("[SCHEMA-SYNC] Dropping old non-unique index...")
        op.execute("DROP INDEX IF EXISTS ix_assessments_tenant_sequence")

    # Add unique constraint if it doesn't exist
    if not constraint_exists(conn, 'uq_assessments_tenant_sequence'):
        print("[SCHEMA-SYNC] Adding unique constraint...")
        # First, fix any duplicates that might exist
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
        op.create_unique_constraint(
            'uq_assessments_tenant_sequence',
            'assessments',
            ['tenant_id', 'sequence_number']
        )
        print("[SCHEMA-SYNC] Unique constraint added")
    else:
        print("[SCHEMA-SYNC] Unique constraint already exists")

    print("[SCHEMA-SYNC] Schema synchronization complete!")


def downgrade() -> None:
    """
    Downgrade is a no-op since this migration only adds missing elements.
    Removing enum values is not supported by PostgreSQL.
    """
    pass
