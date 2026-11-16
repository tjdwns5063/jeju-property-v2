# 단계 2A — 국토교통부 거래 수집기 (BLOCKED)

검증 시각: 2026-11-17 00:26 KST. 브랜치 `feat/v2-stage-2-transactions`, 기준 커밋 `a498307`. 운영 DB 쓰기, 스키마 변경, 정기 스케줄, V1 변경, push 없음. 첫 일별 예약은 21:00 이전이므로 **ACTIVE / FIRST_RUN_PENDING**. `python3 scripts/check_daily_kcr.py --date 2026-11-17`의 MISSING은 이 시각에 예약이 아직 오지 않았다는 뜻이며 예약 실패의 증거가 아니다.

## 구현과 안전 경계

`collectors/molit_transactions.py`는 V1 `crawling/actual_transaction_crawler.py`의 요청·파싱 방식을 참고해 V2용으로 구현했다. 50110/50130, 월별 페이지 및 전체 건수 검증, 원천 응답과 메타데이터, 원천 행, 취소 표시와 취소일을 보존한다. API 키는 출력하거나 URL 메타데이터에 포함하지 않는다. `tests/test_molit_transactions.py`는 익명 시험자료를 사용한다. **CLI `--apply`는 검증 미완료로 차단되어 있으며 운영 준비가 아니다.** `store_month`는 격리 DB 검증용으로 직접 호출했다.

실제 스키마: `transaction_backfill_run` → `transaction_month_snapshot` → `transaction_source_page`/`transaction_row`; `transaction_monthly_checkpoint.current_snapshot_id`가 최신 완료 스냅샷을 가리킨다. 거래행 PK는 `(snapshot_id,item_ordinal)`, 단지 원천 식별은 지역과 `apt_seq`이며 내용 유사성으로 행을 합치지 않는다. 취소 표시와 취소일을 원문과 함께 저장하고 기존 `transaction_current` 및 유효 거래 정책은 변경하지 않았다.

체크포인트 ID는 기본값과 연결된 시퀀스가 없으며 기존 ID는 6~509다. 작성자는 트랜잭션 단위 전역 advisory lock을 획득하고 `max(id)+1`을 명시해 신규 ID를 할당한다. 이 잠금은 **같은 규칙을 따르는 수집기끼리만** 직렬화하며, 이를 무시하는 다른 쓰기 주체에 대한 안전성은 미확정이다. 지역·월 고유 제약, 스냅샷·run·페이지·행 FK를 유지한다. 새 스냅샷의 행과 완료 상태, 현재 포인터와 성공 시각을 같은 트랜잭션으로 커밋한다. API 검증 실패는 포인터를 바꾸지 않고 실패 상태를 기록한다. DB 예외는 트랜잭션 전체가 롤백돼 포인터는 보존되나 실패 run 기록도 롤백된다. 이것은 미해결 사항이다. 이전 완료 스냅샷 및 원본 거래행은 삭제하지 않는다.

정상 구조의 총건수 0 응답은 허용하되 이전 완료 스냅샷이 0보다 클 경우 의심스러운 0으로 처리한다. 누락된 body/items, XML·API 오류, 페이지 수·총건수 및 항목 지역/월 불일치 등은 성공하지 않는다. 단, 0 응답의 실제 원천 사례와 원천이 동일 건수로 서로 다른 페이지를 잘못 반복하는 경우의 검증은 아직 충분하지 않다.

기본 후보는 KST 현재월을 포함한 최근 6개월, 두 지역이다. 2026-06~11 현재 원천 행 합계는 월별 171/148/135/114/172/60, 합계 800건이며 12개 지역월의 기존 각 스냅샷 쌍을 `source_item EXCEPT ALL`로 비교했을 때 차이는 모두 0이다. 이는 6개월이 충분함을 입증하는 취소·지연 사례가 아니다. 6개월과 CTO 계획의 12개월 중 운영 정책은 변경 사례와 호출량을 추가 검토해 확정해야 한다. 미래 월과 역순 범위는 거부한다. 과거 BACKFILL은 기존 현재 포인터가 있으면 기본적으로 건너뛴다.

## 실제 DB 읽기 전용 기준 및 보존

수집 전/후 운영 SQL 집계는 모두 체크포인트 502, 현재 포인터 502, 현재 행 63,069, 취소 관련 1,118, 유효 61,951, 전체 과거 포함 거래행 64,061, 원천 페이지 521이다. `BEGIN READ ONLY` 안에서 `count(*) FROM v2.transaction_monthly_checkpoint`, `count(*) FROM v2.transaction_row`, `count(*)` 및 취소 필터를 적용한 `v2.transaction_current`, `count(*) FROM v2.transaction_source_page`를 조회했다. run 52 관측 7,845, 전체 관측 99,883. 수집기의 운영 DB 쓰기는 수행하지 않았고 원본 보존을 확인했다. 운영 상세 작업자는 계속 진행하므로 상세 payload 등의 전체 수는 변할 수 있다.

## 백업과 별도 복원 시험

새 백업은 `docker exec jeju-property-v2-db-1 pg_dump -U jeju_v2 -d jeju_property_v2 -Fc > .local-v2-stage2/backup.dump`로 만들고 접근 권한 600으로 제한했다. 이 덤프는 민감 자료이며 Git 미추적이다. 별도 `jeju-v2-stage2-restore` PostgreSQL 16 컨테이너의 빈 DB에 `docker exec -i jeju-v2-stage2-restore pg_restore -U jeju_v2 -d jeju_property_v2 --no-owner --no-acl --exit-on-error < .local-v2-stage2/backup.dump`를 실행했고 종료 코드 0이었다. 복원 직후 운영/복원 읽기 전용 집계:

| 비교 | 운영 | 복원 |
|---|---:|---:|
| 체크포인트 | 502 | 502 |
| 전체 거래행 | 64,061 | 64,061 |
| 현재 거래행 | 63,069 | 63,069 |
| 전체 지역·월·현재 포인터 정렬 집합 MD5 | daaf9b2bc7166cadbde5c58b15634361 | daaf9b2bc7166cadbde5c58b15634361 |
| 정렬 첫 거래행 100개 source_item 집합 MD5 | 456bf6fb819218546853db71d408f585 | 456bf6fb819218546853db71d408f585 |
| 정렬 첫 원천 XML 페이지 10개 집합 MD5 | 44ab0f1db624472bfbdbdaa7a5d36fe7 | 44ab0f1db624472bfbdbdaa7a5d36fe7 |

집합 해시는 각 정렬 키와 개별 `md5(source_item::text)` 또는 `md5(raw_xml)`을 연결한 문자열의 MD5다. 고정 표본 검증이며 모든 본문을 대조한 것은 아니다. 원본 DB가 계속 쓰는 동안 백업과 대조가 수행되므로 변동 시에는 원인을 설명하고 새 백업으로 재검증한다. 복원 명령 실패, 건수/포인터/해시 불일치 또는 원인 불명 변화 시 운영 쓰기를 중단하고 백업 및 복원 로그를 보존한 뒤 원인을 해결하고 새 백업으로 다시 시험한다. 테스트 컨테이너는 운영 DB와 분리됐으며 백업과 복원본은 로컬에 남겨 두었다.

## 시험과 실제 API

- `V2_ISOLATED_LOCK_TEST=YES V2_TRANSACTION_ISOLATED_TEST=YES PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests`: 68 passed, LibreSSL 경고 1. 기존 잠금 테스트는 운영 스키마만 복제한 별도 55439 DB에서, 신규 실거래 테스트는 별도 55440 복원 DB에서 실행했다.
- `docker run --rm -v "$PWD/backend:/work" -w /work jeju-property-v2-api sh -c 'pip install -q pytest httpx && PYTHONDONTWRITEBYTECODE=1 python -m pytest -p no:cacheprovider -q tests'`: 37 passed, Starlette 경고 1. 최초 호스트 `.venv` 실행은 FastAPI 미설치로 수집 오류였고, 위 격리 환경에서 재실행해 통과했다.
- 격리 DB에서 신규 월 추가, 재수집, 동일 거래행 2건 보존, 취소일 포함 및 금액·면적·층 변경, 빈 응답 경계, 실패 후 현재 포인터 유지, 재시도, 포인터 전환 직전 DB 오류와 전체 롤백을 확인했다. 단위 시험에서 지역·월 불일치, 페이지 총건수 불일치·빈 중간 페이지, 타임아웃 및 API 오류를 확인했다. 모든 요구 반례를 실제 DB 저장과 결합해 시험한 것은 아니다.
- 실제 API를 50110/202610으로 두 번 호출해 별도 복원 DB에 저장했다. 각 실행 120행, 두 번째 현재 취소 관련 2행. 운영의 같은 월도 120행/취소 2행이다. API 키는 실행 중인 V1 컨테이너 환경에서 메모리로만 읽었으며 출력·저장하지 않았다. V1 DB·스케줄러·코드는 사용하거나 변경하지 않았다. 같은 건수는 전체 거래 원문의 일치를 증명하지 않는다.

## 미해결 및 판정

1. DB 오류로 전체 트랜잭션이 롤백되면 실패 run과 이미 받은 원문까지 롤백된다. 오류 기록과 원본 보존의 별도 내구성 경계 및 실제 DB 연결 중단 복구 시험이 필요하다.
2. 실제 API 응답 원문과 이관 원문의 거래행별 대조, 서귀포 실호출, 실제 정상 0건 검증, 모든 요구 반례의 격리 DB 종단간 시험이 남았다. 기존 API 회귀 테스트 통과가 운영 API 대조 전체를 대신하지 않는다.
3. 6개월 정책의 지연·정정 사례 및 호출량 근거가 부족하고 advisory lock을 무시하는 별도 쓰기 주체와의 ID 경합은 방지하지 못한다. 운영 동시 실행 조건과 복구 정책을 확정해야 한다.
4. 최초 예약은 아직 도래하지 않았다. 21:00 이후 새 run·33/33·오류·충돌·관측·API 반영과 기존 관측을 별도 확인해야 한다.

**단계 2A: BLOCKED. 운영 DB 쓰기 승인을 요청하지 않는다.** 테스트 통과나 복원 성공만으로 미완료 항목을 통과로 간주하지 않는다.
