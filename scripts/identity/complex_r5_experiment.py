"""Compare frozen V1 with a local, residential-unit-based R5 trial."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile

from backend.app.domain.complex_identity import adjudicate
from scripts.identity.complex_identity_addresses import legal_codes, lot_key
from scripts.identity.complex_identity_inputs import complex_name, csv_rows, normalize, read_json, road_name
from scripts.identity.complex_identity_store import serialized
from scripts.identity.complex_register_bulk import digest_file
from scripts.identity.molit_mapping_candidates import normalize_name

VERSION = "complex-identity-r5-residential-trial-v1"
CONFIRMED = "CONFIRMED"
LOCATION_FAILURES = {"OFFICIAL_REGISTER_LOCATION_CONFLICT", "STRUCTURE_OR_LOCATION_MISSING"}
DEVELOPMENT_IDS = {"1037907", "1037922", "1037957", "1037966"}
DWELLINGS = {"아파트", "연립주택", "다세대주택", "단독주택", "다가구주택", "다중주택", "공관", "기숙사"}
GENERIC = {"공동주택", "주택", ""}
# Office-tels are an independently recorded use. They never count as apartment units.
NONRESIDENTIAL = re.compile(
    r"오피스텔|근린생활|생활편익|사무소|업무시설|부대시설|복리시설|소매점|시장|쇼핑|"
    r"음식점|학원|교습소|의원|의료|약품|제조|미용|세탁|운동|체육|헬스|"
    r"게임|노래연습|독서실|교육|금융|당구|골프|탁구|볼링|수리점|제과점|창고|목욕|"
    r"교회|종교|사회복지|아동|도서관|어린이집|안마|저장소|에어로빅|총포|사진관|서점|기원"
)
FINDINGS = {
    "CITY_DONG_MISSING": "제주시 동명 미기재",
    "ROAD_MISSING": "도로명주소 미기재",
    "DONG_NOTATION_ONLY": "동명 표기 차이",
    "MIXED_USE": "별도 비주거동 또는 동일 동 안의 비주거 전유부",
    "VERIFIED_ADDRESS_CONFLICT": "검증된 실제 주소 충돌",
    "OFFICIAL_DONG_SET_MISMATCH": "공식 주거동 집합 불일치",
    "HOUSEHOLD_UNEXPLAINED": "원천 간 세대수 차이 미해결",
    "CITY_ROWS_MISSING": "연결 지번에 제주시 현황 행 없음",
    "CITY_LINK_UNRESOLVED": "제주시 현황과 동별 대응 미검증",
    "ROAD_DISAGREEMENT_UNVERIFIED": "도로명 차이의 물리적 대상 미검증",
    "OFFICIAL_DONG_SET_UNRESOLVED": "공식 주거동 집합의 대응 근거 부족",
    "HOUSEHOLD_MISSING": "세대수 비교값 미기재",
    "CITY_HOUSEHOLD_SCOPE_UNVERIFIED": "제주시 집계와 차이, 집계 범위 미검증",
    "UNIT_USE_OR_RELATION_UNVERIFIED": "전유부 용도 또는 관리번호 관계 미검증",
    "TARGET_HOUSING_TYPE_MISMATCH": "아파트 외 주거 전유부 포함",
    "COMPETING_RELATION": "공식 후보 또는 제주교차로 원천 ID 경쟁",
    "APPROVAL_UNVERIFIED": "공식 사용승인일과 주거동 범위 미검증",
    "POSITIVE_ROAD_EVIDENCE_MISSING": "일치하는 도로명 근거 미확보",
}
PRESENTATION = {"CITY_DONG_MISSING", "ROAD_MISSING", "DONG_NOTATION_ONLY"}
BLOCKERS = {
    "VERIFIED_ADDRESS_CONFLICT", "ROAD_DISAGREEMENT_UNVERIFIED", "OFFICIAL_DONG_SET_MISMATCH",
    "HOUSEHOLD_UNEXPLAINED", "HOUSEHOLD_MISSING", "CITY_HOUSEHOLD_SCOPE_UNVERIFIED",
    "CITY_LINK_UNRESOLVED", "UNIT_USE_OR_RELATION_UNVERIFIED", "TARGET_HOUSING_TYPE_MISMATCH",
    "COMPETING_RELATION", "APPROVAL_UNVERIFIED", "POSITIVE_ROAD_EVIDENCE_MISSING",
}


def normalized_road(value):
    local = (value or "").split("제주시 ")[-1]
    return road_name(re.sub(r"^\s*[가-힣]+[읍면]\s+(?=[가-힣])", "", local))


def mois_buildings(directory):
    archive = directory / "building.zip"
    metadata = read_json(directory / "building.source.json")
    if digest_file(archive) != metadata["sha256"]:
        raise ValueError("MOIS address archive SHA-256 mismatch")
    levels = {"0": "", "1": "지하", "2": "공중", "3": "수상"}
    with ZipFile(archive) as zipped, zipped.open("build_jeju.txt") as stream:
        for line, raw in enumerate(stream, 1):
            row = raw.decode("cp949").rstrip("\r\n").split("|")
            if row[2] != "제주시":
                continue
            if len(row) != 31 or not row[0].startswith("50110") or row[5] not in {"0", "1"}:
                raise ValueError(f"Unexpected MOIS building row {line}")
            code, _, _, dong, ri, mountain, main, sub, _, street, level, number, secondary = row[:13]
            if int(main) == 0:
                continue
            parcel = f"{code[:5]}-{code[5:]}-{mountain}-{int(main):04}-{int(sub):04}"
            road = " ".join(filter(None, (dong if dong.endswith(("읍", "면")) else "", street,
                                          levels[level], number + (f"-{secondary}" if int(secondary) else ""))))
            yield {
                "parcel": parcel, "road": road, "lot": " ".join(filter(None, (dong, ri, main, sub))),
                "level": level, "building_id": row[15], "names": [name for name in (row[13], row[14], row[25]) if name],
                "file": "juso/building.zip", "member": "build_jeju.txt", "row": line, "sha256": metadata["sha256"],
            }


def date_value(value):
    value = re.sub(r"[^0-9]", "", value or "")
    return value if len(value) == 8 else ""


def dong_key(value, aliases=()):
    value = normalize_name(value)
    for alias in sorted(aliases, key=lambda name: (-len(name), name)):
        if len(value) > len(alias) and value.startswith(alias):
            value = value[len(alias):]
            break
    match = re.fullmatch(r"0*(\d+|[a-z가-힣])동?", value)
    return match[1] if match else value


def private_use(primary, detail):
    if primary in DWELLINGS:
        return primary
    if primary in GENERIC:
        return next((label for label in sorted(DWELLINGS)
                     if normalize_name(detail) in {label, "공동주택" + label, "주택" + label}), "미상")
    return "비주거" if NONRESIDENTIAL.search(primary) else "미상"


def unit_composition(unit, parts):
    purposes = Counter(private_use(p["mainPurpsCdNm"], p["etcPurps"]) for _, p in parts)
    use = next(iter(purposes)) if len(purposes) == 1 else "미상"
    return {
        "unit_id": unit["unit_pk"], "title_id": unit["title_pk"], "use": use,
        "private_area_m2": unit["area_m2"], "private_parts": len(parts),
        "uses": sorted({(p["mainPurpsCdNm"], p["etcPurps"]) for _, p in parts}),
        "private_rows": [ref for ref, _ in parts],
    }


def read_private_parts(capture, expanded, live_lots, ids):
    bulk = expanded / "bulk"
    manifest = read_json(bulk / "area.jeju.json")
    checksum = sha256()
    monthly = defaultdict(list)
    with (bulk / manifest["extract"]).open("rb") as stream:
        for line in stream:
            checksum.update(line)
            number, part = json.loads(line)
            pk = part["mgmBldrgstPk"]
            if pk in ids and part["exposPubuseGbCd"] == "1":
                monthly[pk].append((number, part))
    if checksum.hexdigest() != manifest["extract_sha256"]:
        raise ValueError("Frozen BuildingHUB area extract SHA-256 mismatch")

    live = {}
    for lot in sorted(live_lots):
        observed = live_lots[lot]
        path = capture / observed["audit_file"]
        live[lot] = defaultdict(list)
        for page in read_json(path)["operations"]["area"]["pages"]:
            if not page["attempts"]:
                continue
            ref = page["attempts"][-1]
            if not ref.get("file") or page.get("result_code") != "00":
                continue
            body = read_json(capture / ref["file"])["response"]["body"]
            items = (body.get("items") or {})
            items = items.get("item", []) if isinstance(items, dict) else []
            for part in items if isinstance(items, list) else [items]:
                if str(part["exposPubuseGbCd"]) == "1":
                    live[lot][str(part["mgmBldrgstPk"])].append((
                        [ref["file"], part["rnum"]], {key: (part.get(key) or "").strip()
                                                     for key in ("mainPurpsCdNm", "etcPurps")}
                    ))
    return monthly, live, manifest


def register_for_case(case, frozen, evidence, expansion, monthly_parts, live_parts):
    titles = {}
    units = {}
    duplicates = set()
    refs = []
    for ref in frozen["evidence"]["R4"]:
        fact = evidence[ref]
        if fact["kind"] != "REGISTER_HIERARCHY":
            continue
        observed = fact["observed"]
        if fact["provider"] == "BUILDING_HUB_MONTHLY":
            source = expansion[observed["label"]]
            parts = monthly_parts
        else:
            source = expansion[observed["label"]]
            parts = live_parts[source["parcel_key"]]
        refs.append(fact["reference"])
        for title in source["buildings"]:
            titles[title["title_pk"]] = title
        for unit in source["units"]:
            pk = unit["unit_pk"]
            item = unit_composition(unit, parts[pk] if pk in parts else [])
            if pk in units and units[pk] != item:
                duplicates.add(pk)
            units[pk] = item
            if len(item["private_rows"]) != unit["area_parts"]:
                duplicates.add(pk)
    by_title = defaultdict(list)
    for unit in units.values():
        by_title[unit["title_id"]].append(unit)
    observed_titles = []
    for building in sorted(case.buildings, key=lambda row: row.title_id):
        title = titles[building.title_id]
        members = by_title[building.title_id]
        counts = Counter(u["use"] for u in members)
        distribution = Counter(Decimal(u["private_area_m2"]) for u in members
                               if u["use"] in DWELLINGS and u["private_area_m2"])
        observed_titles.append({
            "title_id": building.title_id, "parcel": building.parcel, "parent": building.parent_id,
            "parent_verified": building.parent_verified, "attached": building.attached_parcels,
            "name": title["name"], "dong": title["dong"], "purpose": title["purpose"],
            "purpose_detail": title["etc_purpose"], "road": title["road"], "approval": title["approval"],
            "register_households": title["households"], "v1_residential_units": building.residential_units,
            "accessory": building.accessory, "counts": dict(counts),
            "private_area_distribution": [[format(a.normalize(), "f"), n] for a, n in sorted(distribution.items())],
        })
    return observed_titles, units, sorted(duplicates), refs


def city_relationship(title, city_rows, aliases):
    lots = {title["parcel"], *title["attached"]}
    scoped = [city for city in city_rows if city["parcel"] in lots]
    road = normalized_road(title["road"])
    dong = dong_key(title["dong"] or title["name"], aliases)
    matched = []
    for city in scoped:
        city_road = normalized_road(city["road"])
        city_dong = dong_key(city["dong"], aliases)
        same_road = bool(road and road == city_road)
        same_dong = bool(dong and city_dong == dong)
        same_approval = bool(date_value(title["approval"]) and date_value(title["approval"]) == date_value(city["approval"]))
        if ((same_road and (same_dong or same_approval or len(scoped) == 1))
                or (same_approval and (same_dong or len(scoped) == 1))):
            matched.append(city)
    return scoped, matched


def diagnose(case, candidate, v1, official, titles, units, issues, city_rows, juso, competitive):
    marks = set()
    apartments = [t for t in titles if t["counts"].get("아파트")]
    dwelling_titles = [t for t in titles if DWELLINGS & t["counts"].keys()]
    # Fall back to V1 residential titles for address diagnostics when explicit type remains unresolved.
    location_titles = dwelling_titles or [t for t in titles if t["v1_residential_units"]]
    aliases = set(candidate.names) | {n + "아파트" for n in candidate.names}
    basic, official_rows = official["basic"], official["dongs"]
    official_road = normalized_road(basic["도로명주소"])
    register_roads = {normalized_road(t["road"]) for t in location_titles} - {""}
    legal_scope = {candidate.parcel, case.parcel}
    for title in location_titles:
        legal_scope.update((title["parcel"], *title["attached"]))
    legal_scope.discard(None)
    matches = {}
    road_checks = []

    def disagree(left, right, allowed_lots, reference):
        if left and right and not left & right:
            left_lots = set().union(*(juso[r] for r in left))
            right_lots = set().union(*(juso[r] for r in right))
            verified = bool(left_lots and right_lots and not left_lots & right_lots
                            and (not left_lots & allowed_lots or not right_lots & allowed_lots))
            marks.add("VERIFIED_ADDRESS_CONFLICT" if verified else "ROAD_DISAGREEMENT_UNVERIFIED")
            road_checks.append({"source": reference, "roads_a": sorted(left), "roads_b": sorted(right),
                                "mois_parcels_a": sorted(left_lots), "mois_parcels_b": sorted(right_lots),
                                "verified_conflict": verified})

    if not official_road or any(not normalized_road(t["road"]) for t in location_titles):
        marks.add("ROAD_MISSING")
    disagree({official_road} - {""}, register_roads, legal_scope, "REB/BUILDING_HUB")
    city_supported, city_lines = set(), []
    if not city_rows:
        marks.add("CITY_ROWS_MISSING")
    for title in location_titles:
        pk = title["title_id"]
        scoped, linked = city_relationship(title, city_rows, aliases)
        city_lines.extend(scoped)
        matches[pk] = [r["line"] for r in linked]
        if len(linked) != 1:
            if scoped:
                marks.add("CITY_LINK_UNRESOLVED")
            continue
        city = linked[0]
        if not city["dong"]:
            marks.add("CITY_DONG_MISSING")
        title_dong = title["dong"] or title["name"]
        exact_v1 = {normalize_name(title_dong), normalize_name(title["name"]) + normalize_name(title_dong)}
        if city["dong"] and title_dong and normalize_name(city["dong"]) not in exact_v1 and (
                dong_key(city["dong"], aliases) == dong_key(title_dong, aliases)):
            marks.add("DONG_NOTATION_ONLY")
        elif city["dong"] and title_dong and dong_key(city["dong"], aliases) != dong_key(title_dong, aliases):
            marks.add("CITY_LINK_UNRESOLVED")
        if not normalized_road(city["road"]):
            marks.add("ROAD_MISSING")
        title_road, city_road = normalized_road(title["road"]), normalized_road(city["road"])
        disagree({city_road} - {""}, {title_road} - {""}, {title["parcel"], *title["attached"]},
                 f"JEJU_CITY:{city['line']}/BUILDING_HUB:{pk}")
        if title_road and city_road == title_road:
            city_supported.add(pk)
        if city["households"].isdigit() and int(city["households"]) != sum(
                title["counts"].get(label, 0) for label in DWELLINGS):
            marks.add("CITY_HOUSEHOLD_SCOPE_UNVERIFIED")
    # Count visible blanks even when the city row cannot be uniquely linked.
    if city_lines and any(not c["dong"] for c in city_lines):
        marks.add("CITY_DONG_MISSING")
    if any(not c["road"] for c in city_lines):
        marks.add("ROAD_MISSING")
    linked_counts = Counter(line for lines in matches.values() for line in lines)
    if any(count > 1 for count in linked_counts.values()):
        marks.add("CITY_LINK_UNRESOLVED")

    expected_names = [set(dong_key(d[key], aliases) for key in
                          ("동명_건축물대장", "동명_공시가격", "동명_도로명주소") if d[key]) - {""}
                      for d in official_rows]
    actual_names = [dong_key(t["dong"] or t["name"], aliases) for t in apartments]
    actual_nonempty = set(actual_names) - {""}
    edges = [[i for i, name in enumerate(actual_names) if name and name in options] for options in expected_names]
    named_unique = (bool(edges) and len(edges) == len(apartments) == candidate.building_count
                    and all(len(edge) == 1 for edge in edges) and len({e[0] for e in edges}) == len(edges))
    approvals_match = bool(apartments and date_value(basic["사용승인일"]) and all(
        date_value(t["approval"]) == date_value(basic["사용승인일"]) for t in apartments))
    unnamed_single = (len(apartments) == len(expected_names) == candidate.building_count == 1
                      and not expected_names[0] and official_road in register_roads and approvals_match)
    unique_official = named_unique or unnamed_single
    if case.register_complete and location_titles and (
            (candidate.building_count and len(location_titles) != candidate.building_count)
            or (expected_names and all(expected_names) and actual_nonempty
                and len(actual_nonempty) == len(apartments) and any(not edge for edge in edges))):
        marks.add("OFFICIAL_DONG_SET_MISMATCH")
    elif not unique_official:
        marks.add("OFFICIAL_DONG_SET_UNRESOLVED")

    aggregate = Counter(u["use"] for u in units.values())
    if dwelling_titles and any(t["accessory"] or t["counts"].get("비주거") for t in titles):
        marks.add("MIXED_USE")
    counts = [case.households, candidate.households, aggregate["아파트"] if apartments else None]
    if not all(counts):
        marks.add("HOUSEHOLD_MISSING")
    if ((case.households and candidate.households and case.households != candidate.households)
            or (case.register_complete and not issues and not aggregate["미상"] and aggregate["아파트"]
                and candidate.households and aggregate["아파트"] != candidate.households)):
        marks.add("HOUSEHOLD_UNEXPLAINED")
    if any(aggregate[typ] for typ in DWELLINGS - {"아파트"}):
        marks.add("TARGET_HOUSING_TYPE_MISMATCH")
    title_ids = {t["title_id"] for t in titles}
    if (not case.register_complete or issues or aggregate["미상"] or not apartments
            or any(u["title_id"] not in title_ids or not u["private_area_m2"]
                   for u in units.values())
            or not all(t["counts"]["아파트"] == t["v1_residential_units"] for t in apartments)):
        marks.add("UNIT_USE_OR_RELATION_UNVERIFIED")
    if competitive:
        marks.add("COMPETING_RELATION")
    if not approvals_match:
        marks.add("APPROVAL_UNVERIFIED")
    if not (official_road and official_road in register_roads
            or not official_road and apartments and all(t["title_id"] in city_supported for t in apartments)):
        marks.add("POSITIVE_ROAD_EVIDENCE_MISSING")
    # Require each apartment title's road to be supported by the official record or linked city evidence.
    for title in apartments:
        if (title["title_id"] not in city_supported
                and not (official_road and official_road == normalized_road(title["road"]))):
            marks.add("POSITIVE_ROAD_EVIDENCE_MISSING")

    eligible = (v1["rules"]["R5"]["reason"] in LOCATION_FAILURES
                and all(v1["rules"][r]["status"] == CONFIRMED for r in ("R2", "R3", "R4"))
                and unique_official and not marks & BLOCKERS and len(set(counts)) == 1)
    return {
        "official_id": candidate.official_id, "reference": candidate.reference, "findings": sorted(marks),
        "official_parcel": candidate.parcel,
        "credible": all(v1["rules"][r]["status"] == CONFIRMED for r in ("R2", "R3")),
        "official": basic, "official_dongs": official_rows, "official_name_keys": sorted(aliases),
        "apartment_title_ids": [t["title_id"] for t in apartments], "official_set_unique": unique_official,
        "official_dong_edges": edges, "unit_households": aggregate["아파트"], "city_matches": matches,
        "road_checks": road_checks, "city_link_count": len(city_supported), "eligible": eligible,
    }


def run_experiment(capture, baseline, expanded):
    frozen_bundle = read_json(expanded / "decisions.json")
    run, evidence = frozen_bundle["run"], frozen_bundle["evidence"]
    frozen = {r["source_id"]: r for r in run["results"]}
    monthly = {p.stem: read_json(p) for p in sorted((expanded / "registers").glob("*.json"))}
    addresses = read_json(expanded / "addresses.json")
    cases, mappings, current_evidence, _, study, _ = normalize(capture, baseline, (monthly, addresses, expanded))
    v1 = adjudicate(cases, mappings)
    fields = ("levels", "source_rule", "uniqueness_rule", "candidates", "conflicts", "warnings",
              "proposed_official_id", "baseline", "buildings")
    if (len(cases) != 745 or len(frozen) != 745 or set(frozen) != {c.source_id for c in cases}
            or sum(c.register_complete for c in cases) != 676):
        raise ValueError("Unexpected frozen cohort or register coverage")
    for result in v1:
        idx = result.source_id
        actual = asdict(result)
        if (result.complex_id != frozen[idx]["complex_id"]
                or serialized({k: actual[k] for k in fields}) != serialized({k: frozen[idx][k] for k in fields})):
            raise ValueError(f"V1 replay diverged at {idx}")
    if any(serialized(current_evidence[k]) != serialized(fact) for k, fact in evidence.items()):
        raise ValueError("Frozen evidence replay diverged")

    live_lots = {"-".join(record["parameters"][key] for key in ("sigunguCd", "bjdongCd", "platGbCd", "bun", "ji")):
                 record for record in study["parcels"].values()}
    live_labels = {record["label"]: {**record, "parcel_key": lot} for lot, record in live_lots.items()}
    pk_universe = {u["unit_pk"] for doc in monthly.values() for u in doc["units"]}
    monthly_parts, live_parts, area_manifest = read_private_parts(capture, expanded, live_lots, pk_universe)
    registers = {**monthly, **live_labels}

    codes = legal_codes(capture / "raw")
    city_by_lot = defaultdict(list)
    for line, row in csv_rows(capture / "raw/public-15127459.download"):
        parcel = lot_key(row["지번주소"], codes)
        if parcel:
            city_by_lot[parcel].append({"line": line, "parcel": parcel, "road": row["도로명주소"],
                                        "dong": row["동명"], "households": row["세대수"],
                                        "approval": row["사용승인일자"], "lot_text": row["지번주소"]})
    related_roads = {normalized_road(t["road"]) for item in registers.values() for t in item["buildings"]}
    related_roads.update(normalized_road(f["observed"]["basic"]["도로명주소"])
                         for f in evidence.values() if f["provider"] == "REB")
    related_roads.update(normalized_road(row["road"]) for rows in city_by_lot.values() for row in rows)
    candidate_lots = {c.parcel for c in cases} | {
        lot for c in cases for t in c.buildings for lot in (t.parcel, *t.attached_parcels)}
    juso_by_lot, juso_by_road = defaultdict(list), defaultdict(set)
    for fact in mois_buildings(expanded / "juso"):
        road = normalized_road(fact["road"])
        if fact["parcel"] in candidate_lots:
            juso_by_lot[fact["parcel"]].append(fact)
        if road and road in related_roads:
            juso_by_road[road].add(fact["parcel"])

    trial_cases = []
    details = {}
    compositions = {}
    for case in cases:
        idx = case.source_id
        old = frozen[idx]
        titles, units, issues, refs = register_for_case(case, old, evidence, registers, monthly_parts, live_parts)
        compositions[idx] = units
        lots = {case.parcel} | {lot for t in titles for lot in (t["parcel"], *t["attached"])}
        city = [row for lot in sorted(lots - {None}) for row in city_by_lot[lot]]
        checks = []
        trial_candidates = []
        v1_checks = {c["reference"]: c for c in old["candidates"]}
        location = False
        for candidate in case.candidates:
            check = v1_checks[candidate.reference]
            peer_official = {c["official_id"] for c in old["candidates"]
                             if c["official_id"] != candidate.official_id and c["rules"]["R2"]["status"] == CONFIRMED}
            competition = bool(old["conflicts"] or peer_official or candidate.identity_conflict)
            facts = diagnose(case, candidate, check, evidence[candidate.reference]["observed"],
                             titles, units, issues, city, juso_by_road, competition)
            facts["competing_official_ids"] = sorted(peer_official)
            facts["v1_rules"] = check["rules"]
            location |= facts["credible"] and check["rules"]["R5"]["reason"] == "OFFICIAL_REGISTER_LOCATION_CONFLICT"
            if check["rules"]["R5"]["reason"] in LOCATION_FAILURES:
                measured = set(facts["findings"])
                if facts["eligible"]:
                    candidate = replace(candidate, location_consistent=True)
                elif measured & {"VERIFIED_ADDRESS_CONFLICT", "OFFICIAL_DONG_SET_MISMATCH", "HOUSEHOLD_UNEXPLAINED"}:
                    candidate = replace(candidate, location_consistent=False)
                else:
                    candidate = replace(candidate, location_consistent=None)
            trial_candidates.append(candidate)
            checks.append(facts)
        trial_cases.append(replace(case, candidates=tuple(trial_candidates)))
        details[idx] = {
            "source_id": idx, "complex_id": case.complex_id, "name": old["name"], "address": old["address"],
            "parcel": case.parcel, "source_households": case.households, "source_buildings": case.building_count,
            "register_complete": case.register_complete, "register_conflict": case.register_conflict,
            "register_references": refs, "unit_issues": issues, "titles": titles,
            "unit_use_counts": dict(Counter(u["use"] for u in units.values())), "city_rows": city,
            "candidates": sorted(checks, key=lambda c: (c["official_id"], c["reference"])),
            "v1_levels": old["levels"], "v1_baseline": old["baseline"], "v1_location_failure": location,
            "v1_official_id": old["proposed_official_id"],
        }

    trial = adjudicate(tuple(trial_cases), mappings)
    for old, new in zip(v1, trial):
        idx = old.source_id
        if (old.source_rule != new.source_rule
                or [(c.official_id, {k: c.rules[k] for k in ("R2", "R3", "R4")}) for c in old.candidates]
                != [(c.official_id, {k: c.rules[k] for k in ("R2", "R3", "R4")}) for c in new.candidates]):
            raise ValueError(f"V1 R1–R4 changed at {idx}")
        if old.levels["L1"].status == CONFIRMED and (
                old.levels != new.levels or old.proposed_official_id != new.proposed_official_id
                or old.buildings != new.buildings):
            raise ValueError(f"Confirmed V1 result changed at {idx}")
        new_checks = {c.reference: c.rules["R5"] for c in new.candidates}
        row = details[idx]
        row.update(trial_levels={key: asdict(value) for key, value in new.levels.items()},
                   trial_r6=asdict(new.uniqueness_rule), trial_official_id=new.proposed_official_id,
                   trial_conflicts=new.conflicts, trial_baseline=new.baseline)
        for fact in row["candidates"]:
            fact["trial_r5"] = trial_r5_fact(fact["v1_rules"]["R5"], asdict(new_checks[fact["reference"]]),
                                             fact["findings"])
        row["location_findings"] = sorted({f for c in row["candidates"] if c["credible"] and
                                           c["v1_rules"]["R5"]["reason"] == "OFFICIAL_REGISTER_LOCATION_CONFLICT"
                                           for f in c["findings"]})
        row["credible_findings"] = sorted({f for c in row["candidates"] if c["credible"] for f in c["findings"]})
        credible = [c for c in row["candidates"] if c["credible"]]
        row["official_set_unique"] = bool(case_unique_set(row, credible))
        housing = [t for t in row["titles"] if DWELLINGS & t["counts"].keys()]
        parents = {t["parent"] for t in housing if t["parent_verified"]}
        row["register_set_unique"] = bool(row["register_complete"] and not row["register_conflict"]
                                         and not row["unit_issues"] and housing
                                         and not row["unit_use_counts"].get("미상")
                                         and (len(housing) == 1 or (len(parents) == 1
                                              and all(t["parent_verified"] for t in housing))))
        row["changed"] = any(row["v1_levels"][k] != row["trial_levels"][k] for k in ("L1", "L2"))

    return details, compositions, juso_by_lot, run, area_manifest


def case_unique_set(row, credible):
    return (row["register_complete"] and not row["register_conflict"] and not row["unit_issues"]
            and not row["unit_use_counts"].get("미상") and len(credible) == 1
            and credible[0]["official_set_unique"]
            and not {"COMPETING_RELATION", "OFFICIAL_DONG_SET_MISMATCH", "TARGET_HOUSING_TYPE_MISMATCH"}
            & set(credible[0]["findings"]))


def trial_r5_fact(v1, trial, findings):
    if v1["reason"] not in LOCATION_FAILURES:
        return trial
    if trial["status"] == CONFIRMED:
        return {**trial, "reason": "R5_RESIDENTIAL_EVIDENCE_CONFIRMED"}
    if trial["status"] == "CONFLICT":
        for code in ("VERIFIED_ADDRESS_CONFLICT", "OFFICIAL_DONG_SET_MISMATCH", "HOUSEHOLD_UNEXPLAINED"):
            if code in findings:
                return {**trial, "reason": code}
    if trial["reason"] == "STRUCTURE_OR_LOCATION_MISSING":
        for code in ("ROAD_DISAGREEMENT_UNVERIFIED", "COMPETING_RELATION", "HOUSEHOLD_MISSING",
                     "OFFICIAL_DONG_SET_UNRESOLVED", "UNIT_USE_OR_RELATION_UNVERIFIED"):
            if code in findings:
                return {**trial, "reason": code}
    return trial


def promoted(row):
    return row["v1_levels"]["L1"]["status"] != CONFIRMED and row["trial_levels"]["L1"]["status"] == CONFIRMED


def summarize(details):
    rows = list(details.values())
    location = [r for r in rows if r["v1_location_failure"]]
    if len(location) != 228:
        raise ValueError(f"Unexpected V1 credible R5 location conflict count: {len(location)}")
    failed = [r for r in rows if any(c["credible"] and c["v1_rules"]["R5"]["status"] != CONFIRMED
                                    for c in r["candidates"])]
    findings = {}
    for code in FINDINGS:
        loc = [r["source_id"] for r in location if code in r["location_findings"]]
        failure = [r["source_id"] for r in failed if any(
            c["credible"] and c["v1_rules"]["R5"]["status"] != CONFIRMED and code in c["findings"]
            for c in r["candidates"])]
        findings[code] = {"location_count": len(loc), "failed_r5_count": len(failure),
                          "location_ids": loc, "failed_r5_ids": failure}
    clean = [r["source_id"] for r in location if set(r["location_findings"]) & (PRESENTATION | {"CITY_ROWS_MISSING"})
             and not set(r["location_findings"]) & (BLOCKERS | {"OFFICIAL_DONG_SET_UNRESOLVED"})]
    hhs = {"HOUSEHOLD_UNEXPLAINED", "CITY_HOUSEHOLD_SCOPE_UNVERIFIED"}
    held = [r for r in rows if r["trial_levels"]["L1"]["status"] != CONFIRMED]
    return {
        "total": len(rows), "register_complete": sum(r["register_complete"] for r in rows),
        "location_failure_total": len(location), "credible_r5_failure_total": len(failed), "findings": findings,
        "location_presentation_present": sum(bool(set(r["location_findings"]) & PRESENTATION) for r in location),
        "location_any_notation_or_missing": sum(
            bool(set(r["location_findings"]) & (PRESENTATION | {"CITY_ROWS_MISSING"})) for r in location),
        "location_presentation_only_ids": clean,
        "location_household_difference_count": sum(bool(set(r["location_findings"]) & hhs) for r in location),
        "credible_r5_household_difference_count": sum(any(
            c["credible"] and c["v1_rules"]["R5"]["status"] != CONFIRMED and bool(set(c["findings"]) & hhs)
            for c in r["candidates"]) for r in failed),
        "comparison": {name: {
            "levels": {level: dict(Counter(r[f"{name}_levels"][level]["status"] for r in rows))
                       for level in ("L1", "L2")},
            "new_mapping_candidate_ids": [r["source_id"] for r in rows if
                                          r[f"{name}_levels"]["L1"]["status"] == CONFIRMED
                                          and r[f"{name}_baseline"] == "NEW"],
            "mapping_conflict_ids": [r["source_id"] for r in rows if r[f"{name}_baseline"] == "CONFLICT"],
        } for name in ("v1", "trial")},
        "changed_ids": [r["source_id"] for r in rows if r["changed"]],
        "promoted_ids": [r["source_id"] for r in rows if promoted(r)],
        "location_promoted_ids": [r["source_id"] for r in location if promoted(r)],
        "held_total": len(held),
        "held_reasons": dict(Counter(r["trial_levels"]["L1"]["reason"] for r in held)),
        "held_findings": dict(Counter(f for r in held for f in r["credible_findings"])),
        "register_set_not_unique": sum(not r["register_set_unique"] for r in rows),
        "official_set_not_unique": sum(not r["official_set_unique"] for r in rows),
        "location_official_set_not_unique": sum(not r["official_set_unique"] for r in location),
    }


def main():
    from scripts.identity.complex_r5_report import write_report
    from scripts.identity.complex_r5_holdout import validate_holdout

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--expanded", type=Path, required=True)
    parser.add_argument("--molit", type=Path, required=True, help="Frozen MOLIT evidence for holdout, read after adjudication")
    parser.add_argument("--prices", type=Path, required=True, help="Frozen public price roster for holdout")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out = args.out.resolve()
    forbidden = [args.capture.resolve(), args.baseline.resolve().parent, args.expanded.resolve()]
    if any(root == args.out or root in args.out.parents for root in forbidden):
        parser.error("--out must be isolated from the frozen V1 directories")
    details, compositions, juso, v1, area_manifest = run_experiment(args.capture, args.baseline, args.expanded)
    summary = summarize(details)
    holdout = validate_holdout(details, compositions, juso, args.molit, args.prices, set(v1["sample_ids"]) | DEVELOPMENT_IDS)
    inputs = {
        "v1_run_id": v1["run_id"], "v1_input": v1["input_sha256"], "v1_decisions": digest_file(args.expanded / "decisions.json"),
        "building_hub_area_extract": area_manifest["extract_sha256"],
        "mois_archive": read_json(args.expanded / "juso/building.source.json")["sha256"],
        "molit_snapshot": digest_file(args.molit),
        "price_roster": digest_file(args.prices),
        "trial_policy": digest_file(Path(__file__)),
        "holdout_method": digest_file(Path(__file__).with_name("complex_r5_holdout.py")),
    }
    run_id = sha256(serialized([VERSION, inputs]).encode()).hexdigest()
    write_report(args, details, compositions, summary, holdout, inputs, run_id)
    print(serialized({k: v for k, v in summary.items() if k not in {"findings", "changed_ids"}}))


if __name__ == "__main__":
    main()
