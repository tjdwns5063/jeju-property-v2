from decimal import Decimal

from backend.app.domain.official_listing_match import RegisterBuilding, OfferClues, OfficialComplex, OfficialListingMatcher
from collectors.kcr_parsers import listing_complex_name, parse_listing_match_fields
from scripts.official_listings.official_listing_trial import detail_clues, parse_address


ADDRESS = "lot:50110-12200-0-0123-0004"
CODES = {"노형동": ("5011012200", 1)}


def test_advertisement_name_normalizes_brand_and_keeps_phase():
    assert listing_complex_name("M우대 노형e-편한세상 2차 １０１동") == "노형이편한세상 2차"
    assert listing_complex_name("중흥 S-클래스(가동)") == "중흥 에스클래스"
    assert listing_complex_name("그린 빌리지 본동") == "그린 빌리지"
    assert listing_complex_name("신제주 3단지") == "신제주 3단지"


def test_raw_dong_suffix_is_available_when_part_of_official_name():
    matcher = OfficialListingMatcher([OfficialComplex("1", "탐라맨션 나동", addresses={ADDRESS})])
    offer = OfferClues("탐라맨션", frozenset({ADDRESS}), original_name="탐라맨션 나동")
    assert matcher.decide(offer)["official_id"] == "1"


def test_unique_address_and_alias_match():
    matcher = OfficialListingMatcher([OfficialComplex("1", "새이름", {"옛이름 2차"}, {ADDRESS})])
    assert matcher.decide(OfferClues("옛이름2차 101동", frozenset({ADDRESS})))["official_id"] == "1"
    review = matcher.decide(OfferClues("옛이름1차", frozenset({ADDRESS})))
    assert review["status"] == "REVIEW"
    assert matcher.decide(OfferClues("옛이름2차"))["reason"] == "NO_EXACT_ADDRESS"


def test_shared_address_requires_positive_building_evidence():
    one = OfficialComplex("1", "삼부", addresses={ADDRESS}, buildings={"101동"}, complete_buildings=True)
    two = OfficialComplex("2", "삼부", addresses={ADDRESS}, buildings={"201동"}, complete_buildings=True)
    matcher = OfficialListingMatcher([two, one])
    assert matcher.decide(OfferClues("삼부", frozenset({ADDRESS})))["status"] == "REVIEW"
    assert matcher.decide(OfferClues("삼부", frozenset({ADDRESS}), building="201동"))["status"] == "REVIEW"
    one.complete_buildings = False
    assert matcher.decide(OfferClues("삼부", frozenset({ADDRESS}), building="201동"))["status"] == "REVIEW"


def test_unique_address_building_and_area_match_without_name():
    one = OfficialComplex("1", "공식 명칭", addresses={ADDRESS}, buildings={"101동"},
                          areas={Decimal("84.95")}, complete_buildings=True, complete_areas=True)
    offer = OfferClues("광고 별칭", frozenset({ADDRESS}), building="101동", exclusive_area=Decimal("84.95"))
    assert OfficialListingMatcher([one]).decide(offer)["official_id"] is None
    one.titles["a"] = RegisterBuilding("a", "101동", frozenset({ADDRESS}), frozenset({Decimal("84.90")}), True)
    decision = OfficialListingMatcher([one]).decide(offer)
    assert decision["official_id"] == "1"
    assert decision["reason"] == "ADDRESS_BUILDING_AND_AREA"
    two = OfficialComplex("2", "다른 단지", addresses={ADDRESS})
    assert OfficialListingMatcher([one, two]).decide(offer)["status"] == "REVIEW"


def test_address_and_area_conflicts_are_held():
    matcher = OfficialListingMatcher([
        OfficialComplex("1", "삼부", addresses={ADDRESS}, areas={Decimal("84.95")}, complete_areas=True),
        OfficialComplex("2", "현대", addresses={"road:신대로 1-0"}),
    ])
    assert matcher.decide(OfferClues("삼부", frozenset({ADDRESS, "road:신대로 1-0"})))["reason"] == "ADDRESS_CONFLICT"
    assert matcher.decide(OfferClues("삼부", frozenset({ADDRESS}), exclusive_area=Decimal("59")))["reason"] == "REGISTER_CONFLICT"


def test_detail_uses_explicit_fields_and_preserves_decimal_precision():
    html = """<dl><dt>소재지</dt><dd>제주도 제주시 노형동 <br>123-4 삼부</dd>
    <dt>전용면적</dt><dd><span>84.9500㎡</span> (25.69평)</dd>
    <dt>공급면적</dt><dd>108㎡</dd><dt>해당동</dt><dd>101동</dd></dl>"""
    row = {"name": "삼부", "exclusive_area_m2": None, "area_status": "MISSING"}
    clues = detail_clues(html, row, CODES)
    assert clues.exclusive_area == Decimal("84.9500")
    assert clues.addresses == {ADDRESS}
    assert clues.building == "101동"
    assert detail_clues(None, dict(row, match_fields=parse_listing_match_fields(html)), CODES) == clues
    assert parse_address("제주시 노형동 123", CODES, require_city=True)[0] != ADDRESS
    assert parse_address("서귀포시 신대로 1", CODES, require_city=True) == (None, None)
    assert detail_clues(html, dict(row, area_status="VERIFIED", exclusive_area_m2=Decimal("59")), CODES).conflict


def test_register_pair_uses_one_identified_building():
    address = frozenset({ADDRESS})
    offer = OfferClues("단지", address, building="101동", exclusive_area=Decimal("84"))
    c = OfficialComplex("1", "단지", addresses=set(address), buildings={"101동","102동"},
                        areas={Decimal("59"), Decimal("84")})
    matcher = OfficialListingMatcher([c])
    c.titles["a"] = RegisterBuilding("a", "101동", address, frozenset({Decimal("59")}), True)
    c.titles["b"] = RegisterBuilding("b", "102동", address, frozenset({Decimal("84")}), True)
    assert matcher.decide(offer)["reason"] == "REGISTER_CONFLICT"
    c.titles["a"] = RegisterBuilding("a", "101동", address, frozenset(), False)
    assert matcher.decide(offer)["reason"] == "BUILDING_EVIDENCE_INCOMPLETE"
    c.titles["a"] = RegisterBuilding("a", "101동", address, frozenset({Decimal("84.05")}), True)
    assert matcher.decide(offer)["candidates"][0]["title_id"] == "a"
    c.titles["c"] = RegisterBuilding("c", "101동", address, frozenset({Decimal("84")}), True)
    assert matcher.decide(offer)["candidates"][0]["area"] == "AMBIGUOUS_BUILDING"


def test_recovered_single_address_and_conflict_publication():
    from scripts.official_listings.daily_review import exact_address_link

    c = OfficialComplex("1", "삼부", addresses={ADDRESS}, districts={"50110-12200"},
                        complete_areas=True)
    row = dict(address_keys=[], normalized_name="삼부", raw_title="삼부", building=None,
               exclusive_area_m2="84", reason="NO_EXACT_ADDRESS", status="REVIEW", candidates=[])
    fields = {"소재지": ["제주시 노형동 노형동123-4"]}
    matcher = OfficialListingMatcher([c])
    link = exact_address_link(row, "제주시 노형동", fields, matcher, CODES)
    assert link[0] == "official-address-register-conflict-v1"
    assert link[2] == [ADDRESS]
    c.areas.add(Decimal("84"))
    assert exact_address_link(row, "제주시 노형동", fields, matcher, CODES)[0] == "official-single-address-v1"
    assert exact_address_link(dict(row, reason="SOURCE_FIELDS_CONFLICT"), None, fields, matcher, CODES)[0] == "official-address-source-conflict-v1"
    assert exact_address_link(row, "제주시 노형동", {}, matcher, CODES) is None
    other = OfficialComplex("2", "다른단지", addresses={ADDRESS})
    assert exact_address_link(row, None, fields, OfficialListingMatcher([c, other]), CODES) is None
