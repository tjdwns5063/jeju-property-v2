"""Run the relationship policy on frozen inputs. No operational writes or API calls."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from scripts.identity.complex_identity_addresses import legal_codes, lot_key
from scripts.identity.complex_identity_inputs import csv_rows, read_json
from scripts.identity.complex_identity_v2_rules import UNIT_FAMILY, VERSION, assess_candidate, decide
from scripts.identity.complex_register_bulk import digest_file
from scripts.identity.complex_register_capture import parcel_key
from scripts.identity.complex_r5_holdout import molit_by_parcel

DATE = "20261122"
DEFAULT_OUT = Path(f"artifacts/complex-identity-v2-{DATE}")
REB_NAMES = ("단지명_건축물대장", "단지명_공시가격", "단지명_도로명주소")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path, value):
    path.write_text(encode(value) + "\n", encoding="utf-8")


def load_cases(r5, frozen):
    v1 = {row["source_id"]: row for row in frozen["run"]["results"]}
    with sqlite3.connect((r5 / "audit.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        cases = {idx: json.loads(data) for idx, data in db.execute(
            "SELECT source_id, evidence_json FROM complex_decision ORDER BY source_id")}
        if len(cases) != 745 or cases.keys() != v1.keys():
            raise ValueError("Frozen R5 and V1 must have the same 745 source IDs")
        for idx, row in cases.items():
            prior = v1[idx]
            if prior["complex_id"] != row["complex_id"] or prior["levels"] != row["v1_levels"]:
                raise ValueError(f"Frozen V1 case mismatch for {idx}")
            row["titles"] = {t["title_id"]: t for t in row["titles"]}
            row["units"] = {}
            row["source_status"] = prior["source_rule"]["status"]
            row["facts"] = [frozen["evidence"][key] for key in sorted(
                set(prior["evidence"]["R1"]) | set(prior["evidence"]["R2"]) | set(prior["evidence"]["R4"]))]
            row["parcels"] = sorted({row["parcel"], *(t["parcel"] for t in row["titles"].values()),
                                     *(p for t in row["titles"].values() for p in t["attached"])} - {None, ""})
        for idx, pk, parent, raw_parent, bucket, use, area, data in db.execute("""
            SELECT source_id, unit_pk, title_pk, observed_title_pk, bucket, use, private_area_m2, evidence_json
            FROM unit ORDER BY source_id, unit_pk
        """):
            item = json.loads(data)
            if pk != item["unit_id"] or raw_parent != item["title_id"]:
                raise ValueError(f"Frozen register unit mismatch for {idx}/{pk}")
            cases[idx]["units"][pk] = {
                "verified_title": parent, "observed_title": raw_parent, "bucket": bucket,
                "use": use, "private_area_m2": area, "private_rows": item["private_rows"],
            }
    return cases


def catalogs(raw, price):
    codes = legal_codes(raw)
    groups, price_keys = defaultdict(list), defaultdict(set)
    for lot, rows in price["parcels"].items():
        for p in rows:
            if p["complex_code"] and p["complex_code"] != "0":
                groups[p["complex_code"]].append(dict(p, parcel=lot))
                price_keys[lot, p["name"].strip()].add(p["complex_code"])
    official, by_lot, owners = {}, defaultdict(set), defaultdict(set)
    variants = defaultdict(list)
    for line, basic in csv_rows(raw / "public-15106861.download"):
        oid = basic["단지고유번호"]
        if basic["단지종류"] not in {"1", "2"} or not oid.startswith("50110"):
            continue
        lot = lot_key(basic["주소"], codes)
        roster_codes = sorted(price_keys[lot, basic["단지명_공시가격"].strip()])
        for code in roster_codes:
            owners[code].add(oid)
        if lot:
            by_lot[lot].add(oid)
        if oid not in official:
            official[oid] = {"id": oid, "parcel": lot, "basic": basic, "basic_row": line,
                             "dongs": [], "roster_codes": roster_codes}
        elif basic != official[oid]["basic"]:
            variants[oid].append({"source_row": line, "parcel": lot, "basic": basic, "roster_codes": roster_codes})
    for line, dong in csv_rows(raw / "public-15106866.download"):
        if dong["단지고유번호"] in official:
            official[dong["단지고유번호"]]["dongs"].append(dict(dong, source_row=line))
    for oid, alternatives in variants.items():
        official[oid]["variants"] = alternatives
        official[oid]["roster_codes"] = sorted({*official[oid]["roster_codes"],
                                                *(code for a in alternatives for code in a["roster_codes"])})
    return official, by_lot, groups, owners


def find_peers(cases, profiles):
    by_title, by_official = defaultdict(set), defaultdict(set)
    for idx, row in cases.items():
        for unit in row["units"].values():
            if unit["bucket"] == "RESIDENTIAL" and unit["verified_title"]:
                by_title[unit["verified_title"]].add(idx)
        for candidate in profiles[idx]:
            if candidate["part"]:
                by_official[candidate["id"]].add(idx)

    peers = defaultdict(set)
    for cluster in by_official.values():
        for idx in cluster:
            peers[idx].update(cluster - {idx})

    def footprints(idx):
        return {pk for c in profiles[idx] if c["part"] for roster in c["rosters"].values()
                for pk in roster["matched_title_ids"]}

    # A shared parcel alone is weak. A common residential title in two source
    # scopes remains a competitor unless the observed relationships separate them.
    scoped = {idx: footprints(idx) for idx in cases}
    for title, cluster in by_title.items():
        for idx in cluster:
            for other in cluster - {idx}:
                if scoped[idx] and scoped[other]:
                    competing = title in scoped[idx] and title in scoped[other]
                else:
                    competing = (cases[idx]["parcel"] == cases[other]["parcel"]
                                 or title in scoped[idx] | scoped[other])
                if competing:
                    peers[idx].add(other)
    return peers


def evaluate(cases, catalog, official_lots, groups, roster_owners, mappings_snapshot):
    active = [m for m in mappings_snapshot
              if m["provider"] == "REB" and m["match_status"] == "CONFIRMED" and m["valid_to"] is None]
    by_complex, by_official = defaultdict(set), defaultdict(set)
    mappings = defaultdict(list)
    for m in active:
        mappings[m["complex_id"]].append(m)
        by_complex[m["complex_id"]].add(m["identifier_value"])
        by_official[m["identifier_value"]].add(m["complex_id"])
    profiles = {}
    for idx, row in cases.items():
        row["active_reb_mappings"] = mappings[row["complex_id"]]
        ids = {c["official_id"] for c in row["candidates"]}
        for lot in row["parcels"]:
            ids.update(official_lots[lot])
        profiles[idx] = [assess_candidate(row, catalog[oid], groups, roster_owners)
                         for oid in sorted(ids)]
    peers = find_peers(cases, profiles)
    decisions = {idx: decide(row, profiles[idx], peers[idx], by_complex[row["complex_id"]], by_official)
                 for idx, row in cases.items()}
    return profiles, decisions


def summarize(results, first):
    return {
        "cohort": len(results),
        "levels": {
            "original_v1": {level: sum(r["levels"][level]["status"] == "CONFIRMED" for r in first)
                            for level in ("L1", "L2")},
            **{name: {level: sum(r[name][level]["status"] == "CONFIRMED" for r in results)
                      for level in ("L1", "L2")} for name in ("v1", "r5")},
            "v2": {"L1": sum(r["v2"]["identity"] == "CONFIRMED" for r in results),
                   "L2": sum(r["v2"]["residential_scope"] == "FULL" for r in results)},
        },
        "states": dict(Counter(r["v2"]["state"] for r in results)),
        "relationships": dict(Counter(r["v2"]["relationship"] or "UNVERIFIED" for r in results)),
        "r5_gains": [r["id"] for r in results if r["v2"]["state"] == "FULL_SCOPE"
                     and r["r5"]["L1"]["status"] != "CONFIRMED"],
        "r5_holds": [r["id"] for r in results if r["v2"]["state"] != "FULL_SCOPE"
                     and r["r5"]["L1"]["status"] == "CONFIRMED"],
        "new_1to1_vs_operations": [r["id"] for r in results if r["v2"]["state"] == "FULL_SCOPE"
                                    and not r["v2"]["existing_reb"]],
        "operating_conflicts": [r["id"] for r in results if r["v2"]["operating_conflicts"]],
        "missing_register": sum(r["coverage"]["register_missing"] for r in results),
        "incomplete_register": sum(not r["coverage"]["register_complete"] for r in results),
        "missing_price": sum(r["coverage"]["price_missing"] for r in results),
        "missing_price_at_parcels": sum(r["coverage"]["price_at_parcels_missing"] for r in results),
        "no_official_candidate": sum(not r["candidates"] for r in results),
        "partial_scope": sum(r["v2"]["residential_scope"] == "PARTIAL" for r in results),
        "reasons": dict(Counter(reason for r in results if r["v2"]["state"] != "FULL_SCOPE"
                                for reason in r["v2"]["reasons"])),
    }


def molit_observations(transactions, parcels):
    observations = {}
    for lot in parcels:
        for sale in transactions[lot]:
            seq = sale["apt_seq"]
            if not seq:
                continue
            group = observations.setdefault((lot, seq), {"parcel": lot, "id": seq, "count": 0,
                                                          "names": set(), "years": set(), "examples": [],
                                                          "first_contract_date": sale["contract_date"],
                                                          "last_contract_date": sale["contract_date"]})
            group["count"] += 1
            group["first_contract_date"] = min(group["first_contract_date"], sale["contract_date"])
            group["last_contract_date"] = max(group["last_contract_date"], sale["contract_date"])
            group["names"].add(sale["apt_name"])
            if sale["build_year"]:
                group["years"].add(sale["build_year"])
            if len(group["examples"]) < 3:
                group["examples"].append(sale)
    return [dict(g, names=sorted(g["names"]), years=sorted(g["years"]))
            for _, g in sorted(observations.items())]


def relationship_graph(result, row, official, groups, provenance):
    idx, decision = result["id"], result["v2"]
    edges = []

    def edge(left, right, kind, provider, original_ids, ref, observed_at=None, retrieved_at=None,
             inferred=False, family=None):
        edges.append({"from": left, "to": right, "kind": kind,
                      "mode": "INFERRED" if inferred else "OBSERVED", "provider": provider,
                      "original_ids": original_ids, "reference": ref, "observed_at": observed_at,
                      "retrieved_at": retrieved_at, "family": family or provider, "rule_version": VERSION})

    kcr = "KCR:" + idx
    source_facts = [f for f in row["facts"] if f["kind"] in {
        "COMPLEX_PAGE", "EXACT_PARCEL_VERIFICATION", "LEGAL_DONG_CODE"}]
    if row["parcel"]:
        for fact in source_facts:
            if fact["kind"] == "COMPLEX_PAGE" and fact["normalized"].get("parcel") == row["parcel"]:
                edge(kcr, "PARCEL:" + row["parcel"], "SOURCE_ADDRESS", "KCR", [idx, fact["source_key"]],
                     fact["reference"], fact["observed_at"], fact["retrieved_at"])
        edge(kcr, "PARCEL:" + row["parcel"], "NORMALIZED_SOURCE_PARCEL", "V2",
             [idx, row["parcel"]], source_facts, inferred=True, family="KCR_ADDRESS")
    registers = [f for f in row["facts"] if f["kind"] == "REGISTER_HIERARCHY"]
    for fact in registers:
        monthly = fact["provider"] == "BUILDING_HUB_MONTHLY"
        times = (("2026-10", provenance["register"]["basis"]["source"]["retrieved_at"])
                 if monthly else (fact["observed_at"], fact["retrieved_at"]))
        for recap in fact["observed"]["recaps"]:
            pk = str(recap["mgmBldrgstPk"])
            edge("RECAP:" + pk, "PARCEL:" + parcel_key(recap), "RECAP_PARCEL", fact["provider"],
                 [pk], fact["reference"], *times, family=UNIT_FAMILY)
        for title in fact["observed"]["titles"]:
            pk = title["title_pk"]
            if pk not in row["titles"]:
                continue
            title = row["titles"][pk]
            key = "TITLE:" + pk
            edge(key, "PARCEL:" + title["parcel"], "TITLE_PARCEL", fact["provider"],
                 [pk], fact["reference"], *times, family=UNIT_FAMILY)
            for parcel in title["attached"]:
                edge(key, "PARCEL:" + parcel, "ATTACHED_PARCEL", fact["provider"],
                     [pk, parcel], fact["reference"], *times, family=UNIT_FAMILY)
            if title["parent"]:
                edge(key, "RECAP:" + title["parent"],
                     "UPPER_REGISTER" if title["parent_verified"] else "UPPER_REGISTER_UNVERIFIED",
                     fact["provider"], [pk, title["parent"]], fact["reference"], *times, family=UNIT_FAMILY)
    for pk, unit in row["units"].items():
        if unit["observed_title"]:
            refs = [f["reference"] for f in registers if any(
                t["title_pk"] == unit["observed_title"] for t in f["observed"]["titles"])]
            monthly = bool(unit["private_rows"] and isinstance(unit["private_rows"][0], int))
            edge("REGISTER_UNIT:" + pk, "TITLE:" + unit["observed_title"],
                 "UNIT_PARENT" if unit["verified_title"] else "UNIT_PARENT_UNVERIFIED",
                 "BUILDING_HUB_MONTHLY" if monthly else "BUILDING_HUB", [pk, unit["observed_title"]],
                 {"registers": refs, "private_rows": unit["private_rows"],
                  "private_area_m2": unit["private_area_m2"], "use": unit["use"], "bucket": unit["bucket"]},
                 "2026-10" if monthly else next((f["observed_at"] for f in registers if f["observed_at"]), None),
                 provenance["register"]["unit"]["source"]["retrieved_at"] if monthly else
                 next((f["retrieved_at"] for f in registers if f["retrieved_at"]), None), family=UNIT_FAMILY)
    price = provenance["price"]
    code_edges = set()
    for c in result["candidates"]:
        oid = c["id"]
        reb = "REB:" + oid
        for item in (official[oid], *official[oid].get("variants", [])):
            if item["parcel"]:
                basic_row = item.get("basic_row", item.get("source_row"))
                edge(reb, "PARCEL:" + item["parcel"], "OFFICIAL_ADDRESS", "REB", [oid, basic_row],
                     provenance["reb"], retrieved_at=provenance["reb"]["retrieved_at"])
        for code, roster in sorted(c["rosters"].items()):
            for p in groups[code]:
                price_id = f"PRICE_UNIT:{price['date']}:{p['row']}"
                observed_id = [code, p["row"], p["unit_id"]]
                match_key = (price_id, p["parcel"])
                if match_key not in code_edges:
                    code_edges.add(match_key)
                    row_ref = {"source": price, "record": p}
                    edge(price_id, "PARCEL:" + p["parcel"], "PRICE_UNIT_ADDRESS", "PRICE", observed_id,
                         row_ref, price["date"], family=UNIT_FAMILY)
                    if p["unit_id"]:
                        edge(price_id, "REGISTER_UNIT:" + p["unit_id"], "PRICE_REPORTS_REGISTER_KEY", "PRICE",
                             observed_id, row_ref, price["date"], family=UNIT_FAMILY)
                edge(reb, price_id, "OFFICIAL_ROSTER_CANDIDATE", "V2", [oid, *observed_id],
                     {"reb_row": official[oid]["basic_row"], "price": price}, price["date"],
                     inferred=True, family=UNIT_FAMILY)
            for title in roster["matched_title_ids"]:
                edge(reb, "TITLE:" + title, "RESIDENTIAL_UNIT_OVERLAP", "V2", [oid, code, title],
                     {"count": sum(row["units"][pk]["verified_title"] == title for pk in roster["matched_ids"]), "price": price,
                      "registers": row["register_references"]}, price["date"], inferred=True, family=UNIT_FAMILY)
        edge(kcr, reb, "KCR_OFFICIAL_" + (decision["relationship"] or "UNVERIFIED")
             if oid in decision["observed_official_ids"] else "OFFICIAL_CANDIDATE", "V2", [idx, oid],
             {"state": decision["state"], "reasons": c["reasons"]}, inferred=True, family="IDENTITY_EVALUATION")
    for mapping in row["active_reb_mappings"]:
        oid = mapping["identifier_value"]
        edge(kcr, "REB:" + oid, "EXISTING_CONFIRMED_MAPPING", "V2_OPERATIONAL_BASELINE",
             [idx, mapping["id"], oid], mapping, mapping["valid_from"], provenance["baseline_observed_at"])
    for oid in decision["competing_kcr_ids"]:
        edge(kcr, "KCR:" + oid, "COMPETING_KCR_ID", "V2", [idx, oid],
             {"state": decision["state"]}, inferred=True, family="IDENTITY_EVALUATION")
    for group in result["molit"]:
        edge("MOLIT:" + group["id"], "PARCEL:" + group["parcel"], "TRANSACTION_PARCEL", "MOLIT",
             [group["id"], group["parcel"]], group["examples"],
             f"{group['first_contract_date']}/{group['last_contract_date']}",
             family="MOLIT_TRANSACTION_REPORTING")
    nodes = {kcr}
    nodes.update("TITLE:" + pk for pk in row["titles"])
    nodes.update("REGISTER_UNIT:" + pk for pk in row["units"])
    nodes.update("REB:" + c["id"] for c in result["candidates"])
    nodes.update(key for e in edges for key in (e["from"], e["to"]))
    return {"case_id": idx, "nodes": sorted(nodes), "edges": edges}


def run(root, out):
    from scripts.identity.complex_identity_v2_holdout import independent_review
    from scripts.identity.complex_identity_v2_report import render

    capture = root / f"complex-boundary-{DATE}"
    raw = capture / "raw"
    expanded = root / f"complex-identity-expanded-{DATE}"
    original = root / f"complex-identity-v1-{DATE}"
    r5 = root / f"complex-r5-{DATE}"
    frozen_path = expanded / "decisions.json"
    first_path = original / "decisions.json"
    baseline_path = original / "baseline.json"
    sample_path = root / f"complex-relations-stage2-{DATE}" / "decisions.json"
    price_path = r5 / "price-holdout-source.json"
    molit_path = r5 / "molit-holdout-source.json"
    for source_dir in (capture, expanded, original, r5, sample_path.parent):
        if out.resolve() == source_dir.resolve() or source_dir.resolve() in out.resolve().parents:
            raise ValueError("Output must be outside the frozen input directories")

    out.mkdir(parents=True, exist_ok=True)
    files = [frozen_path, first_path, baseline_path, sample_path, price_path, molit_path,
             r5 / "audit.sqlite3", raw / "public-15106861.download", raw / "public-15106866.download",
             raw / "public-15063424.download", raw / "public-15127459.download",
             expanded / "register-sources.json", expanded / "juso/building.source.json"]
    inputs = {str(p.relative_to(root)): digest_file(p) for p in files}
    implementation = [Path(__file__),
                      *(Path(__file__).with_name(n) for n in (
                          "complex_identity_v2_rules.py", "complex_identity_v2_report.py",
                          "complex_identity_v2_report.html", "complex_identity_v2_holdout.py",
                          "complex_r5_experiment.py", "complex_r5_holdout.py",
                          "complex_identity_inputs.py", "complex_identity_addresses.py",
                          "complex_register_capture.py", "molit_mapping_candidates.py"))]
    policy_files = {p.name: digest_file(p) for p in implementation}
    inputs["MOIS_archive"] = digest_file(expanded / "juso/building.zip")
    input_sha256 = sha256(encode(inputs).encode()).hexdigest()
    run_id = sha256(encode([VERSION, input_sha256]).encode()).hexdigest()
    frozen = read_json(frozen_path)
    price = read_json(price_path)
    stage2 = read_json(sample_path)
    first = read_json(first_path)["run"]
    cases = load_cases(r5, frozen)
    catalog, official_lots, groups, roster_owners = catalogs(raw, price)
    transactions = molit_by_parcel(molit_path)
    baseline = read_json(baseline_path)
    profiles, decisions = evaluate(cases, catalog, official_lots, groups, roster_owners, baseline["mappings"])
    results = []
    for idx, row in cases.items():
        candidates = profiles[idx]
        v2 = decisions[idx]
        results.append({
            "id": idx, "name": row["name"], "address": row["address"], "parcel": row["parcel"],
            "complex_id": row["complex_id"], "parcels": row["parcels"], "v2": v2, "candidates": candidates,
            "source_households": row["source_households"], "source_buildings": row["source_buildings"],
            "source_status": row["source_status"], "register_references": row["register_references"],
            "v1": row["v1_levels"], "r5": row["trial_levels"], "v1_official_id": row["v1_official_id"],
            "r5_official_id": row["trial_official_id"],
            "titles": row["titles"], "unit_count": len(row["units"]), "unit_use_counts": row["unit_use_counts"],
            "recaps": {str(recap["mgmBldrgstPk"]): recap for fact in row["facts"]
                       if fact["kind"] == "REGISTER_HIERARCHY" for recap in fact["observed"]["recaps"]},
            "coverage": {"register_missing": not row["titles"] or not row["units"],
                         "register_complete": row["register_complete"],
                         "price_missing": not any(c["rosters"] for c in candidates),
                         "price_at_parcels_missing": not any(price["parcels"].get(lot) for lot in row["parcels"])},
            "molit": molit_observations(transactions, row["parcels"]),
        })
    ranked = {r["id"]: r for r in results}
    regression = [
        {"id": idx, "name": ranked[idx]["name"], "experimental": stage2["cases"][idx]["review"],
         "v2": ranked[idx]["v2"]} for idx in stage2["sample_ids"]
    ]
    holdout = independent_review(results, set(first["sample_ids"]) | set(stage2["sample_ids"]),
                                 expanded, transactions)
    provenance = {
        "register": read_json(expanded / "register-sources.json"),
        "baseline_observed_at": baseline.get("observed_at"),
        "reb": {"basic": "public-15106861.download", "dongs": "public-15106866.download",
                "retrieved_at": next(f["retrieved_at"] for f in frozen["evidence"].values()
                                     if f["kind"] == "OFFICIAL_COMPLEX_AND_BUILDINGS")},
        "price": {k: v for k, v in price.items() if k != "parcels"},
    }
    summary = summarize(results, first["results"])
    graph_sha = sha256()
    with (out / "graph.jsonl.gz").open("wb") as file:
        with gzip.GzipFile(fileobj=file, mode="wb", filename="", mtime=0) as stream:
            for result in results:
                row = cases[result["id"]]
                graph = relationship_graph(result, row, catalog, groups, provenance)
                data = (encode(graph) + "\n").encode()
                stream.write(data)
                graph_sha.update(data)
    bundle = {"run_id": run_id, "rule_version": VERSION, "input_sha256": input_sha256, "inputs": inputs,
              "implementation": policy_files, "cohort_at": frozen["run"]["cohort_at"], "summary": summary,
              "regression": regression, "graph_uncompressed_sha256": graph_sha.hexdigest(), "cases": results}
    write_json(out / "decisions.json", bundle)
    write_json(out / "independent-review.json", holdout)
    render(out, bundle, holdout, cases)
    print(encode({"run_id": run_id, **summary}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    run(args.artifacts, args.out)


if __name__ == "__main__":
    main()
