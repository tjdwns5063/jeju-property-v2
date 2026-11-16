# 단계 1C — 운영 적용 전 검증

검증 기준: 2026-11-16 KST. V2 운영 API를 교체하지 않고 별도 임시 컨테이너에서 V2 DB를 읽었다. 이 문서는 배포 승인이 아니다.

## 변경 및 보안 검토

단계 1B 미커밋 변경은 `backend/app/domain/asking.py`, `backend/app/domain/rules.py`, `backend/app/main.py`, `backend/app/api/v2_prices.py`, 관련 테스트와 `01_asking_statistics_policy.md`다. 1C에서는 `classify_run`에 단지·관측 ID 범위를 추가하고 관측번호 페이지를 DB에서 제한했다. API가 요청한 단지와 무관한 전체 run을 읽고 상세 원문을 반복 파싱하는 병목을 줄인다. 관측시각 또는 관측 단지번호가 없는 행의 원천 payload는 판정에 사용될 수 없으므로 조회하지 않는다. 전체 품질 집계는 여전히 전체 완료일을 분류하며 전역 캐시나 근거 생략은 없다. 파라미터 바인딩을 사용한다. `limit` 상한 1,000, offset 하한 0이며 판정 API의 기본 100건은 전체 run을 읽지 않는다. 품질 API의 날짜별 항목은 날짜 수에 비례해 증가한다.

응답별 원문 HTML 및 활성 `.env` 비밀번호 문자열 검사 결과 발견 0건이다. 요청당 원문 파싱은 해당 관측의 관측 이전 상세 원문으로 한정한다. `git ls-files` 검사에서 추적 중인 `.env.example`은 예시이고 `backend/app/static/*.html`은 애플리케이션 화면 소스다. 활성 `.env`, DB 덤프, `script_1.json`, `script_2.json`은 추적 대상에 없었다. 비밀번호 값이나 원본 payload를 문서에 기록하지 않는다.

## 의미론 및 API 계약

최적화 전후 각 관측의 `(listing_id, evidence_grade, evidence_payload_id, evidence_sha256, evidence_reason, exclusion_reason)` 전체를 비교했다. 11월 13일 run 26: 7,842건, 11월 14일 run 4: 7,826건, 11월 15일 run 51: 7,797건 모두 차이 0건이다. SHA-256은 각각 `3a7e21aee6955cdb5cb5443bdcad5500ca1c6762c9018ee8aadc8b0a8703b03e`, `97576eb9834bae367baf567a7e29c20a43886e9abe89e56a4f0fb2775d15e380`, `c9a4aa22714a085d6e9afed20aa6ca3c1165e8ca337133812907fdc46470bdc2`다. Run 51 7,797건을 1,000건씩 분할해 전체 판정과 재조합 비교한 결과도 동일하다. 두 과거 run은 중복 감사 근거 부재로 그대로 보류다.

격리 API에서 기존 부영2차 45.9㎡는 일별 200, 비교 200, 99건·335,000,000원이다. 비교 응답은 기존 `complex`, `reference_date`, `area_m2`, `area_tolerance_m2`, `transaction_window_days`, `transaction_start_date`, `asking_run_id`, `mapping`, `status`, `asking`, `transactions`, `gap_percent`, `policy_version`, `note`를 유지한다. 1044246 단지 84.96㎡ 요청은 일별·비교 모두 409와 면적형 ID 4개를 반환하고 ID 지정 시 200이다. 관측 API는 `limit=1000`에서 1,000건·305,384바이트, `limit=1001`에서 422다.

저장소 `frontend/`는 README만 있으며 React 클라이언트는 아직 없다. 백엔드의 기존 정적 조사 화면에서도 호가·비교 API 호출을 찾지 못했다. 따라서 현재 V2 저장소에 409를 잘못 표시하는 클라이언트는 확인되지 않았으나 외부 클라이언트의 사용과 표시 방식은 검증할 수 없다. 향후 클라이언트는 409를 자료 없음 또는 서버 장애로 처리하지 말고 후보 ID를 제시하고 선택 후 재요청해야 한다.

## 운영 적용 및 복구 계획 — 실행하지 않음

현재 운영 `jeju-property-v2-api-1` 이미지: `jeju-property-v2-api`, ID `sha256:8ec4a45448eb4621e57d38e2dc9c0d5ae9e9691618e34fb4266a476de0daf15d`. `docker-compose.yml`의 API는 `backend/`에서 빌드하며 포트 8001에 바인딩하고 V2 DB를 사용한다. 적용 대상은 위 API 코드와 이미지이며 DB 스키마 마이그레이션은 없다. 상세 작업자는 별도 `jeju-property-v2-v2-detail-worker-1` 이미지·서비스이며 DB에 의존하고 API 컨테이너에 의존하지 않는다. V1은 별도의 `jeju_prop_stat-*`, `jeju_real_estate_*` 컨테이너·DB를 사용한다. 본 시험은 V1에 명령이나 쓰기를 하지 않았다.

운영 배포의 별도 승인 후에만: 기존 이미지 ID를 유지할 고유 롤백 태그로 `docker image tag sha256:8ec4a45448eb4621e57d38e2dc9c0d5ae9e9691618e34fb4266a476de0daf15d jeju-v2-api:before-stage1c`를 만들고 존재를 확인한다. 승인된 소스·이미지로 API만 빌드/교체하며 DB와 작업자는 재생성하지 않는다. 배포 실패 시 해당 보존 태그를 `jeju-property-v2-api`로 되돌리고 `docker compose up -d --no-build --no-deps api`로 API만 재생성한다. 이미지 ID를 미리 확인해 태그가 엉뚱한 이미지로 바뀌지 않도록 한다. `docker compose`는 실제 운영에 사용한 세 compose 파일을 동일하게 지정하고 프로젝트 이름을 확인한다.

배포 전후 스모크 예시: `curl -fsS http://127.0.0.1:8001/health`, `/ready`, `/api/v2/data-quality`, `/api/v2/complexes/kcr/1037951/comparison?area_m2=45.9&as_of=2026-11-15`; 비교 표본 99·중앙값 335000000, 1044246/84.96의 409 및 명시 ID 선택을 확인한다. 현재 운영 이미지는 새 출처 정책 전이므로 변경 전후 품질 수치가 달라질 수 있다. 실패 시 롤백 후 health/ready와 기존 계약을 재확인한다. 명령은 계획이며 실행하지 않았다.

SQL 주입 검증으로 `source_area_id`에 인용부호와 `OR 1=1`을 포함한 값을 URL 인코딩해 전달한 결과, 값은 바인딩된 일반 문자열로 취급되어 200·선택 면적형 없음·표본 0건이었다. `listing_id=2754`의 단건 조회는 total 1/items 1, 동일 조건 offset 1은 total 1/items 0으로 검증했다. `SHOW transaction_read_only`는 격리 API 연결에서 `on`이었다.

## 격리 성능 시험

HTTP 측정은 V2 DB를 읽는 격리 컨테이너, 일별 30일, 비교 `as_of=2026-11-15`, 근거 조회 기본 100건으로 수행했다. 첫 요청은 별도 신규 컨테이너에서 각 경로에 처음 보낸 요청이다. 준비 요청 후 순차 20건의 중간값과 nearest-rank p95를 계산했다. 동시 10건은 별도로 측정했고 범위는 10개 각 요청의 완료 시간이다. DB 시간은 별도 계측 1회에서 `execute`와 fetch의 합이며 HTTP 시간과 같은 표본이 아니다. 응답 크기는 20회와 동시 측정 중 최대다.

| API | 첫 요청 초 | 20회 중앙값 초 | p95 초 | 동시 10건 초 범위 | DB 쿼리 합계 초 (개수) | 최대 바이트 |
|---|---:|---:|---:|---:|---:|---:|
| asking-days | 0.3544 | 0.1239 | 0.1621 | 0.5118–0.5362 | 0.2247 (7) | 2,417 |
| comparison | 0.1697 | 0.1112 | 0.1162 | 0.4995–0.5321 | 0.1447 (7) | 927 |
| data-quality | 0.7352 | 0.5918 | 0.8108 | 3.5465–4.5354 | 0.6437 (7) | 934 |
| observations, limit 100 | 0.1359 | 0.1180 | 0.1326 | 0.5326–0.5520 | 0.1283 (5) | 30,398 |

모든 격리 반복·동시 요청은 HTTP 200이며 타임아웃 0건이다. 일반 단지 p95 3초, 품질 집계 p95 5초 이내다. 1,000건 상한 응답은 별도 점검에서 305,384바이트였다. 최적화 전 20회 p95는 순서대로 1.6171 / 0.5955 / 1.2273 / 0.6445초, 동시 10건 최장 6.4795 / 3.6903 / 9.7927 / 4.3188초였다. 조회 범위 제한으로 개선됐으며 전체 판정은 변하지 않았다.

현재 운영 API의 같은 부하 p95는 순서대로 0.0215 / 0.0092 / 0.0420초였으며 근거 관측 API는 없어 404였다. 운영 API와 격리 API는 출처·면적형 판정 범위 및 응답 내용이 다르므로 직접적인 동등 작업 비교는 아니다. 새 API가 현저히 느린 이유는 기존 API가 수행하지 않는 관측별 원천 payload 조인·상세 HTML 재파싱·면적 검증과 날짜별 분류 때문이다. 이번 단계에서 요청 범위 제한으로 개선했고 목표는 충족했으므로, 출처 검증을 생략하거나 데이터 변경·캐시 무효화 문제를 도입하는 추가 개선은 하지 않았다. 품질 집계 동시 10건은 최장 4.5354초로 목표 5초와 여유가 크지 않고 이력 증가에 따라 느려질 수 있어 배포 후 부하 관찰이 필요하다.

실행한 테스트: Python 3.12 격리 백엔드 `pytest -p no:cacheprovider -q tests` **37 passed**, FastAPI/Starlette 경고 1건. 기존 수집기 `.venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests` **47 passed**, LibreSSL 경고 1건. 수정 전후 run 51의 관측 7,797행 MD5 `043156350f4e55a823780a2a682ed186`과 고정 payload 4038/51077/51078/51079의 SHA-256 및 내용 MD5가 일치한다. 조회는 `SHOW transaction_read_only=on`인 연결에서 수행했다.

**검증 판정: PASS (실제 V2 DB를 읽는 격리 환경 기준).** 기존 외부 클라이언트의 409 처리와 향후 데이터 증가 시 성능은 미확인 위험이다. 운영 배포와 단계 2는 별도 승인 전 수행하지 않는다.

## 실제 운영 배포 결과 — 2026-11-16 23:10 KST

CTO 승인에 따라 V2 API만 배포했다. 배포 전 브랜치 `feat/v2-stage-1-asking-statistics`, 미커밋 1B·1C 변경만 확인했으며 `git diff --check`는 통과했다. 네 운영 코드 파일의 작업 트리와 새 컨테이너 내 SHA-256이 일치했다. 성능 검증 이후 코드의 예상하지 못한 수정은 파일 수정 시각과 변경 내용으로 확인되지 않았다. Git commit/push, V1 변경, 마이그레이션은 하지 않았다.

- 배포 전 실행 이미지 `sha256:8ec4a45448eb4621e57d38e2dc9c0d5ae9e9691618e34fb4266a476de0daf15d`: 문서 기준과 일치.
- 롤백 태그 `jeju-v2-api:rollback-stage1c-20261116`: 위 기존 이미지 ID로 보존·검증.
- 새 실행 이미지 `sha256:9934eff0f60139605887735c34aaf72d5c2fca293100457921fe90da251e6063`.
- 실행 명령: `docker image tag sha256:8ec4a45448eb4621e57d38e2dc9c0d5ae9e9691618e34fb4266a476de0daf15d jeju-v2-api:rollback-stage1c-20261116`, `docker compose -f docker-compose.yml -f docker-compose.collectors.yml -f docker-compose.detail-worker.yml build api`, `docker compose -f docker-compose.yml -f docker-compose.collectors.yml -f docker-compose.detail-worker.yml up -d --no-build --no-deps --force-recreate api`.
- 배포 전 `/health`, `/ready`, `/api/v2/coverage`는 200, 기존 비교 API는 99건·335,000,000원이었다. 배포 후 동일 기본 API와 `/api/v2/data-quality` 모두 200이다.

운영 API의 run 51 전체 관측을 페이지별로 수집해 DB 읽기 전용 `classify_run` 및 1C 배포 전 기준과 각각 전 항목 비교했다. 7,797건의 `(listing_id, evidence_grade, payload_id, payload_sha256, evidence_reason, exclusion_reason)` SHA-256이 모두 `c9a4aa22714a085d6e9afed20aa6ca3c1165e8ca337133812907fdc46470bdc2`이고 차이는 0건이다. 포함 5,261, 출처 미확인 1,909, 면적형 보류 26, 비매매 601이며 직접 검증 3, 레거시 5,885다. 11월 13·14일은 각각 7,842·7,826건 보류다.

`1037951/45.9/2026-11-15` 비교 API는 필수 기존 필드를 유지하고 HTTP 200, 99건·335,000,000원, MOLIT `UNMAPPED` 및 괴리율 null이다. `1044246/84.96`은 비교·일별 모두 409와 `10194316`, `10194317`, `10194318`, `10194319`를 반환하고 `10194316` 명시 시 200이다. 근거 API는 기본 100건/총 7,797건, 최대 1,000건, 1,001건 요청 422다. 각 시험 응답에서 원본 HTML 패턴 및 활성 비밀번호 문자열 노출은 없었다.

| 운영 API | 20회 중앙값 초 | p95 초 | 동시 10건 최장 초 | 오류 |
|---|---:|---:|---:|---:|
| asking-days | 0.1117 | 0.1311 | 0.5390 | 0 |
| comparison | 0.1056 | 0.1120 | 0.7277 | 0 |
| data-quality | 0.5025 | 0.5377 | 2.5088 | 0 |
| 관측 근거 조회 | 0.1066 | 0.1117 | 0.5293 | 0 |

동시 요청 10건은 모두 200이며 타임아웃·5xx는 없었다. V2 DB와 상세 작업자의 시작 시각·재시작 횟수는 배포 전후 동일하고, 주요 V1 컨테이너들은 배포 이전 시작 시각을 유지하며 실행 중이었다. 기존에 중지된 `jeju_real_estate_domain_dev` 개발용 컨테이너는 배포 전부터 중지 상태였다. Run 51 관측 전체 내용 MD5 `043156350f4e55a823780a2a682ed186` 및 payload 4038/51077/51078/51079의 고정 표본 해시도 기존과 같았다. 원본 전체에 대한 불변성 입증을 의미하지 않는다.

롤백은 조건 미발생으로 실행하지 않았다. 현재 상태 **DEPLOYED**. 이력 증가 시 데이터 품질 집계의 부하와 외부 클라이언트의 409 처리 여부는 계속 확인이 필요하다. 단계 2는 별도 승인 전 진행하지 않는다.
