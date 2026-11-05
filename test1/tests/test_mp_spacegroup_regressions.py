"""MP prose regressions: separate sites, honest symmetry and initial geometry.

No downloaded reference lattice or positions are supplied to the generator.
Space-group agreement is checked separately from acceptance of local geometry.
"""
import pytest
from pathlib import Path
from pymatgen.core import Composition, Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

import modeling_engine
import structure_features
from constraints import check_candidate
from modeling_input import empty_request, finalize_request, parse_text
from symmetry_search import generate_initial_candidate


MP_DESCRIPTION_ROOT = (Path(__file__).resolve().parents[1] /
                       'outputs/mp_coordination_20261019/expanded/descriptions')


def _mp_description(material_id):
    return (MP_DESCRIPTION_ROOT / f'{material_id}.txt').read_text(encoding='utf-8')


def test_mp_ordinal_sites_keep_independent_shells_and_original_quotes():
    original = (
        'CsPbI₃ crystallizes in the orthorhombic Pnma space group. '
        'In the first I¹⁻ site, I¹⁻ is bonded to three Cs¹⁺ and two Pb²⁺ atoms. '
        'In the second I¹⁻ site, I¹⁻ is bonded to two Cs¹⁺ and three Pb²⁺ atoms. '
        'In the third I¹⁻ site, I¹⁻ is bonded to four Cs¹⁺ and one Pb²⁺ atom.')
    request = parse_text(original, use_learned=False)
    sites = {site['label']: site for site in request['sites']}
    assert {key: site['neighbor_elements'] for key, site in sites.items()} == {
        'I1': {'Cs': 3, 'Pb': 2}, 'I2': {'Cs': 2, 'Pb': 3}, 'I3': {'Cs': 4, 'Pb': 1}}
    assert all(site['coordination'] == 5 for site in sites.values())
    assert request['consistency_check']['consistent']
    assert not request['extraction_conflicts']
    for claim in request['field_claims']:
        for evidence in claim['evidence']:
            assert original[evidence['start']:evidence['end']] == evidence['quote']
    for label, ordinal in [('I1', 'first'), ('I2', 'second'), ('I3', 'third')]:
        claims = [q for q in request['field_claims'] if q['field'] == f'sites.{label}.neighbor_elements']
        assert claims and any(ordinal in e['quote'] for q in claims for e in q['evidence'])


def test_repeated_site_ordinals_in_new_element_inventory_keep_separate_domains():
    original = (
        'Cu3Pb2N2O14. There are two inequivalent O sites. '
        'In the first O site, O is bonded to one N atom. '
        'In the second O site, O is bonded to one N atom. '
        'There are six inequivalent O sites. '
        'In the first O site, O is bonded to three Cu and one Pb atom. '
        'In the second O site, O is bonded to two Cu and two Pb atoms.')
    request = parse_text(original, use_learned=False)
    sites = {site['label']: site for site in request['sites']}
    assert sites['O1']['neighbor_elements'] == {'N': 1}
    assert sites['O2']['neighbor_elements'] == {'N': 1}
    assert sites['O1_scope2']['neighbor_elements'] == {'Cu': 3, 'Pb': 1}
    assert sites['O1_scope2']['coordination'] == 4
    assert sites['O2_scope2']['neighbor_elements'] == {'Cu': 2, 'Pb': 2}
    assert sites['O2_scope2']['coordination'] == 4
    assert not request['extraction_conflicts']
    for label in ('O1', 'O2', 'O1_scope2', 'O2_scope2'):
        field = f'sites.{label}.neighbor_elements'
        claims = [q for q in request['field_claims'] if q['field'] == field]
        assert claims
        assert all(original[e['start']:e['end']] == e['quote']
                   for claim in claims for e in claim['evidence'])


def test_legacy_summaries_from_second_site_inventory_are_quarantined():
    original = (
        'Cu3Pb2N2Se2O14 crystallizes in the orthorhombic Cmc2_1 space group. '
        'There are two inequivalent O sites. '
        'In the first O site, O is bonded to one N atom. '
        'In the second O site, O is bonded to one N atom. '
        'There are six inequivalent O sites. '
        'In the first O site, O is bonded to three Cu and one Pb atom. '
        'In the second O site, O is bonded to three Cu and one Pb atom. '
        'In the third O site, O is bonded to one Cu, one Pb, and one Se atom. '
        'In the fourth O site, O is bonded to one Cu, one Pb, and one Se atom. '
        'In the fifth O site, O is bonded to one Cu, one Pb, and one Se atom. '
        'In the sixth O site, O is bonded to one Cu, one Pb, and one Se atom.')
    request = parse_text(original, use_learned=False)
    sites = {site['label']: site for site in request['sites'] if site['element'] == 'O'}
    assert set(sites) == {
        'O1', 'O2', 'O1_scope2', 'O2_scope2', 'O3_scope2',
        'O4_scope2', 'O5_scope2', 'O6_scope2'}
    assert sites['O1']['neighbor_elements'] == {'N': 1}
    assert sites['O2']['neighbor_elements'] == {'N': 1}
    assert sites['O3_scope2']['neighbor_elements'] == {'Cu': 1, 'Pb': 1, 'Se': 1}
    stale = {site['label'] for site in request.get('unresolved_site_summaries', [])
             if site['element'] == 'O'}
    assert {'O3', 'O4', 'O5', 'O6'} <= stale
    assert not any(site['label'] in {'O3', 'O4', 'O5', 'O6'} for site in sites.values())


def test_multiple_ordinal_sites_do_not_create_element_wide_reciprocity_conflicts():
    request = parse_text(
        'CsPbI3 crystallizes in the Pnma space group. '
        'Cs is bonded to nine I atoms. Pb is bonded to six I atoms. '
        'In the first I site, I is bonded to three Cs and two Pb atoms. '
        'In the second I site, I is bonded to two Cs and three Pb atoms. '
        'In the third I site, I is bonded to four Cs and one Pb atom.', use_learned=False)
    assert not request['warnings']
    assert request['consistency_check']['consistent']
    assert finalize_request(request) == request


def test_actual_mp_neighbor_count_conflict_is_retained_at_the_correct_site():
    request = parse_text(
        'Ag2H2IOF crystallizes in the monoclinic P2_1 space group. '
        'In the first Ag site, Ag is bonded in a 2-coordinate geometry '
        'to one O, two equivalent I, and one F atom. '
        'In the second Ag site, Ag is bonded to one O and one F atom.', use_learned=False)
    sites = {site['label']: site for site in request['sites']}
    assert sites['Ag1']['coordination'] == 2
    assert sum(sites['Ag1']['neighbor_elements'].values()) == 4
    assert sites['Ag2']['coordination'] == 2
    failures = [q for q in request['consistency_check']['checks'] if not q['match']]
    assert failures and all(q['site'] == 'Ag1' for q in failures)


@pytest.mark.parametrize(('material_id','space_group'), [
    ('mp-aaaabiyg', 36), ('mp-aaaacbmz', 5), ('mp-aaacqrie', 47),
])
def test_real_mp_space_group_claim_uses_only_the_declaring_sentence(material_id, space_group):
    original = _mp_description(material_id)
    request = parse_text(original, use_learned=False)
    claims = [q for q in request['field_claims'] if q['field'] == 'space_group']
    assert request['space_group'] == space_group
    assert claims
    evidence = claims[0]['evidence'][0]
    assert original[evidence['start']:evidence['end']] == evidence['quote']
    assert 'space group' in evidence['quote'].lower()
    assert len(evidence['quote']) < len(original)
    assert 'bonded' not in evidence['quote'].lower()


def test_real_mp_coordinate_conflict_is_preserved_without_repairing_source():
    original = _mp_description('mp-aaaabiyg')
    request = parse_text(original, use_learned=False)
    oxygen = next(site for site in request['sites'] if site['label'] == 'O3')
    assert oxygen['coordination'] == 2
    assert oxygen['neighbor_elements'] == {'Sr': 1, 'Nb': 2}
    assert not request['consistency_check']['consistent']
    claim = next(q for q in request['field_claims']
                 if q['field'] == 'sites.O3.coordination')
    quote = claim['evidence'][0]
    assert original[quote['start']:quote['end']] == quote['quote']
    assert '2-coordinate geometry' in quote['quote']
    assert 'two equivalent Nb atoms' in quote['quote']


def test_real_mp_missing_neighbor_element_is_left_unknown():
    request = parse_text(_mp_description('mp-aaacqrie'), use_learned=False)
    selenium = next(site for site in request['sites'] if site['label'] == 'Se')
    assert selenium['coordination'] == 1
    assert 'neighbor_elements' not in selenium
    assert not any(q['field'] == 'sites.Se.neighbor_elements'
                   for q in request['field_claims'])


def test_unrelated_unknown_text_does_not_mark_an_explicit_space_group_unknown():
    request = parse_text(
        'NaCl crystallizes in the cubic Fm-3m space group. '
        'The coordination is unknown.', use_learned=False)
    group_claims = [q for q in request['field_claims'] if q['field'] == 'space_group']
    assert request['space_group'] == 225
    assert [q['value'] for q in group_claims] == [225]


def test_comparison_cell_idealization_cannot_change_the_admitted_group(monkeypatch):
    # Model an idealized comparison cell, while retaining a lower-symmetry
    # original geometry for export. The original must control admission.
    source = Structure(Lattice.from_parameters(6, 6.1, 6.2, 78, 83, 91),
                       ['Na', 'Cl'], [[0, 0, 0], [.41, .37, .43]])
    real_analyzer = SpacegroupAnalyzer(source, symprec=.01, angle_tolerance=1.)
    source_group = real_analyzer.get_space_group_number()
    comparison = Structure(Lattice.cubic(source.volume ** (1/3)),
                           ['Na', 'Cl'], [[0, 0, 0], [.5, .5, .5]])
    monkeypatch.setattr(real_analyzer, 'get_conventional_standard_structure',
                        lambda **kwargs: comparison)
    monkeypatch.setattr(structure_features, 'SpacegroupAnalyzer',
                        lambda structure, *args, **kwargs: real_analyzer if structure is source
                        else SpacegroupAnalyzer(structure, *args, **kwargs))
    features, convention = structure_features.validation_features(source)
    assert source_group != 221
    assert convention['comparison_cell_space_group'] == 221
    assert convention['coordinate_space_group'] == source_group
    assert features['space_group_number'] == source_group
    request = empty_request('NaCl')
    request['space_group'] = 221
    validation = check_candidate(features, finalize_request(request))
    assert not validation['accepted']
    assert any(q['constraint'] == 'space_group' and not q['match'] for q in validation['checks'])


@pytest.mark.parametrize('formula,group', [
    ('CsPbI3', 62), ('CsPbBr3', 140), ('Ag2H2IOF', 4), ('Ag2GeO3', 19),
])
def test_initial_sampling_preserves_actual_requested_group(formula, group):
    request = empty_request(formula)
    request['space_group'] = group
    row, diagnostic = generate_initial_candidate(finalize_request(request), seed=20261018)
    assert row is not None, diagnostic
    structure = row['structure']
    assert structure.composition.reduced_composition == Composition(formula).reduced_composition
    assert SpacegroupAnalyzer(structure, symprec=.01, angle_tolerance=1.).get_space_group_number() == group
    assert row['fallback'] and row['source_stage'] == 'geometric_placeholder'


def test_contradictory_prose_still_produces_an_honest_space_group_initial_cif(tmp_path):
    result = modeling_engine.generate_text(
        'Ag2H2IOF crystallizes in the monoclinic P2_1 space group. '
        'In the first Ag site, Ag is bonded in a 2-coordinate geometry '
        'to one O, two equivalent I, and one F atom.',
        tmp_path / 'out', database_root=tmp_path / 'empty', search=False, export_visuals=False)
    assert result['request']['space_group'] == 4
    assert not result['request']['consistency_check']['consistent']
    assert result['selection']['kind'] == 'geometric_placeholder'
    assert not result['accepted_model_found']
    assert result['unmet_constraints']
    symmetry = result['symmetry_validation']
    assert symmetry['coordinate_space_group'] == symmetry['cif_header_space_group'] == 4
    assert symmetry['cif_readback_space_group'] == 4 and symmetry['export_passed']
    actual = Structure.from_file(result['output'])
    assert SpacegroupAnalyzer(actual, symprec=.01, angle_tolerance=1.).get_space_group_number() == 4


def test_matching_group_failed_prototype_remains_nonaccepted_initial_geometry(tmp_path):
    result = modeling_engine.generate_text(
        'NaCl is rock salt structured. Space group: Fm-3m. '
        'Na is bonded to four Cl atoms.', tmp_path / 'out',
        database_root=tmp_path / 'empty', search=False, export_visuals=False)
    assert 'from requested prototype' in result['selected_source']
    assert result['actual_space_group'] == 225
    assert result['selection']['kind'] == 'geometric_placeholder'
    assert not result['accepted_model_found']
    assert result['unmet_constraints']


def test_failed_finite_initial_sampling_does_not_fake_the_cif_header(tmp_path, monkeypatch):
    import symmetry_search
    monkeypatch.setattr(symmetry_search, 'generate_initial_candidate',
        lambda *args, **kwargs: (None, {'source': 'space-group-preserving initial sampling',
                                      'generated': False, 'error': 'finite sampling failed'}))
    result = modeling_engine.generate_text(
        'Ag2H2IOF crystallizes in the monoclinic P2_1 space group. '
        'Ag is bonded in a 2-coordinate geometry to one O, two I, and one F atom.',
        tmp_path / 'out', database_root=tmp_path / 'empty', search=False, export_visuals=False)
    assert not result['accepted_model_found']
    assert not result['symmetry_validation']['requested_group_matches_coordinates']
    assert result['symmetry_validation']['cif_header_space_group'] == result['actual_space_group']
    assert result['symmetry_validation']['cif_readback_space_group'] == result['actual_space_group']
    assert any(q.get('error') == 'finite sampling failed' for q in result['stages'])
