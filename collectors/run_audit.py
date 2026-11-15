"""Pure run-level validation for repeated KCR cards across the 33 area scopes.

Duplicates are not equivalent to missing data.  Same offer in multiple scopes
is acceptable only if its independently captured price/title/area agree.
Never infer or rewrite source complex IDs from titles.
"""
from collections import defaultdict

_COMPARE_FIELDS = ('raw_title', 'raw_price', 'raw_area', 'raw_floor',
                   'trade_type', 'kcr_apt_idx')


def audit_duplicate_offers(items):
    by_offer = defaultdict(list)
    for row in items:
        by_offer[str(row['source_offer_id'])].append(row)
    duplicate_groups = {offer: rows for offer, rows in by_offer.items() if len(rows) > 1}
    conflicts = []
    crossed_scopes = 0
    for offer, rows in duplicate_groups.items():
        areas = {str(row.get('area_id') or '') for row in rows}
        crossed_scopes += len(areas) > 1
        differing = []
        for field in _COMPARE_FIELDS:
            known = {str(row.get(field) or '').strip() for row in rows}
            # A blank card title/price/area is an inconsistency that needs
            # investigation.  A missing explicit apt ID alone isn't a
            # contradiction of a positive explicit ID in another scope.
            if field == 'kcr_apt_idx':
                known.discard('')
            if len(known) > 1:
                differing.append(field)
        if differing:
            conflicts.append({'offer': offer, 'fields': differing,
                              'scopes': sorted(areas)})
    return {
        'fetched_rows': len(items),
        'distinct_offers': len(by_offer),
        'duplicate_occurrences': len(items) - len(by_offer),
        'duplicate_offer_count': len(duplicate_groups),
        'cross_scope_duplicate_offer_count': crossed_scopes,
        'conflicting_offer_count': len(conflicts),
        'conflicting_offers_sample': conflicts[:20],
    }
