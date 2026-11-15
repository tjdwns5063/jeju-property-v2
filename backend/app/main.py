"""V2 Phase 0/1 API. 데이터가 채워지기 전에도 상태 조회가 가능하다."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import FastAPI, HTTPException, Query

from .db import connection
from .domain.rules import AskingObservation, KST, is_verified_asking, median_krw

app = FastAPI(title="Jeju Property V2", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "jeju-property-v2"}


@app.get("/ready")
def ready() -> dict[str, str]:
    try:
        with connection() as conn:
            conn.execute("SELECT 1 FROM v2.crawl_run LIMIT 1")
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
def asking_days(
    apt_idx: str,
    area_m2: Decimal = Query(gt=0),
    days: int = Query(default=30, ge=1, le=366),
) -> dict:
    """검증된 LIST batch의 동일 전용면적 매물 관측 중앙값.

    요청 기간의 모든 날짜를 반환한다. 정상 관측 없음과 유효 가격 표본 없음은
    서로 다르게 표시하며, 가격 변화시각을 추정하지 않는다.
    """
    end_day = datetime.now(KST).date()
    start_day = end_day - timedelta(days=days - 1)
    sql = """
      WITH eligible AS (
        SELECT id, (finished_at AT TIME ZONE 'Asia/Seoul')::date AS day,
          row_number() OVER (
            PARTITION BY (finished_at AT TIME ZONE 'Asia/Seoul')::date
            ORDER BY finished_at DESC, id DESC
          ) AS rn
        FROM v2.crawl_run
        WHERE provider='KCR' AND kind='LIST_COLLECTION'
          AND status='COMPLETED' AND is_scope_complete
          AND error_count=0 AND finished_at IS NOT NULL
          AND (finished_at AT TIME ZONE 'Asia/Seoul')::date BETWEEN %s AND %s
      )
      SELECT r.day, x.source_offer_id, x.price_amount_krw, x.trade_type,
        x.price_provenance, x.exclusive_area_m2, x.area_status
      FROM eligible r
      LEFT JOIN LATERAL (
        SELECT l.source_offer_id, o.price_amount_krw, o.trade_type,
          o.price_provenance, o.exclusive_area_m2, o.area_status
        FROM v2.listing_observation o
        JOIN v2.listing l ON l.id=o.listing_id
        WHERE o.run_id=r.id AND l.provider='KCR' AND o.source_complex_id=%s
      ) x ON TRUE
      WHERE r.rn=1
      ORDER BY r.day, x.source_offer_id
    """
    try:
        with connection() as conn:
            items = conn.execute(sql, (start_day, end_day, apt_idx)).fetchall()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Asking observations unavailable") from exc
    by_day: dict[date, list[int]] = {}
    complete_days = {item["day"] for item in items}
    for item in items:
        if item["source_offer_id"] is None:
            continue
        obs = AskingObservation(
            day=item["day"], source_offer_id=item["source_offer_id"],
            amount_krw=item["price_amount_krw"], trade_type=item["trade_type"],
            price_provenance=item["price_provenance"],
            exclusive_area_m2=item["exclusive_area_m2"], area_status=item["area_status"],
        )
        if is_verified_asking(obs, target_area_m2=area_m2):
            by_day.setdefault(obs.day, []).append(obs.amount_krw)
    return {
        "kcr_apt_idx": apt_idx,
        "target_area_m2": str(area_m2),
        "policy": "LATEST_COMPLETE_KCR_LIST_PER_KST_DAY;SOURCE_PARSED;VERIFIED_AREA",
        "days": [
            {"date": day.isoformat(), "observed": day in complete_days,
             "sample_size": len(by_day.get(day, [])),
             "median_krw": (str(median_krw(by_day[day])) if day in by_day else None)}
            for day in (start_day + timedelta(days=i) for i in range(days))
        ],
        "note": "observed=false는 정상 전체 LIST 관측이 없는 날짜입니다. median_krw=null은 가격 미확인입니다. 보간하지 않습니다.",
    }


# Phase 2 read model. Routes are independent from the collector adapters.
from .api.v2_prices import router as v2_price_router
app.include_router(v2_price_router)
from .api.v2_molit import router as v2_molit_router
app.include_router(v2_molit_router)

# V2 KCR unlinked listing investigation (read-only)
from .api.v2_unlinked import router as v2_unlinked_router
app.include_router(v2_unlinked_router)

# KCR detailed HTML visual comparison (read-only)
from .api.v2_kcr_html_audit import router as kcr_html_audit_router
app.include_router(kcr_html_audit_router)
