"""Replay a complete Jeju listing day against public complex data using a read-only DB connection."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import re
import unicodedata

from backend.app.db import connection
from backend.app.domain.official_listing_match import (
    AREA_TOLERANCE, POLICY, OfferClues, OfficialComplex, RegisterBuilding, OfficialListingMatcher, building_key,
)
from collectors.kcr_parsers import listing_complex_name, parse_listing_match_fields
from scripts.identity.complex_identity_addresses import legal_codes, lot_key
from scripts.identity.complex_identity_inputs import csv_rows, read_json
from scripts.identity.complex_register_bulk import digest_file
from scripts.identity.complex_identity_v2 import REB_NAMES, write_json
from scripts.official_listings.official_listing_review import write_review


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "artifacts/complex-boundary-20261122/raw"
RELATIONSHIPS = ROOT / "artifacts/complex-identity-v2-20261122/decisions.json"
ROAD = re.compile(r"^(?:제주특별자치도 |제주도 |제주 )?(?:제주시 )?"
                  r"((?:[가-힣]+[읍면] )?[가-힣0-9·]+(?:로|길)) (\d{1,5})(?:-(\d{1,5}))?(?= |\(|$)")
JEJU = re.compile(r"^(?:제주특별자치도 |제주도 |제주 )?제주시 ")
AREA = re.compile(r"^(\d+(?:\.\d+)?)\s*m2(?=$|\s|\()")
DETAIL_URL = "https://land.jejukcr.com/offer/"


def clean(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").split())


def parse_address(value, codes, *, require_city):
    value = clean(value)
    city = JEJU.match(value)
    if require_city and not city:
        return None, None
    lot = lot_key(value, codes)
    if lot:
        return "lot:" + lot, lot[:11]
    road = ROAD.match(value)
    if road:
        name, main, sub = road.groups()
        if int(main):
            return f"road:{name} {int(main)}-{int(sub or 0)}", None
    if city:
        tail = value[city.end():]
        components = tail.split()[:2]
        for size in range(len(components), 0, -1):
            district = " ".join(components[:size])
            if district in codes:
                code = codes[district][0]
                return None, f"{code[:5]}-{code[5:]}"
    return None, None


def recover_address(value, codes):
    """Normalize a complete Jeju address after repeated locality or missing spaces."""
    value = clean(value)
    city = JEJU.match(value)
    if not city:
        return None, None
    tail = value[city.end():].replace("외도1동", "외도일동")
    tail = re.sub(r"^([^ ]+(?:동|읍|면)) (?:제주시 )?\1", r"\1", tail)
    lot = re.match(r"^([가-힣]+(?: [가-힣0-9]+리)?)\s*(산\s*)?(\d{1,4})(?:-(\d{1,4}))?(?=\s|번지|$)", tail)
    if lot and lot[1] in codes and int(lot[3]):
        code = codes[lot[1]][0]
        district = f"{code[:5]}-{code[5:]}"
        return f"lot:{district}-{int(bool(lot[2]))}-{int(lot[3]):04}-{int(lot[4] or 0):04}", district
    road = re.fullmatch(r"([^ ]+동) ([가-힣0-9·]+(?:로|길)(?:\s*\d+길)?)\s*(\d+)(?:-(\d+))?(?:\s.*)?", tail)
    if road and road[1] in codes and int(road[3]):
        code = codes[road[1]][0]
        return f"road:{road[2].replace(' ', '')} {int(road[3])}-{int(road[4] or 0)}", f"{code[:5]}-{code[5:]}"
    return parse_address(value, codes, require_city=True)


def detail_clues(body, row, codes):
    fields = row.get("match_fields")
    if fields is None:
        fields = parse_listing_match_fields(body) if body else {}
    addresses = set()
    districts = set()
    for label in ("소재지", "도로명주소", "지번주소"):
        for value in fields.get(label, ()):
            address, district = parse_address(value, codes, require_city=True)
            if address:
                addresses.add(address)
            if district:
                districts.add(district)
    buildings = {building_key(v) for v in fields.get("해당동", ())} - {""}
    detail_areas = {Decimal(m[1]) for value in fields.get("전용면적", ()) if (m := AREA.match(value)) and Decimal(m[1]) > 0}
    observed_area = row["exclusive_area_m2"] if row["area_status"] == "VERIFIED" else None
    areas = detail_areas | ({observed_area} if observed_area is not None else set())
    conflict = (len(districts) > 1 or len(buildings) > 1 or
                bool(areas and max(areas) - min(areas) > AREA_TOLERANCE))
    detail_names = {listing_complex_name(name) for label in ("아파트명", "단지명")
                    for name in fields.get(label, ())} - {None}
    name = next(iter(detail_names)) if len(detail_names) == 1 else listing_complex_name(row["name"])
    return OfferClues(name, frozenset(addresses), next(iter(districts)) if len(districts) == 1 else None,
                      next(iter(buildings)) if len(buildings) == 1 else None,
                      min(detail_areas) if detail_areas else observed_area, conflict, row["name"])


def add_address(complex_, address, district=None):
    if address:
        complex_.addresses.add(address)
    if district:
        complex_.districts.add(district)


def load_catalog(raw, cases, codes):
    catalog = {}
    for _, basic in csv_rows(raw / "public-15106861.download"):
        oid = basic["단지고유번호"]
        if not oid.startswith("50110"):
            continue
        names = [basic[key] for key in REB_NAMES if basic[key]]
        display = basic["단지명_공시가격"] or next(iter(names), "")
        complex_ = catalog.setdefault(oid, OfficialComplex(oid, display))
        if not complex_.display_name and display:
            complex_.display_name = display
        complex_.aliases.update(names)
        add_address(complex_, *parse_address(basic["주소"], codes, require_city=True))
        add_address(complex_, *parse_address(basic["도로명주소"], codes, require_city=False))
    for _, row in csv_rows(raw / "public-15106866.download"):
        if (complex_ := catalog.get(row["단지고유번호"])) is not None:
            complex_.buildings.update(building_key(row[key]) for key in
                                      ("동명_공시가격", "동명_건축물대장", "동명_도로명주소"))
            complex_.buildings.discard("")

    for case in cases:
        for candidate in case["candidates"]:
            complex_ = catalog.get(candidate["id"])
            if complex_ is None or not candidate["official_scope"]:
                continue
            # Only official rosters with verified coverage can extend address and area evidence.
            title_ids = {title for roster in candidate["rosters"].values() for title in roster["matched_title_ids"]}
            titles = [case["titles"][key] for key in sorted(title_ids)]
            for title in titles:
                for parcel in {title["parcel"], *title["attached"]} - {None, ""}:
                    add_address(complex_, "lot:" + parcel, parcel[:11])
                add_address(complex_, *parse_address(title["road"], codes, require_city=False))
                if title["name"]:
                    complex_.aliases.add(title["name"])
                if label := building_key(title["dong"]):
                    complex_.buildings.add(label)
                    addresses = {"lot:" + p for p in [title["parcel"], *title["attached"]] if p}
                    road, _ = parse_address(title["road"], codes, require_city=False)
                    if road:
                        addresses.add(road)
                    distribution = title["private_area_distribution"]
                    households = title["register_households"]
                    complex_.titles[title["title_id"]] = RegisterBuilding(
                        title["title_id"], label, frozenset(addresses),
                        frozenset(Decimal(a) for a, n in distribution if n > 0),
                        bool(households and sum(n for _, n in distribution) == households),
                    )
                complex_.areas.update(Decimal(area) for area, _ in title["private_area_distribution"])
            if titles and all(building_key(title["dong"]) for title in titles):
                complex_.complete_buildings = True
            if titles and all(title["private_area_distribution"] for title in titles):
                complex_.complete_areas = True
    return list(catalog.values())


def observations(conn, run_id):
    return conn.execute("""
        WITH offers AS MATERIALIZED (
            SELECT o.listing_id, l.source_offer_id, o.source_complex_id, o.observed_at,
                   o.exclusive_area_m2, o.effective_area_status AS area_status, o.raw_payload_id,
                   p.raw_json->>'raw_title' AS name
            FROM v2.listing_price_area o
            JOIN v2.listing l ON l.id=o.listing_id
            LEFT JOIN v2.source_payload p ON p.id=o.raw_payload_id
            WHERE o.run_id=%s AND l.provider='KCR'
        ), details AS (
            SELECT DISTINCT ON (o.listing_id) o.listing_id, p.id, p.sha256, p.fetched_at,
                   CASE WHEN NOT (p.raw_json ? 'listing_match_fields') THEN p.raw_body END AS raw_body,
                   p.raw_json->'listing_match_fields' AS match_fields,
                   p.raw_json->>'detail_fetch_status' AS detail_status
            FROM offers o
            JOIN v2.source_payload p ON p.source_uri=%s || o.source_offer_id
            WHERE p.provider='KCR' AND p.content_type='text/html'
              AND p.fetched_at<=o.observed_at AND p.stored_at<=o.observed_at
              AND p.raw_json->>'kcr_offer_idx'=o.source_offer_id
              AND p.raw_json->>'detail_fetch_status' IN
                    ('FETCHED_WITH_COMPLEX','FETCHED_WITHOUT_COMPLEX','IDENTITY_CONFLICT')
            ORDER BY o.listing_id, p.fetched_at DESC, p.id DESC
        )
        SELECT o.*, d.id AS detail_id, d.sha256 AS detail_sha256, d.fetched_at AS detail_fetched_at,
               d.raw_body, d.match_fields, d.detail_status
        FROM offers o LEFT JOIN details d USING (listing_id)
        ORDER BY o.listing_id
    """, (run_id, DETAIL_URL))


def compare(conn, day, matcher, codes, reference):
    run = conn.execute("""
        SELECT day, run_id FROM v2.daily_complete_list_run WHERE (%s::date IS NULL OR day=%s)
        ORDER BY day DESC LIMIT 1
    """, (day, day)).fetchone()
    if run is None:
        raise ValueError("선택한 날짜에 완전 수집 기록이 없습니다.")
    counts = Counter(agrees_with_reference=0, differs_from_reference=0,
                     without_reference=0, matched_without_source_complex=0)
    statuses = Counter()
    reasons = Counter()
    results = []
    for row in observations(conn, run["run_id"]):
        clues = detail_clues(row["raw_body"], row, codes)
        if row["detail_status"] == "IDENTITY_CONFLICT" or row["area_status"] in ("CARD_AREA_CONFLICT", "DETAIL_AREA_CONFLICT"):
            clues = replace(clues, conflict=True)
        decision = matcher.decide(clues)
        expected = reference.get(row["source_complex_id"])
        counts["observations"] += 1
        counts["detail"] += bool(row["detail_id"])
        counts["exact_address"] += bool(clues.addresses)
        counts["known_district"] += bool(clues.district)
        counts["exclusive_area"] += clues.exclusive_area is not None
        counts["unique_reference"] += expected is not None
        statuses[decision["status"]] += 1
        reasons[decision["reason"]] += 1
        if decision["official_id"]:
            outcome = "without_reference" if expected is None else (
                "agrees_with_reference" if decision["official_id"] == expected else "differs_from_reference")
            counts[outcome] += 1
            counts["matched_without_source_complex"] += not row["source_complex_id"]
        official = matcher.complexes.get(decision["official_id"])
        results.append(dict(offer_id=row["source_offer_id"], observation_payload_id=row["raw_payload_id"],
                            raw_title=row["name"], normalized_name=clues.name,
                            official_name=official.display_name if official else None,
                            detail_payload_id=row["detail_id"], detail_sha256=row["detail_sha256"],
                            detail_fetched_at=row["detail_fetched_at"].isoformat() if row["detail_fetched_at"] else None,
                            address_keys=sorted(clues.addresses), building=clues.building,
                            exclusive_area_m2=str(clues.exclusive_area) if clues.exclusive_area is not None else None,
                            reference_official_id=expected, **decision))
    return dict(day=run["day"].isoformat(), run_id=run["run_id"], counts=dict(counts),
                statuses=dict(statuses), reasons=dict(reasons)), results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    paths = [RAW / name for name in ("public-15063424.download", "public-15106861.download",
                                     "public-15106866.download")] + [RELATIONSHIPS]
    codes = legal_codes(RAW)
    cases = read_json(RELATIONSHIPS)["cases"]
    catalog = load_catalog(RAW, cases, codes)
    reference = {c["id"]: c["v2"]["proposed_official_id"] for c in cases
                 if c["v2"]["identity"] == "CONFIRMED" and c["v2"]["relationship"] == "1:1"}
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL statement_timeout = '60s'")
        summary, results = compare(conn, args.day, OfficialListingMatcher(catalog), codes, reference)
    summary.update(policy=POLICY, catalog_count=len(catalog),
                   input_sha256={p.name: digest_file(p) for p in paths})
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "decisions.json", results)
    write_json(args.out / "summary.json", summary)
    write_review(args.out, results, summary, csv_rows(RAW / "public-15106861.download"))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
