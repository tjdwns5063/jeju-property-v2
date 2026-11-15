"""Sequential, restartable V2 detail collector worker.

A cycle processes at most 100 eligible offers, commits each detail separately,
then sleeps. No legacy database or service is touched.
"""
from __future__ import annotations

import argparse
import json
import signal
import threading
from collections import Counter
from datetime import datetime, timezone

import requests

from .kcr_detail_crawling import apply_detail, fetch_detail, select_targets
from .v2_store import db_connect, require_write_permission

# PostgreSQL session-level advisory lock; protects concurrent *worker* replicas.
# Do not run the one-off collector manually at the same time as this worker.
LOCK_KEYS = (172903, 291106)
STOP = threading.Event()


def log(message: str) -> None:
    print(f'[{datetime.now(timezone.utc).isoformat(timespec="seconds")}] '
          f'[KCR 상세 자동수집] {message}', flush=True)


def run_cycle(*, limit: int = 100, delay: float = 3.0) -> dict:
    require_write_permission()
    with db_connect() as lock_connection:
        row = lock_connection.execute(
            'SELECT pg_try_advisory_lock(%s,%s) AS acquired', LOCK_KEYS
        ).fetchone()
        lock_connection.commit()
        if not row['acquired']:
            log('다른 상세 자동수집 작업자가 실행 중이므로 이번 회차 건너뜀')
            return {'skipped_due_to_lock': True, 'selected': 0}

        try:
            targets = select_targets(limit)
            counts = Counter()
            failed_writes = 0
            completed = 0
            log(f'회차 시작: 대상 {len(targets)}건 / 최대 {limit}건')
            if not targets:
                log('현재 목록에서 재시도 가능한 대상이 없음')
            session = requests.Session()
            try:
                for i, target in enumerate(targets, start=1):
                    if STOP.is_set():
                        log('종료 신호 감지: 다음 매물 수집 전 정지')
                        break
                    offer = target['source_offer_id']
                    try:
                        fetched = fetch_detail(session, offer)
                        status = apply_detail(offer, fetched)
                        counts[status] += 1
                        completed += 1
                        log(f'진행 {i}/{len(targets)} 매물={offer} 상태={status} '
                            f'단지번호={(fetched.get("metadata") or {}).get("kcr_apt_idx") or "없음"}')
                    except Exception as exc:
                        # Unhandled HTTP/SQL parser errors are NOT silently recorded
                        # as success. This row stays eligible for later review.
                        failed_writes += 1
                        log(f'실패 {i}/{len(targets)} 매물={offer}: '
                            f'{type(exc).__name__}: {exc}')
                    if i < len(targets):
                        STOP.wait(delay)
            finally:
                session.close()
            report = {
                'selected': len(targets),
                'completed': completed,
                'failed_or_unrecorded': failed_writes,
                'by_status': dict(counts),
                'stopped_early': STOP.is_set(),
            }
            log(f'회차 종료: {json.dumps(report, ensure_ascii=False)}')
            return report
        finally:
            try:
                lock_connection.execute('SELECT pg_advisory_unlock(%s,%s)', LOCK_KEYS)
                lock_connection.commit()
            except Exception as exc:
                log(f'잠금 해제 통신 오류(연결 종료 시 자동 해제): {exc}')


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description='V2 상세 단지번호 자동 보강')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--delay', type=float, default=3.0)
    parser.add_argument('--interval-seconds', type=int, default=3600,
                        help='한 회차 종료 후 다음 회차까지 대기(초)')
    parser.add_argument('--once', action='store_true', help='1회만 실행한 뒤 종료')
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be 1..100')
    if args.delay < 2.0:
        parser.error('--delay must be >= 2 seconds')
    if args.interval_seconds < 900:
        parser.error('--interval-seconds must be >= 900')
    require_write_permission()  # fail before worker starts

    def stop(_signum, _frame):
        STOP.set()
        log('종료 신호 수신: 처리 중인 매물 저장 후 종료')

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
    log(f'시작: 매회 최대 {args.limit}건, 수집 간격 {args.delay}초, '
        f'회차 간격 {args.interval_seconds}초')
    while not STOP.is_set():
        try:
            run_cycle(limit=args.limit, delay=args.delay)
        except Exception as exc:
            log(f'회차 수준 오류(다음 회차 재시도): {type(exc).__name__}: {exc}')
        if args.once:
            break
        if not STOP.is_set():
            log(f'다음 회차까지 {args.interval_seconds}초 대기')
            STOP.wait(args.interval_seconds)
    log('종료')


if __name__ == '__main__':
    main()
