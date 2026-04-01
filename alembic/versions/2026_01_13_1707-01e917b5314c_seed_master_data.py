"""seed_master_data

Revision ID: 01e917b5314c
Revises: 0ea97a0c893b
Create Date: 2026-01-13 17:07:35.551070

This migration seeds master data tables with initial reference data:
- Experience Levels (6 options)
- Education Levels (7 options)
- Industry Types (8 options)

This migration is idempotent - safe to run multiple times.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = '01e917b5314c'
down_revision: Union[str, None] = '0ea97a0c893b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    current_schema = conn.execute(text("SELECT current_schema()")).scalar() or "public"
    return bool(conn.execute(text("""
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = :schema
              AND table_name = :table_name
        )
    """), {"schema": current_schema, "table_name": table_name}).scalar())


def _upsert_master_industry_types(conn) -> None:
    rows = [
        ("technology", "Information Technology", 1),
        ("finance", "Finance & Banking", 2),
        ("healthcare", "Healthcare & Medical", 3),
        ("manufacturing", "Manufacturing", 4),
        ("retail", "Retail & E-commerce", 5),
        ("education", "Education", 6),
        ("consulting", "Consulting", 7),
        ("others", "Other", 99),
    ]
    for code, label, sort_order in rows:
        conn.execute(text("""
            UPDATE master_industry_types
            SET label = :label,
                sort_order = :sort_order,
                is_active = true
            WHERE code = :code
        """), {"code": code, "label": label, "sort_order": sort_order})
        conn.execute(text("""
            INSERT INTO master_industry_types (code, label, sort_order, is_active)
            SELECT :code, :label, :sort_order, true
            WHERE NOT EXISTS (
                SELECT 1 FROM master_industry_types WHERE code = :code
            )
            ON CONFLICT DO NOTHING
        """), {"code": code, "label": label, "sort_order": sort_order})


def upgrade() -> None:
    """Seed master data tables"""

    conn = op.get_bind()

    # Check if master tables exist; if not, skip seeding
    if not _table_exists(conn, 'master_experience_levels'):
        print("[MIGRATION] Master tables do not exist yet, skipping seed")
        return

    print("[MIGRATION] Seeding master data...")

    # 1. Experience Levels
    print("[MIGRATION] Seeding master_experience_levels...")
    conn.execute(text("""
        INSERT INTO master_experience_levels (code, label, min_years, max_years, sort_order, is_active) VALUES
        ('entry', 'Entry Level (0-2 Years)', 0, 2, 1, true),
        ('junior', 'Junior Level (2-4 Years)', 2, 4, 2, true),
        ('mid', 'Mid Level (5-7 Years)', 5, 7, 3, true),
        ('senior', 'Senior Level (7-10 Years)', 7, 10, 4, true),
        ('architect', 'Architect Level (10+ Years)', 10, NULL, 5, true),
        ('management', 'Management Level (10+ Years)', 10, NULL, 6, true)
        ON CONFLICT (code) DO UPDATE SET
            label = EXCLUDED.label,
            min_years = EXCLUDED.min_years,
            max_years = EXCLUDED.max_years,
            sort_order = EXCLUDED.sort_order,
            is_active = EXCLUDED.is_active
    """))
    print("[MIGRATION] Seeded 6 experience levels")

    # 2. Education Levels
    print("[MIGRATION] Seeding master_education_levels...")
    conn.execute(text("""
        INSERT INTO master_education_levels (code, label, level, sort_order, is_active) VALUES
        ('diploma', 'Diploma', 1, 1, true),
        ('associate', 'Associate Degree', 2, 2, true),
        ('bachelors', 'Bachelor''s Degree', 3, 3, true),
        ('masters', 'Master''s Degree', 4, 4, true),
        ('doctorate', 'Doctorate / PhD', 5, 5, true),
        ('none', 'No Formal Education', 0, 6, true),
        ('others', 'Other', 0, 7, true)
        ON CONFLICT (code) DO UPDATE SET
            label = EXCLUDED.label,
            level = EXCLUDED.level,
            sort_order = EXCLUDED.sort_order,
            is_active = EXCLUDED.is_active
    """))
    print("[MIGRATION] Seeded 7 education levels")

    # 3. Industry Types
    print("[MIGRATION] Seeding master_industry_types...")
    _upsert_master_industry_types(conn)
    print("[MIGRATION] Seeded 8 industry types")

    print("[MIGRATION] Master data seeding complete!")


def downgrade() -> None:
    """Remove seeded master data"""

    conn = op.get_bind()

    print("[MIGRATION] Removing master data...")

    # Delete in reverse order
    conn.execute(text("DELETE FROM master_industry_types WHERE code IN ('technology', 'finance', 'healthcare', 'manufacturing', 'retail', 'education', 'consulting', 'others')"))
    conn.execute(text("DELETE FROM master_education_levels WHERE code IN ('diploma', 'associate', 'bachelors', 'masters', 'doctorate', 'none', 'others')"))
    conn.execute(text("DELETE FROM master_experience_levels WHERE code IN ('entry', 'junior', 'mid', 'senior', 'architect', 'management')"))

    print("[MIGRATION] Master data removed")
