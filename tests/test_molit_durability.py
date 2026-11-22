import os
import xml.etree.ElementTree as ET

import pytest

from collectors import molit_transactions as m

pytestmark = pytest.mark.skipif(os.getenv('V2_TRANSACTION_ISOLATED_TEST') != 'YES', reason='isolated restored database required')


def page(number, total, values):
    items = ''.join(f'<item><sggCd>50110</sggCd><dealYear>2004</dealYear><dealMonth>1</dealMonth><dealDay>5</dealDay><dealAmount>{value}</dealAmount><excluUseAr>84.1</excluUseAr><floor>3</floor><aptNm>fixture</aptNm></item>' for value in values)
    return f'<response><header><resultCode>00</resultCode></header><body><items>{items}</items><numOfRows>1</numOfRows><pageNo>{number}</pageNo><totalCount>{total}</totalCount></body></response>'.encode()


class Response:
    status_code = 200
    def __init__(self, content): self.content = content
    def raise_for_status(self): pass


class Session:
    def get(self, url, params, **kwargs):
        return Response(page(params['pageNo'], 2, ['10000']))


@pytest.fixture
def conn():
    import psycopg
    from psycopg.rows import dict_row
    c = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
    yield c
    c.close()


def pointer(conn):
    row = conn.execute("SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month='200401'").fetchone()
    conn.commit()
    return row['current_snapshot_id'] if row else None


class Broken:
    def __init__(self, conn, target): self.c, self.info, self.target = conn, conn.info, target
    def transaction(self): return self.c.transaction()
    def rollback(self): return self.c.rollback()
    def execute(self, query, *args):
        if self.target in query:
            self.target = None
            return self.c.execute('SELECT 1/0')
        return self.c.execute(query, *args)


@pytest.mark.parametrize('target', ['INSERT INTO v2.transaction_month_snapshot', 'INSERT INTO v2.transaction_row', "SET status='COMPLETED',expected_count", 'SET current_snapshot_id='])
def test_failure_preserves_pointer_and_replays(conn, tmp_path, target):
    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    m.store_month(conn,'50110','200401','REFRESH','key',**kw)
    before = pointer(conn)
    with pytest.raises(Exception):
        m.store_month(Broken(conn,target),'50110','200401','REFRESH','key',**kw)
    assert pointer(conn) == before
    directories = sorted(tmp_path.iterdir(), key=lambda p: p.stat().st_mtime_ns)
    failed = directories[-1]
    assert len(list(failed.glob('page-*.json'))) == 2
    replay = dict(kw, replay_run=failed.name)
    assert m.store_month(conn,'50110','200401','REFRESH','unused',**replay)['status'] == 'COMPLETED'
    current = pointer(conn)
    assert current != before
    assert conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s',(current,)).fetchone()['n'] == 2
    conn.commit()
    assert m.store_month(conn,'50110','200401','REFRESH','unused',**replay)['status'] == 'ALREADY_COMPLETED'
    assert pointer(conn) == current


def test_actual_connection_loss_then_replay(conn, tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    m.store_month(conn,'50110','200401','REFRESH','key',**kw)
    before = pointer(conn)
    class Disconnect(Broken):
        def execute(self, query, *args):
            if 'SET current_snapshot_id=' in query:
                killer=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',autocommit=True)
                killer.execute('SELECT pg_terminate_backend(%s)',(self.c.info.backend_pid,))
                killer.close()
            return self.c.execute(query, *args)
    with pytest.raises(psycopg.Error):
        m.store_month(Disconnect(conn,''),'50110','200401','REFRESH','key',**kw)
    failed = max(tmp_path.iterdir(), key=lambda p:p.stat().st_mtime_ns)
    assert len(list(failed.glob('page-*.json'))) == 2
    fresh=psycopg.connect(host='127.0.0.1',port=55440,dbname='jeju_property_v2',user='jeju_v2',password='isolated-only',row_factory=dict_row)
    try:
        assert pointer(fresh) == before
        assert m.store_month(fresh,'50110','200401','REFRESH','unused',replay_run=failed.name,**kw)['status'] == 'COMPLETED'
        assert pointer(fresh) != before
    finally:
        fresh.close()


def test_spool_failure_stops_before_database_write(conn, tmp_path, monkeypatch):
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    before=pointer(conn)
    runs = conn.execute('SELECT count(*) AS n FROM v2.transaction_backfill_run').fetchone()['n']
    conn.commit()
    def fail(*args): raise OSError('simulated full disk')
    monkeypatch.setattr(Spool,'response',fail)
    with pytest.raises(OSError):
        m.store_month(conn,'50110','200401','REFRESH','key',page_size=1,spool_root=tmp_path,session=Session(),sleep=lambda _:None,request_delay=0)
    assert pointer(conn) == before
    assert conn.execute('SELECT count(*) AS n FROM v2.transaction_backfill_run').fetchone()['n'] == runs
    conn.commit()


def test_commit_acknowledgement_lost_replay_reconciles(conn, tmp_path):
    from contextlib import contextmanager
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    before = pointer(conn)
    class LostAcknowledgement(Broken):
        @contextmanager
        def transaction(self):
            with self.c.transaction():
                yield
            raise ConnectionError('commit acknowledgement lost')
    with pytest.raises(ConnectionError):
        m.store_month(LostAcknowledgement(conn, 'never matches SQL'), '50110', '200401', 'REFRESH', 'key', **kw)
    journal = next(tmp_path.iterdir())
    source = Spool(tmp_path, journal.name)
    assert source.read('status.json')['status'] == 'FAILED'
    committed = pointer(conn)
    assert str(committed) == journal.name and committed != before
    count = conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (committed,)).fetchone()['n']
    conn.commit()
    assert count == 2 and len(source.pages()) == 2
    assert m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', replay_run=journal.name, **kw)['status'] == 'ALREADY_COMPLETED'
    assert source.read('status.json')['status'] == 'COMPLETED'
    assert pointer(conn) == committed
    assert conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (committed,)).fetchone()['n'] == count
    conn.commit()


def test_partial_pages_cannot_replay(conn, tmp_path):
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    before = pointer(conn)
    class PartialSession:
        def get(self, url, params, **kwargs):
            if params['pageNo'] == 2:
                raise RuntimeError('interrupted after first page')
            return Response(page(1, 2, ['10000']))
    kw = dict(page_size=1, spool_root=tmp_path, session=PartialSession(), sleep=lambda _: None, request_delay=0)
    with pytest.raises(RuntimeError):
        m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', **kw)
    journal = next(tmp_path.iterdir())
    assert len(Spool(tmp_path, journal.name).pages()) == 1
    assert not (journal / 'fetch-complete.json').exists()
    with pytest.raises(FileNotFoundError):
        m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', replay_run=journal.name, **kw)
    assert pointer(conn) == before


def test_spool_root_is_required(conn):
    before = pointer(conn)
    with pytest.raises(ValueError):
        m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', session=Session())
    assert pointer(conn) == before


def test_sigkill_after_fetch_replays(conn, tmp_path):
    import multiprocessing
    import os
    import signal
    import psycopg
    from psycopg.rows import dict_row
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    before = pointer(conn)
    receive, send = multiprocessing.get_context('fork').Pipe(duplex=False)
    def child():
        c = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
        class PauseBeforeDB:
            def __init__(self): self.info = c.info
            def transaction(self):
                send.send('fetch-complete')
                signal.pause()
                return c.transaction()
            def execute(self, *args): return c.execute(*args)
            def rollback(self): return c.rollback()
        m.store_month(PauseBeforeDB(), '50110', '200401', 'REFRESH', 'unused', page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    process = multiprocessing.get_context('fork').Process(target=child)
    process.start()
    try:
        assert receive.poll(10) and receive.recv() == 'fetch-complete'
        os.kill(process.pid, signal.SIGKILL)
        process.join(10)
        assert process.exitcode == -signal.SIGKILL
        journal = next(tmp_path.iterdir())
        spool = Spool(tmp_path, journal.name)
        assert spool.read('fetch-complete.json')['complete'] and len(spool.pages()) == 2
        assert pointer(conn) == before
        result = m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', page_size=1, spool_root=tmp_path, replay_run=journal.name, sleep=lambda _: None, request_delay=0)
        assert result['status'] == 'COMPLETED' and str(pointer(conn)) == journal.name
    finally:
        if process.is_alive():
            process.kill()
            process.join()


def test_concurrent_new_checkpoints_allocate_distinct_ids(conn, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import psycopg
    from psycopg.rows import dict_row
    tmp_path.chmod(0o700)
    for year in range(1900, 2000):
        months = [f'{year}02', f'{year}03']
        existing = conn.execute("SELECT count(*) AS n FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month=ANY(%s)", (months,)).fetchone()['n']
        conn.commit()
        if existing == 0:
            break
    else:
        pytest.fail('No unused fixture months')
    barrier = Barrier(2, timeout=10)
    class ConcurrentSession:
        def __init__(self, month): self.month = month
        def get(self, url, params, **kwargs):
            n = params['pageNo']
            raw = page(n, 2, ['10000']).replace(b'<dealYear>2004</dealYear>', f'<dealYear>{self.month[:4]}</dealYear>'.encode()).replace(b'<dealMonth>1</dealMonth>', f'<dealMonth>{int(self.month[4:])}</dealMonth>'.encode())
            if n == 2: barrier.wait()
            return Response(raw)
    def collect(month):
        c = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
        try:
            return m.store_month(c, '50110', month, 'REFRESH', 'unused', spool_root=tmp_path, page_size=1, session=ConcurrentSession(month), sleep=lambda _: None, request_delay=0)
        finally: c.close()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(collect, months))
    assert [x['status'] for x in results] == ['COMPLETED', 'COMPLETED']
    rows = conn.execute("SELECT id,current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month=ANY(%s)", (months,)).fetchall()
    assert len(rows) == 2 and len({row['id'] for row in rows}) == 2
    assert {str(row['current_snapshot_id']) for row in rows} == {x['run_id'] for x in results}
    conn.commit()


def test_reconcile_incomplete_and_completed_runs(conn, tmp_path):
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    class PartialSession:
        def get(self, url, params, **kwargs):
            if params['pageNo'] == 2: raise RuntimeError('interrupted')
            return Response(page(1, 2, ['10000']))
    kw = dict(page_size=1, spool_root=tmp_path, sleep=lambda _: None, request_delay=0)
    with pytest.raises(RuntimeError):
        m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', session=PartialSession(), **kw)
    incomplete = next(tmp_path.iterdir())
    assert m.reconcile_run(conn, tmp_path, incomplete.name) == 'INCOMPLETE'
    assert Spool(tmp_path, incomplete.name).read('status.json')['status'] == 'INCOMPLETE'
    assert conn.execute('SELECT status FROM v2.transaction_backfill_run WHERE id=%s', (incomplete.name,)).fetchone()['status'] == 'FAILED'
    conn.commit()
    result = m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', session=Session(), **kw)
    completed = result['run_id']
    assert m.reconcile_run(conn, tmp_path, completed) == 'COMPLETED'
    assert Spool(tmp_path, completed).read('status.json')['status'] == 'COMPLETED'


def test_recovery_commands(conn, tmp_path, monkeypatch, capsys):
    import json
    from collectors.molit_recovery import main
    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    with pytest.raises(Exception):
        m.store_month(Broken(conn, 'INSERT INTO v2.transaction_row'), '50110', '200401', 'REFRESH', 'unused', **kw)
    journal = next(tmp_path.iterdir())
    assert main(['--spool-root', str(tmp_path), '--list']) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing['run_id'] == journal.name and listing['fetch_complete'] and listing['pages'] == 2
    monkeypatch.setenv('MOLIT_RECOVERY_DSN', 'host=127.0.0.1 port=55440 dbname=jeju_property_v2 user=jeju_v2 password=isolated-only')
    assert main(['--spool-root', str(tmp_path), '--reconcile', journal.name]) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'RECOVERY_PENDING'
    assert main(['--spool-root', str(tmp_path), '--replay', journal.name]) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'COMPLETED'
    assert main(['--spool-root', str(tmp_path), '--replay', journal.name]) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'ALREADY_COMPLETED'
    assert str(pointer(conn)) == journal.name


def test_failure_after_first_row_rolls_back_all(conn, tmp_path):
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', **kw)
    before = pointer(conn)
    class AfterFirstRow(Broken):
        def __init__(self, c): super().__init__(c, 'never matches'); self.rows = 0
        def execute(self, query, *args):
            if 'INSERT INTO v2.transaction_row' in query:
                self.rows += 1
                if self.rows == 2: return self.c.execute('SELECT 1/0')
            return self.c.execute(query, *args)
    with pytest.raises(Exception):
        m.store_month(AfterFirstRow(conn), '50110', '200401', 'REFRESH', 'unused', **kw)
    journal = max(tmp_path.iterdir(), key=lambda p: p.stat().st_mtime_ns)
    pages = Spool(tmp_path, journal.name).pages()
    assert len(pages) == 2 and pointer(conn) == before
    assert conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (journal.name,)).fetchone()['n'] == 0
    conn.commit()
    assert m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', replay_run=journal.name, **kw)['status'] == 'COMPLETED'


def test_multiple_pages_preserve_source_order(conn, tmp_path):
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    class OrderedSession:
        def get(self, url, params, **kwargs):
            n = params['pageNo']
            return Response(page(n, 2, [str(10000 + n)]))
    result = m.store_month(conn, '50110', '200401', 'REFRESH', 'unused', page_size=1, spool_root=tmp_path, session=OrderedSession(), sleep=lambda _: None, request_delay=0)
    rows = conn.execute('SELECT item_ordinal,source_item FROM v2.transaction_row WHERE snapshot_id=%s ORDER BY item_ordinal', (result['run_id'],)).fetchall()
    assert [(r['item_ordinal'], r['source_item']['dealAmount']) for r in rows] == [(1, '10001'), (2, '10002')]
    journal = Spool(tmp_path, result['run_id'])
    pages = journal.pages()
    hashes = conn.execute('SELECT raw_hash FROM v2.transaction_source_page WHERE snapshot_id=%s ORDER BY page_number', (result['run_id'],)).fetchall()
    assert [p[0]['sha256'] for p in pages] == [h['raw_hash'] for h in hashes]
    conn.commit()


def test_checkpoint_id_collision_rolls_back_and_replays(conn, tmp_path):
    import psycopg
    from collectors.molit_spool import Spool
    tmp_path.chmod(0o700)
    for year in range(1700, 1800):
        month = f'{year}01'
        found = conn.execute("SELECT 1 FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month=%s", (month,)).fetchone()
        conn.commit()
        if not found: break
    else: pytest.fail('No unused fixture month')
    existing = conn.execute('SELECT id FROM v2.transaction_monthly_checkpoint ORDER BY id LIMIT 1').fetchone()['id']
    conn.commit()
    class OldYearSession:
        def get(self, url, params, **kwargs):
            raw = page(params['pageNo'], 2, ['10000']).replace(b'<dealYear>2004</dealYear>', f'<dealYear>{year}</dealYear>'.encode())
            return Response(raw)
    class Collision(Broken):
        def execute(self, query, *args):
            if query.startswith('INSERT INTO v2.transaction_monthly_checkpoint'):
                _, region, target_month = args[0]
                return self.c.execute(query, (existing, region, target_month))
            return self.c.execute(query, *args)
    kw = dict(page_size=1, spool_root=tmp_path, session=OldYearSession(), sleep=lambda _: None, request_delay=0)
    with pytest.raises(psycopg.errors.UniqueViolation):
        m.store_month(Collision(conn, ''), '50110', month, 'REFRESH', 'unused', **kw)
    journal = next(tmp_path.iterdir())
    assert len(Spool(tmp_path, journal.name).pages()) == 2
    assert conn.execute("SELECT 1 FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month=%s", (month,)).fetchone() is None
    conn.commit()
    assert m.store_month(conn, '50110', month, 'REFRESH', 'unused', replay_run=journal.name, **kw)['status'] == 'COMPLETED'
    cp = conn.execute("SELECT id,current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code='50110' AND contract_month=%s", (month,)).fetchone()
    assert cp['id'] != existing and str(cp['current_snapshot_id']) == journal.name
    conn.commit()


def test_connection_terminated_after_commit_replays_without_duplicate(conn, tmp_path):
    from contextlib import contextmanager
    import psycopg
    from psycopg.rows import dict_row
    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None, request_delay=0)
    class TerminateAfterCommit(Broken):
        @contextmanager
        def transaction(self):
            with self.c.transaction():
                yield
            with psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', autocommit=True) as killer:
                killer.execute('SELECT pg_terminate_backend(%s)', (self.c.info.backend_pid,))
            self.c.execute('SELECT 1')
    with pytest.raises(psycopg.Error):
        m.store_month(TerminateAfterCommit(conn, 'never matches'), '50110', '200401', 'REFRESH', 'unused', **kw)
    journal = next(tmp_path.iterdir())
    fresh = psycopg.connect(host='127.0.0.1', port=55440, dbname='jeju_property_v2', user='jeju_v2', password='isolated-only', row_factory=dict_row)
    try:
        assert str(pointer(fresh)) == journal.name
        count = fresh.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (journal.name,)).fetchone()['n']
        snapshots = fresh.execute('SELECT count(*) AS n FROM v2.transaction_month_snapshot WHERE id=%s', (journal.name,)).fetchone()['n']
        fresh.commit()
        assert count == 2 and snapshots == 1
        assert m.store_month(fresh, '50110', '200401', 'REFRESH', 'unused', replay_run=journal.name, **kw)['status'] == 'ALREADY_COMPLETED'
        assert str(pointer(fresh)) == journal.name
        assert fresh.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (journal.name,)).fetchone()['n'] == 2
        fresh.commit()
    finally: fresh.close()


@pytest.mark.parametrize('legacy', [False, True])
def test_stale_journal_cannot_replace_newer_snapshot(conn, tmp_path, legacy):
    from collectors.molit_monitor import check_spool
    from collectors.molit_spool import Spool

    tmp_path.chmod(0o700)
    kw = dict(page_size=1, spool_root=tmp_path, session=Session(), sleep=lambda _: None)
    before = pointer(conn)
    with pytest.raises(Exception):
        m.store_month(Broken(conn, 'INSERT INTO v2.transaction_row'), '50110', '200401', 'REFRESH', '', **kw)
    journal = next(tmp_path.iterdir())
    source = Spool(tmp_path, journal.name)
    meta = source.read('run.json')
    assert meta['base_snapshot_id'] == (str(before) if before else None)
    assert check_spool(conn, tmp_path)['journals'][0]['status'] == 'RECOVERY_PENDING'
    conn.rollback()
    if legacy:
        meta.pop('base_snapshot_id')
        source.write('run.json', meta)
    original_pages = source.pages()
    result = m.store_month(conn, '50110', '200401', 'REFRESH', '', **kw)
    assert result['status'] == 'COMPLETED'
    current = pointer(conn)
    assert str(current) == result['run_id']
    assert check_spool(conn, tmp_path)['journals'][0]['status'] == 'REPLAY_BLOCKED'
    conn.rollback()
    with pytest.raises(m.CollectionError, match='Journal base snapshot'):
        m.store_month(conn, '50110', '200401', 'REFRESH', '', replay_run=journal.name, **kw)
    assert pointer(conn) == current
    assert original_pages == source.pages()


def test_spool_monitor_recognizes_active_guard_and_incomplete_files(conn, tmp_path):
    import uuid
    from collectors.molit_monitor import check_spool
    from collectors.molit_refresh import RefreshGuard
    from collectors.molit_spool import Spool

    tmp_path.chmod(0o700)
    conn.execute('SELECT pg_advisory_lock(%s,%s)', RefreshGuard.LOCK_KEYS)
    conn.commit()
    journal = Spool(tmp_path, uuid.uuid4())
    try:
        assert check_spool(conn, tmp_path)['status'] == 'IN_PROGRESS'
        journal.write('run.json', dict(run_id=journal.path.name, region='50110', month='200401'))
        assert check_spool(conn, tmp_path)['journals'][0]['status'] == 'IN_PROGRESS'
    finally:
        conn.execute('SELECT pg_advisory_unlock(%s,%s)', RefreshGuard.LOCK_KEYS)
        conn.commit()
    assert check_spool(conn, tmp_path)['journals'][0]['status'] == 'INCOMPLETE'
    conn.rollback()
    result = m.store_month(conn, '50110', '200401', 'REFRESH', '', page_size=1,
                           spool_root=tmp_path, session=Session(), sleep=lambda _: None)
    (tmp_path / result['run_id'] / '.incomplete-retained').touch()
    report = check_spool(conn, tmp_path)
    incomplete = next(r for r in report['journals'] if r['run_id'] == result['run_id'])
    assert report['status'] == 'RECOVERY_REQUIRED'
    assert incomplete['status'] == 'INCOMPLETE_FILES' and incomplete['incomplete_files'] == 1
