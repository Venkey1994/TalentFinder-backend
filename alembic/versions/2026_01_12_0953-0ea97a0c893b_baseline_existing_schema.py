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

    # Import every model file so they register with their respective Base metadata.
    # app/models/__init__.py intentionally omits some files (rbac, master_data, etc.),
    # so we import them all explicitly here.
    import app.models  # noqa: F401
    import app.models.rbac  # noqa: F401
    import app.models.master_data  # noqa: F401
    import app.models.user_column_preference  # noqa: F401
    import app.models.activity_log  # noqa: F401
    import app.models.agreement  # noqa: F401
    import app.models.consent  # noqa: F401
    import app.models.password_reset_rate_limit  # noqa: F401
    import app.models.scoring_batch  # noqa: F401
    import app.models.support_ticket  # noqa: F401
    import app.models.admin_user  # noqa: F401

    from app.database import Base, TenantBase

    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()

    # Landlord DB — only create landlord tables (Base), never tenant tables
    is_landlord = db_name and db_name.startswith("talentflow_landlord")
    # Standalone tenant DB — only create tenant tables (TenantBase), never landlord tables
    is_standalone_tenant = db_name and db_name.startswith("bion_tenant_")

    if is_landlord:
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
        Base.metadata.create_all(bind=conn, checkfirst=True)
    elif is_standalone_tenant:
        TenantBase.metadata.create_all(bind=conn, checkfirst=True)
    else:
        # talentflow_shared / talentflow_trail — schema-based tenants
        # Tables are created per-schema by the tenant provisioning flow, not here
        pass


def downgrade() -> None:
    pass
