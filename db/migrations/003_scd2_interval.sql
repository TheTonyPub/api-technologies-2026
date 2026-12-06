BEGIN;

-- A reversed interval has no valid historical range. Keep the row for audit.
UPDATE company_versions
SET valid_to = valid_from
WHERE valid_to < valid_from;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'company_versions'::regclass AND conname = 'ck_company_version_interval'
    ) THEN
        ALTER TABLE company_versions ADD CONSTRAINT ck_company_version_interval
            CHECK (valid_to IS NULL OR valid_to >= valid_from);
    END IF;
END
$$;

COMMIT;
