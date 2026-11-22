import os
import xml.etree.ElementTree as ET
from datetime import date
import pytest
from collectors import molit_transactions as m


def item(**changes):
    fields = dict(sggCd='50110', dealYear='2026', dealMonth='10', dealDay='5', dealAmount='23,000', excluUseAr='84.1', aptNm='fixture', aptSeq='A', umdNm='fixture', floor='3')
    fields.update(changes)
    root = ET.Element('item')
    for k, v in fields.items(): ET.SubElement(root, k).text = v
    return root


def test_parse_identity_cancellation_and_mismatch():
    row = m.parse_transaction(item(cdealType='O', cdealDay='20261101'), '50110', '202610')
    assert (row['apt_seq'],row['cancel_deal_type'],row['cancel_deal_day'],row['deal_amount']) == ('A','O','20261101',230000000)
    with pytest.raises(m.CollectionError): m.parse_transaction(item(sggCd='50130'), '50110','202610')
    with pytest.raises(m.CollectionError): m.parse_transaction(item(dealMonth='9'), '50110','202610')


def test_empty_and_bad_api_response():
    class R:
        def __init__(self, body): self.content = body
        def raise_for_status(self): pass
    class S:
        def __init__(self, body): self.body = body
        def get(self, *a, **kw): return R(self.body)
    valid = b'<response><header><resultCode>00</resultCode></header><body><items/><numOfRows>1000</numOfRows><pageNo>1</pageNo><totalCount>0</totalCount></body></response>'
    assert m.fetch_month('50110','202610','key',session=S(valid))[2] == 0
    with pytest.raises(m.CollectionError): m.fetch_month('50110','202610','key',session=S(b'<response><header><resultCode>00</resultCode></header><body><totalCount>0</totalCount></body></response>'))
    with pytest.raises(m.CollectionError): m.fetch_month('50110','202610','key',session=S(valid.replace(b'<pageNo>1</pageNo>', b'')))
    with pytest.raises(m.CollectionError): m.fetch_month('50110','202610','key',session=S(b''),sleep=lambda _: None)


def test_month_validation():
    assert m.month_range('202510','202601') == ['202510','202511','202512','202601']
    assert m.default_month_range(today=date(2026, 1, 15)) == ('202508', '202601')
    assert m.default_month_range(today=date(2026, 1, 15), count=2) == ('202512', '202601')
    for month in ('202613','999901','20261','x02610'):
        with pytest.raises(ValueError): m.month_range(month,month)


def test_apply_rejects_unapproved_scope_and_missing_guards(monkeypatch):
    monkeypatch.setenv('PGDATABASE', 'jeju_property_v2')
    valid = ['--apply', '--regions', '50110', '--start-month', '202610', '--end-month', '202610', '--refresh', '--spool-root', '/spool', '--expected-snapshot', '149e733c-8b3c-4cf4-8120-1d142c3ef182']
    for args in (['--apply'], valid[:2] + ['50110', '50130'] + valid[3:],
                 [x if x != '202610' else '202609' for x in valid],
                 [x if x != '/spool' else '/tmp' for x in valid],
                 valid[:-2]):
        with pytest.raises(SystemExit): m.main(args)
    monkeypatch.setenv('PGDATABASE', 'real_estate')
    with pytest.raises(SystemExit): m.main(valid)


class FixtureSession:
    def __init__(self, data): self.data = data; self.missing_second = False
    def get(self, url, params, **kwargs):
        class Response:
            status_code = 200
            def raise_for_status(self): pass
        response = Response()
        start = (params['pageNo'] - 1) * params['numOfRows']
        selected = self.data[start:start + params['numOfRows']]
        if self.missing_second and params['pageNo'] == 2: selected = []
        items = b''.join(ET.tostring(value) for value in selected)
        response.content = (b'<response><header><resultCode>00</resultCode></header><body><items>' + items +
                            b'</items><pageNo>' + str(params['pageNo']).encode() + b'</pageNo><numOfRows>' +
                            str(params['numOfRows']).encode() + b'</numOfRows><totalCount>' +
                            str(len(self.data)).encode() + b'</totalCount></body></response>')
        return response


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='dedicated restored test database required')
def test_isolated_snapshot_update_and_failure(monkeypatch, tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    conn=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    region, month = '50110','202610'
    data=[item(), item()]
    session=FixtureSession(data)
    kw=dict(spool_root=tmp_path, session=session, page_size=1, sleep=lambda _: None, request_delay=0)
    assert m.store_month(conn,region,month,'REFRESH','test',**kw)['status']=='COMPLETED'
    from collectors.molit_spool import Spool
    completed = next(tmp_path.iterdir())
    assert len(Spool(tmp_path, completed.name).pages()) == 2
    old=conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']
    assert conn.execute('SELECT count(*) n FROM v2.transaction_row WHERE snapshot_id=%s',(old,)).fetchone()['n']==2
    conn.commit()
    with pytest.raises(m.CollectionError, match='Current snapshot changed'):
        m.store_month(conn,region,month,'REFRESH','test',expected_snapshot='00000000-0000-0000-0000-000000000000',**kw)
    assert conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']==old
    conn.commit()
    session.missing_second=True
    with pytest.raises(m.CollectionError):
        m.store_month(conn,region,month,'REFRESH','test',**kw)
    failed = max(tmp_path.iterdir(), key=lambda p: p.stat().st_mtime_ns)
    assert len(Spool(tmp_path, failed.name).pages()) == 2
    assert conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']==old
    conn.commit()
    session.missing_second=False
    assert m.store_month(conn,region,month,'REFRESH','test',**kw)['status']=='COMPLETED'
    assert conn.execute('SELECT count(*) n FROM v2.transaction_current WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['n']==2
    conn.close()


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='dedicated restored test database required')
def test_isolated_new_month_edits_zero_and_rollback(monkeypatch, tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    conn=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    region, month='50110','200501'
    def fake_row(**kwargs):
        values = dict(dealYear='2005', dealMonth='1', cdealType='', cdealDay='')
        values.update(kwargs)
        return item(**values)
    data=[fake_row()]
    kw=dict(spool_root=tmp_path, session=FixtureSession(data))
    assert m.store_month(conn,region,month,'REFRESH','test',**kw)['status']=='COMPLETED'
    first=conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']; conn.commit()
    data[:]=[fake_row(dealAmount='25,000',excluUseAr='81.2',floor='7',cdealDay='20050201')]
    assert m.store_month(conn,region,month,'REFRESH','test',**kw)['status']=='COMPLETED'
    cp=conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']
    row=conn.execute('SELECT * FROM v2.transaction_row WHERE snapshot_id=%s',(cp,)).fetchone()
    assert cp != first and row['deal_amount_krw']==250000000 and str(row['exclu_use_ar'])=='81.2000' and row['floor']==7 and row['cancel_deal_day']=='20050201'
    assert conn.execute('SELECT count(*) n FROM v2.transaction_row WHERE snapshot_id=%s',(first,)).fetchone()['n']==1
    conn.commit()
    data.clear()
    with pytest.raises(m.CollectionError): m.store_month(conn,region,month,'REFRESH','test',**kw)
    assert conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']==cp
    conn.commit()
    def crash(*args, **kwargs):
        raise RuntimeError('simulated failure before pointer update')
    monkeypatch.setattr(m,'fetch_month',crash)
    with pytest.raises(RuntimeError): m.store_month(conn,region,month,'REFRESH','test',**kw)
    assert conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']==cp
    conn.close()


def test_pagination_mismatch_http_timeout_and_api_errors(monkeypatch):
    import requests
    class Response:
        status_code=200
        def __init__(self, xml): self.content=xml.encode()
        def raise_for_status(self): pass
    class Session:
        def __init__(self, responses): self.responses=iter(responses)
        def get(self,*a,**kw):
            value=next(self.responses)
            if isinstance(value,Exception): raise value
            return Response(value)
    def page(n,total,items):
        return f'<response><header><resultCode>00</resultCode></header><body><items>{items}</items><numOfRows>1</numOfRows><pageNo>{n}</pageNo><totalCount>{total}</totalCount></body></response>'
    raw=ET.tostring(item(),encoding='unicode')
    with pytest.raises(m.CollectionError):
        m.fetch_month('50110','202610','key',page_size=1,session=Session([page(1,2,raw),page(2,3,raw)]),sleep=lambda _:None)
    with pytest.raises(m.CollectionError):
        m.fetch_month('50110','202610','key',page_size=1,session=Session([page(1,2,raw),page(2,2,'')]),sleep=lambda _:None)
    with pytest.raises(m.CollectionError):
        m.fetch_month('50110','202610','key',session=Session([requests.Timeout()] * 4),sleep=lambda _:None)
    with pytest.raises(m.CollectionError):
        m.fetch_month('50110','202610','key',session=Session(['<response><header><resultCode>10</resultCode></header></response>']),sleep=lambda _:None)


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='dedicated restored test database required')
def test_database_failure_before_pointer_rolls_back(monkeypatch, tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    conn=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    region,month='50110','202610'
    before=conn.execute('SELECT current_snapshot_id,last_success_at FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()
    snapshots=conn.execute('SELECT count(*) n FROM v2.transaction_month_snapshot').fetchone()['n']; conn.commit()
    from collectors.molit_spool import Spool
    kw=dict(spool_root=tmp_path, session=FixtureSession([item()]))
    class BrokenConnection:
        def __init__(self,c): self.c=c; self.info=c.info
        def rollback(self): self.c.rollback()
        def transaction(self): return self.c.transaction()
        def execute(self,query,*args):
            if 'SET current_snapshot_id=' in query: return self.c.execute('SELECT 1/0')
            return self.c.execute(query,*args)
    with pytest.raises(psycopg.Error): m.store_month(BrokenConnection(conn),region,month,'REFRESH','key',**kw)
    run = next(tmp_path.iterdir())
    assert len(Spool(tmp_path, run.name).pages()) == 1
    after=conn.execute('SELECT current_snapshot_id,last_success_at FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()
    assert after==before
    assert conn.execute('SELECT count(*) n FROM v2.transaction_month_snapshot').fetchone()['n']==snapshots
    conn.close()


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='dedicated restored test database required')
def test_spool_zero_duplicates_cancellation_and_order(tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    from collectors.molit_spool import Spool
    conn = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
    try:
        for year in range(1800, 1900):
            month = f'{year}04'
            found = conn.execute("SELECT 1 FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month=%s", (month,)).fetchone()
            conn.commit()
            if not found: break
        else: pytest.fail('No unused fixture month')
        data = []
        kw = dict(spool_root=tmp_path, session=FixtureSession(data))
        zero = m.store_month(conn, '50110', month, 'REFRESH', 'unused', **kw)
        assert zero['rows'] == 0 and len(Spool(tmp_path, zero['run_id']).pages()) == 1
        common = dict(dealYear=str(year), dealMonth='4', aptSeq='stage2b-test')
        data[:] = [item(**common), item(**common), item(**common, cdealType='O', cdealDay=f'{year}0501')]
        result = m.store_month(conn, '50110', month, 'REFRESH', 'unused', **kw)
        assert result['rows'] == 3 and len(Spool(tmp_path, result['run_id']).pages()) == 1
        saved = conn.execute('SELECT item_ordinal,source_item,cancel_deal_type FROM v2.transaction_row WHERE snapshot_id=%s ORDER BY item_ordinal', (result['run_id'],)).fetchall()
        assert [r['item_ordinal'] for r in saved] == [1, 2, 3]
        assert saved[0]['source_item'] == saved[1]['source_item']
        assert saved[2]['cancel_deal_type'] == 'O' and saved[2]['source_item']['cdealDay'] == f'{year}0501'
        eligible = conn.execute('SELECT count(*) AS n FROM v2.transaction_eligible_sale WHERE snapshot_id=%s', (result['run_id'],)).fetchone()['n']
        assert eligible == 2
        conn.commit()
    finally:
        conn.close()
