"""Render the original V1 report layout for a before/after cohort comparison."""
from __future__ import annotations

from collections import defaultdict

from scripts.identity.complex_identity_report import badge, case_detail, h, reason, relative, table

OPERATIONS = {"recap": "총괄표제부", "title": "표제부", "basis": "기본개요", "attached": "부속지번",
              "unit": "전유부", "area": "전유공용면적"}
REGISTER = {
    "PRESERVED_REGISTER_COMPLETE": "기존 원문 검증 완료",
    "RELATION_COMPLETE": "월간 대장 관계 복원 완료",
    "RELATION_INCOMPLETE": "대장 행 확인 · 관계 불완전",
    "ZERO_REGISTER_ROWS": "월간 대장 조회 0건",
    "NO_VERIFIED_PARCEL": "지번 미검증 · 대장 조회 미실시",
    "REGISTER_NOT_ATTEMPTED": "대장 조회 미실시",
}
API = {"PRESERVED": "기존 원문", "COMPLETE": "6종 조회 성공", "COMPLETE_ZERO": "6종 응답 0건",
       "PARTIAL": "일부 페이지 확인",
       "FAILED": "실패", "NOT_ATTEMPTED": "미실시"}
ADDRESS = {"PRESERVED_PARCEL": "기존 주소 근거", "VERIFIED_EXACT_PUBLIC_ADDRESS": "공적 주소와 지번 일치",
           "VERIFIED_EXACT_SUPPLY_ADDRESS": "분양공고의 공급지번과 일치", "SOURCE_PARCEL_NOT_STATED": "원천 지번 기재 없음",
           "STATED_PARCEL_UNCORROBORATED": "기재 지번의 공적 대조 미확인",
           "ROAD_ADDRESS_CONVERSION_NOT_FOUND": "공식 주소 변환 결과 미확인",
           "PARCEL_CONFLICT": "지번 증거 간 충돌", "SOURCE_PROFILE_CONFLICT": "원천 프로필 충돌"}
NEXT = {
    "LEGAL_PARCEL_MISSING": "원천 ID가 명시된 지번 또는 도로명 주소 근거 확보",
    "REGISTER_INCOMPLETE": "월간 대장의 결측 관리번호·부속지번·전유부를 최신 대장과 대조",
    "OFFICIAL_CANDIDATE_MISSING": "공식 단지 코드 및 대상 범위 확인",
    "CANDIDATE_EVIDENCE_UNVERIFIED": "아래 R2–R5 미충족 근거를 대조",
    "UNRESOLVED_DECISIVE_CONFLICT": "도로명·동 표기, 상위 관리번호, 세대수 차이의 출처를 대조",
    "SOURCE_OR_MAPPING_COLLISION": "중복 원천 ID 및 기존 매핑의 대상 범위를 확인",
    "MULTIPLE_PLAUSIBLE_OFFICIAL_CANDIDATES": "공식 후보별 지번·동 집합을 분리해 확인",
    "SOURCE_BUILDING_SCOPE_UNRESOLVED": "원천 동수에 포함된 주거동과 부속시설 범위를 확인",
}


def case_row(row, bundle, item, register, address, capture, previous, out):
    idx = row["source_id"]
    if idx in bundle["run"]["sample_ids"]:
        return case_detail(row, bundle["evidence"], capture, previous / "baseline.json", out)
    case = row["normalized_input"]
    l1, l2 = row["levels"]["L1"], row["levels"]["L2"]
    status = item["register_state"]
    title_id_list = {b["title_id"]: b for b in case["buildings"]}
    units = defaultdict(list)
    for unit in (register or {}).get("units", ()):
        units[unit["title_pk"]].append(unit)
    title_rows = []
    for title in (register or {}).get("buildings", ()):
        pk = title["title_pk"]
        b = title_id_list.get(pk)
        if not b:
            continue
        representative = " · ".join(h(unit["unit_pk"]) for unit in units[pk][:3])
        title_rows.append((h(b["parcel"]), h(b["parent_id"]),
                           f'{h(title["dong"] or title["name"])}<small>{h(pk)} · {h(title["road"])}</small>',
                           f'{b["residential_units"]} / {b["nonresidential_units"]} / {b["unknown_units"]}'
                           f'<small>{representative}</small>',
                           "<br>".join(h(key) for key in b["attached_parcels"])))
    raw = (f'<a href="registers/{h(case["parcel"])}.json">대장 관리번호·전유부 연결 전체 JSON</a>'
           if register else "")
    graph = '<ul class="graph">' + "".join(
        f'<li><div><b>지번</b><small>{lot}</small><b>상위 관리번호</b><small>{parent}</small></div>'
        f'<div class="graph-title">표제부<small>{title}</small></div>'
        f'<div><b>전유부</b><small>주거 / 비주거 / 용도 미상</small>{units}</div>'
        f'<div><b>부속지번</b><small>{attached or "—"}</small></div></li>'
        for lot, parent, title, units, attached in title_rows) + '</ul>' if title_rows else ""
    candidates = []
    for candidate in row["candidates"]:
        candidates.append([h(candidate["official_id"]), *(
            badge(value["status"]) + f'<small>{reason(value["reason"])}</small>'
            for value in candidate["rules"].values())])
    reference = ("<details><summary>주소 확인 출처</summary><ul>" +
                 "".join(f'<li>{h(f["provider"])} · {h(f["lot"])} · {h(f.get("road"))}'
                         f'<small>{h(f.get("row") or f.get("uri"))}</small></li>'
                         for f in address["public_records"]) + "</ul></details>"
                 if address and address["public_records"] else "")
    notes = sorted({NEXT[level["reason"]] for level in (l1, l2) if level["reason"] in NEXT})
    checks = (register or {}).get("unit_checks", {})
    flags = list((register or {}).get("audit_issues", [])) + list(row["conflicts"])
    flags.extend(f"{key} ({value if isinstance(value, int) else len(value)})" for key, value in checks.items() if value)
    flag_list = "<ul>" + "".join(f"<li>{h(flag)}</li>" for flag in flags) + "</ul>" if flags else ""
    return f"""<details id="case-{h(idx)}" class="case" data-search="{h(row['name'] + ' ' + (row['address'] or '') + ' ' + idx)}">
    <summary><span class="case-name">{h(row['name'])}</span><span class="case-summary"><span>{h(idx)}</span>{badge(l1['status'])}</span></summary>
    <div class="case-content"><div class="evidence">
      <div><h3>주소와 근거</h3><p>{h(address['address'] if address else row['address'])} → {h(case['parcel'])}</p>
      <p>{h(ADDRESS[item['address_state']])} · {h(REGISTER[status])} · API {h(API[item['api_state']])}</p>
      <p>{' · '.join(f'{OPERATIONS[key]} {value:,}' for key, value in item['counts'].items())}</p>{reference}</div>
      <div><h3>판정 변화</h3><p>L1 {badge(item['previous_l1']['status'])} → {badge(l1['status'])} {reason(l1['reason'])}</p>
      <p>L2 {badge(item['previous_l2']['status'])} → {badge(l2['status'])} {reason(l2['reason'])}</p>
      <p>원천 {h(case['source_households'])}세대 · {h(case['source_buildings'])}동. 공식 ID {h(row['proposed_official_id'])}.</p>
      {''.join(f'<p>검증할 항목 · {h(note)}</p>' for note in notes)}</div></div>
      <div class="parcel"><h3>지번 → 건축물 → 전유부</h3>{graph}<p>{raw}</p>{flag_list}</div>
      {table(('공식 단지 ID', 'R2 지번', 'R3 식별', 'R4 주거동', 'R5 구조'), candidates) if candidates else '<p>공식 후보 자료가 없습니다.</p>'}
    </div></details>"""


def render_expanded(previous, bundle, summary, registers, addresses, holdout, capture, previous_root, out):
    run = bundle["run"]
    rows = {r["source_id"]: r for r in run["results"]}
    old = {r["source_id"]: r for r in previous["results"]}
    total = len(rows)

    def metrics(doc):
        return (sum(r["normalized_input"]["register_complete"] for r in doc["results"]),
                *(doc["summary"]["distribution"][level].get("CONFIRMED", 0) for level in ("L1", "L2")),
                doc["summary"]["existing_same"], len(doc["summary"]["new_candidates"]),
                doc["summary"]["distribution"]["L1"].get("CONFLICT", 0), len(doc["summary"]["mapping_conflicts"]))

    before, after = metrics(previous), metrics(run)
    labels = ("대장 관계 완비", "L1 단지 정체성", "L2 주거동 범위", "기존 운영 확정 재확인",
              "신규 운영 매핑 후보", "L1 전체 충돌", "기존 운영 매핑 충돌")
    comparison = table(("항목", "기존 V1", "근거 확대 후", "변화"), (
        (h(label), f"{a:,}" + (f" ({a/total:.1%})" if n < 3 else ""),
         f"{b:,}" + (f" ({b/total:.1%})" if n < 3 else ""), f"{b-a:+,}")
        for n, (label, a, b) in enumerate(zip(labels, before, after))))
    collection = table(("대장 근거 상태", "기존 V1", "근거 확대 후"), (
        (h(label), h({"PRESERVED_REGISTER_COMPLETE": before[0], "REGISTER_NOT_ATTEMPTED": 683,
                     "NO_VERIFIED_PARCEL": 52}.get(state, 0)), h(summary["register_states"].get(state, 0)))
        for state, label in REGISTER.items()))
    calls = summary["api_calls"]
    path = previous_root / "index.html"
    key_cases = dict.fromkeys(run["summary"]["new_candidates"] + run["sample_ids"] + summary["existing_mapping_conflicts"])
    review = table(("단지", "기존 L1", "근거 확대 후 L1", "L2", "판정 사유"), (
        (f'<a href="#case-{h(idx)}">{h(rows[idx]["name"])}</a>', badge(old[idx]["levels"]["L1"]["status"]),
         badge(rows[idx]["levels"]["L1"]["status"]), badge(rows[idx]["levels"]["L2"]["status"]),
         reason(rows[idx]["levels"]["L1"]["reason"])) for idx in key_cases))
    outcomes = table(("L1 미확정 사유", "건수"), (
        (reason(code), count) for code, count in sorted(run["summary"]["reasons_l1"].items(), key=lambda item: -item[1])))
    samples = table(("표본군", "단지", "행정안전부 지번·도로명 교차 확인", "일치 도로명"), (
        (h("신규 L1" if r["group"] == "NEW_L1" else "미확정"),
         f'<a href="#case-{h(r["source_id"])}">{h(r["name"])}</a>',
         h({"MATCH": "일치", "DIFFERENT_ROADS": "차이 확인", "INSUFFICIENT": "근거 미확보"}[r["result"]]),
         h(", ".join(r["matched_roads"]))) for r in holdout))

    values = {
        "SUBTITLE": "제주시 745개 후보 · 2026-11-22 KST · 관리자 검토",
        "TITLE": "단지 식별 V1 근거 확대 및 재판정",
        "CONCLUSION": f'같은 745개 후보를 재판정했습니다. L1 {before[1]} → {after[1]}개, L2 {before[2]} → {after[2]}개가 확정됐습니다.',
        "CARDS": "".join(f'<div><strong>{b:,}</strong><span>{h(label)} · 기존 {a:,}</span></div>'
                         for label, a, b in zip(labels[:5], before, after)),
        "TYPES": "",
        "FINDINGS": "",
        "COMPARISON": comparison + '<h3>대장 근거 상태</h3>' + collection
                      + f'<p class="caption">실시간 API {calls["attempts"]:,}회 중 {calls["validated_pages"]:,}페이지 검증, '
                        f'{calls["failures"]:,}회 실패. 확인된 대상 부재 {summary["target_absence_verified"]}개.</p>'
                      + '<h3>주요 단지 및 운영 매핑 비교</h3>' + review + outcomes
                      + '<h3>최초 10개를 제외한 주소 교차 검증</h3>' + samples,
        "QA": f'공식 후보 ID가 하나인 미확정 {len(summary["one_official_unconfirmed"]):,}개. '
              '월간 대장의 0건은 해당 판본의 직접 지번 조회 결과입니다.',
        "CASES": '<p><label for="case-filter">단지 검색</label> <input id="case-filter" type="search" '
                 'placeholder="단지명, 주소 또는 ID"> <span id="shown" aria-live="polite">745개</span></p>'
                 + "".join(case_row(row, bundle, summary["cases"][idx], registers.get(row["normalized_input"]["parcel"]),
                                    addresses.get(idx), capture, previous_root, out) for idx, row in rows.items()),
        "METHOD": f'<p>규칙 {h(run["rule_version"])} · 실행 ID <code>{h(run["run_id"])}</code></p>'
                  '<p>건축HUB 2026년 10월분 6종의 전국 ZIP 무결성을 확인하고 제주시 행을 대조했습니다. '
                  '기존 10개는 보존 원문으로 회귀 검증했습니다. 행정안전부 2026년 10월 건물 DB와 공적 주소 자료를 사용했습니다.</p>',
        "SOURCES": f'<li><a href="{relative(path, out)}">이전 V1 HTML</a></li>'
                   + "".join(f'<li><a href="{url}">{label}</a></li>' for url, label in (
                       ("report.md", "완료 보고서"), ("decisions.json", "후보별 V1 판정과 근거"),
                       ("collection-summary.json", "수집 집계 및 후보별 조회 상태"),
                       ("register-sources.json", "월간 자료 해시·제주시 추출 건수"),
                       ("addresses.json", "주소 52개 검증 로그"), ("mapping-conflicts.json", "운영 확정 관계 대조"),
                       ("holdout.json", "독립 주소 교차 확인 표본"),
                       ("r5-location-diagnostics.json", "R5 위치 대조 세부 집계"))),
    }
    template = (capture / "template.html").read_text(encoding="utf-8")
    for key, value in values.items():
        template = template.replace(f"@@{key}@@", value)
    return (template.replace("제주 부동산 V2 · 단지 식별 실험", "제주 부동산 V2 · 단지 식별 재판정")
            .replace('<div class="types"></div><div class="findings"></div>', "")
            .replace("실험 요약", "재판정 요약").replace("사례 비교", "기존 V1과 근거 확대 후 비교")
            .replace('표제부와 전유부 수는 원천 대표지번의 API 응답이다. 부속지번 확인과 상세 근거는 단지명을 선택하면 볼 수 있다.',
                     '모든 비율의 분모는 제주시 후보 745개입니다.')
            .replace('<p><a href="report.md">Markdown 보고서</a> · <a href="analysis.json">사례 및 전유부 분석 JSON</a> · '
                     '<a href="sha256.txt">원천 파일 해시</a> · <a href="raw/db-selected.json">운영 DB 읽기 스냅샷</a></p>', "")
            .replace("</style>", """
.case[hidden]{display:none}
#case-filter{max-width:100%;margin:8px 0;padding:6px;border:1px solid var(--line);border-radius:5px}
#comparison h3{margin-top:16px}
.graph>li+li{margin-top:8px}
.method code,.case-content li{overflow-wrap:anywhere}
</style>""")
            .replace("  target.scrollIntoView();", "  target.hidden = false;\n  target.scrollIntoView();")
            .replace("</script>", """
document.getElementById('case-filter').addEventListener('input', event => {
  const term = event.target.value.trim().toLocaleLowerCase();
  let shown = 0;
  document.querySelectorAll('details.case').forEach(item => {
    const source = item.dataset.search || item.querySelector('summary').textContent;
    item.hidden = !source.toLocaleLowerCase().includes(term);
    if (!item.hidden) shown++;
  });
  document.getElementById('shown').textContent = shown + '개';
});
</script>"""))
