"""
Migration script to create missing assessment tables in public schema
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

# Database connection from environment
DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')
DATABASE_NAME = os.getenv('TENANT_DATABASE_NAME', 'talentflow_trail_stg')

async def create_tables():
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=DATABASE_NAME
    )

    print('Creating missing assessment tables in public schema...')

    # Create assessment_invitations
    try:
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS public.assessment_invitations (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                assessment_id UUID NOT NULL,
                tenant_id UUID,
                invited_by UUID,
                candidate_name VARCHAR(255) NOT NULL,
                candidate_email VARCHAR(255) NOT NULL,
                resume_id UUID,
                invitation_token UUID DEFAULT gen_random_uuid(),
                invitation_link TEXT,
                status VARCHAR(20) DEFAULT 'pending',
                sent_at TIMESTAMP,
                opened_at TIMESTAMP,
                started_at TIMESTAMP,
                completed_at TIMESTAMP,
                expires_at TIMESTAMP,
                consent_accepted BOOLEAN DEFAULT FALSE,
                consent_accepted_at TIMESTAMP,
                consent_ip VARCHAR(50),
                refund_status VARCHAR(20) DEFAULT 'none',
                refund_reason TEXT,
                refund_requested_by UUID,
                refund_requested_at TIMESTAMP,
                refund_processed_by UUID,
                refund_processed_at TIMESTAMP,
                refund_rejection_reason TEXT,
                unit_consumed BOOLEAN DEFAULT FALSE,
                errors JSONB DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        print('  Created: assessment_invitations')
    except Exception as e:
        print(f'  assessment_invitations: {e}')

    # Create assessment_attempts
    try:
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS public.assessment_attempts (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                invitation_id UUID NOT NULL,
                assessment_id UUID,
                questions JSONB DEFAULT '[]',
                answers JSONB DEFAULT '[]',
                started_at TIMESTAMP,
                completed_at TIMESTAMP,
                time_spent_seconds INTEGER,
                hr_score DECIMAL(5, 2),
                technical_score DECIMAL(5, 2),
                coding_score DECIMAL(5, 2),
                overall_score DECIMAL(5, 2),
                passed BOOLEAN,
                ai_evaluation JSONB,
                status VARCHAR(20) DEFAULT 'not_started',
                current_round VARCHAR(20),
                current_round_order INTEGER DEFAULT 1,
                current_question_index INTEGER DEFAULT 0,
                total_questions INTEGER DEFAULT 0,
                round_start_times JSONB DEFAULT '{}',
                round_end_times JSONB DEFAULT '{}',
                proctoring_enabled BOOLEAN DEFAULT TRUE,
                camera_enabled BOOLEAN DEFAULT FALSE,
                screen_share_enabled BOOLEAN DEFAULT FALSE,
                proctoring_snapshots JSONB DEFAULT '[]',
                tab_switch_count INTEGER DEFAULT 0,
                copy_paste_count INTEGER DEFAULT 0,
                proctoring_violations JSONB DEFAULT '[]',
                last_heartbeat TIMESTAMP,
                browser_info JSONB,
                ip_address VARCHAR(50),
                resumed_count INTEGER DEFAULT 0,
                system_check_passed BOOLEAN DEFAULT FALSE,
                system_check_results JSONB DEFAULT '{}',
                auto_saved_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        print('  Created: assessment_attempts')
    except Exception as e:
        print(f'  assessment_attempts: {e}')

    # Create assessment_quiz_ans
    try:
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS public.assessment_quiz_ans (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                assessment_id UUID NOT NULL,
                attempt_id UUID NOT NULL,
                round_type VARCHAR(20) NOT NULL,
                round_order INTEGER NOT NULL,
                question_order INTEGER NOT NULL,
                question_type VARCHAR(30) NOT NULL,
                difficulty VARCHAR(10) NOT NULL DEFAULT 'medium',
                points INTEGER NOT NULL DEFAULT 10,
                time_limit_seconds INTEGER,
                question_text TEXT NOT NULL,
                options JSONB,
                correct_answer JSONB,
                expected_answer_points JSONB,
                evaluation_criteria TEXT,
                follow_up_questions JSONB,
                problem_title VARCHAR(255),
                input_format TEXT,
                output_format TEXT,
                constraints JSONB,
                sample_input TEXT,
                sample_output TEXT,
                test_cases JSONB,
                expected_time_complexity VARCHAR(50),
                expected_space_complexity VARCHAR(50),
                starter_code JSONB,
                tags JSONB DEFAULT '[]',
                candidate_answer_text TEXT,
                candidate_answer_video_url TEXT,
                candidate_selected_options JSONB,
                candidate_code_submission TEXT,
                candidate_code_language VARCHAR(30),
                candidate_test_results JSONB,
                time_taken_seconds INTEGER,
                answered_at TIMESTAMP,
                score DECIMAL(5, 2),
                points_earned DECIMAL(5, 2),
                is_correct BOOLEAN,
                feedback TEXT,
                strengths JSONB,
                improvements JSONB,
                scored_at TIMESTAMP,
                status VARCHAR(20) DEFAULT 'pending',
                is_flagged BOOLEAN DEFAULT FALSE,
                flag_reason TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        print('  Created: assessment_quiz_ans')
    except Exception as e:
        print(f'  assessment_quiz_ans: {e}')

    # Create assessment_results
    try:
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS public.assessment_results (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                attempt_id UUID NOT NULL UNIQUE,
                overall_score DECIMAL(5, 2) NOT NULL,
                pass_status VARCHAR(10) NOT NULL,
                passing_threshold DECIMAL(5, 2),
                hr_score DECIMAL(5, 2),
                hr_weightage INTEGER,
                hr_questions_total INTEGER,
                hr_questions_correct INTEGER,
                technical_score DECIMAL(5, 2),
                technical_weightage INTEGER,
                technical_questions_total INTEGER,
                technical_questions_correct INTEGER,
                coding_score DECIMAL(5, 2),
                coding_weightage INTEGER,
                coding_questions_total INTEGER,
                coding_tests_passed INTEGER,
                round_scores JSONB NOT NULL DEFAULT '[]',
                candidate_insights JSONB,
                skill_assessment JSONB,
                hiring_recommendation VARCHAR(20),
                recommendation_reason TEXT,
                summary TEXT,
                total_time_taken_seconds INTEGER,
                average_time_per_question INTEGER,
                time_management_rating VARCHAR(20),
                proctoring_score DECIMAL(5, 2),
                proctoring_flags JSONB,
                integrity_status VARCHAR(20) DEFAULT 'clean',
                evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                evaluated_by VARCHAR(50) DEFAULT 'scoring_agent'
            )
        ''')
        print('  Created: assessment_results')
    except Exception as e:
        print(f'  assessment_results: {e}')

    # Create indexes
    print('\nCreating indexes...')
    indexes = [
        'CREATE INDEX IF NOT EXISTS idx_invitations_assessment_id ON assessment_invitations(assessment_id)',
        'CREATE INDEX IF NOT EXISTS idx_invitations_tenant_id ON assessment_invitations(tenant_id)',
        'CREATE INDEX IF NOT EXISTS idx_invitations_token ON assessment_invitations(invitation_token)',
        'CREATE INDEX IF NOT EXISTS idx_invitations_email ON assessment_invitations(candidate_email)',
        'CREATE INDEX IF NOT EXISTS idx_attempts_invitation_id ON assessment_attempts(invitation_id)',
        'CREATE INDEX IF NOT EXISTS idx_quiz_ans_attempt_id ON assessment_quiz_ans(attempt_id)',
        'CREATE INDEX IF NOT EXISTS idx_quiz_ans_assessment_id ON assessment_quiz_ans(assessment_id)',
        'CREATE INDEX IF NOT EXISTS idx_results_attempt_id ON assessment_results(attempt_id)',
    ]
    for idx in indexes:
        try:
            await conn.execute(idx)
        except Exception as e:
            pass
    print('  Indexes created')

    await conn.close()
    print('\nMigration completed!')

if __name__ == "__main__":
    asyncio.run(create_tables())
