"""Read-only diagnostic for KCR details on the latest complete list day."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone

from .kcr_detail_crawling import analyze_detail_html
from .v2_store import db_connect

CURRENT = """
WITH latest AS (
    SELECT run_id, day FROM v2.daily_complete_list_run
    ORDER BY day DESC, run_id DESC LIMIT 1
), current AS (
    SELECT l.id, l.source_offer_id, l.source_complex_id, l.source_area_id,
           o.raw_payload_id,
           s.status, s.attempt_count, s.last_attempt_at, s.next_retry_at,
           s.last_http_status, s.source_payload_id,
           p.raw_json->>'raw_title' AS raw_title,
           p.raw_json->>'area_id' AS area_id,
           x.day
    FROM latest x
    JOIN v2.listing_observation o ON o.run_id=x.run_id
    JOIN v2.listing l ON l.id=o.listing_id AND l.provider='KCR'
    LEFT JOIN v2.listing_detail_fetch_state s ON s.listing_id=l.id
    LEFT JOIN v2.source_payload p ON p.id=o.raw_payload_id
)
"""


def missing_reason(row: dict) -> str:
    if row['source_complex_id']:
        return '단지번호 확보됨'
    status = row['status']
    if status is None:
        return '상세 미시도'
    return {
        'FETCHED_WITH_COMPLEX': '상세는 성공했지만 매물 단지번호 미반영(불일치 조사)',
        'FETCHED_WITHOUT_COMPLEX': '상세 HTML은 있으나 명시적 단지번호 미추출',
        'NO_DETAIL_MARKUP': '상세 HTML 구조 인식 실패',
        'HTTP_404': '현재 상세 주소에서 404',
        'HTTP_ERROR': 'HTTP 오류(404 제외)',
        'NETWORK_ERROR': '네트워크 오류',
        'IDENTITY_CONFLICT': '단지번호 충돌',
    }.get(status, f'알 수 없는 수집 상태: {status}')


def inspect_saved_html(raw_body, offer):
    if not raw_body:
        return {'available': False, 'reparse_status': None, 'reparse_apt_idx': None,
                'evidence': [], 'classification': '보존된 상세 HTML 없음'}
    status, metadata = analyze_detail_html(raw_body, offer)
    evidence = metadata.get('complex_id_evidence') or []
    if status == 'FETCHED_WITH_COMPLEX':
        classification = '현재 파서로 단지번호 추출 가능: 재파싱/반영 후보'
    elif status == 'IDENTITY_CONFLICT':
        classification = 'HTML 내부 단지번호 또는 매물번호 충돌'
    elif status == 'NO_DETAIL_MARKUP':
        classification = '현재 파서의 상세 구조 선택자에 맞지 않음'
    elif status == 'FETCHED_WITHOUT_COMPLEX':
        classification = '현재 파서 기준 명시적 단지번호 없음: 매물 유형/HTML 직접 확인'
    else:
        classification = '기타: 직접 확인'
    return {'available': True, 'reparse_status': status,
            'reparse_apt_idx': metadata.get('kcr_apt_idx'),
            'evidence': evidence[:6], 'classification': classification}


def main(argv=None):
    p=argparse.ArgumentParser(description='최신 완료 목록 매물 단지번호 누락 원인 분석 (읽기 전용)')
    p.add_argument('--samples', type=int, default=15)
    p.add_argument('--area', help='선택: 지역코드 areaid2 (예: 017)')
    args=p.parse_args(argv)
    if not 0 <= args.samples <= 50:
        p.error('--samples must be 0..50')
    if args.area is not None and (len(args.area)!=3 or not args.area.isdigit()):
        p.error('--area must be a 3-digit string (e.g. 017)')
    where = ' WHERE area_id=%s' if args.area else ''
    params = (args.area,) if args.area else ()

    with db_connect() as conn:
        rows=conn.execute(CURRENT + 'SELECT * FROM current'+ where, params).fetchall()
        days=sorted({str(r['day']) for r in rows})
        counts=Counter(missing_reason(r) for r in rows)
        # Location-based category is based on the list card that was stored for
        # the observation, not a parcel/geocoded address.
        areas={}
        for row in rows:
            area=row['area_id'] or '(원본 지역코드 없음)'
            tally=areas.setdefault(area, {'total':0,'with_complex':0,'missing':0})
            tally['total']+=1
            if row['source_complex_id']:
                tally['with_complex']+=1
            else:
                tally['missing']+=1
        missing=[row for row in rows if not row['source_complex_id']]
        # Surface all statuses, including the older failed pages, without
        # mistaking never-tried properties for confirmed failure.
        by_status={}
        for item in missing:
            if item['status']:
                by_status.setdefault(item['status'],[]).append(item)
        for group in by_status.values():
            group.sort(key=lambda r: r['last_attempt_at'] or datetime.min.replace(tzinfo=timezone.utc),
                       reverse=True)
        # Alternate categories so 20 samples don't all come from the 50
        # older no-ID successes.
        sample_rows=[]
        categories=sorted(by_status)
        while categories and len(sample_rows)<args.samples:
            for category in categories[:]:
                group=by_status[category]
                if group and len(sample_rows)<args.samples:
                    sample_rows.append(group.pop(0))
                if not group:
                    categories.remove(category)
        samples=[]
        for row in sample_rows:
            payload = (conn.execute('SELECT raw_body, sha256 FROM v2.source_payload WHERE id=%s',
                                    (row['source_payload_id'],)).fetchone()
                       if row['source_payload_id'] else None)
            sample={
                'offer':row['source_offer_id'],
                'title':row['raw_title'], 'area_id':row['area_id'],
                'status':row['status'], 'reason':missing_reason(row),
                'attempt_count':row['attempt_count'],
                'http_status':row['last_http_status'],
                'last_attempt_at':row['last_attempt_at'],
                'next_retry_at':row['next_retry_at'],
                'detail_html_sha256':payload['sha256'] if payload else None,
                'saved_html_inspection':inspect_saved_html(payload['raw_body'] if payload else None,
                                                          row['source_offer_id']),
                'source_url':f'https://land.jejukcr.com/offer/{row["source_offer_id"]}',
            }
            samples.append(sample)
    result={
        'generated_at':datetime.now(timezone.utc).isoformat(),
        'scope':'latest completed full KCR LIST day' + (f', areaid2={args.area}' if args.area else ''),
        'list_day':days[0] if days else None,
        'current_offers':len(rows),
        'explicit_complex_id_on_listing':sum(bool(r['source_complex_id']) for r in rows),
        'missing_explicit_id':len(missing),
        'missing_breakdown':dict(sorted((k,v) for k,v in counts.items() if k!='단지번호 확보됨')),
        'by_list_area_id':dict(sorted(areas.items())),
        'failed_or_missing_samples':samples,
        'important_note':('상세 미시도는 실패가 아님. 명시적 단지번호 누락도 아파트 여부나 '
                          '연결 실패 원인 확정이 아님. HTML 재파싱 결과는 읽기 전용이며 DB 수정 없음.'),
    }
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))
    return result


if __name__=='__main__':
    main()
