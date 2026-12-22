"""Read-only KCR history. Each request owns a repeatable snapshot."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import Literal
import re

from fastapi import APIRouter, HTTPException, Query

from ..db import connection
from ..domain.ad_changes import POLICY
from ..domain.ad_history import evidence, replay
from .identity import Mode
from .v2_official import OfficialId

router = APIRouter(prefix="/api/v2", tags=["ad-history"])

RUNS = """
WITH eligible AS (
 SELECT id run_id, (finished_at AT TIME ZONE 'Asia/Seoul')::date AS day, finished_at,
        imported_row_count, ARRAY(SELECT DISTINCT code FROM
        jsonb_array_elements_text(scope_json->'areaid2_codes') codes(code) ORDER BY code) AS scope
 FROM v2.crawl_run
 WHERE provider='KCR' AND kind='LIST_COLLECTION' AND status='COMPLETED'
   AND is_scope_complete AND error_count=0 AND finished_at IS NOT NULL
   AND expected_scope_count=33 AND completed_scope_count=33
   AND scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
   AND imported_row_count>0 AND imported_row_count=distinct_offer_count
)
SELECT DISTINCT ON (day) *,count(*) OVER (PARTITION BY day) AS valid_runs
FROM eligible WHERE cardinality(scope)=33 AND day<=%(end)s
ORDER BY day DESC,finished_at DESC,run_id DESC
"""

# D11 first change after the observation day's cutoff restores the before image.
DAYS = """
WITH days AS MATERIALIZED (
 SELECT run_id,day,(day+1)::timestamp AT TIME ZONE 'Asia/Seoul' AS boundary,
        CASE WHEN %(latest)s THEN now() ELSE least(now(),(day+1)::timestamp AT TIME ZONE 'Asia/Seoul') END cutoff
 FROM unnest(%(ids)s::bigint[],%(days)s::date[]) d(run_id,day)
)
"""
LINKS = (
    DAYS
    + """
, versions AS MATERIALIZED (
 SELECT c.primary_kcr_apt_idx cid,m.* FROM v2.mapping_versions m JOIN v2.complex c ON c.id=m.complex_id
 WHERE provider='REB' AND identifier_type='REB_COMPLEX_ID' AND scope_key='NATIONAL_REB'
)
SELECT run_id,cid,min(identifier_value) oid,bool_or(recorded_at IS NULL) legacy
FROM days JOIN versions ON valid_from<boundary AND (valid_to IS NULL OR valid_to>=boundary)
 AND (recorded_at IS NULL OR recorded_at<cutoff) AND (replaced_at IS NULL OR replaced_at>=cutoff)
 AND (acquired_at IS NULL OR acquired_at<cutoff)
GROUP BY run_id,cid HAVING count(*)=1 AND min(match_status)='CONFIRMED'
"""
)
ROWS = (
    DAYS
    + """
, undo AS MATERIALIZED (
 SELECT DISTINCT ON (row_key) row_key,previous FROM v2.identity_change i
 JOIN days d ON split_part(row_key,'/',1)=d.run_id::text
 WHERE relation_name='official_listing_mapping' AND changed_at>=d.cutoff ORDER BY row_key,id
)
SELECT d.day,o.run_id,o.listing_id,l.source_offer_id,o.raw_payload_id,o.observed_at,
 CASE WHEN o.raw_price ~ '^[0-9, .억만원천]+$' AND length(o.raw_price)<=40 THEN o.raw_price END raw_price,
 o.source_complex_id,o.trade_type,o.price_amount_krw,o.price_parse_status,o.price_provenance,
 CASE WHEN o.effective_area_status='VERIFIED' THEN o.exclusive_area_m2 END exclusive_area_m2,
 o.area_basis,a.supply_m2,o.area_detail_payload_id,a.status detail_status,
 m.decision,m.official_id,m.policy_version,m.observation_payload_id,
 p.raw_json->>'area_id' region,p.raw_json->>'raw_floor' AS floor
FROM days d JOIN v2.listing_price_area o USING(run_id)
JOIN v2.listing l ON l.id=o.listing_id AND l.provider='KCR'
LEFT JOIN v2.source_payload p ON p.id=o.raw_payload_id
LEFT JOIN v2.kcr_detail_area a ON a.payload_id=o.area_detail_payload_id
LEFT JOIN v2.official_listing_mapping cur ON (cur.run_id,cur.listing_id)=(o.run_id,o.listing_id)
LEFT JOIN undo u ON u.row_key=o.run_id::text||'/'||o.listing_id
LEFT JOIN LATERAL (
 SELECT cur.* WHERE u.row_key IS NULL
 UNION ALL SELECT r.* FROM jsonb_populate_record(NULL::v2.official_listing_mapping,u.previous) r
 WHERE u.previous IS NOT NULL
) m ON m.created_at<d.cutoff
WHERE greatest(o.observed_at,o.stored_at)<d.boundary
 AND (a.payload_id IS NULL OR greatest(a.fetched_at,a.stored_at)<=o.observed_at)
"""
)
CHANGED = """
SELECT DISTINCT listing_id FROM (
 SELECT listing_id,run_id,price_amount_krw,
 lag(price_amount_krw) OVER (PARTITION BY listing_id ORDER BY array_position(%(ids)s::bigint[],run_id)) prior
 FROM v2.listing_observation WHERE run_id=ANY(%(ids)s) AND trade_type='매매'
 AND price_provenance='SOURCE_PARSED' AND price_parse_status='PARSED' AND price_amount_krw>0
) pairs WHERE prior<>price_amount_krw AND run_id=ANY(%(window)s)
"""


def calendar(conn, as_of):
    rows = conn.execute(RUNS, {"end": as_of or date.max}).fetchall()
    if not rows:
        raise HTTPException(404, "정상 수집 이력 없음")
    return [r for r in reversed(rows) if r["scope"] == rows[0]["scope"]]


def params_for(runs, mode):
    return dict(
        ids=[r["run_id"] for r in runs],
        days=[r["day"] for r in runs],
        latest=mode == "latest",
    )


def load(conn, runs, mode, *, offer=None, oid=None, start=None):
    params = params_for(runs, mode)
    sql = ROWS
    if offer is not None:
        sql += " AND l.source_offer_id=%(offer)s"
        params["offer"] = offer
    elif oid:
        params["oid"] = oid
        params["recent"] = params["ids"][-2:]
        candidates = conn.execute(
            """
          SELECT listing_id FROM v2.official_listing_mapping WHERE official_id=%(oid)s AND run_id=ANY(%(recent)s)
          UNION SELECT (previous->>'listing_id')::bigint FROM v2.identity_change
            WHERE relation_name='official_listing_mapping' AND previous->>'official_id'=%(oid)s
          UNION SELECT listing_id FROM v2.listing_observation WHERE run_id=ANY(%(recent)s)
            AND source_complex_id IN (SELECT c.primary_kcr_apt_idx FROM v2.mapping_versions v
             JOIN v2.complex c ON c.id=v.complex_id WHERE v.identifier_value=%(oid)s)
        """,
            params,
        )
        params["selected"] = [r["listing_id"] for r in candidates]
        sql += " AND o.listing_id=ANY(%(selected)s)"
    elif start:
        params["window"] = [r["run_id"] for r in runs if r["day"] >= start]
        params["selected"] = [r["listing_id"] for r in conn.execute(CHANGED, params)]
        if not params["selected"]:
            return {}
        sql += " AND o.listing_id=ANY(%(selected)s)"
    rows = conn.execute(sql, params).fetchall()
    links = {(r["run_id"], r["cid"]): r for r in conn.execute(LINKS, params)}
    blocked = {
        (r["observation_payload_id"], r["official_id"])
        for r in conn.execute(
            DAYS
            + """
        SELECT h.* FROM v2.official_register_conflict h JOIN days USING(run_id)
        JOIN v2.official_daily_review j USING(run_id) WHERE j.created_at<cutoff
    """,
            params,
        )
    }
    detail_ids = {
        r["area_detail_payload_id"] for r in rows if r["area_detail_payload_id"]
    }
    details = {}
    for detail in conn.execute(
        """
        SELECT id,raw_json->'listing_match_fields' AS fields,
          raw_body IS NOT NULL AND raw_json->>'detail_fetch_status' IN
            ('FETCHED_WITH_COMPLEX','FETCHED_WITHOUT_COMPLEX') AS available,
          CASE WHEN raw_json->'listing_match_fields' IS NULL THEN raw_body END AS fallback
        FROM v2.source_payload WHERE id=ANY(%s)
    """,
        (list(detail_ids),),
    ):
        fields = detail["fields"] or defaultdict(list)
        if detail["fallback"]:
            for label, value in re.findall(
                r"<dt>\s*(해당동|소재지|지번주소)\s*</dt>\s*<dd[^>]*>([^<]*)",
                detail["fallback"],
            ):
                fields[label].append(value.strip())
        details[detail["id"]] = (*evidence(fields), bool(detail["available"]))
    grouped = defaultdict(dict)
    for row in rows:
        link = links.get((row["run_id"], row["source_complex_id"]))
        decision = row.pop("decision")
        payload = row.pop("observation_payload_id")
        if decision:
            if decision != "LINKED" or payload != row["raw_payload_id"]:
                row["official_id"] = None
            row["mapping_basis"] = decision
        elif link and (row["raw_payload_id"], link["oid"]) not in blocked:
            row.update(
                official_id=link["oid"],
                mapping_basis="REB_TIME_UNKNOWN" if link["legacy"] else "REB",
            )
        else:
            row["mapping_basis"] = "REGISTER_CONFLICT" if link else "UNLINKED"
        row["building"], row["lot"], row["detail_available"] = details.get(
            row["area_detail_payload_id"], (None, None, False)
        )
        if not row["detail_available"] or row["detail_status"] == "IDENTITY_CONFLICT":
            row["building"] = row["lot"] = row["supply_m2"] = None
        if row["detail_status"] != "DETAIL_EXCLUSIVE":
            row["supply_m2"] = None
        if not re.fullmatch(r"[\d층저중고지하상/\s.-]{1,24}", row["floor"] or ""):
            row["floor"] = None
        grouped[row["source_offer_id"]][row["run_id"]] = row
    return grouped


def snapshot(conn, as_of, mode):
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    runs = calendar(conn, as_of)
    day = runs[-1]["day"]
    return runs, dict(
        as_of=as_of or day,
        effective_day=day,
        complete=as_of in (None, day),
        run_id=runs[-1]["run_id"],
        scope=runs[-1]["scope"],
        mode=mode,
        policy=POLICY + "/history-1",
        history_start=runs[0]["day"],
        warnings=["PARTIAL_MAPPING_HISTORY", "OBSERVATION_IS_NOT_REGISTRATION"],
    )


@router.get("/ads/{offer}/history")
def history(offer: str, as_of: date | None = None, mode: Mode = "as_known") -> dict:
    with connection() as conn:
        runs, meta = snapshot(conn, as_of, mode)
        rows = load(conn, runs, mode, offer=offer).get(offer)
    if not rows:
        raise HTTPException(404, "정상 관측 없음")
    return dict(**meta, source_offer_id=offer, **replay(runs, rows))


@router.get("/official-complexes/{official_id}/ad-history")
def complex_history(
    official_id: OfficialId, as_of: date | None = None, mode: Mode = "as_known"
) -> dict:
    with connection() as conn:
        runs, meta = snapshot(conn, as_of, mode)
        grouped = load(conn, runs, mode, oid=official_id)
    counts = Counter(
        dict.fromkeys(
            ("NEW", "PRICE_DOWN", "PRICE_UP", "UNCHANGED", "UNSEEN", "REAPPEARED"), 0
        )
    )
    items = []
    for offer, rows in sorted(grouped.items()):
        current = rows.get(runs[-1]["run_id"])
        prior = rows.get(runs[-2]["run_id"]) if len(runs) > 1 else None
        if (current or prior or {}).get("official_id") != official_id:
            continue
        item = replay(runs, rows, expand=False)["timeline"][-1]
        counts.update(item["events"])
        items.append(dict(item, source_offer_id=offer))
    return dict(
        **meta,
        official_id=official_id,
        observed=len(items) - counts["UNSEEN"],
        counts=counts,
        items=items,
    )


@router.get("/ad-changes")
def changes(
    as_of: date | None = None,
    start_date: date | None = None,
    mode: Mode = "as_known",
    region: str | None = None,
    official_id: str | None = None,
    area_m2: Decimal | None = Query(None, gt=0),
    event: Literal["PRICE_UP", "PRICE_DOWN"] | None = None,
    min_krw: int = Query(0, ge=0),
    min_pct: Decimal = Query(Decimal(0), ge=0),
    sort: Literal["day", "amount", "percent"] = "day",
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    with connection() as conn:
        runs, meta = snapshot(conn, as_of, mode)
        start = start_date or meta["as_of"]
        if start > meta["as_of"]:
            raise HTTPException(422, "기준일을 확인하세요")
        grouped = load(conn, runs, mode, start=start)
    items = []
    for rows in grouped.values():
        for item in replay(runs, rows, expand=False)["timeline"]:
            if item["day"] < start or not item.get("delta_krw"):
                continue
            if event and event not in item["events"]:
                continue
            if (
                region
                and item["region"] != region
                or official_id
                and item["official_id"] != official_id
            ):
                continue
            if area_m2 and item["exclusive_area_m2"] != area_m2:
                continue
            if (
                abs(item["delta_krw"]) >= min_krw
                and abs(Decimal(item["change_pct"])) >= min_pct
            ):
                items.append(item)

    def order(item):
        key = {
            "day": item["day"],
            "amount": abs(item["delta_krw"]),
            "percent": abs(Decimal(item["change_pct"])),
        }
        return key[sort], item["day"], item["source_offer_id"]

    items.sort(key=order, reverse=True)
    return dict(
        **meta,
        start_date=start,
        total=len(items),
        offset=offset,
        limit=limit,
        items=items[offset : offset + limit],
    )
