#!/usr/bin/env python3
"""Evaluate completed description runs without passing targets to the builder.

The table oracle below is a separate, fixed-format evaluator for the selected
Chinese benchmark documents. It does not call the program's text extractor.
General free-prose extraction accuracy is not measured by this oracle.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
import json
from pathlib import Path
import re

from compare_description_runs import compare_case, json_ready, MATCHERS, read_json, sha256


def write_json(path, value):
    path.write_text(json.dumps(json_ready(value), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def independent_input_audit(source, request):
    text = source.read_text(encoding='utf-8')
    checks = []

    def add(field, expected, actual, category):
        checks.append(dict(field=field, category=category, expected=expected,
                           actual=actual, match=expected == actual))

    formula = re.search(r'\*\*化学式\*\*：([^\s]+)', text)
    if formula:
        add('formula', formula[1], request.get('formula'), 'global')
    sg = re.search(r'空间群编号\*\*：No\. (\d+)', text)
    if sg:
        add('space_group', int(sg[1]), request.get('space_group'), 'global')
    atom_count = re.search(r'单胞原子数 (\d+)', text)
    if atom_count:
        add('cell.atom_count', int(atom_count[1]), request.get('cell', {}).get('atom_count'), 'global')
    lattice_line = next((line for line in text.splitlines() if '**晶胞参数**' in line), '')
    for symbol, field in [('a','a'),('b','b'),('c','c'),('α','alpha'),('β','beta'),('γ','gamma')]:
        m = re.search(r'(?<![A-Za-z])' + symbol + r'\s*=\s*([\d.]+)', lattice_line)
        if m:
            add('lattice.' + field, float(m[1]), (request.get('lattice') or {}).get(field), 'global')

    rows = []
    for line in text.splitlines():
        if not re.match(r'^\|\s*[A-Z][a-z]?\s*\|', line):
            continue
        cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
        if len(cells) != 8:
            raise ValueError('Unexpected benchmark table format: ' + line)
        coords = [float(value.strip()) for value in cells[3].strip('()').split(',')]
        neighbors = {element:int(number) for element, number in re.findall(r'([A-Z][a-z]?)×(\d+)', cells[5])}
        bond_limits = [float(number) for number in re.findall(r'\d+(?:\.\d+)?', cells[6])]
        weighted = re.search(r'加权\s+([\d.]+)', cells[4])
        row = {'element': cells[0], 'wyckoff_input': cells[1], 'multiplicity': int(cells[2]),
               'frac_coords': coords, 'coordination': int(re.match(r'\d+', cells[4])[0]),
               'neighbor_elements': neighbors,
               'shell_bond_range': [min(bond_limits), max(bond_limits)],
               'mean_bond_length': float(cells[7])}
        if weighted:
            row['weighted_coordination'] = float(weighted[1])
        rows.append(row)
    add('table.site_count', len(rows), len(request.get('sites', [])), 'table_count')
    for index, expected in enumerate(rows):
        actual = request['sites'][index] if index < len(request.get('sites', [])) else {}
        for field, value in expected.items():
            add(f'table.row_{index+1}.{field}', value, actual.get(field), 'table_field')
    evidence_checks = []
    for claim in request.get('field_claims', []):
        for evidence in claim['evidence']:
            start, end = evidence['start'], evidence['end']
            evidence_checks.append(dict(field=claim['field'], start=start, end=end,
                match=(0 <= start <= end <= len(text) and text[start:end] == evidence['quote']
                       and text.count('\n', 0, start) + 1 == evidence['line_start'])))
    return {'source': str(source), 'source_sha256': sha256(source), 'table_rows': len(rows),
            'checks': checks, 'mismatches': [item for item in checks if not item['match']],
            'evidence_checks': evidence_checks,
            'evidence_mismatches': [item for item in evidence_checks if not item['match']],
            'pending_sentence_count': len(request.get('text_review', {}).get('pending_sentences', [])),
            'conflicts': request.get('extraction_conflicts', []),
            'cell_consistency': request.get('cell_consistency'),
            'scope': 'Independent checks of explicit fixed-format global/table data and source slices; excludes prose relation precision/recall.'}


def aggregate(rows, audits, generation_summary):
    items = [row['runs']['hybrid'] for row in rows]
    pairs = [item['comparison'] for item in items if 'comparison' in item]
    all_checks = [check for audit in audits for check in audit['checks']]
    evidence = [check for audit in audits for check in audit['evidence_checks']]
    return {
        'input_count': len(rows), 'generated_and_readable_count': len(pairs),
        'program_statuses': generation_summary['counts'],
        'formula_matches': sum(pair['formula_ratio_matches'] for pair in pairs),
        'space_group_matches_0.01A': sum(pair['space_group_match_0.01A'] for pair in pairs),
        'space_group_matches_0.1A': sum(pair['space_group_match_0.1A'] for pair in pairs),
        'space_group_matches_description_tolerance': sum(pair['space_group_match_description_tolerance'] for pair in pairs),
        **{name + '_matches': sum(pair['structure_matcher'][name]['match'] for pair in pairs) for name in MATCHERS},
        'coordination_distribution_matches': sum(pair['coordination_distributions_match'] for pair in pairs),
        'local_environment_distribution_matches': sum(pair['local_environment_distributions_match'] for pair in pairs),
        'sharing_count_matches': sum(pair['sharing_counts_match'] for pair in pairs),
        'sharing_network_dimension_matches': sum(pair['sharing_network_dimension_match'] for pair in pairs),
        'whole_graph_dimension_matches': sum(pair['whole_neighbor_graph_dimension_match'] for pair in pairs),
        'maximum_absolute_volume_per_atom_error_percent': max((abs(pair['volume_per_atom_relative_difference_percent']) for pair in pairs), default=None),
        'table_rows_checked': sum(audit['table_rows'] for audit in audits),
        'table_fields_checked': sum(check['category'] == 'table_field' for check in all_checks),
        'table_fields_matching': sum(check['category'] == 'table_field' and check['match'] for check in all_checks),
        'explicit_global_fields_checked': sum(check['category'] == 'global' for check in all_checks),
        'explicit_global_fields_matching': sum(check['category'] == 'global' and check['match'] for check in all_checks),
        'evidence_spans_checked': len(evidence), 'evidence_spans_matching': sum(check['match'] for check in evidence),
        'extraction_mismatch_count': sum(not check['match'] for check in all_checks),
        'sources': dict(Counter(item['selected_source'] for item in items if item.get('selected_source'))),
    }


def markdown(output, report):
    stats = report['summary']; generation = Path(report['generation_directory'])
    lines = ['# 新文本提取算法：10 份详细描述测试', '', '## 测试边界', '',
             '- 10 份文件为代表性回归集，已用于调试；输入副本和哈希已冻结，不是未接触的独立测试集。',
             '- 实际调用当前程序读取和生成。生成时材料数据库为空、网络关闭、MatterGen关闭；全部生成完成后才读取目标文件。',
             '- 描述包含坐标表，本次主要验证已有数据提取和坐标重建。不能据此评估无坐标自由文字的通用生成能力。',
             '- 当前语义后端是中英文领域语法，没有在本轮训练或微调大语言模型。', '',
             '## 汇总', '', '| 项目 | 结果 |', '|---|---:|',
             f"| 生成且可回读 | {stats['generated_and_readable_count']}/{stats['input_count']} |",
             f"| 程序完整验证成功 | {stats['program_statuses']['success']} |",
             f"| 标记为 preliminary 的输出 | {stats['program_statuses']['preliminary']} |",
             f"| 明确表格字段与原文一致 | {stats['table_fields_matching']}/{stats['table_fields_checked']} |",
             f"| 明确全局字段与原文一致 | {stats['explicit_global_fields_matching']}/{stats['explicit_global_fields_checked']} |",
             f"| 原文证据切片与行号正确 | {stats['evidence_spans_matching']}/{stats['evidence_spans_checked']} |",
             f"| 组成与目标一致 | {stats['formula_matches']}/{stats['input_count']} |",
             f"| 严格结构匹配，不缩放 | {stats['strict_unscaled_matches']}/{stats['input_count']} |",
             f"| 宽松结构匹配，不缩放 | {stats['tolerant_unscaled_matches']}/{stats['input_count']} |",
             f"| 配位数及邻居元素分布一致 | {stats['local_environment_distribution_matches']}/{stats['input_count']} |",
             f"| 共享配体数量统计一致 | {stats['sharing_count_matches']}/{stats['input_count']} |",
             '', '## 逐份结构结果', '',
             '空间群以描述采用的 0.1 Å、5° 容差列出；严格匹配允许晶胞/原点变换，保留尺寸。', '',
             '| 材料 | 来源 | 原子数 目标/输出 | 空间群 目标/输出 | 严格匹配 | 每原子体积差 | 局部环境分布重合度 | CIF |',
             '|---|---|---:|---:|---|---:|---:|---|']
    for row in report['materials']:
        item = row['runs']['hybrid']; target = row['target']
        label = row['material'].split('_', 2)[-1]
        if 'comparison' not in item:
            lines.append(f"| {label} | 未生成 | {target['atom_count']}/— | — | 否 | — | — | — |")
            continue
        cmp = item['comparison']; model = item['structure']
        source = '原文坐标' if 'explicit text' in (item['selected_source'] or '') else '候补'
        lines.append(f"| {label} | {source} | {target['atom_count']}/{model['atom_count']} | "
            f"{target['symmetry_at_description_tolerance']['number']}/{model['symmetry_at_description_tolerance']['number']} | "
            f"{'是' if cmp['structure_matcher']['strict_unscaled']['match'] else '否'} | "
            f"{cmp['volume_per_atom_relative_difference_percent']:+.5f}% | {cmp['local_environment_atom_weighted_overlap']:.2%} | "
            f"[CIF](<{model['path']}>) |")
    lines += ['', '## 逐份读取与待核验内容', '',
              '| 文件 | 表格位点 | 字段核对差异 | 原文待核验条目 | 晶胞自洽 |', '|---|---:|---:|---:|---|']
    for audit in report['input_audits']:
        cell = audit.get('cell_consistency')
        lines.append(f"| {Path(audit['source']).stem} | {audit['table_rows']} | {len(audit['mismatches'])} | "
                     f"{audit['pending_sentence_count']} | {'是' if cell and cell['consistent'] else '否或无完整坐标'} |")
    lines += ['', '## 判断范围与差异解释', '',
              '- 内部回归与逐份差异诊断见 [实施与测试结果](/home/zcy/Documents/ChatGPT/cif生成/test1/TEXT_EXTRACTION_RESULTS.md)。',
              '- 字段核对由独立的固定表格评估代码完成，覆盖组成、空间群、晶格、胞原子数和位点表数据；不包含所有正文连接关系的精确率/召回率。',
              '- strict_unscaled：ltol=0.01、stol=0.03、angle_tol=1°、scale=False。tolerant_unscaled：0.2、0.3、5°、scale=False。',
              '- 同时核对空间群（0.01 Å/1°、0.1 Å/1°、0.1 Å/5°）、密度、每原子体积、配位和共享网络。',
              '- 邻接使用当前 structure_features 的 CrystalNN 与记录在报告中的回退；共享配体数属于几何统计，不能证明真实多面体面或全部拓扑同构。',
              '- 输入中的坐标只有三位小数，微小坐标/键长差异可能来自舍入；配位判据临界处仍可能改变邻居判断。',
              '- V2Cr2P4H4O20 声明 P-1 标准原胞32原子，却给出一般位置多重度4、反演中心多重度2；该群原胞中上限分别为2和1。程序保留矛盾并进入候补，未借助目标坐标补全。',
              '- 待核验正文及未满足约束见每例 reading_summary.txt 和 report.json。即使与目标严格匹配，未实现的否定、连接方向、共享统计等仍不能标作完全验证。',
              '- 没有进行能量、力、声子或热力学计算。本报告不判定物理稳定或几何全局最优。', '',
              '## 文件', '',
              f'- 生成汇总：[summary.json]({generation / "summary.json"})',
              f'- 独立核对与结构比较：[comparison.json]({output / "comparison.json"})',
              f'- 逐材料分析：[materials]({output / "materials"})',
              f'- 10 份输出 CIF：[cifs]({generation / "cifs"})', '']
    (output / 'comparison.md').write_text('\n'.join(lines), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generation', required=True, type=Path)
    parser.add_argument('--targets', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    generation = args.generation.resolve(); output = (args.output or generation.parent / 'comparison').resolve()
    manifest = read_json(generation / 'manifest.json'); summary = read_json(generation / 'summary.json')
    records = summary['results']
    if len(records) != len(manifest['inputs']):
        raise RuntimeError('All generation jobs must finish before any target CIF is opened')
    for entry in manifest['inputs']:
        if sha256(Path(entry['path'])) != entry['sha256']:
            raise RuntimeError('Input snapshot changed after generation')
    (output / 'materials').mkdir(parents=True, exist_ok=True)
    audits = []; tasks = []
    for record in records:
        source = Path(record['description']); stem = source.stem.removesuffix('_detailed')
        reader_path = generation / 'cases' / source.stem / 'reader_output.json'
        if reader_path.exists():
            audits.append(independent_input_audit(source, read_json(reader_path)))
        tasks.append((stem, args.targets.resolve() / (stem + '.cif'), [('hybrid', generation, record)]))
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(compare_case, task) for task in tasks]
        for future in as_completed(futures):
            row = future.result(); rows.append(row)
            write_json(output / 'materials' / (row['material'] + '.json'), row)
            print(f"[{len(rows)}/{len(tasks)}] {row['material']}", flush=True)
    rows.sort(key=lambda item: item['material'])
    report = {'created_at': datetime.now().isoformat(), 'generation_directory': str(generation),
              'targets_directory': str(args.targets.resolve()), 'target_reads_started_after_generation': True,
              'summary': aggregate(rows, audits, summary), 'input_audits': audits, 'materials': rows,
              'matcher_parameters': MATCHERS, 'evaluator_sha256': sha256(Path(__file__))}
    write_json(output / 'comparison.json', report); write_json(output / 'summary.json', report['summary'])
    markdown(output, report)
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
