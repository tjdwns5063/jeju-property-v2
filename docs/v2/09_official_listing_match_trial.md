# 공적 단지 기준 매물 매핑

서비스의 공식 단지는 한국부동산원 단지고유번호와 공시 단지명을 기준으로 한다. 법정동 코드와 지번 또는 도로명주소로 후보를 만들고, 부동산원 동정보와 국토부 건축물대장으로 동·부속지번·전용면적을 확인한다. 제주교차로 ID는 내부 원문 참조에 사용한다. 호가와 실거래 괴리율은 단지 및 전용면적 연결 후 계산한다.

매물 관측 이전에 보존된 상세 원문에서 소재지와 명시된 전용면적·동을 추출한다. 수집기는 HTML 전문과 원래 제목을 보존하고, 목록 제목에서 광고 표식과 후행 동 정보를 분리한다. 상세 HTML에 명시적 단지명이 있으면 매칭에 우선 사용한다. 비교할 때 유니코드·공백·기호와 `e편한세상`, `S클래스` 등 확인된 브랜드 표기를 정규화하고 차수·단지 번호는 보존한다. 연결된 매물의 공식 표시명은 부동산원 목록에서 가져온다.

정확한 주소로 공식 후보가 하나이고 공식 자료에서 동명과 전용면적이 확인되면 자동 연결한다. 정확한 주소와 공식명 또는 별칭이 일치하고 다른 근거에 충돌이 없는 경우도 자동 연결한다. 주소가 공유되면 한 후보에만 속하는 공식 동을 우선하고 같은 동의 전용면적과 차수로 확인한다. 토큰 유사도는 검토 순서에 사용한다. 신축 미등재·재건축·출처 충돌은 수동 검토 대상이다. 주소와 동이 확인된 대장의 전용면적은 단지 전체의 거래 범위가 입증되기 전에도 매물 연결 근거로 활용할 수 있다. 현 일괄 실행기는 범위가 검증된 건축물대장 스냅샷을 사용한다. 거래 식별자, 면적형, 비교 범위가 검증되면 가격 집계에 사용할 수 있다.

## 수동 검토와 DB에 반영하기

실행 결과 폴더의 `review.html`을 브라우저에서 연다. 매물을 검색하거나 판정 사유로 좁힌 뒤, 후보를 선택하거나 공식 단지 목록 전체에서 검색한다. 검토자는 연결·보류·제외와 근거를 입력하고 JSON을 내보낸다. 아직 공적 목록에 없는 신축은 보류와 원문 출처를 기록한다. 검토 JSON은 원천 매물과 관측 시점을 변경하지 않는다.

`0006_official_listing_mapping.sql`을 적용한 뒤 공식 목록을 한 번 적재한다. 검토 결과는 적용 전 먼저 검사할 수 있다. `--apply`를 넣으면 같은 검증을 통과한 전체 묶음을 한 트랜잭션으로 반영한다.

```sh
python -m scripts.official_listings.apply_official_listing_review --catalog artifacts/official-listing-review-20261122/catalog.json --apply
python -m scripts.official_listings.apply_official_listing_review --reviews ./jeju-official-review-57.json
python -m scripts.official_listings.apply_official_listing_review --reviews ./jeju-official-review-57.json --apply
```

자동 연결 결과는 `--automatic`에 같은 실행의 `automatic.json`을 전달한다. 가져오기는 공식 목록 버전, 실행, 매물번호, 관측 payload를 검증한다. 동일 판정을 재적용해도 중복되지 않는다. 수동 판정은 자동 판정보다 우선하며, 다른 판정이 이미 DB에 있으면 묶음 전체가 거부된다.

## V2 테이블 정리

`0007_retire_mapping_helpers.sql`을 적용하기 전에 지역 범위 테이블에 쓰지 않는 목록 수집기를 배포한다. `legacy_observation_version`의 68,277개 이관 원본 이력과 FK를 `v2_archive`로 이동한다. 파생 지역 범위 보조 테이블 `v2.complex_area_scope`는 행을 `v2_archive`에 복제한 뒤 삭제한다. 매물 관측, 원문 payload, 국토부 스냅샷·원본 페이지·거래행은 계속 운영 스키마에서 보존한다. 이전 API가 사용하는 레거시 확정 매핑, 면적형 및 매물 단지 프로필은 호환에 사용한다.

## 재실행

`PGPASSWORD`를 설정하거나 로컬 `.env`의 `V2_DB_PASSWORD`를 사용한다. 저장소 루트에서 실행한다.

```sh
set -a
source .env
set +a
PGPASSWORD="$V2_DB_PASSWORD" python -m scripts.official_listings.official_listing_trial \
    --day 2026-11-22 --out artifacts/official-listing-review-20261122
python -m pytest -q tests/test_official_listing_match.py
```

실행기는 운영 매물 관측과 상세 원문을 읽기 전용으로 조회한다. 부동산원 기본정보·동정보, 법정동 코드, 건축물대장 검증 결과는 2026-11-22 보존 자료에서 읽는다. 단지명은 공시가격·건축물대장·도로명주소 기본정보를 사용한다. 부동산원 `getHistInfo` 응답은 이번 입력에 포함되지 않았다.

`summary.json`에서 전체 판정과 보류 사유, 공식 자료의 파일 해시를 확인할 수 있다. `decisions.json`에는 매물별 원문 참조, 주소·동·면적 근거와 공식 후보를 기록한다. 기존 1:1 감사 판정과의 일치 건수는 교차 확인 지표다. 전체 오연결률은 독립적으로 판정한 개별 매물 표본이 있어야 추정할 수 있다.
