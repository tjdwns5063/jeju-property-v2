"""Index existing KCR detail HTML for as-of price queries. Restartable by payload ID."""
import argparse
from collections import Counter

from collectors.detail_area import detail_area_evidence, store_detail_area
from collectors.v2_store import db_connect


def backfill(conn, apply):
    last_id = 0
    counts = Counter()
    while True:
        rows = conn.execute("""
            SELECT p.id,p.raw_body,p.raw_json,l.id listing_id,l.source_offer_id
            FROM v2.source_payload p JOIN v2.listing l
              ON l.provider='KCR' AND l.source_offer_id=p.raw_json->>'kcr_offer_idx'
            WHERE p.id>%s AND p.provider='KCR' AND p.content_type='text/html'
              AND p.source_uri='https://land.jejukcr.com/offer/' || l.source_offer_id
              AND p.fetched_at IS NOT NULL AND p.stored_at IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM v2.kcr_detail_area a WHERE a.payload_id=p.id)
            ORDER BY p.id LIMIT 160
        """, (last_id,)).fetchall()
        if not rows:
            break
        for row in rows:
            evidence = detail_area_evidence(row['raw_body'], row['source_offer_id'], row['raw_json'])
            if apply:
                store_detail_area(conn, row['listing_id'], row['id'], evidence)
            counts[evidence['status']] += 1
        conn.commit()
        last_id = rows[-1]['id']
    if apply:
        runs = conn.execute("""
            SELECT id FROM v2.crawl_run WHERE provider='KCR' AND kind='LIST_COLLECTION'
              AND is_scope_complete AND status='COMPLETED' AND legacy_batch_id IS NULL ORDER BY id
        """).fetchall()
        for run in runs:
            conn.execute('SELECT v2.resolve_run_detail_areas(%s)', (run['id'],))
            conn.commit()
    return dict(counts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with db_connect() as conn:
        print(backfill(conn, args.apply))
