BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE SCHEMA IF NOT EXISTS v2_archive;

-- Preserve imported observation-version provenance and its foreign keys verbatim.
ALTER TABLE IF EXISTS v2.legacy_observation_version SET SCHEMA v2_archive;

-- The old scheduler populated a derived region index. Retain an exact archive
-- for historical diagnostics, then remove the write-only table without CASCADE.
DO $$
BEGIN
    IF to_regclass('v2.complex_area_scope') IS NOT NULL THEN
        IF to_regclass('v2_archive.complex_area_scope') IS NOT NULL THEN
            RAISE EXCEPTION 'Existing area scope archive requires comparison';
        END IF;
        LOCK TABLE v2.complex_area_scope IN ACCESS EXCLUSIVE MODE;
        CREATE TABLE v2_archive.complex_area_scope (LIKE v2.complex_area_scope INCLUDING ALL);
        INSERT INTO v2_archive.complex_area_scope SELECT * FROM v2.complex_area_scope;
        DROP TABLE v2.complex_area_scope RESTRICT;
    END IF;
END $$;

COMMIT;
