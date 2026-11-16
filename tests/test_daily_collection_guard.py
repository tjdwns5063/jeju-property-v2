import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from collectors import kcr_crawling as crawler
from collectors import v2_store

ISOLATED = os.getenv('V2_ISOLATED_LOCK_TEST') == 'YES'
pytestmark = pytest.mark.skipif(not ISOLATED, reason='requires dedicated isolated PostgreSQL')


@pytest.fixture
def env(monkeypatch, tmp_path):
    for key, value in {'PGHOST':'127.0.0.1', 'PGPORT':'55439', 'PGDATABASE':'jeju_property_v2',
                       'PGUSER':'jeju_v2', 'PGPASSWORD':'isolated-test-only',
                       'V2_COLLECTOR_WRITE_ENABLED':'YES', 'V2_LIST_LOCK_FILE':str(tmp_path/'lock')}.items():
        monkeypatch.setenv(key, value)
    return str(tmp_path/'lock')


def test_shared_lock_and_lost_session_block_second_until_exit(env):
    with v2_store.ListCollectionGuard(env) as first:
        with pytest.raises(v2_store.ListCollectionBusy):
            with v2_store.ListCollectionGuard(env): pass
        first.conn.close()
        with pytest.raises(v2_store.ListCollectionLockLost): first.check()
        with pytest.raises(v2_store.ListCollectionBusy):
            with v2_store.ListCollectionGuard(env): pass
    with v2_store.ListCollectionGuard(env) as after: after.check()


def test_killed_owner_releases_both_locks(env):
    code = ('import sys,time; from collectors.v2_store import ListCollectionGuard; '
            'g=ListCollectionGuard(sys.argv[1]); g.__enter__(); print("READY",flush=True); time.sleep(300)')
    proc = subprocess.Popen([sys.executable,'-u','-c',code,env], stdout=subprocess.PIPE,text=True,env=os.environ.copy())
    try:
        assert proc.stdout.readline().strip() == 'READY'
        with pytest.raises(v2_store.ListCollectionBusy):
            with v2_store.ListCollectionGuard(env): pass
        proc.kill(); proc.wait(timeout=10)
        with v2_store.ListCollectionGuard(env) as guard: guard.check()
    finally:
        if proc.poll() is None: proc.kill(); proc.wait()


def test_db_failure_prevents_lock(env,monkeypatch):
    monkeypatch.setenv('PGPORT','1')
    with pytest.raises(Exception):
        with v2_store.ListCollectionGuard(env): pass


def test_two_complete_runs_and_partial_preserve_all_memberships(env,monkeypatch):
    at=datetime(2026,11,16,12,0,tzinfo=timezone.utc)
    item={'source_offer_id':'123456','raw_html':'<li>fixture</li>','raw_title':'sample',
          'raw_price':'1억','raw_area':'84','raw_floor':'1','area_id':'000',
          'kcr_apt_idx':None,'trade_type':'매매'}
    areas=crawler.AREAID2_CODES
    def fetch(*,areas,max_pages,delay,guard):
        guard.check()
        context={'parse_errors':0,'request_errors':0,'area_results':{a:{'ended_with_nodata':True,'errors':0} for a in areas}}
        if fetch.partial: context['area_results'][areas[-1]]['ended_with_nodata']=False
        return [item],context,at,at
    fetch.partial=False
    monkeypatch.setattr(crawler,'fetch_listings',fetch)
    first=crawler.main(['--apply'])['write_result']
    second=crawler.main(['--apply'])['write_result']
    fetch.partial=True
    third=crawler.main(['--apply'])['write_result']
    assert [first['status'],second['status'],third['status']]==['COMPLETED','COMPLETED','PARTIAL']
    with v2_store.db_connect() as conn:
        rows=conn.execute('SELECT run_id,count(*) AS n FROM v2.listing_observation WHERE run_id=ANY(%s) GROUP BY run_id ORDER BY run_id',([first['run_id'],second['run_id'],third['run_id']],)).fetchall()
        assert len(rows)==3 and all(r['n']==1 for r in rows)
        latest=conn.execute("SELECT run_id FROM v2.daily_complete_list_run WHERE day='2026-11-16'").fetchone()
        assert latest['run_id']==second['run_id']


def test_database_advisory_lock_blocks_distinct_local_lock_paths(env,tmp_path):
    with v2_store.ListCollectionGuard(env):
        with pytest.raises(v2_store.ListCollectionBusy):
            with v2_store.ListCollectionGuard(str(tmp_path/'another-lock')): pass


def test_lost_lock_records_failed_without_observation(env,monkeypatch):
    def fail(*,areas,max_pages,delay,guard):
        guard.conn.close()
        guard.check()
    monkeypatch.setattr(crawler,'fetch_listings',fail)
    with pytest.raises(v2_store.ListCollectionLockLost): crawler.main(['--apply'])
    with v2_store.db_connect() as conn:
        row=conn.execute("SELECT id,status FROM v2.crawl_run ORDER BY id DESC LIMIT 1").fetchone()
        assert row['status']=='FAILED'
        assert conn.execute('SELECT count(*) AS n FROM v2.listing_observation WHERE run_id=%s',(row['id'],)).fetchone()['n']==0


def test_daily_view_uses_kst_at_midnight(env):
    from datetime import timedelta
    one=datetime(2026,11,18,14,59,59,tzinfo=timezone.utc)
    two=one+timedelta(seconds=1)
    with v2_store.db_connect() as conn:
        ids=[]
        for i,instant in enumerate((one,two)):
            row=conn.execute("""INSERT INTO v2.crawl_run(provider,kind,run_key,scope_json,status,
                is_scope_complete,expected_scope_count,completed_scope_count,source_row_count,
                imported_row_count,distinct_offer_count,error_count,finished_at)
                VALUES('KCR','LIST_COLLECTION',%s,'{}','COMPLETED',true,33,33,0,0,0,0,%s)
                RETURNING id""",(f'isolated-midnight-{time.time_ns()}-{i}',instant)).fetchone()
            ids.append(row['id'])
        conn.commit()
        rows=conn.execute("SELECT day,run_id FROM v2.daily_complete_list_run WHERE run_id=ANY(%s) ORDER BY day",(ids,)).fetchall()
        assert [str(r['day']) for r in rows]==['2026-11-18','2026-11-19']
