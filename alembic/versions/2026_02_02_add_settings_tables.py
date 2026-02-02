"""Add settings tables for user preferences, API keys, and integrations

Revision ID: add_settings_tables
Revises: add_is_active_user_roles
Create Date: 2026-02-02

This migration creates tables for:
- user_settings: User-specific preferences (notifications, workflow, privacy, appearance)
- api_keys: API key management for tenant access
- integrations: Third-party integration configurations
- Adds branding columns to company_settings
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'add_settings_tables'
down_revision: Union[str, None] = 'add_is_active_user_roles'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Use raw SQL with IF NOT EXISTS for all tables since they may have been created dynamically by routers

    # ========================================================================
    # Create user_settings table
    # ========================================================================
    op.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL UNIQUE,

            -- Notification Settings - Email
            email_new_applicant BOOLEAN NOT NULL DEFAULT true,
            email_assessment_complete BOOLEAN NOT NULL DEFAULT true,
            email_interview_scheduled BOOLEAN NOT NULL DEFAULT true,
            email_candidate_message BOOLEAN NOT NULL DEFAULT false,
            email_job_expiring BOOLEAN NOT NULL DEFAULT true,

            -- Notification Settings - Push
            push_new_applicant BOOLEAN NOT NULL DEFAULT true,
            push_assessment_complete BOOLEAN NOT NULL DEFAULT false,
            push_interview_reminder BOOLEAN NOT NULL DEFAULT true,
            push_candidate_viewed BOOLEAN NOT NULL DEFAULT false,

            -- Notification Settings - Digest
            weekly_digest BOOLEAN NOT NULL DEFAULT true,
            monthly_report BOOLEAN NOT NULL DEFAULT true,

            -- Job Preferences
            auto_save_jd BOOLEAN NOT NULL DEFAULT true,
            default_job_type VARCHAR(50) NOT NULL DEFAULT 'Full-time',
            default_location VARCHAR(50) NOT NULL DEFAULT 'Remote',
            require_assessment BOOLEAN NOT NULL DEFAULT false,
            auto_publish BOOLEAN NOT NULL DEFAULT false,
            default_expiry_days INTEGER NOT NULL DEFAULT 30,

            -- Workflow Preferences
            auto_screen_resumes BOOLEAN NOT NULL DEFAULT true,
            ai_assistance BOOLEAN NOT NULL DEFAULT true,
            bulk_action_confirmation BOOLEAN NOT NULL DEFAULT true,
            show_advanced_filters BOOLEAN NOT NULL DEFAULT true,
            default_sort_order VARCHAR(50) NOT NULL DEFAULT 'latest',

            -- Privacy Settings
            profile_visibility VARCHAR(20) NOT NULL DEFAULT 'team',
            show_email BOOLEAN NOT NULL DEFAULT false,
            show_phone BOOLEAN NOT NULL DEFAULT false,
            show_activity_status BOOLEAN NOT NULL DEFAULT true,

            -- Appearance Settings
            theme VARCHAR(20) NOT NULL DEFAULT 'light',
            language VARCHAR(10) NOT NULL DEFAULT 'en',
            date_format VARCHAR(20) NOT NULL DEFAULT 'MM/DD/YYYY',
            time_format VARCHAR(10) NOT NULL DEFAULT '12h',
            default_view VARCHAR(50) NOT NULL DEFAULT 'dashboard',

            -- Security Settings
            two_factor_enabled BOOLEAN NOT NULL DEFAULT false,
            two_factor_secret VARCHAR(255),
            session_timeout_minutes INTEGER NOT NULL DEFAULT 30,

            -- Timestamps
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
    """)

    # Create indexes if not exists
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_settings_user_id ON user_settings (user_id)")

    # ========================================================================
    # Create api_keys table
    # ========================================================================
    op.execute("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            name VARCHAR(255) NOT NULL,
            key_hash VARCHAR(255) NOT NULL,
            key_prefix VARCHAR(20) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'active',
            last_used_at TIMESTAMP WITH TIME ZONE,
            created_by UUID,
            expires_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
    """)

    # Add missing columns to api_keys if they don't exist
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='api_keys' AND column_name='status') THEN
                ALTER TABLE api_keys ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'active';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='api_keys' AND column_name='last_used_at') THEN
                ALTER TABLE api_keys ADD COLUMN last_used_at TIMESTAMP WITH TIME ZONE;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='api_keys' AND column_name='created_by') THEN
                ALTER TABLE api_keys ADD COLUMN created_by UUID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='api_keys' AND column_name='expires_at') THEN
                ALTER TABLE api_keys ADD COLUMN expires_at TIMESTAMP WITH TIME ZONE;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='api_keys' AND column_name='created_at') THEN
                ALTER TABLE api_keys ADD COLUMN created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now();
            END IF;
        END $$;
    """)

    # Create indexes if not exists
    op.execute("CREATE INDEX IF NOT EXISTS ix_api_keys_tenant_id ON api_keys (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_api_keys_key_prefix ON api_keys (key_prefix)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_api_keys_status ON api_keys (status)")

    # ========================================================================
    # Create integrations table
    # ========================================================================
    op.execute("""
        CREATE TABLE IF NOT EXISTS integrations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            integration_type VARCHAR(50) NOT NULL,
            name VARCHAR(100) NOT NULL,
            description TEXT,
            icon VARCHAR(50),
            category VARCHAR(50),
            is_connected BOOLEAN NOT NULL DEFAULT false,
            config JSONB DEFAULT '{}',
            connected_at TIMESTAMP WITH TIME ZONE,
            connected_by UUID,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            UNIQUE(tenant_id, integration_type)
        )
    """)

    # Add missing columns to integrations if they don't exist
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='integrations' AND column_name='connected_at') THEN
                ALTER TABLE integrations ADD COLUMN connected_at TIMESTAMP WITH TIME ZONE;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='integrations' AND column_name='connected_by') THEN
                ALTER TABLE integrations ADD COLUMN connected_by UUID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='integrations' AND column_name='updated_at') THEN
                ALTER TABLE integrations ADD COLUMN updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now();
            END IF;
        END $$;
    """)

    # Add unique constraint if not exists
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'integrations_tenant_id_integration_type_key') THEN
                ALTER TABLE integrations ADD CONSTRAINT integrations_tenant_id_integration_type_key UNIQUE (tenant_id, integration_type);
            END IF;
        EXCEPTION WHEN duplicate_table THEN
            -- Constraint already exists, ignore
        END $$;
    """)

    # Create indexes if not exists
    op.execute("CREATE INDEX IF NOT EXISTS ix_integrations_tenant_id ON integrations (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_integrations_type ON integrations (integration_type)")

    # ========================================================================
    # Add branding columns to company_settings (only if table exists)
    # Note: company_settings may only exist in tenant databases, not main DB
    # ========================================================================
    op.execute("""
        DO $$
        BEGIN
            -- Only run if company_settings table exists
            IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name='company_settings') THEN
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='primary_color') THEN
                    ALTER TABLE company_settings ADD COLUMN primary_color VARCHAR(20) DEFAULT '#2563eb';
                END IF;
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='secondary_color') THEN
                    ALTER TABLE company_settings ADD COLUMN secondary_color VARCHAR(20) DEFAULT '#7c3aed';
                END IF;
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='custom_domain') THEN
                    ALTER TABLE company_settings ADD COLUMN custom_domain VARCHAR(255);
                END IF;
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='email_footer') THEN
                    ALTER TABLE company_settings ADD COLUMN email_footer TEXT DEFAULT 'Powered by TalentFlow';
                END IF;
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='favicon_url') THEN
                    ALTER TABLE company_settings ADD COLUMN favicon_url VARCHAR(500);
                END IF;
            END IF;
        END $$;
    """)


def downgrade() -> None:
    # Drop branding columns from company_settings (only if table exists)
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name='company_settings') THEN
                ALTER TABLE company_settings
                DROP COLUMN IF EXISTS primary_color,
                DROP COLUMN IF EXISTS secondary_color,
                DROP COLUMN IF EXISTS custom_domain,
                DROP COLUMN IF EXISTS email_footer,
                DROP COLUMN IF EXISTS favicon_url;
            END IF;
        END $$;
    """)

    # Drop integrations table
    op.drop_table('integrations')

    # Drop api_keys table
    op.drop_table('api_keys')

    # Drop user_settings table
    op.drop_table('user_settings')
