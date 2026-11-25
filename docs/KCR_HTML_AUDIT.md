# 제주교차로 상세 HTML 구조 비교 (V2 읽기 전용)

자동 상세 수집을 중단할 필요 없이 **현재 V2 DB의 원본 HTML을 비교**할 수 있는 조사 페이지.

- **URL**: `http://127.0.0.1:8001/investigate/kcr-html`
- 상세 HTML이 저장됐지만 단지번호를 파싱하지 못한 매물(`FETCHED_WITHOUT_COMPLEX`)을 우선 보여줍니다.
- 단지번호 추출에 성공했고 HTML이 저장된 매물을 비교군으로 선택할 수 있습니다. 기본적으로 같은 **수집 지역코드** 매물을 먼저 제안하며 동일 단지임을 뜻하지 않습니다.
- 원본 HTML의 `input#aptIdx`, 단지정보 링크(`type=apt_info`), `data-apt_idx`, `script` 내 명시적 번호, 매물번호, 상세영역 선택자 등의 개수를 나란히 보여줍니다.
- 원본 HTML을 코드로만 보여줍니다. **HTML 실행/렌더링 없이 안전한 텍스트**로 확인할 수 있습니다. 기본은 키워드 주변 부분, 체크하면 원문(최대 45만 자).
- 404/네트워크 오류도 목록에 표시하지만 HTML이 없으면 비교가 불가능하다고 표시합니다.
- `최신 완료 LIST`의 매물만 기준으로 합니다. 자동 수집에 따라 새로고침하면 결과가 달라집니다.
- V1, V2 DB, V2 자동 수집기를 **수정하지 않습니다**. 네트워크 요청도 사이트로 보내지 않습니다(원본 확인 링크를 사용자가 클릭할 때만 브라우저에서 이동).

## 적용하기

V2 프로젝트 (`/Users/.../jeju-property-v2`) 루트에서:

```sh
# 프로젝트 원본 보존을 위해 git 상태 확인 또는 복사본 확보 권장
unzip -o ~/Downloads/jeju-v2-html-compare-patch.zip -d .
python3 scripts/enable_kcr_html_audit.py

# API만 재빌드. DB와 크롤러 컨테이너 재시작 불필요
# 참고: 자동 상세 작업자를 띄운 경우에도 아래는 api 서비스만 재생성합니다.
docker compose -f docker-compose.yml -f docker-compose.collectors.yml build api
docker compose -f docker-compose.yml -f docker-compose.collectors.yml up -d --no-deps api
```

단순히 `docker compose up -d --no-deps api`가 이전 이미지의 API를 재사용한다면 다음을 한 번 추가로 실행합니다:

```sh
docker compose -f docker-compose.yml -f docker-compose.collectors.yml up -d --no-deps --force-recreate api
```

브라우저에서 **http://127.0.0.1:8001/investigate/kcr-html** 접속.

### API 점검

```sh
curl -fsS http://127.0.0.1:8001/api/v2/kcr-html-audit/index | python3 -m json.tool | head -50
curl -fsS http://127.0.0.1:8001/api/v2/kcr-html-audit/offer/79407670 | python3 -m json.tool | head -70
```

## 데이터의 의미

- `상세 미시도`는 크롤러 파싱 오류가 아니라 수집 대기 상태입니다.
- `FETCHED_WITHOUT_COMPLEX`는 **저장된 HTML에서 해당 시점의 파서가 명시적 단지번호를 확보하지 못했다**는 뜻입니다. 동일 단지 확인 실패나 원천 사이트에 번호가 없다는 확정판정이 아닙니다.
- 상단의 성공 HTML 비교군은 신규 상세 수집 파이프라인에 의해 **원본 HTML이 남아 있는 매물**만 사용합니다. 기존 이관 데이터에 단지번호가 있더라도 상세 HTML이 없으면 비교군으로 노출하지 않습니다.
- 현재 페이지는 운영 수집기를 재실행하거나 매핑을 수행하지 않습니다. 원인 조사 후 호가–실거래 비교로 넘어갈 수 있도록 수집 결함만 좁히는 도구입니다.

## 안전성

- 읽기 전용 V2 DB 세션(`backend/app/db.py`의 `SET TRANSACTION READ ONLY`)만 사용합니다.
- HTTP 호출로 외부 사이트를 크롤링하지 않으며 기존 백그라운드 작업자 실행에 관여하지 않습니다.
- 기존 `main.py`를 자동 변경하기 전에 `.before_kcr_html_audit` 백업을 남기고, 중복 등록하지 않습니다.
- 원본 HTML에는 연락처나 민감한 내용이 포함될 수 있습니다. Docker 구성처럼 API 포트를 `127.0.0.1:8001`에만 바인딩하고 외부에 공개하지 마세요.
- 원본 HTML은 텍스트로만 표출하고 다운로드 없이 비교만 합니다. 원본의 앞부분 45만 자를 표시하고, 구조 분석은 첫 65만 자까지 수행합니다.

## 테스트

```sh
python3 -m pytest -q backend/tests/test_kcr_html_audit.py
```

추가 마이그레이션, V1 수정, 다른 패키지 설치가 필요 없습니다.
