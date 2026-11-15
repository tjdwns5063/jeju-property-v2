"""Read-only V2 ingestion health summary (not a cutover approval)."""
import json
from .v2_store import db_connect


def main():
    with db_connect() as conn:
        counts=conn.execute("""
            SELECT (SELECT count(*) FROM v2.listing WHERE provider='KCR') AS listings,
                   (SELECT count(*) FROM v2.crawl_run WHERE provider='KCR'
                     AND kind='LIST_COLLECTION' AND is_scope_complete) AS complete_list_runs,
                   (SELECT max(day) FROM v2.daily_complete_list_run) AS last_complete_list_day,
                   (SELECT count(*) FROM v2.listing_detail_fetch_state) AS detail_attempted,
                   (SELECT count(*) FROM v2.listing_detail_fetch_state
                     WHERE status='FETCHED_WITH_COMPLEX') AS detail_with_explicit_id,
                   (SELECT count(*) FROM v2.transaction_monthly_checkpoint
                     WHERE current_snapshot_id IS NOT NULL) AS current_transaction_months,
                   (SELECT max(last_success_at) FROM v2.transaction_monthly_checkpoint)
                     AS transaction_last_success
        """).fetchone()
        recent=conn.execute("""
            SELECT id,kind,status,is_scope_complete,source_row_count,imported_row_count,
                   error_count,finished_at
            FROM v2.crawl_run WHERE provider='KCR' AND legacy_batch_id IS NULL
            ORDER BY id DESC LIMIT 10
        """).fetchall()
    print(json.dumps({'summary':dict(counts),'new_kcr_runs':[dict(r) for r in recent],
        'note':'이 결과만으로 V1 종료가 승인되지 않습니다. 국토교통부 갱신 수집 및 실행권 전환 검증 필요.'},
        indent=2,ensure_ascii=False,default=str))


if __name__=='__main__':main()
