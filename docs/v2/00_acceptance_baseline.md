# 단계 0 — 검증 기준선과 보고

검증 시각: 2026-11-16 00:41–00:44 KST. 세부 SQL과 코드 위치는 [00_inventory.md](00_inventory.md)에 있다. 읽기 전용 SQL 외 DB 쓰기, 마이그레이션 및 수집 실행은 하지 않았다. 기존 상세 작업자는 계속 실행 중이므로 DB는 정지된 스냅샷이 아니다.

## 실행 명령 및 결과

| 명령 | 결과 |
|---|---|
| `git status --short --branch` | 시작 시 `main...origin/main`, 작업 트리 변경 없음 |
| `git switch -c chore/v2-stage-0-inventory` | 단계별 브랜치 생성 |
| `docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'` | V2 DB/API/상세 작업자 및 V1 주요 컨테이너 실행 상태 확인 |
| `docker compose -f docker-compose.yml -f docker-compose.collectors.yml -f docker-compose.detail-worker.yml config --services` | db, api, v2-detail-worker. 수동 프로필 collector는 기본 서비스 목록에서 제외 |
| `docker inspect`, `docker logs --since 3h` (V2 상세 작업자), V1 컨테이너의 scheduler/실거래 코드 읽기 | 상세 회차 100건 완료, V1 등록 스케줄과 소스 확인. 로그 원문 및 민감값 문서에 미수록 |
| `docker exec -i jeju-property-v2-db-1 ... psql` 및 인벤토리 SQL | 명시적 `BEGIN READ ONLY`; 스키마·인덱스·FK·뷰 및 기준 집계 조회 |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests backend/tests scripts/tests` | **실패**: 로컬 Python 3.9 환경에서 fastapi 부재로 백엔드 테스트 4개 파일 수집 오류, 테스트 실행 전 중단. 프로젝트 요구는 Python >=3.11 (`backend/pyproject.toml`). 이 실패를 코드 회귀로 단정할 수 없다. API 컨테이너 Python 3.12에는 pytest/httpx가 없다. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests` | **47 passed**, 1 warning(로컬 LibreSSL/urllib3), 0 failed |
| `curl -fsS http://127.0.0.1:8001/health`, `/ready`, `/api/v2/coverage`, `/api/v2/data-quality` | 모두 HTTP 200. coverage: listing 19,661, observation 92,038, 완료 실행 4, 거래월 502, 거래행 63,069. data-quality: 단지 745, 면적형 3,080, 완료일 3, 가격 조건 관측 13,866, 전체 무번호 관측 31,911, MOLIT 확정 0, 유효 거래 61,951. |
| `curl -fsS 'http://127.0.0.1:8001/api/v2/complexes/kcr/1037951/comparison?area_m2=45.9'` | HTTP 200, 11-15 run 51, 표본 99, 중앙값 335,000,000원, `UNMAPPED`, 괴리 null. 아래 SQL과 일치. |

```sql
BEGIN READ ONLY;
SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY price_amount_krw)
FROM v2.listing_observation
WHERE run_id=51 AND source_complex_id='1037951' AND trade_type='매매'
 AND price_provenance='SOURCE_PARSED' AND area_status='VERIFIED'
 AND price_amount_krw>0 AND exclusive_area_m2 IS NOT NULL
 AND abs(exclusive_area_m2-45.9)<=0.5;
COMMIT;
-- 99 | 335000000
```

## 지시서 보고 형식

1. **이번 단계 목표와 수정 범위:** 단계 0의 코드·DB·실행권 기준선. 문서 2개만 작성; 애플리케이션 코드·DB는 수정하지 않음.
2. **변경 파일 목록 및 주요 차이:** `docs/v2/00_inventory.md` 실제 스키마·흐름·운영과 재현 SQL; `docs/v2/00_acceptance_baseline.md` 명령·결과·게이트. 브랜치 `chore/v2-stage-0-inventory`.
3. **실제 실행한 테스트 명령/통과·실패 건수:** 위 표. 독립 테스트 47 통과; 통합 명령 4개 모듈 수집 오류, 백엔드 전체 통과 여부 미확인. 실제 API 스모크 5개 HTTP 200, SQL 표본 일치.
4. **DB 검증 SQL과 실행 결과 (변경 전/후, 포함/제외 사유 포함):** 인벤토리의 재현 SQL 참조. 최신 7,797건은 관측 시점 ID 없음 1,909 / 단지 없음 0 / 면적 미검증 26 / 가격 오류 601 / 매매 아님 0 / 현재 조건 후보 5,261. 단계 0에서 DB를 쓰지 않았으므로 변경 후 집계는 별도 측정하지 않았으며, 자동 상세 작업으로 실시간 값은 변할 수 있다. 해당 분류는 확정된 단계 1 정책이 아니다.
5. **보존·멱등성·과거 관측 불변 검증 결과:** 이번 조사에서 쓰기 SQL·수집·복원을 실행하지 않았다. 과거 관측과 현재 listing의 ID를 구별함을 코드와 집계로 확인했으나 이 단계에서 불변성이나 멱등성을 실제 쓰기 시험하지 않았고 전후 원본 동일성도 증명하지 않았다.
6. **실패·미해결 위험·추측한 부분:** 백엔드 자동 테스트 미실행; V1 DB 실제 접속 대상과 모든 실행권의 완전한 쓰기 분리 미확인; V2 목록·단지·실거래 자동 수집 주체 미확인; 초기 마이그레이션 0001/0002 부재; 기존 백업 복원 미시험. 시각과 코드에 근거하지 않은 실행 성공은 추정하지 않는다. 현재 tracked 파일 중 `kcr-detail-diagnostics.json`, `script_1.json`, `script_2.json`은 보안 검토 대상이나 이번 커밋에 포함하지 않는다.
7. **검증 게이트 판정: BLOCKED.** 핵심 스키마·관계·SQL·상세 작업자·API 표본은 확인했다. 그러나 V1/V2 쓰기 경로 분리 확인이 불완전하고 백엔드 기본 테스트 결과가 없어 지시서의 불명확성 중단 조건을 충족한다. 백업 복구 절차도 실증되지 않았다.
8. **다음 단계 진입 권고: NO.** 단계 0 미확인 항목을 해소하고 게이트 재판정 후 CTO 승인 필요.
9. **사용자에게 필요한 단 하나의 승인 또는 추가 자료:** V1 실행 컨테이너의 접속 대상과 외부 스케줄을 확인할 수 있는 비밀값을 제거한 실행 설정·운영 정보. 백엔드 테스트 의존성은 적절한 격리 환경이 확보되면 재실행해야 한다.

다음 단계 최소 수정 후보: `backend/app/main.py`, `backend/app/api/v2_prices.py`, `backend/app/domain/rules.py`, 관련 백엔드 테스트. 기존 실행 감사·저장 경로 또는 마이그레이션이 필요한지는 단계 1에서 증거에 따라 결정한다. 현재 승인 및 게이트 통과 전에는 착수하지 않는다.

## 2026-11-16 00:52 KST — 보완 검증 및 최종 재판정

이 절이 위 00:44의 초기 판정을 보완한다. 초기 실패 기록 자체는 남긴다.

### 추가 실행 명령과 결과

| 명령 | 결과 |
|---|---|
| `docker run --rm --entrypoint sh -v "$PWD/backend:/test/backend:ro" -w /test/backend jeju-property-v2-api -c 'python -m venv /tmp/v2-test && /tmp/v2-test/bin/pip install "fastapi>=0.110,<1" "uvicorn>=0.27,<1" "psycopg[binary]>=3.1,<4" "pytest>=8,<10" "httpx>=0.27,<1" && PYTHONDONTWRITEBYTECODE=1 /tmp/v2-test/bin/python -m pytest -p no:cacheprovider -q tests'` | 별도 임시 컨테이너, Python 3.12.16; **26 passed, 0 failed, 0 수집 오류**, 경고 1. 운영 컨테이너/앱 소스 변경 없음. |
| `git log --all -- ...0001_core.sql ...0002_import_support.sql`, `git rev-list --all --objects`, 지정 폴더와 컨테이너의 `find` | 신뢰 가능한 초기 원본 없음; Git 이력에 두 경로 없음. 과거 실제 파일 손실 여부는 알 수 없음. |
| `docker exec -i ... pg_restore -l < v2_before_0005.dump`, `pg_restore --schema-only --no-owner --no-privileges -f -` 및 `pg_dump --schema=v2 --schema-only --no-owner --no-privileges` | 테이블 17개 이름 일치; 생성 메타데이터 제외 DDL 차이 1개는 0005의 완료 범위 CHECK 변경과 일치. 최초 `pg_restore`는 `-f` 누락으로 실패, 정확한 명령으로 재실행 성공. 복원은 실행하지 않음. |
| V1 및 V2 컨테이너의 별도 읽기 전용 DB 연결과 `docker inspect` | 각각 `real_estate`/V1 DB 네트워크와 `jeju_property_v2`/V2 DB 네트워크에 연결, `transaction_read_only=on`. 설정·쓰기 검사 코드와 대조 완료. |
| `git ls-files`, Git 이력 및 제한적 비밀 패턴 검사 | 추적 `.env` 원본/덤프/로그/키 확장자 없음. 진단 JSON 등 3개는 이력에 존재. 추가로 추적 `.env.example`의 비밀번호가 로컬 `.env` 및 실행 중인 V2 DB 컨테이너 설정과 동일함을 값 비출력 비교로 확인. 비밀값 부재를 보증하는 검사는 아님. |

### 지시서 보고 형식 — 보완 결과

1. **목표와 수정 범위:** 단계 0 테스트·초기 마이그레이션·DB 경계·Git 보안 보완. 문서 두 개만 수정, 단계 1 구현 없음.
2. **변경 파일:** `docs/v2/00_inventory.md`, `docs/v2/00_acceptance_baseline.md`. 기존 브랜치 유지, 사용자 지시대로 커밋하지 않음.
3. **테스트:** Python 3.12 백엔드 **26 통과, 실패/수집 오류 0**, 경고 1. 이전 수집기·스크립트 47 통과와 실제 API/SQL 교차검증은 위 기록 참조.
4. **DB SQL과 결과:** 기존 기준 수치는 인벤토리 참조. 보완 중 V1/V2 각각 read-only 연결에서 `SELECT current_database(), inet_server_addr(), inet_server_port(), current_setting('transaction_read_only')`로 V1 `real_estate` 및 V2 `jeju_property_v2`의 서로 다른 DB 서버 확인. 데이터 쓰기가 없어 전후 변경 수치 대상 없음; 상시 상세 수집은 계속 진행 중이다.
5. **보존·멱등성:** DB DDL/쓰기, 수집 실행, 데이터 삭제 및 복원 없음. 원본·과거 관측을 조사 과정에서 수정하지 않았다. 멱등성/복원 성공은 별도 시험하지 않았다.
6. **실패·남은 위험:** 초기 DDL 원본 경로 없음, 원본 존재 여부 미확정. pre-0005 백업과 현행 DDL 차이는 0005로 설명되며 새 기준선 재구성과 독립 DB 검증 절차를 정했다. 실제 재구성·복원은 아직 없다. V2 외부 스케줄은 확인 범위 밖일 수 있다. 추적 진단 JSON 세 개는 자료 노출 위험이 있다. 추적 `.env.example`에 실행 중인 V2 DB 컨테이너 설정과 일치하는 비밀번호가 있어 인증정보가 노출된 것으로 취급해야 한다. 원격 접근 이력과 실제 인증 상태는 미확인, 비밀번호 교체·이력 정리는 미실시. 단순 패턴 검사는 모든 비밀을 검출하지 못한다.
7. **검증 게이트 판정: BLOCKED.** 백엔드 테스트, 확인된 V1/V2 실행 수집기 DB 경계, 누락 초기 원본 조사 및 재구성 방안은 확인했다. 그러나 추적된 `.env.example`에 현재 V2 DB 컨테이너 설정과 일치하는 비밀번호가 있어 저장소 보안 불변 조건을 충족하지 못한다. 실제 비밀번호 교체와 노출 범위 대응 전에는 단계 0을 PASS로 처리하지 않는다.
8. **다음 단계 진입 권고: NO.** 인증정보 노출 대응과 게이트 재판정 전 단계 1에 착수하지 않는다.
9. **사용자에게 필요한 단 하나의 승인 또는 추가 자료:** V2 DB 비밀번호 교체 및 관련 V2 서비스 설정 갱신에 대한 승인. Git 이력·원격 정리는 별도 영향 검토 후 승인받는다.

## 2026-11-16 00:55 KST — 인증정보 노출 대응

- 사용자 지시에 따라 `.env`의 새 값을 V2 DB `jeju_v2` 역할에 적용하고 V2 DB/API/상세 작업자를 재생성했다. V1과 스케줄 설정은 변경하지 않았다. 상세 작업자 재시작은 기존 대기 주기보다 일찍 새 회차를 시작했다.
- `v2_before_password_rotation.dump` 백업 목차 확인 134줄; 복원 시험 미실시. `ALTER ROLE` 전후 읽기 전용 SQL 수치와 payload 증가에 관한 제한은 인벤토리 참조.
- 새 비밀번호로 V2 DB 읽기 전용 인증 성공, 이전 비밀번호는 인증 거부. API `/ready` 및 `/api/v2/coverage` 정상, 상세 작업자 실행 및 진행 확인. `.env.example`은 자리표시자로 수정했다.
- 기존 비밀번호는 Git 이력에 남아 있고 원격 노출과 다른 서비스에서의 재사용은 미확인이다. 사용자 지시대로 Git 커밋·push·이력 삭제를 하지 않았다. 진단 JSON의 수집 자료 문제도 남아 있다.
- **판정: BLOCKED 유지.** 활성 V2 DB 자격증명 노출은 차단했으나 저장소 과거 이력의 인증정보와 수집 JSON 처리 방침은 아직 결정되지 않았다. 단계 1은 시작하지 않는다. 이력 정리 및 원격 조치는 영향 범위 확인 후 별도 승인이 필요하다.

## 2026-11-16 00:59 KST — 최종 Git 보안 정리

- `.env.example`을 값 비출력 비교: 지정된 자리표시자이며 로컬 `.env` 값 및 실행 중인 V2 DB 컨테이너 설정값과 모두 다르다. 실제 비밀번호는 출력하지 않았다.
- `.gitignore`에 루트의 세 진단 파일 전용 규칙 추가 후 `git rm --cached -- kcr-detail-diagnostics.json script_1.json script_2.json` 실행. `git ls-files --` 결과 0개, `git check-ignore -v`는 세 파일 모두 새 규칙에 일치한다. 작업 전후 SHA-256 비교에서 세 로컬 파일 모두 존재하고 내용 동일하다. `git status`의 `D `는 인덱스에서만 제거 예정이라는 뜻이며 로컬 파일 삭제가 아니다. **커밋 전 현재 HEAD 및 이력에는 세 파일이 그대로 남는다.**
- `git status --short --branch`, `git branch -vv`, `git remote -v`, `git ls-files`로 브랜치 `chore/v2-stage-0-inventory`, GitHub `origin`, 기존 추적 목록을 조사했다. 기존 추적 파일 68개 중 세 파일을 인덱스에서 제거하여 현재 인덱스 65개다. `.env`, 덤프, 로그는 인덱스에 없다. 작업 시작 전부터 수정된 `.env.example`, 이 문서와 `00_inventory.md`는 보존했다.
- 인증 없이 GitHub 저장소 API 조회 결과 HTTP 404. `gh` 실행 파일은 확인되지 않았고 인증된 저장소 메타데이터 조회는 수행하지 못했다. 404는 비공개 저장소와 부재 등 여러 가능성을 포함하므로 **비공개 여부 미확인**이다. 이력 조회에서 구 비밀번호가 들어간 최초 커밋 `a7c0af8`이 로컬 원격 추적 참조 `origin/main`의 조상임을 확인했다. 이는 과거 원격 추적 상태에 해당 이력이 있었음을 보여주지만 현재 원격의 접근 권한, 포크·클론, 열람자 또는 제3자 노출 여부는 입증하지 않는다. 원격 연결 여부나 실제 접근 기록은 조회하지 않았다.
- 직전 V2 비밀번호 교체 시 새 비밀번호 인증 성공·구 비밀번호 인증 거부를 확인했다. **구 비밀번호는 여전히 Git 이력에 남는다.** 이력의 존재와 현재 V2 DB 인증 차단은 별개의 사실이다. 다른 시스템에서 같은 비밀번호가 재사용됐는지와 과거 제3자 접근 여부는 미확인이고, 확인되지 않았다는 것이 안전하다는 증거는 아니다. 사용자에게 재사용 여부와 GitHub 저장소 공개 설정·접근 권한 및 가능한 감사 기록 확인을 권고한다. 재사용 또는 제3자 노출이 확인되면 BLOCKED로 재판정하고 추가 자격증명 교체·영향 분석을 진행한다.
- Git 이력 재작성·삭제, force push, 원격 저장소 삭제 및 커밋·push를 하지 않았다. 이력 정리가 필요하면 별도 승인과 영향을 받는 클론·원격 참조 검토가 필요하다. 이번 보안 정리 중 DB와 운영 컨테이너 변경 없음. `git diff --check`, `git diff --cached --check` 통과.

**단계 0 보안 정리 판정: PASS (현재 확인 범위).** 요구된 작업 트리·인덱스 정리와 기록을 완료했다. 구 비밀번호의 타 시스템 재사용 또는 제3자 접근은 확인되지 않았으나 배제할 수도 없다. 백업 실제 복원은 별도 게이트로 남는다. **단계 1 착수 권고: 조건부 YES, CTO 승인 후에만**; 승인 전 단계 1 작업은 하지 않는다. 최초 보안 이력 대응이나 원격 저장소 점검을 완료했다는 의미는 아니다.
