"""Produce a blinded review packet and a separate evaluation key from a frozen run."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import random


def sample(rows, size, rng):
    if size > len(rows):
        raise ValueError(f'Requested {size} observations from {len(rows)}')
    groups = defaultdict(list)
    for row in rows:
        groups[row['reason'], row.get('official_id')].append(row)
    # Systematic equal-probability sampling over randomized path/complex blocks.
    # Even a small stratum has a chance to contribute an observation.
    keys = list(groups)
    rng.shuffle(keys)
    ordered = []
    for key in keys:
        rng.shuffle(groups[key])
        ordered.extend(groups[key])
    offset = rng.randrange(len(rows))
    return [ordered[(index * len(rows) + offset) // size] for index in range(size)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('decisions', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--seed', type=int, default=20261203)
    args = parser.parse_args()
    rows = json.loads(args.decisions.read_text())
    rng = random.Random(args.seed)
    selected = sample([r for r in rows if r['status']=='MATCHED'],300,rng)
    selected += sample([r for r in rows if r['status']!='MATCHED'],60,rng)
    rng.shuffle(selected)
    fields = ('offer_id','observation_payload_id','detail_payload_id','raw_title',
              'building','address_keys','exclusive_area_m2')
    packet = [{**{k:r.get(k) for k in fields}, 'reviewed_official_id':None,
               'review_evidence':None} for r in selected]
    key = [{k:r.get(k) for k in ('observation_payload_id','status','official_id','reason')} for r in selected]
    args.out.mkdir(parents=True, exist_ok=False)
    for name, content in [('reviewer',packet),('evaluator_only',key)]:
        (args.out/f'{name}.json').write_text(json.dumps(content,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
