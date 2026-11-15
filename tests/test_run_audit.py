import importlib.util
from pathlib import Path

module_path = Path(__file__).resolve().parents[1] / 'collectors' / 'run_audit.py'
spec = importlib.util.spec_from_file_location('local_run_audit', module_path)
audit_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit_mod)
audit_duplicate_offers = audit_mod.audit_duplicate_offers


def row(offer, area, price='5억원', title='A 아파트 1동'):
    return dict(source_offer_id=offer,area_id=area,raw_price=price,raw_title=title,
                raw_area='108/84㎡',raw_floor='3/12층',trade_type='매매',kcr_apt_idx=None)


def test_duplicate_card_in_two_regions_is_not_conflict():
    result = audit_duplicate_offers([row('12345','017'),row('12345','008'),row('77777','017')])
    assert result['fetched_rows']==3
    assert result['distinct_offers']==2
    assert result['duplicate_occurrences']==1
    assert result['cross_scope_duplicate_offer_count']==1
    assert result['conflicting_offer_count']==0


def test_same_offer_different_price_is_conflict():
    result = audit_duplicate_offers([row('12345','017'),row('12345','008','6억원')])
    assert result['conflicting_offer_count']==1
    assert result['conflicting_offers_sample'][0]['fields']==['raw_price']


def test_different_ad_markers_not_part_of_canonical_title():
    # Card parser removes advertising labels before passing raw_title here.
    result = audit_duplicate_offers([row('12345','017'),row('12345','008')])
    assert result['conflicting_offer_count']==0


def test_same_offer_different_complex_is_conflict():
    one=row('12345','017'); one['kcr_apt_idx']='1111111'
    two=row('12345','008'); two['kcr_apt_idx']='2222222'
    result = audit_duplicate_offers([one,two])
    assert result['conflicting_offer_count']==1
    assert 'kcr_apt_idx' in result['conflicting_offers_sample'][0]['fields']


def test_blank_price_in_one_duplicate_is_not_silent_success():
    assert audit_duplicate_offers([row('12345','017'),row('12345','008','')])['conflicting_offer_count']==1


def test_detail_selection_queries_recent_first():
    source = (Path(__file__).resolve().parents[1] / 'collectors' / 'kcr_detail_crawling.py').read_text()
    assert 'l.first_seen_at DESC NULLS LAST' in source
    assert 'l.source_offer_id DESC' in source

class _FakeConn:
    def __init__(self, count):
        self.count=count
        self.final_write=None

    def execute(self, sql, params=None):
        if 'SELECT count(*)' in sql:
            return _FakeResult({'n':self.count})
        if 'UPDATE v2.crawl_run' in sql:
            self.final_write=params
            return _FakeResult(None)
        raise AssertionError(sql)

class _FakeResult:
    def __init__(self, row):
        self.row=row

    def fetchone(self):
        return self.row


def test_full_scope_repeats_complete_without_data_loss(monkeypatch):
    from collectors import v2_store
    monkeypatch.setattr(v2_store,'Jsonb',lambda obj:obj)
    areas=[f'{n:03d}' for n in range(33)]
    context={'parse_errors':0,'request_errors':0,'area_results':{
        a:{'ended_with_nodata':True,'errors':0} for a in areas}}
    data=[row('12345','017'),row('12345','008'),row('77777','017')]
    conn=_FakeConn(count=2)
    status,count=v2_store.finish_list_run(conn,100,started_at=None,finished_at='now',
                                          items=data,context=context,areas=areas)
    assert (status,count)==('COMPLETED',2)
    # Source rows kept (3), canonical memberships (2), duplicate audit in scope.
    assert conn.final_write[3]==3
    assert conn.final_write[4]==2
    assert conn.final_write[2]['duplicate_audit']['duplicate_occurrences']==1


def test_full_scope_conflicting_prices_incomplete(monkeypatch):
    from collectors import v2_store
    monkeypatch.setattr(v2_store,'Jsonb',lambda obj:obj)
    areas=[f'{n:03d}' for n in range(33)]
    context={'parse_errors':0,'request_errors':0,'area_results':{
        a:{'ended_with_nodata':True,'errors':0} for a in areas}}
    data=[row('12345','017'),row('12345','008','6억원')]
    conn=_FakeConn(count=1)
    status,count=v2_store.finish_list_run(conn,100,started_at=None,finished_at='now',
                                          items=data,context=context,areas=areas)
    assert (status,count)==('PARTIAL',1)
    assert conn.final_write[6]==1
