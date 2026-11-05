"""Reference-first selection and honest completion under missing constraints.

Use controlled CIF libraries so energy, source evidence and local-environment
matching can be placed in deliberate competition. These are geometric/software
checks, not an experimental or thermodynamic validation of the references.
"""
from copy import deepcopy
import json
from pathlib import Path
import warnings

import pytest
from pymatgen.core import Lattice, Structure
from pymatgen.io.cif import CifParser

import modeling_engine
from candidate_policy import geometry_sanity, rank_candidate, reference_metadata
from cif_builder import build_from_description
from modeling_engine import generate_request, generate_text
from modeling_input import empty_request, finalize_request, parse_text, set_environment
from prototype_candidates import substitute_candidates
from structure_database import connect, formula_key, import_one


def insert_reference(root, description, identifier, *, theoretical=False, hull=None):
    structure = build_from_description(description).structure
    incoming = root / (identifier + '.cif'); root.mkdir(parents=True, exist_ok=True)
    structure.to(filename=str(incoming))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        record = import_one((str(incoming), str(root), 'cif'))
    assert 'row' in record, record
    values = list(record['row']); values[0] = identifier
    values[12] = 'controlled test reference'
    values[14] = hull; values[15] = int(theoretical)
    provenance = json.loads(values[20]); provenance.update(
        source=values[12], theoretical=theoretical, is_stable=hull is not None and hull <= .001,
        energy_above_hull=hull)
    values[20] = json.dumps(provenance)
    db = connect(root)
    db.execute('INSERT INTO structures VALUES (' + ','.join('?' * 22) + ')', values)
    db.commit(); db.close()
    return structure


@pytest.fixture(scope='module')
def phase_library(tmp_path_factory):
    root = tmp_path_factory.mktemp('backup_phases')
    insert_reference(root, 'NaCl 闪锌矿 空间群 216 a=5.64', 'low-energy-wrong-cn',
                     theoretical=True, hull=0.)
    insert_reference(root, 'NaCl 岩盐 空间群 225 a=5.64', 'matched-rocksalt',
                     theoretical=False, hull=.12)
    insert_reference(root, 'NaCl 氯化铯 空间群 221 a=3.5', 'simple-cscl',
                     theoretical=True, hull=.2)
    return root


def test_reference_satisfying_coordination_beats_lower_hull_and_smaller_cell(tmp_path, phase_library):
    request = empty_request('NaCl')
    set_environment(request, 'Na', {'Na': 0, 'Cl': 6}, 'octahedron')
    result = generate_request(request, tmp_path, database_root=phase_library, search=False)
    assert result['candidates'][0]['material_id'] == 'matched-rocksalt'
    assert result['selection']['source_stage'] == 'same_composition_reference'
    assert result['output_validation']['accepted']
    assert result['status'] == 'preliminary' and not result['output_validation']['complete_validation']
    assert all(not row['validation']['complete_validation'] for row in result['candidates'])
    assert len(result['candidates']) == 3 and len(result['candidate_differences']) == 2
    alternative_checks = [c for row in result['candidate_differences'] for c in row['unmet_constraints']]
    assert any(c['constraint'] == 'Na.coordination' for c in alternative_checks)
    assert any('space_group_number' in row['differences'] for row in result['candidate_differences'])
    assert 'length_scale' in result['unknown_fields'] and result['assumptions']
    assert Path(result['summary_file']).is_file()
    assert result['uncertainty']['unique_reconstruction_proven'] is False


def test_traceable_same_composition_reference_stops_extra_generation(tmp_path, phase_library, monkeypatch):
    def forbidden_build(*args, **kwargs):
        raise AssertionError('A matching reliable reference should stop later prototype generation')
    monkeypatch.setattr(modeling_engine.cif_builder, 'build', forbidden_build)
    result = generate_text('Formula: NaCl', tmp_path, database_root=phase_library, search=False)
    assert result['selected_reference']['material_id'] == 'matched-rocksalt'
    assert result['selection']['kind'] == 'provisional_completion'
    assert all(row['source_stage'] == 'same_composition_reference' for row in result['candidates'])


def test_conflicting_database_reference_is_diagnostic_only(tmp_path, phase_library, monkeypatch):
    # Disable replacement so this test isolates selection among conflicting
    # same-composition references rather than invoking a finite search.
    monkeypatch.setattr('prototype_candidates.substitute_candidates', lambda *a, **k: ([], {'generated': 0}))
    request = empty_request('NaCl'); request['space_group'] = 225
    set_environment(request, 'Na', {'Na': 0, 'Cl': 4}, 'tetrahedron')
    result = generate_request(request, tmp_path, database_root=phase_library, search=False)
    assert result['status'] == 'preliminary' and result['selection']['kind'] == 'geometric_placeholder'
    assert not result['output_validation']['accepted']
    assert not result['accepted_model_found']
    rejected = [q for q in result['candidates'] if q['source_stage'] == 'same_composition_reference']
    assert rejected and all(not q['admission']['can_select'] for q in rejected)
    assert result['candidate_admission_summary']['diagnostic_only'] >= 1
    assert result['unmet_constraints'] and Path(result['output']).is_file()
    assert formula_key(Structure.from_file(result['output']).composition) == formula_key('NaCl')
    assert result['request']['sites'][0]['coordination'] == 4
    assert result['request']['space_group'] == 225


def test_no_reference_moves_to_specified_prototype(tmp_path):
    root = tmp_path / 'empty_library'
    request = empty_request('NaCl'); request.update(prototype='rocksalt', space_group=225)
    result = generate_request(request, tmp_path / 'output', database_root=root, search=False)
    assert result['selection']['source_stage'] == 'prototype_completion'
    assert result['candidates'][0]['source'] == 'requested prototype'
    assert result['status'] == 'preliminary' and 'length_scale' in result['unknown_fields']


def test_undocumented_user_cif_does_not_suppress_matching_prototype(tmp_path):
    root = tmp_path / 'user_library'
    insert_reference(root, 'NaCl 岩盐 空间群 225 a=5.64', 'undocumented-import')
    db = connect(root)
    db.execute('UPDATE structures SET source=?,theoretical=NULL,energy_above_hull=NULL,provenance_json=?',
               ('user imported CIF', '{"source":"user imported CIF"}'))
    db.commit(); db.close()
    result = generate_text('Formula: NaCl\n结构类型:岩盐\n空间群:225\na=5.8 Å', tmp_path / 'output',
                           database_root=root, search=False)
    assert result['selection']['source_stage'] == 'prototype_completion'


def test_retrieval_failure_falls_back_and_is_reported(tmp_path, monkeypatch):
    def unavailable(*a, **k):
        raise OSError('test database unavailable')
    monkeypatch.setattr(modeling_engine, 'retrieve', unavailable)
    result = generate_text('Formula: NaCl\n结构类型:岩盐\n空间群:225', tmp_path, search=False)
    assert Path(result['output']).is_file()
    assert result['selection']['source_stage'] == 'prototype_completion'
    assert any('test database unavailable' in stage.get('error', '') for stage in result['stages'])


def test_substitution_keeps_mapping_and_withholds_reference_energy(tmp_path):
    root = tmp_path / 'source_library'
    insert_reference(root, 'MgO 岩盐 空间群 225 a=4.2', 'mgo-reference', hull=0.)
    request = empty_request('CuCl'); request['space_group'] = 225
    set_environment(request, 'Cu', {'Cu': 0, 'Cl': 6}, 'octahedron')
    rows, diagnostics = substitute_candidates(finalize_request(request), root=root)
    assert rows and diagnostics['generated'] >= 1
    assert all(formula_key(r['structure'].composition) == formula_key('CuCl') for r in rows)
    assert all(not r['reference_evidence']['energy_applies_to_candidate'] for r in rows)
    assert all(set(r['element_mapping']) == {'Mg', 'O'} for r in rows)


@pytest.mark.parametrize('extra', [
    'NaCl6 octahedral chains run parallel to the b axis.',
    'Its oxygen neighbors consist of two O(2) and two O(3) atoms.',
    'The structure contains one inequivalent Na site and one inequivalent Cl site.',
    'The ordering pattern is a zigzag alternation.',
])
def test_unimplemented_prose_is_preserved_and_prevents_full_success(extra, tmp_path, phase_library):
    text = 'Formula: NaCl\n空间群:225\na=5.64 Å\n' + extra
    request = parse_text(text)
    assert any(s['text'].rstrip('.') == extra.rstrip('.') for s in request['text_review']['pending_sentences'])
    assert finalize_request(request) == request  # No duplicate pending terms.
    result = generate_request(request, tmp_path, database_root=phase_library, search=False)
    assert result['pending_sentences'] and result['selection']['kind'] == 'pending_verification'
    assert result['status'] == 'preliminary' and not result['output_validation']['complete_validation']
    assert extra.rstrip('.') in Path(result['summary_file']).read_text()


def test_explicit_sharing_quantity_is_checked_against_final_request():
    request = parse_text('Formula: NaCl\nNaCl6 octahedra share three edges with neighboring NaCl6 octahedra.')
    assert request['sharing'][0]['counts']['edge-sharing'] == 3
    assert not request['text_review']['pending_sentences']
    request['sharing'][0]['counts']['edge-sharing'] = None
    revised = finalize_request(request)
    assert any('连接数量' in reason for sentence in revised['text_review']['pending_sentences']
               for reason in sentence['reasons'])


def test_formula_and_element_distance_are_hard_gates():
    request = finalize_request(empty_request('NaCl'))
    wrong_composition = Structure(Lattice.cubic(5.64), ['K', 'Cl'], [[0, 0, 0], [.5, .5, .5]])
    with pytest.raises(ValueError, match='组成'):
        modeling_engine.evaluate({'structure': wrong_composition, 'source': 'test'}, request)
    clash = Structure(Lattice.cubic(4.), ['Na', 'Cl'], [[0, 0, 0], [.25, 0, 0]])
    assert not geometry_sanity(clash)['passed']
    with pytest.raises(ValueError, match='元素对距离'):
        modeling_engine.evaluate({'structure': clash, 'source': 'test'}, request)
    self_clash = Structure(Lattice.cubic(1.), ['Cs'], [[0, 0, 0]])
    assert not geometry_sanity(self_clash)['passed']


def test_written_cif_has_unique_labels_and_same_composition(tmp_path, phase_library):
    result = generate_text('Formula: NaCl\n空间群: 225\na=5.64 Å', tmp_path,
                           database_root=phase_library, search=False)
    parser = CifParser(result['output']); blocks = parser.as_dict()
    labels = next(iter(blocks.values()))['_atom_site_label']
    assert len(labels) == len(set(labels))
    assert formula_key(Structure.from_file(result['output']).composition) == formula_key('NaCl')


def test_reference_evidence_is_not_inherited_after_scaling(tmp_path, phase_library):
    result = generate_text('Formula: NaCl\n空间群:225\na=6.0 Å', tmp_path,
                           database_root=phase_library, search=False)
    selected = result['selected_reference']
    assert selected['material_id'] == 'matched-rocksalt'
    assert selected['experimental_origin_flag']
    assert result['candidates'][0]['reference_modified']
    assert selected['energy_applies_to_candidate'] is False
    assert any('未重新计算' in note for note in result['assumptions'])


def test_reference_evidence_precedes_simplicity_after_constraint_match():
    row = {'source': 'local reference database', 'source_stage': 'same_composition_reference',
           'material_id': 'experimental-reference', 'simplicity': [20, 10, 2.],
           'geometry_sanity': {'passed': True},
           'reference_evidence': reference_metadata({'source': 'verified source', 'theoretical': False}),
           'validation': {'accepted': True, 'penalty': 0, 'checks': [{'constraint': 'formula', 'match': True}]}}
    simple = deepcopy(row); simple['material_id'] = 'simple-theory'; simple['simplicity'] = [2, 2, 1.]
    simple['reference_evidence'] = reference_metadata({'source': 'verified calculation', 'theoretical': True,
                                                     'energy_above_hull': 0.})
    assert rank_candidate(row) < rank_candidate(simple)


def test_unverified_user_import_is_traceable_but_not_a_documented_reference():
    evidence = reference_metadata({'source': 'user imported CIF', 'source_sha256': 'hash',
                                   'provenance_json': '{"source": "user imported CIF"}'})
    assert evidence['traceable_source']
    assert not evidence['reference_reliability_documented'] and evidence['evidence_rank'] == 3


def test_last_resort_is_marked_geometry_placeholder(tmp_path):
    result = generate_text('Formula: HHeLiBeBCNOFNe', tmp_path / 'output',
                           database_root=tmp_path / 'empty_library', search=False)
    assert result['selection']['kind'] == 'geometric_placeholder'
    assert result['status'] == 'preliminary' and result['backup_used']
    assert result['uncertainty']['energy_or_phonons_recomputed'] is False
    assert result['output_validation']['unverified_terms']
