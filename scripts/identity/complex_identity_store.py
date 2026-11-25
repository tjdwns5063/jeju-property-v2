"""Write a saved V1 bundle to the dedicated audit PostgreSQL database."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from scripts.identity.complex_identity_snapshot import digest


def serialized(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def store(conn, bundle):
    from psycopg.types.json import Jsonb

    run, evidence = bundle["run"], bundle["evidence"]
    used = {ref for row in run["results"] for ids in row["evidence"].values() for ref in ids}
    used.update(candidate["reference"] for row in run["results"] for candidate in row["candidates"])
    if used != set(evidence) or any(digest(serialized(fact).encode()) != key for key, fact in evidence.items()):
        raise ValueError("Audit evidence is missing, unreferenced or has a mismatched digest")
    if run["run_id"] != digest(serialized([run["rule_version"], run["input_sha256"]]).encode()):
        raise ValueError("Audit run ID mismatch")
    with conn.transaction():
        if conn.execute("SELECT current_database()").fetchone()[0] != "jeju_complex_identity_audit":
            raise ValueError("Audit writes require the dedicated jeju_complex_identity_audit database")
        inserted = conn.execute("""
            INSERT INTO complex_identity_audit.run (run_id, rule_version, input_sha256, result)
            VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING run_id
        """, (run["run_id"], run["rule_version"], run["input_sha256"], Jsonb(run))).fetchone()
        if inserted is None:
            stored = conn.execute("SELECT result FROM complex_identity_audit.run WHERE run_id=%s",
                                  (run["run_id"],)).fetchone()
            # JSON normalizes tuples into arrays for both the writer and the offline evaluator.
            if stored is None or stored[0] != json.loads(serialized(run)):
                raise ValueError("Different result for the same rule version and normalized input")
            return False
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO complex_identity_audit.evidence (evidence_id, fact)
                VALUES (%s, %s) ON CONFLICT (evidence_id) DO NOTHING
            """, [(key, Jsonb(evidence[key])) for key in sorted(used)])
            cursor.executemany("""
                INSERT INTO complex_identity_audit.run_evidence (run_id, evidence_id)
                VALUES (%s, %s)
            """, [(run["run_id"], key) for key in sorted(used)])
    return True


def main():
    import psycopg

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    with psycopg.connect(os.environ["COMPLEX_IDENTITY_AUDIT_DSN"]) as conn:
        print("Stored" if store(conn, json.loads(args.bundle.read_bytes())) else "Already stored")


if __name__ == "__main__":
    main()
