"""Dashboard reads keyed by the public complex ID and observed exclusive area."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from .identity import Identity, Mode, LOT_ADDRESS, area_types, coverage, nearest, trade_area
from .date_range import enforce_row_limit, validate_start_date
from ..db import connection
from ..domain.rules import median_krw
from ..domain.price_response import compare_official_prices

router = APIRouter(prefix="/api/v2", tags=["official-complexes"])
OfficialId = Annotated[str, Path(pattern=r"^[0-9]{14}$")]
Area = Annotated[Decimal, Query(gt=0, max_digits=12, decimal_places=4)]

# Use one snapshot per KST day. The cutover archive records full-scope counts
# in scope_json rather than setting is_scope_complete on those imported runs.
DAILY_RUNS = "SELECT * FROM v2.official_daily_runs"
ASKING_HISTORY = "SELECT * FROM v2.current_asking_fact"

# Current region/month snapshots include the imported V1 history and newer
# V2 refreshes. Keep the current snapshot's rows, including distinct trades
# with identical display values.
CONFIRMED_KEYS = """
        SELECT molit.scope_key, molit.identifier_value
        FROM v2.complex_mapping reb
        JOIN v2.complex_mapping molit ON molit.complex_id = reb.complex_id
        WHERE reb.provider = 'REB' AND reb.identifier_type = 'REB_COMPLEX_ID'
          AND reb.scope_key = 'NATIONAL_REB' AND reb.identifier_value = %(official_id)s
          AND reb.match_status = 'CONFIRMED' AND reb.valid_to IS NULL
          AND molit.provider = 'MOLIT' AND molit.identifier_type = 'APT_SEQ'
          AND molit.match_status = 'CONFIRMED' AND molit.valid_to IS NULL
"""

TRANSACTIONS = f"""
    WITH confirmed AS ({CONFIRMED_KEYS})
    SELECT t.region_code, t.apt_seq, t.contract_date, t.exclu_use_ar, t.deal_amount_krw,
           nullif(btrim(t.source_item->>'aptDong'),'') AS building
    FROM v2.transaction_eligible_sale t
    WHERE t.region_code = %(region)s AND nullif(btrim(t.apt_seq), '') IS NOT NULL
      AND t.exclu_use_ar > 0 AND t.deal_amount_krw > 0
      AND (
        EXISTS (SELECT 1 FROM confirmed c WHERE (c.scope_key, c.identifier_value) = (t.region_code, t.apt_seq))
        OR (NOT EXISTS (SELECT 1 FROM confirmed)
            AND t.umd_nm = %(dong)s AND t.jibun = %(jibun)s AND t.land_cd = '1'
            AND regexp_replace(lower(t.apt_name), '[[:space:][:punct:]]', '', 'g') = ANY(%(names)s)
            AND NOT EXISTS (
                SELECT 1 FROM v2.complex_mapping m
                WHERE m.provider = 'MOLIT' AND m.identifier_type = 'APT_SEQ'
                  AND m.match_status = 'CONFIRMED' AND m.valid_to IS NULL
                  AND (m.scope_key, m.identifier_value) = (t.region_code, t.apt_seq)
            ))
      )
"""

def area_key(area: Decimal) -> str:
    return format(area.normalize(), "f")


def asking_areas(identity, official_id):
    observations = identity.observations(official_id)
    return observations, area_types(observations, identity.plans(official_id))


def comparison_inputs(conn, official_id, as_of, mode):
    day = as_of or latest_day(conn) or date.today()
    mode = mode or ("as_known" if as_of else "latest")
    identity = Identity(conn, day, official_id[:5], mode)
    if official_id not in identity.catalog:
        raise HTTPException(status_code=404, detail="Unknown official complex at reference date")
    identity.load_sales(official_id)
    mapping, trades = identity.resolve(official_id)
    observations, variants = asking_areas(identity, official_id)
    item = identity.catalog[official_id].copy()
    mapping.update(mode=mode, catalog_sha256=item.pop("source_sha256"),
                   history_limitations=["PRE_AUDIT_CATALOG", "LEGACY_ACQUISITION_UNKNOWN"],
                   area_policy="exclusive-nearest-0.01-v1")
    return day, item, identity, observations, variants, mapping, trades


# Frozen D10 reference path for trade_baseline.py.
def official_trades(conn, item: dict) -> list[dict]:
    address = re.search(LOT_ADDRESS, item["address"] or "")
    names = [re.sub(r"[\s\W_]+", "", value.lower()) for value in [item["name"], *item["aliases"]]]
    dong, jibun = None, None
    if address:
        dong = " ".join(address[1].split())
        jibun = address[2]
        # With a shared address, an alias must identify only one public complex.
        names = [row["name"] for row in conn.execute("""
            SELECT DISTINCT n.name
            FROM unnest(%s::text[]) AS n(name)
            WHERE NOT EXISTS (
                SELECT 1 FROM v2.official_complex c
                CROSS JOIN LATERAL unnest(array_append(c.aliases, c.name)) AS a(value)
                WHERE c.official_id <> %s AND left(c.official_id, 5) = %s
                  AND regexp_match(regexp_replace(c.address, '[[:space:]]+', ' ', 'g'), %s)
                      = ARRAY[%s, %s]
                  AND regexp_replace(lower(a.value), '[[:space:][:punct:]]', '', 'g') = n.name
            )
        """, (names, item["official_id"], item["official_id"][:5], LOT_ADDRESS, dong, jibun)).fetchall()]
    return conn.execute(TRANSACTIONS, {
        "official_id": item["official_id"], "region": item["official_id"][:5],
        "dong": dong, "jibun": jibun, "names": names,
    }).fetchall()


def mapping_conflict(conn, item, confirmed, trades):
    if confirmed:
        return any(key['scope_key'] != item['official_id'][:5] for key in confirmed)
    keys = {(row['region_code'],row['apt_seq']) for row in trades}
    if len(keys) != 1:
        return bool(keys)
    region, seq = keys.pop()
    return conn.execute("""
        SELECT count(DISTINCT (umd_nm,jibun,land_cd)) > 1 AS conflict
        FROM v2.transaction_eligible_sale WHERE region_code=%s AND apt_seq=%s
          AND nullif(btrim(jibun),'') IS NOT NULL AND nullif(btrim(umd_nm),'') IS NOT NULL
    """, (region,seq)).fetchone()['conflict']


def latest_day(conn) -> date | None:
    return conn.execute(f"SELECT max(day) AS day FROM ({DAILY_RUNS}) d").fetchone()["day"]


def official_complex(conn, official_id: str) -> dict:
    item = conn.execute("""
        SELECT official_id, name, address, road_address, aliases, housing_type
        FROM v2.official_complex WHERE official_id = %s
    """, (official_id,)).fetchone()
    if item is None:
        raise HTTPException(status_code=404, detail="Unknown official complex")
    return item


@router.get("/official-complexes")
def official_catalog(query: Annotated[str, Query(max_length=120)] = "",
                     limit: Annotated[int, Query(ge=1, le=500)] = 100,
                     offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    with connection() as conn:
        items = conn.execute("""
            SELECT official_id, name, address, road_address, aliases, housing_type
            FROM v2.official_complex
            WHERE %s = '' OR concat_ws(' ', name, address, road_address, array_to_string(aliases, ' '))
                ILIKE '%%' || %s || '%%'
            ORDER BY name, official_id
            LIMIT %s OFFSET %s
        """, (query, query, limit, offset)).fetchall()
    return {"items": items, "returned": len(items)}


@router.get("/official-complexes/asking-availability")
def official_asking_availability(start_date: date | None = None, as_of: date | None = None) -> dict:
    validate_start_date(start_date, as_of)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        day = latest_day(conn)
        if day is None:
            return {"asking_area_age_days": {}, "latest_complete_list_day": None}
        end = as_of or day
        if as_of:
            regions = conn.execute("SELECT DISTINCT left(official_id,5) region FROM v2.official_complex")
            rows = [r for region in regions
                    for r in Identity(conn,end,region["region"],"as_known").observations()
                    if not start_date or r["day"]>=start_date]
        else:
            rows = conn.execute(f"""
                SELECT official_id, exclusive_area_m2, max(day) AS day
                FROM ({ASKING_HISTORY}) a
                WHERE day BETWEEN %s AND %s
                GROUP BY official_id, exclusive_area_m2
            """, (start_date or date.min, end)).fetchall()
    availability = {}
    for row in rows:
        areas = availability.setdefault(row["official_id"], {})
        key = area_key(row["exclusive_area_m2"])
        age = (end-row["day"]).days
        areas[key] = min(age, areas.get(key, age))
    return {"asking_area_age_days": availability, "latest_complete_list_day": day.isoformat()}


@router.get("/official-complexes/{official_id}/areas")
def official_areas(official_id: OfficialId, as_of: date | None = None, mode: Mode | None = None) -> dict:
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        day, item, _, _, variants, mapping, trades = comparison_inputs(conn, official_id, as_of, mode)
    areas = set(variants) | {trade_area(r["exclu_use_ar"], variants) for r in trades}
    return {
        "complex": item, "reference_date": day, "mapping": mapping,
        "items": [{"exclusive_area_m2": area_key(area), "variants": variants.get(area, []),
                   "aggregation": "EXCLUSIVE_ONLY"} for area in sorted(areas)],
    }


@router.get("/official-complexes/{official_id}/asking-days")
def official_asking_days(official_id: OfficialId, area_m2: Area | None = None,
                         days: Annotated[int, Query(ge=1, le=366)] = 30,
                         as_of: date | None = None, all_history: bool = False,
                         start_date: date | None = None, mode: Mode | None = None) -> dict:
    validate_start_date(start_date, as_of)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        official_complex(conn, official_id)
        end_day = as_of or latest_day(conn)
        if end_day is None:
            return {"days": []}
        start_day = start_date or (date.min if all_history else
                     end_day - timedelta(days=min(days - 1, end_day.toordinal() - 1)))
        if as_of and mode != "latest":
            identity = Identity(conn,end_day,official_id[:5],"as_known")
            prices = defaultdict(list)
            for row in identity.observations(official_id):
                if area_m2 is None or row["exclusive_area_m2"]==area_m2:
                    prices[row["day"]].append(row["price_amount_krw"])
            rows = [dict(d,samples=len(prices[d["day"]]),median=median_krw(prices[d["day"]]))
                    for d in conn.execute("SELECT day,legacy_batch_id FROM v2.official_daily_runs WHERE day BETWEEN %s AND %s",
                                          (start_day,end_day))]
        elif all_history and conn.execute("SELECT published FROM v2.price_model_state").fetchone()["published"]:
            rows = conn.execute(f"""
                SELECT d.day,d.legacy_batch_id,coalesce(p.samples,0) samples,p.median
                FROM ({DAILY_RUNS}) d LEFT JOIN v2.daily_price p
                  ON p.run_id=d.run_id AND p.official_id=%s AND p.exclusive_area_m2 IS NOT DISTINCT FROM %s
                WHERE d.day BETWEEN %s AND %s ORDER BY d.day
            """, (official_id,area_m2,start_day,end_day)).fetchall()
        else:
            rows = conn.execute(f"""
                SELECT d.day, d.legacy_batch_id, count(a.price_amount_krw) AS samples,
                    trim_scale(((percentile_disc(0.5) WITHIN GROUP (ORDER BY a.price_amount_krw))::numeric +
                    (percentile_disc(0.5) WITHIN GROUP (ORDER BY a.price_amount_krw DESC))::numeric) / 2) AS median
                FROM ({DAILY_RUNS}) d
                LEFT JOIN ({ASKING_HISTORY}) a
                  ON a.day = d.day AND a.official_id = %s
                 AND (%s::numeric IS NULL OR a.exclusive_area_m2 = %s)
                WHERE d.day BETWEEN %s AND %s
                GROUP BY d.day, d.legacy_batch_id
            """, (official_id, area_m2, area_m2, start_day, end_day)).fetchall()
    observations = {row["day"]: row for row in rows}
    if all_history and not start_date:
        start_day = min(observations, default=end_day)
    if (end_day - start_day).days >= 3660 and not start_date:
        raise HTTPException(status_code=422, detail="Select a range within 3660 days")
    items = []
    dates = sorted(observations) if start_date else (
        start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1))
    for day in dates:
        observed = observations.get(day)
        samples = observed["samples"] if observed else 0
        items.append({
            "date": day.isoformat(),
            "observed": observed is not None,
            "source": ("V1_ARCHIVE" if observed["legacy_batch_id"] is not None else "V2") if observed else None,
            "sample_size": samples,
            "median_krw": area_key(Decimal(str(observed["median"]))) if samples else None,
        })
    return {"days": items}


def asking_listings(conn, official_id: str, day: date, area_m2: Decimal | None) -> list[dict]:
    return conn.execute(f"""
        SELECT a.*, CASE m.policy_version
                   WHEN 'official-address-register-conflict-v1' THEN '주소로 연결 · 건축물대장의 동 또는 전용면적과 불일치'
                   WHEN 'official-address-source-conflict-v1' THEN '주소로 연결 · 수집 원문 정보 충돌'
                   WHEN 'official-single-name-area-v1' THEN '이름·면적 일치 · 정확한 주소 미확인'
                   WHEN 'official-single-address-v1' THEN '주소 단일 후보 · 단지명·동 추가 확인 필요'
               END AS mapping_note
        FROM ({ASKING_HISTORY}) a
        LEFT JOIN v2.official_daily_runs d ON d.day=a.day
        LEFT JOIN v2.listing l ON l.provider='KCR' AND l.source_offer_id=a.source_offer_id
        LEFT JOIN v2.official_listing_mapping m ON m.run_id=d.run_id AND m.listing_id=l.id
            AND m.official_id=a.official_id
        WHERE a.official_id = %s AND a.day = %s
          AND (%s::numeric IS NULL OR exclusive_area_m2 = %s)
        ORDER BY price_amount_krw, source_offer_id
    """, (official_id, day, area_m2, area_m2)).fetchall()


def observing_day(conn, day: date) -> bool:
    return conn.execute(f"SELECT 1 FROM ({DAILY_RUNS}) d WHERE day = %s", (day,)).fetchone() is not None


@router.get("/official-complexes/{official_id}/asking-listings")
def official_asking_listings(official_id: OfficialId, day: date, area_m2: Area | None = None,
                             as_of: date | None = None) -> dict:
    validate_start_date(day if as_of else None, as_of)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        official_complex(conn, official_id)
        observed = observing_day(conn, day)
        if as_of:
            identity = Identity(conn,as_of,official_id[:5],"as_known")
            rows = [dict(r,mapping_note=r["policy_version"]) for r in identity.observations(official_id)
                    if r["day"]==day and (area_m2 is None or r["exclusive_area_m2"]==area_m2)]
            rows.sort(key=lambda r:(r["price_amount_krw"],r["source_offer_id"]))
        else:
            rows = asking_listings(conn, official_id, day, area_m2) if observed else []
        enforce_row_limit(len(rows))
    return {
        "date": day.isoformat(), "observed": observed, "sample_size": len(rows),
        "items": [{
            "source_offer_id": row["source_offer_id"],
            "price_amount_krw": str(row["price_amount_krw"]),
            "exclusive_area_m2": area_key(row["exclusive_area_m2"]),
            "area_basis": row["area_basis"],
            "mapping_note": row["mapping_note"],
            "area_detail_payload_id": row["area_detail_payload_id"],
            "area_detail_fetched_at": row["area_detail_fetched_at"],
        } for row in rows],
    }


@router.get("/official-complexes/{official_id}/comparison")
def official_comparison(official_id: OfficialId, area_m2: Area | None = None,
                        window_days: Annotated[int, Query(ge=1, le=366)] = 90,
                        as_of: date | None = None, all_history: bool = False,
                        start_date: date | None = None, mode: Mode | None = None) -> dict:
    validate_start_date(start_date, as_of)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        day, item, identity, observations, variants, mapping, trades = comparison_inputs(
            conn, official_id, as_of, mode)
        observed = observing_day(conn, day)
        rows = [r for r in observations if r["day"]==day
                and (area_m2 is None or r["exclusive_area_m2"]==area_m2)]
        start = start_date or (date.min if all_history else
                    day - timedelta(days=min(window_days - 1, day.toordinal() - 1)))
        freshness = coverage(identity.months, start, day)
    window = [row for row in trades if start <= row["contract_date"] <= day]
    decisions = {area: nearest(area, variants) for area in {r["exclu_use_ar"] for r in window}}
    transactions = [r for r in window if area_m2 is None or
                    (decisions[r["exclu_use_ar"]][0] or r["exclu_use_ar"]) == area_m2]
    points = Counter((row["contract_date"],row["deal_amount_krw"]) for row in transactions)
    enforce_row_limit(len(points))
    mapping_status = mapping["status"]
    empty = None
    if mapping_status == "CONFLICT":
        empty = "CONFLICT"
    elif mapping_status == "UNMAPPED":
        empty = "NO_LINK_EVIDENCE"
    elif not freshness["complete"]:
        empty = "INCOMPLETE_COLLECTION"
    elif window and not transactions:
        empty = "AREA_UNMATCHED"
    elif not transactions:
        empty = "NO_TRANSACTIONS_IN_SELECTION" if trades else "NO_VALID_TRANSACTIONS"
    mapping.update(selected_transaction_count=len(transactions), empty_reason=empty,
                   area_matches=[dict(raw=area_key(raw), matched=area_key(match) if match else None,
                                      reason=reason) for raw,(match,reason) in sorted(decisions.items())],
                   aggregation="EXCLUSIVE_ONLY", variants=variants.get(area_m2, []))
    result = compare_official_prices(
        has_complete_run=observed, mapping_status=mapping_status, all_areas=area_m2 is None,
        asking=[row["price_amount_krw"] for row in rows],
        transactions=[row["deal_amount_krw"] for row in transactions],
    )
    if empty=="INCOMPLETE_COLLECTION":
        result.update(status=empty, gap_percent=None)
    return {
        "complex": item,
        "reference_date": day.isoformat() if day is not None else None,
        "transaction_refresh": freshness,
        "transaction_window_days": (day - start_date).days + 1 if start_date else (None if all_history else window_days),
        "mapping": mapping,
        "transaction_points": [
            {"date": contract_day.isoformat(), "amount_krw": str(amount), "sample_count": count}
            for (contract_day, amount), count in sorted(points.items())
        ],
        **result,
    }
