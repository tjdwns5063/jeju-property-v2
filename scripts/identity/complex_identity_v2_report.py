"""Render the complete offline report and the frozen run summary."""
from pathlib import Path

from scripts.identity.complex_identity_v2 import encode

STATES = {
    "FULL_SCOPE": "전체 범위 확정",
    "PARTIAL": "부분 관계 확인",
    "MULTIPLE_OFFICIAL": "복수 공식 단지 대응",
    "COMPETING": "경쟁 후보 존재",
    "CONFLICT": "결정적 충돌",
    "INSUFFICIENT": "근거 부족",
}
REASONS = {
    "DISJOINT_OFFICIAL_SETS_COVER_SOURCE_FOOTPRINT": "서로소인 공식 주거 집합이 원천 세대수·동수와 일치",
    "EXACT_RESIDENTIAL_SET_AND_SOURCE_SPECIFICATIONS": "주거 전유부 집합 및 원천 제원 일치",
    "KCR_SOURCE_ID_UNVERIFIED": "제주교차로 원천 ID 미검증",
    "KCR_PARCEL_MISSING": "원천 지번 미확인",
    "REGISTER_MISSING_OR_INCOMPLETE": "대장 결측 또는 범위 검증 미완료",
    "OFFICIAL_CANDIDATES_MISSING": "공식 후보 미확보",
    "PRICE_ROSTER_MISSING": "후보에 연결된 공시 명부 없음",
    "REGISTER_USE_UNCLASSIFIED": "대장 전유부 용도 미분류",
    "KCR_FOOTPRINT_ADDRESS_UNVERIFIED": "원천 지번과 주거동 범위 관계 미확인",
    "KCR_HOUSEHOLDS_SCOPE_UNVERIFIED": "원천 세대수와 관측 범위 차이",
    "KCR_BUILDING_COUNT_SCOPE_UNVERIFIED": "원천 동수 누락 또는 관측 범위 차이",
    "REGISTER_RESIDENTIAL_SCOPE_DIFFERS": "대장 주거 전유부 전체와 확인 범위 차이",
    "COMPETING_KCR_IDS": "공식 ID 또는 주거 표제부를 공유하는 원천 ID",
    "OFFICIAL_IDS_SHARE_UNITS_OR_TITLES": "별도 공식 ID가 전유부 또는 주거 표제부 공유",
    "OPERATING_MAPPING_CONFLICT": "기존 확정 운영 매핑과 충돌",
    "UNRESOLVED_OFFICIAL_CANDIDATES": "경쟁 공식 후보를 배제할 근거 부족",
    "REGISTER_RELATION_CONFLICT": "건축물대장 계층 관계 충돌",
    "OFFICIAL_CATALOG_ID_CONFLICT": "동일 공식 코드의 원본 기본정보 충돌",
    "PRICE_ROSTER_ASSIGNMENT_AMBIGUOUS": "공식 ID와 공시 명부 코드 대응이 유일하지 않음",
    "ROSTER_UNIT_PARCEL_OUTSIDE_FOOTPRINT": "공시 전유부 지번이 확인된 주거동 범위 밖에 있음",
    "SOURCE_OR_OFFICIAL_PARCEL_UNVERIFIED": "후보 지번과 관측 주거 표제부의 관계 미확인",
    "SOURCE_NAME_UNVERIFIED": "원천 이름과 공식 후보·표제부 이름의 관계 미확인",
    "OFFICIAL_APPROVAL_UNVERIFIED": "공식·표제부 사용승인일 미기재 또는 차이",
    "ROAD_SUPPORT_MISSING": "동별 도로명주소 일치 근거 부족",
    "OFFICIAL_ROAD_POINTS_TO_OTHER_RESIDENTIAL_TITLE": "공식 도로명이 다른 주거 표제부를 가리킴",
    "UNIT_AREA_CONFLICT": "동일 관리번호의 전용면적 충돌",
    "UNIT_USE_CONFLICT": "공시 명부 관리번호의 주거용도 또는 상위 관계 미검증",
    "PRICE_UNIT_ID_DUPLICATE_OR_MISSING": "공시 명부 관리번호 누락 또는 중복",
    "REGISTER_SCOPE_INCOMPLETE": "관측 대장의 범위 검증 미완료",
    "MULTI_TITLE_REGISTER_CHAIN_UNVERIFIED": "복수 주거동의 공통 상위 대장 관계 미검증",
    "OFFICIAL_DONG_SCOPE_UNVERIFIED": "공식 동 목록과 주거 표제부의 일대일 관계 미확인",
    "OFFICIAL_RESIDENTIAL_SET_INCOMPLETE": "공식 세대수 또는 주거 전유부 집합 불일치",
}


def render(out, bundle, holdout, source):
    cases = bundle["cases"]
    summary = bundle["summary"]
    for r in cases:
        s = source[r["id"]]
        r["units"] = [[pk, u["verified_title"], u["use"], u["private_area_m2"], u["bucket"]]
                      for pk, u in s["units"].items()]
    report = {**bundle, "state_labels": STATES, "reason_labels": REASONS,
              "independent": {"selection": holdout["selection"], "accuracy": holdout["accuracy"]}}
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    (out / "index.html").write_text(template.replace("/* DATA */", encode(report).replace("<", "\\u003c")),
                                    encoding="utf-8")
    lines = [
        "# 제주 단지 식별 관계 엔진 V2", "",
        f"보존 코호트 {summary['cohort']}개 · 규칙 `{bundle['rule_version']}`",
        f"실행 ID `{bundle['run_id']}`", "",
        "| 판정 엔진 | L1 정체성 | L2 주거동 범위 |",
        "| --- | ---: | ---: |",
    ]
    for key, label in (("original_v1", "최초 V1"), ("v1", "확장 V1"), ("r5", "개선 R5"), ("v2", "관계 V2")):
        a = summary["levels"][key]
        lines.append(f"| {label} | {a['L1']} | {a['L2']} |")
    lines.extend([
        "", "V2 L1은 전체 주거동 범위까지 확인한 단일 공식 ID만 집계했다. "
        "V2 L2는 전체 주거동 집합을 확인한 1:N도 포함한다. V2 통계 게이트는 비교 단위가 별도 검증될 때까지 제외한다.", "",
        "## 판정 결과", "",
    ])
    lines.extend(f"- {label} {summary['states'].get(key, 0)}개" for key, label in STATES.items())
    lines.extend([
        f"- 1:N {summary['relationships'].get('1:N', 0)}개. N:1 경쟁 소속 {summary['relationships'].get('N:1', 0)}개",
        f"- 부분 주거 범위 확인 {summary['partial_scope']}개",
        f"- 운영 확정 REB 연결이 없는 신규 1:1 후보 {len(summary['new_1to1_vs_operations'])}개",
        f"- 기존 운영 매핑과 충돌 {len(summary['operating_conflicts'])}개",
        f"- 표제부 또는 전유부 결측 {summary['missing_register']}개. 미완전 대장 {summary['incomplete_register']}개",
        f"- 관련 지번에서 공시 행 미관측 {summary['missing_price_at_parcels']}개",
        f"- 공식 후보에 연결된 공시 명부 결측 {summary['missing_price']}개. 공식 후보 없음 {summary['no_official_candidate']}개",
        "", "공시 명부 기준일은 2026-01-01이고, 월간 건축물대장은 2026-10 자료다. 시점 차이의 원인이 확인되지 않으면 관련 차이를 보류 사유로 기록한다.",
        "", "### 주요 보류 사유", "",
    ])
    for reason, count in sorted(summary["reasons"].items(), key=lambda item: (-item[1], item[0]))[:12]:
        lines.append(f"- {REASONS[reason]} {count}개")
    lines.extend(["", "### 개선 R5 대비 신규 해결", ""])
    gains = set(summary["r5_gains"])
    new = set(summary["new_1to1_vs_operations"])
    lines.extend(f"- {r['name']} · [{r['id']}](index.html#{r['id']}) · REB {r['v2']['proposed_official_id']}"
                 for r in cases if r["id"] in gains)
    if not gains:
        lines.append("해당 사례 0개.")
    lines.extend(["", "### 운영 확정 REB 연결이 없는 1:1 후보", ""])
    lines.extend(f"- [{r['name']} {r['id']}](index.html#{r['id']}) · REB {r['v2']['proposed_official_id']}"
                 for r in cases if r["id"] in new)
    lines.extend([
        "", "### 개선 R5 확정 중 V2 보류", "",
        f"{len(summary['r5_holds'])}개. V2는 원천 제원, 주소, 경쟁 관계와 검증된 공시 전유부 범위를 함께 요구한다. "
        "표에서 판정 사유를 확인할 수 있다.",
        "", "| 제주교차로 | 판정 | 사유 |", "| --- | --- | --- |",
    ])
    for r in cases:
        if r["id"] in summary["r5_holds"]:
            state = r["v2"]["state"]
            lines.append(f"| [{r['name']} {r['id']}](index.html#{r['id']}) | {STATES[state]} | "
                         f"{', '.join(REASONS[f] for f in r['v2']['reasons'])} |")
    lines.extend(["", "### 고정 20개 회귀", "", "| 제주교차로 | 실험 검토 | V2 | V2 근거 또는 보류 사유 |",
                  "| --- | --- | --- | --- |"])
    for entry in bundle["regression"]:
        state = entry["v2"]["state"]
        flags = ", ".join(REASONS[f] for f in entry["v2"]["reasons"])
        lines.append(f"| [{entry['name']} {entry['id']}](index.html#{entry['id']}) | "
                     f"{entry['experimental']['status']} | {STATES[state]} | {flags} |")
    lines.extend([
        "", "전체 미해결 사례는 [전체 745개 HTML](index.html)의 판정 필터 및 "
        "[기계 판독용 판정](decisions.json)에 있다.", "", "## 독립 정확도", "",
        f"시드 `{holdout['seed']}`로 모집단 {holdout['population']['eligible']}개에서 무작위 두 층과 "
        f"위험 추가 층을 선정했다. 중복을 정리한 {len(holdout['reviewed'])}개의 검토 기록은 "
        "[독립 검증 표본](independent-review.json)에 있다.", "",
        "| 표본 층 | 모집단 | 선정 |", "| --- | ---: | ---: |",
    ])
    strata = {"random_confirmed": "무작위 확정군", "random_held": "무작위 보류군",
              "multiple_official_candidates": "복수 공식 후보", "multiple_source_ids": "복수 원천 ID",
              "adjacent_phases": "인접 차수", "mixed_use": "혼합용도"}
    for key, label in strata.items():
        plan = holdout["selection"][key]
        lines.append(f"| {label} | {plan['population']} | {len(plan['selected_ids'])} |")
    lines.extend([
        "", f"표본 중 {sum(bool(r['address_support']) for r in holdout['reviewed'])}개에서 도로명주소가, "
        f"{sum(bool(r['sales_support']) for r in holdout['reviewed'])}개에서 거래 기록이 확인 범위의 일부를 뒷받침했다.",
        "", "잘못된 병합, 잘못된 공식 ID 연결, 주거동 범위 누락의 **정확도는 측정 불가**다. "
        "행안부 도로명 건물 정보와 MOLIT 거래 관측은 주소와 거래 식별자를 보강한다. "
        "독립 공식 ID 대응표, 전체 주거동 목록과 사람의 재검토 결과가 확보되어야 오류율을 측정할 수 있다.",
        "", "## 재현 자료", "",
        "- [전체 HTML](index.html)",
        "- [판정 JSON](decisions.json)",
        "- [감사 그래프 JSONL gzip](graph.jsonl.gz)",
        "- [독립 검증 표본](independent-review.json)",
        "",
    ])
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
