> 아래의 과거 BLOCKED 기록은 당시 상태다. 최신 구현·검증 상태는 문서 끝의 단계 1B 결과를 참조한다.

# 단계 1 호가 통계 — 착수 조사 (BLOCKED)

> 정정: `detail_html`은 V1 상세 응답의 일부만 저장한 것이므로 번호가 조각에 없다는 사실은 원천에서 번호를 추출하지 않았다는 근거가 아니다. `RULE_BASED`도 이름·주소 추정의 동의어가 아니다. 후속 코드·계보 조사는 [단계 1A 출처 감사](01_source_identity_audit.md)를 참조한다.

2026-11-16 KST. 구현과 정책 검증은 미완료다. 아래는 현행 동작의 조사이며 새로운 통계 정책이 아니다. 기준 수집은 2026-11-15 완료 run 51이다.

| 경로 | 현행 표본 조건 | 확인된 차이·미검증 사항 |
|---|---|---|
| `asking-days` | KST 날짜별 최신 완료·완전·오류 0 목록, 관측 단지번호, 매매, 원천 파싱 가격 양수, VERIFIED 전용면적과 요청값 ±0.5㎡ | 단지 존재·면적형 유일성·원천 ID 근거를 검증하지 않음. Python에서 판정 |
| `comparison` 호가 | 완료일 뷰, 관측 단지번호, 위와 같은 거래·가격·면적 조건 | SQL에서 별도 판정. 단지 자체는 조회하지만 관측 면적형 유일성과 원천 ID 근거를 검증하지 않음 |
| `data-quality` | 완료일 뷰에서 단지번호·매매·가격·VERIFIED 양수 면적 조건 | 단지 존재와 면적형 유일성 미검증; 전체 무번호 수는 다른 분모. 상호 배타 제외 사유 없음 |

`listing_observation.source_complex_id`는 관측에 저장된 값이고 현재 `listing.source_complex_id`와 다르다. 수집기 `collectors/v2_store.py`는 목록에 번호가 없으면 당시 listing 값을 복사하며 `PRIOR_DETAIL_OR_LEGACY`로 기록한다. 당시 listing 면적 ID도 복사할 수 있다. 나중에 갱신된 현재 listing 값을 과거 관측에 소급해서 쓰면 안 된다. 관측 번호가 존재한다는 사실만으로 원천 명시 증거가 확인됐다는 뜻은 아니다. `complex_area_type`의 검증 근거와 원천 면적 ID 및 복수 후보도 검토해야 한다.

## 기준 및 미해결 증거

읽기 전용 SQL로 run 51 관측 7,797건: 관측 번호 없음 1,909, 면적 미검증 26, 가격 오류 601, 기존 조건 후보 5,261, 단지 없음 및 비매매 각 0. 이는 상호 배타적인 기존 진단 순서이며 최종 정책 포함 수가 아니다. run 51의 번호 보유 관측 5,888건 모두 `PRIOR_DETAIL_OR_LEGACY`, 목록 payload 자체에 번호가 같은 건은 0이다. 이관 `legacy_confirmed_listing_mapping`의 방법은 전체 7,138건 `RULE_BASED`다. 해당 run의 번호 보유 관측과 이관 매핑 연결은 3,715건이며 전부 관측 번호와 같고 결정 시각이 관측 이전이나, 방법만으로 원천 명시 여부가 입증되지는 않는다.

이관 listing payload와 연결되는 5,886건의 `kcr_apt_idx`는 관측 번호와 일치하지만, 해당 payload의 `detail_html`에 그 숫자가 포함된 경우는 5건뿐이다. 숫자 포함만으로도 명시적 근거가 확정되는 것은 아니다. 현재 남은 상세 fetch 상태와 payload가 관측 이전이고 번호가 일치하는 관측은 3건이며, 해당 세 건은 기존 조건과 면적형 ID·면적 일치 조건을 충족한다. 이것만으로 전체 원천 증거를 검증했다는 뜻은 아니다. 현재 상세 fetch 상태는 추후 갱신될 수 있어 과거 판정의 안정성도 별도 확인이 필요하다.

기존 비교 API 표본은 99건, 중앙값 335,000,000원이며 동일 SQL과 일치한다. 실제 `/health`, `/ready`, `/api/v2/coverage`, `/api/v2/data-quality`, 일별 조회 및 비교 API는 HTTP 200이다. 이 값은 기존 운영 코드 결과다. 코드·DB 수정과 배포는 하지 않았다. run 51의 duplicate audit은 7,985 카드, 7,797 고유 매물, 중복 노출 188회, 충돌 0을 기록한다. 관측의 `(run_id, listing_id)`는 기본키다.

## 미완료

공통 정책 구현, 판정 우선순위, 신규 반례 테스트, 세 매물 SQL/API 교차검증, 정책 변경 후 SQL 및 API 비교, 원본 내용 전후 대조를 수행하지 못했다. 따라서 포함·제외 건수나 데이터 불변성을 최종 검증한 것으로 볼 수 없다. 보수적 보류 기준과 이관 원천 증거·면적형 이력의 안정적인 확인 방법을 더 조사해야 한다. 다음 단계 진입은 권고하지 않는다.

## 단계 1B 읽기 전용 사전 집계 (구현 전, 잠정)

2026-11-16 KST. CTO의 통계용 등급은 1A의 A/B/C/D 감사 등급을 변경하지 않는다. 이관 payload 저장 시각은 개별 V1 상세 취득 시각이 아니며, 개별 변경 이력 전체를 증명하지 않는다. 다음은 run 51만 대상으로 한 사전 진단으로, API 구현과 전체 게이트를 통과한 결과가 아니다.

| 상호 배타 출처 등급 | 관측 수 |
|---|---:|
| 직접 원천 확인 | 3 |
| 레거시 정책 허용 | 5,885 |
| 출처 미확인 | 1,909 |
| 확인된 출처 충돌 | 0 |
| 합계 | 7,797 |

| 상호 배타 우선 판정 | 관측 수 |
|---|---:|
| 포함 후보 | 5,261 |
| 면적형 보류 | 26 |
| 거래유형·가격 제외 | 601 |
| 출처 미확인 보류 | 1,909 |
| 출처 충돌 보류 | 0 |
| 합계 | 7,797 |

601건은 실제로 전세 303, 년세 255, 월세 40, 단기임대 3건이다. 앞 절에서 이를 '가격 오류 601'이라고 표현한 것은 잘못이며 이 표로 정정한다. 이전 후보 5,261건과 수치 차이는 0건이다. 다만 기존 후보에는 증거 정책이 적용되지 않았고, 같은 결과가 향후 다른 관측에 대해서도 같다는 뜻은 아니다.

이 수치는 1A에서 전체 HTML을 재파싱한 payload 51077, 51078, 51079를 직접 확인 대상으로 재사용하고 각 저장·수집 시각이 관측 이전인지 다시 확인한 것이다. 레거시는 `legacy_raw_id`와 payload `raw_id`를 연결하고 원천 `kcr_offer_idx`와 V2 매물번호, 원천 `kcr_apt_idx`와 관측 단지번호의 정확한 일치 및 관측 전 저장을 확인했다. 일치하는 5,886건 중 직접 확인과 중복되는 1건은 직접 확인으로만 집계했다. 이 사전 SQL만으로 모든 상세 원문 충돌을 독립적으로 재파싱해 검증한 것은 아니다. 원문 전체 재판정, payload 해시 추적, 실제 API 반영 및 과거 판정 불변 테스트는 아직 수행하지 않았다. 단지·면적형 테이블의 현재 상태는 과거 면적형 원문 및 시점의 독립 증명이 아니다.

재현 SQL (단계 1A의 직접 원문 파싱 결과를 입력으로 사용):

```sql
BEGIN READ ONLY;
WITH x AS (
 SELECT o.*,l.source_offer_id,p.id legacy_id,p.sha256 legacy_hash,p.raw_json,
   (p.stored_at<=o.observed_at) legacy_before,
   EXISTS(SELECT 1 FROM v2.listing_observation h WHERE h.listing_id=o.listing_id AND h.observed_at<=o.observed_at AND h.source_complex_id IS NOT NULL AND h.source_complex_id<>o.source_complex_id) history_conflict,
   (SELECT count(*) FROM v2.complex_area_type a WHERE a.provider='KCR' AND a.source_complex_id=o.source_complex_id AND a.source_area_id=o.source_area_id) area_count,
   EXISTS(SELECT 1 FROM v2.complex_area_type a WHERE a.provider='KCR' AND a.source_complex_id=o.source_complex_id AND a.source_area_id=o.source_area_id AND a.verification_basis='KCR_AREA_TYPE' AND a.exclusive_area_m2=o.exclusive_area_m2 AND a.exclusive_area_m2>0) area_match,
   EXISTS(SELECT 1 FROM v2.complex c WHERE c.primary_kcr_apt_idx=o.source_complex_id) complex_exists,
   EXISTS(SELECT 1 FROM v2.source_payload d WHERE d.id IN (51077,51078,51079) AND d.source_uri='https://land.jejukcr.com/offer/'||l.source_offer_id AND d.stored_at<=o.observed_at AND d.fetched_at<=o.observed_at) direct_audited
 FROM v2.listing_observation o JOIN v2.listing l ON l.id=o.listing_id
 LEFT JOIN v2.source_payload p ON p.content_type='application/vnd.legacy-kcr-listing+json' AND p.raw_json->>'raw_id'=l.legacy_raw_id
 WHERE o.run_id=51
), classified AS (
 SELECT *, CASE WHEN source_complex_id IS NOT NULL AND (history_conflict OR (legacy_before AND raw_json->>'kcr_apt_idx' IS NOT NULL AND raw_json->>'kcr_apt_idx'<>source_complex_id) OR (legacy_before AND raw_json->>'kcr_offer_idx' IS NOT NULL AND raw_json->>'kcr_offer_idx'<>source_offer_id)) THEN 'SOURCE_CONFLICT'
 WHEN source_complex_id IS NOT NULL AND direct_audited THEN 'DIRECT_SOURCE_VERIFIED'
 WHEN source_complex_id IS NOT NULL AND legacy_before AND raw_json->>'kcr_offer_idx'=source_offer_id AND raw_json->>'kcr_apt_idx'=source_complex_id THEN 'LEGACY_SOURCE_ACCEPTED'
 ELSE 'SOURCE_UNVERIFIED' END evidence FROM x
), final AS (
 SELECT *,CASE WHEN evidence='SOURCE_CONFLICT' THEN 'CONFLICT_HOLD' WHEN evidence='SOURCE_UNVERIFIED' THEN 'UNVERIFIED_HOLD' WHEN NOT complex_exists THEN 'COMPLEX_HOLD' WHEN area_status<>'VERIFIED' OR area_count<>1 OR NOT area_match THEN 'AREA_HOLD' WHEN trade_type IS DISTINCT FROM '매매' OR price_provenance<>'SOURCE_PARSED' OR coalesce(price_amount_krw,0)<=0 THEN 'PRICE_OR_TRADE_EXCLUDED' ELSE 'INCLUDED' END decision FROM classified
)
SELECT 'evidence' kind,evidence result,count(*) FROM final GROUP BY evidence UNION ALL SELECT 'decision',decision,count(*) FROM final GROUP BY decision UNION ALL SELECT 'total','observations',count(*) FROM final ORDER BY 1,2;
COMMIT;
```

### 검증 중단 상태

로컬 `.venv/bin/python -m pytest -q backend/tests tests`는 Python 3.9 환경에 FastAPI가 없어 백엔드 테스트 4개 파일 수집 중 실패했다. 기존 단계 0에서도 같은 환경 문제가 기록되어 있다. 단계 1B 신규 테스트, 구현 및 SQL/API 대조는 수행되지 않았으므로 **BLOCKED**다. 상세 작업자가 계속 실행 중이며 조사 말미 DB 건수는 매물 19,661, 관측 92,038, payload 60,788이었다. 1A에서 기록한 payload 60,049건과 다르므로 건수만으로 원본 불변을 주장하지 않는다. 이번 조사에서 DB 쓰기는 수행하지 않았다.

## 단계 1B 구현 및 검증 결과 — 2026-11-16 KST

### 정책 및 API

1A 감사의 A/B/C/D와 별개로 `DIRECT_SOURCE_VERIFIED`, `LEGACY_SOURCE_ACCEPTED`, `SOURCE_UNVERIFIED`, `SOURCE_CONFLICT`를 사용한다. 관측에 저장된 단지번호만 판정하고, 원천 레코드 저장 시각이 관측 시각보다 늦으면 사용하지 않는다. 직접 원문은 취득·저장 시각이 모두 관측 이전이어야 하며 원문을 재파싱해 명시된 매물번호·단지번호가 모두 일치해야 한다. 레거시는 `legacy_raw_id`–payload `raw_id`, 원천 매물번호–V2 매물번호, 원천 단지번호–관측 단지번호가 정확히 일치해야 한다. 충돌은 허용 근거보다 우선한다. 이관 저장 시각은 V1 상세 수집 시각이나 개별 변경 이력을 입증하지 않는다. 이름·주소 매칭을 사용하지 않는다.

공통 함수 `domain/asking.py:classify_run`은 payload마다 따로 수집하여 중복 payload가 관측을 증식시키지 않으며, `domain/rules.py`의 순수 함수를 사용한다. 직접 HTML 원문은 표준 라이브러리로 명시 ID만 추출한다. 해당 원문 53건에서 기존 수집기 파서와 비교한 결과 불일치 0건이다. 원천 등급과 무관하게 완전 목록 및 중복 감사 확인, 단지 존재, 유일한 원천 면적 ID·검증 면적 일치, 매매, 원천 파싱된 양수 가격이 필요하다.

상호 배타 판정 우선순위는 `INCOMPLETE_LIST_RUN`, `DUPLICATE_UNVERIFIED`, `DUPLICATE_CONFLICT`, `SOURCE_CONFLICT`, `SOURCE_UNVERIFIED`, `COMPLEX_NOT_FOUND`, `AREA_UNVERIFIED`, `NOT_SALE`, `INVALID_ASKING_PRICE`, 포함 순이다. SQL NULL은 Python의 명시적 불일치 검사로 처리한다. 원천 면적형 ID로 유일하게 연결되는 동일 전용면적의 복수 면적형은 개별 관측 판정을 통과한다. 면적 숫자만으로 둘 이상에 해당하면 API는 409와 후보 `source_area_ids`를 반환하며, 명시 `source_area_id`로 선택할 수 있다.

`asking-days`, `comparison`, `data-quality`는 동일한 관측 분류를 사용한다. 관측별 등급·payload ID·SHA-256·사유는 `GET /api/v2/data-quality/runs/{run_id}/observations`에서 확인한다. `data-quality`의 `asking_observation_count` 및 `asking_decisions` 분모는 완료일 뷰의 관측 행이고, `asking_days`는 각 완료일 분모와 포함 수다. 원래 `observations_without_source_complex`는 전체 이력 분모라 별개다. 운영 API 이미지와 실행 컨테이너는 갱신하지 않았으며 아래 API 결과는 수정 소스를 읽기 전용 마운트한 격리 컨테이너에서 얻었다.

기존 11월 13일 run 26과 11월 14일 run 4는 관측 `observed_at`과 중복 감사 자료가 없어 각각 7,842건과 7,826건을 보류한다. 관측 이후의 11월 15일 이관 payload를 소급 적용하지 않는다. 과거 관측 시점의 면적형 테이블 이력은 별도로 보존되어 있지 않아 현재 면적형 정보와의 일치를 검증하는 한계가 있다.

### Run 51 결과 및 대조

총 7,797 = 포함 5,261 + 출처 미확인 1,909 + 면적형 검증 실패 26 + `NOT_SALE` 601. 출처 분류는 직접 3 / 레거시 5,885 / 미확인 1,909 / 충돌 0이다. 새 포함 ID 집합과 기존 조건 후보 ID 집합의 차집합은 양방향 모두 0건이다. 포함 관측에 대한 부적격 출처·단지 부재·면적 불일치·비매매/가격 오류·불완전 목록·중복/감사 부재 및 동일 listing 중복은 각각 0건이다. 11월 15일 부영2차 45.9㎡ 비교 API와 일별 API는 모두 99건, 중앙값 335,000,000원이다. 거래 연결 미확정으로 괴리율은 null이다.

사전 SQL은 직접 원문 3개의 고정 payload ID를 입력으로 사용했으나 제품 코드는 ID를 하드코딩하지 않는다. 제품 코드는 원문 재파싱, 출처 충돌 우선, 관측 전 저장·실제 취득 시각 분리, 중복 payload 수집, NULL 안전 판정 및 비매매·가격오류 분리를 구현한다. 고정 ID 기반 사전 SQL은 구현 전체를 증명하지 않으며 아래 표본 원문·독립 SQL과 API 대조로 보완했다.

### 테스트와 보존

- 격리 Python 3.12: 기존 26개를 포함해 백엔드 테스트 최종 결과는 아래 실행 기록을 따른다. 주요 버전: FastAPI 0.163.1, pytest 9.2.0, httpx 0.28.1, psycopg 3.3.9, uvicorn 0.54.0. Starlette TestClient deprecation 경고 1건.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests`: 47 passed, LibreSSL 경고 1건.
- run 51 관측 전체 7,797행 `md5(string_agg(row_to_json(o)::text, '' ORDER BY listing_id))`: 전후 `043156350f4e55a823780a2a682ed186`. 원문 고정 payload 51077/51078/51079의 원문 MD5는 각각 `1580b018affe8c4301cbedb38cd6d186`, `26b06d9046c78f3e43234b02004a8bce`, `ac84ca1a88380adb285c801569966d91`로 전후 같았다. 이는 해당 고정 표본과 run 51 관측 전체의 내용 비교이며, 실행 중인 상세 작업자의 신규 저장이나 다른 원문의 불변성 전체를 입증하는 주장은 아니다. DB 쓰기를 하지 않았다.

### 실데이터 표본

다음 각 행은 분류 / listing_id / 원천 매물번호 / 관측 단지번호 / 면적형 ID / 판정 근거 payload ID / SHA-256 / 증거 등급 / API 판정 순서다. 관측은 `(run_id=51, listing_id)`로 식별된다. 직접 3, 레거시 10, 무번호 5, 동일 면적 복수 유형 5, 임대 5, 면적형 실패 5에 대해 독립 SQL의 원천값·면적과 관측별 API의 ID·해시·등급·판정을 33회 대조했다. 단지·면적형 선택이 가능한 표본은 해당 비교 API의 표본 수도 전체 공통 판정 결과와 대조했다. 무번호에 표시된 `None` payload는 **승인에 사용한 근거 payload가 없음**을 뜻하며, 원본 이관 payload 자체가 없다는 의미는 아니다.

```text
GROUP direct 3
direct 2754 88006350 1038026 10172037 51078 2191b39b6da6e12d0deb51e1f6393655013a064051db510f76fb07a54266c424 DIRECT_SOURCE_VERIFIED INCLUDED
direct 20572 89373450 1038025 10172032 51079 47d49a3ca264eff1c16fb0a02927de8ed73a3382de53e614dccff3f6646310e2 DIRECT_SOURCE_VERIFIED INCLUDED
direct 23215 89373796 1045337 10199901 51077 3ea8bf5ba61ce6bc44ff341fb6e8273e2b1dce487d1d690f9fa7f547970a97f5 DIRECT_SOURCE_VERIFIED INCLUDED
GROUP legacy 10
legacy 2 32436396 1037955 10194476 4038 7553a6b7bc1544a5c8a9097c579921797564cb4e3e563088e8937c8f8680b579 LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 4 42487578 1044337 10194731 13160 30db7d21a1faffd052a7644c8d5d7d199fc5110807f209c449f58fed6c0c16b5 LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 7 56067564 1037845 10171411 6833 4153a564d529461b484b99ab8235abeb896fad8fec0e9536994651a4a85a245b LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 8 56607082 1038275 10172917 12955 7e41b81c6285262beb168560509760b552a493a13052da5e1a8f1d307454d864 LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 9 57032347 1044533 10195762 10056 56826f5f38cb41aefed024ed1bd946abf8cb6ea000f8c984fdea3d42e5a3cfde LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 10 57333577 1037828 10171355 5266 b3023f9d7bc1ab6461180a70f1b4d45e2996d891f67d96d3396ce5ae606438d6 LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 11 59284630 1039565 10177031 10044 18a5ff0271e9b08091b27c23207720f9463745538eb3363ed9686334f45a29d3 LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 12 60308123 1038105 10172532 13980 6f7c5bb2aa194990b48fd71b5fe33bb04666917178d603c920fd9fe093d9f6ca LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 13 60443154 1037856 10171451 13987 67f09ac6f10d45bc03a92ef34338db89797c0c9beb33a5a9975b45302cafbda4 LEGACY_SOURCE_ACCEPTED INCLUDED
legacy 14 62197026 1037860 10171461 17886 5f025e2420480b0f1e2ae0e4d47a5893d7fd9e62b4469596442e9ff7f3a1ad4e LEGACY_SOURCE_ACCEPTED NOT_SALE
GROUP no_id 5
no_id 1 24575606 None None None None SOURCE_UNVERIFIED SOURCE_UNVERIFIED
no_id 3 34564957 None None None None SOURCE_UNVERIFIED SOURCE_UNVERIFIED
no_id 5 44186691 None None None None SOURCE_UNVERIFIED SOURCE_UNVERIFIED
no_id 6 53204974 None None None None SOURCE_UNVERIFIED SOURCE_UNVERIFIED
no_id 15 64088474 None None None None SOURCE_UNVERIFIED SOURCE_UNVERIFIED
GROUP multiple_types 5
multiple_types 52 74478932 1044246 10194319 8590 b6d8d84acc6a4f858931bc58017132f93f7436135134f79b5177b09f868aeb22 LEGACY_SOURCE_ACCEPTED INCLUDED
multiple_types 71 76377317 1044247 10194324 9948 75487937cb417339b1b6976ec10c93bccb062c844ebc00fabd85765285ff05a6 LEGACY_SOURCE_ACCEPTED INCLUDED
multiple_types 80 76590184 1045224 10199432 14528 2824523dd54e6f9fd634fd38f1e6fe86a9a584ff1b920e95d90fdf876f30cd19 LEGACY_SOURCE_ACCEPTED INCLUDED
multiple_types 84 76698322 1038353 10173083 16996 c85279bc5c504459240daa08d174102fab869f4859d75d2732067b2347852925 LEGACY_SOURCE_ACCEPTED INCLUDED
multiple_types 105 76814669 1045415 10200322 16693 dd57dd765c4d6c770fe00f86eba2a9d9d6a151945e942693767aac219fcc47aa LEGACY_SOURCE_ACCEPTED INCLUDED
GROUP rent 5
rent 14 62197026 1037860 10171461 17886 5f025e2420480b0f1e2ae0e4d47a5893d7fd9e62b4469596442e9ff7f3a1ad4e LEGACY_SOURCE_ACCEPTED NOT_SALE
rent 24 69089075 1037829 10171363 9528 4db81ecf1a977d860c5dc3d1448773c58b48d79cd886f40ef67d920263dcd440 LEGACY_SOURCE_ACCEPTED NOT_SALE
rent 48 74112704 1037832 10171373 9995 b453ed9f742e595febab6fff3f26b7b0cf301db57617b3cbdfbdbc21e5d868a0 LEGACY_SOURCE_ACCEPTED NOT_SALE
rent 74 76437082 1037848 10171882 8452 65cb24907d867aa4297c0f8769c6a1a090d6a12dffd8422a82b63c0f9a0ee6c7 LEGACY_SOURCE_ACCEPTED NOT_SALE
rent 76 76450988 1044322 10203606 9881 924a6944b5726e1da7a668fa2afad631487d65a1a645530edc98424cc422015c LEGACY_SOURCE_ACCEPTED NOT_SALE
GROUP area_failure 5
area_failure 322 78799059 1045249 None 12448 10a2ecb0ece39601c421537fe9e79d0986e66b77c7349f32b434196fdfb3bc0b LEGACY_SOURCE_ACCEPTED AREA_UNVERIFIED
area_failure 2347 87404760 1044192 None 11580 cd5fa01c67ef4934453e91102dfe1796bd7bc5c8b595e90ed5a12485e9db0628 LEGACY_SOURCE_ACCEPTED AREA_UNVERIFIED
area_failure 2465 87596572 1037845 None 15769 c5320462d1d602afb4420240ee14c71e34adb44c3834d79ce7817ac9e678023c LEGACY_SOURCE_ACCEPTED AREA_UNVERIFIED
area_failure 2472 87605990 1037852 None 12090 83fae24068e059622663dbf5f9365521bc25d233545d10b9a1379e6ad9af31c3 LEGACY_SOURCE_ACCEPTED AREA_UNVERIFIED
area_failure 2474 87606625 1038021 None 14519 02157f96eca5a4865329a9f0d79aa774a3122a0cc279a7d9638d8b0bb400c9dc LEGACY_SOURCE_ACCEPTED AREA_UNVERIFIED
API_SAMPLES_OK
```

표본의 독립 SQL (민감한 원문은 출력하지 않음):

```sql
BEGIN READ ONLY;
SELECT o.listing_id,l.source_offer_id,o.source_complex_id,o.source_area_id,
 o.trade_type,o.price_provenance,o.price_parse_status,o.area_status,
 o.exclusive_area_m2,p.id legacy_payload_id,p.sha256,
 p.raw_json->>'kcr_offer_idx' payload_offer,p.raw_json->>'kcr_apt_idx' payload_complex,
 p.stored_at<=o.observed_at AS stored_before,
 (SELECT count(*) FROM v2.complex_area_type a WHERE a.provider='KCR' AND a.source_complex_id=o.source_complex_id AND a.source_area_id=o.source_area_id AND a.verification_basis='KCR_AREA_TYPE' AND a.exclusive_area_m2=o.exclusive_area_m2) matched_area,
 (SELECT count(*) FROM v2.complex_area_type a WHERE a.provider='KCR' AND a.source_complex_id=o.source_complex_id AND a.verification_basis='KCR_AREA_TYPE' AND a.exclusive_area_m2=o.exclusive_area_m2) same_area_types
FROM v2.listing_observation o JOIN v2.listing l ON l.id=o.listing_id
LEFT JOIN v2.source_payload p ON p.raw_json->>'raw_id'=l.legacy_raw_id AND p.content_type='application/vnd.legacy-kcr-listing+json'
WHERE o.run_id=51 AND o.listing_id IN (2754,20572,23215,2,4,7,8,9,10,11,12,13,14,1,3,5,6,15,52,71,80,84,105,24,48,74,76,322,2347,2465,2472,2474)
ORDER BY o.listing_id;
COMMIT;

```

최종 백엔드 실행: `docker run --rm --entrypoint sh -v "$PWD/backend:/test/backend:ro" -w /test/backend jeju-property-v2-api -c 'python -m venv /tmp/v2-test && /tmp/v2-test/bin/pip install -q "fastapi>=0.110,<1" "uvicorn>=0.27,<1" "psycopg[binary]>=3.1,<4" "pytest>=8,<10" "httpx>=0.27,<1" && PYTHONDONTWRITEBYTECODE=1 /tmp/v2-test/bin/python -m pytest -p no:cacheprovider -q tests'` → **36 passed, 경고 1건**. 신규 순수 판정 및 세 API 공통 표본 테스트가 포함된다. 사용자 요청에 따라 커밋·push·운영 재배포는 수행하지 않았다.

판정: **PASS (격리 실행 기준)**. 운영 환경 적용은 별도 승인 대상이다. 남은 위험은 이관 payload가 개별 상세 취득·변경 이력을 증명하지 못하는 점, 과거 면적형 테이블의 시점 이력 부재, 그리고 상세 원문 재파싱을 각 API 요청에서 수행하므로 데이터 증가 시 응답 시간이 늘 수 있다는 점이다. 실제 운영 배포 전 부하와 영향 범위 점검이 필요하다.
