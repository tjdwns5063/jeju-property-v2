BEGIN;

CREATE TABLE IF NOT EXISTS v2.official_complex (
    official_id text PRIMARY KEY CHECK (official_id ~ '^[0-9]{14}$'),
    name text NOT NULL CHECK (btrim(name) <> ''),
    address text,
    road_address text,
    housing_type text NOT NULL,
    aliases text[] NOT NULL,
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[a-f0-9]{64}$')
);

CREATE TABLE IF NOT EXISTS v2.official_listing_mapping (
    run_id bigint NOT NULL,
    listing_id bigint NOT NULL,
    observation_payload_id bigint NOT NULL REFERENCES v2.source_payload(id),
    official_id text REFERENCES v2.official_complex(official_id),
    decision text NOT NULL CHECK (decision IN ('LINKED', 'DEFERRED', 'EXCLUDED')),
    method text NOT NULL CHECK (method IN ('AUTO', 'MANUAL')),
    reviewer text,
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    policy_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, listing_id),
    FOREIGN KEY (run_id, listing_id) REFERENCES v2.listing_observation(run_id, listing_id),
    CHECK ((decision = 'LINKED') = (official_id IS NOT NULL)),
    CHECK (method <> 'MANUAL' OR nullif(btrim(reviewer), '') IS NOT NULL),
    CHECK (method <> 'AUTO' OR decision = 'LINKED')
);

CREATE INDEX IF NOT EXISTS official_listing_mapping_complex_idx
    ON v2.official_listing_mapping (official_id, run_id) WHERE decision = 'LINKED';

COMMIT;
