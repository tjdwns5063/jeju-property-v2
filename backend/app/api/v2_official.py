"""Dashboard reads keyed by the public complex ID and observed exclusive area."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from .date_range import validate_start_date
from ..db import connection
from ..domain.price_response import compare_official_prices
from ..domain.rules import median_krw

router = APIRouter(prefix="/api/v2", tags=["official-complexes"])
OfficialId = Annotated[str, Path(pattern=r"^[0-9]{14}$")]
Area = Annotated[Decimal, Query(gt=0, max_digits=12, decimal_places=4)]

# Use one snapshot per KST day. The cutover archive records full-scope counts
# in scope_json rather than setting is_scope_complete on those imported runs.
DAILY_RUNS = """
    SELECT DISTINCT ON (day) day, id AS run_id, finished_at, legacy_batch_id
    FROM (
        SELECT r.*, (r.finished_at AT TIME ZONE 'Asia/Seoul')::date AS day
        FROM v2.crawl_run r
        WHERE r.provider = 'KCR' AND r.kind = 'LIST_COLLECTION'
          AND r.status = 'COMPLETED' AND r.error_count = 0 AND r.finished_at IS NOT NULL
          AND (
            (r.is_scope_complete AND r.legacy_batch_id IS NULL
             AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count' = '0')
            OR (r.legacy_batch_id IS NOT NULL AND (r.is_scope_complete OR (
                r.scope_json @> '{"legacy_archive": true, "completed_area_count": 33}'
                AND r.source_row_count > 0 AND r.source_row_count = r.imported_row_count
                AND r.scope_json->>'distinct_offer_count' = r.source_row_count::text
            )))
          )
    ) r
    ORDER BY day, (legacy_batch_id IS NULL) DESC, finished_at DESC, id DESC
"""

# Per-observation decisions override the confirmed KCR -> REB crosswalk,
# including explicit exclusions. V1 prices require a matching original list
# card from the same batch because its observation fields lack the trade type.
ASKING_HISTORY = f"""
    WITH daily AS MATERIALIZED ({DAILY_RUNS}),
    crosswalk AS (
        SELECT c.primary_kcr_apt_idx, min(m.identifier_value) AS official_id
        FROM v2.complex_mapping m JOIN v2.complex c ON c.id = m.complex_id
        WHERE m.provider = 'REB' AND m.identifier_type = 'REB_COMPLEX_ID'
          AND m.scope_key = 'NATIONAL_REB' AND m.match_status = 'CONFIRMED'
          AND m.valid_to IS NULL
        GROUP BY c.primary_kcr_apt_idx
        HAVING count(*) = 1
    ),
    linked AS (
        SELECT o.*, m.official_id, d.day, d.finished_at, d.legacy_batch_id AS daily_legacy_batch_id
        FROM v2.official_listing_mapping m
        JOIN v2.listing_price_area o
          ON (o.run_id, o.listing_id, o.raw_payload_id)
           = (m.run_id, m.listing_id, m.observation_payload_id)
        JOIN daily d ON d.run_id = o.run_id
        WHERE m.decision = 'LINKED'
        UNION ALL
        SELECT o.*, x.official_id, d.day, d.finished_at, d.legacy_batch_id AS daily_legacy_batch_id
        FROM crosswalk x
        JOIN v2.listing_price_area o ON o.source_complex_id = x.primary_kcr_apt_idx
        JOIN daily d ON d.run_id = o.run_id
        WHERE NOT EXISTS (
            SELECT 1 FROM v2.official_listing_mapping m
            WHERE (m.run_id, m.listing_id, m.observation_payload_id)
                = (o.run_id, o.listing_id, o.raw_payload_id)
        )
          AND NOT EXISTS (
            SELECT 1 FROM v2.official_register_conflict h
            WHERE (h.run_id,h.observation_payload_id,h.official_id)
                = (o.run_id,o.raw_payload_id,x.official_id)
        )
    ),
    observations AS (
        SELECT o.official_id,
               o.day, l.source_offer_id, o.exclusive_area_m2, o.area_basis,
               o.area_detail_payload_id, o.area_detail_fetched_at,
               CASE WHEN o.daily_legacy_batch_id IS NULL THEN o.price_amount_krw
                    ELSE parts[1]::bigint * 100000000 + coalesce(parts[2]::bigint, 0) * 10000
                         + coalesce(parts[3]::bigint, 0) * 10000 END AS price_amount_krw
        FROM linked o
        JOIN v2.listing l ON l.id = o.listing_id AND l.provider = 'KCR'
        LEFT JOIN v2.source_payload p
          ON o.daily_legacy_batch_id IS NOT NULL AND p.fetched_at = o.finished_at
         AND p.content_type = 'application/vnd.v1-kcr-listing-archive+json'
         AND p.raw_json->>'raw_id' = 'KCR_' || l.source_offer_id
        CROSS JOIN LATERAL (
          SELECT regexp_match(regexp_replace(o.raw_price, '[[:space:],]', '', 'g'),
                              '^(?:([0-9]{{1,7}})억(?:([0-9]{{1,4}})만)?|([0-9]{{1,7}})만)원?$') AS parts
        ) price
        WHERE o.effective_area_status = 'VERIFIED' AND o.exclusive_area_m2 > 0
          AND (
            (o.daily_legacy_batch_id IS NULL AND o.trade_type = '매매'
             AND o.price_provenance = 'SOURCE_PARSED' AND o.price_parse_status = 'PARSED')
            OR (o.daily_legacy_batch_id IS NOT NULL
                AND p.raw_json->>'raw_html' ~ '<span class="trade">[[:space:]]*매매[[:space:]]*</span>'
                AND regexp_replace(p.raw_json->>'raw_price', '[[:space:],]', '', 'g') =
                    regexp_replace(o.raw_price, '[[:space:],]', '', 'g'))
          )
    )
    SELECT DISTINCT official_id, day, source_offer_id, exclusive_area_m2, price_amount_krw,
           area_basis, area_detail_payload_id, area_detail_fetched_at
    FROM observations
    WHERE price_amount_krw > 0
"""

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
    SELECT t.region_code, t.apt_seq, t.contract_date, t.exclu_use_ar, t.deal_amount_krw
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


def official_trades(conn, item: dict) -> list[dict]:
    address = re.search(r"(\S+[동리]) (\d+(?:-\d+)?)$", item["address"] or "")
    names = [re.sub(r"[\s\W_]+", "", value.lower()) for value in [item["name"], *item["aliases"]]]
    dong, jibun = address.groups() if address else (None, None)
    if address:
        # With a shared address, an alias must identify only one public complex.
        names = [row["name"] for row in conn.execute("""
            SELECT DISTINCT n.name
            FROM unnest(%s::text[]) AS n(name)
            WHERE NOT EXISTS (
                SELECT 1 FROM v2.official_complex c
                CROSS JOIN LATERAL unnest(array_append(c.aliases, c.name)) AS a(value)
                WHERE c.official_id <> %s AND left(c.official_id, 5) = %s
                  AND c.address LIKE '%% ' || %s || ' ' || %s
                  AND regexp_replace(lower(a.value), '[[:space:][:punct:]]', '', 'g') = n.name
            )
        """, (names, item["official_id"], item["official_id"][:5], dong, jibun)).fetchall()]
    return conn.execute(TRANSACTIONS, {
        "official_id": item["official_id"], "region": item["official_id"][:5],
        "dong": dong, "jibun": jibun, "names": names,
    }).fetchall()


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
        official_complex(conn, official_id)
        end_day = as_of or latest_day(conn)
        if end_day is None:
            return {"days": []}
        start_day = start_date or (date.min if all_history else
                     end_day - timedelta(days=min(days - 1, end_day.toordinal() - 1)))
        rows = conn.execute(f"""
            SELECT d.day, d.legacy_batch_id, array_agg(a.price_amount_krw)
                FILTER (WHERE a.price_amount_krw IS NOT NULL) AS prices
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
    items = []
    dates = sorted(observations) if start_date else (
        start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1))
    for day in dates:
        observed = observations.get(day)
        prices = (observed["prices"] or []) if observed else []
        items.append({
            "date": day.isoformat(),
            "observed": observed is not None,
            "source": ("V1_ARCHIVE" if observed["legacy_batch_id"] is not None else "V2") if observed else None,
            "sample_size": len(prices),
            "median_krw": str(median_krw(prices)) if prices else None,
        })
    return {"days": items}


def asking_listings(conn, official_id: str, day: date, area_m2: Decimal | None) -> list[dict]:
    return conn.execute(f"""
        SELECT source_offer_id, price_amount_krw, exclusive_area_m2, area_basis,
               area_detail_payload_id, area_detail_fetched_at
        FROM ({ASKING_HISTORY}) a
        WHERE official_id = %s AND day = %s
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
    return {
        "date": day.isoformat(), "observed": observed, "sample_size": len(rows),
        "items": [{
            "source_offer_id": row["source_offer_id"],
            "price_amount_krw": str(row["price_amount_krw"]),
            "exclusive_area_m2": area_key(row["exclusive_area_m2"]),
            "area_basis": row["area_basis"],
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
        trade_days = [row["contract_date"] for row in trades]
        day = as_of or max(filter(None, [latest_day(conn), max(trade_days, default=None)]), default=None)
        observed = day is not None and observing_day(conn, day)
        rows = asking_listings(conn, official_id, day, area_m2) if observed else []
    start = start_date or (day - timedelta(days=min(window_days - 1, day.toordinal() - 1))
             if day is not None and not all_history else date.min)
    transactions = [row for row in trades if day is not None and start <= row["contract_date"] <= day
                    and (area_m2 is None or trade_area(row["exclu_use_ar"], areas) == area_m2)]
    mapping_status = "CONFIRMED" if confirmed else "ADDRESS_NAME_MATCH" if trades else "UNMAPPED"
    result = compare_official_prices(
        has_complete_run=observed, mapping_status=mapping_status, all_areas=area_m2 is None,
        asking=[row["price_amount_krw"] for row in rows],
        transactions=[row["deal_amount_krw"] for row in transactions],
    )
    return {
        "complex": item,
        "reference_date": day.isoformat() if day is not None else None,
        "transaction_window_days": (day - start_date).days + 1 if start_date else (None if all_history else window_days),
        "mapping": {
            "status": mapping_status,
            "source_keys": [{"region_code": region, "apt_seq": seq} for region, seq in sorted(
                {(r["scope_key"], r["identifier_value"]) for r in confirmed} or
                {(r["region_code"], r["apt_seq"]) for r in trades})],
            "address": item["address"],
            "total_transaction_count": len(trades),
            "selected_transaction_count": len(transactions),
            "empty_reason": None if transactions else (
                "NO_LINK_EVIDENCE" if not confirmed and not trades else
                "NO_VALID_TRANSACTIONS" if not trades else "NO_TRANSACTIONS_IN_SELECTION"),
        },
        "transaction_points": [
            {"date": contract_day.isoformat(), "amount_krw": str(amount), "sample_count": count}
            for (contract_day, amount), count in sorted(Counter(
                (row["contract_date"], row["deal_amount_krw"]) for row in transactions
            ).items())
        ],
        **result,
    }
