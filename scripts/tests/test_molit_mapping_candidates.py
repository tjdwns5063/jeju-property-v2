from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from molit_mapping_candidates import (KCRProfile, MolitProfile, find_exact_candidates,
                                      normalize_name, kcr_location)


def test_location_parsed_conservatively():
    assert kcr_location('제주도 제주시 연동 1952-4') == ('50110', '연동', '1952-4')
    assert kcr_location('제주도 제주시 연동 1952-4 건물명') is None
    assert normalize_name('부영  1차') == '부영1차'


def test_match_is_review_only():
    kcr = [KCRProfile('100', '노형뜨란채', '제주도 제주시 노형동 2583-1')]
    tx = [MolitProfile('50110', '50110-2909', '노형뜨란채', '노형동', '2583-1')]
    rows, summary = find_exact_candidates(kcr, tx)
    assert len(rows) == 1 and len(rows) == summary['exact_unique_review_candidates']
    assert rows[0]['review_status'] == 'CANDIDATE_NOT_CONFIRMED'
    assert rows[0]['apt_seq'] == '50110-2909'


def test_ambiguous_molit_refused():
    kcr = [KCRProfile('100', '동남', '제주도 제주시 연동 1952-4')]
    tx = [MolitProfile('50110', 'a', '동남', '연동', '1952-4'),
          MolitProfile('50110', 'b', '동남', '연동', '1952-4')]
    rows, summary = find_exact_candidates(kcr, tx)
    assert rows == [] and summary['ambiguous_kcr'] == 1


def test_one_molit_to_two_kcr_refused():
    kcr = [KCRProfile('100', '동남', '제주도 제주시 연동 1952-4'),
           KCRProfile('101', '동남', '제주도 제주시 연동 1952-4')]
    tx = [MolitProfile('50110', 'a', '동남', '연동', '1952-4')]
    rows, summary = find_exact_candidates(kcr, tx)
    assert rows == [] and summary['ambiguous_molit'] == 1


def test_suffix_mode_is_opt_in_review_only():
    address = '제주도 제주시 노형동 2583-1 노형뜨란채'
    assert kcr_location(address) is None
    assert kcr_location(address, allow_suffix=True) == ('50110', '노형동', '2583-1')
    kcr = [KCRProfile('100', '노형뜨란채', address)]
    tx = [MolitProfile('50110', '50110-2909', '노형뜨란채', '노형동', '2583-1')]
    strict, _ = find_exact_candidates(kcr, tx)
    expanded, metadata = find_exact_candidates(kcr, tx, allow_address_suffix=True)
    assert strict == []
    assert len(expanded) == 1
    assert expanded[0]['review_status'] == 'CANDIDATE_NOT_CONFIRMED'
    assert metadata['address_mode'] == 'suffix_review'


def test_conflicting_molit_source_profile_is_not_confirmed_or_suggested():
    kcr = [KCRProfile('100', '노형뜨란채', '제주도 제주시 노형동 2583-1')]
    tx = [MolitProfile('50110', 'same-apt-seq', '노형뜨란채', '노형동', '2583-1'),
          MolitProfile('50110', 'same-apt-seq', '노형뜨란채', '노형동', '2583-2')]
    rows, metadata = find_exact_candidates(kcr, tx)
    assert rows == []
    assert metadata['conflicting_molit_source_keys_skipped'] == 1
