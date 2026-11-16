#!/usr/bin/env python3
"""Read-only local operator check; this does not send notifications."""
import argparse
import json
import sys
from datetime import date, datetime
from urllib.request import urlopen
from zoneinfo import ZoneInfo


def evaluate(payload, now, target_date=None):
    today = (target_date or now.astimezone(ZoneInfo('Asia/Seoul')).date()).isoformat()
    day = next((r for r in payload.get('asking_days', []) if r.get('date') == today), None)
    if day:
        return 'COMPLETE', f"{today}: run {day['run_id']} completed ({day['observation_count']} observations)"
    return 'MISSING', f'{today}: no complete LIST run; check scheduler and logs'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', type=date.fromisoformat, help='Check a specific KST day (YYYY-MM-DD)')
    args = parser.parse_args(argv)
    try:
        with urlopen('http://127.0.0.1:8001/api/v2/data-quality', timeout=20) as response:
            payload = json.load(response)
        status, message = evaluate(payload, datetime.now(ZoneInfo('Asia/Seoul')), args.date)
    except Exception as exc:
        print(f'UNAVAILABLE: API/Docker/DB cannot be checked ({type(exc).__name__})', file=sys.stderr)
        return 2
    print(f'{status}: {message}')
    return 0 if status == 'COMPLETE' else 1


if __name__ == '__main__':
    sys.exit(main())
