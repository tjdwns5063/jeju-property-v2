"""Score a frozen D05 audit and its probability-sampled human follow-up."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import random
import tempfile


STATES = {'VERIFIED', 'OUT_OF_SCOPE', 'INSUFFICIENT', 'CONFLICT'}
FIELDS = ('complex', 'exclusive_area', 'official_area', 'eligibility')
STATUS_FIELDS = ('complex_review_status', 'exclusive_review_status', 'area_review_status', 'analysis_eligibility')
UNKNOWN = 'UNRESOLVED'
ABSENT = 'SYSTEM_TYPE_UNRECORDED'


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')
    Path(f.name).replace(path)


def index(rows):
    result = {row['sample_id']: row for row in rows}
    if len(result) != len(rows) or not all(result):
        raise ValueError('duplicate or empty sample_id')
    return result


def comparable(system, reference, status, numeric=False):
    if status in ('INSUFFICIENT', 'CONFLICT'):
        return UNKNOWN
    if status not in STATES:
        raise ValueError(status)
    if status == 'OUT_OF_SCOPE':
        reference = None
    elif reference is None:
        raise ValueError('VERIFIED requires a value')
    if system is None or reference is None:
        equal = system is None and reference is None
    elif numeric:
        equal = Decimal(str(system)) == Decimal(str(reference))
    else:
        equal = str(system) == str(reference)
    return 'MATCH' if equal else 'MISMATCH'


def compare(system, ref):
    return dict(
        complex=comparable(system['official_id'] if system['mapping_approved'] else None,
                           ref['independent_official_id'], ref['complex_review_status']),
        exclusive_area=comparable(system['observed_exclusive_area_m2'], ref['observed_exclusive_area_m2'],
                                  ref['exclusive_review_status'], True),
        official_area=(comparable(system['official_area_m2'], ref['official_area_m2'], ref['area_review_status'], True)
                       if system['official_area_m2'] is not None else ABSENT),
        eligibility=comparable(True if system['analysis_included'] else None, True, ref['analysis_eligibility']),
    )


def reasons(ai, comparison):
    result = []
    states = [ai[k] for k in STATUS_FIELDS]
    codes = {s.upper() for s in ai['evidence_codes']}
    if 'MISMATCH' in comparison.values():
        result.append('DISAGREEMENT')
    if ai['evidence_strength'] != 'STRONG' or UNKNOWN in comparison.values() or any(s in ('CONFLICT', 'INSUFFICIENT') for s in states):
        result.append('UNCERTAIN')
    if 'CONFLICT' in states or any('CONFLICT' in c for c in codes):
        result.append('CONFLICT')
    if 'EXTERNAL_UNAVAILABLE' in codes:
        result.append('EXTERNAL_UNAVAILABLE')
    if ai['requires_human_review']:
        result.append('AI_FLAGGED')
    return result


def stratified_queue(ai, key, comparisons, rate, seed):
    if not 0 < rate <= 1:
        raise ValueError('strong audit rate must be in (0,1]')
    rand = random.Random(seed)
    groups = defaultdict(list)
    queue = []
    for sid, row in ai.items():
        flags = reasons(row, comparisons[sid])
        if flags:
            queue.append((sid, flags, 1.0))
        else:
            groups[key[sid]['mapping_approved']].append(sid)
    for group in sorted(groups):
        members = sorted(groups[group])
        count = math.ceil(len(members) * rate)
        queue.extend((sid, ['RANDOM_STRONG_AUDIT'], count / len(members))
                     for sid in rand.sample(members, count))
    rand.shuffle(queue)
    return [dict(sample_id=sid, reasons=flags, selection_probability=p,
                 population_selection_probability=p * key[sid]['inclusion_probability'])
            for sid, flags, p in queue]


def counts(values):
    c = Counter(values)
    n = c['MATCH'] + c['MISMATCH']
    return {**{s: c[s] for s in ('MATCH', 'MISMATCH', UNKNOWN, ABSENT)},
            'agreement_rate_among_resolved': c['MATCH'] / n if n else None}


def human_reference(h):
    if (h['reviewer_type'] != 'HUMAN' or not str(h.get('evidence') or '').strip()
            or not h.get('reviewed_at') or any(h[k] not in STATES for k in STATUS_FIELDS)):
        raise ValueError('incomplete human review')
    inclusion = {'VERIFIED': 'INCLUDE', 'OUT_OF_SCOPE': 'EXCLUDE',
                 'INSUFFICIENT': 'UNCERTAIN', 'CONFLICT': 'UNCERTAIN'}
    if h['inclusion'] != inclusion[h['analysis_eligibility']]:
        raise ValueError('contradictory human eligibility verdict')
    return {**h, 'independent_official_id': h['official_id'], 'observed_exclusive_area_m2': h['exclusive_area_m2']}


def ai_vs_human(ai, h):
    result = {}
    for field, status, value, numeric in (
        ('complex', 'complex_review_status', 'independent_official_id', False),
        ('exclusive_area', 'exclusive_review_status', 'observed_exclusive_area_m2', True),
        ('official_area', 'area_review_status', 'official_area_m2', True),
        ('eligibility', 'analysis_eligibility', None, False),
    ):
        if h[status] in ('CONFLICT', 'INSUFFICIENT') or ai[status] in ('CONFLICT', 'INSUFFICIENT'):
            result[field] = UNKNOWN
        else:
            av = (ai[value] if value else True) if ai[status] == 'VERIFIED' else None
            hv = h[value] if value else True
            result[field] = comparable(av, hv, h[status], numeric)
    return result


def human_metrics(members, queue, reviews, ai, key, adjudicated=False):
    selected = [q for q in queue if q['sample_id'] in members]
    done = [q for q in selected if q['sample_id'] in reviews]
    complete = bool(selected) and len(done) == len(selected)
    totals = defaultdict(Counter)
    raw = defaultdict(Counter)
    for q in done:
        sid = q['sample_id']
        r = reviews[sid]
        h = human_reference(r['revisions'][-1] if adjudicated and r['revisions'] else r['first'])
        for who, scores in [('system', compare(key[sid], h)), ('ai', ai_vs_human(ai[sid], h))]:
            for field, verdict in scores.items():
                totals[(who, field)][verdict] += 1 / q['population_selection_probability']
                raw[(who, field)][verdict] += 1
    out = {}
    for who in ('system', 'ai'):
        out[who] = {}
        for field in FIELDS:
            t = totals[(who, field)]
            resolved = t['MATCH'] + t['MISMATCH']
            out[who][field] = dict(reviewed_counts=dict(raw[(who, field)]),
                weighted_error_rate_among_resolved=t['MISMATCH']/resolved if complete and resolved else None,
                weighted_unresolved_rate=(t[UNKNOWN]+t[ABSENT])/sum(t.values()) if complete else None)
    return dict(queue=len(selected), reviewed=len(done), complete=complete, results=out)


def zero_error_required(population, target=0.01, alpha=0.05):
    """Minimal SRS without replacement to reject error fraction >= target with zero errors."""
    bad = math.ceil(Decimal(str(target)) * population)
    low, high = 1, population
    while low < high:
        n = (low + high) // 2
        numerator = math.comb(population - bad, n) if n <= population - bad else 0
        if numerator * 100 <= round(alpha * 100) * math.comb(population, n):
            high = n
        else:
            low = n + 1
    return low


def score(root, rate, seed, human_file):
    # Verify the freeze before the first access to the evaluator file.
    frozen = read(root / 'ai_freeze.json')
    ai_path = root / 'ai_results.json'
    if frozen['ai_results_sha256'] != digest(ai_path):
        raise ValueError('AI freeze hash mismatch')
    for evidence_file, frozen_field in [('blind/packet.json', 'packet_sha256'),
                                        ('blind/catalog.json', 'catalog_sha256'), ('sources.json', 'sources_sha256')]:
        if frozen[frozen_field] != digest(root / evidence_file):
            raise ValueError(f'AI evidence freeze mismatch: {evidence_file}')
    ai = index(read(ai_path))
    packet = index(read(root / 'blind/packet.json'))
    if set(ai) != set(packet) or len(ai) != 360:
        raise ValueError('AI freeze must cover all 360 blinded samples')
    for sid, row in ai.items():
        if (any(row[k] not in STATES for k in STATUS_FIELDS)
                or row['evidence_strength'] not in {'NONE', 'WEAK', 'MODERATE', 'STRONG'}
                or not isinstance(row['requires_human_review'], bool)
                or not row['reviewed_at'] or not row['reasoning_summary']
                or not row['evidence_sources'] or not row['evidence_excerpt']):
            raise ValueError(f'incomplete AI record: {sid}')
        if row['reviewer_type'] != 'AI' or any(row[k] != packet[sid][k] for k in ('observation_payload_id', 'detail_payload_id')):
            raise ValueError('AI provenance or raw payload mismatch')
    manifest = read(root / 'manifest.json')
    for name, expected in manifest['sha256'].items():
        if digest(root / name) != expected:
            raise ValueError(f'freeze mismatch: {name}')
    key = index(read(root / 'evaluator_only.json'))
    if set(key) != set(ai):
        raise ValueError('sample key mismatch')
    cm = {sid: compare(key[sid], row) for sid, row in ai.items()}
    queue = stratified_queue(ai, key, cm, rate, seed)
    reviews = {}
    if human_file:
        human = read(human_file)
        dataset = hashlib.sha256((root/'blind/packet.json').read_bytes() + b'\0' + (root/'blind/catalog.json').read_bytes()).hexdigest()
        queue_bytes = (json.dumps(queue, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        if (human['dataset_id'] != dataset or human['schema_version'] != 1
                or human['queue_sha256'] != hashlib.sha256(queue_bytes).hexdigest()):
            raise ValueError('human dataset or audit plan mismatch')
        reviews = index(human['reviews'])
        if not set(reviews) <= {q['sample_id'] for q in queue}:
            raise ValueError('human review outside selected queue')
    comparison_rows = []
    for sid, row in ai.items():
        c = cm[sid]
        flags = reasons(row, c)
        for field, approved, label in [('complex', key[sid]['mapping_approved'], 'MAPPING'),
                                       ('eligibility', key[sid]['analysis_included'], 'ANALYSIS')]:
            if c[field] == 'MISMATCH':
                flags.append(label + ('_FALSE_APPROVAL_CANDIDATE' if approved else '_FALSE_EXCLUSION_CANDIDATE'))
        if 'PUBLIC_SOURCE_CONFLICT' in row['evidence_codes']:
            flags.append('PUBLIC_SOURCE_CONFLICT')
        if UNKNOWN in c.values() or any(row[s] in ('CONFLICT', 'INSUFFICIENT') for s in STATUS_FIELDS) or 'EXTERNAL_UNAVAILABLE' in flags:
            flags.append('ADDITIONAL_DATA_NEEDED')
        comparison_rows.append(dict(sample_id=sid, **c, flags=flags))
    parts = {}
    for name, approved in [('all', None), ('approved', True), ('unapproved', False)]:
        members = {sid for sid in ai if approved is None or key[sid]['mapping_approved'] == approved}
        n = len(members)
        unresolved = sum(any(ai[sid][s] in ('CONFLICT', 'INSUFFICIENT') for s in STATUS_FIELDS) for sid in members)
        weak = sum(any(ai[sid][s] == 'INSUFFICIENT' for s in STATUS_FIELDS) for sid in members)
        parts[name] = dict(sample_size=n, ai_completed=n, ai_completion_rate=1.0,
            insufficient_evidence_count=weak, insufficient_evidence_rate=weak/n,
            any_unresolved_count=unresolved, any_unresolved_rate=unresolved/n,
            comparison={f: counts(cm[s][f] for s in members) for f in FIELDS},
            flags=dict(Counter(flag for r in comparison_rows if r['sample_id'] in members for flag in r['flags'])),
            evidence_strength=dict(Counter(ai[s]['evidence_strength'] for s in members)),
            ai_status_counts={field: dict(Counter(ai[s][field] for s in members)) for field in STATUS_FIELDS},
            queue_reasons=dict(Counter(reason for q in queue if q['sample_id'] in members for reason in q['reasons'])),
            evidence_codes=dict(Counter(code for s in members for code in set(ai[s]['evidence_codes']))),
            human=human_metrics(members, queue, reviews, ai, key),
            human_after_reconsideration=human_metrics(members, queue, reviews, ai, key, adjudicated=True))
        for label in ('MAPPING_FALSE_APPROVAL_CANDIDATE', 'MAPPING_FALSE_EXCLUSION_CANDIDATE',
                      'ANALYSIS_FALSE_APPROVAL_CANDIDATE', 'ANALYSIS_FALSE_EXCLUSION_CANDIDATE',
                      'PUBLIC_SOURCE_CONFLICT', 'ADDITIONAL_DATA_NEEDED'):
            parts[name]['flags'].setdefault(label, 0)
        if approved is not None:
            pop = key[next(iter(members))]['population_size']
            matches = parts[name]['human']['results']['system']['complex']['reviewed_counts'].get('MATCH', 0)
            # Bound all unfinished or unresolved first-stage draws as errors, even when
            # phase-two oversamples difficult cases. Valid for first-stage stratified SRS.
            upper = upper_error_count(pop, n, n - matches) / pop if matches else 1.0
            parts[name].update(population_size=pop, standalone_zero_error_srs_required=zero_error_required(pop),
                               conservative_mapping_error_upper_95=upper)
    report = dict(run_id=manifest['run_id'], policy=manifest['policy'], ai_sha256=digest(ai_path),
        audit_seed=seed, random_strong_rate=rate, strata=parts, ai_crosscheck_complete=True,
        human_review_complete=parts['all']['human']['complete'],
        d05_review_complete=parts['all']['human']['complete'],
        one_percent_target_proven=parts['approved']['conservative_mapping_error_upper_95'] < .01,
        estimand='최초 블라인드 인간 판정을 주지표로 사용한다. 비교 후 재검토 집계는 human_after_reconsideration에 별도 기록한다. 각 지표의 판정 가능한 표본 내 불일치. 인간 오류율은 대기열 완료 후 두 단계 포함 확률 역수로 가중. 확인 불가 비중은 별도.',
        accuracy_plan='승인·미승인 각 모집단에서 직접 단순무작위 비복원 인간 검토, 모호 사례 없이 오류 0건, 개별 단측 95% 기준. 예외 대기열 건수와 합산할 수 없음.')
    save(root/'comparison.json', comparison_rows)
    save(root/'human_queue.json', queue)
    save(root/'report.json', report)
    (root/'report.md').write_text(markdown(report), encoding='utf-8')
    return report


def upper_error_count(population, n, errors, alpha=0.05):
    """Invert the lower hypergeometric tail for a one-sided finite-population bound."""
    if not 0 <= errors <= n <= population:
        raise ValueError('invalid finite population')
    numerator_alpha, denominator_alpha = Decimal(str(alpha)).as_integer_ratio()
    denominator = math.comb(population, n)
    def compatible(bad):
        lo = max(0, n - population + bad)
        tail = sum(math.comb(bad, k) * math.comb(population - bad, n - k)
                   for k in range(lo, min(errors, n, bad) + 1))
        return tail * denominator_alpha > numerator_alpha * denominator
    low, high = errors, population - n + errors
    while low < high:
        mid = (low + high + 1) // 2
        if compatible(mid):
            low = mid
        else:
            high = mid - 1
    return low


def percent(x):
    return '미산출' if x is None else f'{100*x:.2f}%'


def markdown(report):
    strata = report['strata']
    all_rows = strata['all']
    lines = ['# D05 독립 표본 검증', '',
             f"실행 {report['run_id']} · 정책 {report['policy']} · AI 답안 SHA-256 `{report['ai_sha256']}`",
             '', f"AI 교차 검증 {all_rows['ai_completed']}/360건. 인간 검토 {all_rows['human']['reviewed']}/{all_rows['human']['queue']}건. 승인 매핑 오판율 1% 미만 입증 " +
             ('완료.' if report['one_percent_target_proven'] else '미완료.'), '',
             '전용면적은 ㎡ 수치의 정확한 동등성으로 비교한다. 시스템에 단일 공식 유형이 기록되지 않은 경우는 별도 집계한다. 일치율의 분모는 각 항목에서 비교 가능한 표본 수다. 전체 행은 승인 300건과 미승인 60건의 표본 집계다.', '',
             '| 모집단 | 항목 | 일치 | 불일치 | 확인 불가 | 시스템 유형 미기록 | 일치율 |',
             '|---|---|---:|---:|---:|---:|---:|']
    labels = dict(complex='단지', exclusive_area='전용면적', official_area='공식 면적 유형', eligibility='호가 포함')
    for name, s in strata.items():
        for f, c in s['comparison'].items():
            lines.append(f"| {name} | {labels[f]} | {c['MATCH']} | {c['MISMATCH']} | {c[UNKNOWN]} | {c[ABSENT]} | {percent(c['agreement_rate_among_resolved'])} |")
    lines.extend(['', '## 근거와 인간 검토', ''])
    for name, s in strata.items():
        lines.append(f"- {name} 표본 {s['sample_size']}건, AI 판정 기록률 {percent(s['ai_completion_rate'])}, 한 항목 이상 근거 부족 {percent(s['insufficient_evidence_rate'])}, 한 항목 이상 확인 불가 {percent(s['any_unresolved_rate'])}. 인간 대기열 {s['human']['queue']}건.")
    lines.extend(['', '| 모집단 | 지표 | 시스템 가중 오류율 | AI 가중 오류율 | 인간 판정 기준 시스템 확인 불가율 |',
                  '|---|---|---:|---:|---:|'])
    for name, s in strata.items():
        for f in FIELDS:
            res = s['human']['results']
            lines.append(f"| {name} | {labels[f]} | {percent(res['system'][f]['weighted_error_rate_among_resolved'])} | {percent(res['ai'][f]['weighted_error_rate_among_resolved'])} | {percent(res['system'][f]['weighted_unresolved_rate'])} |")
    lines.extend(['', report['estimand'], '', '## 정확도 입증', '', report['accuracy_plan'], ''])
    for name in ('approved', 'unapproved'):
        s = strata[name]
        lines.append(f"- {name} 모집단 {s['population_size']}건. 독립 단순무작위 인간 표본에 필요한 최소 건수 {s['standalone_zero_error_srs_required']}건. 현재 단지 오류율 보수적 단측 95% 상한 {percent(s['conservative_mapping_error_upper_95'])}.")
    lines.extend(['', f"공적 자료끼리 충돌한 것으로 식별한 표본은 {all_rows['flags']['PUBLIC_SOURCE_CONFLICT']}건이다. 광고와 공적 자료 간 충돌은 이 집계에서 분리했다.", '', '## 개선 TODO', ''])
    for flag, num in sorted(all_rows['flags'].items()):
        if num and ('CANDIDATE' in flag or flag in ('PUBLIC_SOURCE_CONFLICT', 'ADDITIONAL_DATA_NEEDED')):
            lines.append(f'- [ ] {flag} {num}건을 comparison.json의 표본 ID로 확인하고, 인간 재검토로 확정한 원인별로 회귀 시험을 추가한다.')
    return '\n'.join(lines) + '\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path, nargs='?', default=Path('artifacts/d05-ai'))
    p.add_argument('--rate', type=float, default=0.1)
    p.add_argument('--seed', type=int, default=20261205)
    p.add_argument('--human', type=Path)
    a = p.parse_args()
    r = score(a.directory, a.rate, a.seed, a.human)
    print(r['strata']['all']['human']['queue'], 'queued')


if __name__ == '__main__':
    main()
