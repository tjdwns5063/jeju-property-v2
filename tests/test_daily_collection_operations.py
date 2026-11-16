from datetime import datetime, timezone
from unittest.mock import patch

import pytest
import requests
from collectors.kcr_crawling import fetch_listings
from scripts.check_daily_kcr import evaluate, main


def test_retry_then_complete_without_extra_requests(monkeypatch):
    class Response:
        ok=True
        text='<li class="nodata"></li>'
        def raise_for_status(self): pass
    class Session:
        calls=0
        def get(self,*args,**kwargs):
            self.calls += 1
            if self.calls == 1: raise requests.Timeout()
            return Response()
    monkeypatch.setattr('collectors.kcr_crawling.time.sleep',lambda _:None)
    session=Session()
    rows, result, _, _ = fetch_listings(session=session, areas=('000',),delay=0)
    assert rows==[] and session.calls==2 and result['request_errors']==0
    assert result['area_results']['000']['ended_with_nodata']


def test_network_failure_marks_area_incomplete(monkeypatch):
    class Session:
        def get(self,*args,**kwargs): raise requests.Timeout()
    monkeypatch.setattr('collectors.kcr_crawling.time.sleep',lambda _:None)
    _, result, _, _ = fetch_listings(session=Session(),areas=('000',),delay=0)
    assert result['request_errors']==1 and result['area_results']['000']['errors']==1
    assert not result['area_results']['000']['ended_with_nodata']


def test_guard_loss_stops_before_http_request():
    class Guard:
        def check(self): raise RuntimeError('lock lost')
    class Session:
        def get(self,*args,**kwargs): pytest.fail('HTTP must not start')
    with pytest.raises(RuntimeError,match='lock lost'):
        fetch_listings(session=Session(),areas=('000',),delay=0,guard=Guard())


def test_monitor_kst_midnight_and_missing():
    payload={'asking_days':[{'date':'2026-11-16','run_id':52,'observation_count':7845}]}
    assert evaluate(payload,datetime(2026,11,16,14,59,tzinfo=timezone.utc))[0]=='COMPLETE'
    assert evaluate(payload,datetime(2026,11,16,15,0,tzinfo=timezone.utc))[0]=='MISSING'


def test_monitor_detects_docker_or_api_unavailable(monkeypatch,capsys):
    monkeypatch.setattr('scripts.check_daily_kcr.urlopen',lambda *a,**k: (_ for _ in ()).throw(OSError('offline')))
    assert main([])==2
    assert 'UNAVAILABLE' in capsys.readouterr().err


def test_monitor_checks_a_past_missing_day():
    from datetime import date
    payload={'asking_days':[{'date':'2026-11-18','run_id':60,'observation_count':1}]}
    assert evaluate(payload,datetime(2026,11,18,23,0,tzinfo=timezone.utc),date(2026,11,17))[0]=='MISSING'


def test_dry_run_also_obtains_lock_before_fetch(monkeypatch):
    from collectors import kcr_crawling as crawler
    from collectors.v2_store import ListCollectionBusy
    class Busy:
        def __init__(self, path): pass
        def __enter__(self): raise ListCollectionBusy('busy')
        def __exit__(self, *args): pass
    monkeypatch.setattr(crawler, 'ListCollectionGuard', Busy)
    monkeypatch.setattr(crawler, 'fetch_listings', lambda **kw: pytest.fail('must not request HTTP'))
    with pytest.raises(ListCollectionBusy): crawler.main([])
