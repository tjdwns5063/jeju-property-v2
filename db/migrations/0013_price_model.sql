BEGIN;
CREATE VIEW v2.official_daily_runs AS
    SELECT DISTINCT ON (day) day, id AS run_id, finished_at, legacy_batch_id
    FROM (
        SELECT r.*, (r.finished_at AT TIME ZONE 'Asia/Seoul')::date AS day
        FROM v2.crawl_run r
        WHERE r.provider = 'KCR' AND r.kind = 'LIST_COLLECTION'
          AND r.status = 'COMPLETED' AND r.error_count = 0 AND r.finished_at IS NOT NULL
          AND (
            (r.is_scope_complete AND r.legacy_batch_id IS NULL
             AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count' = '0')
            OR (r.legacy_batch_id IS NOT NULL AND (r.is_scope_complete OR (
                r.scope_json @> '{"legacy_archive": true, "completed_area_count": 33}'
                AND r.source_row_count > 0 AND r.source_row_count = r.imported_row_count
                AND r.scope_json->>'distinct_offer_count' = r.source_row_count::text
            )))
          )
    ) r
    ORDER BY day, (legacy_batch_id IS NULL) DESC, finished_at DESC, id DESC
;
CREATE VIEW v2.official_asking_source AS
    WITH daily AS MATERIALIZED (SELECT * FROM v2.official_daily_runs),
    crosswalk AS (
        SELECT c.primary_kcr_apt_idx, min(m.identifier_value) AS official_id
        FROM v2.complex_mapping m JOIN v2.complex c ON c.id = m.complex_id
        WHERE m.provider = 'REB' AND m.identifier_type = 'REB_COMPLEX_ID'
          AND m.scope_key = 'NATIONAL_REB' AND m.match_status = 'CONFIRMED'
          AND m.valid_to IS NULL
        GROUP BY c.primary_kcr_apt_idx
        HAVING count(*) = 1
    ),
    linked AS (
        SELECT o.*, m.official_id, d.day, d.finished_at, d.legacy_batch_id AS daily_legacy_batch_id
        FROM v2.official_listing_mapping m
        JOIN v2.listing_price_area o
          ON (o.run_id, o.listing_id, o.raw_payload_id)
           = (m.run_id, m.listing_id, m.observation_payload_id)
        JOIN daily d ON d.run_id = o.run_id
        WHERE m.decision = 'LINKED'
        UNION ALL
        SELECT o.*, x.official_id, d.day, d.finished_at, d.legacy_batch_id AS daily_legacy_batch_id
        FROM crosswalk x
        JOIN v2.listing_price_area o ON o.source_complex_id = x.primary_kcr_apt_idx
        JOIN daily d ON d.run_id = o.run_id
        WHERE NOT EXISTS (
            SELECT 1 FROM v2.official_listing_mapping m
            WHERE (m.run_id, m.listing_id, m.observation_payload_id)
                = (o.run_id, o.listing_id, o.raw_payload_id)
        )
          AND NOT EXISTS (
            SELECT 1 FROM v2.official_register_conflict h
            WHERE (h.run_id,h.observation_payload_id,h.official_id)
                = (o.run_id,o.raw_payload_id,x.official_id)
        )
    ),
    observations AS (
        SELECT o.official_id,
               o.day, l.source_offer_id, o.exclusive_area_m2, o.area_basis,
               o.area_detail_payload_id, o.area_detail_fetched_at,
               CASE WHEN o.daily_legacy_batch_id IS NULL THEN o.price_amount_krw
                    ELSE parts[1]::bigint * 100000000 + coalesce(parts[2]::bigint, 0) * 10000
                         + coalesce(parts[3]::bigint, 0) * 10000 END AS price_amount_krw
        FROM linked o
        JOIN v2.listing l ON l.id = o.listing_id AND l.provider = 'KCR'
        LEFT JOIN v2.source_payload p
          ON o.daily_legacy_batch_id IS NOT NULL AND p.fetched_at = o.finished_at
         AND p.content_type = 'application/vnd.v1-kcr-listing-archive+json'
         AND p.raw_json->>'raw_id' = 'KCR_' || l.source_offer_id
        CROSS JOIN LATERAL (
          SELECT regexp_match(regexp_replace(o.raw_price, '[[:space:],]', '', 'g'),
                              '^(?:([0-9]{1,7})억(?:([0-9]{1,4})만)?|([0-9]{1,7})만)원?$') AS parts
        ) price
        WHERE o.effective_area_status = 'VERIFIED' AND o.exclusive_area_m2 > 0
          AND (
            (o.daily_legacy_batch_id IS NULL AND o.trade_type = '매매'
             AND o.price_provenance = 'SOURCE_PARSED' AND o.price_parse_status = 'PARSED')
            OR (o.daily_legacy_batch_id IS NOT NULL
                AND p.raw_json->>'raw_html' ~ '<span class="trade">[[:space:]]*매매[[:space:]]*</span>'
                AND regexp_replace(p.raw_json->>'raw_price', '[[:space:],]', '', 'g') =
                    regexp_replace(o.raw_price, '[[:space:],]', '', 'g'))
          )
    )
    SELECT DISTINCT official_id, day, source_offer_id, exclusive_area_m2, price_amount_krw,
           area_basis, area_detail_payload_id, area_detail_fetched_at
    FROM observations
    WHERE price_amount_krw > 0
;

CREATE TABLE v2.price_model_state (
    singleton boolean PRIMARY KEY CHECK(singleton), published boolean NOT NULL,
    policy text NOT NULL, built_at timestamptz
);
INSERT INTO v2.price_model_state VALUES(true,false,'official-gap-v2',NULL);
CREATE MATERIALIZED VIEW v2.price_fact AS
SELECT a.*, d.run_id FROM v2.official_asking_source a JOIN v2.official_daily_runs d USING(day)
WITH DATA;
CREATE INDEX price_fact_selection ON v2.price_fact(official_id,exclusive_area_m2,day);
CREATE MATERIALIZED VIEW v2.daily_price AS
SELECT official_id,day,run_id,exclusive_area_m2,count(*) samples,
       trim_scale(((percentile_disc(0.5) WITHIN GROUP (ORDER BY price_amount_krw))::numeric +
                    (percentile_disc(0.5) WITHIN GROUP (ORDER BY price_amount_krw DESC))::numeric) / 2) median
FROM v2.price_fact GROUP BY GROUPING SETS
((official_id,day,run_id,exclusive_area_m2),(official_id,day,run_id));
CREATE INDEX daily_price_selection ON v2.daily_price(official_id,exclusive_area_m2,day);
CREATE MATERIALIZED VIEW v2.monthly_sale AS
SELECT region_code,apt_seq,contract_month,snapshot_id,exclu_use_ar,count(*) samples,
       trim_scale(((percentile_disc(0.5) WITHIN GROUP (ORDER BY deal_amount_krw))::numeric +
                    (percentile_disc(0.5) WITHIN GROUP (ORDER BY deal_amount_krw DESC))::numeric) / 2) median
FROM v2.transaction_eligible_sale GROUP BY region_code,apt_seq,contract_month,snapshot_id,exclu_use_ar;
CREATE MATERIALIZED VIEW v2.daily_area_quality AS
SELECT day,run_id,effective_area_status,count(*) observations
FROM v2.official_daily_runs JOIN v2.listing_price_area USING(run_id)
GROUP BY day,run_id,effective_area_status;

CREATE FUNCTION v2.invalidate_price_model() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    UPDATE v2.price_model_state SET published=false WHERE published;
    RETURN NULL;
END $$;
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.crawl_run
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.listing
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.listing_observation
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.source_payload
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.listing_detail_area_result
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.kcr_detail_area
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.complex_mapping
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.complex
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.official_listing_mapping
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.official_register_conflict
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.transaction_monthly_checkpoint
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.transaction_month_snapshot
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();
CREATE TRIGGER invalidate_price_model AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON v2.transaction_row
FOR EACH STATEMENT EXECUTE FUNCTION v2.invalidate_price_model();

CREATE VIEW v2.current_asking_fact AS
SELECT official_id,day,source_offer_id,exclusive_area_m2,price_amount_krw,
       area_basis,area_detail_payload_id,area_detail_fetched_at
FROM v2.price_fact WHERE (SELECT published FROM v2.price_model_state)
UNION ALL
SELECT * FROM v2.official_asking_source WHERE NOT (SELECT published FROM v2.price_model_state);
UPDATE v2.price_model_state SET published=true,built_at=clock_timestamp();
COMMIT;
