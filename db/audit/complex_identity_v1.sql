-- Apply to the isolated audit database. No dependency on operational v2 tables.
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'jeju_complex_identity_audit' THEN
        RAISE EXCEPTION 'Apply this migration to jeju_complex_identity_audit only';
    END IF;
END;
$$;
CREATE SCHEMA complex_identity_audit;

CREATE TABLE complex_identity_audit.run (
    run_id text PRIMARY KEY CHECK (run_id ~ '^[0-9a-f]{64}$'),
    rule_version text NOT NULL,
    input_sha256 text NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
    result jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rule_version, input_sha256)
);

CREATE TABLE complex_identity_audit.evidence (
    evidence_id text PRIMARY KEY CHECK (evidence_id ~ '^[0-9a-f]{64}$'),
    fact jsonb NOT NULL
);

CREATE TABLE complex_identity_audit.run_evidence (
    run_id text NOT NULL REFERENCES complex_identity_audit.run ON DELETE CASCADE,
    evidence_id text NOT NULL REFERENCES complex_identity_audit.evidence,
    PRIMARY KEY (run_id, evidence_id)
);
COMMIT;
