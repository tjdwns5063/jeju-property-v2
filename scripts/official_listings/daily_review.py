"""Replay a collection day and atomically publish its evidence and approved links."""
import argparse
from collections import Counter
from datetime import date
from decimal import Decimal
import json
import os

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from scripts.official_listings import official_listing_trial as trial
from scripts.official_listings.official_listing_review import automatic_evidence
from scripts.official_listings.apply_official_listing_review import import_reviews, require

POLICY = 'official-daily-detail-area-v3'
BASELINE = trial.ROOT / 'artifacts/official-listing-review-20261122/summary.json'


def single_candidate_policy(decision):
    candidates = decision['candidates']
    if decision['status'] != 'REVIEW' or len(candidates) != 1:
        return None
    candidate = candidates[0]
    if decision['reason'] == 'ADDRESS_CANDIDATES_REQUIRE_REVIEW':
        return 'official-single-address-v1'
    if (decision['reason'] == 'NO_EXACT_ADDRESS' and candidate['name_similarity'] == 100
            and candidate['area'] == 'MATCH' and candidate['building'] != 'CONFLICT'):
        return 'official-single-name-area-v1'
    return None


def exact_address_link(d, card_address, fields, matcher, codes):
    keys = set(d['address_keys'])
    if not keys:
        values = [card_address]
        for label in ('소재지', '도로명주소', '지번주소'):
            values.extend(fields.get(label, ()))
        districts = set()
        for value in values:
            key, district = trial.recover_address(value, codes)
            if key:
                keys.add(key)
            if district:
                districts.add(district)
        if not keys:
            policy = single_candidate_policy(d)
            return (policy, d['candidates'][0], []) if policy else None
    else:
        districts = set()
    clues = trial.OfferClues(d['normalized_name'], frozenset(keys), building=d['building'],
                             exclusive_area=Decimal(d['exclusive_area_m2']) if d['exclusive_area_m2'] else None,
                             original_name=d['raw_title'])
    candidates = matcher.decide(clues)['candidates']
    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    official_districts = matcher.complexes[candidate['official_id']].districts
    for district in districts:
        # An eup/myeon code ending in 00 includes the ri codes under it.
        if district not in official_districts and not (
            district.endswith('00') and any(code[:-2] == district[:-2] for code in official_districts)
        ):
            return None
    if d['reason'] == 'SOURCE_FIELDS_CONFLICT':
        policy = 'official-address-source-conflict-v1'
    elif candidate['area'] == 'CONFLICT' or candidate['building'] == 'CONFLICT':
        policy = 'official-address-register-conflict-v1'
    else:
        policy = 'official-single-address-v1'
    return policy, candidate, sorted(keys)


def publish_single_candidates(conn, run_id, decisions, by_offer, inputs, apply, matcher, codes):
    batches = {}
    pending = [d for d in decisions if by_offer[d['offer_id']]['trade_type'] == '매매'
               and not by_offer[d['offer_id']]['method'] and not d['official_id']]
    payload_ids = {d['detail_payload_id'] for d in pending if not d['address_keys'] and d['detail_payload_id']}
    details = {row['id']: row['fields'] if row['fields'] is not None else trial.parse_listing_match_fields(row['body'] or '')
               for row in conn.execute("""
                   SELECT id, raw_json->'listing_match_fields' AS fields,
                          CASE WHEN NOT (raw_json ? 'listing_match_fields') THEN raw_body END AS body
                   FROM v2.source_payload WHERE id=ANY(%s)
               """, (list(payload_ids),))}
    for d in pending:
        r = by_offer[d['offer_id']]
        if r['prior_decision'] in ('DEFERRED', 'EXCLUDED'):
            continue
        link = exact_address_link(d, r['card_address'], details.get(d['detail_payload_id'], {}), matcher, codes)
        if not link:
            continue
        policy, candidate, keys = link
        if not keys and r['effective_area_status'] in ('CARD_AREA_CONFLICT', 'DETAIL_AREA_CONFLICT'):
            continue
        oid = candidate['official_id']
        if r['prior_id'] and r['prior_id'] != oid:
            continue
        if r['oid'] and not (r['oid'] == oid and d['reason'] == 'REGISTER_CONFLICT'):
            continue
        evidence = json.dumps(dict(reason=d['reason'], candidate=candidate,
                                   detail_payload_id=d.get('detail_payload_id'),
                                   address_keys=keys), ensure_ascii=False)
        batches.setdefault(policy, []).append((d['offer_id'], d['observation_payload_id'],
                                                oid, 'LINKED', None, evidence))
    if apply:
        for policy, batch in batches.items():
            import_reviews(conn, (run_id, policy, inputs['public-15106861.download'], batch), automatic=True)
    return {policy: len(batch) for policy, batch in batches.items()}


def review(conn, day, apply):
    run = conn.execute("""
        SELECT d.run_id FROM v2.daily_complete_list_run d JOIN v2.crawl_run r ON r.id=d.run_id
        WHERE d.day=%s AND r.is_scope_complete AND r.error_count=0 AND r.status='COMPLETED'
          AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
    """, (day,)).fetchone()
    require(run, '완전 수집 실행을 확인할 수 없습니다.')
    run_id = run['run_id']
    existing = conn.execute('SELECT summary, decisions, inputs FROM v2.official_daily_review WHERE run_id=%s',
                            (run_id,)).fetchone()
    rows = conn.execute("""
        WITH x AS (
          SELECT c.primary_kcr_apt_idx, min(m.identifier_value) oid
          FROM v2.complex_mapping m JOIN v2.complex c ON c.id=m.complex_id
          WHERE m.provider='REB' AND m.identifier_type='REB_COMPLEX_ID' AND m.scope_key='NATIONAL_REB'
            AND m.match_status='CONFIRMED' AND m.valid_to IS NULL
          GROUP BY 1 HAVING count(*)=1
        )
        SELECT l.source_offer_id, o.trade_type, o.effective_area_status, o.area_basis, x.oid,
               substring(card.raw_json->>'raw_html' from '<span class=.address.>[^<]*<em>[^<]*</em>[^<]*<em>([^<]*)</em>') AS card_address,
               old.official_id AS baseline_id, prior.official_id AS prior_id, prior.decision AS prior_decision, current.method, current.official_id AS current_id
        FROM v2.listing_price_area o JOIN v2.listing l ON l.id=o.listing_id
        LEFT JOIN v2.source_payload card ON card.id=o.raw_payload_id
        LEFT JOIN x ON x.primary_kcr_apt_idx=o.source_complex_id
        LEFT JOIN v2.official_listing_mapping old ON old.listing_id=l.id AND old.run_id=57
          AND old.decision='LINKED'
        LEFT JOIN LATERAL (
            SELECT m.official_id,m.decision FROM v2.official_listing_mapping m
            JOIN v2.crawl_run prev ON prev.id=m.run_id
            WHERE m.listing_id=l.id AND m.run_id<>o.run_id AND prev.finished_at<=o.observed_at
            ORDER BY prev.finished_at DESC,m.run_id DESC LIMIT 1
        ) prior ON TRUE
        LEFT JOIN v2.official_listing_mapping current ON current.listing_id=l.id AND current.run_id=o.run_id
        WHERE o.run_id=%s AND l.provider='KCR'
    """, (run_id,)).fetchall()
    by_offer = {r['source_offer_id']: r for r in rows}
    require(day >= date(2026, 11, 23), '공식 자료 확보 이후 관측이 필요합니다.')
    inputs = trial.read_json(BASELINE)['input_sha256']
    for name, digest in inputs.items():
        path = trial.RELATIONSHIPS if name == 'decisions.json' else trial.RAW / name
        require(trial.digest_file(path) == digest, f'공식 자료 변경: {name}')
    codes = trial.legal_codes(trial.RAW)
    cases = trial.read_json(trial.RELATIONSHIPS)['cases']
    matcher = trial.OfficialListingMatcher(trial.load_catalog(trial.RAW, cases, codes))
    if existing:
        require(inputs == existing['inputs'], '기존 검토의 공식 자료 버전이 다릅니다.')
        additions = publish_single_candidates(conn, run_id, existing['decisions'], by_offer, inputs, apply, matcher, codes)
        return dict(existing['summary'], new_single_candidate_links=additions)
    reference = {r["id"]: r["v2"]["proposed_official_id"] for r in cases
                 if r["v2"]["identity"] == "CONFIRMED" and r["v2"]["relationship"] == "1:1"}
    summary, decisions = trial.compare(conn, day, matcher, codes, reference)
    counts, cohort, cohort_without = Counter(), Counter(), Counter()
    batch = []
    for d in decisions:
        r = by_offer[d['offer_id']]
        oid = d['official_id']
        reason = d['reason']
        if r['method']:
            outcome = 'EXISTING' if oid == r['current_id'] else 'EXISTING_REVIEW'
        elif r['effective_area_status'] in ('CARD_AREA_CONFLICT', 'DETAIL_AREA_CONFLICT'):
            outcome = r['effective_area_status']
        elif oid and (r['prior_decision'] in ('DEFERRED', 'EXCLUDED') or
                      any(ref and ref != oid for ref in (r['oid'], r['prior_id']))):
            outcome = 'CHANGED_REVIEW'
        elif oid and reason in ('ADDRESS_AND_NAME', 'ADDRESS_BUILDING_AND_AREA', 'ADDRESS_NAME_AND_BUILDING'):
            outcome = 'SAME' if oid == r['oid'] else 'NEW'
            batch.append((d['offer_id'], d['observation_payload_id'], oid, 'LINKED', None, automatic_evidence(d, inputs)))
        else:
            outcome = 'BUILDING_REVIEW' if oid else d['status']
        d.update(outcome=outcome, crosswalk_id=r['oid'], baseline_id=r['baseline_id'],
                 prior_id=r['prior_id'], prior_decision=r['prior_decision'], existing_method=r['method'], existing_id=r['current_id'])
        counts[outcome] += 1
        if r['baseline_id'] and r['trade_type'] == '매매':
            cohort[outcome] += 1
            if not r['oid']:
                cohort_without[outcome] += 1
    sale_areas = Counter(row['area_basis'] or row['effective_area_status']
                         for row in rows if row['trade_type'] == '매매')
    summary.update(policy=POLICY, sale_area_counts=dict(sale_areas), outcomes=dict(counts), baseline_sales=dict(cohort),
                   baseline_sales_without_crosswalk=dict(cohort_without))
    if apply:
        if batch:
            import_reviews(conn, (run_id, POLICY, inputs['public-15106861.download'], batch), automatic=True)
        conn.execute('INSERT INTO v2.official_daily_review(run_id,policy,inputs,summary,decisions) VALUES (%s,%s,%s,%s,%s)',
                     (run_id, POLICY, Jsonb(inputs), Jsonb(summary), Jsonb(decisions)))
    additions = publish_single_candidates(conn, run_id, decisions, by_offer, inputs, apply, matcher, codes)
    return dict(summary, new_single_candidate_links=additions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', type=date.fromisoformat, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with psycopg.connect(port=os.getenv('PGPORT','5433'), dbname=os.getenv('PGDATABASE','jeju_property_v2'),
                         host=os.getenv('PGHOST','127.0.0.1'), user=os.getenv('PGUSER','jeju_v2'),
                         row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        if args.apply:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('v2.official_listing_mapping.import'))")
        else:
            conn.execute('SET TRANSACTION READ ONLY')
        summary = review(conn, args.day, args.apply)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
