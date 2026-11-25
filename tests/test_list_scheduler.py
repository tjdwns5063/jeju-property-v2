from datetime import datetime
import subprocess
import sys

import schedule

from collectors import list_scheduler


def test_daily_trigger_runs_existing_collector_at_21(monkeypatch):
    class Clock(datetime):
        current = datetime(2026, 11, 18, 20, 59, 59)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    calls = []
    monkeypatch.setattr(schedule.datetime, 'datetime', Clock)
    monkeypatch.setattr(subprocess, 'run', lambda command, check: calls.append((command, check)))
    scheduler = schedule.Scheduler()
    scheduler.every().day.at('21:00').do(list_scheduler.run_collection)
    scheduler.run_pending()
    assert calls == []
    Clock.current = datetime(2026, 11, 18, 21, 0, 0)
    scheduler.run_pending()
    assert calls == [([sys.executable, '-u', '-m', 'collectors.kcr_crawling', '--apply'], True)]
    scheduler.run_pending()
    assert len(calls) == 1


def test_failure_is_logged_and_does_not_stop_scheduler(monkeypatch, capsys):
    def fail(command, check):
        raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(subprocess, 'run', fail)
    list_scheduler.run_collection()
    assert '종료코드 1' in capsys.readouterr().out


def test_transaction_job_uses_existing_scheduler_command(monkeypatch):
    monkeypatch.setenv('MOLIT_SPOOL_ROOT', '/spool')
    monkeypatch.setenv('MOLIT_LOCK_FILE', '/lock/refresh.lock')
    calls = []
    monkeypatch.setattr(subprocess, 'run', lambda command, check: calls.append((command, check)))
    list_scheduler.run_transactions()
    assert calls == [([sys.executable, '-u', '-m', 'collectors.molit_refresh', '--spool-root', '/spool', '--lock-file', '/lock/refresh.lock'], True)]


def test_daily_review_follows_successful_collection(monkeypatch, capsys):
    calls = []
    def run(command, check):
        calls.append(command)
        if command[3] == 'scripts.official_listings.daily_review':
            raise subprocess.CalledProcessError(2, command)

    monkeypatch.setenv('OFFICIAL_DAILY_REVIEW_ENABLED', 'YES')
    monkeypatch.setattr(subprocess, 'run', run)
    list_scheduler.run_collection()
    assert [command[3] for command in calls] == ['collectors.kcr_crawling', 'scripts.official_listings.daily_review']
    assert calls[1][-3:] == ['--day', datetime.now().date().isoformat(), '--apply']
    output = capsys.readouterr().out
    assert '목록 수집 완료' in output and '공식 판정 실패' in output
