"""Reject local counts hidden by symmetry averaging or export normalization."""
from copy import deepcopy

import pytest
from pymatgen.analysis.local_env import CrystalNN
from pymatgen.core import Lattice, Structure

import modeling_engine
from cif_builder import build_from_description
from constraints import check_candidate
from modeling_input import empty_request, finalize_request, parse_text
from mp_coordination_benchmark import alternative_neighbors
from structure_features import FEATURE_VERSION, extract_features, validation_features


@pytest.fixture(scope='module')
def rocksalt():
    structure = build_from_description('NaCl 岩盐 空间群 225 a=5.64').structure
    return structure, extract_features(structure)


def local_request():
    request = parse_text('NaCl crystallizes in the Fm-3m space group. '
                         'Na is bonded to six Cl atoms.', use_learned=False)
    # The prose names a complete ligand list but does not explicitly state CN;
    # set it here so these tests target candidate admission, not CN extraction.
    request['sites'][0]['coordination'] = 6
    return finalize_request(request)


def test_every_equivalent_atom_has_a_saved_count_environment(rocksalt):
    structure, features = rocksalt
    for orbit in features['orbits']:
        atoms = orbit['per_atom_environments']
        assert sorted(q['site_index'] for q in atoms) == orbit['indices']
        expected_ligand = 'Cl' if orbit['element'] == 'Na' else 'Na'
        assert all(q['coordination'] == 6 and q['neighbor_elements'] == {expected_ligand: 6}
                   for q in atoms)
        assert orbit['coordination_consistent_across_orbit']
        assert orbit['neighbor_elements_consistent_across_orbit']
    assert check_candidate(features, local_request())['accepted']


def test_equivalent_atom_disagreement_cannot_hide_behind_first_atom(rocksalt, monkeypatch):
    structure, _ = rocksalt
    original = CrystalNN.get_nn_info
    na_indices = [i for i, site in enumerate(structure) if site.specie.symbol == 'Na']
    assert len(na_indices) > 1
    bad_index = na_indices[-1]

    def inconsistent_neighbors(self, crystal, index):
        result = original(self, crystal, index)
        return result[:-1] if index == bad_index else result

    monkeypatch.setattr(CrystalNN, 'get_nn_info', inconsistent_neighbors)
    features = extract_features(structure)
    na = next(orbit for orbit in features['orbits'] if orbit['element'] == 'Na')
    assert na['coordination'] == 6
    assert not na['coordination_consistent_across_orbit']
    check = check_candidate(features, local_request())
    assert not check['accepted']
    assert any(not q['match'] and q['constraint'] == 'Na.coordination_consistent_across_orbit'
               for q in check['checks'])


def test_fallback_neighbor_method_cannot_validate_explicit_counts(rocksalt, monkeypatch):
    structure, _ = rocksalt

    def unavailable(*args, **kwargs):
        raise ValueError('test unavailable neighbor method')

    monkeypatch.setattr(CrystalNN, 'get_nn_info', unavailable)
    features = extract_features(structure)
    # The distance shell has the correct number, but is not the required method.
    assert all(orbit['coordination'] == 6 for orbit in features['orbits'])
    check = check_candidate(features, local_request())
    assert not check['accepted']
    assert any(not q['match'] and q['constraint'] == 'Na.neighbor_method_supported'
               for q in check['checks'])
    assert check_candidate(features, finalize_request(empty_request('NaCl')))['accepted']


def test_old_feature_cache_is_recomputed(rocksalt):
    structure, features = rocksalt
    stale = deepcopy(features)
    stale['feature_version'] = 'crystalnn-periodic-v2-angles'
    for orbit in stale['orbits']:
        orbit['coordination'] = 99
    recomputed, convention = validation_features(structure, cached_features=stale)
    assert not convention['cached_features_used']
    assert recomputed['feature_version'] == FEATURE_VERSION
    assert all(orbit['coordination'] == 6 for orbit in recomputed['orbits'])


def test_final_coordinates_cannot_pass_using_comparison_cell_counts(rocksalt, monkeypatch):
    structure, features = rocksalt
    raw = deepcopy(features)
    na = next(orbit for orbit in raw['orbits'] if orbit['element'] == 'Na')
    na['coordination'] = 5
    na['neighbor_elements'] = {'Cl': 5}
    monkeypatch.setattr(modeling_engine, 'validation_features',
                        lambda *args, **kwargs: (deepcopy(features), {'test': True}))
    monkeypatch.setattr(modeling_engine, 'extract_features', lambda *args, **kwargs: raw)
    row = modeling_engine.evaluate({'structure': structure.copy(), 'source': 'test'}, local_request())
    assert not row['validation']['accepted']
    checks = {q['constraint']: q for q in row['validation']['checks']}
    assert checks['Na.coordination']['match']
    assert not checks['input_coordinates.Na.coordination']['match']


def test_empty_alternative_distance_shell_is_recorded_without_aborting():
    isolated = Structure(Lattice.cubic(30), ['He'], [[0, 0, 0]])
    result = alternative_neighbors(isolated)
    assert len(result['sites']) == 1
    assert result['sites'][0]['coordination'] is None
    assert result['sites'][0]['error']
