#!/usr/bin/env python3
"""Persist reference-first completion examples without replacing older results.

The real Materials Project references remain in the retrieval library. Their
successful reproduction measures retrieval/geometry behavior, not generation
of an unseen structure or accuracy of arbitrary natural-language descriptions.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import warnings

from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Structure
from pymatgen.io.cif import CifParser

from modeling_engine import generate_text
from modeling_input import empty_request, finalize_request, set_environment
from structure_database import formula_key

ROOT = Path(__file__).resolve().parent


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args(argv)
    out = (args.output_dir or ROOT / 'outputs/backup_policy_tests' /
           datetime.now().strftime('%Y%m%d_%H%M%S')).resolve()
    out.mkdir(parents=True, exist_ok=True)
    original = (ROOT / 'outputs/site_consistency_check/BaFe2P2O7F2/input.txt').read_text()
    cases = [
        ('BaFe_full', original, None),
        ('BaFe_formula_only', 'Formula: BaFe2P2O7F2\n其他信息未知。', None),
        ('BaFe_direction_changed', original.replace('parallel to the a axis', 'parallel to the b axis'), None),
        ('BaFe_edge_count_changed', original.replace('shares two edges', 'shares three edges'), None),
        ('BaFe_conflicting_group', 'Formula: BaFe2P2O7F2\n空间群: 225\n其余信息未知。', None),
        ('CuCl_original', (ROOT.parent / 'txt/CuCl').read_text(), None),
        ('Li2MnBr4_formula_only', 'Formula: Li2MnBr4\n其他信息未知。', None),
        ('NaCl_prototype_no_database', 'Formula: NaCl\n结构类型: 岩盐\n空间群:225\na=5.64 Å', out / 'empty_database'),
        ('ten_elements_unknown', 'Formula: HHeLiBeBCNOFNe\n其他信息未知。', out / 'empty_database'),
    ]
    records = []
    for name, text, library in cases:
        print('候补实测: ' + name, flush=True)
        folder = out / name
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            result = generate_text(text, folder, database_root=library, search=False, use_mattergen=False)
            cif = Structure.from_file(result['output'])
            labels = next(iter(CifParser(result['output']).as_dict().values()))['_atom_site_label']
        record = {
            'case': name, 'output': result['output'], 'status': result['status'],
            'selection': result['selection'], 'reference': result['selected_reference'],
            'parsed_constraints_passed': result['output_validation']['accepted'],
            'full_validation': result['output_validation']['complete_validation'],
            'space_group': result['actual_space_group'], 'unknown_fields': result['unknown_fields'],
            'pending_sentence_count': len(result['pending_sentences']),
            'candidate_count': result['unique_candidates'],
            'candidate_difference_count': len(result['candidate_differences']),
            'unmet_constraints': result['unmet_constraints'],
            'formula_roundtrip_match': formula_key(cif.composition) == formula_key(result['request']['formula']),
            'unique_atom_labels': len(labels) == len(set(labels)),
            'source_reference_available_to_retrieval': library is None,
            'seconds': result['seconds'],
        }
        assert record['formula_roundtrip_match'] and record['unique_atom_labels'], record
        reference = result['selected_reference']
        if reference and reference['reference_cif']:
            restored_reference = Structure.from_file(reference['reference_cif'])
            record['matches_selected_reference_without_scaling'] = bool(
                StructureMatcher(ltol=.01, stol=.02, angle_tol=1., scale=False).fit(cif, restored_reference))
        if name.startswith('BaFe_'):
            assert result['status'] == 'preliminary', record
            assert reference['material_id'] == 'mp-aaabfxzj', record
            assert record['matches_selected_reference_without_scaling'], record
        if name in {'BaFe_full', 'BaFe_direction_changed', 'BaFe_edge_count_changed'}:
            assert result['pending_sentences'] and not result['output_validation']['complete_validation']
        if name == 'BaFe_conflicting_group':
            assert not result['output_validation']['accepted'] and result['unmet_constraints']
        if name == 'CuCl_original':
            assert result['status'] == 'success' and result['actual_space_group'] == 160, record
        if name == 'Li2MnBr4_formula_only':
            assert result['selection']['source_stage'] == 'same_composition_reference', record
            assert result['unique_candidates'] > 1 and result['candidate_differences'], record
        if name == 'NaCl_prototype_no_database':
            assert result['selection']['source_stage'] == 'prototype_completion', record
        if name == 'ten_elements_unknown':
            assert result['selection']['kind'] == 'geometric_placeholder', record
        records.append(record); write_json(folder / 'verification.json', record)

    # A small real PyXtal run ensures the new optimization budget is forwarded.
    # Deliberately difficult coordination means no accepted candidate is promised.
    print('候补实测: PyXtal 有限生成与优化', flush=True)
    from symmetry_search import generate_candidates
    request = empty_request('NaCl'); request.update(space_group=1,
        lattice={'a': 7.1, 'b': 8.3, 'c': 9.5, 'alpha': 88., 'beta': 93., 'gamma': 102.})
    set_environment(request, 'Na', {'Na': 0, 'Cl': 6})
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        candidates, search = generate_candidates(finalize_request(request), count=1,
                                                optimize=True, seed=20261013, optimization_steps=8)
    search['optimization_reports'] = [row.get('optimization') for row in candidates]
    search['requested_optimization_steps'] = 8
    assert candidates and any(row.get('optimization') for row in candidates), search
    assert all(row['optimization']['evaluations'] <= 8 for row in candidates if row.get('optimization')), search
    write_json(out / 'pyxtal_search.json', search)
    write_json(out / 'verification.json', {
        'passed': True, 'cases': records, 'pyxtal': search,
        'scope': '有限软件与几何回归；参考仍在库内。不证明任意文本泛化、真实晶相或能量全局最优。'})
    lines = ['# 候补规则实测', '', '| 案例 | 状态 | 来源阶段 | 实际空间群 | 待核验原句 | 去重候选 |',
             '| --- | --- | --- | --- | --- | --- |']
    lines += [f"| {r['case']} | {r['status']} | {r['selection']['source_stage']} | "
              f"{r['space_group']} | {r['pending_sentence_count']} | {r['candidate_count']} |" for r in records]
    lines += ['', '所有案例 CIF 已回读，组成一致且标签唯一。BaFe 案例与所选 MP 参考进行不缩放结构匹配。',
              'PyXtal 另外进行了 1 次实际候选生成与有限约束优化；详见 pyxtal_search.json。',
              '本测试未调用 MatterGen、未训练生成模型、未做能量或声子计算。',
              '原句方向、混合配体共享边、基团和精确位点数等尚未支持的检查保留为待核验。', '']
    (out / 'RESULTS.md').write_text('\n'.join(lines), encoding='utf-8')
    print('候补验证通过，结果目录: ' + str(out), flush=True)


if __name__ == '__main__':
    main()
