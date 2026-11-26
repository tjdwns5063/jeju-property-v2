import pytest

from app.domain.price_response import amount_summary, compare_official_prices, compare_prices, comparison_status


def test_gate_observation_day():
    assert comparison_status(has_complete_run=False, asking_count=20,
                             confirmed_mapping_count=1, transaction_count=10) == 'NO_COMPLETE_LIST_RUN_ON_DATE'


def test_gate_asking_and_mapping():
    assert comparison_status(has_complete_run=True, asking_count=0,
                             confirmed_mapping_count=1, transaction_count=20) == 'NO_VERIFIED_ASKING'
    assert comparison_status(has_complete_run=True, asking_count=20,
                             confirmed_mapping_count=0, transaction_count=20) == 'NO_CONFIRMED_MOLIT_MAPPING'


def test_sample_thresholds():
    assert comparison_status(has_complete_run=True, asking_count=2,
                             confirmed_mapping_count=1, transaction_count=8) == 'INSUFFICIENT_ASKING_SAMPLES'
    assert comparison_status(has_complete_run=True, asking_count=8,
                             confirmed_mapping_count=1, transaction_count=2) == 'INSUFFICIENT_TRANSACTION_SAMPLES'


def test_comparable_decimal_median_and_gap():
    result = compare_prices(has_complete_run=True, asking=[200, 250, 300],
                            confirmed_mapping_count=1, transactions=[100, 100, 200])
    assert result['status'] == 'COMPARABLE'
    assert result['asking']['median_krw'] == '250'
    assert result['transactions']['median_krw'] == '100'
    assert result['gap_percent'] == '150'


def test_amount_summary_no_floating_error():
    assert amount_summary([10, 11]) == {'sample_count': 2, 'median_krw': '10.5'}
    result = compare_prices(has_complete_run=True, asking=[100],
                            confirmed_mapping_count=0, transactions=[])
    assert result['gap_percent'] is None
    assert result['asking']['sample_count'] == 1


@pytest.mark.parametrize('mapping,all_areas,asking,sales,status,reasons,gap', [
    ('ADDRESS_NAME_MATCH', False, [60]*3, [80]*3, 'ESTIMATED', ['ADDRESS_NAME_MATCH'], '-25'),
    ('ADDRESS_NAME_MATCH', True, [80], [80], 'ESTIMATED', ['ADDRESS_NAME_MATCH', 'ALL_AREAS', 'SMALL_SAMPLE'], '0'),
    ('CONFIRMED', False, [120], [100]*3, 'ESTIMATED', ['SMALL_SAMPLE'], '20'),
    ('CONFIRMED', False, [120]*3, [100]*3, 'COMPARABLE', [], '20'),
    ('ADDRESS_NAME_MATCH', False, [120], [], 'NO_TRANSACTIONS_IN_SELECTION', [], None),
    ('UNMAPPED', False, [120], [], 'NO_LINK_EVIDENCE', [], None),
    ('CONFIRMED', False, [], [100], 'NO_VERIFIED_ASKING', [], None),
])
def test_official_gap(mapping, all_areas, asking, sales, status, reasons, gap):
    result = compare_official_prices(has_complete_run=True, mapping_status=mapping, all_areas=all_areas,
                                     asking=asking, transactions=sales)
    assert (result['status'], result['estimate_reasons'], result['gap_percent']) == (status, reasons, gap)
