-- Migration: Add can_manage_roles column to users table
-- Date: 2026-01-19
-- Description: Adds support for role management permissions

-- Add the can_manage_roles column
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_manage_roles BOOLEAN DEFAULT FALSE;

-- Update existing tenant admins to have role management permission
UPDATE users
SET can_manage_roles = TRUE
WHERE role = 'tenant_admin' AND is_active = TRUE;

-- Verify the column was added
SELECT column_name, data_type, column_default
FROM information_schema.columns
WHERE table_name = 'users' AND column_name = 'can_manage_roles';
