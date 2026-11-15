"""Read-only KCR detail HTML investigation (no matching, requests, writes).

Uses only saved V2 detail payloads and latest completed full LIST membership.
Never treats a missing explicit ID as proof that a listing is not an apartment.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from ..db import connection

router = APIRouter(tags=["제주교차로 상세 HTML 비교"])

# The UI is a local development/operations tool. The Docker API binds 127.0.0.1.
ROOT = Path(__file__).resolve().parents[1] / "static" / "kcr-html-audit.html"

# Use the actual latest complete LIST *run*, not 19k historical records, as the
# investigation universe. Do not use LIST's missing apt IDs as evidence of
# a detail-parser defect: list cards normally have no apt_idx.
CURRENT_SQL = """
WITH latest AS (
  SELECT run_id, day FROM v2.daily_complete_list_run
  ORDER BY day DESC, run_id DESC LIMIT 1
)
SELECT x.day::text AS list_day,
       l.id AS listing_id, l.source_offer_id, l.source_complex_id,
       COALESCE(NULLIF(BTRIM(obs_p.raw_json->>'raw_title'), ''),
                NULLIF(BTRIM(latest_p.raw_json->>'raw_title'), ''), '') AS title,
       COALESCE(NULLIF(BTRIM(obs_p.raw_json->>'area_id'), ''),
                NULLIF(BTRIM(latest_p.raw_json->>'area_id'), ''), 'UNKNOWN') AS area_code,
       s.status, s.parsed_complex_id, s.attempt_count,
       s.last_http_status, s.last_attempt_at, s.next_retry_at,
       s.parser_version, s.source_payload_id AS detail_payload_id,
       (detail_p.raw_body IS NOT NULL) AS has_html,
       detail_p.sha256 AS detail_sha256, detail_p.fetched_at AS detail_fetched_at,
       length(detail_p.raw_body) AS detail_length
FROM latest x
JOIN v2.listing_observation o ON o.run_id=x.run_id
JOIN v2.listing l ON l.id=o.listing_id AND l.provider='KCR'
LEFT JOIN v2.source_payload obs_p ON obs_p.id=o.raw_payload_id
LEFT JOIN v2.source_payload latest_p ON latest_p.id=l.latest_payload_id
LEFT JOIN v2.listing_detail_fetch_state s ON s.listing_id=l.id
LEFT JOIN v2.source_payload detail_p ON detail_p.id=s.source_payload_id
ORDER BY l.source_offer_id DESC
"""

DETAIL_SQL = """
WITH latest AS (
  SELECT run_id FROM v2.daily_complete_list_run
  ORDER BY day DESC, run_id DESC LIMIT 1
)
SELECT l.source_offer_id, l.source_complex_id, s.status,
       s.parsed_complex_id, s.last_http_status, s.parser_version,
       s.last_attempt_at, d.raw_body, d.sha256, d.fetched_at AS detail_fetched_at
FROM latest x
JOIN v2.listing_observation o ON o.run_id=x.run_id
JOIN v2.listing l ON l.id=o.listing_id AND l.provider='KCR'
LEFT JOIN v2.listing_detail_fetch_state s ON s.listing_id=l.id
LEFT JOIN v2.source_payload d ON d.id=s.source_payload_id
WHERE l.source_offer_id=%s
LIMIT 1
"""

SIGNATURES = [
    ('input#aptIdx', '단지번호 숨김 필드'),
    ('input[name=aptIdx]', '단지번호 입력 필드'),
    ('input[name=apt_idx]', '단지번호 입력 필드(밑줄)'),
    ('[data-apt_idx]', '단지번호 data 속성'),
    ('a[href*=apt_info]', '단지정보 페이지 링크'),
    ('script aptIdx/apt_idx', '스크립트의 명시적 단지번호'),
    ('input#offer_idx', '매물번호 숨김 필드'),
    ('#imageViewerTitle', '상세정보 상단'),
    ('.brief_infosection .sd_info', '상세정보 영역'),
    ('.article.sd_info', '상세정보 영역(다른 형태)'),
    ('.saleinfo_wrap', '이전 상세정보 영역'),
    ('.dt_section', '상세 정보 항목'),
    ('.cof-mapview', '지도 영역'),
]

# This inspector is independent of collectors.kcr_parsers. It detects
# structural evidence, not the authoritative result of re-running that parser.
class StructuralInspector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hits: dict[str, list[dict]] = {key: [] for key, _ in SIGNATURES}
        self.counts = Counter()
        self.stack: list[tuple[str, set[str]]] = []
        self.script_depth = 0
        self.script_chunks: list[str] = []
        self.explicit_ids: set[str] = set()

    def hit(self, key: str, snippet: str, value: str | None = None):
        self.counts[key] += 1
        if len(self.hits[key]) < 3:
            self.hits[key].append({'snippet': snippet[:450], 'value': value})
        if key in {
            'input#aptIdx', 'input[name=aptIdx]', 'input[name=apt_idx]',
            '[data-apt_idx]', 'a[href*=apt_info]', 'script aptIdx/apt_idx',
        } and value and re.fullmatch(r'\d{5,15}', value):
            self.explicit_ids.add(value)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get('class') or '').split())
        node_id = attrs.get('id')
        raw = self.get_starttag_text() or ''
        ancestor_brief = any('brief_infosection' in cls for _tag, cls in self.stack)
        if tag == 'input':
            if node_id == 'aptIdx':
                self.hit('input#aptIdx', raw, attrs.get('value'))
            if attrs.get('name') == 'aptIdx':
                self.hit('input[name=aptIdx]', raw, attrs.get('value'))
            if attrs.get('name') == 'apt_idx':
                self.hit('input[name=apt_idx]', raw, attrs.get('value'))
            if node_id == 'offer_idx':
                self.hit('input#offer_idx', raw, attrs.get('value'))
        if attrs.get('data-apt_idx') or attrs.get('data-apt-idx'):
            self.hit('[data-apt_idx]', raw, attrs.get('data-apt_idx') or attrs.get('data-apt-idx'))
        if tag == 'a' and attrs.get('href'):
            try:
                params = parse_qs(urlsplit(attrs['href']).query)
                if 'apt_info' in params.get('type', []):
                    for value in params.get('apt_idx', []) or [None]:
                        self.hit('a[href*=apt_info]', raw, value)
            except ValueError:
                pass
        if node_id == 'imageViewerTitle':
            self.hit('#imageViewerTitle', raw)
        if 'sd_info' in classes and ancestor_brief:
            self.hit('.brief_infosection .sd_info', raw)
        if 'article' in classes and 'sd_info' in classes:
            self.hit('.article.sd_info', raw)
        if 'saleinfo_wrap' in classes:
            self.hit('.saleinfo_wrap', raw)
        if 'dt_section' in classes:
            self.hit('.dt_section', raw)
        if 'cof-mapview' in classes:
            self.hit('.cof-mapview', raw)
        if tag == 'script':
            self.script_depth += 1
        if tag not in {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}:
            self.stack.append((tag, classes))

    def handle_endtag(self, tag):
        if tag == 'script' and self.script_depth:
            self.script_depth -= 1
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.script_depth:
            for match in re.finditer(
                r'(?<![\w])(?:aptIdx|apt_idx)\s*[:=]\s*[\'\"]?(\d{5,15})[\'\"]?',
                data,
            ):
                start, end = match.span()
                self.hit('script aptIdx/apt_idx', data[max(0,start-65):min(len(data),end+75)], match.group(1))


def inspect_structure(html: str) -> dict:
    parser = StructuralInspector()
    try:
        parser.feed(html)
        parser.close()
        parse_error = None
    except Exception as exc:
        parse_error = f'{type(exc).__name__}: {exc}'
    return {
        'features': [{'key': key, 'label': label, 'count': parser.counts[key],
                      'examples': parser.hits[key]} for key, label in SIGNATURES],
        'candidate_ids': sorted(parser.explicit_ids),
        'inspector_error': parse_error,
        'notice': 'HTML 구조만 검사한 결과이며 실제 크롤러 파싱 성공·실패의 대체 판정이 아닙니다.',
    }


def _json(value):
    return JSONResponse(value, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/investigate/kcr-html', include_in_schema=False)
def investigation_page():
    if not ROOT.is_file():
        raise HTTPException(status_code=404, detail='조사 페이지 정적 파일이 없습니다')
    return FileResponse(ROOT, media_type='text/html', headers={
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'none'; base-uri 'none'; form-action 'none'",
    })


@router.get('/api/v2/kcr-html-audit/index')
def audit_index():
    try:
        with connection() as conn:
            rows = conn.execute(CURRENT_SQL).fetchall()
    except Exception as exc:
        raise HTTPException(status_code=503, detail='V2 상세 조사 자료를 읽을 수 없습니다') from exc
    if not rows:
        return _json({'list_day': None, 'current_offers': 0, 'missing_id': 0,
                      'untried': 0, 'cases': [], 'areas': [], 'status_counts': {}})
    cases = []
    by_area: dict[str, dict] = defaultdict(lambda: {'total': 0, 'missing': 0, 'fetched_without_complex': 0})
    count_status = Counter()
    for row in rows:
        row = dict(row)
        code = row['area_code']
        by_area[code]['total'] += 1
        if not row['source_complex_id']:
            by_area[code]['missing'] += 1
        count_status[row['status'] or 'NOT_ATTEMPTED'] += 1
        if row['status'] == 'FETCHED_WITHOUT_COMPLEX':
            by_area[code]['fetched_without_complex'] += 1
        if row['status'] is None:
            continue
        cases.append({
            'offer': row['source_offer_id'], 'title': row['title'],
            'area': code, 'status': row['status'],
            'complex_id': row['source_complex_id'], 'parsed_id': row['parsed_complex_id'],
            'has_html': row['has_html'], 'html_length': row['detail_length'],
            'attempt_count': row['attempt_count'], 'last_http_status': row['last_http_status'],
            'last_attempt_at': row['last_attempt_at'].isoformat() if row['last_attempt_at'] else None,
            'next_retry_at': row['next_retry_at'].isoformat() if row['next_retry_at'] else None,
            'parser_version': row['parser_version'],
            'detail_fetched_at': row['detail_fetched_at'].isoformat() if row['detail_fetched_at'] else None,
        })
    return _json({
        'list_day': str(rows[0]['list_day']),
        'current_offers': len(rows),
        'with_id': sum(bool(r['source_complex_id']) for r in rows),
        'missing_id': sum(not r['source_complex_id'] for r in rows),
        'untried': count_status['NOT_ATTEMPTED'],
        'status_counts': dict(count_status),
        'cases': cases,
        'areas': [{'code': code, **data} for code, data in sorted(by_area.items())],
        'note': '성공 비교군은 최신 목록 중 V2 상세 HTML이 보존된 매물만 포함합니다. HTML이 없는 사례는 구조 비교가 불가합니다.',
    })


@router.get('/api/v2/kcr-html-audit/offer/{offer_id}')
def audit_offer(offer_id: str):
    if not re.fullmatch(r'\d{5,15}', offer_id):
        raise HTTPException(status_code=400, detail='매물번호는 숫자 5~15자리여야 합니다')
    try:
        with connection() as conn:
            row = conn.execute(DETAIL_SQL, (offer_id,)).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail='상세 HTML을 읽을 수 없습니다') from exc
    if not row:
        raise HTTPException(status_code=404, detail='최근 완료 목록에서 해당 매물을 찾지 못했습니다')
    row = dict(row)
    html = row['raw_body'] or ''
    limit = 450_000  # prevent enormous HTML payloads from locking the browser
    scanned = html[:max(limit, 650_000)]
    return _json({
        'offer': offer_id, 'status': row['status'],
        'stored_complex_id': row['source_complex_id'],
        'parsed_complex_id': row['parsed_complex_id'],
        'http_status': row['last_http_status'], 'parser_version': row['parser_version'],
        'last_attempt_at': row['last_attempt_at'].isoformat() if row['last_attempt_at'] else None,
        'html_fetched_at': row['detail_fetched_at'].isoformat() if row['detail_fetched_at'] else None,
        'has_html': bool(html), 'sha256': row['sha256'],
        'raw_length': len(html), 'source_truncated': len(html) > limit,
        'html_source': html[:limit],
        'inspection': inspect_structure(scanned) if html else None,
        'source_url': f'https://land.jejukcr.com/offer/{offer_id}',
    })
