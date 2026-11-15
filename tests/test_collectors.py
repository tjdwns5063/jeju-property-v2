import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

import pytest
from bs4 import BeautifulSoup
from collectors.kcr_parsers import (
    parse_listing_card, parse_kcr_detail_metadata, extract_explicit_complex_id,
    parse_kcr_complex_html,
)
from collectors.kcr_detail_crawling import analyze_detail_html,fetch_detail
from collectors.kcr_crawling import AREAID2_CODES,fetch_listings
from collectors.v2_store import parse_sale_price_krw,require_write_permission


def listing_html(title='삼화부영5차 511동', badge=True):
    label = '<span class="ico p_first" title="그린매물">그린</span>' if badge else ''
    return (f'<li class="mark-highlight-box"><a class="saleinfobox" href="/offer/89279060">'
            f'<span class="title">{label}<span>{title}</span></span>'
            '<span class="trade">매매</span><span class="price">5<span>억</span> 3,000<span>만</span><span>원</span></span>'
            '<span class="option">108/84㎡ | 고층 / 11층</span></a></li>')


def test_green_marker_not_part_of_title():
    parsed=parse_listing_card(BeautifulSoup(listing_html(),'html.parser').li,'017')
    assert parsed['raw_title']=='삼화부영5차 511동'
    assert parsed['source_title_text']=='그린 삼화부영5차 511동'
    assert parsed['promotion_badges']==['그린매물']
    assert parsed['source_offer_id']=='89279060'
    assert parsed['raw_area']=='108/84㎡'
    assert parsed['trade_type']=='매매'


def test_normal_title_unchanged():
    parsed=parse_listing_card(BeautifulSoup(listing_html(badge=False),'html.parser').li,'017')
    assert parsed['raw_title']=='삼화부영5차 511동'
    assert parsed['promotion_badges']==[]


def test_id_only_when_explicit():
    assert extract_explicit_complex_id('<p>삼화부영5차 511동 1038026</p>')[0] is None
    assert extract_explicit_complex_id('<input id="aptIdx" value="1038026">')[0]=='1038026'
    assert extract_explicit_complex_id('<a href="/offer?type=apt_info&amp;apt_idx=1038026">정보</a>')[0]=='1038026'
    assert extract_explicit_complex_id('<span data-apt_idx="1038026">단지</span>')[0]=='1038026'
    assert extract_explicit_complex_id('<script>const aptIdx = "1038026";</script>')[0]=='1038026'


def test_conflicting_ids_ignored():
    idx,evidence,conflict=extract_explicit_complex_id('''
        <input id="aptIdx" value="1038026">
        <a href="/offer?type=apt_info&amp;apt_idx=1038025">info</a>''')
    assert idx is None and conflict and len(evidence)==2


def test_detail_link_extract_and_status():
    html='''<div class="saleinfo_wrap">상세 정보</div>
            <a href="/offer?type=apt_info&amp;apt_idx=1038026">단지 정보</a>'''
    status,metadata=analyze_detail_html(html,'89279060')
    assert status=='FETCHED_WITH_COMPLEX'
    assert metadata['kcr_apt_idx']=='1038026'
    assert metadata['kcr_offer_idx']=='89279060'


def test_200_empty_markup_not_success():
    status,_=analyze_detail_html('<html><p>현재 사용할 수 없습니다</p></html>','89279060')
    assert status=='NO_DETAIL_MARKUP'


def test_detail_markup_without_id_keeps_distinct_state():
    status,meta=analyze_detail_html('<div class="saleinfo_wrap">상세 정보</div>','89279060')
    assert status=='FETCHED_WITHOUT_COMPLEX'
    assert meta['kcr_apt_idx'] is None


def test_detail_conflicting_ids_not_accepted():
    html='''<div class="saleinfo_wrap">상세</div><input id="aptIdx" value="1038025">
           <a href="/offer?type=apt_info&amp;apt_idx=1038026">정보</a>'''
    status,meta=analyze_detail_html(html,'89220142')
    assert status=='IDENTITY_CONFLICT'
    assert meta['kcr_apt_idx'] is None


@pytest.mark.parametrize('value,expected',[
    ('5억 3,000만원',530_000_000),('5억원',500_000_000),
    ('2,500만원',25_000_000),('0원',None),('가격협의',None),
    ('5억 2천만원',None),
])
def test_sale_price_strict(value,expected):
    result,status,prov=parse_sale_price_krw(value,'매매')
    assert result==expected
    assert (prov=='SOURCE_PARSED') == (expected is not None)


def test_rent_not_sale():
    assert parse_sale_price_krw('3억 8,000만원','전세')[0] is None


def test_full_scope_has_original_33_codes():
    assert len(AREAID2_CODES)==33
    assert '017' in AREAID2_CODES and '028' in AREAID2_CODES


def test_write_permission_disabled(monkeypatch):
    monkeypatch.delenv('V2_COLLECTOR_WRITE_ENABLED',raising=False)
    with pytest.raises(RuntimeError,match='YES'):
        require_write_permission()


class FakeResponse:
    status_code=200
    ok=True
    text='<ul><li class="nodata">매물 없음</li></ul>'
    def raise_for_status(self): pass

class FakeSession:
    def __init__(self): self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append(kwargs)
        return FakeResponse()


def test_partial_single_area_never_assumed_complete():
    ses=FakeSession()
    items,context,started,ended=fetch_listings(session=ses,areas=('017',),delay=0)
    assert not items and context['area_results']['017']['ended_with_nodata']
    assert len(context['area_results'])==1


def test_404_is_not_detail_success():
    class NotFound(FakeResponse):
        status_code=404
        ok=False
    class Session(FakeSession):
        def get(self,*a,**k):return NotFound()
    result=fetch_detail(Session(),'89279060')
    assert result['status']=='HTTP_404'
    assert result['html'] is None


def test_wrong_offer_page_rejected():
    html = '''<div class="saleinfo_wrap">상세</div><input id="offer_idx" value="99999999">
              <input id="aptIdx" value="1038026">'''
    status,metadata=analyze_detail_html(html,'89279060')
    assert status=='IDENTITY_CONFLICT'
    assert metadata['offer_id_conflict']


def test_scrap_offer_ids_not_mistaken_for_complex_id():
    html='''<div class="complex_infohead"><div class="complexname_info"><h1>삼화부영5차</h1></div></div>
    <input name="scrap[]" value="89279060"><input id="aptIdx" value="1038026">'''
    parsed=parse_kcr_complex_html(html,'1038026')
    assert parsed['kcr_apt_idx']=='1038026'
