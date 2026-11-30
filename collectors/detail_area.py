"""Extract area evidence from the advertised unit and its own KCR floor-plan table."""
from decimal import Decimal
import re

from lxml import html
from lxml.etree import ParserError

NUMBER = r'[0-9]{1,6}(?:\.[0-9]{1,4})?'
SQUARE_METRES = re.compile(rf'^\s*({NUMBER})\s*(?:㎡|m²|m2)(?:\s|$)', re.I)
DESCRIPTION_AREA = re.compile(rf'전용(?:면적)?\s*[:：]?\s*({NUMBER})\s*(?:㎡|m²|m2)', re.I)


def metres(node):
    match = SQUARE_METRES.match(' '.join(node.itertext()).strip())
    if match and Decimal(match[1]) > 0:
        return Decimal(match[1])
    return None


def detail_area_evidence(body, offer, metadata):
    evidence = dict(source_complex_id=metadata.get('kcr_apt_idx'), source_area_id=None,
                    supply_m2=None, exclusive_m2=None, description_m2=None, status='NO_AREA')
    if metadata.get('detail_fetch_status') == 'IDENTITY_CONFLICT' or metadata.get('identity_conflict'):
        return dict(evidence, status='IDENTITY_CONFLICT')
    if metadata.get('detail_fetch_status') not in ('FETCHED_WITH_COMPLEX', 'FETCHED_WITHOUT_COMPLEX'):
        return evidence
    try:
        doc = html.fromstring(body or '')
    except ParserError:
        return evidence
    ids = doc.xpath('//input[@id="offer_idx"]/@value')
    if set(ids) != {offer}:
        return dict(evidence, status='IDENTITY_CONFLICT' if ids else 'NO_AREA')

    fields = {}
    for section in doc.find_class('brief_infosection'):
        for term in section.xpath('.//dt[normalize-space()="전용면적" or normalize-space()="공급면적"]'):
            value = term.getnext()
            if value is not None and value.tag == 'dd':
                fields.setdefault(term.text_content().strip(), set()).add(metres(value))
    if any(len(values) > 1 for values in fields.values()):
        return dict(evidence, status='DETAIL_AREA_CONFLICT')
    exclusive = next(iter(fields.get('전용면적', ())), None)
    supply = next(iter(fields.get('공급면적', ())), None)
    evidence.update(exclusive_m2=exclusive, supply_m2=supply)
    if exclusive is None:
        # Free text can refer to a different unit. Retain a review candidate only.
        values = {Decimal(v) for node in doc.find_class('det_des')
                  for v in DESCRIPTION_AREA.findall(node.text_content()) if Decimal(v) > 0}
        if len(values) == 1:
            evidence.update(description_m2=values.pop(), status='DESCRIPTION_REVIEW')
        return evidence

    evidence['status'] = 'DETAIL_EXCLUSIVE'
    if supply is not None and supply < exclusive:
        return dict(evidence, status='DETAIL_AREA_CONFLICT')
    if not evidence['source_complex_id']:
        return evidence

    options = doc.find_class('apt-size-info-action')
    offered = {node.get('data-apt-size-idx') for node in options}
    selected = {node.get('data-apt-size-idx') for node in options if 'on' in node.classes}
    plans = {}
    for table in doc.find_class('danji_area_tbl'):
        for node in table.find_class('apt-size-area'):
            ids = [c[9:] for c in node.classes if re.fullmatch(r'apt-size-[0-9]+', c)]
            if len(ids) != 1 or ids[0] in plans:
                return dict(evidence, status='DETAIL_AREA_CONFLICT')
            values = {label.text_content().strip(): metres(label.getnext())
                      for label in node.xpath('.//ul[@class="areainfo"]/li/span')
                      if label.getnext() is not None}
            plans[ids[0]] = (values.get('공급면적'), values.get('전용면적'))
    if len(selected) > 1:
        return dict(evidence, status='DETAIL_AREA_CONFLICT')
    if selected:
        key = selected.pop()
        plan = plans.get(key)
        if plan and plan[1] is not None:
            if plan[1] != exclusive:
                return dict(evidence, status='DETAIL_AREA_CONFLICT')
            if supply is None or plan[0] == supply:
                evidence['source_area_id'] = key
    elif plans and offered == set(plans) and all(s and e for s, e in plans.values()):
        matches = [key for key, pair in plans.items() if pair == (supply, exclusive)]
        if exclusive not in {e for _, e in plans.values()}:
            return dict(evidence, status='DETAIL_AREA_CONFLICT')
        if len(matches) == 1:
            evidence['source_area_id'] = matches[0]
    return evidence


def store_detail_area(conn, listing_id, payload_id, evidence):
    conn.execute("""
        INSERT INTO v2.kcr_detail_area
            (payload_id,listing_id,fetched_at,stored_at,source_complex_id,source_area_id,
             supply_m2,exclusive_m2,description_m2,status)
        SELECT id,%s,fetched_at,stored_at,%s,%s,%s,%s,%s,%s
        FROM v2.source_payload WHERE id=%s
        ON CONFLICT (payload_id) DO NOTHING
    """, (listing_id, evidence['source_complex_id'], evidence['source_area_id'],
          evidence['supply_m2'], evidence['exclusive_m2'], evidence['description_m2'],
          evidence['status'], payload_id))
