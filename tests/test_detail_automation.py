import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.detail_worker import run_cycle, STOP
from collectors.detail_diagnostics import missing_reason, inspect_saved_html


def test_missing_reason_never_attempted():
    assert missing_reason({'source_complex_id':None,'status':None}) == '상세 미시도'


def test_missing_reason_no_id():
    assert '미추출' in missing_reason({'source_complex_id':None,'status':'FETCHED_WITHOUT_COMPLEX'})


def test_saved_html_reparse_detects_now_available_id():
    sample='<div class="saleinfo_wrap">상세</div><input id="aptIdx" value="1038025">'
    got=inspect_saved_html(sample, '89373450')
    assert got['reparse_apt_idx']=='1038025'
    assert got['classification'].startswith('현재 파서로')


def test_empty_saved_html_not_falsely_classified():
    assert inspect_saved_html('', '89373450')['available'] is False


def test_worker_permanent_lock_skips(monkeypatch):
    from collectors import detail_worker
    class C:
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def execute(self, sql, params=None):
            assert 'advisory_lock' in sql
            return self
        def fetchone(self):return {'acquired':False}
        def commit(self):pass
    monkeypatch.setattr(detail_worker,'db_connect', lambda:C())
    monkeypatch.setattr(detail_worker,'require_write_permission', lambda: None)
    assert run_cycle(limit=5,delay=0)['skipped_due_to_lock'] is True
