"""Add pre_consumed and queued_at to resume_upload_items

pre_consumed  – tracks whether a quota unit was pre-consumed for this item
                (True = consumed, False = not consumed/quota-exceeded, NULL = legacy row)
queued_at     – timestamp when the item was last placed in 'pending' status;
                used to detect items stuck in the queue for >30 seconds.

Revision ID: add_pre_consumed_queued_at_upload_items
Revises: add_bounced_at_email_read_at
Create Date: 2026-02-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'add_preconsume_queuedat'
down_revision: Union[str, None] = 'add_bounced_at_email_read_at'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Get all tenant schemas that have resume_upload_items
    schemas_result = conn.execute(text("""
        SELECT schema_name FROM information_schema.schemata
        WHERE schema_name NOT IN ('public', 'information_schema', 'pg_catalog', 'pg_toast')
        AND schema_name NOT LIKE 'pg_%'
    """))
    schemas = [row[0] for row in schemas_result]

    for schema in schemas:
        # Check if resume_upload_items table exists in this schema
        table_check = conn.execute(text(f"""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = '{schema}'
            AND table_name = 'resume_upload_items'
        """))
        if not table_check.fetchone():
            continue

        # Add pre_consumed column if not already present
        col_check = conn.execute(text(f"""
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = '{schema}'
            AND table_name = 'resume_upload_items'
            AND column_name = 'pre_consumed'
        """))
        if not col_check.fetchone():
            conn.execute(text(f'ALTER TABLE "{schema}".resume_upload_items ADD COLUMN pre_consumed BOOLEAN'))
            print(f"[MIGRATION] Added pre_consumed to {schema}.resume_upload_items")

        # Add queued_at column if not already present
        col_check = conn.execute(text(f"""
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = '{schema}'
            AND table_name = 'resume_upload_items'
            AND column_name = 'queued_at'
        """))
        if not col_check.fetchone():
            conn.execute(text(f'ALTER TABLE "{schema}".resume_upload_items ADD COLUMN queued_at TIMESTAMP'))
            print(f"[MIGRATION] Added queued_at to {schema}.resume_upload_items")

    # Also apply to public schema if table exists there
    pub_check = conn.execute(text("""
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'resume_upload_items'
    """))
    if pub_check.fetchone():
        col_check = conn.execute(text("""
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'resume_upload_items'
            AND column_name = 'pre_consumed'
        """))
        if not col_check.fetchone():
            conn.execute(text('ALTER TABLE public.resume_upload_items ADD COLUMN pre_consumed BOOLEAN'))

        col_check = conn.execute(text("""
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'resume_upload_items'
            AND column_name = 'queued_at'
        """))
        if not col_check.fetchone():
            conn.execute(text('ALTER TABLE public.resume_upload_items ADD COLUMN queued_at TIMESTAMP'))


def downgrade() -> None:
    conn = op.get_bind()
    schemas_result = conn.execute(text("""
        SELECT schema_name FROM information_schema.schemata
        WHERE schema_name NOT IN ('public', 'information_schema', 'pg_catalog', 'pg_toast')
        AND schema_name NOT LIKE 'pg_%'
    """))
    schemas = [row[0] for row in schemas_result]

    for schema in schemas:
        table_check = conn.execute(text(f"""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = '{schema}' AND table_name = 'resume_upload_items'
        """))
        if not table_check.fetchone():
            continue
        conn.execute(text(f'ALTER TABLE "{schema}".resume_upload_items DROP COLUMN IF EXISTS pre_consumed'))
        conn.execute(text(f'ALTER TABLE "{schema}".resume_upload_items DROP COLUMN IF EXISTS queued_at'))

    conn.execute(text('ALTER TABLE IF EXISTS public.resume_upload_items DROP COLUMN IF EXISTS pre_consumed'))
    conn.execute(text('ALTER TABLE IF EXISTS public.resume_upload_items DROP COLUMN IF EXISTS queued_at'))
