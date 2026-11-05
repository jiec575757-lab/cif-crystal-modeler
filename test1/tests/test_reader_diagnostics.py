"""Decorated user prose must preserve scientific constraints and visible gaps."""
from pathlib import Path

import pytest

import cif_builder
from input_reading import STANDARD_EXAMPLE, reading_summary, save_reading_files
from modeling_input import empty_request, finalize_request, normalize_text, parse_text


def test_multiple_formula_order_is_original_order_even_with_later_formula_label():
    request = parse_text('NaCl and CuBr are examples. 化学式: MgO\n空间群: 225')
    assert request['formula'] == 'NaCl'
    assert [q['formula'] for q in request['formula_diagnostics']['candidates']] == ['NaCl', 'CuBr', 'MgO']
    assert any('MULTIPLE_FORMULAS' in w for w in request['warnings'])


def test_local_polyhedron_site_labels_and_acronyms_are_not_materials():
    request = parse_text('''Formula: Sr2MnSbO6
Mn周围有六个O原子，形成MnO6八面体。
Sb周围有六个O原子，形成SbO6八面体。
LiBr6/MnBr6 octahedral framework.
P2O7 diphosphate group.
Mn-O键长: 1.92 Å。Sb-O键长: 2.08 Å。
CN=6。输出格式为CIF。''')
    assert not request['formula_diagnostics']['multiple']


@pytest.mark.parametrize('label', ['Fe1', 'Fe(1)'])
def test_chinese_indexed_coordination_shell_is_not_a_second_material(label):
    request = parse_text(f'化学式: FeOF\n{label}的第一配位壳层包含4个O原子和2个F原子，总配位数是6。')
    assert request['formula'] == 'FeOF'
    assert not request['formula_diagnostics']['multiple']


def test_markdown_single_element_and_section_numbers():
    request = parse_text('''# Mo16（mp-1181019）— 详细描述
## 1. 基本晶体学信息
- **化学式**：Mo16
- **空间群编号**：No. 4，符号 P2_1
## 2. 局部配位环境
Mo周围有8个Mo原子。
## 6. 说明''')
    assert request['formula'] == 'Mo16' and request['space_group'] == 4
    assert not any('INCONSISTENT' in w for w in request['warnings'])
    assert request['reading_report']['normalization_changes']


@pytest.mark.parametrize('prose,number', [
    ('## 1. 空间群: Fm-3m (No. 225)\n## 2. 配位数6\n## 3. 晶格 a=5.6 Å', 225),
    ('有6个近邻，空间群编号为 65，另一编号100，温度300 K。', 65),
    ('温度300 K，空间群: 14 P21/c，有6个近邻。', 14),
    ('配位数为8，空间群为160，其余未知。', 160),
    ('晶格a=6 Å，编号225，空间群62，配位数6。', 62),
    ('orthorhombic Cmmm space group (No.65), coordination 6.', 65),
    ('空间群符号: P 21/c (No. 14).', 14),
])
def test_space_group_uses_local_nearest_integer(prose, number):
    request = parse_text('Formula: NaCl\n' + prose)
    assert request['space_group'] == number
    assert not any('INCONSISTENT' in w for w in request['warnings'])


def test_remote_no_number_and_markdown_heading_do_not_define_space_group():
    request = parse_text('Formula: NaCl\n## 225. 示例\n空间群未知\n样本No. 160，配位数6。')
    assert request['space_group'] is None
    assert any(q['field'] == 'space_group' for q in request['reading_report']['missing_fields'])


def test_real_symbol_number_disagreement_remains_visible():
    with pytest.raises(cif_builder.ModelError, match='inconsistent'):
        cif_builder.extract_description('NaCl 空间群 Pnma (No. 225)')
    request = parse_text('Formula: NaCl\n空间群 Pnma (No. 225)')
    assert request['space_group'] == 62
    assert any('INCONSISTENT' in w for w in request['warnings'])


def test_decorations_do_not_destroy_slashes_numbers_or_units():
    text = '# **化学式**: NaCl ￥ /* */ /\n**空间群**: P21/c (No.14)\n密度: 2.1 g/cm³\nNa-Cl键长:2.8-2.9 Å'
    cleaned = normalize_text(text)
    assert 'P21/c' in cleaned and 'g/cm3' in cleaned and '2.8-2.9' in cleaned
    assert not any(c in cleaned for c in ['#', '￥', '¥', '*'])
    request = parse_text(text)
    assert request['space_group'] == 14
    assert request['length_constraints']['density']['value'] == 2.1
    assert request['sites'][0]['bond_ranges']['Cl'] == [2.8, 2.9]


def test_reading_report_keeps_unknowns_unsupported_prose_and_actual_values(tmp_path):
    request = parse_text('Formula: NaCl\n空间群: 225\nNa周围有六个Cl原子，形成八面体。\nNa-Cl键长2.82 Å。\n沿a轴交替螺旋排列。')
    report = request['reading_report']
    assert report['parsed_fields']['space_group'] == 225
    assert 'Na-Cl键长范围: 2.82-2.82 Å' in report['effective_text']
    assert any(item['field'] == 'coordination.Cl' for item in report['missing_fields'])
    assert any('螺旋' in item['text'] for item in report['pending_sentences'])
    summary = reading_summary(report)
    assert '缺失' in summary and '待核验' in summary
    save_reading_files(request, tmp_path)
    assert all((tmp_path / name).is_file() for name in ['reading_report.json', 'effective_description.txt', 'reading_summary.txt'])


def test_sentence_with_unread_density_does_not_borrow_lattice_from_other_sentence():
    request = parse_text('Formula: NaCl\na=5.64 Å\n密度采用实验文献的值。')
    sentence = next(q for q in request['reading_report']['sentences'] if '密度采用' in q['text'])
    assert 'length_scale' not in sentence['represented_fields']
    assert sentence['status'] != 'represented'


def test_standard_example_is_a_useful_parsed_input():
    request = parse_text(STANDARD_EXAMPLE)
    assert request['formula'] == 'NaCl' and request['space_group'] == 225
    assert request['lattice']['a'] == pytest.approx(5.64)
    assert request['prototype'] == 'rocksalt'
    assert not request['formula_diagnostics']['multiple']
    assert len(request['sites']) == 2
    assert request['sharing'] and request['graph_dimension'] == 3
    assert not request['reading_report']['pending_sentences']
    assert not request['reading_report']['missing_fields']
    assert '其余邻居未知' not in request['reading_report']['effective_text']


def test_explicit_total_does_not_hide_a_genuinely_partial_neighbor_list():
    request = parse_text('Formula: NaCl\nNa周围有四个Cl原子，总配位数为6。')
    report = request['reading_report']
    assert any(q['field'] == 'neighbor_details.Na' for q in report['missing_fields'])
    assert '其余邻居未知' in report['effective_text']
    # Without a stated total or a geometry fixing its coordination, a
    # one-element list alone does not rule out other neighbor elements.
    request = parse_text('Formula: NaCl\nNa周围有六个Cl原子。')
    assert any(q['field'] == 'neighbor_details.Na' for q in request['reading_report']['missing_fields'])


def test_complete_element_total_does_not_fill_missing_indexed_neighbors():
    request = empty_request('NaCl')
    request['sites'] = [{'label': 'Na1', 'element': 'Na', 'coordination': 6,
                         'neighbor_elements': {'Cl': 6}, 'neighbor_elements_partial': True,
                         'neighbor_sites': {'Cl1': 4}, 'neighbor_sites_partial': True}]
    report = finalize_request(request)['reading_report']
    assert any(q['field'] == 'neighbor_details.Na1' for q in report['missing_fields'])
    assert '其余邻居未知' not in report['effective_text']
    assert '其余位点邻居未知' in report['effective_text']


def test_explicit_unknown_neighbor_counts_remain_visible():
    request = empty_request('NaCl')
    request['sites'] = [{'label': 'Na', 'element': 'Na', 'coordination': 6,
                         'neighbor_elements': {'Cl': 6, 'Na': None}}]
    report = finalize_request(request)['reading_report']
    assert any(q['field'] == 'neighbor_details.Na' for q in report['missing_fields'])
    assert '其余邻居未知' in report['effective_text']


def test_unknown_group_does_not_borrow_an_english_coordination_number():
    request = parse_text('NaCl space group is unknown, coordination number 6.')
    assert request['space_group'] is None


@pytest.mark.parametrize('symbol,number', [('P1', 1), ('P21/c', 14), ('P 21/c', 14)])
def test_symbol_before_group_label_is_not_a_second_formula(symbol, number):
    request = parse_text(f'NaCl\n{symbol} 空间群{number}。')
    assert not request['formula_diagnostics']['multiple']
    assert request['space_group'] == number


def test_pure_chapter_marker_is_skipped_in_sentence_review():
    request = parse_text('NaCl\n## 1. 基本晶体学信息\n空间群:225')
    assert not any('## 1' == q['text'] for q in request['reading_report']['pending_sentences'])


def test_wyckoff_element_heading_is_not_an_additional_material():
    request = parse_text('Formula: NaCl\n空间群:225\nNa(Wyckoff a,阳离子):配位数=6。\nCl(Wyckoff b,阴离子):配位数=6。\nNa中心多面体，共6个。\nCl 中心多面体，共6个。')
    assert not request['formula_diagnostics']['multiple']
