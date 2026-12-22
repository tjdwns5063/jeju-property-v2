"""Aggregate only. Run with backend on PYTHONPATH against a restored DB."""

from collections import Counter, defaultdict
from datetime import date
import json
from time import perf_counter

from app.api.ad_history import calendar, load, replay
from app.db import connection
from app.domain.ad_changes import _price


def measure(runs, grouped):
    t = perf_counter()
    events, baseline, gaps, durations, changes, repeats, conflicts = [
        Counter() for _ in range(7)
    ]
    original, held, coverage = Counter(), 0, Counter()
    returning_prices = Counter()
    daily = defaultdict(Counter)
    positions = {r["run_id"]: i for i, r in enumerate(runs)}
    for rows in grouped.values():
        selected = {k: v for k, v in rows.items() if k in positions}
        if not selected:
            continue
        repeats[len(selected)] += 1
        old = None
        length = 0
        for row in sorted(selected.values(), key=lambda r: r["day"]):
            price = _price(row)
            sale = row["trade_type"] == "매매"
            daily[str(row["day"])].update(
                total=1,
                sale=int(sale),
                parsed=int(price is not None),
                failed=int(sale and not price),
                detail=int(row["detail_available"]),
                source=int(bool(row["source_complex_id"])),
                linked=int(bool(row["official_id"])),
                verified=int(bool(row["exclusive_area_m2"])),
            )
            if old and positions[row["run_id"]] != positions[old["run_id"]] + 1:
                original[length] += 1
                length = 0
            length += 1
            if (
                old
                and positions[row["run_id"]] == positions[old["run_id"]] + 1
                and price
                and _price(old)
            ):
                delta = price - _price(old)
                baseline[
                    "PRICE_DOWN" if delta < 0 else "PRICE_UP" if delta else "UNCHANGED"
                ] += 1
            old = row
        original[length] += 1
        result = replay(runs, selected, expand=False)
        durations.update(e["count"] for e in result["episodes"])
        held += len({item["segment"] for item in result["timeline"]}) > 1
        n = 0
        for item in result["timeline"]:
            if "UNSEEN" not in item["events"]:
                coverage["linked" if item["official_id"] else "unlinked"] += 1
            events.update(item["events"])
            conflicts.update(item.get("conflicts", []))
            if "REAPPEARED" in item["events"]:
                gaps[item["missed"]] += 1
                returning_prices.update(item["events"][1:])
            if item.get("delta_krw"):
                n += 1
        changes[n] += 1
    totals = sum(daily.values(), Counter())
    for run in runs:
        counts = daily[str(run["day"])]
        assert counts["total"] == run["imported_row_count"], run
        counts.update(run_id=run["run_id"], valid_runs=run["valid_runs"])
    return dict(
        returning_prices=returning_prices,
        held_numbers=held,
        generated=coverage,
        original_durations=original,
        daily=daily,
        totals=totals,
        events=events,
        d10=baseline,
        gaps=gaps,
        durations=durations,
        changes=changes,
        observations_per_number=repeats,
        conflicts=conflicts,
        replay_seconds=round(perf_counter() - t, 3),
    )


if __name__ == "__main__":
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL statement_timeout='180s'")
        runs = calendar(conn, None)
        grouped = defaultdict(dict)
        times = []
        t = perf_counter()
        latest = load(conn, runs[-1:], "as_known")
        increment = round(perf_counter() - t, 3)
        for i in range(0, len(runs), 5):
            t = perf_counter()
            for offer, rows in load(conn, runs[i : i + 5], "as_known").items():
                grouped[offer].update(rows)
            times.append(round(perf_counter() - t, 3))
        assert all(
            grouped[k][runs[-1]["run_id"]] == v[runs[-1]["run_id"]]
            for k, v in latest.items()
        )
        result = {"load_seconds": times, "latest_load_seconds": increment}
        for name, selected in (
            (
                "d10",
                [
                    r
                    for r in runs
                    if date(2026, 11, 23) <= r["day"] <= date(2026, 12, 20)
                ],
            ),
            ("extended", [r for r in runs if r["day"] >= date(2026, 11, 23)]),
            ("all", runs),
        ):
            result[name] = measure(selected, grouped)
        print(json.dumps(result, sort_keys=True, indent=2))
