-- V2 only. No Legacy SQL or scheduled jobs. Explicit application required.
BEGIN;
DO $$ BEGIN
  IF current_database() <> 'jeju_property_v2' THEN
    RAISE EXCEPTION 'Refusing collector migration outside jeju_property_v2';
  END IF;
END $$;

ALTER TABLE v2.crawl_run ADD COLUMN IF NOT EXISTS run_key text;
CREATE UNIQUE INDEX IF NOT EXISTS crawl_run_key_unique
  ON v2.crawl_run(run_key) WHERE run_key IS NOT NULL;

ALTER TABLE v2.listing_observation
  ADD COLUMN IF NOT EXISTS complex_id_provenance text;

-- Detailed fetch status is NOT represented by a boolean. 200 with missing
-- relevant markup, HTTP 404, missing ID, ambiguous ID and success differ.
CREATE TABLE IF NOT EXISTS v2.listing_detail_fetch_state (
  listing_id bigint PRIMARY KEY REFERENCES v2.listing(id),
  status text NOT NULL CHECK (status IN (
    'FETCHED_WITH_COMPLEX','FETCHED_WITHOUT_COMPLEX','NO_DETAIL_MARKUP',
    'HTTP_404','HTTP_ERROR','NETWORK_ERROR','IDENTITY_CONFLICT'
  )),
  attempt_count integer NOT NULL DEFAULT 0 CHECK(attempt_count>=0),
  last_attempt_at timestamptz NOT NULL,
  last_success_at timestamptz,
  next_retry_at timestamptz,
  last_http_status integer,
  last_error text,
  source_payload_id bigint REFERENCES v2.source_payload(id),
  parsed_complex_id text,
  parser_version text
);
CREATE INDEX IF NOT EXISTS detail_state_retry_idx
  ON v2.listing_detail_fetch_state(next_retry_at, status);
COMMIT;
