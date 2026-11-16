"""Offline route/response tests with a fake V2 cursor; NOT a Postgres SQL test."""
from contextlib import contextmanager
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api import v2_prices


@pytest.fixture(autouse=True)
def asking_policy_fakes(monkeypatch):
    monkeypatch.setattr(v2_prices, "select_area", lambda *args: "area-1")
    monkeypatch.setattr(v2_prices, "classify_run", lambda conn, run, **kwargs: [
        {"price_amount_krw": 300, "exclusion_reason": None, "source_complex_id": "100", "source_area_id": "area-1"}
        for _ in range(3)])


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeDB:
    def __init__(self, *, has_run=True, mapped=False, has_complex=True):
        self.has_run = has_run
        self.mapped = mapped
        self.has_complex = has_complex
        self.transaction_query_called = False

    def execute(self, sql, params=None):
        if "FROM v2.complex WHERE primary_kcr_apt_idx=%s" in sql:
            rows = [{"id": 5, "primary_kcr_apt_idx": "100",
                     "name": "샘플단지", "address": "제주도 제주시 노형동 100"}] if self.has_complex else []
        elif "max(day) AS day" in sql:
            rows = [{"day": date(2026, 11, 15)}]
        elif "SELECT run_id, finished_at FROM v2.daily_complete_list_run" in sql:
            rows = [{"run_id": 9, "finished_at": datetime(2026, 11, 15, tzinfo=timezone.utc)}] if self.has_run else []
        elif "FROM v2.listing_observation o" in sql:
            rows = [{"price_amount_krw": 300}, {"price_amount_krw": 300},
                    {"price_amount_krw": 300}]
            assert "o.source_complex_id=%s" in sql  # never join historical asks to latest listing hint
        elif "FROM v2.complex_mapping" in sql:
            rows = [{"region_code": "50110", "apt_seq": "50110-1"}] if self.mapped else []
        elif "FROM v2.transaction_eligible_sale" in sql:
            self.transaction_query_called = True
            rows = [{"deal_amount_krw": 200}, {"deal_amount_krw": 200},
                    {"deal_amount_krw": 200}]
        else:
            raise AssertionError(f"Unexpected SQL: {sql[:150]}")
        return FakeCursor(rows)


@contextmanager
def fake_connection(db):
    yield db


def test_unmapped_is_not_compared(monkeypatch):
    db = FakeDB(mapped=False)
    monkeypatch.setattr(v2_prices, "connection", lambda: fake_connection(db))
    response = TestClient(app).get('/api/v2/complexes/kcr/100/comparison?area_m2=84.9')
    assert response.status_code == 200
    doc = response.json()
    assert doc['asking']['sample_count'] == 3
    assert doc['status'] == 'NO_CONFIRMED_MOLIT_MAPPING'
    assert doc['gap_percent'] is None
    assert db.transaction_query_called is False


def test_confirmed_only_and_90_day_window(monkeypatch):
    db = FakeDB(mapped=True)
    monkeypatch.setattr(v2_prices, "connection", lambda: fake_connection(db))
    response = TestClient(app).get('/api/v2/complexes/kcr/100/comparison?area_m2=84.9&window_days=90')
    assert response.status_code == 200
    doc = response.json()
    assert doc['status'] == 'COMPARABLE'
    assert doc['gap_percent'] == '50'
    assert doc['reference_date'] == '2026-11-15'
    assert doc['transaction_start_date'] == '2026-08-18'
    assert db.transaction_query_called is True


def test_nonobserved_day_not_filled(monkeypatch):
    db = FakeDB(has_run=False, mapped=True)
    monkeypatch.setattr(v2_prices, "connection", lambda: fake_connection(db))
    doc = TestClient(app).get('/api/v2/complexes/kcr/100/comparison?area_m2=84.9').json()
    assert doc['status'] == 'NO_COMPLETE_LIST_RUN_ON_DATE'
    assert doc['asking_run_id'] is None
    assert doc['asking']['sample_count'] == 0
    assert db.transaction_query_called is False


def test_unknown_kcr_and_bad_window(monkeypatch):
    db = FakeDB(has_complex=False)
    monkeypatch.setattr(v2_prices, "connection", lambda: fake_connection(db))
    client = TestClient(app)
    assert client.get('/api/v2/complexes/kcr/100/comparison?area_m2=84.9').status_code == 404
    assert client.get('/api/v2/complexes/kcr/100/comparison?area_m2=84.9&window_days=91').status_code == 422
