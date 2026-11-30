"""Replay a collection day and atomically publish its evidence and approved links."""
import argparse
from collections import Counter
from datetime import date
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


def review(conn, day, apply):
    run = conn.execute("""
        SELECT d.run_id FROM v2.daily_complete_list_run d JOIN v2.crawl_run r ON r.id=d.run_id
        WHERE d.day=%s AND r.is_scope_complete AND r.error_count=0 AND r.status='COMPLETED'
          AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
    """, (day,)).fetchone()
    require(run, '완전 수집 실행을 확인할 수 없습니다.')
    run_id = run['run_id']
    existing = conn.execute('SELECT summary FROM v2.official_daily_review WHERE run_id=%s',
                            (run_id,)).fetchone()
    if existing:
        return existing['summary']
    require(day >= date(2026, 11, 23), '공식 자료 확보 이후 관측이 필요합니다.')
    inputs = trial.read_json(BASELINE)['input_sha256']
    for name, digest in inputs.items():
        path = trial.RELATIONSHIPS if name == 'decisions.json' else trial.RAW / name
        require(trial.digest_file(path) == digest, f'공식 자료 변경: {name}')
    codes = trial.legal_codes(trial.RAW)
    cases = trial.read_json(trial.RELATIONSHIPS)['cases']
    matcher = trial.OfficialListingMatcher(trial.load_catalog(trial.RAW, cases, codes))
    rows = conn.execute("""
        WITH x AS (
          SELECT c.primary_kcr_apt_idx, min(m.identifier_value) oid
          FROM v2.complex_mapping m JOIN v2.complex c ON c.id=m.complex_id
          WHERE m.provider='REB' AND m.identifier_type='REB_COMPLEX_ID' AND m.scope_key='NATIONAL_REB'
            AND m.match_status='CONFIRMED' AND m.valid_to IS NULL
          GROUP BY 1 HAVING count(*)=1
        )
        SELECT l.source_offer_id, o.trade_type, o.effective_area_status, o.area_basis, x.oid,
               old.official_id AS baseline_id, prior.official_id AS prior_id, prior.decision AS prior_decision, current.method, current.official_id AS current_id
        FROM v2.listing_price_area o JOIN v2.listing l ON l.id=o.listing_id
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
        WHERE o.run_id=%s
    """, (run_id,)).fetchall()
    by_offer = {r['source_offer_id']: r for r in rows}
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
    return summary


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
