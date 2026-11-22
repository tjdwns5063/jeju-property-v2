"""Read-only reconciliation of the KST daily LIST slot and stored observations."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .kcr_crawling import AREAID2_CODES

KST = ZoneInfo('Asia/Seoul')
FIRST_SCHEDULED_DAY = date(2026, 11, 17)


def check_kcr(conn, day, now):
    scheduled_at = datetime.combine(day, time(21), KST)
    midnight = datetime.combine(day, time(), KST)
    rows = conn.execute("""
        SELECT r.id AS run_id, r.status, r.http_started_at, r.finished_at,
               r.is_scope_complete, r.expected_scope_count, r.completed_scope_count,
               r.source_row_count, r.distinct_offer_count, r.imported_row_count, r.error_count,
               r.scope_json->'areaid2_codes' AS area_codes,
               r.scope_json->'area_results' AS area_results,
               r.scope_json->'duplicate_audit'->>'conflicting_offer_count' AS conflicting_offer_count,
               (d.run_id IS NOT NULL) AS daily_selected,
               o.observation_count, o.raw_reference_count
        FROM v2.crawl_run r
        LEFT JOIN v2.daily_complete_list_run d ON d.day=%s AND d.run_id=r.id
        CROSS JOIN LATERAL (
            SELECT count(*) AS observation_count, count(raw_payload_id) AS raw_reference_count
            FROM v2.listing_observation WHERE run_id=r.id
        ) o
        WHERE r.provider='KCR' AND r.kind='LIST_COLLECTION'
          AND ((coalesce(r.http_started_at, r.finished_at, r.stored_at) >= %s
            AND coalesce(r.http_started_at, r.finished_at, r.stored_at) < %s)
            OR d.run_id IS NOT NULL)
        ORDER BY coalesce(r.http_started_at, r.finished_at, r.stored_at), r.id
    """, (day, midnight, midnight + timedelta(days=1))).fetchall()
    official = next((r['run_id'] for r in rows if r['daily_selected']), None)
    attempts = [r for r in rows if r['http_started_at'] and r['http_started_at'] >= scheduled_at]
    if day < FIRST_SCHEDULED_DAY:
        status, reason = 'NOT_SCHEDULED', 'before_first_scheduled_day'
    elif now < scheduled_at:
        status, reason = 'NOT_DUE', 'before_2100_kst'
    elif not attempts:
        if now < scheduled_at + timedelta(minutes=2):
            status, reason = 'PENDING', 'within_start_grace'
        else:
            status, reason = 'MISSING', 'no_run_after_scheduled_time'
    else:
        run = attempts[-1]
        if run['status'] == 'RUNNING':
            if now - run['http_started_at'] < timedelta(hours=1):
                status, reason = 'IN_PROGRESS', 'run_in_progress'
            else:
                status, reason = 'PARTIAL', 'stale_running'
        elif run['status'] != 'COMPLETED':
            status, reason = 'PARTIAL', run['status'].lower()
        elif not (isinstance(run['area_codes'], list) and len(run['area_codes']) == len(AREAID2_CODES)
                  and all(code in run['area_codes'] for code in AREAID2_CODES)):
            status, reason = 'PARTIAL', 'area_codes_mismatch'
        elif run['conflicting_offer_count'] != '0':
            status, reason = 'PARTIAL', 'duplicate_audit_missing_or_conflicting'
        elif not (run['is_scope_complete'] and run['error_count'] == 0
                  and run['expected_scope_count'] == run['completed_scope_count'] == 33
                  and run['source_row_count'] >= run['imported_row_count']
                  and run['imported_row_count'] == run['distinct_offer_count']
                  == run['observation_count'] == run['raw_reference_count']):
            status, reason = 'PARTIAL', 'observation_or_scope_mismatch'
        elif run['run_id'] != official:
            status, reason = 'PARTIAL', 'not_daily_observation_for_scheduled_day'
        else:
            status, reason = 'COMPLETE', 'verified_daily_observation'
    details = []
    for row in rows:
        run = dict(row)
        areas = run.pop('area_results', None)
        if areas:
            run['incomplete_area_codes'] = [
                code for code in AREAID2_CODES
                if not areas.get(code, {}).get('ended_with_nodata')
                or areas[code]['errors'] != 0
            ]
        details.append(run)
    return {'day': day, 'scheduled_at': scheduled_at, 'status': status, 'reason': reason,
            'observation_run_id': official, 'attempts': details}
