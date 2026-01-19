-- =====================================================================
-- Granular Permissions Migration SQL
-- Date: 2026-01-19
-- Description: Adds granular permission columns to users table
-- =====================================================================
-- This script adds 19 new columns for fine-grained permission control
-- Run this on EACH tenant database
-- =====================================================================

-- Add granular permission columns
-- Job Descriptions
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_jd BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_update_jd BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_delete_jd BOOLEAN DEFAULT FALSE;

-- Resumes
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_update_resumes BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_delete_resumes BOOLEAN DEFAULT FALSE;

-- Assessments
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_assessments BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_update_assessments BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_delete_assessments BOOLEAN DEFAULT FALSE;

-- Settings
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_settings BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_update_settings BOOLEAN DEFAULT FALSE;

-- Users (Granular)
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_users BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_create_users BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_update_users BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_delete_users BOOLEAN DEFAULT FALSE;

-- Roles (Granular)
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_view_roles BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_create_roles BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_update_roles BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_delete_roles BOOLEAN DEFAULT FALSE;

-- Billing
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_manage_billing BOOLEAN DEFAULT FALSE;

-- =====================================================================
-- Update existing tenant admins with all granular permissions
-- =====================================================================
UPDATE users
SET
    can_view_jd = TRUE,
    can_update_jd = TRUE,
    can_delete_jd = TRUE,
    can_update_resumes = TRUE,
    can_delete_resumes = TRUE,
    can_view_assessments = TRUE,
    can_update_assessments = TRUE,
    can_delete_assessments = TRUE,
    can_view_settings = TRUE,
    can_update_settings = TRUE,
    can_view_users = TRUE,
    can_create_users = TRUE,
    can_update_users = TRUE,
    can_delete_users = TRUE,
    can_view_roles = TRUE,
    can_create_roles = TRUE,
    can_update_roles = TRUE,
    can_delete_roles = TRUE,
    can_manage_billing = TRUE
WHERE role = 'tenant_admin' AND is_active = TRUE;

-- =====================================================================
-- Verify the migration
-- =====================================================================
SELECT
    column_name,
    data_type,
    column_default
FROM information_schema.columns
WHERE table_name = 'users'
  AND column_name IN (
    'can_view_jd', 'can_update_jd', 'can_delete_jd',
    'can_update_resumes', 'can_delete_resumes',
    'can_view_assessments', 'can_update_assessments', 'can_delete_assessments',
    'can_view_settings', 'can_update_settings',
    'can_view_users', 'can_create_users', 'can_update_users', 'can_delete_users',
    'can_view_roles', 'can_create_roles', 'can_update_roles', 'can_delete_roles',
    'can_manage_billing'
  )
ORDER BY column_name;

-- =====================================================================
-- Check how many admins were updated
-- =====================================================================
SELECT
    COUNT(*) as admin_count,
    COUNT(*) FILTER (WHERE can_view_users = TRUE) as admins_with_granular_perms
FROM users
WHERE role = 'tenant_admin' AND is_active = TRUE;

-- =====================================================================
-- Expected result:
-- - 19 new columns added to users table
-- - All tenant admins have all granular permissions set to TRUE
-- =====================================================================
