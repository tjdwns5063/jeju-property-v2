"""Pure V1 complex adjudication. Inputs are normalized observations, not service mappings."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import Enum

RULE_VERSION = "complex-identity-v1"


class Status(str, Enum):
    CONFIRMED = "CONFIRMED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    AMBIGUOUS = "AMBIGUOUS"
    CONFLICT = "CONFLICT"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class SourceState(str, Enum):
    VERIFIED = "VERIFIED"
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    ID_ABSENT = "ID_ABSENT"
    FETCH_FAILED = "FETCH_FAILED"
    PAGE_MISSING = "PAGE_MISSING"
    UNSUPPORTED_CATEGORY = "UNSUPPORTED_CATEGORY"
    ID_CONFLICT = "ID_CONFLICT"
    PROFILE_CONFLICT = "PROFILE_CONFLICT"


@dataclass(frozen=True)
class Decision:
    status: Status
    reason: str


@dataclass(frozen=True)
class Building:
    title_id: str
    parcel: str
    parent_id: str | None
    parent_verified: bool
    name: str
    residential_units: int
    nonresidential_units: int
    unknown_units: int
    accessory: bool
    residential_title: bool
    attached_parcels: tuple[str, ...] = ()

    @property
    def use(self):
        if self.unknown_units:
            return "UNKNOWN"
        if self.residential_units:
            return "UNKNOWN" if self.accessory or not self.residential_title else "RESIDENTIAL"
        if self.nonresidential_units or self.accessory:
            return "NONRESIDENTIAL"
        return "UNKNOWN"


@dataclass(frozen=True)
class Candidate:
    official_id: str
    parcel: str | None
    names: tuple[str, ...]
    households: int | None
    building_count: int | None
    building_names: tuple[str, ...]
    reference: str
    location_consistent: bool | None = None
    identity_conflict: bool = False


@dataclass(frozen=True)
class Case:
    source_id: str
    complex_id: int
    source_state: SourceState
    parcel: str | None = None
    name: str = ""
    households: int | None = None
    building_count: int | None = None
    buildings: tuple[Building, ...] = ()
    register_complete: bool = False
    register_conflict: bool = False
    candidates: tuple[Candidate, ...] = ()
    area_types_verified: int = 0
    known_competitors: tuple[str, ...] = ()
    catalog_complete: bool = False
    structural_warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Mapping:
    provider: str
    identifier: str
    complex_id: int


@dataclass(frozen=True)
class CandidateCheck:
    official_id: str
    reference: str
    rules: dict[str, Decision]


@dataclass(frozen=True)
class Result:
    source_id: str
    complex_id: int
    rule_version: str
    levels: dict[str, Decision]
    source_rule: Decision
    uniqueness_rule: Decision
    candidates: tuple[CandidateCheck, ...]
    conflicts: tuple[str, ...]
    warnings: tuple[str, ...]
    proposed_official_id: str | None
    baseline: str
    buildings: dict[str, Decision]


def check_candidate(case: Case, candidate: Candidate) -> CandidateCheck:
    residential = [building for building in case.buildings if building.use == "RESIDENTIAL"]
    direct = bool(case.parcel and case.parcel == candidate.parcel)
    attached = bool(case.parcel and candidate.parcel and residential and all(
        {case.parcel, candidate.parcel} <= {b.parcel, *b.attached_parcels} for b in residential
    ))
    r2 = Decision(Status.CONFIRMED, "EXACT_PARCEL" if direct else "REGISTER_RELATED_PARCELS")
    if not (direct or attached):
        r2 = Decision(Status.REVIEW_REQUIRED, "ADDRESS_RELATION_UNVERIFIED")

    official = bool(candidate.official_id and candidate.reference and case.name and case.name in candidate.names)
    if candidate.identity_conflict:
        r3 = Decision(Status.CONFLICT, "OFFICIAL_PROFILE_CONFLICT")
    elif official:
        r3 = Decision(Status.CONFIRMED, "OFFICIAL_IDENTIFIER_AND_NAME")
    else:
        r3 = Decision(Status.REVIEW_REQUIRED, "OFFICIAL_ID_OR_NAME_UNVERIFIED")

    names = [b.name for b in residential]
    parents = {b.parent_id for b in residential}
    hierarchy = bool(residential) and (
        len(residential) == 1 or
        (len(parents) == 1 and None not in parents and all(b.parent_verified for b in residential))
    )
    complete = case.register_complete and all(b.use != "UNKNOWN" for b in case.buildings)
    if case.register_conflict:
        r4 = Decision(Status.CONFLICT, "REGISTER_RELATION_CONFLICT")
    elif not complete:
        r4 = Decision(Status.INSUFFICIENT_DATA, "REGISTER_INCOMPLETE")
    elif not (hierarchy and all(names) and len(set(names)) == len(names)
              and sorted(names) == sorted(candidate.building_names)):
        r4 = Decision(Status.REVIEW_REQUIRED, "RESIDENTIAL_BUILDING_SET_UNVERIFIED")
    else:
        r4 = Decision(Status.CONFIRMED, "UNIQUE_RESIDENTIAL_REGISTER_SET")

    count_ok = len(residential) == candidate.building_count
    units = sum(b.residential_units for b in residential)
    if not (case.households and candidate.households) or candidate.location_consistent is None:
        r5 = Decision(Status.INSUFFICIENT_DATA, "STRUCTURE_OR_LOCATION_MISSING")
    elif candidate.location_consistent is False:
        r5 = Decision(Status.CONFLICT, "OFFICIAL_REGISTER_LOCATION_CONFLICT")
    elif case.households != candidate.households:
        r5 = Decision(Status.CONFLICT, "SOURCE_OFFICIAL_HOUSEHOLD_CONFLICT")
    elif r4.status is not Status.CONFIRMED:
        r5 = Decision(Status.REVIEW_REQUIRED, "REGISTER_STRUCTURE_UNVERIFIED")
    elif not (count_ok and units == candidate.households):
        r5 = Decision(Status.CONFLICT, "OFFICIAL_REGISTER_STRUCTURE_CONFLICT")
    else:
        r5 = Decision(Status.CONFIRMED, "RESIDENTIAL_UNIT_TOTAL_MATCH")
    return CandidateCheck(candidate.official_id, candidate.reference, {"R2": r2, "R3": r3, "R4": r4, "R5": r5})


def adjudicate(cases: tuple[Case, ...], mappings: tuple[Mapping, ...] = ()) -> tuple[Result, ...]:
    """Check a complete supplied cohort, preserving conflicts on both sides."""
    if len({case.source_id for case in cases}) != len(cases):
        raise ValueError("Duplicate KCR source IDs must be consolidated before adjudication")
    owners = defaultdict(set)
    keys = defaultdict(set)
    for mapping in mappings:
        owners[mapping.provider, mapping.identifier].add(mapping.complex_id)
        keys[mapping.provider, mapping.complex_id].add(mapping.identifier)

    by_building = defaultdict(set)
    by_official = defaultdict(set)
    comparisons = {}
    for case in cases:
        for building in case.buildings:
            if building.use != "NONRESIDENTIAL":
                by_building[building.title_id].add(case.source_id)
        checks = tuple(check_candidate(case, c) for c in sorted(
            case.candidates, key=lambda c: (c.official_id, c.reference)
        ))
        comparisons[case.source_id] = checks
        for check in checks:
            if all(check.rules[rule].status is Status.CONFIRMED for rule in ("R2", "R3")):
                by_official[check.official_id].add(case.source_id)

    results = []
    for case in sorted(cases, key=lambda c: c.source_id):
        checks = comparisons[case.source_id]
        eligible = [c for c in checks if all(v.status is Status.CONFIRMED for v in c.rules.values())]
        credible = [c for c in checks if all(c.rules[r].status is Status.CONFIRMED for r in ("R2", "R3"))]
        peers = set(case.known_competitors)
        for building in case.buildings:
            peers.update(by_building[building.title_id])
        for candidate in credible:
            peers.update(by_official[candidate.official_id])
        peers.discard(case.source_id)
        conflicts = [f"COMPETING_KCR_ID:{peer}" for peer in sorted(peers)]
        baseline = "NOT_COMPARABLE"
        official_id = eligible[0].official_id if len(eligible) == 1 else None
        reb_keys = keys["REB", case.complex_id]
        if official_id and case.source_state is SourceState.VERIFIED:
            if ((reb_keys - {official_id}) or (owners["REB", official_id] - {case.complex_id})
                    or (keys["KCR", case.complex_id] - {case.source_id})
                    or (owners["KCR", case.source_id] - {case.complex_id})):
                baseline = "CONFLICT"
                conflicts.append("CURRENT_MAPPING_CONFLICT")
            elif official_id in reb_keys and case.source_id in keys["KCR", case.complex_id]:
                baseline = "SAME"
            else:
                baseline = "NEW"

        source_rule = Decision(Status.CONFIRMED, "EXPLICIT_KCR_COMPLEX_PAGE")
        if case.source_state in {SourceState.ID_CONFLICT, SourceState.PROFILE_CONFLICT}:
            source_rule = Decision(Status.CONFLICT, f"KCR_{case.source_state.value}")
            conflicts.append(source_rule.reason)
        elif not case.source_id.isascii() or not case.source_id.isdecimal() or not 5 <= len(case.source_id) <= 15:
            source_rule = Decision(Status.INSUFFICIENT_DATA, "KCR_ID_ABSENT")
        elif case.source_state is not SourceState.VERIFIED:
            source_rule = Decision(Status.INSUFFICIENT_DATA, f"KCR_{case.source_state.value}")

        if conflicts:
            uniqueness = Decision(Status.CONFLICT, "SOURCE_OR_MAPPING_COLLISION")
        elif len(credible) > 1:
            uniqueness = Decision(Status.AMBIGUOUS, "MULTIPLE_PLAUSIBLE_OFFICIAL_CANDIDATES")
        elif len(eligible) == 1 and case.catalog_complete:
            uniqueness = Decision(Status.CONFIRMED, "UNIQUE_OFFICIAL_AND_SOURCE_RELATION")
        else:
            uniqueness = Decision(Status.INSUFFICIENT_DATA, "UNIQUENESS_UNVERIFIED")

        if conflicts:
            identity = Decision(Status.CONFLICT, "SOURCE_OR_MAPPING_COLLISION")
        elif source_rule.status is not Status.CONFIRMED:
            identity = source_rule
        elif uniqueness.status is Status.AMBIGUOUS:
            identity = uniqueness
        elif case.register_conflict or any(
            c.rules["R2"].status is Status.CONFIRMED and c.rules["R3"].status is Status.CONFLICT for c in checks
        ) or any(d.status is Status.CONFLICT for c in credible for d in c.rules.values()):
            identity = Decision(Status.CONFLICT, "UNRESOLVED_DECISIVE_CONFLICT")
        elif not case.parcel:
            identity = Decision(Status.INSUFFICIENT_DATA, "LEGAL_PARCEL_MISSING")
        elif not case.register_complete:
            identity = Decision(Status.INSUFFICIENT_DATA, "REGISTER_INCOMPLETE")
        elif not case.catalog_complete:
            identity = Decision(Status.INSUFFICIENT_DATA, "OFFICIAL_CATALOG_INCOMPLETE")
        elif uniqueness.status is Status.CONFIRMED:
            identity = Decision(Status.CONFIRMED, "R1_R2_R3_R4_R5_R6")
        else:
            reason = "CANDIDATE_EVIDENCE_UNVERIFIED" if checks else "OFFICIAL_CANDIDATE_MISSING"
            identity = Decision(Status.REVIEW_REQUIRED if checks else Status.INSUFFICIENT_DATA, reason)

        warnings = list(case.structural_warnings)
        residential = [building for building in case.buildings if building.use == "RESIDENTIAL"]
        if any(not b.parent_verified for b in residential):
            warnings.append("RECAP_UNAVAILABLE")
        if any(b.use == "NONRESIDENTIAL" for b in case.buildings):
            warnings.append("NONRESIDENTIAL_BUILDINGS_EXCLUDED")
        if any(b.nonresidential_units for b in residential):
            warnings.append("NONRESIDENTIAL_UNITS_EXCLUDED")

        buildings = {}
        for building in sorted(case.buildings, key=lambda b: b.title_id):
            if building.use == "NONRESIDENTIAL":
                decision = Decision(Status.REVIEW_REQUIRED, "EXCLUDED_NONRESIDENTIAL")
            elif identity.status is Status.CONFIRMED and building.use == "RESIDENTIAL":
                decision = Decision(Status.CONFIRMED, "VERIFIED_RESIDENTIAL_MEMBER")
            else:
                decision = Decision(identity.status, identity.reason)
            buildings[building.title_id] = decision

        scope = identity
        if identity.status is Status.CONFIRMED:
            if case.building_count == len(residential):
                scope = Decision(Status.CONFIRMED, "SOURCE_RESIDENTIAL_SCOPE_CONSISTENT")
            elif case.building_count is None:
                scope = Decision(Status.INSUFFICIENT_DATA, "SOURCE_BUILDING_COUNT_MISSING")
            else:
                scope = Decision(Status.REVIEW_REQUIRED, "SOURCE_BUILDING_SCOPE_UNRESOLVED")
                warnings.append("SOURCE_SPEC_ERROR_OR_SCOPE_DIFFERENCE")
        results.append(Result(
            case.source_id, case.complex_id, RULE_VERSION,
            {"L1": identity, "L2": scope,
             "L3": Decision(Status.INSUFFICIENT_DATA, "AREA_CROSSWALK_UNVERIFIED"),
             "L4": Decision(Status.INSUFFICIENT_DATA, "COMPARABLE_TRANSACTION_LINK_UNVERIFIED")},
            source_rule, uniqueness, checks, tuple(conflicts), tuple(warnings), official_id, baseline, buildings,
        ))
    return tuple(results)
