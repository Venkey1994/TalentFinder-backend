"""Change quota columns from INTEGER to VARCHAR(20)

Allows storing "unlimited" string directly instead of mapping to sentinel values.
Columns affected: max_seats, max_jobs, max_resume_uploads, max_resume_searches,
max_assessments, max_ai_interviews, storage_limit_gb in company_settings.

Existing integer values are cast to text during migration.

Revision ID: change_quota_to_varchar
Revises: add_razorpay_columns
Create Date: 2026-02-20

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'change_quota_to_varchar'
down_revision: Union[str, None] = 'add_razorpay_columns'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


QUOTA_COLUMNS = [
    ("max_seats", "5"),
    ("max_jobs", "5"),
    ("max_resume_uploads", "100"),
    ("max_resume_searches", "100"),
    ("max_assessments", "10"),
    ("max_ai_interviews", "10"),
    ("storage_limit_gb", "5"),
]


def _table_exists(conn, table_name: str) -> bool:
    """Check if a table exists in current search_path."""
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_name = :tbl
        )
    """), {"tbl": table_name})
    return result.scalar()


def _column_type(conn, table_name: str, column_name: str) -> str:
    """Get the data type of a column."""
    result = conn.execute(sa.text("""
        SELECT data_type FROM information_schema.columns
        WHERE table_name = :tbl AND column_name = :col
        LIMIT 1
    """), {"tbl": table_name, "col": column_name})
    row = result.fetchone()
    return row[0] if row else ""


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, 'company_settings'):
        return

    for col_name, default_val in QUOTA_COLUMNS:
        col_type = _column_type(conn, 'company_settings', col_name)
        if col_type and col_type.lower() in ('integer', 'bigint', 'smallint', 'numeric'):
            # ALTER COLUMN type from INTEGER to VARCHAR(20), casting existing values
            conn.execute(sa.text(f"""
                ALTER TABLE company_settings
                ALTER COLUMN {col_name} TYPE VARCHAR(20)
                USING {col_name}::TEXT
            """))
            # Set new default as string
            conn.execute(sa.text(f"""
                ALTER TABLE company_settings
                ALTER COLUMN {col_name} SET DEFAULT '{default_val}'
            """))


def downgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, 'company_settings'):
        return

    for col_name, default_val in QUOTA_COLUMNS:
        col_type = _column_type(conn, 'company_settings', col_name)
        if col_type and 'character' in col_type.lower():
            # First update any "unlimited" values to a numeric sentinel
            conn.execute(sa.text(f"""
                UPDATE company_settings
                SET {col_name} = '-1'
                WHERE LOWER(TRIM({col_name})) = 'unlimited'
            """))
            # ALTER COLUMN type back to INTEGER
            conn.execute(sa.text(f"""
                ALTER TABLE company_settings
                ALTER COLUMN {col_name} TYPE INTEGER
                USING {col_name}::INTEGER
            """))
            # Restore integer default
            conn.execute(sa.text(f"""
                ALTER TABLE company_settings
                ALTER COLUMN {col_name} SET DEFAULT {default_val}
            """))
