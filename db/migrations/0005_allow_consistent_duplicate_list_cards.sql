-- V2 ONLY. Keep both observed source hits and canonical unique memberships.
-- Raw KCR cards may be repeated between geographic listing scopes.
-- A COMPLETED run still requires 33/33 scopes, no errors, all unique offers
-- accounted for. Consistency of duplicates is checked in Python run_audit.py.
BEGIN;
DO $$
DECLARE previous_constraint text;
BEGIN
  IF current_database() <> 'jeju_property_v2' THEN
    RAISE EXCEPTION 'Refusing crawler migration outside jeju_property_v2';
  END IF;
  SELECT c.conname INTO previous_constraint
  FROM pg_constraint c
  WHERE c.conrelid = 'v2.crawl_run'::regclass
    AND c.contype = 'c'
    AND regexp_replace(pg_get_constraintdef(c.oid), '[[:space:]]+', '', 'g')
        LIKE '%source_row_count=imported_row_count%'
  LIMIT 1;
  IF previous_constraint IS NOT NULL THEN
    EXECUTE format('ALTER TABLE v2.crawl_run DROP CONSTRAINT %I', previous_constraint);
  ELSIF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'v2.crawl_run'::regclass
      AND conname = 'crawl_run_complete_scope_v2_chk'
  ) THEN
    RAISE EXCEPTION 'Original run-completeness CHECK was not found; stop for manual inspection';
  END IF;
END $$;
ALTER TABLE v2.crawl_run
  DROP CONSTRAINT IF EXISTS crawl_run_complete_scope_v2_chk;
ALTER TABLE v2.crawl_run ADD CONSTRAINT crawl_run_complete_scope_v2_chk
  CHECK (NOT is_scope_complete OR (
    provider='KCR' AND kind='LIST_COLLECTION' AND status='COMPLETED'
    AND error_count=0 AND expected_scope_count=33 AND completed_scope_count=33
    AND source_row_count>=imported_row_count
    AND distinct_offer_count=imported_row_count
    AND finished_at IS NOT NULL
  ));
COMMIT;
