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

## 단계 2B 중간 결과 — BLOCKED (2026-11-17 18:59 KST)

격리 검증 중 기존 회귀 시험이 실패하여 구현을 완료로 간주하지 않고 중단했다. 브랜치 `feat/v2-stage-2b-durability`의 변경은 **검증되지 않은 작업 중인 초안**이며 커밋하지 않았다. 운영 DB 쓰기, 운영 적용, 정기 실거래 갱신 활성화, V1 변경, push는 하지 않았다. CLI `--apply` 차단은 유지된다.

### 설계 초안과 확인 범위

- `collectors/molit_spool.py`는 기존 원천 페이지가 스냅샷 FK에 종속되어 롤백되는 문제를 피하기 위한 로컬 대기 저장소 초안이다. 절대 경로의 기존 0700 디렉터리 아래 실행별 0700 디렉터리에 0600 JSON을 쓰고, XML 바이트·지역·월·페이지·실행 UUID·수신 시각·SHA-256을 기록한다. 파일 fsync, 원자적 교체, 디렉터리 fsync가 모두 성공한 이후를 영속 저장 성공으로 취급한다. API 키와 전체 인증 URL은 저장하지 않는다. 완성 전 종료의 원문 보존은 보장하지 않는다. 자동 삭제는 없다. `.molit-spool/`은 Git에서 제외한다. 검증용 호스트 경로 `.molit-spool/`에 실제 응답이 남아 있으며 수명 관리와 운영용 볼륨 설정은 아직 확정되지 않았다.
- `collectors/molit_transactions.py` 초안은 페이지 확보 후 단일 DB 트랜잭션에서 스냅샷·행·현재 포인터를 전환하고, 실패 시 별도 트랜잭션으로 실패 run 기록을 시도한다. DB 연결이 끊기면 대기 저장소의 상태 기록이 복구 단서다. 완료된 원문을 실행 UUID로 재처리하고 동일 원천의 반복 재처리를 막는 경로를 추가했다. 현재월 포함 최근 6개월 기본값과 `--months` 설정을 준비했다. 프로세스 강제 종료 후 전체 조정·실패 상태 복구, 불완전 페이지 집합의 재수집, 실패 상태 기록의 모든 장애 경계는 검증되지 않았다. 운영 사용 금지다.
- `tests/test_molit_durability.py`는 격리 DB에서 여러 페이지 확보 후 스냅샷 삽입·거래행 삽입·완료 상태 변경·포인터 변경 지점의 SQL 오류, 연결 세션 강제 종료, 대기 저장 실패를 시험했다. SQL 오류 네 지점에서는 이전 포인터 유지와 대기 원문 보존, 재처리와 중복 없는 현재 2행을 확인했다. 연결 종료 시험은 DB 서버 전체 중단이 아니라 PostgreSQL 클라이언트 세션을 `pg_terminate_backend`로 종료한 시험이며 새 연결에서 이전 포인터 및 재처리를 확인했다. 서버 중단·복구와 프로세스 SIGKILL·동시 실행·ID 충돌은 미시험이다. 대기 저장 실패 시험은 포인터 유지까지만 확인했다.

### 실제 원천과 격리 DB

실제 API를 두 지역 202610에 대해 각각 1회 호출하고 별도 격리 DB에 저장한 뒤, 보존된 각 XML의 전체 item을 순서대로 파싱해 저장된 `source_item`과 필드 단위로 대조했다. 제주시 50110은 1페이지·총 120행·저장 120행, 서귀포시 50130은 1페이지·총 52행·저장 52행이며 순서와 내용이 일치했다. 호출과 저장에 걸린 시간은 각각 약 0.328초, 0.205초였다. 실제 정상 0건은 확보하지 않았으며 기존 고정 응답 단위 시험은 정상 0건과 비어 있거나 구조가 잘못된 응답을 구분한다. 다중 페이지 실제 API는 확인하지 않았다.

### 명령·결과와 운영 데이터

- `V2_TRANSACTION_ISOLATED_TEST=YES PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests/test_molit_durability.py`: **6 passed**. 연결 강제 종료는 세션 단위다.
- `V2_ISOLATED_LOCK_TEST=YES V2_TRANSACTION_ISOLATED_TEST=YES PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests`: **71 passed, 3 failed**. 세 실패는 기존 저장 시험이 새 필수 `spool_root` 인자를 전달하지 않아 발생한다. 기존 가짜 콜백 시험도 새 원문 재처리 흐름과 호환되는지 검증해야 하므로 단순히 인자만 추가하거나 시험을 삭제해 통과로 간주해서는 안 된다. 백엔드 회귀는 이번 중단 전 재실행하지 않았다.
- 운영 DB `BEGIN READ ONLY` 전후 집계: 체크포인트 502→502, 전체 스냅샷 515→515, 전체 거래행 64,061→64,061, 현재 거래행 63,069→63,069, 원천 페이지 521→521. 집계는 원본 내용 전체 불변의 증명이 아니며, 이번 작업에서 운영 DB 쓰기를 수행하지 않았다. 원본 페이지와 기존 스냅샷을 삭제하지 않았다.
- V1과 일별 목록 자동화 설정은 변경하지 않았다. 18:59 KST 현재 첫 예약 21:00 이전이므로 1D는 `ACTIVE / FIRST_RUN_PENDING`이며 오늘 실행 여부는 아직 검증할 수 없다.

### 남은 게이트와 판정

기존 테스트 호환성 복구와 전체 회귀, 실제 DB 서버 중단·복구 및 실패 기록 불능 후 조정, 강제 종료·재시작, 첫 페이지 후 오류·일부 거래행 저장 후 오류·포인터 전환 중 연결 손실의 추가 시험, 잠금·동시 실행·체크포인트 ID 충돌 검증, 취소·정정·중복 행·정상 0건의 새 저장 경로 통합 검증이 남았다. 영속 볼륨과 접근권한, 디스크 부족·보존·수동 정리 정책, 스풀 복구 명령 및 운영 절차도 확정되지 않았다. 최근 6개월은 초기 정책이며 지연 신고·취소를 모두 포괄한다는 근거가 아니다.

**단계 2B: BLOCKED.** 기존 회귀 3개 실패 및 필수 장애 게이트 미완료로 운영 적용을 승인할 근거가 없다.

## 단계 2B 추가 구현 및 검증 — PASS (2026-11-17 19:30 KST 이후)

기존 저장 시험 세 개를 임시 0700 디렉터리와 실제 XML 형태의 가짜 HTTP 응답으로 전환했다. 원문 대기 저장, DB 스냅샷과 포인터 전환을 함께 검증하며, 페이지 누락과 포인터 직전 DB 오류에서는 기존 포인터 및 저장된 원문을 확인한다. `spool_root`를 생략하면 기본 경로에 쓰지 않고 거부한다. 대기 저장 오류가 발생하면 실패 run을 포함한 DB 쓰기도 중단한다.

실행 UUID별 원문과 `fetch-complete.json`, `status.json`을 사용한다. 완료 표시가 없는 부분 수신은 재처리로 게시하지 않는다. `reconcile_run`은 중단된 실행에 대해 DB 완료 스냅샷을 확인하고 파일 상태를 `COMPLETED`, `RECOVERY_PENDING`, `INCOMPLETE`로 조정하며, DB에 기록되지 않은 중단 실행은 실패 run으로 기록한다. 재처리는 원래 UUID를 스냅샷 ID로 사용하며 이미 완료된 경우 새 스냅샷을 만들지 않고 파일 상태를 조정한다. 새 수집은 별도 UUID로 기록한다. 재처리 전에 운영자가 해당 수집 프로세스가 종료됐음을 확인해야 한다.

### 격리 시험 및 증거

- `V2_ISOLATED_LOCK_TEST=YES V2_TRANSACTION_ISOLATED_TEST=YES PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests`: **86 passed** (LibreSSL 경고 1). 별도 55439/55440 격리 DB이며 운영 DB가 아니다. 백엔드는 별도 컨테이너에서 **37 passed** (Starlette 경고 1).
- 별도 임시 컨테이너 `jeju-v2-stage2b-fault`에서 포인터 전환 직전 PostgreSQL 서버 전체를 실제 중단 후 재시작했다. 체크포인트 ID 510, 이전 현재 스냅샷 `fe679583-5cfc-47e1-a977-a822223572cf`, 현재 2행은 재시작 전후 같았다. 원문 두 페이지 SHA-256은 `894f22de2796e808a6b6898f2d880890988543bf1a52ad6f8006ffecc8e8d730`, `c9603a13c0142f36a7f97fbace3efeb91208be3095817dbe7388fbe8471ac49e`였다. UUID `3b453090-c98d-4ce2-9a06-eb005fcd7842` 재처리 후 체크포인트 510의 현재 스냅샷은 해당 UUID, 2행이었다. 실패 시 DB 연결이 끊겨 실패 기록을 쓸 수 없었고 파일에 FAILED가 남았다.
- 격리 테스트에서 PostgreSQL 세션 강제 종료, 첫 페이지 후 중단, 첫 거래행 저장 후 SQL 오류, 포인터 전환 직전 오류, 수집 프로세스 SIGKILL, 대기 파일 쓰기 실패, 두 실행 동시 진행 및 강제 체크포인트 ID 충돌을 시험했다. 이전 포인터 보존과 해당 경우의 재처리 또는 거부를 확인했다. 동일 UUID 재처리는 완료 스냅샷을 추가하지 않았다. 커밋 성공 후 실제 PostgreSQL 세션을 종료하고 재처리해 중복이 없음을 확인했다. 또한 임시 TCP 프록시가 PostgreSQL COMMIT 응답을 전달하기 직전에 연결을 끊었다. 클라이언트는 OperationalError를 받았지만 체크포인트 510의 스냅샷은 `3b453090-c98d-4ce2-9a06-eb005fcd7842`에서 `51b9b655-6ab4-4e5f-b2fe-204a8988f7bd`로 커밋됐고 재처리 후에도 동일했다. 전후 현재 행은 각각 2개, 새 UUID의 스냅샷은 1개였고 재처리는 ALREADY_COMPLETED였다. 두 대기 페이지 해시는 위 서버 중단 시험의 해시와 같고 DB 페이지 해시와 일치했다.
- 정상 0건, 정정·취소 원본 보존 및 유효 거래 제외, 동일 거래 2행 보존, 다중 페이지 순서 및 저장된 페이지 해시, 총건수·빈 페이지 불일치, 최근 6개월 경계와 지정 기간을 시험했다. 제주시 120행과 서귀포시 52행의 실제 원문 대조는 위 중간 보고 결과를 재사용했다.
- 운영 DB는 읽기 전용으로 조회했다. 운영과 기존 복원본의 전체 집합을 같은 방식으로 비교한 결과 체크포인트 502 / 해시 `2051cfd1c4337ab8f5b05113405578ec`, 거래행 64,061 / 해시 `d9539d930c265334e14b29d8698501fd`, 원문 페이지 521 / 해시 `813cfaa5becc7ad32daf1f7fafb9fff1`이 각각 일치했다. 해시는 정렬된 키와 본문 MD5를 결합한 집합의 MD5다. 현재 거래행 63,069, 스냅샷 515도 이전 집계와 같다.

격리 장애 테스트를 추적 기록과 함께 다시 실행해 17개가 통과했다. 체크포인트 ID, 전후 스냅샷 ID·행 수·DB 원문 해시 및 대기 원문 해시는 `.local-v2-stage2/stage2b-fault-evidence.log`에 남겼다(0600, Git 미추적). 대기 저장 실패는 수신 원문을 저장하기 전에 오류를 주입했으므로 해당 실행의 새 원문 해시는 없다. 서버 전체 중단과 COMMIT 응답 유실은 위의 별도 컨테이너 시험이다. 서버 중단 재시험에서는 체크포인트 510의 기존 스냅샷 `18eecaae-1b77-4ed4-9bf5-47a8903e03e4`와 2행이 재시작 후 유지됐고, UUID `1709bec6-c11c-476e-87a7-9b89aca8b0a2`의 원문에 대해 DB 복구 후 `RECOVERY_PENDING` 조정과 FAILED run 기록을 확인한 다음 2행을 재처리했다. 해시는 위 두 값과 같다.

### 대기 저장소와 수동 복구

선택한 호스트 경로는 `/Users/seongjki/Library/Application Support/jeju-property-v2/molit-spool`이다. 기존 `.molit-spool/`은 운영 경로가 아니다. 선택 경로는 Git 작업 디렉터리 밖에 있으며 0700으로 생성했다. 두 개의 별도 임시 컨테이너에서 동일 호스트 경로를 `/spool`에 바인드 마운트해 컨테이너 재생성 후 시험 파일 보존과 파일 모드 0600을 확인했다. 실제 운영 수집 컨테이너에 마운트를 적용하거나 수집 일정을 활성화하지 않았다. 운영 적용 시 이 절대 경로를 `/spool`로 바인드 마운트하고 root와 실행별 디렉터리 0700, 파일 0600을 확인해야 한다. 원문은 base64 인코딩된 XML과 SHA-256을 저장하며 목록·재처리 시 해시를 확인한다. 파일 fsync, 교체, 디렉터리 fsync 실패 또는 디스크 부족은 수집을 중단한다. `.incomplete-*`는 미완성 파일이며 목록에 건수를 표시한다.

운영 DB 쓰기는 별도 승인 전 금지다. 격리 환경에서 먼저 다음 명령으로 실행을 조회한다. 디렉터리는 자동 삭제하지 않는다.

```sh
.venv/bin/python -m collectors.molit_recovery --spool-root '/Users/seongjki/Library/Application Support/jeju-property-v2/molit-spool' --list
```

중단된 수집 프로세스가 없음을 확인하고, 대상 DB를 `MOLIT_RECOVERY_DSN` 환경변수로 명시한 후 다음 명령을 사용한다. 두 명령은 DB에 쓰므로 현재는 **격리 DB에서만** 실행한다. 자격증명은 명령행 인자로 넣지 않는다. 수동 재처리는 완전한 원문 집합만 허용한다.

```sh
.venv/bin/python -m collectors.molit_recovery --spool-root "$SPOOL_ROOT" --reconcile "$RUN_UUID"
.venv/bin/python -m collectors.molit_recovery --spool-root "$SPOOL_ROOT" --replay "$RUN_UUID"
```

불완전 원문은 보존하고 별도 새 실행으로 재수집한다. 완료 여부 확인은 원문 삭제 허가가 아니다. 원본은 자동 삭제하지 않으며 보존 기간 확정 전에는 수동 정리하지 않는다. 정리가 필요하면 실행 UUID·DB 완료 상태·원문 해시와 보관 사본을 확인해 목록을 만들고 별도 승인 후 해당 원본만 수동 삭제한다. 운영 원본 삭제는 이번에 승인되지 않았다.

동시 ID 할당은 동일 advisory lock을 지키는 작성자만 직렬화한다. 이를 무시하는 외부 작성자가 충돌시키면 트랜잭션이 롤백되며 원문을 재처리할 수 있지만 외부 작성자 자체를 잠그지는 못한다. 실거래 CLI의 `--apply` 차단은 유지한다. 최초 일별 예약 시각 21:00 KST가 아직 오지 않았으므로 1D의 첫 실행은 별도 확인 대기다. 운영 쓰기, 실거래 스케줄 활성화, V1 변경, push는 하지 않았다.

**단계 2B 격리 구현·검증: PASS.** 운영 적용은 수행하지 않았고 CLI 쓰기 차단을 유지한다. 1D의 21:00 첫 예약 실행은 별도 확인 대기다.
