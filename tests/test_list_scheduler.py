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
