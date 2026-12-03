import json
import subprocess
from unittest.mock import Mock

import pytest

from collectors import pipeline_check, pipeline_monitor


@pytest.mark.parametrize('kcr,molit,spool,expected', [
    ('COMPLETE', 'COMPLETE', 'CLEAR', 0),
    ('NOT_DUE', 'PENDING', 'CLEAR', 0),
    ('NOT_DUE', 'PENDING', 'IN_PROGRESS', 0),
    ('MISSING', 'NOT_SCHEDULED', 'CLEAR', 1),
    ('COMPLETE', 'PARTIAL', 'CLEAR', 1),
    ('COMPLETE', 'COMPLETE', 'RECOVERY_REQUIRED', 1),
    ('MISSING', 'COMPLETE', 'UNAVAILABLE', 2),
])
def test_exit_code_for_operator(kcr, molit, spool, expected):
    report = {'days': [{'kcr': {'status': kcr}, 'molit': {'status': molit}}],
              'spool': {'status': spool}}
    assert pipeline_check.exit_code(report) == expected


def test_unreachable_db_is_unknown(monkeypatch, capsys):
    monkeypatch.setattr(pipeline_check, 'db_connect', Mock(side_effect=ConnectionError))
    assert pipeline_check.main(['--spool-root', '/spool']) == 2
    assert 'UNAVAILABLE' in capsys.readouterr().err


@pytest.mark.parametrize('spool,code,status', [
    ('CLEAR', 0, 'OK'),
    ('RECOVERY_REQUIRED', 1, 'ATTENTION'),
    ('UNAVAILABLE', 2, 'UNAVAILABLE'),
    ('CLEAR', 1, 'UNAVAILABLE'),
])
def test_automatic_check_reports_result(monkeypatch, spool, code, status):
    report = {'days': [], 'spool': {'status': spool}}
    result = subprocess.CompletedProcess(['check'], code, json.dumps(report), '')
    monkeypatch.setattr(subprocess, 'run', Mock(return_value=result))
    assert pipeline_monitor.check_once()['status'] == status


@pytest.mark.parametrize('failure,error_type', [
    (subprocess.TimeoutExpired(['check'], timeout=120), 'TimeoutExpired'),
    (subprocess.CompletedProcess(['check'], 2, '', '{"error_type":"OperationalError"}'),
     'OperationalError'),
    (subprocess.CompletedProcess(['check'], 0, '', ''), 'JSONDecodeError'),
])
def test_automatic_check_never_reports_success_on_failure(monkeypatch, failure, error_type):
    run = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(return_value=failure)
    monkeypatch.setattr(subprocess, 'run', run)
    report = pipeline_monitor.check_once()
    assert (report['status'], report['exit_code'], report['error_type']) == ('UNAVAILABLE', 2, error_type)


@pytest.mark.parametrize('status,path,healthy', [(0,'',True),(1,'/fail',True),(0,'/fail',False)])
def test_external_heartbeat_reports_partial_failures(monkeypatch,tmp_path,status,path,healthy):
    import io
    import time
    marker = tmp_path/'verified'
    marker.write_text(str(time.time() if healthy else 0))
    monkeypatch.setenv('BACKUP_MARKER',str(marker))
    monkeypatch.setenv('PIPELINE_HEARTBEAT_URL','https://example.invalid/check')
    monkeypatch.setattr(pipeline_monitor,'check_once',lambda:{'status':'OK','exit_code':status})
    calls = []
    def respond(url,timeout):
        calls.append(url)
        return io.BytesIO(b'{"status":"ready"}' if url.endswith('/ready') else b'OK')
    monkeypatch.setattr(pipeline_monitor,'urlopen',respond)
    report = pipeline_monitor.monitor_once()
    assert report['heartbeat_delivered'] and calls[-1]=='https://example.invalid/check'+path
