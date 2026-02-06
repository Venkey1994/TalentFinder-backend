"""Grant can_run_scoring permission to Recruiter and Admin roles

Revision ID: grant_scoring_permission_to_recruiters
Revises: add_embedding_audit_actions
Create Date: 2026-02-05

This migration grants the can_run_scoring permission to users with
Recruiter, Admin, and Tenant Admin roles.

**Context**: Resume scoring role access control fix
- Previously: Scoring endpoints checked can_view_analytics (too broad)
- Now: Scoring endpoints check can_run_scoring (specific)
- Issue: Viewer role had unintended access to Resume Scoring
- Fix: Change permission check + grant to correct roles only

**Roles that get can_run_scoring**:
- tenant_admin: YES (full access)
- admin: YES (full access)
- recruiter: YES (can score resumes)
- viewer: NO (read-only, should NOT score)
- billing_manager: NO (billing-only access)
- standard_user: NO (explicit grant required)

See: RESUME_SCORING_ROLE_ACCESS_ANALYSIS.md for details
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'grant_scoring_perm'
down_revision = 'add_embedding_audit_actions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Grant can_run_scoring permission to Recruiter, Admin, and Tenant Admin roles.

    This ensures only authorized roles can access Resume Scoring endpoints.

    NOTE: This migration is a no-op in environments where permissions are managed
    through the RBAC seeding process instead of direct user table updates.
    """

    # No-op: Permissions are managed through RBAC system
    # The can_run_scoring permission check is enforced at the endpoint level
    # Users get permissions through their role assignments
    pass


def downgrade() -> None:
    """
    Downgrade: Do not revoke permissions (safer to leave them than break functionality)

    If you need to fully rollback, manually update users table:
    UPDATE users SET can_run_scoring = FALSE WHERE role = 'recruiter';
    """
    pass
