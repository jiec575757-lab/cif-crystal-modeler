"""Expose grounded reader output and unknowns before any structure search."""
from copy import deepcopy
import json
from pathlib import Path

from modeling_catalog import GEOMETRIES


STANDARD_EXAMPLE = '''化学式: NaCl
结构类型: 岩盐
空间群: Fm-3m (No. 225)
Na周围有六个Cl原子，形成八面体，总配位数为6。
Cl周围有六个Na原子，形成八面体，总配位数为6。
NaCl6八面体之间共角和共边，形成三维网络。
晶格: a=b=c=5.64 Å，alpha=90度，beta=90度，gamma=90度。
Na-Cl键长范围: 2.80-2.84 Å。
'''

STRUCTURE_INFORMATION_PROMPT = '''为提高结构重建的准确性，请尽量提供以下信息；不知道的项目可以写“未知”。

1. 化学式：元素及其比例；掺杂、缺位时注明组成。
2. 空间群：国际编号 1–230、符号及已知的轴设置或原点约定。
3. 晶格参数和晶胞角：a、b、c（Å），α、β、γ（度）；说明惯用胞或原胞。
4. Z 值：所述晶胞包含的化学式单元数，并说明所采用的化学式。
5. 不等价位点数量：分别列出各元素的不等价位点数并命名，如 O1、O2。
6. Wyckoff 位置：每个位点的字母和多重度，如 4c。
7. 每个位点的分数坐标，或至少内部自由参数：坐标必须与上述晶胞和空间群设置一致。
8. 位点级邻居关系：每个中心位点周围有哪些位点、各几个；区分总配位数和分项数量。
9. 键长范围和键长分裂：注明元素对或位点对、单位、每组距离及其数量。
10. 占位率和元素有序方式：注明全占据、混占、部分占据以及元素在各位点的分布。
11. 多面体共享的具体位点和周期平移：写明中心、对方中心、共用配体位点及其晶胞平移 (h,k,l)，以及链/层/三维连接。

完整晶格与坐标用于结构重建；缺少坐标时，同一组配位和连接条件可能对应多个结构。
未知信息保留为未知，候补附带假设，生成成功不等于已满足全部条件。
部分占据可在描述中注明；当前 CIF 事实审计仅支持有序全占据结构，不会自动替换为有序结构。
'''

FIELD_LABELS = {'space_group': '空间群', 'prototype': '结构类型 / 原型',
                'lattice': '晶格参数', 'coordination': '局部配位环境',
                'neighbor_details': '完整邻居清单', 'geometry': '局部几何 / 多面体',
                'sharing': '多面体共角、共边或共面关系', 'network': '链、层或三维网络',
                'length_scale': '长度尺度（晶格、键长、体积或密度至少一种）'}


def effective_description(request):
    """Human-readable projection of parsed values, without filling unknowns.

    input.json remains the exact replay format (including partial inventories,
    explicit coordinates, negative conditions and unresolved contradictions).
    """
    from candidate_policy import neighbor_inventory_incomplete
    r = request
    lines = [f"化学式: {r['formula']}", f"结构类型: {r.get('prototype') or '未知'}",
             f"空间群: {r.get('space_group') or '未知'}"]
    if r.get('crystal_system'):
        from crystallographic_consistency import SYSTEM_NAMES
        lines.append('明示晶系: ' + SYSTEM_NAMES[r['crystal_system']])
    consistency = r.get('crystallographic_consistency', {})
    if consistency.get('supported_variant'):
        lines.append('原型构造说明: ' + consistency['supported_variant'])
    for issue in consistency.get('checks', []):
        if not issue['match']:
            lines.append('晶体学条件冲突: ' + issue['message'])
    if r.get('lattice'):
        lines.append('晶格: ' + ', '.join(f'{key}={value:g}' for key, value in r['lattice'].items()) + '（长度 Å，角度 °）。')
    if r.get('cell'):
        cell=r['cell']
        lines.append(f"晶胞约定: {cell.get('basis','未知')}；位点列表: {cell.get('site_mode','未知')}；原子数: {cell.get('atom_count','未知')}。")
        if cell.get('excluded_bases'):
            lines.append('原文排除的晶胞约定: '+', '.join(cell['excluded_bases'])+'（仅凭否定不补选另一种晶胞）。')
        if cell.get('Z') is not None:
            lines.append(f"晶胞 Z 值: {cell['Z']:g}。")
    if r.get('inequivalent_site_counts') is not None:
        lines.append('不等价位点数量: '+', '.join(f'{e}={n}' for e,n in r['inequivalent_site_counts'].items())+'。')
    if r.get('ordering'):
        lines.append('元素有序方式: '+{'fully_ordered':'全占据、有序'}.get(r['ordering'],r['ordering'])+'。')
    for s in r['sites']:
        counts = s.get('neighbor_elements', {})
        positive = [('至少' if key in s.get('neighbor_elements_lower_bounds',{}) else '') + f'{value}个{key}原子'
                    for key, value in counts.items() if value is not None]
        parts = [s['label'] + ('周围有' + '、'.join(positive) if positive else '局部配位未知')]
        if neighbor_inventory_incomplete(s):
            parts.append('其余邻居未知')
        if s.get('coordination') is not None:
            parts.append(f"总配位数为{s['coordination']}")
        if s.get('shape'):
            parts.append('形成' + GEOMETRIES.get(s['shape'], (s['shape'],))[0])
        if s.get('geometry_preference') == 'irregular':
            parts.append('不形成规则多面体')
        lines.append('，'.join(parts) + '。')
        for observation in s.get('geometry_observations',[]):
            if observation.get('hard_shape') and not (observation.get('comparison_references') or
                                                     observation.get('excluded_shapes')):
                continue
            names=lambda keys:' / '.join(GEOMETRIES.get(k,(k,))[0] for k in keys)
            if observation.get('candidates') and not observation.get('hard_shape'):
                labels={'alternatives':'备选形状','distorted':'畸变','inferred_from_coordination':'仅由配位数推定',
                        'uncertain':'不确定'}
                tags='、'.join(labels.get(k,k) for k in observation.get('qualifiers',[]))
                lines.append(f"{s['label']}几何描述: {names(observation['candidates'])}（{tags or '待核验'}；未转成理想形状硬约束）。")
            if observation.get('comparison_references'):
                lines.append(f"{s['label']}比较参考: {names(observation['comparison_references'])}（比较对象，不是实际构型，不用于推导配位数）。")
            if observation.get('excluded_shapes'):
                lines.append(f"{s['label']}否定的形状: {names(observation['excluded_shapes'])}（保留否定，未验证）。")
        if s.get('wyckoff'):
            lines.append(f"{s['label']} Wyckoff位置: {s['wyckoff']}。")
        elif s.get('wyckoff_input'):
            lines.append(f"{s['label']} 输入晶胞Wyckoff字母: {s['wyckoff_input']}；该胞多重度: {s.get('multiplicity','未知')}。")
        if 'frac_coords' in s:
            lines.append(f"{s['label']} 分数坐标: "+', '.join(f'{x:g}' for x in s['frac_coords'])+'。')
        if 'cart_coords' in s:
            lines.append(f"{s['label']} 笛卡尔坐标: "+', '.join(f'{x:g}' for x in s['cart_coords'])+' Å。')
        if 'occupancy' in s:
            lines.append(f"{s['label']} 占位率: {s['occupancy']:g}。")
        if s.get('neighbor_sites'):
            neighbors = '、'.join(('至少' if label in s.get('neighbor_sites_lower_bounds',{}) else '') + f'{n}个{label}' if n is not None else f'{label}数量未知'
                                 for label, n in s['neighbor_sites'].items())
            if neighbor_inventory_incomplete(s, 'neighbor_sites'):
                neighbors += '，其余位点邻居未知'
            lines.append(f"{s['label']}位点邻居: " + neighbors + '。')
        for element, bounds in s.get('bond_ranges', {}).items():
            lines.append(f"{s['label']}-{element}键长范围: {bounds[0]:g}-{bounds[1]:g} Å。")
        for element, values in s.get('bond_distributions', {}).items():
            lines.append(f"{s['label']}-{element}键长分布: " + '、'.join(f"{v['count']}条{v['distance']:g} Å" for v in values) + '。')
    for q in r['sharing']:
        center = q.get('center_site') or q.get('center_element')
        names = {'corner-sharing': '共角', 'edge-sharing': '共边', 'face-sharing': '共面'}
        modes = ', '.join(f'{names.get(mode, mode)}: ' + ('存在，数量未知' if n is None else str(n)) for mode, n in q['counts'].items())
        lines.append(f"多面体连接: 中心={center}, 对方={q['partner_element']}, 配体={q['ligand']}, {modes}。")
    for q in r['networks']:
        lines.append(f"Network constraint: {q['center_element']} ligand={q['ligand']} mode={q['mode']} dimension={q['dimension']}")
    if 'shared_vertex_counts' in r:
        lines.append(f"共享顶点计数: {len(r['shared_vertex_counts'])}类；完整清单={r.get('shared_vertex_counts_complete',False)}。")
        for q in r['shared_vertex_counts']:
            lines.append(f"{q['center_site']}与{q['partner_site']}通过{q['ligand']}共享{q['common_vertex_count']}个周期顶点，共{q['count']}个相邻配位环境。")
    for key,name in [('periodic_neighbors','带周期平移的位点邻居'),('periodic_sharing','共享顶点和周期平移')]:
        if key in r:
            lines.append(f"{name}: 已读取{len(r[key])}条；具体坐标与平移保存在 input.json 和读取报告中。")
    if r.get('graph_dimension') is not None:
        lines.append({0: '整体网络: 孤立单元。', 1: '整体网络: 一维链状网络。',
                      2: '整体网络: 二维层状网络。', 3: '整体网络: 三维网络。'}[r['graph_dimension']])
        lines.append('整体维度检查口径: 所选邻居算法的周期图，各连通分量平移秩的最大值；几何近邻不等于实测化学键。')
    for q in r.get('semantic_networks',[]):
        lines.append(f"局部网络描述: {q['center_site']}，{q['dimension']}维（尚未核验局部子网络，不替代整体维度）。")
    for q in r.get('network_annotations',[]):
        lines.append('网络说明（未转成整体维度硬约束）: '+q['text']+'；'+q['reason']+'。')
    for name in ['volume', 'density']:
        value = r.get('length_constraints', {}).get(name)
        if value:
            lines.append(f"{'晶胞体积' if name == 'volume' else '密度'}: {value['value']:g} {value['unit']}。")
    return '\n'.join(lines) + '\n'


def build_reading_report(request):
    from candidate_policy import missing_information
    unknown, incomplete = missing_information(request)
    unknown = list(unknown)
    for site in request['sites']:
        if not site.get('shape') and not site.get('geometry_preference'):
            unknown.append('geometry.' + site['label'])
    missing = []
    for key in dict.fromkeys(unknown):
        field, _, site = key.partition('.')
        label = FIELD_LABELS.get(field, field) + (f'（{site}）' if site else '')
        missing.append({'field': key, 'label': label, 'required': False})
    parsed = {k: deepcopy(request.get(k)) for k in ['formula', 'elements', 'space_group', 'crystal_system', 'prototype',
        'lattice', 'sites', 'sharing', 'networks', 'graph_dimension', 'length_constraints', 'site_counts_complete',
        'cell', 'explicit_coordinates', 'sharing_statistics', 'semantic_relations', 'semantic_networks', 'negated_relations',
        'network_annotations','graph_dimension_basis', 'inequivalent_site_counts', 'ordering',
        'shared_vertex_counts', 'shared_vertex_counts_complete', 'periodic_neighbors', 'periodic_sharing']}
    parsed['explicit_model_parameters'] = {k: deepcopy(request['base_spec'][k]) for k in
        ['sites', 'parameters', 'oxygen_x', 'element_roles', 'prototype_map', 'role_elements', 'constraints']
        if request.get('base_spec', {}).get(k)}
    audit = deepcopy(request.get('text_review', {}))
    return {'schema_version': 3, 'parsed_fields': parsed,
            'effective_text': effective_description(request),
            'cleaned_text': request.get('normalized_text', ''),
            'normalization_changes': deepcopy(request.get('normalization_changes', [])),
            'formula_diagnostics': deepcopy(request.get('formula_diagnostics', {})),
            'space_group_evidence': deepcopy(request.get('space_group_evidence', [])),
            'crystal_system_evidence': deepcopy(request.get('crystal_system_evidence', [])),
            'crystallographic_consistency': deepcopy(request.get('crystallographic_consistency', {})),
            'missing_fields': missing, 'information_incomplete': incomplete,
            'sentences': audit.get('sentences', []),
            'pending_sentences': audit.get('pending_sentences', []),
            'field_claims': deepcopy(request.get('field_claims', [])),
            'extraction_conflicts': deepcopy(request.get('extraction_conflicts', [])),
            'unresolved_mentions': deepcopy(request.get('unresolved_mentions', [])),
            'mentioned_but_unread': [q for q in audit.get('field_mentions', []) if q['status']=='mentioned_unread'],
            'table_cells': deepcopy(audit.get('table_cells', [])),
            'source_mapping': deepcopy(request.get('source_mapping', [])),
            'cell_consistency': deepcopy(request.get('cell_consistency', {})),
            'extraction_backend': request.get('extraction_backend'),
            'llm_conversion': deepcopy(request.get('llm_conversion')),
            'warnings': list(request.get('warnings', [])),
            'unverified_terms': list(request.get('unverified_terms', [])),
            'scope': '仅展示实际读取的条件；缺失值保留未知。读取成功不表示候选符合这些条件。'
                     '规范化文本是便于核对的摘要，input.json保存完整可重放条件。'}


def reading_summary(report):
    lines = ['已读取的有效条件', report['effective_text'].strip(), '', '缺失 / 尚未填写的信息']
    lines += ['• ' + item['label'] for item in report['missing_fields']] or ['常用字段已填写。']
    conversion = report.get('llm_conversion')
    if conversion:
        lines += ['', '大语言模型转换（实验）', '状态: '+conversion['status'],
                  '字段处理: '+json.dumps(conversion.get('counts', {}), ensure_ascii=False)]
        if conversion.get('error'): lines.append(conversion['error'])
        for fact in conversion.get('facts', []):
            lines.append(f"[{fact['decision']}] {fact['field']} ({fact.get('subject') or ''}) = {fact['value']}")
            if fact.get('reason'): lines.append('  '+fact['reason'])
        lines += ['模型列出的缺失信息: '+', '.join(conversion.get('unknowns', [])), conversion['limits']]
    lines += ['', '原文逐句读取情况']
    labels = {'represented': '已读取', 'partial': '部分读取 / 待核验',
              'unrecognized': '未识别', 'unspecified': '明确为未知', 'ignored': '装饰 / 标题已跳过'}
    for sentence in report['sentences']:
        lines.append(f"[{labels.get(sentence['status'], sentence['status'])}] {sentence['text']}")
        if sentence['represented_fields']:
            lines.append('  已读字段: ' + ', '.join(sentence['represented_fields']))
        if sentence['reasons']:
            lines.append('  待核验原因: ' + '; '.join(sentence['reasons']))
    if report['warnings']:
        lines += ['', '读取警告', *report['warnings']]
    if report.get('field_claims'):
        lines += ['', '逐项原文证据（explicit=明示，derived=推导，assumed=假设）']
        for claim in report['field_claims']:
            ev=claim['evidence'][0]
            lines.append(f"[{claim['status']}/{claim['origin']}] {claim['field']} = {claim['value']}")
            if claim.get('request_validation','matched')!='matched':
                lines.append('  当前请求已改变或删除该条件，需重新核验。')
            lines.append(f"  第{ev['line_start']}行，原文字位置{ev['start']}:{ev['end']}: {ev['quote']}")
            if claim.get('derivation'): lines.append('  依据: '+claim['derivation'])
    if report['normalization_changes']:
        lines += ['', '文本清理', *[f"• {q['operation']} ({q['occurrences']}处)" for q in report['normalization_changes']]]
    lines += ['', report['scope']]
    return '\n'.join(lines)


def save_reading_files(request, folder):
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    report = request.get('reading_report') or build_reading_report(request)
    (folder / 'reading_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (folder / 'effective_description.txt').write_text(report['effective_text'], encoding='utf-8')
    (folder / 'reading_summary.txt').write_text(reading_summary(report) + '\n', encoding='utf-8')
    if request.get('llm_conversion'):
        (folder / 'llm_conversion.json').write_text(json.dumps(request['llm_conversion'], ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        (folder / 'generator_description.txt').write_text(request['llm_conversion'].get('generator_text','')+'\n', encoding='utf-8')
    return report
