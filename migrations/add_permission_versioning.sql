-- Migration: Add Permission Versioning for Frontend Cache Invalidation
-- Purpose: Track permission changes so frontend can detect when to refresh
-- Date: 2026-02-07

-- Add version column to user_roles table
ALTER TABLE user_roles
ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1;

-- Add index for version queries
CREATE INDEX IF NOT EXISTS idx_user_roles_version ON user_roles(user_id, version);

-- Create function to increment permission version
CREATE OR REPLACE FUNCTION increment_permission_version()
RETURNS TRIGGER AS $$
BEGIN
    -- Increment version for the affected user(s)
    IF TG_OP = 'DELETE' THEN
        UPDATE user_roles
        SET version = version + 1,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = OLD.user_id
          AND id != OLD.id;  -- Don't update the row being deleted
        RETURN OLD;
    ELSIF TG_OP = 'UPDATE' THEN
        -- Only increment if is_active changed or role_id changed
        IF NEW.is_active != OLD.is_active OR NEW.role_id != OLD.role_id THEN
            UPDATE user_roles
            SET version = version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = NEW.user_id
              AND id != NEW.id;  -- Don't create infinite loop
            NEW.version = NEW.version + 1;
        END IF;
        RETURN NEW;
    ELSIF TG_OP = 'INSERT' THEN
        -- Increment version for existing roles of this user
        UPDATE user_roles
        SET version = version + 1,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = NEW.user_id
          AND id != NEW.id;
        RETURN NEW;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- Create trigger for user_roles changes
DROP TRIGGER IF EXISTS permission_version_trigger ON user_roles;
CREATE TRIGGER permission_version_trigger
AFTER INSERT OR UPDATE OR DELETE ON user_roles
FOR EACH ROW
EXECUTE FUNCTION increment_permission_version();

-- Create function to increment version when role permissions change
CREATE OR REPLACE FUNCTION increment_version_on_role_permission_change()
RETURNS TRIGGER AS $$
BEGIN
    -- When role permissions change, increment version for all users with that role
    IF TG_OP = 'DELETE' THEN
        UPDATE user_roles
        SET version = version + 1,
            updated_at = CURRENT_TIMESTAMP
        WHERE role_id = OLD.role_id
          AND is_active = true;
        RETURN OLD;
    ELSIF TG_OP = 'INSERT' THEN
        UPDATE user_roles
        SET version = version + 1,
            updated_at = CURRENT_TIMESTAMP
        WHERE role_id = NEW.role_id
          AND is_active = true;
        RETURN NEW;
    ELSIF TG_OP = 'UPDATE' THEN
        UPDATE user_roles
        SET version = version + 1,
            updated_at = CURRENT_TIMESTAMP
        WHERE role_id = NEW.role_id
          AND is_active = true;
        RETURN NEW;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- Create trigger for role_permissions changes
DROP TRIGGER IF EXISTS role_permission_version_trigger ON role_permissions;
CREATE TRIGGER role_permission_version_trigger
AFTER INSERT OR UPDATE OR DELETE ON role_permissions
FOR EACH ROW
EXECUTE FUNCTION increment_version_on_role_permission_change();

-- Add comment for documentation
COMMENT ON COLUMN user_roles.version IS 'Permission version counter - increments when user permissions change. Used for frontend cache invalidation.';

-- Verification query (can be used to test the migration)
-- SELECT u.email, ur.version, r.name as role_name
-- FROM users u
-- JOIN user_roles ur ON u.id = ur.user_id
-- JOIN roles r ON ur.role_id = r.id
-- WHERE ur.is_active = true
-- ORDER BY u.email;
