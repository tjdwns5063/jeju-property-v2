from datetime import date

from app.domain.monthly import iter_months, monthly_series


def test_missing_months_are_null_not_forward_filled():
    result = monthly_series([
        (date(2026, 9, 1), 100), (date(2026, 9, 20), 200),
        (date(2026, 11, 10), 300),
    ], start=date(2026, 9, 1), end=date(2026, 11, 15))
    assert result == [
        {'month': '2026-09', 'sample_count': 2, 'median_krw': '150'},
        {'month': '2026-10', 'sample_count': 0, 'median_krw': None},
        {'month': '2026-11', 'sample_count': 1, 'median_krw': '300'},
    ]


def test_month_rollover_and_empty_range():
    assert list(iter_months(date(2025, 12, 31), date(2026, 2, 1))) == ['2025-12','2026-01','2026-02']
    assert monthly_series([], start=date(2026, 11, 15), end=date(2026, 11, 14)) == []
