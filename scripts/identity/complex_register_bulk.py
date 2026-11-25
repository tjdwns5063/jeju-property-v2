"""Verify BuildingHUB archives and index their exact Jeju City register rows."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from scripts.identity.complex_register_capture import FIELDS, OPS, PARCEL, parcel_key, write_json
from scripts.identity.complex_identity_snapshot import digest


COLUMNS = {
    "관리_건축물대장_PK": "mgmBldrgstPk", "관리_상위_건축물대장_PK": "mgmUpBldrgstPk",
    "대장_종류_코드": "regstrKindCd", "대장_구분_코드": "regstrGbCd",
    "시군구_코드": "sigunguCd", "법정동_코드": "bjdongCd", "대지_구분_코드": "platGbCd",
    "번": "bun", "지": "ji", "대지_위치": "platPlc", "도로명_대지_위치": "newPlatPlc", "건물_명": "bldNm",
    "부속_시군구_코드": "atchSigunguCd", "부속_법정동_코드": "atchBjdongCd",
    "부속_대지_구분_코드": "atchPlatGbCd", "부속_번": "atchBun", "부속_지": "atchJi",
    "부속_기타_지번_명": "atchEtcJibunNm", "동_명": "dongNm", "호_명": "hoNm", "층_번호": "flrNo",
    "외필지_수": "bylotCnt", "주_부속_구분_코드_명": "mainAtchGbCdNm",
    "주_용도_코드_명": "mainPurpsCdNm", "기타_용도": "etcPurps",
    "허가_일": "pmsDay", "사용승인_일": "useAprDay", "세대_수(세대)": "hhldCnt",
    "호_수(호)": "hoCnt", "부속_건축물_수": "atchBldCnt", "면적(㎡)": "area",
    "전유_공용_구분_코드": "exposPubuseGbCd",
}
JEJU_ADDRESS = "제주특별자치도 제주시 ".encode()
NUMERIC = {"hhldCnt", "hoCnt", "bylotCnt", "atchBldCnt"}


def extract(root, operation):
    source = root / f"{operation}.source.json"
    archive = root / f"{operation}.zip"
    columns = root / f"{operation}.columns.response"
    output = root / f"{operation}.jeju.jsonl"
    manifest = root / f"{operation}.jeju.json"
    metadata = json.loads(source.read_bytes())
    column_data = columns.read_bytes()
    if output.exists() and manifest.exists():
        prior = json.loads(manifest.read_bytes())
        if (prior["source"] == metadata and prior["columns_sha256"] == digest(column_data)
                and digest_file(output) == prior["extract_sha256"]):
            return prior
    if archive.stat().st_size != metadata["size"] or digest_file(archive) != metadata["sha256"]:
        raise ValueError(f"{operation}: archive SHA-256 or size mismatch")
    fields = sorted((int(col.findtext("colSn")), col.findtext("colLogicNm"))
                    for col in ElementTree.fromstring(column_data))
    if [number for number, _ in fields] != list(range(1, len(fields) + 1)):
        raise ValueError(f"{operation}: invalid official column sequence")
    columns_by_pos = {number - 1: COLUMNS[name] for number, name in fields if name in COLUMNS}
    region = next(pos for pos, field in columns_by_pos.items() if field == "sigunguCd")
    assert set(FIELDS) <= set(columns_by_pos.values())
    matching = 0
    issues = []
    checksum = hashlib.sha256()
    with ZipFile(archive) as zipped, output.with_suffix(".tmp").open("wb") as target:
        member, = zipped.namelist()
        with zipped.open(member) as rows:
            for number, raw in enumerate(rows, 1):
                if b"|50110|" not in raw:
                    continue
                cells = raw.split(b"|", region + 1)
                if len(cells) <= region or cells[region] != b"50110":
                    if JEJU_ADDRESS in raw:
                        issues.append(number)
                    continue
                cols = raw.rstrip(b"\r\n").split(b"|")
                if len(cols) != len(fields):
                    issues.append(number)
                    continue
                record = {}
                for pos, field in columns_by_pos.items():
                    value = cols[pos].decode("utf-8").strip()
                    record[field] = int(value) if field in NUMERIC and value.isdecimal() else value
                if not PARCEL.fullmatch(parcel_key(record)):
                    issues.append(number)
                    continue
                payload = (json.dumps([number, record], ensure_ascii=False, separators=(",", ":")) + "\n").encode()
                target.write(payload)
                checksum.update(payload)
                matching += 1
    output.with_suffix(".tmp").replace(output)
    fact = dict(source=metadata, archive=archive.name, member=member, columns=columns.name,
                columns_sha256=digest(column_data), archive_physical_lines=number,
                local_records=matching, malformed_local_lines=issues, extract=output.name,
                extract_sha256=checksum.hexdigest())
    write_json(manifest, fact)
    print(f"{operation}: {matching:,} Jeju City rows; {len(issues)} local row format flags", flush=True)
    return fact


def digest_file(path):
    result = hashlib.sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def read_operation(root, operation, wanted=None):
    manifest = extract(root, operation)
    result = defaultdict(list)
    with (root / manifest["extract"]).open("rb") as file:
        for line in file:
            # Every JSON record preserves the five parcel fields on extraction.
            _, row = json.loads(line)
            key = parcel_key(row)
            if wanted is None or key in wanted:
                result[key].append(row)
    return result, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bulk", type=Path)
    parser.add_argument("--operations", nargs="+", choices=tuple(OPS), default=list(OPS))
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=len(args.operations)) as pool:
        list(pool.map(lambda op: extract(args.bulk, op), args.operations))


if __name__ == "__main__":
    main()
