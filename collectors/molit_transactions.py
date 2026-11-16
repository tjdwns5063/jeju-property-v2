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
            if returned_page is not None and int(returned_page) != page:
                raise CollectionError("MOLIT response pageNo did not match the requested page")
            if returned_size is not None and int(returned_size) != page_size:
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
                page_size=PAGE_SIZE, sleep=time.sleep, request_delay=REQUEST_DELAY):
    """Publish one complete month atomically; keep failed fetched pages when possible.

    The transaction-scoped global lock serializes checkpoint ID allocation as the
    imported checkpoint table has neither an identity nor a sequence.
    """
    import hashlib
    from psycopg.pq import TransactionStatus
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError('A new idle connection is required for atomic publication')
    if region not in REGIONS or mode not in ('BACKFILL', 'REFRESH'):
        raise ValueError('Invalid region or mode')
    month_range(month, month)
    if page_size < 1 or request_delay < 0:
        raise ValueError('Invalid page size or request delay')
    run_id, snapshot_id = uuid.uuid4(), uuid.uuid4()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('v2-molit-transactions'))")
        checkpoint = conn.execute('SELECT id, current_snapshot_id FROM v2.transaction_monthly_checkpoint WHERE region_code=%s AND contract_month=%s FOR UPDATE', (region, month)).fetchone()
        if checkpoint and checkpoint['current_snapshot_id'] and mode == 'BACKFILL' and not force:
            return {'status': 'SKIPPED', 'region': region, 'month': month}
        conn.execute("INSERT INTO v2.transaction_backfill_run(id,run_kind,status,started_at) VALUES(%s,%s,'RUNNING',now())", (run_id, mode))
        if checkpoint:
            checkpoint_id = checkpoint['id']
        else:
            checkpoint_id = conn.execute('SELECT COALESCE(max(id),0)+1 AS id FROM v2.transaction_monthly_checkpoint').fetchone()['id']
            conn.execute('INSERT INTO v2.transaction_monthly_checkpoint(id,region_code,contract_month) VALUES(%s,%s,%s)', (checkpoint_id, region, month))
        conn.execute("UPDATE v2.transaction_monthly_checkpoint SET last_attempt_run_id=%s,last_attempt_status='RUNNING',updated_at=now() WHERE id=%s", (run_id, checkpoint_id))
        conn.execute("INSERT INTO v2.transaction_month_snapshot(id,checkpoint_id,run_id,status,started_at) VALUES(%s,%s,%s,'RUNNING',now())", (snapshot_id, checkpoint_id, run_id))
        try:
            def persist_page(page, total, raw, parsed):
                xml = raw.decode('utf-8')
                digest = hashlib.sha256(raw).hexdigest()
                payload = conn.execute("""INSERT INTO v2.source_payload(provider,content_type,sha256,raw_body,raw_json,source_uri,fetched_at,parser_version)
                    VALUES('MOLIT','application/xml',%s,%s,%s,%s,now(),'molit-v2-1') RETURNING id""",
                    (digest, xml, Jsonb({'region': region, 'month': month, 'page': page, 'page_size': page_size, 'total_count': total, 'http_status': 200}), BASE_URL)).fetchone()['id']
                conn.execute('INSERT INTO v2.transaction_source_page(snapshot_id,page_number,total_count,source_payload_id,raw_xml,raw_hash,fetched_at) VALUES(%s,%s,%s,%s,%s,%s,now())', (snapshot_id,page,total,payload,xml,digest))
                columns = ('contract_date','apt_name','apt_seq','umd_nm','umd_cd','jibun','bonbun','bubun','land_cd','road_nm','exclu_use_ar','deal_amount','floor','build_year','cancel_deal_type','cancel_deal_day','dealing_type','registered_at')
                for index, row in enumerate(parsed, (page-1)*page_size+1):
                    conn.execute('''INSERT INTO v2.transaction_row(snapshot_id,item_ordinal,contract_date,apt_name,apt_seq,umd_nm,umd_cd,jibun,bonbun,bubun,land_cd,road_nm,exclu_use_ar,deal_amount_krw,floor,build_year,cancel_deal_type,cancel_deal_day,dealing_type,registered_at,source_item)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''', (snapshot_id,index,*[row[k] for k in columns],Jsonb(row['raw_item'])))
            # Validation failures retain prior fetched pages; DB failures roll back all changes.
            def persist_response(page, response):
                raw = response.content
                conn.execute("""INSERT INTO v2.source_payload(provider,content_type,sha256,raw_body,raw_json,source_uri,fetched_at,parser_version)
                    VALUES('MOLIT','application/xml',%s,%s,%s,%s,now(),'molit-v2-1')""",
                    (hashlib.sha256(raw).hexdigest(), raw.decode('utf-8', errors='replace'),
                     Jsonb({'region':region,'month':month,'page':page,'page_size':page_size,
                            'http_status':response.status_code,'snapshot_id':str(snapshot_id)}), BASE_URL))
            rows, pages, total = fetch_month(region, month, key, page_size, session, sleep, request_delay, persist_page, persist_response)
            if total == 0 and checkpoint and checkpoint['current_snapshot_id']:
                previous = conn.execute('SELECT actual_count FROM v2.transaction_month_snapshot WHERE id=%s', (checkpoint['current_snapshot_id'],)).fetchone()
                if previous and previous['actual_count'] > 0:
                    raise CollectionError('Unexpected zero after a nonempty snapshot')
            conn.execute("UPDATE v2.transaction_month_snapshot SET status='COMPLETED',expected_count=%s,actual_count=%s,finished_at=now() WHERE id=%s", (total,len(rows),snapshot_id))
            conn.execute("UPDATE v2.transaction_monthly_checkpoint SET current_snapshot_id=%s,last_success_run_id=%s,last_success_at=now(),last_attempt_status='COMPLETED',updated_at=now() WHERE id=%s", (snapshot_id,run_id,checkpoint_id))
            conn.execute("UPDATE v2.transaction_backfill_run SET status='COMPLETED',finished_at=now() WHERE id=%s", (run_id,))
        except (CollectionError, UnicodeError) as exc:
            conn.execute("UPDATE v2.transaction_month_snapshot SET status='FAILED',error_summary=%s,finished_at=now() WHERE id=%s", (type(exc).__name__,snapshot_id))
            conn.execute("UPDATE v2.transaction_backfill_run SET status='FAILED',error_summary=%s,finished_at=now() WHERE id=%s", (type(exc).__name__,run_id))
            conn.execute("UPDATE v2.transaction_monthly_checkpoint SET last_attempt_status='FAILED',updated_at=now() WHERE id=%s", (checkpoint_id,))
            return {'status':'FAILED','region':region,'month':month,'error':str(exc)}
    return {'status':'COMPLETED','region':region,'month':month,'rows':total}


def main(argv=None):
    parser = argparse.ArgumentParser(description='V2 MOLIT monthly snapshot collector')
    parser.add_argument('--start-month')
    parser.add_argument('--end-month')
    parser.add_argument('--regions', nargs='+', choices=REGIONS, default=list(REGIONS))
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--key-file')
    args = parser.parse_args(argv)
    if bool(args.start_month) != bool(args.end_month):
        parser.error('Both start and end months are required')
    start, end = (args.start_month, args.end_month) if args.start_month else default_month_range()
    months = month_range(start, end)
    mode = 'REFRESH' if args.refresh or not args.start_month else 'BACKFILL'
    if args.apply:
        parser.error('Stage 2A is BLOCKED: CLI writes are disabled until validation is complete')
    key = source_key(args.key_file)
    conn = None
    failed = False
    try:
        for region in args.regions:
            for month in months:
                try:
                    if conn:
                        result = store_month(conn, region, month, mode, key, force=args.refresh)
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
