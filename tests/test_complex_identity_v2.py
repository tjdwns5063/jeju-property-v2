from collections import Counter
from pathlib import Path

import pytest

from scripts.identity.complex_identity_inputs import read_json
from scripts.identity.complex_identity_v2 import DATE, catalogs, evaluate, load_cases
from scripts.identity.complex_identity_v2_rules import compare, decide, inspect_roster

ROOT = Path(__file__).resolve().parents[1] / "artifacts"


@pytest.mark.parametrize(("left", "right", "relation"), [
    ({1}, {1}, "EXACT"),
    ({1}, {2}, "DISJOINT"),
    ({1}, {1, 2}, "ROSTER_SUBSET"),
    ({1, 2}, {1}, "REGISTER_SUBSET"),
    ({1, 2}, {2, 3}, "OVERLAP"),
    (set(), set(), "EMPTY"),
])
def test_sets_retain_each_difference(left, right, relation):
    assert compare(left, right) == {"relation": relation, "common": len(left & right),
                                    "roster_only": sorted(left - right), "register_only": sorted(right - left)}


def test_same_pk_requires_residential_use_verified_parent_and_equal_positive_area():
    units = {
        "a": {"bucket": "RESIDENTIAL", "private_area_m2": "84.00", "verified_title": "a-title"},
        "b": {"bucket": "RESIDENTIAL", "private_area_m2": "84.01", "verified_title": "a-title"},
        "c": {"bucket": "NONRESIDENTIAL", "private_area_m2": "84", "verified_title": "a-title"},
        "d": {"bucket": "RESIDENTIAL", "private_area_m2": "84", "verified_title": None},
    }
    rows = [{"unit_id": pk, "area": "84.000", "row": i, "dong": "", "road": ""}
            for i, pk in enumerate(["a", "b", "c", "d", "a", ""], 1)]
    inspected = inspect_roster(rows, units, {"a-title": {}})
    assert inspected["matched_ids"] == ["a"]
    assert inspected["area_errors"] == ["b"]
    assert inspected["use_errors"] == ["c", "d"]
    assert inspected["duplicate_or_blank"]
    assert inspected["set"]["roster_only"] == ["c", "d"]


@pytest.fixture(scope="module")
def cohort():
    r5 = ROOT / f"complex-r5-{DATE}"
    frozen = ROOT / f"complex-identity-expanded-{DATE}" / "decisions.json"
    stage2 = ROOT / f"complex-relations-stage2-{DATE}" / "decisions.json"
    baseline = ROOT / f"complex-identity-v1-{DATE}" / "baseline.json"
    if not all(p.exists() for p in [r5 / "audit.sqlite3", frozen, stage2, baseline]):
        pytest.skip("frozen local Jeju relationship inputs required")
    cases = load_cases(r5, read_json(frozen))
    catalog, lots, groups, owners = catalogs(ROOT / f"complex-boundary-{DATE}" / "raw",
                                            read_json(r5 / "price-holdout-source.json"))
    profiles, decisions = evaluate(cases, catalog, lots, groups, owners, read_json(baseline)["mappings"])
    return cases, profiles, decisions, read_json(stage2)


EXPECTED = {
    "1044080": "FULL_SCOPE",          # Blank dong and nonresidential unit
    "1045231": "FULL_SCOPE",          # Blank dong and price alias
    "1045261": "FULL_SCOPE",
    "1037975": "FULL_SCOPE",
    "1046819": "FULL_SCOPE",
    "1045416": "FULL_SCOPE",
    "1045460": "FULL_SCOPE",
    "1045215": "FULL_SCOPE",          # Apartment and multi-family
    "1046696": "PARTIAL",             # One extra register unit
    "1045420": "PARTIAL",             # KCR counts a third, nonresidential title
    "1037861": "FULL_SCOPE",
    "1037889": "FULL_SCOPE",
    "1037853": "FULL_SCOPE",          # Multiple roads
    "1037937": "PARTIAL",             # Class 2; KCR building count missing
    "1037847": "PARTIAL",             # One of three buildings
    "1037974": "COMPETING",           # Two KCR IDs, one building
    "1039626": "COMPETING",
    "1045295": "MULTIPLE_OFFICIAL",   # Disjoint official sets
    "1037856": "COMPETING",           # Two official IDs, no register coverage
    "1037858": "FULL_SCOPE",          # Adjacent phase has its own footprint
}


@pytest.mark.parametrize("source_id", EXPECTED)
def test_frozen_twenty(source_id, cohort):
    cases, _, decisions, stage2 = cohort
    assert len(cases) == 745
    assert set(EXPECTED) == set(stage2["sample_ids"])
    decision = decisions[source_id]
    assert decision["state"] == EXPECTED[source_id]
    assert decision["statistics"]["eligible"] is False
    if decision["state"] != "FULL_SCOPE":
        assert decision["proposed_official_id"] is None


def test_boundary_and_use_invariants(cohort):
    cases, profiles, decisions, _ = cohort
    assert cases["1045231"]["titles"][decisions["1045231"]["matched_title_ids"][0]]["dong"] == ""
    modern = profiles["1037853"][0]
    assert len({road for roads in modern["rosters"]["18849"]["matched_roads"].values() for road in roads}) == 2
    market = profiles["1037937"][0]
    assert market["basic"]["단지종류"] == "2" and market["official_scope"]
    assert decisions["1037937"]["statistics"]["outside_existing_service_scope"]
    mixed = decisions["1045215"]
    assert mixed["residential_uses"] == {"아파트": 14, "다세대주택": 8}
    assert mixed["statistics"]["mixed_residential_use"]
    sambu = decisions["1045295"]
    assert sambu["relationship"] == "1:N" and len(sambu["observed_official_ids"]) == 2
    assert sambu["residential_scope"] == "FULL" and sambu["matched_residential_units"] == 72
    for idx, peer in (("1037974", "1039626"), ("1039626", "1037974")):
        assert decisions[idx]["competing_kcr_ids"] == [peer]
        assert decisions[idx]["relationship"] == "N:1"
    mismatch, = profiles["1046696"][0]["rosters"].values()
    assert mismatch["set"]["relation"] == "ROSTER_SUBSET"
    assert len(mismatch["set"]["register_only"]) == 1
    assert decisions["1037856"]["matched_title_ids"] == [] and len(profiles["1037856"]) == 2
    assert decisions["1037847"]["matched_residential_units"] == 28
    assert decisions["1037858"]["proposed_official_id"] != decisions["1037859"]["proposed_official_id"]


def test_confirmations_have_unique_official_ids_and_operational_collisions_block(cohort):
    cases, profiles, decisions, _ = cohort
    confirmed = Counter(d["proposed_official_id"] for d in decisions.values() if d["proposed_official_id"])
    assert confirmed and set(confirmed.values()) == {1}
    idx = "1045231"
    oid = decisions[idx]["proposed_official_id"]
    for current, owners in (({"wrong-key"}, {}), (set(), {oid: {cases[idx]["complex_id"] + 1}})):
        d = decide(cases[idx], profiles[idx], set(), current, owners)
        assert d["operating_conflicts"] == [oid]
        assert d["state"] == "CONFLICT" and not d["proposed_official_id"]
