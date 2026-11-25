"""Render the V1 validation bundle using the original boundary report layout."""
from __future__ import annotations

from html import escape
import os
from urllib.parse import quote

from scripts.identity.complex_identity_inputs import read_json


STATUS = {
    "CONFIRMED": "확정", "REVIEW_REQUIRED": "검토 필요", "AMBIGUOUS": "복수 후보",
    "CONFLICT": "충돌", "INSUFFICIENT_DATA": "근거 부족",
}
REASONS = {
    "R1_R2_R3_R4_R5_R6": "원천 ID, 주소, 공적 식별자, 주거 구성과 유일성 일치",
    "SOURCE_RESIDENTIAL_SCOPE_CONSISTENT": "제주교차로 동수와 대장 주거동 집합 일치",
    "SOURCE_BUILDING_SCOPE_UNRESOLVED": "제주교차로 동수와 공적 주거동 수의 차이 미해결",
    "SOURCE_SPEC_ERROR_OR_SCOPE_DIFFERENCE": "원천 제원 오류 또는 집계 범위 차이 가능성",
    "SOURCE_BUILDING_COUNT_MISSING": "제주교차로 동수 미확인",
    "ACCESSORY_TITLES_UNOBSERVED": "총괄표제부의 부속동 수에 대응하는 표제부가 일부 없음",
    "REGISTER_HOUSEHOLD_FIELD_DIFFERS": "표제부 세대수 필드와 주거 전유부 수에 차이가 있음",
    "SOURCE_OR_MAPPING_COLLISION": "원천 ID 또는 기존 확정 키 충돌",
    "EXCLUDED_NONRESIDENTIAL": "비주거 또는 부속 표제부를 주거 통계에서 제외",
    "VERIFIED_RESIDENTIAL_MEMBER": "공적 목록과 대장 관계로 확인한 주거동",
    "RECAP_UNAVAILABLE": "총괄표제부 상위 관계 미확인",
    "NONRESIDENTIAL_BUILDINGS_EXCLUDED": "비주거 표제부 제외",
    "NONRESIDENTIAL_UNITS_EXCLUDED": "주거동 안의 비주거 전유부 제외",
    "REGISTER_INCOMPLETE": "완전한 건축물대장 근거 미확보",
    "AREA_CROSSWALK_UNVERIFIED": "공급·전용면적의 원천 간 대응 미검증",
    "COMPARABLE_TRANSACTION_LINK_UNVERIFIED": "실거래 단지·비교 면적형 대응 미검증",
    "CURRENT_MAPPING_CONFLICT": "현재 운영 확정 관계와 충돌",
    "EXACT_PARCEL": "법정동 코드와 지번 일치",
    "REGISTER_RELATED_PARCELS": "대장에 명시된 부속지번 관계",
    "OFFICIAL_IDENTIFIER_AND_NAME": "공식 단지번호 및 정규화 명칭 일치",
    "UNIQUE_RESIDENTIAL_REGISTER_SET": "유일한 주거동 집합과 관리번호 계층 확인",
    "RESIDENTIAL_UNIT_TOTAL_MATCH": "원천·공식 세대수와 주거용 전유부 수 일치",
    "SOURCE_OFFICIAL_HOUSEHOLD_CONFLICT": "제주교차로 세대수와 공식 세대수 불일치",
    "OFFICIAL_REGISTER_LOCATION_CONFLICT": "공식 단지의 도로명·동과 대장 소재지 불일치",
    "OFFICIAL_ID_OR_NAME_UNVERIFIED": "공식 단지 ID 또는 단지명 일치 미확인",
    "EXPLICIT_KCR_COMPLEX_PAGE": "보존된 단지 상세 페이지에 명시된 제주교차로 ID",
    "UNIQUE_OFFICIAL_AND_SOURCE_RELATION": "공식 식별자와 원천 ID 경쟁 관계 없음",
    "LEGAL_PARCEL_MISSING": "정규화 가능한 법정동·지번 미확보",
    "KCR_PAGE_MISSING": "검증 가능한 단지 페이지 미확보",
    "KCR_ID_ABSENT": "확인한 페이지에 명시적 단지 ID 없음",
    "KCR_NOT_ATTEMPTED": "원천 조회 기록 없음",
    "KCR_FETCH_FAILED": "원천 조회 실패 또는 원문 검증 실패",
    "KCR_PROFILE_CONFLICT": "보존된 원천 프로필 또는 내부 주소와 충돌",
    "KCR_ID_CONFLICT": "원천 페이지 헤더의 명시 ID 충돌",
    "KCR_UNSUPPORTED_CATEGORY": "V1 지원 범위 밖의 원천 주택 유형",
    "CANDIDATE_EVIDENCE_UNVERIFIED": "후보는 있으나 확정 근거 부족",
    "OFFICIAL_CANDIDATE_MISSING": "공적 후보 미확보",
    "MULTIPLE_PLAUSIBLE_OFFICIAL_CANDIDATES": "경쟁 공식 후보가 둘 이상",
}


def h(value):
    return escape(str(value if value is not None else "—"))


def reason(code):
    return h(REASONS.get(code, code))


def badge(status):
    color = {"CONFIRMED": "d0", "CONFLICT": "d2"}.get(status, "d1")
    return f'<span class="badge {color}">{STATUS[status]}</span>'


def table(headers, rows):
    head = "".join(f"<th scope=\"col\">{h(value)}</th>" for value in headers)
    body = "".join("<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def relative(path, out):
    return quote(os.path.relpath(path, out), safe="/#")


def comparison(row, link=False):
    idx = row["source_id"]
    title = f'<a href="#case-{h(idx)}">{h(row["name"])}</a>' if link else h(row["name"])
    mappings = [m for m in row["existing_mappings"] if m["valid_to"] is None and m["match_status"] == "CONFIRMED"]
    previous = ", ".join(f'{m["provider"]} {m["identifier_value"]}' for m in mappings) or "확정 매핑 없음"
    return [f'{title}<small>{h(idx)} · {h(row["address"])}</small>', h(previous),
            *(badge(row["levels"][f"L{n}"]["status"]) for n in range(1, 5)), reason(row["levels"]["L1"]["reason"])]


def case_detail(row, evidence, prior, baseline, out):
    idx = row["source_id"]
    statuses = "".join(f'<li>L{n} {badge(level["status"])} {reason(level["reason"])}</li>'
                       for n, level in enumerate(row["levels"].values(), 1))
    rule_rows = [("R1", badge(row["source_rule"]["status"]), reason(row["source_rule"]["reason"])),
                 ("R6", badge(row["uniqueness_rule"]["status"]), reason(row["uniqueness_rule"]["reason"]))]
    for c in row["candidates"]:
        rule_rows.extend((f'{h(c["official_id"])} · {key}', badge(check["status"]), reason(check["reason"]))
                         for key, check in c["rules"].items())
    flags = "".join(f"<li>{reason(flag)}</li>" for flag in row["warnings"] + row["conflicts"])
    buildings = []
    known_titles = {b["title_id"]: b for b in row["normalized_input"]["buildings"]}
    for ref in row["evidence"]["R4"]:
        doc = evidence[ref]
        if doc["kind"] != "REGISTER_HIERARCHY":
            continue
        label = doc["observed"]["label"]
        titles = doc["observed"]["titles"]
        audit_file = doc["reference"].get("file")
        audit = (f'<a href="{relative(prior / audit_file, out)}">수집 페이지·0건 응답 검증</a>'
                 if audit_file else "수집 감사 파일 미확보")
        original = relative(prior / "index.html", out) + f"#case-{idx}"
        buildings.append(f'<h3>{h(label)}</h3><p>{audit}'
                         f' · <a href="{original}">원 보고서 동·호 관계</a></p>')
        if not titles:
            buildings.append('<p class="zero">직접 조회 표제부 0건</p>')
            continue
        buildings.append(table(("상위 관리번호", "표제부", "부속지번·제주시 지번", "주거 / 비주거 / 용도미상 전유부", "동별 판정"), (
            (h(title["recap_pk"]), f'{h(title["dong"] or title["name"])}<small>{h(title["title_pk"])}</small>',
             "<br>".join(h(lot) for lot in known_titles[title["title_pk"]]["attached_parcels"])
             + f'<small>{h(title.get("city_physical_parcel_hint"))}</small>',
             " / ".join(h(known_titles[title["title_pk"]][field])
                        for field in ("residential_units", "nonresidential_units", "unknown_units")),
             reason(row["buildings"][title["title_pk"]]["reason"])) for title in titles
        )))
    sources = []
    for ref in dict.fromkeys(ref for ids in row["evidence"].values() for ref in ids):
        fact = evidence[ref]
        reference = fact["reference"]
        label = f'{fact["provider"]} · {fact["kind"]} · {fact["source_key"]}'
        file = reference.get("file")
        path = baseline if reference.get("dataset") == "baseline" else prior / file if file else None
        link = f'<a href="{relative(path, out)}">{h(label)}</a>' if path else h(label)
        sources.append(f'<li>{link}<small>{h(reference.get("uri") or reference.get("row"))} · {h(ref[:12])}</small></li>')
    legacy = "".join(f'<li>레거시 매핑 행 {h(m["id"])} · {h(m["provider_code"])} · {h(m["evidence_note"])}</li>'
                     for m in row["legacy_audit"])
    sample = row["previous_study"]
    normalized = row["normalized_input"]
    officials = ", ".join(str(c["building_count"]) for c in normalized["official_candidates"])
    return f"""<details id="case-{h(idx)}" class="case"><summary><span class="case-name">{h(row['name'])}</span>
       <span class="case-summary">{h(idx)} {badge(row['levels']['L1']['status'])}</span></summary>
       <div class="case-content"><div class="evidence"><div><h3>이전 조사</h3><p>{h(sample['decision'])}</p>
       <p>{h(sample['support'])}</p><p>{h(sample['conflict'])}</p></div>
       <div><h3>V1 판정</h3><ul>{statuses}</ul>
       <p>제주교차로 {h(normalized['source_buildings'])}동 · {h(normalized['source_households'])}세대.
       공식 주거동 {h(officials)}동. 기존 검증 KCR 면적형 {row['verified_kcr_area_types']}개.</p>
       <ul>{flags}</ul></div></div>
       <h3>규칙별 판정</h3>{table(('규칙', '결과', '사유'), rule_rows)}
       <div class="parcel"><h3>지번 → 총괄표제부 → 표제부 → 전유부</h3>{''.join(buildings)}</div>
       <details><summary>원천 및 기존 매핑 감사</summary><ul>{legacy}{''.join(sources)}</ul></details>
       </div></details>"""


def render(bundle, prior, baseline, out):
    run, facts = bundle["run"], bundle["evidence"]
    metrics = run["summary"]
    rows = {row["source_id"]: row for row in run["results"]}
    sample_rows = [rows[idx] for idx in run["sample_ids"]]
    counts = {
        "전체 후보": metrics["total"], "단지 정체성 확정": metrics["distribution"]["L1"].get("CONFIRMED", 0),
        "주거동 범위 확정": metrics["distribution"]["L2"].get("CONFIRMED", 0),
        "기존 확정과 동일": metrics["existing_same"], "신규 확정 후보": len(metrics["new_candidates"]),
    }
    headings = ("단지", "기존 운영 확정", "L1 정체성", "L2 주거동", "L3 면적형", "L4 실거래", "L1 사유")
    distribution = table(("연결 수준", *STATUS.values()),
                         ([h(level), *(h(values.get(status, 0)) for status in STATUS)]
                          for level, values in metrics["distribution"].items()))
    contribution = table(("규칙", "확정 경로 단지 수"),
                         ((h(k), h(v)) for k, v in metrics["rule_contribution"].items()))
    reasons = table(("L1 보류 사유", "건수"), ((reason(k), h(v)) for k, v in
                    sorted(metrics["reasons_l1"].items(), key=lambda item: (-item[1], item[0]))))
    changes = [rows[idx] for idx in metrics["new_candidates"] + metrics["mapping_conflicts"]]
    delta = table(headings, (comparison(row, row["source_id"] in run["sample_ids"]) for row in changes))
    template = (prior / "template.html").read_text(encoding="utf-8")
    values = {
        "TITLE": "단지 식별 및 자동 확정 검증",
        "SUBTITLE": f'관리자 검토용 · {h(run["rule_version"])} · 2026-11-22 KST',
        "CONCLUSION": "보존 원문과 공적 기록을 대조한 읽기 전용 결과입니다. 고객 통계에는 기존 운영 정책이 적용됩니다.",
        "CARDS": "".join(f"<div><strong>{h(value)}</strong><span>{h(label)}</span></div>" for label, value in counts.items()),
        "TYPES": "",
        "FINDINGS": "",
        "COMPARISON": table(headings, (comparison(row, True) for row in sample_rows)),
        "QA": "단지 정체성, 주거동 범위, 면적형, 실거래 연결은 각각 심사합니다. 이전 실험과 운영 매핑은 사례 상세에서 확인할 수 있습니다.",
        "CASES": "".join(case_detail(row, facts, prior, baseline, out) for row in sample_rows)
                 + '<section class="block" id="distribution"><h2>전체 후보 판정</h2>'
                 + distribution + '<h3>신규 확정 후보 및 기존 확정 충돌</h3>' + delta
                 + f'<p>기존 확정과 충돌 {len(metrics["mapping_conflicts"])}건</p>'
                 + '<h3>확정 경로별 기여</h3><p class="muted">R1–R6는 필수 조건이므로 같은 확정 건을 함께 셉니다.</p>'
                 + contribution + reasons
                 + '<details><summary>전체 후보 비교표</summary>'
                 + table(headings, (comparison(row, row["source_id"] in run["sample_ids"]) for row in rows.values()))
                 + '</details></section>',
        "METHOD": f'<p>근거 묶음 실행 ID <code>{h(run["run_id"])}</code></p>'
                  f'<p>후보 코호트 {h(run["cohort_at"])} · 매핑 및 원문 기준선 {h(run["observed_at"])}</p>',
        "SOURCES": '<li><a href="decisions.json">V1 판정·후보·근거 JSON</a></li>'
                   f'<li><a href="{relative(baseline, out)}">기존 매핑 및 제주교차로 원문 참조 기준선</a></li>'
                   f'<li><a href="{relative(prior / "report.md", out)}">기존 경계 실험 보고서</a></li>'
                   f'<li><a href="{relative(prior / "sha256.txt", out)}">기존 원천 파일 해시</a></li>',
    }
    for label, value in values.items():
        template = template.replace(f"@@{label}@@", value)
    return (template.replace('<div class="types"></div><div class="findings"></div>', "")
            .replace("</style>", ".method code{overflow-wrap:anywhere}\n</style>")
            .replace('표제부와 전유부 수는 원천 대표지번의 API 응답이다. 부속지번 확인과 상세 근거는 단지명을 선택하면 볼 수 있다.',
                     '단지명을 선택하면 이전 조사, 적용 규칙, 주거동 포함·제외 근거를 볼 수 있습니다.')
            .replace('<a href="#sources">출처</a>', '<a href="#distribution">전체 판정</a><a href="#sources">출처</a>')
            .replace('<p><a href="report.md">Markdown 보고서</a> · <a href="analysis.json">사례 및 전유부 분석 JSON</a> · <a href="sha256.txt">원천 파일 해시</a> · <a href="raw/db-selected.json">운영 DB 읽기 스냅샷</a></p>', ""))
