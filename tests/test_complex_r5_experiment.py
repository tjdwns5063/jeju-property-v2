from collections import defaultdict

from backend.app.domain.complex_identity import Candidate, Case, SourceState
from scripts.identity.complex_r5_experiment import diagnose, dong_key, normalized_road, unit_composition


LOT = "50110-25024-0-1449-0001"
OTHER_LOT = "50110-25024-0-1450-0000"


def evaluate(official_road, city=None, other_road_lots=(), competitive=False, part_type="아파트", r4="CONFIRMED"):
    candidate = Candidate("R", LOT, ("시험",), 1, 1, ("101동",), "ref", False)
    case = Case("10001", 1, SourceState.VERIFIED, LOT, "시험", 1, 1, register_complete=True)
    official = {"basic": {"도로명주소": official_road, "사용승인일": "2000-01-01"},
                "dongs": [{"동명_건축물대장": "101동", "동명_공시가격": "", "동명_도로명주소": ""}]}
    checks = {"rules": {"R2": {"status": "CONFIRMED"}, "R3": {"status": "CONFIRMED"}, "R4": {"status": r4},
                        "R5": {"reason": "OFFICIAL_REGISTER_LOCATION_CONFLICT"}}}
    title = {"title_id": "T", "parcel": LOT, "attached": [], "road": "한림남2길 8", "name": "시험아파트", "dong": "101동",
             "approval": "20000101", "counts": {part_type: 1}, "v1_residential_units": 1, "accessory": False}
    unit = {"U": {"use": part_type, "title_id": "T", "private_area_m2": "50.20"}}
    juso = defaultdict(set, {"한림남2길8": {LOT}, "한림남2길지하8": set(other_road_lots)})
    return diagnose(case, candidate, checks, official, [title], unit, [], [city] if city else [], juso, competitive)


def test_missing_or_formatted_city_dong_can_pass_with_independent_structure():
    assert normalized_road("제주특별자치도 제주시 한림읍 한림남2길 8 (한림리)") == "한림남2길8"
    assert dong_key("시험아파트 0101 동", {"시험", "시험아파트"}) == "101"
    city = {"line": 3, "parcel": LOT, "approval": "2000-01-01", "road": "한림남2길 8", "households": "1"}
    for dong, mark in (("", "CITY_DONG_MISSING"), ("0101", "DONG_NOTATION_ONLY")):
        data = evaluate("한림남2길 8", {**city, "dong": dong})
        assert data["eligible"]
        assert mark in data["findings"]
    assert not evaluate("한림남2길 8", r4="REVIEW_REQUIRED")["eligible"]


def test_real_or_unverified_different_road_never_passes_and_stays_distinct():
    unknown = evaluate("한림남2길 지하8")
    assert "ROAD_DISAGREEMENT_UNVERIFIED" in unknown["findings"]
    assert not unknown["eligible"]

    verified = evaluate("한림남2길 지하8", other_road_lots={OTHER_LOT})
    assert "VERIFIED_ADDRESS_CONFLICT" in verified["findings"]
    assert not verified["eligible"]


def test_residential_subtypes_and_competitors_are_not_apartment_confirmations():
    assert not evaluate("한림남2길 8", competitive=True)["eligible"]
    assert not evaluate("한림남2길 8", part_type="연립주택")["eligible"]
    unit = {"unit_pk": "U", "title_pk": "T", "area_m2": "50"}
    for purpose, detail, expected in (
        ("공동주택", "공동주택(아파트)", "아파트"),
        ("공동주택", "", "미상"),
        ("연립주택", "", "연립주택"),
        ("업무시설", "오피스텔", "비주거"),
    ):
        parts = [(1, {"mainPurpsCdNm": purpose, "etcPurps": detail})]
        assert unit_composition(unit, parts)["use"] == expected
