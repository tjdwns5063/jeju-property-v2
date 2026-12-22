BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL timezone='Asia/Seoul';
WITH runs AS MATERIALIZED (
 SELECT d.day,r.id,r.parser_version,j.policy,j.decisions
 FROM v2.official_daily_runs d JOIN v2.crawl_run r ON r.id=d.run_id
 JOIN v2.official_daily_review j ON j.run_id=r.id
 WHERE (r.id in (521,528) OR r.id>=543) AND r.legacy_batch_id IS NULL
 AND r.is_scope_complete AND r.error_count=0 AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
), policy AS MATERIALIZED (
 SELECT id,(e->>'observation_payload_id')::bigint pid,e FROM runs
 CROSS JOIN LATERAL jsonb_array_elements(decisions) e
), x AS (
 SELECT c.primary_kcr_apt_idx,min(m.identifier_value) oid FROM v2.complex_mapping m
 JOIN v2.complex c ON c.id=m.complex_id WHERE m.provider='REB' AND m.identifier_type='REB_COMPLEX_ID'
 AND m.scope_key='NATIONAL_REB' AND m.match_status='CONFIRMED' AND m.valid_to IS NULL GROUP BY 1 HAVING count(*)=1
)
SELECT row_to_json(a) FROM (
 SELECT r.day,r.parser_version,r.policy,o.run_id,o.observed_at,l.source_offer_id offer,o.raw_payload_id pid,
 o.source_complex_id source,o.trade_type,
 coalesce(o.trade_type='매매' AND o.price_parse_status='PARSED' AND o.price_provenance='SOURCE_PARSED'
 AND o.price_amount_krw>0 AND o.effective_area_status='VERIFIED' AND o.exclusive_area_m2>0,false) eligible,
 o.effective_area_status, o.area_detail_payload_id,
 CASE WHEN dp.raw_json->'listing_match_fields' IS NULL THEN
 (SELECT string_agg(v[1],'') FROM regexp_matches(dp.raw_body,'(<dt>\s*(?:소재지|해당동|전용면적|지번주소)\s*</dt>\s*<dd[^>]*>.*?</dd>)','g') v) END fallback,
 lp.raw_json->>'raw_title' title,o.exclusive_area_m2 area,
 dp.id detail,dp.fetched_at,dp.stored_at,dp.raw_json->'listing_match_fields' fields,
 substring(dp.raw_body from '<dt>\s*해당층/총층\s*</dt>\s*<dd[^>]*>([^<]*)') floor,
 substring(dp.raw_body from '<dt>\s*공급면적\s*</dt>\s*<dd[^>]*>(.*?)</dd>') supply,
 m.policy_version mapping_policy,m.created_at mapped_at,e->>'reason' reason,e->'candidates' candidates,
 CASE WHEN m.decision='LINKED' THEN m.official_id WHEN m.decision IS NULL AND h.official_id IS NULL THEN x.oid END official,
 CASE WHEN m.decision IS NOT NULL THEN m.method||'_'||m.decision WHEN h.official_id IS NOT NULL THEN 'REGISTER_CONFLICT'
 WHEN x.oid IS NOT NULL THEN 'CONFIRMED_CROSSWALK' ELSE 'NO_OFFICIAL_LINK' END path
 FROM runs r JOIN v2.listing_price_area o ON o.run_id=r.id JOIN v2.listing l ON l.id=o.listing_id
 JOIN policy p ON p.id=r.id AND p.pid=o.raw_payload_id
 JOIN v2.source_payload lp ON lp.id=p.pid
 LEFT JOIN v2.source_payload dp ON dp.id=(e->>'detail_payload_id')::bigint AND dp.fetched_at<=o.observed_at AND dp.stored_at<=o.observed_at
 LEFT JOIN v2.official_listing_mapping m ON (m.run_id,m.listing_id,m.observation_payload_id)=(o.run_id,o.listing_id,o.raw_payload_id)
 LEFT JOIN x ON x.primary_kcr_apt_idx=o.source_complex_id
 LEFT JOIN v2.official_register_conflict h ON (h.run_id,h.observation_payload_id,h.official_id)=(o.run_id,o.raw_payload_id,x.oid)
 WHERE r.id=528 OR m.official_id='50110120455389' OR o.trade_type='매매' AND o.price_parse_status='PARSED' AND o.price_provenance='SOURCE_PARSED'
 AND o.price_amount_krw>0 AND o.effective_area_status='VERIFIED' AND o.exclusive_area_m2>0
 ORDER BY r.day,p.pid
) a;
COMMIT;
