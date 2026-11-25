"""Normalize local capture files into V1 candidates, register chains and evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from dataclasses import asdict
import json
import re

from backend.app.domain.complex_identity import Building, Candidate, Case, Mapping, SourceState
from scripts.identity.complex_identity_snapshot import digest
from scripts.identity.molit_mapping_candidates import ADDRESS_WITH_SUFFIX_PATTERN, kcr_location, normalize_name


def read_json(path):
    return json.loads(path.read_bytes())


def csv_rows(path, encoding="cp949"):
    with path.open(encoding=encoding, newline="") as source:
        for line, row in enumerate(csv.DictReader(source), 2):
            yield line, {k: (v or "").strip() for k, v in row.items() if k}


def complex_name(value):
    return normalize_name(value).removesuffix("아파트").replace("이편한세상", "e편한세상")


def road_name(value):
    value = value.split(" (", 1)[0].split("제주시 ")[-1]
    return re.sub(r"\s+", "", value)


def positive_int(value):
    return int(value) if str(value).isdigit() and int(value) > 0 else None


def observed_source(profiles, parcel):
    states = {SourceState(p["claim"]["state"]) for p in profiles}
    if SourceState.ID_CONFLICT in states:
        return SourceState.ID_CONFLICT, {}
    fields = [p["claim"]["fields"] for p in profiles if p["claim"]["state"] == SourceState.VERIFIED]
    if fields:
        normalized = {(parcel(f["representative_address"], f["complex_name"]), complex_name(f["complex_name"]),
                       f["category"], f["household_count"], f["building_count"]) for f in fields}
        if len(normalized) > 1:
            return SourceState.PROFILE_CONFLICT, {}
        if fields[0]["category"] != "아파트":
            return SourceState.UNSUPPORTED_CATEGORY, fields[0]
        return SourceState.VERIFIED, fields[0]
    priority = (SourceState.ID_ABSENT, SourceState.FETCH_FAILED, SourceState.PAGE_MISSING)
    return next((state for state in priority if state in states), SourceState.NOT_ATTEMPTED), {}


def register_buildings(observed, parcel_key):
    buildings = []
    for title in observed["buildings"]:
        uses = Counter()
        for types, count in title["unit_area_uses"].items():
            categories = {"RES" if name in {"아파트", "공동주택", "주택", "연립주택", "다세대주택"}
                          else "NONRES" if name in {
                              "소매점", "기타제2종근린생활시설", "생활편익시설", "학원", "제조업소",
                              "일반음식점", "사무소", "이(미)용원", "미용원", "기타사무소", "의원"
                          } else "UNKNOWN" for name in types.split(", ")}
            uses[next(iter(categories)) if len(categories) == 1 else "UNKNOWN"] += count
        buildings.append(Building(
            title["title_pk"], title.get("parcel", parcel_key), title["recap_pk"], title["recap_link_ok"],
            normalize_name(title["dong"] or title["name"]), uses["RES"], uses["NONRES"], uses["UNKNOWN"],
            title["kind"] == "부속건축물",
            title["purpose"] in {"공동주택", "아파트", "주택", "연립주택", "다세대주택"},
            tuple(sorted(item["key"] for item in title["related_parcels"])),
        ))
    return tuple(buildings)


def normalize(capture, baseline_path, expansion=None):
    analysis_path = capture / "analysis.json"
    baseline = read_json(baseline_path)
    analysis = read_json(analysis_path)
    raw = capture / "raw"
    expanded, address_checks, expanded_root = expansion or ({}, {}, None)
    evidence = {}
    file_hashes = {}
    archived_pages = {p["payload_id"]: capture / p["file"] for case in analysis["cases"] for p in case["urls"]}

    def file_ref(path):
        if path not in file_hashes:
            file_hashes[path] = digest(path.read_bytes())
        dataset = "baseline" if path == baseline_path else "boundary"
        name = path.name if dataset == "baseline" else path.relative_to(capture).as_posix()
        return {"dataset": dataset, "file": name, "sha256": file_hashes[path]}

    def record(provider, key, kind, original, normalized, reference, observed_at=None, retrieved_at=None,
               depends_on=()):
        fact = {"provider": provider, "source_key": key, "kind": kind, "observed": original,
                "normalized": normalized, "reference": reference, "observed_at": observed_at,
                "retrieved_at": retrieved_at, "potential_dependency": list(depends_on)}
        evidence_id = digest(json.dumps(fact, ensure_ascii=False, sort_keys=True).encode())
        evidence[evidence_id] = fact
        return evidence_id

    legal_file = raw / "public-15063424.download"
    legal_codes = {(r["시군구명"], normalize_name(" ".join(filter(None, (r["읍면동명"], r["리명"]))))): (r["법정동코드"], line)
                   for line, r in csv_rows(legal_file, "utf-8-sig")
                   if r["시도명"] == "제주특별자치도" and r["시군구명"] == "제주시"
                   and r["읍면동명"] and not r.get("삭제일자")}

    def parcel(address, name=None):
        location = kcr_location(address)
        if not location and name:
            match = ADDRESS_WITH_SUFFIX_PATTERN.search(address or "")
            if match and complex_name(address[match.end(3):]) == complex_name(name):
                location = kcr_location(address[:match.end(3)])
        if not location:
            return None
        region, dong, lot = location
        if region != "50110" or ("제주시", dong) not in legal_codes:
            return None
        code, _ = legal_codes["제주시", dong]
        main, _, sub = lot.partition("-")
        return f"{code[:5]}-{code[5:]}-0-{int(main):04}-{int(sub or 0):04}"

    registers = {}
    for label, observed in sorted(analysis["parcels"].items()):
        parcel_key = parcel(f"제주시 {label}")
        params = observed["parameters"]
        if parcel_key != "-".join(params[k] for k in ("sigunguCd", "bjdongCd", "platGbCd", "bun", "ji")):
            raise ValueError(f"Legal parcel code differs for {label}")
        _, dong, _ = kcr_location(f"제주시 {label}")
        _, legal_line = legal_codes["제주시", dong]
        legal_id = record("MOLIT_LEGAL_DONG", parcel_key[:11], "LEGAL_DONG_CODE",
                          {"dong": dong}, {"code": parcel_key[:11]},
                          {**file_ref(legal_file), "row": legal_line},
                          retrieved_at="2026-11-22T16:24:54+09:00")
        audit_path = capture / observed["audit_file"]
        operations = read_json(audit_path)["operations"] if audit_path.is_file() else {}
        complete = (set(operations) == {"recap", "basis", "title", "unit", "area", "attached"}
                    and not observed["audit_issues"])
        fetch_times = []
        for summary in operations.values():
            complete &= (summary["total"] is not None and summary["total"] == summary["rows"]
                         and not summary["problems"] and not summary.get("wrong_parcel_rows")
                         and len(summary["pages"]) == summary.get("expected_pages")
                         and summary["rnum_exact_sequence"] and not summary["exact_repeated_rows"])
            for page in summary["pages"]:
                complete &= (page.get("result_code") == "00" and "fetched_at" in page
                             and page.get("echo_page") == page["page"])
                if "fetched_at" in page:
                    fetch_times.append(page["fetched_at"])
                attempts = page.get("attempts", [])
                successful = attempts[-1] if attempts else {}
                page_path = capture / successful["file"] if successful.get("file") else None
                if page_path is None or not page_path.is_file():
                    complete = False
                elif file_ref(page_path)["sha256"] != successful["sha256"]:
                    raise ValueError(f"Register response digest mismatch: {successful['file']}")
        checks = observed["unit_checks"]
        conflict = any(checks[key] for key in (
            "orphan", "area_label_conflict", "title_dong_difference", "basis_only_pks", "unit_only_pks",
            "area_only_pks", "duplicate_dong_ho"
        ))
        complete &= not (checks["without_area"] or checks["non_positive_area"])
        buildings = register_buildings(observed, parcel_key)
        register_reference = file_ref(audit_path) if audit_path.is_file() else {"missing_audit": observed["audit_file"]}
        register_id = record(
            "BUILDING_HUB", parcel_key, "REGISTER_HIERARCHY",
            {"label": label, "checks": checks, "recaps": observed["recaps"], "titles": observed["buildings"]},
            {"complete": bool(complete), "conflict": conflict, "buildings": [asdict(b) for b in buildings]},
            {**register_reference, "analysis": file_ref(analysis_path)},
            retrieved_at=max(fetch_times, default=None),
        )
        registers[parcel_key] = (observed, tuple(buildings), bool(complete), conflict, register_id, legal_id)

    def expanded_ref(path):
        if path not in file_hashes:
            file_hashes[path] = digest(path.read_bytes())
        return {"dataset": "expansion", "file": path.relative_to(expanded_root).as_posix(),
                "sha256": file_hashes[path]}

    original_registers = set(registers)
    for key, observed in sorted(expanded.items()):
        if key in original_registers:
            continue
        buildings = register_buildings(observed, key)
        ref = record("BUILDING_HUB_MONTHLY", key, "REGISTER_HIERARCHY",
                     {"label": key, "checks": observed["unit_checks"], "recaps": observed["recaps"],
                      "titles": observed["buildings"], "audit_issues": observed["audit_issues"],
                      "register_counts": observed["direct_counts"], "related_lots": observed["related_lots"]},
                     {"complete": observed["register_complete"], "conflict": observed["register_conflict"],
                      "buildings": [asdict(b) for b in buildings]},
                     {**expanded_ref(expanded_root / "registers" / f"{key}.json"),
                      "publication": expanded_ref(expanded_root / "register-sources.json")})
        registers[key] = (observed, buildings, observed["register_complete"], observed["register_conflict"], ref, None)

    city_file = raw / "public-15127459.download"
    cities = defaultdict(list)
    for key in sorted(original_registers):
        observed = registers[key][0]
        for row in observed["independent_city"]:
            cities[key].append((row, record(
                "JEJU_CITY", str(row["line"]), "BUILDING_INVENTORY", row,
                {"parcel": key, "road": road_name(row["도로명주소"]), "dong": normalize_name(row["동명"])},
                {**file_ref(city_file), "row": row["line"]},
                observed_at=row["데이터기준일자"], retrieved_at="2026-11-22T16:24:53+09:00",
                depends_on=("BUILDING_HUB_POSSIBLE",),
            )))

    if expanded:
        from scripts.identity.complex_identity_addresses import legal_codes as address_codes, lot_key
        public_codes = address_codes(raw)
        related_lots = {lot for key, observed in expanded.items() if key not in original_registers
                        for lot in observed["related_lots"]}
        for line, row in csv_rows(city_file):
            key = lot_key(row["지번주소"], public_codes)
            if key in related_lots and key not in original_registers:
                row["line"] = line
                cities[key].append((row, record(
                    "JEJU_CITY", str(line), "BUILDING_INVENTORY", row,
                    {"parcel": key, "road": road_name(row["도로명주소"]), "dong": normalize_name(row["동명"])},
                    {**file_ref(city_file), "row": line}, observed_at=row["데이터기준일자"],
                    retrieved_at="2026-11-22T16:24:53+09:00", depends_on=("BUILDING_HUB_POSSIBLE",),
                )))

    profiles = defaultdict(list)
    for profile in baseline["profiles"]:
        profiles[profile["source_complex_id"]].append(profile)
    area_counts = {row["source_complex_id"]: row["verified"] for row in baseline["area_types"]}
    source_fields = {}
    needed_parcels = set(registers) | {lot for row in expanded.values() for lot in row["related_lots"]}
    for row in baseline["complexes"]:
        idx = row["primary_kcr_apt_idx"]
        state, fields = observed_source(profiles[idx], parcel)
        registry_parcel = parcel(row["address"], row["name"])
        source_parcel = parcel(fields.get("representative_address"), fields.get("complex_name"))
        if source_parcel and registry_parcel and source_parcel != registry_parcel:
            state = SourceState.PROFILE_CONFLICT
        key = source_parcel if fields else registry_parcel
        address = address_checks.get(idx)
        if address:
            if address["status"] in {"SOURCE_PROFILE_CONFLICT", "PARCEL_CONFLICT"}:
                state = SourceState.PROFILE_CONFLICT
            if not key and address["parcel"] and state is SourceState.VERIFIED:
                key = address["parcel"]
        source_fields[idx] = state, fields, key
        if key:
            needed_parcels.add(key)

    reb_file = raw / "public-15106861.download"
    dongs_file = raw / "public-15106866.download"
    reb_by_parcel = defaultdict(list)
    reb_variants = defaultdict(set)
    for line, row in csv_rows(reb_file):
        if not row["단지고유번호"].startswith("50110") and "제주시 " not in row["주소"]:
            continue
        key = parcel(row["주소"])
        if not key and expanded:
            key = lot_key(row["주소"], public_codes)
        reb_variants[row["단지고유번호"]].add(tuple(sorted(row.items())))
        if key in needed_parcels and row["단지종류"] == "1":
            if not any(prior == row for _, prior in reb_by_parcel[key]):
                reb_by_parcel[key].append((line, row))
    official_ids = {row["단지고유번호"] for rows in reb_by_parcel.values() for _, row in rows}
    official_dongs = defaultdict(list)
    for line, row in csv_rows(dongs_file):
        if row["단지고유번호"] in official_ids:
            official_dongs[row["단지고유번호"]].append((line, row))

    cases = []
    references = {}
    cohort_rows = {c["primary_kcr_apt_idx"]: c for c in read_json(raw / "db-complexes.json")}
    if set(cohort_rows) != set(source_fields):
        raise ValueError("Baseline IDs differ from captured cohort")
    for row in baseline["complexes"]:
        idx = row["primary_kcr_apt_idx"]
        if row["id"] != cohort_rows[idx]["id"]:
            raise ValueError(f"Internal complex ID changed since cohort capture: {idx}")
        state, fields, key = source_fields[idx]
        related = {key}
        primary = registers.get(key)
        bulk_primary = key in expanded and key not in original_registers
        if bulk_primary:
            related.update(expanded[key]["related_lots"])
        elif primary:
            related.update(lot for b in primary[1] for lot in b.attached_parcels)
        by_title = {}
        register_conflict = False
        register_complete = bool(primary and primary[1])
        register_refs = set()
        title_details = {}
        structural_warnings = set()
        register_lots = {key} if bulk_primary else related
        for lot in sorted(register_lots - {None}):
            if lot not in registers:
                register_complete = False
                continue
            observed, buildings, complete, conflict, register_id, legal_id = registers[lot]
            register_complete &= complete
            register_conflict |= conflict
            register_refs.add(register_id)
            if legal_id:
                register_refs.add(legal_id)
            if any((r.get("atchBldCnt") or 0) > sum(b.accessory for b in buildings) for r in observed["recaps"]):
                structural_warnings.add("ACCESSORY_TITLES_UNOBSERVED")
            for building, title in zip(buildings, observed["buildings"]):
                if building.title_id in by_title and by_title[building.title_id] != building:
                    register_conflict = True
                by_title[building.title_id] = building
                title_details[building.title_id] = title
                if building.use == "RESIDENTIAL" and title["households"] != building.residential_units:
                    structural_warnings.add("REGISTER_HOUSEHOLD_FIELD_DIFFERS")

        city_rows = [(r, ref, lot) for lot in sorted(related - {None}) for r, ref in cities[lot]]
        city_matches = {}
        for title_id, title in title_details.items():
            dong = normalize_name(title["dong"] or title["name"])
            road = road_name(title["road"])
            city_matches[title_id] = [
                (r, ref) for r, ref, lot in city_rows
                if road and road == road_name(r["도로명주소"]) and dong
                and (normalize_name(r["동명"]) == dong or (
                    title["name"] and normalize_name(r["동명"]) == normalize_name(title["name"]) + dong
                )) and lot in {by_title[title_id].parcel, *by_title[title_id].attached_parcels}
            ]
        candidates = []
        official_refs = []
        for official_parcel in sorted(related - {None}):
            for line, official in reb_by_parcel[official_parcel]:
                official_id = official["단지고유번호"]
                dong_rows = official_dongs[official_id]
                names = tuple(sorted({complex_name(official[k]) for k in
                                      ("단지명_공시가격", "단지명_건축물대장", "단지명_도로명주소") if official[k]}))
                parsed_dongs = tuple(sorted(normalize_name(r["동명_건축물대장"] or r["동명_공시가격"]
                                                           or r["동명_도로명주소"]) for _, r in dong_rows))
                registered = [b for b in by_title.values() if b.use == "RESIDENTIAL"]
                reb_road = road_name(official["도로명주소"])
                location_ok = None
                if register_complete and registered and reb_road:
                    location_ok = (reb_road in {road_name(title_details[b.title_id]["road"]) for b in registered}
                                   and all(len(city_matches[b.title_id]) == 1 for b in registered))
                normalized = {"names": names, "parcel": official_parcel, "dongs": parsed_dongs,
                              "households": positive_int(official["세대수"]), "buildings": positive_int(official["동수"]),
                              "location_consistent": location_ok}
                ref = record(
                    "REB", official_id, "OFFICIAL_COMPLEX_AND_BUILDINGS",
                    {"basic": official, "dongs": [r for _, r in dong_rows]}, normalized,
                    {**file_ref(reb_file), "row": line, "dong_file": file_ref(dongs_file),
                     "dong_rows": [n for n, _ in dong_rows]},
                    retrieved_at="2026-11-22T16:28:28+09:00",
                    depends_on=("BUILDING_HUB_DERIVED_FIELDS_POSSIBLE", "ROAD_ADDRESS_DERIVED_FIELDS_POSSIBLE"),
                )
                official_refs.append(ref)
                candidates.append(Candidate(official_id, official_parcel, names, normalized["households"],
                                            normalized["buildings"], parsed_dongs, ref, location_ok,
                                            len(reb_variants[official_id]) > 1))

        source_refs = []
        for p in profiles[idx]:
            reference = {"profile_id": p["profile_id"], "payload_id": p["payload_id"], "uri": p["source_uri"],
                         "sha256": p["sha256"], "baseline": file_ref(baseline_path)}
            if p["payload_id"] in archived_pages:
                captured = file_ref(archived_pages[p["payload_id"]])
                if captured["sha256"] == p["sha256"]:
                    reference.update(captured)
            observed_profile = p["claim"].get("fields", {})
            source_refs.append(record(
                "KCR", idx, "COMPLEX_PAGE", p["claim"],
                {"name": complex_name(observed_profile["complex_name"]),
                 "parcel": parcel(observed_profile["representative_address"], observed_profile["complex_name"]),
                 "households": observed_profile["household_count"],
                 "buildings": observed_profile["building_count"]} if observed_profile else {},
                reference, observed_at=p["original_legacy_fetched_at"] or p["fetched_at"] or p["payload_fetched_at"],
                retrieved_at=baseline["observed_at"],
            ))
        crosswalk_ref = record(
            "V2", idx, "BASELINE", row,
            {"source_state": state, "parcel": key, "verified_kcr_areas": area_counts.get(idx, 0)},
            file_ref(baseline_path), observed_at=baseline["observed_at"], retrieved_at=baseline["observed_at"],
        )
        address_refs = []
        if idx in address_checks:
            address = address_checks[idx]
            address_refs.append(record("KCR_PUBLIC_ADDRESS", idx, "EXACT_PARCEL_VERIFICATION", address,
                                       {"parcel": key, "status": address["status"]},
                                       expanded_ref(expanded_root / "addresses.json")))
        references[idx] = {"R1": [crosswalk_ref, *source_refs], "R2": address_refs + sorted(register_refs) + official_refs,
                           "R3": official_refs, "R4": sorted(register_refs) + official_refs,
                           "R5": [*source_refs, *sorted(register_refs), *official_refs,
                                  *sorted({ref for _, ref, _ in city_rows})],
                           "R6": [crosswalk_ref, *sorted(register_refs), *official_refs],
                           "L3": [crosswalk_ref], "L4": [crosswalk_ref]}
        cases.append(Case(idx, row["id"], state, key, complex_name(fields.get("complex_name")),
                          fields.get("household_count"), fields.get("building_count"),
                          tuple(by_title.values()), register_complete, register_conflict,
                          tuple(candidates), area_counts.get(idx, 0),
                          catalog_complete=bool(reb_by_parcel),
                          structural_warnings=tuple(sorted(structural_warnings))))
    providers = {
        ("KCR", "APT_IDX", "JEJU_KCR"),
        ("REB", "REB_COMPLEX_ID", "NATIONAL_REB"),
    }
    mappings = tuple(Mapping(m["provider"], m["identifier_value"], m["complex_id"])
                     for m in baseline["mappings"] if m["valid_to"] is None and m["match_status"] == "CONFIRMED"
                     and (m["provider"], m["identifier_type"], m["scope_key"]) in providers)
    return tuple(cases), mappings, evidence, references, analysis, baseline
