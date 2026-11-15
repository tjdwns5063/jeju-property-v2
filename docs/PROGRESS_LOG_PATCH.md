# 제주교차로 목록 수집 진행 로그 추가

## 목적
원래 수집기는 전체 목록 수집과 DB 저장이 완료된 후에만 마지막 JSON 요약을 출력했습니다. 이번 수정은 매 지역 시작/종료, 페이지별 수집 건수, HTTP/HTML 오류, DB 기록 진행/최종 커밋을 `flush=True`로 즉시 출력합니다. 데이터 처리 및 저장 구조는 변경하지 않았습니다.

## 적용
실행 중인 수집은 기존 이미지에서 계속 진행됩니다. **지금 실행 중인 컨테이너는 멈추지 말고 완료 여부를 확인하세요.** 이 코드를 바꿔도 이미 실행 중인 컨테이너에는 적용되지 않습니다.

V2 프로젝트 루트에서:

```bash
cp collectors/kcr_crawling.py collectors/kcr_crawling.py.bak
unzip -o ~/Downloads/jeju-v2-crawler-progress-logs.zip -d .
docker compose -f docker-compose.yml -f docker-compose.collectors.yml build v2-collector
```

다음 수집부터 로그가 실시간 출력됩니다.

```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run --rm -e V2_COLLECTOR_WRITE_ENABLED=YES -e PYTHONUNBUFFERED=1 v2-collector python -u -m collectors.kcr_crawling --apply
```

모든 출력과 저장은 실제 V2 환경에서 미검증입니다. 구 버전 수집기의 단위 테스트 21개와 새 광고표시 파서 조합에서 통과했습니다.

## 예시 로그 (예시이며 실제 실행 결과는 아님)
```
[07:20:00 UTC] [KCR 목록] 수집 시작: 지역 33개, max_pages=전체, delay=2.0s
[07:20:00 UTC] [KCR 목록] 지역 1/33 시작: areaid2=000
[07:20:02 UTC] [KCR 목록] 지역=000 페이지=1: 카드 40건, 지역 누적 40건, 전체 누적 40건, 새 오류 0건
[07:20:05 UTC] [KCR 목록] 지역=000 정상 종료: 빈 목록 페이지=2, 총 40건
[07:20:05 UTC] [KCR 목록] 지역 1/33 완료: 매물 40건, 종료확인=True, 오류=0
...
[07:40:00 UTC] [KCR 목록] DB 저장 시작: 수집 항목 ...건 (커밋 전까지 확정 아님)
[07:40:10 UTC] [KCR 목록] DB 저장 진행: 500/...건 처리 (아직 커밋 전)
[07:42:00 UTC] [KCR 목록] DB 커밋 완료: run_id=..., 상태=..., 관측행=...
```

`max_pages` 옵션을 사용한 수집은 전체 수집이 아닌 부분 수집입니다. `--apply` 명령을 동시 실행하면 결과가 충돌하거나 중복될 수 있으므로, 실행 중인 작업이 끝나기 전에는 같은 작업을 다시 시작하지 마세요.
