-- Add coding_languages column to assessment_version_history table if it doesn't exist

DO $$
BEGIN
    -- Check if column exists
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'assessment_version_history'
        AND column_name = 'coding_languages'
    ) THEN
        -- Add the column
        ALTER TABLE assessment_version_history
        ADD COLUMN coding_languages JSONB;

        RAISE NOTICE 'Added coding_languages column to assessment_version_history table';
    ELSE
        RAISE NOTICE 'Column coding_languages already exists in assessment_version_history table';
    END IF;
END $$;

-- Verify the column was added
SELECT column_name, data_type
FROM information_schema.columns
WHERE table_name = 'assessment_version_history'
AND column_name = 'coding_languages';
