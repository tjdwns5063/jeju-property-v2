from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest

from collectors.kcr_crawling import AREAID2_CODES
from collectors.kcr_monitor import KST, check_kcr


DAY = date(2026, 11, 21)
DUE = datetime(2026, 11, 21, 21, tzinfo=KST)


def completed(**changes):
    return dict({'run_id': 56, 'status': 'COMPLETED', 'http_started_at': DUE,
                 'finished_at': DUE + timedelta(minutes=23), 'is_scope_complete': True,
                 'expected_scope_count': 33, 'completed_scope_count': 33, 'error_count': 0,
                 'area_codes': list(AREAID2_CODES), 'conflicting_offer_count': '0',
                 'imported_row_count': 8, 'distinct_offer_count': 8, 'source_row_count': 9,
                 'observation_count': 8, 'raw_reference_count': 8, 'daily_selected': True}, **changes)


def evaluate(rows=(), now=DUE + timedelta(hours=2), day=DAY):
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = rows
    return check_kcr(conn, day, now)


@pytest.mark.parametrize('minute,status', [(-1, 'NOT_DUE'), (0, 'PENDING'), (2, 'MISSING')])
def test_missing_only_after_due(minute, status):
    assert evaluate(now=DUE + timedelta(minutes=minute))['status'] == status


def test_pre_schedule_and_early_manual():
    assert evaluate(day=date(2026, 11, 16))['status'] == 'NOT_SCHEDULED'
    result = evaluate([completed(http_started_at=DUE - timedelta(hours=3))])
    assert (result['status'], result['observation_run_id']) == ('MISSING', 56)


def test_verified_zero_and_duplicates():
    assert evaluate([completed()])['status'] == 'COMPLETE'
    assert evaluate([completed(source_row_count=0, imported_row_count=0, distinct_offer_count=0,
                               observation_count=0, raw_reference_count=0)])['status'] == 'COMPLETE'


@pytest.mark.parametrize('changes', [{'status': 'PARTIAL'}, {'status': 'FAILED'},
    {'completed_scope_count': 32}, {'error_count': 1}, {'observation_count': 7},
    {'raw_reference_count': 6}, {'daily_selected': False}])
def test_incomplete(changes):
    assert evaluate([completed(**changes)])['status'] == 'PARTIAL'


@pytest.mark.parametrize('codes', [None, [], list(AREAID2_CODES[:-1]) + ['999'],
                                   list(AREAID2_CODES[:-1]) + [AREAID2_CODES[0]]])
def test_incomplete_scope_evidence(codes):
    assert evaluate([completed(area_codes=codes)])['reason'] == 'area_codes_mismatch'


@pytest.mark.parametrize('conflicts', [None, '1'])
def test_incomplete_duplicate_evidence(conflicts):
    result = evaluate([completed(conflicting_offer_count=conflicts)])
    assert (result['status'], result['reason']) == ('PARTIAL', 'duplicate_audit_missing_or_conflicting')


def test_stuck_run():
    rows = [completed(status='RUNNING', finished_at=None, daily_selected=False)]
    assert evaluate(rows, now=DUE + timedelta(minutes=59))['status'] == 'IN_PROGRESS'
    assert evaluate(rows, now=DUE + timedelta(hours=1))['reason'] == 'stale_running'


def test_successful_retry_retains_failed_attempt():
    first = completed(run_id=55, status='PARTIAL', daily_selected=False)
    result = evaluate([first, completed()])
    assert (result['status'], result['observation_run_id']) == ('COMPLETE', 56)
    assert [r['status'] for r in result['attempts']] == ['PARTIAL', 'COMPLETED']


def test_partial_reports_unfinished_and_failed_area_codes():
    first, second, third = AREAID2_CODES[:3]
    areas = {code: {'ended_with_nodata': True, 'errors': 0} for code in AREAID2_CODES}
    areas[first]['errors'] = 1
    areas[second]['ended_with_nodata'] = False
    del areas[third]
    result = evaluate([completed(status='PARTIAL', area_results=areas)])
    assert result['attempts'][0]['incomplete_area_codes'] == [first, second, third]
