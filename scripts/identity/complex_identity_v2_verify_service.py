"""Fingerprint the local operational DB and deterministic service endpoints read-only."""
import argparse
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from scripts.identity.complex_identity_inputs import digest, read_json
from scripts.identity.complex_identity_store import serialized
from scripts.identity.complex_identity_v2 import DATE, write_json
from scripts.identity.molit_mapping_candidates import find_password

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "artifacts" / f"complex-identity-v1-{DATE}" / "baseline.json"
REQUESTS = {
    "asking": ("/api/v2/complexes/kcr/1037951/asking-days", {"area_m2": "45.9", "days": 7}),
    "comparison": ("/api/v2/complexes/kcr/1037951/comparison", {"area_m2": "45.9", "as_of": "2026-11-21"}),
    "molit": ("/api/v2/molit/complexes/50110/50110-153/history", {"area_m2": "84.9", "as_of": "2026-11-21"}),
}


def fingerprint():
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(host="127.0.0.1", port=5433, dbname="jeju_property_v2", user="jeju_v2",
                         password=find_password(ROOT), row_factory=dict_row,
                         options="-c default_transaction_read_only=on -c statement_timeout=30000") as conn:
        rows = conn.execute("""
            SELECT id,complex_id,provider,identifier_type,identifier_value,scope_key,match_status,
                   match_method,evidence_reference,policy_version,reviewed_event_reference,
                   valid_from::text,valid_to::text,legacy_match_id
            FROM v2.complex_mapping ORDER BY id
        """).fetchall()
    frozen = read_json(BASELINE)["mappings"]
    ids = {r["id"] for r in frozen}
    service = {}
    for label, (path, parameters) in REQUESTS.items():
        with urlopen("http://127.0.0.1:8001" + path + "?" + urlencode(parameters), timeout=10) as response:
            service[label] = {"http": response.status, "sha256": digest(response.read())}
    return {"mapping_count": len(rows), "frozen_mapping_count": len(frozen),
            "frozen_mapping_match": [r for r in rows if r["id"] in ids] == frozen,
            "mapping_sha256": digest(serialized(rows).encode()), "service": service}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    write_json(args.out, fingerprint())


if __name__ == "__main__":
    main()
