"""Read-only diagnostic UI for KCR listings without a KCR complex link.

This is intentionally NOT an identity matching engine. It never persists suggestions.
The filter area is the KCR crawl area code, not a verified legal-dong code.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..db import connection

router = APIRouter(tags=["매물 단지 연결 조사"])

# Region names are inferred from addresses found in historical KCR data. These
# are UI hints, NOT authoritative KCR code definitions or legal-dong mappings.
AREA_HINTS = {
    "000": "건입동", "001": "구좌읍", "003": "노형동", "004": "도남동",
    "005": "도두일동", "008": "도련일동", "009": "도련이동", "012": "봉개동",
    "013": "삼도일동", "014": "삼도이동", "016": "삼양일동", "017": "삼양이동",
    "020": "아라일동", "021": "아라이동", "023": "애월읍", "024": "연동",
    "028": "오라이동", "031": "외도일동", "032": "외도이동", "035": "용담일동",
    "036": "용담이동", "037": "용담삼동", "040": "월평동권",
    "041": "이도일동", "042": "이도이동", "045": "이호이동", "047": "일도일동",
    "048": "일도이동", "052": "조천읍", "054": "한경면", "055": "한림읍",
    "057": "화북일동", "058": "화북이동",
}


def _queries(scope: str) -> tuple[str, bool]:
    """Return fixed SQL text and whether it takes the requested KST day as a parameter.

    We only use the existing V2 schema; no migrations or legacy database access.
    """
    if scope == "latest":
        return """
        WITH selected_run AS (
            SELECT run_id, day, finished_at FROM v2.daily_complete_list_run
            WHERE day=COALESCE(%s, (SELECT MAX(day) FROM v2.daily_complete_list_run))
        ),
        base AS (
            SELECT l.id AS listing_id, l.source_offer_id,
                sr.day AS observed_day, sr.finished_at AS run_finished_at,
                l.source_complex_id AS listing_complex_id,
                NULLIF(BTRIM(o.source_complex_id),'') AS source_complex_id,
                NULLIF(BTRIM(p.raw_json->>'kcr_apt_idx'),'') AS raw_current_complex_id,
                NULLIF(BTRIM(v.raw_json->>'kcr_apt_idx'),'') AS observation_version_complex_id,
                COALESCE(NULLIF(BTRIM(v.raw_json->>'area_id'),''),
                         NULLIF(BTRIM(p.raw_json->>'area_id'),''), 'UNKNOWN') AS area_code,
                p.raw_json->>'raw_title' AS title,
                p.raw_json->>'raw_price' AS current_raw_price,
                p.raw_json->>'raw_area' AS current_raw_area,
                p.raw_json->>'raw_floor' AS current_raw_floor,
                o.raw_price AS observed_price,
                o.raw_area AS observed_area,
                o.trade_type, o.source_area_id, o.price_provenance,
                EXISTS (SELECT 1 FROM v2.legacy_confirmed_listing_mapping lm
                        WHERE lm.listing_id=l.id) AS legacy_confirmed_link
            FROM selected_run sr
            JOIN v2.listing_observation o ON o.run_id=sr.run_id
            JOIN v2.listing l ON l.id=o.listing_id AND l.provider='KCR'
            LEFT JOIN v2.source_payload p ON p.id=l.latest_payload_id
            LEFT JOIN v2.source_payload v ON v.id=o.raw_payload_id
        ),
        classified AS (
            SELECT base.*,
                CASE WHEN source_complex_id IS NULL THEN 'MISSING_SOURCE_ID'
                     WHEN c.id IS NULL THEN 'UNKNOWN_COMPLEX_ID'
                     ELSE 'LINKED' END AS issue
            FROM base
            LEFT JOIN v2.complex c ON c.primary_kcr_apt_idx=base.source_complex_id
        )
        """, True
    if scope == "raw":
        return """
        WITH base AS (
            SELECT l.id AS listing_id, l.source_offer_id,
                NULL::date AS observed_day, NULL::timestamptz AS run_finished_at,
                l.source_complex_id AS listing_complex_id,
                NULLIF(BTRIM(p.raw_json->>'kcr_apt_idx'),'') AS source_complex_id,
                NULLIF(BTRIM(p.raw_json->>'kcr_apt_idx'),'') AS raw_current_complex_id,
                NULL::text AS observation_version_complex_id,
                COALESCE(NULLIF(BTRIM(p.raw_json->>'area_id'),''),'UNKNOWN') AS area_code,
                p.raw_json->>'raw_title' AS title,
                p.raw_json->>'raw_price' AS current_raw_price,
                p.raw_json->>'raw_area' AS current_raw_area,
                p.raw_json->>'raw_floor' AS current_raw_floor,
                NULL::text AS observed_price, NULL::text AS observed_area,
                NULL::text AS trade_type, l.source_area_id,
                NULL::text AS price_provenance,
                EXISTS (SELECT 1 FROM v2.legacy_confirmed_listing_mapping lm
                        WHERE lm.listing_id=l.id) AS legacy_confirmed_link
            FROM v2.listing l
            JOIN v2.source_payload p ON p.id=l.latest_payload_id
            WHERE l.provider='KCR' AND p.raw_json ? 'kcr_offer_idx'
        ),
        classified AS (
            SELECT base.*,
                CASE WHEN source_complex_id IS NULL THEN 'MISSING_SOURCE_ID'
                     WHEN c.id IS NULL THEN 'UNKNOWN_COMPLEX_ID'
                     ELSE 'LINKED' END AS issue
            FROM base
            LEFT JOIN v2.complex c ON c.primary_kcr_apt_idx=base.source_complex_id
        )
        """, False
    raise ValueError(f"Unknown scope: {scope}")


def _area_title(code: str) -> str:
    if code == "UNKNOWN":
        return "지역 미확인"
    hint = AREA_HINTS.get(code)
    return f"{code} · {hint} (추정)" if hint else f"지역코드 {code}"


def _title_parts(raw_title: str | None) -> tuple[str, str | None]:
    """Split KCR's '그린' promotional marker from the visible listing title.

    The saved raw title is never mutated. This is a DISPLAY/SEARCH helper only;
    it is not evidence that a listing belongs to a specific apartment complex.
    """
    original = unicodedata.normalize("NFKC", raw_title or "").strip()
    match = re.match(r"^그린\s+", original)
    if match:
        return original[match.end():].strip(), "그린 (우대매물 표시)"
    return original, None


def _name_key(value: str | None, *, listing_title: bool = False) -> str:
    """Conservative name hint, never an assertion of an identity match."""
    text = unicodedata.normalize("NFKC", value or "").strip()
    if listing_title:
        text, _ = _title_parts(text)
        text = re.sub(r"\s+\d{1,4}동(?:\s.*)?$", "", text)
        text = re.sub(r"\s+단일동(?:\s.*)?$", "", text)
    return re.sub(r"[^0-9a-z가-힣]", "", text.casefold())


def _name_hints(rows: list[dict], complexes: list[dict], sibling_rows: list[dict] | None = None) -> list[dict]:
    """Add unverified exact-title name suggestions, no address inference or writes."""
    by_name: dict[str, list[dict]] = {}
    for comp in complexes:
        key = _name_key(comp.get("name"))
        if key and comp.get("primary_kcr_apt_idx"):
            by_name.setdefault(key, []).append({
                "kcr_apt_idx": comp["primary_kcr_apt_idx"],
                "name": comp["name"],
                "address": comp.get("address"),
            })
    by_sibling: dict[tuple[str, str], dict[str, dict]] = {}
    for sibling in (sibling_rows or []):
        key = _name_key(sibling.get("title"), listing_title=True)
        area = sibling.get("area_code") or "UNKNOWN"
        apt = sibling.get("apt_idx")
        if len(key) >= 3 and apt:
            bucket = by_sibling.setdefault((area, key), {})
            if apt not in bucket:
                bucket[apt] = {
                    "kcr_apt_idx": apt,
                    "source_offer_id": sibling["source_offer_id"],
                }
    result: list[dict] = []
    for row in rows:
        r = dict(row)
        offer = str(r["source_offer_id"])
        # The source website may require interactive browsing; this is only a link.
        r["kcr_url"] = (f"https://land.jejukcr.com/offer/{quote(offer, safe='')}"
                        if re.fullmatch(r"\d{1,18}", offer) else None)
        r["display_title"], r["promotion_label"] = _title_parts(r.get("title"))
        name = _name_key(r.get("title"), listing_title=True)
        candidates = by_name.get(name, [])[:5] if len(name) >= 3 else []
        r["same_title_complexes"] = candidates
        siblings = list(by_sibling.get((r.get("area_code"), name), {}).values())
        r["same_title_linked_listings"] = [s for s in siblings if s["source_offer_id"] != offer][:5]
        r["area_label"] = _area_title(r["area_code"])
        r["clues"] = []
        if r.get("promotion_label"):
            r["clues"].append("'그린'은 제주교차로 우대매물 표시로 제목에서 분리함 (원문은 보존)")
        if r["issue"] == "MISSING_SOURCE_ID" and r.get("raw_current_complex_id"):
            r["clues"].append("현재 원본에는 단지번호가 있지만 해당 관측에는 없음")
        if r.get("legacy_confirmed_link"):
            r["clues"].append("과거 검증된 매물 연결 기록이 별도로 존재")
        if r["same_title_linked_listings"]:
            r["clues"].append("같은 지역에서 이름이 같은 다른 매물에는 단지번호가 있음 (미확정)")
        if candidates:
            r["clues"].append("제목과 같은 이름의 제주교차로 단지 존재 (미확정)")
        if not r.get("title"):
            r["clues"].append("현재 원본 제목 없음")
        result.append(r)
    return result


@router.get("/investigate/unlinked", include_in_schema=False)
def unlinked_page():
    return FileResponse(Path(__file__).resolve().parent.parent / "static" / "unlinked.html",
                        media_type="text/html; charset=utf-8")


@router.get("/api/v2/investigate/unlinked/summary")
def unlinked_summary(scope: str = Query(default="latest", pattern="^(latest|raw)$"),
                     day: date | None = None) -> dict:
    base, takes_day = _queries(scope)
    sql = base + """
       SELECT area_code, COUNT(*)::integer AS total,
           COUNT(*) FILTER (WHERE issue='LINKED')::integer AS linked,
           COUNT(*) FILTER (WHERE issue='MISSING_SOURCE_ID')::integer AS missing_source_id,
           COUNT(*) FILTER (WHERE issue='UNKNOWN_COMPLEX_ID')::integer AS unknown_complex_id,
           COUNT(*) FILTER (WHERE issue<>'LINKED')::integer AS unlinked
       FROM classified GROUP BY area_code ORDER BY area_code
    """
    try:
        with connection() as conn:
            rows = conn.execute(sql, (day,) if takes_day else ()).fetchall()
            days = conn.execute(
                "SELECT day FROM v2.daily_complete_list_run ORDER BY day DESC LIMIT 60"
            ).fetchall()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="V2 매물 조사 데이터를 읽지 못했습니다") from exc
    regions = [dict(x, label=_area_title(x["area_code"])) for x in rows]
    return {
        "scope": scope,
        "selected_day": str(day) if day else (str(days[0]["day"]) if days and scope == "latest" else None),
        "available_days": [str(r["day"]) for r in days],
        "total": sum(r["total"] for r in regions),
        "linked": sum(r["linked"] for r in regions),
        "unlinked": sum(r["unlinked"] for r in regions),
        "missing_source_id": sum(r["missing_source_id"] for r in regions),
        "unknown_complex_id": sum(r["unknown_complex_id"] for r in regions),
        "regions": regions,
        "notes": [
            "최근 정상 목록은 마지막 완전 수집일 1회를 의미합니다. 상세·재투영 기록은 포함하지 않습니다.",
            "원본 전체 보기에서는 이관 당시의 최신 원본을 기준으로 합니다. 현재 운영 사이트 전체 매물을 뜻하지 않습니다.",
            "지역명은 기존 자료의 주소에서 추정한 참고 표기이며, 실제 필터 기준은 제주교차로 수집 지역코드입니다.",
            "원본 매물 제목은 최신 원본의 값입니다. 과거 관측일의 제목이라고 보장하지 않습니다.",
            "제목 앞의 '그린'은 우대매물 표시이므로 화면에서는 분리합니다. 원문은 변경하지 않습니다.",
        ],
    }


@router.get("/api/v2/investigate/unlinked/items")
def unlinked_items(
    scope: str = Query(default="latest", pattern="^(latest|raw)$"),
    day: date | None = None,
    area_code: str = Query(default="", max_length=16),
    keyword: str = Query(default="", max_length=120),
    issue: str = Query(default="ALL", pattern="^(ALL|MISSING_SOURCE_ID|UNKNOWN_COMPLEX_ID)$"),
    promotion: str = Query(default="ALL", pattern="^(ALL|GREEN|NONE)$"),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=40, ge=1, le=100),
) -> dict:
    base, takes_day = _queries(scope)
    constraints = ["issue <> 'LINKED'"]
    params: list = [day] if takes_day else []
    if area_code:
        constraints.append("area_code = %s")
        params.append(area_code)
    if issue != "ALL":
        constraints.append("issue = %s")
        params.append(issue)
    if promotion == "GREEN":
        constraints.append("COALESCE(title, '') ~ '^그린[[:space:]]+'")
    elif promotion == "NONE":
        constraints.append("COALESCE(title, '') !~ '^그린[[:space:]]+'")
    keyword = keyword.strip()
    if keyword:
        constraints.append("(COALESCE(title,'') ILIKE %s ESCAPE '\\' "
                           "OR source_offer_id ILIKE %s ESCAPE '\\' "
                           "OR COALESCE(current_raw_price,'') ILIKE %s ESCAPE '\\')")
        # Escape user-supplied LIKE wildcards while retaining useful substring search.
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.extend([f"%{escaped}%"] * 3)
    where_sql = " AND ".join(constraints)
    count_sql = base + f"SELECT COUNT(*) AS n FROM classified WHERE {where_sql}"
    data_sql = base + f"""
       SELECT * FROM classified WHERE {where_sql}
       ORDER BY source_offer_id DESC LIMIT %s OFFSET %s
    """
    try:
        with connection() as conn:
            total = conn.execute(count_sql, tuple(params)).fetchone()["n"]
            records = conn.execute(data_sql, tuple(params) + (page_size, (page - 1) * page_size)).fetchall()
            names = conn.execute("""
               SELECT primary_kcr_apt_idx, name, address
               FROM v2.complex WHERE primary_kcr_apt_idx IS NOT NULL AND name IS NOT NULL
            """).fetchall()
            siblings = conn.execute("""
               SELECT l.source_offer_id, p.raw_json->>'raw_title' AS title,
                      p.raw_json->>'area_id' AS area_code,
                      NULLIF(BTRIM(p.raw_json->>'kcr_apt_idx'),'') AS apt_idx
               FROM v2.listing l
               JOIN v2.source_payload p ON p.id=l.latest_payload_id
               WHERE l.provider='KCR'
                 AND NULLIF(BTRIM(p.raw_json->>'kcr_apt_idx'),'') IS NOT NULL
                 AND p.raw_json->>'raw_title' IS NOT NULL
            """).fetchall() if records else []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="V2 매물 목록을 읽지 못했습니다") from exc
    return {
        "scope": scope, "page": page, "page_size": page_size,
        "total": int(total), "items": _name_hints([dict(x) for x in records], [dict(x) for x in names], [dict(x) for x in siblings]),
        "candidate_policy": "제목만 일치하는 참고 단지. 자동 연결 또는 검증 완료가 아닙니다.",
    }
