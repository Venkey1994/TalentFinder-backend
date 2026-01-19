-- Migration: Rename user_id to created_by in folders table
-- This fixes the schema mismatch between schema.sql and the ORM model
-- Run this migration on existing databases that were created with schema.sql

-- Check if the column exists as 'user_id' and rename it to 'created_by'
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'folders' AND column_name = 'user_id'
    ) THEN
        ALTER TABLE folders RENAME COLUMN user_id TO created_by;
        RAISE NOTICE 'Column user_id renamed to created_by in folders table';
    ELSIF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'folders' AND column_name = 'created_by'
    ) THEN
        RAISE NOTICE 'Column created_by already exists in folders table - no migration needed';
    ELSE
        RAISE NOTICE 'folders table does not exist or has neither user_id nor created_by column';
    END IF;
END $$;
