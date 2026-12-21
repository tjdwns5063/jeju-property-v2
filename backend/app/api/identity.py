"""Official identity at KST day end, with a separate knowledge horizon."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re
from typing import Literal

from ..domain.rules import KST

Mode = Literal["as_known", "latest"]
LOT_ADDRESS = r"(?:^|\s)((?:\S+[읍면]\s+)?\S+[동리])\s+([0-9]+(?:-[0-9]+)?)\s*$"
AREA_TOLERANCE = Decimal("0.01")


def nearest(area: Decimal, areas):
    distances = sorted(
        (abs(value - area), value) for value in set(areas) if abs(value - area) <= AREA_TOLERANCE
    )
    if not distances:
        return None, "OUTSIDE_TOLERANCE"
    if len(distances) > 1 and distances[0][0] == distances[1][0]:
        return None, "TIE"
    return distances[0][1], "EXACT" if distances[0][0] == 0 else "NEAREST"


def trade_area(area: Decimal, areas):
    # The area picker also exposes unmatched raw trade areas.
    return nearest(area, areas)[0] or area


def locality(address):
    match = re.search(LOT_ADDRESS, address or "")
    return (" ".join(match[1].split()), match[2]) if match else None


def normalized(name):
    return re.sub(r"[\s\W_]+", "", (name or "").lower())


def historical(table, key):
    # Identifiers are internal SQL literals. First change after cutoff undoes
    # all subsequent changes, including inserts (NULL) and deletes.
    return f"""
        WITH undo AS MATERIALIZED (
            SELECT DISTINCT ON (row_key) row_key,previous FROM v2.identity_change
            WHERE relation_name='{table}' AND changed_at >= %(cutoff)s
            ORDER BY row_key,id
        )
        SELECT t.* FROM v2.{table} t
        WHERE NOT EXISTS (SELECT FROM undo WHERE row_key={key})
        UNION ALL
        SELECT r.* FROM undo CROSS JOIN LATERAL
            jsonb_populate_record(NULL::v2.{table},previous) r WHERE previous IS NOT NULL
    """


CATALOG = historical("official_complex", "t.official_id")
DECISIONS = historical("official_listing_mapping", "t.run_id::text||'/'||t.listing_id")
PLANS = historical("official_area_type", "t.id::text")

MAPPINGS = """
    SELECT m.*, c.primary_kcr_apt_idx AS kcr
    FROM v2.mapping_versions m JOIN v2.complex c ON c.id=m.complex_id
    WHERE (recorded_at IS NULL OR recorded_at < %(cutoff)s)
      AND (replaced_at IS NULL OR replaced_at >= %(cutoff)s)
      AND (acquired_at IS NULL OR acquired_at < %(cutoff)s)
      AND valid_from < %(end)s AND (valid_to IS NULL OR valid_to >= %(end)s)
      AND ((provider='REB' AND identifier_type='REB_COMPLEX_ID' AND scope_key='NATIONAL_REB')
           OR (provider='MOLIT' AND identifier_type='APT_SEQ'))
"""

MONTHS = """
    SELECT c.contract_month AS month,s.id AS snapshot,s.finished_at AS acquired,
           s.actual_count, attempt.status AS attempt,
           CASE WHEN %(latest)s THEN c.last_attempt_status ELSE attempt.status END AS refresh
    FROM v2.transaction_monthly_checkpoint c
    LEFT JOIN LATERAL (
        SELECT * FROM v2.transaction_month_snapshot s
        WHERE s.checkpoint_id=c.id AND s.status='COMPLETED'
          AND CASE WHEN %(latest)s THEN s.id=c.current_snapshot_id
                   ELSE s.finished_at < %(cutoff)s END
        ORDER BY s.finished_at DESC,s.id LIMIT 1
    ) s ON true
    LEFT JOIN LATERAL (
        SELECT status FROM v2.transaction_month_snapshot a
        WHERE a.checkpoint_id=c.id AND a.finished_at < %(cutoff)s
        ORDER BY a.finished_at DESC,a.id LIMIT 1
    ) attempt ON true
    WHERE c.region_code=%(region)s AND c.contract_month<=to_char(%(day)s::date,'YYYYMM')
    ORDER BY 1
"""

SALES = """
    SELECT apt_seq,umd_nm,jibun,land_cd,apt_name,build_year,contract_date,
           exclu_use_ar,deal_amount_krw,nullif(btrim(source_item->>'aptDong'),'') building
    FROM v2.transaction_row
    WHERE snapshot_id=ANY(%(snapshots)s::uuid[]) AND contract_date<=%(day)s
      AND btrim(coalesce(cancel_deal_type,''))='' AND btrim(coalesce(cancel_deal_day,''))=''
      AND nullif(btrim(apt_seq),'') IS NOT NULL AND exclu_use_ar>0 AND deal_amount_krw>0
"""

# The historical path cannot start from the current crosswalk in B02.
# Reuse the validated observation and the original archive price rules.
OBSERVATIONS = f"""
    WITH decisions AS ({DECISIONS}),
    links AS (
        SELECT m.run_id,m.listing_id,m.observation_payload_id,m.official_id,m.created_at,
               m.policy_version
        FROM decisions m WHERE m.decision='LINKED' AND m.created_at < %(cutoff)s
          AND (%(oid)s::text IS NULL OR m.official_id=%(oid)s)
    ), candidates AS (
        SELECT o.run_id,o.listing_id,m.official_id,m.created_at,m.policy_version
        FROM links m JOIN v2.listing_observation o
          ON (o.run_id,o.listing_id,o.raw_payload_id)=(m.run_id,m.listing_id,m.observation_payload_id)
        UNION ALL
        SELECT o.run_id,o.listing_id,x.official_id,x.known_at,NULL
        FROM unnest(%(kcr)s::text[],%(ids)s::text[],%(dates)s::timestamptz[])
            x(kcr,official_id,known_at)
        JOIN v2.listing_observation o ON o.source_complex_id=x.kcr
        WHERE NOT EXISTS (SELECT FROM decisions m WHERE m.run_id=o.run_id AND m.listing_id=o.listing_id
                            AND m.created_at < %(cutoff)s)
          AND NOT EXISTS (SELECT FROM v2.official_register_conflict h
              JOIN v2.official_daily_review r USING(run_id)
              WHERE (h.run_id,h.observation_payload_id,h.official_id)=(o.run_id,o.raw_payload_id,x.official_id)
                AND r.created_at < %(cutoff)s)
    )
    SELECT c.official_id,d.day,l.source_offer_id,o.exclusive_area_m2,o.area_basis,
           o.raw_payload_id,o.area_detail_payload_id,o.area_detail_fetched_at,c.policy_version,
           CASE WHEN greatest(type_payload.fetched_at,type_payload.stored_at)<=o.observed_at THEN k.area_name END plan_name,
           greatest(d.finished_at,o.stored_at,o.observed_at,c.created_at,a.stored_at,a.fetched_at) acquired_at,
           CASE WHEN a.status='DETAIL_EXCLUSIVE' AND a.exclusive_m2=o.exclusive_area_m2
                THEN a.supply_m2
                WHEN greatest(type_payload.fetched_at,type_payload.stored_at)<=o.observed_at THEN k.supply_area_m2 END supply_area_m2,
           CASE WHEN d.legacy_batch_id IS NULL THEN o.price_amount_krw
                ELSE parts[1]::bigint*100000000+coalesce(parts[2]::bigint,0)*10000+
                     coalesce(parts[3]::bigint,0)*10000 END AS price_amount_krw
    FROM candidates c JOIN v2.listing_price_area o USING(run_id,listing_id)
    JOIN v2.official_daily_runs d USING(run_id)
    JOIN v2.listing l ON l.id=o.listing_id AND l.provider='KCR'
    LEFT JOIN v2.kcr_detail_area a ON a.payload_id=o.area_detail_payload_id
    LEFT JOIN v2.complex_area_type k ON k.provider='KCR' AND k.source_complex_id=o.source_complex_id
        AND k.source_area_id=o.source_area_id AND k.exclusive_area_m2=o.exclusive_area_m2
        AND k.payload_id IS NOT NULL AND o.area_basis='KCR_AREA_TYPE'
    LEFT JOIN v2.source_payload type_payload ON type_payload.id=k.payload_id
    LEFT JOIN v2.source_payload p ON d.legacy_batch_id IS NOT NULL AND p.fetched_at=d.finished_at
        AND p.content_type='application/vnd.v1-kcr-listing-archive+json'
        AND p.raw_json->>'raw_id'='KCR_'||l.source_offer_id
    CROSS JOIN LATERAL (SELECT regexp_match(regexp_replace(o.raw_price,'[[:space:],]','','g'),
        '^(?:([0-9]{{1,7}})억(?:([0-9]{{1,4}})만)?|([0-9]{{1,7}})만)원?$') parts) price
    WHERE d.day<=%(day)s AND o.effective_area_status='VERIFIED' AND o.exclusive_area_m2>0
      AND greatest(d.finished_at,o.stored_at,o.observed_at,a.stored_at,a.fetched_at)<%(cutoff)s
      AND ((d.legacy_batch_id IS NULL AND o.trade_type='매매' AND o.price_provenance='SOURCE_PARSED'
            AND o.price_parse_status='PARSED') OR (d.legacy_batch_id IS NOT NULL
            AND p.raw_json->>'raw_html' ~ '<span class="trade">[[:space:]]*매매[[:space:]]*</span>'
            AND regexp_replace(p.raw_json->>'raw_price','[[:space:],]','','g')=
                regexp_replace(o.raw_price,'[[:space:],]','','g')))
"""


def coverage(months, start, day):
    first = min(months, default=day.strftime("%Y%m")) if start == date.min else start.strftime("%Y%m")
    year, month = int(first[:4]), int(first[4:])
    missing, failed, successes = [], [], []
    while (year, month) <= (day.year, day.month):
        key = f"{year:04}{month:02}"
        row = months.get(key)
        if not row or not row["snapshot"] or row["refresh"] != "COMPLETED":
            missing.append(key)
        if row and row["refresh"] == "FAILED":
            failed.append(key)
        if row and row["acquired"]:
            successes.append(row["acquired"])
        year, month = year + (month == 12), month % 12 + 1
    return dict(
        latest_success_at=max(successes, default=None),
        failed_months=len(failed),
        incomplete_months=missing,
        complete=not missing,
    )


class Identity:
    def __init__(self, conn, day, region, mode: Mode):
        self.conn = conn
        end = datetime.combine(day, time.max, KST)
        if day != date.max:
            end += timedelta(microseconds=1)
        now = conn.execute("SELECT clock_timestamp() AS instant").fetchone()["instant"]
        cutoff = min(end, now) if mode == "as_known" else now
        self.params = dict(end=end, cutoff=cutoff, region=region, day=day, latest=mode == "latest")
        self.months = {r["month"]: r for r in conn.execute(MONTHS, self.params)}
        self.params["snapshots"] = [m["snapshot"] for m in self.months.values() if m["snapshot"]]
        self.catalog = {}
        self.lots = defaultdict(list)
        for row in conn.execute(
            f"SELECT * FROM ({CATALOG}) c WHERE left(official_id,5)=%(region)s", self.params
        ):
            self.catalog[row["official_id"]] = row
            self.lots[locality(row["address"])].append(row)
        self.reb = defaultdict(list)
        self.molit = defaultdict(list)
        self.owners = defaultdict(list)
        self.reserved = defaultdict(list)
        for row in conn.execute(MAPPINGS, self.params):
            key = row["identifier_value"]
            if row["provider"] == "REB":
                self.reb[key].append(row)
                self.owners[row["kcr"]].append(row)
            else:
                self.molit[row["complex_id"]].append(row)
                if row["scope_key"] == region:
                    self.reserved[key].append(row)
        self.by_key = defaultdict(list)
        self.by_lot = defaultdict(list)

    def load_sales(self, oid=None):
        sql = SALES
        params = self.params.copy()
        if oid:
            lot = locality(self.catalog[oid]["address"])
            params["keys"] = [
                m["identifier_value"] for r in self.reb[oid] for m in self.molit[r["complex_id"]]
            ]
            if lot:
                params.update(dong=lot[0], jibun=lot[1])
                sql += " AND (apt_seq=ANY(%(keys)s) OR (umd_nm=%(dong)s AND jibun=%(jibun)s))"
            else:
                sql += " AND apt_seq=ANY(%(keys)s)"
        for row in self.conn.execute(sql, params):
            self.by_key[row["apt_seq"]].append(row)
            self.by_lot[row["umd_nm"], row["jibun"]].append(row)

    def observations(self, oid=None):
        links = [
            rows[0]
            for rows in self.owners.values()
            if len(rows) == 1
            and rows[0]["match_status"] == "CONFIRMED"
            and (not oid or rows[0]["identifier_value"] == oid)
        ]
        params = dict(
            self.params,
            oid=oid,
            kcr=[r["kcr"] for r in links],
            ids=[r["identifier_value"] for r in links],
            dates=[r["recorded_at"] for r in links],
        )
        sql = f"SELECT DISTINCT * FROM ({OBSERVATIONS}) a WHERE price_amount_krw>0"
        return [r for r in self.conn.execute(sql, params) if r["official_id"] in self.catalog]

    def plans(self, oid=None):
        return self.conn.execute(
            f"""
            SELECT * FROM ({PLANS}) p WHERE valid_from<=%(day)s
              AND (valid_to IS NULL OR valid_to>%(day)s)
              AND greatest(acquired_at,recorded_at)<%(cutoff)s
              AND (%(oid)s::text IS NULL OR official_id=%(oid)s)
        """,
            dict(self.params, oid=oid),
        ).fetchall()

    def resolve(self, oid, check_all=True):
        item = self.catalog[oid]
        lot = locality(item["address"])
        peers = [r for r in self.lots[lot] if r["official_id"] != oid] if lot else []
        names = {normalized(n) for n in [item["name"], *item["aliases"]]} - {""}
        shared = {normalized(n) for r in peers for n in [r["name"], *r["aliases"]]}
        reb = self.reb[oid]
        decisions = [m for r in reb for m in self.molit[r["complex_id"]]]
        keys = {(m["scope_key"], m["identifier_value"]) for m in decisions}
        rows = []

        def result(status, reason):
            return dict(
                status=status,
                reason=reason,
                shared_lot=[p["official_id"] for p in peers],
                source_keys=[dict(region_code=r, apt_seq=k) for r, k in sorted(keys)],
                evidence=[
                    {
                        k: r[k]
                        for k in (
                            "id",
                            "provider",
                            "identifier_value",
                            "match_method",
                            "match_status",
                            "evidence_reference",
                            "valid_from",
                            "valid_to",
                            "acquired_at",
                            "recorded_at",
                            "policy_version",
                        )
                    }
                    for r in reb + decisions
                ],
                reported_buildings=sorted({r["building"] for r in rows if r["building"]}),
                total_transaction_count=len(rows),
            ), rows

        if len(reb) > 1 or any(len(self.owners[r["kcr"]]) > 1 for r in reb):
            return result("CONFLICT", "OVERLAPPING_REB")
        if any(r["match_status"] != "CONFIRMED" for r in reb):
            return result("UNMAPPED", "REB_REVIEW")
        if decisions:
            if len(decisions) > 1:
                return result("CONFLICT", "OVERLAPPING_KEYS")
            region, key = next(iter(keys))
            if decisions[0]["match_status"] != "CONFIRMED":
                return result("UNMAPPED", "MANUAL_HOLD")
            if region != oid[:5] or len(self.reserved[key]) > 1:
                return result("CONFLICT", "KEY_OWNERSHIP")
            rows = self.by_key[key]
            return result("CONFIRMED", "EXPLICIT_KEY")
        candidates = [
            r
            for r in self.by_lot[lot]
            if r["land_cd"] == "1" and normalized(r["apt_name"]) in names - shared
        ]
        rows = [r for r in candidates if not self.reserved[r["apt_seq"]]]
        keys = {(oid[:5], r["apt_seq"]) for r in rows}
        if not keys:
            return result(
                "UNMAPPED",
                "RESERVED_KEY"
                if candidates
                else "SHARED_ALIAS"
                if names & shared
                else "NO_LINK_EVIDENCE",
            )
        if len(keys) > 1:
            rows = []
            return result("CONFLICT", "MULTIPLE_KEYS")
        key = rows[0]["apt_seq"]
        if check_all:
            addresses = self.conn.execute(
                "SELECT DISTINCT umd_nm,jibun,land_cd,apt_name FROM ("
                + SALES
                + " AND apt_seq=%(key)s) s",
                dict(self.params, key=key),
            ).fetchall()
        else:
            addresses = self.by_key[key]
        if (
            len(
                {
                    (r["umd_nm"], r["jibun"], r["land_cd"])
                    for r in addresses
                    if (r["umd_nm"] or "").strip() and (r["jibun"] or "").strip()
                }
            )
            > 1
        ):
            rows = []
            return result("CONFLICT", "MULTIPLE_LOTS")
        peer_names = shared - names
        if any(normalized(r["apt_name"]) in peer_names for r in addresses):
            rows = []
            return result("CONFLICT", "SHARED_KEY_ACROSS_PHASES")
        return result("ADDRESS_NAME_MATCH", "UNIQUE_LOT_NAME")


def area_types(observations, plans):
    """Keep source variants separate. A trade only supplies exclusive area."""
    variants = defaultdict(dict)
    for row in observations:
        area = row["exclusive_area_m2"]
        supply = row["supply_area_m2"]
        key = (supply, row["plan_name"], row["area_basis"])
        old = variants[area].get(key)
        if old and old["acquired_at"] <= row["acquired_at"]:
            continue
        variants[area][key] = dict(
            supply_area_m2=str(supply) if supply else None,
            plan_name=row["plan_name"],
            source=row["area_basis"],
            valid_from=row["day"],
            valid_to=None,
            acquired_at=row["acquired_at"],
            payload_id=row["area_detail_payload_id"] or row["raw_payload_id"],
        )
    for row in plans:
        area = row["exclusive_area_m2"]
        supply = row["supply_area_m2"]
        variants[area][row["id"]] = dict(
            supply_area_m2=str(supply) if supply else None,
            plan_name=row["plan_name"],
            source=row["source_reference"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            acquired_at=row["acquired_at"],
            recorded_at=row["recorded_at"],
        )
    return {
        area: sorted(values.values(), key=lambda v: (v["acquired_at"], str(v)))
        for area, values in variants.items()
    }
