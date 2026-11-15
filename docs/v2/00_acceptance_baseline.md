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
