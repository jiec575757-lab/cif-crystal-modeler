#!/usr/bin/env python3
"""CIF -> JSON facts -> text -> application parser -> candidate audit.

Usage: python audit_cif_facts.py reference.cif --output outputs/facts_audit
The reference is used only for fact extraction and later evaluation. Generation
receives the text alone, with an empty database unless explicitly configured.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import time
import warnings

from pymatgen.core import Lattice, Structure
from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from crystal_facts import (MODES, audit_expression, audit_readback, extract_cif_facts,
                           facts_request, render_description, write_json)
from modeling_input import parse_text
from structure_features import extract_features, validation_features
from constraints import check_candidate
from symmetry_export import geometry_difference


def compare_original(facts, reference, candidate):
    """An original-CIF match and a stricter same-standard-cell comparison."""
    original = Structure.from_file(reference)
    atoms = facts['features']['atoms']
    standard = Structure(Lattice.from_parameters(**facts['cell']['lattice']),
                         [a['element'] for a in atoms], [a['frac_coords'] for a in atoms])
    options = dict(ltol=.05, stol=.10, angle_tol=1., primitive_cell=True,
                   attempt_supercell=False)
    strict = StructureMatcher(scale=False, **options)
    scaled = StructureMatcher(scale=True, **options)
    same_formula = original.composition.reduced_composition == candidate.composition.reduced_composition
    sg = SpacegroupAnalyzer(candidate, symprec=facts['symmetry']['symprec_A'],
                            angle_tolerance=facts['symmetry']['angle_tolerance_degrees']).get_space_group_number()
    difference = geometry_difference(standard, candidate)
    exact = (difference['composition_preserved'] and difference['site_count_preserved']
             and difference['lattice_parameters_max_error'] <= 2.e-5
             and difference['max_site_displacement_A'] is not None
             and difference['max_site_displacement_A'] <= 3.e-4)
    fit = bool(strict.fit(original, candidate))
    return {'passed': bool(same_formula and fit and sg == facts['source']['input_space_group_number']),
            'same_composition': bool(same_formula), 'space_group_number': sg,
            'reference_space_group_number': facts['source']['input_space_group_number'],
            'structure_matcher_scale_false': fit,
            'structure_matcher_scale_true': bool(scaled.fit(original, candidate)),
            'matcher_tolerances': {**options, 'scale_false_used_for_pass': True},
            'same_standard_cell_reconstruction': bool(exact), 'standard_cell_geometry': difference,
            'scope': 'StructureMatcher equivalence within recorded tolerances; exact same-cell error is reported separately'}


def audit_case(source, folder, *, modes=MODES, timeout_seconds=900, database_dir=None,
               search=False, skip_generation=False):
    folder.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    source = Path(source).resolve()
    copied = folder / 'reference.cif'
    shutil.copy2(source, copied)
    entry = {'source': str(source), 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
             'modes': {}, 'fact_extraction': {'passed': False}}
    try:
        facts = extract_cif_facts(source)
        write_json(folder / 'facts.json', facts)
        entry.update(formula=facts['formula'], space_group=facts['symmetry']['number'],
                     strict_neighbor_reference=facts['quality']['strict_neighbor_reference'])
        entry['fact_extraction'] = {'passed': True, 'warnings': facts['quality']['warnings']}
    except Exception as exc:
        entry['fact_extraction']['error'] = f'{type(exc).__name__}: {exc}'
        entry['seconds'] = time.monotonic() - started
        entry['source_unchanged'] = hashlib.sha256(source.read_bytes()).hexdigest() == entry['source_sha256']
        write_json(folder / 'case.json', entry)
        return entry
    for mode in modes:
        print(f"{source.stem} {entry['formula']} {mode}", flush=True)
        mode_dir = folder / mode
        mode_dir.mkdir()
        result = {'expression': {'passed': False, 'status': 'not_run'},
                  'readback': {'passed': False, 'status': 'not_run'},
                  'generation_input': 'description.txt only; no reference path, material ID or hidden fact dictionary',
                  'prediction_claim': False,
                  'database': str(Path(database_dir).resolve()) if database_dir else 'empty isolated database',
                  'benchmark_scope': ('configured library retrieval; target exclusion not established, not a blind prediction test'
                                      if database_dir else 'no material database; built-in prototype/symmetry rules remain available'),
                  'candidate_facts': {'passed': False, 'status': 'not_run'},
                  'original_match': {'passed': False, 'status': 'not_run'},
                  'all_stages_passed': False}
        entry['modes'][mode] = result
        try:
            text, coverage = render_description(facts, mode)
            (mode_dir / 'description.txt').write_text(text, encoding='utf-8')
            write_json(mode_dir / 'coverage.json', coverage)
            result['expression'] = audit_expression(facts, text, mode)
        except Exception as exc:
            result['expression'] = {'passed': False, 'error': f'{type(exc).__name__}: {exc}'}
            write_json(mode_dir / 'stages.json', result)
            continue
        try:
            request = parse_text(text, use_learned=False)
            write_json(mode_dir / 'parsed_request.json', request)
            result['readback'] = audit_readback(facts, request, mode)
        except Exception as exc:
            result['readback'] = {'passed': False, 'error': f'{type(exc).__name__}: {exc}'}
            write_json(mode_dir / 'stages.json', result)
            continue
        if not skip_generation:
            try:
                from cif_modeler import generate
                generated = generate(text, output_dir=mode_dir / 'generation',
                    database_dir=database_dir or folder / 'empty_database', search=search,
                    export_visuals=False, execution='worker', timeout_seconds=timeout_seconds)
                candidate = Structure.from_file(generated.cif_path)
                f, convention = validation_features(candidate,
                    symprec=facts['symmetry']['symprec_A'],
                    angle_tolerance=facts['symmetry']['angle_tolerance_degrees'], require_angles=True)
                raw = extract_features(candidate, facts['symmetry']['symprec_A'],
                                       facts['symmetry']['angle_tolerance_degrees'])
                f['input_cell'] = {'lattice': raw['lattice'], 'nsites': len(candidate),
                                   'volume': float(candidate.volume), 'density': float(candidate.density)}
                # Evaluate the independent held-out facts, not just whatever
                # the parser retained. A lost field therefore cannot pass.
                result['candidate_facts'] = check_candidate(f, facts_request(facts, mode), coordinate_features=raw)
                result['candidate_facts']['passed'] = result['candidate_facts']['accepted']
                result['candidate_facts']['cell_convention'] = convention
                result['original_match'] = compare_original(facts, copied, candidate)
                result['generation'] = {'status': generated.status, 'cif': str(generated.cif_path),
                    'source': generated.report.get('selected_source'),
                    'program_accepted': generated.report.get('output_validation', {}).get('accepted'),
                    'timeout_seconds': timeout_seconds}
            except Exception as exc:
                result['generation'] = {'status': 'timeout' if isinstance(exc, TimeoutError) else 'error',
                                        'error': f'{type(exc).__name__}: {exc}'}
        result['all_stages_passed'] = all(result.get(stage, {}).get('passed', False)
                                        for stage in ('expression', 'readback', 'candidate_facts', 'original_match'))
        write_json(mode_dir / 'stages.json', result)
    entry['seconds'] = time.monotonic() - started
    entry['source_unchanged'] = hashlib.sha256(source.read_bytes()).hexdigest() == entry['source_sha256']
    write_json(folder / 'case.json', entry)
    return entry


def summarize(entries, modes, folder):
    totals = {}
    for mode in modes:
        totals[mode] = {'denominator': len(entries),
            **{stage: sum(bool(e.get('modes', {}).get(mode, {}).get(stage, {}).get('passed')) for e in entries)
               for stage in ('expression', 'readback', 'candidate_facts', 'original_match')},
            'all_stages': sum(bool(e.get('modes', {}).get(mode, {}).get('all_stages_passed')) for e in entries)}
    summary = {'cases': len(entries), 'fact_extraction_pass': sum(e['fact_extraction']['passed'] for e in entries),
               'strict_neighbor_references': sum(bool(e.get('strict_neighbor_reference')) for e in entries),
               'totals': totals, 'entries': entries}
    write_json(folder / 'summary.json', summary)
    lines = ['# CIF 事实与文本逐阶段审计', '',
             '本流程使用参考 CIF 提取 JSON，再只用 JSON 生成文本。建模程序只接收文本。参考文件仅用于后续对照。', '',
             '重建模式包含坐标和周期连接明细；建模模式省略坐标和周期原子位置，但保留晶格、Wyckoff、邻居与共享顶点计数。'
             '重建通过率不代表缺少坐标时的预测准确率。', '',
             '| 模式 | 分母 | 事实写入文本 | 文本解析回事实 | 候选符合全部事实 | 与原始 CIF 匹配 | 四阶段全通过 |',
             '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for mode, counts in totals.items():
        lines.append('| ' + ' | '.join(str(x) for x in [mode, counts['denominator'], counts['expression'],
            counts['readback'], counts['candidate_facts'], counts['original_match'], counts['all_stages']]) + ' |')
    lines += ['', '未生成、超时、事实提取失败均保留在分母中；未执行生成时后两阶段记为未运行，不算通过。', '',
              f"事实提取通过 {summary['fact_extraction_pass']}/{len(entries)}；严格近邻参考 {summary['strict_neighbor_references']}/{len(entries)}。",
              '近邻与多面体形状取决于所记录的算法和容差；共享三个顶点本身不证明共面。部分/混合占据目前显式拒绝。', '',
              'expression 是数值转录一致性审计，与主程序共用数值语法，不等于独立人工语义验证。'
              '原始结构匹配采用不缩放晶格的 StructureMatcher；同胞坐标误差另行记录。', '',
              '| 案例 | 化学式 | 空间群 | 模式 | 文本 | 回读 | 约束 | 原始匹配 |',
              '| --- | --- | ---: | --- | --- | --- | --- | --- |']
    for e in entries:
        for mode in modes:
            r = e.get('modes', {}).get(mode, {})
            values = ['通过' if r.get(s, {}).get('passed') else ('未运行' if r.get(s, {}).get('status') == 'not_run' else '失败')
                      for s in ('expression', 'readback', 'candidate_facts', 'original_match')]
            lines.append('| ' + ' | '.join([Path(e['source']).stem, e.get('formula', '未知'),
                str(e.get('space_group', '未知')), mode, *values]) + ' |')
    (folder / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', nargs='+', type=Path, help='CIF 文件或含 CIF 的目录')
    parser.add_argument('--output', type=Path, default=Path('outputs') / ('facts_audit_' + datetime.now().strftime('%Y%m%d_%H%M%S')))
    parser.add_argument('--mode', choices=(*MODES, 'both'), default='both')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--timeout-seconds', type=int, default=900, help='每次候选生成的硬超时，默认 15 分钟')
    parser.add_argument('--database-dir', type=Path)
    parser.add_argument('--search', action='store_true', help='额外启用对称性搜索')
    parser.add_argument('--skip-generation', action='store_true', help='仅审计事实转文本和文本回读')
    args = parser.parse_args()
    if args.timeout_seconds <= 0:
        parser.error('timeout-seconds 必须为正数')
    if args.limit is not None and args.limit <= 0:
        parser.error('limit 必须为正整数')
    sources = []
    for path in args.inputs:
        sources.extend(sorted(path.glob('*.cif')) if path.is_dir() else [path])
    sources = list(dict.fromkeys(p.resolve() for p in sources))
    if args.limit is not None:
        sources = sources[:args.limit]
    if not sources or any(not p.is_file() for p in sources):
        parser.error('未找到有效 CIF 文件')
    if args.output.exists() and any(args.output.iterdir()):
        parser.error('输出目录非空，请选择新目录')
    args.output.mkdir(parents=True, exist_ok=True)
    modes = MODES if args.mode == 'both' else (args.mode,)
    entries = []
    for i, source in enumerate(sources, 1):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            entry = audit_case(source, args.output / f'{i:03d}_{source.stem}', modes=modes,
                timeout_seconds=args.timeout_seconds, database_dir=args.database_dir,
                search=args.search, skip_generation=args.skip_generation)
        entries.append(entry)
        summarize(entries, modes, args.output)
    print(json.dumps({'output': str(args.output.resolve()), 'totals': summarize(entries, modes, args.output)['totals']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
