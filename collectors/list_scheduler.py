"""Run due KST collection jobs using the shared durable attempts journal."""
import os
from pathlib import Path
import sys
import time
from datetime import datetime

from .scheduled_jobs import KST, run_due


def jobs_for(day):
    prefix = [sys.executable, '-u', '-m']
    jobs = [('collection', 21, prefix + ['collectors.kcr_crawling', '--apply', '--scheduled-day', day.isoformat()])]
    if os.getenv('OFFICIAL_DAILY_REVIEW_ENABLED') == 'YES':
        jobs.append(('review', 21, prefix + ['scripts.official_listings.daily_review',
                                             '--day', day.isoformat(), '--apply']))
    audit_root = os.getenv('D05_FROZEN_RUNS_DIR')
    if audit_root and os.getenv('OFFICIAL_DAILY_REVIEW_ENABLED') == 'YES':
        batch = Path(audit_root) / day.isoformat()
        if (batch / 'ai_freeze.json').is_file():
            jobs.append(('ai_links', 21, prefix + ['scripts.official_listings.d05_release', str(batch),
                                                   '--publish-for-day', day.isoformat()]))
    if os.getenv('MOLIT_SCHEDULE_ENABLED') == 'YES':
        jobs.append(('transactions', 4, prefix + ['collectors.molit_refresh', '--spool-root',
                     os.environ['MOLIT_SPOOL_ROOT'], '--lock-file', os.environ['MOLIT_LOCK_FILE']]))
    return jobs


def main():
    while True:
        now = datetime.now(KST)
        run_due(os.getenv('V2_SCHEDULER_DIR', '/run/v2-list-lock'), jobs_for(now.date()), now=now)
        time.sleep(60)


if __name__ == '__main__':
    main()
