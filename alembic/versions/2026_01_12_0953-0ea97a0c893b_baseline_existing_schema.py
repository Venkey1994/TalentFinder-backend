"""baseline_existing_schema

Revision ID: 0ea97a0c893b
Revises:
Create Date: 2026-01-12 09:53:29.809329

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0ea97a0c893b'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create all application tables that don't exist yet.
    # Uses checkfirst=True so it is safe to run on both fresh and existing databases.
    from app.database import Base
    import app.models  # noqa: F401 - registers all models with Base.metadata

    conn = op.get_bind()

    # Some PostgreSQL ENUM types are declared with create_type=False in the models,
    # meaning SQLAlchemy will never auto-create them. Create them explicitly here.
    conn.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'user_role') THEN
                CREATE TYPE user_role AS ENUM (
                    'tenant_admin', 'recruiter', 'viewer', 'billing_manager', 'standard_user'
                );
            END IF;
        END $$;
    """))

    # Create all remaining tables (checkfirst=True skips tables that already exist).
    Base.metadata.create_all(bind=conn, checkfirst=True)


def downgrade() -> None:
    pass
