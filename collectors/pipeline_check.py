"""Check scheduled V2 collections and the current recovery queue, read-only."""
import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .kcr_monitor import check_kcr
from .molit_monitor import check_molit, check_spool
from .v2_store import db_connect


KST = ZoneInfo('Asia/Seoul')
NO_ALARM = {'COMPLETE', 'NOT_SCHEDULED', 'NOT_DUE', 'PENDING', 'IN_PROGRESS'}


def inspect(conn, first_day, last_day, now, spool_root):
    # db_connect checks the DB name with a SELECT in its own transaction.
    conn.rollback()
    conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
    database = conn.execute("""
        SELECT current_database() AS name, current_setting('transaction_read_only') AS read_only,
               current_setting('transaction_isolation') AS isolation
    """).fetchone()
    if database['name'] != 'jeju_property_v2' or database['read_only'] != 'on':
        raise RuntimeError('A read-only V2 connection is required')
    days = []
    day = first_day
    while day <= last_day:
        days.append({'date': day, 'kcr': check_kcr(conn, day, now),
                     'molit': check_molit(conn, day, now)})
        day += timedelta(days=1)
    for entry in days:
        run_id = entry['kcr'].get('observation_run_id')
        if run_id and entry['kcr']['status'] == 'COMPLETE':
            entry['review_published'] = conn.execute(
                'SELECT EXISTS(SELECT FROM v2.official_daily_review WHERE run_id=%s) AS ok',
                (run_id,)).fetchone()['ok']
    spool = check_spool(conn, spool_root)
    return {'checked_at': now, 'database': database, 'days': days, 'spool': spool}


def exit_code(report):
    if report['spool']['status'] == 'UNAVAILABLE':
        return 2
    alarm = any(day[source]['status'] not in NO_ALARM
                for day in report['days'] for source in ('kcr', 'molit'))
    alarm |= any(day.get('review_published') is False for day in report['days'])
    return int(alarm or report['spool']['status'] not in {'CLEAR', 'IN_PROGRESS'})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-date', type=date.fromisoformat, help='First KST date (inclusive)')
    parser.add_argument('--to-date', type=date.fromisoformat, help='Last KST date (inclusive)')
    parser.add_argument('--spool-root', type=Path, required=True)
    args = parser.parse_args(argv)
    now = datetime.now(KST)
    last = args.to_date or now.date()
    first = args.from_date or last - timedelta(days=1)
    if first > last or last > now.date():
        parser.error('Expected first date <= last date <= today (KST)')
    try:
        with db_connect() as conn:
            report = inspect(conn, first, last, now, args.spool_root)
    except Exception as exc:
        print(json.dumps({'status': 'UNAVAILABLE', 'error_type': type(exc).__name__}),
              file=sys.stderr)
        return 2
    print(json.dumps(report, default=str, ensure_ascii=False))
    return exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
