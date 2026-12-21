"""D11 regional replay. Run in a single read-only repeatable-read transaction."""

from collections import Counter, defaultdict
from datetime import date, timedelta
import json

from app.api.identity import Identity, area_types, coverage, locality, nearest
from app.api.v2_official import latest_day, area_key
from app.db import connection
from trade_baseline import (
    WINDOWS,
    checkpoints,
    CONFIRMED_KEYS,
    mapping_conflict,
    official_complex,
    official_trades,
)


class Baseline:
    """Call the unchanged D10 SQL, including all-history address checks."""

    def __init__(self, conn, months):
        self.conn = conn
        self.months = months

    def resolve(self, oid, check_all=False):
        item = official_complex(self.conn, oid)
        keys = self.conn.execute(CONFIRMED_KEYS, dict(official_id=oid)).fetchall()
        rows = official_trades(self.conn, item)
        if mapping_conflict(self.conn, item, keys, rows):
            return {"status": "CONFLICT"}, []
        status = "CONFIRMED" if keys else "ADDRESS_NAME_MATCH" if rows else "UNMAPPED"
        return {"status": status}, rows


def summarize(identity, day, samples, areas):
    status = Counter()
    detail = {}
    counts = {}
    for w in WINDOWS:
        complete = coverage(identity.months, day - timedelta(days=w - 1), day)["complete"]
        counts[w] = dict(
            complete=complete,
            positive=0,
            zero=0,
            unknown=0,
            incomplete=0,
            matched=0,
            both_ge3=0,
            area_unmatched=0,
        )
    for oid, asks in sorted(samples.items()):
        link, rows = identity.resolve(oid, check_all=False)
        status[link["status"]] += 1
        linked = link["status"] in ("CONFIRMED", "ADDRESS_NAME_MATCH")
        hits = {w: Counter() for w in WINDOWS}
        for row in rows:
            age = (day - row["contract_date"]).days
            if 0 <= age < 365:
                area, _ = nearest(row["exclu_use_ar"], areas[oid])
                for w in WINDOWS:
                    if age < w:
                        hits[w][area] += 1
        for area, n in sorted(asks.items()):
            values = []
            for w in WINDOWS:
                c = counts[w]
                matches = hits[w][area]
                if not linked:
                    c["unknown"] += 1
                    values.append(None)
                elif not c["complete"]:
                    c["incomplete"] += 1
                    values.append("INCOMPLETE")
                else:
                    c["matched"] += matches
                    c["positive" if matches else "zero"] += 1
                    c["both_ge3"] += int(matches >= 3 and n >= 3)
                    c["area_unmatched"] += int(not matches and bool(hits[w]))
                    values.append(matches)
            detail[oid, area] = [link["status"], n, values]
    return dict(
        status=status, pairs=len(detail), asks=sum(v[1] for v in detail.values()), windows=counts
    ), detail


def core(identity, day, samples, variants):
    leads = []
    for oid, asks in samples.items():
        link, rows = identity.resolve(oid, check_all=False)
        item = identity.catalog[oid]
        count = sum(0 <= (day - r["contract_date"]).days < 365 for r in rows)
        if link["status"] in ("UNMAPPED", "CONFLICT"):
            count = None
        candidates = identity.by_lot[locality(item["address"])] if count is None else []
        leads.append(
            dict(
                same_lot_review=sorted(
                    {
                        (
                            r["apt_seq"],
                            r["apt_name"],
                            r["build_year"],
                            area_key(r["exclu_use_ar"]),
                            r["building"] or "",
                        )
                        for r in candidates
                    },
                    key=str,
                ),
                official_id=oid,
                name=item["name"],
                lot=locality(item["address"]),
                aliases=item["aliases"],
                asks=sum(asks.values()),
                trades=count,
                years=sorted({r["build_year"] for r in rows if r["build_year"]}),
                sale_areas=sorted({area_key(r["exclu_use_ar"]) for r in rows}),
                areas={
                    area_key(a): sorted({v["supply_area_m2"] for v in vv if v["supply_area_m2"]})
                    for a, vv in sorted(variants[oid].items())
                },
                **link,
            )
        )
    return sorted(leads, key=lambda r: (-r["asks"] - (r["trades"] or 0), -r["asks"], r["official_id"]))[
        :50
    ]


def audit(conn, region="50110"):
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    conn.execute("SET LOCAL statement_timeout='120s'")
    latest = latest_day(conn)
    days = sorted({date(2026, 11, 30), date(2026, 12, 20), latest})
    original = Baseline(conn, Identity(conn, latest, region, "latest").months)
    all_areas = defaultdict(set)
    facts = defaultdict(lambda: defaultdict(Counter))
    for r in conn.execute(
        """SELECT official_id,day,exclusive_area_m2,count(*) n
            FROM v2.current_asking_fact WHERE left(official_id,5)=%s GROUP BY 1,2,3""",
        (region,),
    ):
        all_areas[r["official_id"]].add(r["exclusive_area_m2"])
        facts[r["day"]][r["official_id"]][r["exclusive_area_m2"]] = r["n"]
    out = dict(region=region, windows=WINDOWS, days={})
    for day in days:
        run = conn.execute("SELECT * FROM v2.official_daily_runs WHERE day=%s", (day,)).fetchone()
        if not run or run["run_id"] != {days[0]: 521, date(2026, 12, 20): 543}.get(day, run["run_id"]):
            raise ValueError(f"Run changed for {day}")
        data = dict(run=run, months=checkpoints(conn, day, region), changes=[])
        out["days"][day.isoformat()] = data
        data["D10"], previous = summarize(original, day, facts[day], all_areas)
        data["all_snapshot_ids"] = {}
        for mode in ("latest", "as_known"):
            identity = Identity(conn, day, region, mode)
            identity.load_sales()
            data["all_snapshot_ids"][mode] = {
                k: str(m["snapshot"]) for k, m in identity.months.items() if m["snapshot"]
            }
            obs = defaultdict(list)
            plans = defaultdict(list)
            samples = defaultdict(Counter)
            for r in identity.observations():
                oid = r["official_id"]
                obs[oid].append(r)
                if r["day"] == day:
                    samples[oid][r["exclusive_area_m2"]] += 1
            for r in identity.plans():
                plans[r["official_id"]].append(r)
            variants = {k: area_types(obs[k], plans[k]) for k in samples}
            data[mode], current = summarize(identity, day, samples, variants)
            if mode == "latest":
                _, control = summarize(identity, day, samples, all_areas)
                frozen_areas = variants
            else:
                _, control = summarize(identity, day, samples, frozen_areas)
            data[mode]["snapshots"] = [
                m for k, m in identity.months.items() if k >= data["months"][0]["month"]
            ]
            for key in sorted(previous.keys() | current.keys()):
                before, after = previous.get(key), current.get(key)
                if before == after:
                    continue
                oid, area = key
                if not before or not after or before[1] != after[1]:
                    reason = "OBSERVATION_OR_LINK_TIME"
                elif before[0] != after[0]:
                    reason = "IDENTITY_" + identity.resolve(oid, False)[0]["reason"]
                elif control.get(key) != after:
                    reason = "AREA_CUTOFF" if mode == "latest" else "AREA_KNOWLEDGE"
                else:
                    reason = "IDENTITY_OR_CONTRACT_CUTOFF" if mode == "latest" else "SNAPSHOT_CUTOFF"
                data["changes"].append([mode, oid, area_key(area), reason, before, after])
            previous = current
            if day == latest and mode == "as_known":
                out["core"] = core(identity, day, samples, variants)
            for oid, seq in [
                ("50110120132530", "50110-3078"),
                ("50110120132499", "50110-3077"),
                ("50110120375465", "50110-4522"),
            ]:
                link, _ = identity.resolve(oid, False)
                assert link["source_keys"] == [dict(region_code=region, apt_seq=seq)]
                assert link["status"] == "ADDRESS_NAME_MATCH"
            assert identity.resolve("50110120416658", False)[0]["status"] == "CONFLICT"
    return out


if __name__ == "__main__":
    with connection() as conn:
        print(json.dumps(audit(conn), default=str, ensure_ascii=False, indent=2))
