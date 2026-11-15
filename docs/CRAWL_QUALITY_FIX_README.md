# 제주교차로 V2 목록 수집 완료 판정 · 상세 대상 우선순위 수정

분석 근거: 2026-11-15 실행 로그의 원본 목록 카드 7,991건 / 서로 다른 매물번호 7,809개 / 33개 지역 정상 종료 / 오류 0 / 실행번호 50 `PARTIAL`. 상세 50건 `FETCHED_WITHOUT_COMPLEX` (HTTP 200). 참고로 실제 상세 테스트 12건은 8개 단지의 단지번호를 모두 추출함.

## 수정 내용

- `collectors/run_audit.py` 신규: 동일 매물번호의 반복 노출을 집계하고, 가격·제목·면적·층·거래 유형·명시적 단지번호 충돌을 검사. 지역코드만 다르면 허용하되 감사 기록을 남김. 다른 지역에 중복 출현했는지는 **이번 실행 로그만으로 알 수 없으며**, 다음 실행부터 기록함.
- `collectors/v2_store.py`: 중복을 무조건 불완전으로 보지 않고, 33개 지역 정상 종료, 오류 0, **충돌 0**, 고유 매물번호 수와 관측 기록 수 일치 시에만 완료 판정. 실제 원본 카드 수와 고유 매물번호 수를 모두 기록. 기존 매물·관측 이력 삭제/변경 안 함.
- `collectors/kcr_detail_crawling.py`: 미시도/최근 발견 매물을 먼저 수집. 과거 매물번호 오름차순에 의해 매번 옛 매물부터 선정되던 문제 교정. 현재 완료된 일별 전체 목록의 매물만 대상이라는 안전조건은 그대로 유지.
- `db/migrations/0005_allow_consistent_duplicate_list_cards.sql`: 원본 카드 수가 고유 관측 수보다 커도 완료될 수 있도록 V2의 검증 제약을 조정. 실제 33개 지역 완료와 무오류 및 고유 관측 수 일치 조건 유지.

이 패치는 `M우대` 제목 정제와 실시간 로그를 **교체하지 않는다**. 이전에 적용한 파일들은 보존된다. V1 소스/DB/컨테이너는 건드리지 않는다.

## 적용 (프로젝트 루트)

### 0. 현재 실행 중인 V2 목록/상세 크롤러가 끝났는지 확인

```sh
docker ps --filter "label=com.docker.compose.service=v2-collector" --format "table {{.ID}}\t{{.Names}}\t{{.Status}}"
```

### 1. V2 데이터베이스 백업 및 SQL 마이그레이션

```sh
docker compose exec -T db pg_dump -U jeju_v2 -d jeju_property_v2 -Fc > v2_before_0005.dump
# 먼저 본 패키지를 프로젝트 루트에 압축 해제
unzip -o ~/Downloads/jeju-v2-crawl-quality-fix.zip -d .
docker compose exec -T db psql -X -U jeju_v2 -d jeju_property_v2 -v ON_ERROR_STOP=1 < db/migrations/0005_allow_consistent_duplicate_list_cards.sql
```

주의: 기존 완료 판정 제약을 변경하므로 DB 백업 및 SQL 성공 확인 없이 수집기를 실행하지 않는다.

### 2. 테스트 및 이미지 재빌드

```sh
python -m pytest -q tests/test_run_audit.py
docker compose -f docker-compose.yml -f docker-compose.collectors.yml build v2-collector
```

### 3. 이미 성공 확인한 최신 상세 매물 3건만 저장 검증

```sh
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm \
  -e V2_COLLECTOR_WRITE_ENABLED=YES v2-collector \
  python -u -m collectors.kcr_detail_crawling --offers 89373796 88006350 89373450 --apply

docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm v2-collector \
  python -m collectors.health
```

`detail_with_explicit_id`가 적어도 1 이상 증가하면 V2 DB에 상세 단지번호 저장이 성공한 증거다(기존 매물이 현재도 응답하고, V2에 매물번호가 있어야 함). 새로 확인된 ID가 `v2.listing.source_complex_id`에 저장되는지도 살펴본다.

### 4. 전체 목록 재수집 (V1 수집과 시간 겹치지 않도록)

```sh
set -o pipefail
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm \
  -e V2_COLLECTOR_WRITE_ENABLED=YES -e PYTHONUNBUFFERED=1 v2-collector \
  python -u -m collectors.kcr_crawling --apply 2>&1 | tee kcr-v2-next-run.log
```

`write_result.status=COMPLETED`, `duplicate_audit.conflicting_offer_count=0`, 최근 `new_kcr_runs[0].is_scope_complete=true` 확인. 이름과 호가 등이 충돌하는 중복 매물이 있다면 의도적으로 `PARTIAL` 유지. 기존 실행번호 50은 소급하여 `COMPLETED`로 바꾸지 않음.

### 5. 상세 수집 배치

```sh
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm \
  -e V2_COLLECTOR_WRITE_ENABLED=YES -e PYTHONUNBUFFERED=1 v2-collector \
  python -u -m collectors.kcr_detail_crawling --limit 50 --apply
```

전체 매물의 상세 수집/전용면적형/국토교통부 실거래가 갱신 및 스케줄러 검증 전에는 **V1 수집기를 종료하지 않는다**.

## 왜 앞선 상세 50건이 0건이었나

이전 대상 선정 쿼리는 `latest COMPLETE LIST`(run 50은 `PARTIAL`이므로 제외)에서 미연결 매물을 찾아서 **작은 매물번호 순**으로 50개를 골랐음. 새 매물의 파싱 실패를 입증하는 표본이 아님. `FETCHED_WITHOUT_COMPLEX`는 정상 HTTP 200이지만 단지번호를 찾지 못한 상태를 뜻함. 과거 매물의 페이지 구조가 다르거나 단지번호 자체를 제공하지 않는 등 다른 원인도 존재할 수 있으므로 저장된 HTML로 따로 분석해야 함.

## 범위

- 마이그레이션 0005와 패치 파일 단위 테스트는 오프라인 검증했으나 실제 사용자 DB에서의 적용은 아직 검증하지 못함.
- V1 중단과 국토교통부 신규 수집 전환은 아직 완료되지 않음.
