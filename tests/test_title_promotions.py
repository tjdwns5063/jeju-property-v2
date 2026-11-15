"""Run from project root: python -m pytest -q tests/test_title_promotions.py"""
import pytest
from bs4 import BeautifulSoup
from collectors.kcr_parsers import parse_listing_card


def card(title_markup):
    return BeautifulSoup(
        '<li class="mark-highlight-box"><a class="saleinfobox" href="/offer/88218252">'
        f'<span class="title">{title_markup}</span>'
        '<span class="trade">매매</span><span class="price">5억원</span>'
        '<span class="option">108/84㎡ | 9/10층</span>'
        '</a></li>', 'html.parser').li


@pytest.mark.parametrize('markup', [
    '<span class="ico p_first" title="그린매물">그린</span><span>삼화부영3차 310동</span>',
    '<span class="ico premium" title="M우대매물">M우대</span><span>삼화부영3차 310동</span>',
    '<span>M우대</span><span>삼화부영3차 310동</span>',
    'M우대 삼화부영3차 310동',
])
def test_promotion_separated(markup):
    parsed = parse_listing_card(card(markup), '017')
    assert parsed['raw_title'] == '삼화부영3차 310동'
    assert parsed['source_title_text'] in {'그린 삼화부영3차 310동', 'M우대 삼화부영3차 310동'}
    assert len(parsed['promotion_badges']) == 1


@pytest.mark.parametrize('actual', ['그린파크 101동', 'M우대아파트 1동', '삼화부영 M우대동'])
def test_actual_name_is_not_damaged(actual):
    parsed = parse_listing_card(card(f'<span>{actual}</span>'), '017')
    assert parsed['raw_title'] == actual
    assert parsed['promotion_badges'] == []
