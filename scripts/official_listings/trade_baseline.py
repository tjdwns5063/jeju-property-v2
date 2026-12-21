"""D10 read-only audit. Run with the backend app on PYTHONPATH and API DB settings."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import json

from app.api.v2_official import (
    CONFIRMED_KEYS, mapping_conflict, official_complex, official_trades, trade_area,
)
from app.db import connection

WINDOWS = (30, 90, 180, 365)


def checkpoints(conn, day, region):
    return conn.execute("""
        SELECT to_char(m, 'YYYYMM') AS month,
               CASE WHEN cp.id IS NULL THEN 'MISSING_CHECKPOINT'
                    WHEN cp.last_attempt_status='FAILED' THEN 'REFRESH_FAILED'
                    WHEN s.id IS NULL THEN 'NO_COMPLETED_SNAPSHOT'
                    WHEN cp.last_attempt_status IS DISTINCT FROM 'COMPLETED' THEN 'REFRESH_PENDING'
                    WHEN s.actual_count=0 THEN 'COMPLETE_EMPTY'
                    ELSE 'COMPLETE' END AS coverage,
               cp.last_attempt_status, s.id AS snapshot,
               s.actual_count AS regional_rows, cp.last_success_at
        FROM generate_series(date_trunc('month', %s::date::timestamp),
                             date_trunc('month', %s::date::timestamp), interval '1 month') m
        LEFT JOIN v2.transaction_monthly_checkpoint cp
          ON cp.region_code=%s AND cp.contract_month=to_char(m,'YYYYMM')
        LEFT JOIN v2.transaction_month_snapshot s
          ON s.id=cp.current_snapshot_id AND s.checkpoint_id=cp.id AND s.status='COMPLETED'
        ORDER BY m
    """, (day - timedelta(days=max(WINDOWS)-1), day, region)).fetchall()


def baseline(conn, day, region):
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    conn.execute("SET LOCAL statement_timeout='120s'")
    run = conn.execute("SELECT * FROM v2.official_daily_runs WHERE day=%s", (day,)).fetchone()
    if not run:
        raise ValueError(f"No complete KCR observation for {day}")
    months = checkpoints(conn, day, region)
    # The comparison API selects the nearest area from all observed asking areas.
    areas = defaultdict(list)
    samples = defaultdict(dict)
    for row in conn.execute("""
        SELECT official_id,exclusive_area_m2,count(*) FILTER (WHERE day=%s) AS asks
        FROM v2.current_asking_fact WHERE left(official_id,5)=%s GROUP BY 1,2
    """, (day, region)):
        key, area = row["official_id"], row["exclusive_area_m2"]
        areas[key].append(area)
        if row["asks"]:
            samples[key][area] = row["asks"]

    mappings = Counter()
    counts = {w: Counter(dict.fromkeys(("pairs", "zero", "positive", "both_ge3",
                                        "unknown_mapping", "incomplete_months"), 0)) for w in WINDOWS}
    missing = {w: [m["month"] for m in months
                   if m["month"] >= (day-timedelta(days=w-1)).strftime("%Y%m")
                   and m["coverage"] not in ("COMPLETE", "COMPLETE_EMPTY")]
               for w in WINDOWS}
    leads = []
    for key in sorted(samples):
        item = official_complex(conn, key)
        confirmed = conn.execute(CONFIRMED_KEYS, {"official_id": key}).fetchall()
        trades = official_trades(conn, item)
        conflict = mapping_conflict(conn, item, confirmed, trades)
        status = ("CONFLICT" if conflict else "CONFIRMED" if confirmed else
                  "ADDRESS_NAME_MATCH" if trades else "UNMAPPED")
        mappings[status] += 1
        if status != "CONFIRMED":
            leads.append(dict(official_id=key, name=item["name"], status=status,
                              asks=sum(samples[key].values()),
                              candidate_keys=sorted({r["apt_seq"] for r in trades})))
        hits = {w: Counter() for w in WINDOWS}
        for row in trades:
            age = (day - row["contract_date"]).days
            if 0 <= age < max(WINDOWS):
                area = trade_area(row["exclu_use_ar"], areas[key])
                for w in WINDOWS:
                    if age < w:
                        hits[w][area] += 1
        for w in WINDOWS:
            for area, asks in samples[key].items():
                c = counts[w]
                c["pairs"] += 1
                if status in ("CONFLICT", "UNMAPPED"):
                    c["unknown_mapping"] += 1
                elif missing[w]:
                    c["incomplete_months"] += 1
                else:
                    n = hits[w][area]
                    c["positive" if n else "zero"] += 1
                    c["both_ge3"] += int(asks >= 3 and n >= 3)
    return dict(run=run, region=region, model=conn.execute(
        "SELECT policy,published,built_at FROM v2.price_model_state").fetchone(),
        months=months, incomplete_months=missing, complex_counts=mappings,
        pair_counts=counts, mapping_leads=sorted(leads, key=lambda r: -r["asks"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("region")
    args = parser.parse_args()
    with connection() as conn:
        print(json.dumps(baseline(conn, args.day, args.region), default=str, ensure_ascii=False, indent=2))
