-- psql -v day=2026-11-30 -f daily_inclusion.sql
-- Native list runs only. An absent run yields no rows.
WITH target AS (
    SELECT id AS run_id, (finished_at AT TIME ZONE 'Asia/Seoul')::date AS day
    FROM v2.crawl_run WHERE (finished_at AT TIME ZONE 'Asia/Seoul')::date=:'day'::date
      AND provider='KCR' AND kind='LIST_COLLECTION' AND status='COMPLETED'
      AND error_count=0 AND is_scope_complete AND legacy_batch_id IS NULL
      AND scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
    ORDER BY finished_at DESC,id DESC LIMIT 1
), crosswalk AS (
    SELECT c.primary_kcr_apt_idx, min(m.identifier_value) AS official_id
    FROM v2.complex_mapping m JOIN v2.complex c ON c.id=m.complex_id
    WHERE m.provider='REB' AND m.identifier_type='REB_COMPLEX_ID'
      AND m.scope_key='NATIONAL_REB' AND m.match_status='CONFIRMED' AND m.valid_to IS NULL
    GROUP BY c.primary_kcr_apt_idx HAVING count(*)=1
), rated AS (
    SELECT t.day, o.run_id, o.listing_id, o.raw_payload_id,
           coalesce(p.raw_json->>'area_id','UNKNOWN') AS region,
           coalesce(nullif(btrim(substring(p.raw_json->>'raw_html' from
               '<span class="address">[[:space:]]*<em>([^<]+)')), ''),'UNKNOWN') AS housing_type,
           CASE WHEN o.effective_area_status IS DISTINCT FROM 'VERIFIED' THEN coalesce(o.effective_area_status,'MISSING')
                WHEN o.exclusive_area_m2 IS NULL OR o.exclusive_area_m2<=0 THEN 'MISSING'
                WHEN m.decision='LINKED' THEN 'INCLUDED'
                WHEN m.decision IS NOT NULL THEN m.decision
                WHEN h.official_id IS NOT NULL THEN 'REGISTER_CONFLICT'
                WHEN x.official_id IS NULL THEN 'NO_OFFICIAL_LINK'
                ELSE 'INCLUDED' END AS reason
    FROM target t JOIN v2.listing_price_area o USING(run_id)
    JOIN v2.source_payload p ON p.id=o.raw_payload_id
    LEFT JOIN v2.official_listing_mapping m ON (m.run_id,m.listing_id,m.observation_payload_id)
        =(o.run_id,o.listing_id,o.raw_payload_id)
    LEFT JOIN crosswalk x ON x.primary_kcr_apt_idx=o.source_complex_id
    LEFT JOIN v2.official_register_conflict h ON (h.run_id,h.observation_payload_id,h.official_id)
        =(o.run_id,o.raw_payload_id,x.official_id)
    WHERE o.trade_type='매매' AND o.price_parse_status='PARSED'
      AND o.price_provenance='SOURCE_PARSED' AND o.price_amount_krw>0
)
\if :{?queue}
SELECT * FROM rated WHERE reason<>'INCLUDED' ORDER BY region,housing_type,reason,listing_id;
\else
SELECT day, run_id, region, housing_type, reason, count(*) AS observations,
       count(*) FILTER (WHERE reason='INCLUDED') AS included,
       round(100.0*count(*) FILTER (WHERE reason='INCLUDED')/count(*),2) AS inclusion_pct
FROM rated GROUP BY GROUPING SETS ((day,run_id),(day,run_id,reason),(day,run_id,region,housing_type))
ORDER BY region NULLS FIRST,housing_type NULLS FIRST,reason NULLS FIRST;
\endif
