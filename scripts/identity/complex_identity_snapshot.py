"""Capture a read-only V2 identity baseline with normalized claims and raw DB references."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from bs4 import BeautifulSoup, SoupStrainer

from backend.app.domain.complex_identity import SourceState
from collectors.kcr_parsers import parse_kcr_complex_html
from scripts.identity.molit_mapping_candidates import find_password

ROOT = Path(__file__).resolve().parents[2]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_claim(html, source_id):
    """Check the detail header. The page also lists unrelated sidebar IDs."""
    header = BeautifulSoup(html, "html.parser", parse_only=SoupStrainer(
        class_=lambda value: value and "complex_infohead" in value.split()
    ))
    if not header.select_one(".complexname_info h1"):
        return {"state": SourceState.PAGE_MISSING}
    nodes = header.select("input[data-apt_idx], input[data-apt-idx], input#aptIdx, input[name='aptIdx']")
    observed_ids = sorted({
        str(value).strip() for node in nodes for value in
        (node.get("data-apt_idx"), node.get("data-apt-idx"), node.get("value"))
        if value and (node.get("name") != "scrap[]" or re.fullmatch(r"[0-9]{5,15}", str(value)))
    })
    if not observed_ids:
        return {"state": SourceState.ID_ABSENT}
    if observed_ids != [source_id] or not re.fullmatch(r"[0-9]{5,15}", source_id):
        return {"state": SourceState.ID_CONFLICT, "observed_ids": observed_ids}
    try:
        parsed = parse_kcr_complex_html(html, source_id, restrict_id_to_header=True)
    except ValueError:
        return {"state": SourceState.PAGE_MISSING, "observed_ids": observed_ids}
    return {"state": SourceState.VERIFIED, "observed_ids": observed_ids, "fields": {
        key: parsed[key] for key in ("complex_name", "category", "representative_address",
                                     "building_count", "household_count", "approval_date")
    }}


def capture(cohort, legacy_container=None, audit_sources=()):
    from collections import Counter
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(host="127.0.0.1", port=5433, dbname="jeju_property_v2", user="jeju_v2",
                         password=find_password(ROOT), row_factory=dict_row,
                         options="-c default_transaction_read_only=on -c statement_timeout=30000") as conn:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        observed_at = conn.execute("SELECT now()::text AS ts").fetchone()["ts"]
        current = conn.execute("""
            SELECT id, primary_kcr_apt_idx, name, address, region_code, legacy_subject_id
            FROM v2.complex WHERE primary_kcr_apt_idx=ANY(%s) ORDER BY primary_kcr_apt_idx
        """, (cohort,)).fetchall()
        counts = Counter(row["primary_kcr_apt_idx"] for row in current)
        if counts != Counter(cohort):
            raise ValueError("Captured cohort and database source IDs differ")
        mappings = conn.execute("""
            SELECT id, complex_id, provider, identifier_type, identifier_value, scope_key, match_status,
                   match_method, evidence_reference, policy_version, reviewed_event_reference,
                   valid_from::text, valid_to::text, legacy_match_id
            FROM v2.complex_mapping
            WHERE valid_to IS NULL OR complex_id=ANY(%s)
            ORDER BY id
        """, ([row["id"] for row in current],)).fetchall()
        areas = conn.execute("""
            SELECT source_complex_id, count(*) AS verified
            FROM v2.complex_area_type
            WHERE provider='KCR' AND source_complex_id=ANY(%s) AND source_area_id IS NOT NULL
              AND verification_basis='KCR_AREA_TYPE' AND exclusive_area_m2>0
            GROUP BY 1 ORDER BY 1
        """, (cohort,)).fetchall()
        raw_profiles = conn.execute("""
            SELECT p.source_complex_id,p.id AS profile_id,p.complex_id,p.verification_status,
                   p.payload_id,p.fetched_at::text,p.original_legacy_fetched_at::text,
                   x.source_uri,x.sha256,x.raw_body,x.stored_at::text,
                   x.fetched_at::text AS payload_fetched_at
            FROM v2.complex_source_profile p
            LEFT JOIN v2.source_payload x ON x.id=p.payload_id AND x.provider='KCR'
            WHERE p.provider='KCR' AND p.source_complex_id=ANY(%s)
            ORDER BY 1,2
        """, (cohort,)).fetchall()

    for profile in raw_profiles:
        body = profile.pop("raw_body")
        if body is None:
            status = profile["verification_status"]
            profile["claim"] = {"state": (SourceState.PAGE_MISSING if status in
                                {"SOURCE_SUCCESS", "SOURCE_OBSERVED"} else
                                SourceState.FETCH_FAILED if status in {"FETCH_FAILED", "SOURCE_FAILED"}
                                else SourceState.NOT_ATTEMPTED)}
        elif digest(body.encode()) != profile["sha256"]:
            profile["claim"] = {"state": SourceState.FETCH_FAILED, "reason": "PAYLOAD_DIGEST_MISMATCH"}
        else:
            profile["claim"] = source_claim(body, profile["source_complex_id"])
    audited_ids = {row["id"] for row in current if row["primary_kcr_apt_idx"] in audit_sources}
    legacy_ids = [row["legacy_match_id"] for row in mappings
                  if row["complex_id"] in audited_ids and row["legacy_match_id"] is not None]
    legacy = fetch_legacy(legacy_container, legacy_ids) if legacy_container and legacy_ids else None
    return {"observed_at": observed_at, "complexes": current, "mappings": mappings,
            "area_types": areas, "profiles": raw_profiles, "legacy": legacy}


def fetch_legacy(container, match_ids):
    ids = ",".join(str(int(value)) for value in sorted(set(match_ids)))
    query = f"""
        SELECT json_build_object('retrieved_at',now()::text, 'rows',
               COALESCE(json_agg(row_to_json(m) ORDER BY id),'[]'::json))
        FROM (SELECT id, provider_code, identifier_type, identifier_value, scope_key, comparison_subject_id,
                     match_status, match_method, evidence_note, reb_source_record_id,
                     building_hub_register_record_id, valid_from::text, reviewed_at::text
              FROM public.external_identity_match WHERE id IN ({ids})) m
    """
    command = ('PGPASSWORD="$POSTGRES_PASS" PGOPTIONS="-c default_transaction_read_only=on" '
               'psql -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -XAt -v ON_ERROR_STOP=1')
    return json.loads(subprocess.check_output(["docker", "exec", "-i", container, "sh", "-c", command],
                                              input=query, text=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True, help="Existing complex-boundary capture directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--legacy-container")
    args = parser.parse_args()
    boundary = json.loads((args.capture / "analysis.json").read_text())
    cohort = json.loads((args.capture / "raw/db-complexes.json").read_text())
    result = capture([row["primary_kcr_apt_idx"] for row in cohort], args.legacy_container,
                     {case["apt_idx"] for case in boundary["cases"]})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
