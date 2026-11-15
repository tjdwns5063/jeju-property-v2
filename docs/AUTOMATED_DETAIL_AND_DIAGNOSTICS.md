# V2 제주교차로 상세 자동수집 및 누락 원인 조사

이 패치는 **기존 V2 컬렉터 파일을 덮어쓰지 않음**. `collectors/detail_worker.py`, `collectors/detail_diagnostics.py`와 `docker-compose.detail-worker.yml`만 추가한다. V1 서비스/DB에 접근하지 않는다. 마이그레이션 없음.

## 실행 전 확인

- 기존 `docker-compose.yml`과 `docker-compose.collectors.yml` 및 DB 0004/0005 마이그레이션이 적용되어 있고, `collectors` 파일들이 존재해야 한다.
- **현재 수동 상세 수집기가 실행 중이면 종료된 다음 시작**한다. 자동 작업자끼리는 PostgreSQL 잠금으로 겹치지 않지만, 기존 수동 상세 명령은 이 잠금에 참여하지 않는다.
- Docker Desktop이 실행돼 있어야 하고 컴퓨터가 잠자기에 들어가면 크롤링도 진행되지 않을 수 있다.
- 자동화가 **상세 수집만** 처리한다. 새 매물/일자별 호가 목록 자동 수집, 단지정보 및 국토교통부 실거래 갱신은 별도 전환 필요.

## 파일 적용 및 실행

```sh
unzip -o ~/Downloads/jeju-v2-detail-automation.zip -d .

docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
  -f docker-compose.detail-worker.yml build v2-detail-worker

# 명시적으로 v2-detail-worker만 백그라운드 기동
# 기존 V1 크롤러나 V2 목록 수집기를 건드리지 않는다.
docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
  -f docker-compose.detail-worker.yml up -d v2-detail-worker

# 진행 로그 확인
docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
  -f docker-compose.detail-worker.yml logs -f --tail=80 v2-detail-worker

# 일시정지 / 재가동
docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
  -f docker-compose.detail-worker.yml stop v2-detail-worker

docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
  -f docker-compose.detail-worker.yml start v2-detail-worker
```

작업자는 `100건/회`, 매물 사이 `3초`, 회차가 끝난 후 `3600초` 대기한다. `100건`은 API/프로그램의 단일 실행 한도이지 일일 한도가 아니다. 최신 **완료된** 전체 목록에 존재하고 재시도 기한이 지난 매물만 선택한다. 중간에 종료하면 개별 매물 단위로 이미 커밋된 데이터만 남고, 실행 재개 시 나머지 대상부터 이어갈 수 있다.

단지번호 없이 HTML만 받은 경우 7일 뒤, HTTP 404는 7일 뒤, 구조 불일치 1일 뒤, 일시 HTTP/네트워크 오류는 3시간 뒤 재시도한다. 이런 간격은 **기존 상세 수집기**의 규칙을 그대로 사용한다. 재시도 규칙이나 파서를 이번 패치에서 바꾸지 않는다.

## 현재 전체 누락 현황을 조사

```sh
# 현재 목록 매물 전체 원인 유형과 원본 HTML 재파싱 표본 (읽기 전용)
docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
 -f docker-compose.detail-worker.yml run -T --rm v2-detail-worker python -m collectors.detail_diagnostics --samples 20 \
 > kcr-detail-diagnostics.json

# 특정 지역코드만 조사: 삼화 일대 등 원본 지역코드 직접 지정
docker compose -f docker-compose.yml -f docker-compose.collectors.yml \
 -f docker-compose.detail-worker.yml run -T --rm v2-detail-worker python -m collectors.detail_diagnostics --area 017 --samples 20
```

출력의 `missing_breakdown`은 **현재 마지막 완료 목록에 있는 매물**만 집계한다. 과거 19,661개 전체를 분모로 삼지 않는다. `by_list_area_id`는 목록의 지역코드지 법정동 주소 확인이 아니다. `failed_or_missing_samples`는 매물번호, 원본 제목, 현재 상세 실패 상태, 보존된 HTML의 다시 파싱한 결과 및 원본 URL을 보여준다. `FETCHED_WITHOUT_COMPLEX`는 파서 기준으로 단지번호가 없는 경우이며, **정말 단지 정보가 없는 매물인지**는 원본 사이트에서 직접 확인해야 한다.

`health`의 `detail_with_explicit_id`는 최신 상세 수집 상태가 `FETCHED_WITH_COMPLEX`인 **전체 이력 매물**의 수다. 따라서 자동 보강 진행률은 `detail_diagnostics`의 현재 매물 기준 값을 사용한다.

## 수집 누락을 조사하는 순서

1. `상세 미시도`가 줄어드는지 확인 (대기열 소화).
2. `FETCHED_WITHOUT_COMPLEX` 표본의 제목·HTML·실제 사이트 매물종류 확인 (아파트가 아닌 유형인지, 단지번호가 진짜 없는지, 파서가 놓친 경로인지).
3. `HTTP_404`, `NO_DETAIL_MARKUP`, `IDENTITY_CONFLICT`를 별도 수집/파싱 결함으로 분리.
4. 단지번호가 확보됐어도 `source_area_id`가 비어 있다면, 면적형 추출/단지정보 수집 문제로 분리.

**V1 종료는 보류**: 상세 자동화만으로 V2의 매일 목록·실거래 수집이 자동으로 전환되는 것은 아니다.
