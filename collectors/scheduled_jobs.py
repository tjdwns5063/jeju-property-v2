"""Durable KST job attempts on the scheduler's shared local volume."""
from contextlib import closing
from datetime import datetime
import fcntl
from pathlib import Path
import sqlite3
import subprocess
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')
TIMEOUTS = {'collection': 7200, 'review': 3600, 'ai_links': 3600, 'transactions': 10800}


def run_due(root, jobs, *, now=None, run=subprocess.run):
    now = now or datetime.now(KST)
    day = now.date().isoformat()
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'scheduler.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        with closing(sqlite3.connect(root / 'scheduler.sqlite3')) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS attempts (
                day TEXT, job TEXT, attempt INTEGER, started REAL, finished REAL,
                status TEXT, PRIMARY KEY(day,job,attempt))''')
            db.execute("UPDATE attempts SET status='INTERRUPTED', finished=? WHERE status='RUNNING'",
                       (now.timestamp(),))
            db.commit()
            for name, hour, command in jobs:
                if now.hour < hour or datetime.now(KST).date().isoformat() != day:
                    continue
                prerequisite = {'review': 'collection', 'ai_links': 'review'}.get(name)
                if prerequisite and not db.execute(
                    "SELECT 1 FROM attempts WHERE day=? AND job=? AND status='DONE'", (day, prerequisite)
                ).fetchone():
                    continue
                last = db.execute('SELECT attempt,status,finished FROM attempts WHERE day=? AND job=? '
                                  'ORDER BY attempt DESC LIMIT 1', (day, name)).fetchone()
                if last and (last[1]=='DONE' or last[0]>=3 or now.timestamp()-last[2]<300):
                    continue
                attempt = last[0]+1 if last else 1
                db.execute("INSERT INTO attempts VALUES(?,?,?,?,NULL,'RUNNING')",
                           (day,name,attempt,now.timestamp()))
                db.commit()
                # Inherit the lock so restarting the scheduler cannot race an orphan child.
                try:
                    result = run(command, timeout=TIMEOUTS[name], pass_fds=(lock.fileno(),))
                    status = 'DONE' if result.returncode == 0 else 'FAILED'
                except subprocess.TimeoutExpired:
                    status = 'TIMEOUT'
                except OSError:
                    status = 'FAILED'
                db.execute('UPDATE attempts SET status=?,finished=? WHERE day=? AND job=? AND attempt=?',
                           (status,datetime.now(KST).timestamp(),day,name,attempt))
                db.commit()
                print(f'{day} {name} #{attempt} {status}', flush=True)
