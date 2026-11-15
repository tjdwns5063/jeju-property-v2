"""Standalone MOLIT monthly median series, without assuming a KCR identity link."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Iterable

from .rules import median_krw


def month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def iter_months(start: date, end: date) -> Iterable[str]:
    if end < start:
        return
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield f"{year:04d}-{month:02d}"
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def monthly_series(rows: Iterable[tuple[date, int]], *, start: date, end: date) -> list[dict]:
    """A missing month yields null median, never a carry-forward price."""
    grouped: dict[str, list[int]] = defaultdict(list)
    for day, amount in rows:
        if start <= day <= end:
            grouped[month_key(day)].append(amount)
    return [
        {"month": month,
         "sample_count": len(grouped[month]),
         "median_krw": str(median_krw(grouped[month])) if grouped[month] else None}
        for month in iter_months(start, end)
    ]
