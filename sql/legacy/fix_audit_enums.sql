-- Fix missing auditaction enum values
-- Run this in psql if the migration already completed but enum values are missing

-- Authentication values
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'login' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'login'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'logout' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'logout'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'login_failed' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'login_failed'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_change' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_change'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset_requested' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset_requested'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset_otp_sent' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset_otp_sent'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset_otp_verified' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset_otp_verified'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset_completed' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset_completed'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset_failed' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset_failed'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'password_reset_rate_limited' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'password_reset_rate_limited'; END IF; END $$;

-- Tenant/User management values
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'tenant_signup' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'tenant_signup'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'plan_selection' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'plan_selection'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'billing_cycle_selection' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'billing_cycle_selection'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_create' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_create'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_delete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_activate' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_activate'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_deactivate' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_deactivate'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_invite' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_invite'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'user_role_change' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'user_role_change'; END IF; END $$;

-- Role & Permission
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'role_create' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'role_create'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'role_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'role_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'role_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'role_delete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'permission_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'permission_update'; END IF; END $$;

-- JD
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'jd_create' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'jd_create'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'jd_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'jd_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'jd_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'jd_delete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'jd_publish' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'jd_publish'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'jd_archive' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'jd_archive'; END IF; END $$;

-- Resume
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'resume_upload' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'resume_upload'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'resume_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'resume_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'resume_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'resume_delete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'resume_version' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'resume_version'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'resume_move' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'resume_move'; END IF; END $$;

-- More values (add remaining as needed)
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'folder_create' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'folder_create'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'folder_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'folder_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'folder_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'folder_delete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'scoring_submit' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'scoring_submit'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'scoring_complete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'scoring_complete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'ai_match_run' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'ai_match_run'; END IF; END $$;

-- Assessment
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_create' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_create'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_delete'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_publish' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_publish'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_invite' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_invite'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_start' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_start'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'assessment_complete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'assessment_complete'; END IF; END $$;

-- Master Data
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'master_create' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'master_create'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'master_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'master_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'master_delete' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'master_delete'; END IF; END $$;

-- Settings
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'settings_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'settings_update'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'company_settings_update' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'company_settings_update'; END IF; END $$;

-- Subscription
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'subscription_upgrade' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'subscription_upgrade'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'subscription_downgrade' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'subscription_downgrade'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'subscription_cancel' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'subscription_cancel'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'payment_method_add' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'payment_method_add'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'payment_method_remove' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'payment_method_remove'; END IF; END $$;

-- Export
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'export_excel' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'export_excel'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'export_pdf' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'export_pdf'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'export_csv' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'export_csv'; END IF; END $$;

-- Generic
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'view' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'view'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'search' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')) THEN ALTER TYPE auditaction ADD VALUE 'search'; END IF; END $$;

-- Category enums
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'authentication' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')) THEN ALTER TYPE auditcategory ADD VALUE 'authentication'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'authorization' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')) THEN ALTER TYPE auditcategory ADD VALUE 'authorization'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'data_access' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')) THEN ALTER TYPE auditcategory ADD VALUE 'data_access'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'system' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')) THEN ALTER TYPE auditcategory ADD VALUE 'system'; END IF; END $$;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_enum WHERE enumlabel = 'compliance' AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditcategory')) THEN ALTER TYPE auditcategory ADD VALUE 'compliance'; END IF; END $$;

SELECT 'Enum values added successfully!' as status;
