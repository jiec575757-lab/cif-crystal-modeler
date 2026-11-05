"""Ranking is a retrieval heuristic, with admission still done on coordinates."""
from constraint_retrieval import element_mappings, mapping_constraint_cost, ranked_reference_mappings


def test_equal_stoichiometries_enumerate_both_element_assignments():
    assert list(element_mappings('NaCl', 'KBr')) == [
        {'Cl': 'Br', 'Na': 'K'}, {'Cl': 'K', 'Na': 'Br'}]
    assert list(element_mappings('NaCl2', 'KBr')) == []


def test_coordination_and_partner_counts_precede_source_hull_energy():
    request = {'formula': 'KBr', 'sites': [{'label': 'K1', 'element': 'K', 'coordination': 6,
                 'neighbor_elements': {'Br': 6}}], 'sharing': []}
    def row(mid, cn, hull):
        return {'material_id': mid, 'formula': 'NaCl', 'energy_above_hull': hull,
                'feature_json': {'orbits': [{'label': 'Na1', 'element': 'Na', 'coordination': cn,
                                             'neighbor_elements': {'Cl': cn}},
                                            {'label': 'Cl1', 'element': 'Cl', 'coordination': cn,
                                             'neighbor_elements': {'Na': cn}}]}}
    ranked, errors = ranked_reference_mappings([row('wrong_low_energy', 4, 0.), row('right_cn', 6, .1)], request)
    assert not errors
    assert ranked[0][1]['material_id'] == 'right_cn'
    assert ranked[0][2] == {'Na': 'K', 'Cl': 'Br'}


def test_distinct_inequivalent_sites_cannot_use_one_cached_orbit_twice():
    f = {'orbits': [{'label': 'Na1', 'element': 'Na', 'coordination': 6,
                    'neighbor_elements': {'Cl': 6}}]}
    site = {'label': 'K1', 'element': 'K', 'coordination': 6, 'neighbor_elements': {'Br': 6}}
    one = {'sites': [site], 'sharing': []}
    two = {'sites': [site, {**site, 'label': 'K2'}], 'sharing': []}
    assert mapping_constraint_cost(f, {'Na': 'K', 'Cl': 'Br'}, one) == 0
    assert mapping_constraint_cost(f, {'Na': 'K', 'Cl': 'Br'}, two) >= 100


def test_lower_bound_does_not_penalize_extra_neighbors_of_that_element():
    f = {'orbits': [{'label': 'Na1', 'element': 'Na', 'coordination': 6,
                    'neighbor_elements': {'Cl': 6}}]}
    r = {'sites': [{'label': 'K1', 'element': 'K', 'neighbor_elements': {'Br': 4},
                    'neighbor_elements_partial': True, 'neighbor_elements_lower_bounds': {'Br': 4}}]}
    assert mapping_constraint_cost(f, {'Na': 'K', 'Cl': 'Br'}, r) == 0
