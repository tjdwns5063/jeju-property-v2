from datetime import datetime, timedelta
from types import SimpleNamespace
import sqlite3
import subprocess

from collectors.scheduled_jobs import KST, run_due


def test_duplicate_timeout_restart_and_past_day(tmp_path):
    now = datetime.now(KST)
    jobs = [('collection', 0, ['unused'])]
    def timeout(*args, **kwargs):
        assert kwargs['timeout'] == 7200
        run_due(tmp_path, jobs, now=now, run=lambda *a, **k: 1/0)
        raise subprocess.TimeoutExpired('test', 1)
    run_due(tmp_path, jobs, now=now, run=timeout)
    db = sqlite3.connect(tmp_path/'scheduler.sqlite3')
    assert db.execute('select status from attempts').fetchone()==('TIMEOUT',)
    db.execute("update attempts set finished=0")
    db.execute("insert into attempts values(?, 'collection', 1, 0, NULL, 'RUNNING')",
               ((now.date()-timedelta(days=1)).isoformat(),))
    db.commit()
    run_due(tmp_path, jobs, now=now, run=lambda *a, **k: SimpleNamespace(returncode=0))
    run_due(tmp_path, jobs, now=now, run=lambda *a, **k: 1/0)
    assert db.execute('select status from attempts order by day,attempt').fetchall()==[
        ('INTERRUPTED',),('TIMEOUT',),('DONE',)]


def test_subprocess_exceeding_budget_is_killed(monkeypatch,tmp_path):
    import sys
    from collectors import scheduled_jobs
    monkeypatch.setitem(scheduled_jobs.TIMEOUTS,'collection',0.1)
    run_due(tmp_path,[('collection',0,[sys.executable,'-c','import time; time.sleep(60)'])])
    with sqlite3.connect(tmp_path/'scheduler.sqlite3') as db:
        assert db.execute('select status from attempts').fetchone()==('TIMEOUT',)
