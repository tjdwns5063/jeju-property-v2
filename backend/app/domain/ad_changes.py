"""Changes between consecutive, audited KCR daily list snapshots."""
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from .asking import classify_run
from .rules import median_krw

DAY = timedelta(days=1)
POLICY = 'kcr-ad-changes-2'


def _percent(delta, base):
    return str(Decimal(delta) * 100 / base) if base else None


def _price(row):
    if (row['trade_type'] == '매매' and row['price_provenance'] == 'SOURCE_PARSED'
            and row['price_parse_status'] == 'PARSED' and (row['price_amount_krw'] or 0) > 0):
        return row['price_amount_krw']
    return None


def _prices(rows):
    return {key: price for key, row in rows.items() if (price := _price(row)) is not None}


def _distribution(prices):
    values = list(prices)
    return {'count': len(values), 'min_krw': min(values, default=None),
            'median_krw': median_krw(values), 'max_krw': max(values, default=None)}


def _groups(rows, regions):
    groups = defaultdict(dict)
    groups[('ALL',)] = rows
    for key, row in rows.items():
        groups[('REGION', regions.get(key))][key] = row
        trusted = (row['evidence_grade'] in ('DIRECT_SOURCE_VERIFIED', 'LEGACY_SOURCE_ACCEPTED')
                   and row['complex_exists'])
        complex_id = row['source_complex_id'] if trusted else None
        area_id = (row['source_area_id'] if trusted and row['area_matches'] == 1
                   and row['effective_area_status'] == 'VERIFIED' and row['area_consistent'] else None)
        groups[('COMPLEX', complex_id)][key] = row
        if complex_id is not None:
            groups[('AREA', complex_id, area_id)][key] = row
    return groups


def _daily(rows):
    prices = _prices(rows)
    return {'inventory': len(rows), 'sale_prices': _distribution(prices.values()),
            'evidence_grades': dict(sorted(Counter(r['evidence_grade'] for r in rows.values()).items()))}


def _transition(before, after, *, previous_ids, current_ids, last_seen, streak, day):
    continued = before.keys() & after.keys()
    appeared = after.keys() - previous_ids
    unseen = before.keys() - current_ids
    reappeared = appeared & last_seen.keys()
    joined = (after.keys() & previous_ids) - before.keys()
    left = (before.keys() & current_ids) - after.keys()
    absence_on_return = Counter()
    for key in reappeared:
        absent = (day - last_seen[key]).days - 1
        absence_on_return[('one_day' if absent == 1 else 'multiple_days')
                          if absent < streak else 'gap_unknown'] += 1

    old, new = _prices(before), _prices(after)
    paired = old.keys() & new.keys()
    cuts, raises = 0, 0
    changes = []
    for key in sorted(paired):
        delta = new[key] - old[key]
        if delta:
            cuts += delta < 0
            raises += delta > 0
            changes.append({'offer_id': key, 'before_krw': old[key], 'after_krw': new[key],
                            'change_pct': _percent(delta, old[key])})

    old_median = median_krw(list(old.values()))
    new_median = median_krw(list(new.values()))
    # On today's price sample, undo verified pair changes and hold the rest fixed.
    repriced_median = median_krw([old[key] if key in paired else price for key, price in new.items()])
    comparable = old_median is not None and new_median is not None
    unchanged = len(paired) - cuts - raises
    return {
        'continued': len(continued),
        'appeared': len(appeared), 'unseen': len(unseen),
        'appeared_pct': _percent(len(appeared), len(after)),
        'unseen_pct': _percent(len(unseen), len(before)),
        'first_in_history': len(appeared - reappeared), 'reappeared': len(reappeared),
        'reappeared_after': {k: absence_on_return[k] for k in ('one_day', 'multiple_days', 'gap_unknown')},
        'joined_group': len(joined), 'left_group': len(left),
        'joined_group_sale_prices': _distribution(new[key] for key in joined & new.keys()),
        'left_group_sale_prices': _distribution(old[key] for key in left & old.keys()),
        'new_ads_sale_prices': _distribution(new[key] for key in appeared & new.keys()),
        'unseen_ads_sale_prices': _distribution(old[key] for key in unseen & old.keys()),
        'paired_sale_prices': {
            'count': len(paired), 'uncomparable_continued': len(continued - paired),
            'cut': cuts, 'raised': raises, 'unchanged': unchanged,
            'cut_pct': _percent(cuts, len(paired)), 'raised_pct': _percent(raises, len(paired)),
            'unchanged_pct': _percent(unchanged, len(paired)),
            'changed_pct': _percent(cuts + raises, len(paired)),
            'before': _distribution(old[key] for key in paired),
            'after': _distribution(new[key] for key in paired), 'changes': changes,
        },
        'inventory_median_change_krw': new_median - old_median if comparable else None,
        'inventory_median_change_pct': _percent(new_median - old_median, old_median) if comparable else None,
        'current_sample_at_prior_paired_prices_median_krw': repriced_median,
        'paired_price_effect_krw': new_median - repriced_median if paired else None,
        'composition_effect_krw': repriced_median - old_median if comparable and paired else None,
    }


def _snapshot(conn, run, parsed_details):
    run_id = run['run_id']
    rows = {r['source_offer_id']: r for r in classify_run(conn, run_id, parsed_details=parsed_details)}
    regions = {r['source_offer_id']: r['region'] for r in conn.execute("""
        SELECT l.source_offer_id, p.raw_json->>'area_id' AS region
        FROM v2.listing_observation o JOIN v2.listing l ON l.id=o.listing_id
        LEFT JOIN v2.source_payload p ON p.id=o.raw_payload_id WHERE o.run_id=%s
    """, (run_id,)).fetchall()}
    if len(rows) != run['imported_row_count']:
        raise ValueError(f"Run {run_id}: imported row count differs from inventory")
    return rows, _groups(rows, regions)


def analyze_day(conn, day):
    """Return a deterministic report inside one repeatable-read transaction."""
    runs = {r['day']: r for r in conn.execute("""
        SELECT d.*, ARRAY(SELECT DISTINCT code FROM
                   jsonb_array_elements_text(r.scope_json->'areaid2_codes') AS codes(code)
                   ORDER BY code) AS scope
        FROM v2.daily_complete_list_run d JOIN v2.crawl_run r ON r.id=d.run_id
        WHERE d.day <= %s
          AND (r.scope_json->'duplicate_audit'->>'conflicting_offer_count')::int = 0
          AND r.expected_scope_count=33 AND r.completed_scope_count=33
        ORDER BY d.day
    """, (day,)).fetchall() if len(r['scope']) == 33}
    current, previous = runs.get(day), runs.get(day - DAY)
    report = {'policy': POLICY, 'date': day, 'current_run': current, 'previous_run': previous,
              'status': 'MISSING_CURRENT', 'groups': []}
    if current is None:
        return report

    history = {d: r['run_id'] for d, r in runs.items() if d < day and r['scope'] == current['scope']}
    streak = 1
    while day - streak * DAY in history:
        streak += 1
    report.update(status='COMPARABLE' if streak > 1 else 'NO_COMPARABLE_PREVIOUS',
                  consecutive_completed_days=streak, history_runs=history)

    cache = {}
    after, today_groups = _snapshot(conn, current, cache)
    before, prior_groups = _snapshot(conn, previous, cache) if streak > 1 else ({}, {})
    last_seen = {}
    observed_days = {}
    if streak > 1:
        for row in conn.execute("""
            SELECT l.source_offer_id, max(h.day) AS last_seen,
                   array_agg(h.day ORDER BY h.day DESC) FILTER (WHERE h.day >= %s) AS recent_days
            FROM unnest(%s::date[], %s::bigint[]) AS h(day, run_id)
            JOIN v2.listing_observation o ON o.run_id=h.run_id
            JOIN v2.listing l ON l.id=o.listing_id
            GROUP BY l.source_offer_id
        """, (day - (streak - 1) * DAY, list(history), list(history.values()))):
            key = row['source_offer_id']
            last_seen[key] = row['last_seen']
            if key in after:
                consecutive = 1
                for prior in row['recent_days'] or ():
                    if prior != day - consecutive * DAY:
                        break
                    consecutive += 1
                observed_days[key] = consecutive
        absent = [(day - last).days for key, last in last_seen.items() if key not in after]
        report['absence_today'] = {
            'one_day': absent.count(1),
            'multiple_days': sum(1 < days < streak for days in absent),
            'gap_unknown': sum(days >= streak for days in absent),
        }

    for group in sorted(today_groups.keys() | prior_groups.keys(),
                        key=lambda key: tuple(part or '' for part in key)):
        old, new = prior_groups.get(group, {}), today_groups.get(group, {})
        daily = _daily(new)
        daily['consecutive_observed_days_lower_bound'] = dict(sorted(
            Counter(observed_days.get(key, 1) for key in new).items()))
        report['groups'].append({
            'group': group, 'current': daily,
            'previous': _daily(old) if streak > 1 else None,
            'transition': _transition(old, new, previous_ids=before.keys(), current_ids=after.keys(),
                                      last_seen=last_seen, streak=streak, day=day) if streak > 1 else None,
        })
    return report
