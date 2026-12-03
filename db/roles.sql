\set ON_ERROR_STOP on
\getenv api_password V2_API_PASSWORD
\getenv collector_password V2_COLLECTOR_PASSWORD
BEGIN;
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='jeju_api') THEN CREATE ROLE jeju_api LOGIN; END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='jeju_collector') THEN CREATE ROLE jeju_collector LOGIN; END IF;
END $$;
ALTER ROLE jeju_api PASSWORD :'api_password';
ALTER ROLE jeju_collector PASSWORD :'collector_password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE TEMPORARY ON DATABASE jeju_property_v2 FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA v2 FROM PUBLIC;
GRANT USAGE ON SCHEMA v2,migration TO jeju_api,jeju_collector;
GRANT SELECT ON ALL TABLES IN SCHEMA v2 TO jeju_api,jeju_collector;
GRANT SELECT ON migration.applied TO jeju_api,jeju_collector;
ALTER DEFAULT PRIVILEGES IN SCHEMA v2 GRANT SELECT ON TABLES TO jeju_api,jeju_collector;
ALTER ROLE jeju_api SET default_transaction_read_only=on;
GRANT INSERT ON v2.listing_observation,v2.source_payload,v2.complex_source_profile,
  v2.official_daily_review,v2.official_register_conflict,v2.transaction_row,v2.transaction_source_page TO jeju_collector;
GRANT INSERT,UPDATE ON v2.listing,v2.crawl_run,v2.listing_detail_fetch_state,v2.kcr_detail_area,
  v2.listing_detail_area_result,v2.complex,v2.complex_area_type,v2.official_complex,v2.official_listing_mapping,
  v2.transaction_backfill_run,v2.transaction_month_snapshot,v2.transaction_monthly_checkpoint TO jeju_collector;
GRANT UPDATE(next_request_at) ON v2.detail_request_budget TO jeju_collector;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA v2 TO jeju_collector;
GRANT EXECUTE ON FUNCTION v2.publish_transaction_month(bigint,uuid),
 v2.refresh_price_model(),v2.resolve_run_detail_areas(bigint),v2.index_register_conflicts(bigint,jsonb) TO jeju_collector;
COMMIT;
