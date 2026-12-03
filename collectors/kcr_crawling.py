"""V2-only Jeju Kyocharo LIST collector.

No old DB imports, no Identity Calculator, no implicit scheduled execution.
A complete daily observation requires all original 33 area scopes to succeed.
"""
from __future__ import annotations

import argparse
import json
import random
import time
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from .kcr_parsers import parse_listing_card
from .v2_store import (create_list_run, db_connect, finish_list_run,
                       insert_list_item, require_write_permission, ListCollectionGuard,
                       ListCollectionBusy, ListCollectionLockLost)

AREAID2_CODES = (
    '000','001','003','004','005','008','009','012','013','014','016',
    '017','020','021','023','024','028','031','032','035','036','037',
    '040','041','042','045','047','048','052','054','055','057','058',
)
URL = 'https://mland.jejukcr.com/offer/'
HEADERS = {'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}


def log(message):
    """Print progress promptly; useful in `docker compose run` and `docker logs`."""
    stamp = datetime.now(timezone.utc).strftime('%H:%M:%S UTC')
    print(f'[{stamp}] [KCR 목록] {message}', flush=True)


def fetch_listings(*, session=None, areas=AREAID2_CODES, max_pages=None, delay=2.0, guard=None):
    """HTTP+parser only; never touches a database. Bounded retry per page."""
    session = session or requests.Session()
    items = []
    errors = {'parse_errors':0,'request_errors':0,'area_results':{}}
    started = datetime.now(timezone.utc)
    log(f'수집 시작: 지역 {len(areas)}개, max_pages={max_pages or "전체"}, delay={delay}s')
    for index, area in enumerate(areas, start=1):
        log(f'지역 {index}/{len(areas)} 시작: areaid2={area}')
        result = {'pages':0,'rows':0,'ended_with_nodata':False,'errors':0}
        errors['area_results'][area] = result
        page = 1
        while True:
            if max_pages is not None and page > max_pages:
                break  # intentionally incomplete, never mark as COMPLETE
            params = {
                'cateid_group':'0000','trade':'1','areaid':'001503',
                'areaid2':area,'cateid':'','page':page,
            }
            response = None
            for attempt in range(2):
                try:
                    if guard is not None:
                        guard.check()
                    response = session.get(URL,params=params,headers=HEADERS,timeout=15)
                    if guard is not None:
                        guard.check()
                    response.raise_for_status()
                    break
                except requests.RequestException as exc:
                    log(f'요청 오류: 지역={area} 페이지={page} 시도={attempt + 1}/2 원인={type(exc).__name__}: {exc}')
                    if attempt == 0:
                        time.sleep(2)
                    else:
                        errors['request_errors'] += 1
                        result['errors'] += 1
            if response is None or not response.ok:
                log(f'지역={area} 페이지={page} 요청 실패로 지역 중단')
                break
            soup = BeautifulSoup(response.text,'html.parser')
            if soup.select_one('li.nodata'):
                result['pages'] += 1
                result['ended_with_nodata'] = True
                log(f'지역={area} 정상 종료: 빈 목록 페이지={page}, 총 {result["rows"]}건')
                break
            cards = soup.select('li.mark-highlight-box')
            if not cards:
                # Could be a login redirect, bot challenge or selector change.
                result['errors'] += 1
                errors['parse_errors'] += 1
                log(f'지역={area} 페이지={page} 카드가 없음: 화면 구조·차단 여부 확인 필요')
                break
            result['pages'] += 1
            previous_errors = result['errors']
            for card in cards:
                try:
                    parsed = parse_listing_card(card,area)
                    if parsed['complex_id_conflict']:
                        raise ValueError('multiple conflicting complex IDs in one card')
                    items.append(parsed)
                    result['rows'] += 1
                except (ValueError,TypeError,KeyError):
                    errors['parse_errors'] += 1
                    result['errors'] += 1
            log(f'지역={area} 페이지={page}: 카드 {len(cards)}건, 지역 누적 {result["rows"]}건, 전체 누적 {len(items)}건, 새 오류 {result["errors"] - previous_errors}건')
            page += 1
            if delay:
                time.sleep(delay + random.uniform(0, min(delay,0.8)))
        log(f'지역 {index}/{len(areas)} 완료: 매물 {result["rows"]}건, 종료확인={result["ended_with_nodata"]}, 오류={result["errors"]}')
    log(f'목록 수집 종료: 총 {len(items)}건 / 파싱오류 {errors["parse_errors"]} / 요청오류 {errors["request_errors"]}')
    return items, errors, started, datetime.now(timezone.utc)


def persist_list(items, context, started, finished, areas, *, run_key=None, run_id=None, guard=None):
    require_write_permission()
    key = run_key or f'kcr-v2-list-{started.strftime("%Y%m%dT%H%M%S")}-{uuid.uuid4().hex[:12]}'
    # A RUNNING row is retained if the transaction below fails. Never report
    # an interrupted data write as a completed crawl.
    log(f'DB 저장 시작: 수집 항목 {len(items)}건 (커밋 전까지 확정 아님)')
    with db_connect() as conn:
        if run_id is None:
            if args.scheduled_day:
                local_day = started_at.astimezone(ZoneInfo('Asia/Seoul')).date()
                if local_day != args.scheduled_day:
                    raise ValueError('Scheduled day differs from current KST day')
                existing = guard.conn.execute("""
                    SELECT r.id FROM v2.crawl_run r JOIN v2.daily_complete_list_run d ON d.run_id=r.id
                    WHERE d.day=%s AND r.legacy_batch_id IS NULL AND
                        (r.http_started_at AT TIME ZONE 'Asia/Seoul')::time >= time '21:00'
                        AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
                """, (local_day,)).fetchone()
                if existing:
                    return {'write_result': {'status':'COMPLETED','run_id':existing['id'],'reused':True}}
            run_id = create_list_run(conn, key, started, areas)
            conn.commit()
        try:
            for count, item in enumerate(items, start=1):
                insert_list_item(conn, run_id, item, finished)
                if count % 500 == 0 or count == len(items):
                    log(f'DB 저장 진행: {count}/{len(items)}건 처리 (아직 커밋 전)')
            status, row_count = finish_list_run(
                conn,run_id,started_at=started,finished_at=finished,
                items=items,context=context,areas=areas,
            )
            if guard is not None:
                guard.check()
            conn.commit()
            log(f'DB 커밋 완료: run_id={run_id}, 상태={status}, 관측행={row_count}')
        except Exception as exc:
            log(f'DB 저장 실패: {type(exc).__name__}: {exc}')
            conn.rollback()
            conn.execute(
                "UPDATE v2.crawl_run SET status='FAILED',error_count=error_count+1,finished_at=now(),notes=%s WHERE id=%s",
                ('V2 저장 실패 - 상세 원인은 실행 로그를 확인',run_id),
            )
            conn.commit()
            raise
    return {'run_id':run_id,'run_key':key,'status':status,
            'stored_memberships':row_count,'fetched_rows':len(items)}


def main(argv=None):
    parser=argparse.ArgumentParser(description='제주시 제주교차로 목록 크롤러 (V2 전용)')
    parser.add_argument('--areas',nargs='*',default=list(AREAID2_CODES),choices=AREAID2_CODES)
    parser.add_argument('--max-pages',type=int,default=None)
    parser.add_argument('--delay',type=float,default=2.0)
    parser.add_argument('--apply',action='store_true',help='명시적으로 V2 DB에 기록')
    parser.add_argument('--run-key',help='운영 재시도 식별번호; 중복 실행 거절')
    parser.add_argument('--scheduled-day', type=date.fromisoformat)
    args=parser.parse_args(argv)
    if args.max_pages is not None and args.max_pages < 1:
        parser.error('--max-pages must be >= 1')
    if args.apply:
        require_write_permission()  # fail BEFORE making external requests
    def collect(guard=None):
        import uuid
        started_at = datetime.now(timezone.utc)
        key = args.run_key or f'kcr-v2-list-{started_at.strftime("%Y%m%dT%H%M%S")}-{uuid.uuid4().hex[:12]}'
        run_id = None
        if args.apply:
            guard.check()
            if args.scheduled_day:
                local_day = started_at.astimezone(ZoneInfo('Asia/Seoul')).date()
                if local_day != args.scheduled_day:
                    raise ValueError('Scheduled day differs from current KST day')
                existing = guard.conn.execute("""
                    SELECT r.id FROM v2.crawl_run r JOIN v2.daily_complete_list_run d ON d.run_id=r.id
                    WHERE d.day=%s AND r.legacy_batch_id IS NULL AND
                        (r.http_started_at AT TIME ZONE 'Asia/Seoul')::time >= time '21:00'
                        AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count'='0'
                """, (local_day,)).fetchone()
                if existing:
                    return {'write_result': {'status':'COMPLETED','run_id':existing['id'],'reused':True}}
            run_id = create_list_run(guard.conn, key, started_at, tuple(args.areas))
            guard.conn.commit()
        try:
            return collect_run(guard, run_id, key)
        except Exception:
            if run_id is not None:
                try:
                    with db_connect() as conn:
                        conn.execute("UPDATE v2.crawl_run SET status='FAILED',error_count=error_count+1,finished_at=now(),notes=%s WHERE id=%s AND status='RUNNING'",
                                     ('목록 실행 실패: 로그 확인', run_id))
                        conn.commit()
                except Exception:
                    log('실패 상태 기록 불가: DB 연결 확인 필요')
            raise

    def collect_run(guard, run_id, key):
        items, context, started, finished = fetch_listings(
            areas=tuple(args.areas), max_pages=args.max_pages, delay=args.delay, guard=guard,
        )
        summary = {
            'fetched_rows': len(items), 'distinct_offers': len({x['source_offer_id'] for x in items}),
            'missing_explicit_complex_ids': sum(not x['kcr_apt_idx'] for x in items),
            'context': context, 'mode': 'APPLY' if args.apply else 'DRY_RUN',
        }
        if args.apply:
            guard.check()
            summary['write_result'] = persist_list(items, context, started, finished,
                                                   tuple(args.areas), run_key=key, run_id=run_id, guard=guard)
        return summary
    import os
    try:
        # Dry runs also contact the source and must not bypass the lock.
        with ListCollectionGuard(os.environ.get('V2_LIST_LOCK_FILE')) as guard:
            summary = collect(guard)
    except ListCollectionBusy:
        log('목록 잠금 획득 실패: 이미 실행 중인 작업이 있어 수집을 건너뜀')
        raise
    except ListCollectionLockLost:
        log('목록 잠금 연결 유실: 수집 실패, 이후 원천 요청 및 저장 중단')
        raise
    print(json.dumps(summary,ensure_ascii=False,indent=2,default=str))
    return summary


if __name__=='__main__':
    import sys
    result = main()
    if result.get('write_result', {}).get('status', 'COMPLETED') != 'COMPLETED':
        sys.exit(1)
