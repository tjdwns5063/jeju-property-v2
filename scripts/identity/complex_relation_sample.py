"""Reproduce the manually reviewed stage-two sample from local, read-only snapshots."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

from scripts.identity.complex_identity_addresses import legal_codes, lot_key
from scripts.identity.complex_identity_inputs import csv_rows, read_json
from scripts.identity.complex_r5_experiment import mois_buildings
from scripts.identity.complex_r5_holdout import molit_by_parcel
from scripts.identity.complex_register_bulk import digest_file
from scripts.identity.complex_register_capture import parcel_key

ROOT = Path("artifacts")
R5 = ROOT / "complex-r5-20261122"
EXPANDED = ROOT / "complex-identity-expanded-20261122"
RAW = ROOT / "complex-boundary-20261122/raw"
OUT = ROOT / "complex-relations-stage2-20261122"
GROUPS = ("R4 동명", "R5 위치", "공식 단지 대응", "병합 위험")
CONFIRMED = "확정"
# These are individual review conclusions, not reusable adjudication rules.
REVIEWS = {
    "1044080": (0, "공식·대장 동명 공란과 근린시설 혼재", "확정",
                "공식 명부 47개 PK가 유일한 주거 표제부에 집중된다. 사무소 1건은 제외했다.", "동명 공란", "낮음 · 별도 경쟁 집합 미관측"),
    "1045231": (0, "공식·대장 동명 공란, 공시 명칭 차이", "확정",
                "공식 공시 별칭 지산19차위더스빌이 전유부 19개 PK를 유일한 표제부에 연결한다.", "동명 공란", "낮음 · 주소와 별칭 교차 확인"),
    "1045261": (0, "동명 공란인 순수 주거 비교 사례", "확정",
                "봉개동 1580-1의 표제부 하나에 공시 24개 PK와 네 전용면적형이 모두 대응한다.", "동명 공란", "낮음 · 별도 경쟁 집합 미관측"),
    "1037975": (0, "동명 공란, 부속지번과 비주거 표제부", "확정",
                "대장 명칭 대성건설(주)과 공시 별칭 J블루오션은 같은 공식 행에 있다. 공시 PK 60개가 주거 표제부 하나에 대응한다.", "전유부 없는 표제부의 시설 범위는 주거 판정 밖", "낮음 · 부속지번 자체로는 합치지 않음"),
    "1046819": (0, "대장 동명 공란, 공식 공시 동명 외도아파트", "확정",
                "외도아파트 공시 18개 PK가 2020년 승인 표제부 하나와 일치한다. 동일 주소 MOLIT 두 ID의 건축연도는 2010년과 2020년으로 갈린다.", "2010년 MOLIT ID의 기재 경위와 거래 매핑은 미확정", "주의 · 동일 주소·면적의 MOLIT ID를 병합하면 오연결 가능"),
    "1045416": (1, "같은 주소의 제주시 현황 행을 유일하게 연결하기 어려움", "확정",
                "공식 에이·비동이 공통 총괄 아래 서로 다른 표제부에 대응한다. 공시 PK와 63.68㎡ 전유부가 각 14건으로 일치한다.", "제주시 현황 행의 개별 대응", "낮음 · 주거동별 PK로 구분"),
    "1045460": (1, "공식 도로명에 지하 표기, 대장에는 지상 주소", "확정",
                "A동 공시 48개 PK가 대장과 일치한다. 행안부와 2015년 MOLIT 표본은 같은 지번의 지상 한림남2길 8을 지지한다.", "REB의 ‘지하8’ 기재 경위는 미확인", "주의 · 도로명 문자열만으로 분리하거나 연결하기 어려움"),
    "1045215": (1, "동별 위치 검증과 혼합 주거용도 범위 차이", "확정",
                "101동 아파트 14개와 102동 다세대 8개가 공통 총괄 및 공식 동 목록에 대응한다. 공시 22개 PK가 두 동을 정확히 덮는다.", "아파트만 사용하는 통계에는 102동을 합산할 근거 없음", "주의 · 단지 정체성과 아파트 용도 범위를 혼동하면 과대 집계"),
    "1046696": (1, "같은 도로명의 두 동과 세대수 차이", "보류",
                "가·나동의 공식 명부 50+17개 PK는 검증됐다. 대장에는 가동 148.86㎡ 1건이 더 있어 51+17건이다.", "추가 1건의 집계 제외 사유와 제주교차로 제원 범위", "주의 · 67세대 명부를 대장 68개 전체와 등치할 위험"),
    "1045420": (1, "같은 도로명에서 제주시 현황 및 동수 대응이 갈림", "확정",
                "공식 나·다동의 공시 28+25개 PK가 대장과 일치한다. 가동은 비주거 20건으로 같은 총괄 아래 별도 표제부다.", "제주교차로 3동 집계의 원천 정의는 미확인", "주의 · 주거동 범위에 비주거 가동을 넣을 위험"),
    "1037861": (2, "제주교차로 동남1차와 공식 공시명 동남1", "확정",
                "일도이동 419-4의 공식 동남아파트 동 행과 공시 PK 42개가 표제부 하나에 연결된다.", "차수 표기 차이", "낮음 · 다른 PK 집합 미관측"),
    "1037889": (2, "차수 위치 및 지역명 표기가 다른 별칭", "확정",
                "공식 미화2차의 공시 PK 42개가 노형2차미화아파트 표제부 및 네 면적형에 대응한다.", "표기 이력 미확인", "낮음 · 같은 이름만으로 인접 차수를 연결하지 않음"),
    "1037853": (2, "현대3차와 공식 공시명 용두암현대3", "확정",
                "공시 PK 140개가 1·2·3동 42·42·56개와 일치한다. 3동의 도로명은 대표 도로명과 다르고 같은 총괄을 공유한다.", "공식 도로명 동 별칭에 관리동 등 상이한 기재가 남음", "낮음 · 공시 PK로 주거 범위를 분리"),
    "1037937": (2, "V1 후보 집합에 없는 시장·아파트 복합", "확정",
                "동일 지번의 원본 REB 분류 2에서 공식 ID 50110200018879와 동 행을 찾았다. 공시 32개 PK는 시장 복합 표제부의 아파트 전유부 32개와 일치한다.", "기존 분류 1 대상 정책의 범위 밖이며 MOLIT 표본 미관측", "주의 · 시장 비주거 53개와 아파트 32개를 혼동할 위험"),
    "1037847": (2, "대림 3동 제원과 공식 103동 후보", "보류",
                "103동 공시 28개 PK가 표제부에 대응한다. 제주교차로 제원은 3동 109세대로 범위가 다르다.", "나머지 2동의 지번·대장·소속 미확인", "높음 · 단일 동을 전체 단지로 연결할 위험"),
    "1037974": (3, "별도 제주교차로 ID와 주거 표제부 공유", "보류",
                "초석주상복합과 같은 1276136265를 가리키며 공식 공시 32개 PK가 이 표제부에 대응한다.", "두 ID의 별칭·중복 여부와 제주교차로 36세대의 범위", "높음 · 두 제주교차로 ID 자동 병합 금지"),
    "1039626": (3, "초석프라임빌의 역방향 충돌 검증", "보류",
                "두 원천 ID의 경쟁이 같은 공식 ID와 동일한 32개 주거 PK 집합으로 수렴한다.", "어느 ID가 공식 범위를 대표하는지 미확인", "높음 · 두 제주교차로 ID 자동 병합 금지"),
    "1045295": (3, "같은 지번·총괄 아래 두 공식 ID", "보류",
                "공시 명부가 가동 47개와 나동 25개의 서로소 PK 집합을 별도 공식 ID에 연결한다. 제주교차로의 72세대는 두 집합 합계다.", "원천이 두 공식 단지를 함께 집계하지만 단일 공식 ID를 지정할 수 없음", "높음 · 공통 총괄만 보면 별개 공식 단지를 병합할 수 있음"),
    "1037856": (3, "같은 지번을 공유하는 주공 2·3단지", "보류",
                "공식·공시·MOLIT에서 2·3단지 구분이 보인다. 공시 310+450은 제주교차로 760과 맞지만 보존 대장에 대조할 표제부·전유부가 없다.", "공시 PK의 현행·말소대장 경로와 제주교차로의 시점별 대상 범위", "높음 · 세대수 합계만으로 별개 공식 ID를 합칠 위험"),
    "1037858": (3, "인접 대림2차와 같은 77.02㎡ 전용면적형", "확정",
                "1차 113-4의 총괄 127615199 아래 101~104동 168개 PK가 일치한다. 2차 113-5는 총괄 127615386 아래 201~204동 179개로 분리된다.", "보존 범위에서 인접 2차와 공통 주거 PK 없음", "낮음 · 같은 전용면적만 쓰면 인접 차수 병합 위험"),
}
PEERS = {"1037858": ["1037859"], "1037974": ["1039626"], "1039626": ["1037974"]}
OFFICIAL_OVERRIDE = {"1037937": "50110200018879"}


def sources():
    with sqlite3.connect(R5.joinpath("audit.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        cases = {idx: json.loads(data) for idx, data in db.execute(
            "SELECT source_id, evidence_json FROM complex_decision")}
        units = defaultdict(list)
        for idx, pk, parent, raw_parent, bucket, data in db.execute(
            "SELECT source_id, unit_pk, title_pk, observed_title_pk, bucket, evidence_json FROM unit "
            "ORDER BY source_id, title_pk, unit_pk"
        ):
            if idx in REVIEWS or any(idx in peers for peers in PEERS.values()):
                item = json.loads(data)
                assert item["unit_id"] == pk and item["title_id"] == raw_parent
                units[idx].append(dict(item, bucket=bucket, verified_title=parent))
    frozen = read_json(EXPANDED / "decisions.json")
    v1 = {row["source_id"]: row for row in frozen["run"]["results"]}
    assert len(cases) == len(v1) == 745 and cases.keys() == v1.keys()
    assert sum(r["register_complete"] for r in cases.values()) == 676
    assert sum(r["v1_levels"]["L1"]["status"] == "CONFIRMED" for r in cases.values()) == 122
    assert sum(r["trial_levels"]["L1"]["status"] == "CONFIRMED" for r in cases.values()) == 127
    return cases, units, v1, frozen["evidence"]


def parcels(row):
    return {row["parcel"], *(t["parcel"] for t in row["titles"]),
            *(lot for t in row["titles"] for lot in t["attached"])} - {None}


def official_catalog(lots, capture):
    codes = legal_codes(capture)
    catalog = defaultdict(list)
    by_id = defaultdict(list)
    basic_path = capture / "public-15106861.download"
    dongs_path = capture / "public-15106866.download"
    for line, row in csv_rows(basic_path):
        if "제주시 " not in row["주소"]:
            continue
        key = lot_key(row["주소"], codes)
        if key in lots:
            catalog[key].append(dict(row, source_row=line, parcel=key))
            by_id[row["단지고유번호"]].append(line)
    dongs = defaultdict(list)
    for line, row in csv_rows(dongs_path):
        if row["단지고유번호"] in by_id:
            dongs[row["단지고유번호"]].append(dict(row, source_row=line))
    return catalog, dongs


def merge_catalog(row, catalog, dongs, evidence):
    candidates = {item["official_id"]: {
        "official_id": item["official_id"], "parcel": item["official_parcel"], "basic": item["official"],
        "dongs": item["official_dongs"], "observed_in_v1": True,
        "source": evidence[item["reference"]]["reference"], "v1_rules": item["v1_rules"],
        "trial_r5": item["trial_r5"],
    } for item in row["candidates"]}
    for lot in sorted(parcels(row)):
        for basic in catalog[lot]:
            oid = basic["단지고유번호"]
            candidates.setdefault(oid, {
                "official_id": oid, "parcel": lot, "basic": basic, "dongs": dongs[oid],
                "observed_in_v1": False, "source": {
                    "row": basic["source_row"], "file": str(RAW / "public-15106861.download"),
                    "dong_rows": [d["source_row"] for d in dongs[oid]],
                    "dong_file": str(RAW / "public-15106866.download"),
                },
            })
    return list(candidates.values())


def roster_check(doc, public_by_parcel):
    units = {u["unit_id"]: u for u in doc["units"]}
    residential = {pk for pk, unit in units.items() if unit["bucket"] == "RESIDENTIAL"}
    groups = defaultdict(list)
    scope = doc["parcels"]
    for lot in scope:
        for row in public_by_parcel[lot]:
            groups[row["complex_code"]].append(dict(row, parcel=lot))
    output = []
    for code, rows in sorted(groups.items()):
        if not code:
            continue
        ids = {p["unit_id"] for p in rows if p["unit_id"]}
        matched = ids & units.keys()
        names = sorted({p["name"] for p in rows})
        official_ids = sorted(c["official_id"] for c in doc["official"] if
                              set(names) & {c["basic"].get("단지명_공시가격")})
        counts = defaultdict(Counter)
        for p in rows:
            if p["unit_id"] in units:
                counts[units[p["unit_id"]]["verified_title"] or "미연결"][p["dong"]] += 1
        output.append({
            "code": code, "names": names, "official_ids_by_price_name": official_ids,
            "row_count": len(rows), "distinct_pk_count": len(ids),
            "matched": len(matched), "outside_register": sorted(ids - units.keys()),
            "residential_outside_roster": sorted(residential - ids),
            "exact_area_matches": sum(
                Decimal(p["area"]) == Decimal(units[p["unit_id"]]["private_area_m2"])
                for p in rows if p["unit_id"] in units and p["area"]
                and units[p["unit_id"]]["private_area_m2"]),
            "title_dongs": dict(counts),
            "rows": rows,
        })
    return output


def sales_check(doc, transactions):
    grouped = defaultdict(list)
    for lot in doc["parcels"]:
        for row in transactions[lot]:
            if row["apt_seq"]:
                grouped[row["apt_seq"]].append(dict(row, parcel=lot))
    output = []
    for seq, rows in sorted(grouped.items()):
        areas = sorted({Decimal(r["area"]) for r in rows})
        output.append({
            "id": seq, "count": len(rows), "names": sorted({r["apt_name"] for r in rows}),
            "parcels": sorted({r["parcel"] for r in rows}),
            "years": sorted({r["build_year"] for r in rows if r["build_year"]}),
            "areas_m2": [format(a.normalize(), "f") for a in areas],
            "dongs": sorted({r["dong"] for r in rows if r["dong"]}),
            "roads": sorted({(r["road_nm"] or "", r["road_main"] or "", r["road_sub"] or "")
                             for r in rows if r["road_nm"]}),
            "source_examples": rows[:3],
        })
    return output


def register_detail(row, unit_rows, frozen, evidence):
    references = [evidence[key] for key in frozen["evidence"]["R4"]
                  if evidence[key]["kind"] == "REGISTER_HIERARCHY"]
    registers = []
    recap = {}
    titles = {}
    known_units = {}
    for ref in references:
        local = ref["observed"]
        source = ref["reference"]
        doc = read_json(EXPANDED / source["file"]) if ref["provider"] == "BUILDING_HUB_MONTHLY" else local
        if ref["provider"] != "BUILDING_HUB_MONTHLY":
            raw = read_json(ROOT / "complex-boundary-20261122/analysis.json")
            doc = next(r for r in raw["parcels"].values() if r["label"] == local["label"])
        registers.append({"source": source, "related_lots": doc.get("related_lots", []),
                          "direct_counts": doc.get("direct_counts"), "unit_checks": doc.get("unit_checks"),
                          "audit_issues": doc.get("audit_issues")})
        for r in doc["recaps"]:
            recap[str(r["mgmBldrgstPk"])] = dict(r, source=source, parcel=parcel_key(r))
        for t in doc["buildings"]:
            titles[t["title_pk"]] = dict(t, source=source)
        for u in doc["units"]:
            known_units[u["unit_pk"]] = dict(u, source=source)
    assert {t["title_id"] for t in row["titles"]} <= titles.keys()
    enriched_units = []
    for unit in unit_rows:
        raw = known_units[unit["unit_id"]]
        assert raw["title_pk"] == unit["title_id"] and raw["area_m2"] == unit["private_area_m2"]
        enriched_units.append(dict(unit, register=raw))
    return registers, recap, [dict(t, register=titles[t["title_id"]]) for t in row["titles"]], enriched_units


def build_case(idx, inputs):
    cases, unit_rows, v1, evidence, catalog, dongs, prices, transactions, address = inputs
    row, frozen = cases[idx], v1[idx]
    registers, recaps, titles, units = register_detail(row, unit_rows[idx], frozen, evidence)
    doc = {
        "id": idx, "name": row["name"], "address": row["address"], "seed_parcel": row["parcel"],
        "parcels": sorted(parcels(row)), "households": row["source_households"], "building_count": row["source_buildings"],
        "source_rule": frozen["source_rule"],
        "profiles": [evidence[k] for k in frozen["evidence"]["R1"] if evidence[k]["kind"] == "COMPLEX_PAGE"],
        "parcel_evidence": [evidence[k] for k in frozen["evidence"]["R2"]
                            if evidence[k]["kind"] in {"EXACT_PARCEL_VERIFICATION", "LEGAL_DONG_CODE"}],
        "v1_l1": frozen["levels"]["L1"], "v1_r6": frozen["uniqueness_rule"],
        "trial_l1": row["trial_levels"]["L1"], "trial_r6": row["trial_r6"], "conflicts": row["trial_conflicts"],
        "register_complete": row["register_complete"], "register_sources": registers,
        "recaps": recaps, "titles": titles, "units": units, "uses": dict(Counter(u["bucket"] for u in units)),
        "official": merge_catalog(row, catalog, dongs, evidence),
        "mois": [f for lot in sorted(parcels(row)) for f in address[lot]], "city_rows": row["city_rows"],
        "existing_reb": sorted({m["identifier_value"] for m in frozen["existing_mappings"] if
                                m["provider"] == "REB" and m["match_status"] == "CONFIRMED" and m["valid_to"] is None}),
    }
    doc["rosters"] = roster_check(doc, prices)
    doc["molit"] = sales_check(doc, transactions)
    doc["competition"] = {}
    own_titles = {t["title_id"] for t in titles}
    official_ids = {c["official_id"] for c in doc["official"]}
    for other, peer in cases.items():
        if other == idx:
            continue
        shared_titles = sorted(own_titles & {t["title_id"] for t in peer["titles"]})
        shared_official = sorted(official_ids & {c["official_id"] for c in peer["candidates"]})
        if shared_titles or shared_official or peer["parcel"] in doc["parcels"] or other in PEERS.get(idx, []):
            doc["competition"][other] = {"name": peer["name"], "shared_titles": shared_titles,
                                         "shared_official": shared_official, "parcel": peer["parcel"]}
    return doc


def main():
    cases, units, v1, evidence = sources()
    peer_ids = {i for ids in PEERS.values() for i in ids}
    lots = set().union(*(parcels(cases[idx]) for idx in REVIEWS.keys() | peer_ids))
    catalog, dongs = official_catalog(lots, RAW)
    prices_file = R5 / "price-holdout-source.json"
    prices = defaultdict(list, read_json(prices_file)["parcels"])
    molit_file = R5 / "molit-holdout-source.json"
    transactions = molit_by_parcel(molit_file)
    address = defaultdict(list)
    for fact in mois_buildings(EXPANDED / "juso"):
        if fact["parcel"] in lots:
            address[fact["parcel"]].append(fact)
    inputs = cases, units, v1, evidence, catalog, dongs, prices, transactions, address
    cards = {idx: build_case(idx, inputs) for idx in dict.fromkeys([*REVIEWS, *sorted(peer_ids)])}
    for idx, (group, selection, status, reason, open_question, risk) in REVIEWS.items():
        card = cards[idx]
        assert card["v1_l1"]["status"] != "CONFIRMED" and card["trial_l1"]["status"] != "CONFIRMED"
        oid = OFFICIAL_OVERRIDE.get(idx)
        if status == CONFIRMED:
            assert len(card["official"]) == 1 or oid
            oid = oid or card["official"][0]["official_id"]
            official = next(c for c in card["official"] if c["official_id"] == oid)
            roster, = [r for r in card["rosters"] if oid in r["official_ids_by_price_name"]]
            assert card["register_complete"] and card["source_rule"]["status"] == "CONFIRMED"
            assert not card["existing_reb"] or card["existing_reb"] == [oid]
            assert not any(p["shared_titles"] or p["shared_official"] for p in card["competition"].values())
            assert roster["matched"] == roster["row_count"] == roster["distinct_pk_count"] == roster["exact_area_matches"]
            assert roster["matched"] == card["uses"]["RESIDENTIAL"] == card["households"] == int(official["basic"]["세대수"])
            assert not roster["residential_outside_roster"] and not card["uses"].get("UNKNOWN")
            assert len(roster["title_dongs"]) == len(official["dongs"]) == int(official["basic"]["동수"])
        card["review"] = {"group": GROUPS[group], "selection": selection, "status": status, "reason": reason,
                          "open": open_question, "risk": risk, "official_id": oid,
                          "matched_existing": oid in card["existing_reb"] if oid else None}
        card["graph_peers"] = sorted(set(card["competition"]) & cards.keys())

    counts = {group: {"selected": 0, "confirmed": 0, "existing": 0} for group in GROUPS}
    for card in (cards[i] for i in REVIEWS):
        review = card["review"]
        counter = counts[review["group"]]
        counter["selected"] += 1
        counter["confirmed"] += review["status"] == CONFIRMED
        counter["existing"] += review["matched_existing"] is True
    assert all(count["selected"] == 5 for count in counts.values())
    source_files = [R5 / "audit.sqlite3", EXPANDED / "decisions.json", EXPANDED / "register-sources.json",
                    EXPANDED / "bulk/area.jeju.json", EXPANDED / "juso/building.source.json",
                    ROOT / "complex-boundary-20261122/analysis.json", RAW / "public-15106861.download",
                    RAW / "public-15106866.download", RAW / "public-15127459.download", prices_file, molit_file]
    for card in cards.values():
        for observed in card["register_sources"]:
            source = observed["source"]
            if source.get("sha256"):
                origin = EXPANDED if source["dataset"] == "expansion" else RAW.parent
                path = origin / source["file"]
                assert digest_file(path) == source["sha256"]
                source_files.append(path)
    run = {"sample_ids": list(REVIEWS), "cohort": 745, "baseline_confirmed": {"v1": 122, "r5": 127},
           "group_counts": counts, "confirmed": sum(c["confirmed"] for c in counts.values()),
           "existing": sum(c["existing"] for c in counts.values()), "cases": cards,
           "source_sha256": {str(p): digest_file(p) for p in sorted(set(source_files))}}
    run["confirmed_within_v1_catalog"] = sum(
        c["review"]["status"] == CONFIRMED and any(
            o["observed_in_v1"] and o["official_id"] == c["review"]["official_id"] for o in c["official"])
        for c in (cards[i] for i in REVIEWS)
    )
    OUT.mkdir(parents=True, exist_ok=True)
    data = json.dumps(run, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    (OUT / "decisions.json").write_text(data + "\n", encoding="utf-8")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    # Escape script delimiters in captured text before embedding it in the offline report.
    (OUT / "index.html").write_text(template.replace("/* DATA */", data.replace("<", "\\u003c")), encoding="utf-8")
    write_report(run)
    print(json.dumps({"group_counts": counts, "confirmed": run["confirmed"], "existing": run["existing"]},
                     ensure_ascii=False))


def write_report(run):
    confirmed, existing = run["confirmed"], run["existing"]
    remaining = len(REVIEWS) - confirmed
    lines = [
        "# 제주 부동산 V2 · 단지 식별 관계 검증 2단계", "",
        f"2026-11-22 KST 보존 자료 · 제주시 745개 · 개선 R5 미확정 618개 중 목적 표본 20개", "",
        f"관계 검증으로 **{confirmed}개**의 제주교차로 ↔ REB 단지 정체성을 실험상 확정하고 "
        f"**{remaining}개**를 보류했다. 실험 확정 중 {existing}개는 기존 운영 REB 연결과 같고 "
        f"{confirmed-existing}개는 기준선에 확정 REB 연결이 없었다.", "",
        "## 결과", "",
        "| 표본 범주 | 검토 | 실험 확정 | 기존 운영 연결과 동일 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for group, c in run["group_counts"].items():
        lines.append(f"| {group} | {c['selected']} | {c['confirmed']} | {c['existing']} |")
    lines += [
        "", f"1. **V1의 공식 후보 안에서 관계 근거로 해소한 보류는 {run['confirmed_within_v1_catalog']}개다.** "
        "이 사례들은 보존 V1과 개선 R5에서 모두 미확정이었다. V1의 기존 후보에서 단일 공식 단지의 주거 범위와 "
        "제주교차로 제원을 연결할 수 있었다. 보존 V1은 745개 중 122개, 개선 R5는 127개를 L1 확정했다.",
        f"2. **관계 검증으로 새로 확정한 사례는 {confirmed}개다.** 화북시장은 동일 지번에서 REB 분류 2까지 "
        "검색을 넓혀 발견했다. 센트럴시티에덴은 아파트와 다세대가 함께 속하는 단지 정체성을 확인했으며, "
        "아파트 용도만 집계하는 기준은 별개다. 공식 동의 일부 대응을 확인한 한림대호·대림·삼부는 보류다.",
        "3. **핵심 근거는 공시가격 명부의 전유부 PK 집합을 대장 표제부별로 복원한 결과다.** "
        "공시 단지명과 REB의 공시 단지명, 동일·관련지번, 공식 동 수·세대수, 전용면적을 함께 대조했다. "
        "매칭한 모든 확정 사례에서 주거 전유부 PK와 면적이 명부와 일대일로 일치했다. "
        "삼부에서는 같은 총괄 아래에서도 PK 집합이 나뉘었고, 대림 1·2차에서는 전용면적 77.02㎡가 같아도 PK와 총괄은 달랐다.",
        f"4. **{remaining}개 보류의 원인은 세대수 범위 차이 2개, 동일 표제부를 가리키는 제주교차로 ID 2개, "
        "제주교차로 ID 하나에 경쟁 공식 ID가 둘인 사례 2개다.** 뒤의 두 사례 중 이도주공2,3단지는 "
        "보존 대장에도 대조할 행이 없었다. 비치나빌리지의 과거 거래 ID와 회성푸르니5차의 ‘지하’ 기재는 실험 확정 후에도 조사 과제로 남는다.",
        "5. **그래프 기반 판정은 본격 구현을 검토할 가치가 있다.** PK 집합의 일치·겹침·분할을 비교하면 "
        "동명 공란을 해결하면서 잘못된 병합을 드러낼 수 있다. 다음 검증에서는 무작위 미확정 표본과 별도의 시점 자료로 "
        "재현성과 오연결률을 측정해야 운영 판정 여부를 결정할 수 있다.",
        "", "## 표본별 판정", "",
        "| 범주 | 제주교차로 | 선정 근거 | V1 L1 → 개선 R5 L1 | 관계 판정 | 결정 근거 | 남은 모호성 / 병합 위험 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for idx in REVIEWS:
        case = run["cases"][idx]
        r = case["review"]
        compar = f'{case["v1_l1"]["reason"]} → {case["trial_l1"]["reason"]}'
        lines.append(f'| {r["group"]} | [{case["name"]} · {idx}](index.html#{idx}) | {r["selection"]} | '
                     f'{compar} | **{r["status"]}** {r["official_id"] or ""} | '
                     f'{r["reason"]} | {r["open"]} / {r["risk"]} |')
    lines += [
        "", "## 근거 범위와 재현", "",
        "- 4개 범주에서 5개씩 목적 선정했다. 표본을 무작위화하지 않았고 범주에는 판정 원인이 겹친다. "
        "예를 들어 쉬젠비아채는 R4와 R5가 모두 보류됐으며 위치 행 대응을 보기 위해 R5 표본에 넣었다. "
        "초석 충돌 두 ID를 각각 세었으므로 전체 제주시 비율이나 독립 건물 수로 외삽할 수 없다.",
        "- 건축물대장의 PK는 문자열로 유지했다. 대지 위치, 기본개요의 상위 키, 부속지번 원문과 "
        "전유부 전용면적의 용도 원문을 보존했다. 전유부가 없는 표제부는 구분해서 표시했다. "
        "공시 명부는 전유부 PK와 면적을 검증하지만 REB·대장과 상류 원천을 공유할 수 있다. "
        "MOLIT과 행안부는 가용한 주소·건축연도·면적을 보조 확인한다. 거래 표본 및 운영 기존 매핑은 확정 집계의 결정 근거에서 제외했다.",
        "- 관측 간선은 원문 필드 또는 동일 키로 보인 관계다. KCR과 REB의 후보·정체성 연결 및 "
        "공시 명부와 REB의 별칭 대조는 추론 간선이다. 공시 명부의 전유부→표제부 연결은 대장 상위 PK를 통해 확인한다.",
        "- 공식 기본·동정보 파일은 동일·관련지번 범위에서 전체 분류를 재검색했다. 경쟁 KCR은 745개 보존 "
        "코호트의 지번, 표제부 PK, 공식 후보 ID 공유 여부를 확인했다. 인접 비교 표본 대림2차는 참고용이며 20개에 포함하지 않았다.",
        "- 운영 DB, 확정 매핑, 수집 및 통계에 대한 쓰기 작업은 없었다. 산출물은 보존 파일과 읽기 전용 SQLite로 생성했다.",
        "", "```sh", ".venv/bin/python -m scripts.identity.complex_relation_sample", "```", "",
        "[관계 그래프](index.html) · [원천 참조와 판정 JSON](decisions.json)", "",
    ]
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
