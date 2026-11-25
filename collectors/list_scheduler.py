"""Run the existing V2 list collector daily in the container's KST timezone."""
import os
import subprocess
import sys
import time
from datetime import datetime

import schedule


def run_collection():
    print(f'[{datetime.now().isoformat(timespec="seconds")}] V2 목록 수집 시작', flush=True)
    try:
        subprocess.run([sys.executable, '-u', '-m', 'collectors.kcr_crawling', '--apply'], check=True)
        print(f'[{datetime.now().isoformat(timespec="seconds")}] V2 목록 수집 완료', flush=True)
    except subprocess.CalledProcessError as exc:
        print(f'[{datetime.now().isoformat(timespec="seconds")}] V2 목록 수집 실패: 종료코드 {exc.returncode}', flush=True)
        return
    if os.getenv('OFFICIAL_DAILY_REVIEW_ENABLED') == 'YES':
        try:
            subprocess.run([sys.executable, '-u', '-m', 'scripts.official_listings.daily_review',
                            '--day', datetime.now().date().isoformat(), '--apply'], check=True)
        except subprocess.CalledProcessError as exc:
            print(f'공식 판정 실패: 종료코드 {exc.returncode}', flush=True)


def run_transactions():
    try:
        subprocess.run([sys.executable, '-u', '-m', 'collectors.molit_refresh',
                        '--spool-root', os.environ['MOLIT_SPOOL_ROOT'],
                        '--lock-file', os.environ['MOLIT_LOCK_FILE']], check=True)
    except subprocess.CalledProcessError as exc:
        print(f'실거래 갱신 실패: 종료코드 {exc.returncode}', flush=True)


def main():
    schedule.every().day.at('21:00').do(run_collection)
    if os.getenv('MOLIT_SCHEDULE_ENABLED') == 'YES':
        if not os.getenv('MOLIT_SPOOL_ROOT') or not os.getenv('MOLIT_LOCK_FILE'):
            raise RuntimeError('MOLIT_SPOOL_ROOT and MOLIT_LOCK_FILE are required')
        schedule.every().day.at('04:00').do(run_transactions)
    print('V2 목록 스케줄러 시작: 매일 21:00 KST', flush=True)
    while True:
        schedule.run_pending()
        time.sleep(1)


if __name__ == '__main__':
    main()
