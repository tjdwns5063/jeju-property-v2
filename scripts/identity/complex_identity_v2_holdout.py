"""Sample the frozen cohort and record independently sourced review observations."""
from collections import Counter, defaultdict
from hashlib import sha256

from scripts.identity.complex_identity_inputs import complex_name
from scripts.identity.complex_identity_v2_rules import area, name_matches
from scripts.identity.complex_r5_experiment import dong_key, mois_buildings, normalized_road
from scripts.identity.complex_r5_holdout import PHASE

SEED = "jeju-identity-v2-independent-20261122-01"
DIMENSIONS = ("incorrect_merge", "incorrect_official_id", "missing_residential_scope")


def select(results, excluded):
    ordered = sorted((r for r in results if r["id"] not in excluded),
                     key=lambda r: sha256(f"{SEED}:{r['id']}".encode()).hexdigest())
    phases = defaultdict(list)
    parcel_sources = Counter(r["parcel"] for r in results if r["parcel"])
    for r in results:
        name = complex_name(r["name"])
        if r["parcel"] and PHASE.search(name):
            phases[r["parcel"][:11], PHASE.sub("", name)].append(r)

    def nearby(r):
        if not r["parcel"]:
            return False
        name = complex_name(r["name"])
        return any(other["id"] != r["id"] and abs(int(r["parcel"][14:18]) - int(other["parcel"][14:18])) <= 5
                   for other in phases[r["parcel"][:11], PHASE.sub("", name)])

    criteria = {
        "multiple_official_candidates": lambda r: len(r["candidates"]) > 1,
        "multiple_source_ids": lambda r: bool(r["v2"]["competing_kcr_ids"] or parcel_sources[r["parcel"]] > 1),
        "adjacent_phases": nearby,
        "mixed_use": lambda r: len(r["unit_use_counts"]) > 1 and any(
            k not in {"비주거", "미상"} for k in r["unit_use_counts"]),
    }
    confirmed = [r for r in ordered if r["v2"]["state"] == "FULL_SCOPE"]
    held = [r for r in ordered if r["v2"]["state"] != "FULL_SCOPE"]
    selected = {}
    plan = {}

    def choose(key, pool, limit):
        # Keep every frame's independent rankings, including overlap with another stratum.
        ids = [r["id"] for r in pool[:limit]]
        plan[key] = {"population": len(pool), "limit": limit, "selected_ids": ids}
        for idx in ids:
            selected.setdefault(idx, []).append(key)

    choose("random_confirmed", confirmed, 20)
    choose("random_held", held, 20)
    for key, predicate in criteria.items():
        choose(key, [r for r in ordered if predicate(r)], 5)
    return selected, plan, len(ordered)


def review_case(row, address, transactions):
    titles = row["titles"]
    observed = [titles[pk] for pk in row["v2"]["matched_title_ids"]]
    if not observed:
        observed = [t for t in titles.values() if t["private_area_distribution"]]
    aliases = [row["name"], *(c["basic"][key] for c in row["candidates"]
                              if c["id"] in row["v2"]["observed_official_ids"]
                              for key in ("단지명_건축물대장", "단지명_공시가격", "단지명_도로명주소"))]
    official_ids = row["v2"]["observed_official_ids"]
    address_checks = []
    transaction_checks = []
    for t in observed:
        road = normalized_road(t["road"])
        lots = {t["parcel"], *t["attached"]}
        exact = [f for lot in sorted(lots) for f in address[lot]
                 if road and normalized_road(f["road"]) == road]
        address_checks.append({"title": t["title_id"], "road": t["road"], "verified_road_rows": exact})
        references = defaultdict(list)
        expected_area = {area(item[0]) for item in t["private_area_distribution"]}
        for lot in sorted(lots):
            for sale in transactions[lot]:
                if not sale["apt_seq"] or not name_matches(sale["apt_name"], aliases):
                    continue
                if not sale["build_year"] or not t["approval"].startswith(str(sale["build_year"])):
                    continue
                if area(sale["area"]) not in expected_area:
                    continue
                if len(observed) > 1 and not (sale["dong"] and t["dong"]
                                             and dong_key(sale["dong"]) == dong_key(t["dong"])):
                    continue
                references[sale["apt_seq"]].append(sale)
        transaction_checks.append({"title": t["title_id"], "sales": {
            seq: {"count": len(sales), "examples": sales[:2]} for seq, sales in sorted(references.items())
        }})
    sequences = {seq for check in transaction_checks for seq in check["sales"]}
    related_sales = [{"id": g["id"], "names": g["names"], "parcel": g["parcel"], "count": g["count"]}
                     for g in row["molit"]]
    return {
        "id": row["id"], "name": row["name"], "state": row["v2"]["state"], "v2_official_ids": official_ids,
        "address_support": sum(bool(check["verified_road_rows"]) for check in address_checks),
        "sales_support": sum(bool(check["sales"]) for check in transaction_checks),
        "observed_title_count": len(observed), "address_checks": address_checks,
        "transaction_checks": transaction_checks, "other_parcel_sequences": related_sales,
        "possible_merge_signal": len(sequences) > 1,
        "assessment": {
            "incorrect_merge": "REVIEW_SIGNAL" if len(sequences) > 1 else "UNMEASURABLE",
            "incorrect_official_id": "UNMEASURABLE",
            "missing_residential_scope": "UNMEASURABLE",
        },
    }


def independent_review(results, excluded, expanded, transactions):
    selected, plan, population = select(results, excluded)
    sample = [r for r in results if r["id"] in selected]
    lots = {lot for r in sample for lot in r["parcels"]}
    address = defaultdict(list)
    for fact in mois_buildings(expanded / "juso"):
        if fact["parcel"] in lots:
            address[fact["parcel"]].append(fact)
    reviewed = [dict(review_case(r, address, transactions), strata=selected[r["id"]]) for r in sample]
    return {
        "seed": SEED, "method": "ascending SHA-256(seed:KCR ID); no replacement within each frame",
        "population": {"all": len(results), "eligible": population},
        "exclusion": {"basis": "original V1 10 and relationship stage-two 20 (union)", "ids": sorted(excluded)},
        "selection": plan, "reviewed": reviewed,
        "accuracy": {key: {"result": "UNMEASURABLE", "measurable_sample": 0,
                           "review_outcomes": dict(Counter(r["assessment"][key] for r in reviewed))}
                     for key in DIMENSIONS},
        "evidence_limitations": [
            "MOIS establishes road/building observations and was available for prior parcel normalization.",
            "MOLIT records individual transactions and apartment sequence IDs. It does not enumerate all "
            "residential buildings, or identify REB IDs and KCR-to-REB boundaries.",
            "No independent complete ground truth or human review was present for the selected cases.",
            "The public price roster and building register are excluded as independent accuracy evidence.",
        ],
    }
