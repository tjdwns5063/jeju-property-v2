# 제주 부동산 V2 크롤러 전환 패치 (독립 실행 / 기본 읽기 전용)

이 파일들은 **V1 프로젝트의 `crawling/`에 덮어쓰지 않는다.** 새로운 `jeju-property-v2/`의 루트에서 압축 해제한다. `Dockerfile`, API, DB 볼륨, `.env`를 변경하거나 삭제하지 않는다.

## 1. 기존 V2 백업 후 스키마 추가

```bash
# jeju-property-v2/ 디렉터리에서 실행
docker compose exec -T db pg_dump -U jeju_v2 -d jeju_property_v2 -Fc > v2_before_collectors.dump

docker compose exec -T db psql -X -U jeju_v2 -d jeju_property_v2 -v ON_ERROR_STOP=1 < db/migrations/0004_collector_state.sql
```

## 2. V2에만 별도 수집기 이미지 구성

```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml build v2-collector
```

독립 프로필이므로 이 명령이 V1이나 V2의 스케줄러를 자동 실행하지 않는다.

## 3. 네가 확인한 세 매물의 현재 상세 페이지 시범 조회(저장 안 함)

```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm v2-collector \
  python -m collectors.kcr_detail_crawling --offers 89331524 89279060 89220142
```

결과의 `status`가 `FETCHED_WITH_COMPLEX`인 경우에만 원천에서 단지번호를 직접 추출했다는 뜻이다. `HTTP_404`, `NO_DETAIL_MARKUP`, `FETCHED_WITHOUT_COMPLEX`, `IDENTITY_CONFLICT`는 실패/재검토 상태이다. 지금 사이트 응답을 실제로 직접 검증하지 않았으므로 ID가 출력된다고 약속하지 않는다.

### 시범 결과 저장(명시적으로 허용할 때만)

```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm \
  -e V2_COLLECTOR_WRITE_ENABLED=YES v2-collector \
  python -m collectors.kcr_detail_crawling --offers 89331524 89279060 89220142 --apply
```

## 4. 단지 정보 시범 수집(1개씩)

```bash
# 조회 및 파싱만 (DB 쓰기 없음)
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm v2-collector \
  python -m collectors.kcr_complex_crawling --apt-idx 1038026 --area-code 017

# 응답과 파싱이 맞을 경우에만 --apply 및 환경변수로 저장 허용
```

단지정보 URL 구조는 사용자 제공 URL에 근거했다. 현재 응답 HTML이 실제로 파서와 호환되는지는 시범 실행으로 확인해야 한다.

## 5. 목록 소량 시범 조회(저장 안 함)

```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm v2-collector \
  python -m collectors.kcr_crawling --areas 017 008 028 --max-pages 1 --delay 1
```

`--areas`를 일부만 지정했거나 `--max-pages`를 지정하면 그 실행은 완전 목록으로 처리하지 않는다. 일별 호가 분석에 포함될 수 있는 완전 목록으로 인정하려면 원래 33개 지역 모두 끝 페이지까지 정상 수집되어야 한다. 대량 전체 수집은 V1 수집 시각과 겹치지 않게 검증 후 별도 실행한다.

## 6. V2 기록 확인

```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm v2-collector \
  python -m collectors.health
```

상세 상태 직접 확인:

```bash
docker compose exec -T db psql -X -U jeju_v2 -d jeju_property_v2 -c "
SELECT l.source_offer_id,l.source_complex_id,s.status,s.last_http_status,
       s.last_attempt_at,s.next_retry_at
FROM v2.listing l
LEFT JOIN v2.listing_detail_fetch_state s ON s.listing_id=l.id
WHERE l.provider='KCR' AND l.source_offer_id IN ('89331524','89279060','89220142');"
```

**주의:** 기존 11월 15일의 관측 데이터는 변경하지 않는다. 상세에서 단지번호를 새로 확인해도 역사적 관측값에 자동 소급 반영하지 않으므로 조사 페이지에 여전히 원래 누락 기록이 보일 수 있다. 다음 완전 목록 관측부터 근거가 표시된다.

## 테스트

```bash
python -m pip install -r collectors/requirements.txt pytest
pytest -q tests/test_collectors.py
```

단위 테스트는 외부 사이트/DB를 대신하는 입력으로 검증한다. 실제 PostgreSQL 마이그레이션·저장과 현재 제주교차로 서버 응답은 사용자 환경에서 확인해야 한다.

**V1 종료 조건은 `docs/COLLECTOR_AUDIT_AND_CUTOVER.md`를 참조한다.**
