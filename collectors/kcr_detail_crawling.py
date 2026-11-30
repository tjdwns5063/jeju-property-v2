"""V2-only detail collector: HTML and identity extraction statuses are independent.

No V1 'is_detail_crawled = TRUE' ever written. No boolean success on 404.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

from .detail_area import detail_area_evidence, store_detail_area
from .kcr_parsers import PARSER_VERSION, parse_kcr_detail_metadata, parse_listing_match_fields
from .v2_store import (db_connect, require_write_permission, store_payload,
                       touch_detail_state)

DETAIL_HOST = 'https://land.jejukcr.com'
HEADERS = {'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}


def analyze_detail_html(html, offer_id):
    soup = BeautifulSoup(html or '','html.parser')
    # Do not mistake a login page, 200 bot-block or empty shell for a detail.
    valid = bool(soup.select('#imageViewerTitle, .brief_infosection .sd_info, '
                             '.article.sd_info, .saleinfo_wrap'))
    metadata = parse_kcr_detail_metadata(html,offer_id)
    if metadata['complex_id_conflict'] or metadata['offer_id_conflict']:
        status = 'IDENTITY_CONFLICT'
    elif not valid:
        status = 'NO_DETAIL_MARKUP'
    elif metadata['kcr_apt_idx']:
        status = 'FETCHED_WITH_COMPLEX'
    else:
        status = 'FETCHED_WITHOUT_COMPLEX'
    return status,metadata


def fetch_detail(session, offer_id):
    url=f'{DETAIL_HOST}/offer/{offer_id}'
    headers=dict(HEADERS)
    headers['Referer'] = f'{DETAIL_HOST}/offer/?cateid_group=0000&trade=1&areaid=001503&s_key={offer_id}'
    try:
        response=session.get(url,timeout=15,headers=headers)
        if response.status_code==404:
            return {'status':'HTTP_404','http_status':404,'html':None,'metadata':None}
        response.raise_for_status()
    except requests.HTTPError as ex:
        return {'status':'HTTP_ERROR','http_status':getattr(ex.response,'status_code',None),
                'html':None,'metadata':None,'error':str(ex)}
    except requests.RequestException as ex:
        return {'status':'NETWORK_ERROR','http_status':None,
                'html':None,'metadata':None,'error':str(ex)}
    status,metadata=analyze_detail_html(response.text,offer_id)
    return {'status':status,'http_status':response.status_code,
            'html':response.text,'metadata':metadata}


def select_targets(limit):
    # Prioritize offers seen on the last COMPLETE LIST day. Avoid historic stale
    # rows and do not flood the remote site with all 6,339 at once.
    with db_connect() as conn:
        rows=conn.execute("""
            WITH latest AS (SELECT run_id FROM v2.daily_complete_list_run ORDER BY day DESC LIMIT 1)
            SELECT l.id AS listing_id,l.source_offer_id
            FROM v2.listing l
            JOIN v2.listing_price_area o ON o.listing_id=l.id
            JOIN latest x ON x.run_id=o.run_id
            LEFT JOIN v2.listing_detail_fetch_state s ON s.listing_id=l.id
            WHERE l.provider='KCR'
              AND (l.source_complex_id IS NULL OR l.source_area_id IS NULL
                   OR o.effective_area_status IN ('CARD_AREA_CONFLICT','DETAIL_AREA_CONFLICT'))
              AND (s.listing_id IS NULL OR (s.next_retry_at IS NOT NULL AND s.next_retry_at<=now()))
            -- Prefer never-tried, newly discovered offers.  Sorting numeric
            -- offer IDs ASC repeatedly selected legacy-era low IDs first.
            ORDER BY (o.trade_type='매매' AND o.price_amount_krw>0
                      AND o.effective_area_status<>'VERIFIED') DESC,
                     (l.source_complex_id IS NULL) DESC,
                     (s.listing_id IS NULL) DESC,
                     l.first_seen_at DESC NULLS LAST,
                     l.source_offer_id DESC,
                     s.last_attempt_at NULLS FIRST
            LIMIT %s
        """,(limit,)).fetchall()
        conn.commit()
    return rows


def apply_detail(offer_id,result):
    require_write_permission()
    status=result['status']
    now=datetime.now(timezone.utc)
    retry={
      'FETCHED_WITH_COMPLEX':now+timedelta(days=30),
      'FETCHED_WITHOUT_COMPLEX':now+timedelta(days=7),
      'IDENTITY_CONFLICT':now+timedelta(days=30),
      'NO_DETAIL_MARKUP':now+timedelta(days=1),
      'HTTP_404':now+timedelta(days=7),
      'HTTP_ERROR':now+timedelta(hours=3),
      'NETWORK_ERROR':now+timedelta(hours=3),
    }[status]
    metadata=result.get('metadata') or {}
    match_fields = (parse_listing_match_fields(result['html'])
                    if status in ('FETCHED_WITH_COMPLEX', 'FETCHED_WITHOUT_COMPLEX') else {})
    with db_connect() as conn:
        l=conn.execute("""SELECT id,source_complex_id,source_area_id FROM v2.listing
                            WHERE provider='KCR' AND source_offer_id=%s FOR UPDATE""",(offer_id,)).fetchone()
        if not l:
            raise ValueError(f'V2에 없는 매물번호: {offer_id}')
        new_complex=metadata.get('kcr_apt_idx')
        if new_complex and l['source_complex_id'] and l['source_complex_id'] != new_complex:
            status='IDENTITY_CONFLICT'
        payload_id=None
        if result.get('html') is not None:
            payload_id=store_payload(
                conn, raw_body=result['html'],
                raw_json={'kcr_offer_idx':offer_id,'kcr_apt_idx':metadata.get('kcr_apt_idx'),
                          'kcr_area_id':metadata.get('kcr_area_id'),
                          'identity_evidence':metadata.get('complex_id_evidence') or [],
                          'identity_conflict':metadata.get('complex_id_conflict',False),
                          'listing_match_fields':match_fields,
                          'detail_fetch_status':status},
                source_uri=f'{DETAIL_HOST}/offer/{offer_id}',fetched_at=now,
            )
            area = detail_area_evidence(result['html'], offer_id, {
                'kcr_apt_idx': new_complex, 'detail_fetch_status': status,
            })
            store_detail_area(conn, l['id'], payload_id, area)
        if status=='FETCHED_WITH_COMPLEX':
            # Keep an explicitly selected ID only if the detail does not contradict it.
            selected_type = metadata.get('kcr_area_id')
            if area['status'] == 'DETAIL_AREA_CONFLICT' or (
                    area['exclusive_m2'] is not None and area['source_area_id'] != selected_type):
                selected_type = None
            conn.execute("""UPDATE v2.listing SET
                  source_complex_id=COALESCE(source_complex_id,%s),
                  source_area_id=COALESCE(source_area_id,%s)
                WHERE id=%s""",(new_complex,selected_type,l['id']))
        # A valid fetched HTML without an apt ID is still an HTTP success, but
        # NEVER a successful identity check. Preserve full HTML for replay.
        touch_detail_state(conn,l['id'],status=status,
            http_status=result.get('http_status'), source_payload_id=payload_id,
            parsed_complex_id=new_complex,
            error=result.get('error') or ('conflicting source complex IDs' if status=='IDENTITY_CONFLICT' else None),
            retry_after=retry,
            success=status.startswith('FETCHED_'),
        )
        conn.commit()
    return status


def main(argv=None):
    p=argparse.ArgumentParser(description='제주교차로 상세 수집 (V2 전용)')
    p.add_argument('--offers',nargs='*',default=None,help='직접 확인할 매물번호 목록')
    p.add_argument('--limit',type=int,default=20)
    p.add_argument('--delay',type=float,default=3.0)
    p.add_argument('--apply',action='store_true')
    args=p.parse_args(argv)
    if args.limit<1 or args.limit>100:
        p.error('--limit 1~100')
    if args.apply:
        require_write_permission()
    offers=args.offers if args.offers is not None else [r['source_offer_id'] for r in select_targets(args.limit)]
    if any(not re.fullmatch(r'\d{5,15}',str(x)) for x in offers):
        p.error('매물번호는 숫자만 허용')
    session=requests.Session()
    results=[]
    for idx,offer in enumerate(offers):
        info=fetch_detail(session,offer)
        row={'offer':offer,'status':info['status'], 'http_status':info.get('http_status'),
             'kcr_apt_idx':(info.get('metadata') or {}).get('kcr_apt_idx')}
        if args.apply:
            row['saved_status']=apply_detail(offer,info)
        results.append(row)
        if idx < len(offers)-1 and args.delay:
            time.sleep(args.delay)
    print(json.dumps({'mode':'APPLY' if args.apply else 'DRY_RUN',
                      'results':results},ensure_ascii=False,indent=2))
    return results


if __name__=='__main__':
    main()
