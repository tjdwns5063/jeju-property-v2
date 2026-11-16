"""Small, explicit PostgreSQL V2 writer. Never writes to the Legacy database."""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone


from .kcr_parsers import PARSER_VERSION
from .run_audit import audit_duplicate_offers


def Jsonb(value):
    from psycopg.types.json import Jsonb as _Jsonb
    return _Jsonb(value)


def db_connect():
    import psycopg
    from psycopg.rows import dict_row
    conn = psycopg.connect(
        host=os.environ.get('PGHOST', '127.0.0.1'),
        port=int(os.environ.get('PGPORT', '5433')),
        dbname=os.environ.get('PGDATABASE', 'jeju_property_v2'),
        user=os.environ.get('PGUSER', 'jeju_v2'),
        password=os.environ.get('PGPASSWORD', ''),
        options='-c timezone=UTC -c statement_timeout=30000',
        row_factory=dict_row,
        connect_timeout=10,
    )
    result = conn.execute('SELECT current_database() AS db').fetchone()
    if result['db'] != 'jeju_property_v2':
        conn.close()
        raise RuntimeError('V2 전용 데이터베이스 이외에는 저장하지 않습니다')
    return conn


def require_write_permission():
    if os.getenv('V2_COLLECTOR_WRITE_ENABLED') != 'YES':
        raise RuntimeError('저장하려면 V2_COLLECTOR_WRITE_ENABLED=YES 가 필요합니다')


def parse_sale_price_krw(raw_text, trade_type):
    """Conservative sale parsing; all other trades and uncertain strings remain NULL."""
    if (trade_type or '').strip() not in ('매매', 'SALE'):
        return None, 'NOT_SALE', 'MISSING'
    s = re.sub(r'[\s,]', '', str(raw_text or ''))
    # No fallback to legacy article prices, no non-numeric educated guesses.
    if not s:
        return None, 'MISSING', 'MISSING'
    match = re.fullmatch(r'(?:(\d+)억)?(?:(\d+)만)?원?', s)
    if not match or (not match.group(1) and not match.group(2)):
        return None, 'PARSE_FAILED', 'MISSING'
    result = int(match.group(1) or '0') * 100_000_000 + int(match.group(2) or '0') * 10_000
    return (result, 'PARSED', 'SOURCE_PARSED') if result > 0 else (None, 'PARSE_FAILED', 'MISSING')


def store_payload(conn, *, raw_body, raw_json, source_uri, fetched_at=None, kind='text/html'):
    digest = hashlib.sha256((raw_body or '').encode('utf-8')).hexdigest()
    return conn.execute(
        """INSERT INTO v2.source_payload
           (provider,content_type,sha256,raw_body,raw_json,source_uri,fetched_at,parser_version)
           VALUES ('KCR',%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (kind, digest, raw_body, Jsonb(raw_json), source_uri, fetched_at, PARSER_VERSION),
    ).fetchone()['id']


def _resolve_area(conn, source_complex_id, source_area_id):
    if not source_complex_id or not source_area_id:
        return None, 'MISSING'
    row = conn.execute(
        """SELECT exclusive_area_m2, verification_basis
           FROM v2.complex_area_type WHERE provider='KCR'
             AND source_complex_id=%s AND source_area_id=%s""",
        (source_complex_id, source_area_id),
    ).fetchone()
    if row and row['exclusive_area_m2'] is not None and row['verification_basis'] in ('KCR_AREA_TYPE','VERIFIED'):
        return row['exclusive_area_m2'], 'VERIFIED'
    return None, 'UNVERIFIED'


def create_list_run(conn, run_key, started_at, areas):
    result = conn.execute(
        """INSERT INTO v2.crawl_run(provider,kind,run_key,scope_json,status,parser_version,
              http_started_at,expected_scope_count,completed_scope_count)
           VALUES('KCR','LIST_COLLECTION',%s,%s,'RUNNING',%s,%s,33,0)
           ON CONFLICT(run_key) WHERE run_key IS NOT NULL DO NOTHING RETURNING id""",
        (run_key, Jsonb({'areaid2_codes': list(areas)}), PARSER_VERSION, started_at),
    ).fetchone()
    if not result:
        raise ValueError(f'동일한 수집 실행번호가 이미 있습니다: {run_key}')
    return result['id']


def insert_list_item(conn, run_id, item, fetched_at):
    """Membership is (run_id, listing_id) and retains unchanged repeated observations."""
    offer = item['source_offer_id']
    direct_complex = item.get('kcr_apt_idx')
    payload = {
        'kcr_offer_idx': offer, 'raw_title': item.get('raw_title'),
        'source_title_text': item.get('source_title_text'),
        'promotion_badges': item.get('promotion_badges') or [],
        'raw_price': item.get('raw_price'), 'raw_area': item.get('raw_area'),
        'raw_floor': item.get('raw_floor'), 'raw_html': item['raw_html'],
        'area_id': item['area_id'], 'kcr_apt_idx': direct_complex,
        'complex_id_evidence': item.get('complex_id_evidence') or [],
        'trade_type': item.get('trade_type'),
    }
    raw_payload_id = store_payload(
        conn, raw_body=item['raw_html'], raw_json=payload,
        source_uri=f'https://mland.jejukcr.com/offer/?areaid=001503&areaid2={item["area_id"]}', fetched_at=fetched_at,
    )
    row = conn.execute(
        """INSERT INTO v2.listing(provider,source_offer_id,legacy_raw_id,source_complex_id,source_area_id,
                 last_seen_at,first_seen_at,latest_payload_id)
           VALUES('KCR',%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(provider,source_offer_id) DO UPDATE SET
                last_seen_at=EXCLUDED.last_seen_at,
                latest_payload_id=EXCLUDED.latest_payload_id,
                source_complex_id=COALESCE(v2.listing.source_complex_id,EXCLUDED.source_complex_id),
                source_area_id=COALESCE(v2.listing.source_area_id,EXCLUDED.source_area_id)
           RETURNING id,source_complex_id,source_area_id""",
        (offer, f'KCR_{offer}', direct_complex, item.get('kcr_area_id'), fetched_at, fetched_at, raw_payload_id),
    ).fetchone()
    # No silently replacing conflicting identities.
    if direct_complex and row['source_complex_id'] != direct_complex:
        raise ValueError(f'매물 {offer}: 기존 단지번호와 원천 단지번호 충돌')
    complex_id = direct_complex or row['source_complex_id']
    provenance = 'LIST_EXPLICIT' if direct_complex else ('PRIOR_DETAIL_OR_LEGACY' if complex_id else 'MISSING')
    # The actual listing page has no area-type ID in many cases. Never treat
    # strings like '108/84㎡' as VERIFIED exclusive area.
    area_id = item.get('kcr_area_id') or row['source_area_id']
    if complex_id and re.fullmatch(r'\d{3}',item['area_id']):
        conn.execute("""INSERT INTO v2.complex_area_scope(source_complex_id,source_areaid,source_areaid2)
             VALUES(%s,'001503',%s) ON CONFLICT DO NOTHING""",(complex_id,item['area_id']))
    exclusive, area_status = _resolve_area(conn, complex_id, area_id)
    price, status, price_provenance = parse_sale_price_krw(item.get('raw_price'), item.get('trade_type'))
    conn.execute(
        """INSERT INTO v2.listing_observation(
          run_id,listing_id,raw_payload_id,trade_type,raw_price,price_amount_krw,
          price_parse_status,price_provenance,exclusive_area_m2,area_status,raw_area,
          source_area_id,source_complex_id,complex_id_provenance,observed_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
          ON CONFLICT(run_id,listing_id) DO NOTHING""",
        (run_id,row['id'],raw_payload_id,item.get('trade_type'),item.get('raw_price'),
         price,status,price_provenance,exclusive,area_status,item.get('raw_area'),
         area_id,complex_id,provenance,fetched_at),
    )
    return row['id']


def finish_list_run(conn, run_id, *, started_at, finished_at, items, context, areas):
    """Require full scope, no parsing errors, no conflicting duplicate prices.

    The raw hit count may exceed unique observations when KCR shows an offer
    in multiple area scopes.  The database constraint is updated by migration
    0005; do not deploy this writer without applying that migration first.
    """
    complete_areas = sum(v['ended_with_nodata'] and v['errors'] == 0
                         for v in context['area_results'].values())
    all_scopes = len(areas) == 33 and len(set(areas)) == 33 and complete_areas == 33
    audit = audit_duplicate_offers(items)
    errs = (context['parse_errors'] + context['request_errors']
            + audit['conflicting_offer_count'])
    row_count = conn.execute(
        'SELECT count(*) AS n FROM v2.listing_observation WHERE run_id=%s', (run_id,)
    ).fetchone()['n']
    complete = all_scopes and errs == 0 and row_count == audit['distinct_offers']
    status = 'COMPLETED' if complete else ('PARTIAL' if items else 'FAILED')
    notes = None
    if audit['conflicting_offer_count']:
        notes = ('동일 매물번호의 호가/매물정보 충돌 '
                 f"{audit['conflicting_offer_count']}건: 관측 완료 제외")
    elif not complete:
        notes = '불완전 목록: 삭제/미노출 판단 금지'
    elif audit['duplicate_occurrences']:
        notes = (f"중복 노출 {audit['duplicate_occurrences']}회, "
                 '일치하는 동일 매물번호만 1회 관측 처리')
    conn.execute(
        """UPDATE v2.crawl_run SET
              status=%s,is_scope_complete=%s,scope_json=%s,source_row_count=%s,
              imported_row_count=%s,distinct_offer_count=%s,error_count=%s,
              completed_scope_count=%s,http_finished_at=%s,finished_at=%s,
              notes=%s WHERE id=%s""",
        (status,complete,Jsonb({'areaid2_codes':list(areas),
                                'completed_area_count':complete_areas,
                                'area_results':context['area_results'],
                                'duplicate_audit':audit}),
         len(items),row_count,audit['distinct_offers'],errs,complete_areas,
         finished_at,finished_at,notes,run_id),
    )
    return status, row_count


def touch_detail_state(conn, listing_id, *, status, http_status=None,
                       source_payload_id=None, parsed_complex_id=None, error=None,
                       retry_after=None, success=False):
    if retry_after is None:
        retry_after = datetime.now(timezone.utc)
    conn.execute(
        """INSERT INTO v2.listing_detail_fetch_state(
             listing_id,status,attempt_count,last_attempt_at,last_success_at,
             next_retry_at,last_http_status,last_error,source_payload_id,parsed_complex_id,parser_version)
           VALUES(%s,%s,1,now(),CASE WHEN %s THEN now() ELSE NULL END,
                  %s,%s,%s,%s,%s,%s)
           ON CONFLICT(listing_id) DO UPDATE SET
             status=EXCLUDED.status,
             attempt_count=v2.listing_detail_fetch_state.attempt_count+1,
             last_attempt_at=now(),
             last_success_at=CASE WHEN %s THEN now() ELSE v2.listing_detail_fetch_state.last_success_at END,
             next_retry_at=EXCLUDED.next_retry_at,
             last_http_status=EXCLUDED.last_http_status,
             last_error=EXCLUDED.last_error,
             source_payload_id=COALESCE(EXCLUDED.source_payload_id,v2.listing_detail_fetch_state.source_payload_id),
             parsed_complex_id=COALESCE(EXCLUDED.parsed_complex_id,v2.listing_detail_fetch_state.parsed_complex_id),
             parser_version=EXCLUDED.parser_version""",
        (listing_id,status,success,retry_after,http_status,(error or '')[:300] or None,
         source_payload_id,parsed_complex_id,PARSER_VERSION,success),
    )


class ListCollectionBusy(RuntimeError):
    """Another local or database-coordinated LIST collector owns the lock."""


class ListCollectionLockLost(RuntimeError):
    """The database session holding the LIST lock can no longer be verified."""


class ListCollectionGuard:
    """Hold a shared local file lock and PostgreSQL session lock for a LIST run.

    The file lock must reside on the shared Docker volume on the *same host*.
    It remains held while a request is in flight even if the DB session drops.
    """
    LOCK_KEYS = (172903, 291107)

    def __init__(self, path):
        self.path = path
        self.file = None
        self.conn = None

    def __enter__(self):
        import fcntl
        if not self.path or not os.path.isabs(self.path):
            raise RuntimeError('공유 목록 잠금 파일의 절대 경로가 필요합니다')
        self.file = open(self.path, 'a+')
        try:
            try:
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ListCollectionBusy('동일 호스트의 목록 수집 잠금이 사용 중입니다') from exc
            self.conn = db_connect()
            acquired = self.conn.execute('SELECT pg_try_advisory_lock(%s,%s) AS acquired', self.LOCK_KEYS).fetchone()['acquired']
            self.conn.commit()
            if not acquired:
                raise ListCollectionBusy('DB 목록 수집 잠금이 사용 중입니다')
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def check(self):
        try:
            self.conn.execute('SELECT 1').fetchone()
            self.conn.commit()
        except Exception as exc:
            raise ListCollectionLockLost('DB 잠금 연결 유실: 목록 수집 중단') from exc

    def __exit__(self, *args):
        try:
            if self.conn is not None:
                self.conn.close()  # session-level lock is automatically released
        finally:
            self.conn = None
            if self.file is not None:
                self.file.close()
                self.file = None
