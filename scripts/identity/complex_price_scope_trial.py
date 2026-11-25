"""Read-only retrospective comparison on the corrected 2026-11-22 graph."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import argparse
import json
from pathlib import Path
import re
import runpy

import psycopg
from psycopg.rows import dict_row

from backend.app.domain.asking import classify_run
from backend.app.domain.graph_price_mapping import trade_signature
from backend.app.domain.price_response import compare_prices
from backend.app.domain.rules import AREA_TOLERANCE_M2, transaction_window_bounds
from scripts.identity.complex_identity_inputs import complex_name
from scripts.identity.complex_r5_experiment import dong_key, normalized_road
from scripts.identity.molit_mapping_candidates import find_password

ART = Path("artifacts")
OUT = ART / "complex-price-scope-20261122"
DAY = date(2026, 11, 22)


def lot(row):
    m = re.fullmatch(r"(\d+)(?:-(\d+))?", row["jibun"] or "")
    if m and row["umd_cd"] and row["land_cd"] in ("1", "2"):
        return f"50110-{row['umd_cd'].zfill(5)}-{int(row['land_cd'])-1}-{int(m[1]):04}-{int(m[2] or 0):04}"


def assess(row, decision, profiles, sales, lot_seqs):
    titles = {k: row["titles"][k] for k in decision["matched_title_ids"]}
    scope = {p for t in titles.values() for p in [t["parcel"], *t["attached"]]}
    seqs = sorted({s for p in scope for s in lot_seqs[p]})
    notes = []
    verified = set()
    accepted = []
    reasons = []
    if decision["state"] not in ("FULL_SCOPE", "MULTIPLE_OFFICIAL"):
        reasons.append("KCR_FULL_SCOPE_UNVERIFIED")
    if not seqs:
        reasons.append("NO_MOLIT_SEQUENCE")
    names = {complex_name(row["name"])}
    for c in profiles:
        if c["id"] in decision["observed_official_ids"]:
            names.update(complex_name(v) for k,v in c["basic"].items() if k.startswith("단지명_") and v)
    for seq in seqs:
        demonstrated = set()
        errors = Counter()
        if not seq:
            reasons.append("MISSING_MOLIT_SEQUENCE_ID")
            continue
        for sale in sales[seq]:
            if complex_name(sale["apt_name"]) not in names:
                errors["NAME"] += 1
                continue
            road = sale["road"]
            possible = [k for k,t in titles.items()
                        if sale["parcel"] in {t["parcel"], *t["attached"]}
                        and sale["build_year"] and t["approval"].startswith(str(sale["build_year"]))
                        and sale["exclu_use_ar"] in t["apartment_areas"]
                        and (not road or normalized_road(t["road"]) == road)
                        and (not sale["dong"] or dong_key(t["dong"]) == dong_key(sale["dong"]))]
            if not possible:
                errors["PARCEL_YEAR_AREA_ROAD_OR_DONG"] += 1
            if len(possible) == 1:
                demonstrated.update(possible)
        notes.append(dict(seq=seq, historical_rows=len(sales[seq]), titles=sorted(demonstrated), exceptions=dict(errors)))
        if errors or not demonstrated:
            reasons.append("COMPETING_OR_UNRESOLVED_SEQUENCE")
        else:
            if verified & demonstrated:
                reasons.append("SEQUENCE_FOOTPRINTS_OVERLAP")
            verified.update(demonstrated)
            accepted.append(seq)
    apartment_titles = {k for k,t in titles.items() if t["apartment_areas"]}
    if not apartment_titles or verified != apartment_titles:
        reasons.append("APARTMENT_TITLE_COVERAGE_UNVERIFIED")
    if set(decision["residential_uses"]) - {"아파트"}:
        reasons.append("KCR_MIXED_RESIDENTIAL_USE")
    return dict(status="FULL_CANDIDATE" if not reasons else "PARTIAL_EVIDENCE" if verified else "UNVERIFIED",
                reasons=sorted(set(reasons)), sequences=notes, supported_sequences=accepted)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph-release", type=Path, help="Export the verified scope for the backend")
    args = parser.parse_args()
    graph = runpy.run_path(str(ART / "complex-identity-cross-review-20261122/replay.py"))
    cases = graph["cases"]
    asks, sales, lot_seqs = defaultdict(list), defaultdict(list), defaultdict(set)
    with psycopg.connect(host="127.0.0.1", port=5433, dbname="jeju_property_v2", user="jeju_v2",
                         password=find_password(Path.cwd()), row_factory=dict_row,
                         options="-c default_transaction_read_only=on") as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        run = conn.execute("SELECT run_id FROM v2.daily_complete_list_run WHERE day=%s",(DAY,)).fetchone()["run_id"]
        observations = classify_run(conn, run)
        for o in observations:
            if o["source_complex_id"] in cases and not o["exclusion_reason"]:
                asks[o["source_complex_id"],o["source_area_id"]].append((o["source_offer_id"],int(o["price_amount_krw"])))
        areas = conn.execute("""SELECT source_complex_id,source_area_id,exclusive_area_m2
            FROM v2.complex_area_type WHERE provider='KCR' AND verification_basis='KCR_AREA_TYPE'
            AND exclusive_area_m2>0 AND source_area_id IS NOT NULL ORDER BY 1,2""").fetchall()
        confirmed = conn.execute("""SELECT count(*) n FROM v2.complex_mapping WHERE provider='MOLIT'
            AND match_status='CONFIRMED' AND valid_to IS NULL""").fetchone()["n"]
        for sale in conn.execute("""SELECT apt_seq,apt_name,umd_cd,land_cd,jibun,build_year,exclu_use_ar,
            contract_date,deal_amount_krw,road_nm,source_item->>'roadNmBonbun' AS main,
            source_item->>'roadNmBubun' AS sub,source_item->>'aptDong' AS dong,snapshot_id,item_ordinal
            FROM v2.transaction_eligible_sale WHERE region_code='50110' AND contract_date<=%s
            ORDER BY contract_date,snapshot_id,item_ordinal""",(DAY,)):
            seq = sale["apt_seq"] or ""
            sale["parcel"] = lot(sale)
            main_no, sub = sale["main"] or "", sale["sub"] or ""
            sale["road"] = normalized_road(f"{sale['road_nm']} {int(main_no)}" +
                (f"-{int(sub)}" if sub.isdigit() and int(sub) else "")) if sale["road_nm"] and main_no.isdigit() and int(main_no) else ""
            sales[seq].append(sale)
            lot_seqs[sale["parcel"]].add(seq or "")
    results = {}
    for idx,row in cases.items():
        for t in row["titles"].values():
            t["apartment_areas"] = set()
        for u in row["units"].values():
            if u["verified_title"] and u["use"] == "아파트" and u["private_area_m2"]:
                row["titles"][u["verified_title"]]["apartment_areas"].add(Decimal(u["private_area_m2"]))
        results[idx]=dict(name=row["name"],**assess(row,graph["new"][idx],graph["profiles"][idx],sales,lot_seqs))
    owners = defaultdict(set)
    for idx,r in results.items():
        for seq in r["supported_sequences"]:
            owners[seq].add(idx)
    for idx,r in results.items():
        if any(len(owners[s])>1 for s in r["supported_sequences"]):
            r["reasons"].append("COMPETING_KCR_ID")
            r["status"]="PARTIAL_EVIDENCE"
    if args.graph_release:
        mappings = {
            idx: {seq: sorted({trade_signature(row) for row in sales[seq]})
                  for seq in r["supported_sequences"]}
            for idx, r in results.items() if r["status"] == "FULL_CANDIDATE"
        }
        assert len({seq for mapping in mappings.values() for seq in mapping}) == sum(map(len, mappings.values()))
        release = {"version": f"graph-price-scope-{DAY}", "mappings": mappings}
        args.graph_release.parent.mkdir(parents=True, exist_ok=True)
        staging = args.graph_release.with_suffix(".tmp")
        staging.write_text(json.dumps(release, sort_keys=True, separators=(",", ":")) + "\n")
        staging.replace(args.graph_release)
    by_source = defaultdict(list)
    for a in areas:
        by_source[a["source_complex_id"]].append(a["exclusive_area_m2"])
    combos=[]
    for a in areas:
        idx, aid, size = a["source_complex_id"], a["source_area_id"], a["exclusive_area_m2"]
        if idx not in results:
            continue
        r=results[idx]
        av=asks[idx,aid]
        item=dict(kcr=idx,area_id=aid,m2=str(size),scope=r["status"],asking_count=len(av))
        if r["status"]=="FULL_CANDIDATE":
            sample=[s for seq in r["supported_sequences"] for s in sales[seq]
                    if abs(s["exclu_use_ar"]-size)<=AREA_TOLERANCE_M2]
            eligible = [s for s in sample if sum(abs(s["exclu_use_ar"]-other)<=AREA_TOLERANCE_M2
                        for other in by_source[idx]) == 1]
            item["windows"]={}
            for days in (90,180,365):
                start,_=transaction_window_bounds(DAY,days)
                trades=[s for s in eligible if s["contract_date"]>=start]
                item["windows"][days]=compare_prices(has_complete_run=True,asking=[p for _,p in av],
                    confirmed_mapping_count=len(r["supported_sequences"]),transactions=[s["deal_amount_krw"] for s in trades])
                item["windows"][days]["ambiguous_sale_rows_excluded"] = sum(s["contract_date"]>=start for s in sample)-len(trades)
        combos.append(item)
    summary=dict(day=str(DAY),run=run,cohort=len(results),confirmed_operational_molit=confirmed,
        scope_counts=dict(Counter(r["status"] for r in results.values())),verified_area_types=len(combos),
        asking_observations=sum(len(v) for v in asks.values()),list_rows=len(observations),
        asking_exclusions=dict(Counter(o["exclusion_reason"] or "INCLUDED" for o in observations)),
        full_area_types=sum("windows" in c for c in combos),windows={})
    for days in (90,180,365):
        rows=[c["windows"][days] for c in combos if "windows" in c]
        summary["windows"][days]=dict(both_sides=sum(bool(r["asking"]["sample_count"] and r["transactions"]["sample_count"]) for r in rows),
                                      gap_ready=sum(r["status"]=="COMPARABLE" for r in rows))
    OUT.mkdir(exist_ok=True)
    for f,obj in [("summary",summary),("scope",results),("area-comparisons",combos)]:
        (OUT/(f+".json")).write_text(json.dumps(obj,ensure_ascii=False,indent=2))
    print(summary)

if __name__=="__main__":
    main()
