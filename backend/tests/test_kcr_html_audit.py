from __future__ import annotations

import importlib
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
audit = importlib.import_module('app.api.v2_kcr_html_audit')

GOOD = '''<html><body><div class="brief_infosection"><div class="sd_info"><div class="dt_section">가동</div></div></div>
<input type="hidden" id="aptIdx" value="1038026" />
<input id="offer_idx" value="88006350"><div id="imageViewerTitle">삼화부영5차</div>
<a href="/offer?type=apt_info&amp;apt_idx=1038026">단지정보</a></body></html>'''
NO_ID = '''<html><body><div class="brief_infosection"><div class="sd_info">
<div class="dt_section">한일베라체</div></div></div>
<input id="offer_idx" value="79407670"><div id="imageViewerTitle">한일베라체</div>
<script>alert('hello');</script></body></html>'''


def test_inspector_finds_explicit_id_and_structure():
    r = audit.inspect_structure(GOOD)
    f = {x['key']: x for x in r['features']}
    assert r['candidate_ids'] == ['1038026']
    assert f['input#aptIdx']['count'] == 1
    assert f['a[href*=apt_info]']['count'] == 1
    assert f['.brief_infosection .sd_info']['count'] == 1
    assert f['input#offer_idx']['count'] == 1
    assert f['#imageViewerTitle']['count'] == 1
    assert f['.dt_section']['count'] == 1


def test_no_id_is_not_inferred_from_title_or_offer():
    r = audit.inspect_structure(NO_ID)
    assert r['candidate_ids'] == []
    f = {x['key']: x for x in r['features']}
    assert f['input#aptIdx']['count'] == 0
    assert f['input#offer_idx']['count'] == 1


def test_script_literal_id_and_data_attribute():
    r = audit.inspect_structure('''<div data-apt_idx="1045337"></div>
      <script>var aptIdx = "1045337";</script>''')
    f = {x['key']: x for x in r['features']}
    assert r['candidate_ids'] == ['1045337']
    assert f['[data-apt_idx]']['count'] == 1
    assert f['script aptIdx/apt_idx']['count'] == 1


def test_conflicting_ids_remain_visible_for_manual_review():
    r = audit.inspect_structure('''<input id="aptIdx" value="1038026">
        <a href="?type=apt_info&amp;apt_idx=1038025">단지정보</a>''')
    assert r['candidate_ids'] == ['1038025', '1038026']


def test_missing_db_lookup_returns_404(monkeypatch):
    class Conn:
        def execute(self, sql, params=()):
            return self
        def fetchone(self):
            return None
    @contextmanager
    def connect():
        yield Conn()
    monkeypatch.setattr(audit,'connection',connect)
    app=FastAPI();app.include_router(audit.router)
    client=TestClient(app)
    assert client.get('/api/v2/kcr-html-audit/offer/abc').status_code==400
    assert client.get('/api/v2/kcr-html-audit/offer/89375021').status_code==404


def test_index_excludes_untried_from_cases(monkeypatch):
    now=datetime(2026,11,15,14,20,tzinfo=timezone.utc)
    def mk(offer, status, complex_id, html):
        return dict(list_day='2026-11-15',listing_id=int(offer), source_offer_id=offer,
                    source_complex_id=complex_id,title='테스트 '+offer,area_code='024',
                    status=status,parsed_complex_id=complex_id,attempt_count=1 if status else None,
                    last_http_status=200 if status else None,last_attempt_at=now if status else None,
                    next_retry_at=None,parser_version='test',detail_payload_id=1 if html else None,
                    has_html=html,detail_sha256='0'*64 if html else None,
                    detail_length=200 if html else None, detail_fetched_at=now if html else None)
    rows=[mk('89373796','FETCHED_WITH_COMPLEX','1045337',True),
          mk('79407670','FETCHED_WITHOUT_COMPLEX',None,True),
          mk('89375596','HTTP_404',None,False),mk('89370000',None,None,False)]
    class Conn:
        def execute(self,*a):return self
        def fetchall(self):return rows
    @contextmanager
    def connect():yield Conn()
    monkeypatch.setattr(audit,'connection',connect)
    app=FastAPI();app.include_router(audit.router)
    client=TestClient(app)
    res=client.get('/api/v2/kcr-html-audit/index')
    assert res.status_code==200
    data=res.json()
    assert data['current_offers']==4
    assert data['missing_id']==3
    assert data['untried']==1
    assert len(data['cases'])==3
    assert data['status_counts']['HTTP_404']==1


def test_html_page_no_direct_rendering_of_raw_html():
    source=(Path(__file__).resolve().parents[1]/'app/static/kcr-html-audit.html').read_text('utf-8')
    assert 'pre.textContent' in source
    assert 'audit_offer' not in source  # no server-side functionality injected into page
    assert 'innerHTML' not in source
    assert 'fetch(' in source


def test_page_served_without_embedding_remote_html():
    app=FastAPI();app.include_router(audit.router)
    response=TestClient(app).get('/investigate/kcr-html')
    assert response.status_code==200
    assert '제주교차로 상세 HTML 구조 비교' in response.text
    assert "base-uri 'none'" in response.headers['content-security-policy']
