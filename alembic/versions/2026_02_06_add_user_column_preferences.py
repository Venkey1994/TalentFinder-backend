"""Add user column preferences table

Revision ID: 2026_02_06_add_user_column_preferences
Revises: grant_scoring_perm
Create Date: 2026-02-06 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'add_user_col_prefs'
down_revision = 'grant_scoring_perm'
branch_labels = None
depends_on = None


def upgrade():
    """
    Create user_column_preferences table for storing user-specific column visibility preferences.
    RS-15: User-Level Column Preferences implementation.
    """
    conn = op.get_bind()

    # If table already exists (created by baseline), skip
    if conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'user_column_preferences')")).scalar():
        return

    # Create user_column_preferences table
    op.execute("""
        CREATE TABLE IF NOT EXISTS user_column_preferences (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tenant_id UUID NOT NULL,
            module VARCHAR(50) NOT NULL,
            column_key VARCHAR(100) NOT NULL,
            column_label VARCHAR(200) NOT NULL,
            visible BOOLEAN DEFAULT TRUE,
            display_order INTEGER,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            CONSTRAINT uq_user_module_column UNIQUE(user_id, module, column_key)
        );
    """)

    # Create indexes for performance
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_user_col_prefs_user_module
        ON user_column_preferences(user_id, module);
    """)

    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_user_col_prefs_tenant
        ON user_column_preferences(tenant_id);
    """)

    # Seed default column preferences for Resume Scoring module only if users table exists
    users_exist = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'users')"
    )).scalar()

    if users_exist:
        op.execute("""
            -- Create a temporary function to seed preferences for all existing users
            CREATE OR REPLACE FUNCTION seed_resume_scoring_column_preferences()
            RETURNS void AS $$
            DECLARE
                user_record RECORD;
            BEGIN
                -- Loop through all users
                FOR user_record IN SELECT id, tenant_id FROM users LOOP
                    -- Insert default column preferences for each user
                    INSERT INTO user_column_preferences (user_id, tenant_id, module, column_key, column_label, visible, display_order)
                    VALUES
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'candidate_name', 'Candidate Name', TRUE, 1),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'overall_score', 'Overall Score (%)', TRUE, 2),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'skills_score', 'Skills Match (%)', TRUE, 3),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'experience_score', 'Experience Match (%)', TRUE, 4),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'education_score', 'Education Match (%)', TRUE, 5),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'cultural_fit_score', 'Cultural Fit (%)', TRUE, 6),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'match_status', 'Match Level', TRUE, 7),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'ai_summary', 'AI Summary', FALSE, 8),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'recommendation', 'Recommendation', TRUE, 9),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'strengths', 'Strengths', FALSE, 10),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'weaknesses', 'Weaknesses', FALSE, 11),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'scoring_model', 'Scoring Model', FALSE, 12),
                        (user_record.id, user_record.tenant_id, 'resume_scoring', 'created_at', 'Scored Date', TRUE, 13)
                    ON CONFLICT (user_id, module, column_key) DO NOTHING;
                END LOOP;
            END;
            $$ LANGUAGE plpgsql;

            -- Execute the function
            SELECT seed_resume_scoring_column_preferences();

            -- Drop the function after use
            DROP FUNCTION seed_resume_scoring_column_preferences();
        """)

    print("[MIGRATION] Created user_column_preferences table")
    print("[MIGRATION] Seeded default column preferences for all existing users")
    print("[MIGRATION] RS-15 User-Level Column Preferences implemented")


def downgrade():
    """Drop user_column_preferences table"""
    op.execute("DROP INDEX IF EXISTS idx_user_col_prefs_tenant;")
    op.execute("DROP INDEX IF EXISTS idx_user_col_prefs_user_module;")
    op.execute("DROP TABLE IF EXISTS user_column_preferences;")
    print("[MIGRATION] Dropped user_column_preferences table")
