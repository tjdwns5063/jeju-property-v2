from datetime import date, timedelta
from decimal import Decimal
import os

import pytest

from app.domain.ad_history import evidence, replay


def runs(n):
    return [dict(run_id=i, day=date(2026, 11, 1) + timedelta(days=i)) for i in range(n)]


def ad(price, **extra):
    return dict(
        dict(
            raw_payload_id=31,
            trade_type="매매",
            price_provenance="SOURCE_PARSED",
            price_parse_status="PARSED",
            price_amount_krw=price,
            official_id=None,
        ),
        **extra,
    )


def test_prices_and_replay_after_correction():
    rows = {
        i: ad(p) for i, p in enumerate([760000000, 760000000, 590000000, 600000000])
    }
    report = replay(runs(4), rows)
    assert report == replay(runs(4), rows)
    assert report["registered_at"] is None and report["left_censored"]
    assert [t["events"] for t in report["timeline"]] == [
        ["NEW"],
        ["UNCHANGED"],
        ["PRICE_DOWN"],
        ["PRICE_UP"],
    ]
    assert report["timeline"][2]["cumulative_pct"].startswith("-22.36")
    rows[2] = ad(610000000)
    assert replay(runs(4), rows)["timeline"][-1]["delta_krw"] == -10000000


@pytest.mark.parametrize(
    "invalid",
    [
        ad(0),
        ad(None),
        ad(-1),
        ad(5, price_parse_status="FAILED"),
        ad(5, price_provenance="LEGACY_FALLBACK"),
    ],
)
def test_invalid(invalid):
    first, missing, last = replay(runs(3), {0: ad(5), 1: invalid, 2: ad(7)})["timeline"]
    assert missing["price_krw"] is None and not missing["events"]
    assert last["events"] == ["PRICE_UP"] and last["previous_krw"] == 5


@pytest.mark.parametrize("gap", [1, 2, 18])
def test_return(gap):
    days = runs(gap + 3)
    days.pop(1)
    report = replay(days, {0: ad(9), gap + 2: ad(7)})
    assert report["timeline"][1]["events"] == ["UNSEEN"]
    assert report["timeline"][-1]["events"] == ["REAPPEARED", "PRICE_DOWN"]
    assert report["timeline"][-1]["missed"] == gap
    assert len(report["episodes"]) == 2 and report["consecutive"] == 1


@pytest.mark.parametrize(
    "key,a,b",
    [
        ("trade_type", "매매", "전세"),
        ("source_complex_id", "1", "2"),
        ("exclusive_area_m2", Decimal("84"), Decimal("86")),
        ("official_id", "x", "y"),
        ("building", "101", "102"),
        ("lot", "가동1", "가동2"),
    ],
)
def test_hold_across_missing_fields(key, a, b):
    rows = {0: ad(100, **{key: a}), 1: ad(None), 2: ad(50, **{key: b})}
    last = replay(runs(3), rows)["timeline"][-1]
    assert (
        key in last["conflicts"] and last["previous_krw"] is None and not last["events"]
    )


def test_format_and_policy_change():
    assert evidence({"해당동": ["제 101동", "101"]}) == ("101", None)
    rows = {
        0: ad(7, exclusive_area_m2=Decimal("84.99"), policy_version="v1"),
        1: ad(6, exclusive_area_m2=Decimal("85"), policy_version="v2"),
    }
    assert replay(runs(2), rows)["timeline"][-1]["events"] == ["PRICE_DOWN"]


@pytest.mark.skipif(
    os.getenv("KCR_S1_OBSERVED_TEST") != "1", reason="restored KCR observations"
)
def test_restored_api():
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        path = (
            "/api/v2/official-complexes/50110100018946/asking-listings?day=2026-11-26"
        )
        before = client.get(path)
        assert before.status_code == 200
        report = client.get("/api/v2/ads/76912705/history?as_of=2026-11-26").json()
        last = report["timeline"][-1]
        assert last["day"] == "2026-11-26" and last["delta_krw"] == -170000000
        assert last["raw_payload_id"] == 309670 and "lot" not in last
        assert len({r["day"] for r in report["timeline"]}) == len(report["timeline"])
        assert all(r["day"] != "2026-11-17" for r in report["timeline"])
        assert (
            client.get("/api/v2/ads/76912705/history?as_of=2026-11-15").json()["run_id"]
            == 51
        )
        changes = client.get(
            "/api/v2/ad-changes?as_of=2026-11-26&event=PRICE_DOWN&min_pct=22&limit=1&sort=amount"
        ).json()
        assert changes["total"] and len(changes["items"]) == 1
        summary = client.get(
            "/api/v2/official-complexes/50110100018946/ad-history?as_of=2026-11-26"
        ).json()
        assert summary["counts"]["PRICE_DOWN"] >= 1
        assert client.get(path).json() == before.json()


def test_policy_revision_holds_comparison_without_claiming_reuse():
    rows = {
        0: ad(1, official_id="a", policy_version="old"),
        1: ad(2, official_id="b", policy_version="new"),
    }
    last = replay(runs(2), rows)["timeline"][-1]
    assert last["conflicts"] == ["mapping_revision"]
    assert last["previous_krw"] is None


@pytest.mark.skipif(
    os.getenv("KCR_S1_OBSERVED_TEST") != "1", reason="restored KCR observations"
)
def test_scope_and_duplicate_selection():
    from app.api.ad_history import RUNS
    from app.db import connection

    # Exercise the production selector over copies of one full run, without writes.
    sql = RUNS.replace(
        "FROM v2.crawl_run",
        """FROM (
      SELECT n AS id,provider,kind,finished_at + n*interval '1 second' AS finished_at,
        CASE WHEN n=4 THEN 'PARTIAL' ELSE status END status, is_scope_complete,
        CASE WHEN n=5 THEN 1 ELSE error_count END error_count,expected_scope_count,
        CASE WHEN n=6 THEN 32 ELSE completed_scope_count END completed_scope_count,
        imported_row_count,distinct_offer_count,
        CASE WHEN n=3 THEN jsonb_set(scope_json,'{duplicate_audit,conflicting_offer_count}','1')
             WHEN n=7 THEN jsonb_set(scope_json,'{areaid2_codes}','["000"]')
             ELSE scope_json END scope_json
      FROM v2.crawl_run CROSS JOIN generate_series(1,7) n WHERE id=514
    ) fixtures""",
    )
    with connection() as conn:
        selected = conn.execute(sql, {"end": date(2026, 11, 23)}).fetchall()
    assert (
        len(selected) == 1
        and selected[0]["run_id"] == 2
        and selected[0]["valid_runs"] == 2
    )
