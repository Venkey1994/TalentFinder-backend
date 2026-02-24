"""add_standard_user_role_rbac04

Revision ID: 4ipvxfwup3rm
Revises: 476929ba8023
Create Date: 2026-02-05 17:00:00.000000

RBAC04: Add Standard User Role to Existing Databases

This migration:
1. Adds standard_user role to the roles table (with is_default=TRUE, priority=20)
2. Updates recruiter role to is_default=FALSE (standard_user becomes the new default)
3. Ensures standard_user has ZERO role_permissions (explicit grant required)

This implements RBAC04 least-privilege principle where new users start with zero permissions
and must be explicitly granted access to features.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = '4ipvxfwup3rm'
down_revision: Union[str, None] = '476929ba8023'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add standard_user role to existing databases"""

    conn = op.get_bind()

    # Check if roles table exists
    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'roles')"
    )).scalar():
        print("[RBAC04-MIGRATION] Roles table does not exist yet, skipping")
        return

    print("[RBAC04-MIGRATION] Adding standard_user role...")

    # Step 1: Add standard_user role (if not exists)
    conn.execute(text("""
        INSERT INTO roles (code, name, description, is_system, is_default, priority)
        VALUES ('standard_user', 'Standard User',
                'Base role with zero implicit permissions - all features must be explicitly granted',
                TRUE, TRUE, 20)
        ON CONFLICT (code) DO UPDATE SET
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority,
            description = EXCLUDED.description
    """))

    print("[RBAC04-MIGRATION] Added standard_user role with is_default=TRUE, priority=20")

    # Step 2: Update recruiter to NOT be default anymore
    conn.execute(text("""
        UPDATE roles
        SET is_default = FALSE
        WHERE code = 'recruiter'
    """))

    print("[RBAC04-MIGRATION] Updated recruiter role to is_default=FALSE")

    # Step 3: Verify standard_user has ZERO role_permissions (should be none by design)
    result = conn.execute(text("""
        SELECT COUNT(*) FROM role_permissions rp
        JOIN roles r ON rp.role_id = r.id
        WHERE r.code = 'standard_user'
    """))
    permission_count = result.scalar()

    if permission_count > 0:
        print(f"[RBAC04-MIGRATION] Warning: standard_user has {permission_count} permissions (should be 0)")
        # Clean up any accidentally assigned permissions
        conn.execute(text("""
            DELETE FROM role_permissions
            WHERE role_id = (SELECT id FROM roles WHERE code = 'standard_user')
        """))
        print(f"[RBAC04-MIGRATION] Removed {permission_count} permissions from standard_user")
    else:
        print("[RBAC04-MIGRATION] Verified standard_user has 0 permissions (by design)")

    # Step 4: Show summary
    result = conn.execute(text("""
        SELECT code, name, is_default, priority
        FROM roles
        ORDER BY priority
    """))

    print("\n[RBAC04-MIGRATION] ===== Current Roles =====")
    for row in result:
        default_marker = " <- DEFAULT" if row[2] else ""
        print(f"  {row[0]:20} | {row[1]:20} | Priority: {row[3]:3}{default_marker}")
    print("[RBAC04-MIGRATION] ===========================\n")

    print("[RBAC04-MIGRATION] Standard User role successfully added!")
    print("[RBAC04-MIGRATION] New users will now default to 'standard_user' with zero permissions")


def downgrade() -> None:
    """Remove standard_user role and restore recruiter as default"""

    conn = op.get_bind()

    print("[RBAC04-MIGRATION] Rolling back standard_user role...")

    # Restore recruiter as default
    conn.execute(text("""
        UPDATE roles
        SET is_default = TRUE
        WHERE code = 'recruiter'
    """))

    # Remove standard_user role (if no users are using it)
    conn.execute(text("""
        DELETE FROM roles
        WHERE code = 'standard_user'
        AND id NOT IN (SELECT DISTINCT role_id FROM user_roles WHERE role_id IS NOT NULL)
    """))

    print("[RBAC04-MIGRATION] Rolled back to recruiter as default role")
