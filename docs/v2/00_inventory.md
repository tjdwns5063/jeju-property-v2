# 단계 0 — 코드·DB·수집 실행권 인벤토리

검증 시각: 2026-11-16 00:41–00:44 KST. DB 집계는 개별 읽기 전용 트랜잭션 기준이며 상세 작업자가 동시에 동작하므로 시각에 따라 현재 매물 값이 달라질 수 있다. 이 문서의 수치는 목표치가 아니다.

## 구성과 실행권

- `docker-compose.yml`: V2 PostgreSQL 16 (`jeju_property_v2`, 로컬 5433), API(로컬 8001), 재시작 정책. `.env.example`에는 V2 DB 비밀번호 설정 항목만 있다. 값은 기록하지 않는다. Compose가 참조하는 `db/migrations/0001_core.sql`, `0002_import_support.sql`은 현재 저장소에 없다. 실제 파일은 `0004_collector_state.sql`, `0005_allow_consistent_duplicate_list_cards.sql`뿐이므로 빈 볼륨에서 재구성 가능하다고 볼 수 없다.
- `backend/app/main.py`가 FastAPI 진입점, `backend/app/db.py`가 V2 연결 및 `SET TRANSACTION READ ONLY`를 수행한다. `frontend/README.md`만 있고 V2 가격 차트 구현은 발견되지 않았다. 현재 정적 HTML은 `backend/app/static/unlinked.html`, `kcr-html-audit.html` 조사 화면이며 가격 차트가 아니다. API→가격 차트의 실제 경로는 확인되지 않았다.
- 00:41경 Docker: `jeju-property-v2-db-1` healthy, `jeju-property-v2-api-1` 및 `jeju-property-v2-v2-detail-worker-1` running; V1 `jeju_real_estate_crawler`, `jeju_real_estate_db`, `jeju_prop_stat-backend-1`, `jeju_prop_stat-frontend-1` running. 이 확인은 V1 서비스 변경을 뜻하지 않는다.
- `docker-compose.collectors.yml`의 목록 수집기는 수동 프로필, 기본 쓰기 비활성. `collectors/kcr_crawling.py:1-4,22`에는 33개 지역과 자동 스케줄 없음이 명시된다. V2 목록 자동 실행 주체는 확인되지 않았다. run 51은 11-15 23:11 KST 완료다.
- `docker-compose.detail-worker.yml`은 V2 전용 DB와 쓰기 활성, 100건·3초 간격·회차 종료 후 3600초 대기, `unless-stopped`; `collectors/detail_worker.py:35,85` advisory lock. 11-15 23:44 KST 마지막 확인된 회차 100건 중 단지번호 98, 404 2, 실패 미기록 0; 컨테이너는 실행 중. 실행 주기 유지와 실제 저장은 이후 장기간 관찰하지 않았다. 상세 재시도·현재 목록 우선은 `collectors/kcr_detail_crawling.py:63-82`.
- 단지/면적 수집은 `collectors/kcr_complex_crawling.py:36-84`의 명시 URL 기반 실행이며 V2 자동 실행은 발견하지 못했다. 실거래 V2 수집기/자동 갱신도 저장소에서 발견하지 못했다. `docs/COLLECTOR_AUDIT_AND_CUTOVER.md`의 이전 진단은 이관 및 미구현이라고 밝힌다. V2 REFRESH 기록 13건은 존재하나 생성 주체를 확인하지 못했으므로 자동 갱신 증거가 아니다.
- V1 실행 컨테이너의 `/app/scheduler.py:53-86` 읽기 전용 확인: 목록 매일 02:00, 상세 15분, 단지 30분, 실거래 01:30; 컨테이너 시각 KST. `/app/actual_transaction_crawler.py:179-212,341`은 V1 `connect_db`, `actual_transaction_*` 테이블에 저장하고 인수 없는 실행에서 최근 6개월을 갱신한다. V2 코드의 `collectors/v2_store.py:20-35`는 V2 DB 이름 확인 및 쓰기 허가를 요구한다. 그러나 V1 `connect_db`의 실제 접속 대상과 모든 외부 실행권/쓰기 경로를 검증하지 못해 완전한 쓰기 분리는 미확정이다. V1 스케줄의 등록은 매 실행 성공을 입증하지 않는다.

## 실제 스키마

`information_schema.columns`, `pg_constraint`, `pg_indexes`, `pg_views`를 V2 DB에서 조회했다. 17개 기본 테이블과 3개 뷰가 존재한다. 주요 컬럼과 관계는 다음과 같다. 나열하지 않은 컬럼은 아래 재현 조회로 확인한다.

| 객체 | 실제 주요 컬럼과 관계 |
|---|---|
| `complex` | `id` PK, `primary_kcr_apt_idx` 고유 인덱스, `name`, `address`, `region_code` |
| `complex_mapping` | `complex_id` FK→complex, `provider`, `identifier_type`, `identifier_value`, `scope_key`, `match_status`, `match_method`, `evidence_reference`, `reviewed_event_reference`, `valid_from`, `valid_to`; 현재 CONFIRMED 원천키 부분 유일 인덱스 |
| `complex_area_type` | `provider`, `source_complex_id`, `source_area_id`, `exclusive_area_m2`, `supply_area_m2`, `verification_basis`, `payload_id`; 원천 단지·면적 ID 부분 유일 인덱스 |
| `complex_area_scope`, `complex_source_profile` | 지역 범위 및 원천 단지 프로필·payload; 전자는 세 원천 ID 복합 PK, 후자는 `complex_id` 및 payload 참조 |
| `crawl_run` | `id`, `kind`, `status`, `scope_json`, `is_scope_complete`, 범위·원천·가져온 건수, `distinct_offer_count`, `error_count`, 시간, `legacy_batch_id`; 완료 조건 CHECK에 33/33과 건수 조건 |
| `listing` | `id`, `provider`, `source_offer_id` 유일, `source_complex_id`, `source_area_id`, `latest_payload_id` FK→payload |
| `listing_observation` | PK `(run_id, listing_id)` 각각 FK→run/listing; `raw_payload_id`, `trade_type`, `raw_price`, `price_amount_krw`, `price_provenance`, `exclusive_area_m2`, `area_status`, `source_area_id`, `source_complex_id`, `complex_id_provenance`, `observed_at` |
| `listing_detail_fetch_state` | `listing_id` PK/FK, `status`, 시도 및 재시도 시각, `last_http_status`, `source_payload_id`, `parsed_complex_id` |
| `source_payload` | `id`, `provider`, `content_type`, `sha256`, `raw_body`, `raw_json`, `source_uri`, 수집/저장 시각 |
| `legacy_observation_version`, `legacy_confirmed_listing_mapping` | 이관 원본 관측 버전·매물 연결 근거. `listing_id`, payload 또는 complex FK |
| `transaction_backfill_run` | UUID `id`, `run_kind`, `status`, 시작/종료 시각 |
| `transaction_monthly_checkpoint` | `(region_code, contract_month)` 유일, `current_snapshot_id` FK, 마지막 성공/시도 실행과 시각 |
| `transaction_month_snapshot` | `checkpoint_id`, `run_id` FK, status, expected/actual count; COMPLETED면 두 건수 일치 CHECK |
| `transaction_source_page` | `snapshot_id` FK, page 번호 유일, `raw_xml`, `raw_hash`, `source_payload_id` |
| `transaction_row` | PK `(snapshot_id,item_ordinal)`, snapshot FK, `apt_seq`, `contract_date`, `exclu_use_ar`, `deal_amount_krw`, `cancel_deal_type`, `cancel_deal_day`, `source_item` |
| 뷰 `daily_complete_list_run` | 오류 0·COMPLETED·scope complete 중 KST 날짜별 최신 1회 |
| 뷰 `transaction_current` | checkpoint가 가리키는 동일 checkpoint의 COMPLETED snapshot 행만 |
| 뷰 `transaction_eligible_sale` | current에서 취소 구분과 취소일 양쪽 모두 공백인 행만 |

재현(비밀번호나 payload 내용을 출력하지 않음):

```sql
BEGIN READ ONLY;
SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema='v2' ORDER BY table_name,ordinal_position;
SELECT conrelid::regclass, conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='v2'::regnamespace ORDER BY 1,2;
SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='v2' ORDER BY 1,2;
SELECT viewname,definition FROM pg_views WHERE schemaname='v2';
COMMIT;
```

## 데이터 흐름과 현재 필터

`collectors/kcr_parsers.py:333-348,366`에서 원문에 명시된 `kcr_apt_idx`만 추출하고 충돌 시 비움. `collectors/v2_store.py:69-149`는 목록 payload→listing 및 run별 observation에 원천 ID·근거·가격·면적을 저장하고, 단지/면적 ID로 `complex_area_type`을 조회한다. 상세는 `collectors/kcr_detail_crawling.py:103-125`에서 원문 payload와 상태를 남기고 현재 listing을 보강한다. 과거 observation은 그 시점의 `source_complex_id`를 사용한다. `collectors/run_audit.py:10-41`, `v2_store.py:154-184`는 중복 카드의 충돌을 검사하고 정상 중복은 구분해 33/33 완료 여부를 결정한다.

| 경로 | 현재 포함 조건과 한계 |
|---|---|
| `backend/app/main.py:52-110` asking-days | KST 날짜별 최신 완료 목록, 관측의 요청 단지 ID, 매매·양수 가격·`SOURCE_PARSED`·`VERIFIED` 면적, 요청 면적 ±0.5㎡ (`backend/app/domain/rules.py:15,40-57`). 해당 단지 존재 및 요청 면적형 고유성 별도 확인 없음. |
| `backend/app/api/v2_prices.py:95-185` comparison | 요청 단지 존재, 완료일 관측 ID·같은 가격/면적 조건. 요청 면적형이 실제 단지 면적형에 속하는지, 다중 면적형 여부는 확인하지 않음. 확정 MOLIT APT_SEQ만 거래 조회, 표본 각각 3개 미만이면 괴리 미표시. |
| `backend/app/api/v2_prices.py:187-212` data-quality | 완료일의 양수 전용면적·같은 가격/면적·원천 ID만 집계. 단지 존재 조인·면적형 유일성 검증 없음. 전체 무번호 관측 수와 완료일 포함 건수는 분모가 다름. |
| `backend/app/api/v2_unlinked.py:45-110` | 관측 당시 ID와 현재 listing/payload ID를 별도 표시하며 단지 존재를 분류한다. 분석 가격 API와 다른 경로. |

DB 관측 PK는 한 실행에서 같은 매물 중복을 막지만 서로 충돌한 원본 카드의 처리 근거는 실행 감사 결과에 달려 있다. `complex_mapping` 현재 CONFIRMED는 KCR APT_IDX 566, REB REB_COMPLEX_ID 566, MOLIT APT_SEQ 0: REB를 MOLIT 연결로 취급할 수 없다.

## 기준 집계와 재현 SQL

V2 DB에서 `docker exec -i jeju-property-v2-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X'`에 SQL을 전달했다. 각 조회는 `BEGIN READ ONLY; ... COMMIT;` 안에서 수행했다.

- 최신 완전 목록 run 51: 2026-11-15 23:11:02 KST, 33/33, 카드 7,985, 고유 관측 7,797, 오류 0, 중복 노출 188. 이전 run 50은 PARTIAL. 완전일 관측: 11-13 run 26 7,842, 11-14 run 4 7,826, 11-15 run 51 7,797; 해당 관측 당시 ID 없음 각각 2,696/1,997/1,909.
- run 51의 현재 listing ID 있음 6,134, 없음 1,663 = 미시도 1,609 + 상세 확인 후 번호 없음 51 + 404 3. 관측 당시 ID 있음 5,888. 상세 보강이 진행 중이므로 현재 listing 숫자는 변동한다.
- 아래 **진단용 우선순위**로 관측 시점 기준 7,797 = ID 없음 1,909 + 단지 없음 0 + 면적 미검증 26 + 가격 오류 601 + 매매 아님 0 + 현재 API 조건 후보 5,261. 이는 전체 단지의 면적형 유일성까지 검증한 최종 정책 적격 수가 아니다.
- 실거래 현재 502 지역·월 (50110/50130 각 251, 최대 거래월 202611), 현재 행 63,069, 취소 1,118, 유효 61,951. 마지막 성공 각 11-15 01:47 KST. 스냅샷 COMPLETED 515, 원천 페이지 521개 모두 XML 보유. `transaction_backfill_run`: BACKFILL COMPLETED 502, REFRESH COMPLETED 13. 현재 포인터가 완료 거래월을 가리키는 구조이며 수집 실행의 운영 주체는 별개 문제다.
- 전체 관측 92,038, listing 19,661, 단지 745, 검증 면적형 3,080, 완료일 3, data-quality API 기준 완료일 가격 조건 13,866, 전체 관측 중 ID 없음 31,911. 전체 완료 실행은 4회이나 같은 KST 날짜 최신만 선택하여 완료일은 3일이다.

```sql
BEGIN READ ONLY;
SELECT id,status,is_scope_complete,expected_scope_count,completed_scope_count,source_row_count,imported_row_count,distinct_offer_count,error_count,finished_at AT TIME ZONE 'Asia/Seoul',legacy_batch_id FROM v2.crawl_run WHERE provider='KCR' AND kind='LIST_COLLECTION' ORDER BY id DESC LIMIT 8;
SELECT r.day,r.run_id,count(*) observations,count(DISTINCT o.listing_id) unique_listings,count(*) FILTER(WHERE o.source_complex_id IS NULL) no_observed_id FROM v2.daily_complete_list_run r JOIN v2.listing_observation o ON o.run_id=r.run_id GROUP BY 1,2 ORDER BY 1 DESC;
WITH x AS (SELECT run_id FROM v2.daily_complete_list_run ORDER BY day DESC LIMIT 1)
SELECT count(*) total,count(*) FILTER(WHERE l.source_complex_id IS NOT NULL) current_id,count(*) FILTER(WHERE l.source_complex_id IS NULL) current_no_id,count(*) FILTER(WHERE l.source_complex_id IS NULL AND s.listing_id IS NULL) untried,count(*) FILTER(WHERE l.source_complex_id IS NULL AND s.status='FETCHED_WITHOUT_COMPLEX') fetched_no_id,count(*) FILTER(WHERE l.source_complex_id IS NULL AND s.status='HTTP_404') http_404,count(*) FILTER(WHERE l.source_complex_id IS NULL AND s.listing_id IS NOT NULL AND s.status NOT IN ('FETCHED_WITHOUT_COMPLEX','HTTP_404')) other_attempted,count(*) FILTER(WHERE o.source_complex_id IS NOT NULL) observed_id FROM x JOIN v2.listing_observation o ON o.run_id=x.run_id JOIN v2.listing l ON l.id=o.listing_id LEFT JOIN v2.listing_detail_fetch_state s ON s.listing_id=l.id;
WITH x AS (SELECT run_id FROM v2.daily_complete_list_run ORDER BY day DESC LIMIT 1), a AS (SELECT o.*,c.id cid FROM x JOIN v2.listing_observation o ON o.run_id=x.run_id LEFT JOIN v2.complex c ON c.primary_kcr_apt_idx=o.source_complex_id)
SELECT CASE WHEN source_complex_id IS NULL THEN 'no_observed_id' WHEN cid IS NULL THEN 'no_complex' WHEN area_status IS DISTINCT FROM 'VERIFIED' OR exclusive_area_m2 IS NULL OR exclusive_area_m2<=0 THEN 'area_not_verified' WHEN price_amount_krw IS NULL OR price_amount_krw<=0 OR price_provenance IS DISTINCT FROM 'SOURCE_PARSED' THEN 'invalid_price' WHEN trade_type IS DISTINCT FROM '매매' THEN 'not_sale' ELSE 'eligible_candidate' END reason,count(*) FROM a GROUP BY 1 ORDER BY 1;
SELECT region_code,count(*),max(contract_month),max(last_success_at) AT TIME ZONE 'Asia/Seoul' FROM v2.transaction_monthly_checkpoint WHERE current_snapshot_id IS NOT NULL GROUP BY 1;
SELECT count(*) current_rows,count(*) FILTER(WHERE btrim(coalesce(cancel_deal_type,''))<>'' OR btrim(coalesce(cancel_deal_day,''))<>'') cancelled FROM v2.transaction_current;
SELECT run_kind,status,count(*),max(finished_at) AT TIME ZONE 'Asia/Seoul' FROM v2.transaction_backfill_run GROUP BY 1,2;
SELECT status,count(*) FROM v2.transaction_month_snapshot GROUP BY 1;
SELECT count(*) pages,count(*) FILTER(WHERE raw_xml IS NOT NULL) with_xml FROM v2.transaction_source_page;
SELECT provider,identifier_type,match_status,count(*) FROM v2.complex_mapping WHERE valid_to IS NULL GROUP BY 1,2,3;
COMMIT;
```

## 백업과 복원 계획 (미실행)

루트에 `jeju_v2_pre_phase2.dump`, `v2_before_collectors.dump`, `v2_before_0005.dump`가 존재하며 `docs/CRAWL_QUALITY_FIX_README.md:25`는 `docker compose exec -T db pg_dump -U jeju_v2 -d jeju_property_v2 -Fc > v2_before_0005.dump`를 기록한다. 파일 존재만 확인했고 유효성·복원 성공은 미확인이다. DB 변경이 승인된 이후 새 백업 및 별도 임시 DB 복원 예시(비밀값 불필요, 실제 실행 전 이름·공간·소유권 확인):

```sh
docker compose exec -T db pg_dump -U jeju_v2 -d jeju_property_v2 -Fc > v2_before_next_stage.dump
docker compose exec -T db createdb -U jeju_v2 jeju_v2_restore_test
docker compose exec -T db pg_restore -U jeju_v2 -d jeju_v2_restore_test --no-owner --exit-on-error < v2_before_next_stage.dump
# 임시 DB에서 최근 관측과 거래월·건수 읽기 전용 비교 후 결과를 기록한다.
```

복원 테스트 DB는 원본과 별도이며 삭제도 별도 승인 없이 수행하지 않는다. 이 단계에서는 백업·복원·DB 변경을 실행하지 않았다.

## 다음 단계 최소 수정 후보와 위험

단계 1 착수 전 실제 범위를 재확인해야 한다: `backend/app/main.py`, `backend/app/api/v2_prices.py`, `backend/app/domain/rules.py`, 관련 `backend/tests/test_comparison_api_contract.py` 및 규칙 테스트. 중복 충돌과 과거 증거 검증에 기존 정보가 부족하면 `collectors/run_audit.py`, `collectors/v2_store.py`와 마이그레이션 필요 여부를 별도 판단한다. 새 파일이나 DB 변경을 확정하지 않는다.

위험: V1 실제 DB 연결 및 모든 스케줄 분리 미확인; V2 목록·단지·실거래 자동 실행 미확인; 초기 마이그레이션 누락; 백업 복원 미시험; 테스트 환경 및 기존 실패는 별도 기준 문서 참조. 현재 수집기가 계속 쓰므로 전후 수치의 시간 차이를 인위적 데이터 변화로 해석하면 안 된다.

## 2026-11-16 00:52 KST — 단계 0 보완 조사 및 기존 미확인 사항 갱신

이 절은 위 초기 조사 시점의 미확인 상태를 보완한다. 아래 연결 대상은 확인 시점의 설정이며, 외부 실행권이나 미래의 설정 변경까지 보증하지 않는다.

### 백엔드 격리 테스트

운영 컨테이너에 설치하거나 변경하지 않고 기존 API 이미지를 기반으로 일회성 별도 컨테이너를 띄워 Python 3.12.16 가상환경을 `/tmp/v2-test`에 만들었다. 백엔드 소스는 읽기 전용 마운트, 테스트 캐시와 bytecode 쓰기 비활성. `backend/pyproject.toml`의 범위 그대로 FastAPI `>=0.110,<1`, uvicorn `>=0.27,<1`, psycopg[binary] `>=3.1,<4`, pytest `>=8,<10`, httpx `>=0.27,<1`을 설치했다. 결과 FastAPI 0.163.1, uvicorn 0.54.0, psycopg 3.3.9, pytest 9.2.0, httpx 0.28.1; **26 passed, 수집 오류 0**, Starlette TestClient의 httpx 사용 중단 예정 경고 1개. 기존 Python 3.9 가상환경 오류는 의존성/버전 환경 문제로 구분된다. 일회성 컨테이너는 `--rm`으로 종료됐다.

### 초기 마이그레이션과 재구성 범위

- `git log --all -- db/migrations/0001_core.sql db/migrations/0002_import_support.sql`, `git rev-list --all --objects` 검색 결과 두 경로의 이력·객체 없음. `git check-ignore`에서도 해당 경로는 무시 규칙에 해당하지 않았다. 따라서 **현재 접근 가능한 Git 이력에 수록되지 않았음**은 확인되나, 과거 작업 디렉터리에서 실제 손실됐는지와 다른 백업에 원본이 존재하는지는 단정할 수 없다.
- `/Users/seongjki/Documents`, `/Users/seongjki/Downloads`, 실행 중인 V1 크롤러 `/app`, V2 API `/srv`에서 같은 이름의 파일을 찾지 못했다. V2 DB 컨테이너의 `/docker-entrypoint-initdb.d/0001_core.sql`, `0002_import_support.sql`은 읽기 전용 bind mount이나 실제로 **빈 디렉터리**다 (`ls -la`, `docker inspect`). 현재 운영 DB가 어떻게 최초 생성되었는지는 미확인이다.
- 루트 백업 세 개의 `pg_restore -l` 검사: `jeju_v2_pre_phase2.dump`, `v2_before_collectors.dump`는 V2 테이블 16개·뷰 3개, `v2_before_0005.dump`는 테이블 17개·뷰 3개. 후자의 테이블 이름 17개와 운영 DB의 `pg_tables` 이름 17개는 동일하다.
- `pg_restore --schema-only --no-owner --no-privileges -f -`로 `v2_before_0005.dump`의 DDL을 추출하고, `pg_dump --schema=v2 --schema-only --no-owner --no-privileges`의 현재 DDL과 비교했다. dump 생성 버전·일시 주석과 무작위 `\\restrict` 토큰을 제외한 차이는 `crawl_run_check1` 하나가 `crawl_run_complete_scope_v2_chk`로 바뀌며 `source_row_count = imported_row_count`가 `>=`로 변경된 것뿐이다. 이는 저장소 `db/migrations/0005_allow_consistent_duplicate_list_cards.sql:8-36`의 변경과 일치한다. 이는 초기 0001/0002 원본을 찾았다는 뜻이 아니며, 스키마 텍스트 비교이지 백업 복원 성공이나 데이터 일치를 입증하지 않는다. 최초 `pg_restore` 시 `-f` 누락 실패 후 `-f -`로 재실행했다.
- **재구성안(이번에는 실행하지 않음):** 운영 스키마의 schema-only dump 또는 검증된 `v2_before_0005.dump` 스키마와 0005를 근거로, 잃어버린 원본을 위장하지 않는 새 이름의 기준선 DDL을 별도로 만든다. 테이블·컬럼·기본값·제약·FK·인덱스·시퀀스/identity·뷰·함수·소유권/권한 및 확장 의존성, 0004/0005 포함 여부를 명시한다. 현재 상태 기준선이면 0004/0005를 다시 적용하지 않도록 새 DB 초기화 순서를 따로 정한다. 임시 독립 DB에서 신규 기준선만 적용하고 `pg_dump --schema-only`와 카탈로그(제약 정의·인덱스·뷰·함수 포함)를 운영 DB와 대조하며 차이가 0이거나 모두 근거 있게 설명될 때만 통과시킨다. 백업 전체를 별도 임시 DB에 실제 `pg_restore --exit-on-error`하고 관측·거래월·취소 건수를 원본과 대조하는 시험도 별도로 필요하다. 재구성안 확정은 복원 시험 성공을 의미하지 않는다. 임시 DB 생성·삭제도 이번에는 하지 않았다.

### V1/V2 쓰기 경계와 실행권

- 실행 중인 V1 크롤러의 `/app/db_connection.py`는 `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB` 환경값을 우선 사용하고 없으면 `db`, `5432`, `real_estate`를 사용한다. 패스워드·계정은 기록하지 않는다. `PGOPTIONS='-c default_transaction_read_only=on'`을 별도 조회 프로세스에만 지정하여 실제 연결한 결과 DB `real_estate`, 서버 `172.20.0.2:5432`, `transaction_read_only=on`이었다. `docker inspect`에서 그 주소는 `prop_stat_network`의 `jeju_real_estate_db`다.
- V2 상세 작업자에서 별도 읽기 전용 psycopg 연결 결과 DB `jeju_property_v2`, 서버 `172.22.0.2:5432`, read-only `on`; 해당 주소는 `jeju-property-v2_default`의 `jeju-property-v2-db-1`. 설정상 두 컨테이너 모두 호스트 이름은 `db`지만 서로 다른 Docker 네트워크에서 해석된다. 실제 V2 상세 worker의 `PGDATABASE`, `V2_COLLECTOR_WRITE_ENABLED`는 각각 `jeju_property_v2`, `YES`다.
- `collectors/v2_store.py:19-41`은 실제 연결 후 `current_database()`가 `jeju_property_v2`가 아니면 연결을 닫고 오류를 낸다. `collectors/kcr_crawling.py:107-112`, `kcr_complex_crawling.py:35-38`, `kcr_detail_crawling.py:89-102`, `detail_worker.py:32-35`는 쓰기 허가 `YES` 검사와 그 연결을 사용한다. 이는 **DB 이름 검증**이지 서버 정체성 자체의 암호학적 검증은 아니다. 확인한 현재 네트워크와 설정에서는 V1 DB와 분리되어 있다.
- V1 Compose 경로는 `/Users/seongjki/Documents/jeju_prop_stat/docker-compose.yaml`, V2는 세 Compose 파일이다. Compose interpolation은 셸 환경이 우선하고 지정된 `--env-file` 또는 프로젝트 `.env`가 그 다음이며, 컨테이너에 적용되는 값은 서비스 `environment`가 `env_file`보다 우선한다. 실제 실행 컨테이너 환경은 생성 당시 값이므로 현재 파일만으로 소급 판단하지 않았다. V1에는 `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASS` 관련 이름이 사용되고 V2는 `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `V2_COLLECTOR_WRITE_ENABLED`를 사용한다. 비밀 변수값은 출력·기록하지 않았다. `docker compose ... --profile manual-collector config --format json`에서 수동 collector는 DB `jeju_property_v2`, 쓰기 `NO`, 상세 작업자는 같은 DB, `YES`로 확인했다. 이는 현재 Compose 해석값이며 수동 collector 실행 이력을 증명하지 않는다.
- 호스트 사용자 `crontab -l`: 등록 없음; `launchctl list`와 표준 LaunchAgents/LaunchDaemons 파일명에서 jeju/kcr/property 일치 항목 없음. 이 검사는 다른 계정, 다른 머신, 외부 서비스, 무관한 이름의 작업을 배제하지 못한다. V2 목록·단지·실거래의 외부 자동 스케줄은 여전히 미확인이고, 기존 작업을 변경하지 않았다.

### Git 보안 조사

`git ls-files` 및 추적 파일 내용을 비출력 패턴 검사했다. 현재 추적 중인 `.env` 원본, 덤프, 로그, 개인 키 확장자 파일은 없으며 `.env.example`은 추적된다. 두 HTML (`backend/app/static/kcr-html-audit.html`, `unlinked.html`)은 원천 수집 HTML이 아닌 UI 소스다. 추적 JSON 세 개는 최초 커밋 `a7c0af8`부터 존재한다.

- `kcr-detail-diagnostics.json`: 매물 ID·제목·원천 URL·수집 상태 및 HTML 해시 등의 진단 표본이 포함된다. 원본 HTML 태그, 전화번호와 자격증명 키 패턴은 발견되지 않았지만 개별 매물 정보가 있어 정책상 수집 자료 노출 위험이 있다.
- `script_2.json`: 매물 ID·단지 ID·HTTP 상태 등 수집 결과 포함. `script_1.json`은 JSON 확장자이나 단일 JSON으로 파싱되지 않는 텍스트다. 세 파일에서 기본 전화번호/자격증명 패턴은 발견되지 않았으나 포괄적 비밀·개인정보 부재 증명이 아니다.
- 추적 파일 전체의 제한된 개인키/일부 자격증명 패턴 검사에서도 후보 0건. 이미 Git 이력에 들어 있으므로 향후 추적 중지나 무시 규칙만으로 과거 이력·원격 노출이 없어지지 않는다. 원격으로 실제 노출됐는지는 확인하지 않았다. 별도 승인 후 파일 내용 상세 검토, 현재 추적 해제 및 필요 시 원격 접근·이력 정리 방안을 결정한다. 이번에는 파일 제거·기록 삭제·push를 하지 않았다.

- **인증정보 노출 확인:** 값 자체를 출력하지 않고 `.env.example`과 로컬 `.env`, 실행 중인 `jeju-property-v2-db-1`의 `POSTGRES_PASSWORD`를 메모리에서 비교한 결과 세 값이 일치했다. 따라서 추적 중인 예시 파일에 현재 컨테이너 설정과 같은 V2 DB 비밀번호가 포함되어 있다. DB의 실제 인증 검증이나 원격 접근 이력은 조사하지 않았으나, 노출된 인증정보로 취급해야 한다. 별도 승인 후 V2 전용 비밀번호 교체와 의존 서비스 갱신, 예시를 비밀값 없는 자리표시자로 변경하고, 노출 범위·Git 이력 및 원격 대응을 검토해야 한다. 이번 지시의 DB/운영 변경 금지와 커밋 금지에 따라 어느 조치도 실행하지 않았다.

### 2026-11-16 00:55 KST — V2 비밀번호 교체

CTO가 `.env`를 수정하고 처리를 지시한 뒤, V2 서비스에 한정하여 반영했다. 기존 상세 회차 종료를 확인하고 `docker compose exec -T db pg_dump -U jeju_v2 -d jeju_property_v2 -Fc > v2_before_password_rotation.dump`로 V2 백업을 생성했다. `pg_restore -l`은 아카이브 목차 134줄을 읽었다. 파일은 Git 미추적이며 **복원 시험은 하지 않았다**.

운영 DB에서 `jeju_v2` 역할의 비밀번호만 새 값으로 교체하고 V2 `db`, `api`, `v2-detail-worker` 컨테이너를 새 Compose 환경으로 재생성했다. 비밀번호는 표준입력으로만 전달하고 출력하지 않았다. 새 인증 성공·이전 인증의 PostgreSQL 비밀번호 인증 거부를 확인했다. `/ready`, `/api/v2/coverage` 정상, 상세 작업자 재시작 후 새 회차 진행을 확인했다. 재시작으로 상세 작업자 회차가 평소 대기 만료 전에 시작되었으므로 이후 payload 수 증가가 가능하다. V1 컨테이너는 변경하지 않았다.

읽기 전용 SQL 전/후 (`listing`, `listing_observation`, `source_payload`, `transaction_row`, `transaction_current`, 최신 완료일): 전 `19661, 92038, 59398, 64061, 63069, 2026-11-15`, 후 `19661, 92038, 59404, 64061, 63069, 2026-11-15`. payload 6건 증가는 재시작된 상세 수집의 진행과 시간상 부합하나 각 행의 원문 대조는 하지 않아 단정하지 않는다. 원본 삭제·소급 변경은 수행하지 않았다.

추적 `.env.example`은 실제 비밀번호 대신 자리표시자로 수정했다. **기존 비밀번호는 현재 Git 이력에 남아 있으며**, 원격 노출 여부는 미확인이다. 구 비밀번호가 DB에서 거부되는 것은 확인했으나 다른 시스템에서 재사용됐는지는 모른다. 이력 정리·원격 조치 및 진단 JSON 처리는 승인 없이 수행하지 않았다. 되돌리기 시 백업 복원은 비밀번호 역할 변경을 자동으로 되돌리지 않는다(`pg_dump`는 클러스터 역할 전역 정의를 포함하지 않음). 장애 시 별도 V2 전용 비밀번호로 역할과 세 서비스 설정을 일치시켜 재시작하며 노출된 구 비밀번호 재사용은 피한다.
