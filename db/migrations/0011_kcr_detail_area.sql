BEGIN;

CREATE TABLE IF NOT EXISTS v2.kcr_detail_area (
    payload_id bigint PRIMARY KEY REFERENCES v2.source_payload(id),
    listing_id bigint NOT NULL REFERENCES v2.listing(id),
    fetched_at timestamptz NOT NULL,
    stored_at timestamptz NOT NULL,
    source_complex_id text,
    source_area_id text,
    supply_m2 numeric(12,4) CHECK (supply_m2 > 0),
    exclusive_m2 numeric(12,4) CHECK (exclusive_m2 > 0),
    description_m2 numeric(12,4) CHECK (description_m2 > 0),
    status text NOT NULL CHECK (status IN
        ('NO_AREA','IDENTITY_CONFLICT','DESCRIPTION_REVIEW','DETAIL_AREA_CONFLICT','DETAIL_EXCLUSIVE')),
    CHECK (status <> 'DETAIL_EXCLUSIVE' OR exclusive_m2 IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS kcr_detail_area_asof_idx
    ON v2.kcr_detail_area (listing_id, fetched_at DESC, payload_id DESC);

-- Raw observations and their original area/type remain in listing_observation.
-- Pick the latest detail first, including a newer conflicting or incomplete detail.
CREATE OR REPLACE VIEW v2.kcr_area_at_observation AS
WITH evidence AS (
    SELECT o.*, d.payload_id area_detail_payload_id, d.fetched_at area_detail_fetched_at,
           d.status detail_status, d.description_m2, d.source_complex_id detail_complex, d.source_area_id detail_type,
           d.exclusive_m2 detail_exclusive, d.supply_m2 detail_supply,
           regexp_match(btrim(o.raw_area),
               '^([0-9]{1,6})[[:space:]]*/[[:space:]]*([0-9]{1,6})[[:space:]]*㎡$') card
    FROM v2.listing_observation_area_quality o
    LEFT JOIN LATERAL (
        SELECT a.* FROM v2.kcr_detail_area a
        WHERE a.listing_id=o.listing_id AND o.original_legacy_observation_id IS NULL
          AND a.fetched_at<=o.observed_at AND a.stored_at<=o.observed_at
        ORDER BY a.fetched_at DESC,a.payload_id DESC LIMIT 1
    ) d ON true
), rated AS (
    SELECT e.*, CASE
        WHEN effective_area_status='CARD_AREA_CONFLICT' THEN 'CARD_AREA_CONFLICT'
        WHEN detail_status IN ('IDENTITY_CONFLICT','DETAIL_AREA_CONFLICT')
          OR detail_complex<>source_complex_id THEN 'DETAIL_AREA_CONFLICT'
        WHEN detail_status='DETAIL_EXCLUSIVE' AND
             (abs(detail_exclusive-card[2]::numeric)>=1 OR abs(detail_supply-card[1]::numeric)>=1)
          THEN 'CARD_AREA_CONFLICT'
        WHEN detail_status='DETAIL_EXCLUSIVE' AND
             ((area_status='VERIFIED' AND exclusive_area_m2<>detail_exclusive)
              OR source_area_id<>detail_type) THEN 'DETAIL_AREA_CONFLICT'
        WHEN detail_status='DETAIL_EXCLUSIVE' THEN 'VERIFIED'
        ELSE effective_area_status END price_status
    FROM evidence e
)
SELECT run_id, listing_id, raw_payload_id, original_legacy_observation_id,
       original_legacy_item_observed_at,payload_hash,trade_type,raw_price,price_amount_krw,
       price_parse_status,price_provenance,
       CASE WHEN price_status='VERIFIED' THEN coalesce(detail_exclusive,exclusive_area_m2)
            END AS exclusive_area_m2,
       area_status, raw_area,
       CASE WHEN price_status='VERIFIED' AND detail_status='DETAIL_EXCLUSIVE'
                      AND detail_complex=source_complex_id THEN detail_type
            ELSE source_area_id END AS source_area_id,
       rent_amount_krw,rent_period_code,observed_at,stored_at,source_complex_id,complex_id_provenance,
       price_status AS effective_area_status,
       CASE WHEN price_status='VERIFIED' AND detail_status='DETAIL_EXCLUSIVE' THEN 'DETAIL_EXCLUSIVE'
            WHEN price_status='VERIFIED' THEN 'KCR_AREA_TYPE' END AS area_basis,
       area_detail_payload_id,area_detail_fetched_at,detail_status AS area_detail_status,
       description_m2 AS description_area_candidate_m2
FROM rated;
-- Resolve the temporal lookup once per completed list snapshot. Dashboard
-- queries can then use the (run, listing) primary key without parsing history.
CREATE TABLE IF NOT EXISTS v2.listing_detail_area_result (
    run_id bigint NOT NULL,
    listing_id bigint NOT NULL,
    payload_id bigint NOT NULL REFERENCES v2.kcr_detail_area(payload_id),
    exclusive_m2 numeric(12,4),
    source_area_id text,
    area_status text NOT NULL,
    area_basis text,
    PRIMARY KEY (run_id,listing_id),
    FOREIGN KEY (run_id,listing_id) REFERENCES v2.listing_observation(run_id,listing_id)
);

CREATE OR REPLACE FUNCTION v2.resolve_run_detail_areas(target_run bigint)
RETURNS void LANGUAGE sql AS $$
    INSERT INTO v2.listing_detail_area_result AS existing
        (run_id,listing_id,payload_id,exclusive_m2,source_area_id,area_status,area_basis)
    SELECT run_id,listing_id,area_detail_payload_id,exclusive_area_m2,source_area_id,
           effective_area_status,area_basis
    FROM v2.kcr_area_at_observation
    WHERE run_id=target_run AND area_detail_payload_id IS NOT NULL
    ON CONFLICT (run_id,listing_id) DO UPDATE SET
        (payload_id,exclusive_m2,source_area_id,area_status,area_basis) =
        (excluded.payload_id,excluded.exclusive_m2,excluded.source_area_id,excluded.area_status,excluded.area_basis)
    WHERE (existing.payload_id,existing.exclusive_m2,existing.source_area_id,existing.area_status,existing.area_basis)
          IS DISTINCT FROM
          (excluded.payload_id,excluded.exclusive_m2,excluded.source_area_id,excluded.area_status,excluded.area_basis)
$$;
CREATE OR REPLACE FUNCTION v2.resolve_completed_run_detail_areas() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM v2.resolve_run_detail_areas(NEW.id);
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER resolve_detail_areas_on_completion
    AFTER UPDATE OF status,is_scope_complete ON v2.crawl_run FOR EACH ROW
    WHEN (NEW.is_scope_complete AND NEW.status='COMPLETED' AND NEW.legacy_batch_id IS NULL)
    EXECUTE FUNCTION v2.resolve_completed_run_detail_areas();

CREATE OR REPLACE VIEW v2.listing_price_area AS
SELECT o.run_id,o.listing_id,o.raw_payload_id,o.original_legacy_observation_id,
       o.original_legacy_item_observed_at,o.payload_hash,o.trade_type,o.raw_price,o.price_amount_krw,
       o.price_parse_status,o.price_provenance,
       CASE WHEN r.payload_id IS NULL THEN o.exclusive_area_m2 ELSE r.exclusive_m2 END::numeric AS exclusive_area_m2,
       o.area_status,o.raw_area,
       CASE WHEN r.payload_id IS NULL THEN o.source_area_id ELSE r.source_area_id END AS source_area_id,
       o.rent_amount_krw,o.rent_period_code,o.observed_at,o.stored_at,o.source_complex_id,o.complex_id_provenance,
       coalesce(r.area_status,o.effective_area_status) AS effective_area_status,
       CASE WHEN r.payload_id IS NOT NULL THEN r.area_basis
            WHEN o.effective_area_status='VERIFIED' THEN 'KCR_AREA_TYPE' END AS area_basis,
       r.payload_id AS area_detail_payload_id,a.fetched_at AS area_detail_fetched_at,
       a.status AS area_detail_status,a.description_m2 AS description_area_candidate_m2
FROM v2.listing_observation_area_quality o
LEFT JOIN v2.listing_detail_area_result r USING (run_id,listing_id)
LEFT JOIN v2.kcr_detail_area a ON a.payload_id=r.payload_id;

-- Materialize explicit register contradictions once per published review.
-- The official API still gives a per-observation mapping precedence.
CREATE TABLE IF NOT EXISTS v2.official_register_conflict (
    run_id bigint NOT NULL REFERENCES v2.official_daily_review(run_id) ON DELETE CASCADE,
    observation_payload_id bigint NOT NULL REFERENCES v2.source_payload(id),
    official_id text NOT NULL,
    PRIMARY KEY (run_id,observation_payload_id,official_id)
);
CREATE OR REPLACE FUNCTION v2.index_register_conflicts(review_id bigint, decisions jsonb)
RETURNS void LANGUAGE sql AS $$
    INSERT INTO v2.official_register_conflict
    SELECT review_id,(d->>'observation_payload_id')::bigint,c->>'official_id'
    FROM jsonb_array_elements(decisions) d
    CROSS JOIN LATERAL jsonb_array_elements(d->'candidates') c
    WHERE d->>'reason'='REGISTER_CONFLICT'
      AND (c->>'area'='CONFLICT' OR c->>'building'='CONFLICT')
    ON CONFLICT DO NOTHING
$$;
CREATE OR REPLACE FUNCTION v2.index_new_register_conflicts() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM v2.index_register_conflicts(NEW.run_id,NEW.decisions);
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER index_register_conflicts_after_insert
    AFTER INSERT ON v2.official_daily_review FOR EACH ROW
    EXECUTE FUNCTION v2.index_new_register_conflicts();
SELECT v2.index_register_conflicts(run_id, decisions) FROM v2.official_daily_review;
COMMIT;
