"""Offline FIX ② audit. No production write or release path."""

import argparse
import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from collectors.kcr_parsers import parse_listing_match_fields
from scripts.official_listings.d05_release import MOLIT, ROOT, evaluate
from scripts.official_listings.d05_score import digest, read

ARCHIVE = ROOT / "artifacts/complex-identity-expanded-20261122"
FROZEN = ROOT / "artifacts/d05-ai"
TARGETS = {
    "1045315": ["50110120455389"],
    "1037985": ["50110120171366"],
    "1037862": ["50110100018774"],
    "1037856": ["50110100018807", "50110100018808"],
}
UNLINKED = "NO_OFFICIAL_LINK"


def freeze(path, value):
    data = (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text() == data:
        return
    with path.open("x") as out:
        out.write(data)


def address(value):
    # Never discard the eup/myeon or accept a partial lot.
    return re.sub(r"^제주(?:특별자치도|도) ", "", " ".join(value.split()))


def blind(row):
    item = {
        k: row[k]
        for k in (
            "day",
            "run_id",
            "observed_at",
            "offer",
            "pid",
            "source",
            "title",
            "detail",
            "area_detail_payload_id",
            "area",
            "trade_type",
            "fetched_at",
            "stored_at",
        )
    }
    if any(
        item[k]
        and datetime.fromisoformat(item[k])
        > datetime.fromisoformat(item["observed_at"])
        for k in ("fetched_at", "stored_at")
    ):
        raise ValueError("Future detail")
    item["fields"] = row["fields"] or parse_listing_match_fields(row["fallback"] or "")
    item["floor"] = (row["floor"] or "").strip()
    supply = re.search(r"<em>([\d.]+)</em>㎡", row["supply"] or "")
    item["supply"] = supply[1] if supply else None
    return item


def resolve(item, lots, registers, obtained):
    fields = item["fields"]
    addresses = {address(v) for k in ("소재지", "지번주소") for v in fields.get(k, [])}
    if len(addresses) != 1:
        return None, "NO_UNIQUE_ADDRESS"
    records = lots.get(addresses.pop(), [])
    if not records:
        return None, "OUTSIDE_CATALOG"
    dongs = set(fields.get("해당동", []))
    title = re.search(r"(?:^|\s)(\d+동)동?$", item["title"] or "")
    if title:
        dongs.add(title[1])
    if len(dongs) != 1 or not fields.get("해당동"):
        return None, "DONG_UNKNOWN_OR_CONFLICT"
    dong = dongs.pop()
    choices = [c for c in records if dong in c["buildings"]]
    if len(choices) != 1:
        return None, "DONG_NOT_UNIQUE"
    c = choices[0]
    if datetime.fromisoformat(item["observed_at"]) < obtained:
        return None, "FUTURE_REGISTER"
    reg = registers.get(c["official_id"])
    if not reg:
        return None, "REGISTER_UNAVAILABLE"
    titles = [
        b
        for b in reg["buildings"]
        if b["dong"] == dong
        and b["parcel"] == reg["label"]
        and b["kind"] == "주건축물"
        and b["recap_link_ok"]
    ]
    if len(titles) != 1:
        return None, "TITLE_NOT_UNIQUE"
    b = titles[0]
    if not b["approval"] or b["approval"] > item["day"].replace("-", ""):
        return None, "APPROVAL_UNKNOWN"
    values = fields.get("전용면적", [])
    m = re.match(r"^(\d+(?:\.\d+)?)\s*m2\b", values[0]) if len(values) == 1 else None
    if (
        not m
        or not item["area"]
        or abs(Decimal(m[1]) - Decimal(str(item["area"]))) > Decimal(".05")
    ):
        return None, "AD_AREA_UNKNOWN_OR_CONFLICT"
    if not any(
        u["title_pk"] == b["title_pk"]
        and u["parent_ok"]
        and u["title_dong_equal"]
        and u["area_positive"]
        and not u["area_label_conflict"]
        and "아파트" in u["area_uses"]
        and abs(Decimal(u["area_m2"]) - Decimal(m[1])) <= Decimal(".05")
        for u in reg["units"]
    ):
        return None, "NO_UNIT_AREA_MATCH"
    return c["official_id"], "REGISTER_MATCH"


def verdict(ref, proposed):
    if not ref or not proposed:
        return "UNRESOLVED"
    return "MATCH" if ref == proposed else "MISMATCH"


def answers(directory, packet, command):
    # The external reviewer receives only the blinded rows via stdin.
    path = directory / "answers.json"
    if not path.exists() and not command:
        return {}
    if path.exists():
        data = read(path)
    else:
        data = json.loads(
            subprocess.run(
                command,
                input=json.dumps(packet),
                text=True,
                capture_output=True,
                check=True,
            ).stdout
        )
    if set(data) != {str(r["pid"]) for r in packet} or any(
        v is not None and not re.fullmatch(r"50110\d{9}", v) for v in data.values()
    ):
        raise ValueError("Expected one official ID or null for every blinded payload")
    freeze(path, data)
    return data


def new_packet(packet, rows, seen, frozen):
    if len({r["offer"] for r in rows}) != len(rows):
        raise ValueError("Duplicate observation")
    return [
        item
        for item, row in zip(packet, rows)
        if row["eligible"] and item["offer"] not in seen and item["pid"] not in frozen
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frame", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--reviewer", nargs="+")
    args = parser.parse_args()
    old = evaluate(FROZEN, MOLIT)
    ai = {r["observation_payload_id"]: r for r in read(FROZEN / "ai_results.json")}
    catalog = read(FROZEN / "blind/catalog.json")
    lots, registers, attrs = defaultdict(list), {}, {}
    sources = read(ARCHIVE / "register-sources.json")
    obtained = max(
        datetime.fromisoformat(s["source"]["retrieved_at"]) for s in sources.values()
    )
    for c in catalog["complexes"]:
        lots[address(c["address"])].append(c)
        p = c["parcel_id"]
        if not re.fullmatch(r"50110\d{5}[12]\d{8}", p):
            continue
        key = "-".join((p[:5], p[5:10], str(int(p[10]) - 1), p[11:15], p[15:]))
        path = ARCHIVE / "registers" / f"{key}.json"
        if not path.exists():
            continue
        reg = read(path)
        oid = c["official_id"]
        if (
            reg["label"] == key
            and reg["register_complete"]
            and not reg["register_conflict"]
        ):
            registers[oid] = reg
        if any(oid in ids for ids in TARGETS.values()):
            attrs[oid] = {
                "parcel": key,
                "aliases": c["aliases"],
                "register_sha256": digest(path),
                "buildings": [
                    {
                        k: b[k]
                        for k in (
                            "title_pk",
                            "dong",
                            "approval",
                            "households",
                            "parcel",
                            "name",
                        )
                    }
                    for b in reg["buildings"]
                    if b["households"]
                ],
            }
    freeze(args.out / "registers.json", {"attributes": attrs, "sources": sources})
    days = defaultdict(list)
    with args.frame.open() as f:
        for row in map(json.loads, f):
            if (
                row["eligible"]
                or row["pid"] in ai
                or row["official"] == "50110120455389"
            ):
                days[row["day"]].append(row)
    if {521, 528, 543} - {rows[0]["run_id"] for rows in days.values()}:
        raise ValueError("Required run missing")
    seen, base, matched = set(), {}, set()
    report = {}
    for day, rows in sorted(days.items()):
        directory = args.out / day
        packet = [blind(r) for r in rows]
        freeze(directory / "blind.json", packet)
        refs = [resolve(item, lots, registers, obtained) for item in packet]
        new = new_packet(packet, rows, seen, ai)
        freeze(directory / "new_blind.json", new)
        proposed = answers(directory, new, args.reviewer)
        stats = defaultdict(Counter)
        audit = []
        for r, (ref, why) in zip(rows, refs):
            pid, offer, source = r["pid"], r["offer"], r["source"]
            path = r["path"]
            predicted = proposed.get(str(pid))
            if pid in ai:
                matched.add(pid)
                a = ai[pid]
                predicted = (
                    a["independent_official_id"]
                    if a["complex_review_status"] == "VERIFIED"
                    else None
                )
                stats["frozen_ai"][verdict(ref, predicted)] += 1
                stats["frozen_ai:" + path][verdict(ref, predicted)] += 1
            first = offer not in seen
            audit.append(
                {
                    "pid": pid,
                    "first_in_frame": first,
                    "eligible": r["eligible"],
                    "path": path,
                    "official": r["official"],
                    "reason": r["reason"],
                    "reference": ref,
                    "evidence": why,
                    "mapping_policy": r["mapping_policy"],
                    "mapped_at": r["mapped_at"],
                    "outside_candidates": bool(
                        ref
                        and not any(
                            c["official_id"] == ref for c in r["candidates"] or []
                        )
                    ),
                    "ai": predicted,
                    "verdict": verdict(ref, predicted),
                }
            )
            if not r["eligible"]:
                continue
            seen.add(offer)
            stats["paths"][path] += 1
            if first:
                stats["first:" + path][verdict(ref, r["official"] or predicted)] += 1
            if offer in base:
                group = base[offer]
                stats["followup:" + group][r["mapping_policy"] or path] += 1
                stats["followup_evidence:" + group][why] += 1
            if r["official"] and r["mapping_policy"]:
                stats["policy_evidence:" + r["mapping_policy"]][why] += 1
            if r["official"]:
                stats["policy:" + str(r["mapping_policy"] or path)][
                    verdict(ref, r["official"])
                ] += 1
            if path == UNLINKED:
                stats["new_or_repeat"]["first" if first else "repeat"] += 1
                if first and str(pid) in proposed:
                    stats["new_ai"][verdict(ref, predicted)] += 1
                if first and ref:
                    stats["new_reference"][why] += 1
                if audit[-1]["outside_candidates"]:
                    stats["outside_candidates"]["observations"] += 1
                if source in TARGETS or not source:
                    group = source or "missing"
                    stats[group][why] += 1
                    stats[group + ":reason"][r["reason"]] += 1
                    if r["run_id"] == 521 and source in TARGETS:
                        base[offer] = source
            elif source in TARGETS:
                stats[source + ":linked"][verdict(ref, r["official"])] += 1
        freeze(directory / "evaluation.json", audit)
        freeze(
            directory / "manifest.json",
            {
                "run": rows[0]["run_id"],
                "day": day,
                "new_blind_sha256": digest(directory / "new_blind.json"),
                "answer_sha256": digest(directory / "answers.json")
                if proposed
                else None,
                "evaluation_sha256": digest(directory / "evaluation.json"),
            },
        )
        report[day] = {
            "run": rows[0]["run_id"],
            "policy": rows[0]["policy"],
            "parser": rows[0]["parser_version"],
            "stats": stats,
            "blind_sha256": digest(directory / "blind.json"),
        }
    if len(ai) != 360 or matched != set(ai):
        raise ValueError("Frozen 528 sample mismatch")
    freeze(
        args.out / "summary.json",
        {
            "frame_sha256": digest(args.frame),
            "days": report,
            "release_crosscheck": old["unapproved_crosscheck"],
        },
    )


if __name__ == "__main__":
    main()
