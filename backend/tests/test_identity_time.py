"""Use a migrated disposable PostgreSQL restore for D11 integration tests."""

from datetime import date
from decimal import Decimal as D
import os

import psycopg
from psycopg.rows import dict_row
import pytest

from app.api.identity import Identity, area_types, coverage, nearest, trade_area

DAY = date(2026, 11, 30)
OID = "50110120132530"


def test_nearest_raw_precision_and_ties():
    assert nearest(D("80.5785"), [D("80.57")]) == (D("80.57"), "NEAREST")
    assert nearest(D("80.5785"), [D("80.57"), D("80.58")])[0] == D("80.58")
    assert nearest(D("84.0100"), [D("84")] * 2)[0] == 84
    assert nearest(D("84.0101"), [D("84")])[0] is None
    values = [D("84.01"), D("84.02")]
    assert nearest(D("84.0150"), values) == (None, "TIE")
    assert trade_area(D("84.0150"), values) == D("84.0150")


def test_missing_month_and_empty_success():
    empty = dict(snapshot="success", refresh="COMPLETED", acquired=None, actual_count=0)
    assert coverage({"202611": empty}, DAY, DAY)["complete"]
    assert not coverage({}, DAY, DAY)["complete"]
    assert not coverage({"202611": dict(empty, snapshot=None)}, DAY, DAY)["complete"]
    assert not coverage({"202611": dict(empty, refresh="FAILED")}, DAY, DAY)["complete"]


@pytest.fixture
def db():
    if not os.getenv("D11_RESTORE_DSN"):
        pytest.skip("requires disposable D11 restore")
    conn = psycopg.connect(os.environ["D11_RESTORE_DSN"], row_factory=dict_row)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def context(db, mode="as_known"):
    identity = Identity(db, DAY, "50110", mode)
    identity.load_sales(OID)
    return identity


def test_later_manual_decisions_and_conflicts(db):
    before = context(db)
    target = before.reb[OID][0]["complex_id"]
    db.execute(
        """INSERT INTO v2.complex_mapping(provider,identifier_type,identifier_value,scope_key,
                  complex_id,match_status,match_method,valid_from,evidence_reference)
                  VALUES ('MOLIT','APT_SEQ','manual','50110',%s,'CONFIRMED','MANUAL','2026-11-01','test')""",
        (target,),
    )
    assert context(db).resolve(OID)[0]["source_keys"] == before.resolve(OID)[0]["source_keys"]
    mapping, trades = context(db, "latest").resolve(OID)
    assert mapping["status"] == "CONFIRMED" and not trades
    db.execute("""UPDATE v2.complex_mapping SET match_status='REJECTED'
                  WHERE provider='MOLIT' AND identifier_value='manual'""")
    assert context(db, "latest").resolve(OID)[0]["reason"] == "MANUAL_HOLD"
    db.execute(
        """INSERT INTO v2.complex_mapping(provider,identifier_type,identifier_value,scope_key,
                  complex_id,match_status,valid_from,valid_to)
                  VALUES ('MOLIT','APT_SEQ','second','50110',%s,'CONFIRMED','2026-11-01','2026-12-01')""",
        (target,),
    )
    assert context(db, "latest").resolve(OID)[0]["status"] == "CONFLICT"
    assert context(db).resolve(OID)[0]["status"] == "ADDRESS_NAME_MATCH"


def test_catalog_and_area_history(db):
    db.execute("UPDATE v2.official_complex SET name='new',aliases='{}' WHERE official_id=%s", (OID,))
    assert context(db).resolve(OID)[0]["status"] == "ADDRESS_NAME_MATCH"
    assert context(db, "latest").resolve(OID)[0]["status"] == "UNMAPPED"
    db.execute(
        """INSERT INTO v2.official_area_type(official_id,exclusive_area_m2,supply_area_m2,
             plan_name,source_reference,valid_from,acquired_at)
             VALUES (%s,84.01,100,'A','test','2026-10-01',now()),
                    (%s,84.01,101,'B','test','2026-10-01',now()),
                    (%s,84.02,102,'C','test','2026-12-01',now())""",
        (OID, OID, OID),
    )
    assert not context(db).plans(OID)
    variants = area_types([], context(db, "latest").plans(OID))
    assert list(variants) == [D("84.01")]
    assert {v["plan_name"] for v in variants[D("84.01")]} == {"A", "B"}


def test_real_area_and_late_listing_review(db):
    key = "50110120457871"
    identity = Identity(db, DAY, "50110", "as_known")
    obs = identity.observations(key)
    assert set(area_types(obs, [])) == {D("80.57")}
    db.execute(
        """UPDATE v2.official_listing_mapping SET decision='DEFERRED',official_id=NULL,
                  method='MANUAL',reviewer='test',created_at=now()
                  WHERE run_id=521 AND official_id=%s""",
        (key,),
    )
    after = Identity(db, DAY, "50110", "as_known").observations(key)
    assert sorted(after, key=lambda r: r["day"]) == sorted(obs, key=lambda r: r["day"])
    assert len(Identity(db, DAY, "50110", "latest").observations(key)) < len(obs)


def test_shared_key_across_phases(db):
    identity = context(db)
    item = identity.catalog[OID]
    from app.api.identity import locality

    lot = locality(item["address"])
    peer = dict(item, official_id="50110999999999", name="synthetic phase", aliases=["shared"])
    identity.lots[lot].append(peer)
    identity.by_key["50110-3078"].append(dict(identity.by_key["50110-3078"][0], apt_name=peer["name"]))
    assert identity.resolve(OID, False)[0]["reason"] == "SHARED_KEY_ACROSS_PHASES"
    item["aliases"] = ["shared"]
    item["name"] = "shared"
    assert identity.resolve(OID, False)[0]["reason"] == "SHARED_ALIAS"


def test_snapshot_revision_and_b02_parity(db):
    historical = Identity(db, DAY, "50110", "as_known")
    revised = Identity(db, DAY, "50110", "latest")
    key = "50110120343603"
    for identity, expected in ((historical, 1), (revised, 0)):
        identity.load_sales(key)
        _, rows = identity.resolve(key)
        assert sum(r["contract_date"] == date(2026, 11, 13) for r in rows) == expected
    # Verify the retained observations against the published model, including duplicates.
    from collections import Counter

    def signature(row):
        return tuple(row[k] for k in ("official_id", "day", "source_offer_id",
                                      "exclusive_area_m2", "price_amount_krw", "area_basis"))

    facts = db.execute("SELECT * FROM v2.price_fact WHERE day <= %s", (DAY,))
    assert Counter(map(signature, facts)) == Counter(map(signature, historical.observations()))
