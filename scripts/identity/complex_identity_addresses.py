"""Verify a stated Jeju parcel against exact public address records."""
from __future__ import annotations

from collections import defaultdict
import re
from zipfile import ZipFile

from bs4 import BeautifulSoup

from scripts.identity.complex_identity_inputs import csv_rows, read_json, road_name
from scripts.identity.complex_identity_snapshot import digest
from scripts.identity.molit_mapping_candidates import normalize_name

LOT = re.compile(r"^(?:제주 |제주도 |제주특별자치도 )?제주시\s+"
                 r"([가-힣]+(?:\s+[가-힣]+리)?)\s+(산\s*)?(\d{1,4})(?:-(\d{1,4}))?(?=\s|번지|$)")
ROAD = re.compile(r"^(?:제주 |제주도 |제주특별자치도 )?제주시\s+(?:[가-힣]+[읍면]\s+)?"
                  r"[^\s]+(?:대로|로|길)\s+\d+(?:-\d+)?(?:\s+\([^()]+\))?$")


def legal_codes(raw):
    return {" ".join(filter(None, (r["읍면동명"], r["리명"]))): (r["법정동코드"], line)
            for line, r in csv_rows(raw / "public-15063424.download", "utf-8-sig")
            if r["시도명"] == "제주특별자치도" and r["시군구명"] == "제주시"
            and r["읍면동명"] and not r.get("삭제일자")}


def lot_key(address, codes):
    match = LOT.match((address or "").strip())
    if not match:
        return None
    dong, mountain, main, sub = match.groups()
    dong = " ".join(dong.split())
    if dong not in codes or int(main) == 0:
        return None
    code = codes[dong][0]
    return f"{code[:5]}-{code[5:]}-{int(bool(mountain))}-{int(main):04}-{int(sub or 0):04}"


def juso_records(directory):
    from scripts.identity.complex_register_bulk import digest_file

    archive = directory / "building.zip"
    meta = directory / "building.source.json"
    if not (archive.is_file() and meta.is_file()):
        return
    source = read_json(meta)
    if digest_file(archive) != source["sha256"]:
        raise ValueError("Juso archive SHA-256 mismatch")
    with ZipFile(archive) as zipped:
        for member, width in (("build_jeju.txt", 31), ("jibun_jeju.txt", 14)):
            with zipped.open(member) as rows:
                for line, raw in enumerate(rows, 1):
                    fields = raw.decode("cp949").rstrip("\r\n").split("|")
                    code, _, city, dong, ri, mountain, main, sub = fields[:8]
                    if city != "제주시":
                        continue
                    if len(fields) != width or not code.startswith("50110") or mountain not in {"0", "1"}:
                        raise ValueError(f"Unexpected Juso row format at {member}:{line}")
                    if int(main) == 0:
                        continue
                    parcel = f"{code[:5]}-{code[5:]}-{mountain}-{int(main):04}-{int(sub):04}"
                    address = " ".join(filter(None, (city, dong, ri, "산" if mountain == "1" else "",
                                                       f"{main}-{sub}" if int(sub) else main)))
                    road = ""
                    names = ()
                    if member == "build_jeju.txt":
                        road = " ".join(filter(None, (dong if dong.endswith(("읍", "면")) else "",
                                                      fields[9], fields[11] + ("-" + fields[12] if fields[12] != "0" else ""))))
                        names = tuple(filter(None, (fields[13], fields[25])))
                    yield dict(provider="MOIS_JUSO", dataset="expansion", file="juso/building.zip",
                               sha256=source["sha256"], member=member, row=line, lot=address,
                               road=road, parcel=parcel, names=names)


def verify_addresses(previous, baseline, capture, out):
    raw = capture / "raw"
    codes = legal_codes(raw)
    official_by_lot, official_by_road = defaultdict(list), defaultdict(list)
    reb_by_name = defaultdict(list)
    for filename, provider, lot_field in (
        ("public-15106861.download", "REB", "주소"),
        ("public-15127459.download", "JEJU_CITY", "지번주소"),
    ):
        path = raw / filename
        sha = digest(path.read_bytes())
        for line, row in csv_rows(path):
            if provider == "REB" and not row["단지고유번호"].startswith("50110"):
                continue
            lot = lot_key(row[lot_field], codes)
            if not lot:
                continue
            road = road_name(row["도로명주소"])
            fact = dict(provider=provider, file=f"raw/{filename}", sha256=sha, row=line,
                        lot=row[lot_field], road=row["도로명주소"], parcel=lot)
            official_by_lot[lot].append(fact)
            if provider == "REB":
                for name in {normalize_name(row[key]) for key in
                             ("단지명_공시가격", "단지명_건축물대장", "단지명_도로명주소")} - {""}:
                    reb_by_name[name].append({**fact, "official_id": row["단지고유번호"]})
            if road:
                official_by_road[road].append(fact)

    legal_path = raw / "public-15063424.download"
    legal_sha = digest(legal_path.read_bytes())
    code_lines = {code: line for code, line in codes.values()}
    profiles = defaultdict(list)
    for profile in baseline["profiles"]:
        if profile["claim"]["state"] == "VERIFIED":
            profiles[profile["source_complex_id"]].append(profile)

    unresolved = [row for row in previous["run"]["results"]
                  if row["levels"]["L1"]["reason"] == "LEGAL_PARCEL_MISSING"]
    recorded = {p["claim"]["fields"]["representative_address"] for row in unresolved
                for p in profiles[row["source_id"]]}
    live_files = {row["source_id"]: out / "kcr" / f"{row['source_id']}.json" for row in unresolved}
    live_reads = {idx: read_json(path) if path.is_file() else {"status": "NOT_ATTEMPTED"}
                  for idx, path in live_files.items()}
    recorded.update(doc.get("claim", {}).get("fields", {}).get("representative_address")
                    for doc in live_reads.values())
    lot_hints = {lot_key(a, codes) for a in recorded if a} - {None}
    road_hints = {road_name(a) for a in recorded if a and ROAD.fullmatch(a)}
    name_hints = {normalize_name(row["name"]): row["source_id"] for row in unresolved}
    leads = defaultdict(list)
    for fact in juso_records(out / "juso"):
        if fact["parcel"] in lot_hints:
            official_by_lot[fact["parcel"]].append(fact)
        road = road_name(fact["road"])
        if road in road_hints:
            official_by_road[road].append(fact)
        for name in {normalize_name(name) for name in fact["names"]} & name_hints.keys():
            leads[name_hints[name]].append(fact)
    result = {}
    for row in unresolved:
        idx = row["source_id"]
        live = live_reads[idx]
        live_fields = live.get("claim", {}).get("fields", {})
        if live_fields:
            live_raw = out / live["file"]
            if digest(live_raw.read_bytes()) != live["sha256"]:
                raise ValueError(f"Live KCR payload digest mismatch for {idx}")
        preserved = [dict(address=p["claim"]["fields"]["representative_address"], payload_id=p["payload_id"],
                          sha256=p["sha256"], uri=p["source_uri"]) for p in profiles[idx]]
        stated = list(dict.fromkeys(s for s in [live_fields.get("representative_address"),
                                               *(p["address"] for p in preserved)] if s))
        hints = {lot_key(s, codes) for s in stated} - {None}
        roads = {road_name(s) for s in stated if ROAD.fullmatch(s)}
        official = [fact for lot in sorted(hints) for fact in official_by_lot[lot]]
        for road in sorted(roads):
            official.extend(official_by_road[road])
        supplement = out / "address-supplement" / f"{idx}.json"
        if not official and len(hints) == 1 and supplement.is_file():
            source = read_json(supplement)
            content = (out / source["file"]).read_bytes()
            if digest(content) != source["sha256"]:
                raise ValueError(f"Supply address source digest mismatch for {idx}")
            page = BeautifulSoup(content, "html.parser")
            official_names = {normalize_name(tag.get_text(" ", strip=True))
                              for tag in page.select("caption, h1, h2, h3, h4, h5, strong, .tit, .islae_view_subject")}
            for cell in page.find_all(["th", "td"], string=lambda value: value and value.strip() == "건설위치"):
                address_cell = cell.find_next_sibling("td")
                if address_cell is None:
                    continue
                supply = address_cell.get_text(" ", strip=True)
                supply_lot = lot_key(supply, codes)
                if normalize_name(row["name"]) in official_names and supply_lot in hints:
                    official.append(dict(**source, provider="KHBA_SUPPLY", dataset="expansion",
                                         lot=supply, parcel=supply_lot, road=""))
        matches = {r["parcel"] for r in official}
        parcel = None
        previous_input = row["normalized_input"]
        live_changes_profile = bool(live_fields and any(
            live_fields[field] != profiles[idx][0]["claim"]["fields"][field]
            for field in ("complex_name", "category", "building_count", "household_count")
        ))
        registry_hint = lot_key(row["address"], codes)
        if (live.get("claim", {}).get("state") == "ID_CONFLICT" or live_changes_profile
                or previous_input["source_state"] != "VERIFIED"):
            status = "SOURCE_PROFILE_CONFLICT"
        elif (len(hints) > 1 or len(matches) > 1 or (hints and matches and hints != matches)
              or (matches and registry_hint and registry_hint not in matches)):
            status = "PARCEL_CONFLICT"
        elif len(matches) == 1:
            status = ("VERIFIED_EXACT_SUPPLY_ADDRESS" if {r["provider"] for r in official} == {"KHBA_SUPPLY"}
                      else "VERIFIED_EXACT_PUBLIC_ADDRESS")
            parcel = next(iter(matches))
        elif hints:
            status = "STATED_PARCEL_UNCORROBORATED"
        elif roads:
            status = "ROAD_ADDRESS_CONVERSION_NOT_FOUND"
        else:
            status = "SOURCE_PARCEL_NOT_STATED"
        if not parcel:
            official_leads = reb_by_name[normalize_name(row["name"])]
            candidate_lots = {fact["parcel"] for fact in leads[idx] + official_leads}
            for lot in sorted(candidate_lots):
                official_leads = official_leads + [fact for fact in official_by_lot[lot]
                                                    if fact["provider"] == "JEJU_CITY"]
            leads[idx].extend(official_leads)
        code = parcel.replace("-", "")[:10] if parcel else None
        result[idx] = dict(address=stated[0] if stated else row["address"], status=status,
                           parcel=parcel, stated_parcels=sorted(hints), stated_roads=sorted(roads),
                           live=live, preserved=preserved, v2_address=row["address"],
                           public_records=official, exact_name_review_leads=leads[idx],
                           legal_code=code, legal_code_source={
                               "file": "raw/public-15063424.download", "row": code_lines[code], "sha256": legal_sha
                           } if code else None)
    return result
