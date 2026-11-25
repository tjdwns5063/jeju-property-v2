"""Import a V2 run into the dedicated PostgreSQL audit database."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path

from scripts.identity.complex_identity_v2 import encode
from scripts.identity.complex_identity_inputs import read_json


def store(conn, directory):
    from psycopg.types.json import Jsonb

    bundle = read_json(directory / "decisions.json")
    run_id = bundle["run_id"]
    identity = [bundle["rule_version"], bundle["input_sha256"]]
    if (run_id != sha256(encode(identity).encode()).hexdigest()
            or bundle["input_sha256"] != sha256(encode(bundle["inputs"]).encode()).hexdigest()):
        raise ValueError("Invalid V2 run or input digest")
    graph = directory / "graph.jsonl.gz"
    allowed = {case["id"] for case in bundle["cases"]}
    with conn.transaction():
        if conn.execute("SELECT current_database()").fetchone()[0] != "jeju_complex_identity_audit":
            raise ValueError("Relationship writes require the dedicated jeju_complex_identity_audit database")
        inserted = conn.execute("""
            INSERT INTO complex_identity_audit.run (run_id, rule_version, input_sha256, result)
            VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING run_id
        """, (run_id, *identity, Jsonb(bundle))).fetchone()
        if inserted is None:
            actual = conn.execute("SELECT result FROM complex_identity_audit.run WHERE run_id=%s",
                                  (run_id,)).fetchone()
            if actual is None or actual[0] != bundle:
                raise ValueError("Different result for the same input and rule version")

        nodes = set()
        seen = set()
        checksum = sha256()
        with gzip.open(graph, "rb") as lines:
            for line in lines:
                case = json.loads(line)
                idx = case["case_id"]
                if idx in seen or idx not in allowed or "KCR:" + idx not in case["nodes"]:
                    raise ValueError("Graph cohort differs from decisions")
                seen.add(idx)
                nodes.update(case["nodes"])
                checksum.update(line)
        if seen != allowed or checksum.hexdigest() != bundle["graph_uncompressed_sha256"]:
            raise ValueError("Graph digest or cohort mismatch")
        if inserted is None:
            return False
        with conn.cursor() as cursor, cursor.copy("""
            COPY complex_identity_audit.relationship_node (run_id, node_id, kind, source_key) FROM STDIN
        """) as copy:
            for node in sorted(nodes):
                kind, key = node.split(":", 1)
                copy.write_row((run_id, node, kind, key))
        checksum = sha256()
        with conn.cursor() as cursor, gzip.open(graph, "rb") as lines, cursor.copy("""
            COPY complex_identity_audit.relationship_edge
                (run_id, case_node, ordinal, from_node, to_node, kind, mode, provider, original_ids,
                 observed_at, retrieved_at, evidence_family, rule_version, reference)
            FROM STDIN
        """) as copy:
            for line in lines:
                checksum.update(line)
                case = json.loads(line)
                for i, edge in enumerate(case["edges"], 1):
                    if edge["rule_version"] != identity[0]:
                        raise ValueError("Graph edge rule version differs from run")
                    copy.write_row((run_id, "KCR:" + case["case_id"], i, edge["from"], edge["to"], edge["kind"],
                                    edge["mode"], edge["provider"], Jsonb(edge["original_ids"]),
                                    edge["observed_at"], edge["retrieved_at"], edge["family"],
                                    edge["rule_version"], Jsonb(edge["reference"])))
        if checksum.hexdigest() != bundle["graph_uncompressed_sha256"]:
            raise ValueError("Graph changed during import")
    return True


def main():
    import psycopg

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    with psycopg.connect(os.environ["COMPLEX_IDENTITY_AUDIT_DSN"]) as conn:
        print("Stored" if store(conn, args.run_directory) else "Already stored")


if __name__ == "__main__":
    main()
