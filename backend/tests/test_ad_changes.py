from datetime import date
from decimal import Decimal
import os

import pytest

from app.db import connection
from app.domain.ad_changes import _groups, _transition, analyze_day


def sale(amount):
    return {'trade_type': '매매', 'price_amount_krw': amount,
            'price_parse_status': 'PARSED', 'price_provenance': 'SOURCE_PARSED'}


def test_conflicting_card_keeps_complex_inventory_without_verified_area():
    verified = dict(source_complex_id='1037892', source_area_id='10171561',
                    area_status='VERIFIED', effective_area_status='VERIFIED',
                    evidence_grade='DIRECT_SOURCE_VERIFIED', complex_exists=True,
                    area_matches=1, area_consistent=True)
    rows = {'consistent': verified, 'conflict': dict(verified, effective_area_status='CARD_AREA_CONFLICT')}
    groups = _groups(rows, {})
    assert groups['COMPLEX', '1037892'] == rows
    assert set(groups['AREA', '1037892', '10171561']) == {'consistent'}
    assert set(groups['AREA', '1037892', None]) == {'conflict'}


def test_median_effect_and_group_membership():
    before = {'cut': sale(100), 'raise': sale(200), 'left': sale(300), 'unseen': sale(400)}
    after = {'cut': sale(80), 'raise': sale(220), 'joined': sale(95), 'reappeared': sale(90)}
    result = _transition(
        before, after, previous_ids=set(before) | {'joined'}, current_ids=set(after) | {'left'},
        last_seen={'reappeared': date(2026, 11, 16)}, streak=2, day=date(2026, 11, 21),
    )
    assert [result[k] for k in ('continued', 'appeared', 'unseen', 'joined_group', 'left_group')] == [2, 1, 1, 1, 1]
    assert result['reappeared_after'] == {'one_day': 0, 'multiple_days': 0, 'gap_unknown': 1}
    paired = result['paired_sale_prices']
    assert (paired['cut'], paired['raised'], paired['cut_pct']) == (1, 1, '50')
    assert result['paired_price_effect_krw'] == -5
    assert result['composition_effect_krw'] == Decimal('-152.5')
    assert result['inventory_median_change_krw'] == Decimal('-157.5')


@pytest.mark.skipif(os.environ.get('KCR_S1_OBSERVED_TEST') != '1',
                    reason='requires the retained V2 KCR observations for runs 51–56')
def test_retained_kcr_observations():
    with connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        assert conn.execute("SHOW transaction_read_only").fetchone()['transaction_read_only'] == 'on'
        report = analyze_day(conn, date(2026, 11, 21))
        assert report == analyze_day(conn, date(2026, 11, 21))
        gap = analyze_day(conn, date(2026, 11, 17))
        assert gap['status'] == 'MISSING_CURRENT' and gap['groups'] == []
        after_gap = analyze_day(conn, date(2026, 11, 18))
        assert after_gap['status'] == 'NO_COMPARABLE_PREVIOUS'
        assert after_gap['consecutive_completed_days'] == 1
        assert after_gap['groups'][0]['current']['inventory'] == 8078
        assert all(group['transition'] is None for group in after_gap['groups'])

    assert report['status'] == 'COMPARABLE'
    assert report['consecutive_completed_days'] == 4
    assert (report['previous_run']['run_id'], report['current_run']['run_id']) == (55, 56)
    groups = {g['group']: g for g in report['groups']}
    overall = groups['ALL',]
    change = overall['transition']
    assert (overall['previous']['inventory'], overall['current']['inventory']) == (8011, 8075)
    assert (change['continued'], change['appeared'], change['unseen']) == (6139, 1936, 1872)
    assert (change['first_in_history'], change['reappeared'], change['reappeared_after']['one_day']) == (1932, 4, 4)
    paired = change['paired_sale_prices']
    assert (paired['count'], paired['cut'], paired['raised'], paired['unchanged']) == (5518, 9, 0, 5509)
    assert Decimal(paired['cut_pct']).quantize(Decimal('.01')) == Decimal('.16')
    assert {'offer_id': '84433846', 'before_krw': 400000000,
            'after_krw': 345000000, 'change_pct': '-13.75'} in paired['changes']
    assert overall['current']['sale_prices']['median_krw'] == overall['previous']['sale_prices']['median_krw'] == 420000000

    area = groups['AREA', '1044533', '10195762']
    assert (area['previous']['inventory'], area['current']['inventory']) == (8, 11)
    assert (area['previous']['sale_prices']['median_krw'], area['current']['sale_prices']['median_krw']) == (680000000, 630000000)
    change = area['transition']
    assert (change['appeared'], change['joined_group'], change['paired_sale_prices']['unchanged']) == (0, 3, 8)
    assert (change['paired_price_effect_krw'], change['composition_effect_krw']) == (0, -50000000)

    for group in groups.values():
        change = group['transition']
        assert group['previous']['inventory'] == change['continued'] + change['unseen'] + change['left_group']
        assert group['current']['inventory'] == change['continued'] + change['appeared'] + change['joined_group']
        assert sum(group['current']['consecutive_observed_days_lower_bound'].values()) == group['current']['inventory']
        paired = change['paired_sale_prices']
        assert paired['count'] == paired['cut'] + paired['raised'] + paired['unchanged']
        if change['composition_effect_krw'] is not None:
            assert change['inventory_median_change_krw'] == change['composition_effect_krw'] + change['paired_price_effect_krw']
