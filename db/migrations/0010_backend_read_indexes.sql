-- Build online while the KCR collectors are writing. Run with autocommit.
-- These first three indexes also exist on earlier, locally tuned databases.
CREATE INDEX CONCURRENTLY IF NOT EXISTS source_payload_kcr_raw_id_idx
    ON v2.source_payload ((raw_json->>'raw_id'))
    WHERE provider = 'KCR' AND content_type = 'application/vnd.legacy-kcr-listing+json';

CREATE INDEX CONCURRENTLY IF NOT EXISTS source_payload_kcr_html_uri_idx
    ON v2.source_payload (source_uri, stored_at DESC, fetched_at DESC)
    WHERE provider = 'KCR' AND content_type = 'text/html';

CREATE INDEX CONCURRENTLY IF NOT EXISTS listing_observation_history_idx
    ON v2.listing_observation (listing_id, observed_at, stored_at)
    WHERE source_complex_id IS NOT NULL;

-- The official dashboard requires the original card from the same list run.
CREATE INDEX CONCURRENTLY IF NOT EXISTS source_payload_archive_card_idx
    ON v2.source_payload (fetched_at, (raw_json->>'raw_id'))
    WHERE content_type = 'application/vnd.v1-kcr-listing-archive+json';
