"""backfill_candidate_display_ids

1. Adds candidate_seq_no (INTEGER) and candidate_display_id (VARCHAR 20) columns
   to assessment_invitations (they were in the ORM model but never migrated).
2. Backfills sequential CID-XX values for every existing invitation, ordered
   by created_at ASC per tenant so older invitations get the lower numbers.

Revision ID: backfill_candidate_display_ids
Revises: 4cbc42f16651
Create Date: 2026-02-24

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision: str = 'backfill_candidate_display_ids'
down_revision: Union[str, None] = '4cbc42f16651'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # ── Step 1: Add columns if they don't already exist ──────────────────────
    # Use IF NOT EXISTS so this is idempotent and safe to re-run.
    conn.execute(text("""
        ALTER TABLE assessment_invitations
        ADD COLUMN IF NOT EXISTS candidate_seq_no    INTEGER,
        ADD COLUMN IF NOT EXISTS candidate_display_id VARCHAR(20)
    """))

    # ── Step 2: Backfill existing rows ────────────────────────────────────────
    rows = conn.execute(text("""
        SELECT id, tenant_id, created_at
        FROM assessment_invitations
        WHERE candidate_display_id IS NULL
        ORDER BY tenant_id, created_at ASC, id ASC
    """)).fetchall()

    if not rows:
        print("[MIGRATION] No invitations to backfill — all already have CIDs")
        return

    # Find current max seq_no per tenant (in case some rows already have CIDs)
    tenant_max_rows = conn.execute(text("""
        SELECT tenant_id, COALESCE(MAX(candidate_seq_no), 0) AS max_seq
        FROM assessment_invitations
        WHERE candidate_display_id IS NOT NULL
        GROUP BY tenant_id
    """)).fetchall()

    max_per_tenant: dict = {str(r.tenant_id): int(r.max_seq) for r in tenant_max_rows}

    updates = []
    for row in rows:
        tid = str(row.tenant_id) if row.tenant_id else '__no_tenant__'
        current_max = max_per_tenant.get(tid, 0)
        next_seq = current_max + 1
        max_per_tenant[tid] = next_seq
        updates.append({
            'inv_id': str(row.id),
            'seq_no': next_seq,
            'display_id': f"CID-{next_seq:02d}",
        })

    # Bulk update in batches of 500
    BATCH = 500
    for i in range(0, len(updates), BATCH):
        batch = updates[i:i + BATCH]
        for u in batch:
            conn.execute(text("""
                UPDATE assessment_invitations
                   SET candidate_seq_no     = :seq_no,
                       candidate_display_id = :display_id
                 WHERE id = :inv_id
                   AND candidate_display_id IS NULL
            """), u)

    print(f"[MIGRATION] Backfilled {len(updates)} candidate display IDs")


def downgrade() -> None:
    # Drop columns — data will be lost; only use in dev
    op.drop_column('assessment_invitations', 'candidate_display_id')
    op.drop_column('assessment_invitations', 'candidate_seq_no')
