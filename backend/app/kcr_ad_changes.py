"""Print a KCR ad inventory and price-change report as JSON."""
import argparse
import json
from datetime import date

from .db import connection
from .domain.ad_changes import analyze_day


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('date', type=date.fromisoformat, help='KST reporting day (YYYY-MM-DD)')
    args = parser.parse_args()
    with connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        database = conn.execute("""
            SELECT current_database() AS name,
                   current_setting('transaction_read_only') AS read_only,
                   current_setting('transaction_isolation') AS isolation
        """).fetchone()
        if database['read_only'] != 'on':
            raise RuntimeError('A read-only transaction is required')
        report = analyze_day(conn, args.date)
    # Object keys in the report are strings, including the history dates.
    if 'history_runs' in report:
        report['history_runs'] = {day.isoformat(): run for day, run in report['history_runs'].items()}
    print(json.dumps({'database': database, **report}, default=str, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
