"""Write the R5 comparison HTML and a standalone SQLite audit database."""
from __future__ import annotations

from collections import Counter
import os
import sqlite3
from tempfile import NamedTemporaryFile

from scripts.identity.complex_identity_report import REASONS as V1_REASONS, badge, h, reason, relative, table
from scripts.identity.complex_identity_store import serialized
from scripts.identity.complex_register_capture import write_json
from scripts.identity.complex_r5_experiment import CONFIRMED, DWELLINGS, FINDINGS, VERSION, promoted

REASONS = {
    "UNRESOLVED_DECISIVE_CONFLICT": "결정 근거 충돌",
    "STRUCTURE_OR_LOCATION_MISSING": "위치 또는 구조 근거 부족",
    "REGISTER_STRUCTURE_UNVERIFIED": "주거동 근거 부족",
    "OFFICIAL_REGISTER_STRUCTURE_CONFLICT": "공식 동수 또는 세대수와 대장 불일치",
    "RESIDENTIAL_BUILDING_SET_UNVERIFIED": "V1 주거동 집합 미검증",
    "ADDRESS_RELATION_UNVERIFIED": "공식 후보 지번 관계 미검증",
    "OFFICIAL_PROFILE_CONFLICT": "공식 단지 프로필 충돌",
    "REGISTER_RELATION_CONFLICT": "대장 관계 충돌",
    "UNIQUENESS_UNVERIFIED": "유일성 확정 근거 부족",
    "R5_RESIDENTIAL_EVIDENCE_CONFIRMED": "검증된 주소·동 집합·아파트 전유부 수 일치",
}
VALIDATION = {"CORROBORATED": "주소·실거래·공시 명부 일치", "PARTIAL": "일부 교차 확인",
              "INSUFFICIENT": "독립 근거 부족", "POTENTIAL_MERGE": "병합 가능성 추가 확인 필요"}
PRICE = {"MATCH": "공시 명부와 관리번호 집합 일치", "MISSING": "공시 명부 연결 없음",
         "SCOPE_UNVERIFIED": "공시 명부 범위 미검증", "COMPETING_PRICE_COMPLEX": "동일 명칭의 공시 단지코드 복수"}


def why(code):
    return h(REASONS.get(code, FINDINGS.get(code))) if code in REASONS or code in FINDINGS else reason(code)


def decision(value):
    return badge(value["status"]) + "<small>" + why(value["reason"]) + "</small>"


def label_list(codes):
    return ", ".join(FINDINGS[code] for code in codes) or "—"


def case_link(row):
    return f'<a href="#case-{h(row["source_id"])}">{h(row["name"])}</a><small>{h(row["source_id"])}</small>'


def graph(titles, units):
    if not titles:
        return '<p class="zero">연결된 표제부를 확보하지 못했습니다.</p>'
    entries = []
    for title in titles:
        pk = title["title_id"]
        samples = {typ: [u["unit_id"] for u in units.values() if u["title_id"] == pk and u["use"] == typ][:3]
                   for typ in title["counts"]}
        counts = "".join(f'<li>{h(typ)} {count:,}건 <small>전유부 PK {h(", ".join(samples[typ]))}</small></li>'
                         for typ, count in sorted(title["counts"].items()))
        sizes = " · ".join(f"{h(area)}㎡ × {count}" for area, count in title["private_area_distribution"]) or "—"
        entries.append(f"""<li>
        <div><b>상위 관리번호</b><small>{h(title["parent"])} · {h('검증' if title["parent_verified"] else '미검증')}</small>
        <b>법정 지번 코드</b><small>{h(title["parcel"])}</small><small>부속 지번 {h(", ".join(title["attached"]))}</small></div>
        <div class="graph-title">표제부 {h(pk)}<small>{h(title["name"])} · 동명 {h(title["dong"] or "미기재")}</small>
        <small>{h(title["road"])} · 사용승인 {h(title["approval"])}</small>
        <small>{h(title["purpose"])} · {h(title["purpose_detail"])} · 신고 {h(title["register_households"])}세대</small></div>
        <div><b>→ 전유부</b><ul class="unit-counts">{counts or '<li>0건</li>'}</ul></div>
        <div><b>주거 전용면적 분포</b><small>{sizes}</small></div></li>""")
    return '<ul class="graph">' + "".join(entries) + '</ul>'


def candidate_detail(fact, titles):
    basic = fact["official"]
    names = ["/".join(dict.fromkeys(d[k] for k in ("동명_건축물대장", "동명_공시가격", "동명_도로명주소") if d[k]))
             or "미기재" for d in fact["official_dongs"]]
    comparisons = table(("규칙", "V1", "시험 R5"), (
        (h(key), decision(value), decision(fact["trial_r5"] if key == "R5" else value))
        for key, value in fact["v1_rules"].items()))
    location = "".join(
        f'<li>{h(check["source"])} · {h(", ".join(check["roads_a"]))} ↔ {h(", ".join(check["roads_b"]))}'
        f'<small>행정안전부 연결 지번 {h(", ".join(check["mois_parcels_a"]) or "미확보")} / '
        f'{h(", ".join(check["mois_parcels_b"]) or "미확보")}</small></li>' for check in fact["road_checks"])
    city_matches = "; ".join(f'{key} → {", ".join(map(str, fact["city_matches"][key])) or "미검증"}'
                             for key in sorted(fact["city_matches"]))
    apt_ids = fact["apartment_title_ids"]
    title_map = {t["title_id"]: t for t in titles}
    edge_rows = "".join(f"<li>{h(names[i])} → {h(', '.join(apt_ids[j] for j in edges) or '미검증')}</li>"
                        for i, edges in enumerate(fact["official_dong_edges"]))
    return f"""<details class="candidate"><summary>공식 후보 {h(fact["official_id"])} · {h(label_list(fact["findings"]))}</summary>
    <p>REB {h(basic["주소"])} · {h(basic["도로명주소"] or "도로명 미기재")} · {h(basic["세대수"])}세대 /
    {h(basic["동수"])}동 · 사용승인 {h(basic["사용승인일"])} · 동 목록 {h(", ".join(names) or "미확보")}</p>
    <p>대장 아파트 {fact["unit_households"]}전유부 · 주거동 PK {h(", ".join(apt_ids) or "미확보")} ·
    공식 집합 대응 {h("유일" if fact["official_set_unique"] else "미검증")}</p>
    <p>제주시 현황 행 연결 {h(city_matches or "미확보")} · 경쟁 공식 ID {h(", ".join(fact["competing_official_ids"]) or "없음")}</p>
    {f'<ul>{edge_rows}</ul>' if edge_rows and len(title_map) > 1 else ''}
    {f'<ul>{location}</ul>' if location else ''}{comparisons}
    <small>공식 근거 ID <code>{h(fact["reference"])}</code></small></details>"""


def holdout_line(sample):
    if not sample:
        return ""
    comp = sample["official_composition"]
    sales = ", ".join(sample["molit_ids"]) or "미확보"
    neighbors = ", ".join(f'{seq} ({"/".join(names)})' for seq, names in sample["neighbor_molit_ids"].items())
    roads = ", ".join(f'{item["title_id"]} → {"/".join(sorted({f["road"] for f in item["exact"]})) or "미검증"}'
                      for item in sample["address"])
    observed_dongs = sorted({entry["dong"] for t in sample["sale_checks"] for entry in t["examples"] if entry["dong"]})
    alternatives = "".join(
        f'<li>REB {h(key)} · {h(value["road"])} · {h(value["reb_households"])}세대 · '
        f'공시 코드 {h(", ".join(value["composition"]["complex_codes"]) or "미확보")} · '
        f'별도 실거래 ID {h(", ".join(value["molit_ids"]) or "미확보")}</li>'
        for key, value in sample["official_alternatives"].items())
    return f"""<p><b>독립 검증 · {h(VALIDATION[sample["result"]])}</b></p>
    <p>행정안전부 표제부별 도로명 {h(roads or "미확보")} · 실거래 단지번호 {h(sales)} ·
    거래 동명 {h(", ".join(observed_dongs) or "미기재")} · 같은 지번에서 관측된 별도 실거래 ID {h(neighbors or "없음")}</p>
    <p>{h(PRICE[comp["result"]])} · 공시 코드 {h(", ".join(comp["complex_codes"]) or "미확보")} ·
    공시 전유부 {comp["price_rows"]}건 · 대장 PK 일치 {comp["register_members_matched"]}/{comp["register_members"]}건 ·
    공시 동명 {h(", ".join(comp["dong_names"]) or "미기재")} · 공시 원본 행 예 {h(comp["source_rows"] or "미확보")}</p>
    {f'<ul>{alternatives}</ul>' if alternatives else ''}"""


def case_block(row, units, sample, args):
    idx = row["source_id"]
    city = table(("원본 행", "지번", "도로명", "동명", "세대수", "사용승인"), (
        (h(c["line"]), h(c["lot_text"]), h(c["road"] or "미기재"), h(c["dong"] or "미기재"),
         h(c["households"] or "미기재"), h(c["approval"] or "미기재")) for c in row["city_rows"]))
    references = "".join(
        f'<li><a href="{relative((args.expanded if r.get("dataset") == "expansion" else args.capture) / r["file"], args.out)}">'
        f'{h(r["file"])}</a></li>' for r in row["register_references"] if "file" in r)
    changes = table(("수준", "V1", "시험 R5"), (
        (level, decision(row["v1_levels"][level]), decision(row["trial_levels"][level])) for level in ("L1", "L2")))
    counts = " · ".join(f"{typ} {n:,}건" for typ, n in sorted(row["unit_use_counts"].items())) or "미확보"
    findings = row["location_findings"] if row["v1_location_failure"] else row["credible_findings"]
    cases = "".join(candidate_detail(c, row["titles"]) for c in row["candidates"])
    trial_open = " open" if promoted(row) else ""
    return f"""<details class="case" id="case-{h(idx)}"
        data-search="{h(' '.join((row['name'], row['address'] or '', idx)))}">
    <summary><span class="case-name">{h(row["name"])}</span><span class="case-summary"><span>{h(idx)}</span>
    {badge(row["v1_levels"]["L1"]["status"])} → {badge(row["trial_levels"]["L1"]["status"])}</span></summary>
    <div class="case-content">
    <div class="evidence"><div><h3>판정 근거</h3><p>{h(row["address"])} · {h(row["parcel"])}</p>
    <p>제주교차로 {h(row["source_households"])}세대 · {h(row["source_buildings"])}동 ·
    시험 R6 {why(row["trial_r6"]["reason"])}</p><p>{h(label_list(findings))}</p>
    <p>기존/시험 공식 ID {h(row["v1_official_id"])} / {h(row["trial_official_id"])}</p></div>
    <div><h3>판정 비교</h3>{changes}</div></div>
    {holdout_line(sample)}
    <div class="parcel"><h3>상위 관리번호 → 표제부 → 전유부</h3>
    <p>{h(counts)} · 대장 관계 {h("완비" if row["register_complete"] else "미확보 또는 불완전")} ·
    공식 대응 {h("유일" if row["official_set_unique"] else "미검증")}</p>{graph(row["titles"], units)}
    {f'<ul>{references}</ul>' if references else ''}
    {f'<p>전유부 중복 충돌 또는 면적 행 검증 필요 {h(row["unit_issues"])}</p>' if row["unit_issues"] else ''}</div>
    <details{trial_open}><summary>R5 원천 비교 및 제주시 현황</summary>
    {cases or '<p>대조 가능한 공식 후보 자료가 없습니다.</p>'}
    {city if row["city_rows"] else '<p>연결 지번에 해당하는 제주시 현황 행을 찾지 못했습니다.</p>'}</details>
    </div></details>"""


def render(args, details, compositions, summary, holdout, run_id):
    before, after = (summary["comparison"][key] for key in ("v1", "trial"))
    added = summary["promoted_ids"]
    changed = summary["changed_ids"]
    new_samples = [s for s in holdout["samples"] if s["stratum"] == "신규 L1"]
    sampled = {s["source_id"]: s for s in holdout["samples"]}
    assessed = Counter(s["result"] for s in new_samples)
    address = summary["findings"]["VERIFIED_ADDRESS_CONFLICT"]["location_count"]
    unresolved = summary["findings"]["ROAD_DISAGREEMENT_UNVERIFIED"]["location_count"]
    simple = len(summary["location_presentation_only_ids"])
    counts = [
        ("L1 확정", before["levels"]["L1"][CONFIRMED], after["levels"]["L1"][CONFIRMED]),
        ("L2 확정", before["levels"]["L2"][CONFIRMED], after["levels"]["L2"][CONFIRMED]),
        ("기존 운영에 없는 매핑 후보", len(before["new_mapping_candidate_ids"]), len(after["new_mapping_candidate_ids"])),
        ("기존 운영 확정과 충돌", len(before["mapping_conflict_ids"]), len(after["mapping_conflict_ids"])),
        ("L1 보류", summary["total"] - before["levels"]["L1"][CONFIRMED], summary["held_total"]),
    ]
    levels = [("L1 신규 확정", len(added)), ("R5 위치 충돌 → L1 확정", len(summary["location_promoted_ids"])),
              ("대장 내부 주거 전유부 집합 유일성 미검증", summary["register_set_not_unique"]),
              ("공식 단지까지의 주거 전유부 집합 유일성 미검증", summary["official_set_not_unique"]),
              ("위치 충돌 중 공식 단지까지의 집합 유일성 미검증", summary["location_official_set_not_unique"])]
    rows = []
    important = ("CITY_DONG_MISSING", "ROAD_MISSING", "DONG_NOTATION_ONLY", "MIXED_USE", "VERIFIED_ADDRESS_CONFLICT",
                 "OFFICIAL_DONG_SET_MISMATCH", "HOUSEHOLD_UNEXPLAINED", "CITY_HOUSEHOLD_SCOPE_UNVERIFIED",
                 "CITY_ROWS_MISSING", "ROAD_DISAGREEMENT_UNVERIFIED")
    for code in (*important, *(code for code in FINDINGS if code not in important)):
        finding = summary["findings"][code]
        examples = (finding["location_ids"] or finding["failed_r5_ids"])[:3]
        rows.append((h(FINDINGS[code]), finding["location_count"], finding["failed_r5_count"],
                     " ".join(case_link(details[idx]) for idx in examples) or "—"))
    rows.append(("세대수 차이 합계 (단지 중복 제거)", summary["location_household_difference_count"],
                 summary["credible_r5_household_difference_count"], "—"))
    transitions = table(("단지", "V1 L1", "시험 L1", "V1 L2", "시험 L2", "근거"),
        ((case_link(details[idx]), *(decision(details[idx][f"{name}_levels"][level])
                                    for level in ("L1", "L2") for name in ("v1", "trial")),
          h(label_list(details[idx]["credible_findings"]))) for idx in [*added, *(i for i in changed if i not in added)]))
    independent = table(("표본", "단지", "검토 결과", "도로명", "실거래 집합", "공시 명부"),
        ((h(s["stratum"]), case_link(details[s["source_id"]]), h(VALIDATION[s["result"]]),
          h("일치" if s["mois_complete"] else "일부 또는 미확보"),
          h(", ".join(s["molit_ids"]) or "미확보"), h(PRICE[s["official_composition"]["result"]]))
         for s in holdout["samples"]))
    intro = ("판정 후보를 최초 표본과 규칙 개발 사례를 제외하고 검증했습니다. "
             "신규 L1은 적격 대상 전수, 보류는 위험 유형별 최대 3개를 고정 해시 순서로 선정했습니다.")
    values = {
        "SUBTITLE": "제주시 745개 · 2026-11-22 KST",
        "TITLE": "주거 전유부 기반 R5 시험 판정",
        "CONCLUSION": ", ".join(f"{label} {a} → {b}개" for label, a, b in counts[:2])
                      + ". 운영 정책 채택 보류.",
        "CARDS": "".join(f'<div><strong>{b:,}</strong><span>{h(label)} · V1 {a:,}</span></div>' for label, a, b in counts),
        "TYPES": "",
        "FINDINGS": "".join(f'<article><h3>{h(title)}</h3><p>{h(line)}</p></article>' for title, line in (
            ("실제 주소 충돌", f"위치 충돌 228개 중 {address}개 확인. 도로명 위치 차이 미검증 {unresolved}개."),
            ("미기재·표기 차이", f"현황 행 누락까지 포함해 {summary['location_any_notation_or_missing']}개에서 관측. "
                              f"별도의 실질 충돌이나 독립적인 구성 검증 부족이 확인되지 않은 경우 {simple}개."),
            ("신규 L1 교차 검증", f"표본 {len(new_samples)}개 · 주소·실거래·공시 명부 일치 "
                               f"{assessed['CORROBORATED']}개 · 병합 위험 신호 {assessed['POTENTIAL_MERGE']}개."))),
        "COMPARISON": table(("항목", "V1", "시험 R5", "변화"), ((h(label), a, b, f"{b-a:+d}") for label, a, b in counts))
                      + '<h3>전환과 유일성</h3>' + table(("항목", "단지 수"), ((h(label), n) for label, n in levels))
                      + '<h3>R5 실패 원인</h3><p class="caption">한 단지에 여러 원인이 기록될 수 있습니다. R2·R3를 통과한 공식 후보 기준입니다.</p>'
                      + table(("원인", "위치 충돌 228개", f"전체 R5 실패 {summary['credible_r5_failure_total']}개", "사례"), rows)
                      + '<h3>시험 L1 보류 사유</h3>' + table(("사유", "단지 수"), (
                          (why(code), count) for code, count in sorted(summary["held_reasons"].items(), key=lambda i: -i[1])))
                      + f'<h3>독립 표본 검증</h3><p class="caption">{h(intro)}</p>{independent}'
                      + f'<details class="changed"><summary>L1·L2 판정 변경 {len(changed)}개</summary>{transitions}</details>',
        "QA": "공시가격 자료는 한국부동산원 식별자료와 상류 원천을 공유할 수 있습니다. 독립 계통인 행정안전부 주소와 국토교통부 신고 실거래를 함께 대조했습니다.",
        "CASES": '<p><label for="case-filter">단지 검색</label> <input id="case-filter" type="search" '
                 'placeholder="단지명, 주소 또는 ID"> <span id="shown" aria-live="polite">745개</span></p>'
                 + "".join(case_block(row, compositions[idx], sampled.get(idx), args) for idx, row in details.items()),
        "METHOD": f'<p>규칙 <code>{h(VERSION)}</code> · 실행 ID <code>{h(run_id)}</code></p>'
                  '<p>R1–R4·R6 및 기존 판정 엔진을 그대로 사용했습니다. 이번 시험은 위치·구조 근거를 해석하는 R5 입력을 재평가합니다. '
                  '대장 전유부 관리번호로 단지별 중복을 막고 전유 면적 행의 용도를 읽었습니다. 공동주택의 세부 유형을 구별하고 오피스텔과 비주거 전유부는 '
                  '아파트 세대수에서 제외했습니다. 공용 면적은 전용면적에서 제외했습니다. '
                  '주거동 집합만으로 제주교차로 ID를 연결하지 않았습니다.</p>'
                  '<p>건축물대장 월간 자료 2026년 10월 및 최초 표본의 보존 API 자료, 제주시 공동주택 현황, REB 기본·동 정보, '
                  '행정안전부 주소 DB, 2026년 11월 22일 이전 제주시 신고 실거래와 2026년 1월 1일 공시 명부를 사용했습니다.</p>',
        "SOURCES": "".join(f'<li><a href="{url}">{label}</a></li>' for url, label in (
            (relative(args.expanded / "index.html", args.out), "V1 근거 확대 보고서"),
            ("report.md", "최종 보고 및 재실행"),
            ("summary.json", "집계 및 원인별 단지 ID"),
            ("holdout.json", "독립 검증 근거와 원본 행"),
            ("verification.json", "재현성 및 운영 읽기 대조"),
            ("audit.sqlite3", "격리 감사 DB · 단지, 표제부, 주거·비주거 전유부"),
            ("https://www.data.go.kr/data/3073746/fileData.do", "국토교통부 공시가격 명부"),
            ("https://www.data.go.kr/data/15126468/openapi.do", "국토교통부 신고 실거래 상세자료"),
        )),
    }
    template = (args.capture / "template.html").read_text(encoding="utf-8")
    for key, value in values.items():
        template = template.replace(f"@@{key}@@", value)
    return (template.replace('<div class="types"></div>', "")
            .replace('표제부와 전유부 수는 원천 대표지번의 API 응답이다. 부속지번 확인과 상세 근거는 단지명을 선택하면 볼 수 있다.',
                     'L1은 단지 정체성, L2는 제주교차로 동수를 포함한 주거동 범위입니다.')
            .replace('<p><a href="report.md">Markdown 보고서</a> · <a href="analysis.json">사례 및 전유부 분석 JSON</a> · '
                     '<a href="sha256.txt">원천 파일 해시</a> · <a href="raw/db-selected.json">운영 DB 읽기 스냅샷</a></p>', '')
            .replace("</style>", """
.case[hidden]{display:none}
#case-filter{margin:8px 0;padding:8px;max-width:100%;border:1px solid var(--line);border-radius:5px}
#comparison h3{margin:18px 0 6px}
#comparison .scroll{margin-bottom:10px}
.changed,.candidate{margin:10px 0;padding:10px;border:1px solid var(--line);border-radius:8px}
.changed>summary{font-weight:700}
td small{white-space:normal}
.evidence table{min-width:0}
.evidence>div,.graph>li>div{min-width:0;overflow-wrap:anywhere}
.graph>li+li{margin-top:8px}
.graph small,.method code,.case-content code{overflow-wrap:anywhere}
.unit-counts{margin:2px 0;padding-left:16px}
</style>""")
            .replace("  target.scrollIntoView();", "  target.hidden = false;\n  target.scrollIntoView();")
            .replace("</script>", """
document.getElementById('case-filter').addEventListener('input', event => {
  const term = event.target.value.trim().toLocaleLowerCase();
  let shown = 0;
  document.querySelectorAll('details.case').forEach(item => {
    item.hidden = !item.dataset.search.toLocaleLowerCase().includes(term);
    if (!item.hidden) shown++;
  });
  document.getElementById('shown').textContent = shown + '개';
});
</script>"""))


def write_database(out, details, compositions, summary, holdout, inputs, run_id):
    target = out / "audit.sqlite3"
    with NamedTemporaryFile(dir=out, prefix=".audit-", suffix=".sqlite3", delete=False) as file:
        temporary = file.name
    try:
        connection = sqlite3.connect(temporary)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript("""
                CREATE TABLE run (
                    run_id TEXT PRIMARY KEY, rule_version TEXT NOT NULL, inputs_json TEXT NOT NULL,
                    summary_json TEXT NOT NULL
                );
                CREATE TABLE complex_decision (
                    source_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(run_id),
                    complex_id INTEGER NOT NULL, name TEXT NOT NULL, parcel TEXT,
                    v1_l1 TEXT NOT NULL, trial_l1 TEXT NOT NULL, v1_l2 TEXT NOT NULL, trial_l2 TEXT NOT NULL,
                    evidence_json TEXT NOT NULL
                );
                CREATE TABLE title (
                    source_id TEXT NOT NULL REFERENCES complex_decision(source_id),
                    title_pk TEXT NOT NULL, parent_pk TEXT, parcel TEXT NOT NULL, evidence_json TEXT NOT NULL,
                    PRIMARY KEY(source_id, title_pk)
                );
                CREATE TABLE unit (
                    source_id TEXT NOT NULL REFERENCES complex_decision(source_id), unit_pk TEXT NOT NULL,
                    title_pk TEXT, observed_title_pk TEXT, bucket TEXT NOT NULL
                        CHECK(bucket IN ('RESIDENTIAL','NONRESIDENTIAL','UNKNOWN')),
                    use TEXT NOT NULL, private_area_m2 TEXT, evidence_json TEXT NOT NULL,
                    PRIMARY KEY(source_id, unit_pk),
                    FOREIGN KEY(source_id, title_pk) REFERENCES title(source_id, title_pk)
                );
                CREATE INDEX unit_title_idx ON unit(source_id, title_pk, bucket);
                CREATE VIEW residential_unit AS SELECT * FROM unit WHERE bucket = 'RESIDENTIAL';
                CREATE VIEW nonresidential_unit AS SELECT * FROM unit WHERE bucket = 'NONRESIDENTIAL';
                CREATE VIEW unclassified_unit AS SELECT * FROM unit WHERE bucket = 'UNKNOWN';
                CREATE TABLE holdout (
                    source_id TEXT PRIMARY KEY REFERENCES complex_decision(source_id),
                    stratum TEXT NOT NULL, result TEXT NOT NULL, evidence_json TEXT NOT NULL
                );
            """)
            with connection:
                connection.execute("INSERT INTO run VALUES (?, ?, ?, ?)",
                                   (run_id, VERSION, serialized(inputs), serialized(summary)))
                for idx, row in details.items():
                    connection.execute("INSERT INTO complex_decision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                        idx, run_id, row["complex_id"], row["name"], row["parcel"],
                        *(row[f"{name}_levels"][level]["status"] for level in ("L1", "L2") for name in ("v1", "trial")),
                        serialized(row),
                    ))
                    connection.executemany("INSERT INTO title VALUES (?, ?, ?, ?, ?)", (
                        (idx, t["title_id"], t["parent"], t["parcel"], serialized(t)) for t in row["titles"]))
                    available_titles = {t["title_id"] for t in row["titles"]}
                    connection.executemany("INSERT INTO unit VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                        (idx, pk, u["title_id"] if u["title_id"] in available_titles else None, u["title_id"],
                         "RESIDENTIAL" if u["use"] in DWELLINGS else
                         "NONRESIDENTIAL" if u["use"] == "비주거" else "UNKNOWN",
                         u["use"], u["private_area_m2"], serialized(u))
                        for pk, u in sorted(compositions[idx].items())
                    ))
                connection.executemany("INSERT INTO holdout VALUES (?, ?, ?, ?)",
                                       ((s["source_id"], s["stratum"], s["result"], serialized(s))
                                        for s in holdout["samples"]))
                if (connection.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                        or connection.execute("PRAGMA foreign_key_check").fetchone()):
                    raise ValueError("Isolated audit DB integrity check failed")
                if connection.execute("SELECT count(*) FROM unit").fetchone()[0] != sum(map(len, compositions.values())):
                    raise ValueError("Stored unit count differs from the deduplicated composition")
        finally:
            connection.close()
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def markdown(details, summary, holdout, run_id):
    failures = summary["findings"]
    approved = summary["location_promoted_ids"]
    alone = len(summary["location_presentation_only_ids"])
    before, after = (summary["comparison"][key] for key in ("v1", "trial"))
    samples = holdout["samples"]
    new = [s for s in samples if s["stratum"] == "신규 L1"]
    held = [s for s in samples if s["stratum"] != "신규 L1"]
    new_counts = Counter(s["result"] for s in new)
    held_counts = Counter(s["result"] for s in held)
    unresolved_road = ", ".join(details[idx]["name"] for idx in failures["ROAD_DISAGREEMENT_UNVERIFIED"]["location_ids"])
    case_rows = "\n".join(
        f'| {details[s["source_id"]]["name"]} | {s["stratum"]} | {VALIDATION[s["result"]]} | '
        f'{PRICE[s["official_composition"]["result"]]} |'
        for s in samples)
    metric_rows = "\n".join(f'| {level} | {before["levels"][level][CONFIRMED]} | {after["levels"][level][CONFIRMED]} |'
                            for level in ("L1", "L2"))
    examples = "\n".join(
        f'| {label} | {entry["location_count"]} | {entry["failed_r5_count"]} | '
        f'{", ".join(details[idx]["name"] for idx in (entry["location_ids"] or entry["failed_r5_ids"])[:3]) or "—"} |'
        for code, label in FINDINGS.items() for entry in (failures[code],))
    held_rows = "\n".join(f"| {REASONS.get(code, V1_REASONS.get(code, code))} | {n} |"
                          for code, n in sorted(summary["held_reasons"].items(), key=lambda entry: -entry[1]))
    def reviewed_name(rows, status):
        return ", ".join(details[s["source_id"]]["name"] for s in rows if s["result"] == status) or "없음"
    return f"""# 제주 부동산 V2 R5 주거 전유부 시험

2026-11-22 KST · 제주시 745개 · 대장 관계 완비 {summary["register_complete"]}개

1. 위치 충돌 228개 중 서로 다른 물리적 주소로 검증된 사례는 **{failures["VERIFIED_ADDRESS_CONFLICT"]["location_count"]}개**다. 도로명 기재와 실제 위치의 관계가 미검증인 사례는 {failures["ROAD_DISAGREEMENT_UNVERIFIED"]["location_count"]}개({unresolved_road})다.
2. 제주시 동명·도로명 미기재 또는 정규화로 해소되는 표기 차이는 **{summary["location_presentation_present"]}개**에서 관측됐다. 연결 지번의 현황 행 누락까지 포함하면 **{summary["location_any_notation_or_missing"]}개**이고, 그중 별도 실질 충돌이나 구조 근거 부족이 확인되지 않은 사례는 **{alone}개**다. 후자에는 단일 동의 대응 근거를 확보했어도 공식·대장 동명의 일치를 요구하는 V1 R4가 여전히 보류한 사례가 포함된다.
3. 시험에서 **{len(summary["promoted_ids"])}개**가 L1에 추가 확정됐다. 이 중 {len(approved)}개가 V1 R5 위치 충돌에서 전환됐다. 전환 단지는 {", ".join(details[k]["name"] for k in summary["promoted_ids"])}다. 기존 운영 매핑과 대조하면 신규 게시 후보 수는 {len(before["new_mapping_candidate_ids"])} → {len(after["new_mapping_candidate_ids"])}개다.
4. 신규 L1 검증 {len(new)}개에서 병합 위험 신호 {new_counts["POTENTIAL_MERGE"]}개를 확인했다. 주소·신고 실거래·공시 명부 교차 확인 {new_counts["CORROBORATED"]}개, 일부 교차 확인 {new_counts["PARTIAL"]}개({reviewed_name(new, "PARTIAL")}), 독립 근거 부족 {new_counts["INSUFFICIENT"]}개다. 보류 표본 {len(held)}개에서는 병합 위험 신호가 {held_counts["POTENTIAL_MERGE"]}개({reviewed_name(held, "POTENTIAL_MERGE")})였다.
5. **운영 정책 채택을 보류한다.** 이 시험은 R4와 R6의 제약을 유지했다. 추가 확정과 보류 표본에 대한 확인 범위, 출처 간 파생 관계, 동명 미기재가 포함된 대다수 위치 충돌의 기존 R4 범위를 운영 승인에서 개별 검토해야 한다.

## 판정 비교

| 항목 | V1 | 시험 R5 |
| --- | ---: | ---: |
{metric_rows}
| 기존 운영 확정과 충돌 | {len(before["mapping_conflict_ids"])} | {len(after["mapping_conflict_ids"])} |
| 기존 운영에 없는 매핑 후보 | {len(before["new_mapping_candidate_ids"])} | {len(after["new_mapping_candidate_ids"])} |

L1 또는 L2 상태·사유가 바뀐 단지는 {len(summary["changed_ids"])}개다. L1 {summary["held_total"]}개가 보류됐다. 대장 내부에서 주거 전유부 집합을 유일하게 검증하지 못한 단지는 {summary["register_set_not_unique"]}개이고, 공식 단지까지의 대응이 유일하게 검증되지 않은 단지는 {summary["official_set_not_unique"]}개다. 후자의 위치 충돌 집단 내 수는 {summary["location_official_set_not_unique"]}개다.

| L1 보류 사유 | 수 |
| --- | ---: |
{held_rows}

## 확인된 R5 실패 원인

R2·R3를 통과한 공식 후보의 V1 R5 결과를 집계했다. 한 단지에 복수 원인이 있을 수 있다. 검증된 위치 불일치는 행정안전부 도로명 자료가 양쪽 도로명을 서로 다른 필지로 연결하고 그중 하나가 단지의 확인된 관련 지번 범위 밖일 때 기록한다. 세대수 차이는 제주교차로·REB·대장 간 미해결 차이와, 대응된 제주시 행의 집계 차이로 집계했다. 두 범주의 합집합은 위치 충돌에서 {summary["location_household_difference_count"]}개, 전체 R5 실패에서 {summary["credible_r5_household_difference_count"]}개다.

| 관측 근거 | 위치 충돌 228개 | 전체 R5 실패 {summary["credible_r5_failure_total"]}개 | 대표 사례 |
| --- | ---: | ---: | --- |
{examples}

## 독립 검증

첫 10개와 규칙 개발에 직접 사용한 사례를 제외했다. 추가 확정 적격 대상 전수와 보류의 인접 차수·동일 지번·주거와 비주거 혼합·위치 보류·그 밖의 보류를 고정 해시 순으로 유형당 최대 3개 선정했다. 행정안전부 도로명은 표제부별 지번·주소를, 동별 실거래는 단지 식별자·동명·전용면적을 확인한다. 2026년 공시 명부는 공식 단지 세대수와 대장 전유부 관리번호의 일대일 관계를 확인한다. 공시가격 자료와 REB 기본·동 자료는 상류 원천을 공유할 수 있다. 실거래는 거래가 관측된 동과 면적만 검증한다.

| 단지 | 표본 | 검토 결과 | 공시 명부 |
| --- | --- | --- | --- |
{case_rows}

## 재실행 및 산출물

규칙 `{VERSION}` · 실행 `{run_id}`

```sh
root=artifacts/complex-r5-20261122
.venv/bin/python -m scripts.identity.complex_r5_experiment \\
  --capture artifacts/complex-boundary-20261122 \\
  --baseline artifacts/complex-identity-v1-20261122/baseline.json \\
  --expanded artifacts/complex-identity-expanded-20261122 \\
  --molit "$root/molit-holdout-source.json" \\
  --prices "$root/price-holdout-source.json" \\
  --out "$root"
```

- [HTML 보고서](index.html)에서 745개 판정과 표제부·전유부 관계를 검색할 수 있다.
- [격리 SQLite](audit.sqlite3)의 `unit`에는 단지별 전유부 PK를 한 번 저장한다. `residential_unit`, `nonresidential_unit`, `unclassified_unit`에서 용도별 원문과 전용면적을 조회할 수 있다. `title`에는 동별 용도 구성과 전용면적별 수, `complex_decision`에는 양쪽 규칙 판정과 원천 참조가 있다.
- [독립 표본 원본 행과 검토 결과](holdout.json) · [집계와 단지 ID 목록](summary.json) · [재현성 및 운영 읽기 대조](verification.json)
- [공시가격 명부](https://www.data.go.kr/data/3073746/fileData.do) · [실거래 상세자료](https://www.data.go.kr/data/15126468/openapi.do) · [행정안전부 건물 DB](https://business.juso.go.kr/jst/jstAddressDownload?menu=7) · [한국부동산원 동정보](https://www.data.go.kr/data/15106866/fileData.do)
"""


def write_report(args, details, compositions, summary, holdout, inputs, run_id):
    args.out.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_database(args.out, details, compositions, summary, holdout, inputs, run_id)
    write_json(args.out / "summary.json", {"version": VERSION, "run_id": run_id, "inputs": inputs, **summary})
    write_json(args.out / "holdout.json", holdout)
    (args.out / "report.md").write_text(markdown(details, summary, holdout, run_id), encoding="utf-8")
    (args.out / "index.html").write_text(render(args, details, compositions, summary, holdout, run_id), encoding="utf-8")
