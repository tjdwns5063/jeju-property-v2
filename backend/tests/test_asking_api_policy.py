from contextlib import contextmanager
from datetime import datetime

from fastapi.testclient import TestClient

from app.main import app
from app import main
from app.api import v2_prices
from app.domain.rules import KST


class Cursor:
    def __init__(self, rows): self.rows = rows
    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return self.rows


class DB:
    def execute(self, sql, params=None):
        day = datetime.now(KST).date()
        if 'FROM v2.complex WHERE primary_kcr_apt_idx' in sql:
            return Cursor([{'id':1, 'primary_kcr_apt_idx':'100', 'name':'A', 'address':None}])
        if 'AS complexes' in sql: return Cursor([{'latest_complete_list_day':day}])
        if 'max(day)' in sql: return Cursor([{'day':day}])
        if 'SELECT run_id, finished_at' in sql: return Cursor([{'run_id':51, 'finished_at':datetime.now(KST)}])
        if 'SELECT day,run_id FROM' in sql: return Cursor([{'run_id':51, 'day':day}])
        if 'FROM v2.complex_mapping' in sql: return Cursor([])
        raise AssertionError(sql)


@contextmanager
def fake_connection():
    yield DB()


def test_three_apis_use_the_same_included_observations(monkeypatch):
    rows = [dict(run_id=51, price_amount_krw=300, exclusion_reason=None, source_complex_id='100', source_area_id='a'),
            dict(run_id=51, price_amount_krw=100, exclusion_reason='SOURCE_UNVERIFIED', source_complex_id='100', source_area_id='b')]
    for module in (main, v2_prices):
        monkeypatch.setattr(module, 'connection', fake_connection)
        monkeypatch.setattr(module, 'classify_run', lambda conn, run, **kwargs: rows)
        monkeypatch.setattr(module, 'classify_runs', lambda conn, runs, **kwargs: rows)
        monkeypatch.setattr(module, 'select_area', lambda *args: 'a')
    client = TestClient(app)
    daily = client.get('/api/v2/complexes/kcr/100/asking-days?area_m2=84.9&days=1').json()
    compare = client.get('/api/v2/complexes/kcr/100/comparison?area_m2=84.9').json()
    quality = client.get('/api/v2/data-quality').json()
    assert daily['days'][0]['sample_size'] == compare['asking']['sample_count'] == 1
    assert daily['days'][0]['median_krw'] == compare['asking']['median_krw'] == '300'
    assert compare['asking_policy_version'] == quality['asking_policy_version'] == 'kcr-asking-detail-area-2026-11'
    assert quality['asking_decisions'] == {'INCLUDED':1, 'SOURCE_UNVERIFIED':1}
    assert quality['asking_area_age_days'] == {'100': {'a': 0}}


def test_evidence_limit_is_bounded():
    client = TestClient(app)
    assert client.get('/api/v2/data-quality/runs/51/observations?limit=1001').status_code == 422


def test_daily_listing_details_only_include_same_area_and_policy(monkeypatch):
    rows = [dict(price_amount_krw=300, exclusion_reason=None, source_complex_id='100', source_area_id='a', source_offer_id='1', exclusive_area_m2=84.9,
                 area_basis='DETAIL_EXCLUSIVE', area_detail_payload_id=123, area_detail_fetched_at=None),
            dict(price_amount_krw=100, exclusion_reason='SOURCE_UNVERIFIED', source_complex_id='100', source_area_id='a', source_offer_id='2', exclusive_area_m2=84.9),
            dict(price_amount_krw=200, exclusion_reason=None, source_complex_id='100', source_area_id='b', source_offer_id='3', exclusive_area_m2=84.9)]
    class DayDB(DB):
        def execute(self, sql, params=None):
            if 'SELECT run_id FROM v2.daily_complete_list_run' in sql:
                return Cursor([{'run_id': 51}])
            return super().execute(sql, params)
    @contextmanager
    def db():
        yield DayDB()
    monkeypatch.setattr(main, 'connection', db)
    monkeypatch.setattr(main, 'classify_run', lambda *args, **kwargs: rows)
    monkeypatch.setattr(main, 'select_area', lambda *args: 'a')
    response = TestClient(app).get('/api/v2/complexes/kcr/100/asking-listings?day=2026-11-19&area_m2=84.9&source_area_id=a')
    assert response.status_code == 200
    assert response.json()['items'] == [{'source_offer_id': '1', 'price_amount_krw': '300', 'exclusive_area_m2': '84.9',
        'area_basis': 'DETAIL_EXCLUSIVE', 'area_detail_payload_id': 123, 'area_detail_fetched_at': None}]
    assert response.json()['sample_size'] == 1
