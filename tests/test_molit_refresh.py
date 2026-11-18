import json
import os
from datetime import date

import pytest

from collectors import molit_refresh as refresh
from collectors import molit_transactions as molit


def test_targets_cross_year():
    start, end = molit.default_month_range(today=date(2026, 1, 1))
    assert molit.month_range(start, end) == ['202508', '202509', '202510', '202511', '202512', '202601']
    start, end = molit.default_month_range(today=date(2025, 12, 31))
    assert molit.month_range(start, end) == ['202507', '202508', '202509', '202510', '202511', '202512']
    assert len([(r, m) for r in molit.REGIONS for m in molit.month_range(start, end)]) == 12


def test_low_disk_stops_before_write(monkeypatch, tmp_path, capsys):
    class Guard:
        def check(self): pass
    class Conn:
        def rollback(self): pass
    monkeypatch.setattr(refresh, 'disk_status', lambda root: {'spool_bytes': 20, 'free_bytes': 0})
    result = refresh.refresh(Conn(), Guard(), tmp_path, 'key', molit.REGIONS, ['202601'])
    assert len(result['not_attempted']) == 2 and result['stop_reason'] == 'LOW_DISK'
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['event'] == 'summary'


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='isolated database required')
def test_independent_refresh_failure_retry_and_history(tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    from test_molit_transactions import FixtureSession, item

    class Guard:
        def check(self): pass
    class Session:
        fail = None
        cancelled = False
        def get(self, url, params, **kwargs):
            region, month = params['LAWD_CD'], params['DEAL_YMD']
            if (region, month) == self.fail:
                return FixtureSession([]).get(url, {**params, 'pageNo': 2})
            fields = dict(sggCd=region, dealYear=month[:4], dealMonth=str(int(month[4:])))
            if self.cancelled:
                fields.update(cdealType='O', cdealDay='20261101', dealAmount='24,000')
            rows = [item(**fields)]
            if not self.cancelled:
                rows.append(item(**dict(fields, aptSeq='disappeared')))
            return FixtureSession(rows).get(url, params)

    tmp_path.chmod(0o700)
    conn = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
    session = Session()
    regions, months = molit.REGIONS, ['200405', '200406', '200407', '200408', '200409', '200410']
    try:
        first = refresh.refresh(conn, Guard(), tmp_path, 'key', regions, months, session=session)
        assert len(first['completed']) == 12 and not first['failed']
        old = {(x['region'], x['month']): x['run_id'] for x in first['completed']}
        session.fail = ('50130', '200407')
        session.cancelled = True
        second = refresh.refresh(conn, Guard(), tmp_path, 'key', regions, months, session=session)
        assert len(second['completed']) == 11 and len(second['failed']) == 1
        cp = conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s', session.fail).fetchone()['current_snapshot_id']
        assert str(cp) == old[session.fail]
        conn.rollback()
        session.fail = None
        retry = refresh.refresh(conn, Guard(), tmp_path, 'key', ['50130'], ['200407'], session=session)
        assert len(retry['completed']) == 1
        new = retry['completed'][0]['run_id']
        row = conn.execute('SELECT cancel_deal_type,deal_amount_krw FROM v2.transaction_row WHERE snapshot_id=%s', (new,)).fetchone()
        assert row['cancel_deal_type'] == 'O' and row['deal_amount_krw'] == 240000000
        assert conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (old[('50130', '200407')],)).fetchone()['n'] == 2
        assert conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (new,)).fetchone()['n'] == 1
        assert all(list((tmp_path / x['run_id']).glob('page-*.json')) for x in first['completed'])
    finally:
        conn.close()

@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='isolated database required')
def test_duplicate_guard_and_absent_pointer_race(tmp_path, monkeypatch):
    from collectors.v2_store import ListCollectionBusy
    from test_molit_transactions import FixtureSession, item
    import psycopg
    from psycopg.rows import dict_row
    monkeypatch.setenv('PGHOST', '127.0.0.1')
    monkeypatch.setenv('PGPORT', '55440')
    monkeypatch.setenv('PGDATABASE', 'jeju_property_v2')
    monkeypatch.setenv('PGUSER', 'jeju_v2')
    monkeypatch.setenv('PGPASSWORD', 'isolated-only')
    lock = str(tmp_path / 'lock')
    with refresh.RefreshGuard(lock):
        with pytest.raises(ListCollectionBusy):
            with refresh.RefreshGuard(lock): pass
    with refresh.RefreshGuard(lock): pass
    conn = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
    spool = tmp_path / 'spool'
    spool.mkdir(mode=0o700)
    try:
        data = [item(sggCd='50130', dealYear='2004', dealMonth='7')]
        with pytest.raises(molit.CollectionError, match='Current snapshot changed'):
            molit.store_month(conn, '50130', '200407', 'REFRESH', 'key', spool_root=spool,
                              session=FixtureSession(data), expected_snapshot=None, check_expected=True)
    finally:
        conn.close()
