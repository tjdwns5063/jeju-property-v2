"""Offline API behavior test. SQL view correctness requires PostgreSQL integration."""
from contextlib import contextmanager
from datetime import date

from fastapi.testclient import TestClient

from app.main import app
from app.api import v2_molit


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeMolitConnection:
    def execute(self, sql, params=None):
        if "ORDER BY t.contract_date DESC" in sql:
            return Result([{"region_code": "50110", "apt_seq": "50110-2909",
                            "apt_name": "노형뜨란채", "umd_nm": "노형동", "jibun": "2583-1"}])
        if "max(contract_date) AS day" in sql:
            return Result([{"day": date(2026, 11, 15)}])
        if "SELECT contract_date, deal_amount_krw" in sql:
            assert "v2.transaction_eligible_sale" in sql
            assert "abs(exclu_use_ar-%s)<=%s" in sql
            return Result([
                {"contract_date": date(2026, 10, 10), "deal_amount_krw": 300_000_000},
                {"contract_date": date(2026, 11, 10), "deal_amount_krw": 320_000_000},
            ])
        raise AssertionError(sql[:200])


@contextmanager
def fake_connection():
    yield FakeMolitConnection()


def test_molit_history_does_not_need_kcr_mapping(monkeypatch):
    monkeypatch.setattr(v2_molit, 'connection', fake_connection)
    response = TestClient(app).get(
        '/api/v2/molit/complexes/50110/50110-2909/history?area_m2=84.67&days=70')
    assert response.status_code == 200
    doc = response.json()
    assert doc['sample_count'] == 2
    assert doc['source']['apt_seq'] == '50110-2909'
    assert doc['items'][-1]['month'] == '2026-11'
    assert doc['items'][-1]['median_krw'] == '320000000'
    assert 'identity' not in doc


def test_molit_region_code_is_validated():
    response = TestClient(app).get(
        '/api/v2/molit/complexes/NOPE/50110-2909/history?area_m2=84.67')
    assert response.status_code == 422
