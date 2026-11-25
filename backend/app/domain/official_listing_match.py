"""Deterministic, price-independent assignment of an offer to an official complex."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
import re
import unicodedata


POLICY = "official-listing-match-v4"
AREA_TOLERANCE = Decimal("0.05")
BUILDING_SUFFIX = re.compile(r"(?:\s+\d{1,4}동|\s*\(\d{1,4}동\))$")


def name_key(value: str | None, *, listing_title: bool = False) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold().strip()
    if listing_title:
        value = BUILDING_SUFFIX.sub("", value)
    return (re.sub(r"[^0-9a-z가-힣]", "", value).removesuffix("아파트")
            .replace("e편한세상", "이편한세상").replace("s클래스", "에스클래스"))


def building_key(value: str | None) -> str:
    value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "").casefold())
    return value if re.fullmatch(r"(?:\d{1,4}|[a-z가-힣])동", value) else ""


def name_tokens(key: str) -> set[str]:
    return {key[i:i+2] for i in range(len(key) - 1)} | set(re.findall(r"\d+(?:차|단지)", key))


def name_similarity(left: str, right: str) -> int:
    if left and left == right:
        return 100
    a, b = name_tokens(left), name_tokens(right)
    return 200 * len(a & b) // (len(a) + len(b)) if a and b else 0


@dataclass(frozen=True)
class RegisterBuilding:
    title_id: str
    dong: str
    addresses: frozenset[str]
    areas: frozenset[Decimal]
    complete: bool


@dataclass
class OfficialComplex:
    official_id: str
    display_name: str
    aliases: set[str] = field(default_factory=set)
    addresses: set[str] = field(default_factory=set)
    districts: set[str] = field(default_factory=set)
    buildings: set[str] = field(default_factory=set)
    areas: set[Decimal] = field(default_factory=set)
    complete_buildings: bool = False
    complete_areas: bool = False
    titles: dict[str, RegisterBuilding] = field(default_factory=dict)


@dataclass(frozen=True)
class OfferClues:
    name: str | None
    addresses: frozenset[str] = frozenset()
    district: str | None = None
    building: str | None = None
    exclusive_area: Decimal | None = None
    conflict: bool = False
    original_name: str | None = None


class OfficialListingMatcher:
    def __init__(self, complexes: list[OfficialComplex]):
        self.complexes = {c.official_id: c for c in complexes}
        self.names = {}
        self.by_name = defaultdict(set)
        self.by_address = defaultdict(set)
        self.by_district = defaultdict(set)
        for c in complexes:
            oid = c.official_id
            keys = {name_key(n) for n in c.aliases | {c.display_name}} - {""}
            self.names[oid] = keys
            for key in keys:
                self.by_name[key].add(oid)
            for addr in c.addresses:
                self.by_address[addr].add(oid)
            for district in c.districts:
                self.by_district[district].add(oid)

    def decide(self, offer: OfferClues) -> dict:
        def result(status, reason, candidates=(), official_id=None):
            return dict(status=status, reason=reason, official_id=official_id, candidates=list(candidates))

        if offer.conflict:
            return result("HELD", "SOURCE_FIELDS_CONFLICT")
        address_groups = [self.by_address.get(a, set()) for a in sorted(offer.addresses)]
        candidates = set.intersection(*address_groups) if address_groups else set()
        if address_groups and not candidates:
            reason = "ADDRESS_CONFLICT" if all(address_groups) else "ADDRESS_NOT_IN_CATALOG"
            return result("HELD", reason)

        name = name_key(offer.name, listing_title=True)
        observed_names = {name, name_key(offer.original_name, listing_title=True)} - {""}
        building = building_key(offer.building)
        if not address_groups:
            candidates = (self.by_district.get(offer.district, set()) if offer.district else
                          set().union(*(self.by_name.get(key, set()) for key in observed_names)))
        scored = []
        for oid in candidates:
            c = self.complexes[oid]
            similarity = max((name_similarity(observed, alias) for observed in observed_names
                              for alias in self.names[oid]), default=0)
            if not address_groups and similarity < 50:
                continue
            dong = "MATCH" if building and building in c.buildings else (
                "CONFLICT" if building and c.complete_buildings else "UNKNOWN")
            exact_area = offer.exclusive_area is not None and any(
                abs(area - offer.exclusive_area) <= AREA_TOLERANCE for area in c.areas)
            area = "MATCH" if exact_area else (
                "CONFLICT" if offer.exclusive_area is not None and c.complete_areas else "UNKNOWN")
            title_id = None
            matched_areas = []
            if building and offer.exclusive_area is not None and address_groups and c.titles:
                titles = [t for t in c.titles.values() if t.dong == building
                          and offer.addresses.issubset(t.addresses)]
                if len(titles) == 1:
                    title = titles[0]
                    hits = sorted(a for a in title.areas if abs(a - offer.exclusive_area) <= AREA_TOLERANCE)
                    title_id = title.title_id
                    if hits:
                        area, matched_areas = "MATCH", [str(a) for a in hits]
                    else:
                        area = "CONFLICT" if title.complete else "UNVERIFIED_BUILDING_AREA"
                else:
                    area = "AMBIGUOUS_BUILDING" if titles else "NO_BUILDING_EVIDENCE"
            scored.append(dict(official_id=oid, name_similarity=similarity, building=dong, area=area,
                               title_id=title_id, matched_areas=matched_areas))
        scored.sort(key=lambda c: (-c["name_similarity"], c["official_id"]))
        if not scored:
            return result("HELD", "INSUFFICIENT_EVIDENCE")
        if not address_groups:
            return result("REVIEW", "NO_EXACT_ADDRESS", scored)
        viable = [c for c in scored if c["building"] != "CONFLICT" and c["area"] in ("MATCH", "UNKNOWN")]
        if not viable:
            return result("HELD", "REGISTER_CONFLICT" if all(c["area"] == "CONFLICT" or c["building"] == "CONFLICT" for c in scored) else "BUILDING_EVIDENCE_INCOMPLETE", scored)
        if len(scored) == 1 and scored[0]["matched_areas"]:
            return result("MATCHED", "ADDRESS_BUILDING_AND_AREA", scored, scored[0]["official_id"])
        if len(viable) == 1 and viable[0]["name_similarity"] == 100:
            best = viable[0]
            # At a shared address, only a positive dong match can resolve a tie.
            if len(scored) == 1 or (best["matched_areas"] and all(
                c["building"] == "CONFLICT" for c in scored if c is not best
            )):
                reason = "ADDRESS_AND_NAME" if len(scored) == 1 else "ADDRESS_NAME_AND_BUILDING"
                return result("MATCHED", reason, scored, best["official_id"])
        return result("REVIEW", "ADDRESS_CANDIDATES_REQUIRE_REVIEW", scored)
