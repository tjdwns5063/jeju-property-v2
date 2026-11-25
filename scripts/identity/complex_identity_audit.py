"""Run V1 against frozen local inputs and render an administrator report."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

from backend.app.domain.complex_identity import RULE_VERSION, Status, adjudicate
from scripts.identity.complex_identity_inputs import csv_rows, normalize, read_json
from scripts.identity.complex_identity_report import render
from scripts.identity.complex_identity_snapshot import digest
from scripts.identity.complex_identity_store import serialized


def build_bundle(capture, baseline_path, expansion=None):
    cases, mappings, evidence, refs, study, baseline = normalize(capture, baseline_path, expansion)
    results = adjudicate(cases, mappings)
    index = {case.source_id: case for case in cases}
    complexes = {c["primary_kcr_apt_idx"]: c for c in baseline["complexes"]}
    legacy = {m["id"]: m for m in (baseline["legacy"] or {}).get("rows", [])}
    existing = defaultdict(list)
    for mapping in baseline["mappings"]:
        existing[mapping["complex_id"]].append(mapping)
    strict_file = capture / "raw/existing-strict-candidates.csv"
    strict = {r["kcr_apt_idx"]: r for _, r in csv_rows(strict_file, "utf-8-sig")}
    sample_ids = [sample["apt_idx"] for sample in study["cases"]]
    sample_data = read_json(capture / "cases.json")
    rows = []
    for result in results:
        idx = result.source_id
        case = index[idx]
        row = asdict(result)
        row["evidence"] = refs[idx]
        for peer in (conflict.partition(":")[2] for conflict in result.conflicts
                     if conflict.startswith("COMPETING_KCR_ID:")):
            if peer in refs:
                row["evidence"]["R6"].extend(refs[peer]["R1"])
        row["evidence"]["R6"] = sorted(set(row["evidence"]["R6"]))
        row["name"] = complexes[idx]["name"]
        row["address"] = complexes[idx]["address"]
        row["normalized_input"] = {
            "source_state": case.source_state, "parcel": case.parcel, "name": case.name,
            "source_households": case.households, "source_buildings": case.building_count,
            "buildings": [asdict(b) for b in case.buildings], "register_complete": case.register_complete,
            "official_candidates": [asdict(c) for c in case.candidates],
        }
        row["verified_kcr_area_types"] = case.area_types_verified
        row["molit_review_candidate"] = strict.get(idx)
        row["existing_mappings"] = existing[case.complex_id]
        row["existing_mapping_conflicts"] = [
            m for m in baseline["mappings"] if result.baseline == "CONFLICT"
            and m["match_status"] == "CONFIRMED" and m["valid_to"] is None and (
                m["complex_id"] == case.complex_id or
                (m["provider"] == "REB" and m["identifier_value"] == result.proposed_official_id) or
                (m["provider"] == "KCR" and m["identifier_value"] == idx)
            )
        ]
        row["visibility"] = "ADMIN_REVIEW"
        if idx in sample_data:
            row["previous_study"] = sample_data[idx]
            row["legacy_audit"] = [legacy[m["legacy_match_id"]] for m in existing[case.complex_id]
                                   if m["legacy_match_id"] in legacy]
        rows.append(row)

    distribution = {level: dict(Counter(r.levels[level].status for r in results))
                    for level in ("L1", "L2", "L3", "L4")}
    confirmed = [r for r in results if r.levels["L1"].status is Status.CONFIRMED]
    contribution = Counter()
    for result in confirmed:
        contribution["R1"] += 1
        contribution["R6"] += 1
        chosen = next(c for c in result.candidates if c.official_id == result.proposed_official_id)
        contribution.update(chosen.rules.keys())
        contribution[f"R2_{chosen.rules['R2'].reason}"] += 1
        if result.levels["L2"].status is Status.CONFIRMED:
            contribution["L2_SCOPE_MATCH"] += 1
        else:
            contribution["L1_WHILE_L2_HELD"] += 1
    input_hash = digest(serialized({
        "cases": [asdict(c) for c in cases], "mappings": [asdict(m) for m in mappings],
        "baseline_sha256": digest(baseline_path.read_bytes()), "study_sha256": digest((capture / "analysis.json").read_bytes()),
        "previous_study": sample_data, "molit_review": strict, "evidence_ids": refs,
    }).encode())
    run_id = digest(serialized([RULE_VERSION, input_hash]).encode())
    present_refs = {ref for row in rows for ids in row["evidence"].values() for ref in ids}
    return {"run": {
        "rule_version": RULE_VERSION, "input_sha256": input_hash, "run_id": run_id,
        "observed_at": baseline["observed_at"], "cohort_at": study["db_snapshot"]["db_time"],
        "sample_ids": sample_ids, "results": rows,
        "summary": {"total": len(results), "distribution": distribution,
                    "existing_same": sum(r.baseline == "SAME" for r in confirmed),
                    "new_candidates": [r.source_id for r in confirmed if r.baseline == "NEW"],
                    "mapping_conflicts": [r.source_id for r in results if r.baseline == "CONFLICT"],
                    "reasons_l1": dict(Counter(r.levels["L1"].reason for r in results
                                              if r.levels["L1"].status is not Status.CONFIRMED)),
                    "reasons_l2": dict(Counter(r.levels["L2"].reason for r in results
                                              if r.levels["L2"].status is not Status.CONFIRMED)),
                    "rule_contribution": dict(contribution), "molit_review_candidates": len(strict)},
        "legacy_retrieved_at": (baseline["legacy"] or {}).get("retrieved_at"),
    }, "evidence": {key: evidence[key] for key in sorted(present_refs)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.capture.resolve() == args.out.resolve():
        parser.error("--out must be separate from the original boundary capture")
    bundle = build_bundle(args.capture, args.baseline)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "decisions.json").write_text(serialized(bundle) + "\n", encoding="utf-8")
    (args.out / "index.html").write_text(render(bundle, args.capture, args.baseline, args.out), encoding="utf-8")
    print(serialized(bundle["run"]["summary"]))


if __name__ == "__main__":
    main()
