"""Freeze one complete native run and sealed evaluation key using a read-only snapshot."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / 'artifacts/complex-boundary-20261122/raw'
PRICES = ROOT / 'artifacts/complex-r5-20261122/price-holdout-source.json'
BASIC = 'public-15106861.download'
BUILDINGS = 'public-15106866.download'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf8')


def csv_rows(path):
    with path.open(encoding='cp949', newline='') as source:
        for line, row in enumerate(csv.DictReader(source), 2):
            yield line, {k: v.strip() for k, v in row.items()}


def catalog():
    complexes = []
    by_id = {}
    for line, row in csv_rows(RAW / BASIC):
        oid = row['단지고유번호']
        if not oid.startswith('50110'):
            continue
        names = list(dict.fromkeys(row[k] for k in ('단지명_공시가격','단지명_건축물대장','단지명_도로명주소') if row[k]))
        item = dict(official_id=oid, row=line, name=next(iter(names), ''), aliases=names,
                    parcel_id=row['필지고유번호'], address=row['주소'], road_address=row['도로명주소'],
                    housing_type=row['단지종류'], buildings=[], building_rows=[])
        complexes.append(item)
        by_id.setdefault(oid, []).append(item)
    for line, row in csv_rows(RAW / BUILDINGS):
        for item in by_id.get(row['단지고유번호'], []):
            item['building_rows'].append(dict(row=line, **row))
            item['buildings'].extend(row[k] for k in ('동명_공시가격','동명_건축물대장','동명_도로명주소') if row[k])
    for item in complexes:
        item['buildings'] = sorted(set(item['buildings']))
    prices = json.loads(PRICES.read_bytes())
    rosters = [dict(parcel=parcel, **unit) for parcel, units in prices['parcels'].items() for unit in units]
    assert len(rosters) == prices['city_row_count']
    sources = [dict(file=f, sha256=digest(RAW/f), url=f'https://www.data.go.kr/data/{i}/fileData.do',
                    captured_on='2026-11-22', reference_date=None, role=role) for f,i,role in
               [(BASIC,'15106861','REB complex register'),(BUILDINGS,'15106866','REB building names')]]
    sources.append(dict(file=PRICES.name, sha256=digest(PRICES), url=prices['source'],
                        reference_date=prices['date'], role='published exclusive area in square metres',
                        nationwide_csv_sha256=prices['nationwide_csv_sha256'], rows=len(rosters),
                        scope='All retained 50110 rows with usable parcel codes in the nationwide published file.'))
    return dict(sources=sources, complexes=complexes, price_rosters=rosters)


SQL = """
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL timezone='UTC';
WITH target AS MATERIALIZED (
 SELECT d.day,r.* FROM v2.official_daily_runs d JOIN v2.crawl_run r ON r.id=d.run_id
 WHERE r.legacy_batch_id IS NULL AND r.is_scope_complete AND r.error_count=0
 AND r.scope_json->'duplicate_audit'->>'conflicting_offer_count'='0' @RUN_FILTER@
 ORDER BY d.day DESC LIMIT 1
), crosswalk AS (
 SELECT c.primary_kcr_apt_idx, min(m.identifier_value) oid
 FROM v2.complex c JOIN v2.complex_mapping m ON m.complex_id=c.id
 WHERE m.provider='REB' AND m.identifier_type='REB_COMPLEX_ID' AND m.scope_key='NATIONAL_REB'
 AND m.match_status='CONFIRMED' AND m.valid_to IS NULL GROUP BY 1 HAVING count(*)=1
), policy AS MATERIALIZED (
 SELECT (e->>'observation_payload_id')::bigint pid,e FROM target t JOIN v2.official_daily_review j ON j.run_id=t.id
 CROSS JOIN LATERAL jsonb_array_elements(j.decisions) e
), frame AS MATERIALIZED (
 SELECT o.raw_payload_id AS list_payload_id, o.listing_id, l.source_offer_id, o.observed_at,
 o.exclusive_area_m2 AS observed_exclusive_area_m2,o.effective_area_status,o.area_basis,o.trade_type,
 o.area_detail_payload_id,o.price_amount_krw,o.price_parse_status,o.price_provenance,
 (p.e->>'detail_payload_id')::bigint detail_payload_id,p.e->>'reason' matcher_reason,p.e->>'outcome' matcher_outcome,
 p.e->'candidates' candidates, m.policy_version,
 CASE WHEN m.decision='LINKED' THEN m.official_id WHEN m.decision IS NULL AND h.official_id IS NULL THEN x.oid END official_id,
 CASE WHEN m.decision IS NOT NULL THEN m.method||'_'||m.decision WHEN h.official_id IS NOT NULL THEN 'REGISTER_CONFLICT'
 WHEN x.oid IS NOT NULL THEN 'CONFIRMED_CROSSWALK' ELSE 'NO_OFFICIAL_LINK' END mapping_path
 FROM target t JOIN v2.listing_price_area o ON o.run_id=t.id JOIN v2.listing l ON l.id=o.listing_id
 JOIN policy p ON p.pid=o.raw_payload_id
 LEFT JOIN v2.official_listing_mapping m ON (m.run_id,m.listing_id,m.observation_payload_id)=(o.run_id,o.listing_id,o.raw_payload_id)
 LEFT JOIN crosswalk x ON x.primary_kcr_apt_idx=o.source_complex_id
 LEFT JOIN v2.official_register_conflict h ON (h.run_id,h.observation_payload_id,h.official_id)=(o.run_id,o.raw_payload_id,x.oid)
), ranked AS (
 SELECT f.*,row_number() OVER(PARTITION BY official_id IS NOT NULL ORDER BY md5('@SEED@/sample/'||list_payload_id),list_payload_id) rn,
 count(*) OVER(PARTITION BY official_id IS NOT NULL) population_size FROM frame f
), sampled AS MATERIALIZED (
 SELECT * FROM ranked WHERE rn<=CASE WHEN official_id IS NOT NULL THEN 300 ELSE @UNAPPROVED@ END
), packet AS (
 SELECT s.*,lp.raw_json->>'raw_html' list_html,lp.source_uri list_url,lp.sha256 list_payload_sha256,
 dp.raw_body detail_html,dp.source_uri detail_url,dp.fetched_at detail_fetched_at,dp.sha256 detail_payload_sha256,
 ap.raw_body area_detail_html,ap.source_uri area_detail_url,ap.fetched_at area_detail_fetched_at,ap.sha256 area_detail_sha256,
 COALESCE(s.official_id IS NOT NULL AND s.effective_area_status='VERIFIED' AND s.observed_exclusive_area_m2>0 AND
 s.trade_type='매매' AND s.price_amount_krw>0 AND s.price_parse_status='PARSED' AND s.price_provenance='SOURCE_PARSED',false) analysis_included
 FROM sampled s JOIN v2.source_payload lp ON lp.id=s.list_payload_id
 LEFT JOIN v2.source_payload dp ON dp.id=s.detail_payload_id AND dp.fetched_at<=s.observed_at AND dp.stored_at<=s.observed_at
 LEFT JOIN v2.source_payload ap ON ap.id=s.area_detail_payload_id AND ap.id IS DISTINCT FROM dp.id AND ap.fetched_at<=s.observed_at AND ap.stored_at<=s.observed_at
), checked AS (
 SELECT p.source_offer_id,p.analysis_included,a.official_id AS actual_id,
        (p.analysis_included IS DISTINCT FROM (a.official_id IS NOT NULL)) OR
        (p.analysis_included AND (a.official_id,a.exclusive_area_m2) IS DISTINCT FROM
                                 (p.official_id,p.observed_exclusive_area_m2)) AS mismatch
 FROM packet p CROSS JOIN target t LEFT JOIN v2.official_asking_source a
 ON a.day=t.day AND a.source_offer_id=p.source_offer_id
), cells AS (SELECT mapping_path,official_id,count(*) population,count(*) FILTER (WHERE rn<=CASE WHEN official_id IS NOT NULL THEN 300 ELSE @UNAPPROVED@ END) sampled FROM ranked GROUP BY 1,2)
SELECT jsonb_build_object('run_id',t.id,'day',t.day,'finished_at',t.finished_at,'parser_version',t.parser_version,
 'expected_scope_count',t.expected_scope_count,'completed_scope_count',t.completed_scope_count,'error_count',t.error_count,
 'duplicate_audit',t.scope_json->'duplicate_audit','imported_row_count',t.imported_row_count,'policy',j.policy,
 'policy_at',j.created_at,'policy_inputs',j.inputs,'policy_count',jsonb_array_length(j.decisions),
 'frame_count',(SELECT count(*) FROM frame),
 'asking_source_check',(SELECT jsonb_build_object('compared',count(*),'included',count(actual_id),'mismatch',count(*) FILTER(WHERE mismatch)) FROM checked),'cells',(SELECT jsonb_agg(to_jsonb(c) ORDER BY mapping_path,official_id) FROM cells c)) AS row FROM target t JOIN v2.official_daily_review j ON j.run_id=t.id
UNION ALL SELECT to_jsonb(p) FROM (SELECT * FROM packet ORDER BY md5('@SEED@/display/'||list_payload_id),list_payload_id) p;
COMMIT;
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', type=int)
    parser.add_argument('--unapproved-size', type=int, default=60)
    parser.add_argument('--seed', type=int, default=20261205)
    parser.add_argument('--out', type=Path, default=ROOT/'artifacts/d05-ai')
    args = parser.parse_args()
    if args.unapproved_size < 1:
        parser.error('--unapproved-size must be positive')
    out = args.out
    blind = out/'blind'
    targets = [blind/'catalog.json', blind/'packet.json',out/'evaluator_only.json',out/'manifest.json']
    if any(p.exists() for p in targets):
        raise FileExistsError('Choose a fresh output directory to preserve the frozen evidence.')
    query = SQL.replace('@UNAPPROVED@', str(args.unapproved_size)).replace('@SEED@', str(args.seed)).replace('@RUN_FILTER@', f'AND r.id={args.run_id}' if args.run_id else '')
    command = ['docker','exec','jeju-property-v2-db-1','psql','-X','-U','jeju_v2','-d','jeju_property_v2','-Atq','-v','ON_ERROR_STOP=1','-c',query]
    result = subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout
    manifest, *rows = [json.loads(line) for line in result.split(b'\n') if line]
    if manifest['frame_count'] != manifest['imported_row_count'] or manifest['frame_count'] != manifest['policy_count']:
        raise ValueError('Incomplete frame or policy snapshot')
    assert len({r['list_payload_id'] for r in rows}) == len({r['listing_id'] for r in rows}) == len(rows)
    n_unapproved = min(args.unapproved_size, sum(c['population'] for c in manifest['cells'] if c['official_id'] is None))
    assert len(rows) == 300 + n_unapproved
    assert sum(bool(r['official_id']) for r in rows) == 300
    if manifest['asking_source_check']['compared'] != len(rows) or manifest['asking_source_check']['mismatch']:
        raise ValueError('Official asking source disagrees with the frozen sample')
    packet, keys = [], []
    for number, row in enumerate(rows,1):
        case_id = f'D05-{number:03}'
        approved = row['official_id'] is not None
        blind_row = {k:row[k] for k in ('list_payload_id','list_html','list_url','observed_at','detail_payload_id','detail_html','detail_url','detail_fetched_at','list_payload_sha256','detail_payload_sha256')}
        if not blind_row['list_html'] or row['detail_payload_id'] is not None and not row['detail_html']:
            raise ValueError(f'Missing expected evidence for {case_id}')
        if row['area_detail_payload_id'] and row['area_detail_payload_id'] != row['detail_payload_id']:
            if not row['area_detail_html']:
                raise ValueError(f'Missing second historical detail for {case_id}')
            blind_row['additional_detail'] = dict(payload_id=row['area_detail_payload_id'],html=row['area_detail_html'],
                                                 url=row['area_detail_url'],fetched_at=row['area_detail_fetched_at'],sha256=row['area_detail_sha256'])
        packet.append(dict(case_id=case_id,sample_id=case_id,observation_payload_id=row['list_payload_id'],**blind_row))
        areas = sorted({a for c in row['candidates'] if c['official_id']==row['official_id'] for a in c.get('matched_areas',[])})
        key = {k:row[k] for k in ('official_id','observed_exclusive_area_m2','effective_area_status','area_basis','analysis_included','population_size','mapping_path','matcher_reason','matcher_outcome','policy_version','list_payload_id','listing_id','source_offer_id','trade_type','price_amount_krw')}
        keys.append(dict(sample_id=case_id,case_id=case_id,mapping_approved=approved,official_area_m2=areas[0] if len(areas)==1 else None,
                         official_area_candidates_m2=areas,stratum='approved' if approved else 'unapproved',
                         inclusion_probability=(300 if approved else n_unapproved)/row['population_size'],**key))
    official = catalog()
    for s in official['sources'][:2]:
        if s['sha256'] != manifest['policy_inputs'][s['file']]:
            raise ValueError(f'Catalog digest mismatch for {s}')
    blind.mkdir(parents=True,exist_ok=True)
    for path, value in zip(targets,[official,packet,keys]):
        write(path,value)
    manifest.update(seed=args.seed,sampling=f'Separate seeded hash permutations within effective mapping approval strata, without replacement. First 300/{n_unapproved}; separate hash for presentation order.',
                    mapping_definition='Same-observation LINKED, or absent explicit review and a unique current CONFIRMED REB crosswalk without a register conflict.',
                    geographic_scope='Jeju City KCR areaid=001503, 33 areaid2 codes. Official REB 50110 and dated public-price rosters for the same city.',
                    policy_time_basis='Persisted daily review at policy_at, historical raw detail fetched and stored by observation time. Effective mapping uses current active confirmed crosswalk in the freeze transaction.',
                    reproduction=f'python3 scripts/official_listings/d05_freeze.py --run-id {manifest["run_id"]} --seed {args.seed} --unapproved-size {args.unapproved_size} --out FRESH_DIRECTORY',
                    population='All KCR observations from the complete native daily representative run; all trades and area states.',
                    sha256={str(p.relative_to(out)):digest(p) for p in targets[:3]}, script_sha256=digest(Path(__file__)), catalog_sources=official['sources'])
    write(targets[-1],manifest)
    print(manifest['run_id'],manifest['frame_count'],len(packet),Counter(k['mapping_path'] for k in keys))


if __name__=='__main__':
    main()
