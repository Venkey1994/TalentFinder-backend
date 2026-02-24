"""Add embedding metadata fields to resumes table

This migration adds metadata columns for embedding model versioning.
These fields enable future model upgrades without breaking existing embeddings.

Columns added to resumes:
- embedding_model_name: Model identifier (e.g., "bge-small-en-v1.5")
- embedding_model_version: Model version (e.g., "1.5")
- embedding_dimension: Embedding vector dimension (e.g., 384)
- embedding_created_at: When embedding was generated

Revision ID: add_embedding_metadata
Revises: schema_sync_complete
Create Date: 2026-01-29

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_embedding_metadata'
down_revision: Union[str, None] = 'schema_sync_complete'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def column_exists(table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table (respects current search_path)"""
    conn = op.get_bind()
    # Get current schema from search_path
    result = conn.execute(sa.text("SELECT current_schema()"))
    current_schema = result.scalar()

    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = :schema
            AND table_name = :table
            AND column_name = :column
        )
    """), {"schema": current_schema, "table": table_name, "column": column_name})
    return result.scalar()


def upgrade() -> None:
    """Add embedding metadata columns to resumes table."""
    conn = op.get_bind()

    # Check if resumes table exists
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'resumes')"
    )).scalar():
        return

    # ============================================================
    # EMBEDDING METADATA COLUMNS
    # These fields enable future model upgrades and versioned indexes
    # ============================================================

    # embedding_model_name: Model identifier (e.g., "bge-small-en-v1.5")
    if not column_exists('resumes', 'embedding_model_name'):
        op.add_column('resumes', sa.Column(
            'embedding_model_name',
            sa.String(100),
            nullable=True,
            server_default='bge-small-en-v1.5'
        ))
        print("[MIGRATION] Added resumes.embedding_model_name column")

    # embedding_model_version: Model version (e.g., "1.5")
    if not column_exists('resumes', 'embedding_model_version'):
        op.add_column('resumes', sa.Column(
            'embedding_model_version',
            sa.String(20),
            nullable=True,
            server_default='1.5'
        ))
        print("[MIGRATION] Added resumes.embedding_model_version column")

    # embedding_dimension: Vector dimension (e.g., 384)
    if not column_exists('resumes', 'embedding_dimension'):
        op.add_column('resumes', sa.Column(
            'embedding_dimension',
            sa.Integer(),
            nullable=True,
            server_default='384'
        ))
        print("[MIGRATION] Added resumes.embedding_dimension column")

    # embedding_created_at: When embedding was generated
    if not column_exists('resumes', 'embedding_created_at'):
        op.add_column('resumes', sa.Column(
            'embedding_created_at',
            sa.DateTime(),
            nullable=True
        ))
        print("[MIGRATION] Added resumes.embedding_created_at column")

    # ============================================================
    # BACKFILL EXISTING EMBEDDINGS
    # Set metadata for any resumes that already have embeddings
    # ============================================================
    conn.execute(sa.text("""
        UPDATE resumes
        SET embedding_model_name = 'bge-small-en-v1.5',
            embedding_model_version = '1.5',
            embedding_dimension = 384,
            embedding_created_at = COALESCE(updated_at, created_at)
        WHERE embedding IS NOT NULL
        AND embedding_model_name IS NULL
    """))
    print("[MIGRATION] Backfilled embedding metadata for existing embeddings")


def downgrade() -> None:
    """Remove embedding metadata columns from resumes table."""

    columns = [
        'embedding_model_name',
        'embedding_model_version',
        'embedding_dimension',
        'embedding_created_at'
    ]

    for col_name in columns:
        if column_exists('resumes', col_name):
            op.drop_column('resumes', col_name)
            print(f"[MIGRATION] Dropped resumes.{col_name} column")
