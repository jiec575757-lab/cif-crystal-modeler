"""Regression checks for complete HM symbols and constraint-gated completion.

The target CsPbI3 CIF is not an input to these tests. Its local environment is
constructed from the text/prototype, and the old compressed geometry must fail.
"""
from copy import deepcopy

import pytest
from pymatgen.core import Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pymatgen.symmetry.groups import SpaceGroup

import cif_builder
import modeling_engine
from candidate_policy import candidate_admission, geometry_sanity, rank_candidate
from crystallographic_consistency import extract_crystal_systems
from modeling_input import empty_request, finalize_request, parse_text


ORIGINAL_CUBIC_DESCRIPTION = """CsPbI₃ is (Cubic) Perovskite structured and crystallizes in the cubic Pm̅3m space group.
Cs¹⁺ is bonded to twelve equivalent I¹⁻ atoms to form CsI₁₂ cuboctahedra that share corners with twelve equivalent CsI₁₂ cuboctahedra, faces with six equivalent CsI₁₂ cuboctahedra, and faces with eight equivalent PbI₆ octahedra.
All Cs-I bond lengths are 4.44 Å.
Pb²⁺ is bonded to six equivalent I¹⁻ atoms to form PbI₆ octahedra that share corners with six equivalent PbI₆ octahedra and faces with eight equivalent CsI₁₂ cuboctahedra.
The corner-sharing octahedra are not tilted. All Pb-I bond lengths are 3.14 Å.
I¹⁻ is bonded to four equivalent Cs¹⁺ and two equivalent Pb²⁺ atoms to form a mixture of distorted corner, edge, and face-sharing ICs₄Pb₂ octahedra.
The corner-sharing octahedral tilt angles range from 0-60°."""


@pytest.mark.parametrize('symbol,number', [
    ('Pm̅3m', 221), ('Pm3̅m', 221), ('Pm3̄m', 221),
    (r'Pm\bar{3}m', 221), (r'Pm\overline{3}m', 221),
    ('Fm̅3m', 225), ('F d -3 m', 227), ('R3̅c', 167),
    ('P̅1', 2), ('P 21/c', 14), ('P n m a', 62),
    ('P 6_3/m m c', 194), ('R-3m:H', 166),
    ('P2₁', 4), ('P2_12_12₁', 19), ('P2₁/m', 11), ('P4_32₁2', 96),
])
def test_complete_typographic_and_spaced_symbols(symbol, number):
    group, evidence = cif_builder.extract_space_group('空间群: ' + symbol)
    assert cif_builder.space_group_number(group) == number
    assert evidence[0]['symbol']


def test_all_230_standard_symbols_roundtrip_without_prefix_truncation():
    for number in range(1, 231):
        symbol = SpaceGroup.from_int_number(number).symbol
        parsed, _ = cif_builder.extract_space_group('Space group: ' + symbol)
        assert parsed and cif_builder.space_group_number(parsed) == number, (number, symbol, parsed)


@pytest.mark.parametrize('symbol,number,assignment', [
    ('P1', 1, 'a=5 b=6 c=7'),
    ('Pnma', 62, 'a = 4.272704'),
    ('P n m a', 62, 'b: 7.5'),
    ('P 21/c', 14, 'c is 8.2'),
    ('R -3 m:H', 166, 'a=5 c=13'),
])
def test_lattice_assignment_does_not_extend_a_spaced_space_group(symbol, number, assignment):
    parsed, _ = cif_builder.extract_space_group('Space group: ' + symbol + ' ' + assignment)
    assert parsed and cif_builder.space_group_number(parsed) == number


@pytest.mark.parametrize('symbol', [
    'Pmxyz', 'Pm-3mxyz', 'Pḿ3m', 'Pm-3ḿ', 'P21/cxyz', 'Pm-3mfoo',
])
def test_invalid_full_symbol_cannot_become_a_different_valid_prefix(symbol):
    group, evidence = cif_builder.extract_space_group('Space group: ' + symbol)
    assert group is None
    assert not evidence[0]['symbol']


def test_global_system_conflict_is_reported_with_original_evidence():
    request = parse_text('NaCl crystallizes in the cubic Pm space group.')
    assert request['space_group'] == 6 and request['crystal_system'] == 'cubic'
    assert not request['crystallographic_consistency']['passed']
    assert any('晶体学一致性' in q for q in request['warnings'])
    assert finalize_request(request) == request
    claims = request['field_claims']
    crystal_claims = [q for q in claims if q['field'] == 'crystal_system']
    assert crystal_claims
    assert any('cubic' in ev['quote'] for q in crystal_claims for ev in q['evidence'])


def test_conflicting_space_group_declarations_keep_first_and_report_both():
    request = parse_text('NaCl 空间群: Fm-3m。另有描述空间群: Pnma。', use_learned=False)
    assert request['space_group'] == 225
    assert len(request['space_group_declarations']) == 2
    assert not request['crystallographic_consistency']['passed']
    assert any(q['constraint'] == 'multiple_space_group_declarations' and not q['match']
               for q in request['crystallographic_consistency']['checks'])


@pytest.mark.parametrize('text', [
    'NaCl has cubic coordination. Space group: Pnma.',
    'CaTiO3 is in the hexagonal setting of the R-3c space group.',
    'NaCl is not cubic. Space group: Pnma.',
])
def test_local_geometry_setting_and_negation_are_not_global_systems(text):
    assert not extract_crystal_systems(text)


def test_formula_name_is_not_an_explicit_prototype_constraint():
    request = parse_text('CsCl crystallizes in the orthorhombic Pnma space group.')
    assert request['crystal_system'] == 'orthorhombic'
    assert request['crystallographic_consistency']['passed']


def test_explicit_formula_named_prototype_still_has_a_template_constraint():
    request = parse_text('NaCl is CsCl-type structured. Space group: Pnma.')
    assert request['prototype'] == 'cscl'
    assert not request['crystallographic_consistency']['passed']


def test_supported_orthorhombic_perovskite_variant_preserves_input():
    request = parse_text('CsPbI3 is perovskite structured and crystallizes in the orthorhombic Pnma space group.')
    consistency = request['crystallographic_consistency']
    assert request['space_group'] == 62
    assert consistency['passed']
    assert consistency['construction_prototype'] == 'orthorhombic_perovskite'
    assert consistency['supported_variant']


def test_explicit_cubic_prototype_is_not_silently_made_orthorhombic():
    request = parse_text('CsPbI3 is cubic perovskite structured and crystallizes in the orthorhombic Pnma space group.')
    consistency = request['crystallographic_consistency']
    assert not consistency['passed']
    assert consistency['construction_prototype'] == 'perovskite'
    assert not consistency['supported_variant']


def test_supported_polar_zincblende_variant_is_not_a_false_conflict():
    request = parse_text('CuCl is zincblende structured and crystallizes in the trigonal R3m space group.')
    assert request['crystallographic_consistency']['passed']
    assert request['crystallographic_consistency']['template_space_group'] == 160


def test_old_compressed_iodine_pair_is_rejected():
    structure = Structure(Lattice.monoclinic(4.88848199, 4.28670881, 7.09693312, 100.85904937),
        ['Cs', 'I', 'I', 'I', 'Pb'], [
            [.50150257, .5, .42817889], [.75751466, .72229976, .20045829],
            [.75751466, -.72229976, .20045829], [.95091854, 0, .18628809],
            [.48868071, 0, .77714998]])
    sanity = geometry_sanity(structure)
    iodine = next(q for q in sanity['violations'] if q['elements'] == ['I', 'I'])
    assert iodine['distance_A'] == pytest.approx(1.535225, abs=1e-5)
    request = finalize_request(empty_request('CsPbI3'))
    with pytest.raises(ValueError, match='元素对距离'):
        modeling_engine.evaluate({'structure': structure, 'source': 'test'}, request)


def test_constraint_failure_is_not_fixed_by_small_cell_or_good_provenance():
    row = {'source': 'local reference database', 'source_stage': 'same_composition_reference',
        'simplicity': [1, 1, 1.], 'geometry_sanity': {'passed': True},
        'reference_evidence': {'evidence_rank': 0},
        'validation': {'accepted': False, 'penalty': 1, 'checks': [
            {'constraint': 'formula', 'match': True}, {'constraint': 'space_group', 'match': False}]}}
    assert not candidate_admission(row)['can_select']
    placeholder = deepcopy(row)
    placeholder.update(source='regular ordered packing fallback', source_stage='geometric_placeholder', fallback=True)
    assert candidate_admission(placeholder)['can_select']
    assert not candidate_admission(placeholder)['counts_as_model']
    assert rank_candidate(placeholder) < rank_candidate(row)


@pytest.mark.parametrize('missing', ['formula', 'geometry_sanity'])
def test_missing_gate_evidence_cannot_be_assumed_passed(missing):
    row = {'source': 'requested prototype', 'geometry_sanity': {'passed': True},
           'validation': {'accepted': True, 'checks': [{'constraint': 'formula', 'match': True}]}}
    if missing == 'formula':
        row['validation']['checks'] = []
    else:
        row.pop('geometry_sanity')
    assert not candidate_admission(row)['can_select']
    assert not candidate_admission(row)['eligible_model']


def test_missing_scale_completion_passes_only_known_constraints(tmp_path):
    result = modeling_engine.generate_text('CsPbI3 is cubic perovskite structured. Space group: Pm̅3m.',
        tmp_path / 'output', database_root=tmp_path / 'empty_library', search=False, export_visuals=False)
    assert result['request']['space_group'] == 221
    assert result['accepted_model_found']
    assert result['status'] == 'preliminary'
    assert 'length_scale' in result['unknown_fields']
    assert result['candidates'][0]['admission']['eligible_model']
    assert geometry_sanity(Structure.from_file(result['output']))['passed']


def test_original_cubic_description_generates_the_cubic_topology(tmp_path):
    result = modeling_engine.generate_text(ORIGINAL_CUBIC_DESCRIPTION, tmp_path / 'output',
        database_root=tmp_path / 'empty_library', search=False, export_visuals=False)
    assert not result['request']['formula_diagnostics']['multiple']
    assert result['request']['space_group'] == 221
    assert result['accepted_model_found']
    assert result['selection']['source_stage'] == 'prototype_completion'
    assert result['actual_space_group'] == 221
    assert not result['unmet_constraints']
    structure = Structure.from_file(result['output'])
    assert SpacegroupAnalyzer(structure, symprec=.01).get_space_group_number() == 221
    assert structure.lattice.a == pytest.approx(6.28, abs=.01)
    assert all(q['match'] for q in result['output_validation']['checks'])
    # Unsupported clauses still prevent a claim that all prose was verified.
    assert result['status'] == 'preliminary'
    assert result['output_validation']['unverified_terms']


def test_bad_cif_writer_fails_with_a_report_instead_of_retrying_forever(tmp_path, monkeypatch):
    monkeypatch.setattr(modeling_engine, 'cif_text', lambda structure: 'invalid CIF')
    with pytest.raises(RuntimeError, match='CIF 回读'):
        modeling_engine.generate_text('NaCl 岩盐 空间群:225 a=5.64 Å',
            tmp_path / 'output', database_root=tmp_path / 'empty_library', search=False, export_visuals=False)
    assert (tmp_path / 'output/report.json').is_file()
    assert not (tmp_path / 'output/model.cif').exists()
