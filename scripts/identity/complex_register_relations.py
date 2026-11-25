"""Reconstruct parcel, register, and condominium-unit relationships by exact keys."""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from scripts.identity.complex_register_bulk import read_operation
from scripts.identity.complex_register_capture import PARCEL, ZERO, parcel_key


def identity(row):
    return str(row.get("mgmBldrgstPk", "")).strip()


def parent(row):
    value = str(row.get("mgmUpBldrgstPk", "")).strip()
    return None if value in ZERO else value


def indexed(rows):
    return {identity(row): row for group in rows.values() for row in group}


def positive(area):
    try:
        value = Decimal(str(area))
        return value.is_finite() and value > 0
    except InvalidOperation:
        return False


def build_registers(bulk, seeds):
    results = {}
    title_lots, title_file = read_operation(bulk, "title")
    recap_lots, recap_file = read_operation(bulk, "recap")
    basis_lots, basis_file = read_operation(bulk, "basis")
    attached_lots, attached_file = read_operation(bulk, "attached")
    titles, recaps, basis = map(indexed, (title_lots, recap_lots, basis_lots))
    children = defaultdict(set)
    for pk in titles:
        if upper := parent(basis.get(pk, {})):
            children[upper].add(pk)
    for pk, row in basis.items():
        if row["regstrKindCd"] == "4" and (upper := parent(row)):
            children[upper].add(pk)

    attached_to = defaultdict(set)
    reverse = defaultdict(set)
    bad_attachment = set()
    for lot, rows in attached_lots.items():
        for row in rows:
            pk = identity(row)
            dest = parcel_key(row, attached=True)
            if PARCEL.fullmatch(dest):
                if pk in titles or pk in recaps:
                    attached_to[pk].add(dest)
                    reverse[dest].add(pk)
                elif pk not in basis:
                    bad_attachment.add(lot)
            elif pk in titles or pk in recaps:
                bad_attachment.add(lot)

    plans = {}
    wanted = set()
    for lot in sorted(seeds):
        initial = {identity(row) for row in title_lots[lot]}
        root_recaps = {identity(row) for row in recap_lots[lot]} | (reverse[lot] & recaps.keys())
        initial.update(reverse[lot] & titles.keys())
        root_recaps.update(upper for pk in initial if (upper := parent(basis.get(pk, {}))) in recaps)
        title_ids = initial | {pk for recap in root_recaps for pk in children[recap] if pk in titles}
        related = {lot} | {parcel_key(titles[pk]) for pk in title_ids} | {parcel_key(recaps[pk]) for pk in root_recaps}
        related.update(parcel for pk in title_ids | root_recaps for parcel in attached_to[pk])
        plans[lot] = (title_ids, root_recaps, related)
        wanted.update(related)
        wanted.update(parcel_key(basis[unit]) for pk in title_ids for unit in children[pk] if unit in basis)
    unit_lots, unit_file = read_operation(bulk, "unit", wanted)
    area_lots, area_file = read_operation(bulk, "area", wanted)
    manifests = dict(title=title_file, recap=recap_file, basis=basis_file, attached=attached_file,
                     unit=unit_file, area=area_file)
    unit_by_id = indexed(unit_lots)
    areas = defaultdict(list)
    for rows in area_lots.values():
        for row in rows:
            areas[identity(row)].append(row)
    duplicate_ids = {}
    for short, rows_by_lot in (("title", title_lots), ("recap", recap_lots),
                               ("basis", basis_lots), ("unit", unit_lots)):
        duplicate_ids[short] = {pk for pk, n in Counter(identity(row) for rows in rows_by_lot.values()
                                                        for row in rows).items() if n > 1}

    for lot, (title_ids, root_recaps, related) in plans.items():
        scoped_units = {pk for title in title_ids for pk in children[title]}
        # Keep even unlinked unit evidence on the original parcel visible to the audit.
        scoped_units.update(identity(unit) for unit in unit_lots[lot])
        basis_units = {pk for pk in scoped_units if pk in basis and basis[pk]["regstrKindCd"] == "4"}
        unit_ids = scoped_units & unit_by_id.keys()
        area_ids = {identity(row) for row in area_lots[lot]} | (scoped_units & areas.keys())
        units_by_title = defaultdict(list)
        units = []
        for pk in sorted(unit_ids):
            row = unit_by_id[pk]
            title = parent(basis.get(pk, {}))
            parts = [part for part in areas[pk] if part["exposPubuseGbCd"] == "1"]
            equal = all((p["dongNm"], p["hoNm"]) == (row["dongNm"], row["hoNm"]) for p in parts)
            use = sorted({p["mainPurpsCdNm"] or p["etcPurps"] for p in parts})
            item = dict(unit_pk=pk, title_pk=title, parcel=parcel_key(row), dong=row["dongNm"], ho=row["hoNm"],
                        floor=row["flrNo"], area_parts=len(parts), area_uses=use,
                        area_m2=str(sum(Decimal(p["area"]) for p in parts)) if parts and
                        all(positive(p["area"]) for p in parts) else None,
                        area_positive=all(positive(p["area"]) for p in parts) if parts else None,
                        area_label_conflict=not equal, parent_ok=title in title_ids,
                        title_dong_equal=title in title_ids and titles[title]["dongNm"] == row["dongNm"])
            units.append(item)
            units_by_title[title].append(item)
        buildings = []
        identity_checks = []
        for pk in sorted(title_ids):
            row = titles[pk]
            upper = parent(basis.get(pk, {}))
            if not pk or pk not in basis or basis[pk]["regstrKindCd"] != row["regstrKindCd"]:
                identity_checks.append(f"BASIS_TITLE_MISSING_OR_MISMATCH:{pk}")
            if upper and (upper not in recaps or upper not in basis or basis[upper]["regstrKindCd"] != "1"):
                identity_checks.append(f"UPPER_REGISTER_UNRESOLVED:{pk}:{upper}")
            attached = attached_to[pk]
            buildings.append(dict(title_pk=pk, parcel=parcel_key(row), recap_pk=upper,
                                  recap_link_ok=upper in recaps and upper in basis and basis[upper]["regstrKindCd"] == "1",
                                  name=row["bldNm"], dong=row["dongNm"], kind=row["mainAtchGbCdNm"],
                                  purpose=row["mainPurpsCdNm"], etc_purpose=row["etcPurps"],
                                  road=row["newPlatPlc"], permit=row["pmsDay"], approval=row["useAprDay"],
                                  households=row["hhldCnt"], registered_ho=row["hoCnt"], other_lots=row["bylotCnt"],
                                  related_parcels=[{"key": key} for key in sorted(attached)],
                                  units=len(units_by_title[pk]),
                                  units_with_area=sum(u["area_m2"] is not None for u in units_by_title[pk]),
                                  unit_area_uses=dict(Counter(", ".join(u["area_uses"]) for u in units_by_title[pk]))))
            if isinstance(row["bylotCnt"], int) and row["bylotCnt"] > len(attached | attached_to[upper]):
                identity_checks.append(f"ATTACHED_PARCELS_MISSING:{pk}")
        if related & bad_attachment:
            identity_checks.append("ATTACHED_PARCEL_KEY_UNRESOLVED")
        for short, ids in (("title", title_ids), ("recap", root_recaps), ("basis", title_ids | root_recaps | basis_units),
                           ("unit", unit_ids)):
            if duplicate_ids[short] & ids:
                identity_checks.append(f"DUPLICATE_REGISTER_KEY:{short}")
        counts = Counter((u["title_pk"], u["dong"], u["ho"]) for u in units)
        checks = dict(orphan=sum(not u["parent_ok"] for u in units),
                      without_area=sum(not u["area_parts"] for u in units),
                      non_positive_area=sum(u["area_positive"] is False for u in units),
                      area_label_conflict=sum(u["area_label_conflict"] for u in units),
                      title_dong_difference=sum(u["parent_ok"] and not u["title_dong_equal"] for u in units),
                      basis_only_pks=sorted(basis_units - unit_ids), unit_only_pks=sorted(unit_ids - basis_units),
                      area_only_pks=sorted(area_ids - unit_ids),
                      duplicate_dong_ho=[(*key, n) for key, n in counts.items() if n > 1])
        counts_at_parcel = {key: len(rows[lot]) for key, rows in (
            ("title", title_lots), ("recap", recap_lots), ("basis", basis_lots), ("attached", attached_lots),
            ("unit", unit_lots), ("area", area_lots))}
        if any(doc["malformed_local_lines"] for doc in manifests.values()):
            identity_checks.append("SOURCE_EXTRACT_HAS_UNSCOPED_LOCAL_ROW_ERRORS")
        if not units and any(b["purpose"] in {"아파트", "공동주택", "주택", "연립주택", "다세대주택"}
                             for b in buildings):
            identity_checks.append("RESIDENTIAL_UNIT_ROWS_MISSING")
        conflicts = ("orphan", "area_label_conflict", "title_dong_difference", "basis_only_pks",
                     "unit_only_pks", "area_only_pks", "duplicate_dong_ho")
        relation_conflict = any(checks[key] for key in conflicts)
        complete = bool(buildings and not identity_checks and not any(checks.values()))
        results[lot] = dict(label=lot, related_lots=sorted(related), recaps=[recaps[pk] for pk in sorted(root_recaps)],
                            buildings=buildings, units=units, unit_checks=checks, audit_issues=identity_checks,
                            direct_counts=counts_at_parcel, register_complete=complete, register_conflict=relation_conflict)
    return results, manifests
