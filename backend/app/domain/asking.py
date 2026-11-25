"""Read-only evidence and eligibility for completed daily KCR observations."""
from __future__ import annotations
from collections import defaultdict

from .rules import (SourceEvidence, asking_exclusion_reason,
                    classify_complex_evidence, parse_direct_source_identity)


def classify_run(conn, run_id: int, *, source_complex_id: str | None = None,
                 listing_ids: list[int] | None = None,
                 parsed_details: dict | None = None) -> list[dict]:
    """Compatibility wrapper: preserve exact existing policy for one run."""
    return classify_runs(conn, [run_id], source_complex_id=source_complex_id,
                         listing_ids=listing_ids, parsed_details=parsed_details)


def classify_runs(conn, run_ids: list[int], *, source_complex_id: str | None = None,
                  listing_ids: list[int] | None = None,
                  parsed_details: dict | None = None) -> list[dict]:
    """Classify several completed runs with three bulk queries, not three per run.

    Only batching changes; source/time/area eligibility is still checked per
    observation. Callers should limit batch size to bound HTML memory usage.
    """
    if not run_ids or listing_ids == []:
        return []
    # A row per observation: independent arrays avoid multiplying observations
    # when a listing has multiple retained payloads.
    rows = conn.execute("""
      SELECT o.*, l.source_offer_id, l.legacy_raw_id,
        EXISTS (SELECT 1 FROM v2.complex c WHERE c.primary_kcr_apt_idx=o.source_complex_id) AS complex_exists,
        (SELECT count(*) FROM v2.complex_area_type a WHERE a.provider='KCR'
           AND a.source_complex_id=o.source_complex_id AND a.source_area_id=o.source_area_id) AS area_matches,
        EXISTS (SELECT 1 FROM v2.complex_area_type a WHERE a.provider='KCR'
           AND a.source_complex_id=o.source_complex_id AND a.source_area_id=o.source_area_id
           AND a.verification_basis='KCR_AREA_TYPE' AND a.exclusive_area_m2>0
           AND a.exclusive_area_m2=o.exclusive_area_m2) AS area_consistent,
        EXISTS (SELECT 1 FROM v2.listing_observation h WHERE h.listing_id=o.listing_id
           AND h.observed_at<=o.observed_at AND h.stored_at<=o.observed_at
           AND h.source_complex_id IS NOT NULL
           AND h.source_complex_id IS DISTINCT FROM o.source_complex_id) AS history_conflict,
        r.status='COMPLETED' AND r.is_scope_complete AND r.error_count=0
          AND r.provider='KCR' AND r.kind='LIST_COLLECTION' AND r.finished_at IS NOT NULL AS complete_run,
        (r.scope_json->'duplicate_audit'->>'conflicting_offer_count') IS NOT NULL AS duplicate_audited,
        COALESCE((r.scope_json->'duplicate_audit'->>'conflicting_offer_count')::int, 0) <> 0 AS duplicate_conflict
      FROM v2.listing_observation_area_quality o JOIN v2.listing l ON l.id=o.listing_id
      JOIN v2.crawl_run r ON r.id=o.run_id WHERE o.run_id=ANY(%s::bigint[])
        AND (%s::text IS NULL OR o.source_complex_id=%s)
        AND (%s::bigint[] IS NULL OR o.listing_id=ANY(%s::bigint[]))
      ORDER BY o.run_id, o.listing_id
    """, (run_ids, source_complex_id, source_complex_id, listing_ids, listing_ids)).fetchall()
    if not rows:
        return []
    # Without an observed ID and time no payload can be accepted or conflict.
    candidates = [r for r in rows if r['source_complex_id'] and r['observed_at'] is not None]
    legacy_ids = list({r['legacy_raw_id'] for r in candidates if r['legacy_raw_id']})
    offers = list({r['source_offer_id'] for r in candidates})
    legacy = conn.execute("""
      SELECT id,sha256,stored_at,raw_json->>'raw_id' raw_id,
             raw_json->>'kcr_offer_idx' offer_id,raw_json->>'kcr_apt_idx' complex_id
      FROM v2.source_payload WHERE provider='KCR' AND content_type='application/vnd.legacy-kcr-listing+json'
        AND raw_json->>'raw_id'=ANY(%s)
    """, (legacy_ids,)).fetchall() if legacy_ids else []
    observation_times = [r['observed_at'] for r in candidates]
    details = conn.execute("""
      SELECT id,sha256,stored_at,fetched_at,raw_body,source_uri
      FROM v2.source_payload WHERE provider='KCR' AND content_type='text/html'
       AND source_uri=ANY(%s) AND stored_at<=%s AND fetched_at<=%s
    """, ([f'https://land.jejukcr.com/offer/{v}' for v in offers],
          max(observation_times), max(observation_times))).fetchall() if observation_times else []
    sources = defaultdict(list)
    for p in legacy:
        sources[('legacy', p['raw_id'])].append(SourceEvidence('LEGACY', p['id'], p['sha256'], p['stored_at'], p['offer_id'], p['complex_id']))
    if parsed_details is None:
        parsed_details = {}
    for p in details:
        key = (p['id'], p['sha256'])
        if key not in parsed_details:
            parsed_details[key] = parse_direct_source_identity(p['raw_body'] or '')
        offer, complex_id, conflict = parsed_details[key]
        sources[('detail', p['source_uri'].rsplit('/', 1)[-1])].append(
            SourceEvidence('DIRECT', p['id'], p['sha256'], p['stored_at'], offer, complex_id, p['fetched_at'], conflict))
    result = []
    for row in rows:
        row = dict(row)
        evidence = sources[('legacy', row['legacy_raw_id'])] + sources[('detail', row['source_offer_id'])]
        decision = classify_complex_evidence(offer_id=row['source_offer_id'], complex_id=row['source_complex_id'],
                                             observed_at=row['observed_at'], evidence=evidence)
        grade = 'SOURCE_CONFLICT' if row['source_complex_id'] and row['history_conflict'] else decision.grade
        row['evidence_grade'] = grade
        row['evidence_payload_id'] = decision.payload_id
        row['evidence_sha256'] = decision.sha256
        row['evidence_reason'] = 'HISTORICAL_ID_CONFLICT' if grade != decision.grade else decision.reason
        row['exclusion_reason'] = asking_exclusion_reason(
            evidence_grade=grade, complex_exists=row['complex_exists'], source_area_id=row['source_area_id'],
            area_matches=row['area_matches'], area_status=row['effective_area_status'], area_consistent=row['area_consistent'],
            trade_type=row['trade_type'], price_provenance=row['price_provenance'],
            price_parse_status=row['price_parse_status'], amount_krw=row['price_amount_krw'],
            complete_run=bool(row['complete_run']), duplicate_conflict=bool(row['duplicate_conflict']),
            duplicate_audited=bool(row['duplicate_audited']))
        result.append(row)
    return result


def select_area(conn, apt_idx, area_m2, source_area_id=None):
    """A numeric request cannot select between different source area types."""
    from fastapi import HTTPException
    from .rules import AREA_TOLERANCE_M2
    areas = conn.execute("""SELECT source_area_id, exclusive_area_m2 FROM v2.complex_area_type
       WHERE provider='KCR' AND source_complex_id=%s AND verification_basis='KCR_AREA_TYPE'
       AND exclusive_area_m2>0 AND abs(exclusive_area_m2-%s)<=%s
       AND (%s::text IS NULL OR source_area_id=%s) ORDER BY source_area_id""",
       (apt_idx, area_m2, AREA_TOLERANCE_M2, source_area_id, source_area_id)).fetchall()
    if len(areas) > 1:
        raise HTTPException(status_code=409, detail={'reason': 'AMBIGUOUS_AREA_TYPE',
                             'source_area_ids': [row['source_area_id'] for row in areas]})
    return areas[0]['source_area_id'] if areas else None
