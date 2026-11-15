"""가격 분석에 사용하는 순수 규칙. DB나 수집기 의존성이 없어야 한다."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from statistics import median
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
MIN_SAMPLES_FOR_GAP = 3
AREA_TOLERANCE_M2 = Decimal("0.5")


@dataclass(frozen=True)
class AskingObservation:
    day: date
    source_offer_id: str
    amount_krw: int | None
    trade_type: str | None
    price_provenance: str
    exclusive_area_m2: Decimal | None
    area_status: str


def business_day(instant: datetime) -> date:
    """관측 일자는 timezone-aware 완료시각의 KST 날짜."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("Naive datetime cannot be used as an observation instant")
    return instant.astimezone(KST).date()


def is_cancelled(cancel_type: str | None, cancel_day: str | None) -> bool:
    """취소 구분 또는 취소 일자 중 하나라도 nonblank면 취소."""
    return bool((cancel_type or "").strip() or (cancel_day or "").strip())


def is_verified_asking(
    observation: AskingObservation, *, target_area_m2: Decimal
) -> bool:
    """가격 원문 파싱 + 확인된 전용면적의 매매 호가만 선택."""
    return (
        observation.trade_type == "매매"
        and observation.amount_krw is not None
        and observation.amount_krw > 0
        and observation.price_provenance == "SOURCE_PARSED"
        and observation.area_status == "VERIFIED"
        and observation.exclusive_area_m2 is not None
        and abs(observation.exclusive_area_m2 - target_area_m2) <= AREA_TOLERANCE_M2
    )


def median_krw(amounts: list[int]) -> Decimal | None:
    if not amounts:
        return None
    if any(value < 0 for value in amounts):
        raise ValueError("negative price")
    return Decimal(median(map(Decimal, amounts)))


def gap_percent(asking: list[int], transactions: list[int]) -> Decimal | None:
    """표본 각각 3개 미만이면 비교 불가. %는 표시 단계에서 반올림."""
    if len(asking) < MIN_SAMPLES_FOR_GAP or len(transactions) < MIN_SAMPLES_FOR_GAP:
        return None
    asking_median, transaction_median = median_krw(asking), median_krw(transactions)
    assert asking_median is not None and transaction_median is not None
    if transaction_median == 0:
        return None
    return (asking_median - transaction_median) / transaction_median * Decimal(100)


def transaction_window_bounds(reference_day: date, window_days: int) -> tuple[date, date]:
    """90일 = 기준일 포함 과거 89일. 과거 호가에 미래 거래를 쓰지 않는다."""
    from datetime import timedelta

    if window_days not in (90, 180, 365):
        raise ValueError("window_days must be 90, 180 or 365")
    return reference_day - timedelta(days=window_days - 1), reference_day


def choose_latest_daily_run(runs: list[tuple[int, datetime]]) -> dict[date, int]:
    """이미 검증된 정상 LIST run 사이에서 KST 일별 최신 완료 run을 고른다."""
    latest: dict[date, tuple[datetime, int]] = {}
    for run_id, finished_at in runs:
        day = business_day(finished_at)
        old = latest.get(day)
        if old is None or (finished_at, run_id) > old:
            latest[day] = (finished_at, run_id)
    return {day: info[1] for day, info in latest.items()}
