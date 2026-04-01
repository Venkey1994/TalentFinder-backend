"""Data retention compliance - Remove cascade deletes to preserve historical data

Revision ID: data_retention_compliance
Revises: 2026_02_11_ensure_unit_pool_tables
Create Date: 2026-02-12 12:00:00.000000

Changes:
- JD deletion no longer cascades to assessments (preserves assessments)
- Assessment deletion no longer cascades to invitations/attempts/results (preserves historical data)
- All foreign keys changed from CASCADE to SET NULL for compliance with data retention policies
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'data_retention_compliance'
down_revision = 'ensure_unit_pool_tables'
branch_labels = None
depends_on = None


def _constraint_exists(conn, constraint_name, table_name):
    """Check if a constraint exists on a table."""
    current_schema = conn.execute(sa.text("SELECT current_schema()")).scalar() or "public"
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.table_constraints
            WHERE constraint_name = :cname
            AND table_schema = :schema
            AND table_name = :tname
        )
    """), {"cname": constraint_name, "schema": current_schema, "tname": table_name})
    return result.scalar()


def _table_exists(conn, table_name):
    """Check if a table exists."""
    current_schema = conn.execute(sa.text("SELECT current_schema()")).scalar() or "public"
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = :schema AND table_name = :tname)"
    ), {"schema": current_schema, "tname": table_name})
    return result.scalar()


def _column_exists(conn, table_name, column_name):
    """Check if a column exists in the current schema."""
    current_schema = conn.execute(sa.text("SELECT current_schema()")).scalar() or "public"
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = :schema
              AND table_name = :tname
              AND column_name = :cname
        )
    """), {"schema": current_schema, "tname": table_name, "cname": column_name})
    return result.scalar()


def upgrade() -> None:
    """
    Update foreign key constraints to preserve historical data.
    Change from CASCADE deletes to SET NULL to comply with data retention policies.
    """
    conn = op.get_bind()

    # 1. Assessment.jd_id: Change from CASCADE to SET NULL
    if (
        _table_exists(conn, 'assessments')
        and _table_exists(conn, 'job_descriptions')
        and _column_exists(conn, 'assessments', 'jd_id')
    ):
        # Make jd_id nullable first
        op.alter_column('assessments', 'jd_id',
                        existing_type=postgresql.UUID(),
                        nullable=True)

        # Drop old FK constraint and create new one with SET NULL
        if _constraint_exists(conn, 'assessments_jd_id_fkey', 'assessments'):
            op.drop_constraint('assessments_jd_id_fkey', 'assessments', type_='foreignkey')
        op.create_foreign_key(
            'assessments_jd_id_fkey',
            'assessments', 'job_descriptions',
            ['jd_id'], ['id'],
            ondelete='SET NULL'
        )

    # 2. AssessmentInvitation.assessment_id: Change from CASCADE to SET NULL
    if (
        _table_exists(conn, 'assessment_invitations')
        and _table_exists(conn, 'assessments')
        and _column_exists(conn, 'assessment_invitations', 'assessment_id')
    ):
        op.alter_column('assessment_invitations', 'assessment_id',
                        existing_type=postgresql.UUID(),
                        nullable=True)

        if _constraint_exists(conn, 'assessment_invitations_assessment_id_fkey', 'assessment_invitations'):
            op.drop_constraint('assessment_invitations_assessment_id_fkey', 'assessment_invitations', type_='foreignkey')
        op.create_foreign_key(
            'assessment_invitations_assessment_id_fkey',
            'assessment_invitations', 'assessments',
            ['assessment_id'], ['id'],
            ondelete='SET NULL'
        )

    # 3. AssessmentAttempt.invitation_id: Change from CASCADE to SET NULL
    if _table_exists(conn, 'assessment_attempts'):
        if _table_exists(conn, 'assessment_invitations') and _column_exists(conn, 'assessment_attempts', 'invitation_id'):
            op.alter_column('assessment_attempts', 'invitation_id',
                            existing_type=postgresql.UUID(),
                            nullable=True)

            if _constraint_exists(conn, 'assessment_attempts_invitation_id_fkey', 'assessment_attempts'):
                op.drop_constraint('assessment_attempts_invitation_id_fkey', 'assessment_attempts', type_='foreignkey')
            op.create_foreign_key(
                'assessment_attempts_invitation_id_fkey',
                'assessment_attempts', 'assessment_invitations',
                ['invitation_id'], ['id'],
                ondelete='SET NULL'
            )

        # 4. AssessmentAttempt.assessment_id: Change from CASCADE to SET NULL
        if _table_exists(conn, 'assessments') and _column_exists(conn, 'assessment_attempts', 'assessment_id'):
            op.alter_column('assessment_attempts', 'assessment_id',
                            existing_type=postgresql.UUID(),
                            nullable=True)

            if _constraint_exists(conn, 'assessment_attempts_assessment_id_fkey', 'assessment_attempts'):
                op.drop_constraint('assessment_attempts_assessment_id_fkey', 'assessment_attempts', type_='foreignkey')
            op.create_foreign_key(
                'assessment_attempts_assessment_id_fkey',
                'assessment_attempts', 'assessments',
                ['assessment_id'], ['id'],
                ondelete='SET NULL'
            )

    # 5. AssessmentQuizAns.assessment_id: Change from CASCADE to SET NULL
    if (
        _table_exists(conn, 'assessment_quiz_ans')
        and _table_exists(conn, 'assessments')
        and _column_exists(conn, 'assessment_quiz_ans', 'assessment_id')
    ):
        op.alter_column('assessment_quiz_ans', 'assessment_id',
                        existing_type=postgresql.UUID(),
                        nullable=True)

        if _constraint_exists(conn, 'assessment_quiz_ans_assessment_id_fkey', 'assessment_quiz_ans'):
            op.drop_constraint('assessment_quiz_ans_assessment_id_fkey', 'assessment_quiz_ans', type_='foreignkey')
        op.create_foreign_key(
            'assessment_quiz_ans_assessment_id_fkey',
            'assessment_quiz_ans', 'assessments',
            ['assessment_id'], ['id'],
            ondelete='SET NULL'
        )

        # 6. AssessmentQuizAns.attempt_id: Change from CASCADE to SET NULL
        if _table_exists(conn, 'assessment_attempts') and _column_exists(conn, 'assessment_quiz_ans', 'attempt_id'):
            op.alter_column('assessment_quiz_ans', 'attempt_id',
                            existing_type=postgresql.UUID(),
                            nullable=True)

            if _constraint_exists(conn, 'assessment_quiz_ans_attempt_id_fkey', 'assessment_quiz_ans'):
                op.drop_constraint('assessment_quiz_ans_attempt_id_fkey', 'assessment_quiz_ans', type_='foreignkey')
            op.create_foreign_key(
                'assessment_quiz_ans_attempt_id_fkey',
                'assessment_quiz_ans', 'assessment_attempts',
                ['attempt_id'], ['id'],
                ondelete='SET NULL'
            )

    # 7. AssessmentResult.attempt_id: Change from CASCADE to SET NULL
    if (
        _table_exists(conn, 'assessment_results')
        and _table_exists(conn, 'assessment_attempts')
        and _column_exists(conn, 'assessment_results', 'attempt_id')
    ):
        op.alter_column('assessment_results', 'attempt_id',
                        existing_type=postgresql.UUID(),
                        nullable=True)

        if _constraint_exists(conn, 'assessment_results_attempt_id_fkey', 'assessment_results'):
            op.drop_constraint('assessment_results_attempt_id_fkey', 'assessment_results', type_='foreignkey')
        op.create_foreign_key(
            'assessment_results_attempt_id_fkey',
            'assessment_results', 'assessment_attempts',
            ['attempt_id'], ['id'],
            ondelete='SET NULL'
        )


def downgrade() -> None:
    """
    Revert back to CASCADE deletes (not recommended for production).
    This will restore the previous behavior where deleting parent records deletes children.
    """

    # Revert AssessmentResult.attempt_id
    op.drop_constraint('assessment_results_attempt_id_fkey', 'assessment_results', type_='foreignkey')
    op.create_foreign_key(
        'assessment_results_attempt_id_fkey',
        'assessment_results', 'assessment_attempts',
        ['attempt_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessment_results', 'attempt_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)

    # Revert AssessmentQuizAns.attempt_id
    op.drop_constraint('assessment_quiz_ans_attempt_id_fkey', 'assessment_quiz_ans', type_='foreignkey')
    op.create_foreign_key(
        'assessment_quiz_ans_attempt_id_fkey',
        'assessment_quiz_ans', 'assessment_attempts',
        ['attempt_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessment_quiz_ans', 'attempt_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)

    # Revert AssessmentQuizAns.assessment_id
    op.drop_constraint('assessment_quiz_ans_assessment_id_fkey', 'assessment_quiz_ans', type_='foreignkey')
    op.create_foreign_key(
        'assessment_quiz_ans_assessment_id_fkey',
        'assessment_quiz_ans', 'assessments',
        ['assessment_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessment_quiz_ans', 'assessment_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)

    # Revert AssessmentAttempt.assessment_id
    op.drop_constraint('assessment_attempts_assessment_id_fkey', 'assessment_attempts', type_='foreignkey')
    op.create_foreign_key(
        'assessment_attempts_assessment_id_fkey',
        'assessment_attempts', 'assessments',
        ['assessment_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessment_attempts', 'assessment_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)

    # Revert AssessmentAttempt.invitation_id
    op.drop_constraint('assessment_attempts_invitation_id_fkey', 'assessment_attempts', type_='foreignkey')
    op.create_foreign_key(
        'assessment_attempts_invitation_id_fkey',
        'assessment_attempts', 'assessment_invitations',
        ['invitation_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessment_attempts', 'invitation_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)

    # Revert AssessmentInvitation.assessment_id
    op.drop_constraint('assessment_invitations_assessment_id_fkey', 'assessment_invitations', type_='foreignkey')
    op.create_foreign_key(
        'assessment_invitations_assessment_id_fkey',
        'assessment_invitations', 'assessments',
        ['assessment_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessment_invitations', 'assessment_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)

    # Revert Assessment.jd_id
    op.drop_constraint('assessments_jd_id_fkey', 'assessments', type_='foreignkey')
    op.create_foreign_key(
        'assessments_jd_id_fkey',
        'assessments', 'job_descriptions',
        ['jd_id'], ['id'],
        ondelete='CASCADE'
    )
    op.alter_column('assessments', 'jd_id',
                    existing_type=postgresql.UUID(),
                    nullable=False)
