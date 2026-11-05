"""Regression cases for factual extraction, provenance and cell reconstruction.

Expected values are independently stated in the inputs; target structures are
never supplied to the reader. These tests do not measure physical stability.
"""
from copy import deepcopy

import numpy as np
import pytest
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from coordinate_reconstruction import reconstruct
from modeling_input import finalize_request, parse_text


def site(request, label):
    return next(s for s in request['sites'] if s['label'] == label)


@pytest.mark.parametrize('prose', [
    'Fe(1) is surrounded by four O atoms and two F atoms to form FeO4F2 octahedra.',
    'Fe(1)周围有四个O原子和两个F原子，形成八面体。',
])
def test_mixed_shell_has_six_neighbors_and_octahedral_geometry(prose):
    r = parse_text('Formula: FeOF\n' + prose, use_learned=False)
    assert site(r, 'Fe1')['neighbor_elements'] == {'O': 4, 'F': 2}
    assert site(r, 'Fe1')['coordination'] == 6
    assert site(r, 'Fe1')['shape'] == 'octahedron'


def test_summary_and_indexed_breakdown_are_not_added_twice():
    r = parse_text('Formula: PO4\nP(1) is surrounded by four O atoms in a tetrahedron, '
                   'with one O(1), one O(2), and two O(3) neighbors.')
    p = site(r, 'P1')
    assert p['neighbor_elements'] == {'O': 4}
    assert p['neighbor_sites'] == {'O1': 1, 'O2': 1, 'O3': 2}
    assert p['coordination'] == 4 and r['consistency_check']['consistent']


@pytest.mark.parametrize('prose', [
    'Fe1 is six-coordinate, including four O atoms in an octahedron.',
    'Fe1 is six-coordinate, with at least four O atoms.',
    'Fe1总配位数为6，其中有四个O原子。',
])
def test_partial_neighbors_are_lower_bounds(prose):
    r = parse_text('Formula: FeOF\n' + prose)
    assert site(r, 'Fe1')['coordination'] == 6
    assert site(r, 'Fe1')['neighbor_elements'] == {'O': 4}
    assert site(r, 'Fe1')['neighbor_elements_partial']
    assert r['consistency_check']['consistent']


@pytest.mark.parametrize('prose', [
    'Fe1 is six-coordinate, with at least four O atoms.',
    'Fe1总配位数为6，至少有四个O原子。',
    'Fe1总配位数为6，周围有不少于四个O原子。',
])
def test_explicit_minimum_is_distinct_from_partial_exact_counts(prose):
    r = parse_text('Formula: FeOF\n' + prose)
    assert site(r, 'Fe1')['neighbor_elements_lower_bounds'] == {'O': 4}
    assert r['consistency_check']['consistent']
    assert '至少4个O原子' in r['reading_report']['effective_text']


def test_two_explicit_shells_conflict_and_keep_both_quotes():
    r = parse_text('Formula: NaCl\nNa1 is six-coordinate.\nNa1 is four-coordinate.')
    cs = [q for q in r['field_claims'] if q['field'] == 'sites.Na1.coordination']
    assert {q['value'] for q in cs} == {4, 6}
    assert all(q['status'] == 'conflict' for q in cs)
    assert site(r, 'Na1')['coordination'] == 6
    assert r['extraction_conflicts']
    assert any('冲突' in q for q in r['warnings'])


def test_unique_pronoun_refines_the_same_site():
    r = parse_text('Formula: FeOF\nFe(1) is surrounded by four O atoms and two F atoms in an octahedron.\n'
                   'Its oxygen neighbors consist of two O(1) and two O(2) atoms.\n'
                   'Its fluorine neighbors are two F(1) atoms.')
    assert site(r, 'Fe1')['neighbor_sites'] == {'O1': 2, 'O2': 2, 'F1': 2}
    assert site(r, 'Fe1')['neighbor_elements'] == {'O': 4, 'F': 2}


def test_plural_antecedent_is_not_guessed():
    r = parse_text('Formula: FeMnO\nFe1 and Mn1 are in the framework.\n'
                   'Its oxygen neighbors consist of six O atoms.')
    assert r['unresolved_mentions']
    assert all(not s.get('neighbor_elements') for s in r['sites'])


def test_same_element_sites_stay_distinct():
    r = parse_text('Formula: BaCl2\nBa(1) is four-coordinate.\nBa(2) is eight-coordinate.')
    assert site(r, 'Ba1')['coordination'] == 4
    assert site(r, 'Ba2')['coordination'] == 8


def test_negated_sharing_never_becomes_positive_constraint():
    r = parse_text('Formula: NaCl\nNaCl6 octahedra do not share edges with adjacent NaCl6 octahedra.')
    assert r['negated_relations'] and not r['sharing']
    assert all(q['negative'] for q in r['semantic_relations'])
    assert any('否定连接' in term for term in r['unverified_terms'])


def test_local_cube_does_not_assign_bcc_and_local_chain_does_not_replace_3d():
    r = parse_text('Formula: FeO\nFe1周围有八个O原子，呈体心立方型配位。\n'
                   'Fe1八面体形成一维链。\n整体为三维网络。')
    assert r['prototype'] is None
    assert r['graph_dimension'] == 3
    assert r['semantic_networks'][0]['dimension'] == 1
    assert r['semantic_networks'][0]['center_site'] == 'Fe1'


def test_neighbor_carbon_count_is_not_a_lattice_axis():
    r = parse_text('Formula: SiC\nSite constraint: Si1 element=Si CN=4 neighbors=C:4;')
    assert not r['lattice']
    assert site(r, 'Si1')['neighbor_elements'] == {'C': 4}


@pytest.mark.parametrize('bounds', [
    '2.8-2.9', '2.8–2.9', '2.8 — 2.9', '2.8至2.9', '2.8 to 2.9', '2.8e0-2.9e0',
])
def test_table_bond_range_separator_is_not_a_negative_length(bounds):
    r = parse_text('Formula: NaCl\n'
                   '| element | coordination number | neighbors | bond length range |\n'
                   '|---|---|---|---|\n'
                   f'| Na | 6 | Cl×6 | {bounds} |\n')
    na = site(r, 'Na1')
    assert na['shell_bond_range'] == [2.8, 2.9]
    assert na['bond_ranges'] == {'Cl': [2.8, 2.9]}
    claim = next(q for q in r['field_claims'] if q['field'] == 'sites.Na1.bonds')
    assert claim['value'] == [2.8, 2.9] and bounds in claim['evidence'][0]['quote']


def test_negative_table_length_is_unread_and_keeps_its_evidence():
    r = parse_text('Formula: NaCl\n'
                   '| element | coordination number | bond length range |\n'
                   '|---|---|---|\n'
                   '| Na | 6 | -2.8 |\n')
    assert 'shell_bond_range' not in site(r, 'Na1')
    cell = next(q for q in r['table_audit'] if q.get('column') == 'bond length range')
    assert cell['status'] == 'unrecognized' and cell['evidence']['quote'] == '-2.8'


FULL_CELL = '''Formula: NaCl
Space group: 225
Primitive cell; all atoms in the cell are listed.
cell atoms: 2
a=3.9880822459 Å, b=3.9880822459 Å, c=3.9880822459 Å
alpha=60, beta=60, gamma=60
| label | element | fractional coordinates | occupancy | coordination number |
|---|---|---|---|---|
| Na1 | Na | (0, 0, 0) | 1 | 6 |
| Cl1 | Cl | (1/2, 1/2, 1/2) | 1 | 6 |
'''


def test_full_cell_keeps_metric_and_does_not_expand_twice():
    r = parse_text(FULL_CELL)
    rows, info = reconstruct(r)
    assert len(rows) == 1 and len(rows[0]['structure']) == 2
    s = rows[0]['structure']
    assert np.allclose(s.lattice.angles, [60, 60, 60])
    assert SpacegroupAnalyzer(s, symprec=.01).get_space_group_number() == 225
    assert s.get_distance(0, 1) == pytest.approx(2.82, abs=1e-6)
    assert not info['material_database_used']


def test_primitive_representatives_use_input_cell_multiplicity():
    text = FULL_CELL.replace('all atoms in the cell are listed', 'inequivalent sites are listed')
    text = text.replace('occupancy | coordination', 'multiplicity | coordination')
    r = parse_text(text)
    rows, info = reconstruct(r)
    assert rows, info
    assert all(len(q['structure']) == 2 for q in rows)
    assert any(q['reconstruction']['inferred_space_group'] == 225 for q in rows)


@pytest.mark.parametrize('unit, xyz', [('nm', '(0.15, 0.15, 0.15)'), ('pm', '(150, 150, 150)')])
def test_cartesian_units_and_blank_cells_preserve_column_positions(unit, xyz):
    text = f'''Formula: NaCl
Space group: 1
All atoms in the cell are listed.
cell atoms: 2
a=3, b=3, c=3, alpha=90, beta=90, gamma=90
| label | element | fractional coordinates | cartesian coordinates ({unit}) | occupancy |
|---|---|---|---|---|
| Na1 | Na | (0, 0, 0) | | 1 |
| Cl1 | Cl | | {xyz} | 1 |
'''
    r = parse_text(text)
    assert site(r, 'Cl1')['cart_coords'] == [1.5, 1.5, 1.5]
    rows, info = reconstruct(r)
    assert rows, info
    assert np.allclose(rows[0]['structure'][1].frac_coords, [.5, .5, .5])


def test_scientific_fractional_coordinates_and_partial_occupancy():
    text = '''Formula: Na0.5Cl
Space group: 1
All atoms in the cell are listed.
cell atoms: 2
a=3, b=4, c=5, alpha=90, beta=90, gamma=90
| label | element | fractional coordinates | occupancy |
|---|---|---|---|
| Na1 | Na | (1.0e-1, 1/4, -2.0e-1) | 1/2 |
| Cl1 | Cl | (0.6, 0.75, 0.3) | 1 |
'''
    r = parse_text(text)
    assert site(r, 'Na1')['frac_coords'] == [.1, .25, -.2]
    rows, info = reconstruct(r)
    assert rows, info
    assert rows[0]['structure'].composition.get_el_amt_dict() == {'Na': .5, 'Cl': 1}


def test_nonstandard_monoclinic_setting_is_searched_without_changing_metric():
    text = '''Formula: NaCl
Space group: 4
Conventional cell; inequivalent sites are listed.
cell atoms: 4
a=5, b=6, c=7, alpha=90, beta=90, gamma=100
| label | element | fractional coordinates | multiplicity |
|---|---|---|---|
| Na1 | Na | (0.1, 0.2, 0.3) | 2 |
| Cl1 | Cl | (0.4, 0.1, 0.6) | 2 |
'''
    r = parse_text(text)
    rows, info = reconstruct(r)
    assert rows, info
    assert any(q['reconstruction']['inferred_space_group'] == 4 for q in rows)
    assert all(np.allclose(q['structure'].lattice.parameters, [5, 6, 7, 90, 90, 100]) for q in rows)


def test_impossible_primitive_multiplicity_blocks_coordinate_expansion():
    r = parse_text('''Formula: NaCl
Space group: 2
Primitive cell; inequivalent sites are listed.
cell atoms: 8
a=5, b=6, c=7, alpha=80, beta=75, gamma=70
| label | element | fractional coordinates | multiplicity |
|---|---|---|---|
| Na1 | Na | (0.1, 0.2, 0.3) | 4 |
| Cl1 | Cl | (0.4, 0.1, 0.6) | 4 |
''')
    assert not r['explicit_coordinates']['usable']
    assert any(q['field'].endswith('symmetry_multiplicity_bound') and not q['match']
               for q in r['cell_consistency']['checks'])
    rows, info = reconstruct(r)
    assert not rows and info['rejections']


def test_missing_coordinate_row_is_not_silently_dropped():
    r = parse_text(FULL_CELL.replace('(1/2, 1/2, 1/2)', 'unknown'))
    assert not r['explicit_coordinates']['usable']
    assert any(q['field'] == 'coordinates.all_listed_sites' and not q['match']
               for q in r['cell_consistency']['checks'])


def test_source_quotes_survive_unicode_normalization():
    original = '# **NaCl** ￥*\n空间群：225。\nNa（1）周围有六个Cl原子，形成八面体。'
    r = parse_text(original)
    assert r['field_claims']
    for claim in r['field_claims']:
        for evidence in claim['evidence']:
            assert original[evidence['start']:evidence['end']] == evidence['quote']
            assert evidence['line_start'] == original.count('\n', 0, evidence['start']) + 1


def test_removed_or_changed_fields_refresh_reading_coverage():
    r = parse_text('Formula: NaCl\nNa1周围有六个Cl原子，形成八面体。')
    changed = deepcopy(r)
    site(changed, 'Na1').pop('shape')
    site(changed, 'Na1')['coordination'] = 4
    final = finalize_request(changed)
    assert any(q['request_validation'] == 'missing' for q in final['field_claims'] if q['field'].endswith('.shape'))
    assert any(q['request_validation'] == 'changed' for q in final['field_claims'] if q['field'].endswith('.coordination'))
    assert final['text_review']['pending_sentences']
    assert finalize_request(final) == final


def test_fixed_coordinates_refresh_cell_findings_without_stale_warnings():
    r = parse_text(FULL_CELL.replace('(1/2, 1/2, 1/2)', 'unknown'))
    assert not r['cell_consistency']['consistent']
    site(r, 'Cl1')['frac_coords'] = [.5, .5, .5]
    site(r, 'Cl1')['coordinate_precision'] = 1e-8
    fixed = finalize_request(r)
    assert fixed['explicit_coordinates']['usable']
    assert not any('coordinates.all_listed_sites 与表格/晶格不一致' in w for w in fixed['warnings'])
    assert finalize_request(fixed) == fixed


def test_removing_all_coordinates_clears_old_cell_validation():
    r = parse_text(FULL_CELL.replace('(1/2, 1/2, 1/2)', 'unknown'))
    for s in r['sites']:
        s.pop('frac_coords', None)
    fixed = finalize_request(r)
    assert 'explicit_coordinates' not in fixed and 'cell_consistency' not in fixed
    assert not any('coordinates.all_listed_sites 与表格/晶格不一致' in w for w in fixed['warnings'])
