"""MOLIT source-key read endpoints. They do NOT imply identity with any KCR complex."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Path, Query

from ..db import connection
from ..domain.monthly import monthly_series
from ..domain.price_response import POLICY_VERSION
from ..domain.rules import AREA_TOLERANCE_M2

router = APIRouter(prefix="/api/v2/molit", tags=["v2-molit-history"])


def _source(conn, region_code: str, apt_seq: str) -> dict:
    row = conn.execute("""
       SELECT t.region_code, t.apt_seq, t.apt_name, t.umd_nm, t.jibun
       FROM v2.transaction_current t
       WHERE t.region_code=%s AND t.apt_seq=%s
       ORDER BY t.contract_date DESC, t.snapshot_id DESC, t.item_ordinal DESC
       LIMIT 1
    """, (region_code, apt_seq)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Unknown MOLIT source complex")
    return dict(row)


@router.get("/complexes")
def molit_complexes(query: str = Query(default="", max_length=120),
                    limit: int = Query(default=25, ge=1, le=100)) -> dict:
    """Browse independent MOLIT keys; never deduplicate transaction contents."""
    sql = """
      WITH sources AS (
        SELECT region_code, apt_seq,
          (array_agg(apt_name ORDER BY contract_date DESC, snapshot_id DESC, item_ordinal DESC))[1] AS name,
          (array_agg(umd_nm ORDER BY contract_date DESC, snapshot_id DESC, item_ordinal DESC))[1] AS dong,
          count(*) AS raw_transaction_rows
        FROM v2.transaction_current
        WHERE apt_seq IS NOT NULL AND btrim(apt_seq)<>''
        GROUP BY region_code, apt_seq
      )
      SELECT region_code, apt_seq, name, dong, raw_transaction_rows
      FROM sources
      WHERE (%s='' OR name ILIKE '%%' || %s || '%%'
                    OR dong ILIKE '%%' || %s || '%%')
      ORDER BY name, region_code, apt_seq
      LIMIT %s
    """
    try:
        with connection() as conn:
            rows = conn.execute(sql, (query, query, query, limit)).fetchall()
        return {"items": [dict(row) for row in rows], "returned": len(rows),
                "identity_note": "MOLIT apt_seq is not a verified KCR complex identity"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="MOLIT catalog unavailable") from exc


@router.get("/complexes/{region_code}/{apt_seq}/areas")
def molit_areas(
    region_code: str = Path(pattern=r"^\d{5}$"),
    apt_seq: str = Path(min_length=1, max_length=80),
) -> dict:
    """Source's observed exclusive areas, no KCR guess."""
    try:
        with connection() as conn:
            source = _source(conn, region_code, apt_seq)
            rows = conn.execute("""
                SELECT exclu_use_ar, count(*) AS transaction_count
                FROM v2.transaction_eligible_sale
                WHERE region_code=%s AND apt_seq=%s AND exclu_use_ar>0
                GROUP BY exclu_use_ar ORDER BY exclu_use_ar
            """, (region_code, apt_seq)).fetchall()
        return {"source": source, "items": [
            {"exclusive_area_m2": str(r["exclu_use_ar"]), "transaction_count": r["transaction_count"]}
            for r in rows]}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="MOLIT areas unavailable") from exc


@router.get("/complexes/{region_code}/{apt_seq}/history")
def molit_history(
    region_code: str = Path(pattern=r"^\d{5}$"),
    apt_seq: str = Path(min_length=1, max_length=80),
    area_m2: Decimal = Query(gt=0),
    days: int = Query(default=1825, ge=1, le=8000),
    as_of: date | None = None,
) -> dict:
    """Monthly series for ONE MOLIT source key and verified numerical area band.

    This is a standalone transaction history; it works while KCR is UNMAPPED.
    """
    try:
        with connection() as conn:
            source = _source(conn, region_code, apt_seq)
            ref_day = as_of
            if ref_day is None:
                latest = conn.execute("""
                    SELECT max(contract_date) AS day
                    FROM v2.transaction_eligible_sale
                    WHERE region_code=%s AND apt_seq=%s
                """, (region_code, apt_seq)).fetchone()
                ref_day = latest["day"]
            if ref_day is None:
                return {"source": source, "status": "NO_ELIGIBLE_TRANSACTIONS",
                        "items": [], "policy_version": POLICY_VERSION}
            start_day = ref_day - timedelta(days=min(days - 1, ref_day.toordinal() - 1))
            rows = conn.execute("""
                SELECT contract_date, deal_amount_krw
                FROM v2.transaction_eligible_sale
                WHERE region_code=%s AND apt_seq=%s
                  AND contract_date BETWEEN %s AND %s
                  AND abs(exclu_use_ar-%s)<=%s
                ORDER BY contract_date, snapshot_id, item_ordinal
            """, (region_code, apt_seq, start_day, ref_day, area_m2, AREA_TOLERANCE_M2)).fetchall()
        history = monthly_series(
            [(r["contract_date"], int(r["deal_amount_krw"])) for r in rows],
            start=start_day, end=ref_day,
        )
        return {"source": source, "status": "OK", "area_m2": str(area_m2),
                "area_tolerance_m2": str(AREA_TOLERANCE_M2),
                "start_date": start_day.isoformat(), "end_date": ref_day.isoformat(),
                "sample_count": len(rows), "items": history,
                "policy_version": POLICY_VERSION,
                "note": "Source-only MOLIT transactions. Missing months have null medians; not a KCR price comparison."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="MOLIT transaction history unavailable") from exc
