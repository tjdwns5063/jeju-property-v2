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
