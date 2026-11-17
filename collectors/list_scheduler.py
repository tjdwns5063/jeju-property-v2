"""Run the existing V2 list collector daily in the container's KST timezone."""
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


def main():
    schedule.every().day.at('21:00').do(run_collection)
    print('V2 목록 스케줄러 시작: 매일 21:00 KST', flush=True)
    while True:
        schedule.run_pending()
        time.sleep(1)


if __name__ == '__main__':
    main()
