"""Download complete monthly snapshots from the MOLIT apartment sale API."""

import argparse
import json
import os
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import requests

from .v2_store import Jsonb

BASE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
REGIONS = ("50110", "50130")
API_SUCCESS = {"00", "000"}
API_RETRYABLE = {"01", "02", "03", "04", "05", "12", "20", "22", "23", "30", "31", "32", "33", "99"}
PAGE_SIZE = 1000
REQUEST_DELAY = 1.0
MAX_RETRIES = 4


class CollectionError(RuntimeError):
    """The source response could not be safely published as a complete month."""


def source_key(key_file=None):
    key = os.getenv("MOLIT_API_KEY", "").strip()
    if not key:
        path = Path(key_file) if key_file else None
        if path and path.is_file():
            key = path.read_text().strip()
    if not key:
        raise CollectionError("MOLIT_API_KEY or an API key file is required")
    return unquote(key)


def month_range(start, end):
    """Inclusive YYYYMM range."""
    try:
        first = date(int(start[:4]), int(start[4:]), 1)
        last = date(int(end[:4]), int(end[4:]), 1)
    except (TypeError, ValueError) as exc:
        raise ValueError("Months must use YYYYMM format") from exc
    if len(start) != 6 or len(end) != 6 or not start.isdigit() or not end.isdigit() or first > last or last > datetime.now(ZoneInfo("Asia/Seoul")).date().replace(day=1):
        raise ValueError("Invalid or reversed YYYYMM range")
    months = []
    current = first
    while current <= last:
        months.append(current.strftime("%Y%m"))
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
    return months


def default_month_range(today=None, count=6):
    today = today or datetime.now(ZoneInfo("Asia/Seoul")).date()
    end = today.strftime("%Y%m")
    end_date = date(today.year, today.month, 1)
    start_date = end_date
    for _ in range(count - 1):
        start_date = date(start_date.year - (start_date.month == 1), (start_date.month - 2) % 12 + 1, 1)
    return start_date.strftime("%Y%m"), end


def request_page(session, key, region, month, page, page_size, sleep=time.sleep, on_response=None):
    params = {"LAWD_CD": region, "DEAL_YMD": month, "serviceKey": key,
              "pageNo": page, "numOfRows": page_size}
    response = None
    for attempt in range(MAX_RETRIES):
        try:
            response = session.get(BASE_URL, params=params, headers={"accept": "*/*"}, timeout=30)
            if on_response:
                on_response(page, response)
            response.raise_for_status()
            root = ET.fromstring(response.content)
            code = root.findtext(".//resultCode")
            if code not in API_SUCCESS:
                if code in API_RETRYABLE and attempt + 1 < MAX_RETRIES:
                    sleep(min(2 ** attempt, 15))
                    continue
                raise CollectionError(f"MOLIT API returned terminal result code {code}")
            total_text = root.findtext(".//totalCount")
            if root.tag != 'response' or root.find('./header/resultCode') is None or root.find('./body/items') is None:
                raise CollectionError('MOLIT response lacks expected response body/items')
            if total_text is None:
                raise CollectionError("MOLIT API response omitted totalCount")
            returned_page = root.findtext(".//pageNo")
            returned_size = root.findtext(".//numOfRows")
            if returned_page is None or int(returned_page) != page:
                raise CollectionError("MOLIT response pageNo did not match the requested page")
            if returned_size is None or int(returned_size) != page_size:
                raise CollectionError("MOLIT response numOfRows did not match the requested page size")
            return int(total_text), root.findall(".//item"), response.content
        except CollectionError:
            raise
        except (requests.RequestException, ET.ParseError, ValueError) as exc:
            if attempt + 1 == MAX_RETRIES:
                raise CollectionError(f"MOLIT page request failed after {MAX_RETRIES} attempts ({type(exc).__name__})") from exc
            sleep(min(2 ** attempt, 15))
    raise CollectionError("MOLIT page request failed")


def item_dict(item):
    return {child.tag: (child.text or "").strip() for child in item}


def parse_transaction(item, region, month):
    raw = item_dict(item)
    try:
        sgg = raw["sggCd"]
        year, deal_month, day = int(raw["dealYear"]), int(raw["dealMonth"]), int(raw["dealDay"])
        contract_date = date(year, deal_month, day)
        amount = int(raw["dealAmount"].replace(",", "").strip()) * 10000
        area = Decimal(raw["excluUseAr"])
    except (KeyError, ValueError, InvalidOperation) as exc:
        raise CollectionError("MOLIT item missing valid region, contract date, amount, or area") from exc
    if sgg != region or contract_date.strftime("%Y%m") != month or amount < 0 or area <= 0:
        raise CollectionError("MOLIT item did not match requested region/month or had invalid values")
    try:
        floor = int(raw["floor"]) if raw.get("floor") else None
        build_year = int(raw["buildYear"]) if raw.get("buildYear") else None
    except ValueError as exc:
        raise CollectionError("MOLIT item has an invalid floor or build year") from exc
    return {"contract_date": contract_date, "apt_name": raw.get("aptNm", ""),
            "apt_seq": raw.get("aptSeq") or None, "umd_nm": raw.get("umdNm", ""),
            "umd_cd": raw.get("umdCd") or None, "jibun": raw.get("jibun") or None,
            "bonbun": raw.get("bonbun") or None, "bubun": raw.get("bubun") or None,
            "land_cd": raw.get("landCd") or None, "road_nm": raw.get("roadNm") or None,
            "exclu_use_ar": area, "deal_amount": amount, "floor": floor,
            "build_year": build_year, "cancel_deal_type": raw.get("cdealType") or None,
            "cancel_deal_day": raw.get("cdealDay") or None,
            "dealing_type": raw.get("dealingGbn") or None,
            "registered_at": raw.get("rgstDate") or None, "raw_item": raw}


def fetch_month(region, month, key, page_size=PAGE_SIZE, session=None, sleep=time.sleep,
                request_delay=REQUEST_DELAY, on_page=None, on_response=None):
    session = session or requests.Session()
    page = 1
    expected_total = None
    rows = []
    pages = []
    while True:
        total, items, raw_xml = request_page(session, key, region, month, page, page_size, sleep, on_response)
        if expected_total is not None and total != expected_total:
            raise CollectionError("MOLIT totalCount changed during monthly pagination")
        expected_total = total
        if not items and page <= (total + page_size - 1) // page_size:
            raise CollectionError("MOLIT returned an empty page before the advertised last page")
        if len(items) > page_size or (page < (total + page_size - 1) // page_size and len(items) != page_size):
            raise CollectionError("MOLIT returned an inconsistent page size")
        parsed = [parse_transaction(item, region, month) for item in items]
        pages.append((page, total, raw_xml))
        rows.extend(parsed)
        if on_page:
            on_page(page, total, raw_xml, parsed)
        if len(rows) >= total:
            break
        page += 1
        sleep(request_delay)
    if len(rows) != expected_total:
        raise CollectionError(f"MOLIT pagination incomplete: received {len(rows)} of {expected_total}")
    return rows, pages, expected_total



def store_month(conn, region, month, mode, key, *, force=False, session=None,
                page_size=PAGE_SIZE, sleep=time.sleep, request_delay=REQUEST_DELAY,
                spool_root=None, replay_run=None, expected_snapshot=None, check_expected=False,
                check_guard=None):
    """Journal responses before publishing; a run UUID makes replay idempotent."""
    import hashlib
    from psycopg.pq import TransactionStatus
    from .molit_spool import Spool
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError('A new idle connection is required for atomic publication')
    if region not in REGIONS or mode not in ('BACKFILL', 'REFRESH'):
        raise ValueError('Invalid region or mode')
    month_range(month, month)
    if page_size < 1 or request_delay < 0 or not spool_root:
        raise ValueError('Valid page size, delay, and persistent spool root are required')
    source_id = uuid.UUID(str(replay_run)) if replay_run else uuid.uuid4()
    run_id = uuid.uuid4() if replay_run else source_id
    if replay_run and not (Path(spool_root) / str(source_id)).is_dir():
        raise FileNotFoundError('Replay journal does not exist')
    spool = Spool(spool_root, source_id)
    meta = {'run_id': str(source_id), 'region': region, 'month': month,
            'mode': mode, 'page_size': page_size}
    if replay_run:
        meta = spool.read('run.json')
        if (meta['run_id'], meta['region'], meta['month'], meta['mode'], meta['page_size']) != (str(source_id), region, month, mode, page_size):
            raise ValueError('Replay parameters do not match journal')
    else:
        if not check_expected and expected_snapshot is None:
            row = conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s', (region, month)).fetchone()
            conn.rollback()
            expected_snapshot = row['current_snapshot_id'] if row else None
            check_expected = True
        meta['base_snapshot_id'] = str(expected_snapshot) if expected_snapshot else None
        spool.write('run.json', meta)
    started = time.monotonic()
    journal_failed = False
    try:
        if replay_run:
            if not spool.read('fetch-complete.json')['complete']:
                raise CollectionError('Journal fetch was not completed')
            entries = spool.pages()
            class Response:
                def __init__(self, entry, raw):
                    self.content, self.status_code = raw, entry['http_status']
                def raise_for_status(self):
                    if self.status_code >= 400:
                        raise CollectionError('Stored HTTP error')
            class Session:
                def get(self, url, params, **kwargs):
                    matches = [(e, b) for e, b in entries if e['page'] == params['pageNo'] and e['http_status'] == 200]
                    if not matches:
                        raise CollectionError('Stored page missing')
                    return Response(*matches[-1])
            session = Session()
        def on_response(page, response):
            nonlocal journal_failed
            try:
                spool.response(page, response, meta)
            except OSError:
                journal_failed = True
                raise
            if check_guard:
                check_guard()
        rows, pages, total = fetch_month(region, month, key, page_size, session, sleep,
                                         request_delay, on_response=None if replay_run else on_response)
        if not replay_run:
            try:
                spool.write('fetch-complete.json', {'complete': True, 'pages': len(pages), 'rows': total,
                                                   'elapsed_seconds': round(time.monotonic()-started, 3)})
            except OSError:
                journal_failed = True
                raise
        if check_guard:
            check_guard()
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('v2-molit-transactions'))")
            prior = conn.execute("SELECT status FROM v2.transaction_month_snapshot WHERE id=%s", (source_id,)).fetchone()
            if prior and prior['status'] == 'COMPLETED':
                spool.write('status.json', {'status': 'COMPLETED', 'attempt_run_id': str(run_id)})
                return {'status': 'ALREADY_COMPLETED', 'run_id': str(run_id)}
            checkpoint = conn.execute('SELECT id,current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s FOR UPDATE', (region, month)).fetchone()
            current_snapshot = checkpoint['current_snapshot_id'] if checkpoint else None
            if replay_run and meta.get('base_snapshot_id') != (str(current_snapshot) if current_snapshot else None):
                raise CollectionError('Journal base snapshot does not match the current pointer')
            if (check_expected or expected_snapshot is not None) and str(current_snapshot) != str(expected_snapshot):
                raise CollectionError('Current snapshot changed since preflight')
            if checkpoint and checkpoint['current_snapshot_id'] and mode == 'BACKFILL' and not force:
                return {'status': 'SKIPPED', 'region': region, 'month': month}
            if total == 0 and checkpoint and checkpoint['current_snapshot_id']:
                previous = conn.execute('SELECT actual_count FROM v2.transaction_month_snapshot WHERE id=%s', (checkpoint['current_snapshot_id'],)).fetchone()
                if previous and previous['actual_count'] > 0:
                    raise CollectionError('Unexpected zero after a nonempty snapshot')
            if replay_run:
                conn.execute("INSERT INTO v2.transaction_backfill_run(id,run_kind,status,started_at,finished_at,error_summary) VALUES(%s,%s,'FAILED',now(),now(),'Interrupted or retried from durable journal') ON CONFLICT(id) DO NOTHING", (source_id,mode))
            conn.execute("INSERT INTO v2.transaction_backfill_run(id,run_kind,status,started_at) VALUES(%s,%s,'RUNNING',now())", (run_id, mode))
            if checkpoint:
                checkpoint_id = checkpoint['id']
            else:
                checkpoint_id = conn.execute('SELECT COALESCE(max(id),0)+1 AS id FROM v2.transaction_monthly_checkpoint').fetchone()['id']
                conn.execute('INSERT INTO v2.transaction_monthly_checkpoint(id,region_code,contract_month) VALUES(%s,%s,%s)', (checkpoint_id,region,month))
            snapshot_id = source_id
            conn.execute("INSERT INTO v2.transaction_month_snapshot(id,checkpoint_id,run_id,status,started_at) VALUES(%s,%s,%s,'RUNNING',now())", (snapshot_id,checkpoint_id,run_id))
            columns = ('contract_date','apt_name','apt_seq','umd_nm','umd_cd','jibun','bonbun','bubun','land_cd','road_nm','exclu_use_ar','deal_amount','floor','build_year','cancel_deal_type','cancel_deal_day','dealing_type','registered_at')
            offset = 0
            for page, page_total, raw in pages:
                xml = raw.decode('utf-8')
                digest = hashlib.sha256(raw).hexdigest()
                payload = conn.execute("""INSERT INTO v2.source_payload(provider,content_type,sha256,raw_body,raw_json,source_uri,fetched_at,parser_version)
                    VALUES('MOLIT','application/xml',%s,%s,%s,%s,now(),'molit-v2-1') RETURNING id""", (digest,xml,Jsonb({'region':region,'month':month,'page':page,'page_size':page_size,'total_count':page_total}),BASE_URL)).fetchone()['id']
                conn.execute('INSERT INTO v2.transaction_source_page(snapshot_id,page_number,total_count,source_payload_id,raw_xml,raw_hash,fetched_at) VALUES(%s,%s,%s,%s,%s,%s,now())', (snapshot_id,page,page_total,payload,xml,digest))
                items = ET.fromstring(raw).findall('.//item')
                for item in items:
                    offset += 1
                    row = parse_transaction(item,region,month)
                    conn.execute("""INSERT INTO v2.transaction_row(snapshot_id,item_ordinal,contract_date,apt_name,apt_seq,umd_nm,umd_cd,jibun,bonbun,bubun,land_cd,road_nm,exclu_use_ar,deal_amount_krw,floor,build_year,cancel_deal_type,cancel_deal_day,dealing_type,registered_at,source_item)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (snapshot_id,offset,*[row[k] for k in columns],Jsonb(row['raw_item'])))
            count = conn.execute('SELECT count(*) AS n FROM v2.transaction_row WHERE snapshot_id=%s', (snapshot_id,)).fetchone()['n']
            if count != total or offset != total:
                raise CollectionError('Persisted row count mismatch')
            conn.execute("UPDATE v2.transaction_month_snapshot SET status='COMPLETED',expected_count=%s,actual_count=%s,finished_at=now() WHERE id=%s", (total,count,snapshot_id))
            conn.execute("UPDATE v2.transaction_monthly_checkpoint SET current_snapshot_id=%s,last_success_run_id=%s,last_attempt_run_id=%s,last_success_at=now(),last_attempt_status='COMPLETED',updated_at=now() WHERE id=%s", (snapshot_id,run_id,run_id,checkpoint_id))
            conn.execute("UPDATE v2.transaction_backfill_run SET status='COMPLETED',finished_at=now() WHERE id=%s", (run_id,))
        spool.write('status.json', {'status':'COMPLETED', 'attempt_run_id': str(run_id)})
        return {'status':'COMPLETED','region':region,'month':month,'rows':total,'pages':len(pages),'run_id':str(run_id),'elapsed_seconds':round(time.monotonic()-started,3)}
    except Exception as exc:
        if journal_failed:
            raise
        # Journal first: a disconnected DB cannot acknowledge failure.
        spool.write('status.json', {'status':'FAILED', 'attempt_run_id':str(run_id), 'error_type':type(exc).__name__})
        try:
            conn.rollback()
            with conn.transaction():
                conn.execute("INSERT INTO v2.transaction_backfill_run(id,run_kind,status,started_at,finished_at,error_summary) VALUES(%s,%s,'FAILED',now(),now(),%s) ON CONFLICT(id) DO UPDATE SET status='FAILED',finished_at=now(),error_summary=EXCLUDED.error_summary WHERE v2.transaction_backfill_run.status <> 'COMPLETED'", (run_id,mode,type(exc).__name__))
        except Exception:
            pass
        raise

def reconcile_run(conn, spool_root, run_id):
    """Reconcile a stopped run after reconnecting; never publish incomplete pages."""
    from psycopg.pq import TransactionStatus
    from .molit_spool import Spool
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError('A new idle connection is required for reconciliation')
    source_id = uuid.UUID(str(run_id))
    if not (Path(spool_root) / str(source_id)).is_dir():
        raise FileNotFoundError('Journal does not exist')
    spool = Spool(spool_root, source_id)
    meta = spool.read('run.json')
    if meta['run_id'] != str(source_id):
        raise ValueError('Journal run ID does not match its directory')
    spool.pages()  # Check the integrity of every persisted response.
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('v2-molit-transactions'))")
        prior = conn.execute('SELECT status FROM v2.transaction_month_snapshot WHERE id=%s', (source_id,)).fetchone()
        if prior and prior['status'] == 'COMPLETED':
            status = 'COMPLETED'
        else:
            status = 'RECOVERY_PENDING' if (spool.path / 'fetch-complete.json').is_file() else 'INCOMPLETE'
            conn.execute("INSERT INTO v2.transaction_backfill_run(id,run_kind,status,started_at,finished_at,error_summary) VALUES(%s,%s,'FAILED',now(),now(),%s) ON CONFLICT(id) DO NOTHING", (source_id, meta['mode'], status))
    spool.write('status.json', {'status': status, 'attempt_run_id': str(source_id)})
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description='V2 MOLIT monthly snapshot collector')
    parser.add_argument('--start-month')
    parser.add_argument('--end-month')
    parser.add_argument('--months', type=int, default=6, help='Recent months including the current month (default: 6)')
    parser.add_argument('--regions', nargs='+', choices=REGIONS, default=list(REGIONS))
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--key-file')
    parser.add_argument('--spool-root')
    parser.add_argument('--expected-snapshot')
    args = parser.parse_args(argv)
    if bool(args.start_month) != bool(args.end_month):
        parser.error('Both start and end months are required')
    if args.months < 1:
        parser.error('--months must be positive')
    start, end = (args.start_month, args.end_month) if args.start_month else default_month_range(count=args.months)
    months = month_range(start, end)
    mode = 'REFRESH' if args.refresh or not args.start_month else 'BACKFILL'
    if args.apply:
        if (len(args.regions) != 1 or '--regions' not in (argv if argv is not None else sys.argv[1:])
                or args.start_month != '202610' or args.end_month != '202610'
                or not args.refresh or args.spool_root != '/spool' or not args.expected_snapshot
                or os.environ.get('PGDATABASE') != 'jeju_property_v2'):
            parser.error('Apply requires one explicit region, month 202610, --refresh, /spool, expected snapshot and V2 DB')
        try:
            uuid.UUID(args.expected_snapshot)
        except ValueError:
            parser.error('Expected snapshot must be a UUID')
    key = source_key(args.key_file)
    conn = None
    failed = False
    try:
        if args.apply:
            from .v2_store import db_connect, require_write_permission
            require_write_permission()
            conn = db_connect()
            current = conn.execute('SELECT current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s', (args.regions[0], months[0])).fetchone()
            conn.rollback()
            if not current or str(current['current_snapshot_id']) != args.expected_snapshot:
                raise CollectionError('Current snapshot does not match preflight')
            print(json.dumps({'region':args.regions[0], 'month':months[0], 'current_snapshot_id':args.expected_snapshot}), flush=True)
        for region in args.regions:
            for month in months:
                try:
                    if conn:
                        result = store_month(conn, region, month, mode, key, force=args.refresh, spool_root=args.spool_root, expected_snapshot=args.expected_snapshot)
                    else:
                        rows, pages, total = fetch_month(region, month, key)
                        result = {'region':region,'month':month,'status':'DRY_RUN','rows':total,'pages':len(pages)}
                    print(json.dumps(result, ensure_ascii=False), flush=True)
                    failed |= result['status'] == 'FAILED'
                except Exception as exc:
                    if conn:
                        conn.rollback()
                    print(json.dumps({'region':region,'month':month,'status':'FAILED','error':type(exc).__name__}), file=sys.stderr, flush=True)
                    failed = True
                time.sleep(REQUEST_DELAY)
    finally:
        if conn:
            conn.close()
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
