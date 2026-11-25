"""Select cases without holdout data, then check independent address and transaction observations."""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import re

from scripts.identity.complex_identity_inputs import complex_name, read_json
from scripts.identity.complex_r5_experiment import CONFIRMED, dong_key, normalized_road, promoted

PHASE = re.compile(r"(?:제)?\d+(?:차|단지)$")
SAMPLE_SALT = "jeju-r5-heldout-v1"


def risk_sample(details, excluded):
    by_lot = defaultdict(list)
    by_phase = defaultdict(list)
    for row in details.values():
        if row["parcel"]:
            by_lot[row["parcel"]].append(row)
            name = complex_name(row["name"])
            if PHASE.search(name):
                by_phase[row["parcel"][:11], PHASE.sub("", name)].append(row)
    risk = defaultdict(dict)
    for rows in by_lot.values():
        if len(rows) > 1:
            for row in rows:
                risk[row["source_id"]]["동일 지번"] = [r["source_id"] for r in rows if r is not row]
    for rows in by_phase.values():
        if len(rows) > 1:
            for row in rows:
                risk[row["source_id"]]["인접 차수"] = [
                    r["source_id"] for r in rows if r is not row
                    and abs(int(r["parcel"][14:18]) - int(row["parcel"][14:18])) <= 5
                ]
                if not risk[row["source_id"]]["인접 차수"]:
                    del risk[row["source_id"]]["인접 차수"]
    for row in details.values():
        same_lot_official = sorted({c["official_id"] for c in row["candidates"]
                                    if c["official_parcel"] == row["parcel"]})
        if len(same_lot_official) > 1:
            risk[row["source_id"]]["동일 지번 공식 ID"] = same_lot_official
        if {"아파트", "비주거"} <= row["unit_use_counts"].keys():
            risk[row["source_id"]]["주거·비주거 혼합"] = []

    available = [r for r in details.values() if r["source_id"] not in excluded and r["parcel"]]
    ordered = sorted(available, key=lambda r: sha256(f"{SAMPLE_SALT}:{r['source_id']}".encode()).hexdigest())
    selected = {r["source_id"]: "신규 L1" for r in ordered if promoted(r)}
    held = [r for r in ordered if r["trial_levels"]["L1"]["status"] != CONFIRMED]
    for stratum in ("인접 차수", "동일 지번", "주거·비주거 혼합", "R5 위치 보류", "그 밖의 보류"):
        pool = [r for r in held if r["source_id"] not in selected and (
            stratum in risk[r["source_id"]] or stratum == "동일 지번" and "동일 지번 공식 ID" in risk[r["source_id"]]
            or stratum == "R5 위치 보류" and r["v1_location_failure"]
            or stratum == "그 밖의 보류" and not r["v1_location_failure"])]
        selected.update((r["source_id"], stratum) for r in pool[:3])
    return selected, risk


def molit_by_parcel(path):
    transactions = defaultdict(list)
    for entry in read_json(path):
        lot = re.fullmatch(r"(\d+)(?:-(\d+))?", entry["jibun"] or "")
        code = entry["umd_cd"]
        # MOLIT 1 is ordinary land and 2 is mountain. Blank land codes
        # provide insufficient parcel evidence for this independent check.
        if lot and code and entry["land_cd"] in {"1", "2"}:
            main, sub = lot.groups()
            key = f"50110-{code.zfill(5)}-{int(entry['land_cd']) - 1}-{int(main):04}-{int(sub or 0):04}"
            transactions[key].append(entry)
    return transactions


def validate_sample(row, risk, juso, transactions, public_prices):
    credible = [c for c in row["candidates"] if c["credible"]]
    reviewed = next((c for c in credible if c["official_id"] == row["trial_official_id"]),
                    credible[0] if len(credible) == 1 else None)
    names = {complex_name(row["name"])}
    if reviewed:
        names.update(complex_name(n) for n in reviewed["official_name_keys"])
    titles = [t for t in row["titles"] if t["counts"].get("아파트")]
    address = []
    title_matches = defaultdict(list)
    for title in titles:
        road = normalized_road(title["road"])
        lots = {title["parcel"], *title["attached"]}
        facts = [f for lot in sorted(lots) for f in juso[lot] if f["road"]]
        exact = [f for f in facts if normalized_road(f["road"]) == road]
        address.append({"title_id": title["title_id"], "road": title["road"], "exact": exact,
                        "other_roads": sorted({f["road"] for f in facts} - {f["road"] for f in exact})})
        aliases = {dong_key(title["dong"] or title["name"], names)} - {""}
        areas = {Decimal(area) for area, _ in title["private_area_distribution"]}
        for lot in sorted(lots):
            for entry in transactions[lot]:
                if not entry["apt_seq"] or complex_name(entry["apt_name"]) not in names:
                    continue
                listed_road = ""
                if entry["road_nm"] and (entry["road_main"] or "").isdigit() and int(entry["road_main"]):
                    listed_road = f"{entry['road_nm']} {int(entry['road_main'])}"
                    if (entry["road_sub"] or "").isdigit() and int(entry["road_sub"]):
                        listed_road += f"-{int(entry['road_sub'])}"
                if road and listed_road and road != normalized_road(listed_road):
                    continue
                if entry["dong"] and aliases and dong_key(entry["dong"], names) not in aliases:
                    continue
                if entry["build_year"] and not title["approval"].startswith(str(entry["build_year"])):
                    continue
                if Decimal(entry["area"]) in areas:
                    title_matches[title["title_id"]].append(entry)

    parcels = {row["parcel"], *(t["parcel"] for t in titles), *(lot for t in titles for lot in t["attached"])}
    distinct = {}
    collected = [e for lot in sorted(parcels) for e in transactions[lot] if e["apt_seq"]]
    for entry in collected:
        distinct.setdefault(entry["apt_seq"], set()).add(entry["apt_name"])
    sequences = {e["apt_seq"] for entries in title_matches.values() for e in entries}
    competitors = {seq: sorted(alias) for seq, alias in distinct.items() if seq not in sequences}
    sales_check = [{
        "title_id": t["title_id"], "matching_count": len(title_matches[t["title_id"]]),
        "dong_observed": any(e["dong"] for e in title_matches[t["title_id"]]),
        "examples": sorted(title_matches[t["title_id"]], key=lambda e: (bool(e["dong"]), e["contract_date"]),
                           reverse=True)[:3],
    } for t in titles]
    complete_address = bool(address) and all(item["exact"] for item in address)
    complete_sales = (bool(sales_check) and len(sequences) == 1 and all(
        item["matching_count"] and (len(titles) == 1 or item["dong_observed"]) for item in sales_check))
    same_name_competitors = any(complex_name(name) in names for listing in competitors.values() for name in listing)
    composition = price_composition(titles, reviewed, parcels, names, public_prices)
    alternatives = {}
    if "동일 지번 공식 ID" in risk:
        for candidate in row["candidates"]:
            if candidate["official_id"] not in risk["동일 지번 공식 ID"]:
                continue
            alt_names = {complex_name(n) for n in candidate["official_name_keys"]}
            alternatives[candidate["official_id"]] = {
                "names": sorted(alt_names), "road": candidate["official"]["도로명주소"],
                "reb_households": candidate["official"]["세대수"],
                "composition": price_composition(titles, candidate, parcels, alt_names, public_prices),
                "molit_ids": sorted({e["apt_seq"] for e in collected if complex_name(e["apt_name"]) in alt_names}),
            }
    if (len(sequences) > 1 or same_name_competitors or composition["result"] == "COMPETING_PRICE_COMPLEX"
            or (len(alternatives) > 1 and len(competitors) > 1)):
        result = "POTENTIAL_MERGE"
    elif complete_address and complete_sales and composition["result"] == "MATCH":
        result = "CORROBORATED"
    elif complete_address or any(item["matching_count"] for item in sales_check) or composition["result"] == "MATCH":
        result = "PARTIAL"
    else:
        result = "INSUFFICIENT"
    return {"source_id": row["source_id"], "risk": risk, "result": result, "address": address, "sale_checks": sales_check,
            "mois_complete": complete_address, "molit_complete": complete_sales, "molit_ids": sorted(sequences),
            "neighbor_molit_ids": competitors, "official_composition": composition,
            "official_alternatives": alternatives,
            "official_id": reviewed["official_id"] if reviewed else None}


def price_composition(titles, reviewed, parcels, names, public_prices):
    # Price publication and REB can share upstream data. This cross-check
    # corroborates the roster, and is reported separately from MOIS and MOLIT.
    docs = [p for lot in sorted(parcels) for p in public_prices.get(lot, ())
            if complex_name(p["name"]) in names]
    codes = sorted({p["complex_code"] for p in docs})
    title_ids = {t["title_id"] for t in titles}
    packages = Counter(p["unit_id"] for p in docs if p["unit_id"])
    public_members = {p["unit_id"] for p in docs if p["unit_id"]}
    register_members = {pk for t in titles for pk in t.get("apartment_unit_ids", ())}
    matched = len(register_members & public_members)
    expected = reviewed["official"]["세대수"] if reviewed else ""
    if len(codes) > 1:
        result = "COMPETING_PRICE_COMPLEX"
    elif not docs:
        result = "MISSING"
    elif (expected.isdigit() and len(docs) == int(expected) == len(register_members) == matched
          and not any(n > 1 for n in packages.values()) and title_ids):
        result = "MATCH"
    else:
        result = "SCOPE_UNVERIFIED"
    return {"result": result, "complex_codes": codes, "price_rows": len(docs), "register_members_matched": matched,
            "register_members": len(register_members), "reb_households": expected,
            "title_matches": {t["title_id"]: len(set(t["apartment_unit_ids"]) & public_members) for t in titles},
            "dong_names": sorted({p["dong"] for p in docs if p["dong"]}),
            "source_rows": [p["row"] for p in docs[:5]]}


def validate_holdout(details, compositions, juso, molit, prices, excluded):
    excluded = excluded | {idx for idx, row in details.items() if row["name"] == "회성푸르니5차"}
    picked, risks = risk_sample(details, excluded)
    transactions = molit_by_parcel(molit)
    prices = read_json(prices)["parcels"]
    output = []
    for idx, stratum in picked.items():
        row = details[idx]
        ids_by_title = defaultdict(list)
        for pk, unit in compositions[idx].items():
            if unit["use"] == "아파트":
                ids_by_title[unit["title_id"]].append(pk)
        sample = {**row, "titles": [{**t, "apartment_unit_ids": ids_by_title[t["title_id"]]} for t in row["titles"]]}
        output.append({"stratum": stratum, **validate_sample(sample, risks[idx], juso, transactions, prices)})
    return {"selection_salt": SAMPLE_SALT, "excluded_ids": sorted(excluded), "samples": output}


def extract_public_prices(archive, target):
    import csv
    import json
    from zipfile import ZipFile

    from scripts.identity.complex_register_bulk import digest_file

    checksum = sha256()
    rows = defaultdict(list)
    with ZipFile(archive) as zipped:
        info = max(zipped.infolist(), key=lambda item: item.file_size)
        with zipped.open(info) as stream:
            header = stream.readline()
            checksum.update(header)
            columns = next(csv.reader([header.decode("utf-8-sig")]))
            for line, raw in enumerate(stream, 2):
                checksum.update(raw)
                if b'","50110' not in raw or not raw.split(b'","', 3)[2].startswith(b"50110"):
                    continue
                row = dict(zip(columns, next(csv.reader([raw.decode("utf-8")]))))
                code = row["법정동코드"]
                if not code.startswith("50110") or row["특수지코드"] not in {"0", "1"}:
                    continue
                if not all(row[field].isdigit() for field in ("본번", "부번")):
                    continue
                lot = f"{code[:5]}-{code[5:]}-{row['특수지코드']}-{int(row['본번']):04}-{int(row['부번']):04}"
                rows[lot].append({"row": line, "name": row["단지명"], "dong": row["동명"],
                                  "complex_code": row["단지코드"], "unit_id": row["건축물대장PK"],
                                  "road": row["도로명주소"], "area": row["전용면적"]})
    expected = "bbdfe3e103aa1c439f987f8b2e63b52f43e14e328cb4d4aa62daecf11bdd27da"
    if checksum.hexdigest() != expected or line != 15_851_337 or not rows:
        raise ValueError("Published price data row count or SHA-256 mismatch")
    document = {"source": "https://www.data.go.kr/data/3073746/fileData.do",
                "nationwide_csv_sha256": expected, "archive_sha256": digest_file(archive),
                "date": "2026-01-01", "city_row_count": sum(map(len, rows.values())), "parcels": rows}
    target.write_text(json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    print(f"{document['city_row_count']:,} Jeju City price records")


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Extract the published Jeju City housing price roster for R5 holdout")
    parser.add_argument("--price-archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    extract_public_prices(args.price_archive, args.out)
