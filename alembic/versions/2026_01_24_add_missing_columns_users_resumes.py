"""Add missing columns to users and resumes tables

This migration adds columns that exist in SQLAlchemy models but may be missing
from existing tenant database schemas.

Columns added:
- users: tenant_id, name
- resumes: references, projects, publications, awards, hobbies,
           volunteer_experience, achievements, linkedin_url, github_url,
           portfolio_url, objective, additional_info

Revision ID: a1b2c3d4e5f6
Revises: add_jd_mandatory_flags
Create Date: 2026-01-24

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB


# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = 'add_jd_mandatory_flags'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def table_exists(table_name: str) -> bool:
    """Check if a table exists"""
    conn = op.get_bind()
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_name = :table
        )
    """), {"table": table_name})
    return result.scalar()


def column_exists(table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table (schema-aware)"""
    conn = op.get_bind()
    # Check if column exists in ANY schema that contains this table
    # This is more robust than relying on search_path parsing
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.columns c
            WHERE c.table_name = :table
            AND c.column_name = :column
            AND EXISTS (
                SELECT 1 FROM information_schema.tables t
                WHERE t.table_schema = c.table_schema
                AND t.table_name = c.table_name
            )
        )
    """), {"table": table_name, "column": column_name})
    return result.scalar()


def upgrade() -> None:
    # ============================================================
    # USERS TABLE
    # ============================================================
    if table_exists('users'):
        if not column_exists('users', 'tenant_id'):
            op.add_column('users', sa.Column('tenant_id', UUID(as_uuid=True), nullable=True))
            op.create_index('ix_users_tenant_id', 'users', ['tenant_id'])
            print("[MIGRATION] Added users.tenant_id column with index")

        if not column_exists('users', 'name'):
            op.add_column('users', sa.Column('name', sa.String(255), nullable=True))
            print("[MIGRATION] Added users.name column")

    # ============================================================
    # RESUMES TABLE
    # ============================================================
    if table_exists('resumes'):
        resume_jsonb_columns = [
            'references', 'projects', 'publications', 'awards',
            'hobbies', 'volunteer_experience', 'achievements'
        ]

        for col_name in resume_jsonb_columns:
            if not column_exists('resumes', col_name):
                op.add_column('resumes', sa.Column(col_name, JSONB, nullable=True, server_default='[]'))
                print(f"[MIGRATION] Added resumes.{col_name} column")

        resume_string_columns = [
            ('linkedin_url', 500),
            ('github_url', 500),
            ('portfolio_url', 500),
        ]

        for col_name, length in resume_string_columns:
            if not column_exists('resumes', col_name):
                op.add_column('resumes', sa.Column(col_name, sa.String(length), nullable=True))
                print(f"[MIGRATION] Added resumes.{col_name} column")

        resume_text_columns = ['objective', 'additional_info']

        for col_name in resume_text_columns:
            if not column_exists('resumes', col_name):
                op.add_column('resumes', sa.Column(col_name, sa.Text, nullable=True))
                print(f"[MIGRATION] Added resumes.{col_name} column")


def downgrade() -> None:
    # Remove resumes columns
    resume_columns = [
        'references', 'projects', 'publications', 'awards',
        'hobbies', 'volunteer_experience', 'achievements',
        'linkedin_url', 'github_url', 'portfolio_url',
        'objective', 'additional_info'
    ]

    for col_name in resume_columns:
        if column_exists('resumes', col_name):
            op.drop_column('resumes', col_name)

    # Remove users columns
    if column_exists('users', 'name'):
        op.drop_column('users', 'name')

    if column_exists('users', 'tenant_id'):
        op.drop_index('ix_users_tenant_id', table_name='users')
        op.drop_column('users', 'tenant_id')
