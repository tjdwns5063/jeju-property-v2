"""Validate and apply a public catalog and reviewed listing assignments as one transaction."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re

import psycopg
from psycopg.rows import dict_row

from scripts.identity.molit_mapping_candidates import find_password


ROOT = Path(__file__).resolve().parents[2]
HASH = re.compile(r"[a-f0-9]{64}")
OFFICIAL_ID = re.compile(r"[0-9]{14}")
OFFER_ID = re.compile(r"[0-9]{1,18}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fingerprint(value):
    require(isinstance(value, str) and HASH.fullmatch(value), "잘못된 공식 목록 해시")
    return value


def positive_id(value):
    require(type(value) is int and value > 0, "관측 ID는 양의 정수여야 합니다.")
    return value


def text(value, max_length):
    require(isinstance(value, str) and 0 < len(value.strip()) <= max_length and "\x00" not in value,
            "필수 텍스트의 값 또는 길이가 잘못됐습니다.")
    return value.strip()


def catalog_rows(payload):
    require(payload.get("format") == "jeju-official-catalog-v1", "공식 목록 형식 오류")
    source_hash = fingerprint(payload.get("source_sha256"))
    rows = []
    seen = set()
    for row in payload["items"]:
        oid = row["official_id"]
        require(isinstance(oid, str) and OFFICIAL_ID.fullmatch(oid) and oid not in seen,
                "공식 단지번호가 중복됐거나 형식이 잘못됐습니다.")
        seen.add(oid)
        aliases = row["aliases"]
        require(isinstance(aliases, list) and all(isinstance(v, str) for v in aliases),
                "단지명 별칭 목록 형식 오류")
        require(row["housing_type"] in ("1", "2", "3"), "공식 주택 유형 오류")
        rows.append((oid, text(row["name"], 500), row["address"], row["road_address"],
                     row["housing_type"], aliases, source_hash))
    require(rows, "비어 있는 공식 목록")
    return rows


def reviewed_rows(payload, *, automatic=False):
    expected_format = "jeju-official-auto-v1" if automatic else "jeju-official-review-v1"
    require(payload.get("format") == expected_format, "검토 JSON 형식 오류")
    run = positive_id(payload.get("run_id"))
    policy = text(payload.get("policy"), 100)
    source_hash = fingerprint(payload.get("source_sha256"))
    items = []
    seen = set()
    for row in payload["items"]:
        offer = row["offer_id"]
        require(isinstance(offer, str) and OFFER_ID.fullmatch(offer) and offer not in seen,
                "매물번호가 중복됐거나 형식이 잘못됐습니다.")
        seen.add(offer)
        oid, decision = row["official_id"], row["decision"]
        require(decision in ("LINKED", "DEFERRED", "EXCLUDED"), "알 수 없는 판정")
        require(not automatic or decision == "LINKED", "자동 판정에는 연결만 허용합니다.")
        if decision == "LINKED":
            require(isinstance(oid, str) and OFFICIAL_ID.fullmatch(oid), "연결할 공식 단지번호 필요")
        else:
            require(oid is None, "보류·제외 판정의 단지번호는 null이어야 합니다.")
        items.append((offer, positive_id(row["observation_payload_id"]), oid, decision,
                      None if automatic else text(row["reviewer"], 100), text(row["evidence"], 2000)))
    require(items, "비어 있는 검토 결과")
    return run, policy, source_hash, items


def import_catalog(conn, rows):
    with conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO v2.official_complex AS c
              (official_id, name, address, road_address, housing_type, aliases, source_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (official_id) DO UPDATE SET (name, address, road_address, housing_type, aliases, source_sha256)
            = (EXCLUDED.name, EXCLUDED.address, EXCLUDED.road_address, EXCLUDED.housing_type, EXCLUDED.aliases,
               EXCLUDED.source_sha256)
            WHERE (c.name,c.address,c.road_address,c.housing_type,c.aliases,c.source_sha256) IS DISTINCT FROM
                  (EXCLUDED.name,EXCLUDED.address,EXCLUDED.road_address,EXCLUDED.housing_type,EXCLUDED.aliases,EXCLUDED.source_sha256)
        """, rows)


def import_reviews(conn, batch, *, automatic=False):
    run, policy, source_hash, items = batch
    method = "AUTO" if automatic else "MANUAL"
    require(conn.execute("SELECT 1 FROM v2.official_complex WHERE source_sha256=%s LIMIT 1",
                         (source_hash,)).fetchone(), "검토 페이지와 같은 버전의 공식 목록을 먼저 적용하세요.")
    observations = {r["source_offer_id"]: r for r in conn.execute("""
        SELECT l.id, l.source_offer_id, o.raw_payload_id
        FROM v2.listing_observation o JOIN v2.listing l ON l.id=o.listing_id
        WHERE o.run_id=%s AND l.provider='KCR' AND l.source_offer_id=ANY(%s)
          AND EXISTS (SELECT 1 FROM v2.daily_complete_list_run d WHERE d.run_id=o.run_id)
    """, (run, [row[0] for row in items])).fetchall()}
    reviewed = 0
    for offer, payload_id, oid, decision, reviewer, evidence in items:
        observation = observations.get(offer)
        require(observation and observation["raw_payload_id"] == payload_id,
                f"매물 {offer}의 실행 또는 원문이 검토 시점과 다릅니다.")
        if oid is not None:
            require(conn.execute("SELECT 1 FROM v2.official_complex WHERE official_id=%s AND source_sha256=%s",
                                 (oid, source_hash)).fetchone(), f"현재 공식 목록에 단지 {oid}가 없습니다.")
        key = (run, observation["id"])
        decision_row = (payload_id, oid, decision, method, reviewer, evidence, policy)
        changed = conn.execute("""
            INSERT INTO v2.official_listing_mapping AS m
               (run_id,listing_id,observation_payload_id,official_id,decision,method,reviewer,evidence,policy_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (run_id,listing_id) DO UPDATE SET
               (observation_payload_id,official_id,decision,method,reviewer,evidence,policy_version,created_at)
             = (EXCLUDED.observation_payload_id,EXCLUDED.official_id,EXCLUDED.decision,EXCLUDED.method,
                EXCLUDED.reviewer,EXCLUDED.evidence,EXCLUDED.policy_version,now())
             WHERE m.method='AUTO' AND EXCLUDED.method='MANUAL'
            RETURNING 1
        """, key + decision_row).fetchone()
        if changed:
            reviewed += 1
            continue
        existing = conn.execute("""
            SELECT observation_payload_id,official_id,decision,method,reviewer,evidence,policy_version
            FROM v2.official_listing_mapping WHERE run_id=%s AND listing_id=%s
        """, key).fetchone()
        if automatic and existing and existing["method"] == "MANUAL":
            continue
        require(existing and tuple(existing.values()) == decision_row,
                f"매물 {offer}에 다른 판정이 이미 있습니다.")
    return reviewed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--automatic", type=Path)
    parser.add_argument("--apply", action="store_true", help="commit validated changes; default rolls back")
    args = parser.parse_args()
    if not (args.catalog or args.reviews or args.automatic):
        parser.error("--catalog, --reviews 또는 --automatic이 필요합니다.")
    try:
        catalog = catalog_rows(json.loads(args.catalog.read_bytes())) if args.catalog else []
        reviews = reviewed_rows(json.loads(args.reviews.read_bytes())) if args.reviews else None
        automatic = reviewed_rows(json.loads(args.automatic.read_bytes()), automatic=True) if args.automatic else None
        with psycopg.connect(host=os.getenv("PGHOST", "127.0.0.1"),
                             port=os.getenv("PGPORT", "5433"),
                             dbname=os.getenv("PGDATABASE", "jeju_property_v2"),
                             user=os.getenv("PGUSER", "jeju_v2"),
                             password=find_password(ROOT), row_factory=dict_row, connect_timeout=5) as conn:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('v2.official_listing_mapping.import'))")
            if catalog:
                import_catalog(conn, catalog)
            auto_count = import_reviews(conn, automatic, automatic=True) if automatic else 0
            changed = import_reviews(conn, reviews) if reviews else 0
            if not args.apply:
                conn.rollback()
        print(json.dumps(dict(committed=args.apply, catalog_rows=len(catalog), new_automatic_rows=auto_count,
                              changed_reviews=changed,
                              submitted_reviews=len(reviews[3]) if reviews else 0), ensure_ascii=False))
    except (ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
