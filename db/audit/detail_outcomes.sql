-- Follow priced, area-excluded sales from one complete native run to the next.
WITH snapshots AS (
    SELECT day,run_id,lead(run_id) OVER (ORDER BY day) AS next_run
    FROM v2.official_daily_runs WHERE legacy_batch_id IS NULL
), cohort AS (
    SELECT d.day, a.listing_id,n.listing_id IS NOT NULL AS seen_again,
           n.area_basis='DETAIL_EXCLUSIVE' AND n.effective_area_status='VERIFIED'
               AND n.trade_type='매매' AND n.price_amount_krw>0 AND n.price_parse_status='PARSED'
               AND n.price_provenance='SOURCE_PARSED' AS recovered,
           EXISTS (SELECT FROM v2.current_asking_fact f
                   WHERE f.day=following.day AND f.source_offer_id=l.source_offer_id) AS included,
           n.area_detail_fetched_at-a.observed_at AS latency
    FROM snapshots d JOIN v2.listing_price_area a USING(run_id)
    JOIN v2.listing l ON l.id=a.listing_id
    JOIN snapshots following ON following.run_id=d.next_run
    LEFT JOIN v2.listing_price_area n ON n.run_id=d.next_run AND n.listing_id=a.listing_id
    WHERE d.day=:'day'::date AND d.next_run IS NOT NULL AND a.trade_type='매매'
      AND a.price_amount_krw>0 AND a.effective_area_status<>'VERIFIED'
)
SELECT day,count(*) eligible,count(*) FILTER (WHERE seen_again) observed_again,
       count(*) FILTER (WHERE recovered AND latency>interval '0') detail_recovered,
       count(*) FILTER (WHERE recovered AND included AND latency>interval '0') official_recovered,
       round(100.0*count(*) FILTER (WHERE recovered AND latency>interval '0')/count(*),2) recovery_pct,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY latency)
           FILTER (WHERE recovered AND latency>interval '0') median_time_to_detail
FROM cohort GROUP BY day;
-- One latest attempt per listing. Do not treat cumulative retries as independent attempts.
SELECT count(*) AS listings_attempted,
       count(*) FILTER (WHERE status LIKE 'FETCHED_%') AS latest_fetch_ok,
       round(100.0*count(*) FILTER (WHERE status LIKE 'FETCHED_%')/nullif(count(*),0),2) AS latest_success_pct
FROM v2.listing_detail_fetch_state;
