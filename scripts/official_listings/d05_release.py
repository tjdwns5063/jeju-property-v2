"""Evaluate frozen, previously unapproved AI links against archived MOLIT transaction evidence."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import unicodedata

from collectors.kcr_parsers import parse_listing_match_fields
from scripts.official_listings.d05_score import digest, index, read, save, upper_error_count


ROOT = Path(__file__).resolve().parents[2]
MOLIT = ROOT / 'artifacts/complex-r5-20261122/molit-holdout-source.json'
LOT = re.compile(r'(?:제주도|제주특별자치도)\s+제주시\s+(?:[가-힣]+[읍면]\s+)?([가-힣0-9]+[동리])\s+(\d+(?:-\d+)?)')
ROAD = re.compile(r'((?:[가-힣0-9·.]+)(?:로|길))\s+(\d+)(?:-(\d+))?')


def lot_key(address):
    found = LOT.fullmatch(' '.join((address or '').split()))
    return found.groups() if found else None


def road_key(address):
    found = ROAD.search(address or '')
    return (found[1], int(found[2]), int(found[3] or 0)) if found else None


def literal_name(name):
    return ''.join(unicodedata.normalize('NFKC', name or '').casefold().split())


class TransactionReferences:
    """Construct an ID reference without inspecting the AI candidate or production links."""
    def __init__(self, transactions, catalog, day):
        self.lots = defaultdict(set)
        self.roads = defaultdict(set)
        self.names = defaultdict(set)
        self.refs = defaultdict(dict)
        for r in transactions:
            seq = r['apt_seq']
            if not seq.startswith('50110-') or r['contract_date'] > day:
                continue
            # Multiple addresses (including mountain lots) make the sequence ambiguous.
            key = (r['land_cd'], r['umd_nm'], r['jibun'])
            road = (r['road_nm'], int(r['road_main'] or 0), int(r['road_sub'] or 0))
            self.lots[key].add(seq)
            self.roads[seq].add((key, road))
            self.names[seq].add(literal_name(r['apt_name']))
            name = literal_name(r['apt_name'])
            locator = (r['snapshot_id'], r['item_ordinal'])
            if name not in self.refs[seq] or locator < self.refs[seq][name]:
                self.refs[seq][name] = locator
        self.register = defaultdict(list)
        for c in catalog['complexes']:
            self.register[lot_key(c['address'])].append(c)

    def resolve(self, detail):
        fields = parse_listing_match_fields(detail) if detail else {}
        keys = {lot_key(v) for k in ('소재지', '지번주소') for v in fields.get(k, [])}
        if len(keys) != 1 or None in keys:
            return None, 'NO_UNIQUE_AD_PARCEL', None
        lot = keys.pop()
        seqs = self.lots.get(('1', *lot), set())
        if len(seqs) != 1:
            return None, 'NO_UNIQUE_TRANSACTION_COMPLEX', None
        seq = next(iter(seqs))
        records = self.register[lot]
        addresses = self.roads[seq]
        if len(records) != 1 or len(addresses) != 1:
            return None, 'AMBIGUOUS_REGISTER_OR_TRANSACTION_ADDRESS', None
        c = records[0]
        _, road = next(iter(addresses))
        if not road[0] or not road[1] or road_key(c['road_address']) != road:
            return None, 'ROAD_UNCONFIRMED', None
        matched_names = self.names[seq].intersection(literal_name(n) for n in c['aliases'] if n)
        if not matched_names:
            return None, 'REGISTER_NAME_UNCONFIRMED', None
        snapshot, ordinal = min(self.refs[seq][name] for name in matched_names)
        return c['official_id'], 'PUBLIC_REFERENCE', dict(apt_seq=seq, snapshot_id=snapshot, item_ordinal=ordinal,
                                                          register_row=c['row'])


def publish_candidate(row):
    return (row['complex_review_status'] == 'VERIFIED' and row['independent_official_id']
            and row['evidence_strength'] == 'STRONG' and not row['requires_human_review']
            and not any('CONFLICT' in code or code == 'EXTERNAL_UNAVAILABLE' for code in row['evidence_codes']))


def compatible_asking_area(ai, key):
    # A new link can immediately make this sale visible in official asking prices.
    if key['trade_type'] != '매매' or key['effective_area_status'] != 'VERIFIED':
        return True
    return (ai['analysis_eligibility'] == 'VERIFIED' and ai['exclusive_review_status'] == 'VERIFIED'
            and ai['observed_exclusive_area_m2'] is not None and key['observed_exclusive_area_m2'] is not None
            and Decimal(str(ai['observed_exclusive_area_m2'])) == Decimal(str(key['observed_exclusive_area_m2'])))


def release_bound(population, draws, candidates, matches):
    """Simultaneously bound the adverse count above and the eligible count below in an SRS frame."""
    # Bonferroni: two one-sided 97.5% hypergeometric bounds give joint coverage >=95%.
    if not candidates:
        return 1.0
    bad_upper = upper_error_count(population, draws, candidates - matches, alpha=.025)
    eligible_lower = population - upper_error_count(population, draws, draws - candidates, alpha=.025)
    return min(1., bad_upper / eligible_lower) if eligible_lower else 1.


def evaluate(folder, molit_path):
    frozen = read(folder/'ai_freeze.json')
    manifest = read(folder/'manifest.json')
    for name, key in [('ai_results.json','ai_results_sha256'), ('blind/packet.json','packet_sha256'),
                      ('blind/catalog.json','catalog_sha256'), ('sources.json','sources_sha256')]:
        if digest(folder/name) != frozen[key]:
            raise ValueError(f'changed blind input or answer: {name}')
    for name, expected in manifest['sha256'].items():
        if digest(folder/name) != expected:
            raise ValueError(f'changed evaluation input: {name}')
    ai = index(read(folder/'ai_results.json'))
    packet = index(read(folder/'blind/packet.json'))
    system = index(read(folder/'evaluator_only.json'))
    if not set(ai) == set(packet) == set(system):
        raise ValueError('sample mismatch')
    ref = TransactionReferences(read(molit_path), read(folder/'blind/catalog.json'), str(manifest['day']))
    counts = Counter()
    rows = []
    for sid, row in ai.items():
        expected, reason, source = ref.resolve(packet[sid]['detail_html'])
        verdict = 'UNRESOLVED'
        if expected and row['complex_review_status'] == 'VERIFIED':
            verdict = 'MATCH' if row['independent_official_id'] == expected else 'MISMATCH'
        key = system[sid]
        candidate = (not key['mapping_approved'] and key['mapping_path'] == 'NO_OFFICIAL_LINK'
                     and bool(publish_candidate(row)) and compatible_asking_area(row, key))
        counts[verdict] += 1
        rows.append(dict(sample_id=sid, reference_id=expected, reference_status=reason,
                         source=source, result=verdict, new_link_candidate=candidate))
    frame = [r for r in system.values() if not r['mapping_approved']]
    sizes = {r['population_size'] for r in frame}
    if len(sizes) != 1:
        raise ValueError('inconsistent unapproved sampling frame')
    if not frame or any(r['inclusion_probability'] != len(frame) / r['population_size'] for r in frame):
        raise ValueError('evaluation requires an equal-probability sample of previously unapproved observations')
    candidates = [r for r in rows if r['new_link_candidate']]
    results = Counter(r['result'] for r in candidates)
    population = sizes.pop()
    limit = release_bound(population, len(frame), len(candidates), results['MATCH'])
    if any(ai[s]['reviewer_type'] != 'AI' or ai[s]['observation_payload_id'] != packet[s]['observation_payload_id']
           or ai[s]['detail_payload_id'] != packet[s]['detail_payload_id']
           or system[s]['list_payload_id'] != packet[s]['observation_payload_id'] for s in ai):
        raise ValueError('frozen observation mismatch')
    unpublished = {r['sample_id'] for r in frame}
    unresolved_stratum = Counter(r['result'] for r in rows if r['sample_id'] in unpublished)
    return dict(unapproved_crosscheck={k:unresolved_stratum[k] for k in ('MATCH','MISMATCH','UNRESOLVED')},
                run_id=manifest['run_id'], ai_sha256=frozen['ai_results_sha256'], molit_sha256=digest(molit_path),
                unit='one observation in the frozen collection run', all_crosscheck=dict(counts),
                unapproved_population=population, unapproved_sample=len(frame), candidates=len(candidates),
                new_link_crosscheck={k:results[k] for k in ('MATCH','MISMATCH','UNRESOLVED')},
                public_reference_error_upper_95=limit, target=.01, passes_public_reference_gate=limit < .01,
                rows=rows)


def publish(folder, result, day):
    """Publish corroborated new links for this run only, preserving existing decisions."""
    if not result['passes_public_reference_gate']:
        return 0
    import psycopg
    from psycopg.rows import dict_row
    from scripts.official_listings.apply_official_listing_review import import_reviews

    manifest = read(folder/'manifest.json')
    if manifest['day'] != day:
        raise ValueError('frozen collection day mismatch')
    keys = index(read(folder/'evaluator_only.json'))
    catalog_hash = manifest['policy_inputs']['public-15106861.download']
    run = result['run_id']
    with psycopg.connect(host=os.getenv('PGHOST','127.0.0.1'), port=os.getenv('PGPORT','5433'),
                         dbname=os.getenv('PGDATABASE','jeju_property_v2'), user=os.getenv('PGUSER','jeju_v2'),
                         row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('v2.official_listing_mapping.import'))")
        reviewed = conn.execute("""
            SELECT 1 FROM v2.official_daily_runs d JOIN v2.official_daily_review j USING(run_id)
            WHERE d.day=%s AND d.run_id=%s AND j.policy=%s AND j.inputs->>'public-15106861.download'=%s
        """, (day, run, manifest['policy'], catalog_hash)).fetchone()
        if not reviewed:
            raise ValueError('collection run, source or policy changed after freeze')
        batch = []
        for row in result['rows']:
            if not row['new_link_candidate'] or row['result'] != 'MATCH':
                continue
            key = keys[row['sample_id']]
            if key['mapping_path'] != 'NO_OFFICIAL_LINK':
                continue
            # A later decision, a register conflict or a source crosswalk takes precedence.
            allowed = conn.execute("""
                SELECT 1 FROM v2.listing_observation o
                WHERE o.run_id=%s AND o.listing_id=%s AND o.raw_payload_id=%s
                  AND NOT EXISTS (SELECT FROM v2.official_listing_mapping m WHERE m.listing_id=o.listing_id
                      AND (m.run_id=o.run_id OR m.decision<>'LINKED' OR m.official_id<>%s))
                  AND NOT EXISTS (SELECT FROM v2.official_register_conflict h
                      WHERE (h.run_id,h.observation_payload_id)=(o.run_id,o.raw_payload_id))
                  AND NOT EXISTS (SELECT FROM v2.complex c JOIN v2.complex_mapping m ON c.id=m.complex_id
                      WHERE c.primary_kcr_apt_idx=o.source_complex_id AND m.provider='REB'
                      AND m.match_status='CONFIRMED' AND m.valid_to IS NULL)
            """, (run,key['listing_id'],key['list_payload_id'],row['reference_id'])).fetchone()
            if allowed:
                evidence = json.dumps(dict(ai_sha256=result['ai_sha256'], molit_sha256=result['molit_sha256'],
                                           public_reference=row['source']), ensure_ascii=False)
                batch.append((key['source_offer_id'], key['list_payload_id'], row['reference_id'], 'LINKED', None, evidence))
        return import_reviews(conn, (run,'d05-ai-molit-v1',catalog_hash,batch), automatic=True) if batch else 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder', type=Path, nargs='?', default=ROOT/'artifacts/d05-ai')
    p.add_argument('--molit', type=Path, default=MOLIT)
    p.add_argument('--publish-for-day', help='Apply qualified links to this collection day')
    args = p.parse_args()
    result = evaluate(args.folder, args.molit)
    if args.publish_for_day:
        result['published_links'] = publish(args.folder, result, args.publish_for_day)
    else:
        save(args.folder/'release_evaluation.json', result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
