"""Run the read-only collection check independently of the collection scheduler."""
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


if __name__ == '__main__':
    while True:
        print(json.dumps(check_once(), ensure_ascii=False), flush=True)
        time.sleep(15 * 60)
