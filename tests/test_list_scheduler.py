from datetime import date
import sys

from collectors.list_scheduler import jobs_for


def test_kst_commands_and_dependency_order(monkeypatch):
    monkeypatch.setenv('OFFICIAL_DAILY_REVIEW_ENABLED', 'YES')
    monkeypatch.setenv('MOLIT_SCHEDULE_ENABLED', 'YES')
    monkeypatch.setenv('MOLIT_SPOOL_ROOT', '/spool')
    monkeypatch.setenv('MOLIT_LOCK_FILE', '/lock')
    prefix = [sys.executable, '-u', '-m']
    assert jobs_for(date(2026,11,18)) == [
        ('collection',21,prefix + ['collectors.kcr_crawling','--apply','--scheduled-day','2026-11-18']),
        ('review',21,prefix + ['scripts.official_listings.daily_review','--day','2026-11-18','--apply']),
        ('transactions',4,prefix + ['collectors.molit_refresh','--spool-root','/spool','--lock-file','/lock'])
    ]
