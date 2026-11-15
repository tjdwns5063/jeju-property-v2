"""Tests: GREEN promotion is not a part of an apartment name; no DB writes."""

from contextlib import contextmanager

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import v2_unlinked


def test_green_promotion_extracted_without_changing_raw_title():
    raw = '그린 부영1차 105동'
    display, promotion = v2_unlinked._title_parts(raw)
    assert raw == '그린 부영1차 105동'
    assert display == '부영1차 105동'
    assert promotion == '그린 (우대매물 표시)'
    assert v2_unlinked._name_key(raw, listing_title=True) == v2_unlinked._name_key('부영1차')


def test_only_separate_green_word_is_promotion():
    assert v2_unlinked._title_parts('그린파크 101동') == ('그린파크 101동', None)
    assert v2_unlinked._title_parts('그린하우스') == ('그린하우스', None)
    assert v2_unlinked._title_parts(None) == ('', None)
    assert v2_unlinked._title_parts('  그린   한일베라체 109동 ') == (
        '한일베라체 109동', '그린 (우대매물 표시)')


def test_green_promotion_not_required_for_name_hints():
    row = dict(source_offer_id='89226410', title='그린 부영1차 105동', area_code='003',
        issue='MISSING_SOURCE_ID', raw_current_complex_id=None,
        legacy_confirmed_link=False)
    complexes = [dict(primary_kcr_apt_idx='1037892', name='부영1차', address='제주시 노형동')]
    out = v2_unlinked._name_hints([row], complexes)
    assert out[0]['title'] == '그린 부영1차 105동'
    assert out[0]['display_title'] == '부영1차 105동'
    assert out[0]['same_title_complexes'][0]['kcr_apt_idx'] == '1037892'
    assert out[0]['promotion_label']


def test_green_hint_is_not_identity_confirmation():
    row = dict(source_offer_id='89226410', title='그린 부영1차 105동', area_code='003',
        issue='MISSING_SOURCE_ID', raw_current_complex_id=None,
        legacy_confirmed_link=False)
    out = v2_unlinked._name_hints([row], [dict(primary_kcr_apt_idx='100', name='부영1차', address='')])
    assert out[0]['issue'] == 'MISSING_SOURCE_ID'
    assert all('미확정' in clue or '그린' in clue for clue in out[0]['clues'])


def test_read_only_page_and_green_filter(monkeypatch):
    executed = []
    sample = dict(listing_id=1, source_offer_id='89226410', observed_day=None, run_finished_at=None,
        listing_complex_id=None, source_complex_id=None, raw_current_complex_id=None,
        observation_version_complex_id=None, area_code='003', title='그린 부영1차 105동',
        current_raw_price='7억6,000만원', current_raw_area='102㎡', current_raw_floor='5층',
        observed_price=None, observed_area=None, trade_type=None, source_area_id=None,
        price_provenance=None, legacy_confirmed_link=False, issue='MISSING_SOURCE_ID')

    class FakeResult:
        def __init__(self, rows): self.rows=rows
        def fetchall(self): return self.rows
        def fetchone(self): return self.rows[0]

    class FakeConnection:
        def execute(self, sql, params=()):
            executed.append(sql)
            assert not any(sql.lstrip().upper().startswith(k) for k in ('UPDATE','DELETE','INSERT','ALTER','DROP'))
            if 'COUNT(*) AS n FROM classified' in sql:
                assert "~ '^그린[[:space:]]+'" in sql
                return FakeResult([{'n':1}])
            if 'SELECT * FROM classified' in sql:
                return FakeResult([sample])
            if 'FROM v2.complex WHERE' in sql:
                return FakeResult([{'primary_kcr_apt_idx':'1037892','name':'부영1차','address':'제주시 노형동'}])
            if 'FROM v2.listing l' in sql:
                return FakeResult([])
            raise AssertionError(sql)

    @contextmanager
    def fake_connection():
        yield FakeConnection()

    monkeypatch.setattr(v2_unlinked, 'connection', fake_connection)
    app=FastAPI();app.include_router(v2_unlinked.router)
    client=TestClient(app)
    p=client.get('/investigate/unlinked')
    assert p.status_code==200
    assert '그린 · 우대매물' in p.text
    r=client.get('/api/v2/investigate/unlinked/items',params={'scope':'raw','promotion':'GREEN'})
    assert r.status_code==200,r.text
    body=r.json()
    assert body['total']==1
    assert body['items'][0]['display_title']=='부영1차 105동'
    assert body['items'][0]['title']=='그린 부영1차 105동'
    assert len(executed)==4
