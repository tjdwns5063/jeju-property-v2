BEGIN;
CREATE TABLE v2.detail_request_budget (
    singleton boolean PRIMARY KEY CHECK(singleton),
    next_request_at timestamptz NOT NULL
);
INSERT INTO v2.detail_request_budget VALUES(true,'-infinity');
COMMIT;
