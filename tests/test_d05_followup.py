import json
import sys
from datetime import datetime

import pytest

from scripts.official_listings.d05_followup import answers, freeze, resolve, verdict

WHEN = datetime.fromisoformat("2026-11-22T10:00:00+09:00")


def example():
    item = {
        "title": "스위첸 101동",
        "day": "2026-11-30",
        "observed_at": "2026-11-30T10:00:00+09:00",
        "area": 84.52,
        "source": None,
        "fields": {
            "소재지": ["제주도 제주시 아라일동 6088"],
            "해당동": ["101동"],
            "전용면적": ["84.52 m2"],
        },
    }
    lots = {"제주시 아라일동 6088": [{"official_id": "A", "buildings": ["101동"]}]}
    reg = {
        "label": "P",
        "buildings": [
            {
                "title_pk": 1,
                "dong": "101동",
                "parcel": "P",
                "kind": "주건축물",
                "recap_link_ok": True,
                "approval": "20121227",
            }
        ],
        "units": [
            {
                "title_pk": 1,
                "parent_ok": True,
                "title_dong_equal": True,
                "area_positive": True,
                "area_label_conflict": False,
                "area_uses": ["아파트"],
                "area_m2": "84.5242",
            }
        ],
    }
    return item, lots, {"A": reg}


def test_alias_missing_source_and_shared_lot():
    item, lots, regs = example()
    assert resolve(item, lots, regs, WHEN)[0] == "A"
    records = next(iter(lots.values()))
    records.append({"official_id": "B", "buildings": ["201동"]})
    assert resolve(item, lots, regs, WHEN)[0] == "A"
    records[1]["buildings"].append("101동")
    assert resolve(item, lots, regs, WHEN)[0] is None


def test_conflicts_unknown_and_time():
    item, lots, regs = example()
    assert resolve(item, lots, {}, WHEN)[0] is None
    assert resolve(item, lots, regs, WHEN.replace(year=2027))[0] is None
    item["title"] = "스위첸 102동"
    assert resolve(item, lots, regs, WHEN)[0] is None
    item["title"] = "아라스위첸"
    item["area"] = 84.22
    assert resolve(item, lots, regs, WHEN)[0] is None
    item["fields"]["전용면적"] = ["84.22 m2"]
    assert resolve(item, lots, regs, WHEN)[1] == "NO_UNIT_AREA_MATCH"
    assert verdict(None, "A") == "UNRESOLVED"
    assert verdict("B", "A") == "MISMATCH"


def test_freeze_replay_and_reviewer(tmp_path):
    packet = [{"pid": 2}]
    path = tmp_path / "blind.json"
    freeze(path, packet)
    freeze(path, packet)
    with pytest.raises(FileExistsError):
        freeze(path, [])
    result = answers(tmp_path, packet, [sys.executable, "-c", "print('{\"2\":null}')"])
    assert result == answers(tmp_path, packet, None) == {"2": None}
    assert json.loads(path.read_text()) == packet


def test_repeated_offer_and_frozen_ai_are_excluded():
    from scripts.official_listings.d05_followup import new_packet

    rows = [{"offer": str(i), "pid": i, "eligible": True} for i in range(3)]
    assert new_packet(rows, rows, {"0"}, {1}) == rows[2:]
    with pytest.raises(ValueError):
        new_packet(rows * 2, rows * 2, set(), {})
