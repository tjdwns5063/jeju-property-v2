"""Run independent recent-month MOLIT refreshes using the durable collector."""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

from . import molit_transactions as molit
from .v2_store import ListCollectionGuard, ListCollectionLockLost, db_connect, require_write_permission

MIN_FREE_BYTES = 1024 ** 3


class RefreshGuard(ListCollectionGuard):
    LOCK_KEYS = (172903, 291108)


def disk_status(root):
    root = Path(root)
    if not root.is_absolute() or not root.is_dir() or root.stat().st_mode & 0o077:
        raise ValueError('Spool root must be an existing private absolute directory')
    used = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
    return {'spool_bytes': used, 'free_bytes': shutil.disk_usage(root).free}


def refresh(conn, guard, root, key, regions, months, *, session=None):
    summary = {'run_id': str(uuid4()), 'completed': [], 'failed': [], 'not_attempted': []}
    targets = [(region, month) for region in regions for month in months]
    for index, (region, month) in enumerate(targets):
        target = {'region': region, 'month': month}
        try:
            guard.check()
            disk = disk_status(root)
            print(json.dumps({'event': 'disk', **target, **disk}), flush=True)
            if disk['free_bytes'] < MIN_FREE_BYTES:
                summary['not_attempted'] = [dict(region=r, month=m) for r, m in targets[index:]]
                summary['stop_reason'] = 'LOW_DISK'
                break
            row = conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s', (region, month)).fetchone()
            conn.rollback()
            expected = row['current_snapshot_id'] if row else None
            result = molit.store_month(conn, region, month, 'REFRESH', key, spool_root=root,
                                       expected_snapshot=expected, check_expected=True, session=session,
                                       check_guard=guard.check)
            summary['completed'].append({**target, 'run_id': result['run_id']})
            print(json.dumps({'event': 'month', **result}), flush=True)
        except Exception as exc:
            conn.rollback()
            summary['failed'].append({**target, 'error_type': type(exc).__name__})
            print(json.dumps({'event': 'month', **target, 'status': 'FAILED', 'error_type': type(exc).__name__}), flush=True)
            if isinstance(exc, (OSError, ListCollectionLockLost)):
                summary['not_attempted'] = [dict(region=r, month=m) for r, m in targets[index + 1:]]
                summary['stop_reason'] = type(exc).__name__
                break
    print(json.dumps({'event': 'summary', **summary}), flush=True)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spool-root', required=True)
    parser.add_argument('--lock-file', required=True)
    parser.add_argument('--regions', nargs='+', choices=molit.REGIONS, default=list(molit.REGIONS))
    parser.add_argument('--start-month')
    parser.add_argument('--end-month')
    parser.add_argument('--key-file')
    args = parser.parse_args(argv)
    if bool(args.start_month) != bool(args.end_month):
        parser.error('Both start and end months are required')
    start, end = (args.start_month, args.end_month) if args.start_month else molit.default_month_range()
    months = molit.month_range(start, end)
    require_write_permission()
    key = molit.source_key(args.key_file)
    with RefreshGuard(args.lock_file) as guard:
        conn = db_connect()
        try:
            conn.rollback()
            summary = refresh(conn, guard, args.spool_root, key, args.regions, months)
        finally:
            conn.close()
    return int(bool(summary['failed'] or summary['not_attempted']))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print(json.dumps({'event': 'summary', 'status': 'ABORTED',
                          'error_type': type(exc).__name__}), file=sys.stderr, flush=True)
        sys.exit(1)
