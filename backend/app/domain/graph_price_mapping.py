"""Read the price scope approved for this graph release."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path


def trade_signature(row):
    fields = ("apt_name", "umd_cd", "land_cd", "jibun", "build_year",
              "exclu_use_ar", "road_nm", "main", "sub", "dong")
    values = [str(row[field]) if row[field] is not None else "" for field in fields]
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


@lru_cache(maxsize=1)
def graph_price_mapping():
    path = Path(__file__).resolve().parents[1] / "data" / "graph_price_mapping.json"
    with path.open(encoding="utf-8") as source:
        release = json.load(source)
    return release["version"], {
        kcr: {sequence: frozenset(signatures) for sequence, signatures in mapping.items()}
        for kcr, mapping in release["mappings"].items()
    }
