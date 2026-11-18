# 단계 1D — 일별 목록 수집 연속성

## 2026-11-18 — Docker 스케줄러로 전환

기존 launchd 실행은 11월 17일 `Operation not permitted`로 실패했다. 해당 등록은 `launchctl disable`과 `bootout`으로 비활성화·언로드했고, 아래의 launchd 준비·활성화 기록은 과거 이력이다. launchd 스크립트와 plist는 저장소에서 제거했다.

V1의 `schedule` 1.2.2, 자식 프로세스 실행 및 `restart: always` 패턴을 V2 전용 `v2-list-scheduler`에 적용했다. `TZ=Asia/Seoul`에서 매일 21:00 `python -u -m collectors.kcr_crawling --apply`를 실행한다. 기존 수동 수집기와 `jeju-property-v2_v2_list_lock` 볼륨 및 PostgreSQL advisory lock을 공유한다. V1 코드·컨테이너는 변경하지 않았다. 운영 컨테이너 로그는 `docker logs jeju-property-v2-v2-list-scheduler-1`로 확인한다.

격리 테스트에서 20:59:59에는 실행되지 않고 21:00에 실제 수집기 명령이 호출됨을 확인했다. 격리 컨테이너의 네트워크와 DB 쓰기는 차단했으며 실제 수집기 쓰기 가드가 호출을 거부했다. 별도 컨테이너에서 스케줄러 프로세스 강제 종료 후 Docker 자동 재시작을 확인했고, 전체 회귀 89개가 통과했다. 운영 V2 DB·API·상세 worker와 V1 crawler는 재시작하지 않았다.

**현재 상태: ACTIVE / VERIFIED.** 2026-11-18 21:00 KST Docker 예약이 시작돼 21:23에 run 53으로 완료됐다. 33개 지역 모두 완료됐고 요청·파싱 오류와 중복 충돌은 각각 0건이다. 카드 8,279건 중 중복 노출 201건을 제외한 관측 8,078건이 저장됐으며 일별 데이터 품질 API에서 11월 18일 run 53이 확인됐다. 11월 17일 누락분은 소급 생성하지 않았다. Mac 또는 Docker가 21:00에 꺼져 있으면 해당 예약은 놓치며 자동 소급 실행하지 않는다.

## 긴급 수집 (2026-11-16 KST)

23:27 확인: 11월 16일 완료 목록 없음, DB상 RUNNING 목록 없음, Compose 수집 컨테이너 없음, V1 목록 프로세스 없음. V1 목록 정기 수집은 02:00 KST이며 현시각과 다르다. V2 상세 worker는 별도 동작 중이나 직전 3분 수집 로그 없음. V2 DB healthy, 디스크 927 GiB 여유(컨테이너 파일시스템), 기존 V2 백업 `v2_before_password_rotation.dump` 존재(복원 시험 미실시). 수집 전 run 51 관측 7,797행 MD5 `043156350f4e55a823780a2a682ed186`, 전체 payload 60,788건(상세 worker 추가 저장 가능).

23:27:31 KST 문서화된 기존 명령을 1회 시작했다:

```sh
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run -T --rm -e V2_COLLECTOR_WRITE_ENABLED=YES -e PYTHONUNBUFFERED=1 v2-collector python -u -m collectors.kcr_crawling --apply
```

완료 결과는 수집 종료 후 기록한다. 해당 Compose의 orphan 경고는 기존 상세 worker에 대한 것이며 제거 옵션은 사용하지 않았다.

결과: **run 52 COMPLETED**, 시작 2026-11-16 23:27:32 KST / 원천 수집 종료 23:49:45 KST. 33/33 지역의 종료 페이지 확인, HTTP·파싱 오류 0, 카드 8,048개 / 고유 관측 7,845개 / 중복 노출 203개 / 중복 충돌 0개. 관측 7,845건의 raw payload ID는 모두 존재하며 관측 당시 단지번호 없는 건 2,883건이다. 일별 완료일 뷰와 데이터 품질 API 최신일은 11-16/run 52, API 포함 4,479건. 1037951/45.9 일별 API에서 11-16 관측 있음·84건·중앙값 335,000,000원이다. run 51 관측 전체 해시는 수집 전후 `043156350f4e55a823780a2a682ed186`로 동일하다. 수집한 전체 카드의 종료 여부와 오류는 run 52 `scope_json.area_results`를 참고한다.

원천 지역별 종료 페이지를 포함한 페이지 수는 총 442, 33개 지역 모두 종료 표기 및 오류 0이었다. 수집 전 payload 60,788건, 수집 후 68,836건으로 8,048건 증가했으며 각 7,845개 고유 관측에는 원본 payload 참조가 존재한다. 전체 payload 개수는 상세 worker의 정상 추가 저장에도 영향을 받을 수 있다. run 52 출처 등급은 직접 확인 206, 레거시 허용 4,756, 미확인 2,883; 상호 배타 판정은 포함 4,479 / 출처 보류 2,883 / 면적 보류 20 / 비매매 463이다.

## 자동 실행 준비 — 활성화하지 않음

제안 주체는 현 Mac의 사용자 `launchd`와 기존 Compose 일회성 수집기다. 후보는 매일 21:00 **Asia/Seoul**. V1 목록은 02:00이므로 목록 정기 실행 시각은 분리되나, V1 상세는 15분 간격이고 V2 상세도 주기 실행되어 원천 요청 중첩이 절대 없다고 보장할 수 없다. 현 Mac의 `/etc/localtime`은 `Asia/Seoul`을 가리켰다. `launchd`는 잠자는 동안의 달력 이벤트를 다음 기상 시 합칠 수 있으며, 래퍼는 21시대가 아니면 늦은 실행을 거부한다. Mac 전원·잠자기·사용자 세션·Docker Desktop 및 DB 가동 여부에 따라 매일 실행을 **보장하지 못한다**. 실제 알림 채널은 구현되지 않았다.

준비 파일은 `scripts/launchd/com.jeju-property-v2.daily-list.plist`, `scripts/run_daily_kcr.sh`, `scripts/check_daily_kcr.py`다. 스케줄은 설치하거나 활성화하지 않았다. 래퍼는 macOS 시간대 확인, 21시대 확인, Docker 상태 확인 후 명시 프로젝트 `jeju-property-v2`에서 기존 수집기를 실행한다. 수동 점검은 다음과 같다:

```sh
python3 scripts/check_daily_kcr.py
python3 scripts/check_daily_kcr.py --date 2026-11-16
# 종료 0 COMPLETE / 1 해당 날짜에 완료 run 없음 / 2 API·Docker·DB 접근 불가
```

이 점검 자체는 자동 알림이 아니며 Mac이 꺼져 있으면 실행되지 않는다. 미실행·부분·실패·오래된 RUNNING의 원인은 API의 최신 완료일, 아래 읽기 전용 SQL과 launchd 로그를 함께 대조한다. `MISSING`은 아직 예정 시각이 도래하지 않은 날에도 반환될 수 있다.

```sh
docker exec jeju-property-v2-db-1 psql -U jeju_v2 -d jeju_property_v2 -X -c "BEGIN READ ONLY; SELECT id,status,expected_scope_count,completed_scope_count,error_count,http_started_at AT TIME ZONE 'Asia/Seoul' AS start_kst,finished_at AT TIME ZONE 'Asia/Seoul' AS end_kst,notes FROM v2.crawl_run WHERE provider='KCR' AND kind='LIST_COLLECTION' ORDER BY id DESC LIMIT 20; COMMIT;"
tail -n 100 "$HOME/Library/Logs/jeju-property-v2-daily-list.log"
tail -n 100 "$HOME/Library/Logs/jeju-property-v2-daily-list-error.log"
```

실행 중인 수집 프로세스를 종료하거나 RUNNING 행을 임의 삭제하지 않는다. 실패한 실행의 복구 수집은 V1 작업과 충돌 여부 및 실제 KST 날짜를 확인한 뒤 동일 프로젝트·동일 잠금 볼륨을 사용하는 아래 명령으로 별도 run을 만든다. 자정 이후에는 과거 날짜로 바꾸지 않는다.

```sh
cd /Users/seongjki/Documents/jeju-property-v2
docker compose -p jeju-property-v2 -f docker-compose.yml -f docker-compose.collectors.yml run -T --rm --no-deps -e V2_COLLECTOR_WRITE_ENABLED=YES -e PYTHONUNBUFFERED=1 v2-collector python -u -m collectors.kcr_crawling --apply
```

## 잠금과 실패 처리

`--apply` 및 dry run 모두 원천 HTTP 전에 동일 호스트의 Docker 명명 볼륨 `v2_list_lock`에 대한 파일 잠금과 PostgreSQL session advisory lock `(172903,291107)`을 획득한다. 매 HTTP 요청 전후와 저장 커밋 전 연결을 검사한다. DB 잠금 연결이 손실된 경우에도 진행 중인 요청이 끝나고 프로세스가 빠져나올 때까지 파일 잠금이 유지되어 **같은 Docker 호스트·같은 Compose 프로젝트·같은 볼륨**의 두 번째 실행을 차단한다. 프로세스 비정상 종료 시 두 잠금은 OS/DB가 해제한다. DB 잠금 연결이 정상일 때는 다른 파일 경로 사용도 DB advisory lock이 막는다. 서로 다른 호스트/프로젝트의 별도 로컬 볼륨 또는 구버전 이미지가 잠금을 우회하는 구성에서는 DB 연결 손실 중 중복 방지를 보장할 수 없으므로 운영 방식을 단일 프로젝트와 공유 볼륨으로 제한해야 한다. 구버전 수집기와 병행 실행하지 않는다.

잠금 획득 실패와 연결 유실은 별도 로그다. 적용 실행은 원천 요청 전 RUNNING 행을 만들고, Python 예외 발생 시 가능하면 FAILED를 기록한다. DB 자체가 불가하면 로그로 기록 실패를 알리며 SIGKILL·전원 차단 시 RUNNING이 남을 수 있으므로 읽기 전용 점검이 필요하다. PARTIAL은 종료코드 1이고 이전 정상 완료 뷰를 유지한다. 최신 정상 완료일은 기존 뷰 규칙을 사용한다. 동일일 재실행은 다른 run과 관측을 보존한다.

## 자동화 검증과 남은 위험

- 운영 DB의 스키마만 복제한 별도 임시 PostgreSQL에서 정상 run 2회, 부분 run 1회의 관측 보존과 최신 정상일 유지, DB 접속 실패, 중복 잠금, 연결 손실, 프로세스 강제 종료, KST 자정 경계 등을 확인했다. 운영 DB에서는 파괴적 시험을 하지 않았다.
- 별도 임시 Docker 볼륨을 공유하는 두 컨테이너와 임시 DB에서 두 번째 실행 차단, 잠금 DB 세션 강제 종료 후에도 기존 프로세스 생존 중 두 번째 컨테이너 차단, 기존 프로세스 강제 종료 후 재획득을 확인했다.
- 가짜 HTTP로 제한된 재시도 후 정상 처리와 재시도 소진 시 지역 불완전 처리를 확인했다. 중복 카드 충돌 기존 테스트 및 단계 1 백엔드 테스트를 함께 실행했다.
- `V2_ISOLATED_LOCK_TEST=YES PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q tests scripts/tests`: **61 passed**, LibreSSL 경고 1건. 격리 백엔드 테스트: **37 passed**, Starlette 경고 1건. `plutil -lint`와 `sh -n` 통과. 실제 종료된 날짜 `2026-11-12`는 점검 도구가 `MISSING`으로 반환했다.
- V1 및 운영 상세 worker·API를 재배포하거나 중단하지 않았고 스케줄도 활성화하지 않았다. 자동 재수집이나 외부 알림은 없다.

**최종 판정: BLOCKED.** 11월 16일 긴급 수집과 격리 구현·시험은 완료됐지만, 이 Mac/Docker 구성은 매일 실행을 보장하지 않으며 모니터링은 수동이고 다중 호스트·구버전 우회 조건의 안전성도 보장하지 않는다. 일정 활성화는 별도 CTO 승인 대상이며, 운영 환경의 상시 가동·누락 감시 대책을 결정하기 전 자동화 완료로 주장하지 않는다.

## 2026-11-17 — CTO 승인에 따른 운영 활성화

CTO가 Mac과 Docker Desktop의 상시 가동을 운영 조건으로 확인하고 활성화를 승인했다. 이전의 Mac 절전·전원 종료에 따른 BLOCKED 판정은 이 승인으로 대체한다. 해당 조건에서의 가능성은 남은 운영 위험으로 기록한다.

- `docker compose -p jeju-property-v2 -f docker-compose.yml -f docker-compose.collectors.yml build v2-collector`로 수집기만 빌드했다. 이미지 ID는 `sha256:fcee0925bdfa8b067ca39371a18b6a366d29f8dbb060030100122980b6ff4094`이며 이미지 내 `kcr_crawling.py`·`v2_store.py` 해시는 작업 트리와 일치한다.
- `scripts/launchd/com.jeju-property-v2.daily-list.plist`를 사용자 LaunchAgents에 복사하고 `launchctl bootstrap gui/501`로 등록했다. 원본과 설치본 해시가 같으며 `launchctl print gui/501/com.jeju-property-v2.daily-list`에 21:00 달력 트리거·감시 활성·실행 횟수 0이 확인됐다. 별도 실행 또는 강제 수집은 하지 않았다.
- 실행은 `scripts/run_daily_kcr.sh`가 `Asia/Seoul`과 Docker 가동을 확인하고 Compose 프로젝트 `jeju-property-v2`의 `v2-collector`에 `V2_COLLECTOR_WRITE_ENABLED=YES`를 지정한다. Compose 설정상 DB는 `jeju_property_v2`, 호스트 `db`, 잠금 파일은 `/run/v2-list-lock/collection.lock`, 명명 볼륨은 `jeju-property-v2_v2_list_lock`이다. 잠금 볼륨은 첫 Compose 실행 때 생성된다. V1의 02:00 목록 수집과 예약 시각이 분리된다.
- 기존 및 신규 수집기 테스트 61개와 백엔드 테스트 37개를 다시 통과했다. 수집기 테스트는 V2 운영 DB가 아닌 임시 PostgreSQL의 복제 스키마로 실시했다. 운영 V2 DB와 상세 worker의 시작 시각 및 재시작 횟수는 변하지 않았고 V1 스케줄러도 실행 중이다. 운영 DB 스키마 및 기존 관측을 수정하지 않았다.
- 기존 점검 도구 `python3 scripts/check_daily_kcr.py --date 2026-11-16`는 run 52 완료를 확인했다. 알림 채널은 따로 설정하지 않았다.

**현재 상태: ACTIVE / FIRST_RUN_PENDING.** 다음 예약은 2026-11-17 21:00 KST이며 실제 33/33 완료, 오류 및 중복 감사, 날짜별 API 반영은 예약 실행 후 확인해야 한다. 그 이전에는 `ACTIVE / VERIFIED`라고 주장하지 않는다. 운영 조건이 바뀌어 Mac·Docker가 중지되면 실행이 누락될 수 있으므로 위 점검 도구와 로그를 확인한다. Git push 및 단계 2 구현은 하지 않았다.
