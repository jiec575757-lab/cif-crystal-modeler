#!/usr/bin/env python3
"""Make a Chinese, auditable report from completed isolated MP benchmarks."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import warnings

from pymatgen.core import Structure


ROOT = Path(__file__).resolve().parent
CATEGORIES = ('formula', 'space_group', 'coordination', 'polyhedron_shape', 'polyhedron_sharing')
ZH = {'formula': '化学计量', 'space_group': '实际空间群', 'coordination': '配位数及邻居',
      'polyhedron_shape': '多面体形状', 'polyhedron_sharing': '多面体连接'}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fraction(n, d):
    return f'{n}/{d}（{100*n/d:.1f}%）' if d else '无有效分母'


def outcome(row):
    """Disjoint outcomes keep every requested case visible in the report."""
    if row.get('preflight_status') != 'ok':
        return '预检错误或截止'
    if not row.get('source_quality', {}).get('high_quality'):
        return '五类证据缺项，跳过生成'
    comparison = row.get('comparison') or {}
    if not row.get('output_written'):
        reason = row.get('generation_outcome', {}).get('reason')
        return '硬超时，未输出' if reason in ('timeout', 'batch_deadline') else '其它未输出'
    if not comparison:
        return '已输出，未完成比较'
    if comparison.get('high_quality_constraint_pass'):
        return ('几何通过且结构匹配' if comparison.get('structure_matcher_equivalent')
                else '几何通过，结构不匹配')
    return '已输出，几何未通过'


def run(dataset: Path, runs: list[Path], output: Path, baseline: Path | None = None):
    dataset, output = dataset.resolve(), output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = dataset / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    cases = {c['material_id']: c for c in manifest['cases']}
    loaded, audit_runs = [], []
    for folder in runs:
        folder = folder.resolve()
        result = json.loads((folder / 'results.json').read_text(encoding='utf-8'))
        metadata = json.loads((folder / 'run_metadata.json').read_text(encoding='utf-8'))
        changed = [name for name, expected in metadata['source_code_sha256'].items()
                   if not (ROOT / name).is_file() or digest(ROOT / name) != expected]
        audit_runs.append({'folder': str(folder), 'partition': metadata['partition'],
                           'source_code_changed_since_run': changed,
                           'dataset_hash_matches': metadata['dataset_manifest_sha256'] == digest(manifest_path),
                           'target_coordinates_or_lattice_supplied_to_generator': metadata['target_coordinates_or_lattice_supplied_to_generator'],
                           'summary': result['summary'], 'metadata': metadata})
        loaded.append((folder, result))
    all_rows = [row for _, result in loaded for row in result['rows']]
    if len({r['material_id'] for r in all_rows}) != len(all_rows):
        raise ValueError('Repeated material IDs across reports.')
    table, records = [], []
    row_by_mid = {r['material_id']: r for r in all_rows}
    for folder, result in loaded:
        for row in result['rows']:
            mid = row['material_id']
            case = cases[mid]
            reference = dataset / case['reference']
            description = dataset / case['description']
            if digest(reference) != case['reference_sha256'] or digest(description) != case['description_sha256']:
                raise ValueError('Data changed: ' + mid)
            comparison = row.get('comparison') or {}
            categories = comparison.get('generated_constraint_validation', {}).get('category_matches', {})
            generated = folder / 'cases' / mid / 'model.cif'
            quality = row.get('source_quality', {})
            report_path = folder / 'cases' / mid / 'report.json'
            report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else {}
            record = {
                '材料ID': mid, '化学式': row['formula'], '集合': row['partition'],
                '五类文本质量合格': quality.get('high_quality', False),
                '文本质量缺项': '; '.join(quality.get('quality_gaps', [])),
                '已尝试生成': row.get('generation_attempted', False),
                '已生成CIF': generated.is_file(), '运行状态': row.get('generation_status'),
                '互斥结果分类': outcome(row),
                '报告状态': report.get('status'),
                '目标空间群': row.get('target', {}).get('space_group_number'),
                '文本解析空间群': row.get('request', {}).get('space_group'),
                '生成空间群': comparison.get('generated_space_group_number'),
                **{ZH[c]+'符合': categories.get(c) for c in CATEGORIES},
                '全部几何约束符合': comparison.get('high_quality_constraint_pass', False),
                'StructureMatcher匹配': comparison.get('structure_matcher_equivalent', False),
                '几何约束且结构匹配': bool(comparison.get('high_quality_constraint_pass')
                                          and comparison.get('structure_matcher_equivalent')),
                '正式完整接纳': comparison.get('strict_high_quality_pass', False),
                '候选来源': report.get('selected_source'),
                '未满足检查数': len(comparison.get('generated_constraint_validation', {}).get('failed_checks', [])),
                '描述路径': str(description), '目标CIF路径': str(reference),
                '生成CIF路径': str(generated) if generated.exists() else '',
                '报告路径': str(report_path) if report_path.exists() else '',
            }
            if generated.is_file():
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    target = Structure.from_file(reference)
                    candidate = Structure.from_file(generated)
                record.update(目标原子数=len(target), 生成原子数=len(candidate),
                              目标每原子体积_A3=target.volume/len(target),
                              生成每原子体积_A3=candidate.volume/len(candidate),
                              每原子体积比=(candidate.volume/len(candidate))/(target.volume/len(target)))
            table.append(record)
            records.append({'material_id': mid, 'partition': row['partition'],
                            'selected_source': report.get('selected_source'),
                            'stages': report.get('stages', []),
                            'failed_checks': comparison.get('generated_constraint_validation', {}).get('failed_checks', []),
                            'unknown_fields': report.get('unknown_fields', []),
                            'unmet_constraints': report.get('unmet_constraints', []),
                            'unverified_terms': report.get('output_validation', {}).get('unverified_terms', []),
                            'assumptions': report.get('assumptions', []),
                            'outcome': row.get('generation_outcome'),
                            'source_quality': quality})
    columns = list(dict.fromkeys(key for row in table for key in row))
    with (output / 'comparison.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(table)
    audit = {'created_utc': datetime.now(timezone.utc).isoformat(),
             'dataset': str(dataset), 'dataset_cases': len(cases), 'reported_cases': len(all_rows),
             'all_dataset_cases_reported': set(cases) == set(row_by_mid),
             'runs': audit_runs, 'reference_and_description_hashes_checked': True,
             'production_database_sha256_after': digest(ROOT/'database'/'structures.sqlite')}
    for item in audit_runs:
        d = item['summary']['database_exclusion']
        item['production_database_unchanged'] = audit['production_database_sha256_after'] == d['source_database_sha256']
    partition_counts = Counter(c['partition'] for c in cases.values())
    outcome_counts = {p:dict(Counter(outcome(r) for r in all_rows if r['partition']==p))
                      for p in ('development','blind')}
    audit['outcome_counts'] = outcome_counts
    audit['counts_conserve_requested_cases'] = all(
        sum(counts.values())==sum(r['partition']==p for r in all_rows)
        for p,counts in outcome_counts.items())
    audit['text_parse_counts'] = {
        p:{'assessed':sum(r.get('preflight_status')=='ok' for r in all_rows if r['partition']==p),
           **{key:sum(bool(r.get('source_quality',{}).get(key)) for r in all_rows if r['partition']==p)
              for key in ('formula_matches_target','explicit_space_group_matches_target',
                          'parsed_constraints_match_target','all_relevant_text_read')}}
        for p in ('development','blind')}
    (output / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    (output / 'case_diagnostics.json').write_text(json.dumps(records, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    lines = ['# MP 文本到结构测试报告', '',
             '本报告检验文本生成结构的几何重建能力。70% 是待检验的目标；成功率按实际输出统计，超时和无输出不从有效案例分母删除。', '',
             f"共 {len(cases)} 个新下载目标，按匿名结构族划分为 {partition_counts['development']} 个开发案例和 {partition_counts['blind']} 个独立测试案例。目标来自 MP 计算结构，并非实验真值。", '',
             '## 输入和数据隔离', '',
             '描述采用“化学式＋空间群＋逐位点配位及邻居＋有几何证据的形状与共享关系”的英文段落。信息由目标坐标计算并转写，未加入坐标、晶格参数、材料 ID 或参考路径。原始 MP robocrys 描述另行保留。', '',
             '并非每个目标都能写出程序可核验的五类完整描述：无法可靠区分的形状、混合配体共享以及不支持的多边形面关系均保留为缺项。质量预检要求五类证据齐全、无待核验句、且目标自身通过全部提取条件；不合格项单列并跳过生成。', '',
             '生成器接收解析后的文本请求和隔离结构库。隔离库删除本批所有目标 ID 及相同约化组成，保留其它组成的参考供原型替换。目标 CIF 仅用于制作测试标签及事后评估。', '',
             '这是排除同组成记录后的重建测试，允许使用库内其它组成的相同结构原型；并不证明所有目标结构族都在训练或参考库之外。文本采用受控自然语言，尚未覆盖任意语言和自由措辞。', '',
             '## 实测结果', '',
             '| 指标 | 开发集 | 独立测试集 |', '|---|---:|---:|']
    by_partition = {result['summary']['partition']: result['summary'] for _, result in loaded}
    metrics = [('全部案例', 'cases_requested'), ('五类描述质量合格', 'high_quality_cases'),
               ('尝试生成', 'generation_attempted'), ('输出 CIF', 'generation_output_written'),
               ('公式符合', 'formula_matches'), ('实际空间群符合', 'space_group_matches'),
               ('全部已述几何约束通过', 'high_quality_constraint_passes'),
               ('StructureMatcher 匹配', 'structure_matcher_equivalent'),
               ('几何约束通过且结构匹配', 'geometric_structure_reconstruction_passes'),
               ('正式完整接纳', 'high_quality_joint_passes'),
               ('整例硬超时/整批截止', 'generation_timeouts')]
    for title, key in metrics:
        lines.append('| '+title+' | '+' | '.join(str(by_partition.get(p, {}).get(key, '—'))
                                                 for p in ('development','blind'))+' |')
    for partition, title in (('development','开发集'), ('blind','独立测试集')):
        if partition not in by_partition:
            continue
        s = by_partition[partition]
        d = s['high_quality_cases']
        lines += ['', f"**{title}**：全部几何约束符合率 {fraction(s['high_quality_constraint_passes'],d)}；"
                  f"几何约束且结构匹配率 {fraction(s['geometric_structure_reconstruction_passes'],d)}；"
                  f"正式完整接纳率 {fraction(s['high_quality_joint_passes'],d)}。"
                  f"整批耗时 {s['elapsed_seconds']:.1f} 秒。"]
    blind = by_partition.get('blind')
    if blind:
        lines += ['', '**70% 目标'+('达到' if blind['geometric_structure_reconstruction_target_reached'] else '未达到')+'。** '
                  '这里按“全部已述几何条件符合，并通过结构匹配”的交集判定；不能用仅生成了 CIF、仅组成正确或仅空间群正确替代。']
    lines += ['', '## 全部输入的解析检查', '',
              '这部分包括五类证据缺项的案例，避免只在筛选后的文本上报告解析正确率。目标自身通过已解析条件仍不等于所有原句都已完整表达。', '',
              '| 检查 | 开发集 | 独立测试集 |', '|---|---:|---:|']
    for key,label in (('formula_matches_target','化学式读取符合目标'),
                      ('explicit_space_group_matches_target','空间群读取符合目标实际坐标'),
                      ('parsed_constraints_match_target','目标通过已解析条件'),
                      ('all_relevant_text_read','没有待核验或未读原句标记')):
        lines.append('| '+label+' | '+' | '.join(
            fraction(audit['text_parse_counts'][p][key],audit['text_parse_counts'][p]['assessed'])
            for p in ('development','blind'))+' |')
    lines += ['', '## 各类约束', '',
              '下表以有输出且完成比较的结构为分母。无输出仍计入上面的总成功率分母。', '',
              '| 约束 | 开发集 | 独立测试集 |', '|---|---:|---:|']
    for c in CATEGORIES:
        values = []
        for partition in ('development','blind'):
            counts = by_partition.get(partition, {}).get('constraint_category_counts', {})
            values.append(fraction(counts.get(c+'.passed',0),counts.get(c+'.checked',0)))
        lines.append('| '+ZH[c]+' | '+' | '.join(values)+' |')
    lines += ['', '## 全部请求的去向', '',
              '下列分类互斥，各列相加等于该集合的全部案例数。超时没有从合格文本成功率的分母移除。', '',
              '| 去向 | 开发集 | 独立测试集 |', '|---|---:|---:|']
    for state in dict.fromkeys(outcome(r) for r in all_rows):
        lines.append('| '+state+' | '+' | '.join(str(outcome_counts[p].get(state,0))
                                                 for p in ('development','blind'))+' |')
    lines += ['', '## 按组成复杂度和晶系统计', '',
              '每格给出“全部已述几何条件通过且结构匹配 / 五类证据合格文本”。小样本分层仅作诊断。', '',
              '| 分层 | 开发集 | 独立测试集 |', '|---|---:|---:|']
    for field in ('composition_bucket','crystal_system'):
        for value in sorted({str(c.get(field,'unknown')) for c in cases.values()}):
            values = []
            for partition in ('development','blind'):
                subset = [r for r in all_rows if r['partition']==partition
                          and str(cases[r['material_id']].get(field,'unknown'))==value
                          and r.get('source_quality',{}).get('high_quality')]
                n = sum(bool((r.get('comparison') or {}).get('high_quality_constraint_pass')
                             and (r.get('comparison') or {}).get('structure_matcher_equivalent')) for r in subset)
                values.append(fraction(n,len(subset)))
            lines.append('| '+field+'='+value+' | '+' | '.join(values)+' |')
    quality_gaps = Counter(gap for row in all_rows for gap in row.get('source_quality',{}).get('quality_gaps',[]))
    lines += ['', '## 未通过的原因', '',
              '五类文本质量预检缺项计数如下；一个案例可有多项，不能相加当作材料数。', '',
              *['- `'+key+'`：'+str(value)+' 项。' for key,value in quality_gaps.most_common()], '',
              '生成失败或不一致的逐项检查保存在 `case_diagnostics.json`。检索诊断、候选来源、未满足条件和未知参数均可追溯至每例 `report.json`。', '',
              '复杂组成可能在隔离库里没有合适的同计量原型；随机 Wyckoff 排列只能约束组成和对称性。有限的离散配位损失和连续距离优化，无法保证找到满足指定多面体及连接网络的坐标。这些候选必须继续标为未通过，不能作为真实晶相。', '',
              '即便几何约束通过，晶格和长度尺度缺失仍可能让程序标记 preliminary，而不是 success。两种统计分别列出。StructureMatcher 使用 ltol=0.2、stol=0.3、angle_tol=5°、scale=True，允许均匀缩放及胞转换；匹配不等于晶格、键长或坐标逐值相等。', '',
              '配位、多面体和共享关系按同一 CrystalNN 周期邻居及角度规则评估。这属于规则内的几何一致性，尚不是独立实验键合验证；没有做能量、声子或热力学稳定性验证。', '',
              '## 本轮程序改进', '',
              '- 共享关系中区分主语与宾语，避免把相邻多面体名称误读成新的中心。',
              '- 原型替换按配位、邻居和共享信息给元素映射排序，增加候选原型的多样性；最终仍从替换后坐标重新验收。',
              '- 修正 PyXtal 原子采样的随机数参数，并实测种子可重复性。',
              '- 位点邻居细分不再与已知元素总数重复计数；仅有位点计数时仍驱动距离搜索。',
              '- 描述生成和验收共用三角面支持集合，避免对棱柱等结构作未支持的共面断言。',
              '- 测试模式给有限搜索单独预算，返回已评估候选再验收；整例及整批保留硬截止。日常界面的 1800 秒继续/终止机制不变。', '',
              '相关回归测试：317 项通过；日志见 `outputs/mp_text_to_cif_20261020_batch8/regression_final.log`。这些测试验证本次修复及验收行为，结构重建能力以独立测试实测结果为准。', '',
              '## 复现', '',
              'Python 环境：`/home/zcy/yes/bin/python3`。在 test1 目录运行以下命令；每次使用新的输出目录。', '', '```bash']
    for item in audit_runs:
        m = item['metadata']
        lines.append('OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /home/zcy/yes/bin/python3 bounded_mp_benchmark.py '
                     f'--dataset {dataset} --partition {m["partition"]} --timeout-seconds {m["timeout_seconds"]} '
                     f'--search-seconds {m["search_time_budget_seconds"]} --wall-seconds {m["batch_wall_seconds"]} '
                     f'--output outputs/reproduce_{m["partition"]}_new')
    lines += ['```', '',
              '时间预算内实际完成的搜索步数会随机器负载变化；相同种子的原子采样已回归验证可重复。完整参数、库排除清单、代码哈希和运行时版本见 `audit.json` 与每次运行的 `run_metadata.json`。', '',
              '## 逐例文件', '',
              '“—”表示本次没有相应输出。全量数值和绝对路径另见 `comparison.csv`。', '',
              '| 集合 | 材料 | 描述/目标 | 程序 CIF | 五类几何 | 结构匹配 |', '|---|---|---|---|---|---|']
    for row in table:
        label = row['材料ID']+' '+row['化学式']
        inputs = f"[描述]({row['描述路径']}) / [目标]({row['目标CIF路径']})"
        cif = f"[CIF]({row['生成CIF路径']})" if row['生成CIF路径'] else '—'
        state = '通过' if row['全部几何约束符合'] else ('未通过' if row['五类文本质量合格'] else '预检缺项')
        lines.append(f"| {row['集合']} | {label} | {inputs} | {cif} | {state} | {'是' if row['StructureMatcher匹配'] else '否/未比较'} |")
    lines += ['', '## 已生成但未满足的类别', '',
              '一个案例可同时在多个类别失败；以下计数不可相加当作失败结构数。', '',
              '| 类别 | 开发集失败数 | 独立测试集失败数 |', '|---|---:|---:|']
    for category in (*CATEGORIES,'other'):
        counts = [sum((r.get('comparison') or {}).get('generated_constraint_validation',{})
                      .get('category_matches',{}).get(category) is False
                      for r in all_rows if r['partition']==p) for p in ('development','blind')]
        lines.append('| '+ZH.get(category,'其它位点、晶系或邻居方法检查')+' | '+' | '.join(map(str,counts))+' |')
    if baseline:
        old = json.loads((baseline.resolve()/'results.json').read_text(encoding='utf-8'))
        paired = [r for r in old['rows'] if r.get('source_quality',{}).get('high_quality')
                  and row_by_mid.get(r['material_id'],{}).get('source_quality',{}).get('high_quality')]
        before = sum(bool((r.get('comparison') or {}).get('high_quality_constraint_pass')) for r in paired)
        after = sum(bool((row_by_mid[r['material_id']].get('comparison') or {}).get('high_quality_constraint_pass')) for r in paired)
        lines += ['', '## 开发集前后对照', '',
                  f'此前不含搜索的 v2 开发运行和本次运行共同通过文本质量预检的 {len(paired)} 个案例中，'
                  f'全部已述几何约束通过：此前 {before} 个，本次 {after} 个。描述修订、随机采样修复和搜索预算同时变化，'
                  '该对照只能展示整体结果，不能据此单独量化某一项修改的贡献。独立测试结果未用于继续修改本次冻结代码。']
    (output/'README.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(json.dumps({'output':str(output),'cases':len(table),'code_drift':[r['source_code_changed_since_run'] for r in audit_runs],
                      'production_database_unchanged':all(r['production_database_unchanged'] for r in audit_runs)},ensure_ascii=False,indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--runs', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    run(args.dataset, args.runs, args.output, args.baseline)
