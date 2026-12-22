"""V2 Phase 0/1 API. 데이터가 채워지기 전에도 상태 조회가 가능하다."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from psycopg.errors import QueryCanceled
from psycopg_pool import PoolTimeout, TooManyRequests

from .api.date_range import enforce_row_limit, validate_start_date
from .db import connection, lifespan
from .domain.rules import KST, median_krw
from .domain.asking import classify_run, classify_runs, select_area

app = FastAPI(title="Jeju Property V2", version="0.1.0", lifespan=lifespan)


@app.exception_handler(PoolTimeout)
@app.exception_handler(TooManyRequests)
@app.exception_handler(QueryCanceled)
async def query_capacity_error(request, exc):
    return JSONResponse(status_code=503, content={"detail": "Database query capacity exceeded"})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "jeju-property-v2"}


@app.get("/ready")
def ready() -> dict[str, str]:
    try:
        with connection() as conn:
            state = conn.execute("SELECT max(version) AS version, to_regclass('v2.current_asking_fact') AS fact FROM migration.applied").fetchone()
            if state["version"] != 16 or state["fact"] is None:
                raise RuntimeError("Incompatible schema")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="V2 database not ready") from exc
    return {"status": "ready"}


@app.get("/api/v2/coverage")
def coverage() -> dict:
    """V2에 이관/수집된 원천 데이터의 진행 상황. 미이관은 0으로 나타난다."""
    sql = """
        SELECT
          (SELECT count(*) FROM v2.listing) AS listings,
          (SELECT count(*) FROM v2.listing_observation) AS observed_items,
          (SELECT count(*) FROM v2.crawl_run WHERE provider='KCR'
             AND kind='LIST_COLLECTION' AND status='COMPLETED' AND is_scope_complete) AS complete_list_runs,
          (SELECT count(*) FROM v2.transaction_monthly_checkpoint
             WHERE current_snapshot_id IS NOT NULL) AS current_transaction_months,
          (SELECT count(*) FROM v2.transaction_current) AS current_transaction_rows
    """
    try:
        with connection() as conn:
            row = conn.execute(sql).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Coverage unavailable") from exc
    return dict(row)


@app.get("/api/v2/complexes/kcr/{apt_idx}/asking-days")
def asking_days(apt_idx: str, area_m2: Decimal = Query(gt=0),
                days: int = Query(default=30, ge=1, le=366),
                source_area_id: str | None = None,
                as_of: date | None = None, start_date: date | None = None) -> dict:
    validate_start_date(start_date, as_of)
    end_day = as_of or datetime.now(KST).date()
    start_day = start_date or end_day - timedelta(days=min(days - 1, end_day.toordinal() - 1))
    try:
        with connection() as conn:
            area_id = select_area(conn, apt_idx, area_m2, source_area_id)
            runs = conn.execute("SELECT day,run_id FROM v2.daily_complete_list_run WHERE day BETWEEN %s AND %s ORDER BY day", (start_day, end_day)).fetchall()
            # A query per day made long-window requests repeatedly scan payloads
            # and parse the same HTML. Batch runs but preserve each day's scope.
            by_day = {run['day']: [] for run in runs}
            run_days = {run['run_id']: run['day'] for run in runs}
            parsed_details = {}
            if area_id is not None:
                for start in range(0, len(runs), 14):
                    batch_ids = [run['run_id'] for run in runs[start:start + 14]]
                    for row in classify_runs(conn, batch_ids, source_complex_id=apt_idx,
                                             parsed_details=parsed_details):
                        if row['exclusion_reason'] is None and row['source_area_id'] == area_id:
                            by_day[run_days[row['run_id']]].append(row['price_amount_krw'])
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Asking observations unavailable") from exc
    return {"kcr_apt_idx": apt_idx, "target_area_m2": str(area_m2), "source_area_id": area_id,
        "policy": "KCR_SOURCE_EVIDENCE_1B", "days": [
          {"date": day.isoformat(), "observed": day in by_day,
           "sample_size": len(by_day.get(day, [])),
           "median_krw": str(median_krw(by_day[day])) if by_day.get(day) else None}
          for day in (sorted(by_day) if start_date else
                      (start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)))],
        "note": "이관 payload 저장 시각은 개별 V1 상세 수집 시각을 증명하지 않습니다."}


@app.get("/api/v2/complexes/kcr/{apt_idx}/asking-listings")
def asking_listings(apt_idx: str, day: date, area_m2: Decimal = Query(gt=0),
                   source_area_id: str | None = None) -> dict:
    """Observations included in the same daily median, for one completed day."""
    try:
        with connection() as conn:
            area_id = select_area(conn, apt_idx, area_m2, source_area_id)
            run = conn.execute(
                "SELECT run_id FROM v2.daily_complete_list_run WHERE day=%s", (day,)
            ).fetchone()
            rows = classify_run(conn, run['run_id'], source_complex_id=apt_idx) if run else []
            included = [r for r in rows if r['exclusion_reason'] is None
                        and r['source_complex_id'] == apt_idx and area_id is not None
                        and r['source_area_id'] == area_id]
        enforce_row_limit(len(included))
        return {"date": day.isoformat(), "observed": run is not None,
                "source_area_id": area_id, "sample_size": len(included),
                "items": [{"source_offer_id": r['source_offer_id'],
                           "price_amount_krw": str(r['price_amount_krw']),
                           "exclusive_area_m2": str(r['exclusive_area_m2']),
                           "area_basis": r['area_basis'],
                           "area_detail_payload_id": r['area_detail_payload_id'],
                           "area_detail_fetched_at": r['area_detail_fetched_at']}
                          for r in included]}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Asking listings unavailable") from exc


# Phase 2 read model. Routes are independent from the collector adapters.
from .api.v2_prices import router as v2_price_router
app.include_router(v2_price_router)
from .api.v2_official import router as v2_official_router
app.include_router(v2_official_router)
from .api.v2_molit import router as v2_molit_router
app.include_router(v2_molit_router)

# V2 KCR unlinked listing investigation (read-only)
from .api.v2_unlinked import router as v2_unlinked_router
app.include_router(v2_unlinked_router)

# KCR detailed HTML visual comparison (read-only)
from .api.v2_kcr_html_audit import router as kcr_html_audit_router
app.include_router(kcr_html_audit_router)

from .api.ad_history import router as ad_history_router
app.include_router(ad_history_router)
