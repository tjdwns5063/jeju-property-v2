BEGIN;
CREATE TABLE IF NOT EXISTS v2.mapping_history (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor name NOT NULL DEFAULT session_user,
    operation text NOT NULL,
    previous jsonb,
    current_row jsonb
);
CREATE OR REPLACE FUNCTION v2.record_mapping_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO v2.mapping_history(operation,previous,current_row)
    VALUES(TG_OP,to_jsonb(OLD),to_jsonb(NEW));
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER audit_mapping_change AFTER INSERT OR UPDATE OR DELETE ON v2.complex_mapping
    FOR EACH ROW EXECUTE FUNCTION v2.record_mapping_change();
COMMIT;
