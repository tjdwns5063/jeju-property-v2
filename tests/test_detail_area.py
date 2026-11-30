from decimal import Decimal

from collectors.detail_area import detail_area_evidence


def page(plans=(), selected=None, *, fields=True, body=''):
    labels = ('<dl><dt>공급면적</dt><dd><em>108.42</em>㎡</dd></dl>'
              '<dl><dt>전용면적</dt><dd><em>84.77</em>㎡</dd></dl>') if fields else ''
    options = ''.join(f'<li class="apt-size-info-action {"on" if key == selected else ""}" '
                      f'data-apt-size-idx="{key}"></li>' for key, _ in plans)
    table = ''.join(f'<div class="apt-size-area apt-size-{key}"><ul class="areainfo">'
                    f'<li><span>공급면적</span><a>108.42㎡</a></li>'
                    f'<li><span>전용면적</span><a>{area}㎡</a></li></ul></div>'
                    for key, area in plans)
    return (f'<input id="offer_idx" value="12345"><div class="brief_infosection">{labels}</div>'
            f'<ul>{options}</ul><div class="danji_area_tbl">{table}</div><dd class="det_des">{body}</dd>')


def evidence(body, offer='12345'):
    return detail_area_evidence(body, offer, {'kcr_apt_idx': '67890', 'detail_fetch_status': 'FETCHED_WITH_COMPLEX'})


def test_unique_plan_and_duplicate_plans_sharing_measurements():
    one = evidence(page([('101', '84.77'), ('102', '84.83')]))
    assert (one['status'], one['source_area_id']) == ('DETAIL_EXCLUSIVE', '101')
    tied = evidence(page([('101', '84.77'), ('102', '84.77')]))
    assert tied['exclusive_m2'] == Decimal('84.77') and tied['source_area_id'] is None


def test_selected_plan_and_identity_conflicts():
    body = page([('101', '84.77'), ('102', '59.44')], selected='102')
    assert evidence(body)['status'] == 'DETAIL_AREA_CONFLICT'
    assert evidence(body, '12346')['status'] == 'IDENTITY_CONFLICT'


def test_description_is_a_candidate_and_related_listings_are_not_evidence():
    body = page(fields=False, body='전용75.09㎡') + '<dl><dt>전용면적</dt><dd>99.99㎡</dd></dl>'
    got = evidence(body)
    assert got['status'] == 'DESCRIPTION_REVIEW' and got['description_m2'] == Decimal('75.09')
    assert got['exclusive_m2'] is None
    assert evidence(page(fields=False, body='84㎡타입'))['status'] == 'NO_AREA'


def test_completion_uses_only_available_detail_and_is_repeatable():
    import os
    import pytest
    import psycopg

    dsn = os.environ.get('V2_AREA_TEST_DSN')
    if not dsn:
        pytest.skip('isolated area test database required')
    with psycopg.connect(dsn) as conn:
        listing = conn.execute("""
            INSERT INTO v2.listing(provider,source_offer_id) VALUES ('KCR','test-detail-area')
            RETURNING id
        """).fetchone()[0]
        for fetched, stored, status in [(1, 1, 'DETAIL_EXCLUSIVE'), (2, 4, 'DETAIL_AREA_CONFLICT')]:
            payload = conn.execute("""
                INSERT INTO v2.source_payload(provider,content_type,sha256,raw_body,fetched_at,stored_at)
                VALUES ('KCR','text/html',repeat('a',64),'fixture',to_timestamp(%s),to_timestamp(%s))
                RETURNING id
            """, (fetched, stored)).fetchone()[0]
            conn.execute("""
                INSERT INTO v2.kcr_detail_area(payload_id,listing_id,fetched_at,stored_at,exclusive_m2,status)
                VALUES (%s,%s,to_timestamp(%s),to_timestamp(%s),84.77,%s)
            """, (payload, listing, fetched, stored, status))
        for observed, expected in [(0, 'MISSING'), (3, 'VERIFIED'), (5, 'DETAIL_AREA_CONFLICT')]:
            run = conn.execute("""
                INSERT INTO v2.crawl_run(provider,kind) VALUES ('KCR','LIST_COLLECTION') RETURNING id
            """).fetchone()[0]
            conn.execute("""
                INSERT INTO v2.listing_observation(run_id,listing_id,observed_at,raw_area)
                VALUES (%s,%s,to_timestamp(%s),'108/84㎡')
            """, (run, listing, observed))
            conn.execute("""
                UPDATE v2.crawl_run SET status='COMPLETED', is_scope_complete=true,
                  expected_scope_count=33, completed_scope_count=33, source_row_count=1,
                  imported_row_count=1,distinct_offer_count=1,finished_at=now() WHERE id=%s
            """, (run,))
            conn.execute('SELECT v2.resolve_run_detail_areas(%s)', (run,))
            rows = conn.execute("""
                SELECT effective_area_status,exclusive_area_m2,source_area_id FROM v2.listing_price_area
                WHERE run_id=%s AND listing_id=%s
            """, (run, listing)).fetchall()
            assert rows == [(expected, Decimal('84.77') if expected == 'VERIFIED' else None, None)]
        conn.rollback()
