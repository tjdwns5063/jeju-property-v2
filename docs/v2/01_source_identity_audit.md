# 단계 1A — 제주교차로 단지번호 출처 조사

조사 기준: 2026-11-16 KST, V2 `run_id=51`, 완료일 2026-11-15. DB는 읽기 전용으로 조회했다. 분류는 **이번에 확인할 수 있는 증거 기준의 잠정 감사 결과**이고 통계 포함 결정이 아니다. 전체 HTML·개인정보·비밀번호는 기록하지 않는다.

## 앞선 조사 정정

[01_asking_statistics_policy.md](01_asking_statistics_policy.md)의 detail_html 숫자 포함 건수는 단순 문자열 조사일 뿐 단지번호 출처의 반증이 아니다. V1 상세 파서는 **전체 응답**을 받고, DB `detail_html`에는 선택한 정보 요소만 저장한다. 따라서 저장된 조각에 번호가 없어도 원 응답에서 추출했을 수 있다. 기존 `RULE_BASED`라는 글자만으로 이름·주소 추정이라고 판단하는 것도 잘못이다.

## 실제 코드 계보와 한계

1. V1 `crawling/kcr_detail_crawling.py:77-123,135-146`은 `/offer/{offer_id}` 전체 응답을 `parse_kcr_detail_metadata(response.text, offer_id)`에 전달하고 `input#aptIdx` 값과 `li.apt-size-info-action.on[data-apt-size-idx]`의 속성을 읽는다 (`crawling/kcr_parsers.py:204-225`). `.sd_info` 등 선택 요소만 detail_html에 저장한다. `COALESCE(새 값, 기존 값)`이므로 새 값이 비어 있지 않으면 기존 번호를 바꿀 수 있고 개별 변경 이력이나 상세 획득 시각을 여기서 보존하지 않는다. `offer_idx`가 없으면 요청 번호로 대체한다.
2. V1 목록 수집 `crawling/kcr_crawling.py:160-171`은 raw 목록을 갱신하나 단지번호를 이름·주소에서 계산하지 않는다. 2026-11-11 마이그레이션 `db/migrations/2026-11-11-kcr-complex.sql:92-103`은 기존 값이 없는 경우 detail_html의 명시적 `aptIdx`를 추출한다. 현재 검색에서 발견한 raw 필드 쓰기 경로는 이 두 경로다. 임의 SQL, 누락된 외부 프로그램 및 과거 운영 이미지 전체를 다 조사했다는 뜻은 아니다.
3. V1 `property_domain_ingest/kcr_observations.py:183-215`는 `raw_property_listings.kcr_apt_idx` 및 `kcr_area_id`를 직접 읽어 관측을 만든다. 관측 시간은 raw 목록 `collected_at`이므로 상세 ID의 실제 획득 시간과 동의어가 아니다. `link_confirmed_kcr_articles`의 `RULE_BASED`는 raw apt_idx와 `KCR/APT_IDX/JEJU_KCR` 확정 외부 식별자를 **정확히 조인**하는 방법이다. 별도로 초기 PoC `db/dev/kcr_reb_domain_poc.py:540-556`의 같은 명칭은 KCR–REB 후보의 유일 규칙 기반 연결을 통한 매물–subject 연결을 뜻한다. 같은 라벨은 생성 경로별 의미가 같지 않으며 외부 원천 간 동일성의 증명도 아니다. V2 이관 테이블에는 해당 연결의 상세 evidence_note가 없다.
4. V1 Git `1f2a0fa`(2026-11-11 17:12 KST)의 파서 및 상세 수집기도 전체 응답의 `aptIdx`와 부분 HTML 저장을 사용한다. 현행 코드와 이 커밋의 확인은 다른 배포 시각에 실행된 실제 이미지 및 모든 개별 행의 쓰기 주체를 입증하지 않는다.
5. V2 이관 listing payload 18,218건과 legacy observation payload 24,049건은 존재하지만 초기 이관 스크립트/0001·0002 원본은 검색 범위에서 찾지 못했다. V2 `legacy_raw_id`와 payload `raw_id`가 일치하고, 5,886건의 legacy payload `kcr_apt_idx`가 관측값과 같으며 해당 payload 저장 시각은 run 51보다 이전이다. 이는 유력한 필드 계보와 이관 시점 관계이나, 값의 동일성만으로 각 필드를 실제 생성한 코드·변경 이력·초기 이관 변환 여부를 확정할 수 없다. 목록 수집 시각은 상세 취득 시각이 아니다.
6. V2 `collectors/v2_store.py:99-149`는 목록의 명시 번호가 있으면 그 번호를 쓰고 없으면 당시 listing 번호를 관측에 복사하며 `PRIOR_DETAIL_OR_LEGACY`로 기록한다. V2 `collectors/kcr_detail_crawling.py:103-125`는 원본 전체 HTML을 payload로 저장하고 기존 번호와 다른 새 번호를 충돌로 처리하며 현재 listing만 보강한다. 관측 번호와 현재 listing 번호는 별개다. 과거 관측에 현재 값을 소급하지 않았다.

## 분류 방법과 결과

5,888개는 run 51에서 관측 번호가 있는 **관측 행**이다. 우선순위는 D → A → B → C다.

- D: 확인 가능한 관측 이력·현재 listing·이관 원천값 중 관측 번호와 충돌하거나, 관측 이전 상세 payload의 파서가 매물/단지 ID 충돌 또는 다른 단지번호를 반환한 경우. 추정으로 연결됐다는 사실이 확인된 경우도 D이나 이번 조사에서 확인하지 못했다.
- A: 관측보다 먼저 저장된 V2 상세 원문을 다시 파싱해 요청 매물과 HTML의 매물 ID가 일치하고 충돌 없이 관측 단지번호를 추출한 경우. 동일 번호의 이관 필드가 없어도 A일 수 있다.
- B: 요청된 엄격한 조건(레거시 필드의 개별 생성 경로, 이관과 시간 관계, 충돌·변경 이력 부재)을 모두 확인한 경우. 현행 코드와 필드 일치만으로 개별 과거 실행 및 변경 이력 전체를 확정할 수 없어 이번 감사에서 인정한 건은 없다. 이는 레거시 경로가 추정이었다는 뜻이 아니다.
- C: 위 조건을 만족한다고 확인할 증거가 부족한 나머지. 추정·오류로 판정하지 않는다.

| 범주 | 건수 | 해석 |
|---|---:|---|
| A | 3 | 원문 재파싱과 매물·단지번호 확인 |
| B | 0 | 엄격한 개별 계보·변경 이력 확인 미충족 |
| C | 5,885 | 출처 또는 시간적 계보 미확인 |
| D | 0 | 조사한 증거에서 확인된 충돌·추정 없음; 잠재 충돌 부재 증명 아님 |
| 합계 | **5,888** | |

5,886건의 일치하는 레거시 필드가 모두 B가 아닌 이유는 숫자와 이관 시점의 일치가 개별 행의 전체 생성·변경 이력까지 증명하지 않기 때문이다. 분류는 새로운 보존 증거를 확보하면 바뀔 수 있다. D 검사는 남아 있는 데이터의 불일치만 찾고, 이미 덮어써서 없어진 ID는 복원하지 못한다. 상세 수집 상태 테이블의 현재 포인터가 아닌 독립 `source_payload` 전체에서 관측 전 상세 URL 자료를 찾았으나, payload 자체가 추후 수정·삭제되지 않는다는 DB 수준의 불변성은 별도 검증하지 않았다.

## 실제 매물 표본

시간은 KST. 레거시 부분 HTML에 원래 숨은 입력이 없을 수 있으므로 '있음'은 전체 원본 보존을 의미하지 않는다. 표의 취득 시각은 A에서 상세 원문 수집 시각, C에서 **이관 payload 저장 시각**이며 V1 상세 추출 시각은 미확인이다. 모든 표본에서 확인 가능한 ID 이력·현재 값·이관 값 간 불일치는 없었다. 이름·주소 기반 추정 사용의 증거는 찾지 못했지만, C의 개별 생성 경로가 확정된 것은 아니다.

| 범주 | 매물번호 | 관측 번호 | 이관 번호 | 근거와 시각 |
|---|---|---|---|---|
| A | 88006350 | 1038026 | 1038026 | V2 상세 전체 HTML 재파싱, 11-15 22:46:48; 이관 부분 HTML 존재 |
| A | 89373450 | 1038025 | 없음 | V2 상세 전체 HTML 재파싱, 11-15 22:46:52; 이관 payload 없음 |
| A | 89373796 | 1045337 | 없음 | V2 상세 전체 HTML 재파싱, 11-15 22:46:44; 이관 payload 없음 |
| C | 32436396 | 1037955 | 1037955 | legacy raw 필드, 11-15 18:41:29 이관 저장; 부분 HTML 존재 |
| C | 42487578 | 1044337 | 1044337 | 위와 같음 |
| C | 56067564 | 1037845 | 1037845 | 위와 같음 |
| C | 56607082 | 1038275 | 1038275 | 위와 같음 |
| C | 57032347 | 1044533 | 1044533 | 위와 같음 |

A는 확인된 3건 전부이고 B·D는 0건이므로 각 5개 표본은 존재하지 않는다. A는 `collectors/kcr_parsers.py:parse_kcr_detail_metadata`를 전체 원문에 적용하고 `offer_id_conflict`와 `complex_id_conflict`가 거짓인지 확인했으며, 별도로 각 HTML의 `offer_idx`와 `aptIdx` 입력 존재를 확인했다. C에서 가능한 생성 경로는 위 V1 상세 추출 또는 명시적 HTML 마이그레이션이나, 개별 건이 어느 경로인지는 미확인이다.

## 면적형

V1 상세의 `kcr_area_id`는 활성 면적형 `data-apt-size-idx`, 단지 페이지 면적형 ID는 `apt-size-<digits>` 클래스에서 추출한다. V1 관측은 raw ID와 동일 단지 `kcr_complex_area_type` 조인에 전용면적이 있으면 VERIFIED다 (`kcr_observations.py:95-118,183-215`). V2 목록은 직접 ID가 없을 때 당시 listing의 ID를 사용하고, 단지·원천 면적 ID로 면적형을 찾아 전용면적이 있고 basis가 `KCR_AREA_TYPE` 또는 `VERIFIED`이면 VERIFIED다 (`collectors/v2_store.py:69-80,130-145`). 기존 이관 관측의 ID 생성 자체는 V1 코드와 payload 계보로 설명되지만 V2 초기 변환 코드는 미확인이다. ID를 면적 수치로 대체하지 않았다.

현행 V2의 `KCR_AREA_TYPE`, 양수 전용면적, 원천 면적 ID 기준 동일 단지·동일 전용면적 복수 유형은 **102조합, 78단지, 231개 면적형**이다. run 51의 번호 보유 5,888건 중 저장된 ID·단지·전용면적이 현행 면적형과 정확히 일치하고 관측 상태가 VERIFIED인 건 5,862, 그렇지 않은 건 26이다. 정확한 같은 면적에 복수 유형이 있는 관측은 348건이며 모두 ID로는 한 행에 연결된다. 이 수치는 현행 면적형 테이블 기준이지 당시 면적형 이력의 원천 증명이 아니다. A 3건에서 이 ID 일치 검사에 실패한 건은 0건이나 면적형 원문·시점까지 독립 확정했다는 의미는 아니다. B는 0건이므로 확인된 B의 면적 미확인 수도 0건이다.

## 재현 SQL과 검증

`docker exec -i jeju-property-v2-db-1 psql -U jeju_v2 -d jeju_property_v2 -X`에서 `BEGIN READ ONLY`로 실행했다. 아래 숫자는 관측 기준의 원천 일치 검사이며 A를 판정하는 원문 재파싱과 별개다.

```sql
BEGIN READ ONLY;
WITH x AS (
 SELECT o.*,l.source_complex_id current_id,l.legacy_raw_id,
        p.raw_json,p.stored_at legacy_stored
 FROM v2.listing_observation o JOIN v2.listing l ON l.id=o.listing_id
 LEFT JOIN v2.source_payload p
   ON p.content_type='application/vnd.legacy-kcr-listing+json'
  AND p.raw_json->>'raw_id'=l.legacy_raw_id
 WHERE o.run_id=51 AND o.source_complex_id IS NOT NULL
)
SELECT count(*) total,
 count(*) FILTER (WHERE raw_json->>'kcr_apt_idx'=source_complex_id
                       AND legacy_stored<=observed_at) legacy_match_before,
 count(*) FILTER (WHERE raw_json->>'kcr_apt_idx' IS NOT NULL
                       AND raw_json->>'kcr_apt_idx'<>source_complex_id) legacy_conflict,
 count(*) FILTER (WHERE current_id IS NOT NULL AND current_id<>source_complex_id) current_conflict,
 count(*) FILTER (WHERE EXISTS (SELECT 1 FROM v2.listing_observation h
   WHERE h.listing_id=x.listing_id AND h.source_complex_id IS NOT NULL
     AND h.source_complex_id<>x.source_complex_id)) history_conflict
FROM x;
-- 5888 | 5886 | 0 | 0 | 0
SELECT count(*) groups, count(DISTINCT source_complex_id) complexes, sum(n) area_types
FROM (SELECT source_complex_id,exclusive_area_m2,count(*) n
      FROM v2.complex_area_type
      WHERE provider='KCR' AND verification_basis='KCR_AREA_TYPE'
        AND source_area_id IS NOT NULL AND exclusive_area_m2>0
      GROUP BY 1,2 HAVING count(*)>1) a;
-- 102 | 78 | 231
COMMIT;
```

상세 원문은 `source_payload.content_type='text/html'`, `source_uri ~ '/offer/[0-9]+'`, `fetched_at <= run 51 finished_at`으로 조회한 53건을 V2 파서로 재분석하고, 각 관측 시각보다 이른 자료만 인정했다. 세 건의 요청 번호와 HTML 매물 ID 및 관측 단지번호가 일치했다. SQL의 5,888과 파서 분류 합계 3+0+5,885+0이 일치한다. 조사 전후 목록 19,661건, 관측 92,038건, payload 60,049건이었다. 건수 비교는 원문 내용의 해시 비교나 상시 작업자의 향후 변경이 없음을 증명하지 않는다. 조사에서 DB 쓰기는 하지 않았다.

## 정책 제안과 남은 문제

A는 단지번호의 직접 원천 증거로 사용할 수 있으나 가격·완전 수집·면적형 등 별도 검증은 여전히 필요하다. B는 향후 실제 원천 필드 생성 경로와 이관 시점·충돌 이력의 증거 수준을 CTO가 명시적으로 승인하면 별도 기준으로 인정할 수 있다. C는 증거 미확인으로 보류하고 D는 충돌·추정 사유로 보류하는 방안을 제안한다. 지금은 구현하지 않는다.

초기 V2 이관 코드 부재, V1 상세 ID의 개별 획득 및 변경 이력 부재, 현재 면적형과 과거 관측의 시점 차이가 정책 구현의 실제 문제다. 코드상 유력한 계보와 관측 이전 이관 snapshot을 인정하는 정책을 선택할 수 있지만, 개별 행의 누락 이력을 기술적으로 복원한 것처럼 표현해서는 안 된다. 현재 확인 범위에서 엄격 B 요건 및 각 범주 표본 요건은 미충족이므로 **단계 1A는 BLOCKED**다.
