"""Run the read-only collection check independently of the collection scheduler."""
import os
from pathlib import Path
from urllib.request import urlopen
import json
import subprocess
import sys
import time
from datetime import datetime

from .pipeline_check import KST, exit_code


def check_once():
    checked_at = datetime.now(KST).isoformat()
    try:
        result = subprocess.run(
            [sys.executable, '-m', 'collectors.pipeline_check', '--spool-root', '/spool'],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode not in (0, 1, 2):
            raise subprocess.CalledProcessError(result.returncode, result.args)
        if result.returncode == 2 and not result.stdout:
            failure = json.loads(result.stderr)
            return {'checked_at': checked_at, 'status': 'UNAVAILABLE', 'exit_code': 2,
                    'error_type': failure['error_type']}
        report = json.loads(result.stdout)
        if exit_code(report) != result.returncode:
            raise ValueError('Check report does not match the exit status')
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        return {'checked_at': checked_at, 'status': 'UNAVAILABLE', 'exit_code': 2,
                'error_type': type(exc).__name__}
    return {**report, 'status': ('OK', 'ATTENTION', 'UNAVAILABLE')[result.returncode],
            'exit_code': result.returncode}


def monitor_once():
    report = check_once()
    try:
        with urlopen(os.getenv('API_READY_URL','http://api:8000/ready'), timeout=6) as response:
            if json.load(response).get('status') != 'ready':
                raise ValueError('invalid readiness response')
        report['api_ready'] = True
    except (OSError,ValueError):
        report['api_ready'] = False
    marker = Path(os.getenv('BACKUP_MARKER','/backup-status/verified'))
    try:
        report['backup_current'] = 0 <= time.time()-float(marker.read_text()) <= 86400
    except (OSError, ValueError):
        report['backup_current'] = False
    if not (report['api_ready'] and report['backup_current']) and report['exit_code']==0:
        report.update(status='ATTENTION',exit_code=1)
    heartbeat = os.getenv('PIPELINE_HEARTBEAT_URL')
    if heartbeat:
        endpoint = heartbeat.rstrip('/') + ('/fail' if report['exit_code'] else '')
        try:
            with urlopen(endpoint, timeout=6) as response:
                report['heartbeat_delivered'] = response.read(32).strip()==b'OK'
        except (OSError,ValueError):
            report['heartbeat_delivered'] = False
    return report


if __name__ == '__main__':
    while True:
        print(json.dumps(monitor_once(), ensure_ascii=False), flush=True)
        time.sleep(5 * 60)
