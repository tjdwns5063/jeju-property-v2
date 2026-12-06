from datetime import date
import sys

from collectors.list_scheduler import jobs_for
from scripts.official_listings.d05_release import TransactionReferences, publish, publish_candidate, release_bound


def reference(rows, complexes=None):
    return TransactionReferences(rows, {'complexes': complexes or [
        {'address':'제주특별자치도 제주시 연동 10', 'name':'가람', 'aliases':['가람'],
         'official_id':'X','road_address':'세기로 7','row':5}]}, '2026-12-05')


def test_crosscheck_uses_address_only_and_refuses_ambiguous_or_future_data():
    detail = '<dl><dt>소재지</dt><dd>제주도 제주시 연동 10</dd></dl>'
    row = dict(apt_seq='50110-1', contract_date='2020-12-01', umd_nm='연동', land_cd='1',
               jibun='10', road_nm='세기로', road_main='7', road_sub='0', apt_name='가람',
               snapshot_id='raw', item_ordinal=4)
    assert reference([row]).resolve(detail)[0]=='X'
    for changes in ({'apt_seq':'50110-2'}, {'jibun':'12'}, {'road_main':'9'}):
        assert reference([row, dict(row, **changes)]).resolve(detail)[0] is None
    assert reference([dict(row, contract_date='2026-12-06')]).resolve(detail)[0] is None
    assert reference([row]).resolve('')[0] is None


def test_unconfirmed_candidates_count_against_threshold_and_no_write_on_failure():
    assert release_bound(3000, 60, 4, 3)==1
    assert release_bound(3000, 3000, 500, 495)==.01
    assert release_bound(3000, 3000, 500, 499)<.01
    assert publish(None, {'passes_public_reference_gate':False}, None)==0
    row=dict(complex_review_status='VERIFIED', independent_official_id='X', evidence_strength='STRONG',
             requires_human_review=False, evidence_codes=[])
    assert publish_candidate(row)
    for change in ({'evidence_strength':'MODERATE'}, {'evidence_codes':['PUBLIC_SOURCE_CONFLICT']},
                   {'evidence_codes':['EXTERNAL_UNAVAILABLE']}, {'requires_human_review':True}):
        assert not publish_candidate(dict(row, **change))


def test_schedules_only_a_frozen_batch(monkeypatch,tmp_path):
    monkeypatch.setenv('OFFICIAL_DAILY_REVIEW_ENABLED','YES')
    monkeypatch.setenv('D05_FROZEN_RUNS_DIR',str(tmp_path))
    day=date(2026,12,5)
    assert 'ai_links' not in [j[0] for j in jobs_for(day)]
    batch=tmp_path/day.isoformat()
    batch.mkdir()
    (batch/'ai_freeze.json').touch()
    assert next(j for j in jobs_for(day) if j[0]=='ai_links') == ('ai_links',21,[
        sys.executable,'-u','-m','scripts.official_listings.d05_release',str(batch),'--publish-for-day',day.isoformat()])


def test_qualified_batch_uses_existing_publisher_and_only_current_eligible_rows(tmp_path, monkeypatch):
    import json
    import psycopg
    from scripts.official_listings import apply_official_listing_review as importer

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, query, params=None):
            self.found = params is None or len(params) != 4 or params[1] != 102
            return self

        def fetchone(self):
            return {'ok': 1} if self.found else None

    monkeypatch.setattr(psycopg, 'connect', lambda **kwargs: Connection())
    imported = []
    def store(conn, batch, *, automatic):
        assert automatic
        imported.append(batch)
        return len(batch[-1])
    monkeypatch.setattr(importer, 'import_reviews', store)
    manifest = {'run_id':1, 'day':'2026-12-05', 'policy':'policy', 'policy_inputs':{'public-15106861.download':'catalog'}}
    (tmp_path/'manifest.json').write_text(json.dumps(manifest))
    keys = [dict(sample_id=str(i), listing_id=100+i, list_payload_id=10+i, source_offer_id=str(20+i),
                 mapping_path='REGISTER_CONFLICT' if i==3 else 'NO_OFFICIAL_LINK') for i in range(1,6)]
    (tmp_path/'evaluator_only.json').write_text(json.dumps(keys))
    rows = [dict(sample_id=k['sample_id'], reference_id='public_id', source={},
                 new_link_candidate=k['sample_id']!='4', result='MISMATCH' if k['sample_id']=='5' else 'MATCH')
            for k in keys]
    result = dict(passes_public_reference_gate=True, run_id=1, ai_sha256='ai', molit_sha256='molit', rows=rows)
    assert publish(tmp_path, result, '2026-12-05') == 1
    assert imported[0][0:3] == (1, 'd05-ai-molit-v1', 'catalog')
    assert imported[0][-1][0][0:4] == ('21',11,'public_id','LINKED')


def test_new_link_cannot_publish_a_disputed_sale_area():
    from scripts.official_listings.d05_release import compatible_asking_area

    ai = dict(analysis_eligibility='VERIFIED', exclusive_review_status='VERIFIED', observed_exclusive_area_m2='84.90')
    key = dict(trade_type='매매', effective_area_status='VERIFIED', observed_exclusive_area_m2=84.9)
    assert compatible_asking_area(ai, key)
    assert not compatible_asking_area(dict(ai, observed_exclusive_area_m2=83), key)
    assert not compatible_asking_area(dict(ai, analysis_eligibility='OUT_OF_SCOPE'), key)
