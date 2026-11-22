"""Read-only daily MOLIT publication and durable journal checks."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
from time import time as unix_time
from uuid import UUID
from zoneinfo import ZoneInfo

from .molit_spool import Spool
from .molit_refresh import RefreshGuard
from .molit_transactions import REGIONS, default_month_range, month_range

KST = ZoneInfo('Asia/Seoul')
FIRST_REFRESH = date(2026, 11, 19)


def check_molit(conn, day, now):
    start = datetime.combine(day, time(4), KST)
    if day < FIRST_REFRESH or now < start:
        return {'status': 'NOT_SCHEDULED' if day < FIRST_REFRESH else 'NOT_DUE', 'targets': []}
    end = min(now, datetime.combine(day + timedelta(days=1), time.min, KST))
    months = month_range(*default_month_range(day))
    # A replay can publish yesterday's source today. Only a fresh refresh UUID
    # establishes today's observation. Older successful months remain auditable.
    rows = conn.execute("""
        SELECT DISTINCT ON (c.region_code,c.contract_month) c.region_code,c.contract_month,
               s.id,s.status,r.status AS run_status,s.expected_count,s.actual_count,
               (SELECT count(*) FROM v2.transaction_row WHERE snapshot_id=s.id) AS rows,
               p.pages, p.first_page,p.last_page,p.min_total,p.max_total,p.page_size,
               cur.status='COMPLETED' AND cur.checkpoint_id=c.id
                   AND cur.finished_at >= s.finished_at AS pointer_valid
        FROM v2.transaction_monthly_checkpoint c
        JOIN v2.transaction_month_snapshot s ON s.checkpoint_id=c.id
        JOIN v2.transaction_backfill_run r ON r.id=s.run_id
        LEFT JOIN v2.transaction_month_snapshot cur ON cur.id=c.current_snapshot_id
        CROSS JOIN LATERAL (
            SELECT count(*) AS pages,min(t.page_number) AS first_page,max(t.page_number) AS last_page,
                   min(t.total_count) AS min_total,max(t.total_count) AS max_total,
                   min((p.raw_json->>'page_size')::integer) AS page_size
            FROM v2.transaction_source_page t JOIN v2.source_payload p ON p.id=t.source_payload_id
            WHERE t.snapshot_id=s.id
        ) p
        WHERE c.region_code=ANY(%s) AND c.contract_month=ANY(%s)
          AND r.run_kind='REFRESH' AND s.id=r.id AND r.started_at >= %s AND r.started_at < %s
        ORDER BY c.region_code,c.contract_month,r.started_at DESC,r.id
    """, (list(REGIONS), months, start, end)).fetchall()
    published = {(r['region_code'], r['contract_month']): r for r in rows}
    failed = conn.execute("""SELECT id FROM v2.transaction_backfill_run
        WHERE run_kind='REFRESH' AND status='FAILED' AND started_at >= %s AND started_at < %s
        ORDER BY started_at,id""", (start, end)).fetchall()
    targets = []
    for region in REGIONS:
        for month in months:
            row = published.get((region, month))
            target = {'region': region, 'month': month, 'status': 'MISSING'}
            if row:
                size = row['page_size'] or 0
                ok = (row['status'] == row['run_status'] == 'COMPLETED' and size > 0
                      and row['first_page'] == 1 and row['last_page'] == row['pages']
                      and row['pages'] == max(1, (row['rows'] + size - 1) // size)
                      and row['rows'] == row['expected_count'] == row['actual_count'] == row['min_total'] == row['max_total']
                      and row['pointer_valid'])
                target.update(status='COMPLETE' if ok else 'PARTIAL', snapshot_id=str(row['id']),
                              rows=row['rows'], pages=row['pages'])
            targets.append(target)
    if all(t['status'] == 'COMPLETE' for t in targets):
        status = 'COMPLETE'
    elif now < start + timedelta(minutes=10):
        status = 'PENDING'
    else:
        status = 'PARTIAL' if rows or failed else 'MISSING'
    return {'status': status, 'targets': targets, 'failed_run_ids': [str(r['id']) for r in failed]}


def check_spool(conn, root):
    """Return outstanding journals even when no DB failure record survived."""
    issues = []
    count = 0
    try:
        root = Path(root)
        if not root.is_absolute() or not root.is_dir() or root.stat().st_mode & 0o077:
            return {'status': 'UNAVAILABLE', 'journals': [], 'error': 'InvalidSpoolRoot'}
        paths = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError as exc:
        return {'status': 'UNAVAILABLE', 'journals': [], 'error': type(exc).__name__}
    guard = None
    for path in paths:
        count += 1
        item = {'run_id': path.name}
        try:
            if str(UUID(path.name)) != path.name:
                raise ValueError('Noncanonical UUID')
            if guard is None:
                guard = conn.execute("""
                    SELECT extract(epoch from max(a.backend_start)) AS started,
                           extract(epoch from transaction_timestamp()) AS snapshot_time
                    FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                    WHERE l.locktype='advisory' AND l.granted AND l.mode='ExclusiveLock'
                      AND a.datname=current_database() AND l.objsubid=2
                      AND l.classid=%s AND l.objid=%s
                """, RefreshGuard.LOCK_KEYS).fetchone()
            # The runner opens a dedicated guard connection immediately before
            # collection. A later invocation cannot hide an older orphan.
            metadata = path / 'run.json'
            created = (metadata if metadata.exists() else path).stat().st_mtime
            active = (guard['started'] is not None and float(guard['started']) <= created
                      and unix_time() - created < 600)
            incomplete_files = len(list(path.glob('.incomplete-*')))
            if incomplete_files:
                item['incomplete_files'] = incomplete_files
            if active and not metadata.exists():
                issues.append({**item, 'status': 'IN_PROGRESS'})
                continue
            source = Spool(root, path.name, create=False)
            meta = source.read('run.json')
            item.update(region=meta['region'], month=meta['month'])
            if meta['run_id'] != path.name or meta['region'] not in REGIONS:
                raise ValueError('Invalid journal metadata')
            entries = source.pages()
            complete = (path / 'fetch-complete.json').exists()
            if complete:
                mark = source.read('fetch-complete.json')
                numbers = {e['page'] for e, _ in entries if e['http_status'] == 200}
                if (mark['complete'] is not True or not numbers or len(numbers) != mark['pages']
                        or min(numbers) != 1 or max(numbers) != len(numbers)):
                    raise ValueError('Incomplete fetch manifest')
            state = source.read('status.json')['status'] if (path / 'status.json').exists() else 'INTERRUPTED'
            item.update(file_status=state, fetch_complete=complete, responses=len(entries))
            if state == 'INTERRUPTED' and active:
                issues.append({**item, 'status': 'IN_PROGRESS'})
                continue
            record = conn.execute("""SELECT c.current_snapshot_id, s.status
                FROM v2.transaction_monthly_checkpoint c
                LEFT JOIN v2.transaction_month_snapshot s ON s.id=%s AND s.checkpoint_id=c.id
                WHERE c.region_code=%s AND c.contract_month=%s""",
                (path.name, meta['region'], meta['month'])).fetchone()
            if incomplete_files:
                item['status'] = 'INCOMPLETE_FILES'
            elif record and record['status'] == 'COMPLETED':
                if state == 'COMPLETED' and complete:
                    continue
                item['status'] = 'RECONCILE'
            elif state == 'COMPLETED' and (path / 'status.json').stat().st_mtime >= float(guard['snapshot_time']):
                # DB and filesystem have no common snapshot. Recheck a local
                # completion written after this DB transaction began.
                item['status'] = 'IN_PROGRESS'
            elif not complete:
                item['status'] = 'INCOMPLETE'
            else:
                current = str(record['current_snapshot_id']) if record and record['current_snapshot_id'] else None
                item['status'] = 'RECOVERY_PENDING' if meta.get('base_snapshot_id') == current else 'REPLAY_BLOCKED'
        except (KeyError, TypeError, ValueError, OSError) as exc:
            item.update(status='INVALID', error=type(exc).__name__)
        issues.append(item)
    status = 'CLEAR'
    if issues:
        status = 'IN_PROGRESS' if all(i['status'] == 'IN_PROGRESS' for i in issues) else 'RECOVERY_REQUIRED'
    return {'status': status, 'checked': count, 'journals': issues}
