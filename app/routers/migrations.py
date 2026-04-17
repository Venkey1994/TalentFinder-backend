"""
Database Migration Router
Endpoint to run migrations for tenant databases - called from external applications
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy import text
from pydantic import BaseModel
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now

from app.database import get_db, Base
from app.config import settings
# Import all models to register them with Base.metadata
import app.models  # noqa: F401

router = APIRouter()


# ============================================================
# SCHEMAS
# ============================================================

class MigrationRequest(BaseModel):
    """Request to run migrations for a tenant"""
    tenant_id: Optional[str] = None  # UUID as string
    subdomain: Optional[str] = None
    database_name: Optional[str] = None  # Direct database name
    schema_name: Optional[str] = None  # Schema name for schema-based isolation
    create_database: bool = True  # Create DB if not exists
    create_admin: bool = False  # Create admin user
    admin_email: Optional[str] = None
    admin_password: Optional[str] = None
    admin_name: Optional[str] = None


class TableInfo(BaseModel):
    """Info about a table"""
    name: str
    status: str  # 'created', 'exists', 'error'
    message: Optional[str] = None


class MigrationResponse(BaseModel):
    """Response from migration endpoint"""
    success: bool
    database_name: str
    tables: List[TableInfo]
    message: str
    timestamp: datetime


class MigrationStatusResponse(BaseModel):
    """Status of existing tables"""
    database_name: str
    tables: List[str]
    table_count: int


# ============================================================
# MIGRATION SQL DEFINITIONS
# ============================================================

MIGRATION_TABLES = {
    "users": """
        CREATE TABLE IF NOT EXISTS users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            email VARCHAR(255) NOT NULL UNIQUE,
            password VARCHAR(255),
            password_hash VARCHAR(255),
            name VARCHAR(255),
            full_name VARCHAR(255) NOT NULL,
            avatar_url TEXT,
            phone VARCHAR(50),
            job_title VARCHAR(255),
            department VARCHAR(255),
            role VARCHAR(50) NOT NULL DEFAULT 'recruiter',
            permissions JSONB DEFAULT '{}',
            is_active BOOLEAN DEFAULT TRUE,
            is_verified BOOLEAN DEFAULT FALSE,
            verification_token VARCHAR(255),
            last_login TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            -- Legacy permissions (backward compatibility)
            can_create_jd BOOLEAN DEFAULT FALSE,
            can_manage_jd BOOLEAN DEFAULT FALSE,
            can_upload_resumes BOOLEAN DEFAULT FALSE,
            can_view_resumes BOOLEAN DEFAULT FALSE,
            can_access_internal_db BOOLEAN DEFAULT FALSE,
            can_create_assessments BOOLEAN DEFAULT FALSE,
            can_view_analytics BOOLEAN DEFAULT FALSE,
            can_manage_settings BOOLEAN DEFAULT FALSE,
            can_manage_users BOOLEAN DEFAULT FALSE,
            can_manage_roles BOOLEAN DEFAULT FALSE,
            can_view_billing BOOLEAN DEFAULT FALSE,
            can_view_invoices BOOLEAN DEFAULT FALSE,
            can_view_usage BOOLEAN DEFAULT FALSE,

            -- GRANULAR PERMISSIONS - Full CRUD for every resource
            -- Job Descriptions
            can_view_jd BOOLEAN DEFAULT FALSE,
            can_update_jd BOOLEAN DEFAULT FALSE,
            can_delete_jd BOOLEAN DEFAULT FALSE,
            can_archive_jd BOOLEAN DEFAULT FALSE,
            can_disable_jd BOOLEAN DEFAULT FALSE,

            -- Resumes
            can_view_resumes_granular BOOLEAN DEFAULT FALSE,
            can_create_resumes BOOLEAN DEFAULT FALSE,
            can_update_resumes BOOLEAN DEFAULT FALSE,
            can_delete_resumes BOOLEAN DEFAULT FALSE,

            -- Internal Database
            can_view_internal_db BOOLEAN DEFAULT FALSE,
            can_create_internal_db BOOLEAN DEFAULT FALSE,
            can_update_internal_db BOOLEAN DEFAULT FALSE,
            can_delete_internal_db BOOLEAN DEFAULT FALSE,

            -- Assessments
            can_view_assessments BOOLEAN DEFAULT FALSE,
            can_update_assessments BOOLEAN DEFAULT FALSE,
            can_delete_assessments BOOLEAN DEFAULT FALSE,
            can_download_assessment_pdf BOOLEAN DEFAULT FALSE,
            can_view_hr_question_bank BOOLEAN DEFAULT FALSE,
            can_create_hr_question_bank BOOLEAN DEFAULT FALSE,
            can_update_hr_question_bank BOOLEAN DEFAULT FALSE,
            can_delete_hr_question_bank BOOLEAN DEFAULT FALSE,

            -- Analytics
            can_view_analytics_granular BOOLEAN DEFAULT FALSE,
            can_export_analytics BOOLEAN DEFAULT FALSE,

            -- Settings
            can_view_settings BOOLEAN DEFAULT FALSE,
            can_update_settings BOOLEAN DEFAULT FALSE,
            can_delete_settings BOOLEAN DEFAULT FALSE,

            -- Users
            can_view_users BOOLEAN DEFAULT FALSE,
            can_create_users BOOLEAN DEFAULT FALSE,
            can_update_users BOOLEAN DEFAULT FALSE,
            can_delete_users BOOLEAN DEFAULT FALSE,

            -- Roles
            can_view_roles BOOLEAN DEFAULT FALSE,
            can_create_roles BOOLEAN DEFAULT FALSE,
            can_update_roles BOOLEAN DEFAULT FALSE,
            can_delete_roles BOOLEAN DEFAULT FALSE,

            -- Billing & Subscriptions
            can_view_billing_granular BOOLEAN DEFAULT FALSE,
            can_manage_billing BOOLEAN DEFAULT FALSE,
            can_update_billing BOOLEAN DEFAULT FALSE,

            -- Invoices & Payments
            can_view_invoices_granular BOOLEAN DEFAULT FALSE,
            can_create_invoices BOOLEAN DEFAULT FALSE,
            can_update_invoices BOOLEAN DEFAULT FALSE,
            can_delete_invoices BOOLEAN DEFAULT FALSE,

            -- Usage & Quotas
            can_view_usage_granular BOOLEAN DEFAULT FALSE,
            can_manage_usage BOOLEAN DEFAULT FALSE,

            -- Feature Flags (View + Run)
            can_view_scoring BOOLEAN DEFAULT FALSE,
            can_run_scoring BOOLEAN DEFAULT FALSE,
            can_view_ai_match BOOLEAN DEFAULT FALSE,
            can_run_ai_interviews BOOLEAN DEFAULT FALSE,
            can_view_ai_interviews BOOLEAN DEFAULT FALSE,
            can_create_ai_interviews BOOLEAN DEFAULT FALSE,
            can_update_ai_interviews BOOLEAN DEFAULT FALSE,
            can_share_ai_interviews BOOLEAN DEFAULT FALSE,
            can_invite_ai_interviews BOOLEAN DEFAULT FALSE,
            can_publish_ai_interviews BOOLEAN DEFAULT FALSE,
            can_archive_ai_interviews BOOLEAN DEFAULT FALSE,
            can_delete_ai_interviews BOOLEAN DEFAULT FALSE,
            can_run_ai_match BOOLEAN DEFAULT FALSE,
            can_bulk_operations BOOLEAN DEFAULT FALSE,
            can_export BOOLEAN DEFAULT FALSE,
            can_api_access BOOLEAN DEFAULT FALSE,

            -- Teams
            can_view_teams BOOLEAN DEFAULT FALSE,
            can_create_teams BOOLEAN DEFAULT FALSE,
            can_update_teams BOOLEAN DEFAULT FALSE,
            can_delete_teams BOOLEAN DEFAULT FALSE,

            -- Team Usage
            can_view_team_usage BOOLEAN DEFAULT FALSE,

            -- Granular View Permissions — Billing & Settings sidebar visibility
            can_view_current_plan BOOLEAN DEFAULT FALSE,
            can_view_payment_methods BOOLEAN DEFAULT FALSE,
            can_view_billing_history BOOLEAN DEFAULT FALSE,
            can_view_refund_history BOOLEAN DEFAULT FALSE,
            can_view_dispute_history BOOLEAN DEFAULT FALSE,
            can_view_general_settings BOOLEAN DEFAULT FALSE,
            can_view_permissions_roles BOOLEAN DEFAULT FALSE,
            can_view_api_management BOOLEAN DEFAULT FALSE,
            can_view_branding BOOLEAN DEFAULT FALSE,
            can_view_security_settings BOOLEAN DEFAULT FALSE,

            -- Granular Action Permissions — Billing
            can_upgrade_plan BOOLEAN DEFAULT FALSE,
            can_export_usage BOOLEAN DEFAULT FALSE,
            can_add_payment_method BOOLEAN DEFAULT FALSE,
            can_edit_payment_method BOOLEAN DEFAULT FALSE,
            can_delete_payment_method BOOLEAN DEFAULT FALSE,

            -- Granular Action Permissions — Settings
            can_manage_permissions_roles BOOLEAN DEFAULT FALSE,
            can_manage_api_management BOOLEAN DEFAULT FALSE,
            can_manage_branding BOOLEAN DEFAULT FALSE,
            can_manage_security_settings BOOLEAN DEFAULT FALSE,

            -- Invite / password reset flow
            must_reset_password BOOLEAN DEFAULT FALSE,
            user_display_id VARCHAR(20),
            can_view_dashboard BOOLEAN DEFAULT TRUE,
            can_view_support BOOLEAN DEFAULT TRUE
        )
    """,

    "job_descriptions": """
        CREATE TABLE IF NOT EXISTS job_descriptions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            created_by UUID REFERENCES users(id),
            job_id VARCHAR(20),
            title VARCHAR(500) NOT NULL,
            description TEXT,
            department VARCHAR(255),
            location VARCHAR(255),
            employment_type VARCHAR(100),
            remote_type VARCHAR(50),
            must_have_skills JSONB DEFAULT '[]',
            nice_to_have_skills JSONB DEFAULT '[]',
            education_requirements TEXT,
            certifications JSONB DEFAULT '[]',
            experience_min INTEGER,
            experience_max INTEGER,
            domain_keywords JSONB DEFAULT '[]',
            job_level VARCHAR(100),
            industry_type VARCHAR(100),
            salary_min DECIMAL(12,2),
            salary_max DECIMAL(12,2),
            salary_currency VARCHAR(10) DEFAULT 'USD',
            compensation_type VARCHAR(50),
            assessment_guidance TEXT,
            internal_comments TEXT,
            must_have_comments JSONB DEFAULT '[]',
            nice_to_have_comments JSONB DEFAULT '[]',
            coding_required BOOLEAN DEFAULT FALSE,
            supported_languages JSONB DEFAULT '[]',
            allow_overqualified BOOLEAN DEFAULT TRUE,
            creation_method VARCHAR(50) DEFAULT 'manual',
            status VARCHAR(50) DEFAULT 'draft',
            creation_stage VARCHAR(20) DEFAULT 'create',
            published_at TIMESTAMP,
            current_version INTEGER DEFAULT 1,
            requirements TEXT,
            responsibilities TEXT,
            qualifications TEXT,
            benefits TEXT,
            experience_level VARCHAR(100),
            skills JSONB DEFAULT '[]',
            tags JSONB DEFAULT '[]',
            is_remote BOOLEAN DEFAULT FALSE,
            positions_count INTEGER DEFAULT 1,
            application_deadline DATE,
            experience_mandatory BOOLEAN DEFAULT FALSE,
            education_mandatory BOOLEAN DEFAULT FALSE,
            industry_mandatory BOOLEAN DEFAULT FALSE,
            location_mandatory BOOLEAN DEFAULT FALSE,
            ai_prompt TEXT,
            embedding JSONB,
            embedding_model_name VARCHAR(100) DEFAULT 'bge-small-en-v1.5',
            embedding_model_version VARCHAR(20) DEFAULT '1.5',
            embedding_created_at TIMESTAMP,
            embedding_text_hash VARCHAR(64),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "jd_locations": """
        CREATE TABLE IF NOT EXISTS jd_locations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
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

    "folders": """
        CREATE TABLE IF NOT EXISTS folders (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            color VARCHAR(50) DEFAULT '#3B82F6',
            icon VARCHAR(50),
            parent_id UUID REFERENCES folders(id) ON DELETE SET NULL,
            folder_type VARCHAR(50) DEFAULT 'general',
            is_default BOOLEAN DEFAULT FALSE,
            metadata JSONB DEFAULT '{}',
            created_by UUID NOT NULL,
            resume_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "audit_logs": """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            user_id UUID REFERENCES users(id),
            action VARCHAR(100) NOT NULL,
            entity_type VARCHAR(50),
            entity_id UUID,
            details JSONB DEFAULT '{}',
            ip_address VARCHAR(50),
            user_agent TEXT,
            units_consumed INTEGER DEFAULT 0,
            unit_type VARCHAR(50),
            category VARCHAR(100),
            actor_role VARCHAR(100),
            module_type VARCHAR(100),
            session_start_time TIMESTAMP WITH TIME ZONE,
            interruption_time TIMESTAMP WITH TIME ZONE,
            session_end_time TIMESTAMP WITH TIME ZONE,
            total_session_duration DECIMAL(10,2),
            error_origin VARCHAR(100),
            error_code VARCHAR(100),
            refund_flag VARCHAR(10) DEFAULT 'NO',
            candidate_id UUID,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "resumes": """
        CREATE TABLE IF NOT EXISTS resumes (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            uploaded_by UUID,
            candidate_name VARCHAR(255),
            candidate_email VARCHAR(255),
            phone VARCHAR(50),
            current_title VARCHAR(255),
            current_company VARCHAR(255),
            previous_company VARCHAR(255),
            location VARCHAR(255),
            notice_period VARCHAR(50),
            professional_summary TEXT,
            skills JSONB DEFAULT '[]',
            technical_skills JSONB DEFAULT '[]',
            soft_skills JSONB DEFAULT '[]',
            education JSONB DEFAULT '[]',
            experience JSONB DEFAULT '[]',
            certifications JSONB DEFAULT '[]',
            languages JSONB DEFAULT '[]',
            experience_years DECIMAL(4,1),
            projects JSONB DEFAULT '[]',
            publications JSONB DEFAULT '[]',
            awards JSONB DEFAULT '[]',
            hobbies JSONB DEFAULT '[]',
            "references" JSONB DEFAULT '[]',
            volunteer_experience JSONB DEFAULT '[]',
            achievements JSONB DEFAULT '[]',
            linkedin_url VARCHAR(500),
            github_url VARCHAR(500),
            portfolio_url VARCHAR(500),
            objective TEXT,
            additional_info TEXT,
            file_name VARCHAR(500),
            file_path TEXT,
            file_size INTEGER,
            file_type VARCHAR(50),
            file_hash VARCHAR(64),
            extracted_text TEXT,
            embedding JSONB,
            status VARCHAR(50) DEFAULT 'processing',
            source VARCHAR(100) DEFAULT 'manual_upload',
            version INTEGER DEFAULT 1,
            parent_resume_id UUID,
            is_latest_version BOOLEAN DEFAULT TRUE,
            is_duplicate BOOLEAN DEFAULT FALSE,
            duplicate_of UUID,
            is_valid_resume BOOLEAN DEFAULT FALSE,
            is_active BOOLEAN DEFAULT TRUE,
            folder_id UUID REFERENCES folders(id) ON DELETE SET NULL,
            embedding_model_name VARCHAR(100) DEFAULT 'bge-small-en-v1.5',
            embedding_model_version VARCHAR(20) DEFAULT '1.5',
            embedding_dimension INTEGER DEFAULT 384,
            embedding_created_at TIMESTAMP,
            is_archived BOOLEAN DEFAULT FALSE,
            archived_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "ai_talent_match_sessions": """
        CREATE TABLE IF NOT EXISTS ai_talent_match_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            run_by UUID NOT NULL,
            jd_id UUID REFERENCES job_descriptions(id) ON DELETE CASCADE,
            search_query TEXT,
            min_similarity DECIMAL(3,2) DEFAULT 0.5,
            max_results INTEGER DEFAULT 50,
            total_matches INTEGER DEFAULT 0,
            shortlisted INTEGER DEFAULT 0,
            rejected INTEGER DEFAULT 0,
            status VARCHAR(20) DEFAULT 'processing',
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        )
    """,

    "ai_talent_match_results": """
        CREATE TABLE IF NOT EXISTS ai_talent_match_results (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            session_id UUID NOT NULL REFERENCES ai_talent_match_sessions(id) ON DELETE CASCADE,
            resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
            similarity_score DECIMAL(5,4) NOT NULL,
            ai_score DECIMAL(5,2),
            final_score DECIMAL(5,2),
            match_reasons JSONB DEFAULT '[]',
            concerns JSONB DEFAULT '[]',
            recommendation TEXT,
            candidate_name VARCHAR(255),
            candidate_title VARCHAR(255),
            candidate_skills JSONB,
            experience_years DECIMAL(4,1),
            rank INTEGER,
            status VARCHAR(20) DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(session_id, resume_id)
        )
    """,

    "assessments": """
        CREATE TABLE IF NOT EXISTS assessments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            jd_id UUID REFERENCES job_descriptions(id) ON DELETE CASCADE,
            jd_version INTEGER DEFAULT 1,
            created_by UUID REFERENCES users(id),

            -- JD Metadata Snapshot
            jd_experience_level VARCHAR(50),
            jd_complexity VARCHAR(50),
            jd_primary_domain VARCHAR(100),
            jd_skill_depth JSONB DEFAULT '[]',
            jd_coding_required BOOLEAN DEFAULT FALSE,
            jd_supported_languages JSONB DEFAULT '[]',

            title VARCHAR(500) NOT NULL,
            description TEXT,
            duration_minutes INTEGER DEFAULT 30,

            -- Section Configuration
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

            -- Proctoring
            proctoring_enabled BOOLEAN DEFAULT TRUE,

            -- Metadata
            status VARCHAR(50) DEFAULT 'draft',
            published_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            -- Legacy columns for backward compatibility
            instructions TEXT,
            job_description_id UUID REFERENCES job_descriptions(id) ON DELETE SET NULL,
            assessment_type VARCHAR(100) DEFAULT 'technical',
            difficulty_level VARCHAR(50) DEFAULT 'medium',
            passing_score INTEGER DEFAULT 70,
            max_attempts INTEGER DEFAULT 1,
            questions JSONB DEFAULT '[]',
            settings JSONB DEFAULT '{}',
            is_proctored BOOLEAN DEFAULT FALSE,
            randomize_questions BOOLEAN DEFAULT FALSE,
            show_results BOOLEAN DEFAULT TRUE,
            sequence_number INTEGER,
            version INTEGER DEFAULT 1
        )
    """,

    "assessment_submissions": """
        CREATE TABLE IF NOT EXISTS assessment_submissions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
            resume_id UUID REFERENCES resumes(id) ON DELETE SET NULL,
            candidate_email VARCHAR(255) NOT NULL,
            candidate_name VARCHAR(255),
            answers JSONB DEFAULT '[]',
            score DECIMAL(5,2),
            percentage DECIMAL(5,2),
            passed BOOLEAN,
            time_taken_seconds INTEGER,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            status VARCHAR(50) DEFAULT 'pending',
            feedback TEXT,
            proctoring_data JSONB DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "assessment_invitations": """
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
            units_consumed_amount NUMERIC(3,1) DEFAULT 0,
            errors JSONB DEFAULT '[]',
            email_read_at TIMESTAMP,
            bounced_at TIMESTAMP,
            candidate_seq_no INTEGER,
            candidate_display_id VARCHAR(20),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "assessment_attempts": """
        CREATE TABLE IF NOT EXISTS assessment_attempts (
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
            questions_generated_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "assessment_quiz_ans": """
        CREATE TABLE IF NOT EXISTS assessment_quiz_ans (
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

    "assessment_results": """
        CREATE TABLE IF NOT EXISTS assessment_results (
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
    """,

    "proctoring_events": """
        CREATE TABLE IF NOT EXISTS proctoring_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            attempt_id UUID NOT NULL REFERENCES assessment_attempts(id) ON DELETE CASCADE,
            tenant_id UUID,
            event_type VARCHAR(50) NOT NULL,
            severity VARCHAR(20) DEFAULT 'low',
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            details JSONB DEFAULT '{}',
            screenshot_url TEXT,
            client_info JSONB,
            reviewed BOOLEAN DEFAULT FALSE,
            reviewed_by UUID REFERENCES users(id),
            reviewed_at TIMESTAMP,
            review_notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "resume_scores": """
        CREATE TABLE IF NOT EXISTS resume_scores (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
            job_description_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
            overall_score DECIMAL(5,2),
            skills_score DECIMAL(5,2),
            experience_score DECIMAL(5,2),
            education_score DECIMAL(5,2),
            cultural_fit_score DECIMAL(5,2),
            scoring_details JSONB DEFAULT '{}',
            matched_skills JSONB DEFAULT '[]',
            missing_skills JSONB DEFAULT '[]',
            strengths JSONB DEFAULT '[]',
            weaknesses JSONB DEFAULT '[]',
            recommendation TEXT,
            ai_summary TEXT,
            scored_by UUID REFERENCES users(id),
            scoring_model VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(resume_id, job_description_id)
        )
    """,

    "resume_score_details": """
        CREATE TABLE IF NOT EXISTS resume_score_details (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            resume_score_id UUID NOT NULL REFERENCES resume_scores(id) ON DELETE CASCADE,
            criterion_name VARCHAR(100) NOT NULL,
            criterion_type VARCHAR(20) NOT NULL,
            score DECIMAL(4, 2) NOT NULL,
            eligible BOOLEAN DEFAULT FALSE,
            reasoning TEXT,
            evidence JSONB DEFAULT '{}',
            skill_breakdown JSONB DEFAULT '{}',
            created_at TIMESTAMP DEFAULT NOW()
        )
    """,

    "ai_matches": """
        CREATE TABLE IF NOT EXISTS ai_matches (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            job_description_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
            resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
            match_score DECIMAL(5,2),
            semantic_score DECIMAL(5,2),
            keyword_score DECIMAL(5,2),
            experience_match DECIMAL(5,2),
            skills_match DECIMAL(5,2),
            match_details JSONB DEFAULT '{}',
            ranking INTEGER,
            status VARCHAR(50) DEFAULT 'new',
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(job_description_id, resume_id)
        )
    """,

    "interviews": """
        CREATE TABLE IF NOT EXISTS interviews (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            resume_id UUID REFERENCES resumes(id) ON DELETE SET NULL,
            job_description_id UUID REFERENCES job_descriptions(id) ON DELETE SET NULL,
            candidate_name VARCHAR(255) NOT NULL,
            candidate_email VARCHAR(255) NOT NULL,
            interview_type VARCHAR(100) DEFAULT 'screening',
            scheduled_at TIMESTAMP,
            duration_minutes INTEGER DEFAULT 30,
            meeting_link TEXT,
            location VARCHAR(500),
            interviewers JSONB DEFAULT '[]',
            status VARCHAR(50) DEFAULT 'scheduled',
            feedback JSONB DEFAULT '{}',
            overall_rating INTEGER,
            notes TEXT,
            recording_url TEXT,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "activity_logs": """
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
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "settings": """
        CREATE TABLE IF NOT EXISTS settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            key VARCHAR(255) NOT NULL UNIQUE,
            value JSONB,
            category VARCHAR(100) DEFAULT 'general',
            description TEXT,
            is_public BOOLEAN DEFAULT FALSE,
            updated_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "email_templates": """
        CREATE TABLE IF NOT EXISTS email_templates (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name VARCHAR(255) NOT NULL,
            subject VARCHAR(500) NOT NULL,
            body TEXT NOT NULL,
            template_type VARCHAR(100) DEFAULT 'general',
            variables JSONB DEFAULT '[]',
            is_default BOOLEAN DEFAULT FALSE,
            is_active BOOLEAN DEFAULT TRUE,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # RBAC Tables
    "permissions": """
        CREATE TABLE IF NOT EXISTS permissions (
            id SERIAL PRIMARY KEY,
            code VARCHAR(100) NOT NULL UNIQUE,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            module VARCHAR(50) NOT NULL,
            action VARCHAR(50) NOT NULL,
            is_system BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "roles": """
        CREATE TABLE IF NOT EXISTS roles (
            id SERIAL PRIMARY KEY,
            code VARCHAR(100) NOT NULL UNIQUE,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            is_system BOOLEAN DEFAULT FALSE,
            is_default BOOLEAN DEFAULT FALSE,
            priority INTEGER DEFAULT 0,
            parent_role_id INTEGER REFERENCES roles(id) ON DELETE SET NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "role_permissions": """
        CREATE TABLE IF NOT EXISTS role_permissions (
            id SERIAL PRIMARY KEY,
            role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
            permission_id INTEGER NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
            granted_by UUID,
            granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(role_id, permission_id)
        )
    """,

    "user_roles": """
        CREATE TABLE IF NOT EXISTS user_roles (
            id SERIAL PRIMARY KEY,
            user_id UUID NOT NULL,
            role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
            assigned_by UUID,
            assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            is_active BOOLEAN DEFAULT TRUE,
            UNIQUE(user_id, role_id)
        )
    """,

    "user_permissions": """
        CREATE TABLE IF NOT EXISTS user_permissions (
            user_id UUID NOT NULL,
            permission_id INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            PRIMARY KEY (user_id, permission_id),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE
        )
    """,

    "rbac_audit_log": """
        CREATE TABLE IF NOT EXISTS rbac_audit_log (
            id SERIAL PRIMARY KEY,
            action VARCHAR(50) NOT NULL,
            entity_type VARCHAR(50) NOT NULL,
            entity_id VARCHAR(100) NOT NULL,
            entity_name VARCHAR(255),
            changes JSONB,
            performed_by UUID NOT NULL,
            performed_by_name VARCHAR(255),
            performed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ip_address VARCHAR(50),
            user_agent TEXT
        )
    """,

    # Company Settings Table (subscription/plan info + organization profile)
    "company_settings": """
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
            -- Addon credits (separate from plan limits, default 0)
            addon_credits_ru INTEGER DEFAULT 0,
            addon_credits_rs INTEGER DEFAULT 0,
            addon_credits_as INTEGER DEFAULT 0,
            addon_credits_aiu INTEGER DEFAULT 0,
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
            -- Organization Profile Fields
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
            -- Assessment Topic Settings
            assessment_hr_enabled BOOLEAN DEFAULT TRUE,
            assessment_hr_scoring_type VARCHAR(50) DEFAULT 'informational',
            assessment_technical_enabled BOOLEAN DEFAULT TRUE,
            assessment_technical_scoring_type VARCHAR(50) DEFAULT 'scored',
            assessment_coding_enabled BOOLEAN DEFAULT TRUE,
            assessment_coding_scoring_type VARCHAR(50) DEFAULT 'scored',
            is_read_only VARCHAR(10) DEFAULT 'false',
            read_only_reason TEXT,
            read_only_since TIMESTAMP,
            read_only_violations JSONB,
            current_resume_count INTEGER DEFAULT 0,
            current_seat_count INTEGER DEFAULT 0,
            current_job_count INTEGER DEFAULT 0,
            current_storage_used_gb NUMERIC(10,2) DEFAULT 0,
            payment_gateway VARCHAR(50) DEFAULT 'razorpay',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Master Data Tables
    "master_experience_levels": """
        CREATE TABLE IF NOT EXISTS master_experience_levels (
            id SERIAL PRIMARY KEY,
            code VARCHAR(50) NOT NULL UNIQUE,
            label VARCHAR(100) NOT NULL,
            min_years INTEGER,
            max_years INTEGER,
            sort_order INTEGER DEFAULT 0,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "master_education_levels": """
        CREATE TABLE IF NOT EXISTS master_education_levels (
            id SERIAL PRIMARY KEY,
            code VARCHAR(50) NOT NULL UNIQUE,
            label VARCHAR(100) NOT NULL,
            level INTEGER,
            sort_order INTEGER DEFAULT 0,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "master_industry_types": """
        CREATE TABLE IF NOT EXISTS master_industry_types (
            id SERIAL PRIMARY KEY,
            code VARCHAR(50) NOT NULL UNIQUE,
            label VARCHAR(100) NOT NULL,
            description TEXT,
            sort_order INTEGER DEFAULT 0,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Usage Records Table (for tracking quota usage history)
    "usage_records": """
        CREATE TABLE IF NOT EXISTS usage_records (
            id SERIAL PRIMARY KEY,
            tenant_id UUID NOT NULL,
            quota_type VARCHAR(50) NOT NULL,
            amount INTEGER NOT NULL DEFAULT 1,
            operation_type VARCHAR(100),
            resource_id VARCHAR(255),
            user_id UUID,
            metadata JSONB,
            plan_id INTEGER,
            plan_name VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Billing Transactions Table (for tracking billing history)
    "billing_transactions": """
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

    # Queued Plan Upgrades Table (for plan upgrade queue when tenant has active paid plan)
    "queued_plan_upgrades": """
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

    # Resume Upload Batches Table (for tracking bulk resume uploads)
    "resume_upload_batches": """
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

    # Resume Upload Items Table (for tracking individual files in a batch)
    # Note: No FK constraint on batch_id to avoid cross-schema issues in tenant isolation
    "resume_upload_items": """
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
            pre_consumed BOOLEAN,
            queued_at TIMESTAMP,
            candidate_email VARCHAR(255),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            processed_at TIMESTAMP
        )
    """,

    # Email Verifications Table (for signup and password reset OTPs)
    "email_verifications": """
        CREATE TABLE IF NOT EXISTS email_verifications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email VARCHAR(255) NOT NULL,
            otp_code VARCHAR(10) NOT NULL,
            verification_type VARCHAR(20) DEFAULT 'signup' NOT NULL,
            attempts INTEGER DEFAULT 0,
            max_attempts INTEGER DEFAULT 5,
            is_verified BOOLEAN DEFAULT FALSE,
            is_expired BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP NOT NULL,
            verified_at TIMESTAMP,
            full_name VARCHAR(255),
            ip_address VARCHAR(50),
            user_agent VARCHAR(500)
        )
    """,

    # Password Reset Rate Limits Table
    "password_reset_rate_limits": """
        CREATE TABLE IF NOT EXISTS password_reset_rate_limits (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email VARCHAR(255) NOT NULL,
            attempts INTEGER DEFAULT 0,
            window_start TIMESTAMP NOT NULL,
            last_attempt_at TIMESTAMP NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # ==========================================================================
    # IMMUTABLE AUDIT RECORD ENFORCEMENT TABLES
    # ==========================================================================

    # Audit Modification Attempts - Logs blocked UPDATE/DELETE attempts
    "audit_modification_attempts": """
        CREATE TABLE IF NOT EXISTS audit_modification_attempts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            table_name VARCHAR(100) NOT NULL,
            operation VARCHAR(20) NOT NULL,
            record_id UUID,
            attempted_by VARCHAR(255),
            client_ip VARCHAR(50),
            details JSONB DEFAULT '{}',
            attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """,

    # Audit Corrections - Immutable correction records
    "audit_corrections": """
        CREATE TABLE IF NOT EXISTS audit_corrections (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            original_table VARCHAR(100) NOT NULL,
            original_record_id UUID NOT NULL,
            correction_type VARCHAR(50) NOT NULL,
            correction_reason TEXT NOT NULL,
            field_corrected VARCHAR(100),
            original_value TEXT,
            corrected_value TEXT,
            correction_data JSONB DEFAULT '{}',
            corrected_by_id UUID,
            corrected_by_email VARCHAR(255) NOT NULL,
            corrected_by_name VARCHAR(255),
            corrected_by_role VARCHAR(50),
            ip_address VARCHAR(50),
            user_agent TEXT,
            requires_approval BOOLEAN DEFAULT FALSE,
            approved_by_id UUID,
            approved_by_email VARCHAR(255),
            approved_at TIMESTAMP,
            approval_notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """,

    # Compliance Metadata - GDPR/DPDP/CCPA tracking
    "compliance_metadata": """
        CREATE TABLE IF NOT EXISTS compliance_metadata (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            record_table VARCHAR(100) NOT NULL,
            record_id UUID NOT NULL,
            gdpr_applicable BOOLEAN DEFAULT FALSE,
            dpdp_applicable BOOLEAN DEFAULT FALSE,
            ccpa_applicable BOOLEAN DEFAULT FALSE,
            hipaa_applicable BOOLEAN DEFAULT FALSE,
            data_subject_email VARCHAR(255),
            data_subject_type VARCHAR(50),
            retention_period_days INTEGER DEFAULT 2555,
            retention_expires_at TIMESTAMP,
            retention_hold BOOLEAN DEFAULT FALSE,
            retention_hold_reason TEXT,
            last_exported_at TIMESTAMP,
            export_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """,

    # Candidate Consent Logs - Immutable consent records
    "candidate_consent_logs": """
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
            ip_address VARCHAR(50) NOT NULL,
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
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """,

    # Consent Audit Logs - Tracks access to consent data
    "consent_audit_logs": """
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
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """,

    "teams": """
        CREATE TABLE IF NOT EXISTS teams (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            team_lead_id UUID,
            is_active BOOLEAN DEFAULT TRUE,
            created_by UUID,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "team_members": """
        CREATE TABLE IF NOT EXISTS team_members (
            team_id UUID NOT NULL,
            user_id UUID NOT NULL,
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (team_id, user_id)
        )
    """,

    "team_membership_history": """
        CREATE TABLE IF NOT EXISTS team_membership_history (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            team_id UUID NOT NULL,
            user_id UUID NOT NULL,
            team_name VARCHAR(255) NOT NULL,
            event_type VARCHAR(20) NOT NULL,
            event_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
            changed_by UUID
        )
    """,

    "team_history": """
        CREATE TABLE IF NOT EXISTS team_history (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            team_id UUID NOT NULL,
            team_name VARCHAR(255) NOT NULL,
            event_type VARCHAR(50) NOT NULL,
            actor_id UUID,
            actor_name VARCHAR(255),
            target_user_id UUID,
            target_user_name VARCHAR(255),
            details JSONB,
            event_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """,

    "scoring_batches": """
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

    "scoring_batch_items": """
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

    # Chat tables
    "chat_channels": """
        CREATE TABLE IF NOT EXISTS chat_channels (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            type VARCHAR(20) NOT NULL DEFAULT 'channel',
            is_private BOOLEAN DEFAULT FALSE,
            created_by UUID NOT NULL,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "chat_channel_members": """
        CREATE TABLE IF NOT EXISTS chat_channel_members (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            channel_id UUID NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
            user_id UUID NOT NULL,
            role VARCHAR(20) NOT NULL DEFAULT 'member',
            is_muted BOOLEAN DEFAULT FALSE,
            last_read_at TIMESTAMP WITH TIME ZONE,
            joined_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(channel_id, user_id)
        )
    """,

    "chat_messages": """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            channel_id UUID NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
            user_id UUID NOT NULL,
            content TEXT NOT NULL,
            message_type VARCHAR(20) NOT NULL DEFAULT 'text',
            reply_to_id UUID REFERENCES chat_messages(id) ON DELETE SET NULL,
            is_pinned BOOLEAN DEFAULT FALSE,
            is_edited BOOLEAN DEFAULT FALSE,
            is_deleted BOOLEAN DEFAULT FALSE,
            metadata JSONB,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "chat_message_reactions": """
        CREATE TABLE IF NOT EXISTS chat_message_reactions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            message_id UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
            user_id UUID NOT NULL,
            emoji VARCHAR(50) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(message_id, user_id, emoji)
        )
    """,

    # Notifications
    "notifications": """
        CREATE TABLE IF NOT EXISTS notifications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            user_id UUID NOT NULL,
            type VARCHAR(20) NOT NULL DEFAULT 'info',
            category VARCHAR(50) NOT NULL DEFAULT 'system',
            title VARCHAR(255) NOT NULL,
            message TEXT NOT NULL,
            action_label VARCHAR(100),
            action_url VARCHAR(500),
            entity_type VARCHAR(50),
            entity_id UUID,
            is_read BOOLEAN DEFAULT FALSE,
            read_at TIMESTAMP WITH TIME ZONE,
            extra_data JSONB,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP WITH TIME ZONE
        )
    """,

    # ============================================================
    # TABLES ADDED (Feb 2026) - Previously missing from provisioning
    # ============================================================

    # JD Versions - version history of job descriptions
    "jd_versions": """
        CREATE TABLE IF NOT EXISTS jd_versions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            jd_id UUID NOT NULL,
            tenant_id UUID NOT NULL,
            version_number INTEGER NOT NULL,
            published_by UUID NOT NULL,
            published_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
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
            salary_min DECIMAL(12,2),
            salary_max DECIMAL(12,2),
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

    # Assessment Version History
    "assessment_version_history": """
        CREATE TABLE IF NOT EXISTS assessment_version_history (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            title VARCHAR(255),
            description TEXT,
            hr_enabled BOOLEAN,
            hr_percentage INTEGER,
            hr_topics JSONB DEFAULT '[]',
            technical_enabled BOOLEAN,
            technical_percentage INTEGER,
            technical_topics JSONB DEFAULT '[]',
            coding_enabled BOOLEAN,
            coding_percentage INTEGER,
            coding_topics JSONB DEFAULT '[]',
            coding_languages JSONB DEFAULT '[]',
            changed_by UUID NOT NULL REFERENCES users(id),
            changed_by_name VARCHAR(255),
            change_summary TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Proctoring Settings - tenant-level proctoring configuration
    "proctoring_settings": """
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
            recording_retention_days INTEGER DEFAULT 90,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Resume Upload Attempts - upload tracking and validation
    "resume_upload_attempts": """
        CREATE TABLE IF NOT EXISTS resume_upload_attempts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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

    # User Sessions - login session tracking
    "user_sessions": """
        CREATE TABLE IF NOT EXISTS user_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL,
            refresh_token VARCHAR(512) NOT NULL,
            is_valid BOOLEAN DEFAULT TRUE,
            device_info TEXT,
            ip_address VARCHAR(50),
            expires_at TIMESTAMP NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # User Column Preferences - UI column visibility preferences
    "user_column_preferences": """
        CREATE TABLE IF NOT EXISTS user_column_preferences (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL,
            tenant_id UUID NOT NULL,
            module VARCHAR(50) NOT NULL,
            column_key VARCHAR(100) NOT NULL,
            column_label VARCHAR(200) NOT NULL,
            visible BOOLEAN DEFAULT TRUE NOT NULL,
            display_order INTEGER,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL,
            UNIQUE(user_id, module, column_key)
        )
    """,

    # Tenant Unit Pools - unit balance tracking
    "tenant_unit_pools": """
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
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT ck_available_units_non_negative CHECK (available_units >= 0)
        )
    """,

    # Unit Consumption Logs - usage logging
    "unit_consumption_logs": """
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

    # Unit Adjustment Logs - admin adjustments
    "unit_adjustment_logs": """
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

    # Unit Pool Summaries - aggregated daily summary
    "unit_pool_summaries": """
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

    # Unit Addons - addon purchases
    "unit_addons": """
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

    # Manual Refund Logs - refund tracking
    "manual_refund_logs": """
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

    # Support Tickets
    "support_tickets": """
        CREATE TABLE IF NOT EXISTS support_tickets (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ticket_number VARCHAR(20) UNIQUE NOT NULL,
            tenant_id UUID NOT NULL,
            user_id UUID NOT NULL,
            title VARCHAR(255) NOT NULL,
            description TEXT NOT NULL,
            category VARCHAR(50) NOT NULL DEFAULT 'technical',
            priority VARCHAR(20) NOT NULL DEFAULT 'medium',
            status VARCHAR(20) NOT NULL DEFAULT 'open',
            assigned_agent VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Ticket Responses
    "ticket_responses": """
        CREATE TABLE IF NOT EXISTS ticket_responses (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ticket_id UUID NOT NULL,
            from_type VARCHAR(20) NOT NULL,
            message TEXT NOT NULL,
            agent_name VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Ticket Attachments
    "ticket_attachments": """
        CREATE TABLE IF NOT EXISTS ticket_attachments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ticket_id UUID NOT NULL,
            file_name VARCHAR(255) NOT NULL,
            file_size VARCHAR(50),
            file_url VARCHAR(500),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Tenant Agreement Logs - agreement acceptance tracking
    "tenant_agreement_logs": """
        CREATE TABLE IF NOT EXISTS tenant_agreement_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            pending_registration_id UUID,
            user_id UUID,
            user_email VARCHAR(255) NOT NULL,
            user_name VARCHAR(255),
            agreement_type VARCHAR(50) NOT NULL,
            agreement_version VARCHAR(50) NOT NULL,
            agreement_status VARCHAR(20) NOT NULL,
            agreement_action VARCHAR(20) NOT NULL,
            agreement_document_id UUID,
            agreement_document_url TEXT,
            agreement_hash VARCHAR(64),
            context_type VARCHAR(50),
            context_reference_id UUID,
            context_reference_type VARCHAR(50),
            ip_address VARCHAR(50) NOT NULL,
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
            agreement_text_snapshot TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Agreement Audit Logs
    "agreement_audit_logs": """
        CREATE TABLE IF NOT EXISTS agreement_audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            action VARCHAR(50) NOT NULL,
            agreement_log_id UUID,
            actor_type VARCHAR(50) NOT NULL,
            actor_id UUID,
            actor_email VARCHAR(255),
            actor_name VARCHAR(255),
            actor_role VARCHAR(50),
            agreement_type VARCHAR(50),
            agreement_version VARCHAR(50),
            ip_address VARCHAR(50),
            user_agent TEXT,
            details JSONB DEFAULT '{}',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Agreement Versions
    "agreement_versions": """
        CREATE TABLE IF NOT EXISTS agreement_versions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            agreement_type VARCHAR(50) NOT NULL,
            version VARCHAR(50) NOT NULL,
            title VARCHAR(255) NOT NULL,
            summary TEXT,
            content TEXT,
            content_hash VARCHAR(64),
            document_url TEXT,
            is_active BOOLEAN DEFAULT TRUE,
            effective_date TIMESTAMP NOT NULL,
            supersedes_version VARCHAR(50),
            created_by UUID,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # API Keys
    "api_keys": """
        CREATE TABLE IF NOT EXISTS api_keys (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            name VARCHAR(255) NOT NULL,
            key_hash VARCHAR(255) NOT NULL,
            key_prefix VARCHAR(20) NOT NULL,
            status VARCHAR(20) DEFAULT 'active',
            last_used_at TIMESTAMP,
            created_by UUID,
            expires_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Integrations - third-party integration configurations
    "integrations": """
        CREATE TABLE IF NOT EXISTS integrations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            integration_type VARCHAR(50) NOT NULL,
            name VARCHAR(100) NOT NULL,
            description TEXT,
            icon VARCHAR(50),
            category VARCHAR(50),
            is_connected BOOLEAN DEFAULT FALSE,
            config JSONB DEFAULT '{}',
            connected_at TIMESTAMP,
            connected_by UUID,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Internal Support Tickets
    "internal_support_tickets": """
        CREATE TABLE IF NOT EXISTS internal_support_tickets (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ticket_number VARCHAR(20) UNIQUE NOT NULL,
            tenant_id UUID NOT NULL,
            created_by_id UUID NOT NULL,
            created_by_name VARCHAR(255),
            created_by_email VARCHAR(255),
            assigned_to_id UUID,
            assigned_to_name VARCHAR(255),
            title VARCHAR(255) NOT NULL,
            description TEXT NOT NULL,
            category VARCHAR(50) NOT NULL DEFAULT 'general-inquiry',
            priority VARCHAR(20) NOT NULL DEFAULT 'medium',
            status VARCHAR(20) NOT NULL DEFAULT 'open',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Internal Ticket Responses
    "internal_ticket_responses": """
        CREATE TABLE IF NOT EXISTS internal_ticket_responses (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ticket_id UUID NOT NULL,
            user_id UUID NOT NULL,
            user_name VARCHAR(255),
            user_role VARCHAR(50),
            message TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Bulk Scoring Jobs
    "bulk_scoring_jobs": """
        CREATE TABLE IF NOT EXISTS bulk_scoring_jobs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID,
            jd_id UUID NOT NULL,
            initiated_by UUID NOT NULL,
            total_resumes INTEGER NOT NULL,
            completed INTEGER DEFAULT 0,
            failed INTEGER DEFAULT 0,
            status VARCHAR(20) DEFAULT 'queued',
            estimated_completion TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        )
    """,

    # Bulk Scoring Items
    "bulk_scoring_items": """
        CREATE TABLE IF NOT EXISTS bulk_scoring_items (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            job_id UUID NOT NULL,
            resume_id UUID NOT NULL,
            score_id UUID,
            status VARCHAR(20) DEFAULT 'queued',
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            processed_at TIMESTAMP
        )
    """,

    # User Settings - user-specific preferences
    "user_settings": """
        CREATE TABLE IF NOT EXISTS user_settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL UNIQUE,
            email_new_applicant BOOLEAN DEFAULT TRUE,
            email_assessment_complete BOOLEAN DEFAULT TRUE,
            email_interview_scheduled BOOLEAN DEFAULT TRUE,
            email_candidate_message BOOLEAN DEFAULT FALSE,
            email_job_expiring BOOLEAN DEFAULT TRUE,
            push_new_applicant BOOLEAN DEFAULT TRUE,
            push_assessment_complete BOOLEAN DEFAULT FALSE,
            push_interview_reminder BOOLEAN DEFAULT TRUE,
            push_candidate_viewed BOOLEAN DEFAULT FALSE,
            weekly_digest BOOLEAN DEFAULT TRUE,
            monthly_report BOOLEAN DEFAULT TRUE,
            auto_save_jd BOOLEAN DEFAULT TRUE,
            default_job_type VARCHAR(50) DEFAULT 'Full-time',
            default_location VARCHAR(50) DEFAULT 'Remote',
            require_assessment BOOLEAN DEFAULT FALSE,
            auto_publish BOOLEAN DEFAULT FALSE,
            default_expiry_days INTEGER DEFAULT 30,
            auto_screen_resumes BOOLEAN DEFAULT TRUE,
            ai_assistance BOOLEAN DEFAULT TRUE,
            bulk_action_confirmation BOOLEAN DEFAULT TRUE,
            show_advanced_filters BOOLEAN DEFAULT TRUE,
            default_sort_order VARCHAR(50) DEFAULT 'latest',
            profile_visibility VARCHAR(20) DEFAULT 'team',
            show_email BOOLEAN DEFAULT FALSE,
            show_phone BOOLEAN DEFAULT FALSE,
            show_activity_status BOOLEAN DEFAULT TRUE,
            theme VARCHAR(20) DEFAULT 'light',
            language VARCHAR(10) DEFAULT 'en',
            date_format VARCHAR(20) DEFAULT 'MM/DD/YYYY',
            time_format VARCHAR(10) DEFAULT '12h',
            default_view VARCHAR(50) DEFAULT 'dashboard',
            two_factor_enabled BOOLEAN DEFAULT FALSE,
            two_factor_secret VARCHAR(255),
            session_timeout_minutes INTEGER DEFAULT 30,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "ai_interview_sessions": """
        CREATE TABLE IF NOT EXISTS ai_interview_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            candidate_name VARCHAR(255) NOT NULL,
            candidate_email VARCHAR(255) NOT NULL,
            position VARCHAR(255) NOT NULL,
            interview_type VARCHAR(50) DEFAULT 'technical',
            duration_minutes INTEGER DEFAULT 30,
            total_questions INTEGER DEFAULT 15,
            status VARCHAR(50) DEFAULT 'draft',
            interview_token UUID DEFAULT gen_random_uuid(),
            interview_link TEXT,
            consent_video BOOLEAN DEFAULT FALSE,
            consent_audio BOOLEAN DEFAULT FALSE,
            consent_biometric BOOLEAN DEFAULT FALSE,
            consent_ai_analysis BOOLEAN DEFAULT FALSE,
            consent_terms BOOLEAN DEFAULT FALSE,
            consent_accepted_at TIMESTAMP,
            consent_ip VARCHAR(50),
            system_check_passed BOOLEAN DEFAULT FALSE,
            system_check_results JSONB DEFAULT '{}'::jsonb,
            recording_enabled BOOLEAN DEFAULT TRUE,
            send_email_reminder BOOLEAN DEFAULT TRUE,
            enable_ai_analysis BOOLEAN DEFAULT TRUE,
            ai_voice_language VARCHAR(50) DEFAULT 'English (US)',
            custom_questions JSONB DEFAULT '[]'::jsonb,
            special_instructions TEXT,
            score DECIMAL(5,2),
            ai_evaluation JSONB DEFAULT '{}'::jsonb,
            invitation_sent BOOLEAN DEFAULT FALSE,
            created_by UUID NOT NULL,
            scheduled_at TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            jd_id UUID REFERENCES job_descriptions(id) ON DELETE SET NULL,
            resume_id UUID REFERENCES resumes(id) ON DELETE SET NULL,
            config_id UUID,
            jd_title VARCHAR(255),
            jd_experience_level VARCHAR(50),
            jd_must_have_skills JSONB DEFAULT '[]',
            jd_nice_to_have_skills JSONB DEFAULT '[]',
            jd_description TEXT,
            rounds_config JSONB DEFAULT '[]',
            version INTEGER DEFAULT 1,
            available_languages JSONB DEFAULT '["English"]',
            selected_language VARCHAR(50),
            identity_name VARCHAR(255),
            identity_verified BOOLEAN DEFAULT FALSE,
            identity_photo_path TEXT,
            introduction_video_url VARCHAR(500),
            conversation_transcript JSONB DEFAULT '[]',
            recording_file_path TEXT,
            recording_duration_seconds INTEGER,
            tab_switch_count INTEGER DEFAULT 0,
            copy_paste_count INTEGER DEFAULT 0,
            proctoring_violations JSONB DEFAULT '[]',
            unit_consumed BOOLEAN DEFAULT FALSE,
            expires_at TIMESTAMP,
            reminder_sent_at TIMESTAMP,
            display_id VARCHAR(20),
            jd_version INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "ai_interview_invitations": """
        CREATE TABLE IF NOT EXISTS ai_interview_invitations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            session_id UUID NOT NULL,
            tenant_id UUID NOT NULL,
            candidate_name VARCHAR(255) NOT NULL,
            candidate_email VARCHAR(255) NOT NULL,
            email_sent BOOLEAN DEFAULT FALSE,
            email_sent_at TIMESTAMP,
            sent_by UUID,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "ai_interview_settings": """
        CREATE TABLE IF NOT EXISTS ai_interview_settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL UNIQUE,
            default_duration INTEGER DEFAULT 30,
            ai_voice_language VARCHAR(50) DEFAULT 'English (US)',
            auto_record BOOLEAN DEFAULT TRUE,
            send_reminders BOOLEAN DEFAULT TRUE,
            ai_sentiment_analysis BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "ai_interview_version_history": """
        CREATE TABLE IF NOT EXISTS ai_interview_version_history (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            config_id UUID NOT NULL,
            version INTEGER NOT NULL,
            jd_id UUID,
            jd_title VARCHAR(255),
            position VARCHAR(255),
            interview_type VARCHAR(50),
            duration_minutes INTEGER,
            total_questions INTEGER,
            rounds_config JSONB,
            recording_enabled BOOLEAN,
            ai_voice_language VARCHAR(50),
            custom_questions JSONB,
            special_instructions TEXT,
            status VARCHAR(50),
            changed_by UUID,
            changed_by_name VARCHAR(255),
            change_summary VARCHAR(500),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "disputes": """
        CREATE TABLE IF NOT EXISTS disputes (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            control_plane_dispute_id UUID,
            data_plane_dispute_id UUID,
            consumption_log_id VARCHAR(255) NOT NULL,
            unit_type VARCHAR(10) NOT NULL,
            units_to_refund NUMERIC(10, 2) NOT NULL,
            reason VARCHAR(50) NOT NULL,
            description TEXT,
            status VARCHAR(50) NOT NULL DEFAULT 'PENDING_REVIEW',
            requested_by_id UUID NOT NULL,
            requested_by_name VARCHAR(255),
            requested_by_email VARCHAR(255),
            requested_by_role VARCHAR(50),
            audit_trail JSONB,
            resolution_notes TEXT,
            units_restored NUMERIC(10, 2),
            refund_transaction_id VARCHAR(255),
            resolved_by VARCHAR(255),
            resolved_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "hr_question_bank": """
        CREATE TABLE IF NOT EXISTS hr_question_bank (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            question_text TEXT NOT NULL,
            answer_type VARCHAR(10) NOT NULL DEFAULT 'text',
            correct_answer VARCHAR(10),
            is_default BOOLEAN NOT NULL DEFAULT FALSE,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            display_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    # Global candidate identity — one row per unique email per tenant
    # Links a global CID (e.g. "CID-0001") to a candidate across all modules
    # Previously only created via Alembic migration; added here so every new
    # tenant gets it via run_migrations() regardless of provisioning path.
    "entity_display_id_sequences": """
        CREATE TABLE IF NOT EXISTS entity_display_id_sequences (
            tenant_id UUID NOT NULL,
            prefix VARCHAR(20) NOT NULL,
            last_seq INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, prefix)
        )
    """,

    "candidates": """
        CREATE TABLE IF NOT EXISTS candidates (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            email VARCHAR(255) NOT NULL,
            name VARCHAR(255),
            phone VARCHAR(50),
            cid_seq_no INTEGER NOT NULL,
            cid VARCHAR(20) NOT NULL,
            first_seen_in VARCHAR(50),
            created_at TIMESTAMP NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_candidates_tenant_email UNIQUE (tenant_id, email),
            CONSTRAINT uq_candidates_tenant_cid_seq UNIQUE (tenant_id, cid_seq_no)
        )
    """,
}

# ALTER TABLE migrations — column additions for existing tenants (applied during catch-up)
MIGRATION_ALTER_TABLES = {
    "add_plan_info_to_usage_records": "ALTER TABLE usage_records ADD COLUMN IF NOT EXISTS plan_id INTEGER, ADD COLUMN IF NOT EXISTS plan_name VARCHAR(100)",
    "add_plan_info_to_unit_consumption_logs": "ALTER TABLE unit_consumption_logs ADD COLUMN IF NOT EXISTS plan_id INTEGER, ADD COLUMN IF NOT EXISTS plan_name VARCHAR(100)",
}

# Index definitions
MIGRATION_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
    "CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_candidate_email ON resumes(candidate_email)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_status ON resumes(status)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_folder_id ON resumes(folder_id)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_job_description_id ON resumes(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_descriptions_status ON job_descriptions(status)",
    "CREATE INDEX IF NOT EXISTS idx_job_descriptions_created_by ON job_descriptions(created_by)",
    "CREATE INDEX IF NOT EXISTS idx_job_descriptions_job_id ON job_descriptions(job_id)",
    "CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON jd_locations(jd_id)",
    "CREATE INDEX IF NOT EXISTS idx_assessments_job_description_id ON assessments(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_assessment_submissions_assessment_id ON assessment_submissions(assessment_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_scores_resume_id ON resume_scores(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_scores_job_description_id ON resume_scores(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_score_details_score_id ON resume_score_details(resume_score_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_score_details_criterion_type ON resume_score_details(criterion_type)",
    "CREATE INDEX IF NOT EXISTS idx_ai_matches_job_description_id ON ai_matches(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_matches_resume_id ON ai_matches(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_activity_logs_user_id ON activity_logs(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_activity_logs_entity_type ON activity_logs(entity_type)",
    "CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON activity_logs(created_at)",
    # Audit logs indexes
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_entity ON audit_logs(entity_type, entity_id)",
    # RBAC indexes
    "CREATE INDEX IF NOT EXISTS idx_permissions_module ON permissions(module)",
    "CREATE INDEX IF NOT EXISTS idx_permissions_code ON permissions(code)",
    "CREATE INDEX IF NOT EXISTS idx_roles_code ON roles(code)",
    "CREATE INDEX IF NOT EXISTS idx_roles_parent ON roles(parent_role_id)",
    "CREATE INDEX IF NOT EXISTS idx_role_permissions_role ON role_permissions(role_id)",
    "CREATE INDEX IF NOT EXISTS idx_role_permissions_permission ON role_permissions(permission_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_roles_user ON user_roles(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_roles_role ON user_roles(role_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_roles_active ON user_roles(user_id, is_active)",
    "CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id ON user_permissions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id ON user_permissions(permission_id)",
    "CREATE INDEX IF NOT EXISTS idx_rbac_audit_entity ON rbac_audit_log(entity_type, entity_id)",
    "CREATE INDEX IF NOT EXISTS idx_rbac_audit_user ON rbac_audit_log(performed_by)",
    "CREATE INDEX IF NOT EXISTS idx_rbac_audit_date ON rbac_audit_log(performed_at)",
    # Master data indexes
    "CREATE INDEX IF NOT EXISTS idx_master_experience_active ON master_experience_levels(is_active)",
    "CREATE INDEX IF NOT EXISTS idx_master_education_active ON master_education_levels(is_active)",
    "CREATE INDEX IF NOT EXISTS idx_master_industry_active ON master_industry_types(is_active)",
    # Teams indexes
    "CREATE INDEX IF NOT EXISTS idx_teams_tenant ON teams(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_teams_active ON teams(is_active)",
    "CREATE INDEX IF NOT EXISTS idx_team_members_team ON team_members(team_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_members_user ON team_members(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_membership_history_tenant ON team_membership_history(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_membership_history_team ON team_membership_history(team_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_membership_history_user ON team_membership_history(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_history_tenant ON team_history(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_history_team ON team_history(team_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_history_event_at ON team_history(event_at DESC)",
    # Scoring batch indexes
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_tenant ON scoring_batches(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_jd ON scoring_batches(jd_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_status ON scoring_batches(status)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_batch ON scoring_batch_items(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_resume ON scoring_batch_items(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_status ON scoring_batch_items(status)",
    # Company settings index
    "CREATE INDEX IF NOT EXISTS idx_company_settings_tenant ON company_settings(tenant_id)",
    # Billing transactions indexes
    "CREATE INDEX IF NOT EXISTS idx_billing_transactions_tenant_id ON billing_transactions(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_transactions_invoice ON billing_transactions(invoice_number)",
    "CREATE INDEX IF NOT EXISTS idx_billing_transactions_date ON billing_transactions(transaction_date DESC)",
    "CREATE INDEX IF NOT EXISTS idx_billing_transactions_type ON billing_transactions(transaction_type)",
    # Resume features indexes
    "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_id ON resumes(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_active ON resumes(tenant_id, is_active)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_uploaded_by ON resumes(uploaded_by)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_experience_years ON resumes(experience_years)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_file_hash ON resumes(file_hash)",
    # AI Talent Match indexes
    "CREATE INDEX IF NOT EXISTS idx_match_sessions_tenant ON ai_talent_match_sessions(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_match_sessions_jd ON ai_talent_match_sessions(jd_id)",
    "CREATE INDEX IF NOT EXISTS idx_match_sessions_status ON ai_talent_match_sessions(status)",
    "CREATE INDEX IF NOT EXISTS idx_match_results_session ON ai_talent_match_results(session_id)",
    "CREATE INDEX IF NOT EXISTS idx_match_results_resume ON ai_talent_match_results(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_match_results_status ON ai_talent_match_results(status)",
    # Usage records indexes
    "CREATE INDEX IF NOT EXISTS idx_usage_records_tenant ON usage_records(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_usage_records_quota_type ON usage_records(quota_type)",
    "CREATE INDEX IF NOT EXISTS idx_usage_records_created_at ON usage_records(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_usage_records_tenant_quota ON usage_records(tenant_id, quota_type)",
    # Resume upload batch indexes
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_batches_tenant ON resume_upload_batches(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_batches_status ON resume_upload_batches(status)",
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_items_batch ON resume_upload_items(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_items_status ON resume_upload_items(status)",
    # Assessment invitations indexes
    "CREATE INDEX IF NOT EXISTS idx_invitations_assessment_id ON assessment_invitations(assessment_id)",
    "CREATE INDEX IF NOT EXISTS idx_invitations_tenant_id ON assessment_invitations(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_invitations_token ON assessment_invitations(invitation_token)",
    "CREATE INDEX IF NOT EXISTS idx_invitations_email ON assessment_invitations(candidate_email)",
    "CREATE INDEX IF NOT EXISTS idx_invitations_status ON assessment_invitations(status)",
    # Assessment attempts indexes
    "CREATE INDEX IF NOT EXISTS idx_attempts_invitation_id ON assessment_attempts(invitation_id)",
    "CREATE INDEX IF NOT EXISTS idx_attempts_assessment_id ON assessment_attempts(assessment_id)",
    "CREATE INDEX IF NOT EXISTS idx_attempts_status ON assessment_attempts(status)",
    # Assessment quiz answers indexes
    "CREATE INDEX IF NOT EXISTS idx_quiz_ans_attempt_id ON assessment_quiz_ans(attempt_id)",
    "CREATE INDEX IF NOT EXISTS idx_quiz_ans_assessment_id ON assessment_quiz_ans(assessment_id)",
    "CREATE INDEX IF NOT EXISTS idx_quiz_ans_round_order ON assessment_quiz_ans(attempt_id, round_order, question_order)",
    "CREATE INDEX IF NOT EXISTS idx_quiz_ans_status ON assessment_quiz_ans(attempt_id, status)",
    # Assessment results indexes
    "CREATE INDEX IF NOT EXISTS idx_results_attempt_id ON assessment_results(attempt_id)",
    # Email verification indexes
    "CREATE INDEX IF NOT EXISTS idx_email_verifications_email ON email_verifications(email)",
    "CREATE INDEX IF NOT EXISTS idx_email_verifications_type ON email_verifications(verification_type)",
    "CREATE INDEX IF NOT EXISTS idx_email_verifications_created ON email_verifications(created_at)",
    # Password reset rate limits indexes
    "CREATE INDEX IF NOT EXISTS idx_password_reset_rate_limits_email ON password_reset_rate_limits(email)",
    "CREATE INDEX IF NOT EXISTS idx_password_reset_rate_limits_created ON password_reset_rate_limits(created_at)",
    # Scoring batches indexes (for async bulk scoring via Celery)
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_tenant_id ON scoring_batches(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_jd_id ON scoring_batches(jd_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_status ON scoring_batches(status)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_created_at ON scoring_batches(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_batch_id ON scoring_batch_items(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_resume_id ON scoring_batch_items(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_status ON scoring_batch_items(status)",
    # Audit enforcement indexes
    "CREATE INDEX IF NOT EXISTS idx_audit_mod_attempts_table ON audit_modification_attempts(table_name, attempted_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_mod_attempts_date ON audit_modification_attempts(attempted_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_corrections_original ON audit_corrections(original_table, original_record_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_corrections_date ON audit_corrections(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_corrections_type ON audit_corrections(correction_type, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_compliance_meta_record ON compliance_metadata(record_table, record_id)",
    "CREATE INDEX IF NOT EXISTS idx_compliance_meta_subject ON compliance_metadata(data_subject_email)",
    # Consent logs indexes
    "CREATE INDEX IF NOT EXISTS idx_consent_logs_tenant ON candidate_consent_logs(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_consent_logs_email ON candidate_consent_logs(candidate_email)",
    "CREATE INDEX IF NOT EXISTS idx_consent_logs_feature ON candidate_consent_logs(feature_name)",
    "CREATE INDEX IF NOT EXISTS idx_consent_logs_date ON candidate_consent_logs(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_consent_audit_tenant ON consent_audit_logs(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_consent_audit_date ON consent_audit_logs(created_at)",
    # HR Question Bank indexes
    "CREATE INDEX IF NOT EXISTS idx_hr_qb_tenant_id ON hr_question_bank(tenant_id)",
    # Chat indexes
    "CREATE INDEX IF NOT EXISTS idx_chat_channels_tenant ON chat_channels(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_channels_type ON chat_channels(type)",
    "CREATE INDEX IF NOT EXISTS idx_chat_channels_created_by ON chat_channels(created_by)",
    "CREATE INDEX IF NOT EXISTS idx_chat_channels_active ON chat_channels(is_active)",
    "CREATE INDEX IF NOT EXISTS idx_chat_channel_members_channel ON chat_channel_members(channel_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_channel_members_user ON chat_channel_members(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_channel ON chat_messages(channel_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_user ON chat_messages(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_created ON chat_messages(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_channel_created ON chat_messages(channel_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_chat_reactions_message ON chat_message_reactions(message_id)",
    # Notification indexes
    "CREATE INDEX IF NOT EXISTS idx_notifications_tenant ON notifications(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications(user_id, is_read)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user_created ON notifications(user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_tenant_user ON notifications(tenant_id, user_id)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at)",
    # ============================================================
    # INDEXES FOR TABLES ADDED (Feb 2026)
    # ============================================================
    # JD Versions
    "CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON jd_versions(jd_id)",
    "CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant ON jd_versions(tenant_id)",
    # Assessment Version History
    "CREATE INDEX IF NOT EXISTS idx_assessment_version_history_assessment ON assessment_version_history(assessment_id)",
    "CREATE INDEX IF NOT EXISTS idx_assessment_version_history_version ON assessment_version_history(assessment_id, version)",
    # Proctoring Settings
    "CREATE INDEX IF NOT EXISTS idx_proctoring_settings_tenant ON proctoring_settings(tenant_id)",
    # Resume Upload Attempts
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_tenant ON resume_upload_attempts(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_user ON resume_upload_attempts(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_created ON resume_upload_attempts(created_at)",
    # User Sessions
    "CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_sessions_valid ON user_sessions(user_id, is_valid)",
    # User Column Preferences
    "CREATE INDEX IF NOT EXISTS idx_user_column_prefs_user ON user_column_preferences(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_column_prefs_module ON user_column_preferences(user_id, module)",
    # Tenant Unit Pools
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_tenant_unit_pools_tenant_type ON tenant_unit_pools(tenant_id, unit_type)",
    # Unit Consumption Logs
    "CREATE INDEX IF NOT EXISTS ix_consumption_tenant_date ON unit_consumption_logs(tenant_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_consumption_user_date ON unit_consumption_logs(user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_consumption_type_status ON unit_consumption_logs(unit_type, status)",
    "CREATE INDEX IF NOT EXISTS ix_consumption_team_date ON unit_consumption_logs(team_id, created_at)",
    # Unit Adjustment Logs
    "CREATE INDEX IF NOT EXISTS ix_adjustment_tenant_date ON unit_adjustment_logs(tenant_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_adjustment_actor ON unit_adjustment_logs(actor_id, created_at)",
    # Unit Pool Summaries
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_summary_tenant_date ON unit_pool_summaries(tenant_id, summary_date)",
    "CREATE INDEX IF NOT EXISTS ix_summary_type_date ON unit_pool_summaries(unit_type, summary_date)",
    # Unit Addons
    "CREATE INDEX IF NOT EXISTS ix_addons_tenant_status ON unit_addons(tenant_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_addons_status_created ON unit_addons(status, created_at)",
    # Manual Refund Logs
    "CREATE INDEX IF NOT EXISTS ix_manual_refund_tenant_date ON manual_refund_logs(tenant_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_manual_refund_bi_staff ON manual_refund_logs(bi_staff_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_manual_refund_status ON manual_refund_logs(acknowledgement_status, created_at)",
    # Support Tickets
    "CREATE INDEX IF NOT EXISTS idx_support_tickets_tenant ON support_tickets(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status)",
    "CREATE INDEX IF NOT EXISTS idx_ticket_responses_ticket ON ticket_responses(ticket_id)",
    "CREATE INDEX IF NOT EXISTS idx_ticket_attachments_ticket ON ticket_attachments(ticket_id)",
    # Agreement Logs
    "CREATE INDEX IF NOT EXISTS ix_agreement_tenant_type ON tenant_agreement_logs(tenant_id, agreement_type)",
    "CREATE INDEX IF NOT EXISTS ix_agreement_tenant_date ON tenant_agreement_logs(tenant_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_agreement_audit_tenant_date ON agreement_audit_logs(tenant_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_agreement_version_type_active ON agreement_versions(agreement_type, is_active)",
    # API Keys
    "CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id)",
    # Integrations
    "CREATE INDEX IF NOT EXISTS idx_integrations_tenant ON integrations(tenant_id)",
    # Internal Tickets
    "CREATE INDEX IF NOT EXISTS idx_internal_tickets_tenant ON internal_support_tickets(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_internal_tickets_status ON internal_support_tickets(status)",
    "CREATE INDEX IF NOT EXISTS idx_internal_ticket_responses_ticket ON internal_ticket_responses(ticket_id)",
    # Bulk Scoring
    "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_jobs_tenant ON bulk_scoring_jobs(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_jobs_status ON bulk_scoring_jobs(status)",
    "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_items_job ON bulk_scoring_items(job_id)",
    "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_items_status ON bulk_scoring_items(status)",
    # User Settings
    "CREATE INDEX IF NOT EXISTS idx_user_settings_user ON user_settings(user_id)",
    # AI Interview
    "CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_tenant ON ai_interview_sessions(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_session ON ai_interview_invitations(session_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_tenant ON ai_interview_invitations(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_interview_settings_tenant ON ai_interview_settings(tenant_id)",
]


# RBAC Seed Data
RBAC_SEED_PERMISSIONS = """
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
-- Job Descriptions
('jd:create', 'Create Job Description', 'Create new job descriptions', 'jd', 'create', TRUE),
('jd:read', 'View Job Description', 'View job descriptions', 'jd', 'read', TRUE),
('jd:update', 'Update Job Description', 'Edit existing job descriptions', 'jd', 'update', TRUE),
('jd:delete', 'Delete Job Description', 'Delete job descriptions', 'jd', 'delete', TRUE),
('jd:export', 'Export Job Descriptions', 'Export JD data to various formats', 'jd', 'export', TRUE),
('jd:duplicate', 'Duplicate Job Description', 'Create copies of existing JDs', 'jd', 'duplicate', TRUE),
('jd:archive', 'Archive Job Description', 'Archive job descriptions', 'jd', 'archive', TRUE),
('jd:disable', 'Disable Job Description', 'Disable job descriptions', 'jd', 'disable', TRUE),

-- Resume Scoring
('resume_scoring:create', 'Score Resumes', 'Run AI scoring on resumes', 'resume_scoring', 'create', TRUE),
('resume_scoring:export', 'Export Scores', 'Export scoring results', 'resume_scoring', 'export', TRUE),
('resume_scoring:download', 'Download Scorecard', 'Download resume scorecards', 'resume_scoring', 'download', TRUE),
('resume_scoring:delete', 'Delete Scores', 'Delete scoring results', 'resume_scoring', 'delete', TRUE),

-- AI Talent Match
('ai_talent_match:create', 'Run AI Match', 'Run AI talent matching', 'ai_talent_match', 'create', TRUE),
('ai_talent_match:apply', 'Apply for Job', 'Apply candidates to jobs', 'ai_talent_match', 'apply', TRUE),
('ai_talent_match:delete', 'Delete Match', 'Delete AI match results', 'ai_talent_match', 'delete', TRUE),
('ai_talent_match:export', 'Export Match', 'Export AI match results', 'ai_talent_match', 'export', TRUE),

-- Resumes
('resumes:create', 'Upload Resumes', 'Upload and create resume records', 'resumes', 'create', TRUE),
('resumes:read', 'View Resumes', 'View resume details', 'resumes', 'read', TRUE),
('resumes:update', 'Update Resumes', 'Edit resume information', 'resumes', 'update', TRUE),
('resumes:delete', 'Delete Resumes', 'Delete resumes from system', 'resumes', 'delete', TRUE),
('resumes:download', 'Download Resumes', 'Download resume files', 'resumes', 'download', TRUE),
('resumes:parse', 'Parse Resumes', 'Run AI parsing on resumes', 'resumes', 'parse', TRUE),
('resumes:score', 'Score Resumes', 'Run AI scoring against JDs', 'resumes', 'score', TRUE),
('resumes:export', 'Export Resumes', 'Export resume data in bulk', 'resumes', 'export', TRUE),
('resumes:bulk_upload', 'Bulk Upload Resumes', 'Upload multiple resumes at once', 'resumes', 'bulk_upload', TRUE),

-- My Resumes (Own Uploads)
('my_resumes:create', 'Upload My Resumes', 'Upload own resumes', 'my_resumes', 'create', TRUE),
('my_resumes:read', 'View My Resumes', 'View own uploaded resumes', 'my_resumes', 'read', TRUE),
('my_resumes:update', 'Update My Resumes', 'Edit own uploaded resumes', 'my_resumes', 'update', TRUE),
('my_resumes:delete', 'Delete My Resumes', 'Delete own uploaded resumes', 'my_resumes', 'delete', TRUE),
('my_resumes:archive', 'Archive My Resumes', 'Archive own uploaded resumes', 'my_resumes', 'archive', TRUE),
('my_resumes:apply_assessment', 'Apply to Assessment', 'Apply resumes to assessments', 'my_resumes', 'apply_assessment', TRUE),

-- Internal Database
('internal_db:read', 'Access Internal Database', 'Access internal candidate database', 'internal_db', 'read', TRUE),
('internal_db:create', 'Add to Internal DB', 'Add candidates to internal database', 'internal_db', 'create', TRUE),
('internal_db:delete', 'Delete from Internal DB', 'Remove candidates from internal database', 'internal_db', 'delete', TRUE),
('internal_db:export', 'Export Internal DB', 'Export internal database', 'internal_db', 'export', TRUE),
('internal_db:archive', 'Archive in Internal DB', 'Archive candidates in internal database', 'internal_db', 'archive', TRUE),
('internal_db:apply_assessment', 'Apply to Assessment', 'Apply internal DB candidates to assessments', 'internal_db', 'apply_assessment', TRUE),

-- Assessments
('assessments:create', 'Create Assessments', 'Create new assessments', 'assessments', 'create', TRUE),
('assessments:read', 'View Assessments', 'View assessment details', 'assessments', 'read', TRUE),
('assessments:update', 'Update Assessments', 'Edit assessments', 'assessments', 'update', TRUE),
('assessments:delete', 'Delete Assessments', 'Delete assessments', 'assessments', 'delete', TRUE),
('assessments:invite', 'Invite Candidates', 'Send assessment invitations', 'assessments', 'invite', TRUE),
('assessments:review', 'Review Assessments', 'Review and evaluate submissions', 'assessments', 'review', TRUE),
('assessments:export', 'Export Assessment Results', 'Export assessment data', 'assessments', 'export', TRUE),
('assessments:archive', 'Archive Assessments', 'Archive assessments', 'assessments', 'archive', TRUE),
('assessments:share', 'Share Assessments', 'Share assessment links', 'assessments', 'share', TRUE),
('assessments:download_report', 'Download Assessment Report', 'Download individual assessment reports', 'assessments', 'download_report', TRUE),
('assessments:batch_download', 'Batch Download Assessment Reports', 'Batch download assessment reports', 'assessments', 'batch_download', TRUE),
('assessments:add_question', 'Add Assessment Question', 'Add question to assessment', 'assessments', 'add_question', TRUE),
('assessments:edit_question', 'Edit Assessment Question', 'Edit question in assessment', 'assessments', 'edit_question', TRUE),
('assessments:delete_question', 'Delete Assessment Question', 'Delete question from assessment', 'assessments', 'delete_question', TRUE),

-- HR Question Bank
('hr_question_bank:read', 'View HR Question Bank', 'View HR question bank', 'hr_question_bank', 'read', TRUE),
('hr_question_bank:create', 'Create HR Question', 'Create HR question bank entries', 'hr_question_bank', 'create', TRUE),
('hr_question_bank:update', 'Update HR Question', 'Update HR question bank entries', 'hr_question_bank', 'update', TRUE),
('hr_question_bank:delete', 'Delete HR Question', 'Delete HR question bank entries', 'hr_question_bank', 'delete', TRUE),

-- AI Interview
('ai_interviews:run', 'Run AI Interviews', 'Legacy AI interview feature access', 'ai_interview', 'run', TRUE),
('ai_interview:read', 'View AI Interviews', 'View AI interview configurations and details', 'ai_interview', 'read', TRUE),
('ai_interview:create', 'Create AI Interviews', 'Create AI interview configurations', 'ai_interview', 'create', TRUE),
('ai_interview:update', 'Update AI Interviews', 'Edit AI interview configurations', 'ai_interview', 'update', TRUE),
('ai_interview:share', 'Share AI Interviews', 'Share AI interview links', 'ai_interview', 'share', TRUE),
('ai_interview:invite', 'Invite to AI Interviews', 'Invite candidates to AI interviews', 'ai_interview', 'invite', TRUE),
('ai_interview:publish', 'Publish AI Interviews', 'Publish AI interview configurations', 'ai_interview', 'publish', TRUE),
('ai_interview:archive', 'Archive AI Interviews', 'Archive AI interview configurations', 'ai_interview', 'archive', TRUE),
('ai_interview:delete', 'Delete AI Interviews', 'Delete AI interview configurations', 'ai_interview', 'delete', TRUE),

-- Candidates
('candidates:create', 'Add Candidates', 'Add new candidate profiles', 'candidates', 'create', TRUE),
('candidates:read', 'View Candidates', 'View candidate information', 'candidates', 'read', TRUE),
('candidates:update', 'Update Candidates', 'Edit candidate profiles', 'candidates', 'update', TRUE),
('candidates:delete', 'Delete Candidates', 'Remove candidate records', 'candidates', 'delete', TRUE),
('candidates:export', 'Export Candidates', 'Export candidate data', 'candidates', 'export', TRUE),

-- Analytics
('analytics:read', 'View Analytics', 'Access analytics dashboard', 'analytics', 'read', TRUE),
('analytics:export', 'Export Analytics', 'Export analytics reports', 'analytics', 'export', TRUE),
('analytics:custom_reports', 'Create Custom Reports', 'Build custom analytics reports', 'analytics', 'custom_reports', TRUE),

-- Reports
('reports:read', 'View Reports', 'Access system reports', 'reports', 'read', TRUE),
('reports:create', 'Create Reports', 'Generate new reports', 'reports', 'create', TRUE),
('reports:export', 'Export Reports', 'Download reports in various formats', 'reports', 'export', TRUE),
('reports:schedule', 'Schedule Reports', 'Set up automated report generation', 'reports', 'schedule', TRUE),

-- Notifications
('notifications:read', 'View Notifications', 'View system notifications', 'notifications', 'read', TRUE),
('notifications:manage', 'Manage Notifications', 'Configure notification preferences', 'notifications', 'manage', TRUE),
('notifications:send', 'Send Notifications', 'Send notifications to users', 'notifications', 'send', TRUE),

-- Email Templates
('email_templates:read', 'View Email Templates', 'View email template library', 'email_templates', 'read', TRUE),
('email_templates:create', 'Create Email Templates', 'Create custom email templates', 'email_templates', 'create', TRUE),
('email_templates:update', 'Update Email Templates', 'Edit email templates', 'email_templates', 'update', TRUE),
('email_templates:delete', 'Delete Email Templates', 'Remove email templates', 'email_templates', 'delete', TRUE),

-- File Management
('files:upload', 'Upload Files', 'Upload files to system', 'files', 'upload', TRUE),
('files:read', 'View Files', 'View and download files', 'files', 'read', TRUE),
('files:delete', 'Delete Files', 'Remove files from system', 'files', 'delete', TRUE),
('files:manage_storage', 'Manage Storage', 'View and manage storage usage', 'files', 'manage_storage', TRUE),

-- Settings
('settings:read', 'View Settings', 'View system settings', 'settings', 'read', TRUE),
('settings:update', 'Update Settings', 'Modify system settings', 'settings', 'update', TRUE),
('settings:integrations', 'Manage Integrations', 'Configure external integrations', 'settings', 'integrations', TRUE),
('settings:branding', 'Manage Branding', 'Customize company branding', 'settings', 'branding', TRUE),
('settings:general', 'General Settings', 'Access general settings', 'settings', 'general', TRUE),
('settings:permissions_roles', 'Permissions & Roles', 'Access permissions and roles settings', 'settings', 'permissions_roles', TRUE),
('settings:api_management', 'API Management', 'Access API management settings', 'settings', 'api_management', TRUE),

-- Support
('support:security_settings', 'Security Settings', 'Access security settings', 'support', 'security_settings', TRUE),

-- Users
('users:create', 'Create Users', 'Invite and create new users', 'users', 'create', TRUE),
('users:read', 'View Users', 'View user list and details', 'users', 'read', TRUE),
('users:update', 'Update Users', 'Edit user information', 'users', 'update', TRUE),
('users:delete', 'Delete Users', 'Remove users from system', 'users', 'delete', TRUE),
('users:manage_permissions', 'Manage User Permissions', 'Assign and modify user permissions', 'users', 'manage_permissions', TRUE),
('users:impersonate', 'Impersonate Users', 'Login as another user for support', 'users', 'impersonate', TRUE),

-- Roles
('roles:create', 'Create Roles', 'Create custom roles', 'roles', 'create', TRUE),
('roles:read', 'View Roles', 'View role list and permissions', 'roles', 'read', TRUE),
('roles:update', 'Update Roles', 'Modify role permissions', 'roles', 'update', TRUE),
('roles:delete', 'Delete Roles', 'Delete custom roles', 'roles', 'delete', TRUE),

-- Billing (RBAC03)
('billing:read', 'View Billing', 'View billing information and payment methods', 'billing', 'read', TRUE),
('billing:update', 'Manage Billing', 'Update billing information and payment methods', 'billing', 'update', TRUE),
('billing:upgrade', 'Upgrade Plan', 'Upgrade subscription plan', 'billing', 'upgrade', TRUE),

-- Payment Methods
('payment_methods:create', 'Add Payment Method', 'Add new payment methods', 'payment_methods', 'create', TRUE),
('payment_methods:read', 'View Payment Methods', 'View payment methods', 'payment_methods', 'read', TRUE),
('payment_methods:update', 'Edit Payment Method', 'Edit payment methods', 'payment_methods', 'update', TRUE),
('payment_methods:delete', 'Delete Payment Method', 'Delete payment methods', 'payment_methods', 'delete', TRUE),

-- Billing History
('billing_history:read', 'View Billing History', 'View billing history', 'billing_history', 'read', TRUE),

-- Refund History
('refund_history:read', 'View Refund History', 'View refund history', 'refund_history', 'read', TRUE),

-- Dispute History
('dispute_history:read', 'View Dispute History', 'View dispute history', 'dispute_history', 'read', TRUE),

-- Invoices
('invoices:create', 'Create Invoices', 'Generate new invoices', 'invoices', 'create', TRUE),
('invoices:read', 'View Invoices', 'View invoices and payment history', 'invoices', 'read', TRUE),
('invoices:update', 'Update Invoices', 'Edit invoice details', 'invoices', 'update', TRUE),
('invoices:download', 'Download Invoices', 'Download invoice PDFs', 'invoices', 'download', TRUE),

-- Usage & Quotas
('usage:read', 'View Usage', 'View usage metrics and quota information', 'usage', 'read', TRUE),
('usage:update', 'Manage Usage', 'Update usage quotas and limits', 'usage', 'update', TRUE),
('usage:export', 'Export Usage Data', 'Export usage reports', 'usage', 'export', TRUE),
('usage:upgrade', 'Upgrade Quota', 'Upgrade usage quotas', 'usage', 'upgrade', TRUE),

-- Audit Logs
('audit:read', 'View Audit Logs', 'Access system audit logs', 'audit', 'read', TRUE),
('audit:export', 'Export Audit Logs', 'Export audit trail data', 'audit', 'export', TRUE),

-- Activity Logs
('activity:read', 'View Activity Logs', 'View user activity logs', 'activity', 'read', TRUE),
('activity:export', 'Export Activity Logs', 'Export activity log data', 'activity', 'export', TRUE),

-- API Access
('api:access', 'API Access', 'Access REST API endpoints', 'api', 'access', TRUE),
('api:create_keys', 'Create API Keys', 'Generate API access keys', 'api', 'create_keys', TRUE),
('api:manage_keys', 'Manage API Keys', 'View and revoke API keys', 'api', 'manage_keys', TRUE),

-- Webhooks
('webhooks:create', 'Create Webhooks', 'Set up webhook endpoints', 'webhooks', 'create', TRUE),
('webhooks:read', 'View Webhooks', 'View webhook configurations', 'webhooks', 'read', TRUE),
('webhooks:update', 'Update Webhooks', 'Edit webhook settings', 'webhooks', 'update', TRUE),
('webhooks:delete', 'Delete Webhooks', 'Remove webhook endpoints', 'webhooks', 'delete', TRUE),

-- Tags & Labels
('tags:create', 'Create Tags', 'Create custom tags and labels', 'tags', 'create', TRUE),
('tags:read', 'View Tags', 'View available tags', 'tags', 'read', TRUE),
('tags:update', 'Update Tags', 'Edit existing tags', 'tags', 'update', TRUE),
('tags:delete', 'Delete Tags', 'Remove tags from system', 'tags', 'delete', TRUE),

-- Comments & Notes
('comments:create', 'Add Comments', 'Add comments to records', 'comments', 'create', TRUE),
('comments:read', 'View Comments', 'View comments on records', 'comments', 'read', TRUE),
('comments:update', 'Edit Comments', 'Edit own comments', 'comments', 'update', TRUE),
('comments:delete', 'Delete Comments', 'Remove comments', 'comments', 'delete', TRUE),

-- Import/Export
('import:bulk_data', 'Bulk Import Data', 'Import data from external sources', 'import', 'bulk_data', TRUE),
('export:bulk_data', 'Bulk Export Data', 'Export system data in bulk', 'export', 'bulk_data', TRUE),

-- Scoring (Frontend-expected codes)
('scoring:read', 'View Scoring Results', 'View resume scoring results', 'scoring', 'read', TRUE),
('scoring:score', 'Score Resumes', 'Run resume scoring operations', 'scoring', 'score', TRUE),
('scoring:export', 'Export Scoring Data', 'Export scoring results', 'scoring', 'export', TRUE),
('scoring:download', 'Download Scoring Results', 'Download scoring reports', 'scoring', 'download', TRUE),
('scoring:delete', 'Delete Scoring Results', 'Delete scoring data', 'scoring', 'delete', TRUE),

-- AI Match (Frontend-expected codes)
('ai_match:read', 'View AI Match Results', 'View AI talent matching results', 'ai_match', 'read', TRUE),
('ai_match:run', 'Run AI Match', 'Execute AI talent matching', 'ai_match', 'run', TRUE),
('ai_match:apply', 'Apply AI Match', 'Apply AI matching to candidates', 'ai_match', 'apply', TRUE),
('ai_match:delete', 'Delete AI Match Results', 'Delete AI matching data', 'ai_match', 'delete', TRUE),
('ai_match:export', 'Export AI Match Results', 'Export AI matching data', 'ai_match', 'export', TRUE),

-- My Resumes Upload (Frontend-expected code)
('my_resumes:upload', 'Upload My Resumes', 'Upload resumes to personal database', 'my_resumes', 'upload', TRUE),

-- Internal Database Upload (Frontend-expected code)
('internal_db:upload', 'Upload to Internal DB', 'Upload candidates to internal database', 'internal_db', 'upload', TRUE),

-- Current Plan (Frontend-expected codes)
('current_plan:read', 'View Current Plan', 'View current subscription plan details', 'current_plan', 'read', TRUE),
('current_plan:upgrade', 'Upgrade Plan', 'Upgrade subscription plan', 'current_plan', 'upgrade', TRUE),

-- Billing/Refund/Dispute History with 'view' action (Frontend-expected codes)
('billing_history:view', 'View Billing History', 'View billing transaction history', 'billing_history', 'view', TRUE),
('refund_history:view', 'View Refund History', 'View refund transaction history', 'refund_history', 'view', TRUE),
('dispute_history:view', 'View Dispute History', 'View payment dispute history', 'dispute_history', 'view', TRUE),

-- General Settings (Frontend-expected codes)
('general_settings:read', 'View General Settings', 'View general application settings', 'general_settings', 'read', TRUE),
('general_settings:update', 'Update General Settings', 'Modify general application settings', 'general_settings', 'update', TRUE),

-- Permissions & Roles (Frontend-expected codes)
('permissions_roles:read', 'View Permissions & Roles', 'View permissions and roles configuration', 'permissions_roles', 'read', TRUE),
('permissions_roles:update', 'Update Permissions & Roles', 'Modify permissions and roles', 'permissions_roles', 'update', TRUE),

-- API Management (Frontend-expected codes)
('api_management:read', 'View API Settings', 'View API management settings', 'api_management', 'read', TRUE),
('api_management:update', 'Update API Settings', 'Modify API management configuration', 'api_management', 'update', TRUE),

-- Branding (Frontend-expected codes)
('branding:read', 'View Branding', 'View branding and customization settings', 'branding', 'read', TRUE),
('branding:update', 'Update Branding', 'Modify branding and customization', 'branding', 'update', TRUE),

-- Support (Frontend-expected code)
('support:read', 'Access Support', 'Access support and help resources', 'support', 'read', TRUE),

-- Security Settings (Frontend-expected codes)
('security_settings:read', 'View Security Settings', 'View security configuration settings', 'security_settings', 'read', TRUE),
('security_settings:update', 'Update Security Settings', 'Modify security configuration', 'security_settings', 'update', TRUE),

-- Teams (CRUD)
('teams:view', 'View Teams', 'View teams the user is a member of', 'teams', 'view', TRUE),
('teams:create', 'Create Teams', 'Create new teams', 'teams', 'create', TRUE),
('teams:read', 'Read Teams', 'List and view all teams', 'teams', 'read', TRUE),
('teams:update', 'Update Teams', 'Edit team details and member assignments', 'teams', 'update', TRUE),
('teams:delete', 'Delete Teams', 'Delete teams', 'teams', 'delete', TRUE),
('teams:view_reports', 'View Team Reports', 'View usage and performance reports for teams', 'teams', 'view_reports', TRUE),
('teams:export', 'Export Teams', 'Export team data', 'teams', 'export', TRUE),

-- Team Usage
('team_usage:read', 'View Team Usage', 'View team usage statistics and reports', 'team_usage', 'read', TRUE)

ON CONFLICT (code) DO NOTHING
"""

RBAC_SEED_ROLES = [
    # Viewer role first (lowest priority, no parent) - NOT system, can be edited
    """INSERT INTO roles (code, name, description, is_system, is_default, priority)
       VALUES ('viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10)
       ON CONFLICT (code) DO NOTHING""",
    # Recruiter role (medium priority, inherits from Viewer) - NOT system, can be edited
    """INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
       SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', FALSE, TRUE, 50, id
       FROM roles WHERE code = 'viewer'
       ON CONFLICT (code) DO NOTHING""",
    # RBAC03: Billing Manager role (no parent, specialized role) - IS system, cannot be edited
    """INSERT INTO roles (code, name, description, is_system, is_default, priority)
       VALUES ('billing_manager', 'Billing Manager', 'Read-only access to billing, invoices, and usage. Cannot access operational features unless explicitly granted.', TRUE, FALSE, 40)
       ON CONFLICT (code) DO NOTHING""",
    # Admin role (highest priority, inherits from Recruiter) - IS system, cannot be edited
    """INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
       SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, id
       FROM roles WHERE code = 'recruiter'
       ON CONFLICT (code) DO NOTHING""",
]

# Update existing databases to make recruiter and viewer editable
RBAC_FIX_SYSTEM_ROLES = """
UPDATE roles SET is_system = FALSE WHERE code IN ('recruiter', 'viewer');
"""

RBAC_SEED_ROLE_PERMISSIONS = [
    # Admin gets all permissions
    """INSERT INTO role_permissions (role_id, permission_id)
       SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
       ON CONFLICT (role_id, permission_id) DO NOTHING""",
    # Recruiter gets JD, Resumes, Assessments, Analytics, Internal DB, Scoring, AI Match, My Resumes, HR Question Bank, AI Interview permissions
    """INSERT INTO role_permissions (role_id, permission_id)
       SELECT r.id, p.id FROM roles r, permissions p
       WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db', 'scoring', 'ai_match', 'my_resumes', 'resume_scoring', 'ai_talent_match', 'hr_question_bank', 'ai_interview')
       ON CONFLICT (role_id, permission_id) DO NOTHING""",
    # Recruiter gets users:read so they can view the user list (e.g. for assignment/team visibility)
    """INSERT INTO role_permissions (role_id, permission_id)
       SELECT r.id, p.id FROM roles r, permissions p
       WHERE r.code = 'recruiter' AND p.module = 'users' AND p.action = 'read'
       ON CONFLICT (role_id, permission_id) DO NOTHING""",
    # Recruiter gets teams create/read/update (not delete, not team_usage)
    """INSERT INTO role_permissions (role_id, permission_id)
       SELECT r.id, p.id FROM roles r, permissions p
       WHERE r.code = 'recruiter' AND p.module = 'teams' AND p.action IN ('create', 'read', 'update', 'view')
       ON CONFLICT (role_id, permission_id) DO NOTHING""",
    # RBAC03: Billing Manager gets billing, invoices, usage, billing_history, refund_history, dispute_history, current_plan read permissions
    """INSERT INTO role_permissions (role_id, permission_id)
       SELECT r.id, p.id FROM roles r, permissions p
       WHERE r.code = 'billing_manager' AND p.action IN ('read', 'view') AND p.module IN ('billing', 'invoices', 'usage', 'billing_history', 'refund_history', 'dispute_history', 'current_plan')
       ON CONFLICT (role_id, permission_id) DO NOTHING""",
    # Viewer gets read-only permissions for JD, Resumes, Analytics, Scoring, AI Match,
    # Assessments, HR Question Bank, and AI Interview
    """INSERT INTO role_permissions (role_id, permission_id)
       SELECT r.id, p.id FROM roles r, permissions p
       WHERE r.code = 'viewer' AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics', 'scoring', 'ai_match', 'resume_scoring', 'ai_talent_match', 'assessments', 'hr_question_bank', 'ai_interview')
       ON CONFLICT (role_id, permission_id) DO NOTHING""",
]


# Master Data Seed
MASTER_EXPERIENCE_LEVELS_SEED = """
INSERT INTO master_experience_levels (code, label, min_years, max_years, sort_order, is_active) VALUES
('entry', 'Entry Level (0-2 Years)', 0, 2, 1, true),
('junior', 'Junior Level (2-4 Years)', 2, 4, 2, true),
('mid', 'Mid Level (5-7 Years)', 5, 7, 3, true),
('senior', 'Senior Level (7-10 Years)', 7, 10, 4, true),
('architect', 'Architect Level (10+ Years, System Architecture-focused)', 10, NULL, 5, true),
('management', 'Management Level (10+ Years, Leadership & Strategic Planning-focused)', 10, NULL, 6, true)
ON CONFLICT (code) DO UPDATE SET
  label = EXCLUDED.label,
  min_years = EXCLUDED.min_years,
  max_years = EXCLUDED.max_years,
  sort_order = EXCLUDED.sort_order,
  is_active = true
"""

MASTER_EDUCATION_LEVELS_SEED = """
INSERT INTO master_education_levels (code, label, level, sort_order) VALUES
('diploma', 'Diploma', 1, 1),
('associate', 'Associate Degree', 2, 2),
('bachelors', 'Bachelor''s Degree', 3, 3),
('masters', 'Master''s Degree', 4, 4),
('doctorate', 'Doctorate', 5, 5),
('none', 'No Formal Education', 0, 6),
('others', 'Others', 0, 7)
ON CONFLICT (code) DO UPDATE SET
  label = EXCLUDED.label,
  level = EXCLUDED.level,
  sort_order = EXCLUDED.sort_order
"""

MASTER_INDUSTRY_TYPES_SEED = """
INSERT INTO master_industry_types (code, label, sort_order, is_active) VALUES
('agriculture', 'Agriculture', 1, true),
('forestry', 'Forestry', 2, true),
('fishing', 'Fishing', 3, true),
('mining', 'Mining', 4, true),
('oil_gas', 'Oil and Gas Extraction', 5, true),
('manufacturing', 'Manufacturing', 6, true),
('construction', 'Construction', 7, true),
('textiles', 'Textiles and Apparel', 8, true),
('food_processing', 'Food and Beverage Processing', 9, true),
('chemical', 'Chemical Production', 10, true),
('steel', 'Steel and Metalworking', 11, true),
('energy', 'Energy Production', 12, true),
('retail_wholesale', 'Retail and Wholesale Trade', 13, true),
('transportation', 'Transportation and Logistics', 14, true),
('tourism_and_hospitality', 'Tourism and Hospitality', 15, true),
('healthcare_and_medical', 'Healthcare and Medical Services', 16, true),
('financial', 'Financial Services', 17, true),
('education', 'Education and Training', 18, true),
('media', 'Entertainment and Media', 19, true),
('real_estate_and_property_manage', 'Real Estate and Property Management', 20, true),
('legal', 'Legal Services', 21, true),
('telecom', 'Telecommunications', 22, true),
('consulting', 'Professional Services', 23, true),
('information_technology', 'Information Technology', 24, true),
('research', 'Research and Development', 25, true),
('biotech', 'Biotechnology', 26, true),
('environment', 'Environmental Services', 27, true),
('aerospace_and_defense', 'Aerospace and Defense', 28, true),
('defense', 'Defense', 29, true),
('ecommerce', 'E-commerce', 30, true),
('government_and_public_administrator', 'Government and Public Administration', 31, true),
('nonprofit_charitable_organization', 'Non-Profit and Charitable Organizations', 32, true),
('artificial_inteligence', 'Artificial Intelligence', 33, true),
('blockchain_and_cryptocurrency', 'Blockchain and Cryptocurrency', 34, true),
('electric_vehicles', 'Electric Vehicles', 35, true),
('space', 'Space Exploration', 36, true),
('cybersecurity', 'Cybersecurity', 37, true),
('green_technology', 'Green Technology and Sustainability', 38, true),
('others', 'Others', 99, true)
ON CONFLICT (code) DO NOTHING
"""


# ============================================================
# HELPER FUNCTIONS
# ============================================================

# Minimum required tables to consider migration complete
REQUIRED_TABLES = {
    "users", "job_descriptions", "resumes", "assessments", "folders",
    "resume_scores", "company_settings",
    # Assessment tables
    "assessment_invitations", "assessment_attempts", "assessment_quiz_ans", "assessment_results"
}


async def check_migration_complete(database_name: str, schema_name: Optional[str] = None) -> bool:
    """
    Quick check if migration is already complete.
    Returns True if all required tables exist.
    """
    target_schema = schema_name or 'public'

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.connect() as conn:
            result = await conn.execute(
                text("""
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = :schema
                    AND table_type = 'BASE TABLE'
                """),
                {"schema": target_schema}
            )
            existing_tables = {row[0] for row in result.fetchall()}

        await engine.dispose()

        # Check if all required tables exist
        missing = REQUIRED_TABLES - existing_tables
        if not missing:
            print(f"[MIGRATION] Database {database_name}.{target_schema} already migrated ({len(existing_tables)} tables)")
            return True
        else:
            print(f"[MIGRATION] Missing tables in {database_name}.{target_schema}: {missing}")
            return False

    except Exception as e:
        print(f"[MIGRATION] Error checking migration status: {e}")
        return False  # Assume not migrated if we can't check


async def get_tenant_database_name(
    db: AsyncSession,
    tenant_id: Optional[str] = None,
    subdomain: Optional[str] = None,
) -> Optional[str]:
    """Get database name from tenant_id or subdomain"""
    if tenant_id:
        result = await db.execute(
            text("SELECT database_name FROM tenants WHERE id = :id"),
            {"id": UUID(tenant_id)}
        )
    elif subdomain:
        result = await db.execute(
            text("SELECT database_name FROM tenants WHERE subdomain = :subdomain"),
            {"subdomain": subdomain.lower()}
        )
    else:
        return None

    row = result.fetchone()
    return row[0] if row else None


async def create_database_if_not_exists(database_name: str) -> bool:
    """Create PostgreSQL database if it doesn't exist"""
    try:
        admin_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/postgres"
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")

        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                {"db_name": database_name}
            )
            if not result.fetchone():
                await conn.execute(text(f'CREATE DATABASE "{database_name}"'))
                print(f"[MIGRATION] Created database: {database_name}")

        await engine.dispose()

        # Create extensions in the new database for gen_random_uuid() support
        try:
            db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            db_engine = create_async_engine(db_url, isolation_level="AUTOCOMMIT")
            async with db_engine.connect() as conn:
                await conn.execute(text('CREATE EXTENSION IF NOT EXISTS pgcrypto'))
                await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))
                print(f"[MIGRATION] Created PostgreSQL extensions in {database_name}")
            await db_engine.dispose()
        except Exception as ext_err:
            print(f"[MIGRATION] Extension creation warning: {ext_err}")
        return True
    except Exception as e:
        print(f"[MIGRATION] Error creating database: {e}")
        return False


# Indexes grouped by table — created immediately after each table in one pass
TABLE_INDEXES: dict = {
    "users": [
        "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
        "CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)",
        "CREATE INDEX IF NOT EXISTS ix_users_tenant_id ON users(tenant_id)",
    ],
    "candidates": [
        "CREATE INDEX IF NOT EXISTS ix_candidates_tenant_id ON candidates(tenant_id)",
        "CREATE INDEX IF NOT EXISTS ix_candidates_tenant_cid ON candidates(tenant_id, cid)",
    ],
    "resumes": [
        "CREATE INDEX IF NOT EXISTS idx_resumes_candidate_email ON resumes(candidate_email)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_status ON resumes(status)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_folder_id ON resumes(folder_id)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_id ON resumes(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_active ON resumes(tenant_id, is_active)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_uploaded_by ON resumes(uploaded_by)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_experience_years ON resumes(experience_years)",
        "CREATE INDEX IF NOT EXISTS idx_resumes_file_hash ON resumes(file_hash)",
    ],
    "job_descriptions": [
        "CREATE INDEX IF NOT EXISTS idx_job_descriptions_status ON job_descriptions(status)",
        "CREATE INDEX IF NOT EXISTS idx_job_descriptions_created_by ON job_descriptions(created_by)",
        "CREATE INDEX IF NOT EXISTS idx_job_descriptions_job_id ON job_descriptions(job_id)",
    ],
    "jd_locations": [
        "CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON jd_locations(jd_id)",
    ],
    "jd_versions": [
        "CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON jd_versions(jd_id)",
        "CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant ON jd_versions(tenant_id)",
    ],
    "folders": [],
    "assessments": [
        "CREATE INDEX IF NOT EXISTS idx_assessments_job_description_id ON assessments(job_description_id)",
    ],
    "assessment_version_history": [
        "CREATE INDEX IF NOT EXISTS idx_assessment_version_history_assessment ON assessment_version_history(assessment_id)",
        "CREATE INDEX IF NOT EXISTS idx_assessment_version_history_version ON assessment_version_history(assessment_id, version)",
    ],
    "assessment_submissions": [
        "CREATE INDEX IF NOT EXISTS idx_assessment_submissions_assessment_id ON assessment_submissions(assessment_id)",
    ],
    "assessment_invitations": [
        "CREATE INDEX IF NOT EXISTS idx_invitations_assessment_id ON assessment_invitations(assessment_id)",
        "CREATE INDEX IF NOT EXISTS idx_invitations_tenant_id ON assessment_invitations(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_invitations_token ON assessment_invitations(invitation_token)",
        "CREATE INDEX IF NOT EXISTS idx_invitations_email ON assessment_invitations(candidate_email)",
        "CREATE INDEX IF NOT EXISTS idx_invitations_status ON assessment_invitations(status)",
    ],
    "assessment_attempts": [
        "CREATE INDEX IF NOT EXISTS idx_attempts_invitation_id ON assessment_attempts(invitation_id)",
        "CREATE INDEX IF NOT EXISTS idx_attempts_assessment_id ON assessment_attempts(assessment_id)",
        "CREATE INDEX IF NOT EXISTS idx_attempts_status ON assessment_attempts(status)",
    ],
    "assessment_quiz_ans": [
        "CREATE INDEX IF NOT EXISTS idx_quiz_ans_attempt_id ON assessment_quiz_ans(attempt_id)",
        "CREATE INDEX IF NOT EXISTS idx_quiz_ans_assessment_id ON assessment_quiz_ans(assessment_id)",
        "CREATE INDEX IF NOT EXISTS idx_quiz_ans_round_order ON assessment_quiz_ans(attempt_id, round_order, question_order)",
        "CREATE INDEX IF NOT EXISTS idx_quiz_ans_status ON assessment_quiz_ans(attempt_id, status)",
    ],
    "assessment_results": [
        "CREATE INDEX IF NOT EXISTS idx_results_attempt_id ON assessment_results(attempt_id)",
    ],
    "proctoring_settings": [
        "CREATE INDEX IF NOT EXISTS idx_proctoring_settings_tenant ON proctoring_settings(tenant_id)",
    ],
    "proctoring_events": [],
    "resume_scores": [
        "CREATE INDEX IF NOT EXISTS idx_resume_scores_resume_id ON resume_scores(resume_id)",
        "CREATE INDEX IF NOT EXISTS idx_resume_scores_job_description_id ON resume_scores(job_description_id)",
    ],
    "resume_score_details": [
        "CREATE INDEX IF NOT EXISTS idx_resume_score_details_score_id ON resume_score_details(resume_score_id)",
        "CREATE INDEX IF NOT EXISTS idx_resume_score_details_criterion_type ON resume_score_details(criterion_type)",
    ],
    "ai_matches": [
        "CREATE INDEX IF NOT EXISTS idx_ai_matches_job_description_id ON ai_matches(job_description_id)",
        "CREATE INDEX IF NOT EXISTS idx_ai_matches_resume_id ON ai_matches(resume_id)",
    ],
    "interviews": [],
    "activity_logs": [
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_user_id ON activity_logs(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_entity_type ON activity_logs(entity_type)",
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON activity_logs(created_at)",
    ],
    "audit_logs": [
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_entity ON audit_logs(entity_type, entity_id)",
    ],
    "settings": [],
    "email_templates": [],
    "permissions": [
        "CREATE INDEX IF NOT EXISTS idx_permissions_module ON permissions(module)",
        "CREATE INDEX IF NOT EXISTS idx_permissions_code ON permissions(code)",
    ],
    "roles": [
        "CREATE INDEX IF NOT EXISTS idx_roles_code ON roles(code)",
        "CREATE INDEX IF NOT EXISTS idx_roles_parent ON roles(parent_role_id)",
    ],
    "role_permissions": [
        "CREATE INDEX IF NOT EXISTS idx_role_permissions_role ON role_permissions(role_id)",
        "CREATE INDEX IF NOT EXISTS idx_role_permissions_permission ON role_permissions(permission_id)",
    ],
    "user_roles": [
        "CREATE INDEX IF NOT EXISTS idx_user_roles_user ON user_roles(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_user_roles_role ON user_roles(role_id)",
        "CREATE INDEX IF NOT EXISTS idx_user_roles_active ON user_roles(user_id, is_active)",
    ],
    "user_permissions": [
        "CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id ON user_permissions(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id ON user_permissions(permission_id)",
    ],
    "rbac_audit_log": [
        "CREATE INDEX IF NOT EXISTS idx_rbac_audit_entity ON rbac_audit_log(entity_type, entity_id)",
        "CREATE INDEX IF NOT EXISTS idx_rbac_audit_user ON rbac_audit_log(performed_by)",
        "CREATE INDEX IF NOT EXISTS idx_rbac_audit_date ON rbac_audit_log(performed_at)",
    ],
    "company_settings": [
        "CREATE INDEX IF NOT EXISTS idx_company_settings_tenant ON company_settings(tenant_id)",
    ],
    "master_experience_levels": [
        "CREATE INDEX IF NOT EXISTS idx_master_experience_active ON master_experience_levels(is_active)",
    ],
    "master_education_levels": [
        "CREATE INDEX IF NOT EXISTS idx_master_education_active ON master_education_levels(is_active)",
    ],
    "master_industry_types": [
        "CREATE INDEX IF NOT EXISTS idx_master_industry_active ON master_industry_types(is_active)",
    ],
    "usage_records": [
        "CREATE INDEX IF NOT EXISTS idx_usage_records_tenant ON usage_records(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_usage_records_quota_type ON usage_records(quota_type)",
        "CREATE INDEX IF NOT EXISTS idx_usage_records_created_at ON usage_records(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_usage_records_tenant_quota ON usage_records(tenant_id, quota_type)",
    ],
    "billing_transactions": [
        "CREATE INDEX IF NOT EXISTS idx_billing_transactions_tenant_id ON billing_transactions(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_billing_transactions_invoice ON billing_transactions(invoice_number)",
        "CREATE INDEX IF NOT EXISTS idx_billing_transactions_date ON billing_transactions(transaction_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_billing_transactions_type ON billing_transactions(transaction_type)",
    ],
    "queued_plan_upgrades": [],
    "resume_upload_batches": [
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_batches_tenant ON resume_upload_batches(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_batches_status ON resume_upload_batches(status)",
    ],
    "resume_upload_items": [
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_items_batch ON resume_upload_items(batch_id)",
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_items_status ON resume_upload_items(status)",
    ],
    "email_verifications": [
        "CREATE INDEX IF NOT EXISTS idx_email_verifications_email ON email_verifications(email)",
        "CREATE INDEX IF NOT EXISTS idx_email_verifications_type ON email_verifications(verification_type)",
        "CREATE INDEX IF NOT EXISTS idx_email_verifications_created ON email_verifications(created_at)",
    ],
    "password_reset_rate_limits": [
        "CREATE INDEX IF NOT EXISTS idx_password_reset_rate_limits_email ON password_reset_rate_limits(email)",
        "CREATE INDEX IF NOT EXISTS idx_password_reset_rate_limits_created ON password_reset_rate_limits(created_at)",
    ],
    "scoring_batches": [
        "CREATE INDEX IF NOT EXISTS idx_scoring_batches_tenant ON scoring_batches(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_scoring_batches_jd ON scoring_batches(jd_id)",
        "CREATE INDEX IF NOT EXISTS idx_scoring_batches_status ON scoring_batches(status)",
        "CREATE INDEX IF NOT EXISTS idx_scoring_batches_created_at ON scoring_batches(created_at)",
    ],
    "scoring_batch_items": [
        "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_batch ON scoring_batch_items(batch_id)",
        "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_resume ON scoring_batch_items(resume_id)",
        "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_status ON scoring_batch_items(status)",
    ],
    "audit_modification_attempts": [
        "CREATE INDEX IF NOT EXISTS idx_audit_mod_attempts_table ON audit_modification_attempts(table_name, attempted_at)",
        "CREATE INDEX IF NOT EXISTS idx_audit_mod_attempts_date ON audit_modification_attempts(attempted_at)",
    ],
    "audit_corrections": [
        "CREATE INDEX IF NOT EXISTS idx_audit_corrections_original ON audit_corrections(original_table, original_record_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_corrections_date ON audit_corrections(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_audit_corrections_type ON audit_corrections(correction_type, created_at)",
    ],
    "compliance_metadata": [
        "CREATE INDEX IF NOT EXISTS idx_compliance_meta_record ON compliance_metadata(record_table, record_id)",
        "CREATE INDEX IF NOT EXISTS idx_compliance_meta_subject ON compliance_metadata(data_subject_email)",
    ],
    "candidate_consent_logs": [
        "CREATE INDEX IF NOT EXISTS idx_consent_logs_tenant ON candidate_consent_logs(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_consent_logs_email ON candidate_consent_logs(candidate_email)",
        "CREATE INDEX IF NOT EXISTS idx_consent_logs_feature ON candidate_consent_logs(feature_name)",
        "CREATE INDEX IF NOT EXISTS idx_consent_logs_date ON candidate_consent_logs(created_at)",
    ],
    "consent_audit_logs": [
        "CREATE INDEX IF NOT EXISTS idx_consent_audit_tenant ON consent_audit_logs(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_consent_audit_date ON consent_audit_logs(created_at)",
    ],
    "hr_question_bank": [
        "CREATE INDEX IF NOT EXISTS idx_hr_qb_tenant_id ON hr_question_bank(tenant_id)",
    ],
    "teams": [
        "CREATE INDEX IF NOT EXISTS idx_teams_tenant ON teams(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_teams_active ON teams(is_active)",
    ],
    "team_members": [
        "CREATE INDEX IF NOT EXISTS idx_team_members_team ON team_members(team_id)",
        "CREATE INDEX IF NOT EXISTS idx_team_members_user ON team_members(user_id)",
    ],
    "team_membership_history": [
        "CREATE INDEX IF NOT EXISTS idx_team_membership_history_tenant ON team_membership_history(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_team_membership_history_team ON team_membership_history(team_id)",
        "CREATE INDEX IF NOT EXISTS idx_team_membership_history_user ON team_membership_history(user_id)",
    ],
    "chat_channels": [
        "CREATE INDEX IF NOT EXISTS idx_chat_channels_tenant ON chat_channels(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_chat_channels_type ON chat_channels(type)",
        "CREATE INDEX IF NOT EXISTS idx_chat_channels_created_by ON chat_channels(created_by)",
        "CREATE INDEX IF NOT EXISTS idx_chat_channels_active ON chat_channels(is_active)",
    ],
    "chat_channel_members": [
        "CREATE INDEX IF NOT EXISTS idx_chat_channel_members_channel ON chat_channel_members(channel_id)",
        "CREATE INDEX IF NOT EXISTS idx_chat_channel_members_user ON chat_channel_members(user_id)",
    ],
    "chat_messages": [
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_channel ON chat_messages(channel_id)",
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_user ON chat_messages(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_created ON chat_messages(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_channel_created ON chat_messages(channel_id, created_at)",
    ],
    "chat_message_reactions": [
        "CREATE INDEX IF NOT EXISTS idx_chat_reactions_message ON chat_message_reactions(message_id)",
    ],
    "notifications": [
        "CREATE INDEX IF NOT EXISTS idx_notifications_tenant ON notifications(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications(user_id, is_read)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_user_created ON notifications(user_id, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_tenant_user ON notifications(tenant_id, user_id)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at)",
    ],
    "proctoring_settings": [
        "CREATE INDEX IF NOT EXISTS idx_proctoring_settings_tenant ON proctoring_settings(tenant_id)",
    ],
    "resume_upload_attempts": [
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_tenant ON resume_upload_attempts(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_user ON resume_upload_attempts(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_resume_upload_attempts_created ON resume_upload_attempts(created_at)",
    ],
    "user_sessions": [],
    "user_column_preferences": [],
    "tenant_unit_pools": [
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_tenant_unit_pools_tenant_type ON tenant_unit_pools(tenant_id, unit_type)",
    ],
    "unit_consumption_logs": [
        "CREATE INDEX IF NOT EXISTS ix_consumption_tenant_date ON unit_consumption_logs(tenant_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_consumption_user_date ON unit_consumption_logs(user_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_consumption_type_status ON unit_consumption_logs(unit_type, status)",
        "CREATE INDEX IF NOT EXISTS ix_consumption_team_date ON unit_consumption_logs(team_id, created_at)",
    ],
    "unit_adjustment_logs": [
        "CREATE INDEX IF NOT EXISTS ix_adjustment_tenant_date ON unit_adjustment_logs(tenant_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_adjustment_actor ON unit_adjustment_logs(actor_id, created_at)",
    ],
    "unit_pool_summaries": [
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_summary_tenant_date ON unit_pool_summaries(tenant_id, summary_date)",
        "CREATE INDEX IF NOT EXISTS ix_summary_type_date ON unit_pool_summaries(unit_type, summary_date)",
    ],
    "unit_addons": [
        "CREATE INDEX IF NOT EXISTS ix_addons_tenant_status ON unit_addons(tenant_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_addons_status_created ON unit_addons(status, created_at)",
    ],
    "manual_refund_logs": [
        "CREATE INDEX IF NOT EXISTS ix_manual_refund_tenant_date ON manual_refund_logs(tenant_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_manual_refund_bi_staff ON manual_refund_logs(bi_staff_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_manual_refund_status ON manual_refund_logs(acknowledgement_status, created_at)",
    ],
    "support_tickets": [
        "CREATE INDEX IF NOT EXISTS idx_support_tickets_tenant ON support_tickets(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status)",
    ],
    "ticket_responses": [
        "CREATE INDEX IF NOT EXISTS idx_ticket_responses_ticket ON ticket_responses(ticket_id)",
    ],
    "ticket_attachments": [
        "CREATE INDEX IF NOT EXISTS idx_ticket_attachments_ticket ON ticket_attachments(ticket_id)",
    ],
    "tenant_agreement_logs": [
        "CREATE INDEX IF NOT EXISTS ix_agreement_tenant_type ON tenant_agreement_logs(tenant_id, agreement_type)",
        "CREATE INDEX IF NOT EXISTS ix_agreement_tenant_date ON tenant_agreement_logs(tenant_id, created_at)",
    ],
    "agreement_audit_logs": [
        "CREATE INDEX IF NOT EXISTS ix_agreement_audit_tenant_date ON agreement_audit_logs(tenant_id, created_at)",
    ],
    "agreement_versions": [
        "CREATE INDEX IF NOT EXISTS ix_agreement_version_type_active ON agreement_versions(agreement_type, is_active)",
    ],
    "api_keys": [
        "CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id)",
    ],
    "integrations": [
        "CREATE INDEX IF NOT EXISTS idx_integrations_tenant ON integrations(tenant_id)",
    ],
    "internal_support_tickets": [
        "CREATE INDEX IF NOT EXISTS idx_internal_tickets_tenant ON internal_support_tickets(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_internal_tickets_status ON internal_support_tickets(status)",
    ],
    "internal_ticket_responses": [
        "CREATE INDEX IF NOT EXISTS idx_internal_ticket_responses_ticket ON internal_ticket_responses(ticket_id)",
    ],
    "bulk_scoring_jobs": [
        "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_jobs_tenant ON bulk_scoring_jobs(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_jobs_status ON bulk_scoring_jobs(status)",
    ],
    "bulk_scoring_items": [
        "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_items_job ON bulk_scoring_items(job_id)",
        "CREATE INDEX IF NOT EXISTS idx_bulk_scoring_items_status ON bulk_scoring_items(status)",
    ],
    "user_settings": [
        "CREATE INDEX IF NOT EXISTS idx_user_settings_user ON user_settings(user_id)",
    ],
    "ai_interview_sessions": [
        "CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_tenant ON ai_interview_sessions(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_display_id ON ai_interview_sessions(display_id)",
    ],
    "ai_interview_invitations": [
        "CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_session ON ai_interview_invitations(session_id)",
        "CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_tenant ON ai_interview_invitations(tenant_id)",
    ],
    "ai_interview_settings": [
        "CREATE INDEX IF NOT EXISTS idx_ai_interview_settings_tenant ON ai_interview_settings(tenant_id)",
    ],
    "ai_interview_version_history": [],
    "disputes": [],
    "ai_talent_match_sessions": [
        "CREATE INDEX IF NOT EXISTS idx_match_sessions_tenant ON ai_talent_match_sessions(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_match_sessions_jd ON ai_talent_match_sessions(jd_id)",
        "CREATE INDEX IF NOT EXISTS idx_match_sessions_status ON ai_talent_match_sessions(status)",
    ],
    "ai_talent_match_results": [
        "CREATE INDEX IF NOT EXISTS idx_match_results_session ON ai_talent_match_results(session_id)",
        "CREATE INDEX IF NOT EXISTS idx_match_results_resume ON ai_talent_match_results(resume_id)",
        "CREATE INDEX IF NOT EXISTS idx_match_results_status ON ai_talent_match_results(status)",
    ],
}


async def run_migrations(database_name: str, schema_name: Optional[str] = None) -> List[TableInfo]:
    """Run all migrations on a database - AUTO-GENERATES ALL TABLES FROM MODELS.
    Uses SQLAlchemy Base.metadata.create_all() to automatically include all tables.
    If schema_name is provided, tables are created in that schema.
    """
    import asyncio
    import time
    from app.database import Base
    from sqlalchemy import inspect

    start_time = time.time()
    results = []

    # Define table creation order (respecting foreign key dependencies)
    # Wave 1: No dependencies
    WAVE_1_TABLES = ["users", "permissions", "roles", "folders", "settings", "email_templates",
                     "master_experience_levels", "master_education_levels", "master_industry_types", "company_settings",
                     "audit_logs"]
    # Wave 2: Depends on wave 1
    WAVE_2_TABLES = ["job_descriptions", "role_permissions", "user_roles", "rbac_audit_log"]
    # Wave 3: Depends on wave 2
    WAVE_3_TABLES = ["jd_locations", "resumes", "assessments", "ai_talent_match_sessions", "interviews", "activity_logs"]
    # Wave 4: Depends on wave 3
    WAVE_4_TABLES = ["resume_scores", "ai_matches", "assessment_submissions", "ai_talent_match_results",
                     "assessment_invitations", "assessment_attempts", "assessment_quiz_ans", "assessment_results",
                     "proctoring_events"]
    # Wave 5: Audit enforcement tables (no dependencies)
    WAVE_5_TABLES = ["audit_modification_attempts", "audit_corrections", "compliance_metadata",
                     "candidate_consent_logs", "consent_audit_logs", "hr_question_bank"]
    # Wave 6: AI Interview tables (no dependencies on other waves)
    WAVE_6_TABLES = ["ai_interview_sessions", "ai_interview_invitations", "ai_interview_settings"]

    ALL_WAVES = [WAVE_1_TABLES, WAVE_2_TABLES, WAVE_3_TABLES, WAVE_4_TABLES, WAVE_5_TABLES, WAVE_6_TABLES]

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=5, max_overflow=5, pool_pre_ping=True)

        # Create schema if specified - single transaction
        if schema_name:
            try:
                async with engine.begin() as conn:
                    await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
                results.append(TableInfo(
                    name=f"schema_{schema_name}",
                    status="created",
                    message=f"Schema '{schema_name}' created or already exists"
                ))
                print(f"[MIGRATION] Created schema: {schema_name}")
            except Exception as e:
                results.append(TableInfo(
                    name=f"schema_{schema_name}",
                    status="error",
                    message=str(e)
                ))
                print(f"[MIGRATION] Error creating schema: {e}")

        # Ensure database prerequisites: public schema + pgcrypto + verify gen_random_uuid()
        # This MUST succeed before table creation — all tables use DEFAULT gen_random_uuid().
        # Fails hard if UUID generation is broken so the caller gets a clear error.
        try:
            async with engine.begin() as conn:
                # Ensure public schema exists (required for extensions on shared databases)
                await conn.execute(text('CREATE SCHEMA IF NOT EXISTS public'))
                # Install pgcrypto into public (needed for gen_random_uuid() on PostgreSQL < 13)
                await conn.execute(text('SET search_path TO public'))
                await conn.execute(text('CREATE EXTENSION IF NOT EXISTS pgcrypto SCHEMA public'))
                await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp" SCHEMA public'))

            # Verify gen_random_uuid() is actually callable — fail hard if not
            async with engine.connect() as conn:
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                await conn.execute(text('SELECT gen_random_uuid()'))

            results.append(TableInfo(
                name="extensions",
                status="created",
                message="PostgreSQL extensions (pgcrypto, uuid-ossp) created and gen_random_uuid() verified"
            ))
            print(f"[MIGRATION] ✅ PostgreSQL extensions installed and gen_random_uuid() verified")
        except Exception as e:
            err_msg = str(e)
            print(f"[MIGRATION] ⚠️  Extension/UUID setup failed: {err_msg} — continuing anyway (gen_random_uuid may still work via pg_catalog on PostgreSQL 13+)")
            results.append(TableInfo(
                name="extensions",
                status="error",
                message=f"Extension setup failed (non-fatal): {err_msg}"
            ))

        # CREATE ALL TABLES using raw SQL from MIGRATION_TABLES
        # This avoids PostgreSQL enum type issues that cause Base.metadata.create_all() to fail
        # Raw SQL uses VARCHAR for role fields which is more portable
        # Use AUTOCOMMIT to ensure each table creation is independent
        tables_created = 0
        tables_skipped = 0
        tables_failed = 0

        # Create a new engine with AUTOCOMMIT for independent table creation
        autocommit_engine = create_async_engine(
            tenant_url,
            isolation_level="AUTOCOMMIT",
            pool_size=1,
            max_overflow=0
        )

        try:
            async with autocommit_engine.connect() as conn:
                if schema_name:
                    # Set search_path to tenant schema AND public (for gen_random_uuid and other functions)
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                    print(f"[MIGRATION] Set search_path to: {schema_name}, public")

                # Use short lock_timeout so DDL doesn't block other tenants' queries.
                # CREATE TABLE IF NOT EXISTS is fast when uncontested; if a lock can't
                # be acquired in 5s it's better to skip and retry than to block the
                # entire shared database for minutes.
                await conn.execute(text("SET lock_timeout = '5s'"))
                await conn.execute(text("SET statement_timeout = '30s'"))

                # Create tables in dependency order using raw SQL, with per-table indexes
                for table_name, create_sql in MIGRATION_TABLES.items():
                    try:
                        await conn.execute(text(create_sql))
                        tables_created += 1
                        print(f"[MIGRATION] Created table: {table_name}")
                    except Exception as table_error:
                        error_msg = str(table_error).lower()
                        if "already exists" in error_msg or "duplicate" in error_msg:
                            tables_skipped += 1
                            print(f"[MIGRATION] Table exists: {table_name}")
                        else:
                            tables_failed += 1
                            print(f"[MIGRATION] Error creating {table_name}: {table_error}")
                    # Create indexes for this table immediately
                    for index_sql in TABLE_INDEXES.get(table_name, []):
                        try:
                            await conn.execute(text(index_sql))
                        except Exception:
                            pass  # Index may already exist

            results.append(TableInfo(
                name="raw_sql_tables",
                status="created" if tables_failed == 0 else "partial",
                message=f"Created {tables_created} tables, {tables_skipped} existed, {tables_failed} failed"
            ))
            print(f"[MIGRATION] Raw SQL tables: {tables_created} created, {tables_skipped} existed, {tables_failed} failed (indexes created inline per table)")
        except Exception as e:
            results.append(TableInfo(
                name="raw_sql_tables",
                status="error",
                message=str(e)
            ))
            print(f"[MIGRATION] Error in raw SQL table creation: {e}")
        finally:
            await autocommit_engine.dispose()

        # CATCH-UP: Add all columns that existing tenants may be missing.
        # New tenants already have every column via the CREATE TABLE definitions above — these are no-ops for them.
        # One single DO $$ block so there is only one round-trip to the database.
        try:
            async with engine.begin() as conn:
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Short lock_timeout so DDL fails fast rather than blocking app
                # traffic for 30 s.  The catch-up block is idempotent, so a
                # failed run can simply be retried at a quieter moment.
                await conn.execute(text("SET lock_timeout = '5s'"))

                catchup_sql = """
                    DO $$
                    BEGIN
                        -- ── users ──────────────────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS tenant_id UUID;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS full_name VARCHAR(255);
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS must_reset_password BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS user_display_id VARCHAR(20);
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_view_dashboard BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_view_support BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_download_assessment_pdf BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_view_teams BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_create_teams BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_update_teams BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_delete_teams BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS users ADD COLUMN IF NOT EXISTS can_view_team_usage BOOLEAN DEFAULT FALSE;
                        CREATE INDEX IF NOT EXISTS ix_users_tenant_id ON users(tenant_id);

                        -- ── resumes ────────────────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS tenant_id UUID;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS uploaded_by UUID;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS phone VARCHAR(50);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS current_title VARCHAR(255);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS current_company VARCHAR(255);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS previous_company VARCHAR(255);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS location VARCHAR(255);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS notice_period VARCHAR(50);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS professional_summary TEXT;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS languages JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS experience JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS file_hash VARCHAR(64);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS extracted_text TEXT;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS embedding JSONB;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS parent_resume_id UUID;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS is_duplicate BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS duplicate_of UUID;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS projects JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS publications JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS awards JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS hobbies JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS "references" JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS volunteer_experience JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS achievements JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS linkedin_url VARCHAR(500);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS github_url VARCHAR(500);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS portfolio_url VARCHAR(500);
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS objective TEXT;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS additional_info TEXT;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS embedding_model_name VARCHAR(100) DEFAULT 'bge-small-en-v1.5';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS embedding_model_version VARCHAR(20) DEFAULT '1.5';
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS embedding_dimension INTEGER DEFAULT 384;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS embedding_created_at TIMESTAMP;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS is_archived BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP;

                        -- ── resume_upload_items ────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS resume_upload_items ADD COLUMN IF NOT EXISTS pre_consumed BOOLEAN;
                        ALTER TABLE IF EXISTS resume_upload_items ADD COLUMN IF NOT EXISTS queued_at TIMESTAMP;
                        ALTER TABLE IF EXISTS resume_upload_items ADD COLUMN IF NOT EXISTS candidate_email VARCHAR(255);

                        -- ── job_descriptions ──────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS tenant_id UUID;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS remote_type VARCHAR(50);
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS must_have_skills JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS nice_to_have_skills JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS education_requirements TEXT;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS certifications JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS experience_min INTEGER;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS experience_max INTEGER;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS domain_keywords JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS job_level VARCHAR(100);
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS industry_type VARCHAR(100);
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS compensation_type VARCHAR(50);
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS assessment_guidance TEXT;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS internal_comments TEXT;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS nice_to_have_comments JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS coding_required BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS supported_languages JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS allow_overqualified BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS creation_method VARCHAR(50) DEFAULT 'manual';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS published_at TIMESTAMP;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS current_version INTEGER DEFAULT 1;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS experience_mandatory BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS education_mandatory BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS industry_mandatory BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS location_mandatory BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS ai_prompt TEXT;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS embedding JSONB;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS embedding_model_name VARCHAR(100) DEFAULT 'bge-small-en-v1.5';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS embedding_model_version VARCHAR(20) DEFAULT '1.5';
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS embedding_created_at TIMESTAMP;
                        ALTER TABLE IF EXISTS job_descriptions ADD COLUMN IF NOT EXISTS embedding_text_hash VARCHAR(64);

                        -- ── assessments ────────────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS tenant_id UUID;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_id UUID;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_version INTEGER DEFAULT 1;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS created_by UUID;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_experience_level VARCHAR(50);
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_complexity VARCHAR(50);
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_primary_domain VARCHAR(100);
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_skill_depth JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_coding_required BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS jd_supported_languages JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS hr_enabled BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS hr_percentage INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS hr_topics JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS technical_enabled BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS technical_percentage INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS technical_topics JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS coding_enabled BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS coding_percentage INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS coding_topics JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS coding_languages JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS published_at TIMESTAMP;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS sequence_number INTEGER;
                        ALTER TABLE IF EXISTS assessments ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1;

                        -- ── assessment_attempts ────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS assessment_attempts ADD COLUMN IF NOT EXISTS questions_generated_at TIMESTAMP;

                        -- ── company_settings ──────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS assessment_hr_enabled BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS assessment_hr_scoring_type VARCHAR(50) DEFAULT 'informational';
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS assessment_technical_enabled BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS assessment_technical_scoring_type VARCHAR(50) DEFAULT 'scored';
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS assessment_coding_enabled BOOLEAN DEFAULT TRUE;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS assessment_coding_scoring_type VARCHAR(50) DEFAULT 'scored';
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS is_read_only VARCHAR(10) DEFAULT 'false';
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS read_only_reason TEXT;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS read_only_since TIMESTAMP;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS read_only_violations JSONB;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS current_resume_count INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS current_seat_count INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS current_job_count INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS current_storage_used_gb NUMERIC(10,2) DEFAULT 0;
                        ALTER TABLE IF EXISTS company_settings ADD COLUMN IF NOT EXISTS payment_gateway VARCHAR(50) DEFAULT 'razorpay';

                        -- ── ai_interview_sessions ─────────────────────────────────────────────
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS display_id VARCHAR(20);
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_version INTEGER;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_id UUID;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS resume_id UUID;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS config_id UUID;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_title VARCHAR(255);
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_experience_level VARCHAR(50);
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_must_have_skills JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_nice_to_have_skills JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_description TEXT;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS rounds_config JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS available_languages JSONB DEFAULT '["English"]';
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS selected_language VARCHAR(50);
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS identity_name VARCHAR(255);
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS identity_verified BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS identity_photo_path TEXT;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS introduction_video_url VARCHAR(500);
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS conversation_transcript JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS recording_file_path TEXT;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS recording_duration_seconds INTEGER;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS tab_switch_count INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS copy_paste_count INTEGER DEFAULT 0;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS proctoring_violations JSONB DEFAULT '[]';
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS reminder_sent_at TIMESTAMP;
                        CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_display_id ON ai_interview_sessions(display_id);

                        -- ── usage_records plan context ────────────────────────────────────────
                        ALTER TABLE IF EXISTS usage_records ADD COLUMN IF NOT EXISTS plan_id INTEGER;
                        ALTER TABLE IF EXISTS usage_records ADD COLUMN IF NOT EXISTS plan_name VARCHAR(100);

                        -- ── unit_consumption_logs plan context ────────────────────────────────
                        ALTER TABLE IF EXISTS unit_consumption_logs ADD COLUMN IF NOT EXISTS plan_id INTEGER;
                        ALTER TABLE IF EXISTS unit_consumption_logs ADD COLUMN IF NOT EXISTS plan_name VARCHAR(100);

                        -- ── user_settings ─────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS user_settings ALTER COLUMN id SET DEFAULT gen_random_uuid();

                        -- ── candidate_id FK columns on dependent tables ───────────────────
                        ALTER TABLE IF EXISTS assessment_invitations ADD COLUMN IF NOT EXISTS candidate_id UUID;
                        ALTER TABLE IF EXISTS ai_interview_sessions ADD COLUMN IF NOT EXISTS candidate_id UUID;
                        ALTER TABLE IF EXISTS ai_interview_invitations ADD COLUMN IF NOT EXISTS candidate_id UUID;
                        ALTER TABLE IF EXISTS resumes ADD COLUMN IF NOT EXISTS candidate_id UUID;
                        CREATE INDEX IF NOT EXISTS ix_assessment_invitations_candidate_id ON assessment_invitations(candidate_id);
                        CREATE INDEX IF NOT EXISTS ix_ai_interview_sessions_candidate_id ON ai_interview_sessions(candidate_id);
                        CREATE INDEX IF NOT EXISTS ix_ai_interview_invitations_candidate_id ON ai_interview_invitations(candidate_id);
                        CREATE INDEX IF NOT EXISTS ix_resumes_candidate_id ON resumes(candidate_id);

                        -- ── audit_logs ─────────────────────────────────────────────────────
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS category VARCHAR(100);
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(100);
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS module_type VARCHAR(100);
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS session_start_time TIMESTAMP WITH TIME ZONE;
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS interruption_time TIMESTAMP WITH TIME ZONE;
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS session_end_time TIMESTAMP WITH TIME ZONE;
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS total_session_duration DECIMAL(10,2);
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS error_origin VARCHAR(100);
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS error_code VARCHAR(100);
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS refund_flag VARCHAR(10) DEFAULT 'NO';
                        ALTER TABLE IF EXISTS audit_logs ADD COLUMN IF NOT EXISTS candidate_id UUID;

                        -- ── timestamp timezone fix ────────────────────────────────────────────
                        ALTER TABLE IF EXISTS audit_logs ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE USING created_at AT TIME ZONE 'UTC';
                        ALTER TABLE IF EXISTS activity_logs ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE USING created_at AT TIME ZONE 'UTC';
                    EXCEPTION WHEN OTHERS THEN NULL;
                    END $$;
                """
                await conn.execute(text(catchup_sql))
                await conn.execute(text("RESET lock_timeout"))

            results.append(TableInfo(
                name="catchup_columns",
                status="created",
                message="Catch-up ALTER TABLE for existing tenant schemas completed"
            ))
            print(f"[MIGRATION] Catch-up column sync complete")
        except Exception as e:
            print(f"[MIGRATION] Catch-up column sync warning: {e}")
            results.append(TableInfo(
                name="catchup_columns",
                status="warning",
                message=f"Catch-up warning: {str(e)}"
            ))

        await engine.dispose()
        elapsed = time.time() - start_time
        print(f"[MIGRATION] Completed migrations for {database_name}.{schema_name or 'public'} in {elapsed:.2f}s")

    except Exception as e:
        results.append(TableInfo(
            name="connection",
            status="error",
            message=f"Failed to connect to database: {str(e)}"
        ))
        print(f"[MIGRATION] Connection error: {e}")

    return results


async def create_admin_user(
    database_name: str,
    email: str,
    password: str,
    name: str,
    schema_name: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> bool:
    """Create admin user in tenant database.
    If schema_name is provided, creates user in that schema.
    DEPRECATED: Use copy_tenant_admin_to_users instead.
    """
    # Redirect to the correct function
    try:
        result = await copy_tenant_admin_to_users(
            database_name=database_name,
            schema_name=schema_name,
            admin_email=email,
            admin_name=name,
            password_hash=password,  # This function receives plain password but copy function expects hash
            tenant_id=tenant_id,
        )
        return result.status == "created"
    except Exception as e:
        print(f"[MIGRATION] Error creating admin user: {e}")
        return False


# ============================================================
# ENDPOINTS
# ============================================================

@router.post("/run", response_model=MigrationResponse)
async def run_database_migrations(
    request: MigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run database migrations for a tenant.

    This endpoint can be called from external applications to:
    1. Create tenant database (if create_database=True)
    2. Create all required tables (in schema if specified)
    3. Create indexes
    4. Optionally create admin user

    Provide either:
    - tenant_id: UUID of the tenant
    - subdomain: Subdomain of the tenant
    - database_name: Direct database name (e.g., 'tenant_acmecorp')
    - schema_name: Optional schema for table isolation
    """
    # Determine database name and schema
    database_name = request.database_name
    schema_name = request.schema_name

    if not database_name:
        database_name = await get_tenant_database_name(
            db, request.tenant_id, request.subdomain
        )

    if not database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not determine database name. Provide tenant_id, subdomain, or database_name."
        )

    print(f"[MIGRATION] Running migrations on database: {database_name}, schema: {schema_name or 'public'}")

    # Create database if requested
    if request.create_database:
        if not await create_database_if_not_exists(database_name):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create database: {database_name}"
            )

    # Run migrations with schema support
    table_results = await run_migrations(database_name, schema_name)

    # Check for errors
    errors = [t for t in table_results if t.status == "error"]
    success = len(errors) == 0

    # Create admin user if requested
    if success and request.create_admin:
        if not request.admin_email or not request.admin_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="admin_email and admin_password required when create_admin=True"
            )

        admin_created = await create_admin_user(
            database_name,
            request.admin_email,
            request.admin_password,
            request.admin_name or "Admin",
            schema_name,
            tenant_id=request.tenant_id,
        )

        if admin_created:
            table_results.append(TableInfo(
                name="admin_user",
                status="created",
                message=f"Admin user created: {request.admin_email} in {schema_name or 'public'}"
            ))
        else:
            table_results.append(TableInfo(
                name="admin_user",
                status="error",
                message="Failed to create admin user"
            ))

    return MigrationResponse(
        success=success,
        database_name=f"{database_name}.{schema_name}" if schema_name else database_name,
        tables=table_results,
        message="Migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


@router.get("/status/{database_name}", response_model=MigrationStatusResponse)
async def get_migration_status(database_name: str, schema_name: Optional[str] = None):
    """
    Get list of existing tables in a tenant database.
    Optionally specify schema_name query param to check tables in a specific schema.

    Example:
    - GET /api/v1/migrations/status/tenant_acmecorp
    - GET /api/v1/migrations/status/tenant_acmecorp?schema_name=acmecorp
    """
    target_schema = schema_name or 'public'

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.connect() as conn:
            result = await conn.execute(
                text("""
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = :schema
                    AND table_type = 'BASE TABLE'
                    ORDER BY table_name
                """),
                {"schema": target_schema}
            )
            tables = [row[0] for row in result.fetchall()]

        await engine.dispose()

        return MigrationStatusResponse(
            database_name=f"{database_name}.{target_schema}",
            tables=tables,
            table_count=len(tables)
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to check database status: {str(e)}"
        )


@router.get("/tables")
async def get_available_tables():
    """
    Get list of all tables that will be created by migrations.
    """
    return {
        "tables": list(MIGRATION_TABLES.keys()),
        "table_count": len(MIGRATION_TABLES),
        "index_count": len(MIGRATION_INDEXES),
    }


@router.post("/run-by-subdomain/{subdomain}", response_model=MigrationResponse)
async def run_migrations_by_subdomain(
    subdomain: str,
    create_database: bool = True,
    db: AsyncSession = Depends(get_db),
):
    """
    Simple endpoint to run migrations by subdomain.
    Database name is derived as: tenant_{subdomain}
    """
    database_name = f"tenant_{subdomain.replace('-', '_').lower()}"

    # Create database if requested
    if create_database:
        if not await create_database_if_not_exists(database_name):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create database: {database_name}"
            )

    # Run migrations
    table_results = await run_migrations(database_name)

    errors = [t for t in table_results if t.status == "error"]
    success = len(errors) == 0

    # Update tenant record with database_name if tenant exists
    try:
        await db.execute(
            text("""
                UPDATE tenants
                SET database_name = :db_name,
                    database_host = :db_host,
                    database_port = :db_port,
                    updated_at = CURRENT_TIMESTAMP
                WHERE subdomain = :subdomain
            """),
            {
                "db_name": database_name,
                "db_host": settings.DATABASE_HOST,
                "db_port": settings.DATABASE_PORT,
                "subdomain": subdomain.lower()
            }
        )
        await db.commit()
    except Exception:
        pass  # Tenant may not exist yet

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=table_results,
        message="Migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


class ApplyMigrationRequest(BaseModel):
    """Request to apply migrations to existing database"""
    tenant_id: Optional[str] = None  # UUID string (optional)
    database_name: Optional[str] = None  # Direct database name (optional)
    schema_name: Optional[str] = None  # Schema name for schema-based isolation
    subdomain: Optional[str] = None  # Subdomain to derive database name (optional)
    create_database: bool = True  # Create DB if not exists
    # Admin user info for copying to users table (optional - if provided, will create admin user)
    admin_email: Optional[str] = None
    admin_password: Optional[str] = None  # Already hashed password (bcrypt)
    admin_name: Optional[str] = None


async def copy_tenant_admin_to_users(
    database_name: str,
    schema_name: Optional[str],
    admin_email: str,
    admin_name: str,
    password_hash: str,
    tenant_id: Optional[str] = None,
) -> TableInfo:
    """
    Copy tenant admin info from landlord database to tenant's users table.
    This allows login to authenticate against tenant's users table.
    """
    import json
    import bcrypt as _bcrypt
    from uuid import uuid4

    # Ensure the password is stored as a bcrypt hash.
    # The landlord tenants.password column may contain plain text (e.g. set via
    # control-plane admin tools). If it isn't already a bcrypt hash, hash it now.
    if not password_hash.startswith(("$2b$", "$2a$", "$2y$")):
        password_hash = _bcrypt.hashpw(
            password_hash.encode("utf-8"), _bcrypt.gensalt()
        ).decode("utf-8")

    try:
        # Default admin permissions
        permissions = {
            'can_create_jd': True,
            'can_manage_jd': True,
            'can_upload_resumes': True,
            'can_view_resumes': True,
            'can_access_internal_db': True,
            'can_create_assessments': True,
            'can_view_analytics': True,
            'can_manage_settings': True,
            'can_manage_users': True,
            'can_view_teams': True,
            'can_create_teams': True,
            'can_update_teams': True,
            'can_delete_teams': True,
            'can_view_team_usage': True,
        }

        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # CRITICAL: Set search_path to ONLY schema (not public)
            # This ensures INSERT goes into tenant's schema, not public
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Create users table if not exists in schema
                # This is needed because the table may not have been created during provisioning
                await conn.execute(text(MIGRATION_TABLES["users"]))

            # Generate US-001 for tenant_admin via the sequence counter so that
            # the next user created via the API gets US-002, not another US-001.
            admin_display_id = "US-001"  # safe fallback if sequence unavailable
            if tenant_id:
                try:
                    await conn.execute(text("""
                        CREATE TABLE IF NOT EXISTS entity_display_id_sequences (
                            tenant_id UUID        NOT NULL,
                            prefix    VARCHAR(20) NOT NULL,
                            last_seq  INTEGER     NOT NULL DEFAULT 1,
                            PRIMARY KEY (tenant_id, prefix)
                        )
                    """))
                    seq_res = await conn.execute(
                        text("""
                            INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
                            VALUES (CAST(:tid AS uuid), 'US', 1)
                            ON CONFLICT (tenant_id, prefix) DO UPDATE
                                SET last_seq = entity_display_id_sequences.last_seq + 1
                            RETURNING last_seq
                        """),
                        {"tid": str(tenant_id)},
                    )
                    seq_row = seq_res.fetchone()
                    admin_display_id = f"US-{seq_row[0]:03d}"
                except Exception as _seq_err:
                    print(f"[MIGRATION] Warning: could not generate display_id for admin: {_seq_err}")

            # Insert or update admin user in tenant's users table
            # TenantUser model has: password (not password_hash), full_name, role, permissions as JSONB
            # NO tenant_id in tenant databases (they're already in a tenant schema)
            admin_id = str(uuid4())
            await conn.execute(
                text("""
                    INSERT INTO users (id, email, password, password_hash, full_name, role, permissions, is_active, is_verified, user_display_id)
                    VALUES (:id, :email, :password, :password_hash, :full_name, :role, CAST(:permissions AS jsonb), TRUE, TRUE, :user_display_id)
                    ON CONFLICT (email) DO UPDATE SET
                        password = EXCLUDED.password,
                        password_hash = EXCLUDED.password_hash,
                        full_name = EXCLUDED.full_name,
                        role = EXCLUDED.role,
                        permissions = EXCLUDED.permissions,
                        user_display_id = COALESCE(users.user_display_id, EXCLUDED.user_display_id),
                        updated_at = CURRENT_TIMESTAMP
                """),
                {
                    "id": admin_id,
                    "email": admin_email,
                    "password": password_hash,
                    "password_hash": password_hash,
                    "full_name": admin_name,
                    "role": "tenant_admin",
                    "permissions": json.dumps(permissions),
                    "user_display_id": admin_display_id,
                }
            )

            # Get the actual user_id (might be different if ON CONFLICT happened)
            result = await conn.execute(
                text("SELECT id FROM users WHERE email = :email"),
                {"email": admin_email}
            )
            user_row = result.fetchone()
            if user_row:
                admin_id = str(user_row[0])

            # RBAC: Populate user_permissions table for admin user
            # Get all permissions for tenant_admin role
            print(f"[MIGRATION] Populating user_permissions for admin user {admin_id}...")
            try:
                # Get tenant_admin role permissions
                role_perms = await conn.execute(
                    text("""
                        SELECT p.id
                        FROM roles r
                        JOIN role_permissions rp ON r.id = rp.role_id
                        JOIN permissions p ON rp.permission_id = p.id
                        WHERE r.code = 'tenant_admin'
                    """)
                )
                perm_ids = [row[0] for row in role_perms.fetchall()]

                if perm_ids:
                    # Insert into user_permissions
                    for perm_id in perm_ids:
                        await conn.execute(
                            text("""
                                INSERT INTO user_permissions (user_id, permission_id)
                                VALUES (:user_id, :perm_id)
                                ON CONFLICT DO NOTHING
                            """),
                            {"user_id": admin_id, "perm_id": perm_id}
                        )
                    print(f"[MIGRATION] ✓ Populated {len(perm_ids)} permissions for admin user")
                else:
                    print(f"[MIGRATION] ⚠️  No permissions found for tenant_admin role")
            except Exception as perm_err:
                print(f"[MIGRATION] ⚠️  Failed to populate user_permissions: {perm_err}")
                # Continue anyway - admin can still use boolean permissions

        await engine.dispose()
        print(f"[MIGRATION] Copied admin user {admin_email} to {database_name}.{schema_name or 'public'}")

        return TableInfo(
            name="admin_user_copy",
            status="created",
            message=f"Admin user {admin_email} copied to users table"
        )

    except Exception as e:
        print(f"[MIGRATION] Error copying admin user: {e}")
        return TableInfo(
            name="admin_user_copy",
            status="error",
            message=f"Failed to copy admin user: {str(e)}"
        )


@router.post("/apply", response_model=MigrationResponse)
async def apply_migrations_to_database(
    request: ApplyMigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run all migrations on a database - creates all tables and indexes.
    Accepts tenant_id, database_name, or subdomain.
    If schema_name is provided, tables are created in that schema.

    After migration, copies tenant admin info from landlord DB to tenant's users table.

    Examples:
    - POST /api/v1/migrations/apply {"tenant_id": "550e..."}
    - POST /api/v1/migrations/apply {"database_name": "tenant_acmecorp", "schema_name": "acmecorp"}
    - POST /api/v1/migrations/apply {"subdomain": "acmecorp"}
    """
    database_name = None
    schema_name = request.schema_name
    tenant_info = None

    # Priority: database_name > subdomain > tenant_id
    if request.database_name:
        database_name = request.database_name
        # If subdomain is also provided, lookup tenant info for admin copy
        if request.subdomain:
            try:
                result = await db.execute(
                    text("SELECT id, admin_email, admin_name, password, schema_name FROM tenants WHERE subdomain = :subdomain"),
                    {"subdomain": request.subdomain.lower()}
                )
                row = result.fetchone()
                if row:
                    tenant_info = {
                        "id": row[0],
                        "admin_email": row[1],
                        "admin_name": row[2],
                        "password": row[3],
                        "schema_name": row[4]
                    }
                    if not schema_name and row[4]:
                        schema_name = row[4]
            except Exception as e:
                print(f"[MIGRATION] Error looking up tenant by subdomain: {e}")
        # Also try to lookup by schema_name if provided
        if not tenant_info and schema_name:
            try:
                result = await db.execute(
                    text("SELECT id, admin_email, admin_name, password, schema_name FROM tenants WHERE schema_name = :schema_name"),
                    {"schema_name": schema_name}
                )
                row = result.fetchone()
                if row:
                    tenant_info = {
                        "id": row[0],
                        "admin_email": row[1],
                        "admin_name": row[2],
                        "password": row[3],
                        "schema_name": row[4]
                    }
                    print(f"[MIGRATION] Found tenant by schema_name: {schema_name}")
            except Exception as e:
                print(f"[MIGRATION] Error looking up tenant by schema_name: {e}")
        # Also try to lookup by database_name
        if not tenant_info:
            try:
                result = await db.execute(
                    text("SELECT id, admin_email, admin_name, password, schema_name FROM tenants WHERE database_name = :database_name"),
                    {"database_name": database_name}
                )
                row = result.fetchone()
                if row:
                    tenant_info = {
                        "id": row[0],
                        "admin_email": row[1],
                        "admin_name": row[2],
                        "password": row[3],
                        "schema_name": row[4]
                    }
                    if not schema_name and row[4]:
                        schema_name = row[4]
                    print(f"[MIGRATION] Found tenant by database_name: {database_name}")
            except Exception as e:
                print(f"[MIGRATION] Error looking up tenant by database_name: {e}")
    elif request.subdomain:
        # Derive database name from subdomain
        database_name = f"tenant_{request.subdomain.replace('-', '_').lower()}"
        # Also try to get tenant info by subdomain
        try:
            result = await db.execute(
                text("SELECT id, admin_email, admin_name, password, schema_name FROM tenants WHERE subdomain = :subdomain"),
                {"subdomain": request.subdomain.lower()}
            )
            row = result.fetchone()
            if row:
                tenant_info = {
                    "id": row[0],
                    "admin_email": row[1],
                    "admin_name": row[2],
                    "password": row[3],
                    "schema_name": row[4]
                }
                if not schema_name and row[4]:
                    schema_name = row[4]
        except Exception as e:
            print(f"[MIGRATION] Error looking up tenant by subdomain: {e}")
    elif request.tenant_id:
        # Lookup database_name, schema_name, and admin info from tenant_id
        try:
            result = await db.execute(
                text("SELECT database_name, schema_name, admin_email, admin_name, password, id FROM tenants WHERE id = :id"),
                {"id": UUID(request.tenant_id)}
            )
            row = result.fetchone()
            if row:
                database_name = row[0]
                if not schema_name and row[1]:
                    schema_name = row[1]
                tenant_info = {
                    "id": row[5],
                    "admin_email": row[2],
                    "admin_name": row[3],
                    "password": row[4],
                    "schema_name": row[1]
                }
        except Exception as e:
            print(f"[MIGRATION] Error looking up tenant: {e}")

    if not database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide database_name, subdomain, or valid tenant_id"
        )

    print(f"[MIGRATION] Checking database: {database_name}, schema: {schema_name or 'public'}")

    # QUICK CHECK: Skip table creation if migration is already complete
    # But still run idempotent operations (RBAC, master data, admin user)
    if await check_migration_complete(database_name, schema_name):
        print(f"[MIGRATION] Tables exist - skipping table creation: {database_name}.{schema_name or 'public'}")

        table_results = [TableInfo(name="all_tables", status="exists", message="Tables already exist - skipped creation")]

        # Run idempotent seeding operations (safe to run multiple times)
        # These ensure RBAC and master data exist even if previous migration was incomplete
        print(f"[MIGRATION] Ensuring RBAC data exists...")
        rbac_results = await seed_rbac_data(database_name, schema_name)
        table_results.extend(rbac_results)

        print(f"[MIGRATION] Ensuring master data exists...")
        master_results = await seed_master_data(database_name, schema_name)
        table_results.extend(master_results)

        # Run Alembic migrations (applies any new schema changes even when tables exist)
        print(f"[MIGRATION] Running Alembic migrations for {database_name}.{schema_name or 'public'}...")
        alembic_result = await run_alembic_migrations_for_tenant(database_name, schema_name)
        table_results.append(TableInfo(
            name="alembic_migrations",
            status="created" if alembic_result["status"] == "success" else "warning",
            message=alembic_result["message"]
        ))
        print(f"[MIGRATION] Alembic migrations: {alembic_result['status']}")

        # Copy tenant admin to users table (idempotent operation)
        # This ensures admin user exists even if previous migration skipped it
        admin_email = request.admin_email or (tenant_info.get("admin_email") if tenant_info else None)
        admin_password = request.admin_password or (tenant_info.get("password") if tenant_info else None)
        admin_name = request.admin_name or (tenant_info.get("admin_name") if tenant_info else None) or "Admin"

        if admin_email and admin_password:
            print(f"[MIGRATION] Ensuring admin user exists: {admin_email}")
            admin_result = await copy_tenant_admin_to_users(
                database_name=database_name,
                schema_name=schema_name,
                admin_email=admin_email,
                admin_name=admin_name,
                password_hash=admin_password,
                tenant_id=str(tenant_info["id"]) if tenant_info and tenant_info.get("id") else None,
            )
            table_results.append(admin_result)
            print(f"[MIGRATION] Admin user result: {admin_result.status}")

        return MigrationResponse(
            success=True,
            database_name=f"{database_name}.{schema_name}" if schema_name else database_name,
            tables=table_results,
            message="Migration complete - RBAC, master data, and admin user ensured",
            timestamp=tz_now()
        )

    print(f"[MIGRATION] Running migrations on database: {database_name}, schema: {schema_name or 'public'}")

    # Create database if requested and doesn't exist
    if request.create_database:
        if not await create_database_if_not_exists(database_name):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create database: {database_name}"
            )

    # Run migrations (all tables and indexes) - with schema support
    table_results = await run_migrations(database_name, schema_name)

    # Stamp the tenant schema at Alembic head so future migrations know the current state
    # This is critical: Base.metadata.create_all() creates all current tables,
    # but Alembic needs to know this tenant is up-to-date for future migrations
    if schema_name:
        try:
            import asyncio
            from app.alembic_runner import stamp_tenant_schema
            await asyncio.get_event_loop().run_in_executor(
                None,
                stamp_tenant_schema,
                database_name,
                schema_name
            )
            table_results.append(TableInfo(
                name="alembic_version",
                status="created",
                message="Stamped at Alembic head for future migrations"
            ))
            print(f"[MIGRATION] Stamped {database_name}.{schema_name} at Alembic head")
        except Exception as e:
            print(f"[MIGRATION] Warning: Could not stamp Alembic version: {e}")
            table_results.append(TableInfo(
                name="alembic_version",
                status="warning",
                message=f"Could not stamp Alembic version: {str(e)[:50]}"
            ))

    # Also seed RBAC and master data
    rbac_results = await seed_rbac_data(database_name, schema_name)
    master_results = await seed_master_data(database_name, schema_name)

    table_results.extend(rbac_results)
    table_results.extend(master_results)

    # Run Alembic migrations for this tenant (includes granular permissions, etc.)
    print(f"[MIGRATION] Running Alembic migrations for {database_name}.{schema_name or 'public'}...")
    alembic_result = await run_alembic_migrations_for_tenant(database_name, schema_name)
    table_results.append(TableInfo(
        name="alembic_migrations",
        status="created" if alembic_result["status"] == "success" else "warning",
        message=alembic_result["message"]
    ))
    print(f"[MIGRATION] Alembic migrations: {alembic_result['status']}")

    # Copy tenant admin to users table
    # Priority: use request params if provided, otherwise use tenant_info from database lookup
    admin_email = request.admin_email or (tenant_info.get("admin_email") if tenant_info else None)
    admin_password = request.admin_password or (tenant_info.get("password") if tenant_info else None)
    admin_name = request.admin_name or (tenant_info.get("admin_name") if tenant_info else None) or "Admin"

    if admin_email and admin_password:
        admin_result = await copy_tenant_admin_to_users(
            database_name=database_name,
            schema_name=schema_name,
            admin_email=admin_email,
            admin_name=admin_name,
            password_hash=admin_password,
            tenant_id=str(tenant_info["id"]) if tenant_info and tenant_info.get("id") else None,
        )
        table_results.append(admin_result)
        print(f"[MIGRATION] Copied tenant admin {admin_email} to users table")
    else:
        print(f"[MIGRATION] Skipping admin copy - no admin credentials provided (admin_email={admin_email is not None}, admin_password={admin_password is not None})")

    errors = [t for t in table_results if t.status == "error"]
    success = len(errors) == 0

    # CRITICAL: Close the db session FIRST to release any locks on tenants table
    # This allows the subsequent UPDATE to succeed
    print(f"[MIGRATION] Closing db session to release locks...")
    try:
        import asyncio
        # Try to close/invalidate the connection to release locks
        try:
            await asyncio.wait_for(db.invalidate(), timeout=2)
        except Exception:
            pass
        try:
            await asyncio.wait_for(db.close(), timeout=2)
        except Exception:
            pass
        print(f"[MIGRATION] DB session closed")
    except Exception as e:
        print(f"[MIGRATION] Warning: Could not close db session: {e}")

    # Now update tenant record using raw asyncpg (separate connection, no locks)
    if success and tenant_info and tenant_info.get("id"):
        tenant_id = tenant_info["id"]
        # Convert UUID to string if needed for asyncpg
        if hasattr(tenant_id, 'hex'):
            tenant_id_str = str(tenant_id)
        else:
            tenant_id_str = str(tenant_id)

        print(f"[MIGRATION] Updating tenant record: id={tenant_id_str}, database={settings.DATABASE_NAME}")
        print(f"[MIGRATION] Setting: database_name={database_name}, schema_name={schema_name}")

        try:
            import asyncpg
            import asyncio
            from uuid import UUID as PyUUID

            # Convert string to UUID for asyncpg
            tenant_uuid = PyUUID(tenant_id_str) if isinstance(tenant_id_str, str) else tenant_id

            # Use short timeout
            conn = await asyncio.wait_for(
                asyncpg.connect(
                    host=settings.DATABASE_HOST,
                    port=int(settings.DATABASE_PORT),
                    user=settings.DATABASE_USER,
                    password=settings.DATABASE_PASSWORD,
                    database=settings.DATABASE_NAME,
                    timeout=5,
                ),
                timeout=8
            )

            # Execute update
            result = await asyncio.wait_for(
                conn.execute(
                    """
                    UPDATE tenants
                    SET database_name = $1, schema_name = $2, updated_at = NOW()
                    WHERE id = $3
                    """,
                    database_name, schema_name, tenant_uuid
                ),
                timeout=5
            )
            await conn.close()
            print(f"[MIGRATION] Updated tenant {tenant_id_str}: result={result}")
        except asyncio.TimeoutError:
            print(f"[MIGRATION] Warning: Timeout updating tenant - continuing anyway")
        except Exception as e:
            print(f"[MIGRATION] Warning: Failed to update tenant: {e}")
            import traceback
            traceback.print_exc()

    print(f"[MIGRATION] ========== RETURNING RESPONSE ==========")
    print(f"[MIGRATION] Success: {success}, Total tables: {len(table_results)}")

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=table_results,
        message="Migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


async def seed_rbac_data(database_name: str, schema_name: Optional[str] = None) -> List[TableInfo]:
    """Seed RBAC permissions and roles in a tenant database"""
    results = []

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Set search_path to schema if specified
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Seed permissions
            try:
                print(f"[RBAC] Seeding permissions...")
                await conn.execute(text(RBAC_SEED_PERMISSIONS))
                print(f"[RBAC] ✓ Permissions seeded successfully")
                results.append(TableInfo(
                    name="rbac_permissions_seed",
                    status="created",
                    message="100 granular permissions seeded (includes all modules with full CRUD operations)"
                ))
            except Exception as e:
                print(f"[RBAC] ✗ Error seeding permissions: {e}")
                import traceback
                traceback.print_exc()
                results.append(TableInfo(
                    name="rbac_permissions_seed",
                    status="error",
                    message=str(e)
                ))

            # Seed roles (must be in order due to parent_role_id references)
            role_errors = []
            for i, role_sql in enumerate(RBAC_SEED_ROLES):
                try:
                    print(f"[RBAC] Seeding role {i+1}/4...")
                    await conn.execute(text(role_sql))
                    print(f"[RBAC] ✓ Role {i+1} seeded")
                except Exception as e:
                    print(f"[RBAC] ✗ Error seeding role {i+1}: {e}")
                    role_errors.append(f"Role {i}: {str(e)}")
                    results.append(TableInfo(
                        name=f"rbac_role_{i}",
                        status="error",
                        message=str(e)
                    ))

            if not role_errors:
                results.append(TableInfo(
                    name="rbac_roles_seed",
                    status="created",
                    message="4 default roles seeded (Admin, Recruiter, Billing Manager, Viewer)"
                ))
            else:
                results.append(TableInfo(
                    name="rbac_roles_seed",
                    status="error",
                    message=f"Failed to seed some roles: {', '.join(role_errors)}"
                ))

            # Fix: Make recruiter and viewer roles editable (not system roles)
            try:
                await conn.execute(text(RBAC_FIX_SYSTEM_ROLES))
                results.append(TableInfo(
                    name="rbac_fix_system_roles",
                    status="updated",
                    message="Made recruiter and viewer roles editable"
                ))
            except Exception as e:
                results.append(TableInfo(
                    name="rbac_fix_system_roles",
                    status="error",
                    message=str(e)
                ))

            # Seed role permissions
            perm_errors = []
            for i, perm_sql in enumerate(RBAC_SEED_ROLE_PERMISSIONS):
                try:
                    print(f"[RBAC] Assigning permissions to role {i+1}...")
                    await conn.execute(text(perm_sql))
                    print(f"[RBAC] ✓ Permissions assigned to role {i+1}")
                except Exception as e:
                    print(f"[RBAC] ✗ Error assigning permissions to role {i+1}: {e}")
                    perm_errors.append(f"Role {i}: {str(e)}")
                    results.append(TableInfo(
                        name=f"rbac_role_permissions_{i}",
                        status="error",
                        message=str(e)
                    ))

            if not perm_errors:
                results.append(TableInfo(
                    name="rbac_role_permissions_seed",
                    status="created",
                    message="Role permissions assigned"
                ))
            else:
                results.append(TableInfo(
                    name="rbac_role_permissions_seed",
                    status="error",
                    message=f"Failed to assign some permissions: {', '.join(perm_errors)}"
                ))

        await engine.dispose()

    except Exception as e:
        results.append(TableInfo(
            name="rbac_seed",
            status="error",
            message=f"Failed to seed RBAC data: {str(e)}"
        ))

    return results


class RBACMigrationRequest(BaseModel):
    """Request to run RBAC migration for a tenant"""
    tenant_id: str  # UUID string


class BillingPermissionsRequest(BaseModel):
    """Request to add billing permission columns to existing tenant"""
    tenant_id: Optional[str] = None  # UUID string
    database_name: Optional[str] = None  # Direct database name


class ResumeFeaturesRequest(BaseModel):
    """Request to run resume features migration for a tenant"""
    tenant_id: str  # UUID string


# Resume Features Migration SQL
RESUME_FEATURES_MIGRATION = """
-- Add new columns to resumes table for AI parsing and embedding
ALTER TABLE resumes
ADD COLUMN IF NOT EXISTS professional_summary TEXT,
ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS languages JSONB DEFAULT '[]',
ADD COLUMN IF NOT EXISTS embedding JSONB,
ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE,
ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE;

-- Rename columns if they exist with different names
DO $$
BEGIN
    -- Check if experience column exists, if not add it
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'resumes' AND column_name = 'experience') THEN
        ALTER TABLE resumes ADD COLUMN experience JSONB DEFAULT '[]';
    END IF;
END $$;

-- Create indexes for better search performance
CREATE INDEX IF NOT EXISTS idx_resumes_tenant_active ON resumes(tenant_id, is_active);
CREATE INDEX IF NOT EXISTS idx_resumes_status_new ON resumes(status);
CREATE INDEX IF NOT EXISTS idx_resumes_experience ON resumes(experience_years);
CREATE INDEX IF NOT EXISTS idx_resumes_is_latest_version ON resumes(is_latest_version);
"""

# Quick fix migration for is_latest_version column
IS_LATEST_VERSION_MIGRATION = """
-- Add is_latest_version column to resumes table
ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE;

-- Create index for better query performance
CREATE INDEX IF NOT EXISTS idx_resumes_is_latest_version ON resumes(is_latest_version);
CREATE INDEX IF NOT EXISTS idx_resumes_parent_version ON resumes(parent_resume_id, is_latest_version);
"""

# Migration for resume_score_details table
RESUME_SCORE_DETAILS_MIGRATION = """
-- Create resume_score_details table for detailed criterion-level scoring
CREATE TABLE IF NOT EXISTS resume_score_details (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resume_score_id UUID NOT NULL REFERENCES resume_scores(id) ON DELETE CASCADE,
    criterion_name VARCHAR(100) NOT NULL,
    criterion_type VARCHAR(20) NOT NULL,
    score DECIMAL(4, 2) NOT NULL,
    eligible BOOLEAN DEFAULT FALSE,
    reasoning TEXT,
    evidence JSONB DEFAULT '{}',
    skill_breakdown JSONB DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW()
);

-- Create indexes for faster queries
CREATE INDEX IF NOT EXISTS idx_resume_score_details_score_id ON resume_score_details(resume_score_id);
CREATE INDEX IF NOT EXISTS idx_resume_score_details_criterion_type ON resume_score_details(criterion_type);
"""

# Comprehensive fix-all migration (combines multiple fixes)
COMPREHENSIVE_SCHEMA_FIX = """
-- Fix 1: Add is_latest_version column to resumes
ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_latest_version BOOLEAN DEFAULT TRUE;
CREATE INDEX IF NOT EXISTS idx_resumes_is_latest_version ON resumes(is_latest_version);
CREATE INDEX IF NOT EXISTS idx_resumes_parent_version ON resumes(parent_resume_id, is_latest_version);

-- Fix 2: Create resume_score_details table
CREATE TABLE IF NOT EXISTS resume_score_details (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resume_score_id UUID NOT NULL REFERENCES resume_scores(id) ON DELETE CASCADE,
    criterion_name VARCHAR(100) NOT NULL,
    criterion_type VARCHAR(20) NOT NULL,
    score DECIMAL(4, 2) NOT NULL,
    eligible BOOLEAN DEFAULT FALSE,
    reasoning TEXT,
    evidence JSONB DEFAULT '{}',
    skill_breakdown JSONB DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_resume_score_details_score_id ON resume_score_details(resume_score_id);
CREATE INDEX IF NOT EXISTS idx_resume_score_details_criterion_type ON resume_score_details(criterion_type);
"""

AI_MATCH_MIGRATION = """
-- Create AI Talent Match Sessions table if not exists
CREATE TABLE IF NOT EXISTS ai_talent_match_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    run_by UUID NOT NULL,
    jd_id UUID REFERENCES job_descriptions(id) ON DELETE CASCADE,
    search_query TEXT,
    min_similarity DECIMAL(3,2) DEFAULT 0.5,
    max_results INTEGER DEFAULT 50,
    total_matches INTEGER DEFAULT 0,
    shortlisted INTEGER DEFAULT 0,
    rejected INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'processing',
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

-- Create AI Talent Match Results table if not exists
CREATE TABLE IF NOT EXISTS ai_talent_match_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES ai_talent_match_sessions(id) ON DELETE CASCADE,
    resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
    similarity_score DECIMAL(5,4) NOT NULL,
    ai_score DECIMAL(5,2),
    final_score DECIMAL(5,2),
    match_reasons JSONB DEFAULT '[]',
    concerns JSONB DEFAULT '[]',
    recommendation TEXT,
    candidate_name VARCHAR(255),
    candidate_title VARCHAR(255),
    candidate_skills JSONB,
    experience_years DECIMAL(4,1),
    rank INTEGER,
    status VARCHAR(20) DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(session_id, resume_id)
);

-- Create indexes for AI match tables
CREATE INDEX IF NOT EXISTS idx_match_sessions_tenant ON ai_talent_match_sessions(tenant_id);
CREATE INDEX IF NOT EXISTS idx_match_sessions_jd ON ai_talent_match_sessions(jd_id);
CREATE INDEX IF NOT EXISTS idx_match_sessions_status ON ai_talent_match_sessions(status);
CREATE INDEX IF NOT EXISTS idx_match_results_session ON ai_talent_match_results(session_id);
CREATE INDEX IF NOT EXISTS idx_match_results_resume ON ai_talent_match_results(resume_id);
CREATE INDEX IF NOT EXISTS idx_match_results_status ON ai_talent_match_results(status);
"""


@router.post("/resume-features", response_model=MigrationResponse)
async def run_resume_features_migration(
    request: ResumeFeaturesRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run resume features migration for an existing tenant.
    Adds new columns for AI parsing and vector embedding support.

    This adds:
    - professional_summary, technical_skills, soft_skills columns
    - embedding column for vector search
    - is_valid_resume flag
    - AI Talent Match tables

    Example: POST /api/v1/migrations/resume-features
    Body: {"tenant_id": "f8b26d56-d347-4c2c-a114-2f47a3b73a63"}
    """
    # Lookup database_name from tenant_id
    result = await db.execute(
        text("SELECT database_name FROM tenants WHERE id = :id"),
        {"id": UUID(request.tenant_id)}
    )
    row = result.fetchone()

    if not row or not row[0]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found or database not configured"
        )

    database_name = row[0]
    all_results = []

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Run resume features migration
            try:
                await conn.execute(text(RESUME_FEATURES_MIGRATION))
                all_results.append(TableInfo(
                    name="resume_columns",
                    status="created",
                    message="Added professional_summary, technical_skills, soft_skills, embedding, is_valid_resume columns"
                ))
            except Exception as e:
                all_results.append(TableInfo(
                    name="resume_columns",
                    status="error",
                    message=str(e)
                ))

            # Run AI match tables migration
            try:
                await conn.execute(text(AI_MATCH_MIGRATION))
                all_results.append(TableInfo(
                    name="ai_talent_match_tables",
                    status="created",
                    message="Created ai_talent_match_sessions and ai_talent_match_results tables"
                ))
            except Exception as e:
                all_results.append(TableInfo(
                    name="ai_talent_match_tables",
                    status="error",
                    message=str(e)
                ))

        await engine.dispose()

    except Exception as e:
        all_results.append(TableInfo(
            name="connection",
            status="error",
            message=f"Failed to connect to database: {str(e)}"
        ))

    errors = [t for t in all_results if t.status == "error"]
    success = len(errors) == 0

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=all_results,
        message="Resume features migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


@router.get("/debug/tenant/{tenant_id}")
async def debug_tenant_password(
    tenant_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Debug endpoint to check tenant password status"""
    result = await db.execute(
        text("SELECT id, admin_email, password, name FROM tenants WHERE id = :id"),
        {"id": UUID(tenant_id)}
    )
    row = result.fetchone()
    if not row:
        return {"error": "Tenant not found"}

    password = row[2]
    return {
        "tenant_id": str(row[0]),
        "admin_email": row[1],
        "name": row[3],
        "password_exists": password is not None,
        "password_length": len(password) if password else 0,
        "password_is_hashed": password.startswith('$2') if password else False,
        "password_preview": password[:20] + "..." if password and len(password) > 20 else password,
    }


@router.get("/debug/tenant-by-email/{email}")
async def debug_tenant_by_email(
    email: str,
    db: AsyncSession = Depends(get_db),
):
    """Debug endpoint to find tenant by admin email"""
    result = await db.execute(
        text("SELECT id, admin_email, password, name FROM tenants WHERE admin_email = :email"),
        {"email": email}
    )
    row = result.fetchone()
    if not row:
        return {"error": f"No tenant found with admin_email: {email}"}

    password = row[2]
    return {
        "tenant_id": str(row[0]),
        "admin_email": row[1],
        "name": row[3],
        "password_exists": password is not None,
        "password_length": len(password) if password else 0,
        "password_is_hashed": password.startswith('$2') if password else False,
        "password_preview": password[:20] + "..." if password and len(password) > 20 else password,
    }


class UpdateTenantAdminRequest(BaseModel):
    """Request to update tenant admin credentials"""
    tenant_id: str
    new_email: str
    new_password: str
    new_name: Optional[str] = None


@router.post("/debug/update-tenant-admin")
async def update_tenant_admin(
    request: UpdateTenantAdminRequest,
    db: AsyncSession = Depends(get_db),
):
    """Update tenant admin email and password"""
    import bcrypt

    # Hash the new password
    password_hash = bcrypt.hashpw(request.new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    # Update tenant
    if request.new_name:
        await db.execute(
            text("""
                UPDATE tenants
                SET admin_email = :email, password = :password, admin_name = :name, updated_at = CURRENT_TIMESTAMP
                WHERE id = :id
            """),
            {"id": UUID(request.tenant_id), "email": request.new_email, "password": password_hash, "name": request.new_name}
        )
    else:
        await db.execute(
            text("""
                UPDATE tenants
                SET admin_email = :email, password = :password, updated_at = CURRENT_TIMESTAMP
                WHERE id = :id
            """),
            {"id": UUID(request.tenant_id), "email": request.new_email, "password": password_hash}
        )
    await db.commit()

    return {"success": True, "message": f"Tenant admin updated to {request.new_email}"}


@router.get("/debug/tenant-user/{email}")
async def debug_tenant_user_by_email(
    email: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Debug endpoint to check user password status in tenant database.
    Looks up tenant by admin_email, then checks users table in tenant DB.
    """
    # Find tenant by admin_email
    result = await db.execute(
        text("SELECT id, database_name, schema_name, admin_email, name FROM tenants WHERE admin_email = :email"),
        {"email": email}
    )
    row = result.fetchone()
    if not row:
        return {"error": f"No tenant found with admin_email: {email}"}

    tenant_id, database_name, schema_name, admin_email, tenant_name = row

    if not database_name:
        return {"error": "Tenant has no database configured", "tenant_name": tenant_name}

    # Query users table in tenant database
    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.connect() as conn:
            # Set search_path if schema specified
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Check for user
            user_result = await conn.execute(
                text("SELECT id, email, password, password_hash, full_name, role FROM users WHERE email = :email LIMIT 1"),
                {"email": email}
            )
            user_row = user_result.fetchone()

        await engine.dispose()

        if not user_row:
            return {
                "error": f"User not found in tenant database",
                "tenant_name": tenant_name,
                "database_name": database_name,
                "schema_name": schema_name,
            }

        user_id, user_email, password, password_hash, full_name, role = user_row
        stored_pwd = password_hash or password

        return {
            "tenant_name": tenant_name,
            "database_name": database_name,
            "schema_name": schema_name,
            "user": {
                "id": str(user_id),
                "email": user_email,
                "full_name": full_name,
                "role": role,
                "has_password": password is not None,
                "has_password_hash": password_hash is not None,
                "password_is_bcrypt": stored_pwd.startswith('$2') if stored_pwd else False,
                "password_length": len(stored_pwd) if stored_pwd else 0,
                "password_preview": stored_pwd[:20] + "..." if stored_pwd and len(stored_pwd) > 20 else stored_pwd,
            }
        }

    except Exception as e:
        return {"error": f"Failed to query tenant database: {str(e)}"}


class ResetTenantUserPasswordRequest(BaseModel):
    """Request to reset user password in tenant database"""
    email: str  # User email (also used to find tenant)
    new_password: str


@router.post("/debug/reset-tenant-user-password")
async def reset_tenant_user_password(
    request: ResetTenantUserPasswordRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Reset user password in tenant database.
    Finds tenant by admin_email, then updates password in users table.
    """
    import bcrypt

    # Find tenant by admin_email
    result = await db.execute(
        text("SELECT id, database_name, schema_name, name FROM tenants WHERE admin_email = :email"),
        {"email": request.email}
    )
    row = result.fetchone()
    if not row:
        return {"error": f"No tenant found with admin_email: {request.email}"}

    tenant_id, database_name, schema_name, tenant_name = row

    if not database_name:
        return {"error": "Tenant has no database configured"}

    # Hash the new password
    password_hash = bcrypt.hashpw(request.new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    # Update password in tenant database
    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Set search_path if schema specified
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Update both password columns
            await conn.execute(
                text("""
                    UPDATE users
                    SET password = :password, password_hash = :password_hash, updated_at = CURRENT_TIMESTAMP
                    WHERE email = :email
                """),
                {"email": request.email, "password": password_hash, "password_hash": password_hash}
            )

        await engine.dispose()

        return {
            "success": True,
            "message": f"Password updated for {request.email} in {database_name}.{schema_name or 'public'}",
            "tenant_name": tenant_name,
        }

    except Exception as e:
        return {"error": f"Failed to update password: {str(e)}"}


async def seed_master_data(database_name: str, schema_name: Optional[str] = None) -> List[TableInfo]:
    """Seed master data (experience, education, industry) in a tenant database"""
    results = []

    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
    engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

    # Each seed runs in its own transaction so a failure in one does not abort the others.
    seeds = [
        ("master_experience_levels_seed", MASTER_EXPERIENCE_LEVELS_SEED, "6 default experience levels seeded"),
        ("master_education_levels_seed",  MASTER_EDUCATION_LEVELS_SEED,  "7 default education levels seeded"),
        ("master_industry_types_seed",    MASTER_INDUSTRY_TYPES_SEED,    "39 default industry types seeded"),
    ]

    for seed_name, seed_sql, success_msg in seeds:
        try:
            async with engine.begin() as conn:
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                await conn.execute(text(seed_sql))
            results.append(TableInfo(name=seed_name, status="created", message=success_msg))
        except Exception as e:
            results.append(TableInfo(name=seed_name, status="error", message=str(e)))

    await engine.dispose()
    return results


class MasterDataMigrationRequest(BaseModel):
    """Request to run master data migration for a tenant"""
    tenant_id: str  # UUID string


@router.post("/master-data", response_model=MigrationResponse)
async def run_master_data_migration(
    request: MasterDataMigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run master data migration for an existing tenant.
    Creates master data tables and seeds default values.

    Use this for existing tenants that were created before master data tables were added.

    Example: POST /api/v1/migrations/master-data
    Body: {"tenant_id": "f8b26d56-d347-4c2c-a114-2f47a3b73a63"}
    """
    # Lookup database_name and schema_name from tenant_id
    result = await db.execute(
        text("SELECT database_name, schema_name FROM tenants WHERE id = :id"),
        {"id": UUID(request.tenant_id)}
    )
    row = result.fetchone()

    if not row or not row[0]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found or database not configured"
        )

    database_name = row[0]
    schema_name = row[1] if row[1] else None
    all_results = []

    # First, create master data tables if they don't exist
    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
            # Create master data tables
            for table_name in ["master_experience_levels", "master_education_levels", "master_industry_types"]:
                if table_name in MIGRATION_TABLES:
                    try:
                        await conn.execute(text(MIGRATION_TABLES[table_name]))
                        all_results.append(TableInfo(
                            name=table_name,
                            status="created",
                            message="Table created or already exists"
                        ))
                    except Exception as e:
                        all_results.append(TableInfo(
                            name=table_name,
                            status="error",
                            message=str(e)
                        ))

            # Create master data indexes
            for index_sql in MIGRATION_INDEXES:
                if "master_" in index_sql:
                    try:
                        await conn.execute(text(index_sql))
                    except Exception:
                        pass

        await engine.dispose()

    except Exception as e:
        all_results.append(TableInfo(
            name="master_data_tables",
            status="error",
            message=f"Failed to create master data tables: {str(e)}"
        ))

    # Then seed master data
    seed_results = await seed_master_data(database_name, schema_name)
    all_results.extend(seed_results)

    errors = [t for t in all_results if t.status == "error"]
    success = len(errors) == 0

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=all_results,
        message="Master data migration completed successfully" if success else f"Master data migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


@router.post("/rbac", response_model=MigrationResponse)
async def run_rbac_migration(
    request: RBACMigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run RBAC migration for an existing tenant.
    Creates RBAC tables and seeds default permissions/roles.

    Use this for existing tenants that were created before RBAC was added.

    Example: POST /api/v1/migrations/rbac
    Body: {"tenant_id": "f8b26d56-d347-4c2c-a114-2f47a3b73a63"}
    """
    # Lookup database_name and schema_name from tenant_id
    result = await db.execute(
        text("SELECT database_name, schema_name FROM tenants WHERE id = :id"),
        {"id": UUID(request.tenant_id)}
    )
    row = result.fetchone()

    if not row or not row[0]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found or database not configured"
        )

    database_name = row[0]
    schema_name = row[1] if row[1] else None
    all_results = []

    # First, create RBAC tables if they don't exist
    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
            # Create RBAC tables
            for table_name in ["permissions", "roles", "role_permissions", "user_roles", "rbac_audit_log"]:
                if table_name in MIGRATION_TABLES:
                    try:
                        await conn.execute(text(MIGRATION_TABLES[table_name]))
                        all_results.append(TableInfo(
                            name=table_name,
                            status="created",
                            message="Table created or already exists"
                        ))
                    except Exception as e:
                        all_results.append(TableInfo(
                            name=table_name,
                            status="error",
                            message=str(e)
                        ))

            # Create RBAC indexes
            for index_sql in MIGRATION_INDEXES:
                if "rbac" in index_sql or "permissions" in index_sql or "roles" in index_sql or "user_roles" in index_sql:
                    try:
                        await conn.execute(text(index_sql))
                    except Exception:
                        pass

        await engine.dispose()

    except Exception as e:
        all_results.append(TableInfo(
            name="rbac_tables",
            status="error",
            message=f"Failed to create RBAC tables: {str(e)}"
        ))

    # Then seed RBAC data
    seed_results = await seed_rbac_data(database_name, schema_name)
    all_results.extend(seed_results)

    errors = [t for t in all_results if t.status == "error"]
    success = len(errors) == 0

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=all_results,
        message="RBAC migration completed successfully" if success else f"RBAC migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


@router.post("/billing-permissions", response_model=MigrationResponse)
async def add_billing_permissions(
    request: BillingPermissionsRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Add billing permission columns to existing tenant users table.
    This migration adds the following columns to the users table:
    - can_view_billing
    - can_view_invoices
    - can_view_usage

    Use this for existing tenants that were created before billing permissions were added.

    Example: POST /api/v1/migrations/billing-permissions
    Body: {"tenant_id": "f8b26d56-d347-4c2c-a114-2f47a3b73a63"}
    Or: {"database_name": "tenant_acme"}
    """
    database_name = request.database_name

    # Lookup database_name from tenant_id if not provided
    if not database_name and request.tenant_id:
        result = await db.execute(
            text("SELECT database_name, schema_name FROM tenants WHERE id = :id"),
            {"id": UUID(request.tenant_id)}
        )
        row = result.fetchone()

        if not row or not row[0]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant not found or database not configured"
            )

        database_name = row[0]
        schema_name = row[1] if len(row) > 1 else None
    else:
        schema_name = None

    if not database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either tenant_id or database_name must be provided"
        )

    all_results = []

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Set search_path if schema_name is provided
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Check if columns already exist
            column_check_sql = """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'users'
                AND column_name IN ('can_view_billing', 'can_view_invoices', 'can_view_usage')
            """
            if schema_name:
                column_check_sql = f"""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = '{schema_name}'
                    AND table_name = 'users'
                    AND column_name IN ('can_view_billing', 'can_view_invoices', 'can_view_usage')
                """

            result = await conn.execute(text(column_check_sql))
            existing_columns = [row[0] for row in result.fetchall()]

            # Add missing columns
            columns_to_add = {
                'can_view_billing': 'BOOLEAN DEFAULT FALSE',
                'can_view_invoices': 'BOOLEAN DEFAULT FALSE',
                'can_view_usage': 'BOOLEAN DEFAULT FALSE',
            }

            for col_name, col_def in columns_to_add.items():
                if col_name not in existing_columns:
                    try:
                        alter_sql = f"ALTER TABLE users ADD COLUMN {col_name} {col_def}"
                        await conn.execute(text(alter_sql))
                        all_results.append(TableInfo(
                            name=f"users.{col_name}",
                            status="created",
                            message=f"Column {col_name} added successfully"
                        ))
                    except Exception as e:
                        all_results.append(TableInfo(
                            name=f"users.{col_name}",
                            status="error",
                            message=f"Failed to add column: {str(e)}"
                        ))
                else:
                    all_results.append(TableInfo(
                        name=f"users.{col_name}",
                        status="exists",
                        message=f"Column {col_name} already exists"
                    ))

        await engine.dispose()

    except Exception as e:
        all_results.append(TableInfo(
            name="billing_permissions",
            status="error",
            message=f"Failed to add billing permission columns: {str(e)}"
        ))

    errors = [t for t in all_results if t.status == "error"]
    success = len(errors) == 0

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=all_results,
        message="Billing permissions migration completed successfully" if success else f"Billing permissions migration completed with {len(errors)} errors",
        timestamp=tz_now()
    )


@router.post("/force", response_model=MigrationResponse)
async def force_migration(
    request: ApplyMigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Force-run migrations by clearing the migration cache first.
    Use this when tables are missing even though the system thinks migration is complete.

    Examples:
    - POST /api/v1/migrations/force {"tenant_id": "550e..."}
    - POST /api/v1/migrations/force {"database_name": "tenant_db", "schema_name": "tenant_xyz"}
    """
    from app.tenant_db import TenantDatabaseManager

    database_name = None
    schema_name = request.schema_name

    # Get database info from request
    if request.database_name:
        database_name = request.database_name
        # Lookup schema_name if not provided
        if not schema_name:
            try:
                result = await db.execute(
                    text("SELECT schema_name FROM tenants WHERE database_name = :database_name"),
                    {"database_name": database_name}
                )
                row = result.fetchone()
                if row and row[0]:
                    schema_name = row[0]
            except Exception as e:
                print(f"[FORCE-MIGRATION] Error looking up schema: {e}")
    elif request.tenant_id:
        try:
            result = await db.execute(
                text("SELECT database_name, schema_name FROM tenants WHERE id = :id"),
                {"id": UUID(request.tenant_id)}
            )
            row = result.fetchone()
            if row:
                database_name = row[0]
                schema_name = row[1] or schema_name
        except Exception as e:
            print(f"[FORCE-MIGRATION] Error looking up tenant: {e}")
    elif request.subdomain:
        database_name = f"tenant_{request.subdomain.replace('-', '_').lower()}"
        try:
            result = await db.execute(
                text("SELECT schema_name FROM tenants WHERE subdomain = :subdomain"),
                {"subdomain": request.subdomain.lower()}
            )
            row = result.fetchone()
            if row and row[0]:
                schema_name = row[0]
        except Exception as e:
            print(f"[FORCE-MIGRATION] Error looking up subdomain: {e}")

    if not database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide database_name, subdomain, or valid tenant_id"
        )

    # Clear the migration cache for this database/schema
    print(f"[FORCE-MIGRATION] Clearing cache for: {database_name} / {schema_name or 'public'}")
    TenantDatabaseManager.clear_migration_cache(database_name=database_name, schema_name=schema_name)

    # Now run the migration
    print(f"[FORCE-MIGRATION] Running migration for: {database_name} / {schema_name or 'public'}")

    # Delegate to apply_migrations_to_database
    return await apply_migrations_to_database(request, db)


@router.post("/apply-all")
async def apply_migrations_to_all_tenants(
    db: AsyncSession = Depends(get_db),
):
    """
    Apply migrations to ALL tenant databases/schemas.
    This is useful when new columns/tables are added and need to be applied to all existing tenants.

    POST /api/v1/migrations/apply-all
    """
    from app.tenant_db import TenantDatabaseManager
    import asyncpg

    # Get all tenants
    result = await db.execute(
        text("SELECT id, name, database_name, schema_name, isolation_type FROM tenants WHERE status != 'deleted'")
    )
    tenants = result.fetchall()

    if not tenants:
        return {"success": True, "message": "No tenants found", "results": []}

    results = []

    # All job_descriptions columns
    JD_COLUMNS = [
        ("tenant_id", "UUID"),
        ("must_have_comments", "JSONB DEFAULT '[]'"),
        ("nice_to_have_comments", "JSONB DEFAULT '[]'"),
        ("creation_method", "VARCHAR(50) DEFAULT 'manual'"),
        ("creation_stage", "VARCHAR(20) DEFAULT 'create'"),
        ("coding_required", "BOOLEAN DEFAULT FALSE"),
        ("supported_languages", "JSONB DEFAULT '[]'"),
        ("allow_overqualified", "BOOLEAN DEFAULT TRUE"),
        ("compensation_type", "VARCHAR(20)"),
        ("assessment_guidance", "TEXT"),
        ("internal_comments", "TEXT"),
        ("domain_keywords", "JSONB DEFAULT '[]'"),
        ("job_level", "VARCHAR(50)"),
        ("industry_type", "VARCHAR(100)"),
    ]

    # All assessments columns
    ASSESSMENT_COLUMNS = [
        ("tenant_id", "UUID"),
        ("jd_id", "UUID"),
        ("hr_enabled", "BOOLEAN DEFAULT TRUE"),
        ("hr_percentage", "INTEGER DEFAULT 0"),
        ("hr_topics", "JSONB DEFAULT '[]'"),
        ("technical_enabled", "BOOLEAN DEFAULT TRUE"),
        ("technical_percentage", "INTEGER DEFAULT 0"),
        ("technical_topics", "JSONB DEFAULT '[]'"),
        ("coding_enabled", "BOOLEAN DEFAULT FALSE"),
        ("coding_percentage", "INTEGER DEFAULT 0"),
        ("coding_topics", "JSONB DEFAULT '[]'"),
        ("coding_languages", "JSONB DEFAULT '[]'"),
        ("published_at", "TIMESTAMP"),
    ]

    # Group by database
    db_schemas = {}
    for t in tenants:
        db_name = t[2]  # database_name
        if db_name not in db_schemas:
            db_schemas[db_name] = []
        db_schemas[db_name].append({
            "id": str(t[0]),
            "name": t[1],
            "schema_name": t[3],
            "isolation_type": t[4]
        })

    for db_name, schemas in db_schemas.items():
        try:
            conn = await asyncpg.connect(
                host=settings.DATABASE_HOST,
                port=settings.DATABASE_PORT,
                user=settings.DATABASE_USER,
                password=settings.DATABASE_PASSWORD,
                database=db_name
            )

            for tenant in schemas:
                schema_name = tenant["schema_name"]
                tenant_result = {"tenant": tenant["name"], "schema": schema_name, "status": "success", "errors": []}

                try:
                    # Job descriptions columns
                    for col_name, col_def in JD_COLUMNS:
                        try:
                            await conn.execute(f'''
                                ALTER TABLE "{schema_name}".job_descriptions
                                ADD COLUMN IF NOT EXISTS {col_name} {col_def}
                            ''')
                        except Exception as e:
                            if "does not exist" not in str(e):
                                tenant_result["errors"].append(f"jd.{col_name}: {str(e)[:50]}")

                    # Assessments columns
                    for col_name, col_def in ASSESSMENT_COLUMNS:
                        try:
                            await conn.execute(f'''
                                ALTER TABLE "{schema_name}".assessments
                                ADD COLUMN IF NOT EXISTS {col_name} {col_def}
                            ''')
                        except Exception as e:
                            if "does not exist" not in str(e):
                                tenant_result["errors"].append(f"assessments.{col_name}: {str(e)[:50]}")

                    # JD Locations columns
                    JD_LOCATIONS_COLUMNS = [
                        ("radius_km", "INTEGER"),
                        ("is_required", "BOOLEAN DEFAULT FALSE"),
                    ]
                    for col_name, col_def in JD_LOCATIONS_COLUMNS:
                        try:
                            await conn.execute(f'''
                                ALTER TABLE "{schema_name}".jd_locations
                                ADD COLUMN IF NOT EXISTS {col_name} {col_def}
                            ''')
                        except Exception as e:
                            if "does not exist" not in str(e):
                                tenant_result["errors"].append(f"jd_locations.{col_name}: {str(e)[:50]}")

                    # Resume upload attempts table
                    try:
                        await conn.execute(f'''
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
                        ''')
                    except Exception as e:
                        tenant_result["errors"].append(f"resume_upload_attempts: {str(e)[:50]}")

                    if tenant_result["errors"]:
                        tenant_result["status"] = "partial"

                except Exception as e:
                    tenant_result["status"] = "error"
                    tenant_result["errors"].append(str(e)[:100])

                results.append(tenant_result)

            await conn.close()

            # Clear migration cache for this database
            TenantDatabaseManager.clear_migration_cache(database_name=db_name)

        except Exception as e:
            results.append({"database": db_name, "status": "error", "errors": [str(e)[:100]]})

    success_count = len([r for r in results if r.get("status") == "success"])
    error_count = len([r for r in results if r.get("status") == "error"])

    return {
        "success": error_count == 0,
        "message": f"Migrated {success_count} tenants, {error_count} errors",
        "total_tenants": len(tenants),
        "results": results
    }


# ============================================================
# QUICK FIX MIGRATION: is_latest_version column
# ============================================================

@router.post("/fix-is-latest-version")
async def fix_is_latest_version_column(
    request: ResumeFeaturesRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Quick fix migration to add is_latest_version column to resumes table.
    This column is required for resume versioning functionality.

    Example: POST /api/v1/migrations/fix-is-latest-version
    Body: {"tenant_id": "66459377-e225-4e68-93ed-b9c5048c94c5"}
    """
    # Lookup tenant info
    result = await db.execute(
        text("SELECT database_name, schema_name, isolation_type FROM tenants WHERE id = :id"),
        {"id": UUID(request.tenant_id)}
    )
    row = result.fetchone()

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found"
        )

    database_name = row[0]
    schema_name = row[1]
    isolation_type = row[2]

    all_results = []

    try:
        # Connect to tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Set search path for schema-based isolation
            if isolation_type == 'SCHEMA' and schema_name:
                await conn.execute(text(f"SET search_path TO {schema_name}, public"))

            # Run the migration
            try:
                await conn.execute(text(IS_LATEST_VERSION_MIGRATION))
                all_results.append(TableInfo(
                    name="is_latest_version_column",
                    status="created",
                    message="Added is_latest_version column and indexes to resumes table"
                ))
            except Exception as e:
                all_results.append(TableInfo(
                    name="is_latest_version_column",
                    status="error",
                    message=str(e)
                ))

        await engine.dispose()

    except Exception as e:
        all_results.append(TableInfo(
            name="connection",
            status="error",
            message=f"Failed to connect to database: {str(e)}"
        ))

    errors = [t for t in all_results if t.status == "error"]
    success = len(errors) == 0

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=all_results,
        message="is_latest_version migration completed successfully" if success else f"Migration failed: {errors[0].message if errors else 'Unknown error'}",
        timestamp=tz_now()
    )


@router.post("/fix-is-latest-version-all")
async def fix_is_latest_version_all_tenants(
    db: AsyncSession = Depends(get_db),
):
    """
    Apply is_latest_version migration to ALL tenants.
    Use this to fix the column across all tenant databases.

    Example: POST /api/v1/migrations/fix-is-latest-version-all
    """
    # Get all tenants (without is_active filter as column may not exist)
    result = await db.execute(
        text("SELECT id, database_name, schema_name, isolation_type, name FROM tenants")
    )
    tenants = result.fetchall()

    if not tenants:
        return {"success": True, "message": "No active tenants found", "results": []}

    results = []

    for tenant in tenants:
        tenant_id, database_name, schema_name, isolation_type, tenant_name = tenant

        try:
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

            async with engine.begin() as conn:
                # Set search path for schema-based isolation
                if isolation_type == 'SCHEMA' and schema_name:
                    await conn.execute(text(f"SET search_path TO {schema_name}, public"))

                # Run the migration
                await conn.execute(text(IS_LATEST_VERSION_MIGRATION))

            await engine.dispose()
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "success"
            })

        except Exception as e:
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "error",
                "error": str(e)[:200]
            })

    success_count = len([r for r in results if r.get("status") == "success"])
    error_count = len([r for r in results if r.get("status") == "error"])

    return {
        "success": error_count == 0,
        "message": f"Applied migration to {success_count} tenants, {error_count} errors",
        "total_tenants": len(tenants),
        "results": results
    }


@router.post("/fix-schema-all")
async def fix_all_schema_issues(
    request: MigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Apply comprehensive schema fixes to a tenant database.
    Fixes: is_latest_version column, resume_score_details table, and other common issues.

    Example: POST /api/v1/migrations/fix-schema-all
    Body: {"tenant_id": "66459377-e225-4e68-93ed-b9c5048c94c5"}
    """
    all_results = []

    if not request.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tenant_id is required"
        )

    # Get tenant info
    result = await db.execute(
        text("SELECT id, database_name, schema_name, isolation_type, name FROM tenants WHERE id = :tid"),
        {"tid": request.tenant_id}
    )
    tenant = result.fetchone()

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant not found: {request.tenant_id}"
        )

    tenant_id, database_name, schema_name, isolation_type, tenant_name = tenant

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Set search path for schema-based isolation
            if isolation_type == 'SCHEMA' and schema_name:
                await conn.execute(text(f"SET search_path TO {schema_name}, public"))

            # Run comprehensive schema fix
            try:
                await conn.execute(text(COMPREHENSIVE_SCHEMA_FIX))
                all_results.append(TableInfo(
                    name="comprehensive_schema_fix",
                    status="created",
                    message="Applied all schema fixes (is_latest_version, resume_score_details)"
                ))
            except Exception as e:
                all_results.append(TableInfo(
                    name="comprehensive_schema_fix",
                    status="error",
                    message=str(e)[:200]
                ))

        await engine.dispose()

    except Exception as e:
        all_results.append(TableInfo(
            name="connection",
            status="error",
            message=f"Failed to connect to database: {str(e)}"
        ))

    success_count = len([r for r in all_results if r.status == "created"])
    error_count = len([r for r in all_results if r.status == "error"])

    return MigrationResponse(
        success=error_count == 0,
        database_name=database_name or "unknown",
        tables=all_results,
        message=f"Schema fix completed: {success_count} successful, {error_count} errors",
        timestamp=tz_now()
    )


@router.post("/fix-schema-all-tenants")
async def fix_all_schema_issues_all_tenants(
    db: AsyncSession = Depends(get_db),
):
    """
    Apply comprehensive schema fixes to ALL tenant databases.
    Fixes: is_latest_version column, resume_score_details table, and other common issues.

    Example: POST /api/v1/migrations/fix-schema-all-tenants
    """
    # Get all tenants (without is_active filter as column may not exist)
    result = await db.execute(
        text("SELECT id, database_name, schema_name, isolation_type, name FROM tenants")
    )
    tenants = result.fetchall()

    if not tenants:
        return {"success": True, "message": "No active tenants found", "results": []}

    results = []

    for tenant in tenants:
        tenant_id, database_name, schema_name, isolation_type, tenant_name = tenant

        try:
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

            async with engine.begin() as conn:
                # Set search path for schema-based isolation
                if isolation_type == 'SCHEMA' and schema_name:
                    await conn.execute(text(f"SET search_path TO {schema_name}, public"))

                # Run comprehensive schema fix
                await conn.execute(text(COMPREHENSIVE_SCHEMA_FIX))

            await engine.dispose()
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "success",
                "fixes_applied": ["is_latest_version", "resume_score_details"]
            })

        except Exception as e:
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "error",
                "error": str(e)[:200]
            })

    success_count = len([r for r in results if r.get("status") == "success"])
    error_count = len([r for r in results if r.get("status") == "error"])

    return {
        "success": error_count == 0,
        "message": f"Applied schema fixes to {success_count} tenants, {error_count} errors",
        "total_tenants": len(tenants),
        "results": results
    }


# SQL statements for creating scoring batch tables (separate statements for asyncpg)
SCORING_BATCH_TABLE_STATEMENTS = [
    # Scoring Batches Table
    """CREATE TABLE IF NOT EXISTS scoring_batches (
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
    )""",
    # Scoring Batch Items Table
    """CREATE TABLE IF NOT EXISTS scoring_batch_items (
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
    )""",
    # Indexes
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_tenant_id ON scoring_batches(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_jd_id ON scoring_batches(jd_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_status ON scoring_batches(status)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batches_created_at ON scoring_batches(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_batch_id ON scoring_batch_items(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_resume_id ON scoring_batch_items(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_scoring_batch_items_status ON scoring_batch_items(status)",
]


@router.post("/add-scoring-batch-tables")
async def add_scoring_batch_tables_all_tenants(
    db: AsyncSession = Depends(get_db),
):
    """
    Add scoring_batches and scoring_batch_items tables to ALL tenant databases.
    This is needed for Celery-based async bulk resume scoring.

    Example: POST /api/v1/migrations/add-scoring-batch-tables
    """
    # Get all tenants
    result = await db.execute(
        text("SELECT id, database_name, schema_name, isolation_type, name FROM tenants")
    )
    tenants = result.fetchall()

    if not tenants:
        return {"success": True, "message": "No tenants found", "results": []}

    results = []

    for tenant in tenants:
        tenant_id, database_name, schema_name, isolation_type, tenant_name = tenant

        try:
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

            async with engine.begin() as conn:
                # Set search path for schema-based isolation
                if isolation_type == 'SCHEMA' and schema_name:
                    await conn.execute(text(f"SET search_path TO {schema_name}, public"))

                # Execute each statement separately (asyncpg doesn't support multiple commands)
                for stmt in SCORING_BATCH_TABLE_STATEMENTS:
                    await conn.execute(text(stmt))

            await engine.dispose()
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "success",
                "tables_created": ["scoring_batches", "scoring_batch_items"]
            })

        except Exception as e:
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "error",
                "error": str(e)[:200]
            })

    success_count = len([r for r in results if r.get("status") == "success"])
    error_count = len([r for r in results if r.get("status") == "error"])

    return {
        "success": error_count == 0,
        "message": f"Added scoring batch tables to {success_count} tenants, {error_count} errors",
        "total_tenants": len(tenants),
        "results": results
    }


# ============================================================
# AUDIT LOGS TABLE MIGRATION
# ============================================================

AUDIT_LOGS_TABLE_SQL = [
    """CREATE TABLE IF NOT EXISTS audit_logs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id UUID,
        user_id UUID REFERENCES users(id),
        action VARCHAR(100) NOT NULL,
        entity_type VARCHAR(50),
        entity_id UUID,
        details JSONB DEFAULT '{}',
        ip_address VARCHAR(50),
        user_agent TEXT,
        units_consumed INTEGER DEFAULT 0,
        unit_type VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs(tenant_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_entity ON audit_logs(entity_type, entity_id)",
]


@router.post("/add-audit-logs-table")
async def add_audit_logs_table_all_tenants(
    db: AsyncSession = Depends(get_db),
):
    """
    Add audit_logs table to ALL tenant databases/schemas.
    This is needed for the audit logging feature to work correctly.

    Example: POST /api/v1/migrations/add-audit-logs-table
    """
    # Get all active tenants
    result = await db.execute(
        text("""
            SELECT id, name, subdomain, database_name, schema_name, isolation_type
            FROM tenants
            WHERE status IN ('ACTIVE', 'TRIAL', 'PROVISIONING')
            ORDER BY created_at
        """)
    )
    tenants = result.fetchall()

    results = []

    for tenant in tenants:
        tenant_id, tenant_name, subdomain, database_name, schema_name, isolation_type = tenant

        if not database_name:
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "status": "skipped",
                "reason": "No database_name configured"
            })
            continue

        try:
            # Connect to tenant database
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                # Set search_path for schema isolation
                if isolation_type == "SCHEMA" and schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Create audit_logs table and indexes
                for sql in AUDIT_LOGS_TABLE_SQL:
                    await conn.execute(text(sql))

            await engine.dispose()

            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "success",
                "message": "audit_logs table created/verified"
            })

        except Exception as e:
            results.append({
                "tenant_id": str(tenant_id),
                "tenant_name": tenant_name,
                "database": database_name,
                "schema": schema_name,
                "status": "error",
                "error": str(e)[:200]
            })

    success_count = len([r for r in results if r.get("status") == "success"])
    error_count = len([r for r in results if r.get("status") == "error"])

    return {
        "success": error_count == 0,
        "message": f"Added audit_logs table to {success_count} tenants, {error_count} errors",
        "total_tenants": len(tenants),
        "results": results
    }


# ============================================================
# AUDIT ACTION ENUM MIGRATION
# ============================================================

# New audit action values that need to be added to the auditaction enum
# These were added for PS04, PS05, PS06, and RBAC features
NEW_AUDIT_ACTION_VALUES = [
    # Tenant Status Enforcement (PS04)
    "access_blocked_suspended",
    "access_blocked_expired",
    "access_blocked_inactive",
    # Plan Upgrade Handling (PS05)
    "plan_upgrade",
    "plan_upgrade_immediate",
    "plan_upgrade_failed",
    "resource_limits_increased",
    "upgrade_notification_sent",
    # Downgrade Read-Only Enforcement (PS06)
    "plan_downgrade",
    "read_only_mode_enabled",
    "read_only_mode_disabled",
    "action_blocked_read_only",
    "upload_blocked_read_only",
    "usage_compliance_check",
    "usage_violation_detected",
    "compliance_restored",
    "downgrade_notification_sent",
    # User Limit Enforcement (RBAC01)
    "user_limit_exceeded",
    "user_limit_approaching",
    "user_limit_notification_sent",
    "user_count_check",
    # Tenant Admin Role Configuration (RBAC02)
    "tenant_admin_assigned",
    "tenant_admin_revoked",
    "tenant_admin_role_configured",
    "last_admin_revoke_blocked",
    "feature_access_granted",
    "feature_access_revoked",
    "feature_access_blocked_plan",
    "team_created",
    "team_updated",
    "team_deleted",
    "team_members_added",
    "team_member_removed",
    "team_creation_blocked_plan",
    "unit_visibility_accessed",
    "billing_visibility_accessed",
    "role_assignment_changed",
    # Billing Manager Role (RBAC03)
    "billing_manager_assigned",
    "billing_manager_revoked",
    "billing_data_accessed",
    "invoice_viewed",
    "subscription_details_viewed",
    "usage_summary_viewed",
    "billing_operation_blocked",
    "operational_action_blocked",
    "billing_permission_granted",
    # Standard User Role (RBAC04)
    "standard_user_created",
    "standard_user_permission_granted",
    "standard_user_permission_revoked",
    "standard_user_access_denied",
    "standard_user_role_assigned",
    "feature_access_denied",
    "explicit_permission_required",
    # Viewer Role (RBAC05)
    "viewer_role_assigned",
    "viewer_role_revoked",
    "viewer_dashboard_accessed",
    "viewer_report_accessed",
    "viewer_analytics_viewed",
    "viewer_action_blocked",
    "viewer_modification_blocked",
    "viewer_download_blocked",
    "viewer_permission_expansion_blocked",
    "viewer_export_blocked",
    # User-Level Feature Permission Assignment (RBAC06)
    "feature_flag_assigned",
    "feature_flag_revoked",
    "feature_flag_bulk_update",
    "feature_flag_blocked_plan",
    "feature_flag_blocked_tenant_status",
    "feature_access_check",
    "feature_access_denied_flag",
    "feature_access_denied_plan",
    "feature_flags_viewed",
    "user_feature_permissions_updated",
    # Mandatory Permission Dependency Enforcement (RBAC07)
    "dependency_auto_enabled",
    "dependency_revoke_blocked",
    "dependency_validation_failed",
    "dependency_plan_check_failed",
    "dependency_matrix_applied",
    "parent_permission_enabled",
    "dependent_permissions_enabled",
    "dependency_chain_resolved",
    # PS02: Payment flow
    "payment_order_created",
    "payment_refunded",
    # JD failures
    "jd_create_failed",
    "jd_publish_failed",
    # Resume bulk operations
    "resume_bulk_uploaded",
    # Scoring failures
    "scoring_failed",
    # Duplicate detection & resolution
    "duplicate_detected",
    "duplicate_resolved",
    "resume_batch_retried",
    "resume_batch_cancelled",
    # Failed operations
    "resume_upload_failed",
    "resume_move_failed",
    "search_failed",
    "folder_create_failed",
    "folder_update_failed",
    "folder_delete_failed",
    "quota_exhausted",
    # AI Match failures
    "ai_match_failed",
    # Assessment lifecycle
    "assessment_exit",
    "assessment_error",
    # AI Interview
    "ai_interview_create",
    "ai_interview_update",
    "ai_interview_delete",
    "ai_interview_publish",
    "ai_interview_archive",
    "ai_interview_unarchive",
    "ai_interview_clone",
    "ai_interview_invite",
    "ai_interview_start",
    "ai_interview_complete",
    "ai_interview_exit",
    "ai_interview_error",
    # Addon & Usage
    "addon_approve",
    "addon_reject",
    "seats_purchase",
    "unit_consume",
    "invoice_generated",
]


@router.post("/add-audit-action-enum-values")
async def add_audit_action_enum_values(
    db: AsyncSession = Depends(get_db),
):
    """
    Add new audit action enum values to the auditaction PostgreSQL enum type.
    This is needed for PS04, PS05, PS06 and RBAC features.

    The migration adds values IF NOT EXISTS (safe to run multiple times).
    NOTE: ALTER TYPE ... ADD VALUE cannot run inside a transaction, so we use
    autocommit mode with raw connection.

    Example: POST /api/v1/migrations/add-audit-action-enum-values
    """
    errors = []

    try:
        # First check if the enum type exists
        check_result = await db.execute(
            text("SELECT 1 FROM pg_type WHERE typname = 'auditaction'")
        )
        if not check_result.fetchone():
            return {
                "success": True,
                "message": "auditaction enum type does not exist (table uses VARCHAR)",
                "values_added": []
            }

        # Get existing enum values
        existing_result = await db.execute(
            text("SELECT enumlabel FROM pg_enum WHERE enumtypid = 'auditaction'::regtype")
        )
        existing_values = {row[0] for row in existing_result.fetchall()}

        values_to_add = [v for v in NEW_AUDIT_ACTION_VALUES if v not in existing_values]
        values_skipped = [v for v in NEW_AUDIT_ACTION_VALUES if v in existing_values]

        if not values_to_add:
            return {
                "success": True,
                "message": f"All {len(values_skipped)} audit action values already exist",
                "values_added": [],
                "values_skipped": values_skipped,
                "errors": []
            }

        # Use raw asyncpg connection for ALTER TYPE statements
        # ALTER TYPE ... ADD VALUE cannot run inside a transaction
        import asyncpg

        conn = await asyncpg.connect(
            user=settings.DATABASE_USER,
            password=settings.DATABASE_PASSWORD,
            host=settings.DATABASE_HOST,
            port=int(settings.DATABASE_PORT),
            database=settings.DATABASE_NAME
        )

        values_added = []

        try:
            for value in values_to_add:
                try:
                    # Each ALTER TYPE runs in its own implicit transaction (autocommit)
                    await conn.execute(
                        f"ALTER TYPE auditaction ADD VALUE IF NOT EXISTS '{value}'"
                    )
                    values_added.append(value)
                except Exception as e:
                    errors.append({"value": value, "status": "error", "error": str(e)[:100]})
        finally:
            await conn.close()

        return {
            "success": len(errors) == 0,
            "message": f"Added {len(values_added)} new audit action values, {len(values_skipped)} already existed",
            "values_added": values_added,
            "values_skipped": values_skipped,
            "errors": errors
        }

    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to add audit action enum values: {str(e)}",
            "error": str(e)
        }


# ============================================================
# AUDIT CATEGORY ENUM MIGRATION
# ============================================================

# New audit category values that need to be added to the auditcategory enum
# These are needed for security-related audit logging (PS04)
NEW_AUDIT_CATEGORY_VALUES = [
    "security",
    "authentication",
    "authorization",
    "data_access",
    "system",
    "compliance",
]


@router.post("/add-audit-category-enum-values")
async def add_audit_category_enum_values(
    db: AsyncSession = Depends(get_db),
):
    """
    Add new audit category enum values to the auditcategory PostgreSQL enum type.
    This is needed for PS04 security-related audit logging.

    The migration adds values IF NOT EXISTS (safe to run multiple times).
    NOTE: ALTER TYPE ... ADD VALUE cannot run inside a transaction, so we use
    autocommit mode with raw connection.

    Example: POST /api/v1/migrations/add-audit-category-enum-values
    """
    errors = []

    try:
        # First check if the enum type exists
        check_result = await db.execute(
            text("SELECT 1 FROM pg_type WHERE typname = 'auditcategory'")
        )
        if not check_result.fetchone():
            return {
                "success": True,
                "message": "auditcategory enum type does not exist (table uses VARCHAR)",
                "values_added": []
            }

        # Get existing enum values
        existing_result = await db.execute(
            text("SELECT enumlabel FROM pg_enum WHERE enumtypid = 'auditcategory'::regtype")
        )
        existing_values = {row[0] for row in existing_result.fetchall()}

        values_to_add = [v for v in NEW_AUDIT_CATEGORY_VALUES if v not in existing_values]
        values_skipped = [v for v in NEW_AUDIT_CATEGORY_VALUES if v in existing_values]

        if not values_to_add:
            return {
                "success": True,
                "message": f"All {len(values_skipped)} audit category values already exist",
                "values_added": [],
                "values_skipped": values_skipped,
                "errors": []
            }

        # Use raw asyncpg connection for ALTER TYPE statements
        # ALTER TYPE ... ADD VALUE cannot run inside a transaction
        import asyncpg

        conn = await asyncpg.connect(
            user=settings.DATABASE_USER,
            password=settings.DATABASE_PASSWORD,
            host=settings.DATABASE_HOST,
            port=int(settings.DATABASE_PORT),
            database=settings.DATABASE_NAME
        )

        values_added = []

        try:
            for value in values_to_add:
                try:
                    # Each ALTER TYPE runs in its own implicit transaction (autocommit)
                    await conn.execute(
                        f"ALTER TYPE auditcategory ADD VALUE IF NOT EXISTS '{value}'"
                    )
                    values_added.append(value)
                except Exception as e:
                    errors.append({"value": value, "status": "error", "error": str(e)[:100]})
        finally:
            await conn.close()

        return {
            "success": len(errors) == 0,
            "message": f"Added {len(values_added)} new audit category values, {len(values_skipped)} already existed",
            "values_added": values_added,
            "values_skipped": values_skipped,
            "errors": errors
        }

    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to add audit category enum values: {str(e)}",
            "error": str(e)
        }


# ============================================================
# LANDLORD DATABASE MIGRATIONS (Tenant Isolation Security)
# ============================================================

@router.post("/landlord/add-database-name-unique-constraint")
async def add_database_name_unique_constraint(
    db: AsyncSession = Depends(get_db),
):
    """
    Add unique constraint on database_name column in tenants table.

    SECURITY FIX: Ensures each tenant has a unique database_name to prevent
    cross-tenant data leakage. Multiple tenants sharing the same database_name
    would cause them to see each other's data.

    This migration:
    1. Checks for existing tenants with duplicate database_name values
    2. Adds unique constraint if no duplicates exist
    3. Creates index on database_name for performance

    Safe to run multiple times - uses IF NOT EXISTS.

    Example: POST /api/v1/migrations/landlord/add-database-name-unique-constraint
    """
    results = {
        "success": False,
        "constraint_added": False,
        "index_added": False,
        "duplicates_found": [],
        "message": "",
    }

    try:
        # Step 1: Check for existing duplicates
        duplicate_check = await db.execute(
            text("""
                SELECT database_name, COUNT(*) as count,
                       array_agg(id::text) as tenant_ids,
                       array_agg(name) as tenant_names
                FROM tenants
                WHERE database_name IS NOT NULL AND database_name != ''
                GROUP BY database_name
                HAVING COUNT(*) > 1
            """)
        )
        duplicates = duplicate_check.fetchall()

        if duplicates:
            results["duplicates_found"] = [
                {
                    "database_name": row[0],
                    "count": row[1],
                    "tenant_ids": row[2],
                    "tenant_names": row[3],
                }
                for row in duplicates
            ]
            results["message"] = (
                f"CANNOT add unique constraint: Found {len(duplicates)} database_name(s) "
                f"shared by multiple tenants. Fix these duplicates first!"
            )
            return results

        # Step 2: Check if constraint already exists
        constraint_check = await db.execute(
            text("""
                SELECT 1 FROM pg_constraint
                WHERE conname = 'uq_tenants_database_name'
                AND conrelid = 'tenants'::regclass
            """)
        )
        constraint_exists = constraint_check.fetchone() is not None

        if not constraint_exists:
            # Add unique constraint
            await db.execute(
                text("""
                    ALTER TABLE tenants
                    ADD CONSTRAINT uq_tenants_database_name UNIQUE (database_name)
                """)
            )
            await db.commit()
            results["constraint_added"] = True
            print("[MIGRATION] Added unique constraint uq_tenants_database_name on tenants.database_name")
        else:
            print("[MIGRATION] Unique constraint uq_tenants_database_name already exists")

        # Step 3: Check if index already exists
        index_check = await db.execute(
            text("""
                SELECT 1 FROM pg_indexes
                WHERE indexname = 'ix_tenants_database_name'
                AND tablename = 'tenants'
            """)
        )
        index_exists = index_check.fetchone() is not None

        if not index_exists:
            # Add index for performance
            await db.execute(
                text("""
                    CREATE INDEX IF NOT EXISTS ix_tenants_database_name
                    ON tenants (database_name)
                """)
            )
            await db.commit()
            results["index_added"] = True
            print("[MIGRATION] Added index ix_tenants_database_name on tenants.database_name")
        else:
            print("[MIGRATION] Index ix_tenants_database_name already exists")

        results["success"] = True
        results["message"] = (
            f"Migration completed. Constraint added: {results['constraint_added']}, "
            f"Index added: {results['index_added']}"
        )

        return results

    except Exception as e:
        print(f"[MIGRATION] Error adding database_name unique constraint: {e}")
        await db.rollback()
        results["message"] = f"Migration failed: {str(e)}"
        results["error"] = str(e)
        return results


@router.get("/landlord/check-database-name-duplicates")
async def check_database_name_duplicates(
    db: AsyncSession = Depends(get_db),
):
    """
    Check for tenants sharing the same database_name (data isolation issue).

    Use this endpoint to identify database configuration issues where multiple
    tenants point to the same database, causing cross-tenant data leakage.

    Example: GET /api/v1/migrations/landlord/check-database-name-duplicates
    """
    try:
        # Check for duplicates
        duplicate_check = await db.execute(
            text("""
                SELECT database_name, COUNT(*) as count,
                       array_agg(id::text) as tenant_ids,
                       array_agg(name) as tenant_names,
                       array_agg(subdomain) as subdomains,
                       array_agg(status) as statuses
                FROM tenants
                WHERE database_name IS NOT NULL AND database_name != ''
                GROUP BY database_name
                HAVING COUNT(*) > 1
                ORDER BY count DESC
            """)
        )
        duplicates = duplicate_check.fetchall()

        if not duplicates:
            return {
                "success": True,
                "has_duplicates": False,
                "message": "No duplicate database_name values found. Tenant isolation is intact.",
                "duplicates": []
            }

        duplicate_list = [
            {
                "database_name": row[0],
                "count": row[1],
                "tenant_ids": row[2],
                "tenant_names": row[3],
                "subdomains": row[4],
                "statuses": row[5],
            }
            for row in duplicates
        ]

        total_affected = sum(d["count"] for d in duplicate_list)

        return {
            "success": True,
            "has_duplicates": True,
            "message": (
                f"SECURITY ISSUE: Found {len(duplicate_list)} database_name(s) shared by "
                f"{total_affected} tenants. These tenants can see each other's data!"
            ),
            "duplicates": duplicate_list,
            "fix_instructions": (
                "For each duplicate, update the database_name to be unique: "
                "UPDATE tenants SET database_name = 'tenant_<subdomain>' WHERE id = '<tenant_id>'"
            )
        }

    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to check duplicates: {str(e)}",
            "error": str(e)
        }


@router.get("/landlord/check-schema-isolation")
async def check_schema_isolation(
    db: AsyncSession = Depends(get_db),
):
    """
    Check tenant isolation using database_name + schema_name combination.

    For SCHEMA-based isolation, multiple tenants can share the same database_name
    as long as each has a unique schema_name within that database.

    This endpoint checks:
    1. If tenants have unique (database_name, schema_name) combinations
    2. If any tenants are missing schema_name when using shared database

    Example: GET /api/v1/migrations/landlord/check-schema-isolation
    """
    try:
        # Check for duplicate (database_name, schema_name) combinations
        duplicate_check = await db.execute(
            text("""
                SELECT database_name, schema_name, COUNT(*) as count,
                       array_agg(id::text) as tenant_ids,
                       array_agg(name) as tenant_names,
                       array_agg(subdomain) as subdomains,
                       array_agg(isolation_type) as isolation_types
                FROM tenants
                WHERE database_name IS NOT NULL AND database_name != ''
                  AND status != 'DELETED'
                GROUP BY database_name, schema_name
                HAVING COUNT(*) > 1
                ORDER BY count DESC
            """)
        )
        duplicates = duplicate_check.fetchall()

        # Check for tenants with shared database but missing schema_name
        missing_schema_check = await db.execute(
            text("""
                SELECT t1.id, t1.name, t1.subdomain, t1.database_name, t1.schema_name, t1.isolation_type
                FROM tenants t1
                WHERE t1.database_name IN (
                    SELECT database_name FROM tenants
                    WHERE database_name IS NOT NULL
                    GROUP BY database_name HAVING COUNT(*) > 1
                )
                AND (t1.schema_name IS NULL OR t1.schema_name = '')
                AND t1.status != 'DELETED'
                ORDER BY t1.database_name, t1.name
            """)
        )
        missing_schema = missing_schema_check.fetchall()

        # Get summary of all tenants with their isolation info
        summary_check = await db.execute(
            text("""
                SELECT database_name,
                       COUNT(*) as tenant_count,
                       COUNT(DISTINCT schema_name) as unique_schemas,
                       array_agg(DISTINCT schema_name) as schemas
                FROM tenants
                WHERE database_name IS NOT NULL AND status != 'DELETED'
                GROUP BY database_name
                HAVING COUNT(*) > 1
                ORDER BY tenant_count DESC
            """)
        )
        summary = summary_check.fetchall()

        has_issues = len(duplicates) > 0 or len(missing_schema) > 0

        return {
            "success": True,
            "has_isolation_issues": has_issues,
            "message": (
                "ISOLATION ISSUE: Some tenants share the same database AND schema!"
                if duplicates else
                "WARNING: Some tenants on shared databases are missing schema_name"
                if missing_schema else
                "All tenants have proper isolation (unique database+schema combinations)"
            ),
            "duplicate_db_schema_combinations": [
                {
                    "database_name": row[0],
                    "schema_name": row[1],
                    "count": row[2],
                    "tenant_ids": row[3],
                    "tenant_names": row[4],
                    "subdomains": row[5],
                    "isolation_types": row[6],
                }
                for row in duplicates
            ],
            "tenants_missing_schema": [
                {
                    "tenant_id": str(row[0]),
                    "name": row[1],
                    "subdomain": row[2],
                    "database_name": row[3],
                    "schema_name": row[4],
                    "isolation_type": row[5],
                }
                for row in missing_schema
            ],
            "shared_database_summary": [
                {
                    "database_name": row[0],
                    "tenant_count": row[1],
                    "unique_schema_count": row[2],
                    "schemas": row[3],
                }
                for row in summary
            ],
        }

    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to check schema isolation: {str(e)}",
            "error": str(e)
        }


@router.get("/landlord/check-all-admin-users")
async def check_all_admin_users(
    db: AsyncSession = Depends(get_db),
):
    """
    Check all active tenants to see if their admin user exists in the database.
    Returns list of tenants with missing admin users.
    """
    try:
        # Get all active tenants
        tenants_result = await db.execute(
            text("""
                SELECT id, subdomain, database_name, schema_name, admin_email, admin_name, status
                FROM tenants
                WHERE status = 'ACTIVE' AND database_name IS NOT NULL
                ORDER BY created_at DESC
            """)
        )
        tenants = tenants_result.fetchall()

        results = []
        missing_admin = []

        for tenant in tenants:
            tenant_id, subdomain, database_name, schema_name, admin_email, admin_name, status = tenant

            check_result = {
                "subdomain": subdomain,
                "database_name": database_name,
                "schema_name": schema_name,
                "admin_email": admin_email,
                "admin_exists": False,
                "error": None
            }

            try:
                tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
                engine = create_async_engine(tenant_url)

                async with engine.connect() as conn:
                    if schema_name:
                        await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                    user_result = await conn.execute(
                        text("SELECT id FROM users WHERE email = :email"),
                        {"email": admin_email}
                    )
                    check_result["admin_exists"] = user_result.fetchone() is not None

                await engine.dispose()

            except Exception as e:
                check_result["error"] = str(e)[:100]

            results.append(check_result)
            if not check_result["admin_exists"]:
                missing_admin.append(check_result)

        return {
            "success": True,
            "total_tenants": len(tenants),
            "tenants_with_admin": len(tenants) - len(missing_admin),
            "tenants_missing_admin": len(missing_admin),
            "missing_admin_list": missing_admin,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/landlord/fix-all-missing-admins")
async def fix_all_missing_admin_users(
    db: AsyncSession = Depends(get_db),
):
    """
    Create missing admin users for ALL tenants that don't have one.
    """
    import json
    from uuid import uuid4

    try:
        # Get all active tenants with their password hash
        tenants_result = await db.execute(
            text("""
                SELECT id, subdomain, database_name, schema_name, admin_email, admin_name, password
                FROM tenants
                WHERE status = 'ACTIVE' AND database_name IS NOT NULL AND password IS NOT NULL
                ORDER BY created_at DESC
            """)
        )
        tenants = tenants_result.fetchall()

        fixed = []
        already_exists = []
        errors = []

        permissions = {
            'can_create_jd': True,
            'can_manage_jd': True,
            'can_upload_resumes': True,
            'can_view_resumes': True,
            'can_access_internal_db': True,
            'can_create_assessments': True,
            'can_view_analytics': True,
            'can_manage_settings': True,
            'can_manage_users': True,
            'can_view_teams': True,
            'can_create_teams': True,
            'can_update_teams': True,
            'can_delete_teams': True,
            'can_view_team_usage': True,
        }

        for tenant in tenants:
            tenant_id, subdomain, database_name, schema_name, admin_email, admin_name, password_hash = tenant

            try:
                tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
                engine = create_async_engine(tenant_url)

                async with engine.begin() as conn:
                    # Set search_path to ONLY schema (not public) for writes
                    if schema_name:
                        await conn.execute(text(f'SET search_path TO "{schema_name}"'))

                        # Create users table if not exists in schema
                        # Note: Using UUID PRIMARY KEY without default - UUID generated in Python
                        await conn.execute(text(MIGRATION_TABLES["users"]))

                    # Check if user exists
                    existing = await conn.execute(
                        text("SELECT id FROM users WHERE email = :email"),
                        {"email": admin_email}
                    )
                    if existing.fetchone():
                        already_exists.append(subdomain)
                    else:
                        # Create admin user
                        user_id = uuid4()
                        await conn.execute(
                            text("""
                                INSERT INTO users (id, email, password, password_hash, full_name, role, permissions, is_active, is_verified, created_at, updated_at)
                                VALUES (:id, :email, :password, :password_hash, :full_name, :role, :permissions, TRUE, TRUE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                            """),
                            {
                                "id": user_id,
                                "email": admin_email,
                                "password": password_hash,
                                "password_hash": password_hash,
                                "full_name": admin_name or "Admin",
                                "role": "admin",
                                "permissions": json.dumps(permissions),
                            }
                        )
                        fixed.append({"subdomain": subdomain, "email": admin_email})

                await engine.dispose()

            except Exception as e:
                errors.append({"subdomain": subdomain, "error": str(e)[:100]})

        return {
            "success": True,
            "total_checked": len(tenants),
            "already_had_admin": len(already_exists),
            "fixed": len(fixed),
            "errors": len(errors),
            "fixed_tenants": fixed,
            "error_tenants": errors,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/landlord/fix-missing-admin/{subdomain}")
async def fix_missing_admin_user(
    subdomain: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Create missing admin user in tenant's database/schema.
    Use this when a tenant was provisioned but admin user wasn't created.
    """
    import json
    from uuid import uuid4

    try:
        # Get tenant info including password hash
        tenant_result = await db.execute(
            text("""
                SELECT id, name, subdomain, database_name, schema_name,
                       admin_email, admin_name, password
                FROM tenants WHERE subdomain = :subdomain
            """),
            {"subdomain": subdomain.lower()}
        )
        tenant = tenant_result.fetchone()

        if not tenant:
            return {"success": False, "error": "Tenant not found"}

        tenant_id = tenant[0]
        database_name = tenant[3]
        schema_name = tenant[4]
        admin_email = tenant[5]
        admin_name = tenant[6]
        password_hash = tenant[7]

        if not database_name:
            return {"success": False, "error": "Tenant has no database configured"}

        if not password_hash:
            return {"success": False, "error": "Tenant has no password hash stored"}

        # Default admin permissions
        permissions = {
            'can_create_jd': True,
            'can_manage_jd': True,
            'can_upload_resumes': True,
            'can_view_resumes': True,
            'can_access_internal_db': True,
            'can_create_assessments': True,
            'can_view_analytics': True,
            'can_manage_settings': True,
            'can_manage_users': True,
            'can_view_teams': True,
            'can_create_teams': True,
            'can_update_teams': True,
            'can_delete_teams': True,
            'can_view_team_usage': True,
        }

        # Connect to tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url)

        async with engine.begin() as conn:
            # Set search_path to ONLY schema (not public) for writes
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}"'))

                # Create users table if not exists in schema
                # Note: Using UUID PRIMARY KEY without default - UUID generated in Python
                await conn.execute(text(MIGRATION_TABLES["users"]))

            # Check if user already exists
            existing = await conn.execute(
                text("SELECT id FROM users WHERE email = :email"),
                {"email": admin_email}
            )
            if existing.fetchone():
                await engine.dispose()
                return {"success": True, "message": "Admin user already exists", "created": False}

            # Create admin user
            user_id = uuid4()
            await conn.execute(
                text("""
                    INSERT INTO users (id, email, password, password_hash, full_name, role, permissions, is_active, is_verified, created_at, updated_at)
                    VALUES (:id, :email, :password, :password_hash, :full_name, :role, :permissions, TRUE, TRUE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """),
                {
                    "id": user_id,
                    "email": admin_email,
                    "password": password_hash,
                    "password_hash": password_hash,
                    "full_name": admin_name or "Admin",
                    "role": "admin",
                    "permissions": json.dumps(permissions),
                }
            )

        await engine.dispose()

        return {
            "success": True,
            "message": f"Admin user created successfully",
            "created": True,
            "user_id": str(user_id),
            "email": admin_email,
            "database": database_name,
            "schema": schema_name,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/landlord/debug-tenant/{subdomain}")
async def debug_tenant_config(
    subdomain: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Debug a tenant's configuration and check if user exists.
    """
    try:
        # Get tenant info
        tenant_result = await db.execute(
            text("""
                SELECT id, name, subdomain, database_name, schema_name,
                       isolation_type, status, admin_email, admin_name
                FROM tenants WHERE subdomain = :subdomain
            """),
            {"subdomain": subdomain.lower()}
        )
        tenant = tenant_result.fetchone()

        if not tenant:
            return {"success": False, "error": "Tenant not found"}

        tenant_info = {
            "id": str(tenant[0]),
            "name": tenant[1],
            "subdomain": tenant[2],
            "database_name": tenant[3],
            "schema_name": tenant[4],
            "isolation_type": tenant[5],
            "status": tenant[6],
            "admin_email": tenant[7],
            "admin_name": tenant[8],
        }

        # Check if schema exists and user exists
        user_check = {"exists": False, "error": None}
        schema_check = {"exists": False, "error": None}

        if tenant[3]:  # database_name
            try:
                tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant[3]}"
                engine = create_async_engine(tenant_url)

                async with engine.connect() as conn:
                    # Check if schema exists
                    if tenant[4]:  # schema_name
                        schema_result = await conn.execute(
                            text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :schema"),
                            {"schema": tenant[4]}
                        )
                        schema_check["exists"] = schema_result.fetchone() is not None

                        # Check if users table exists IN THE SCHEMA (not public)
                        if schema_check["exists"]:
                            table_check = await conn.execute(
                                text("""
                                    SELECT 1 FROM information_schema.tables
                                    WHERE table_schema = :schema AND table_name = 'users'
                                """),
                                {"schema": tenant[4]}
                            )
                            schema_check["users_table_exists"] = table_check.fetchone() is not None

                            # Set search_path to ONLY schema (not public) for accurate count
                            await conn.execute(text(f'SET search_path TO "{tenant[4]}"'))

                    # Check if admin user exists
                    try:
                        user_result = await conn.execute(
                            text("SELECT id, email, role, is_active FROM users WHERE email = :email"),
                            {"email": tenant[7]}
                        )
                        user_row = user_result.fetchone()
                        if user_row:
                            user_check["exists"] = True
                            user_check["user_id"] = str(user_row[0])
                            user_check["email"] = user_row[1]
                            user_check["role"] = user_row[2]
                            user_check["is_active"] = user_row[3]
                    except Exception as e:
                        user_check["error"] = f"Users table may not exist in schema: {str(e)[:50]}"

                    # Count total users in the schema
                    count_result = await conn.execute(text("SELECT COUNT(*) FROM users"))
                    user_check["total_users"] = count_result.scalar()

                await engine.dispose()

            except Exception as e:
                user_check["error"] = str(e)
                schema_check["error"] = str(e)

        return {
            "success": True,
            "tenant": tenant_info,
            "schema_check": schema_check,
            "user_check": user_check,
            "diagnosis": {
                "has_database": bool(tenant[3]),
                "has_schema": bool(tenant[4]),
                "schema_exists": schema_check.get("exists", False),
                "admin_user_exists": user_check.get("exists", False),
                "issue": (
                    "Schema does not exist" if tenant[4] and not schema_check.get("exists") else
                    "Admin user not found in database" if not user_check.get("exists") else
                    "No schema_name configured" if not tenant[4] and tenant[5] == "SCHEMA" else
                    None
                )
            }
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/landlord/check-all-user-counts")
async def check_all_user_counts(
    db: AsyncSession = Depends(get_db),
):
    """
    Check user counts for ALL tenants to identify data isolation issues.
    """
    try:
        # Get all active tenants
        tenants_result = await db.execute(
            text("""
                SELECT id, subdomain, database_name, schema_name
                FROM tenants
                WHERE status = 'ACTIVE' AND database_name IS NOT NULL
                ORDER BY created_at DESC
            """)
        )
        tenants = tenants_result.fetchall()

        results = []
        issues = []

        for tenant in tenants:
            tenant_id, subdomain, database_name, schema_name = tenant

            try:
                tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
                engine = create_async_engine(tenant_url)

                async with engine.connect() as conn:
                    if schema_name:
                        await conn.execute(text(f'SET search_path TO "{schema_name}"'))

                    # Count users
                    count_result = await conn.execute(text("SELECT COUNT(*) FROM users"))
                    user_count = count_result.scalar()

                    results.append({
                        "subdomain": subdomain,
                        "user_count": user_count,
                        "schema": schema_name,
                    })

                    if user_count > 1:
                        issues.append({
                            "subdomain": subdomain,
                            "user_count": user_count,
                            "expected": 1,
                            "issue": "More users than expected - possible data leakage"
                        })

                await engine.dispose()

            except Exception as e:
                results.append({
                    "subdomain": subdomain,
                    "user_count": None,
                    "error": str(e)[:50]
                })

        return {
            "success": True,
            "total_tenants": len(tenants),
            "tenants_with_issues": len(issues),
            "issues": issues,
            "all_results": results,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# ALEMBIC MIGRATION ENDPOINTS
# ============================================================

@router.post("/alembic/stamp-all-tenants")
async def alembic_stamp_all_tenants(db: AsyncSession = Depends(get_db)):
    """
    Stamp all existing tenant schemas as being at the current Alembic head.
    Use this once to initialize alembic_version for existing tenants.
    """
    from app.alembic_runner import stamp_all_existing_tenants

    try:
        results = await stamp_all_existing_tenants()
        return {
            "success": True,
            "message": "Stamping complete",
            **results
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/alembic/migrate-tenant/{subdomain}")
async def alembic_migrate_tenant(subdomain: str, db: AsyncSession = Depends(get_db)):
    """
    Run Alembic migrations for a specific tenant by subdomain.
    """
    from app.models.tenant import Tenant
    from app.alembic_runner import run_tenant_migrations
    from sqlalchemy import select
    import asyncio

    try:
        # Get the tenant
        result = await db.execute(
            select(Tenant).where(Tenant.subdomain == subdomain)
        )
        tenant = result.scalar_one_or_none()

        if not tenant:
            raise HTTPException(status_code=404, detail=f"Tenant not found: {subdomain}")

        if not tenant.database_name or not tenant.schema_name:
            raise HTTPException(
                status_code=400,
                detail=f"Tenant {subdomain} has no database/schema configured"
            )

        # Run migrations in thread pool (Alembic is synchronous)
        await asyncio.get_event_loop().run_in_executor(
            None,
            run_tenant_migrations,
            tenant.database_name,
            tenant.schema_name
        )

        return {
            "success": True,
            "subdomain": subdomain,
            "database_name": tenant.database_name,
            "schema_name": tenant.schema_name,
            "message": "Migrations complete"
        }

    except HTTPException:
        raise
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/alembic/migrate-all-tenants")
async def alembic_migrate_all_tenants():
    """
    Run Alembic migrations for ALL active tenants.
    Called at application startup or manually.
    """
    from app.alembic_runner import run_all_tenant_migrations

    try:
        results = await run_all_tenant_migrations()
        return {
            "success": True,
            "message": "All tenant migrations complete",
            **results
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/alembic/status")
async def alembic_status(db: AsyncSession = Depends(get_db)):
    """
    Get Alembic migration status for landlord and sample of tenants.
    """
    from app.models.tenant import Tenant
    from sqlalchemy import select

    try:
        # Check landlord alembic_version
        landlord_version = None
        try:
            result = await db.execute(text("SELECT version_num FROM alembic_version"))
            row = result.fetchone()
            if row:
                landlord_version = row[0]
        except Exception:
            pass

        # Get tenant count
        result = await db.execute(
            select(Tenant).where(
                Tenant.status == "ACTIVE",
                Tenant.database_name.isnot(None)
            )
        )
        tenants = result.scalars().all()

        return {
            "success": True,
            "landlord_version": landlord_version,
            "active_tenant_count": len(tenants),
            "message": "Use /alembic/migrate-all-tenants to run migrations"
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/cleanup-tenant-fk-constraints")
async def cleanup_tenant_fk_constraints(db: AsyncSession = Depends(get_db)):
    """
    One-time cleanup: Drop invalid FK constraints that reference tenants table.
    In schema-based multi-tenancy, tenant schemas don't have a tenants table,
    so these FK constraints are invalid and cause insert failures.
    """
    from app.models.tenant import Tenant
    from sqlalchemy import select

    results = {"dropped": 0, "errors": [], "schemas_processed": 0}

    # FK constraints to drop:
    # 1. Constraints referencing tenants table (doesn't exist in tenant schemas)
    # 2. created_by constraints that may reference wrong schema's users table
    fk_constraints = [
        ("job_descriptions", "job_descriptions_tenant_id_fkey"),
        ("job_descriptions", "job_descriptions_created_by_fkey"),
        ("users", "users_tenant_id_fkey"),
        ("assessments", "assessments_tenant_id_fkey"),
        ("assessments", "assessments_created_by_fkey"),
        ("assessments", "assessments_jd_id_fkey"),
        ("assessment_invitations", "assessment_invitations_tenant_id_fkey"),
        ("assessment_invitations", "assessment_invitations_invited_by_fkey"),
        ("teams", "teams_tenant_id_fkey"),
        ("team_membership_history", "team_membership_history_tenant_id_fkey"),
        ("audit_logs", "audit_logs_tenant_id_fkey"),
        ("audit_logs", "audit_logs_user_id_fkey"),
        ("tenant_agreement_logs", "tenant_agreement_logs_tenant_id_fkey"),
        ("resumes", "resumes_uploaded_by_fkey"),
    ]

    try:
        # Get all active tenants
        result = await db.execute(
            select(Tenant).where(
                Tenant.status == "ACTIVE",
                Tenant.database_name.isnot(None),
                Tenant.schema_name.isnot(None)
            )
        )
        tenants = result.scalars().all()

        for tenant in tenants:
            try:
                tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
                engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0)

                async with engine.begin() as conn:
                    for table_name, constraint_name in fk_constraints:
                        try:
                            await conn.execute(text(
                                f'ALTER TABLE IF EXISTS "{tenant.schema_name}".{table_name} '
                                f'DROP CONSTRAINT IF EXISTS {constraint_name}'
                            ))
                            results["dropped"] += 1
                        except Exception as e:
                            pass  # Constraint may not exist

                await engine.dispose()
                results["schemas_processed"] += 1

            except Exception as e:
                results["errors"].append(f"{tenant.subdomain}: {str(e)[:50]}")

        return {
            "success": True,
            "message": f"Cleanup complete: {results['dropped']} constraints dropped from {results['schemas_processed']} schemas",
            **results
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================================
# Alembic Migration Runner for New Tenants
# ============================================================================

async def run_alembic_migrations_for_tenant(
    database_name: str,
    schema_name: Optional[str] = None
) -> dict:
    """
    Run all Alembic migrations on a tenant schema.
    This applies migrations like granular permissions, RBAC updates, etc.

    Returns dict with status and message.
    """
    import subprocess
    import os

    try:
        # Set environment variables for Alembic
        env = os.environ.copy()
        env["TENANT_DATABASE"] = database_name
        if schema_name:
            env["TENANT_SCHEMA"] = schema_name

        # Change to project root (dynamically determine from this file's location)
        import pathlib
        project_root = str(pathlib.Path(__file__).resolve().parent.parent.parent)

        print(f"[ALEMBIC] Running migrations from: {project_root}")

        # Run Alembic upgrade head — use current interpreter (works in venv and system)
        import sys as _sys
        result = subprocess.run(
            [_sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=project_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60
        )

        if result.returncode == 0:
            print(f"[ALEMBIC] ✓ Applied Alembic migrations to {database_name}.{schema_name or 'public'}")
            return {
                "status": "success",
                "message": f"Applied Alembic migrations successfully",
                "output": result.stdout[-500:] if result.stdout else ""
            }
        else:
            print(f"[ALEMBIC] Error applying migrations: {result.stderr}")
            return {
                "status": "error",
                "message": f"Failed to apply Alembic migrations: {result.stderr[:200]}",
                "output": result.stderr[-500:] if result.stderr else ""
            }

    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "message": "Alembic migration timeout (60s)",
            "output": ""
        }
    except Exception as e:
        return {
            "status": "error",
            "message": f"Error running Alembic: {str(e)}",
            "output": ""
        }


# ============================================================================
# Company Settings ID Default Fix
# ============================================================================

async def fix_company_settings_default_for_tenant(
    database_name: str,
    schema_name: str,
    isolation_type: str = "SCHEMA"
) -> dict:
    """
    Fix company_settings id column DEFAULT for a single tenant schema.
    Returns status dict with result.
    """
    from app.database import TenantDatabaseManager

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=database_name,
            schema_name=schema_name,
            isolation_type=isolation_type
        ) as conn:
            # Determine schema to check
            check_schema = 'public' if isolation_type == "DATABASE" else schema_name

            # Set search_path for SCHEMA isolation
            if isolation_type == "SCHEMA":
                await conn.execute(text(f"SET search_path TO {schema_name}, public"))

            # Check if table exists
            table_exists = await conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_name = 'company_settings'
                    AND table_schema = :schema
                )
            """), {"schema": check_schema})

            if not table_exists.scalar():
                return {"status": "skipped", "reason": "table_not_found"}

            # Check current default
            default_result = await conn.execute(text("""
                SELECT column_default
                FROM information_schema.columns
                WHERE table_name = 'company_settings'
                AND column_name = 'id'
                AND table_schema = :schema
            """), {"schema": check_schema})

            current_default = default_result.scalar()

            if current_default and 'gen_random_uuid' in str(current_default):
                return {"status": "already_fixed", "default": current_default}

            # Apply fix
            await conn.execute(text("""
                ALTER TABLE company_settings
                ALTER COLUMN id SET DEFAULT gen_random_uuid()
            """))
            await conn.commit()

            return {"status": "fixed", "old_default": current_default}

    except Exception as e:
        import traceback
        return {"status": "error", "error": str(e), "traceback": traceback.format_exc()}


@router.post("/admin/fix-company-settings-default")
async def fix_company_settings_default_all_tenants(
    db: AsyncSession = Depends(get_db)
):
    """
    Apply company_settings DEFAULT fix to all tenant schemas.
    Admin only endpoint.
    """
    async with db.begin():
        result = await db.execute(text("""
            SELECT id, database_name, schema_name, isolation_type
            FROM tenants
            WHERE status = 'ACTIVE'
        """))
        tenants = result.fetchall()

    results = []
    for tenant_id, db_name, schema_name, isolation in tenants:
        migration_result = await fix_company_settings_default_for_tenant(
            database_name=db_name,
            schema_name=schema_name or "public",
            isolation_type=isolation or "SCHEMA"
        )

        results.append({
            "tenant_id": str(tenant_id),
            "database": db_name,
            "schema": schema_name,
            "result": migration_result
        })

    # Summary
    fixed = sum(1 for r in results if r["result"]["status"] == "fixed")
    already_fixed = sum(1 for r in results if r["result"]["status"] == "already_fixed")
    errors = sum(1 for r in results if r["result"]["status"] == "error")

    return {
        "status": "completed",
        "summary": {
            "total": len(results),
            "fixed": fixed,
            "already_fixed": already_fixed,
            "errors": errors
        },
        "details": results
    }


# ============================================================================
# Company Settings Seeding for Existing Tenants
# ============================================================================

@router.post("/seed-company-settings")
async def seed_company_settings_for_existing_tenants(
    tenant_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Seed company_settings for existing tenants missing it.
    Backfill operation for tenants created before seeding was added.

    Examples:
    - POST /api/v1/migrations/seed-company-settings {"tenant_id": "550e..."}  # Single tenant
    - POST /api/v1/migrations/seed-company-settings {}  # All tenants
    """
    from app.utils.company_settings_seeder import seed_company_settings
    from app.database import create_async_engine
    from app.config import settings

    results = []

    try:
        async with db.begin():
            if tenant_id:
                query = text("""
                    SELECT id, database_name, schema_name, subdomain
                    FROM tenants
                    WHERE id = :tenant_id AND status = 'ACTIVE'
                """)
                result = await db.execute(query, {"tenant_id": tenant_id})
            else:
                query = text("""
                    SELECT id, database_name, schema_name, subdomain
                    FROM tenants
                    WHERE status = 'ACTIVE'
                    ORDER BY created_at ASC
                """)
                result = await db.execute(query)

            tenants = result.fetchall()

        print(f"[SEED] Processing {len(tenants)} tenant(s)")

        for t_id, db_name, schema_name, subdomain in tenants:
            try:
                tenant_url = (
                    f"postgresql+asyncpg://{settings.DATABASE_USER}:"
                    f"{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:"
                    f"{settings.DATABASE_PORT}/{db_name}"
                )
                engine = create_async_engine(tenant_url)

                async with engine.begin() as conn:
                    if schema_name:
                        await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                    success = await seed_company_settings(
                        conn=conn,
                        tenant_id=t_id,
                        trial_days=14,
                        schema_name=schema_name
                    )

                    results.append({
                        "tenant_id": str(t_id),
                        "subdomain": subdomain,
                        "database_name": db_name,
                        "schema_name": schema_name,
                        "success": success,
                        "message": "Seeded successfully" if success else "Already exists"
                    })

                await engine.dispose()

            except Exception as e:
                results.append({
                    "tenant_id": str(t_id),
                    "subdomain": subdomain,
                    "database_name": db_name,
                    "schema_name": schema_name,
                    "success": False,
                    "message": f"Error: {str(e)}"
                })

        successful = sum(1 for r in results if r["success"])

        return {
            "success": True,
            "total": len(tenants),
            "successful": successful,
            "failed": len(tenants) - successful,
            "results": results,
            "timestamp": tz_now().isoformat()
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "timestamp": tz_now().isoformat()
        }


# ============================================================================
# Auto-Migration for Plan Changes
# ============================================================================

@router.post("/auto-migrate-on-plan-change")
async def auto_migrate_on_plan_change(
    tenant_id: str,
    new_plan_id: int,
    db: AsyncSession = Depends(get_db)
):
    """
    Automatically run migrations when a tenant's plan changes.
    This ensures the tenant has all features/schema changes for their new plan.

    Called by plan upgrade/downgrade services.

    Examples:
    - POST /api/v1/migrations/auto-migrate-on-plan-change {"tenant_id": "550e...", "new_plan_id": 2}
    """
    try:
        # Get tenant info
        result = await db.execute(
            text("""
                SELECT database_name, schema_name, isolation_type, subdomain
                FROM tenants
                WHERE id = :tenant_id AND status = 'ACTIVE'
            """),
            {"tenant_id": tenant_id}
        )
        tenant_row = result.fetchone()

        if not tenant_row:
            return {
                "success": False,
                "error": "Tenant not found or not active",
                "tenant_id": tenant_id
            }

        database_name = tenant_row[0]
        schema_name = tenant_row[1]
        isolation_type = tenant_row[2]
        subdomain = tenant_row[3]

        if not database_name:
            return {
                "success": False,
                "error": "Tenant has no database_name",
                "tenant_id": tenant_id
            }

        print(f"[AUTO-MIGRATE] Plan change detected for tenant {subdomain}: new plan {new_plan_id}")
        print(f"[AUTO-MIGRATE] Running migrations for {database_name}.{schema_name or 'public'}...")

        results = []

        # 1. Run Alembic migrations (apply any new schema changes)
        alembic_result = await run_alembic_migrations_for_tenant(database_name, schema_name)
        results.append({
            "step": "alembic_migrations",
            "status": alembic_result["status"],
            "message": alembic_result["message"]
        })

        # 2. Sync company_settings if needed
        from app.utils.company_settings_seeder import seed_company_settings
        from app.database import create_async_engine

        try:
            tenant_url = (
                f"postgresql+asyncpg://{settings.DATABASE_USER}:"
                f"{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:"
                f"{settings.DATABASE_PORT}/{database_name}"
            )
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Check if company_settings exists
                check_result = await conn.execute(
                    text("SELECT COUNT(*) FROM company_settings WHERE tenant_id = :tenant_id"),
                    {"tenant_id": tenant_id}
                )
                count = check_result.scalar()

                if count == 0:
                    # Seed company_settings if missing
                    success = await seed_company_settings(conn, UUID(tenant_id), schema_name=schema_name)
                    results.append({
                        "step": "company_settings_seed",
                        "status": "success" if success else "error",
                        "message": "Seeded company_settings" if success else "Failed to seed"
                    })
                else:
                    results.append({
                        "step": "company_settings_check",
                        "status": "skipped",
                        "message": "company_settings already exists"
                    })

            await engine.dispose()

        except Exception as e:
            results.append({
                "step": "company_settings_check",
                "status": "error",
                "message": f"Error: {str(e)}"
            })

        # 3. Fix company_settings id DEFAULT if needed
        default_fix_result = await fix_company_settings_default_for_tenant(
            database_name=database_name,
            schema_name=schema_name or "public",
            isolation_type=isolation_type or "SCHEMA"
        )
        results.append({
            "step": "company_settings_default_fix",
            "status": default_fix_result["status"],
            "message": default_fix_result.get("default", "checked")
        })

        # 4. Ensure RBAC is up-to-date
        rbac_results = await seed_rbac_data(database_name, schema_name)
        rbac_status = "success" if all(r.status != "error" for r in rbac_results) else "partial"
        results.append({
            "step": "rbac_sync",
            "status": rbac_status,
            "message": f"Synced {len(rbac_results)} RBAC components"
        })

        # Check for any errors
        has_errors = any(r["status"] == "error" for r in results)

        return {
            "success": not has_errors,
            "tenant_id": tenant_id,
            "subdomain": subdomain,
            "new_plan_id": new_plan_id,
            "migration_steps": results,
            "timestamp": tz_now().isoformat(),
            "message": "Auto-migration completed" if not has_errors else "Auto-migration completed with some errors"
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "tenant_id": tenant_id,
            "timestamp": tz_now().isoformat()
        }


@router.post("/migrate-trial-to-paid/{tenant_id}")
async def migrate_trial_to_paid(
    tenant_id: str,
    target_database: str = "talentflow_shared",
    db: AsyncSession = Depends(get_db)
):
    """
    Migrate tenant data from trial database (talentflow_trail) to paid database (talentflow_shared).

    This endpoint should be called when a tenant upgrades from trial to paid plan.
    It copies ALL data from the source schema to the target schema.

    Steps:
    1. Validate tenant exists and is in trial database
    2. Create schema in target database (if not exists)
    3. Copy all table data from source to target
    4. Update tenant.database_name to target database
    5. Log the migration in audit_logs

    Usage:
    POST /api/v1/migrations/migrate-trial-to-paid/{tenant_id}?target_database=talentflow_shared
    """
    import asyncpg

    print(f"\n{'='*60}")
    print(f"[TRIAL-TO-PAID] Starting migration for tenant {tenant_id}")
    print(f"[TRIAL-TO-PAID] Target database: {target_database}")
    print(f"{'='*60}\n")

    results = []

    try:
        # Step 1: Get tenant info from landlord database
        result = await db.execute(
            text("""
                SELECT id, subdomain, database_name, schema_name, isolation_type, status
                FROM tenants
                WHERE id = :tenant_id
            """),
            {"tenant_id": tenant_id}
        )
        tenant_row = result.fetchone()

        if not tenant_row:
            return {
                "success": False,
                "error": "Tenant not found",
                "tenant_id": tenant_id
            }

        tenant_uuid, subdomain, source_database, schema_name, isolation_type, status = tenant_row

        print(f"[TRIAL-TO-PAID] Tenant: {subdomain}")
        print(f"[TRIAL-TO-PAID] Source database: {source_database}")
        print(f"[TRIAL-TO-PAID] Schema: {schema_name}")
        print(f"[TRIAL-TO-PAID] Status: {status}")

        # Validate source is trial database
        if source_database == target_database:
            return {
                "success": False,
                "error": f"Tenant is already in {target_database}. No migration needed.",
                "tenant_id": tenant_id,
                "current_database": source_database
            }

        if not schema_name:
            return {
                "success": False,
                "error": "Tenant has no schema_name. Only SCHEMA isolation tenants can be migrated.",
                "tenant_id": tenant_id
            }

        results.append({
            "step": "validate_tenant",
            "status": "success",
            "message": f"Tenant {subdomain} validated. Migrating from {source_database} to {target_database}"
        })

        # Step 2: Connect to both databases
        source_conn = await asyncpg.connect(
            user=settings.DATABASE_USER,
            password=settings.DATABASE_PASSWORD,
            host=settings.DATABASE_HOST,
            port=int(settings.DATABASE_PORT),
            database=source_database,
        )

        target_conn = await asyncpg.connect(
            user=settings.DATABASE_USER,
            password=settings.DATABASE_PASSWORD,
            host=settings.DATABASE_HOST,
            port=int(settings.DATABASE_PORT),
            database=target_database,
        )

        try:
            # Step 3: Create schema in target database if not exists
            await target_conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
            print(f"[TRIAL-TO-PAID] Created/verified schema {schema_name} in {target_database}")
            results.append({
                "step": "create_schema",
                "status": "success",
                "message": f"Schema {schema_name} created/verified in {target_database}"
            })

            # Step 4: Get list of all tables in source schema
            tables = await source_conn.fetch("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = $1
                AND table_type = 'BASE TABLE'
                ORDER BY table_name
            """, schema_name)

            table_names = [t['table_name'] for t in tables]
            print(f"[TRIAL-TO-PAID] Found {len(table_names)} tables to migrate: {table_names}")

            # Step 5: For each table, copy structure and data
            migrated_tables = []
            for table_name in table_names:
                try:
                    # Get table DDL from source
                    # First, check if table exists in target
                    target_table_exists = await target_conn.fetchval("""
                        SELECT EXISTS (
                            SELECT FROM information_schema.tables
                            WHERE table_schema = $1 AND table_name = $2
                        )
                    """, schema_name, table_name)

                    if not target_table_exists:
                        # Get column definitions from source
                        columns = await source_conn.fetch("""
                            SELECT column_name, data_type, character_maximum_length,
                                   is_nullable, column_default, udt_name
                            FROM information_schema.columns
                            WHERE table_schema = $1 AND table_name = $2
                            ORDER BY ordinal_position
                        """, schema_name, table_name)

                        # Build CREATE TABLE statement
                        col_defs = []
                        for col in columns:
                            col_name = col['column_name']
                            data_type = col['data_type']
                            udt_name = col['udt_name']

                            # Handle special types
                            if data_type == 'USER-DEFINED':
                                # Check if it's a common type like uuid
                                if udt_name == 'uuid':
                                    data_type = 'UUID'
                                else:
                                    data_type = 'TEXT'  # Fallback for enums etc
                            elif data_type == 'ARRAY':
                                data_type = 'TEXT[]'
                            elif data_type == 'character varying':
                                max_len = col['character_maximum_length']
                                data_type = f"VARCHAR({max_len})" if max_len else "VARCHAR"

                            nullable = "NULL" if col['is_nullable'] == 'YES' else "NOT NULL"
                            default = f"DEFAULT {col['column_default']}" if col['column_default'] else ""

                            col_defs.append(f'"{col_name}" {data_type} {nullable} {default}'.strip())

                        create_sql = f'CREATE TABLE "{schema_name}"."{table_name}" ({", ".join(col_defs)})'
                        await target_conn.execute(create_sql)
                        print(f"[TRIAL-TO-PAID] Created table {table_name}")

                    # Copy data from source to target
                    # First, count rows in source
                    source_count = await source_conn.fetchval(
                        f'SELECT COUNT(*) FROM "{schema_name}"."{table_name}"'
                    )

                    if source_count > 0:
                        # Get all data from source
                        rows = await source_conn.fetch(
                            f'SELECT * FROM "{schema_name}"."{table_name}"'
                        )

                        if rows:
                            # Get column names
                            col_names = list(rows[0].keys())
                            placeholders = ", ".join([f"${i+1}" for i in range(len(col_names))])
                            col_names_str = ", ".join([f'"{c}"' for c in col_names])

                            # Clear target table first (in case of re-migration)
                            await target_conn.execute(
                                f'DELETE FROM "{schema_name}"."{table_name}"'
                            )

                            # Insert data
                            insert_sql = f'INSERT INTO "{schema_name}"."{table_name}" ({col_names_str}) VALUES ({placeholders})'

                            for row in rows:
                                values = [row[col] for col in col_names]
                                try:
                                    await target_conn.execute(insert_sql, *values)
                                except Exception as row_err:
                                    print(f"[TRIAL-TO-PAID] Warning: Failed to insert row in {table_name}: {row_err}")

                        target_count = await target_conn.fetchval(
                            f'SELECT COUNT(*) FROM "{schema_name}"."{table_name}"'
                        )
                        print(f"[TRIAL-TO-PAID] Migrated {table_name}: {source_count} -> {target_count} rows")
                        migrated_tables.append({
                            "table": table_name,
                            "source_rows": source_count,
                            "target_rows": target_count
                        })
                    else:
                        print(f"[TRIAL-TO-PAID] Table {table_name} is empty, skipping data copy")
                        migrated_tables.append({
                            "table": table_name,
                            "source_rows": 0,
                            "target_rows": 0
                        })

                except Exception as table_err:
                    print(f"[TRIAL-TO-PAID] Error migrating table {table_name}: {table_err}")
                    migrated_tables.append({
                        "table": table_name,
                        "error": str(table_err)
                    })

            results.append({
                "step": "migrate_tables",
                "status": "success",
                "message": f"Migrated {len(migrated_tables)} tables",
                "tables": migrated_tables
            })

            # Step 6: Copy indexes
            try:
                indexes = await source_conn.fetch("""
                    SELECT indexname, indexdef
                    FROM pg_indexes
                    WHERE schemaname = $1
                    AND indexname NOT LIKE '%_pkey'
                """, schema_name)

                for idx in indexes:
                    try:
                        # Modify indexdef to use target schema
                        await target_conn.execute(idx['indexdef'])
                    except Exception as idx_err:
                        if 'already exists' not in str(idx_err):
                            print(f"[TRIAL-TO-PAID] Warning: Index {idx['indexname']} error: {idx_err}")

                results.append({
                    "step": "copy_indexes",
                    "status": "success",
                    "message": f"Copied {len(indexes)} indexes"
                })
            except Exception as idx_err:
                results.append({
                    "step": "copy_indexes",
                    "status": "warning",
                    "message": f"Index copy had issues: {str(idx_err)}"
                })

        finally:
            await source_conn.close()
            await target_conn.close()

        # Step 7: Update tenant.database_name in landlord database
        await db.execute(
            text("""
                UPDATE tenants
                SET database_name = :target_database,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :tenant_id
            """),
            {"target_database": target_database, "tenant_id": tenant_id}
        )
        await db.commit()

        results.append({
            "step": "update_tenant_record",
            "status": "success",
            "message": f"Updated tenant.database_name to {target_database}"
        })

        print(f"\n{'='*60}")
        print(f"[TRIAL-TO-PAID] Migration completed successfully!")
        print(f"[TRIAL-TO-PAID] Tenant {subdomain} is now using {target_database}")
        print(f"{'='*60}\n")

        return {
            "success": True,
            "tenant_id": tenant_id,
            "subdomain": subdomain,
            "source_database": source_database,
            "target_database": target_database,
            "schema_name": schema_name,
            "migration_steps": results,
            "timestamp": tz_now().isoformat(),
            "message": f"Successfully migrated tenant from {source_database} to {target_database}"
        }

    except Exception as e:
        import traceback
        print(f"[TRIAL-TO-PAID] Error: {e}")
        print(traceback.format_exc())
        return {
            "success": False,
            "error": str(e),
            "tenant_id": tenant_id,
            "migration_steps": results,
            "timestamp": tz_now().isoformat()
        }


@router.post("/test-rbac-seeding")
async def test_rbac_seeding(
    database_name: str,
    schema_name: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Test endpoint to manually run RBAC seeding for debugging.
    
    Usage:
    POST /api/v1/migrations/test-rbac-seeding
    {
        "database_name": "tenant_testcorp",
        "schema_name": "testcorp"
    }
    """
    try:
        print(f"\n{'='*60}")
        print(f"[TEST] Starting RBAC seeding test")
        print(f"[TEST] Database: {database_name}")
        print(f"[TEST] Schema: {schema_name or 'public'}")
        print(f"{'='*60}\n")

        results = await seed_rbac_data(database_name, schema_name)

        print(f"\n{'='*60}")
        print(f"[TEST] Completed: {len(results)} components")
        print(f"{'='*60}\n")

        # Format results for API response
        formatted_results = []
        for r in results:
            formatted_results.append({
                "name": r.name,
                "status": r.status,
                "message": r.message
            })

        errors = [r for r in results if r.status == "error"]

        return {
            "success": len(errors) == 0,
            "database_name": database_name,
            "schema_name": schema_name,
            "total_components": len(results),
            "errors_count": len(errors),
            "results": formatted_results,
            "timestamp": tz_now().isoformat()
        }

    except Exception as e:
        print(f"\n[TEST] ❌ Exception: {e}")
        import traceback
        traceback.print_exc()

        return {
            "success": False,
            "error": str(e),
            "database_name": database_name,
            "schema_name": schema_name,
            "timestamp": tz_now().isoformat()
        }


@router.post("/fix-role-permission-constraint")
async def fix_role_permission_constraint_all_tenants(db: AsyncSession = Depends(get_db)):
    """
    Add UNIQUE constraint to role_permissions table for all active tenants.
    This constraint is required for ON CONFLICT clause in RBAC seeding.

    Run this ONCE to fix all existing tenant schemas.
    """
    from app.config import settings

    print("\n" + "="*60)
    print("Adding role_permissions UNIQUE constraint to all tenants")
    print("="*60 + "\n")

    # Get all active tenants
    result = await db.execute(text("""
        SELECT id, subdomain, database_name, schema_name
        FROM tenants
        WHERE status = 'ACTIVE'
        ORDER BY created_at ASC
    """))
    tenants = result.fetchall()

    print(f"Found {len(tenants)} active tenants\n")

    results = []
    for tenant_id, subdomain, db_name, schema_name in tenants:
        print(f"[MIGRATE] Processing: {subdomain} ({db_name}.{schema_name})")

        try:
            # Create engine for tenant database
            tenant_url = (
                f"postgresql+asyncpg://{settings.DATABASE_USER}:"
                f"{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:"
                f"{settings.DATABASE_PORT}/{db_name}"
            )
            from app.database import create_async_engine
            engine = create_async_engine(tenant_url, echo=False)

            async with engine.begin() as conn:
                # Set search path
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Check if table exists
                table_check = await conn.execute(text("""
                    SELECT EXISTS (
                        SELECT FROM information_schema.tables
                        WHERE table_name = 'role_permissions'
                        AND table_schema = CURRENT_SCHEMA()
                    )
                """))
                table_exists = table_check.scalar()

                if not table_exists:
                    print(f"[MIGRATE]   ⚠️  role_permissions table not found, skipping")
                    results.append({
                        "tenant_id": str(tenant_id),
                        "subdomain": subdomain,
                        "status": "skipped",
                        "reason": "table_not_found"
                    })
                    continue

                # Check if constraint already exists
                constraint_check = await conn.execute(text("""
                    SELECT EXISTS (
                        SELECT FROM pg_constraint
                        WHERE conname = 'uq_role_permission'
                        AND connamespace = (
                            SELECT oid FROM pg_namespace WHERE nspname = CURRENT_SCHEMA()
                        )
                    )
                """))
                constraint_exists = constraint_check.scalar()

                if constraint_exists:
                    print(f"[MIGRATE]   ✓ Constraint already exists")
                    results.append({
                        "tenant_id": str(tenant_id),
                        "subdomain": subdomain,
                        "status": "already_exists"
                    })
                    continue

                # Remove any duplicate rows before adding constraint
                print(f"[MIGRATE]   Removing duplicates (if any)...")
                await conn.execute(text("""
                    DELETE FROM role_permissions a USING role_permissions b
                    WHERE a.id > b.id
                    AND a.role_id = b.role_id
                    AND a.permission_id = b.permission_id
                """))

                # Add unique constraint
                print(f"[MIGRATE]   Adding UNIQUE constraint...")
                await conn.execute(text("""
                    ALTER TABLE role_permissions
                    ADD CONSTRAINT uq_role_permission
                    UNIQUE (role_id, permission_id)
                """))

                print(f"[MIGRATE]   ✅ Constraint added successfully")
                results.append({
                    "tenant_id": str(tenant_id),
                    "subdomain": subdomain,
                    "status": "added"
                })

            await engine.dispose()

        except Exception as e:
            print(f"[MIGRATE]   ❌ Error: {e}")
            results.append({
                "tenant_id": str(tenant_id),
                "subdomain": subdomain,
                "status": "error",
                "error": str(e)
            })

    # Summary
    print("\n" + "="*60)
    print("Migration Summary")
    print("="*60)

    added = sum(1 for r in results if r["status"] == "added")
    already_exists = sum(1 for r in results if r["status"] == "already_exists")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    errors = sum(1 for r in results if r["status"] == "error")

    print(f"Total tenants: {len(tenants)}")
    print(f"  ✅ Constraint added: {added}")
    print(f"  ✓  Already exists: {already_exists}")
    print(f"  ⚠️  Skipped: {skipped}")
    print(f"  ❌ Errors: {errors}")
    print("="*60 + "\n")

    return {
        "success": errors == 0,
        "total": len(tenants),
        "summary": {
            "added": added,
            "already_exists": already_exists,
            "skipped": skipped,
            "errors": errors
        },
        "results": results,
        "timestamp": tz_now().isoformat()
    }


# ============================================================
# GRANULAR PERMISSIONS MIGRATION (101 Permissions)
# Add all new granular permissions to existing tenants
# ============================================================

@router.post("/migrate-granular-permissions")
async def migrate_granular_permissions_to_all_tenants(
    main_db: AsyncSession = Depends(get_db)
):
    """
    Migrate all existing tenants to the new 100 granular permissions system.

    This migration:
    - Adds 70+ new granular permissions for all modules
    - Includes: My Resumes, Candidates, Reports, Notifications, Email Templates,
      File Management, Audit Logs, Activity Logs, API Access, Webhooks, Tags, Comments, Import/Export
    - Preserves existing permissions and role assignments
    - Uses ON CONFLICT DO NOTHING for safe re-runs

    New tenants automatically get all 100 permissions via provisioning service.
    """
    from app.models.tenant import Tenant
    from sqlalchemy import select
    
    print("\n" + "="*80)
    print("GRANULAR PERMISSIONS MIGRATION - Adding 100 Permissions to All Tenants")
    print("="*80 + "\n")
    
    # Get all active tenants
    result = await main_db.execute(
        select(Tenant).where(Tenant.status == "active")
    )
    tenants = result.scalars().all()
    
    print(f"Found {len(tenants)} active tenants to migrate\n")
    
    results = []
    
    for tenant in tenants:
        tenant_id = tenant.id
        subdomain = tenant.subdomain
        database_name = tenant.database_name
        schema_name = getattr(tenant, 'schema_name', None)
        
        print(f"[MIGRATE] Tenant: {subdomain} (ID: {tenant_id})")
        print(f"[MIGRATE]   Database: {database_name}")
        if schema_name:
            print(f"[MIGRATE]   Schema: {schema_name}")
        
        try:
            # Connect to tenant database
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)
            
            async with engine.begin() as conn:
                # Set search_path if schema-based
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                
                # Count existing permissions before migration
                count_before_result = await conn.execute(text("SELECT COUNT(*) FROM permissions"))
                count_before = count_before_result.scalar()
                
                # Insert all 100 granular permissions (ON CONFLICT DO NOTHING = safe)
                print(f"[MIGRATE]   Adding granular permissions (current: {count_before})...")
                await conn.execute(text(RBAC_SEED_PERMISSIONS))
                
                # Count permissions after migration
                count_after_result = await conn.execute(text("SELECT COUNT(*) FROM permissions"))
                count_after = count_after_result.scalar()
                
                added_count = count_after - count_before
                
                print(f"[MIGRATE]   ✅ Migration successful! Added {added_count} new permissions ({count_before} → {count_after})")
                
                # Auto-assign new permissions to admin role (admin gets all permissions)
                print(f"[MIGRATE]   Auto-assigning new permissions to admin role...")
                await conn.execute(text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    SELECT r.id, p.id FROM roles r, permissions p 
                    WHERE r.code = 'admin'
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                """))
                print(f"[MIGRATE]   ✅ Admin role updated with all permissions")
                
                results.append({
                    "tenant_id": str(tenant_id),
                    "subdomain": subdomain,
                    "database_name": database_name,
                    "schema_name": schema_name,
                    "status": "success",
                    "permissions_before": count_before,
                    "permissions_after": count_after,
                    "added": added_count
                })
            
            await engine.dispose()
            
        except Exception as e:
            print(f"[MIGRATE]   ❌ Error: {e}")
            import traceback
            traceback.print_exc()
            
            results.append({
                "tenant_id": str(tenant_id),
                "subdomain": subdomain,
                "database_name": database_name,
                "schema_name": schema_name,
                "status": "error",
                "error": str(e)
            })
    
    # Summary
    print("\n" + "="*80)
    print("Migration Summary")
    print("="*80)
    
    success = sum(1 for r in results if r["status"] == "success")
    errors = sum(1 for r in results if r["status"] == "error")
    total_added = sum(r.get("added", 0) for r in results if r["status"] == "success")
    
    print(f"Total tenants processed: {len(tenants)}")
    print(f"  ✅ Successful: {success}")
    print(f"  ❌ Errors: {errors}")
    print(f"  📊 Total new permissions added: {total_added}")
    print("="*80 + "\n")
    
    return {
        "success": errors == 0,
        "total_tenants": len(tenants),
        "summary": {
            "successful": success,
            "errors": errors,
            "total_permissions_added": total_added
        },
        "results": results,
        "timestamp": tz_now().isoformat()
    }


# ============================================================================
# Admin: Schema Validation & Repair Endpoints
# ============================================================================

class SchemaValidationResponse(BaseModel):
    """Response from schema validation endpoint."""
    is_valid: bool
    expected_count: int
    actual_count: int
    missing_tables: List[str]
    missing_columns: dict = {}
    errors: List[str] = []


class RepairResponse(BaseModel):
    """Response from tenant repair endpoint."""
    success: bool
    tenant_id: str
    steps_completed: List[str]
    steps_failed: List[str] = []
    validation_summary: Optional[dict] = None
    error: Optional[str] = None


class TenantHealthItem(BaseModel):
    """Health info for a single tenant."""
    subdomain: str
    is_valid: bool
    missing_table_count: int
    missing_tables: List[str]


class BulkHealthResponse(BaseModel):
    """Response from bulk health check endpoint."""
    total_tenants: int
    healthy: int
    unhealthy: int
    tenants: List[TenantHealthItem]


@router.post("/admin/validate-schema/{tenant_id}", response_model=SchemaValidationResponse)
async def admin_validate_schema(tenant_id: str, db: AsyncSession = Depends(get_db)):
    """
    Validate a tenant's database schema against expected SQLAlchemy models.
    Returns missing tables and columns.
    """
    from app.utils.schema_validator import validate_tenant_schema

    # Look up tenant
    result = await db.execute(
        text("SELECT database_name, schema_name, isolation_type FROM tenants WHERE id = :tid"),
        {"tid": tenant_id},
    )
    tenant = result.fetchone()
    if not tenant:
        raise HTTPException(status_code=404, detail=f"Tenant {tenant_id} not found")

    database_name, schema_name, isolation_type = tenant
    if not database_name:
        raise HTTPException(status_code=400, detail="Tenant has no database_name configured")

    effective_schema = schema_name if isolation_type == "SCHEMA" else None

    validation = await validate_tenant_schema(
        database_name=database_name,
        schema_name=effective_schema,
    )

    return SchemaValidationResponse(
        is_valid=validation.is_valid,
        expected_count=len(validation.expected_tables),
        actual_count=len(validation.actual_tables),
        missing_tables=sorted(validation.missing_tables),
        errors=validation.errors,
    )


@router.post("/admin/repair/{tenant_id}", response_model=RepairResponse)
async def admin_repair_tenant(tenant_id: str, db: AsyncSession = Depends(get_db)):
    """
    Repair a FAILED or drifted tenant by re-running migrations, seeds, and validation.
    All operations are idempotent (safe to run multiple times).
    """
    from app.services.tenant_repair import TenantRepairService

    service = TenantRepairService(db)
    result = await service.repair_tenant(tenant_id)

    return RepairResponse(
        success=result.success,
        tenant_id=result.tenant_id or tenant_id,
        steps_completed=result.steps_completed,
        steps_failed=result.steps_failed,
        validation_summary=result.validation_summary,
        error=result.error,
    )


@router.get("/admin/health", response_model=BulkHealthResponse)
async def admin_tenant_health():
    """
    Bulk health check across all ACTIVE tenants.
    Returns which tenants have complete schemas and which have missing tables.
    """
    from app.utils.schema_validator import validate_all_tenants

    results = await validate_all_tenants()

    tenant_items = []
    for subdomain, validation in results.items():
        tenant_items.append(TenantHealthItem(
            subdomain=subdomain,
            is_valid=validation.is_valid,
            missing_table_count=len(validation.missing_tables),
            missing_tables=sorted(validation.missing_tables),
        ))

    healthy = sum(1 for t in tenant_items if t.is_valid)
    unhealthy = sum(1 for t in tenant_items if not t.is_valid)

    return BulkHealthResponse(
        total_tenants=len(tenant_items),
        healthy=healthy,
        unhealthy=unhealthy,
        tenants=tenant_items,
    )


# ---------------------------------------------------------------------------
# Backfill / repair user_display_id and entity_display_id_sequences
# ---------------------------------------------------------------------------

@router.post("/admin/fix-user-display-ids")
async def fix_user_display_ids(db: AsyncSession = Depends(get_db)):
    """
    One-shot repair endpoint.

    For every tenant visible to the control-plane DB:
      1. Assign US-NNN to any user that has user_display_id = NULL, starting
         AFTER the highest US-NNN already taken by another user in that tenant
         (prevents collisions with existing IDs).
      2. Upsert entity_display_id_sequences so the counter reflects the actual
         max in use — guarantees the next user created via the API gets the
         correct next number and not a duplicate.

    Safe to run multiple times (idempotent).
    """
    from app.database import create_async_engine as _cae
    from app.config import settings as _s

    summary: list[dict] = []

    # Load all tenants from the control-plane DB
    result = await db.execute(text("""
        SELECT id, name, subdomain, database_name, schema_name
        FROM   tenants
        WHERE  status NOT IN ('DELETED')
          AND  database_name IS NOT NULL
        ORDER  BY created_at ASC
    """))
    tenants = result.fetchall()

    for row in tenants:
        tenant_id   = str(row[0])
        tenant_name = row[1]
        subdomain   = row[2]
        db_name     = row[3]
        schema_name = row[4] or "public"

        entry = {
            "tenant": subdomain,
            "users_fixed": 0,
            "sequence_synced": False,
            "error": None,
        }

        try:
            tenant_url = (
                f"postgresql+asyncpg://{_s.DATABASE_USER}:{_s.DATABASE_PASSWORD}"
                f"@{_s.DATABASE_HOST}:{_s.DATABASE_PORT}/{db_name}"
            )
            engine = _cae(tenant_url)

            async with engine.begin() as conn:
                if schema_name and schema_name.lower() != "public":
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # --- Step 1: assign US-NNN to NULL users ---
                # COALESCE tenant_id to the known tenant UUID so rows where
                # tenant_id is NULL (old provisioning) are handled correctly.
                upd = await conn.execute(text("""
                    WITH existing_max AS (
                        SELECT COALESCE(tenant_id, CAST(:tid AS uuid)) AS tid,
                               COALESCE(
                                   MAX(CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER)),
                                   0
                               ) AS max_seq
                        FROM   users
                        WHERE  user_display_id ~ '^US-[0-9]+$'
                        GROUP  BY COALESCE(tenant_id, CAST(:tid AS uuid))
                    ),
                    nulls_ranked AS (
                        SELECT u.id,
                               ROW_NUMBER() OVER (
                                   ORDER BY u.created_at ASC, u.id ASC
                               ) AS row_num
                        FROM   users u
                        WHERE  u.user_display_id IS NULL
                    )
                    UPDATE users u
                    SET    user_display_id = 'US-' || LPAD(
                               (COALESCE(em.max_seq, 0) + nr.row_num)::text, 3, '0'
                           )
                    FROM   nulls_ranked nr
                    LEFT   JOIN existing_max em ON TRUE
                    WHERE  u.id = nr.id
                """), {"tid": tenant_id})
                entry["users_fixed"] = upd.rowcount

                # --- Step 2: ensure sequences table exists ---
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS entity_display_id_sequences (
                        tenant_id UUID        NOT NULL,
                        prefix    VARCHAR(20) NOT NULL,
                        last_seq  INTEGER     NOT NULL DEFAULT 1,
                        PRIMARY KEY (tenant_id, prefix)
                    )
                """))

                # --- Step 3: sync sequences to actual max ---
                # Use the known tenant_id for any rows where tenant_id is NULL.
                sync = await conn.execute(text("""
                    INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
                    SELECT CAST(:tid AS uuid),
                           'US',
                           MAX(CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER))
                    FROM   users
                    WHERE  user_display_id ~ '^US-[0-9]+$'
                    HAVING MAX(CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER)) IS NOT NULL
                    ON CONFLICT (tenant_id, prefix) DO UPDATE
                        SET last_seq = GREATEST(
                                entity_display_id_sequences.last_seq,
                                EXCLUDED.last_seq
                            )
                """), {"tid": tenant_id})
                entry["sequence_synced"] = sync.rowcount > 0

            await engine.dispose()

        except Exception as exc:
            entry["error"] = str(exc)

        summary.append(entry)

    fixed_tenants  = sum(1 for e in summary if e["users_fixed"] > 0)
    synced_tenants = sum(1 for e in summary if e["sequence_synced"])
    errored        = sum(1 for e in summary if e["error"])

    return {
        "total_tenants":   len(summary),
        "tenants_with_users_fixed": fixed_tenants,
        "tenants_with_sequences_synced": synced_tenants,
        "tenants_errored": errored,
        "details": summary,
    }
