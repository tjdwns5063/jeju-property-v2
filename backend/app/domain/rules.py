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
    return gap_from_medians(asking_median, transaction_median)


def gap_from_medians(asking_median: Decimal, transaction_median: Decimal) -> Decimal | None:
    if transaction_median == 0:
        return None
    return (asking_median - transaction_median) / transaction_median * Decimal(100)


def transaction_window_bounds(reference_day: date, window_days: int) -> tuple[date, date]:
    """90일 = 기준일 포함 과거 89일. 과거 호가에 미래 거래를 쓰지 않는다."""
    from datetime import timedelta

    if window_days not in (30, 60, 90, 180, 365):
        raise ValueError("window_days must be 30, 60, 90, 180 or 365")
    return reference_day - timedelta(days=min(window_days - 1, reference_day.toordinal() - 1)), reference_day


def choose_latest_daily_run(runs: list[tuple[int, datetime]]) -> dict[date, int]:
    """이미 검증된 정상 LIST run 사이에서 KST 일별 최신 완료 run을 고른다."""
    latest: dict[date, tuple[datetime, int]] = {}
    for run_id, finished_at in runs:
        day = business_day(finished_at)
        old = latest.get(day)
        if old is None or (finished_at, run_id) > old:
            latest[day] = (finished_at, run_id)
    return {day: info[1] for day, info in latest.items()}

# The source evidence policy is distinct from the 1A historical audit grades.
@dataclass(frozen=True)
class SourceEvidence:
    kind: str
    payload_id: int
    sha256: str
    stored_at: datetime
    offer_id: str | None
    complex_id: str | None
    fetched_at: datetime | None = None
    conflict: bool = False


@dataclass(frozen=True)
class EvidenceDecision:
    grade: str
    payload_id: int | None = None
    sha256: str | None = None
    reason: str = ""


def classify_complex_evidence(*, offer_id: str, complex_id: str | None,
                              observed_at: datetime | None,
                              evidence: list[SourceEvidence]) -> EvidenceDecision:
    """Classify only evidence available by observation time; conflicts take precedence."""
    if not complex_id or observed_at is None:
        return EvidenceDecision("SOURCE_UNVERIFIED", reason="NO_OBSERVED_ID_OR_TIME")
    before = [e for e in evidence if e.stored_at <= observed_at and
              (e.kind != "DIRECT" or (e.fetched_at is not None and e.fetched_at <= observed_at))]
    for e in before:
        if e.conflict or (e.complex_id is not None and e.complex_id != complex_id) or (
            e.offer_id is not None and e.offer_id != offer_id
        ):
            return EvidenceDecision("SOURCE_CONFLICT", e.payload_id, e.sha256, "IDENTITY_CONFLICT")
    for kind, grade in (("DIRECT", "DIRECT_SOURCE_VERIFIED"),
                        ("LEGACY", "LEGACY_SOURCE_ACCEPTED")):
        for e in sorted(before, key=lambda x: (x.stored_at, x.payload_id)):
            if e.kind == kind and e.offer_id == offer_id and e.complex_id == complex_id:
                return EvidenceDecision(grade, e.payload_id, e.sha256, "EXACT_SOURCE_IDS")
    return EvidenceDecision("SOURCE_UNVERIFIED", reason="NO_MATCHING_PRE_OBSERVATION_EVIDENCE")


def asking_exclusion_reason(*, evidence_grade: str, complex_exists: bool,
                            source_area_id: str | None, area_matches: int,
                            area_status: str | None, area_consistent: bool,
                            trade_type: str | None, price_provenance: str | None,
                            price_parse_status: str | None, amount_krw: int | None,
                            complete_run: bool, duplicate_conflict: bool, duplicate_audited: bool = True) -> str | None:
    """One mutually exclusive reason, or None if an observation is eligible."""
    if not complete_run:
        return "INCOMPLETE_LIST_RUN"
    if not duplicate_audited:
        return "DUPLICATE_UNVERIFIED"
    if duplicate_conflict:
        return "DUPLICATE_CONFLICT"
    if evidence_grade == "SOURCE_CONFLICT":
        return "SOURCE_CONFLICT"
    if evidence_grade not in ("DIRECT_SOURCE_VERIFIED", "LEGACY_SOURCE_ACCEPTED"):
        return "SOURCE_UNVERIFIED"
    if not complex_exists:
        return "COMPLEX_NOT_FOUND"
    if area_status in ("CARD_AREA_CONFLICT", "DETAIL_AREA_CONFLICT"):
        return area_status
    if not source_area_id or area_matches != 1 or area_status != "VERIFIED" or not area_consistent:
        return "AREA_UNVERIFIED"
    if trade_type != "매매":
        return "NOT_SALE"
    if price_provenance != "SOURCE_PARSED" or price_parse_status != "PARSED" or amount_krw is None or amount_krw <= 0:
        return "INVALID_ASKING_PRICE"
    return None


def parse_direct_source_identity(html: str) -> tuple[str | None, str | None, bool]:
    """Read explicit identifiers from the retained detail response, never names or addresses."""
    import re
    from html.parser import HTMLParser
    from urllib.parse import parse_qs, urlsplit

    class IdentityParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.offers: set[str] = set()
            self.complexes: set[str] = set()
            self.in_script = False

        def add_complex(self, value):
            if value and re.fullmatch(r'\d{5,15}', value.strip()):
                self.complexes.add(value.strip())

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'input' and attrs.get('id') == 'offer_idx' and attrs.get('value'):
                self.offers.add(attrs['value'].strip())
            if tag == 'input' and (attrs.get('id') == 'aptIdx' or attrs.get('name') in ('aptIdx', 'apt_idx')):
                self.add_complex(attrs.get('value'))
            self.add_complex(attrs.get('data-apt_idx'))
            self.add_complex(attrs.get('data-apt-idx'))
            if tag == 'a' and attrs.get('href'):
                params = parse_qs(urlsplit(attrs['href']).query)
                if params.get('type') == ['apt_info']:
                    for value in params.get('apt_idx', []):
                        self.add_complex(value)
            if tag == 'script':
                self.in_script = True

        def handle_endtag(self, tag):
            if tag == 'script':
                self.in_script = False

        def handle_data(self, data):
            if self.in_script:
                for value in re.findall(r'''(?<![\w])(?:aptIdx|apt_idx)\s*[:=]\s*['"]?(\d{5,15})['"]?''', data):
                    self.add_complex(value)

    parser = IdentityParser()
    parser.feed(html)
    conflict = len(parser.offers) > 1 or len(parser.complexes) > 1
    return (next(iter(parser.offers)) if len(parser.offers) == 1 else None,
            next(iter(parser.complexes)) if len(parser.complexes) == 1 else None,
            conflict)
