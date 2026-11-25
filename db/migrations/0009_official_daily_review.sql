BEGIN;
CREATE TABLE IF NOT EXISTS v2.official_daily_review (
    run_id bigint PRIMARY KEY REFERENCES v2.crawl_run(id),
    policy text NOT NULL,
    inputs jsonb NOT NULL,
    summary jsonb NOT NULL,
    decisions jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS official_listing_mapping_listing_run_idx
    ON v2.official_listing_mapping(listing_id,run_id);
COMMIT;
