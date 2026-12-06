import unittest

from scripts.official_listings.d05_score import (
    ai_vs_human, compare, human_metrics, stratified_queue, upper_error_count, zero_error_required
)


def verdict(sid):
    return dict(sample_id=sid, independent_official_id='x', observed_exclusive_area_m2='84.90',
                official_area_m2='84.91', complex_review_status='VERIFIED', exclusive_review_status='VERIFIED',
                area_review_status='VERIFIED', analysis_eligibility='OUT_OF_SCOPE', evidence_strength='STRONG',
                evidence_codes=[], requires_human_review=False)


class ScoreTest(unittest.TestCase):
    def setUp(self):
        self.ai = {str(i): verdict(str(i)) for i in range(21)}
        self.key = {sid: dict(mapping_approved=True, analysis_included=False, official_id='x',
                              observed_exclusive_area_m2=84.9, official_area_m2=84.91, inclusion_probability=.25)
                    for sid in self.ai}
        self.ai['0']['complex_review_status'] = 'CONFLICT'
        self.ai['0']['independent_official_id'] = None
        self.cm = {sid: compare(self.key[sid], row) for sid, row in self.ai.items()}

    def test_independent_axes_and_sampling(self):
        self.assertEqual(self.cm['0']['complex'], 'UNRESOLVED')
        self.assertEqual(self.cm['0']['eligibility'], 'MATCH')
        self.assertEqual(self.cm['0']['exclusive_area'], 'MATCH')
        queue = stratified_queue(self.ai, self.key, self.cm, .1, 111)
        self.assertEqual(len(queue), 3)
        probs = {q['sample_id']: q['selection_probability'] for q in queue}
        self.assertEqual(probs.pop('0'), 1)
        self.assertEqual(set(probs.values()), {.1})
        self.assertEqual(queue, stratified_queue(self.ai, self.key, self.cm, .1, 111))

    def test_weighted_human_error_and_nonresponse(self):
        queue = stratified_queue(self.ai, self.key, self.cm, .1, 111)
        reviews = {}
        for q in queue:
            sid = q['sample_id']
            h = dict(verdict(sid), reviewer_type='HUMAN', official_id='y' if sid == '0' else 'x',
                     exclusive_area_m2=84.9, inclusion='EXCLUDE', evidence='fixture', reviewed_at='2026-12-06')
            reviews[sid] = dict(first=h, revisions=[])
        result = human_metrics(set(self.key), queue, reviews, self.ai, self.key)['results']
        self.assertAlmostEqual(result['system']['complex']['weighted_error_rate_among_resolved'], 1 / 21)
        self.assertAlmostEqual(result['ai']['complex']['weighted_unresolved_rate'], 1 / 21)
        reviews.pop('0')
        partial = human_metrics(set(self.key), queue, reviews, self.ai, self.key)
        self.assertIsNone(partial['results']['system']['complex']['weighted_error_rate_among_resolved'])

    def test_insufficient_is_never_agreement(self):
        ai = self.ai['0']
        self.assertEqual(ai_vs_human(ai, ai)['complex'], 'UNRESOLVED')
        self.key['0']['mapping_approved'] = False
        self.assertEqual(compare(self.key['0'], ai)['complex'], 'UNRESOLVED')
        self.assertEqual(compare(self.key['0'], verdict('0'))['complex'], 'MISMATCH')

    def test_finite_population_threshold(self):
        for pop in (60, 301, 8159):
            n = zero_error_required(pop)
            self.assertLess(upper_error_count(pop, n, 0)/pop, .01)
            self.assertGreaterEqual(upper_error_count(pop, n-1, 0)/pop, .01)
        self.assertEqual(upper_error_count(600, 60, 60), 600)
