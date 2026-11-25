# 단계 3A — 단지 연결 및 가격 화면 착수 조사

조사 시각: 2026-11-19 00시경 KST. 운영 DB는 읽기 전용으로 조회했다. 연결값, 스키마, 수집 일정과 V1은 변경하지 않았다.

## 연결 현황과 근거

`complex`의 제주교차로 ID 보유 단지 745개 중 현재 MOLIT 확정 연결은 0개다. 기존 현재 확정 KCR ID 566개와 REB ID 566개는 MOLIT 식별자의 근거가 아니다. `scripts/identity/molit_mapping_candidates.py`의 엄격 모드에서 이름·시·동·지번 일치 및 양방향 유일성으로 검토 후보 327개를 찾았다. 이들은 DB에 저장된 후보가 아니며, 그 외 418개는 이 방법으로 후보가 발견되지 않은 단지다. 다른 방식의 후보 가능성까지 배제한 수가 아니다. MOLIT 측은 지번이 있는 현재 원천 ID 1,083개 중 상충 프로필이 없었다. 주소 파싱에 성공한 KCR 단지는 524개다.

예: 건입미화 `apt_idx=1037827`, 제주시 건입동 1044-8과 MOLIT `(50110, 50110-401)`의 이름·동·지번이 일치한다. 이 일치는 검토 출발점일 뿐 동일성의 독립 증거가 아니다. 이름이나 주소 일치만으로 확정하지 않는다. 실제 독립 근거로 두 원천 식별자를 같은 건물에 연결하는 신뢰 가능한 원문 또는 각 식별자에서 독립적으로 확인 가능한 공적 건물 식별 근거가 필요하다. 해당 근거의 유효성과 적용 범위를 이번 조사에서 확인하지 못했으므로 확정 사례를 만들지 않았다. 원천 자료의 취득 시각, 식별자, 해당 부분, 해시와 검토 결론을 보존해야 한다.

## 최소 구조와 적용 조건

기존 `v2.complex_mapping`은 `complex_id`, `provider`, `identifier_type`, `scope_key`, `identifier_value`, `match_status`(CANDIDATE/CONFIRMED/REJECTED), `match_method`, `evidence_reference`, `reviewed_event_reference`, `policy_version`, 유효 기간을 제공한다. MOLIT 키는 `(scope_key, identifier_value)=(sgg_cd, apt_seq)`다. 현재 확정 원천 키에 대한 부분 유일 인덱스가 있다. 미연결은 확정 또는 검토 후보가 없는 상태로 산출한다. 조사 후보는 저장 후보와 구별한다.

선택지는 기존 참조 필드에 검토 증거 묶음의 불변 위치와 검토 이벤트를 연결하는 것과, 여러 원문·해시·검토 기록을 FK로 묶는 별도 증거 테이블을 추가하는 것이다. 전자는 변경이 작지만 내용·독립성·참조 유효성을 DB가 보장하지 않고, 후자는 추적성과 제약이 강화되지만 마이그레이션이 필요하다. 실제 독립 근거와 보존 위치를 확인하기 전에는 어느 쪽도 운영에 적용하지 않는다. 현재 스키마는 확정 행의 증거 필수 여부나 단지당 MOLIT 키 개수를 강제하지 않는다. 확정 전 증거, 검토자·시각, 원천 유효성 및 다중 키 정책을 정하고 격리 DB에서 제약과 비교 API를 시험해야 한다. 현재 조사에 필요한 운영 DB 변경은 없다.

## 첫 화면 API 계약

1. `GET /api/v2/complexes?query=...&limit=...`의 `items`에서 `kcr_apt_idx`, 이름, 주소, 검증 면적형 수, `has_molit_mapping`으로 단지를 선택한다. 현재 불리언은 후보와 미연결을 구분하지 못한다. 후보 노출이 필요하면 별도 읽기 API 또는 응답 확장이 필요하며, 조사 후보를 확정으로 표시하지 않는다.
2. `GET /api/v2/complexes/kcr/{apt_idx}/areas`의 `source_area_id`, `exclusive_area_m2`, 이름을 선택한다. 이후 요청에 면적 숫자와 해당 ID를 함께 보낸다. 숫자만 요청해 HTTP 409 `detail.reason=AMBIGUOUS_AREA_TYPE`이면 `detail.source_area_ids`를 면적 목록과 대조해 선택받아 재요청한다. 해당 면적형이 없으면 선택을 요구한다.
3. `GET /api/v2/complexes/kcr/{apt_idx}/asking-days?area_m2=...&source_area_id=...&days=...`의 `days[]`에서 날짜별 `observed`, `sample_size`, `median_krw`를 표시한다. `observed=false`는 수집 관측이 없는 날이며 0원으로 표시하지 않는다. 중앙값이 null이면 선을 끊는다. 기준은 현재 KST 날짜이며 `days`는 1~366이다.
4. `GET /api/v2/complexes/kcr/{apt_idx}/comparison?area_m2=...&source_area_id=...&window_days=90`의 `mapping.status`, `status`, `asking`, `transactions`, `gap_percent`, 기준일과 기간을 표시한다. 기간은 90/180/365일이다. 확정 키가 없으면 거래 비교와 괴리율을 표시하지 않는다. 확정 연결이 있어도 충분한 표본이 없으면 `gap_percent`는 null이다. 실거래 면적은 선택 면적에 ±0.5㎡로 조회되며 면적형 자체의 동일성을 증명하는 것은 아니다.
5. `GET /api/v2/data-quality`의 `asking_decisions`, `asking_days`, 정책 버전과 증거 안내는 전체 완료일 관측의 품질 요약이다. 특정 단지·면적형의 제외 건수는 아니다. 관측별 사유가 필요하면 `GET /api/v2/data-quality/runs/{run_id}/observations`를 사용하되 현 API는 단지별 서버 필터가 없고 페이지 제한은 1,000이다. 화면은 출처 미확인과 면적형 보류를 전체 품질 안내로 명시해야 한다.

운영 확인 예: 1037951의 45.9㎡ 비교는 2026-11-18 run 53 기준 호가 83건·중앙값 335,000,000원, `UNMAPPED`, 거래 중앙값 및 괴리 null이다. 1044246의 84.96㎡ 숫자 요청은 409와 4개 후보 ID를 반환했다. `health`, `ready`, `coverage`, `data-quality`는 HTTP 200이었다. 후보 생성 단위 테스트 6개가 통과했다.

## 2D 첫 예약

2026-11-19 04:00 KST 첫 예약 전 조사이므로 `ACTIVE / FIRST_RUN_PENDING`이다. 12개 지역·월의 수집 결과, 포인터 전환, 원문·이전 스냅샷 보존, 취소·정정, 복구 대기 및 API·호가 영향은 예약 후 확인해야 한다. 예약 전 스풀 조회에서는 기존 완료 2건만 있었다. 기대 포인터 검증이 없는 수동 replay는 운영에서 사용하지 않는다.
