"""
Force migration script - creates assessment tables in tenant schema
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
SCHEMA_NAME = os.getenv('TENANT_SCHEMA_NAME', 'tenant_a963f6d5_9f21_4b3e_bbfd_3950dfcaa432')

async def run_migration():
    print("=" * 60)
    print("FORCE MIGRATION - Creating assessment tables")
    print("=" * 60)

    try:
        # Connect directly to the tenant database
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=DATABASE_NAME
        )

        print(f"\nConnected to database: {DATABASE_NAME}")
        print(f"Target schema: {SCHEMA_NAME}")

        # Enable uuid-ossp extension
        try:
            await conn.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
            print("UUID extension enabled")
        except Exception as e:
            print(f"UUID extension: {e}")

        # CREATE TABLE statements
        CREATE_STATEMENTS = [
            # assessments table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".assessments (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                tenant_id UUID,
                jd_id UUID,
                created_by UUID,
                title VARCHAR(255) NOT NULL,
                description TEXT,
                duration_minutes INTEGER DEFAULT 30,
                hr_enabled BOOLEAN DEFAULT TRUE,
                hr_percentage INTEGER DEFAULT 0,
                hr_topics JSONB DEFAULT '[]',
                technical_enabled BOOLEAN DEFAULT TRUE,
                technical_percentage INTEGER DEFAULT 0,
                technical_topics JSONB DEFAULT '[]',
                coding_enabled BOOLEAN DEFAULT FALSE,
                coding_percentage INTEGER DEFAULT 0,
                coding_topics JSONB DEFAULT '[]',
                coding_languages JSONB DEFAULT '[]',
                proctoring_enabled BOOLEAN DEFAULT TRUE,
                status VARCHAR(20) DEFAULT 'draft',
                published_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            ''',
            # assessment_invitations table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".assessment_invitations (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                assessment_id UUID NOT NULL,
                tenant_id UUID,
                invited_by UUID,
                candidate_name VARCHAR(255) NOT NULL,
                candidate_email VARCHAR(255) NOT NULL,
                resume_id UUID,
                invitation_token UUID DEFAULT uuid_generate_v4(),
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
            ''',
            # assessment_attempts table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".assessment_attempts (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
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
                round_start_times JSONB DEFAULT '{{"_": null}}'::jsonb,
                round_end_times JSONB DEFAULT '{{"_": null}}'::jsonb,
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
                system_check_results JSONB DEFAULT '{{"_": null}}'::jsonb,
                auto_saved_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            ''',
            # assessment_quiz_ans table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".assessment_quiz_ans (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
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
            ''',
            # assessment_results table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".assessment_results (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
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
            ''',
            # proctoring_settings table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".proctoring_settings (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                tenant_id UUID NOT NULL UNIQUE,
                proctoring_enabled BOOLEAN DEFAULT TRUE,
                webcam_monitoring BOOLEAN DEFAULT TRUE,
                screen_recording BOOLEAN DEFAULT TRUE,
                tab_switch_detection BOOLEAN DEFAULT TRUE,
                copy_paste_blocking BOOLEAN DEFAULT TRUE,
                browser_lockdown BOOLEAN DEFAULT FALSE,
                ai_cheating_prevention BOOLEAN DEFAULT TRUE,
                max_tab_switches INTEGER DEFAULT 3,
                max_violations_before_flag INTEGER DEFAULT 5,
                recording_retention_days INTEGER DEFAULT 90,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            ''',
            # proctoring_events table
            f'''
            CREATE TABLE IF NOT EXISTS "{SCHEMA_NAME}".proctoring_events (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                attempt_id UUID NOT NULL,
                tenant_id UUID NOT NULL,
                event_type VARCHAR(50) NOT NULL,
                severity VARCHAR(20) DEFAULT 'low',
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                details JSONB DEFAULT '{{}}',
                screenshot_url TEXT,
                client_info JSONB,
                reviewed BOOLEAN DEFAULT FALSE,
                reviewed_by UUID,
                reviewed_at TIMESTAMP,
                review_notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            '''
        ]

        INDEX_STATEMENTS = [
            f'CREATE INDEX IF NOT EXISTS idx_assessments_tenant_id ON "{SCHEMA_NAME}".assessments(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_assessments_jd_id ON "{SCHEMA_NAME}".assessments(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_assessments_status ON "{SCHEMA_NAME}".assessments(status)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_assessment_id ON "{SCHEMA_NAME}".assessment_invitations(assessment_id)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_tenant_id ON "{SCHEMA_NAME}".assessment_invitations(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_token ON "{SCHEMA_NAME}".assessment_invitations(invitation_token)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_email ON "{SCHEMA_NAME}".assessment_invitations(candidate_email)',
            f'CREATE INDEX IF NOT EXISTS idx_attempts_invitation_id ON "{SCHEMA_NAME}".assessment_attempts(invitation_id)',
            f'CREATE INDEX IF NOT EXISTS idx_quiz_ans_attempt_id ON "{SCHEMA_NAME}".assessment_quiz_ans(attempt_id)',
            f'CREATE INDEX IF NOT EXISTS idx_quiz_ans_assessment_id ON "{SCHEMA_NAME}".assessment_quiz_ans(assessment_id)',
            f'CREATE INDEX IF NOT EXISTS idx_results_attempt_id ON "{SCHEMA_NAME}".assessment_results(attempt_id)',
            f'CREATE INDEX IF NOT EXISTS idx_proctoring_settings_tenant ON "{SCHEMA_NAME}".proctoring_settings(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_proctoring_events_attempt ON "{SCHEMA_NAME}".proctoring_events(attempt_id)',
            f'CREATE INDEX IF NOT EXISTS idx_proctoring_events_tenant ON "{SCHEMA_NAME}".proctoring_events(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_proctoring_events_type ON "{SCHEMA_NAME}".proctoring_events(event_type)',
        ]

        TABLE_NAMES = [
            "assessments", "assessment_invitations", "assessment_attempts",
            "assessment_quiz_ans", "assessment_results", "proctoring_settings",
            "proctoring_events"
        ]

        # Run CREATE TABLE statements
        print("\nCreating tables...")
        for i, stmt in enumerate(CREATE_STATEMENTS):
            try:
                await conn.execute(stmt)
                table_name = TABLE_NAMES[i] if i < len(TABLE_NAMES) else f"table_{i+1}"
                print(f"  [{i+1}/{len(CREATE_STATEMENTS)}] Created: {table_name}")
            except Exception as e:
                print(f"  [{i+1}/{len(CREATE_STATEMENTS)}] Error: {e}")

        # Run INDEX statements
        print("\nCreating indexes...")
        for i, stmt in enumerate(INDEX_STATEMENTS):
            try:
                await conn.execute(stmt)
                print(f"  [{i+1}/{len(INDEX_STATEMENTS)}] Index created")
            except Exception as e:
                print(f"  [{i+1}/{len(INDEX_STATEMENTS)}] Index skip: {str(e)[:50]}")

        # Add missing columns to existing tables
        ALTER_STATEMENTS = [
            f'ALTER TABLE "{SCHEMA_NAME}".assessments ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{SCHEMA_NAME}".assessment_attempts ADD COLUMN IF NOT EXISTS status VARCHAR(20) DEFAULT \'not_started\'',
        ]

        print("\nAdding missing columns...")
        for i, stmt in enumerate(ALTER_STATEMENTS):
            try:
                await conn.execute(stmt)
                print(f"  [{i+1}/{len(ALTER_STATEMENTS)}] Column added")
            except Exception as e:
                print(f"  [{i+1}/{len(ALTER_STATEMENTS)}] Column skip: {str(e)[:50]}")

        await conn.close()
        print("\n" + "=" * 60)
        print("MIGRATION COMPLETE")
        print("Please restart your backend server now!")
        print("=" * 60)

    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(run_migration())
