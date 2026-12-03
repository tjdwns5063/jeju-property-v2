\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='3s';
SET LOCAL statement_timeout='5min';
SELECT v2.refresh_price_model();
COMMIT;
