"""Re-run V1 with isolated monthly BuildingHUB evidence and exact address checks."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from scripts.identity.complex_identity_addresses import juso_records, verify_addresses
from scripts.identity.complex_identity_audit import build_bundle
from scripts.identity.complex_identity_inputs import read_json, road_name
from scripts.identity.complex_identity_snapshot import digest
from scripts.identity.complex_register_capture import OPS, write_json
from scripts.identity.complex_register_relations import build_registers


def api_observations(out):
    attempts = defaultdict(list)
    for path in sorted((out / "raw").glob("*/*.meta.json")):
        attempts[path.parent.name].append(read_json(path))
    states = {}
    for lot, entries in attempts.items():
        audit_path = out / "raw" / lot / "audit.json"
        audit = read_json(audit_path)["operations"] if audit_path.is_file() else {}
        complete = set(audit) == set(OPS) and all(
            not op["problems"] and not op["wrong_parcel_rows"] and op["rnum_exact_sequence"]
            and not op["exact_repeated_rows"] and not op["missing_pk_rows"]
            and not (op["repeated_pk_rows"] and short not in {"area", "attached"})
            for short, op in audit.items()
        )
        if complete:
            states[lot] = "COMPLETE" if any(op["total"] for op in audit.values()) else "COMPLETE_ZERO"
        else:
            states[lot] = "PARTIAL" if any(entry["validated"] for entry in entries) else "FAILED"
    events = [attempt for entries in attempts.values() for attempt in entries]
    failures = Counter()
    for attempt in events:
        if attempt["validated"]:
            continue
        code = attempt.get("result_code")
        if attempt.get("http") == 200 and attempt.get("file") and (out / attempt["file"]).stat().st_size == 0:
            code = "HTTP_200_EMPTY_BODY"
        failures[str(code or attempt.get("error") or "UNKNOWN")] += 1
    return states, {"attempts": len(events), "validated_pages": sum(a["validated"] for a in events),
                    "failures": sum(failures.values()), "failure_reasons": dict(failures),
                    "attempted_parcels": len(attempts), "parcel_states": dict(Counter(states.values()))}


def collect_summary(previous, run, registers, addresses, out):
    old = {r["source_id"]: r for r in previous["results"]}
    sample = set(run["sample_ids"])
    api_states, api_calls = api_observations(out)
    statuses = Counter()
    live = Counter()
    cases = {}
    new_confirmed = []
    one_official_unconfirmed = []
    existing_differences = []
    for row in run["results"]:
        idx = row["source_id"]
        before = old[idx]
        key = row["normalized_input"]["parcel"]
        detail = registers.get(key)
        complete = row["normalized_input"]["register_complete"]
        address = addresses.get(idx)
        if idx in sample:
            state = "PRESERVED_REGISTER_COMPLETE" if complete else "RELATION_INCOMPLETE"
            direct = {}
        elif not key:
            state, direct = "NO_VERIFIED_PARCEL", {}
        elif not detail:
            state, direct = "REGISTER_NOT_ATTEMPTED", {}
        else:
            direct = detail["direct_counts"]
            if not any(direct.values()) and not detail["buildings"]:
                state = "ZERO_REGISTER_ROWS"
            elif not complete:
                state = "RELATION_INCOMPLETE"
            else:
                state = "RELATION_COMPLETE"
        api = "PRESERVED" if idx in sample else api_states.get(key, "NOT_ATTEMPTED")
        official = {candidate["official_id"] for candidate in row["candidates"]}
        status = row["levels"]["L1"]["status"]
        if len(official) == 1 and status != "CONFIRMED":
            one_official_unconfirmed.append(idx)
        if status == "CONFIRMED" and before["levels"]["L1"]["status"] != "CONFIRMED":
            new_confirmed.append(idx)
        active_reb = sorted({m["identifier_value"] for m in row["existing_mappings"]
                             if m["provider"] == "REB" and m["match_status"] == "CONFIRMED"
                             and m["valid_to"] is None})
        if active_reb and not (status == "CONFIRMED" and row["proposed_official_id"] in active_reb):
            existing_differences.append(dict(source_id=idx, name=row["name"], active_reb=active_reb,
                                             proposed_official_id=row["proposed_official_id"], l1=row["levels"]["L1"],
                                             previous_l1=before["levels"]["L1"], conflicts=row["conflicts"]))
        statuses[state] += 1
        live[api] += 1
        cases[idx] = {"register_state": state, "api_state": api, "counts": direct,
                      "address_state": address["status"] if address else "PRESERVED_PARCEL",
                      "target_absence_verified": False,
                      "new_register_relationship": state == "RELATION_COMPLETE",
                      "previous_l1": before["levels"]["L1"], "previous_l2": before["levels"]["L2"]}
    return dict(total=len(cases), targeted=len(cases) - len(sample),
                candidate_parcels=len(registers), register_states=dict(statuses), api_case_states=dict(live),
                api_calls=api_calls, address_states=dict(Counter(v["status"] for v in addresses.values())),
                kcr_address_fetches=dict(Counter(str(v["live"].get("http", v["live"]["status"]))
                                                 for v in addresses.values())),
                rejudged=len(cases), newly_confirmed=new_confirmed, one_official_unconfirmed=one_official_unconfirmed,
                existing_differences=existing_differences, existing_mapping_conflicts=run["summary"]["mapping_conflicts"],
                target_absence_verified=0, cases=cases)


def holdout_sample(previous_by_id, run, overview, out):
    """Check exact road/parcel agreement against MOIS building data on held-out IDs."""
    sample_ids = set(run["sample_ids"])
    groups = {"NEW_L1": [], "UNRESOLVED": []}
    for row in run["results"]:
        idx = row["source_id"]
        if idx in sample_ids or previous_by_id[idx]["normalized_input"]["parcel"] is None:
            continue
        if idx in overview["newly_confirmed"]:
            groups["NEW_L1"].append(row)
        elif row["levels"]["L1"]["status"] != "CONFIRMED":
            groups["UNRESOLVED"].append(row)
    checks = []
    for group, rows in groups.items():
        rows = sorted(rows, key=lambda r: (r["baseline"] != "NEW",
                                          digest(f"MOIS-holdout:{r['source_id']}".encode())))
        if group == "UNRESOLVED":
            by_reason = {}
            for row in rows:
                by_reason.setdefault(row["levels"]["L1"]["reason"], row)
            preferred = list(by_reason.values())
            used = {r["source_id"] for r in preferred}
            rows = preferred + [r for r in rows if r["source_id"] not in used]
        checks.extend((group, row) for row in rows[:6])
    parcels = {row["normalized_input"]["parcel"] for _, row in checks}
    address_rows = defaultdict(list)
    for fact in juso_records(out / "juso"):
        if fact["parcel"] in parcels:
            address_rows[fact["parcel"]].append(fact)
    result = []
    for group, row in checks:
        lot = row["normalized_input"]["parcel"]
        register = read_json(out / "registers" / f"{lot}.json")
        official_roads = {road_name(fact["road"]) for fact in address_rows[lot] if fact["road"]}
        observed_roads = {road_name(title["road"]) for title in register["buildings"]
                          if title["parcel"] == lot and title["road"]}
        result.append(dict(group=group, source_id=row["source_id"], name=row["name"], parcel=lot,
                           register_roads=sorted(observed_roads), matched_roads=sorted(official_roads & observed_roads),
                           result="MATCH" if official_roads & observed_roads else
                           "DIFFERENT_ROADS" if official_roads and observed_roads else "INSUFFICIENT",
                           l1=row["levels"]["L1"], mois_source_rows=address_rows[lot]))
    return result


def verify_regression(previous, run):
    current = {r["source_id"]: r for r in run["results"]}
    prior = {r["source_id"]: r for r in previous["results"]}
    if len(current) != len(prior) or current.keys() != prior.keys():
        raise ValueError("Cohort does not match the frozen V1 baseline")
    for idx, old in prior.items():
        row = current[idx]
        if row["complex_id"] != old["complex_id"]:
            raise ValueError(f"Internal complex ID drift: {idx}")
        if old["levels"]["L1"]["status"] == "CONFIRMED":
            if (row["levels"] != old["levels"] or row["proposed_official_id"] != old["proposed_official_id"]
                    or row["buildings"] != old["buildings"]):
                raise ValueError(f"Previously confirmed V1 result changed: {idx}")
        if old["name"] in {"초석프라임빌", "초석주상복합"} and (
                row["levels"]["L1"]["status"] != "CONFLICT" or row["levels"]["L2"]["status"] != "CONFLICT"
                or row["proposed_official_id"] is not None):
            raise ValueError(f"Choseok conflict guard failed: {idx}")
        if any(row["levels"][level]["status"] == "CONFIRMED" for level in ("L3", "L4")):
            raise ValueError(f"Unexpected L3 or L4 confirmation: {idx}")


def main():
    from scripts.identity.complex_identity_expanded_report import render_expanded

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True, help="Directory containing baseline.json and decisions.json")
    parser.add_argument("--out", type=Path, required=True, help="Separate directory with the six files in bulk/")
    args = parser.parse_args()
    if args.out.resolve() in {args.capture.resolve(), args.previous.resolve()}:
        parser.error("Use a separate output directory")
    previous = read_json(args.previous / "decisions.json")["run"]
    baseline = args.previous / "baseline.json"
    address = verify_addresses({"run": previous}, read_json(baseline), args.capture, args.out)
    write_json(args.out / "addresses.json", address)
    seeds = {r["normalized_input"]["parcel"] for r in previous["results"] if r["normalized_input"]["parcel"]}
    seeds.update(r["parcel"] for r in address.values() if r["parcel"])
    registers, sources = build_registers(args.out / "bulk", seeds)
    write_json(args.out / "register-sources.json", sources)
    (args.out / "registers").mkdir(exist_ok=True)
    for key, record in registers.items():
        write_json(args.out / "registers" / f"{key}.json", record)
    bundle = build_bundle(args.capture, baseline, (registers, address, args.out))
    run = bundle["run"]
    verify_regression(previous, run)
    overview = collect_summary(previous, run, registers, address, args.out)
    previous_by_id = {row["source_id"]: row for row in previous["results"]}
    holdout = holdout_sample(previous_by_id, run, overview, args.out)
    write_json(args.out / "decisions.json", bundle)
    write_json(args.out / "collection-summary.json", overview)
    write_json(args.out / "mapping-conflicts.json", {
        "proposed_mapping_conflicts": [row for row in run["results"] if row["baseline"] == "CONFLICT"],
        "active_mapping_decision_differences": overview["existing_differences"],
    })
    write_json(args.out / "holdout.json", holdout)
    (args.out / "index.html").write_text(render_expanded(previous, bundle, overview, registers, address, holdout,
                                                         args.capture, args.previous, args.out), encoding="utf-8")
    print(run["summary"])
    print(overview["register_states"], overview["api_case_states"], overview["address_states"])


if __name__ == "__main__":
    main()
