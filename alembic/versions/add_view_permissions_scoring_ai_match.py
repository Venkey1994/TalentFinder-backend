"""Add view permissions for scoring and AI match

Revision ID: add_view_perms_scoring_match
Revises:
Create Date: 2026-02-10

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_view_perms_scoring_match'
down_revision = 'f9e7d8c6b5a4'  # Latest revision: add_dashboard_support_permissions
branch_labels = None
depends_on = None


def upgrade():
    """Add can_view_scoring and can_view_ai_match columns to users table"""
    from sqlalchemy import inspect, text

    conn = op.get_bind()

    # Check if users table exists
    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'users')"
    )).scalar():
        return

    # Add columns to users table (works for both landlord and tenant databases)
    # Check each column before adding
    col_exists_scoring = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'can_view_scoring')"
    )).scalar()
    if not col_exists_scoring:
        op.add_column('users', sa.Column('can_view_scoring', sa.Boolean(), server_default='false', nullable=False))

    col_exists_ai_match = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'can_view_ai_match')"
    )).scalar()
    if not col_exists_ai_match:
        op.add_column('users', sa.Column('can_view_ai_match', sa.Boolean(), server_default='false', nullable=False))

    # MIGRATION STRATEGY FOR EXISTING USERS:
    # Check if 'role' column exists (only in tenant databases, not landlord)
    inspector = inspect(conn)
    columns = [col['name'] for col in inspector.get_columns('users')]
    has_role_column = 'role' in columns
    has_run_scoring = 'can_run_scoring' in columns
    has_run_ai_match = 'can_run_ai_match' in columns

    if has_role_column:
        # Tenant database: has role column
        print("  -> Detected tenant database (has 'role' column)")

        # 1. Set VIEW permissions to TRUE for all tenant_admin users
        op.execute("""
            UPDATE users
            SET can_view_scoring = true, can_view_ai_match = true
            WHERE role = 'tenant_admin'
        """)
        print("  Granted VIEW permissions to tenant_admin users")

        # 2. Set VIEW permissions for users who already have RUN permissions
        if has_run_scoring:
            op.execute("""
                UPDATE users
                SET can_view_scoring = true
                WHERE can_run_scoring = true
            """)
            print("  Granted can_view_scoring to users with can_run_scoring")

        if has_run_ai_match:
            op.execute("""
                UPDATE users
                SET can_view_ai_match = true
                WHERE can_run_ai_match = true
            """)
            print("  Granted can_view_ai_match to users with can_run_ai_match")

        # 3. Sync boolean columns to JSONB permissions column
        has_permissions_jsonb = 'permissions' in columns
        if has_permissions_jsonb:
            op.execute("""
                UPDATE users
                SET permissions = permissions ||
                    jsonb_build_object(
                        'can_view_scoring', can_view_scoring,
                        'can_view_ai_match', can_view_ai_match
                    )
                WHERE NOT (permissions ? 'can_view_scoring' AND permissions ? 'can_view_ai_match')
            """)
            print("  Synced boolean columns to JSONB permissions column")
    else:
        # Landlord database: no role column, no RUN permissions
        print("  -> Detected landlord database (no 'role' column)")
        print("  Columns added successfully (no permissions to grant in landlord DB)")

    print("Migration completed successfully")


def downgrade():
    """Remove can_view_scoring and can_view_ai_match columns"""

    op.drop_column('users', 'can_view_ai_match')
    op.drop_column('users', 'can_view_scoring')

    print("Removed view permissions for scoring and AI match")
