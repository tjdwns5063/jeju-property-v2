"""Minimal V2 read model: KCR complex -> area -> asking + verified MOLIT gap.

Price comparisons use explicit approvals or the released graph scope.
All queries use the V2 read-only database connection.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query

from .date_range import enforce_row_limit, validate_start_date
from ..db import connection
from ..domain.graph_price_mapping import graph_price_mapping, trade_signature
from ..domain.price_response import POLICY_VERSION, compare_prices
from ..domain.rules import AREA_TOLERANCE_M2, KST, transaction_window_bounds
from ..domain.asking import classify_run, classify_runs, select_area
from collections import Counter, defaultdict

ASKING_POLICY_VERSION = "kcr-asking-detail-area-2026-11"

router = APIRouter(prefix="/api/v2", tags=["v2-price-domain"])


def _unavailable(exc: Exception) -> None:
    raise HTTPException(status_code=503, detail="V2 price data unavailable") from exc


@router.get("/complexes")
def search_complexes(query: str = Query(default="", max_length=120),
                     limit: int = Query(default=25, ge=1, le=100),
                     offset: int = Query(default=0, ge=0)) -> dict:
    """A KCR-anchored directory; an unlinked complex is still visible."""
    sql = """
        SELECT c.primary_kcr_apt_idx AS kcr_apt_idx, c.name, c.address,
          (SELECT count(*) FROM v2.complex_area_type a
            WHERE a.provider='KCR' AND a.source_complex_id=c.primary_kcr_apt_idx
              AND a.source_area_id IS NOT NULL AND a.exclusive_area_m2>0
              AND a.verification_basis='KCR_AREA_TYPE') AS verified_area_type_count,
          EXISTS(SELECT 1 FROM v2.complex_mapping m
            WHERE m.complex_id=c.id AND m.provider='MOLIT'
              AND m.identifier_type='APT_SEQ'
              AND m.match_status='CONFIRMED' AND m.valid_to IS NULL) AS has_molit_mapping
        FROM v2.complex c
        WHERE c.primary_kcr_apt_idx IS NOT NULL
          AND (%s='' OR coalesce(c.name,'') ILIKE '%%' || %s || '%%'
                    OR coalesce(c.address,'') ILIKE '%%' || %s || '%%')
        ORDER BY c.name NULLS LAST, c.primary_kcr_apt_idx
        LIMIT %s OFFSET %s
    """
    try:
        with connection() as conn:
            rows = conn.execute(sql, (query, query, query, limit, offset)).fetchall()
        _, graph = graph_price_mapping()
        items = []
        for row in rows:
            item = dict(row)
            item["has_graph_mapping"] = item["kcr_apt_idx"] in graph
            items.append(item)
        return {"items": items, "returned": len(items)}
    except Exception as exc:
        _unavailable(exc)


def _complex(conn, apt_idx: str) -> dict:
    row = conn.execute(
        "SELECT id, primary_kcr_apt_idx, name, address FROM v2.complex "
        "WHERE primary_kcr_apt_idx=%s", (apt_idx,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Unknown KCR complex")
    return dict(row)


@router.get("/complexes/kcr/{apt_idx}/areas")
def complex_areas(apt_idx: str) -> dict:
    """Only KCR-verified EXCLUSIVE areas are eligible for comparisons."""
    sql = """
       SELECT source_area_id, area_name, exclusive_area_m2, supply_area_m2
       FROM v2.complex_area_type
       WHERE provider='KCR' AND source_complex_id=%s
         AND source_area_id IS NOT NULL
         AND verification_basis='KCR_AREA_TYPE' AND exclusive_area_m2>0
       ORDER BY exclusive_area_m2, source_area_id
    """
    try:
        with connection() as conn:
            item = _complex(conn, apt_idx)
            rows = conn.execute(sql, (apt_idx,)).fetchall()
        return {
            "complex": {"kcr_apt_idx": apt_idx, "name": item["name"], "address": item["address"]},
            "items": [{
                "source_area_id": row["source_area_id"],
                "name": row["area_name"],
                "exclusive_area_m2": str(row["exclusive_area_m2"]),
                "supply_area_m2": str(row["supply_area_m2"]) if row["supply_area_m2"] is not None else None,
            } for row in rows],
            "area_rule": f"VERIFIED_EXCLUSIVE_AREA;TOLERANCE_{AREA_TOLERANCE_M2}_M2",
        }
    except HTTPException:
        raise
    except Exception as exc:
        _unavailable(exc)


@router.get("/complexes/kcr/{apt_idx}/comparison")
def complex_comparison(
    apt_idx: str,
    area_m2: Decimal = Query(gt=0),
    window_days: int = Query(default=90),
    as_of: date | None = None,
    start_date: date | None = None,
    source_area_id: str | None = None,
) -> dict:
    """Use a current explicit approval or a released graph scope.

    Reference defaults to the most recent *complete LIST day*, not the server
    clock, so a historical snapshot is never presented as a new observation.
    """
    validate_start_date(start_date, as_of)
    if window_days not in (30, 60, 90, 180, 365):
        raise HTTPException(status_code=422, detail="window_days must be 30, 60, 90, 180, or 365")
    try:
        with connection() as conn:
            item = _complex(conn, apt_idx)
            area_id = select_area(conn, apt_idx, area_m2, source_area_id)
            ref_day = as_of
            if ref_day is None:
                latest = conn.execute("SELECT max(day) AS day FROM v2.daily_complete_list_run").fetchone()
                ref_day = latest["day"]
            start_day = start_date or (transaction_window_bounds(ref_day, window_days)[0] if ref_day else None)
            run = None
            if ref_day is not None:
                run = conn.execute(
                    "SELECT run_id, finished_at FROM v2.daily_complete_list_run WHERE day=%s",
                    (ref_day,),
                ).fetchone()
            asking = []
            if run is not None:
                asking = [int(row['price_amount_krw']) for row in classify_run(conn, run['run_id'], source_complex_id=apt_idx)
                          if row['exclusion_reason'] is None and row['source_complex_id'] == apt_idx
                          and area_id is not None and row['source_area_id'] == area_id]

            mappings = conn.execute("""
                SELECT scope_key AS region_code, identifier_value AS apt_seq
                FROM v2.complex_mapping
                WHERE complex_id=%s AND provider='MOLIT' AND identifier_type='APT_SEQ'
                  AND match_status='CONFIRMED' AND valid_to IS NULL
                ORDER BY scope_key, identifier_value
            """, (item["id"],)).fetchall()
            graph_version, graph = graph_price_mapping()
            graph_scope = graph.get(apt_idx, {}) if not mappings else {}
            transactions = []
            scope_drift = False
            if (run is not None or start_date is not None) and mappings:
                rows = conn.execute("""
                    SELECT t.contract_date, t.deal_amount_krw
                    FROM v2.transaction_eligible_sale t
                    JOIN v2.complex_mapping m
                      ON m.provider='MOLIT' AND m.identifier_type='APT_SEQ'
                     AND m.match_status='CONFIRMED' AND m.valid_to IS NULL
                     AND m.identifier_value=t.apt_seq AND m.scope_key=t.region_code
                    WHERE m.complex_id=%s
                      AND t.contract_date BETWEEN %s AND %s
                      AND abs(t.exclu_use_ar-%s)<=%s
                """, (item["id"], start_day, ref_day, area_m2, AREA_TOLERANCE_M2)).fetchall()
                transactions = rows
            elif (run is not None or start_date is not None) and graph_scope and area_id is not None:
                rows = conn.execute("""
                    SELECT apt_seq, apt_name, umd_cd, land_cd, jibun, build_year, contract_date,
                           exclu_use_ar, road_nm, deal_amount_krw,
                           source_item->>'roadNmBonbun' AS main,
                           source_item->>'roadNmBubun' AS sub,
                           source_item->>'aptDong' AS dong
                    FROM v2.transaction_eligible_sale
                    WHERE region_code='50110' AND apt_seq=ANY(%s)
                      AND contract_date BETWEEN %s AND %s
                """, (list(graph_scope), start_day, ref_day)).fetchall()
                scope_drift = any(trade_signature(row) not in graph_scope[row["apt_seq"]] for row in rows)
                if not scope_drift:
                    areas = conn.execute("""
                        SELECT source_area_id, exclusive_area_m2
                        FROM v2.complex_area_type
                        WHERE provider='KCR' AND source_complex_id=%s
                          AND source_area_id IS NOT NULL AND exclusive_area_m2>0
                          AND verification_basis='KCR_AREA_TYPE'
                    """, (apt_idx,)).fetchall()
                    for row in rows:
                        hits = [a["source_area_id"] for a in areas
                                if abs(a["exclusive_area_m2"] - row["exclu_use_ar"]) <= AREA_TOLERANCE_M2]
                        if hits == [area_id]:
                            transactions.append(row)


        result = compare_prices(
            has_complete_run=run is not None,
            asking=asking,
            confirmed_mapping_count=len(mappings) + len(graph_scope),
            transactions=[int(row["deal_amount_krw"]) for row in transactions],
        )
        points = Counter((row["contract_date"],int(row["deal_amount_krw"])) for row in transactions)
        enforce_row_limit(len(points))
        if scope_drift:
            result["status"] = "GRAPH_SCOPE_REVIEW_REQUIRED"
        return {
            "complex": {"kcr_apt_idx": apt_idx, "name": item["name"], "address": item["address"]},
            "reference_date": ref_day.isoformat() if ref_day is not None else None,
            "area_m2": str(area_m2),
            "source_area_id": area_id,
            "asking_policy_version": ASKING_POLICY_VERSION,
            "asking_evidence_note": "이관 payload 저장 시각은 개별 V1 상세 수집 시각이나 전체 변경 이력을 증명하지 않습니다.",
            "area_tolerance_m2": str(AREA_TOLERANCE_M2),
            "transaction_window_days": (ref_day - start_date).days + 1 if start_date else window_days,
            "transaction_start_date": start_day.isoformat() if start_day is not None else None,
            "asking_run_id": run["run_id"] if run else None,
            "mapping": {
                "status": "CONFIRMED" if mappings else "GRAPH_LINKED" if graph_scope else "UNMAPPED",
                "graph_version": graph_version if graph_scope else None,
                "graph_source_keys": [{"region_code": "50110", "apt_seq": seq} for seq in graph_scope],
                "confirmed_source_keys": [dict(row) for row in mappings],
            },
            **result,
            "transaction_points": [
                {"date": day.isoformat(), "amount_krw": str(amount), "sample_count": count}
                for (day, amount), count in sorted(points.items())
            ],
            "note": "가격은 수집 시점의 호가와 과거 실거래의 중앙값입니다. 거래 체결일과 호가 관측일이 다르며, 미관측 날짜를 보간하지 않습니다.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        _unavailable(exc)


@router.get("/asking-availability")
def asking_availability(start_date: date | None = None, as_of: date | None = None) -> dict:
    """Find the latest eligible day per complex and source area."""
    validate_start_date(start_date, as_of)
    end = as_of or datetime.now(KST).date()
    start = start_date or end - timedelta(days=min(364, end.toordinal() - 1))
    availability = defaultdict(dict)
    parsed_details = {}
    try:
        with connection() as conn:
            candidates = conn.execute("""
                SELECT d.day, d.run_id, o.source_complex_id, o.source_area_id, o.listing_id
                FROM v2.daily_complete_list_run d
                JOIN v2.crawl_run r ON r.id=d.run_id
                JOIN v2.listing_price_area o ON o.run_id=d.run_id
                WHERE d.day BETWEEN %s AND %s
                  AND (r.scope_json->'duplicate_audit'->>'conflicting_offer_count')::int = 0
                  AND o.source_complex_id IS NOT NULL AND o.source_area_id IS NOT NULL
                  AND o.effective_area_status='VERIFIED' AND o.trade_type='매매'
                  AND o.price_provenance='SOURCE_PARSED' AND o.price_parse_status='PARSED'
                  AND o.price_amount_krw>0
                ORDER BY d.day DESC, d.run_id, o.listing_id
            """, (start, end)).fetchall()
            runs = {}
            for row in candidates:
                key = (row['day'], row['run_id'])
                pair = (row['source_complex_id'], row['source_area_id'])
                runs.setdefault(key, {}).setdefault(pair, []).append(row['listing_id'])
            for (day, run_id), pairs in runs.items():
                age = (end - day).days
                pending = {pair: ids for pair, ids in pairs.items()
                           if pair[1] not in availability.get(pair[0], {})}
                while pending:
                    batch = [listing_id for ids in pending.values() for listing_id in ids[:4]]
                    for row in classify_run(conn, run_id, listing_ids=batch, parsed_details=parsed_details):
                        if row['exclusion_reason'] is None:
                            complex_id, area_id = row['source_complex_id'], row['source_area_id']
                            availability[complex_id][area_id] = age
                            pending.pop((complex_id, area_id), None)
                    pending = {pair: ids[4:] for pair, ids in pending.items() if len(ids) > 4}
        return {"asking_area_age_days": dict(availability)}
    except Exception as exc:
        _unavailable(exc)


@router.get("/data-quality")
def data_quality() -> dict:
    """Evidence for deciding what can be shown, rather than a fake completeness %."""
    sql = """
      SELECT
        (SELECT count(*) FROM v2.complex) AS complexes,
        (SELECT count(*) FROM v2.complex_area_type
           WHERE verification_basis='KCR_AREA_TYPE' AND exclusive_area_m2>0) AS verified_source_area_types,
        (SELECT count(*) FROM v2.daily_complete_list_run) AS observed_days,
        0 AS verified_daily_sale_memberships,
        (SELECT count(*) FROM v2.listing_observation
           WHERE source_complex_id IS NULL) AS observations_without_source_complex,
        (SELECT count(*) FROM v2.complex_mapping
           WHERE provider='MOLIT' AND identifier_type='APT_SEQ'
             AND match_status='CONFIRMED' AND valid_to IS NULL) AS confirmed_molit_source_keys,
        (SELECT count(*) FROM v2.transaction_eligible_sale) AS uncancelled_current_transactions,
        (SELECT max(day) FROM v2.daily_complete_list_run) AS latest_complete_list_day
    """
    try:
        with connection() as conn:
            result = dict(conn.execute(sql).fetchone())
            runs = conn.execute("SELECT day,run_id FROM v2.daily_complete_list_run ORDER BY day").fetchall()
            parsed_details = {}
            # Bounded batches avoid a separate set of payload queries for every
            # run and avoid retaining all historical classification dictionaries.
            reasons = Counter()
            asking_days = []
            today = datetime.now(KST).date()
            availability = {}
            for offset in range(0, len(runs), 3):
                batch = runs[offset:offset + 3]
                per_run = defaultdict(list)
                batch_days = {r['run_id']: r['day'] for r in batch}
                for row in classify_runs(conn, [r['run_id'] for r in batch],
                                         parsed_details=parsed_details):
                    per_run[row['run_id']].append(row)
                    reasons[row['exclusion_reason'] or 'INCLUDED'] += 1
                    age = (today - batch_days[row['run_id']]).days
                    if 0 <= age < 180 and row['exclusion_reason'] is None:
                        areas = availability.setdefault(row['source_complex_id'], {})
                        # Most recent eligible date wins; never replace it with older data.
                        old = areas.get(row['source_area_id'])
                        if old is None or age < old:
                            areas[row['source_area_id']] = age
                for run in batch:
                    rows = per_run.get(run['run_id'], [])
                    asking_days.append({'date': run['day'].isoformat(), 'run_id': run['run_id'],
                        'observation_count': len(rows),
                        'included': sum(r['exclusion_reason'] is None for r in rows)})
            result['verified_daily_sale_memberships'] = reasons.get('INCLUDED', 0)
            result['asking_observation_count'] = sum(reasons.values())
            result['asking_decisions'] = dict(reasons)
            result['asking_days'] = asking_days
            result['asking_area_age_days'] = availability
            result['asking_policy_version'] = ASKING_POLICY_VERSION
            result['asking_evidence_note'] = '이관 payload 저장 시각은 개별 V1 상세 수집 시각이나 전체 변경 이력을 증명하지 않습니다.'
        if result["latest_complete_list_day"] is not None:
            result["latest_complete_list_day"] = result["latest_complete_list_day"].isoformat()
        result["molit_mapping_policy"] = "MANUAL_VERIFIED_ONLY"
        result["policy_version"] = POLICY_VERSION
        return result
    except Exception as exc:
        _unavailable(exc)


@router.get('/data-quality/runs/{run_id}/observations')
def asking_observation_evidence(run_id: int, listing_id: int | None = None,
                                offset: int = Query(default=0, ge=0),
                                limit: int = Query(default=100, ge=1, le=1000)) -> dict:
    """Reproducible evidence and decision for individual stored observations."""
    try:
        with connection() as conn:
            total = conn.execute("""SELECT count(*) AS n FROM v2.listing_observation
                WHERE run_id=%s AND (%s::bigint IS NULL OR listing_id=%s)""",
                (run_id, listing_id, listing_id)).fetchone()['n']
            ids = conn.execute("""SELECT listing_id FROM v2.listing_observation
                WHERE run_id=%s AND (%s::bigint IS NULL OR listing_id=%s)
                ORDER BY listing_id OFFSET %s LIMIT %s""",
                (run_id, listing_id, listing_id, offset, limit)).fetchall()
            rows = classify_run(conn, run_id, listing_ids=[r['listing_id'] for r in ids]) if ids else []
        return {'run_id': run_id, 'total': total, 'items': [{
            'listing_id': r['listing_id'], 'source_offer_id': r['source_offer_id'],
            'source_complex_id': r['source_complex_id'], 'source_area_id': r['source_area_id'],
            'evidence_grade': r['evidence_grade'], 'payload_id': r['evidence_payload_id'],
            'payload_sha256': r['evidence_sha256'], 'evidence_reason': r['evidence_reason'],
            'exclusion_reason': r['exclusion_reason'],
            'exclusive_area_m2': r['exclusive_area_m2'], 'area_status': r['effective_area_status'],
            'area_basis': r['area_basis'], 'area_detail_status': r['area_detail_status'],
            'area_detail_payload_id': r['area_detail_payload_id'],
            'area_detail_fetched_at': r['area_detail_fetched_at'],
            'description_area_candidate_m2': r['description_area_candidate_m2']
        } for r in rows],
        'evidence_note': '이관 payload 저장 시각은 개별 상세 수집 시각이나 전체 변경 이력을 증명하지 않습니다.'}
    except Exception as exc:
        _unavailable(exc)
