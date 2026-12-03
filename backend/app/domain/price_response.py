"""Small, DB-free domain decisions for the asking vs. transaction comparison."""

from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from .rules import MIN_SAMPLES_FOR_GAP, gap_from_medians, median_krw

POLICY_VERSION = "v2-price-2026-11"


def amount_summary(values: Sequence[int]) -> dict:
    """Exact amounts are returned as strings, not floating point JSON numbers."""
    return {
        "sample_count": len(values),
        "median_krw": str(median_krw(list(values))) if values else None,
    }


def comparison_status(*, has_complete_run: bool, asking_count: int,
                      confirmed_mapping_count: int, transaction_count: int) -> str:
    if not has_complete_run:
        return "NO_COMPLETE_LIST_RUN_ON_DATE"
    if asking_count == 0:
        return "NO_VERIFIED_ASKING"
    if confirmed_mapping_count == 0:
        return "NO_CONFIRMED_MOLIT_MAPPING"
    if asking_count < MIN_SAMPLES_FOR_GAP:
        return "INSUFFICIENT_ASKING_SAMPLES"
    if transaction_count < MIN_SAMPLES_FOR_GAP:
        return "INSUFFICIENT_TRANSACTION_SAMPLES"
    return "COMPARABLE"


def compare_prices(*, has_complete_run: bool, asking: Sequence[int],
                   confirmed_mapping_count: int, transactions: Sequence[int]) -> dict:
    status = comparison_status(
        has_complete_run=has_complete_run,
        asking_count=len(asking),
        confirmed_mapping_count=confirmed_mapping_count,
        transaction_count=len(transactions),
    )
    return _price_response(status, asking, transactions, POLICY_VERSION)


def compare_official_prices(*, has_complete_run: bool, mapping_status: str, all_areas: bool,
                            asking: Sequence[int], transactions: Sequence[int]) -> dict:
    estimate_reasons = []
    if not has_complete_run:
        status = "NO_COMPLETE_LIST_RUN_ON_DATE"
    elif not asking:
        status = "NO_VERIFIED_ASKING"
    elif mapping_status == "CONFLICT":
        status = "MAPPING_CONFLICT"
    elif mapping_status == "UNMAPPED":
        status = "NO_LINK_EVIDENCE"
    elif not transactions:
        status = "NO_TRANSACTIONS_IN_SELECTION"
    else:
        if mapping_status == "ADDRESS_NAME_MATCH":
            estimate_reasons.append("ADDRESS_NAME_MATCH")
        if all_areas:
            estimate_reasons.append("ALL_AREAS")
        if min(len(asking), len(transactions)) < MIN_SAMPLES_FOR_GAP:
            estimate_reasons.append("SMALL_SAMPLE")
        status = "ESTIMATED" if estimate_reasons else "COMPARABLE"
    result = _price_response(status, asking, transactions, "official-gap-v2")
    return {**result, "estimate_reasons": estimate_reasons}


def _price_response(status: str, asking: Sequence[int], transactions: Sequence[int],
                    policy_version: str) -> dict:
    asking_summary = amount_summary(asking)
    transaction_summary = amount_summary(transactions)
    gap: Decimal | None = None
    if status in ("COMPARABLE", "ESTIMATED"):
        gap = gap_from_medians(Decimal(asking_summary["median_krw"]),
                               Decimal(transaction_summary["median_krw"]))
        if gap is None:
            status = "INVALID_TRANSACTION_MEDIAN"
    return {
        "status": status,
        "asking": asking_summary,
        "transactions": transaction_summary,
        "gap_percent": format(gap.normalize(), "f") if gap is not None else None,
        "policy_version": policy_version,
    }
