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
    with pytest.raises(m.CollectionError): m.fetch_month('50110','202610','key',session=S(b''),sleep=lambda _: None)


def test_month_validation():
    assert m.month_range('202510','202601') == ['202510','202511','202512','202601']
    for month in ('202613','999901','20261','x02610'):
        with pytest.raises(ValueError): m.month_range(month,month)


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='dedicated restored test database required')
def test_isolated_snapshot_update_and_failure(monkeypatch):
    import psycopg
    from psycopg.rows import dict_row
    conn=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    region, month = '50110','202610'
    row=m.parse_transaction(item(),region,month)
    def fetch(region,month,key,page_size,session,sleep,delay,callback,on_response):
        callback(1,2,b'<fixture/>',[row,row])
        return [row,row],[(1,2,b'<fixture/>')],2
    monkeypatch.setattr(m,'fetch_month',fetch)
    assert m.store_month(conn,region,month,'REFRESH','test')['status']=='COMPLETED'
    old=conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']
    assert conn.execute('SELECT count(*) n FROM v2.transaction_row WHERE snapshot_id=%s',(old,)).fetchone()['n']==2
    conn.commit()
    def failed(region,month,key,page_size,session,sleep,delay,callback,on_response):
        callback(1,2,b'<fixture/>',[row])
        raise m.CollectionError('incomplete')
    monkeypatch.setattr(m,'fetch_month',failed)
    assert m.store_month(conn,region,month,'REFRESH','test')['status']=='FAILED'
    assert conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']==old
    conn.commit()
    monkeypatch.setattr(m,'fetch_month',fetch)
    assert m.store_month(conn,region,month,'REFRESH','test')['status']=='COMPLETED'
    assert conn.execute('SELECT count(*) n FROM v2.transaction_current WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['n']==2
    conn.close()


@pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='dedicated restored test database required')
def test_isolated_new_month_edits_zero_and_rollback(monkeypatch):
    import psycopg
    from psycopg.rows import dict_row
    conn=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    region, month='50110','200501'
    def fake_row(**kwargs):
        values = dict(dealYear='2005', dealMonth='1', cdealType='', cdealDay='')
        values.update(kwargs)
        return m.parse_transaction(item(**values),region,month)
    data=[fake_row()]
    def fetch(region,month,key,page_size,session,sleep,delay,callback,on_response):
        callback(1,len(data),b'<fixture/>',data)
        return data,[(1,len(data),b'<fixture/>')],len(data)
    monkeypatch.setattr(m,'fetch_month',fetch)
    assert m.store_month(conn,region,month,'REFRESH','test')['status']=='COMPLETED'
    first=conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']; conn.commit()
    data[:]=[fake_row(dealAmount='25,000',excluUseAr='81.2',floor='7',cdealDay='20050201')]
    assert m.store_month(conn,region,month,'REFRESH','test')['status']=='COMPLETED'
    cp=conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']
    row=conn.execute('SELECT * FROM v2.transaction_row WHERE snapshot_id=%s',(cp,)).fetchone()
    assert cp != first and row['deal_amount_krw']==250000000 and str(row['exclu_use_ar'])=='81.2000' and row['floor']==7 and row['cancel_deal_day']=='20050201'
    assert conn.execute('SELECT count(*) n FROM v2.transaction_row WHERE snapshot_id=%s',(first,)).fetchone()['n']==1
    conn.commit()
    data.clear()
    assert m.store_month(conn,region,month,'REFRESH','test')['status']=='FAILED'
    assert conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()['current_snapshot_id']==cp
    conn.commit()
    def crash(*args):
        raise RuntimeError('simulated failure before pointer update')
    monkeypatch.setattr(m,'fetch_month',crash)
    with pytest.raises(RuntimeError): m.store_month(conn,region,month,'REFRESH','test')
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
def test_database_failure_before_pointer_rolls_back(monkeypatch):
    import psycopg
    from psycopg.rows import dict_row
    conn=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    region,month='50110','202610'
    before=conn.execute('SELECT current_snapshot_id,last_success_at FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()
    snapshots=conn.execute('SELECT count(*) n FROM v2.transaction_month_snapshot').fetchone()['n']; conn.commit()
    row=m.parse_transaction(item(),region,month)
    def fetch(region,month,key,page_size,session,sleep,delay,callback,on_response):
        callback(1,1,b'<fixture/>',[row]); return [row],[(1,1,b'<fixture/>')],1
    monkeypatch.setattr(m,'fetch_month',fetch)
    class BrokenConnection:
        def __init__(self,c): self.c=c; self.info=c.info
        def transaction(self): return self.c.transaction()
        def execute(self,query,*args):
            if 'SET current_snapshot_id=' in query: return self.c.execute('SELECT 1/0')
            return self.c.execute(query,*args)
    with pytest.raises(psycopg.Error): m.store_month(BrokenConnection(conn),region,month,'REFRESH','key')
    after=conn.execute('SELECT current_snapshot_id,last_success_at FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s',(region,month)).fetchone()
    assert after==before
    assert conn.execute('SELECT count(*) n FROM v2.transaction_month_snapshot').fetchone()['n']==snapshots
    conn.close()
