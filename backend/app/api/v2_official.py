"""Dashboard reads keyed by the public complex ID and observed exclusive area."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from .date_range import enforce_row_limit, validate_start_date
from ..db import connection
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

# KCR supplies two decimals and MOLIT supplies four. Attach a MOLIT area to
# the closest asking area only within 0.01 m². A tie retains the MOLIT area.
AREA_TOLERANCE = Decimal("0.01")


def area_key(area: Decimal) -> str:
    return format(area.normalize(), "f")


def asking_areas(conn, official_id: str) -> list[Decimal]:
    rows = conn.execute(f"""
        SELECT DISTINCT exclusive_area_m2 FROM ({ASKING_HISTORY}) a
        WHERE official_id = %s ORDER BY exclusive_area_m2
    """, (official_id,)).fetchall()
    return [row["exclusive_area_m2"] for row in rows]


def trade_area(area: Decimal, areas: list[Decimal]) -> Decimal:
    nearby = sorted((abs(candidate - area), candidate) for candidate in areas
                    if abs(candidate - area) <= AREA_TOLERANCE)
    if nearby and (len(nearby) == 1 or nearby[0][0] < nearby[1][0]):
        return nearby[0][1]
    return area


# Shared by Python and PostgreSQL so alias uniqueness uses the same locality.
LOT_ADDRESS = r"(?:^|\s)((?:\S+[읍면]\s+)?\S+[동리])\s+([0-9]+(?:-[0-9]+)?)\s*$"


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
        day = latest_day(conn)
        if day is None:
            return {"asking_area_age_days": {}, "latest_complete_list_day": None}
        end = as_of or day
        rows = conn.execute(f"""
            SELECT official_id, exclusive_area_m2, max(day) AS day
            FROM ({ASKING_HISTORY}) a
            WHERE day BETWEEN %s AND %s
            GROUP BY official_id, exclusive_area_m2
        """, (start_date or date.min, end)).fetchall()
    availability = {}
    for row in rows:
        availability.setdefault(row["official_id"], {})[area_key(row["exclusive_area_m2"])] = (end - row["day"]).days
    return {"asking_area_age_days": availability, "latest_complete_list_day": day.isoformat()}


@router.get("/official-complexes/{official_id}/areas")
def official_areas(official_id: OfficialId) -> dict:
    with connection() as conn:
        item = official_complex(conn, official_id)
        areas = asking_areas(conn, official_id)
        trades = official_trades(conn, item)
        confirmed = conn.execute(CONFIRMED_KEYS, {"official_id":official_id}).fetchall()
        if mapping_conflict(conn, item, confirmed, trades):
            trades = []
    return {
        "complex": item,
        "items": [{"exclusive_area_m2": area_key(area)} for area in
                  sorted(set(areas) | {trade_area(row["exclu_use_ar"], areas) for row in trades})],
    }


@router.get("/official-complexes/{official_id}/asking-days")
def official_asking_days(official_id: OfficialId, area_m2: Area | None = None,
                         days: Annotated[int, Query(ge=1, le=366)] = 30,
                         as_of: date | None = None, all_history: bool = False,
                         start_date: date | None = None) -> dict:
    validate_start_date(start_date, as_of)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        official_complex(conn, official_id)
        end_day = as_of or latest_day(conn)
        if end_day is None:
            return {"days": []}
        start_day = start_date or (date.min if all_history else
                     end_day - timedelta(days=min(days - 1, end_day.toordinal() - 1)))
        if all_history and conn.execute("SELECT published FROM v2.price_model_state").fetchone()["published"]:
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
def official_asking_listings(official_id: OfficialId, day: date, area_m2: Area | None = None) -> dict:
    with connection() as conn:
        official_complex(conn, official_id)
        observed = observing_day(conn, day)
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
                         start_date: date | None = None) -> dict:
    validate_start_date(start_date, as_of)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        item = official_complex(conn, official_id)
        confirmed = conn.execute(CONFIRMED_KEYS, {"official_id": official_id}).fetchall()
        trades = official_trades(conn, item)
        areas = asking_areas(conn, official_id) if area_m2 is not None else []
        conflict = mapping_conflict(conn, item, confirmed, trades)
        candidate_keys = {(r['region_code'], r['apt_seq']) for r in trades}
        observed_buildings = sorted({r['building'] for r in trades if r['building']})
        if conflict:
            trades = []
        trade_days = [row["contract_date"] for row in trades]
        day = as_of or max(filter(None, [latest_day(conn), max(trade_days, default=None)]), default=None)
        observed = day is not None and observing_day(conn, day)
        rows = asking_listings(conn, official_id, day, area_m2) if observed else []
        start = start_date or (day - timedelta(days=min(window_days - 1, day.toordinal() - 1))
                               if day is not None and not all_history else date.min)
        freshness = conn.execute("""
            SELECT max(last_success_at) AS latest_success_at,
                   count(*) FILTER (WHERE last_attempt_status='FAILED') AS failed_months
            FROM v2.transaction_monthly_checkpoint
            WHERE region_code=%s AND contract_month BETWEEN %s AND %s
        """, (official_id[:5],start.isoformat()[:7].replace('-',''),
               (day or start).isoformat()[:7].replace('-',''))).fetchone()
    transactions = [row for row in trades if day is not None and start <= row["contract_date"] <= day
                    and (area_m2 is None or trade_area(row["exclu_use_ar"], areas) == area_m2)]
    points = Counter((row["contract_date"],row["deal_amount_krw"]) for row in transactions)
    enforce_row_limit(len(points))
    mapping_status = "CONFLICT" if conflict else "CONFIRMED" if confirmed else "ADDRESS_NAME_MATCH" if trades else "UNMAPPED"
    result = compare_official_prices(
        has_complete_run=observed, mapping_status=mapping_status, all_areas=area_m2 is None,
        asking=[row["price_amount_krw"] for row in rows],
        transactions=[row["deal_amount_krw"] for row in transactions],
    )
    return {
        "complex": item,
        "reference_date": day.isoformat() if day is not None else None,
        "transaction_refresh": freshness,
        "transaction_window_days": (day - start_date).days + 1 if start_date else (None if all_history else window_days),
        "mapping": {
            "status": mapping_status,
            "source_keys": [{"region_code": region, "apt_seq": seq} for region, seq in sorted(
                {(r["scope_key"], r["identifier_value"]) for r in confirmed} or
                candidate_keys)],
            "address": item["address"],
            "reported_buildings": observed_buildings,
            "total_transaction_count": len(trades),
            "selected_transaction_count": len(transactions),
            "empty_reason": None if transactions else (
                "CONFLICT" if conflict else "NO_LINK_EVIDENCE" if not confirmed and not trades else
                "NO_VALID_TRANSACTIONS" if not trades else "NO_TRANSACTIONS_IN_SELECTION"),
        },
        "transaction_points": [
            {"date": contract_day.isoformat(), "amount_krw": str(amount), "sample_count": count}
            for (contract_day, amount), count in sorted(points.items())
        ],
        **result,
    }
