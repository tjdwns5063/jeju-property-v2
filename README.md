# 제주 부동산 V2

제주 아파트 호가와 실거래를 수집하고 비교하는 로컬 서비스입니다.

| 디렉토리 | 역할 |
| --- | --- |
| `backend/app/` | FastAPI 라우터, 가격·단지 판정 로직, 조사 페이지 |
| `frontend/` | 가격 대시보드 정적 파일, Nginx 설정, 로컬 개발 서버 |
| `collectors/` | 제주교차로·국토부 수집, 스케줄러, 파이프라인 모니터 |
| `db/` | 신규 DB 초기화 SQL, 기존 DB 마이그레이션, 감사 쿼리 |
| `scripts/identity/` | 단지 식별 실험, 후보 검증, 보고서 생성 |
| `scripts/official_listings/` | 공적 단지와 매물의 연결 검토 및 적용 |
| `scripts/` | 수집 점검, 백업 검증, 조사 페이지 등록 도구 |
| `tests/`, `backend/tests/`, `scripts/tests/` | 수집·분석, API, 스크립트 테스트 |
| `docs/v2/` | 구현 계획, 데이터 정책, 운영 및 복구 절차 |
| `backups/`, `artifacts/` | 로컬 백업과 분석 결과물 |

## 기본 서비스 실행

저장소 루트에서 처음 실행할 때 `.env.example`을 `.env`로 복사하고 `V2_DB_PASSWORD`를 설정합니다.

```sh
docker compose up -d --build
docker compose ps
```

대시보드는 http://127.0.0.1:5174/ 에서 열고, API와 DB 연결은 http://127.0.0.1:8001/ready 에서 확인합니다.
새 DB 볼륨은 0005까지 포함한 기준 스키마와 0006~0009, 0011 마이그레이션으로 초기화됩니다. 기존 DB의 상세 면적 반영 절차는 [수집·연계 감사 기록](docs/v2/10_collection_and_linkage_audit.md#2026-11-30-서비스-적용-및-정기-수집-검증)을 참조하세요.

## 수집 서비스 실행

정기 수집과 상세 작업자를 함께 실행하려면 세 Compose 파일을 지정합니다. 스케줄러와 상세 작업자는 DB에 수집 결과를 기록합니다.

국토부 수집에는 `MOLIT_API_KEY`가 필요합니다. 스케줄러와 모니터가 공유할 스풀 디렉토리를 먼저 준비합니다. 아래는 기존 macOS 설치의 기본 경로입니다. 다른 위치를 사용할 때는 `.env`의 `MOLIT_SPOOL_HOST_DIR`에 지정한 디렉토리를 준비하고, 기존 설치라면 대기 중인 스풀 파일도 함께 이전합니다.

```sh
mkdir -p -m 700 "$HOME/Library/Application Support/jeju-property-v2/molit-spool"
docker compose -f docker-compose.yml -f docker-compose.collectors.yml -f docker-compose.detail-worker.yml up -d --build
```

[프런트엔드 로컬 개발](frontend/README.md) · [상세 HTML 조사](docs/KCR_HTML_AUDIT.md) · [운영 복구](docs/v2/06_operations_recovery.md) · [공적 매물 검토](docs/v2/09_official_listing_match_trial.md)

[수집·정제·공식 단지 연결 점검과 처리 현황](docs/v2/10_collection_and_linkage_audit.md)
