#!/usr/bin/env python3
"""Read-only high-specificity KCR↔MOLIT candidate audit.

This NEVER writes a CONFIRMED mapping. Exact name + city + dong + parcel
and bidirectional uniqueness only establish a REVIEW CANDIDATE, not identity.

Example:
  python scripts/identity/molit_mapping_candidates.py --out docs/molit_candidates.csv
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass
import os
from pathlib import Path
import re

def find_password(project_root: Path) -> str | None:
    """Read only the V2 database credential (no Legacy importer dependency)."""
    value = os.getenv("PGPASSWORD") or os.getenv("V2_DB_PASSWORD")
    if value:
        return value
    env_file = project_root / ".env"
    if not env_file.is_file():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("V2_DB_PASSWORD="):
            return line.partition("=")[2].strip().strip('\"\'')
    return None

CITY_CODE = {"제주시": "50110", "서귀포시": "50130"}
ADDRESS_PATTERN = re.compile(r"(제주시|서귀포시)\s+(.+?)\s+(\d+(?:-\d+)?)\s*$")
# Optional REVIEW-ONLY parsing for addresses with a trailing building name.
# Default is intentionally unchanged/conservative.
ADDRESS_WITH_SUFFIX_PATTERN = re.compile(
    r"(제주시|서귀포시)\s+(.+?)\s+(\d+(?:-\d+)?)(?:\s+[^\n]+)?\s*$"
)


def normalize_name(value: str | None) -> str:
    """Remove formatting only; no fuzzy substitutions, no name aliases."""
    return re.sub(r"[^0-9a-z가-힣]", "", (value or "").lower())


def kcr_location(address: str | None, *, allow_suffix: bool = False) -> tuple[str, str, str] | None:
    pattern = ADDRESS_WITH_SUFFIX_PATTERN if allow_suffix else ADDRESS_PATTERN
    match = pattern.search(address or "")
    if match is None:
        return None
    return CITY_CODE[match.group(1)], normalize_name(match.group(2)), match.group(3)


@dataclass(frozen=True)
class KCRProfile:
    apt_idx: str
    name: str
    address: str


@dataclass(frozen=True)
class MolitProfile:
    region_code: str
    apt_seq: str
    name: str
    dong: str
    jibun: str


def find_exact_candidates(
    kcr: list[KCRProfile],
    molit: list[MolitProfile],
    *,
    allow_address_suffix: bool = False,
) -> tuple[list[dict], dict]:
    """Find 4-field exact bidirectionally unique candidates; never CONFIRM."""
    key_to_tx: dict[tuple[str, str, str, str], set[tuple[str, str]]] = defaultdict(set)
    profiles_by_source: dict[tuple[str, str], MolitProfile] = {}
    source_variants: dict[tuple[str, str], set[tuple[str, str, str]]] = defaultdict(set)
    for row in molit:
        if not (row.apt_seq and row.jibun and row.region_code):
            continue
        source_key = (row.region_code, row.apt_seq)
        profiles_by_source[source_key] = row
        full_key = (row.region_code, normalize_name(row.name), normalize_name(row.dong), row.jibun.strip())
        source_variants[source_key].add(full_key[1:])
    # Reject keys with contradictory current source profiles instead of choosing
    # whichever row happened to be returned last.
    consistent_source_keys = {
        source_key for source_key, variants in source_variants.items() if len(variants) == 1
    }
    for source_key in consistent_source_keys:
        row = profiles_by_source[source_key]
        full_key = (row.region_code, normalize_name(row.name), normalize_name(row.dong), row.jibun.strip())
        key_to_tx[full_key].add(source_key)

    parsed = 0
    left_candidates: dict[str, set[tuple[str, str]]] = defaultdict(set)
    by_kcr: dict[str, KCRProfile] = {row.apt_idx: row for row in kcr}
    for row in kcr:
        location = kcr_location(row.address, allow_suffix=allow_address_suffix)
        if location is None or not normalize_name(row.name):
            continue
        parsed += 1
        region, dong, parcel = location
        left_candidates[row.apt_idx].update(
            key_to_tx.get((region, normalize_name(row.name), dong, parcel), set())
        )
    right_candidates: dict[tuple[str, str], set[str]] = defaultdict(set)
    for source_id, candidates in left_candidates.items():
        for candidate in candidates:
            right_candidates[candidate].add(source_id)
    result = []
    for source_id, candidates in sorted(left_candidates.items()):
        if len(candidates) != 1:
            continue
        source_key = next(iter(candidates))
        if len(right_candidates[source_key]) != 1:
            continue
        krow, trow = by_kcr[source_id], profiles_by_source[source_key]
        result.append({
            "kcr_apt_idx": source_id,
            "kcr_name": krow.name,
            "kcr_address": krow.address,
            "region_code": trow.region_code,
            "apt_seq": trow.apt_seq,
            "molit_name": trow.name,
            "molit_dong": trow.dong,
            "molit_jibun": trow.jibun,
            "review_status": "CANDIDATE_NOT_CONFIRMED",
            "evidence": "EXACT_NAME_CITY_DONG_PARCEL_BIDIRECTIONAL_UNIQUE",
        })
    summary = {
        "kcr_complexes": len(kcr),
        "kcr_address_parsed": parsed,
        "unique_molit_sources": len(profiles_by_source),
        "exact_unique_review_candidates": len(result),
        "address_mode": "suffix_review" if allow_address_suffix else "strict",
        "conflicting_molit_source_keys_skipped": len(source_variants) - len(consistent_source_keys),
        "kcr_cities": {
            city: sum(f"{city}" in (row.address or "") for row in kcr)
            for city in CITY_CODE
        },
        "ambiguous_kcr": sum(len(x) > 1 for x in left_candidates.values()),
        "ambiguous_molit": sum(len(x) > 1 for x in right_candidates.values()),
        "note": "These are NOT confirmed mappings. Validate full source profiles before adding a current CONFIRMED crosswalk.",
    }
    return result, summary


def load_profiles(project_root: Path) -> tuple[list[KCRProfile], list[MolitProfile]]:
    import psycopg
    from psycopg.rows import dict_row

    password = find_password(project_root)
    if password is None:
        raise RuntimeError("V2_DB_PASSWORD missing in environment or V2 .env")
    with psycopg.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5433")),
        dbname="jeju_property_v2",
        user=os.environ.get("PGUSER", "jeju_v2"),
        password=password,
        options="-c timezone=UTC -c statement_timeout=60000",
        row_factory=dict_row,
    ) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        kcr = [KCRProfile(row["primary_kcr_apt_idx"], row["name"] or "", row["address"] or "")
               for row in conn.execute("""
                  SELECT primary_kcr_apt_idx, name, address
                  FROM v2.complex WHERE primary_kcr_apt_idx IS NOT NULL
               """)]
        tx = [MolitProfile(row["region_code"], row["apt_seq"], row["apt_name"],
                           row["umd_nm"], row["jibun"])
              for row in conn.execute("""
                  SELECT DISTINCT region_code, apt_seq, apt_name, umd_nm, jibun
                  FROM v2.transaction_current
                  WHERE apt_seq IS NOT NULL AND btrim(apt_seq)<>''
                    AND jibun IS NOT NULL AND btrim(jibun)<>''
              """)]
    return kcr, tx


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Output CSV for HUMAN REVIEW only")
    parser.add_argument(
        "--address-mode", choices=("strict", "suffix"), default="strict",
        help="suffix: additionally consider trailing building name, still REVIEW ONLY",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    rows, summary = find_exact_candidates(
        *load_profiles(root), allow_address_suffix=args.address_mode == "suffix"
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    columns = ["kcr_apt_idx", "kcr_name", "kcr_address", "region_code", "apt_seq",
               "molit_name", "molit_dong", "molit_jibun", "review_status", "evidence"]
    with args.out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({**summary, "output_csv": str(args.out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
