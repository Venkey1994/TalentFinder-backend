"""
Tenant Database Manager
Handles dynamic connections to tenant-specific databases
With auto-migration support
"""
from typing import Optional, Dict, Set
from uuid import UUID
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, AsyncEngine
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text, event
from contextlib import asynccontextmanager
import asyncio

from app.config import settings
from app.utils.master_data_seeder import seed_master_data_in_schema, seed_master_data_in_database
from app.utils.auto_schema_sync import auto_sync_tenant_schema

# Schema version - increment this when adding new tables or columns
# This ensures existing tenants get new schema changes applied
SCHEMA_VERSION = 24  # Bumped to 24: force re-migration for tenants missing unit_consumption_logs table


class TenantDatabaseManager:
    """Manages database connections for multi-tenant isolation"""

    _engines: Dict[str, AsyncEngine] = {}
    _session_makers: Dict[str, sessionmaker] = {}
    _migrated_databases: Set[str] = set()  # Track which DBs have been migrated this session
    _migrations_in_progress: Set[str] = set()  # Track which schemas are currently being migrated


    @classmethod
    def get_connection_url(cls, database_name: str, database_host: str = None, database_port: int = None) -> str:
        """Build connection URL for tenant database"""
        # If database_host is localhost or 127.0.0.1, use main database host instead
        # (since tenant DBs are on same server as main DB)
        host = database_host or settings.DATABASE_HOST
        if host in ('localhost', '127.0.0.1', None, ''):
            host = settings.DATABASE_HOST

        port = database_port or settings.DATABASE_PORT
        user = settings.DATABASE_USER
        password = settings.DATABASE_PASSWORD

        return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{database_name}"

    @classmethod
    async def get_engine(cls, database_name: str, database_host: str = None, database_port: int = None) -> AsyncEngine:
        """Get or create engine for tenant database"""
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}"

        if cache_key not in cls._engines:
            url = cls.get_connection_url(database_name, database_host, database_port)
            cls._engines[cache_key] = create_async_engine(
                url,
                pool_size=10,
                max_overflow=20,
                pool_pre_ping=True,
                pool_recycle=1800,
                # Disable asyncpg prepared statement cache to prevent InvalidCachedStatementError
                connect_args={
                    "prepared_statement_cache_size": 0,
                    # Auto-terminate sessions idle in transaction for >60 seconds
                    # Prevents lock accumulation from abandoned transactions
                    "server_settings": {
                        "idle_in_transaction_session_timeout": "60000",  # 60 seconds in ms
                        "lock_timeout": "30000",  # 30 seconds default lock timeout
                    },
                },
            )

        return cls._engines[cache_key]

    @classmethod
    async def get_session_maker(cls, database_name: str, database_host: str = None, database_port: int = None) -> sessionmaker:
        """Get or create session maker for tenant database"""
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}"

        if cache_key not in cls._session_makers:
            engine = await cls.get_engine(database_name, database_host, database_port)
            cls._session_makers[cache_key] = sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )

        return cls._session_makers[cache_key]

    @classmethod
    async def run_auto_migration(cls, database_name: str, database_host: str = None, database_port: int = None) -> bool:
        """
        Run essential migrations on tenant database if not already done.
        Only runs once per database per application session per schema version.
        Uses in-progress tracking to prevent concurrent migrations causing deadlocks.
        """
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}/v{SCHEMA_VERSION}"

        # Fast path: Skip if already migrated this session
        if cache_key in cls._migrated_databases:
            return True

        # Skip if another request is already running migration for this database
        if cache_key in cls._migrations_in_progress:
            for _ in range(10):  # Wait up to 5 seconds
                await asyncio.sleep(0.5)
                if cache_key in cls._migrated_databases:
                    return True
            return True

        # Mark migration as in progress
        cls._migrations_in_progress.add(cache_key)

        print(f"[AUTO-MIGRATION] Running migrations for: {database_name} (schema v{SCHEMA_VERSION})")

        # CREATE TABLE statements for tables that may not exist
        CREATE_TABLE_STATEMENTS = [
            """
            CREATE TABLE IF NOT EXISTS assessments (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID,
                jd_id UUID,
                jd_version INTEGER DEFAULT 1,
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
                status VARCHAR(20) DEFAULT 'draft',
                published_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS assessment_invitations (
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
                candidate_seq_no INTEGER,
                candidate_display_id VARCHAR(20),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS assessment_attempts (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                invitation_id UUID NOT NULL,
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
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS jd_locations (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                jd_id UUID NOT NULL,
                location VARCHAR(255) NOT NULL,
                city VARCHAR(100),
                state VARCHAR(100),
                country VARCHAR(100),
                radius_km INTEGER,
                is_required BOOLEAN DEFAULT FALSE,
                is_primary BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS jd_versions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                jd_id UUID NOT NULL,
                tenant_id UUID NOT NULL,
                version_number INTEGER NOT NULL,
                published_by UUID NOT NULL,
                published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                title VARCHAR(255) NOT NULL,
                description TEXT NOT NULL,
                department VARCHAR(100),
                location VARCHAR(255),
                employment_type VARCHAR(50),
                remote_type VARCHAR(50),
                must_have_skills JSONB DEFAULT '[]',
                nice_to_have_skills JSONB DEFAULT '[]',
                education_requirements JSONB DEFAULT jsonb_build_object(),
                certifications JSONB DEFAULT '[]',
                experience_min INTEGER,
                experience_max INTEGER,
                domain_keywords JSONB DEFAULT '[]',
                job_level VARCHAR(50),
                industry_type VARCHAR(100),
                salary_min DECIMAL(12, 2),
                salary_max DECIMAL(12, 2),
                salary_currency VARCHAR(10) DEFAULT 'USD',
                compensation_type VARCHAR(20),
                assessment_guidance TEXT,
                internal_comments TEXT,
                must_have_comments JSONB DEFAULT '[]',
                nice_to_have_comments JSONB DEFAULT '[]',
                coding_required BOOLEAN DEFAULT FALSE,
                supported_languages JSONB DEFAULT '[]',
                allow_overqualified BOOLEAN DEFAULT TRUE,
                locations_snapshot JSONB DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS billing_transactions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                invoice_number VARCHAR(100) NOT NULL,
                transaction_id VARCHAR(100),
                external_transaction_id VARCHAR(255),
                transaction_type VARCHAR(50) DEFAULT 'subscription',
                status VARCHAR(50) DEFAULT 'paid',
                amount DECIMAL(12, 2) NOT NULL,
                currency VARCHAR(10) DEFAULT 'INR',
                tax_amount DECIMAL(12, 2) DEFAULT 0,
                discount_amount DECIMAL(12, 2) DEFAULT 0,
                total_amount DECIMAL(12, 2) NOT NULL,
                plan_id INTEGER,
                plan_name VARCHAR(255),
                addon_id INTEGER,
                addon_name VARCHAR(255),
                billing_interval VARCHAR(50),
                billing_period_start TIMESTAMP,
                billing_period_end TIMESTAMP,
                payment_method VARCHAR(100),
                card_last_four VARCHAR(4),
                card_brand VARCHAR(50),
                description TEXT,
                extra_data JSONB DEFAULT '{}',
                transaction_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS queued_plan_upgrades (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                current_plan_id INTEGER,
                current_plan_name VARCHAR(255),
                new_plan_id INTEGER NOT NULL,
                new_plan_name VARCHAR(255) NOT NULL,
                payment_amount DECIMAL(12, 2) NOT NULL,
                payment_currency VARCHAR(10) DEFAULT 'INR',
                payment_id VARCHAR(100),
                external_payment_id VARCHAR(255),
                billing_interval VARCHAR(50) NOT NULL,
                isolation_type VARCHAR(20) DEFAULT 'DATABASE',
                status VARCHAR(20) DEFAULT 'PENDING',
                auto_apply_date TIMESTAMP,
                terms_accepted BOOLEAN DEFAULT FALSE,
                terms_accepted_at TIMESTAMP,
                applied_at TIMESTAMP,
                cancelled_at TIMESTAMP,
                cancelled_reason TEXT,
                plan_quotas JSONB DEFAULT '{}',
                extra_data JSONB DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS assessment_quiz_ans (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                assessment_id UUID NOT NULL,
                attempt_id UUID NOT NULL,

                -- Question Info (populated by Question Generation Agent)
                round_type VARCHAR(20) NOT NULL,
                round_order INTEGER NOT NULL,
                question_order INTEGER NOT NULL,
                question_type VARCHAR(30) NOT NULL,
                difficulty VARCHAR(10) NOT NULL DEFAULT 'medium',
                points INTEGER NOT NULL DEFAULT 10,
                time_limit_seconds INTEGER,

                -- Question Content
                question_text TEXT NOT NULL,
                options JSONB,
                correct_answer JSONB,
                expected_answer_points JSONB,
                evaluation_criteria TEXT,
                follow_up_questions JSONB,

                -- Coding Specific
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

                -- Answer Info (populated when candidate answers)
                candidate_answer_text TEXT,
                candidate_answer_video_url TEXT,
                candidate_selected_options JSONB,
                candidate_code_submission TEXT,
                candidate_code_language VARCHAR(30),
                candidate_code_input TEXT,
                candidate_code_execution_status VARCHAR(30),
                candidate_code_execution_output TEXT,
                candidate_code_execution_error TEXT,
                candidate_test_results JSONB,
                time_taken_seconds INTEGER,
                answered_at TIMESTAMP,

                -- Scoring Info (populated by Scoring Agent)
                score DECIMAL(5, 2),
                points_earned DECIMAL(5, 2),
                is_correct BOOLEAN,
                feedback TEXT,
                strengths JSONB,
                improvements JSONB,
                scored_at TIMESTAMP,

                -- Status & Flags
                status VARCHAR(20) DEFAULT 'pending',
                is_flagged BOOLEAN DEFAULT FALSE,
                flag_reason TEXT,

                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS assessment_results (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                attempt_id UUID NOT NULL UNIQUE,

                -- Scores
                overall_score DECIMAL(5, 2) NOT NULL,
                pass_status VARCHAR(10) NOT NULL,
                passing_threshold DECIMAL(5, 2),

                -- Round Breakdown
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

                -- Detailed Analysis
                round_scores JSONB NOT NULL,
                candidate_insights JSONB,
                skill_assessment JSONB,
                hiring_recommendation VARCHAR(20),
                recommendation_reason TEXT,
                summary TEXT,

                -- Time Analysis
                total_time_taken_seconds INTEGER,
                average_time_per_question INTEGER,
                time_management_rating VARCHAR(20),

                -- Proctoring Summary
                proctoring_score DECIMAL(5, 2),
                proctoring_flags JSONB,
                integrity_status VARCHAR(20) DEFAULT 'clean',

                evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                evaluated_by VARCHAR(50) DEFAULT 'scoring_agent'
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS proctoring_events (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                attempt_id UUID,  -- nullable: set for assessment attempts, null for AI interview sessions
                ai_interview_session_id UUID,  -- nullable: set for AI interview events
                tenant_id UUID,
                event_type VARCHAR(50) NOT NULL,
                severity VARCHAR(20) DEFAULT 'low',
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                details JSONB DEFAULT '{}',
                screenshot_url TEXT,
                client_info JSONB,
                reviewed BOOLEAN DEFAULT FALSE,
                reviewed_by UUID,
                reviewed_at TIMESTAMP,
                review_notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                user_id UUID,
                action VARCHAR(100) NOT NULL,
                category VARCHAR(50) NOT NULL DEFAULT 'DATA_ACCESS',
                entity_type VARCHAR(50),
                entity_id UUID,
                details JSONB DEFAULT '{}',
                ip_address VARCHAR(50),
                user_agent TEXT,
                units_consumed INTEGER DEFAULT 0,
                unit_type VARCHAR(50),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS resume_upload_attempts (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL,
                user_email VARCHAR(255),
                user_name VARCHAR(255),
                upload_type VARCHAR(20) NOT NULL,
                batch_id UUID,
                file_name VARCHAR(255) NOT NULL,
                file_size INTEGER NOT NULL,
                file_type VARCHAR(20),
                content_type VARCHAR(100),
                validation_status VARCHAR(30) NOT NULL,
                rejection_reason TEXT,
                validation_details JSONB,
                resume_id UUID,
                ip_address VARCHAR(50),
                user_agent VARCHAR(500),
                tenant_status VARCHAR(20),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS resume_upload_batches (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                uploaded_by UUID NOT NULL,
                batch_name VARCHAR(255),
                total_files INTEGER NOT NULL,
                completed INTEGER DEFAULT 0,
                pending INTEGER DEFAULT 0,
                duplicates INTEGER DEFAULT 0,
                versions INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                source VARCHAR(50),
                status VARCHAR(20) DEFAULT 'processing',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS resume_upload_items (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                batch_id UUID NOT NULL,
                resume_id UUID,
                file_name VARCHAR(255) NOT NULL,
                status VARCHAR(20) DEFAULT 'pending',
                error_message TEXT,
                candidate_name VARCHAR(255),
                existing_location TEXT,
                version_info TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                processed_at TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS master_experience_levels (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                min_years INTEGER,
                max_years INTEGER,
                sort_order INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS master_education_levels (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                level INTEGER,
                sort_order INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS master_industry_types (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                description TEXT,
                sort_order INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS candidate_consent_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                candidate_id UUID,
                candidate_email VARCHAR(255) NOT NULL,
                candidate_name VARCHAR(255),
                feature_name VARCHAR(50) NOT NULL,
                feature_context_id UUID,
                feature_context_type VARCHAR(50),
                invitation_id UUID,
                consent_status BOOLEAN NOT NULL,
                consent_action VARCHAR(20) NOT NULL,
                terms_version VARCHAR(50),
                proctoring_consent BOOLEAN,
                data_processing_consent BOOLEAN,
                consent_text_snapshot TEXT,
                ip_address VARCHAR(50),
                user_agent TEXT,
                device_type VARCHAR(50),
                browser_name VARCHAR(50),
                browser_version VARCHAR(50),
                os_name VARCHAR(50),
                os_version VARCHAR(50),
                screen_resolution VARCHAR(50),
                device_fingerprint VARCHAR(255),
                session_id VARCHAR(255),
                request_id VARCHAR(100),
                audit_log_id UUID,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS consent_audit_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                action VARCHAR(50) NOT NULL,
                consent_log_id UUID,
                actor_type VARCHAR(50) NOT NULL,
                actor_id UUID,
                actor_email VARCHAR(255),
                actor_name VARCHAR(255),
                actor_role VARCHAR(50),
                feature_name VARCHAR(50),
                candidate_email VARCHAR(255),
                ip_address VARCHAR(50),
                user_agent TEXT,
                details JSONB DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS activity_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID,
                action VARCHAR(100) NOT NULL,
                entity_type VARCHAR(100),
                entity_id UUID,
                entity_name VARCHAR(255),
                details JSONB DEFAULT '{}',
                ip_address VARCHAR(50),
                user_agent TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS proctoring_settings (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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
                severity_minor_points INTEGER DEFAULT 1,
                severity_moderate_points INTEGER DEFAULT 2,
                severity_severe_points INTEGER DEFAULT 3,
                recording_retention_days INTEGER DEFAULT 90,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS scoring_batches (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL,
                jd_id UUID NOT NULL,
                jd_title VARCHAR(500),
                total_resumes INTEGER DEFAULT 0,
                queued INTEGER DEFAULT 0,
                processing INTEGER DEFAULT 0,
                completed INTEGER DEFAULT 0,
                failed INTEGER DEFAULT 0,
                status VARCHAR(50) DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                started_at TIMESTAMP,
                completed_at TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS scoring_batch_items (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                batch_id UUID NOT NULL,
                resume_id UUID NOT NULL,
                candidate_name VARCHAR(500),
                status VARCHAR(50) DEFAULT 'queued',
                score_id UUID,
                overall_score INTEGER,
                error_message TEXT,
                celery_task_id VARCHAR(255),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                started_at TIMESTAMP,
                completed_at TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS company_settings (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL UNIQUE,
                current_plan_id INTEGER,
                current_plan_name VARCHAR(255),
                subscription_status VARCHAR(50) NOT NULL DEFAULT 'trial',
                plan_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                plan_expiry_date TIMESTAMP,
                last_synced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status VARCHAR(50) NOT NULL DEFAULT 'trial',
                max_seats VARCHAR(20) DEFAULT '5',
                max_jobs VARCHAR(20) DEFAULT '5',
                max_resume_uploads VARCHAR(20) DEFAULT '100',
                max_resume_searches VARCHAR(20) DEFAULT '100',
                max_assessments VARCHAR(20) DEFAULT '10',
                max_ai_interviews VARCHAR(20) DEFAULT '10',
                addon_credits_ru INTEGER DEFAULT 0,
                addon_credits_rs INTEGER DEFAULT 0,
                addon_credits_as INTEGER DEFAULT 0,
                addon_credits_aiu INTEGER DEFAULT 0,
                addon_credits_seats INTEGER DEFAULT 0,
                addon_credits_jobs INTEGER DEFAULT 0,
                storage_limit_gb VARCHAR(20) DEFAULT '5',
                trial_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                trial_end_date TIMESTAMP,
                selected_plan_id INTEGER,
                selected_plan_name VARCHAR(255),
                selected_plan_price INTEGER,
                payment_status VARCHAR(50) DEFAULT 'none',
                payment_attempted_at TIMESTAMP,
                payment_reference VARCHAR(255),
                payment_method VARCHAR(100),
                cardholder_name VARCHAR(255),
                card_last_four VARCHAR(4),
                card_expiry VARCHAR(7),
                billing_address VARCHAR(500),
                billing_city VARCHAR(100),
                billing_zip VARCHAR(20),
                billing_country VARCHAR(100),
                company_name VARCHAR(255),
                website VARCHAR(500),
                contact_email VARCHAR(255),
                contact_phone VARCHAR(50),
                industry VARCHAR(100),
                company_size VARCHAR(50),
                founded_year VARCHAR(10),
                description VARCHAR(2000),
                logo_url VARCHAR(500),
                street_address VARCHAR(500),
                city VARCHAR(100),
                state VARCHAR(100),
                country VARCHAR(100),
                zip_code VARCHAR(20),
                assessment_hr_enabled BOOLEAN DEFAULT TRUE,
                assessment_hr_scoring_type VARCHAR(50) DEFAULT 'informational',
                assessment_technical_enabled BOOLEAN DEFAULT TRUE,
                assessment_technical_scoring_type VARCHAR(50) DEFAULT 'scored',
                assessment_coding_enabled BOOLEAN DEFAULT TRUE,
                assessment_coding_scoring_type VARCHAR(50) DEFAULT 'scored',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS tenant_unit_pools (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                total_allocated NUMERIC(10,2) NOT NULL DEFAULT 0,
                total_consumed NUMERIC(10,2) NOT NULL DEFAULT 0,
                total_adjusted NUMERIC(10,2) NOT NULL DEFAULT 0,
                addon_units_allocated NUMERIC(10,2) NOT NULL DEFAULT 0,
                addon_units_consumed NUMERIC(10,2) NOT NULL DEFAULT 0,
                addon_units_expired NUMERIC(10,2) NOT NULL DEFAULT 0,
                available_units NUMERIC(10,2) NOT NULL DEFAULT 0,
                plan_id UUID,
                billing_cycle_start TIMESTAMP,
                billing_cycle_end TIMESTAMP,
                subscription_type VARCHAR(20) DEFAULT 'MONTHLY',
                allocation_type VARCHAR(20),
                expiry_date TIMESTAMP,
                rollover_allowed BOOLEAN DEFAULT FALSE,
                last_reset_at TIMESTAMP,
                last_consumption_at TIMESTAMP,
                last_adjustment_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS unit_consumption_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                units_consumed NUMERIC(10,2) NOT NULL DEFAULT 1.0,
                status VARCHAR(30) NOT NULL,
                user_id UUID NOT NULL,
                user_email VARCHAR(255),
                user_name VARCHAR(255),
                team_id UUID,
                team_name VARCHAR(255),
                entity_type VARCHAR(50),
                entity_id UUID,
                entity_name VARCHAR(255),
                job_description_id UUID,
                candidate_id UUID,
                balance_before NUMERIC(10,2),
                balance_after NUMERIC(10,2),
                ip_address VARCHAR(50),
                user_agent VARCHAR(500),
                request_id VARCHAR(100),
                failure_reason TEXT,
                overall_score NUMERIC(5,2),
                audit_log_id UUID,
                control_plane_consumption_id VARCHAR(255),
                match_result VARCHAR(50),
                resume_version VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS unit_adjustment_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                action_type VARCHAR(20) NOT NULL,
                units_amount NUMERIC(10,2) NOT NULL,
                balance_before NUMERIC(10,2) NOT NULL,
                balance_after NUMERIC(10,2) NOT NULL,
                actor_type VARCHAR(20) NOT NULL,
                actor_id UUID,
                actor_email VARCHAR(255),
                actor_name VARCHAR(255),
                reason VARCHAR(100) NOT NULL,
                notes TEXT,
                reference_type VARCHAR(50),
                reference_id VARCHAR(100),
                ip_address VARCHAR(50),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS manual_refund_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                units_refunded NUMERIC(10,2) NOT NULL,
                reason TEXT NOT NULL,
                bi_staff_id UUID NOT NULL,
                bi_staff_email VARCHAR(255) NOT NULL,
                bi_staff_name VARCHAR(255),
                balance_before NUMERIC(10,2) NOT NULL,
                balance_after NUMERIC(10,2) NOT NULL,
                acknowledgement_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_ACKNOWLEDGEMENT',
                acknowledgement_reference VARCHAR(100),
                acknowledged_at TIMESTAMP,
                acknowledged_by_user_id UUID,
                acknowledged_by_email VARCHAR(255),
                acknowledged_by_name VARCHAR(255),
                acknowledgement_notes TEXT,
                adjustment_log_id UUID,
                is_correction BOOLEAN DEFAULT FALSE,
                corrects_refund_id UUID,
                correction_reason TEXT,
                request_ip VARCHAR(50),
                request_id VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS unit_pool_summaries (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                summary_date TIMESTAMP NOT NULL,
                units_consumed INTEGER DEFAULT 0,
                units_adjusted INTEGER DEFAULT 0,
                consumption_count INTEGER DEFAULT 0,
                blocked_attempts INTEGER DEFAULT 0,
                closing_balance INTEGER DEFAULT 0,
                top_users JSONB,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS unit_addons (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                requested_units NUMERIC(10,2) NOT NULL,
                approved_units NUMERIC(10,2),
                status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                unit_price NUMERIC(10,2),
                total_amount NUMERIC(10,2),
                valid_from TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                valid_until TIMESTAMP NOT NULL,
                expired_at TIMESTAMP,
                requested_by UUID NOT NULL,
                requested_by_email VARCHAR(255),
                requested_by_name VARCHAR(255),
                request_reason TEXT,
                approved_by UUID,
                approved_by_email VARCHAR(255),
                approved_by_name VARCHAR(255),
                approval_notes TEXT,
                approved_at TIMESTAMP,
                rejected_at TIMESTAMP,
                applied_to_pool BOOLEAN DEFAULT FALSE,
                applied_at TIMESTAMP,
                adjustment_log_id UUID,
                payment_reference VARCHAR(100),
                invoice_id VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS internal_support_tickets (
                id               UUID         NOT NULL DEFAULT gen_random_uuid(),
                ticket_number    VARCHAR(20)  NOT NULL,
                tenant_id        UUID         NOT NULL,
                created_by_id    UUID         NOT NULL,
                created_by_name  VARCHAR(255),
                created_by_email VARCHAR(255),
                assigned_to_id   UUID,
                assigned_to_name VARCHAR(255),
                title            VARCHAR(255) NOT NULL,
                description      TEXT         NOT NULL,
                category         VARCHAR(50)  NOT NULL DEFAULT 'general-inquiry',
                priority         VARCHAR(20)  NOT NULL DEFAULT 'medium',
                status           VARCHAR(20)  NOT NULL DEFAULT 'open',
                created_at       TIMESTAMP WITHOUT TIME ZONE,
                updated_at       TIMESTAMP WITHOUT TIME ZONE,
                PRIMARY KEY (id),
                UNIQUE (ticket_number)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS internal_ticket_responses (
                id         UUID         NOT NULL DEFAULT gen_random_uuid(),
                ticket_id  UUID         NOT NULL REFERENCES internal_support_tickets(id) ON DELETE CASCADE,
                user_id    UUID         NOT NULL,
                user_name  VARCHAR(255),
                user_role  VARCHAR(50),
                message    TEXT         NOT NULL,
                created_at TIMESTAMP WITHOUT TIME ZONE,
                PRIMARY KEY (id)
            )
            """,
        ]

        # ALTER TABLE statements to ensure all required columns exist
        ALTER_STATEMENTS = [
            # user_sessions table - add columns added after initial schema
            "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS location VARCHAR(255)",
            "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS user_agent TEXT",
            "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS is_current BOOLEAN DEFAULT false",
            "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            # audit_logs table - add category column for existing tenants
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS category VARCHAR(50) NOT NULL DEFAULT 'DATA_ACCESS'",
            # audit_logs table - add extended audit columns for existing tenants
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(50)",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS module_type VARCHAR(50)",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS session_start_time TIMESTAMP WITH TIME ZONE",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS interruption_time TIMESTAMP WITH TIME ZONE",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS session_end_time TIMESTAMP WITH TIME ZONE",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS total_session_duration INTEGER",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS error_origin VARCHAR(50)",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS error_code VARCHAR(100)",
            "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS refund_flag VARCHAR(10)",
            # jd_locations table - add radius_km for existing tenants
            "ALTER TABLE jd_locations ADD COLUMN IF NOT EXISTS radius_km INTEGER",
            # jd_versions table
            "ALTER TABLE jd_versions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]'",
            "ALTER TABLE jd_versions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT '[]'",
            # job_descriptions table
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT '[]'",
            # assessment_invitations table - core columns
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS invited_by UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS invitation_link TEXT",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_accepted BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_accepted_at TIMESTAMP",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_ip VARCHAR(50)",
            # assessment_invitations table - refund columns
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_status VARCHAR(20) DEFAULT 'none'",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_reason TEXT",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_by UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_at TIMESTAMP",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_by UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_at TIMESTAMP",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_rejection_reason TEXT",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS errors JSONB DEFAULT '[]'",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS candidate_seq_no INTEGER",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS candidate_display_id VARCHAR(20)",
            # assessment_quiz_ans table - answer locking for navigation
            "ALTER TABLE assessment_quiz_ans ADD COLUMN IF NOT EXISTS is_locked BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_input TEXT",
            "ALTER TABLE assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_execution_status VARCHAR(30)",
            "ALTER TABLE assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_execution_output TEXT",
            "ALTER TABLE assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_execution_error TEXT",
            # resumes table
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS uploaded_by UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS phone VARCHAR(50)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS current_title VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS current_company VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS previous_company VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS location VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS notice_period VARCHAR(50)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS professional_summary TEXT",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS experience JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS file_hash VARCHAR(64)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS extracted_text TEXT",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS embedding JSONB",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS parent_resume_id UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_duplicate BOOLEAN DEFAULT FALSE",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS duplicate_of UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS source VARCHAR(50) DEFAULT 'manual_upload'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS languages JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE",
            # Additional resume sections for comprehensive parsing
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS projects JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS publications JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS awards JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS hobbies JSONB DEFAULT '[]'",
            'ALTER TABLE resumes ADD COLUMN IF NOT EXISTS "references" JSONB DEFAULT \'[]\'',
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS volunteer_experience JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS achievements JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS linkedin_url VARCHAR(500)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS github_url VARCHAR(500)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS portfolio_url VARCHAR(500)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS objective TEXT",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS additional_info TEXT",
            # folders table
            "ALTER TABLE folders ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE folders ADD COLUMN IF NOT EXISTS created_by UUID",
            "ALTER TABLE folders ADD COLUMN IF NOT EXISTS resume_count INTEGER DEFAULT 0",
            # job_descriptions table
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS job_id VARCHAR(20)",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS creation_method VARCHAR(50) DEFAULT 'manual'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS creation_stage VARCHAR(20) DEFAULT 'create'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS coding_required BOOLEAN DEFAULT FALSE",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS supported_languages JSONB DEFAULT '[]'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS allow_overqualified BOOLEAN DEFAULT TRUE",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS compensation_type VARCHAR(20)",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS assessment_guidance TEXT",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS internal_comments TEXT",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS domain_keywords JSONB DEFAULT '[]'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS job_level VARCHAR(50)",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS industry_type VARCHAR(100)",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS current_version INTEGER DEFAULT 1",
            # job_descriptions table - embedding columns for AI Talent Match optimization
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding JSONB",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_model_name VARCHAR(100) DEFAULT 'bge-small-en-v1.5'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_model_version VARCHAR(20) DEFAULT '1.5'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_created_at TIMESTAMP",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_text_hash VARCHAR(64)",
            # assessments table
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS sequence_number INTEGER",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_id UUID",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_version INTEGER DEFAULT 1",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS created_by UUID",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_experience_level VARCHAR(50)",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_complexity VARCHAR(50)",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_primary_domain VARCHAR(100)",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_skill_depth JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_coding_required BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_supported_languages JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS hr_enabled BOOLEAN DEFAULT TRUE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS hr_percentage INTEGER DEFAULT 0",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS hr_topics JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS technical_enabled BOOLEAN DEFAULT TRUE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS technical_percentage INTEGER DEFAULT 0",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS technical_topics JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_enabled BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_percentage INTEGER DEFAULT 0",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_topics JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_languages JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS published_at TIMESTAMP",
            # jd_versions table
            "ALTER TABLE jd_versions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]'",
            # company_settings table - addon credits columns
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS addon_credits_ru INTEGER DEFAULT 0",
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS addon_credits_rs INTEGER DEFAULT 0",
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS addon_credits_as INTEGER DEFAULT 0",
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS addon_credits_aiu INTEGER DEFAULT 0",
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS addon_credits_seats INTEGER DEFAULT 0",
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS addon_credits_jobs INTEGER DEFAULT 0",
            # assessment_attempts table - new columns for proctoring and session management
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS current_round VARCHAR(20)",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS current_round_order INTEGER DEFAULT 1",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS current_question_index INTEGER DEFAULT 0",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS total_questions INTEGER DEFAULT 0",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS round_start_times JSONB DEFAULT '{}'",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS round_end_times JSONB DEFAULT '{}'",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS camera_enabled BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS screen_share_enabled BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS proctoring_snapshots JSONB DEFAULT '[]'",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS tab_switch_count INTEGER DEFAULT 0",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS copy_paste_count INTEGER DEFAULT 0",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS proctoring_violations JSONB DEFAULT '[]'",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS last_heartbeat TIMESTAMP",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS browser_info JSONB",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS ip_address VARCHAR(50)",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS resumed_count INTEGER DEFAULT 0",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS system_check_passed BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS system_check_results JSONB DEFAULT '{}'",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            "ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS questions_generated_at TIMESTAMP",
            # users table - view permission columns for granular RBAC
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE",
            # unit_consumption_logs - columns added after initial schema
            "ALTER TABLE unit_consumption_logs ADD COLUMN IF NOT EXISTS control_plane_consumption_id VARCHAR(255)",
            "ALTER TABLE unit_consumption_logs ADD COLUMN IF NOT EXISTS match_result VARCHAR(50)",
            "ALTER TABLE unit_consumption_logs ADD COLUMN IF NOT EXISTS resume_version VARCHAR(100)",
            # company_settings - store current billing interval for reliable downgrade/upgrade detection
            "ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS billing_interval VARCHAR(50) DEFAULT 'MONTHLY'",
        ]

        # Fix source column type if it's enum (convert to varchar)
        FIX_STATEMENTS = [
            "ALTER TABLE resumes ALTER COLUMN source TYPE VARCHAR(50) USING source::text",
            # company_settings quota columns: INTEGER → VARCHAR(20) to support "unlimited" string
            "ALTER TABLE company_settings ALTER COLUMN max_seats TYPE VARCHAR(20) USING max_seats::TEXT",
            "ALTER TABLE company_settings ALTER COLUMN max_jobs TYPE VARCHAR(20) USING max_jobs::TEXT",
            "ALTER TABLE company_settings ALTER COLUMN max_resume_uploads TYPE VARCHAR(20) USING max_resume_uploads::TEXT",
            "ALTER TABLE company_settings ALTER COLUMN max_resume_searches TYPE VARCHAR(20) USING max_resume_searches::TEXT",
            "ALTER TABLE company_settings ALTER COLUMN max_assessments TYPE VARCHAR(20) USING max_assessments::TEXT",
            "ALTER TABLE company_settings ALTER COLUMN max_ai_interviews TYPE VARCHAR(20) USING max_ai_interviews::TEXT",
            "ALTER TABLE company_settings ALTER COLUMN storage_limit_gb TYPE VARCHAR(20) USING storage_limit_gb::TEXT",
        ]

        # Index statements
        INDEX_STATEMENTS = [
            # Ensure unique constraint on company_settings.tenant_id to prevent duplicates
            "CREATE UNIQUE INDEX IF NOT EXISTS company_settings_tenant_id_key ON company_settings(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_id ON resumes(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_active ON resumes(tenant_id, is_active)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_uploaded_by ON resumes(uploaded_by)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_file_hash ON resumes(file_hash)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_status ON resumes(status)",
            "CREATE INDEX IF NOT EXISTS idx_billing_transactions_tenant_id ON billing_transactions(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_billing_transactions_invoice ON billing_transactions(invoice_number)",
            "CREATE INDEX IF NOT EXISTS idx_billing_transactions_date ON billing_transactions(transaction_date DESC)",
            "CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_tenant_id ON queued_plan_upgrades(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_status ON queued_plan_upgrades(status)",
            "CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_auto_apply ON queued_plan_upgrades(auto_apply_date)",
            # assessment_quiz_ans indexes
            "CREATE INDEX IF NOT EXISTS idx_quiz_ans_attempt_id ON assessment_quiz_ans(attempt_id)",
            "CREATE INDEX IF NOT EXISTS idx_quiz_ans_assessment_id ON assessment_quiz_ans(assessment_id)",
            "CREATE INDEX IF NOT EXISTS idx_quiz_ans_round_order ON assessment_quiz_ans(attempt_id, round_order, question_order)",
            "CREATE INDEX IF NOT EXISTS idx_quiz_ans_status ON assessment_quiz_ans(attempt_id, status)",
            # assessment_results indexes
            "CREATE INDEX IF NOT EXISTS idx_results_attempt_id ON assessment_results(attempt_id)",
            # assessment_invitations indexes
            "CREATE INDEX IF NOT EXISTS idx_invitations_assessment_id ON assessment_invitations(assessment_id)",
            "CREATE INDEX IF NOT EXISTS idx_invitations_tenant_id ON assessment_invitations(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_invitations_token ON assessment_invitations(invitation_token)",
            "CREATE INDEX IF NOT EXISTS idx_invitations_email ON assessment_invitations(candidate_email)",
            # assessment_attempts indexes
            "CREATE INDEX IF NOT EXISTS idx_attempts_invitation_id ON assessment_attempts(invitation_id)",
            # assessments indexes
            "CREATE INDEX IF NOT EXISTS idx_assessments_tenant_id ON assessments(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_assessments_jd_id ON assessments(jd_id)",
            "CREATE INDEX IF NOT EXISTS idx_assessments_status ON assessments(status)",
            # resume_upload_attempts indexes
            "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_tenant_id ON resume_upload_attempts(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_user_id ON resume_upload_attempts(user_id)",
            "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_created_at ON resume_upload_attempts(created_at)",
            # scoring_batches indexes
            "CREATE INDEX IF NOT EXISTS idx_scoring_batches_tenant_id ON scoring_batches(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_scoring_batches_jd_id ON scoring_batches(jd_id)",
            "CREATE INDEX IF NOT EXISTS idx_scoring_batches_status ON scoring_batches(status)",
            "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_batch_id ON scoring_batch_items(batch_id)",
            "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_resume_id ON scoring_batch_items(resume_id)",
            "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_status ON scoring_batch_items(status)",
            # job_descriptions embedding indexes for AI Talent Match
            "CREATE INDEX IF NOT EXISTS idx_job_descriptions_embedding_text_hash ON job_descriptions(embedding_text_hash)",
            "CREATE INDEX IF NOT EXISTS idx_job_descriptions_tenant_id ON job_descriptions(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_job_descriptions_id_tenant ON job_descriptions(id, tenant_id)",
            # internal_support_tickets indexes
            "CREATE INDEX IF NOT EXISTS idx_internal_tickets_tenant ON internal_support_tickets(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_internal_tickets_status ON internal_support_tickets(status)",
            "CREATE INDEX IF NOT EXISTS idx_internal_ticket_responses_ticket ON internal_ticket_responses(ticket_id)",
        ]

        try:
            engine = await cls.get_engine(database_name, database_host, database_port)

            # ── Phase 1: ALTER TABLE (ADD COLUMN) ───────────────────────────────────
            # Run each statement in its own autocommit transaction so that
            # AccessExclusiveLock on each table is released immediately after the
            # statement completes.  Holding all these locks inside a single long
            # transaction (alongside data-migration UPDATEs) would block concurrent
            # app queries (e.g. SELECT on assessment_invitations) for 10–30 s.
            success_count = 0
            async with engine.connect() as _ac:
                await _ac.execute(text("SET lock_timeout = '3s'"))
                for stmt in ALTER_STATEMENTS:
                    try:
                        await _ac.execute(text(stmt))
                        await _ac.commit()
                        success_count += 1
                    except Exception:
                        try:
                            await _ac.rollback()
                        except Exception:
                            pass
                        # reset lock_timeout after rollback clears session state
                        try:
                            await _ac.execute(text("SET lock_timeout = '3s'"))
                        except Exception:
                            pass

            async with engine.begin() as conn:
                # Set lock_timeout to prevent indefinite waits on CREATE TABLE / CREATE INDEX
                await conn.execute(text("SET lock_timeout = '10s'"))

                # NOTE: Each potentially-failing block uses conn.begin_nested() (SAVEPOINT)
                # so that individual failures don't abort the entire PostgreSQL transaction.

                # Run CREATE TABLE statements first
                create_count = 0
                for stmt in CREATE_TABLE_STATEMENTS:
                    try:
                        async with conn.begin_nested():
                            await conn.execute(text(stmt))
                        create_count += 1
                    except Exception as _create_err:
                        # IF NOT EXISTS means this only fires for real errors, not pre-existing tables
                        print(f"[AUTO-MIGRATION] Warning: CREATE TABLE failed (non-fatal): {_create_err}")

                # Create index for jd_locations
                try:
                    async with conn.begin_nested():
                        await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON jd_locations(jd_id)"))
                except Exception:
                    pass

                # Create indexes for jd_versions
                for idx_stmt in [
                    "CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON jd_versions(jd_id)",
                    "CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant_id ON jd_versions(tenant_id)",
                ]:
                    try:
                        async with conn.begin_nested():
                            await conn.execute(text(idx_stmt))
                    except Exception:
                        pass

                # Run FIX statements (fix column types)
                for stmt in FIX_STATEMENTS:
                    try:
                        async with conn.begin_nested():
                            await conn.execute(text(stmt))
                    except Exception:
                        pass  # May fail if column doesn't exist or is already correct type

                # Run INDEX statements
                for stmt in INDEX_STATEMENTS:
                    try:
                        async with conn.begin_nested():
                            await conn.execute(text(stmt))
                    except Exception:
                        pass  # Index may already exist

                # DATA MIGRATION: Populate job_id for existing JDs that don't have it
                try:
                    async with conn.begin_nested():
                        _has_jd_table = await conn.execute(text("""
                            SELECT EXISTS (
                                SELECT FROM information_schema.tables
                                WHERE table_schema = current_schema() AND table_name = 'job_descriptions'
                            )
                        """))
                        if _has_jd_table.scalar():
                            result = await conn.execute(text("""
                                SELECT id FROM job_descriptions
                                WHERE job_id IS NULL
                                ORDER BY created_at ASC
                            """))
                            jds_without_job_id = result.fetchall()

                            if jds_without_job_id:
                                max_result = await conn.execute(text("""
                                    SELECT COALESCE(MAX(CAST(REPLACE(job_id, 'JD-', '') AS INTEGER)), 0)
                                    FROM job_descriptions
                                    WHERE job_id IS NOT NULL AND job_id LIKE 'JD-%%'
                                """))
                                current_max = max_result.scalar() or 0

                                for idx, (jd_id,) in enumerate(jds_without_job_id, start=1):
                                    new_job_id = f"JD-{str(current_max + idx).zfill(3)}"
                                    await conn.execute(text("""
                                        UPDATE job_descriptions SET job_id = :job_id WHERE id = :id
                                    """), {"job_id": new_job_id, "id": jd_id})

                                print(f"[AUTO-MIGRATION] Populated job_id for {len(jds_without_job_id)} existing JDs")
                except Exception as e:
                    print(f"[AUTO-MIGRATION] job_id population warning: {e}")

                # DATA MIGRATION: Populate sequence_number for existing Assessments that don't have it
                try:
                    async with conn.begin_nested():
                        result = await conn.execute(text("""
                            SELECT id FROM assessments
                            WHERE sequence_number IS NULL
                            ORDER BY created_at ASC
                        """))
                        assessments_without_seq = result.fetchall()

                        if assessments_without_seq:
                            max_result = await conn.execute(text("""
                                SELECT COALESCE(MAX(sequence_number), 0)
                                FROM assessments
                                WHERE sequence_number IS NOT NULL
                            """))
                            current_max = max_result.scalar() or 0

                            for idx, (assessment_id,) in enumerate(assessments_without_seq, start=1):
                                new_seq = current_max + idx
                                await conn.execute(text("""
                                    UPDATE assessments SET sequence_number = :seq WHERE id = :id
                                """), {"seq": new_seq, "id": assessment_id})

                            print(f"[AUTO-MIGRATION] Populated sequence_number for {len(assessments_without_seq)} existing Assessments")
                except Exception as e:
                    print(f"[AUTO-MIGRATION] Assessment sequence_number population warning: {e}")

                # DATA MIGRATION: Grant view permissions to tenant admins and users with RUN permissions
                try:
                    async with conn.begin_nested():
                        has_users_table = await conn.execute(text("""
                            SELECT EXISTS (
                                SELECT FROM information_schema.tables
                                WHERE table_schema = current_schema() AND table_name = 'users'
                            )
                        """))
                        if has_users_table.scalar():
                            result = await conn.execute(text("""
                                UPDATE users
                                SET can_view_scoring = true, can_view_ai_match = true
                                WHERE role = 'tenant_admin'
                                AND (can_view_scoring = false OR can_view_ai_match = false)
                            """))
                            admin_count = result.rowcount

                            result = await conn.execute(text("""
                                UPDATE users
                                SET can_view_scoring = true
                                WHERE can_run_scoring = true AND can_view_scoring = false
                            """))
                            scoring_count = result.rowcount

                            result = await conn.execute(text("""
                                UPDATE users
                                SET can_view_ai_match = true
                                WHERE can_run_ai_match = true AND can_view_ai_match = false
                            """))
                            match_count = result.rowcount

                            result = await conn.execute(text("""
                                UPDATE users
                                SET permissions = permissions ||
                                    jsonb_build_object(
                                        'can_view_scoring', can_view_scoring,
                                        'can_view_ai_match', can_view_ai_match
                                    )
                                WHERE NOT (permissions ? 'can_view_scoring' AND permissions ? 'can_view_ai_match')
                            """))
                            jsonb_count = result.rowcount

                            if admin_count > 0 or scoring_count > 0 or match_count > 0:
                                print(f"[AUTO-MIGRATION] Granted view permissions: {admin_count} admins, {scoring_count} scoring users, {match_count} match users")
                            if jsonb_count > 0:
                                print(f"[AUTO-MIGRATION] Synced JSONB for {jsonb_count} users")
                except Exception as e:
                    print(f"[AUTO-MIGRATION] Permission grant warning (non-fatal): {e}")

                # DATA MIGRATION: Fix any duplicate sequence_numbers in assessments
                try:
                    async with conn.begin_nested():
                        dup_result = await conn.execute(text("""
                            SELECT sequence_number, COUNT(*) as cnt
                            FROM assessments
                            WHERE sequence_number IS NOT NULL
                            GROUP BY sequence_number
                            HAVING COUNT(*) > 1
                        """))
                        duplicates = dup_result.fetchall()

                        if duplicates:
                            print(f"[AUTO-MIGRATION] Found {len(duplicates)} duplicate sequence_numbers, fixing...")
                            await conn.execute(text("""
                                WITH renumbered AS (
                                    SELECT id,
                                           ROW_NUMBER() OVER (ORDER BY created_at ASC) as new_seq
                                    FROM assessments
                                )
                                UPDATE assessments
                                SET sequence_number = renumbered.new_seq
                                FROM renumbered
                                WHERE assessments.id = renumbered.id
                            """))
                            print(f"[AUTO-MIGRATION] Fixed duplicate sequence_numbers by renumbering all assessments")
                except Exception as e:
                    print(f"[AUTO-MIGRATION] Duplicate sequence_number fix warning: {e}")

                # DATA MIGRATION: Add unique constraint on (tenant_id, sequence_number) if not exists
                try:
                    async with conn.begin_nested():
                        constraint_check = await conn.execute(text("""
                            SELECT 1 FROM pg_constraint
                            WHERE conname = 'uq_assessments_tenant_sequence'
                        """))
                        if not constraint_check.fetchone():
                            await conn.execute(text("""
                                DROP INDEX IF EXISTS ix_assessments_tenant_sequence
                            """))
                            await conn.execute(text("""
                                ALTER TABLE assessments
                                ADD CONSTRAINT uq_assessments_tenant_sequence
                                UNIQUE (tenant_id, sequence_number)
                            """))
                            print(f"[AUTO-MIGRATION] Added unique constraint on assessments(tenant_id, sequence_number)")
                except Exception as e:
                    print(f"[AUTO-MIGRATION] Unique constraint warning: {e}")

                # CRITICAL: Drop ALL problematic FK constraints
                # These FKs fail in multi-tenant isolation because:
                # 1. *_user_id/*_created_by/*_invited_by references users table, but user may not exist in tenant DB
                # 2. *_tenant_id references tenants table which doesn't exist in tenant DB
                # 3. Any FK referencing cross-schema tables
                FK_CONSTRAINTS_TO_DROP = [
                    # job_descriptions
                    ("job_descriptions", "job_descriptions_created_by_fkey"),
                    ("job_descriptions", "job_descriptions_tenant_id_fkey"),
                    # assessments
                    ("assessments", "assessments_created_by_fkey"),
                    ("assessments", "assessments_tenant_id_fkey"),
                    ("assessments", "assessments_jd_id_fkey"),
                    # assessment_invitations
                    ("assessment_invitations", "assessment_invitations_invited_by_fkey"),
                    ("assessment_invitations", "assessment_invitations_tenant_id_fkey"),
                    ("assessment_invitations", "assessment_invitations_refund_requested_by_fkey"),
                    ("assessment_invitations", "assessment_invitations_refund_processed_by_fkey"),
                    # audit_logs
                    ("audit_logs", "audit_logs_user_id_fkey"),
                    ("audit_logs", "audit_logs_tenant_id_fkey"),
                    # activity_logs
                    ("activity_logs", "activity_logs_user_id_fkey"),
                    ("activity_logs", "activity_logs_tenant_id_fkey"),
                    # resumes
                    ("resumes", "resumes_uploaded_by_fkey"),
                    ("resumes", "resumes_tenant_id_fkey"),
                    # resume_scores
                    ("resume_scores", "resume_scores_scored_by_fkey"),
                    ("resume_scores", "resume_scores_tenant_id_fkey"),
                    # users
                    ("users", "users_tenant_id_fkey"),
                    # teams
                    ("teams", "teams_tenant_id_fkey"),
                    ("team_membership_history", "team_membership_history_tenant_id_fkey"),
                    ("team_membership_history", "team_membership_history_user_id_fkey"),
                    # folders
                    ("folders", "folders_tenant_id_fkey"),
                    ("folders", "folders_created_by_fkey"),
                    # proctoring
                    ("proctoring_events", "proctoring_events_tenant_id_fkey"),
                    ("proctoring_events", "proctoring_events_reviewed_by_fkey"),
                    ("proctoring_settings", "proctoring_settings_tenant_id_fkey"),
                    # agreement & consent
                    ("tenant_agreement_logs", "tenant_agreement_logs_tenant_id_fkey"),
                    ("tenant_agreement_logs", "tenant_agreement_logs_user_id_fkey"),
                    ("agreement_audit_logs", "agreement_audit_logs_tenant_id_fkey"),
                    ("agreement_audit_logs", "agreement_audit_logs_user_id_fkey"),
                    ("candidate_consent_logs", "candidate_consent_logs_tenant_id_fkey"),
                    ("consent_audit_logs", "consent_audit_logs_tenant_id_fkey"),
                    ("consent_audit_logs", "consent_audit_logs_user_id_fkey"),
                    # unit pool
                    ("tenant_unit_pools", "tenant_unit_pools_tenant_id_fkey"),
                    ("unit_consumption_logs", "unit_consumption_logs_tenant_id_fkey"),
                    ("unit_consumption_logs", "unit_consumption_logs_user_id_fkey"),
                    ("unit_adjustment_logs", "unit_adjustment_logs_tenant_id_fkey"),
                    ("unit_adjustment_logs", "unit_adjustment_logs_adjusted_by_fkey"),
                    ("manual_refund_logs", "manual_refund_logs_tenant_id_fkey"),
                    # company_settings
                    ("company_settings", "company_settings_tenant_id_fkey"),
                    # billing
                    ("billing_transactions", "billing_transactions_tenant_id_fkey"),
                    # ai_talent_match
                    ("ai_talent_match_sessions", "ai_talent_match_sessions_tenant_id_fkey"),
                    ("ai_talent_match_sessions", "ai_talent_match_sessions_created_by_fkey"),
                    # bulk scoring
                    ("bulk_scoring_jobs", "bulk_scoring_jobs_tenant_id_fkey"),
                    ("bulk_scoring_jobs", "bulk_scoring_jobs_created_by_fkey"),
                    ("scoring_batches", "scoring_batches_tenant_id_fkey"),
                    ("scoring_batches", "scoring_batches_created_by_fkey"),
                ]
                print(f"[AUTO-MIGRATION] Applied {success_count} column updates in {database_name}")

            # ── Phase 3: FK drops (each in its own autocommit transaction) ─────────
            # Like ADD COLUMN, DROP CONSTRAINT holds AccessExclusiveLock.  Running
            # these inside the main data-migration transaction would keep that lock
            # for the entire duration of the UPDATEs above.
            fk_dropped = 0
            async with engine.connect() as _fk_conn:
                await _fk_conn.execute(text("SET lock_timeout = '3s'"))
                for table_name, constraint_name in FK_CONSTRAINTS_TO_DROP:
                    try:
                        await _fk_conn.execute(text(
                            f'ALTER TABLE IF EXISTS {table_name} DROP CONSTRAINT IF EXISTS {constraint_name}'
                        ))
                        await _fk_conn.commit()
                        fk_dropped += 1
                    except Exception:
                        try:
                            await _fk_conn.rollback()
                        except Exception:
                            pass
                        try:
                            await _fk_conn.execute(text("SET lock_timeout = '3s'"))
                        except Exception:
                            pass
            print(f"[AUTO-MIGRATION] Dropped {fk_dropped} FK constraints in {database_name}")

            # AUTO-SYNC: Automatically sync any new columns from SQLAlchemy models
            # This eliminates the need to manually add ALTER TABLE statements
            try:
                async with engine.begin() as sync_conn:
                    await sync_conn.execute(text("SET lock_timeout = '5s'"))
                    sync_result = await auto_sync_tenant_schema(sync_conn, schema_name=None)
                    tables_created = sync_result.get('total_tables_created', 0)
                    columns_added = sync_result.get('total_columns_added', 0)
                    if tables_created > 0:
                        print(f"[AUTO-SYNC] Created {tables_created} tables in {database_name}: {sync_result.get('tables_created', [])}")
                    if columns_added > 0:
                        print(f"[AUTO-SYNC] Added {columns_added} columns in {database_name}")
            except Exception as sync_error:
                # Don't fail migration if auto-sync fails - manual ALTER statements are still there
                print(f"[AUTO-SYNC] Warning during auto-sync (non-fatal): {sync_error}")

            # Seed master data in a SEPARATE transaction after migration completes
            try:
                async with engine.begin() as conn2:
                    await seed_master_data_in_database(conn2)
            except Exception as seed_error:
                # Don't fail migration if seeding fails - just log it
                print(f"[MASTER-DATA] Failed to seed master data (non-fatal): {seed_error}")

            # Mark as migrated and remove in-progress flag
            cls._migrated_databases.add(cache_key)
            cls._migrations_in_progress.discard(cache_key)
            return True

        except Exception as e:
            print(f"[AUTO-MIGRATION] Error migrating {database_name}: {e}")
            cls._migrations_in_progress.discard(cache_key)
            return False

    @classmethod
    @asynccontextmanager
    async def get_tenant_session(cls, database_name: str, database_host: str = None, database_port: int = None):
        """Get async session for tenant database with auto-migration"""
        # Run auto-migration on first connection
        await cls.run_auto_migration(database_name, database_host, database_port)

        session_maker = await cls.get_session_maker(database_name, database_host, database_port)
        async with session_maker() as session:
            try:
                yield session
            finally:
                await session.close()

    @classmethod
    async def close_all(cls):
        """Close all cached connections"""
        for engine in cls._engines.values():
            await engine.dispose()
        cls._engines.clear()
        cls._session_makers.clear()
        cls._migrated_databases.clear()

    @classmethod
    def clear_migration_cache(cls, database_name: str = None, schema_name: str = None, database_host: str = None, database_port: int = None):
        """
        Clear migration cache for a specific database/schema or all.
        This forces migrations to run again on next connection.
        """
        if database_name:
            # Clear specific database cache
            host = database_host or settings.DATABASE_HOST
            port = database_port or settings.DATABASE_PORT

            # Try both database-only and schema-specific cache keys
            cache_keys_to_remove = []
            for key in cls._migrated_databases:
                if database_name in key:
                    if schema_name:
                        if schema_name in key:
                            cache_keys_to_remove.append(key)
                    else:
                        cache_keys_to_remove.append(key)

            for key in cache_keys_to_remove:
                cls._migrated_databases.discard(key)
                print(f"[MIGRATION-CACHE] Cleared cache for: {key}")

            if not cache_keys_to_remove:
                print(f"[MIGRATION-CACHE] No cache entries found for: {database_name}")
        else:
            # Clear all migration cache
            count = len(cls._migrated_databases)
            cls._migrated_databases.clear()
            print(f"[MIGRATION-CACHE] Cleared all {count} cached migrations")


    @classmethod
    async def set_search_path(cls, session: AsyncSession, schema_name: str):
        """Set search path for schema isolation"""
        from sqlalchemy import text
        await session.execute(text(f'SET search_path TO "{schema_name}", public'))

    @classmethod
    async def run_schema_migration(cls, database_name: str, schema_name: str, database_host: str = None, database_port: int = None) -> bool:
        """
        Run essential migrations for a specific schema.
        Only runs once per schema per application session per schema version.
        Uses in-progress tracking to prevent concurrent migrations causing deadlocks.
        """
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}/{schema_name}/v{SCHEMA_VERSION}"

        # Fast path: Skip if already migrated this session
        if cache_key in cls._migrated_databases:
            return True

        # Warm-schema probe: if the critical tables already exist, skip DDL entirely.
        # Without this, every uvicorn worker runs 35 CREATE TABLE IF NOT EXISTS on the
        # first request per tenant on cold start — even though the tables are already
        # there. Those CREATE TABLE statements take AccessExclusiveLock, so concurrent
        # workers serialize on DDL and other queries hit `lock_timeout` (observed as
        # LockNotAvailableError on /api/v1/dashboard after a server restart).
        try:
            _engine = await cls.get_engine(database_name, database_host, database_port)
            async with _engine.connect() as _probe_conn:
                _probe = await _probe_conn.execute(text(f"""
                    SELECT
                        EXISTS (SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'audit_logs') AS a,
                        EXISTS (SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'unit_consumption_logs') AS b,
                        EXISTS (SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'tenant_unit_pools') AS c
                """))
                _row = _probe.first()
                if _row and _row.a and _row.b and _row.c:
                    cls._migrated_databases.add(cache_key)
                    return True
        except Exception as _probe_err:
            # Probe failed (schema missing, network blip, etc.) — fall through to the
            # full migration path, which handles schema creation itself.
            print(f"[AUTO-MIGRATION] Warm-schema probe failed for {schema_name}: {_probe_err}")

        # Skip if another request is already running migration for this schema
        # This prevents deadlocks from concurrent CREATE TABLE statements
        if cache_key in cls._migrations_in_progress:
            # Wait briefly for the other migration to complete, then check cache
            for _ in range(10):  # Wait up to 5 seconds
                await asyncio.sleep(0.5)
                if cache_key in cls._migrated_databases:
                    return True
            # Migration didn't complete within 5 seconds — verify critical tables
            # actually exist rather than blindly returning True, which would let
            # the request proceed with potentially missing tables.
            try:
                _engine = await cls.get_engine(database_name, database_host, database_port)
                async with _engine.begin() as _check_conn:
                    for _tbl in ["unit_consumption_logs", "tenant_unit_pools", "audit_logs"]:
                        _exists = await _check_conn.execute(text(f"""
                            SELECT EXISTS (
                                SELECT FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = '{_tbl}'
                            )
                        """))
                        if not _exists.scalar():
                            # Tables still missing; don't cache — next request retries migration
                            return False
                # All critical tables confirmed present; cache and proceed
                cls._migrated_databases.add(cache_key)
                return True
            except Exception:
                return False  # Cannot verify; let caller decide but don't cache

        # Mark migration as in progress
        cls._migrations_in_progress.add(cache_key)

        print(f"[AUTO-MIGRATION] Running schema migrations for: {database_name}.{schema_name} (schema v{SCHEMA_VERSION})")

        # CREATE TABLE statements for tables that may not exist
        CREATE_TABLE_STATEMENTS = [
            f"""
            CREATE SCHEMA IF NOT EXISTS "{schema_name}"
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".users (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID,
                email VARCHAR(255) NOT NULL,
                password VARCHAR(255),
                password_hash VARCHAR(255),
                full_name VARCHAR(255) NOT NULL DEFAULT '',
                avatar_url TEXT,
                phone VARCHAR(50),
                job_title VARCHAR(255),
                department VARCHAR(255),
                role VARCHAR(50) NOT NULL DEFAULT 'recruiter',
                permissions JSONB DEFAULT '{{}}',
                is_active BOOLEAN DEFAULT TRUE,
                is_verified BOOLEAN DEFAULT FALSE,
                verification_token VARCHAR(255),
                last_login TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT "{schema_name}_users_email_unique" UNIQUE (email)
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".assessments (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID,
                jd_id UUID,
                jd_version INTEGER DEFAULT 1,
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
                status VARCHAR(20) DEFAULT 'draft',
                published_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".assessment_invitations (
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
                candidate_seq_no INTEGER,
                candidate_display_id VARCHAR(20),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".assessment_attempts (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                invitation_id UUID NOT NULL,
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
                round_start_times JSONB DEFAULT '{{}}'::jsonb,
                round_end_times JSONB DEFAULT '{{}}'::jsonb,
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
                system_check_results JSONB DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".assessment_quiz_ans (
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
                candidate_code_input TEXT,
                candidate_code_execution_status VARCHAR(30),
                candidate_code_execution_output TEXT,
                candidate_code_execution_error TEXT,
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
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".assessment_results (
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
                round_scores JSONB NOT NULL,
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
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".proctoring_events (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                attempt_id UUID,  -- nullable: set for assessment attempts, null for AI interview sessions
                ai_interview_session_id UUID,  -- nullable: set for AI interview events
                tenant_id UUID,
                event_type VARCHAR(50) NOT NULL,
                severity VARCHAR(20) DEFAULT 'low',
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                details JSONB DEFAULT '{{}}'::jsonb,
                screenshot_url TEXT,
                client_info JSONB,
                reviewed BOOLEAN DEFAULT FALSE,
                reviewed_by UUID,
                reviewed_at TIMESTAMP,
                review_notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".proctoring_settings (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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
                severity_minor_points INTEGER DEFAULT 1,
                severity_moderate_points INTEGER DEFAULT 2,
                severity_severe_points INTEGER DEFAULT 3,
                recording_retention_days INTEGER DEFAULT 90,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".audit_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                user_id UUID,
                action VARCHAR(100) NOT NULL,
                category VARCHAR(50) NOT NULL DEFAULT 'DATA_ACCESS',
                entity_type VARCHAR(50),
                entity_id UUID,
                details JSONB DEFAULT '{{}}',
                ip_address VARCHAR(50),
                user_agent TEXT,
                units_consumed INTEGER DEFAULT 0,
                unit_type VARCHAR(50),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".jd_locations (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                jd_id UUID NOT NULL,
                location VARCHAR(255) NOT NULL,
                city VARCHAR(100),
                state VARCHAR(100),
                country VARCHAR(100),
                radius_km INTEGER,
                is_required BOOLEAN DEFAULT FALSE,
                is_primary BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".jd_versions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                jd_id UUID NOT NULL,
                tenant_id UUID NOT NULL,
                version_number INTEGER NOT NULL,
                published_by UUID NOT NULL,
                published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                title VARCHAR(255) NOT NULL,
                description TEXT NOT NULL,
                department VARCHAR(100),
                location VARCHAR(255),
                employment_type VARCHAR(50),
                remote_type VARCHAR(50),
                must_have_skills JSONB DEFAULT '[]',
                nice_to_have_skills JSONB DEFAULT '[]',
                education_requirements JSONB DEFAULT jsonb_build_object(),
                certifications JSONB DEFAULT '[]',
                experience_min INTEGER,
                experience_max INTEGER,
                domain_keywords JSONB DEFAULT '[]',
                job_level VARCHAR(50),
                industry_type VARCHAR(100),
                salary_min DECIMAL(12, 2),
                salary_max DECIMAL(12, 2),
                salary_currency VARCHAR(10) DEFAULT 'USD',
                compensation_type VARCHAR(20),
                assessment_guidance TEXT,
                internal_comments TEXT,
                must_have_comments JSONB DEFAULT '[]',
                nice_to_have_comments JSONB DEFAULT '[]',
                coding_required BOOLEAN DEFAULT FALSE,
                supported_languages JSONB DEFAULT '[]',
                allow_overqualified BOOLEAN DEFAULT TRUE,
                locations_snapshot JSONB DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".billing_transactions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                invoice_number VARCHAR(100) NOT NULL,
                transaction_id VARCHAR(100),
                external_transaction_id VARCHAR(255),
                transaction_type VARCHAR(50) DEFAULT 'subscription',
                status VARCHAR(50) DEFAULT 'paid',
                amount DECIMAL(12, 2) NOT NULL,
                currency VARCHAR(10) DEFAULT 'INR',
                tax_amount DECIMAL(12, 2) DEFAULT 0,
                discount_amount DECIMAL(12, 2) DEFAULT 0,
                total_amount DECIMAL(12, 2) NOT NULL,
                plan_id INTEGER,
                plan_name VARCHAR(255),
                addon_id INTEGER,
                addon_name VARCHAR(255),
                billing_interval VARCHAR(50),
                billing_period_start TIMESTAMP,
                billing_period_end TIMESTAMP,
                payment_method VARCHAR(100),
                card_last_four VARCHAR(4),
                card_brand VARCHAR(50),
                description TEXT,
                extra_data JSONB DEFAULT '{{}}'::jsonb,
                transaction_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".queued_plan_upgrades (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                current_plan_id INTEGER,
                current_plan_name VARCHAR(255),
                new_plan_id INTEGER NOT NULL,
                new_plan_name VARCHAR(255) NOT NULL,
                payment_amount DECIMAL(12, 2) NOT NULL,
                payment_currency VARCHAR(10) DEFAULT 'INR',
                payment_id VARCHAR(100),
                external_payment_id VARCHAR(255),
                billing_interval VARCHAR(50) NOT NULL,
                isolation_type VARCHAR(20) DEFAULT 'DATABASE',
                status VARCHAR(20) DEFAULT 'PENDING',
                auto_apply_date TIMESTAMP,
                terms_accepted BOOLEAN DEFAULT FALSE,
                terms_accepted_at TIMESTAMP,
                applied_at TIMESTAMP,
                cancelled_at TIMESTAMP,
                cancelled_reason TEXT,
                plan_quotas JSONB DEFAULT '{{}}'::jsonb,
                extra_data JSONB DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".resume_upload_attempts (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL,
                user_email VARCHAR(255),
                user_name VARCHAR(255),
                upload_type VARCHAR(20) NOT NULL,
                batch_id UUID,
                file_name VARCHAR(255) NOT NULL,
                file_size INTEGER NOT NULL,
                file_type VARCHAR(20),
                content_type VARCHAR(100),
                validation_status VARCHAR(30) NOT NULL,
                rejection_reason TEXT,
                validation_details JSONB,
                resume_id UUID,
                ip_address VARCHAR(50),
                user_agent VARCHAR(500),
                tenant_status VARCHAR(20),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".resume_upload_batches (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                uploaded_by UUID NOT NULL,
                batch_name VARCHAR(255),
                total_files INTEGER NOT NULL,
                completed INTEGER DEFAULT 0,
                pending INTEGER DEFAULT 0,
                duplicates INTEGER DEFAULT 0,
                versions INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                source VARCHAR(50),
                status VARCHAR(20) DEFAULT 'processing',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".resume_upload_items (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                batch_id UUID NOT NULL,
                resume_id UUID,
                file_name VARCHAR(255) NOT NULL,
                status VARCHAR(20) DEFAULT 'pending',
                error_message TEXT,
                candidate_name VARCHAR(255),
                existing_location TEXT,
                version_info TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                processed_at TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".master_experience_levels (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                min_years INTEGER,
                max_years INTEGER,
                sort_order INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".master_education_levels (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                level INTEGER,
                sort_order INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".master_industry_types (
                id SERIAL PRIMARY KEY,
                code VARCHAR(50) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                description TEXT,
                sort_order INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".candidate_consent_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                candidate_id UUID,
                candidate_email VARCHAR(255) NOT NULL,
                candidate_name VARCHAR(255),
                feature_name VARCHAR(50) NOT NULL,
                feature_context_id UUID,
                feature_context_type VARCHAR(50),
                invitation_id UUID,
                consent_status BOOLEAN NOT NULL,
                consent_action VARCHAR(20) NOT NULL,
                terms_version VARCHAR(50),
                proctoring_consent BOOLEAN,
                data_processing_consent BOOLEAN,
                consent_text_snapshot TEXT,
                ip_address VARCHAR(50),
                user_agent TEXT,
                device_type VARCHAR(50),
                browser_name VARCHAR(50),
                browser_version VARCHAR(50),
                os_name VARCHAR(50),
                os_version VARCHAR(50),
                screen_resolution VARCHAR(50),
                device_fingerprint VARCHAR(255),
                session_id VARCHAR(255),
                request_id VARCHAR(100),
                audit_log_id UUID,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".consent_audit_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                action VARCHAR(50) NOT NULL,
                consent_log_id UUID,
                actor_type VARCHAR(50) NOT NULL,
                actor_id UUID,
                actor_email VARCHAR(255),
                actor_name VARCHAR(255),
                actor_role VARCHAR(50),
                feature_name VARCHAR(50),
                candidate_email VARCHAR(255),
                ip_address VARCHAR(50),
                user_agent TEXT,
                details JSONB DEFAULT '{{}}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".activity_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID,
                action VARCHAR(100) NOT NULL,
                entity_type VARCHAR(100),
                entity_id UUID,
                entity_name VARCHAR(255),
                details JSONB DEFAULT '{{}}',
                ip_address VARCHAR(50),
                user_agent TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".proctoring_settings (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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
                severity_minor_points INTEGER DEFAULT 1,
                severity_moderate_points INTEGER DEFAULT 2,
                severity_severe_points INTEGER DEFAULT 3,
                recording_retention_days INTEGER DEFAULT 90,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".scoring_batches (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL,
                jd_id UUID NOT NULL,
                jd_title VARCHAR(500),
                total_resumes INTEGER DEFAULT 0,
                queued INTEGER DEFAULT 0,
                processing INTEGER DEFAULT 0,
                completed INTEGER DEFAULT 0,
                failed INTEGER DEFAULT 0,
                status VARCHAR(50) DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                started_at TIMESTAMP,
                completed_at TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".scoring_batch_items (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                batch_id UUID NOT NULL,
                resume_id UUID NOT NULL,
                candidate_name VARCHAR(500),
                status VARCHAR(50) DEFAULT 'queued',
                score_id UUID,
                overall_score INTEGER,
                error_message TEXT,
                celery_task_id VARCHAR(255),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                started_at TIMESTAMP,
                completed_at TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".company_settings (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL UNIQUE,
                current_plan_id INTEGER,
                current_plan_name VARCHAR(255),
                subscription_status VARCHAR(50) NOT NULL DEFAULT 'trial',
                plan_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                plan_expiry_date TIMESTAMP,
                last_synced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status VARCHAR(50) NOT NULL DEFAULT 'trial',
                max_seats VARCHAR(20) DEFAULT '5',
                max_jobs VARCHAR(20) DEFAULT '5',
                max_resume_uploads VARCHAR(20) DEFAULT '100',
                max_resume_searches VARCHAR(20) DEFAULT '100',
                max_assessments VARCHAR(20) DEFAULT '10',
                max_ai_interviews VARCHAR(20) DEFAULT '10',
                addon_credits_ru INTEGER DEFAULT 0,
                addon_credits_rs INTEGER DEFAULT 0,
                addon_credits_as INTEGER DEFAULT 0,
                addon_credits_aiu INTEGER DEFAULT 0,
                addon_credits_seats INTEGER DEFAULT 0,
                addon_credits_jobs INTEGER DEFAULT 0,
                storage_limit_gb VARCHAR(20) DEFAULT '5',
                trial_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                trial_end_date TIMESTAMP,
                selected_plan_id INTEGER,
                selected_plan_name VARCHAR(255),
                selected_plan_price INTEGER,
                payment_status VARCHAR(50) DEFAULT 'none',
                payment_attempted_at TIMESTAMP,
                payment_reference VARCHAR(255),
                payment_method VARCHAR(100),
                cardholder_name VARCHAR(255),
                card_last_four VARCHAR(4),
                card_expiry VARCHAR(7),
                billing_address VARCHAR(500),
                billing_city VARCHAR(100),
                billing_zip VARCHAR(20),
                billing_country VARCHAR(100),
                company_name VARCHAR(255),
                website VARCHAR(500),
                contact_email VARCHAR(255),
                contact_phone VARCHAR(50),
                industry VARCHAR(100),
                company_size VARCHAR(50),
                founded_year VARCHAR(10),
                description VARCHAR(2000),
                logo_url VARCHAR(500),
                street_address VARCHAR(500),
                city VARCHAR(100),
                state VARCHAR(100),
                country VARCHAR(100),
                zip_code VARCHAR(20),
                assessment_hr_enabled BOOLEAN DEFAULT TRUE,
                assessment_hr_scoring_type VARCHAR(50) DEFAULT 'informational',
                assessment_technical_enabled BOOLEAN DEFAULT TRUE,
                assessment_technical_scoring_type VARCHAR(50) DEFAULT 'scored',
                assessment_coding_enabled BOOLEAN DEFAULT TRUE,
                assessment_coding_scoring_type VARCHAR(50) DEFAULT 'scored',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".tenant_unit_pools (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                total_allocated NUMERIC(10,2) NOT NULL DEFAULT 0,
                total_consumed NUMERIC(10,2) NOT NULL DEFAULT 0,
                total_adjusted NUMERIC(10,2) NOT NULL DEFAULT 0,
                addon_units_allocated NUMERIC(10,2) NOT NULL DEFAULT 0,
                addon_units_consumed NUMERIC(10,2) NOT NULL DEFAULT 0,
                addon_units_expired NUMERIC(10,2) NOT NULL DEFAULT 0,
                available_units NUMERIC(10,2) NOT NULL DEFAULT 0,
                plan_id UUID,
                billing_cycle_start TIMESTAMP,
                billing_cycle_end TIMESTAMP,
                subscription_type VARCHAR(20) DEFAULT 'MONTHLY',
                allocation_type VARCHAR(20),
                expiry_date TIMESTAMP,
                rollover_allowed BOOLEAN DEFAULT FALSE,
                last_reset_at TIMESTAMP,
                last_consumption_at TIMESTAMP,
                last_adjustment_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".unit_consumption_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                units_consumed NUMERIC(10,2) NOT NULL DEFAULT 1.0,
                status VARCHAR(30) NOT NULL,
                user_id UUID NOT NULL,
                user_email VARCHAR(255),
                user_name VARCHAR(255),
                team_id UUID,
                team_name VARCHAR(255),
                entity_type VARCHAR(50),
                entity_id UUID,
                entity_name VARCHAR(255),
                job_description_id UUID,
                candidate_id UUID,
                balance_before NUMERIC(10,2),
                balance_after NUMERIC(10,2),
                ip_address VARCHAR(50),
                user_agent VARCHAR(500),
                request_id VARCHAR(100),
                failure_reason TEXT,
                overall_score NUMERIC(5,2),
                audit_log_id UUID,
                control_plane_consumption_id VARCHAR(255),
                match_result VARCHAR(50),
                resume_version VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".unit_adjustment_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                action_type VARCHAR(20) NOT NULL,
                units_amount NUMERIC(10,2) NOT NULL,
                balance_before NUMERIC(10,2) NOT NULL,
                balance_after NUMERIC(10,2) NOT NULL,
                actor_type VARCHAR(20) NOT NULL,
                actor_id UUID,
                actor_email VARCHAR(255),
                actor_name VARCHAR(255),
                reason VARCHAR(100) NOT NULL,
                notes TEXT,
                reference_type VARCHAR(50),
                reference_id VARCHAR(100),
                ip_address VARCHAR(50),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".manual_refund_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                units_refunded NUMERIC(10,2) NOT NULL,
                reason TEXT NOT NULL,
                bi_staff_id UUID NOT NULL,
                bi_staff_email VARCHAR(255) NOT NULL,
                bi_staff_name VARCHAR(255),
                balance_before NUMERIC(10,2) NOT NULL,
                balance_after NUMERIC(10,2) NOT NULL,
                acknowledgement_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_ACKNOWLEDGEMENT',
                acknowledgement_reference VARCHAR(100),
                acknowledged_at TIMESTAMP,
                acknowledged_by_user_id UUID,
                acknowledged_by_email VARCHAR(255),
                acknowledged_by_name VARCHAR(255),
                acknowledgement_notes TEXT,
                adjustment_log_id UUID,
                is_correction BOOLEAN DEFAULT FALSE,
                corrects_refund_id UUID,
                correction_reason TEXT,
                request_ip VARCHAR(50),
                request_id VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".unit_pool_summaries (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                summary_date TIMESTAMP NOT NULL,
                units_consumed INTEGER DEFAULT 0,
                units_adjusted INTEGER DEFAULT 0,
                consumption_count INTEGER DEFAULT 0,
                blocked_attempts INTEGER DEFAULT 0,
                closing_balance INTEGER DEFAULT 0,
                top_users JSONB,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".unit_addons (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                unit_type VARCHAR(10) NOT NULL,
                requested_units NUMERIC(10,2) NOT NULL,
                approved_units NUMERIC(10,2),
                status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                unit_price NUMERIC(10,2),
                total_amount NUMERIC(10,2),
                valid_from TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                valid_until TIMESTAMP NOT NULL,
                expired_at TIMESTAMP,
                requested_by UUID NOT NULL,
                requested_by_email VARCHAR(255),
                requested_by_name VARCHAR(255),
                request_reason TEXT,
                approved_by UUID,
                approved_by_email VARCHAR(255),
                approved_by_name VARCHAR(255),
                approval_notes TEXT,
                approved_at TIMESTAMP,
                rejected_at TIMESTAMP,
                applied_to_pool BOOLEAN DEFAULT FALSE,
                applied_at TIMESTAMP,
                adjustment_log_id UUID,
                payment_reference VARCHAR(100),
                invoice_id VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".internal_support_tickets (
                id               UUID         NOT NULL DEFAULT gen_random_uuid(),
                ticket_number    VARCHAR(20)  NOT NULL,
                tenant_id        UUID         NOT NULL,
                created_by_id    UUID         NOT NULL,
                created_by_name  VARCHAR(255),
                created_by_email VARCHAR(255),
                assigned_to_id   UUID,
                assigned_to_name VARCHAR(255),
                title            VARCHAR(255) NOT NULL,
                description      TEXT         NOT NULL,
                category         VARCHAR(50)  NOT NULL DEFAULT 'general-inquiry',
                priority         VARCHAR(20)  NOT NULL DEFAULT 'medium',
                status           VARCHAR(20)  NOT NULL DEFAULT 'open',
                created_at       TIMESTAMP WITHOUT TIME ZONE,
                updated_at       TIMESTAMP WITHOUT TIME ZONE,
                PRIMARY KEY (id),
                UNIQUE (ticket_number)
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".internal_ticket_responses (
                id         UUID         NOT NULL DEFAULT gen_random_uuid(),
                ticket_id  UUID         NOT NULL REFERENCES "{schema_name}".internal_support_tickets(id) ON DELETE CASCADE,
                user_id    UUID         NOT NULL,
                user_name  VARCHAR(255),
                user_role  VARCHAR(50),
                message    TEXT         NOT NULL,
                created_at TIMESTAMP WITHOUT TIME ZONE,
                PRIMARY KEY (id)
            )
            """,
        ]

        # Effective cache key includes the number of CREATE TABLE statements.
        # If a new table is added to CREATE_TABLE_STATEMENTS without bumping
        # SCHEMA_VERSION, the count changes and the effective key is different —
        # so migration re-runs automatically for all schemas.
        effective_key = f"{cache_key}.t{len(CREATE_TABLE_STATEMENTS)}"
        if effective_key in cls._migrated_databases:
            cls._migrations_in_progress.discard(cache_key)
            return True

        INDEX_STATEMENTS = [
            # Ensure unique constraint on company_settings.tenant_id to prevent duplicates
            f'CREATE UNIQUE INDEX IF NOT EXISTS company_settings_tenant_id_key ON "{schema_name}".company_settings(tenant_id)',
            # Assessment indexes
            f'CREATE INDEX IF NOT EXISTS idx_assessments_tenant_id ON "{schema_name}".assessments(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_assessments_jd_id ON "{schema_name}".assessments(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_assessments_status ON "{schema_name}".assessments(status)',
            # Assessment invitations indexes
            f'CREATE INDEX IF NOT EXISTS idx_invitations_assessment_id ON "{schema_name}".assessment_invitations(assessment_id)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_tenant_id ON "{schema_name}".assessment_invitations(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_token ON "{schema_name}".assessment_invitations(invitation_token)',
            f'CREATE INDEX IF NOT EXISTS idx_invitations_email ON "{schema_name}".assessment_invitations(candidate_email)',
            # Assessment attempts indexes
            f'CREATE INDEX IF NOT EXISTS idx_attempts_invitation_id ON "{schema_name}".assessment_attempts(invitation_id)',
            # Assessment quiz answers indexes
            f'CREATE INDEX IF NOT EXISTS idx_quiz_ans_attempt_id ON "{schema_name}".assessment_quiz_ans(attempt_id)',
            f'CREATE INDEX IF NOT EXISTS idx_quiz_ans_assessment_id ON "{schema_name}".assessment_quiz_ans(assessment_id)',
            f'CREATE INDEX IF NOT EXISTS idx_quiz_ans_round_order ON "{schema_name}".assessment_quiz_ans(attempt_id, round_order, question_order)',
            f'CREATE INDEX IF NOT EXISTS idx_quiz_ans_status ON "{schema_name}".assessment_quiz_ans(attempt_id, status)',
            # Assessment results indexes
            f'CREATE INDEX IF NOT EXISTS idx_results_attempt_id ON "{schema_name}".assessment_results(attempt_id)',
            # JD indexes
            f'CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON "{schema_name}".jd_locations(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON "{schema_name}".jd_versions(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant_id ON "{schema_name}".jd_versions(tenant_id)',
            # Billing indexes
            f'CREATE INDEX IF NOT EXISTS idx_billing_transactions_tenant_id ON "{schema_name}".billing_transactions(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_billing_transactions_invoice ON "{schema_name}".billing_transactions(invoice_number)',
            f'CREATE INDEX IF NOT EXISTS idx_billing_transactions_date ON "{schema_name}".billing_transactions(transaction_date DESC)',
            f'CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_tenant_id ON "{schema_name}".queued_plan_upgrades(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_status ON "{schema_name}".queued_plan_upgrades(status)',
            f'CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_auto_apply ON "{schema_name}".queued_plan_upgrades(auto_apply_date)',
            # resume_upload_attempts indexes
            f'CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_tenant_id ON "{schema_name}".resume_upload_attempts(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_user_id ON "{schema_name}".resume_upload_attempts(user_id)',
            f'CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_created_at ON "{schema_name}".resume_upload_attempts(created_at)',
            # scoring_batches indexes
            f'CREATE INDEX IF NOT EXISTS idx_scoring_batches_tenant_id ON "{schema_name}".scoring_batches(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_scoring_batches_jd_id ON "{schema_name}".scoring_batches(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_scoring_batches_status ON "{schema_name}".scoring_batches(status)',
            f'CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_batch_id ON "{schema_name}".scoring_batch_items(batch_id)',
            f'CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_resume_id ON "{schema_name}".scoring_batch_items(resume_id)',
            f'CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_status ON "{schema_name}".scoring_batch_items(status)',
            # internal_support_tickets indexes
            f'CREATE INDEX IF NOT EXISTS idx_internal_tickets_tenant ON "{schema_name}".internal_support_tickets(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_internal_tickets_status ON "{schema_name}".internal_support_tickets(status)',
            f'CREATE INDEX IF NOT EXISTS idx_internal_ticket_responses_ticket ON "{schema_name}".internal_ticket_responses(ticket_id)',
        ]

        # ALTER statements to add missing columns to existing tables
        ALTER_STATEMENTS = [
            # user_sessions table - add columns added after initial schema
            f'ALTER TABLE "{schema_name}".user_sessions ADD COLUMN IF NOT EXISTS location VARCHAR(255)',
            f'ALTER TABLE "{schema_name}".user_sessions ADD COLUMN IF NOT EXISTS user_agent TEXT',
            f'ALTER TABLE "{schema_name}".user_sessions ADD COLUMN IF NOT EXISTS is_current BOOLEAN DEFAULT false',
            f'ALTER TABLE "{schema_name}".user_sessions ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP',
            # audit_logs table - add category column for existing tenants
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS category VARCHAR(50) NOT NULL DEFAULT \'DATA_ACCESS\'',
            # audit_logs table - add extended audit columns for existing tenants
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS module_type VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS session_start_time TIMESTAMP WITH TIME ZONE',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS interruption_time TIMESTAMP WITH TIME ZONE',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS session_end_time TIMESTAMP WITH TIME ZONE',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS total_session_duration INTEGER',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS error_origin VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS error_code VARCHAR(100)',
            f'ALTER TABLE "{schema_name}".audit_logs ADD COLUMN IF NOT EXISTS refund_flag VARCHAR(10)',
            # jd_locations table - add radius_km for existing tenants
            f'ALTER TABLE "{schema_name}".jd_locations ADD COLUMN IF NOT EXISTS radius_km INTEGER',
            # jd_versions table
            f'ALTER TABLE "{schema_name}".jd_versions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".jd_versions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT \'[]\'',
            # job_descriptions table
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT \'[]\'',
            # assessment_invitations table
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_status VARCHAR(20) DEFAULT \'none\'',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_reason TEXT',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_by UUID',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_at TIMESTAMP',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_by UUID',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_at TIMESTAMP',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_rejection_reason TEXT',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS errors JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS candidate_seq_no INTEGER',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS candidate_display_id VARCHAR(20)',
            # assessment_quiz_ans table - answer locking for navigation
            f'ALTER TABLE "{schema_name}".assessment_quiz_ans ADD COLUMN IF NOT EXISTS is_locked BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_input TEXT',
            f'ALTER TABLE "{schema_name}".assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_execution_status VARCHAR(30)',
            f'ALTER TABLE "{schema_name}".assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_execution_output TEXT',
            f'ALTER TABLE "{schema_name}".assessment_quiz_ans ADD COLUMN IF NOT EXISTS candidate_code_execution_error TEXT',
            # folders table
            f'ALTER TABLE "{schema_name}".folders ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".folders ADD COLUMN IF NOT EXISTS created_by UUID',
            f'ALTER TABLE "{schema_name}".folders ADD COLUMN IF NOT EXISTS resume_count INTEGER DEFAULT 0',
            # resumes table
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS uploaded_by UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS experience JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS file_hash VARCHAR(64)',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS extracted_text TEXT',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS embedding JSONB',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS parent_resume_id UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_duplicate BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS duplicate_of UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS source VARCHAR(50) DEFAULT \'manual_upload\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE',
            # job_descriptions table
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS job_id VARCHAR(20)',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS creation_method VARCHAR(50) DEFAULT \'manual\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS creation_stage VARCHAR(20) DEFAULT \'create\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS coding_required BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS supported_languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS allow_overqualified BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS compensation_type VARCHAR(20)',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS assessment_guidance TEXT',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS internal_comments TEXT',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS domain_keywords JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS job_level VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS industry_type VARCHAR(100)',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS current_version INTEGER DEFAULT 1',
            # assessments table
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_id UUID',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_version INTEGER DEFAULT 1',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS created_by UUID',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_experience_level VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_complexity VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_primary_domain VARCHAR(100)',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_skill_depth JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_coding_required BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_supported_languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS hr_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS hr_percentage INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS hr_topics JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS technical_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS technical_percentage INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS technical_topics JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_enabled BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_percentage INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_topics JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS published_at TIMESTAMP',
            # assessment_attempts table
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS current_round VARCHAR(20)',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS current_round_order INTEGER DEFAULT 1',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS current_question_index INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS total_questions INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS round_start_times JSONB DEFAULT \'{{}}\'',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS round_end_times JSONB DEFAULT \'{{}}\'',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS camera_enabled BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS screen_share_enabled BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS proctoring_snapshots JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS tab_switch_count INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS copy_paste_count INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS proctoring_violations JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS last_heartbeat TIMESTAMP',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS browser_info JSONB',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS ip_address VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS resumed_count INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS system_check_passed BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS system_check_results JSONB DEFAULT \'{{}}\'',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP',
            f'ALTER TABLE "{schema_name}".assessment_attempts ADD COLUMN IF NOT EXISTS questions_generated_at TIMESTAMP',
            # company_settings table - addon credits columns
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS addon_credits_ru INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS addon_credits_rs INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS addon_credits_as INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS addon_credits_aiu INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS addon_credits_seats INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS addon_credits_jobs INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".company_settings ADD COLUMN IF NOT EXISTS billing_interval VARCHAR(50) DEFAULT \'MONTHLY\'',
            # users table - view permission columns for granular RBAC
            f'ALTER TABLE "{schema_name}".users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE',
            # unit_consumption_logs - columns added after initial schema
            f'ALTER TABLE "{schema_name}".unit_consumption_logs ADD COLUMN IF NOT EXISTS control_plane_consumption_id VARCHAR(255)',
            f'ALTER TABLE "{schema_name}".unit_consumption_logs ADD COLUMN IF NOT EXISTS match_result VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".unit_consumption_logs ADD COLUMN IF NOT EXISTS resume_version VARCHAR(100)',
        ]

        # Fix column types (e.g. INTEGER → VARCHAR) for existing tenants
        FIX_STATEMENTS = [
            # company_settings quota columns: INTEGER → VARCHAR(20) to support "unlimited" string
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN max_seats TYPE VARCHAR(20) USING max_seats::TEXT',
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN max_jobs TYPE VARCHAR(20) USING max_jobs::TEXT',
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN max_resume_uploads TYPE VARCHAR(20) USING max_resume_uploads::TEXT',
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN max_resume_searches TYPE VARCHAR(20) USING max_resume_searches::TEXT',
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN max_assessments TYPE VARCHAR(20) USING max_assessments::TEXT',
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN max_ai_interviews TYPE VARCHAR(20) USING max_ai_interviews::TEXT',
            f'ALTER TABLE "{schema_name}".company_settings ALTER COLUMN storage_limit_gb TYPE VARCHAR(20) USING storage_limit_gb::TEXT',
        ]

        try:
            engine = await cls.get_engine(database_name, database_host, database_port)

            # Self-healing: ensure gen_random_uuid() is available before CREATE TABLE.
            # Every table uses DEFAULT gen_random_uuid() — silently fails without pgcrypto
            # on PostgreSQL < 13. Auto-install extensions and verify before proceeding.
            try:
                async with engine.connect() as _chk:
                    await _chk.execute(text(f'SET search_path TO "{schema_name}", public'))
                    await _chk.execute(text("SELECT gen_random_uuid()"))
            except Exception:
                print(f"[AUTO-MIGRATION] ⚠️  gen_random_uuid() unavailable in {database_name} — self-healing...")
                _healed = False
                try:
                    async with engine.begin() as _fix:
                        await _fix.execute(text("CREATE SCHEMA IF NOT EXISTS public"))
                        await _fix.execute(text("SET search_path TO public"))
                        for _ext in ["pgcrypto", '"uuid-ossp"']:
                            try:
                                await _fix.execute(text(f"CREATE EXTENSION IF NOT EXISTS {_ext} SCHEMA public"))
                            except Exception as _ext_err:
                                print(f"[AUTO-MIGRATION] ⚠️  Extension {_ext}: {_ext_err}")
                    # Verify the fix worked
                    async with engine.connect() as _chk2:
                        await _chk2.execute(text(f'SET search_path TO "{schema_name}", public'))
                        await _chk2.execute(text("SELECT gen_random_uuid()"))
                    _healed = True
                    print(f"[AUTO-MIGRATION] ✅ gen_random_uuid() self-healed in {database_name}")
                except Exception as _heal_err:
                    print(f"[AUTO-MIGRATION] ❌ Self-heal failed for {database_name}: {_heal_err}. "
                          f"Run manually: CREATE EXTENSION pgcrypto; in the database.")

            # DDL: Run each statement in its own transaction so AccessExclusiveLock
            # is held for only one statement at a time (milliseconds), preventing
            # concurrent auth queries from hitting lock_timeout.
            _DDL_LOCK_TIMEOUT = "SET lock_timeout = '5s'"

            # Run CREATE TABLE statements
            create_success = 0
            for stmt in CREATE_TABLE_STATEMENTS:
                try:
                    async with engine.begin() as conn:
                        await conn.execute(text(_DDL_LOCK_TIMEOUT))
                        await conn.execute(text(stmt))
                    create_success += 1
                except Exception as _create_err:
                    # IF NOT EXISTS means this only fires for real errors, not pre-existing tables
                    print(f"[AUTO-MIGRATION] Warning: CREATE TABLE failed in schema {schema_name} (non-fatal): {_create_err}")

            if create_success > 0:
                print(f"[AUTO-MIGRATION] Executed {create_success} CREATE TABLE statements for schema {schema_name}")

            # Run INDEX statements
            for stmt in INDEX_STATEMENTS:
                try:
                    async with engine.begin() as conn:
                        await conn.execute(text(_DDL_LOCK_TIMEOUT))
                        await conn.execute(text(stmt))
                except Exception:
                    pass

            # Run ALTER statements to add missing columns
            alter_success = 0
            for stmt in ALTER_STATEMENTS:
                try:
                    async with engine.begin() as conn:
                        await conn.execute(text(_DDL_LOCK_TIMEOUT))
                        await conn.execute(text(stmt))
                    alter_success += 1
                except Exception:
                    pass  # Column may already exist or table doesn't exist

            if alter_success > 0:
                print(f"[AUTO-MIGRATION] Applied {alter_success} column updates to schema {schema_name}")

            # Run FIX statements (fix column types)
            for stmt in FIX_STATEMENTS:
                try:
                    async with engine.begin() as conn:
                        await conn.execute(text(_DDL_LOCK_TIMEOUT))
                        await conn.execute(text(stmt))
                except Exception:
                    pass  # May fail if column doesn't exist or is already correct type

            # DATA MIGRATION: Grant view permissions — DML only, no DDL locks
            try:
                async with engine.begin() as conn:
                    has_users_table = await conn.execute(text(f"""
                        SELECT EXISTS (
                            SELECT FROM information_schema.tables
                            WHERE table_schema = '{schema_name}' AND table_name = 'users'
                        )
                    """))
                    if has_users_table.scalar():
                        result = await conn.execute(text(f"""
                            UPDATE "{schema_name}".users
                            SET can_view_scoring = true, can_view_ai_match = true
                            WHERE role = 'tenant_admin'
                            AND (can_view_scoring = false OR can_view_ai_match = false)
                        """))
                        admin_count = result.rowcount

                        result = await conn.execute(text(f"""
                            UPDATE "{schema_name}".users
                            SET can_view_scoring = true
                            WHERE can_run_scoring = true AND can_view_scoring = false
                        """))
                        scoring_count = result.rowcount

                        result = await conn.execute(text(f"""
                            UPDATE "{schema_name}".users
                            SET can_view_ai_match = true
                            WHERE can_run_ai_match = true AND can_view_ai_match = false
                        """))
                        match_count = result.rowcount

                        result = await conn.execute(text(f"""
                            UPDATE "{schema_name}".users
                            SET permissions = permissions ||
                                jsonb_build_object(
                                    'can_view_scoring', can_view_scoring,
                                    'can_view_ai_match', can_view_ai_match
                                )
                            WHERE NOT (permissions ? 'can_view_scoring' AND permissions ? 'can_view_ai_match')
                        """))
                        jsonb_count = result.rowcount

                        if admin_count > 0 or scoring_count > 0 or match_count > 0:
                            print(f"[AUTO-MIGRATION] Schema {schema_name}: Granted view permissions to {admin_count} admins, {scoring_count} scoring users, {match_count} match users")
                        if jsonb_count > 0:
                            print(f"[AUTO-MIGRATION] Schema {schema_name}: Synced JSONB for {jsonb_count} users")
            except Exception as e:
                print(f"[AUTO-MIGRATION] Permission grant warning for {schema_name} (non-fatal): {e}")

            # CRITICAL: Drop ALL problematic FK constraints for SCHEMA isolation
            # These FKs fail because they may reference wrong schema's tables
            FK_CONSTRAINTS_TO_DROP = [
                    # job_descriptions
                    ("job_descriptions", "job_descriptions_created_by_fkey"),
                    ("job_descriptions", "job_descriptions_tenant_id_fkey"),
                    # assessments
                    ("assessments", "assessments_created_by_fkey"),
                    ("assessments", "assessments_tenant_id_fkey"),
                    ("assessments", "assessments_jd_id_fkey"),
                    # assessment_invitations
                    ("assessment_invitations", "assessment_invitations_invited_by_fkey"),
                    ("assessment_invitations", "assessment_invitations_tenant_id_fkey"),
                    ("assessment_invitations", "assessment_invitations_refund_requested_by_fkey"),
                    ("assessment_invitations", "assessment_invitations_refund_processed_by_fkey"),
                    # audit_logs
                    ("audit_logs", "audit_logs_user_id_fkey"),
                    ("audit_logs", "audit_logs_tenant_id_fkey"),
                    # activity_logs
                    ("activity_logs", "activity_logs_user_id_fkey"),
                    ("activity_logs", "activity_logs_tenant_id_fkey"),
                    # resumes
                    ("resumes", "resumes_uploaded_by_fkey"),
                    ("resumes", "resumes_tenant_id_fkey"),
                    # resume_scores
                    ("resume_scores", "resume_scores_scored_by_fkey"),
                    ("resume_scores", "resume_scores_tenant_id_fkey"),
                    # users
                    ("users", "users_tenant_id_fkey"),
                    # teams
                    ("teams", "teams_tenant_id_fkey"),
                    ("team_membership_history", "team_membership_history_tenant_id_fkey"),
                    ("team_membership_history", "team_membership_history_user_id_fkey"),
                    # folders
                    ("folders", "folders_tenant_id_fkey"),
                    ("folders", "folders_created_by_fkey"),
                    # proctoring
                    ("proctoring_events", "proctoring_events_tenant_id_fkey"),
                    ("proctoring_events", "proctoring_events_reviewed_by_fkey"),
                    ("proctoring_settings", "proctoring_settings_tenant_id_fkey"),
                    # agreement & consent
                    ("tenant_agreement_logs", "tenant_agreement_logs_tenant_id_fkey"),
                    ("tenant_agreement_logs", "tenant_agreement_logs_user_id_fkey"),
                    ("agreement_audit_logs", "agreement_audit_logs_tenant_id_fkey"),
                    ("agreement_audit_logs", "agreement_audit_logs_user_id_fkey"),
                    ("candidate_consent_logs", "candidate_consent_logs_tenant_id_fkey"),
                    ("consent_audit_logs", "consent_audit_logs_tenant_id_fkey"),
                    ("consent_audit_logs", "consent_audit_logs_user_id_fkey"),
                    # unit pool
                    ("tenant_unit_pools", "tenant_unit_pools_tenant_id_fkey"),
                    ("unit_consumption_logs", "unit_consumption_logs_tenant_id_fkey"),
                    ("unit_consumption_logs", "unit_consumption_logs_user_id_fkey"),
                    ("unit_adjustment_logs", "unit_adjustment_logs_tenant_id_fkey"),
                    ("unit_adjustment_logs", "unit_adjustment_logs_adjusted_by_fkey"),
                    ("manual_refund_logs", "manual_refund_logs_tenant_id_fkey"),
                    # company_settings
                    ("company_settings", "company_settings_tenant_id_fkey"),
                    # billing
                    ("billing_transactions", "billing_transactions_tenant_id_fkey"),
                    # ai_talent_match
                    ("ai_talent_match_sessions", "ai_talent_match_sessions_tenant_id_fkey"),
                    ("ai_talent_match_sessions", "ai_talent_match_sessions_created_by_fkey"),
                    # bulk scoring
                    ("bulk_scoring_jobs", "bulk_scoring_jobs_tenant_id_fkey"),
                    ("bulk_scoring_jobs", "bulk_scoring_jobs_created_by_fkey"),
                    ("scoring_batches", "scoring_batches_tenant_id_fkey"),
                    ("scoring_batches", "scoring_batches_created_by_fkey"),
                ]
            fk_dropped = 0
            for table_name, constraint_name in FK_CONSTRAINTS_TO_DROP:
                try:
                    async with engine.begin() as conn:
                        await conn.execute(text(_DDL_LOCK_TIMEOUT))
                        await conn.execute(text(
                            f'ALTER TABLE IF EXISTS "{schema_name}".{table_name} DROP CONSTRAINT IF EXISTS {constraint_name}'
                        ))
                    fk_dropped += 1
                except Exception:
                    pass  # Constraint may not exist

            if fk_dropped > 0:
                print(f"[AUTO-MIGRATION] Dropped {fk_dropped} FK constraints in schema {schema_name}")

            # AUTO-SYNC: Automatically sync any new columns from SQLAlchemy models
            # This eliminates the need to manually add ALTER TABLE statements
            try:
                async with engine.begin() as sync_conn:
                    await sync_conn.execute(text("SET lock_timeout = '5s'"))
                    # Set search_path for schema isolation before sync
                    await sync_conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                    sync_result = await auto_sync_tenant_schema(sync_conn, schema_name=schema_name)
                    tables_created = sync_result.get('total_tables_created', 0)
                    columns_added = sync_result.get('total_columns_added', 0)
                    if tables_created > 0:
                        print(f"[AUTO-SYNC] Created {tables_created} tables in schema {schema_name}: {sync_result.get('tables_created', [])}")
                    if columns_added > 0:
                        print(f"[AUTO-SYNC] Added {columns_added} columns in schema {schema_name}")
            except Exception as sync_error:
                # Don't fail migration if auto-sync fails - manual ALTER statements are still there
                print(f"[AUTO-SYNC] Warning during auto-sync (non-fatal): {sync_error}")

            # Seed master data in a SEPARATE transaction after migration completes
            try:
                async with engine.begin() as conn2:
                    await seed_master_data_in_schema(conn2, schema_name)
            except Exception as seed_error:
                # Don't fail migration if seeding fails - just log it
                print(f"[MASTER-DATA] Failed to seed master data (non-fatal): {seed_error}")

            # Verify critical tables exist before marking migration complete.
            # If CREATE TABLE failed silently (e.g. lock timeout), do NOT cache
            # this version as done — the next request will retry.
            CRITICAL_TABLES = ["unit_consumption_logs", "tenant_unit_pools", "audit_logs"]
            missing_tables = []
            try:
                async with engine.begin() as check_conn:
                    for tbl in CRITICAL_TABLES:
                        exists_result = await check_conn.execute(text(f"""
                            SELECT EXISTS (
                                SELECT FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = '{tbl}'
                            )
                        """))
                        if not exists_result.scalar():
                            missing_tables.append(tbl)
            except Exception as check_err:
                print(f"[AUTO-MIGRATION] Warning: could not verify critical tables for {schema_name}: {check_err}")

            if missing_tables:
                print(f"[AUTO-MIGRATION] Schema {schema_name}: critical tables still missing after migration: {missing_tables}. Will retry on next request.")
                cls._migrations_in_progress.discard(cache_key)
                return False

            # Mark as migrated using the effective key (table-count-aware) so that
            # adding a new table without bumping SCHEMA_VERSION still triggers
            # re-migration. Also add the base key so the in-progress check stays consistent.
            cls._migrated_databases.add(effective_key)
            cls._migrated_databases.add(cache_key)
            cls._migrations_in_progress.discard(cache_key)
            return True

        except Exception as e:
            print(f"[AUTO-MIGRATION] Error migrating schema {schema_name}: {e}")
            cls._migrations_in_progress.discard(cache_key)
            return False

    @classmethod
    @asynccontextmanager
    async def get_tenant_session_with_schema(
        cls,
        database_name: str,
        schema_name: str = None,
        database_host: str = None,
        database_port: int = None,
        isolation_type: str = "DATABASE"
    ):
        """
        Get async session for tenant with proper isolation.
        For SCHEMA isolation, sets search_path at raw connection level BEFORE yielding.
        For DATABASE isolation, connects to dedicated database.
        """
        if isolation_type == "SCHEMA" and schema_name:
            # Run auto-migration for schema isolation
            await cls.run_schema_migration(database_name, schema_name, database_host, database_port)

            # Connect to tenant's database
            session_maker = await cls.get_session_maker(
                database_name,  # Use tenant's database (e.g., talentflow_trail)
                database_host,
                database_port
            )
            async with session_maker() as session:
                try:
                    # Set search_path for this tenant's schema.
                    # NOTE: SQLAlchemy + asyncpg releases the underlying connection back
                    # to the pool on every commit()/rollback(), so the next operation
                    # acquires a fresh connection that may have another tenant's stale
                    # search_path.  To fix this we re-apply SET search_path immediately
                    # after every commit/rollback by wrapping those methods.

                    _set_sp_sql = text(f'SET search_path TO "{schema_name}", public')

                    async def _apply_search_path():
                        await session.execute(_set_sp_sql)

                    await _apply_search_path()

                    # Wrap commit so search_path is restored on the new connection
                    _orig_commit = session.commit

                    async def _commit_with_schema():
                        await _orig_commit()
                        await _apply_search_path()

                    session.commit = _commit_with_schema  # type: ignore[method-assign]

                    # Wrap rollback for the same reason
                    _orig_rollback = session.rollback

                    async def _rollback_with_schema():
                        await _orig_rollback()
                        await _apply_search_path()

                    session.rollback = _rollback_with_schema  # type: ignore[method-assign]

                    # Only log in DEBUG mode to reduce log noise
                    if settings.DEBUG:
                        result = await session.execute(text("SHOW search_path"))
                        current_path = result.scalar()
                        print(f"[SCHEMA] search_path set to: {current_path}")

                    yield session
                finally:
                    try:
                        await session.close()
                    except Exception as close_err:
                        # Connection may already be dead (client disconnect, pool eviction, etc.)
                        # Rolling back on a dead connection raises ConnectionDoesNotExistError — swallow it.
                        print(f"[SCHEMA] session.close() suppressed error: {type(close_err).__name__}")
        else:
            # Connect to dedicated database
            async with cls.get_tenant_session(database_name, database_host, database_port) as session:
                yield session
