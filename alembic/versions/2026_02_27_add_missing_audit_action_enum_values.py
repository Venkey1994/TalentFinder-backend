"""Add missing auditaction enum values

Revision ID: add_missing_audit_actions_feb27
Revises: add_action_permission_cols
Create Date: 2026-02-27

Adds enum values present in AuditAction Python enum but missing from the
PostgreSQL auditaction type:
- payment_order_created, payment_refunded (PS02 payment flow)
- jd_create_failed, jd_publish_failed (JD failures)
- resume_bulk_uploaded (bulk resume operations)
- scoring_failed (scoring failures)
- duplicate_detected, duplicate_resolved, resume_batch_retried,
  resume_batch_cancelled (duplicate detection)
- resume_upload_failed, resume_move_failed, search_failed,
  folder_create_failed, folder_update_failed, folder_delete_failed,
  quota_exhausted (failed operations)
- ai_match_failed (AI match failures)
- assessment_exit, assessment_error (assessment lifecycle)
- ai_interview_* (all AI interview actions)
- addon_approve, addon_reject, seats_purchase, unit_consume,
  invoice_generated (addon & usage)
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_missing_audit_actions_feb27'
down_revision = 'add_action_permission_cols'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add missing auditaction enum values."""
    conn = op.get_bind()

    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'auditaction')"
    ))
    if not result.scalar():
        print("[MIGRATION] auditaction enum type does not exist, skipping")
        return

    new_enum_values = [
        # PS02: Payment flow
        'payment_order_created',
        'payment_refunded',

        # JD failures
        'jd_create_failed',
        'jd_publish_failed',

        # Resume bulk operations
        'resume_bulk_uploaded',

        # Scoring failures
        'scoring_failed',

        # Duplicate detection & resolution
        'duplicate_detected',
        'duplicate_resolved',
        'resume_batch_retried',
        'resume_batch_cancelled',

        # Failed operations
        'resume_upload_failed',
        'resume_move_failed',
        'search_failed',
        'folder_create_failed',
        'folder_update_failed',
        'folder_delete_failed',
        'quota_exhausted',

        # AI Match failures
        'ai_match_failed',

        # Assessment lifecycle
        'assessment_exit',
        'assessment_error',

        # AI Interview
        'ai_interview_create',
        'ai_interview_update',
        'ai_interview_delete',
        'ai_interview_publish',
        'ai_interview_archive',
        'ai_interview_unarchive',
        'ai_interview_clone',
        'ai_interview_invite',
        'ai_interview_start',
        'ai_interview_complete',
        'ai_interview_exit',
        'ai_interview_error',

        # Addon & Usage
        'addon_approve',
        'addon_reject',
        'seats_purchase',
        'unit_consume',
        'invoice_generated',
    ]

    # ALTER TYPE ADD VALUE cannot run inside a transaction block.
    conn.execute(sa.text("COMMIT"))

    for enum_value in new_enum_values:
        try:
            conn.execute(sa.text(
                f"ALTER TYPE auditaction ADD VALUE IF NOT EXISTS '{enum_value}'"
            ))
            print(f"[MIGRATION] Added enum value: {enum_value}")
        except Exception as e:
            print(f"[MIGRATION] Skipped {enum_value}: {e}")

    # Restart transaction for Alembic to continue
    conn.execute(sa.text("BEGIN"))

    print("[MIGRATION] Missing auditaction enum values added")


def downgrade() -> None:
    """PostgreSQL does not support removing enum values directly."""
    print("[MIGRATION] WARNING: Downgrade not supported for enum values")
    pass
