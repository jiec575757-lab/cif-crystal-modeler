"""Interactive schema/reader contract and meaningful CIF generation checks."""
from pathlib import Path
import json
import pytest
from pymatgen.core import Composition,Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from modeling_catalog import GEOMETRIES,prototype_choices,ideal_angles
from modeling_input import (parse_text,empty_request,set_environment,finalize_request,validate_formula,request_summary)
from modeling_engine import generate_request,generate_text,minimum_periodic_distance
from structure_database import formula_key


def test_keyword_environments_are_directed_and_unknown_is_not_zero():
    r=empty_request('CaF2')
    set_environment(r,'Ca',{'Ca':0,'F':8},'cube')
    set_environment(r,'F',{'Ca':4,'F':None},'tetrahedron')
    r=finalize_request(r)
    assert not r['warnings']
    assert r['sites'][0]['coordination']==8
    assert 'coordination' not in r['sites'][1]
    assert r['sites'][1]['neighbor_elements']=={'Ca':4}
    bad=empty_request('CaF2');set_environment(bad,'Ca',{'F':4});set_environment(bad,'F',{'Ca':4})
    assert any('INCONSISTENT' in s for s in finalize_request(bad)['warnings'])


@pytest.mark.parametrize('text',[
    'Na周围有六个Cl原子，形成八面体。',
    'Na is bonded to six equivalent Cl atoms to form NaCl6 octahedra.',
    'Na 的近邻有 6 个 Cl，形状为 octahedral。',
])
def test_bilingual_coordination(text):
    r=parse_text('化学式: NaCl\n'+text)
    q=next(s for s in r['sites'] if s['element']=='Na')
    assert q['neighbor_elements']['Cl']==6 and q['shape']=='octahedron'


def test_partial_environment_does_not_invent_total_coordination():
    r=parse_text('化学式: Sr2MnSbO6\nMn周围有六个O原子。')
    assert 'coordination' not in r['sites'][0]
    assert r['sites'][0]['neighbor_elements_partial']


def test_decimal_bond_length_is_not_a_count_distribution():
    r=parse_text('化学式: NaCl\nNa-Cl键长为2.82 Å。')
    assert r['sites'][0]['bond_ranges']['Cl']==[2.82,2.82]
    assert not r['sites'][0].get('bond_distributions')


def test_units_ranges_and_missing_space_group():
    r=parse_text('化学式: NaCl\n空间群未知\na=0.564 nm\nNa-Cl键长范围: 280-284 pm')
    assert r['space_group'] is None
    assert r['lattice']['a']==pytest.approx(5.64)
    assert r['sites'][0]['bond_ranges']['Cl']==pytest.approx([2.8,2.84])


def test_multiple_bonds_do_not_include_lattice_or_other_pairs():
    text='Chemical formula is Sr2MnSbO6. same ordered Fm-3m double perovskite, a=8 Angstrom oxygen 24e x=0.24 (Mn-O 1.92 Angstrom Sb-O 2.08 Angstrom), Sr CN12, B sites CN6, corner-sharing no tilt.'
    r=parse_text(text)
    bonds={s['element']:s.get('bond_ranges',{}) for s in r['sites']}
    assert r['lattice']['a']==8
    assert bonds['Mn']['O']==pytest.approx([1.92,1.92])
    assert bonds['Sb']['O']==pytest.approx([2.08,2.08])
    suffix=parse_text('Formula: NaCl\nNa-Cl bond length 2.82 Å, a=5.64 Å')
    assert suffix['sites'][0]['bond_ranges']['Cl']==pytest.approx([2.82,2.82])
    unrelated=parse_text('Formula: NaCl\na=5.64 Å, Na-Cl bond length unknown')
    assert not any(s.get('bond_ranges') for s in unrelated['sites'])


def test_chinese_no_tilt_conflicts_with_nonzero_angle():
    r=parse_text('化学式:Sr2MnSbO6\n空间群:225\n没有八面体倾斜。octahedral tilt=12 degree.')
    assert r['base_spec']['constraints']['tilt']=='none'
    assert any('INCONSISTENT' in w for w in r['warnings'])
    assert any('contradictory' in w for w in r['unverified_terms'])


def test_valid_formula_supports_ten_elements_and_rejects_more():
    assert len(validate_formula('HHeLiBeBCNOFNe')[1])==10
    with pytest.raises(ValueError,match='10'):validate_formula('HHeLiBeBCNOFNeNa')


def test_geometries_match_coordination_and_catalog_is_broad():
    for key,(_,cn,_) in GEOMETRIES.items():assert len(ideal_angles(key))==cn*(cn-1)//2
    assert len(prototype_choices())>250


def test_cucl_original_prose_checks_space_group_and_split_bonds(tmp_path):
    text=(Path(__file__).resolve().parents[2]/'txt/CuCl').read_text()
    r=parse_text(text)
    assert r['sites'][0]['bond_distributions']['Cl']==[{'count':3,'distance':2.31},{'count':1,'distance':2.34}]
    result=generate_request(r,tmp_path,search=False)
    assert result['status']=='success'
    cif=Structure.from_file(result['output'])
    assert SpacegroupAnalyzer(cif,symprec=.01).get_space_group_number()==160
    assert formula_key(cif.composition)==formula_key('CuCl')
    distances=sorted(n.nn_distance for n in cif.get_neighbors(cif[0],2.5) if n.specie.symbol=='Cl')
    assert distances==pytest.approx([2.31,2.31,2.31,2.34],abs=.002)
    assert all(q['match'] for q in result['output_validation']['checks'])


def test_formula_only_generates_and_records_assumptions(tmp_path):
    result=generate_text('化学式: NaCl\n其余信息未知。',tmp_path,search=False)
    assert Path(result['output']).exists() and result['assumptions']
    assert formula_key(Structure.from_file(result['output']).composition)==formula_key('NaCl')
    assert 'space_group' in result['unknown_fields']


def test_conflicting_symmetry_still_outputs_preliminary(tmp_path):
    result=generate_text('化学式: NaCl\n空间群: Pnma (No. 225)',tmp_path,search=False)
    assert result['status']=='preliminary' and Path(result['output']).exists()
    assert any(q['constraint']=='description_consistency' for q in result['unmet_constraints'])


def test_missing_ten_element_model_preserves_formula(tmp_path):
    result=generate_text('Formula: HHeLiBeBCNOFNe',tmp_path,search=False)
    assert result['status']=='preliminary'
    cif=Structure.from_file(result['output'])
    assert formula_key(cif.composition)==formula_key('HHeLiBeBCNOFNe')
    assert minimum_periodic_distance(cif)>.6
    assert result['output_validation']['unverified_terms']


def test_fractional_composition_has_explicit_occupancy_fallback(tmp_path):
    result=generate_text('化学式: Na0.999Li0.001Cl',tmp_path,search=False)
    assert result['status']=='preliminary'
    cif=Structure.from_file(result['output'])
    assert not cif.is_ordered
    assert formula_key(cif.composition)==formula_key('Na0.999Li0.001Cl')
    assert '占据' in '\n'.join(result['assumptions'])


def test_impossible_tiny_cell_does_not_crash_or_claim_success(tmp_path):
    result=generate_text('化学式: NaCl\n空间群: 225\na=0.2 Å',tmp_path,search=False)
    assert Path(result['output']).exists() and result['status']=='preliminary'
    assert minimum_periodic_distance(Structure.from_file(result['output']))>.6


def test_neighbor_carbon_and_boron_do_not_become_cell_axes():
    text='''Formula: K3Cu(CN)4
空间群: R3c (No. 161)
Lattice: a=9.89926618, b=9.89926618, c=17.12357435, alpha=90, beta=90, gamma=120
Site constraint: Cu1 element=Cu Wyckoff=6a CN=4 neighbors=C:4 bonds=C:1.94581-1.96015;
'''
    r=parse_text(text)
    assert r['lattice']['c']==pytest.approx(17.12357435)
    assert len(r['sites'])==1 and r['sites'][0]['neighbor_elements']=={'C':4}
    inventory=parse_text('Formula: BC\nFor B1, the first-shell inventory lists C:4, CN=4.')
    assert inventory['lattice'] is None and inventory['sites'][0]['label']=='B1'
    upper=parse_text('Formula: NaCl\nLattice: A=B=C=5.64')
    assert upper['lattice']=={'a':5.64,'b':5.64,'c':5.64}


def test_learned_inventory_identifies_center_before_neighbor_counts():
    text='Formula: CsCl\nFor Cs1, the first-shell inventory lists Cl:8, CN=8.'
    parsed=parse_text(text)
    assert parsed['sites'][0]['label']=='Cs1'
    assert parsed['sites'][0]['neighbor_elements']=={'Cl':8}
    assert parsed['sites'][0]['coordination']==8
    # This wording is handled by the trained router, demonstrating integration.
    assert not parse_text(text,use_learned=False)['sites']


def test_explicit_zero_environment_and_summary_preserve_details():
    r=parse_text('化学式: He\nHe1周围有, 总配位数为0。')
    assert r['sites'][0]['neighbor_elements']=={} and r['sites'][0]['coordination']==0
    r=parse_text((Path(__file__).resolve().parents[2]/'txt/CuCl').read_text())
    summary=request_summary(r)
    assert '3×2.31 Å' in summary and '1×2.34 Å' in summary and '数量未知' in summary


def test_polygonal_and_mixed_ligand_sharing_is_not_claimed_complete():
    r=empty_request('CaF2');set_environment(r,'Ca',{'Ca':0,'F':8},'cube')
    r['sharing']=[{'center_element':'Ca','partner_element':'Ca','ligand':'F','counts':{'face-sharing':None}}]
    assert any('polygonal' in q for q in finalize_request(r)['unverified_terms'])


@pytest.mark.parametrize('optional',[
    '空间群: 999\nNa周围有六个Cl原子。',
    'a=5\na=6\nNa周围有六个Cl原子。',
    'a=-2\nNa周围有六个Cl原子。',
])
def test_invalid_optional_information_preserves_composition_and_other_constraints(optional):
    r=parse_text('Formula: NaCl\n'+optional)
    assert r['formula']=='NaCl'
    assert next(s for s in r['sites'] if s['element']=='Na')['neighbor_elements']=={'Cl':6}
    assert r['unverified_terms']


def test_invalid_optional_information_still_saves_preliminary_cif(tmp_path):
    result=generate_text('Formula: NaCl\n空间群: 999\nNa周围有六个Cl原子。',tmp_path,search=False)
    assert result['status']=='preliminary' and Path(result['output']).is_file()
    assert formula_key(Structure.from_file(result['output']).composition)==formula_key('NaCl')


def test_multiple_formulas_use_first_and_record_warning():
    request=parse_text('NaCl and CuBr have different environments.')
    assert request['formula']=='NaCl'
    assert [q['formula'] for q in request['formula_diagnostics']['candidates']]==['NaCl','CuBr']
    assert any('MULTIPLE_FORMULAS' in w for w in request['warnings'])


def test_elliptical_mixed_sharing_and_irregular_geometry_are_preserved():
    r=parse_text((Path(__file__).resolve().parents[2]/'txt/PbS').read_text())
    modes={m for q in r['sharing'] for m in q['counts']}
    assert modes=={'corner-sharing','edge-sharing'}
    request=empty_request('CuCl');set_environment(request,'Cu',{'Cl':4},'none')
    request=finalize_request(request)
    assert request['sites'][0]['geometry_preference']=='irregular'
    assert any('不形成规则多面体' in s for s in request['unverified_terms'])
