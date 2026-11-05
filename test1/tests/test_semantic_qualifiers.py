"""Negation, comparisons, alternative shapes and network scope regressions."""
from copy import deepcopy

import pytest

from constraints import check_candidate
from modeling_input import finalize_request, parse_text
from semantic_qualifiers import geometry_mentions
from hybrid_text import column_key


def atom(request, element):
    return next(s for s in request['sites'] if s['element']==element)


@pytest.mark.parametrize('header', ['配位数 CN', 'CN 配位数', 'Coordination number CN',
                                   'CN Coordination number', '配位数（CN）'])
def test_bilingual_coordination_heading_is_one_exact_field(header):
    from text_normalization import normalize_text
    assert column_key(normalize_text(header)) == 'coordination'


@pytest.mark.parametrize('header', ['average CN', '平均配位数 CN', 'weighted coordination number'])
def test_average_or_weighted_heading_is_not_an_integer_total(header):
    assert column_key(header) is None


@pytest.mark.parametrize('headers,prose', [
    ('元素 | Wyckoff | 多重度 | 配位数 CN | 配位壳层',
     'Mg 中心4配位，几何为四面体或平面四方形，明显畸变：与最接近的三角锥形序参量仅0.271。'),
    ('Element | Wyckoff | Multiplicity | CN | Coordination shell',
     'Mg-centred 4-coordinate polyhedron: geometry tetrahedral or square planar, strongly distorted '
     'with respect to the closest reference motif trigonal pyramidal.'),
])
def test_multisite_table_cn_and_shell_resolve_the_qualified_geometry(headers,prose):
    original = ('Formula: MgO\n| ' + headers + ' |\n|---|---|---|---|---|\n'
                '| Mg | a | 1 | 4 | O×4 |\n| Mg | b | 1 | 6 | O×6 |\n'
                '| O | c | 2 | 5 | Mg×5 |\n' + prose)
    r = parse_text(original, use_learned=False)
    sites = {s['label']: s for s in r['sites']}
    assert set(sites) == {'Mg1', 'Mg2', 'O1'}
    assert [sites[k]['coordination'] for k in ('Mg1','Mg2','O1')] == [4,6,5]
    assert sites['Mg1']['neighbor_elements'] == {'O':4}
    assert sites['Mg2']['neighbor_elements'] == {'O':6}
    g = sites['Mg1']['geometry_observations'][0]
    assert g['candidates'] == ['tetrahedron','square_planar']
    assert g['comparison_references'] == ['trigonal_pyramid']
    assert 'geometry_observations' not in sites['Mg2']
    assert r['consistency_check']['consistent']
    for claim in r['field_claims']:
        for ev in claim['evidence']:
            assert original[ev['start']:ev['end']] == ev['quote']


@pytest.mark.parametrize('prose', [
    'Li2MnBr4 crystallizes in the Cmmm space group. Li(1) is bonded to two Br(2) and four Br(1) atoms.',
    'Li2MnBr4 crystallizes in the Cmmm space group, with Li(1) and Br(2) sites.',
    'Li2MnBr4 空间群为 Cmmm；Li(1)周围有6个Br(2)原子。',
])
def test_site_identifiers_do_not_become_space_group_numbers(prose):
    import cif_builder
    group, evidence = cif_builder.extract_space_group(prose)
    assert group == 'Cmmm'
    assert all(item['number'] is None for item in evidence)


def test_prototype_generation_uses_grounded_constraints_not_legacy_summaries(tmp_path):
    from modeling_engine import generate_request, prototype_build_spec
    from pymatgen.core import Structure
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    r = parse_text('Formula: NaCl\nStructure type: rock salt\nSpace group: Fm-3m (No. 225)\n'
                   'a=5.64 Å\nNa is surrounded by six Cl atoms in a distorted octahedron.',
                   use_learned=False)
    # The old element-level reader can leave such summaries after interpreting
    # a comparison or multiple inequivalent sites. They must not gate build().
    r['base_spec']['constraints'].update(coordination={'Na':4}, connectivity='face-sharing')
    unchanged = deepcopy(r['base_spec'])
    result = generate_request(r, tmp_path/'result', search=False, database_root=tmp_path/'empty_db')
    assert result['selected_source'] == 'requested prototype'
    assert SpacegroupAnalyzer(Structure.from_file(result['output']), symprec=.01).get_space_group_number() == 225
    assert not result['unmet_constraints']
    assert r['base_spec'] == unchanged
    base = prototype_build_spec(r)
    assert 'coordination' not in base['constraints'] and 'connectivity' not in base['constraints']


def test_prototype_preparation_retains_explicit_build_parameters():
    from modeling_engine import prototype_build_spec
    from modeling_input import empty_request
    r = empty_request('Sr2MnSbO6')
    r['base_spec'].update(oxygen_x=.24, parameters={'x':.24}, element_roles={'B1':'Mn'})
    r['base_spec']['constraints'] = {'coordination':{'Mn':6}, 'ordering':'rock-salt ordered B-site',
                                    'tilt':'none', 'oxygen_x':.24}
    b = prototype_build_spec(r)
    assert b['constraints'] == {'ordering':'rock-salt ordered B-site','tilt':'none','oxygen_x':.24}
    for key in ('oxygen_x','parameters','element_roles'):
        assert b[key] == r['base_spec'][key]


@pytest.mark.parametrize('text,basis,excluded', [
    ('MP standard primitive setting, not the conventional cell', 'primitive', ['conventional']),
    ('not the conventional cell', 'unspecified', ['conventional']),
    ('not primitive but conventional cell', 'conventional', []),
    ('not the primitive cell but the conventional cell', 'conventional', ['primitive']),
    ('Neither the primitive cell nor the conventional cell is used.', 'unspecified', ['primitive','conventional']),
    ('This is not only a primitive cell, but also the input cell.', 'primitive', []),
    ('MP标准原胞，并非惯用胞。', 'primitive', ['conventional']),
    ('不是常规胞，而是原胞。', 'primitive', ['conventional']),
    ('常规胞未使用。', 'unspecified', ['conventional']),
    ('The conventional cell is not used.', 'unspecified', ['conventional']),
])
def test_cell_negation_is_local_and_does_not_infer_the_opposite(text,basis,excluded):
    r=parse_text('Formula: NaCl\n'+text, use_learned=False)
    assert r['cell']['basis']==basis
    assert r['cell'].get('excluded_bases',[])==excluded
    assert not any(q['field']=='cell.basis' for q in r['extraction_conflicts'])


def test_explicit_cell_contradictions_still_remain():
    r=parse_text('Formula: NaCl\nPrimitive cell.\nConventional cell.', use_learned=False)
    assert any(q['field']=='cell.basis' for q in r['extraction_conflicts'])
    r=parse_text('Formula: NaCl\nPrimitive cell.\nNot the primitive cell.', use_learned=False)
    assert any('同时被肯定和否定' in w for w in r['warnings'])


@pytest.mark.parametrize('text', [
    'Mg1 中心 4 配位多面体（配体 O）：几何为四面体（或平面四方形）'
    '（相对理想构型明显畸变：与最接近的三角锥形序参量仅 0.271）。',
    'Mg1-centred 4-coordinate polyhedron (ligands O): geometry tetrahedral (or square planar) '
    '(strongly distorted: order parameter only 0.271 with respect to the closest reference motif trigonal pyramidal).',
])
def test_comparison_motif_does_not_override_actual_coordination(text):
    r=parse_text('Formula: MgO\n'+text, use_learned=False)
    s=atom(r,'Mg');g=s['geometry_observations'][0]
    assert s['coordination']==4 and 'shape' not in s
    assert g['candidates']==['tetrahedron','square_planar']
    assert g['comparison_references']==['trigonal_pyramid']
    assert r['consistency_check']['consistent']
    assert '比较对象，不是实际构型' in r['reading_report']['effective_text']
    assert r['text_review']['pending_sentences']


@pytest.mark.parametrize('text', [
    'Mg1 is compared with a trigonal pyramidal reference motif.',
    'Mg1: 比较参考构型为三角锥形。',
])
def test_reference_only_cannot_fill_unknown_shape_or_coordination(text):
    r=parse_text('Formula: MgO\n'+text, use_learned=False)
    s=atom(r,'Mg')
    assert s.get('coordination') is None and 'shape' not in s
    assert s['geometry_observations'][0]['comparison_references']==['trigonal_pyramid']


@pytest.mark.parametrize('text,shapes,qualifier', [
    ('Sn1 中心 6 配位，几何为八面体/三棱柱，明显畸变。', ['octahedron','trigonal_prism'], 'alternatives'),
    ('Sn1 is six-coordinate, geometry octahedral / trigonal prismatic, strongly distorted.', ['octahedron','trigonal_prism'], 'distorted'),
    ('Sn1 is surrounded by six O atoms in a distorted octahedron.', ['octahedron'], 'distorted'),
    ('Sn1 is six-coordinate, geometry octahedral (assigned from the coordination number).', ['octahedron'], 'inferred_from_coordination'),
    ('Sn1总配位数为6，仅按配位数推定为八面体。', ['octahedron'], 'inferred_from_coordination'),
    ('Sn1 is six-coordinate, possibly octahedral.', ['octahedron'], 'uncertain'),
])
def test_qualified_shapes_are_advisory(text,shapes,qualifier):
    r=parse_text('Formula: SnO\n'+text, use_learned=False)
    s=atom(r,'Sn');g=s['geometry_observations'][0]
    assert s['coordination']==6 and 'shape' not in s
    assert g['candidates']==shapes and qualifier in g['qualifiers']
    assert r['consistency_check']['consistent']
    assert any(q['field'].startswith('sites.') and q['status']=='partial' for q in r['field_claims'])


@pytest.mark.parametrize('text', [
    'Mg1 is four-coordinate and trigonal pyramidal.',
    'Mg1总配位数为4，明确形成三角锥形。',
])
def test_unqualified_impossible_shape_is_not_silently_softened(text):
    r=parse_text('Formula: MgO\n'+text, use_learned=False)
    assert atom(r,'Mg')['shape']=='trigonal_pyramid'
    assert not r['consistency_check']['consistent']


def test_negated_shape_is_not_a_positive_shape_or_a_blanket_irregular_claim():
    r=parse_text('Formula: SnO\nSn1 is not an octahedron, but a trigonal prism.', use_learned=False)
    s=atom(r,'Sn')
    assert s['shape']=='trigonal_prism' and s['coordination']==6
    assert s['geometry_observations'][0]['excluded_shapes']==['octahedron']
    assert r['text_review']['pending_sentences']
    assert 'geometry_preference' not in s
    r=parse_text('Formula: SnO\nSn1 is not an octahedron.', use_learned=False)
    assert atom(r,'Sn').get('coordination') is None and 'shape' not in atom(r,'Sn')


def test_longer_overlapping_shape_names_do_not_create_false_alternatives():
    assert [h['shape'] for h in geometry_mentions('三帽三棱柱')]==['tricapped_trigonal_prism']
    assert [h['shape'] for h in geometry_mentions('bicapped trigonal prismatic')]==['bicapped_trigonal_prism']
    assert [h['shape'] for h in geometry_mentions('cuboctahedral')]==['cuboctahedron']


def test_fullwidth_site_identifier_does_not_create_a_second_material_or_site():
    r=parse_text('化学式: MgO\nMg（1）中心4配位，几何为四面体或平面四方形。',use_learned=False)
    assert [s['label'] for s in r['sites']]==['Mg1']
    assert not r['formula_diagnostics']['multiple']


def test_grounded_unnumbered_environment_is_not_merged_into_a_later_site():
    r=parse_text('Formula: MgO\nMg: CN=4.\nMg(1) is six-coordinate.',use_learned=False)
    assert {s['label']:s['coordination'] for s in r['sites']}=={'Mg':4,'Mg1':6}


@pytest.mark.parametrize('text', [
    'Bonding dimensionality: intercalated ion - 3D framework with mobile ions.',
    '化学键连通维度：intercalated ion - 三维骨架 + 可迁移离子。',
    'The term three-dimensional framework means a classification label.',
    '整体可能为三维网络。',
])
def test_network_explanation_does_not_enforce_a_whole_graph_dimension(text):
    r=parse_text('Formula: NaCl\n'+text, use_learned=False)
    assert 'graph_dimension' not in r and r['network_annotations']
    assert r['network_annotations'][0]['dimensions']==[3]
    assert r['text_review']['pending_sentences']
    assert '网络说明（未转成整体维度硬约束）' in r['reading_report']['effective_text']


@pytest.mark.parametrize('text,dim', [('整体为三维网络。',3),('The overall network is two-dimensional.',2),
                                    ('The whole network is not 3D but 2D.',2)])
def test_explicit_whole_network_dimension_remains_a_hard_condition(text,dim):
    r=parse_text('Formula: NaCl\n'+text, use_learned=False)
    assert r['graph_dimension']==dim
    assert 'CrystalNN' in r['graph_dimension_basis']


def test_local_layers_and_global_dimension_remain_separate():
    r=parse_text('Formula: FeO\nFe1八面体形成二维层。\n整体为三维网络。',use_learned=False)
    assert r['graph_dimension']==3
    assert r['semantic_networks'][0]['dimension']==2


def test_new_advisory_claims_keep_source_slices_and_refresh_after_edits():
    original='# **MgO**\nMg（1）中心4配位，几何为四面体或平面四方形，明显畸变。'
    r=parse_text(original,use_learned=False)
    for q in r['field_claims']:
        for ev in q['evidence']:
            assert original[ev['start']:ev['end']]==ev['quote']
    assert finalize_request(r)==r
    changed=deepcopy(r)
    atom(changed,'Mg').pop('geometry_observations')
    changed=finalize_request(changed)
    assert any(q['request_validation']=='missing' for q in changed['field_claims'] if '.geometry_observations.' in q['field'])


def test_candidate_reports_advisory_angles_without_ideal_shape_rejection():
    # Intentionally nonideal six-neighbour angles; chemistry is checked by
    # separate integration tests, so this isolates the qualified constraint.
    features={'formula':'SnO','space_group_number':1,'lattice':{},'nsites':2,
              'sharing':[],'networks':[],'periodic_graph_components':[{'dimension':1}],
              'orbits':[{'label':'Sn1','element':'Sn','coordination':6,'neighbor_elements':{'O':6},
                         'neighbor_sites':{},'wyckoff':'1a','bond_ranges':{},
                         'pair_angles_degrees':[75.]*15}]}
    r=parse_text('Formula: SnO\nSn1 is surrounded by six O atoms in a distorted octahedron.\n'
                 'Bonding dimensionality: intercalated ion - 3D framework with mobile ions.',use_learned=False)
    validation=check_candidate(features,r)
    assert validation['accepted']
    assert not validation['complete_validation']
    assert not any(q['constraint'].endswith('shape_angle_rms') or q['constraint']=='whole_graph_dimension' for q in validation['checks'])
    assert len(validation['advisory_checks'])==2
    assert all(not q['affects_acceptance'] for q in validation['advisory_checks'])
