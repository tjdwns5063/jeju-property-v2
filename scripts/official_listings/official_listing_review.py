"""Package a review queue with its public catalog for offline use."""
import json
from pathlib import Path


TEMPLATE = Path(__file__).with_name("official_listing_review.html")


def automatic_evidence(row, inputs):
    candidate = next(c for c in row["candidates"] if c["official_id"] == row["official_id"])
    return json.dumps(dict(reason=row["reason"], title_id=candidate.get("title_id"),
                           register_areas=candidate.get("matched_areas", []), inputs=inputs),
                      ensure_ascii=False, sort_keys=True)


def write_review(directory, decisions, summary, basic_rows):
    catalog = []
    for _, row in basic_rows:
        official_id = row["단지고유번호"]
        if not official_id.startswith("50110"):
            continue
        names = [row[key] for key in ("단지명_공시가격", "단지명_건축물대장", "단지명_도로명주소") if row[key]]
        catalog.append(dict(official_id=official_id, name=next(iter(names), row["주소"]),
                            address=row["주소"], road_address=row["도로명주소"], housing_type=row["단지종류"],
                            aliases=sorted(set(names))))
    packet = dict(format="jeju-official-catalog-v1",
                  source_sha256=summary["input_sha256"]["public-15106861.download"],
                  items=sorted(catalog, key=lambda row: row["official_id"]))
    (directory / "catalog.json").write_text(
        json.dumps(packet, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    queue = [row for row in decisions if row["status"] != "MATCHED"]
    queue.sort(key=lambda row: (not row["address_keys"], row["reason"], row["offer_id"]))
    data = dict(run_id=summary["run_id"], day=summary["day"], policy=summary["policy"],
                source_sha256=packet["source_sha256"], catalog=packet["items"], queue=queue)
    automatic = dict(format="jeju-official-auto-v1", run_id=data["run_id"], policy=data["policy"],
                     source_sha256=data["source_sha256"], items=[
                         dict(offer_id=row["offer_id"], observation_payload_id=row["observation_payload_id"],
                              official_id=row["official_id"], decision="LINKED", evidence=automatic_evidence(row, summary["input_sha256"]))
                         for row in decisions if row["status"] == "MATCHED" and row["observation_payload_id"]
                     ])
    (directory / "automatic.json").write_text(
        json.dumps(automatic, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = TEMPLATE.read_text(encoding="utf-8").replace("__REVIEW_DATA__", encoded, 1)
    (directory / "review.html").write_text(page, encoding="utf-8")
