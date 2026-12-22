"""Replay one source number over ordered, comparable completed runs."""

from decimal import Decimal
import re

from .ad_changes import _price, _percent


def evidence(fields):
    """Only compare unambiguous lot addresses and building labels."""
    buildings = set()
    lots = set()
    for value in fields.get("해당동", []):
        match = re.fullmatch(
            r"제?\s*([0-9]+|[A-Za-z]|[가나다라마바])\s*동?", value.strip()
        )
        if match:
            buildings.add(match[1].upper().lstrip("0") or "0")
    for value in fields.get("지번주소", []) + fields.get("소재지", []):
        match = re.search(
            r"(?:^|\s)((?:[가-힣]+[읍면]\s+)?[가-힣0-9]+[동리])\s+(산?\d+(?:-\d+)?)\s*$",
            value,
        )
        if match:
            lots.add("".join(match.groups()))
    return (
        next(iter(buildings)) if len(buildings) == 1 else None,
        next(iter(lots)) if len(lots) == 1 else None,
    )


def conflicts(known, row):
    reasons = [
        k
        for k in ("source_complex_id", "trade_type", "building", "lot")
        if known.get(k) and row.get(k) and known[k] != row[k]
    ]
    a, b = known.get("exclusive_area_m2"), row.get("exclusive_area_m2")
    if a and b and abs(a - b) > Decimal("0.01"):
        reasons.append("exclusive_area_m2")
    if (
        known.get("official_id")
        and row.get("official_id")
        and known["official_id"] != row["official_id"]
    ):
        changed_policy = (
            known.get("policy_version")
            and row.get("policy_version")
            and known["policy_version"] != row["policy_version"]
        )
        reasons.append("mapping_revision" if changed_policy else "official_id")
    return reasons


def replay(runs, observations, *, expand=True):
    """Sparse replay emits only the first UNSEEN of each gap for aggregates."""
    timeline, episodes, known = [], [], {}
    first = previous = low = high = last = last_change = None
    initial_price = None
    count = changes = segment = 0
    for index, run in enumerate(runs):
        day = run["day"]
        row = observations.get(run["run_id"])
        if row is None:
            if last is not None and (expand or index == last + 1):
                timeline.append(
                    dict(
                        day=day,
                        run_id=run["run_id"],
                        events=["UNSEEN"],
                        price_krw=None,
                        missed=index - last,
                        segment=segment,
                        last_official_id=observations[runs[last]["run_id"]].get(
                            "official_id"
                        ),
                        last_change=last_change,
                        last_payload_id=observations[runs[last]["run_id"]][
                            "raw_payload_id"
                        ],
                    )
                )
            continue
        gap = index - last - 1 if last is not None else 0
        reasons = conflicts(known, row)
        events = []
        if last is None:
            events.append("NEW")
        elif gap:
            events.append("REAPPEARED")
        if reasons:
            segment += 1
            known = {}
            first = previous = low = high = last_change = None
            changes = count = 0
        if last is None or gap or reasons:
            initial_price = _price(row) if count == 0 else initial_price
            episodes.append(dict(start=day, count=0, segment=segment))
        episode = episodes[-1]
        episode.update(end=day, count=episode["count"] + 1)
        for key in (
            "source_complex_id",
            "trade_type",
            "building",
            "lot",
            "exclusive_area_m2",
            "official_id",
        ):
            if row.get(key):
                known.setdefault(key, row[key])
        if row.get("official_id"):
            known["policy_version"] = row.get("policy_version")
        price = _price(row)
        delta = cumulative = None
        if price:
            first = first or price
            low, high = min(low or price, price), max(high or price, price)
            cumulative = price - first
            if previous:
                delta = price - previous
                events.append(
                    "PRICE_DOWN" if delta < 0 else "PRICE_UP" if delta else "UNCHANGED"
                )
                if delta:
                    changes += 1
                    last_change = dict(
                        day=day, delta_krw=delta, change_pct=_percent(delta, previous)
                    )
        count += 1
        item = dict(
            row,
            day=day,
            events=events,
            segment=segment,
            conflicts=reasons,
            link_status="HELD" if reasons else "SOURCE_NUMBER_ONLY",
            missed=gap,
            missing_since=runs[last + 1]["day"] if gap else None,
            missing_until=runs[index - 1]["day"] if gap else None,
            price_krw=price,
            first_krw=first,
            previous_krw=previous,
            initial_observation_krw=initial_price,
            min_krw=low,
            max_krw=high,
            delta_krw=delta,
            change_pct=_percent(delta, previous) if delta is not None else None,
            cumulative_krw=cumulative,
            cumulative_pct=_percent(cumulative, first) if price else None,
            change_count=changes,
            last_change=last_change,
            observation_count=count,
            consecutive=episode["count"],
            exposure_start=episode["start"],
        )
        for private in ("lot", "price_amount_krw"):
            item.pop(private, None)
        timeline.append(item)
        previous = price or previous
        last = index
    if last is None:
        return None
    missed = len(runs) - 1 - last
    return dict(
        first_day=timeline[0]["day"],
        last_day=runs[last]["day"],
        registered_at=None,
        left_censored=timeline[0]["day"] == runs[0]["day"],
        missed=missed,
        consecutive=0 if missed else episodes[-1]["count"],
        exposure_start=None if missed else episodes[-1]["start"],
        observations=len(observations),
        episodes=episodes,
        timeline=timeline,
    )
