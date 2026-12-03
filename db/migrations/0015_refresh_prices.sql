BEGIN;
-- SERIALIZE source publication with the synchronous invalidation triggers.
CREATE FUNCTION v2.refresh_price_model() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF (SELECT published FROM v2.price_model_state) THEN RETURN; END IF;
    LOCK TABLE v2.crawl_run,v2.listing,v2.listing_observation,v2.source_payload,
        v2.listing_detail_area_result,v2.kcr_detail_area,v2.complex_mapping,v2.complex,
        v2.official_listing_mapping,v2.official_register_conflict,
        v2.transaction_monthly_checkpoint,v2.transaction_month_snapshot,v2.transaction_row
        IN SHARE MODE;
    REFRESH MATERIALIZED VIEW v2.price_fact;
    REFRESH MATERIALIZED VIEW v2.daily_price;
    REFRESH MATERIALIZED VIEW v2.monthly_sale;
    REFRESH MATERIALIZED VIEW v2.daily_area_quality;
    UPDATE v2.price_model_state SET published=true,built_at=clock_timestamp();
END $$;
REVOKE ALL ON FUNCTION v2.refresh_price_model() FROM PUBLIC;
COMMIT;
