import json
import re
import unicodedata

from bs4 import BeautifulSoup, SoupStrainer


def _text(node):
    return node.get_text(" ", strip=True) if node else None


def _label_values(soup):
    values = {}

    for table in soup.select(".danji_detail_tbl"):
        for label in table.select("th"):
            value = label.find_next_sibling("td")
            if value:
                values.setdefault(_text(label), _text(value))

    for selector in (".sd_info.aptinfobox .dt_section", ".article.sd_info .dt_section"):
        for container in soup.select(selector):
            for label in container.select("dt"):
                value = label.find_next_sibling("dd")
                if value:
                    values.setdefault(_text(label), _text(value))

    return values


def _first(values, *labels):
    for label in labels:
        value = values.get(label)
        if value:
            return value
    return None


def _first_number(value):
    if not value:
        return None
    match = re.search(r"\d[\d,]*(?:\.\d+)?", value)
    if not match:
        return None
    return float(match.group(0).replace(",", ""))


def _integer(value):
    number = _first_number(value)
    return int(number) if number is not None else None


def _date_text(value):
    if not value:
        return None
    match = re.search(r"\b\d{4}-\d{2}(?:-\d{2})?\b", value)
    return match.group(0) if match else value.strip() or None


def _complex_metrics(soup):
    values = _label_values(soup)
    household_text = _first(values, "총세대수")
    building_text = _first(values, "총동수")
    if not building_text:
        building_match = re.search(r"\(?\s*([\d,]+)\s*개동", household_text or "")
        building_text = building_match.group(1) if building_match else None

    parking_text = _first(values, "주차대수", "총주차대수")
    per_household_match = re.search(
        r"세대당\s*([\d,]+(?:\.\d+)?)\s*대", parking_text or ""
    )

    heating = _first(values, "난방방식", "난방시설")
    if heating and "/" in heating:
        heating = " ".join(part.strip() for part in heating.split("/") if part.strip())

    return {
        "household_count": _integer(household_text),
        "building_count": _integer(building_text),
        "total_floors": _first(values, "총층수"),
        "heating_type": heating,
        "parking_count": _integer(parking_text),
        "parking_per_household": (
            float(per_household_match.group(1).replace(",", ""))
            if per_household_match
            else None
        ),
        "move_in_date": _date_text(_first(values, "입주시기")),
        "approval_date": _date_text(_first(values, "사용승인일")),
        "constructor": _first(values, "건설사"),
    }


def parse_kcr_complex_metrics(html):
    return _complex_metrics(BeautifulSoup(html or "", "html.parser"))


def _area_types(soup):
    area_table = soup.select_one(".danji_area_tbl")
    if not area_table:
        return None, False

    expected_ids = {
        field.get("value")
        for field in soup.select('input[name="apt_size[]"]')
        if field.get("value") and field.get("value") != "all"
    }
    areas = []
    area_nodes = area_table.select(".apt-size-area")

    for node in area_nodes:
        area_id = None
        for class_name in node.get("class", []):
            match = re.fullmatch(r"apt-size-(\d+)", class_name)
            if match:
                area_id = match.group(1)
                break

        name_node = node.select_one("h4 span")
        fields = {}
        for item in node.select("ul.areainfo li"):
            label = item.find("span")
            if not label:
                continue
            key = _text(label)
            value = _text(item)
            fields[key] = value[len(key):].strip() if value.startswith(key) else value

        area_name = _text(name_node)
        if not area_name:
            continue

        unit_type = fields.get("타입")
        if unit_type in ("", "-"):
            unit_type = None
        if unit_type is None:
            match = re.search(r"\d+\s*([A-Z])㎡", area_name)
            unit_type = match.group(1) if match else None

        areas.append({
            "kcr_area_id": area_id,
            "area_name": area_name,
            "supply_area": _first_number(fields.get("공급면적")),
            "exclusive_area": _first_number(fields.get("전용면적")),
            "unit_type": unit_type,
            "household_count": _integer(fields.get("분양세대수")),
            "room_count": _integer(fields.get("방수")),
            "bathroom_count": _integer(fields.get("욕실수")),
            "bay_count": _integer(fields.get("베이")),
        })

    found_ids = {area["kcr_area_id"] for area in areas if area["kcr_area_id"]}
    complete = bool(areas) and (
        found_ids == expected_ids if expected_ids else len(areas) == len(area_nodes)
    )
    return areas, complete


def parse_kcr_complex_html(html, requested_apt_idx, *, restrict_id_to_header=False):
    soup = BeautifulSoup(html or "", "html.parser")
    heading = soup.select_one(".complex_infohead .complexname_info h1")
    if not heading:
        raise ValueError("KCR complex name element not found")

    category_node = heading.find("span")
    category = _text(category_node)
    full_name = _text(heading) or ""
    complex_name = full_name[len(category):].strip() if category and full_name.startswith(category) else full_name
    if not complex_name:
        raise ValueError("KCR complex name is empty")

    page_apt_idx = None
    id_scope = heading.find_parent(class_="complex_infohead") if restrict_id_to_header else soup
    for field in id_scope.select("input[data-apt_idx], input[data-apt-idx], input#aptIdx, input[name='aptIdx']"):
        page_apt_idx = (field.get("data-apt_idx") or field.get("data-apt-idx") or field.get("value"))
        if page_apt_idx:
            break
    if page_apt_idx and str(page_apt_idx) != str(requested_apt_idx):
        raise ValueError("KCR aptIdx on page does not match requested ID")

    address = _text(soup.select_one(".complex_infohead .complex_info"))
    coordinates = None
    for map_node in soup.select(".cof-mapview[data-center]"):
        try:
            center = json.loads(map_node.get("data-center", ""))
            if center.get("lat") is not None and center.get("lng") is not None:
                coordinates = (float(center["lat"]), float(center["lng"]))
                break
        except (TypeError, ValueError, json.JSONDecodeError):
            continue

    area_types, area_types_complete = _area_types(soup)
    return {
        "kcr_apt_idx": str(requested_apt_idx),
        "complex_name": complex_name,
        "category": category,
        "representative_address": address,
        **_complex_metrics(soup),
        "latitude": coordinates[0] if coordinates else None,
        "longitude": coordinates[1] if coordinates else None,
        "area_types": area_types,
        "area_types_complete": area_types_complete,
    }


def parse_kcr_detail_metadata(html, fallback_offer_idx=None):
    soup = BeautifulSoup(html or "", "html.parser")
    offer_node = soup.select_one("input#offer_idx")
    apt_node = soup.select_one("input#aptIdx")
    size_node = soup.select_one("input#aptSizeArea")

    building = None
    for container in soup.select(".dt_section"):
        for label in container.select("dt"):
            value = label.find_next_sibling("dd")
            if not value:
                continue
            label_text = _text(label)
            if label_text == "해당동" and building is None:
                building = _text(value)

    area_node = soup.select_one("li.apt-size-info-action.on[data-apt-size-idx]")

    return {
        "kcr_offer_idx": (offer_node.get("value") if offer_node else None) or fallback_offer_idx,
        "kcr_apt_idx": (apt_node.get("value") if apt_node else None),
        "kcr_area_id": area_node.get("data-apt-size-idx") if area_node else None,
        "kcr_apt_size_area": _first_number(size_node.get("value")) if size_node else None,
        "building_label": building,
        **_complex_metrics(soup),
    }

# --- V2 parsing rules: explicit source IDs only (no name-based inference) ---
from urllib.parse import parse_qs, urlsplit

PARSER_VERSION = 'kcr-v2-2026-11-15-a'


def _nonempty_id(value):
    value = str(value or '').strip()
    return value if re.fullmatch(r'\d{5,15}', value) else None


def extract_explicit_complex_id(html):
    """Returns (apt_idx, evidence, conflict). Never infer from title or address.

    A value in the requested URL of a *complex-info link* counts as evidence.
    Mixed/contradictory IDs return None rather than guessing.
    """
    soup = BeautifulSoup(html or '', 'html.parser')
    found = []

    def add(value, where):
        value = _nonempty_id(value)
        if value:
            found.append({'value': value, 'source': where})

    for el in soup.select('input#aptIdx, input[name="aptIdx"], input[name="apt_idx"]'):
        add(el.get('value'), 'hidden_input')
    for el in soup.select('[data-apt_idx], [data-apt-idx]'):
        add(el.get('data-apt_idx') or el.get('data-apt-idx'), 'data_attribute')
    for el in soup.select('a[href]'):
        url = el.get('href') or ''
        parsed = urlsplit(url)
        params = parse_qs(parsed.query)
        if params.get('type') == ['apt_info']:
            for value in params.get('apt_idx', []):
                add(value, 'complex_info_href')
    # Only literal, explicitly named JS variables. Do not match loose numbers.
    for el in soup.select('script'):
        js = el.string or ''
        for match in re.finditer(r'(?<![\w])(?:aptIdx|apt_idx)\s*[:=]\s*[\'\"]?(\d{5,15})[\'\"]?', js):
            add(match.group(1), 'script_explicit_variable')

    values = {x['value'] for x in found}
    if len(values) != 1:
        return None, found, len(values) > 1
    return next(iter(values)), found, False


def _listing_title_and_promotions(title_node):
    """Separate *leading* Kyocharo ad labels from the actual listing title.

    Keep the source text intact. Do not strip arbitrary words within a
    property name or match a substring such as '그린파크'.
    """
    import copy

    original = _text(title_node)
    if not title_node:
        return None, original, []

    clean = copy.copy(title_node)
    promotions = []
    for node in list(clean.select('span, em, i')):
        visible = _text(node) or ''
        advertised = (node.get('title') or '').strip()
        css_classes = set(node.get('class') or ())
        is_green_badge = ('p_first' in css_classes and 'ico' in css_classes) or advertised == '그린매물'
        is_m_badge = visible == 'M우대' and ('ico' in css_classes or '우대' in advertised)
        if is_green_badge or is_m_badge:
            label = advertised or visible
            if label and label not in promotions:
                promotions.append(label)
            node.decompose()

    title = _text(clean)
    # Some layouts render the M우대 label as plain text, not a badge tag.
    # Only a separate *leading token* is removed; never erase it mid-title.
    if title:
        match = re.match(r'^M우대(?=\s+)\s*', title)
        if match and title[match.end():].strip():
            title = title[match.end():].strip()
            if not any('M우대' in label for label in promotions):
                promotions.append('M우대')
    return title or None, original, promotions


def parse_listing_card(item, areaid2):
    """Read only values actually present in list markup.

    Ad labels (그린, M우대) are separate from the apartment name.
    """
    link = item.select_one('a.saleinfobox[href]')
    if not link:
        raise ValueError('missing offer link')
    matched = re.search(r'/offer/(\d+)(?:/|$)', urlsplit(link['href']).path)
    if not matched:
        raise ValueError('invalid offer id in href')
    offer_id = matched.group(1)
    title, title_source, promotions = _listing_title_and_promotions(item.select_one('.title'))
    price_node = item.select_one('.price')
    option = _text(item.select_one('.option')) or ''
    area, sep, floor = option.partition('|')
    source_complex_id, evidence, conflict = extract_explicit_complex_id(str(item))
    # A conflicting list ID must not silently become a confirmed relation.
    if conflict:
        source_complex_id = None
    return {
        'source_offer_id': offer_id,
        'raw_id': f'KCR_{offer_id}',
        'area_id': str(areaid2),
        'raw_title': title or None,
        'normalized_complex_name': listing_complex_name(title),
        'source_title_text': title_source,
        'promotion_badges': promotions,
        'raw_price': _text(price_node),
        'raw_area': area.strip() or None,
        'raw_floor': floor.strip() if sep else None,
        'raw_html': str(item),
        'kcr_apt_idx': source_complex_id,
        'complex_id_evidence': evidence,
        'complex_id_conflict': conflict,
        'trade_type': _text(item.select_one('.trade')),
    }


# Retain old helper's other fields but fix the over-narrow #aptIdx check.
_original_parse_kcr_detail_metadata = parse_kcr_detail_metadata


def parse_kcr_detail_metadata(html, fallback_offer_idx=None):
    metadata = _original_parse_kcr_detail_metadata(html, fallback_offer_idx)
    apt_idx, evidence, conflict = extract_explicit_complex_id(html)
    metadata['offer_id_conflict'] = bool(
        fallback_offer_idx and metadata.get('kcr_offer_idx')
        and str(metadata['kcr_offer_idx']) != str(fallback_offer_idx)
    )
    metadata['kcr_apt_idx'] = apt_idx
    metadata['complex_id_evidence'] = evidence
    metadata['complex_id_conflict'] = conflict
    return metadata


LISTING_MATCH_FIELDS = frozenset(
    {"소재지", "도로명주소", "지번주소", "해당동", "전용면적", "아파트명", "단지명"}
)
_OFFER_BADGE = re.compile(r"^(?:그린매물|M우대|우대매물)\s+", re.IGNORECASE)
_OFFER_BUILDING = r"(?:제?\s*(?:[0-9*]{1,5}|[A-Za-z가-힣])\s*동(?:동)?|단일동|본동)"
_OFFER_BUILDING_SUFFIX = re.compile(rf"(?:\s+{_OFFER_BUILDING}|\s*\({_OFFER_BUILDING}\))$")


def listing_complex_name(title):
    """Normalize the advertised name while retaining phase and block numbers."""
    value = " ".join(unicodedata.normalize("NFKC", title or "").split())
    value = _OFFER_BADGE.sub("", value)
    value = _OFFER_BUILDING_SUFFIX.sub("", value).strip()
    value = re.sub(r"(?i)e\s*[-‐–—]?\s*편한\s*세상", "이편한세상", value)
    value = re.sub(r"(?i)s\s*[-‐–—]?\s*클래스", "에스클래스", value)
    return value or None


def parse_listing_match_fields(html):
    """Read labeled fields for public-complex matching from a listing detail."""
    fields = {}
    soup = BeautifulSoup(html or "", "html.parser", parse_only=SoupStrainer(["dt", "dd"]))
    for term in soup.find_all("dt"):
        label = _text(term)
        value = term.find_next_sibling()
        if label in LISTING_MATCH_FIELDS and value and value.name == "dd":
            text = " ".join(unicodedata.normalize("NFKC", _text(value) or "").split())
            if text:
                fields.setdefault(label, set()).add(text)
    return {label: sorted(values) for label, values in sorted(fields.items())}
