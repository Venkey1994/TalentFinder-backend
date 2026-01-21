"""Fix company_settings id column DEFAULT constraint

Revision ID: fix_cs_id_default
Revises: 3c0e4b6afb0f
Create Date: 2026-01-20 14:58:00.000000

"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'fix_cs_id_default'
down_revision: Union[str, None] = '3c0e4b6afb0f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add DEFAULT gen_random_uuid() to company_settings.id if missing"""
    connection = op.get_bind()

    # Check if table exists
    table_exists = connection.execute(text("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_schema = 'public'
            AND table_name = 'company_settings'
        )
    """)).scalar()

    if not table_exists:
        print("[MIGRATION] company_settings table not found in public schema, skipping")
        return

    # Check current default
    current_default = connection.execute(text("""
        SELECT column_default
        FROM information_schema.columns
        WHERE table_schema = 'public'
        AND table_name = 'company_settings'
        AND column_name = 'id'
    """)).scalar()

    # Add DEFAULT if missing
    if not current_default or 'gen_random_uuid' not in str(current_default):
        print("[MIGRATION] Adding DEFAULT gen_random_uuid() to company_settings.id")
        connection.execute(text("""
            ALTER TABLE public.company_settings
            ALTER COLUMN id SET DEFAULT gen_random_uuid()
        """))
        connection.commit()
        print("[MIGRATION] ✓ DEFAULT added successfully")
    else:
        print(f"[MIGRATION] DEFAULT already set: {current_default}")


def downgrade() -> None:
    """Remove DEFAULT (for rollback)"""
    connection = op.get_bind()

    table_exists = connection.execute(text("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_schema = 'public'
            AND table_name = 'company_settings'
        )
    """)).scalar()

    if table_exists:
        print("[MIGRATION] Removing DEFAULT from company_settings.id")
        connection.execute(text("""
            ALTER TABLE public.company_settings
            ALTER COLUMN id DROP DEFAULT
        """))
        connection.commit()
        print("[MIGRATION] ✓ DEFAULT removed")
