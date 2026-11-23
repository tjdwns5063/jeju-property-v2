"""Dashboard reads keyed by the public complex ID and observed exclusive area."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from ..db import connection
from ..domain.price_response import compare_prices
from ..domain.rules import median_krw

router = APIRouter(prefix="/api/v2", tags=["official-complexes"])
OfficialId = Annotated[str, Path(pattern=r"^[0-9]{14}$")]
Area = Annotated[Decimal, Query(gt=0, max_digits=12, decimal_places=4)]

# All asking-price endpoints use the same eligibility rules. The official
# decision supplies the identity and must reference the exact observation.
ELIGIBLE_ASKING = """
    SELECT m.official_id, d.day, d.run_id, l.source_offer_id,
           o.exclusive_area_m2, o.price_amount_krw
    FROM v2.official_listing_mapping m
    JOIN v2.listing_observation o
      ON (o.run_id, o.listing_id, o.raw_payload_id)
       = (m.run_id, m.listing_id, m.observation_payload_id)
    JOIN v2.daily_complete_list_run d ON d.run_id = m.run_id
    JOIN v2.crawl_run r ON r.id = d.run_id
    JOIN v2.listing l ON l.id = o.listing_id AND l.provider = 'KCR'
    WHERE m.decision = 'LINKED'
      AND (r.scope_json->'duplicate_audit'->>'conflicting_offer_count')::int = 0
      AND o.trade_type = '매매'
      AND o.price_provenance = 'SOURCE_PARSED' AND o.price_parse_status = 'PARSED'
      AND o.price_amount_krw > 0
      AND o.area_status = 'VERIFIED' AND o.exclusive_area_m2 > 0
"""


def area_key(area: Decimal) -> str:
    return format(area.normalize(), "f")


def latest_day(conn) -> date | None:
    return conn.execute("SELECT max(day) AS day FROM v2.daily_complete_list_run").fetchone()["day"]


def official_complex(conn, official_id: str) -> dict:
    item = conn.execute("""
        SELECT official_id, name, address, road_address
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
            SELECT official_id, name, address, road_address, aliases
            FROM v2.official_complex
            WHERE %s = '' OR concat_ws(' ', name, address, road_address, array_to_string(aliases, ' '))
                ILIKE '%%' || %s || '%%'
            ORDER BY name, official_id
            LIMIT %s OFFSET %s
        """, (query, query, limit, offset)).fetchall()
    return {"items": items, "returned": len(items)}


@router.get("/official-complexes/asking-availability")
def official_asking_availability() -> dict:
    with connection() as conn:
        day = latest_day(conn)
        if day is None:
            return {"asking_area_age_days": {}, "latest_complete_list_day": None}
        rows = conn.execute(f"""
            SELECT official_id, exclusive_area_m2, max(day) AS day
            FROM ({ELIGIBLE_ASKING}) a
            WHERE a.day > %s::date - 366 AND a.day <= %s
            GROUP BY official_id, exclusive_area_m2
        """, (day, day)).fetchall()
    availability = {}
    for row in rows:
        availability.setdefault(row["official_id"], {})[area_key(row["exclusive_area_m2"])] = (day - row["day"]).days
    return {"asking_area_age_days": availability, "latest_complete_list_day": day.isoformat()}


@router.get("/official-complexes/{official_id}/areas")
def official_areas(official_id: OfficialId) -> dict:
    with connection() as conn:
        item = official_complex(conn, official_id)
        rows = conn.execute(f"""
            SELECT DISTINCT exclusive_area_m2 FROM ({ELIGIBLE_ASKING}) a
            WHERE official_id = %s ORDER BY exclusive_area_m2
        """, (official_id,)).fetchall()
    return {
        "complex": item,
        "items": [
            {"exclusive_area_m2": area_key(row["exclusive_area_m2"])} for row in rows
        ],
    }


@router.get("/official-complexes/{official_id}/asking-days")
def official_asking_days(official_id: OfficialId, area_m2: Area,
                         days: Annotated[int, Query(ge=1, le=366)] = 30,
                         as_of: date | None = None) -> dict:
    with connection() as conn:
        official_complex(conn, official_id)
        end_day = as_of or latest_day(conn)
        if end_day is None:
            return {"days": []}
        start_day = end_day - timedelta(days=min(days - 1, end_day.toordinal() - 1))
        rows = conn.execute(f"""
            SELECT d.day, array_agg(a.price_amount_krw)
                FILTER (WHERE a.price_amount_krw IS NOT NULL) AS prices
            FROM v2.daily_complete_list_run d
            LEFT JOIN ({ELIGIBLE_ASKING}) a
              ON a.run_id = d.run_id AND a.official_id = %s AND a.exclusive_area_m2 = %s
            WHERE d.day BETWEEN %s AND %s
            GROUP BY d.day
        """, (official_id, area_m2, start_day, end_day)).fetchall()
    prices_by_day = {row["day"]: row["prices"] or [] for row in rows}
    items = []
    for offset in range((end_day - start_day).days + 1):
        day = start_day + timedelta(days=offset)
        prices = prices_by_day.get(day, [])
        items.append({
            "date": day.isoformat(),
            "observed": day in prices_by_day,
            "sample_size": len(prices),
            "median_krw": str(median_krw(prices)) if prices else None,
        })
    return {"days": items}


def asking_listings(conn, official_id: str, day: date, area_m2: Decimal) -> list[dict]:
    return conn.execute(f"""
        SELECT source_offer_id, price_amount_krw, exclusive_area_m2
        FROM ({ELIGIBLE_ASKING}) a
        WHERE official_id = %s AND day = %s AND exclusive_area_m2 = %s
        ORDER BY price_amount_krw, source_offer_id
    """, (official_id, day, area_m2)).fetchall()


@router.get("/official-complexes/{official_id}/asking-listings")
def official_asking_listings(official_id: OfficialId, day: date, area_m2: Area) -> dict:
    with connection() as conn:
        official_complex(conn, official_id)
        observed = conn.execute(
            "SELECT 1 FROM v2.daily_complete_list_run WHERE day = %s", (day,),
        ).fetchone() is not None
        rows = asking_listings(conn, official_id, day, area_m2) if observed else []
    return {
        "date": day.isoformat(), "observed": observed, "sample_size": len(rows),
        "items": [{
            "source_offer_id": row["source_offer_id"],
            "price_amount_krw": str(row["price_amount_krw"]),
            "exclusive_area_m2": area_key(row["exclusive_area_m2"]),
        } for row in rows],
    }


@router.get("/official-complexes/{official_id}/comparison")
def official_comparison(official_id: OfficialId, area_m2: Area,
                        window_days: Annotated[int, Query(ge=1, le=366)] = 90,
                        as_of: date | None = None) -> dict:
    with connection() as conn:
        item = official_complex(conn, official_id)
        day = as_of or latest_day(conn)
        observed = day is not None and conn.execute(
            "SELECT 1 FROM v2.daily_complete_list_run WHERE day = %s", (day,),
        ).fetchone() is not None
        rows = asking_listings(conn, official_id, day, area_m2) if observed else []
    return {
        "complex": item,
        "reference_date": day.isoformat() if day is not None else None,
        "transaction_window_days": window_days,
        "mapping": {"status": "UNMAPPED"},
        "transaction_points": [],
        **compare_prices(
            has_complete_run=observed,
            asking=[row["price_amount_krw"] for row in rows],
            confirmed_mapping_count=0,
            transactions=[],
        ),
    }
