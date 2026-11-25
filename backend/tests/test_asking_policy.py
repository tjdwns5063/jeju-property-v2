from datetime import datetime, timedelta, timezone

from app.domain.rules import SourceEvidence, asking_exclusion_reason, classify_complex_evidence

NOW = datetime(2026, 11, 15, tzinfo=timezone.utc)


def evidence(kind='LEGACY', **changes):
    values = dict(kind=kind, payload_id=3, sha256='a'*64, stored_at=NOW-timedelta(seconds=1),
                  offer_id='123', complex_id='456', fetched_at=NOW-timedelta(seconds=2))
    values.update(changes)
    return SourceEvidence(**values)


def classify(items, complex_id='456'):
    return classify_complex_evidence(offer_id='123', complex_id=complex_id, observed_at=NOW, evidence=items)


def test_direct_and_legacy_and_evidence_trace():
    assert classify([evidence('DIRECT')]).grade == 'DIRECT_SOURCE_VERIFIED'
    result = classify([evidence()])
    assert (result.grade, result.payload_id, result.sha256) == ('LEGACY_SOURCE_ACCEPTED', 3, 'a'*64)


def test_later_missing_and_conflicting_source():
    assert classify([evidence(stored_at=NOW+timedelta(seconds=1))]).grade == 'SOURCE_UNVERIFIED'
    assert classify([evidence()], complex_id=None).grade == 'SOURCE_UNVERIFIED'
    assert classify([evidence(complex_id='999')]).grade == 'SOURCE_CONFLICT'
    assert classify([evidence(offer_id='999')]).grade == 'SOURCE_CONFLICT'
    assert classify([evidence('DIRECT'), evidence(complex_id='999')]).grade == 'SOURCE_CONFLICT'
    assert classify([]).grade == 'SOURCE_UNVERIFIED'


def test_area_price_and_run_rules():
    valid = dict(evidence_grade='LEGACY_SOURCE_ACCEPTED', complex_exists=True, source_area_id='9',
                 area_matches=1, area_status='VERIFIED', area_consistent=True, trade_type='매매',
                 price_provenance='SOURCE_PARSED', price_parse_status='PARSED', amount_krw=100,
                 complete_run=True, duplicate_conflict=False)
    assert asking_exclusion_reason(**valid) is None
    for change, reason in [({'source_area_id':None}, 'AREA_UNVERIFIED'),
                           ({'area_matches':2}, 'AREA_UNVERIFIED'),
                           ({'area_status':None}, 'AREA_UNVERIFIED'),
                           ({'area_status':'CARD_AREA_CONFLICT'}, 'CARD_AREA_CONFLICT'),
                           ({'area_consistent':False}, 'AREA_UNVERIFIED'),
                           ({'trade_type':None}, 'NOT_SALE'),
                           ({'amount_krw':None}, 'INVALID_ASKING_PRICE'),
                           ({'price_parse_status':None}, 'INVALID_ASKING_PRICE'),
                           ({'complete_run':False}, 'INCOMPLETE_LIST_RUN'),
                           ({'duplicate_conflict':True}, 'DUPLICATE_CONFLICT')]:
        assert asking_exclusion_reason(**(valid | change)) == reason


def test_direct_source_parsing_requires_explicit_ids_and_detects_conflict():
    from app.domain.rules import parse_direct_source_identity
    assert parse_direct_source_identity('<input id="offer_idx" value="123"><input id="aptIdx" value="1037951">') == ('123', '1037951', False)
    assert parse_direct_source_identity('<p>123 1037951 same name</p>') == (None, None, False)
    assert parse_direct_source_identity('<input id="offer_idx" value="123"><input id="aptIdx" value="1037951"><span data-apt-idx="1037952">') == ('123', None, True)


def test_direct_fetched_after_and_unknown_evidence_are_not_accepted():
    assert classify([evidence('DIRECT', fetched_at=NOW+timedelta(seconds=1))]).grade == 'SOURCE_UNVERIFIED'
    assert classify([evidence('OTHER')]).grade == 'SOURCE_UNVERIFIED'


def test_conflict_and_null_checks_take_precedence():
    params = dict(evidence_grade='SOURCE_CONFLICT', complex_exists=True, source_area_id='9',
                  area_matches=1, area_status='VERIFIED', area_consistent=True, trade_type='매매',
                  price_provenance='SOURCE_PARSED', price_parse_status='PARSED', amount_krw=100,
                  complete_run=True, duplicate_conflict=False)
    assert asking_exclusion_reason(**params) == 'SOURCE_CONFLICT'
    params['evidence_grade'] = 'LEGACY_SOURCE_ACCEPTED'
    params['complex_exists'] = False
    assert asking_exclusion_reason(**params) == 'COMPLEX_NOT_FOUND'
    params['complex_exists'] = True
    params['duplicate_audited'] = False
    assert asking_exclusion_reason(**params) == 'DUPLICATE_UNVERIFIED'


def test_multiple_types_require_explicit_selection():
    import pytest
    from decimal import Decimal
    from fastapi import HTTPException
    from app.domain.asking import select_area
    class Cursor:
        def fetchall(self): return [{'source_area_id':'a'}, {'source_area_id':'b'}]
    class DB:
        def execute(self, sql, params): return Cursor()
    with pytest.raises(HTTPException) as exc:
        select_area(DB(), '123', Decimal('84.9'))
    assert exc.value.status_code == 409
    assert exc.value.detail['reason'] == 'AMBIGUOUS_AREA_TYPE'


def test_current_listing_change_does_not_rewrite_historical_observation():
    from app.domain.asking import classify_run
    class Cursor:
        def __init__(self, rows): self.rows = rows
        def fetchall(self): return self.rows
    class DB:
        def __init__(self, current): self.current = current
        def execute(self, sql, params):
            if 'FROM v2.listing_observation_area_quality o JOIN' in sql:
                assert 'l.source_complex_id' not in sql
                return Cursor([dict(listing_id=1, source_offer_id='123', legacy_raw_id='raw',
                    source_complex_id='456', source_area_id='9', observed_at=NOW,
                    effective_area_status='VERIFIED', trade_type='매매', price_provenance='SOURCE_PARSED',
                    price_parse_status='PARSED', price_amount_krw=100, complex_exists=True,
                    area_matches=1, area_consistent=True, history_conflict=False,
                    complete_run=True, duplicate_audited=True, duplicate_conflict=False)])
            if "vnd.legacy-kcr-listing" in sql:
                return Cursor([dict(id=3,sha256='a'*64,stored_at=NOW-timedelta(seconds=1),
                    raw_id='raw',offer_id='123',complex_id='456')])
            return Cursor([])
    old, changed = classify_run(DB('456'), 51), classify_run(DB('999'), 51)
    assert old == changed
    assert changed[0]['exclusion_reason'] is None


def test_duplicate_legacy_payloads_do_not_multiply_observations():
    from app.domain.asking import classify_run
    class Cursor:
        def __init__(self, rows): self.rows = rows
        def fetchall(self): return self.rows
    class DB:
        def execute(self, sql, params):
            if 'FROM v2.listing_observation_area_quality o JOIN' in sql:
                return Cursor([dict(listing_id=1, source_offer_id='123', legacy_raw_id='raw',
                    source_complex_id='456', source_area_id='9', observed_at=NOW,
                    effective_area_status='VERIFIED', trade_type='매매', price_provenance='SOURCE_PARSED',
                    price_parse_status='PARSED', price_amount_krw=100, complex_exists=True,
                    area_matches=1, area_consistent=True, history_conflict=False,
                    complete_run=True, duplicate_audited=True, duplicate_conflict=False)])
            if 'vnd.legacy-kcr-listing' in sql:
                return Cursor([dict(id=i, sha256='a'*64, stored_at=NOW-timedelta(seconds=1),
                    raw_id='raw', offer_id='123', complex_id='456') for i in (1,2)])
            return Cursor([])
    rows = classify_run(DB(), 51)
    assert len(rows) == 1 and rows[0]['exclusion_reason'] is None
