-- Run after complex_identity_v1.sql in the isolated PostgreSQL audit database.
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'jeju_complex_identity_audit' THEN
        RAISE EXCEPTION 'Apply this migration to jeju_complex_identity_audit only';
    END IF;
END;
$$;

CREATE TABLE complex_identity_audit.relationship_node (
    run_id text NOT NULL REFERENCES complex_identity_audit.run ON DELETE CASCADE,
    node_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN (
        'KCR', 'REB', 'PARCEL', 'RECAP', 'TITLE', 'REGISTER_UNIT', 'PRICE_UNIT', 'MOLIT'
    )),
    source_key text NOT NULL CHECK (source_key <> ''),
    PRIMARY KEY (run_id, node_id),
    CHECK (node_id = kind || ':' || source_key)
);

CREATE TABLE complex_identity_audit.relationship_edge (
    run_id text NOT NULL,
    case_node text NOT NULL CHECK (case_node LIKE 'KCR:%'),
    ordinal integer NOT NULL CHECK (ordinal > 0),
    from_node text NOT NULL,
    to_node text NOT NULL,
    kind text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('OBSERVED', 'INFERRED')),
    provider text NOT NULL,
    original_ids jsonb NOT NULL CHECK (jsonb_typeof(original_ids) = 'array'),
    observed_at text,
    retrieved_at text,
    evidence_family text NOT NULL,
    rule_version text NOT NULL,
    reference jsonb NOT NULL,
    PRIMARY KEY (run_id, case_node, ordinal),
    FOREIGN KEY (run_id, case_node) REFERENCES complex_identity_audit.relationship_node ON DELETE CASCADE,
    FOREIGN KEY (run_id, from_node) REFERENCES complex_identity_audit.relationship_node,
    FOREIGN KEY (run_id, to_node) REFERENCES complex_identity_audit.relationship_node
);

CREATE INDEX relationship_edge_from_idx ON complex_identity_audit.relationship_edge (run_id, from_node);
CREATE INDEX relationship_edge_to_idx ON complex_identity_audit.relationship_edge (run_id, to_node);
COMMIT;
