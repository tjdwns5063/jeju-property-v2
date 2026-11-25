from dataclasses import replace
from pathlib import Path

import pytest

from backend.app.domain.complex_identity import (
    Building, Candidate, Case, Mapping, SourceState, Status, adjudicate,
)
from scripts.identity.complex_identity_audit import build_bundle
from scripts.identity.complex_identity_snapshot import source_claim
from scripts.identity.complex_identity_store import serialized

LOT = "50110-13700-0-1000-0000"
OTHER = "50110-13700-0-1000-0001"
BUILDING = Building("111", LOT, "999", True, "101동", 30, 0, 0, False, True)
OFFICIAL = Candidate("10001", LOT, ("테스트1차",), 30, 1, ("101동",), "ref", True)
CASE = Case("12345", 1, SourceState.VERIFIED, LOT, "테스트1차", 30, 1, (BUILDING,),
            True, False, (OFFICIAL,), catalog_complete=True)


def assess(case=CASE, mappings=()):
    return adjudicate((case,), mappings)[0]


def test_same_address_identity_and_residential_scope():
    result = assess()
    assert result.levels["L1"].status is Status.CONFIRMED
    assert result.levels["L2"].status is Status.CONFIRMED
    assert result.levels["L3"].status is Status.INSUFFICIENT_DATA
    assert result.levels["L4"].status is Status.INSUFFICIENT_DATA
    assert result.buildings["111"].status is Status.CONFIRMED


def test_single_building_without_recap_is_allowed():
    result = assess(replace(CASE, buildings=(replace(BUILDING, parent_id="missing", parent_verified=False),)))
    assert result.levels["L2"].status is Status.CONFIRMED
    assert "RECAP_UNAVAILABLE" in result.warnings


def test_multiple_buildings_require_same_verified_recap():
    other = replace(BUILDING, title_id="222", name="102동")
    official = replace(OFFICIAL, building_count=2, households=60, building_names=("101동", "102동"))
    case = replace(CASE, buildings=(BUILDING, other), building_count=2, households=60, candidates=(official,))
    assert assess(case).levels["L2"].status is Status.CONFIRMED
    assert assess(replace(case, buildings=(BUILDING, replace(other, parent_id="444")))).levels["L1"].status is Status.REVIEW_REQUIRED


def test_related_parcel_needs_management_number_evidence():
    distant = replace(OFFICIAL, parcel=OTHER)
    assert assess(replace(CASE, candidates=(distant,))).levels["L1"].status is Status.REVIEW_REQUIRED
    linked = replace(CASE, candidates=(distant,), buildings=(replace(BUILDING, attached_parcels=(OTHER,)),))
    result = assess(linked)
    assert result.candidates[0].rules["R2"].reason == "REGISTER_RELATED_PARCELS"
    assert result.levels["L1"].status is Status.CONFIRMED


def test_neighboring_same_name_and_distinct_phases_never_merge():
    other = replace(OFFICIAL, official_id="10002", parcel=OTHER, names=("테스트2차",))
    separate = replace(CASE, source_id="67890", complex_id=2, parcel=OTHER, name="테스트2차",
                       buildings=(replace(BUILDING, parcel=OTHER, title_id="112"),), candidates=(OFFICIAL, other))
    first, second = adjudicate((replace(CASE, candidates=(OFFICIAL, other)), separate))
    assert first.proposed_official_id == "10001"
    assert second.proposed_official_id == "10002"
    assert all(r.levels["L1"].status is Status.CONFIRMED for r in (first, second))
    assert assess(replace(CASE, candidates=(replace(other, parcel=LOT),))).levels["L1"].status is Status.REVIEW_REQUIRED


def test_same_recap_accessory_and_nonresidential_units_are_excluded():
    accessory = replace(BUILDING, title_id="112", name="변소", residential_units=0, accessory=True)
    shop = replace(BUILDING, title_id="113", name="상가동", residential_units=0, nonresidential_units=9)
    mixed = replace(BUILDING, nonresidential_units=3)
    result = assess(replace(CASE, buildings=(mixed, accessory, shop)))
    assert result.levels["L2"].status is Status.CONFIRMED
    assert [result.buildings[key].reason for key in ("112", "113")] == ["EXCLUDED_NONRESIDENTIAL"] * 2
    assert "NONRESIDENTIAL_UNITS_EXCLUDED" in result.warnings
    assert assess(replace(CASE, buildings=(replace(mixed, unknown_units=1),))).levels["L2"].status is Status.REVIEW_REQUIRED


def test_two_explicit_source_ids_for_same_building_block_both():
    other = replace(CASE, source_id="67890", complex_id=2, name="별칭", candidates=())
    results = adjudicate((CASE, other))
    assert all(r.levels["L1"].status is Status.CONFLICT for r in results)
    assert results[0].conflicts == ("COMPETING_KCR_ID:67890",)
    assert results[1].conflicts == ("COMPETING_KCR_ID:12345",)


def test_equal_households_can_anchor_identity_with_unexplained_building_scope():
    result = assess(replace(CASE, building_count=22))
    assert result.levels["L1"].status is Status.CONFIRMED
    assert result.levels["L2"].status is Status.REVIEW_REQUIRED
    assert result.buildings["111"].status is Status.CONFIRMED
    assert assess(replace(CASE, households=31)).levels["L1"].status is Status.CONFLICT


@pytest.mark.parametrize("state", [SourceState.FETCH_FAILED, SourceState.PAGE_MISSING,
                                  SourceState.ID_ABSENT, SourceState.NOT_ATTEMPTED])
def test_source_absence_and_failures_have_distinct_reasons(state):
    result = assess(replace(CASE, source_state=state))
    assert result.levels["L1"].status is Status.INSUFFICIENT_DATA
    assert result.levels["L1"].reason == f"KCR_{state.value}"


def test_no_explicit_source_key_and_incomplete_register_cannot_confirm():
    assert assess(replace(CASE, source_id="")).levels["L1"].reason == "KCR_ID_ABSENT"
    result = assess(replace(CASE, register_complete=False))
    assert result.levels["L1"].reason == "REGISTER_INCOMPLETE"
    assert result.candidates[0].rules["R4"].status is Status.INSUFFICIENT_DATA


def test_scoped_detail_header_id_and_missing_markup():
    html = """<input data-apt_idx="67890"><div class="complex_infohead clearfix">
        <div class="complexname_info"><h1><span>아파트</span> 단지</h1></div>
        <input type="checkbox" name="scrap[]" data-apt_idx="12345" value="12345">
        </div>"""
    assert source_claim(html, "12345")["state"] is SourceState.VERIFIED
    assert source_claim(html, "67890")["state"] is SourceState.ID_CONFLICT
    assert source_claim(html.replace('data-apt_idx="12345"', 'type="hidden"'), "12345")["state"] is SourceState.ID_ABSENT
    assert source_claim("Error", "12345")["state"] is SourceState.PAGE_MISSING


def test_small_building_without_official_catalog_record_is_held():
    assert assess(replace(CASE, candidates=())).levels["L1"].reason == "OFFICIAL_CANDIDATE_MISSING"
    assert assess(replace(CASE, catalog_complete=False)).levels["L1"].reason == "OFFICIAL_CATALOG_INCOMPLETE"


def test_multiple_plausible_official_candidates_remain_ambiguous():
    other = replace(OFFICIAL, official_id="10002", reference="another", location_consistent=None)
    result = assess(replace(CASE, candidates=(other, OFFICIAL)))
    assert result.levels["L1"].status is Status.AMBIGUOUS
    assert len(result.candidates) == 2


def test_repeat_execution_and_input_reordering():
    mappings = (Mapping("REB", "10001", 1), Mapping("KCR", "12345", 1))
    result = assess(mappings=mappings)
    assert result == assess(mappings=tuple(reversed(mappings)))
    assert result.baseline == "SAME"
    with pytest.raises(ValueError, match="Duplicate KCR"):
        adjudicate((CASE, CASE))


@pytest.mark.parametrize("current", (Mapping("REB", "10001", 2), Mapping("REB", "10002", 1),
                                      Mapping("KCR", "12345", 2), Mapping("KCR", "67890", 1)))
def test_current_mapping_collision_blocks_proposal(current):
    result = assess(mappings=(current,))
    assert result.levels["L1"].status is Status.CONFLICT
    assert result.baseline == "CONFLICT"
    assert result.conflicts == ("CURRENT_MAPPING_CONFLICT",)


def test_preserved_study_samples_and_city_cohort():
    artifacts = Path(__file__).resolve().parents[1] / "artifacts"
    baseline = artifacts / "complex-identity-v1-20261122/baseline.json"
    capture = artifacts / "complex-boundary-20261122"
    if not baseline.is_file() or not (capture / "analysis.json").is_file():
        pytest.skip("local captured study material required")
    bundle = build_bundle(capture, baseline)
    run = bundle["run"]
    rows = {r["source_id"]: r for r in run["results"]}
    sample = {key: rows[key] for key in run["sample_ids"]}
    assert len(sample) == 10
    assert run["summary"]["total"] == 745
    assert run["summary"]["existing_same"] == 6
    assert set(run["summary"]["new_candidates"]) == {"1037851", "1044309"}
    assert run["summary"]["distribution"]["L2"]["CONFIRMED"] == 7
    assert sample["1037851"]["levels"]["L2"]["status"] is Status.REVIEW_REQUIRED
    assert sample["1044309"]["levels"]["L2"]["status"] is Status.CONFIRMED
    for idx, excluded in (("1037827", ["1276115181", "12761100191456"]),
                          ("1037848", ["1276113881"]), ("1044309", ["1276113033", "1276113034"])):
        assert all(sample[idx]["buildings"][title]["reason"] == "EXCLUDED_NONRESIDENTIAL" for title in excluded)
    for idx, other in (("1037974", "1039626"), ("1039626", "1037974")):
        assert sample[idx]["levels"]["L1"]["status"] is Status.CONFLICT
        assert f"COMPETING_KCR_ID:{other}" in sample[idx]["conflicts"]
    assert len([m for row in sample.values() for m in row["legacy_audit"]]) == 12
    assert serialized(bundle) == serialized(build_bundle(capture, baseline))


def test_postgres_retry_and_rule_version_share_evidence():
    from concurrent.futures import ThreadPoolExecutor
    import json
    import os
    from uuid import uuid4

    from scripts.identity.complex_identity_store import digest, store

    dsn = os.environ.get("COMPLEX_IDENTITY_AUDIT_TEST_DSN")
    if not dsn:
        pytest.skip("dedicated audit PostgreSQL required")
    import psycopg

    token = uuid4().hex
    fact = {"source_key": token, "kind": "qa"}
    ref = digest(serialized(fact).encode())
    input_hash = digest(token.encode())

    def bundle(version):
        return {"run": {"run_id": digest(serialized([version, input_hash]).encode()),
                        "rule_version": version, "input_sha256": input_hash,
                        "results": [{"evidence": {"R1": [ref]}, "candidates": []}]},
                "evidence": {ref: fact}}

    first, second = bundle("qa-v1"), bundle("qa-v2")
    run_ids = [doc["run"]["run_id"] for doc in (first, second)]

    def write(doc):
        with psycopg.connect(dsn) as conn:
            return store(conn, doc)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(write, (first, first))) == [False, True]
        assert write(second) is True
        assert write(first) is False
        changed = json.loads(serialized(first))
        changed["run"]["results"][0]["extra"] = True
        with pytest.raises(ValueError, match="Different result"):
            write(changed)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT count(*) FROM complex_identity_audit.run_evidence WHERE evidence_id=%s",
                                (ref,)).fetchone()[0] == 2
    finally:
        with psycopg.connect(dsn) as conn:
            if conn.info.dbname == "jeju_complex_identity_audit":
                conn.execute("DELETE FROM complex_identity_audit.run WHERE run_id=ANY(%s)", (run_ids,))
                conn.execute("DELETE FROM complex_identity_audit.evidence WHERE evidence_id=%s", (ref,))
