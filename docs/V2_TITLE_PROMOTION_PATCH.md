# 제주교차로 목록 제목 광고 표시 분리 — V2 최소 수정

기존 V1 크롤러나 데이터베이스는 수정하지 않습니다. 이 패키지는 V2 크롤러의 단일 파서 파일을 업데이트하고 새 회귀 테스트를 추가합니다.

## 변경점
- `그린` 표시를 기존과 동일하게 구조적으로 분리합니다.
- `M우대` 표시가 전용 아이콘/광고 마크업이거나 제목 맨 앞의 별도 토큰인 경우 광고 표시로 분리합니다.
- 실제 제목 `raw_title`, 원본 화면 문자열 `source_title_text`, 광고 표시 목록 `promotion_badges`, 원본 HTML `raw_html`을 구분합니다.
- 제목에 포함된 `그린파크`, `M우대아파트`, `삼화부영 M우대동` 등의 문자열은 훼손하지 않습니다.
- 단지번호 파싱·저장과 관계없는 작은 패치입니다.

## 설치 (V2 프로젝트 루트)
```bash
cp collectors/kcr_parsers.py collectors/kcr_parsers.py.bak
unzip -o ~/Downloads/jeju-v2-title-promotion-fix.zip -d .
python -m pytest -q tests/test_title_promotions.py
```

## DB에 쓰지 않는 확인
```bash
docker compose -f docker-compose.yml -f docker-compose.collectors.yml build v2-collector
# 아래 명령은 현재 공개 페이지의 구조를 검증할 수 있는 작은 표본입니다.
docker compose -f docker-compose.yml -f docker-compose.collectors.yml run -T --rm v2-collector python - <<'PY'
import requests
from collectors.kcr_crawling import fetch_listings
items, errors, _, _ = fetch_listings(session=requests.Session(),areas=('017',),max_pages=1,delay=0)
for x in items[:12]:
    print(x['source_offer_id'],x['source_title_text'],'=>',x['raw_title'],x['promotion_badges'])
print(errors)
PY
```

## 제한
현재 사이트의 `M우대` HTML 원본 구조는 아직 직접 확보하지 못했습니다. 실제 HTML 구조가 다른 경우 저장된 `raw_html`이나 브라우저의 해당 카드 HTML을 기준으로 선택자를 조정해야 합니다. 원본 자료는 수정하지 않습니다.
