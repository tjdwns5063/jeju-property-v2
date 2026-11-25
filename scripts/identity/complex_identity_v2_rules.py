"""Deterministic adjudication of the frozen Jeju identity evidence."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import re

from scripts.identity.complex_identity_inputs import complex_name
from scripts.identity.complex_r5_experiment import date_value, dong_key, normalized_road

VERSION = "complex-identity-relations-v2.0.0"
UNIT_FAMILY = "building-register-derived"
OPERATING_STATUS = {
    "FULL_SCOPE": "CONFIRMED",
    "PARTIAL": "CANDIDATE",
    "MULTIPLE_OFFICIAL": "CANDIDATE",
    "COMPETING": "CANDIDATE",
    "CONFLICT": "CANDIDATE",
    "INSUFFICIENT": "CANDIDATE",
}
PHASE = re.compile(r"([0-9]+)(?:차|단지|$)")


def number(value):
    value = str(value or "").strip()
    return int(value) if value.isascii() and value.isdigit() else 0


def area(value):
    try:
        parsed = Decimal(str(value))
        if parsed.is_finite() and parsed > 0:
            return parsed
    except InvalidOperation:
        pass
    return None


def name_matches(source, names):
    source = complex_name(source)
    for name in names:
        name = complex_name(re.sub(r"\([0-9]+동\)$", "", name))
        if source and source == name:
            return True
        a, b = PHASE.findall(source), PHASE.findall(name)
        if len(a) == 1 and a == b:
            left, right = PHASE.sub("", source), PHASE.sub("", name)
            if min(len(left), len(right)) >= 2 and (left.endswith(right) or right.endswith(left)):
                return True
    return False


def compare(left, right):
    common = left & right
    if not left or not right:
        relation = "DISJOINT" if left or right else "EMPTY"
    elif left == right:
        relation = "EXACT"
    elif not common:
        relation = "DISJOINT"
    elif left < right:
        relation = "ROSTER_SUBSET"
    elif right < left:
        relation = "REGISTER_SUBSET"
    else:
        relation = "OVERLAP"
    return {"relation": relation, "common": len(common), "roster_only": sorted(left - right),
            "register_only": sorted(right - left)}


def inspect_roster(rows, units, titles):
    ids = {p["unit_id"] for p in rows if p["unit_id"]}
    register_ids = {pk for pk, u in units.items() if u["bucket"] == "RESIDENTIAL" and u["verified_title"]}
    exact, area_errors, use_errors = set(), set(), set()
    matched_names = defaultdict(set)
    matched_roads = defaultdict(set)
    for p in rows:
        pk = p["unit_id"]
        if pk not in units:
            continue
        u = units[pk]
        if pk not in register_ids:
            use_errors.add(pk)
        elif not area(p["area"]) or area(p["area"]) != area(u["private_area_m2"]):
            area_errors.add(pk)
        else:
            exact.add(pk)
            matched_names[u["verified_title"]].add(p["dong"])
            matched_roads[u["verified_title"]].add(normalized_road(p["road"]))
    by_title = defaultdict(set)
    for pk in register_ids:
        by_title[units[pk]["verified_title"]].add(pk)
    matches = {units[pk]["verified_title"] for pk in exact}
    return {
        "rows": len(rows), "distinct_ids": len(ids), "source_rows": sorted(p["row"] for p in rows),
        "set": compare(ids, register_ids), "area_errors": sorted(area_errors), "use_errors": sorted(use_errors),
        "matched_ids": sorted(exact), "duplicate_or_blank": len(rows) != len(ids),
        "matched_title_ids": sorted(matches),
        "by_title": {pk: compare(ids, by_title[pk]) for pk in sorted(titles)},
        "matched_names": {pk: sorted(names) for pk, names in sorted(matched_names.items())},
        "matched_roads": {pk: sorted(roads - {""}) for pk, roads in sorted(matched_roads.items())},
    }


def uniquely_named_dongs(dongs, matched, titles, roster, aliases):
    if len(dongs) != len(matched):
        return False
    if len(matched) == 1:
        return True
    fields = ("동명_건축물대장", "동명_공시가격")
    choices = []
    for dong in dongs:
        names = {dong_key(dong[f], aliases) for f in fields} - {""}
        choices.append({
            pk for pk in matched if names & (
                {dong_key(titles[pk]["dong"], aliases)}
                | {dong_key(value, aliases) for value in roster["matched_names"][pk]})
        })
    # A unique perfect matching can be resolved by repeatedly fixing forced rows.
    while choices:
        forced = next((edge for edge in choices if len(edge) == 1), None)
        if not forced:
            return False
        choices.remove(forced)
        choices = [edge - forced for edge in choices]
    return True


def assess_candidate(row, official, groups, roster_owners):
    basic = official["basic"]
    oid = official["id"]
    titles = row["titles"]
    names = [basic[k] for k in ("단지명_건축물대장", "단지명_공시가격", "단지명_도로명주소")]
    named = name_matches(row["name"], names)
    evidence = {code: inspect_roster(groups[code], row["units"], titles) for code in official["roster_codes"]}
    result = {"id": oid, "parcel": official["parcel"], "basic": basic, "dongs": official["dongs"],
              "rosters": evidence, "plausible": named or official["parcel"] == row["parcel"],
              "part": False, "official_scope": False, "reasons": []}
    flags = result["reasons"]
    if official.get("variants"):
        result["variants"] = official["variants"]
        flags.append("OFFICIAL_CATALOG_ID_CONFLICT")
        return result
    if not evidence:
        flags.append("PRICE_ROSTER_MISSING")
        return result
    if len(evidence) != 1 or any(roster_owners[code] != {oid} for code in evidence):
        flags.append("PRICE_ROSTER_ASSIGNMENT_AMBIGUOUS")
        return result
    code, roster = next(iter(evidence.items()))
    matched = roster["matched_title_ids"]
    matched_lots = {lot for pk in matched for lot in [titles[pk]["parcel"], *titles[pk]["attached"]]}
    result["plausible"] |= bool(matched)
    title_named = name_matches(row["name"], [titles[pk][key] for pk in matched for key in ("name", "dong")])
    named |= title_named
    parcel_ok = bool(row["parcel"] and row["parcel"] in matched_lots and official["parcel"] in matched_lots)
    if any(p["parcel"] not in matched_lots for p in groups[code] if p["unit_id"] in row["units"]):
        flags.append("ROSTER_UNIT_PARCEL_OUTSIDE_FOOTPRINT")
    if not parcel_ok:
        flags.append("SOURCE_OR_OFFICIAL_PARCEL_UNVERIFIED")
    if not named:
        flags.append("SOURCE_NAME_UNVERIFIED")
    expected = number(basic["세대수"])
    expected_dongs = number(basic["동수"])
    approval = date_value(basic["사용승인일"])
    if not approval or any(date_value(titles[pk]["approval"]) != approval for pk in matched):
        flags.append("OFFICIAL_APPROVAL_UNVERIFIED")
    road_by_title = {pk: normalized_road(titles[pk]["road"]) for pk in matched}
    register_roads = set(road_by_title.values()) - {""}
    official_road = normalized_road(basic["도로명주소"])
    if not matched or any(not road or road not in {*roster["matched_roads"][pk], official_road}
                          for pk, road in road_by_title.items()):
        flags.append("ROAD_SUPPORT_MISSING")
    residential_titles = {u["verified_title"] for u in row["units"].values() if u["bucket"] == "RESIDENTIAL"}
    outside_roads = {normalized_road(titles[pk]["road"]) for pk in residential_titles - set(matched) if pk}
    if official_road and official_road in outside_roads - register_roads:
        flags.append("OFFICIAL_ROAD_POINTS_TO_OTHER_RESIDENTIAL_TITLE")
    if roster["area_errors"]:
        flags.append("UNIT_AREA_CONFLICT")
    if roster["use_errors"]:
        flags.append("UNIT_USE_CONFLICT")
    if roster["duplicate_or_blank"]:
        flags.append("PRICE_UNIT_ID_DUPLICATE_OR_MISSING")
    if not row["register_complete"]:
        flags.append("REGISTER_SCOPE_INCOMPLETE")
    if len(matched) > 1:
        parents = {titles[pk]["parent"] for pk in matched}
        if len(parents) != 1 or None in parents or any(not titles[pk]["parent_verified"] for pk in matched):
            flags.append("MULTI_TITLE_REGISTER_CHAIN_UNVERIFIED")

    aliases = {complex_name(n) for n in names if n}
    if not expected_dongs or len(matched) != expected_dongs or not uniquely_named_dongs(
            official["dongs"], matched, titles, roster, aliases):
        flags.append("OFFICIAL_DONG_SCOPE_UNVERIFIED")
    overlapping_titles = [roster["by_title"][pk] for pk in matched]
    if (roster["set"]["roster_only"] or any(d["register_only"] for d in overlapping_titles)
            or not expected or len(roster["matched_ids"]) != expected):
        flags.append("OFFICIAL_RESIDENTIAL_SET_INCOMPLETE")

    # Related official buildings may sit on different parcels under a verified register.
    official_lot_ok = official["parcel"] in matched_lots
    hard = {"UNIT_AREA_CONFLICT", "UNIT_USE_CONFLICT", "PRICE_UNIT_ID_DUPLICATE_OR_MISSING",
            "OFFICIAL_ROAD_POINTS_TO_OTHER_RESIDENTIAL_TITLE"}
    result["official_scope"] = bool(matched and official_lot_ok and not (set(flags) - {
        "SOURCE_OR_OFFICIAL_PARCEL_UNVERIFIED", "SOURCE_NAME_UNVERIFIED"}))
    scoped_lots = {lot for t in titles.values() for lot in [t["parcel"], *t["attached"]]}
    result["part"] = bool(matched and official_lot_ok and named and row["parcel"] in scoped_lots
                          and not hard & set(flags) and row["source_status"] == "CONFIRMED")
    return result


def decide(row, candidates, peers, current, owners):
    parts = [c for c in candidates if c["part"]]
    plausible = [c["id"] for c in candidates if c["plausible"]]
    supported = [c["id"] for c in parts]
    members = set()
    matched_titles = set()
    overlap = False
    for candidate in parts:
        roster = next(iter(candidate["rosters"].values()))
        ids = set(roster["matched_ids"])
        titles = set(roster["matched_title_ids"])
        overlap |= bool(ids & members or titles & matched_titles)
        members.update(ids)
        matched_titles.update(titles)
    housing = {pk for pk, u in row["units"].items() if u["bucket"] == "RESIDENTIAL"}
    unknown = any(u["bucket"] == "UNKNOWN" for u in row["units"].values())
    source_count = row["source_buildings"]
    # Exact residential coverage and recorded KCR totals are required for an automatic 1:1.
    count_agrees = bool(source_count and source_count == len(matched_titles))
    totals_agree = bool(members and row["source_households"] == len(members))
    source_anchor = bool(row["parcel"] and any(
        row["parcel"] in {row["titles"][pk]["parcel"], *row["titles"][pk]["attached"]}
        for pk in matched_titles
    ))
    full_footprint = bool(parts and all(c["official_scope"] for c in parts) and source_anchor
                          and members == housing and not unknown and totals_agree and count_agrees)
    conflicting = sorted(
        oid for oid in supported if (current and current != {oid})
        or (owners.get(oid, set()) - {row["complex_id"]})
    )
    reasons = set()
    if row["source_status"] != "CONFIRMED":
        reasons.add("KCR_SOURCE_ID_UNVERIFIED")
    if not row["parcel"]:
        reasons.add("KCR_PARCEL_MISSING")
    if not row["titles"] or not housing or not row["register_complete"]:
        reasons.add("REGISTER_MISSING_OR_INCOMPLETE")
    if not candidates:
        reasons.add("OFFICIAL_CANDIDATES_MISSING")
    if candidates and not any(c["rosters"] for c in candidates):
        reasons.add("PRICE_ROSTER_MISSING")
    if unknown:
        reasons.add("REGISTER_USE_UNCLASSIFIED")
    if parts and not source_anchor:
        reasons.add("KCR_FOOTPRINT_ADDRESS_UNVERIFIED")
    if parts and not totals_agree:
        reasons.add("KCR_HOUSEHOLDS_SCOPE_UNVERIFIED")
    if parts and not count_agrees:
        reasons.add("KCR_BUILDING_COUNT_SCOPE_UNVERIFIED")
    if parts and members != housing:
        reasons.add("REGISTER_RESIDENTIAL_SCOPE_DIFFERS")
    if peers:
        reasons.add("COMPETING_KCR_IDS")
    if overlap:
        reasons.add("OFFICIAL_IDS_SHARE_UNITS_OR_TITLES")
    if conflicting:
        reasons.add("OPERATING_MAPPING_CONFLICT")
    if set(plausible) - set(supported) and (supported or len(plausible) > 1):
        reasons.add("UNRESOLVED_OFFICIAL_CANDIDATES")
    if not parts:
        reasons.update(reason for c in candidates if c["plausible"] for reason in c["reasons"])
    else:
        reasons.update(reason for c in parts for reason in c["reasons"]
                       if reason != "SOURCE_OR_OFFICIAL_PARCEL_UNVERIFIED" or not source_anchor)
    decisive = (conflicting or overlap or row["register_conflict"] or row["source_status"] == "CONFLICT"
                or any({"UNIT_AREA_CONFLICT", "UNIT_USE_CONFLICT", "OFFICIAL_ROAD_POINTS_TO_OTHER_RESIDENTIAL_TITLE",
                        "OFFICIAL_CATALOG_ID_CONFLICT"}
                       & set(c["reasons"]) for c in candidates if c["plausible"]))
    if row["register_conflict"]:
        reasons.add("REGISTER_RELATION_CONFLICT")
    if decisive:
        state = "CONFLICT"
    elif peers or "UNRESOLVED_OFFICIAL_CANDIDATES" in reasons:
        state = "COMPETING"
    elif len(parts) > 1 and full_footprint:
        state = "MULTIPLE_OFFICIAL"
    elif len(parts) == 1 and full_footprint:
        state = "FULL_SCOPE"
    elif parts:
        state = "PARTIAL"
    else:
        state = "INSUFFICIENT"
    if state == "FULL_SCOPE":
        reasons.add("EXACT_RESIDENTIAL_SET_AND_SOURCE_SPECIFICATIONS")
    elif state == "MULTIPLE_OFFICIAL":
        reasons.add("DISJOINT_OFFICIAL_SETS_COVER_SOURCE_FOOTPRINT")
    uses = Counter(row["units"][pk]["use"] for pk in members)
    relationship = "1:N" if state == "MULTIPLE_OFFICIAL" else "N:1" if peers else (
        "1:1" if state == "FULL_SCOPE" else "PARTIAL" if parts else None)
    return {
        "state": state, "identity": "CONFIRMED" if state == "FULL_SCOPE" else state,
        "residential_scope": "FULL" if full_footprint and state in {"FULL_SCOPE", "MULTIPLE_OFFICIAL"} else (
            "PARTIAL" if parts else "UNVERIFIED"),
        "mapping_status": OPERATING_STATUS[state],
        "relationship": relationship, "observed_official_ids": supported,
        "proposed_official_id": supported[0] if state == "FULL_SCOPE" else None,
        "matched_title_ids": sorted(matched_titles), "matched_residential_units": len(members),
        "competing_kcr_ids": sorted(peers), "operating_conflicts": conflicting, "existing_reb": sorted(current),
        "reasons": sorted(reasons), "residential_uses": dict(uses),
        "statistics": {"eligible": False, "comparison_unit_verified": False,
                       "verification_reference": None, "requires_full_single_identity": state != "FULL_SCOPE",
                       "mixed_residential_use": len(uses) > 1,
                       "outside_existing_service_scope": any(c["basic"]["단지종류"] != "1" for c in parts)},
    }
