"""D10 Jeju KCR audit. Run inside the API with DAY RUN_ID."""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from html import unescape
import json
import re
import sys

from app.db import connection
from app.domain.ad_changes import analyze_day, _price


def fields(body):
    values = {}
    for key, raw in re.findall(
        r'<dt>\s*(해당동|해당층/총층|방향|입주가능일|상세설명)\s*</dt>\s*<dd[^>]*>(.*?)</dd>', body, re.S
    ):
        raw = raw.split('<span class="ex_way"')[0]
        value = ' '.join(unescape(re.sub('<[^>]+>', ' ', raw)).split())
        if value not in ('', '-', '미정', '정보없음'):
            values[key] = value
    floor = values.get('해당층/총층', '').split('/')[0].strip()
    if floor in ('', '-'):
        values.pop('해당층/총층', None)
    if floor in ('저층', '중층', '고층'):
        values['band'] = floor
    if re.fullmatch(r'[1-9][0-9]*층?', floor):
        values['numeric'] = floor
    return values


def audit(conn, day, expected):
    report = analyze_day(conn, day)
    current = report['current_run']
    if not current or current['run_id'] != expected:
        raise ValueError('Representative run mismatch')
    runs = {d: n for d, n in report['history_runs'].items() if d >= date(2026, 11, 23)}
    runs[day] = expected
    if len(runs) != (day - date(2026, 11, 23)).days + 1:
        raise ValueError('Incomplete daily window')
    events = next(g for g in report['groups'] if g['group'] == ('ALL',))['transition']
    prices = events['paired_sale_prices']
    print(report['policy'], current, list(runs.values()))
    print('model', conn.execute('SELECT policy,published,built_at FROM v2.price_model_state').fetchone())
    print('daily', events['unseen'], events['reappeared'], events['reappeared_after'],
          {k: prices[k] for k in ('count', 'cut', 'raised', 'unchanged')})
    history = defaultdict(list)
    digest = sha256()
    for row in conn.execute("""
        SELECT d.day, l.source_offer_id AS offer, o.source_complex_id AS cid,
               CASE WHEN o.effective_area_status='VERIFIED' THEN o.exclusive_area_m2 END AS area,
               o.trade_type, o.price_provenance, o.price_parse_status, o.price_amount_krw,
               o.raw_payload_id, f.official_id, f.exclusive_area_m2 AS official_area
        FROM v2.daily_complete_list_run d JOIN v2.listing_price_area o USING(run_id)
        JOIN v2.listing l ON l.id=o.listing_id
        LEFT JOIN v2.current_asking_fact f ON f.day=d.day AND f.source_offer_id=l.source_offer_id
        WHERE d.run_id=ANY(%s) ORDER BY d.day,l.source_offer_id
    """, (list(runs.values()),)):
        digest.update(str(tuple(row.values())).encode())
        history[row['offer']].append(row)
    counts, gaps, streaks = Counter(), Counter(), Counter()
    examples = {}
    dropped = defaultdict(list)
    added = defaultdict(list)
    today = {}
    for offer, rows in history.items():
        last = rows[-1]
        if last['day'] == day and last['trade_type'] == '매매':
            today[offer] = last
        conflict = any(len({r[k] for r in rows if r[k] is not None}) > 1 for k in ('cid', 'area', 'official_id'))
        counts['conflict'] += conflict
        length = 1
        for old, new in zip(rows, rows[1:]):
            gap = (new['day'] - old['day']).days - 1
            if gap:
                gaps[gap] += 1
                counts['unseen'] += 1
                streaks[length] += 1
                length = 1
                examples.setdefault('return', (offer, old['day'], new['day']))
                continue
            length += 1
            a, b = _price(old), _price(new)
            if a and b:
                key = 'cut' if a > b else 'raise' if a < b else 'same'
                counts[key] += 1
                if conflict:
                    counts['suspect_' + key] += 1
                else:
                    examples.setdefault(key, (offer, new['day'], a, b))
        streaks[length] += 1
        counts['unseen'] += int(last['day'] < day)
        for row, bucket in ((rows[0], added), (last, dropped)):
            if row['official_id'] and _price(row) and not conflict:
                bucket[row['official_id'], row['official_area'], _price(row)].append((row['day'], offer))
    replacements = [(a, b) for key, old in dropped.items() for a in old
                    for b in added.get(key, []) if (b[0] - a[0]).days == 1]
    print('numbers', len(history), counts, 'gaps', gaps, 'episodes', streaks, examples)
    print('replacement pairs', len(replacements), replacements[:1])
    details = {}
    with conn.cursor(name='details') as cursor:
        cursor.execute("""
            WITH selected AS (
                SELECT DISTINCT ON (l.source_offer_id) l.source_offer_id, k.payload_id
                FROM v2.kcr_detail_area k JOIN v2.listing l ON l.id=k.listing_id
                JOIN v2.listing_price_area o ON o.listing_id=k.listing_id AND o.run_id=%s
                WHERE o.trade_type='매매' AND k.fetched_at<=%s AND k.stored_at<=%s
                  AND k.status<>'IDENTITY_CONFLICT'
                  AND (k.source_complex_id IS NULL OR o.source_complex_id IS NULL
                       OR k.source_complex_id=o.source_complex_id)
                ORDER BY l.source_offer_id,k.fetched_at DESC,k.payload_id DESC
            )
            SELECT s.*, p.raw_body,p.sha256 FROM selected s JOIN v2.source_payload p ON p.id=s.payload_id
            WHERE p.raw_json->>'detail_fetch_status' IN ('FETCHED_WITH_COMPLEX','FETCHED_WITHOUT_COMPLEX')
            ORDER BY s.source_offer_id
        """, (expected, current['finished_at'], current['finished_at']))
        for row in cursor:
            offer = row['source_offer_id']
            body = row['raw_body'] or ''
            if set(re.findall(r'id="offer_idx"[^>]*value="([0-9]+)"', body)) == {offer}:
                details[offer] = fields(body)
                digest.update(str((offer, row['payload_id'], row['sha256'])).encode())
    quality = defaultdict(Counter)
    candidates = defaultdict(list)
    numeric_candidates = Counter()
    for row in conn.execute("""
        SELECT l.source_offer_id AS offer,p.raw_json->>'area_id' AS region
        FROM v2.listing_observation o JOIN v2.listing l ON l.id=o.listing_id
        JOIN v2.source_payload p ON p.id=o.raw_payload_id WHERE o.run_id=%s ORDER BY 1
    """, (expected,)):
        offer = row['offer']
        if offer not in today:
            continue
        ad = today[offer]
        info = details.get(offer, {})
        cid, area = ad['official_id'], ad['official_area']
        groups = ['all', 'region/' + str(row['region'])]
        if cid:
            groups.extend(['linked', f'complex/{cid}', f'area/{cid}/{area}'])
            if all(k in info for k in ('해당동', '해당층/총층', '방향')):
                if 'numeric' in info:
                    numeric_candidates[cid, area, info['해당동'], info['해당층/총층'], info['방향']] += 1
                candidates[cid, area, info['해당동'], info['해당층/총층'], info['방향']].append(offer)
        for group in groups:
            quality[group].update(info.keys())
            quality[group].update(n=1, detail=int(offer in details), linked=int(bool(cid)))
    sizes = [len(v) for v in candidates.values() if len(v) > 1]
    print('numeric candidate ads', sum(n for n in numeric_candidates.values() if n > 1))
    print('candidate ads/pairs', sum(sizes), sum(n*(n-1)//2 for n in sizes), 'snapshot', digest.hexdigest())
    print(json.dumps(quality, sort_keys=True, ensure_ascii=False))


if __name__ == '__main__':
    with connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='180s'")
        audit(conn, date.fromisoformat(sys.argv[1]), int(sys.argv[2]))
