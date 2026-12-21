BEGIN;
-- Audit time is when a decision became known. valid_from can be backdated.
ALTER TABLE v2.complex_mapping ADD COLUMN acquired_at timestamptz;
CREATE VIEW v2.mapping_versions AS
WITH events AS (
    SELECT *, coalesce(current_row->>'id', previous->>'id')::bigint AS mapping_id
    FROM v2.mapping_history
), versions AS (
    SELECT mapping_id, current_row AS data, changed_at AS recorded_at,
           lead(changed_at) OVER (PARTITION BY mapping_id ORDER BY event_id) AS replaced_at
    FROM events
    UNION ALL
    SELECT mapping_id, previous, NULL, changed_at FROM (
        SELECT DISTINCT ON (mapping_id) * FROM events ORDER BY mapping_id,event_id
    ) first_event
)
SELECT m.*, v.recorded_at, v.replaced_at
FROM versions v CROSS JOIN LATERAL jsonb_populate_record(NULL::v2.complex_mapping,v.data) m
WHERE v.data IS NOT NULL
UNION ALL
SELECT m.*, NULL, NULL FROM v2.complex_mapping m
WHERE NOT EXISTS (SELECT FROM events e WHERE e.mapping_id=m.id);

-- Store before images so that later catalog edits and manual reviews are reversible.
CREATE TABLE v2.identity_change (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    relation_name text NOT NULL, row_key text NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(), previous jsonb
);
CREATE INDEX identity_change_time ON v2.identity_change(relation_name,changed_at);
CREATE FUNCTION v2.record_identity_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF TG_OP='UPDATE' AND OLD IS NOT DISTINCT FROM NEW THEN RETURN NULL; END IF;
    INSERT INTO v2.identity_change(relation_name,row_key,previous)
    VALUES (TG_TABLE_NAME, CASE WHEN TG_TABLE_NAME='official_complex'
        THEN coalesce(to_jsonb(NEW),to_jsonb(OLD))->>'official_id'
        WHEN TG_TABLE_NAME='official_area_type' THEN coalesce(to_jsonb(NEW),to_jsonb(OLD))->>'id'
        ELSE concat_ws('/',coalesce(to_jsonb(NEW),to_jsonb(OLD))->>'run_id',
                           coalesce(to_jsonb(NEW),to_jsonb(OLD))->>'listing_id') END, to_jsonb(OLD));
    RETURN NULL;
END $$;
CREATE TRIGGER catalog_history AFTER INSERT OR UPDATE OR DELETE ON v2.official_complex
FOR EACH ROW EXECUTE FUNCTION v2.record_identity_change();
CREATE TRIGGER listing_link_history AFTER INSERT OR UPDATE OR DELETE ON v2.official_listing_mapping
FOR EACH ROW EXECUTE FUNCTION v2.record_identity_change();

CREATE TABLE v2.official_area_type (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    official_id text NOT NULL REFERENCES v2.official_complex,
    exclusive_area_m2 numeric(12,4) NOT NULL CHECK (exclusive_area_m2>0),
    supply_area_m2 numeric(12,4) CHECK (supply_area_m2>0),
    plan_name text, source_reference text NOT NULL CHECK (btrim(source_reference)<>''),
    valid_from date NOT NULL, valid_to date CHECK (valid_to>valid_from),
    acquired_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE NULLS NOT DISTINCT (official_id,exclusive_area_m2,supply_area_m2,plan_name,valid_from,source_reference)
);
CREATE TRIGGER area_history AFTER INSERT OR UPDATE OR DELETE ON v2.official_area_type
FOR EACH ROW EXECUTE FUNCTION v2.record_identity_change();
CREATE INDEX listing_area_source ON v2.listing_observation(source_complex_id,run_id);
COMMIT;
