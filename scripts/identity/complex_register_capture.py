"""Resume a private, parcel-keyed capture of the six BuildingHUB operations."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
from threading import Event, Lock
from time import monotonic, sleep
from urllib.parse import quote, unquote
from xml.etree import ElementTree

import requests

from scripts.identity.complex_identity_snapshot import digest
from scripts.identity.complex_identity_inputs import read_json

BASE = "https://apis.data.go.kr/1613000/BldRgstHubService/"
OPS = {
    "title": "getBrTitleInfo", "recap": "getBrRecapTitleInfo", "basis": "getBrBasisOulnInfo",
    "attached": "getBrAtchJibunInfo", "unit": "getBrExposInfo", "area": "getBrExposPubuseAreaInfo",
}
FIELDS = ("sigunguCd", "bjdongCd", "platGbCd", "bun", "ji")
PARCEL = re.compile(r"50110-[0-9]{5}-[012]-[0-9]{4}-[0-9]{4}")
STOP_CODES = {"20", "21", "22", "30", "31", "32", "HTTP_401", "HTTP_403", "HTTP_429"}
ZERO = {"", "0", "None"}


class Pacer:
    def __init__(self, requests_per_second):
        self.spacing = 1 / requests_per_second
        self.next_request = 0
        self.lock = Lock()

    def wait(self):
        with self.lock:
            sleep(max(0, self.next_request - monotonic()))
            self.next_request = monotonic() + self.spacing


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, separators=(",", ":"))
        file.write("\n")
    temp.replace(path)


def parcel_key(row, attached=False):
    fields = ("atch" + k[0].upper() + k[1:] for k in FIELDS) if attached else FIELDS
    return "-".join(str(row.get(k, "")).strip().zfill(n) if row.get(k) not in ("", None) else ""
                    for k, n in zip(fields, (5, 5, 1, 4, 4)))


def response_body(raw):
    try:
        payload = json.loads(raw)
        if "OpenAPI_ServiceResponse" in payload:
            return str(payload["OpenAPI_ServiceResponse"]["cmmMsgHeader"]["returnReasonCode"]), None
        response = payload["response"]
    except (ValueError, KeyError, TypeError):
        xml = ElementTree.fromstring(raw)
        code = (xml.findtext(".//returnReasonCode") or xml.findtext(".//resultCode") or "").strip()
        return code or "INVALID_RESPONSE", None
    return str(response["header"]["resultCode"]).zfill(2), response.get("body")


def page_values(body, page, expected=None):
    total, size, echo = (int(body[k]) for k in ("totalCount", "numOfRows", "pageNo"))
    items = body["items"]
    if isinstance(items, dict):
        items = items.get("item", [])
        items = [items] if isinstance(items, dict) else items
    elif items in ("", None):
        items = []
    if (echo != page or total < 0 or size <= 0 or expected not in (None, (total, size))
            or not isinstance(items, list) or not all(isinstance(r, dict) for r in items)
            or len(items) != min(size, max(0, total - (page - 1) * size))):
        raise ValueError("PAGE_COUNT_OR_ECHO")
    return total, size, items


def operation(root, directory, parcel, short, key, stop, page_size, pace):
    pages, rows, problems = [], [], []
    total, size, count, page = None, None, 1, 1
    page_one = next(iter(sorted(directory.glob(f"{short}-00001-*.meta.json"))), None)
    if page_one:
        page_size = read_json(page_one).get("requested_size", 1000)
    while page <= count and not stop.is_set():
        attempts = sorted(directory.glob(f"{short}-{page:05d}-*.meta.json"))
        entry = {"page": page, "attempts": [read_json(path) for path in attempts]}
        pages.append(entry)
        saved = entry["attempts"]
        accepted = next((meta for meta in reversed(saved) if meta.get("validated")), None)
        body = None
        if accepted:
            raw = (root / accepted["file"]).read_bytes()
            if digest(raw) != accepted["sha256"]:
                raise ValueError(f"Cached response digest mismatch: {accepted['file']}")
            code, body = response_body(raw)
            total, size, values = page_values(body, page, (total, size) if total is not None else None)
        else:
            params = dict(zip(FIELDS, parcel.split("-")), _type="json", numOfRows=page_size,
                          pageNo=page, serviceKey=key)
            prior_numbers = [int(path.name.split("-")[-1].split(".")[0])
                             for path in directory.glob(f"{short}-{page:05d}-*.json")]
            last_attempt = max(prior_numbers, default=0)
            for attempt in range(last_attempt + 1, last_attempt + 4):
                if stop.is_set():
                    break
                prefix = directory / f"{short}-{page:05d}-{attempt:05d}"
                meta = {"fetched_at": datetime.now(timezone.utc).isoformat(), "validated": False, "requested_size": page_size}
                pace.wait()
                if stop.is_set():
                    break
                try:
                    reply = requests.get(BASE + OPS[short], params=params, timeout=(8, 35))
                    raw = reply.content
                    for secret in {key, quote(key, safe=""), quote(key, safe="").lower()}:
                        raw = raw.replace(secret.encode(), b"[REDACTED]")
                    datafile = prefix.with_suffix(".json")
                    temp = prefix.with_suffix(".tmp")
                    temp.write_bytes(raw)
                    temp.replace(datafile)
                    meta.update(http=reply.status_code, file=datafile.relative_to(root).as_posix(),
                                sha256=digest(raw))
                    meta["result_code"] = f"HTTP_{reply.status_code}"
                    code, body = response_body(raw)
                    if not reply.ok and code in {"00", "INVALID_RESPONSE"}:
                        code = meta["result_code"]
                    meta["result_code"] = code
                    if code == "00":
                        total, size, values = page_values(body, page, (total, size) if total is not None else None)
                        meta["validated"] = True
                except (requests.RequestException, ValueError, TypeError, KeyError, ElementTree.ParseError) as error:
                    meta["error"] = type(error).__name__
                write_json(prefix.with_suffix(".meta.json"), meta)
                saved.append(meta)
                if meta["validated"]:
                    accepted = meta
                    break
                if meta.get("result_code") in STOP_CODES:
                    stop.set()
                    break
                sleep(5 if meta.get("result_code") == "23" else attempt - last_attempt)
        if not accepted:
            problems.append(f"UNAVAILABLE_PAGE_{page}")
            break
        count = max(1, (total + size - 1) // size)
        entry.update(result_code="00", fetched_at=accepted["fetched_at"], echo_page=page,
                     total=total, size=size, rows=len(values))
        # The audit reader expects the accepted response last.
        entry["attempts"] = [m for m in saved if m is not accepted] + [accepted]
        rows.extend(values)
        page += 1
    if total is None or len(rows) != total or page <= count:
        problems.append("INCOMPLETE_PAGINATION")
    wrong = sum(parcel_key(r) != parcel for r in rows)
    repeated = len(rows) - len({json.dumps({k: v for k, v in r.items() if k != "rnum"}, sort_keys=True)
                               for r in rows})
    ids = [str(r["mgmBldrgstPk"]) for r in rows if r.get("mgmBldrgstPk") not in (None, "", 0, "0")]
    ranks = [int(r["rnum"]) for r in rows if str(r.get("rnum", "")).isdigit()]
    report = dict(operation=OPS[short], total=total, rows=len(rows), pages=pages, expected_pages=count,
                  problems=problems, wrong_parcel_rows=wrong, rnum_exact_sequence=ranks == list(range(1, len(rows)+1)),
                  exact_repeated_rows=repeated, repeated_pk_rows=len(ids)-len(set(ids)),
                  missing_pk_rows=len(rows)-len(ids))
    return report, rows


def relationships(root, audit):
    ids = set()
    for short in ("title", "recap"):
        for page in audit["operations"].get(short, {}).get("pages", []):
            if "rows" in page:
                meta = page["attempts"][-1]
                raw = (root / meta["file"]).read_bytes()
                if digest(raw) != meta["sha256"]:
                    raise ValueError(f"Register response digest mismatch: {meta['file']}")
                ids.update(str(r["mgmBldrgstPk"]) for r in page_values(response_body(raw)[1], page["page"])[2]
                           if r.get("mgmBldrgstPk"))
    summary = audit["operations"].get("attached", {})
    if summary.get("problems") or summary.get("wrong_parcel_rows"):
        return set()
    related = set()
    for page in summary.get("pages", []):
        meta = page["attempts"][-1]
        raw = (root / meta["file"]).read_bytes()
        if digest(raw) != meta["sha256"]:
            raise ValueError(f"Register response digest mismatch: {meta['file']}")
        for row in page_values(response_body(raw)[1], page["page"])[2]:
            key = parcel_key(row, attached=True)
            if str(row.get("mgmBldrgstPk")) in ids and PARCEL.fullmatch(key):
                related.add(key)
    return related


def collect(root, seeds, key, workers, page_size, preserved=None, rate=3):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = Event()
    pace = Pacer(rate)
    preserved = preserved or {}
    pending = sorted(seeds)
    seen = set()

    def capture(parcel):
        if parcel in preserved:
            return preserved[parcel]
        directory = root / "raw" / parcel
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "audit.json"
        if path.exists():
            audit = read_json(path)
            if all(not audit["operations"][short]["problems"] for short in OPS):
                return relationships(root, audit)
        if stop.is_set():
            return set()
        summaries = {}
        for short in OPS:
            summaries[short], _ = operation(root, directory, parcel, short, key, stop, page_size, pace)
        audit = dict(label=seeds.get(parcel, parcel), parameters=dict(zip(FIELDS, parcel.split("-"))),
                     operations=summaries)
        write_json(path, audit)
        return relationships(root, audit)

    with (root / ".capture.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            try:
                while pending and not stop.is_set():
                    seen.update(pending)
                    print(f"BuildingHUB parcels queued: {len(pending)} (unique so far: {len(seen)})", flush=True)
                    related = set().union(*pool.map(capture, pending))
                    pending = sorted(related - seen)
            except KeyboardInterrupt:
                stop.set()
                raise
    return stop.is_set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--page-size", type=int, default=300)
    parser.add_argument("--rate", type=float, default=3)
    parser.add_argument("--only-parcels", nargs="+")
    parser.add_argument("--addresses", type=Path)
    args = parser.parse_args()
    if args.out.resolve() in {args.capture.resolve(), args.previous.parent.resolve()}:
        parser.error("Use a separate capture directory")
    key = os.getenv("MOLIT_API_KEY")
    envfile = Path(__file__).resolve().parents[2] / ".env"
    if not key and envfile.is_file():
        key = next((s.split("=", 1)[1].strip().strip('"\'') for s in envfile.read_text().splitlines()
                    if s.startswith("MOLIT_API_KEY=")), "")
    if not key:
        parser.error("MOLIT_API_KEY is required")
    study = read_json(args.capture / "analysis.json")
    preserved = {}
    for row in study["parcels"].values():
        parcel = "-".join(row["parameters"][k] for k in FIELDS)
        preserved[parcel] = {r["key"] for title in row["buildings"] for r in title["related_parcels"]
                             if PARCEL.fullmatch(r["key"])}
    seeds = {r["normalized_input"]["parcel"]: r["address"] for r in read_json(args.previous)["run"]["results"]
             if r["normalized_input"]["parcel"]}
    if args.addresses:
        seeds.update({r["parcel"]: r["address"] for r in read_json(args.addresses).values() if r.get("parcel")})
    if args.only_parcels:
        seeds = {key: seeds.get(key, key) for key in args.only_parcels}
    if args.rate <= 0 or args.page_size <= 0 or args.workers <= 0:
        parser.error("--rate, --page-size and --workers must be positive")
    if not all(PARCEL.fullmatch(k) for k in seeds):
        parser.error("Non-Jeju or malformed seed parcel")
    return int(collect(args.out, seeds, unquote(key), args.workers, args.page_size, preserved, args.rate))


if __name__ == "__main__":
    raise SystemExit(main())
