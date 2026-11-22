from datetime import date, datetime, timedelta

from collectors.molit_monitor import KST, check_molit, check_spool
from collectors.molit_transactions import REGIONS


class Results:
    def __init__(self, publications=(), failed=()):
        self.results = iter([publications, failed])

    def execute(self, query, args):
        return self

    def fetchall(self):
        return next(self.results)


def test_schedule_and_publication_coverage():
    day = date(2026, 11, 21)
    start = datetime(2026, 11, 21, 4, tzinfo=KST)
    later = start + timedelta(hours=1)
    assert check_molit(None, date(2026, 11, 18), later)['status'] == 'NOT_SCHEDULED'
    assert check_molit(None, day, start - timedelta(seconds=1))['status'] == 'NOT_DUE'
    assert check_molit(Results(), day, start)['status'] == 'PENDING'
    assert check_molit(Results(), day, later)['status'] == 'MISSING'
    assert check_molit(Results(failed=[{'id': 'failure'}]), day, later)['status'] == 'PARTIAL'
    rows = [dict(region_code=region, contract_month=f'2026{month:02d}', id='snapshot',
                 status='COMPLETED', run_status='COMPLETED', expected_count=0, actual_count=0,
                 rows=0, pages=1, first_page=1, last_page=1, min_total=0, max_total=0,
                 page_size=1000, pointer_valid=True)
            for region in REGIONS for month in range(6, 12)]
    assert check_molit(Results(rows), day, later)['status'] == 'COMPLETE'
    partial = check_molit(Results(rows[:-1]), day, later)
    assert partial['status'] == 'PARTIAL' and partial['targets'][-1]['status'] == 'MISSING'
    rows[0]['rows'] = 1
    assert check_molit(Results(rows), day, later)['targets'][0]['status'] == 'PARTIAL'


def test_spool_unavailable_and_malformed(tmp_path):
    assert check_spool(None, tmp_path / 'missing')['status'] == 'UNAVAILABLE'
    tmp_path.chmod(0o700)
    (tmp_path / 'malformed').mkdir()
    report = check_spool(None, tmp_path)
    assert report['status'] == 'RECOVERY_REQUIRED' and report['journals'][0]['status'] == 'INVALID'
