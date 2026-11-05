"""Traceable provisional-model selection; source evidence is not a prediction.

Composition and coarse geometry are gates. Parsed constraint matching precedes
source preference; simplicity is a final tie breaker, never an energy optimum.
"""
from copy import deepcopy
from functools import lru_cache
import itertools
import json
import math

import numpy as np
from pymatgen.analysis.molecule_structure_comparator import CovalentRadius
from pymatgen.core import Element


POLICY = {
    'version': 'constraint-gated-reference-first-v4-symmetry-initial',
    'stages': ['user_reference_coordinates', 'input_coordinates', 'same_composition_reference', 'prototype_completion',
               'constrained_generation', 'geometric_placeholder'],
    'ranking': ['admission_class', 'exact_composition_and_coarse_geometry', 'grounded_input_coordinates', 'parsed_constraint_match',
                'weighted_constraint_conflicts', 'source_priority', 'reference_evidence',
                'reference_hull_energy_when_applicable', 'reference_modified',
                'primitive_atom_count', 'inequivalent_site_count', 'metric_anisotropy'],
    'scope': '有限候选排序；待核验原句不算已满足，不证明唯一晶相或能量全局最优。',
    'admission_rule': '非用户明示坐标候选必须通过组成、距离和全部已解析且支持的条件；失败候选只供诊断。',
    'placeholder_rule': '没有通过完整验收的候选时，先保留已有的组成和指定实际空间群候选，再按组成与空间群采样初始排列；有限采样失败才输出组成占位。初始排列不算成功建模，全部未满足条件保留。',
    'default_conditions': '未提供温度、压力时，不推断指定温压下的稳定相。',
    'source_priority': {'user_reference_coordinates':0, 'input_coordinates':1,
                        'documented_same_composition_reference': 2, 'prototype_completion': 3,
                        'undocumented_import_or_constrained_generation': 4, 'geometric_placeholder': 5},
    'evidence_preference': ['experimental_origin_flag', 'stable_calculation_or_hull_at_most_0.001_eV_per_atom',
                            'documented_source', 'unverified_user_import'],
}


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def reference_metadata(row):
    provenance = row.get('provenance', row.get('provenance_json', {})) or {}
    if isinstance(provenance, str):
        provenance = json.loads(provenance)
    theoretical = row.get('theoretical', provenance.get('theoretical'))
    theoretical = None if theoretical is None else bool(theoretical)
    hull = _number(row.get('energy_above_hull', provenance.get('energy_above_hull')))
    source = row.get('source') or provenance.get('source') or 'unspecified reference'
    identified = bool(row.get('source_sha256') or provenance.get('source')
                      or source not in {'unspecified reference', 'user imported CIF'})
    documented = bool(provenance.get('verified_reference') or
                      source not in {'unspecified reference', 'user imported CIF'})
    experimental = theoretical is False
    stable = provenance.get('is_stable')
    # Experimental provenance is an evidence preference, not an energy claim.
    evidence_rank = (0 if experimental and identified else
                     1 if identified and (stable is True or hull is not None and hull <= .001) else
                     2 if identified and documented else 3)
    return {
        'material_id': row.get('material_id', row.get('reference_material_id')),
        'source': source, 'reference_cif': row.get('standard_cif', row.get('reference_cif')),
        'source_sha256': row.get('source_sha256'),
        'theoretical': theoretical, 'experimental_origin_flag': experimental,
        'energy_above_hull_eV_per_atom': hull, 'is_stable_in_reference_database': stable,
        'evidence_rank': evidence_rank, 'traceable_source': identified,
        'reference_reliability_documented': documented,
        'provenance': provenance,
        'scope': '实验来源标记和数据库能量仅是参考证据；没有重新验证候选的稳定性。',
    }


CLASH_RADIUS_FACTOR = .75


@lru_cache(maxsize=512)
def pair_distance_floor(a, b):
    """Empirical clash floor, not a bond-length or stability prediction."""
    radius = lambda e: float(CovalentRadius.radius.get(e) or Element(e).atomic_radius or 1.3)
    return max(.6, CLASH_RADIUS_FACTOR * (radius(a) + radius(b)))


def geometry_sanity(structure):
    """Conservative element-pair clash screening, including self translations.

    This deliberately checks only extreme compression. A pass is not a bond,
    valence, density, or potential-energy calculation.
    """
    result = {'method': 'distance >= max(0.6 Å, 0.75*(covalent_radius_1+covalent_radius_2))',
              'scope': '粗略排除过近原子；不保证键长、价态、连接或能量合理。', 'violations': []}
    if not structure.is_ordered:
        return {**result, 'passed': True, 'chemistry_checked': False,
                'note': '混合占据仅保留平均组成，未进行元素对距离核验。'}
    symbols = [site.specie.symbol for site in structure]
    reduced = structure.lattice.get_lll_reduced_lattice().matrix
    translations = np.asarray([v for v in itertools.product(range(-2, 3), repeat=3) if any(v)])
    self_distance = float(np.linalg.norm(translations @ reduced, axis=1).min())
    distances = structure.distance_matrix
    pair_minimum = {}
    for i, a in enumerate(symbols):
        key = tuple(sorted((a, a)))
        pair_minimum[key] = min(pair_minimum.get(key, float('inf')), self_distance)
        for j in range(i + 1, len(symbols)):
            key = tuple(sorted((a, symbols[j])))
            pair_minimum[key] = min(pair_minimum.get(key, float('inf')), float(distances[i, j]))
    for (a, b), distance in sorted(pair_minimum.items()):
        threshold = pair_distance_floor(a, b)
        if distance < threshold:
            result['violations'].append({'elements': [a, b], 'distance_A': distance,
                                         'minimum_A': threshold})
    return {**result, 'passed': not result['violations'], 'chemistry_checked': True}


def source_stage(row):
    if row.get('user_reference_model'):
        return 'user_reference_coordinates'
    if row.get('input_coordinate_model'):
        return 'input_coordinates'
    if row.get('source_stage'):
        return row['source_stage']
    source = row.get('source', '').lower()
    if 'reference database' in source or 'same-composition' in source:
        return 'same_composition_reference'
    if 'prototype' in source or 'substitution' in source or 'zincblende construction' in source:
        return 'prototype_completion'
    if row.get('fallback'):
        return 'geometric_placeholder'
    return 'constrained_generation'


def _space_group_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= 230 else None


def candidate_space_groups(row):
    """Return requested and measured groups used by the hard admission gate."""
    requested = _space_group_number(row.get('requested_space_group'))
    export = row.get('cif_export') or row.get('cif_roundtrip', {}).get('symmetry_export') or {}
    actual = (_space_group_number(row.get('actual_space_group'))
              or _space_group_number(export.get('cif_readback_space_group'))
              or _space_group_number((row.get('features') or {}).get('space_group_number')))
    return requested, actual


def candidate_admission(row):
    """Separate missing/unchecked information from a failed explicit condition."""
    check = row['validation']
    failed = [q for q in check.get('checks', []) if not q['match']]
    formula_checks = [q for q in check.get('checks', []) if q['constraint'] == 'formula']
    exact = bool(formula_checks) and all(q['match'] for q in formula_checks)
    safe = row.get('geometry_sanity', {}).get('passed') is True
    grounded = bool(row.get('input_coordinate_model') or row.get('user_reference_model'))
    passed = bool(check.get('accepted') and not failed and exact and safe)
    requested_group, actual_group = candidate_space_groups(row)
    group_matches = requested_group is None or actual_group == requested_group
    if row.get('cif_roundtrip', {}).get('passed') is False:
        status, selectable, eligible = 'rejected_cif_readback', False, False
        reason = '实际写出的 CIF 未通过回读检查，不能作为输出候补。'
    elif requested_group is not None and actual_group is None:
        status, selectable, eligible = 'rejected_space_group_unverified', False, False
        reason = '用户明确给出了空间群，但候选的实际空间群未能核验。'
    elif not group_matches:
        status, selectable, eligible = 'rejected_space_group', False, False
        reason = f'用户指定空间群 {requested_group}，候选实际回读为 {actual_group}；显式空间群是硬约束。'
    elif not exact or not safe:
        status, selectable, eligible = 'rejected_geometry_or_composition', False, False
        reason = '组成或元素对距离未通过硬性检查。'
    elif grounded:
        status = 'grounded_coordinates' if passed else 'grounded_coordinates_with_conflicts'
        selectable, eligible = True, passed
        reason = '保留用户明示的参考/位点坐标；逐项报告与正文条件的差异。'
    elif source_stage(row) == 'geometric_placeholder':
        status, selectable, eligible = 'geometric_placeholder', True, False
        reason = '几何起点，已核验条件和未满足条件见报告；未通过完整结构建模验收。'
    elif passed:
        status, selectable, eligible = 'parsed_constraints_passed', True, True
        reason = '全部已解析且支持的条件通过；未核验文字和未知参数仍单独记录。'
    else:
        status, selectable, eligible = 'rejected_constraints', False, False
        reason = '存在未满足的明示条件，只保留作诊断，不能选为合格候补。'
    failed_constraints = [q['constraint'] for q in failed]
    if not group_matches and 'space_group' not in failed_constraints:
        failed_constraints.append('space_group')
    return {'status': status, 'can_select': selectable, 'eligible_model': eligible,
            'counts_as_model': eligible, 'reason': reason,
            'requested_space_group': requested_group, 'actual_space_group': actual_group,
            'space_group_matches': group_matches, 'failed_constraints': failed_constraints}


def rank_candidate(row):
    check = row['validation']
    safe = row.get('geometry_sanity', {}).get('passed') is True
    formula_checks = [c for c in check.get('checks', []) if c['constraint'] == 'formula']
    exact = bool(formula_checks) and all(c['match'] for c in formula_checks)
    reference = row.get('reference_evidence', {})
    modified = row.get('reference_modified', False)
    hull = reference.get('energy_above_hull_eV_per_atom')
    applicable = source_stage(row) == 'same_composition_reference' and not modified
    priority = source_priority(row)
    # An explicitly supplied reference is authoritative.  A conflicting prose
    # clause is reported against it, but must not silently replace its lattice
    # and coordinates with a prototype or database phase.
    admission = candidate_admission(row)
    grounded = row.get('input_coordinate_model',False) or row.get('user_reference_model',False)
    tier = (0 if grounded and admission['can_select'] else
            1 if admission['eligible_model'] else 2 if admission['can_select'] else 3)
    authority = 0 if row.get('user_reference_model') else 1
    return (tier, authority, not (safe and exact), not grounded,
            not check['accepted'], check.get('penalty', 999),
            priority, reference.get('evidence_rank', 4),
            hull if hull is not None and applicable else 999., modified,
            *row['simplicity'], row.get('material_id') or row.get('reference_material_id') or row['source'])


def source_priority(row):
    stage = source_stage(row)
    # An imported CIF with no reliability evidence is kept as an alternative,
    # but cannot displace a matching named prototype merely because it shares
    # the formula. Its provenance remains "same composition" in the report.
    if stage == 'same_composition_reference' and row.get('reference_evidence', {}).get('evidence_rank', 4) > 2:
        return POLICY['stages'].index('constrained_generation')
    return POLICY['stages'].index(stage)


def usable(row):
    return candidate_admission(row)['eligible_model']


def neighbor_inventory_incomplete(site, field='neighbor_elements'):
    """Distinguish an open list from one already covering a known total.

    Parsing flags stay unchanged: this is only a reporting check. Element
    totals and indexed-site details are checked separately, so a complete
    element list never fills in unspecified inequivalent-site neighbors.
    """
    counts = site.get(field, {})
    if any(value is None for value in counts.values()):
        return True
    if not site.get(field + '_partial'):
        return False
    total = _number(site.get('coordination'))
    numbers = [_number(value) for value in counts.values()]
    if total is None or total < 0 or any(value is None or value < 0 for value in numbers):
        return True
    return not math.isclose(sum(numbers), total, rel_tol=0, abs_tol=1e-8)


def missing_information(request):
    unknown = [key for key in ['space_group', 'prototype', 'lattice'] if not request.get(key)]
    if not request['sites']:
        unknown.append('coordination')
    else:
        for element in request['elements']:
            sites = [s for s in request['sites'] if s['element'] == element]
            if not sites:
                unknown.append('coordination.' + element)
            for site in sites:
                if site.get('coordination') is None:
                    unknown.append('coordination.' + site['label'])
                if (neighbor_inventory_incomplete(site) or
                        neighbor_inventory_incomplete(site, 'neighbor_sites')):
                    unknown.append('neighbor_details.' + site['label'])
    if not request['sharing']:
        unknown.append('sharing')
    if not request.get('networks') and request.get('graph_dimension') is None:
        unknown.append('network')
    scale_known = bool(request.get('lattice') or any(request.get('length_constraints', {}).get(k)
                                                  for k in ['volume', 'density'])
                       or any(s.get('bond_ranges') for s in request['sites']))
    if not scale_known:
        unknown.append('length_scale')
    # A specified prototype can provide local and network topology. Report
    # missing fields anyway, without requiring every redundant input field.
    incomplete = (not request.get('space_group') or not scale_known
                  or not request.get('prototype') and
                  (not request['sites'] or not request['sharing']))
    if request.get('explicit_coordinates',{}).get('usable'):
        # A complete coordinate model does not require a redundant prototype.
        incomplete=False
    return list(dict.fromkeys(unknown)), bool(incomplete)


def structure_summary(row):
    structure = row['structure']; features = row.get('features', {})
    return {'formula': structure.composition.reduced_formula,
            'space_group_number': features.get('space_group_number'),
            'space_group_symbol': features.get('space_group'),
            'cell_atoms': len(structure), 'primitive_atoms': row['simplicity'][0],
            'inequivalent_sites': row['simplicity'][1],
            'lattice': features.get('lattice', dict(zip(
                ['a', 'b', 'c', 'alpha', 'beta', 'gamma'], map(float, structure.lattice.parameters)))),
            'volume_per_atom_A3': float(structure.volume / len(structure)),
            'density_g_cm3': float(structure.density),
            'minimum_periodic_distance_A': row.get('minimum_distance'),
            'site_environments': [{k: orbit.get(k) for k in ['label', 'element', 'coordination',
                'neighbor_elements', 'bond_ranges']} for orbit in features.get('orbits', [])]}


def completion_assumptions(row, unknown):
    notes = list(row.get('assumptions', []))
    if source_stage(row) == 'user_reference_coordinates':
        notes.append('使用用户指定参考 CIF 的晶格、分数坐标和位点排列；文本条件仅用于核验，未用原型替换参考几何。')
    if source_stage(row) == 'same_composition_reference':
        notes.append('采用同组成参考 ' + str(row.get('material_id', '未编号')) +
                     '；未提供的原子占位、内部坐标和结构细节由参考补全。')
    if 'space_group' in unknown:
        notes.append('空间群未确定，采用候选的实际对称性；不是从缺失信息唯一推断得到。')
    if 'length_scale' in unknown:
        notes.append('长度尺度未确定，沿用参考尺度或生成器估计值；未计算平衡晶格。')
    if row.get('reference_modified'):
        notes.append('已调整参考结构的长度尺度；数据库能量和稳定性标记未重新计算。')
    if row.get('reference_evidence') and source_stage(row) != 'same_composition_reference':
        notes.append('参考材料经过元素替换，其能量和稳定性标记不能用于证明新组成的稳定性。')
    return list(dict.fromkeys(notes))


def candidate_metadata(row, rank, cif):
    evidence = deepcopy(row.get('reference_evidence'))
    if evidence:
        evidence['energy_applies_to_candidate'] = (source_stage(row) == 'same_composition_reference'
                                                   and not row.get('reference_modified', False))
    return {'rank': rank, 'cif': str(cif) if cif is not None else None, 'source': row['source'], 'source_stage': source_stage(row),
            'experimental_backend': row.get('experimental_backend'),
            'feedback_round': row.get('feedback_round'), 'sample': row.get('sample'),
            'generation_prompt': row.get('prompt'),
            'source_priority': source_priority(row),
            'material_id': row.get('material_id'), 'reference_material_id': row.get('reference_material_id'),
            'reference_cif': row.get('reference_cif'), 'reference_evidence': evidence,
            'reference_modified': row.get('reference_modified', False),
            'element_mapping': row.get('element_mapping'), 'simplicity': row['simplicity'],
            'input_coordinate_model':row.get('input_coordinate_model',False),
            'admission': candidate_admission(row),
            'cif_roundtrip': deepcopy(row.get('cif_roundtrip')),
            'reconstruction':deepcopy(row.get('reconstruction')),
            'rank_key': list(rank_candidate(row)), 'geometry_sanity': row.get('geometry_sanity'),
            'assumptions': row.get('assumptions', []), 'validation': row['validation'],
            'structure_summary': structure_summary(row)}


def candidate_differences(candidates):
    if not candidates:
        return []
    selected = candidates[0]; base = selected['structure_summary']; result = []
    for candidate in candidates[1:]:
        summary = candidate['structure_summary']; differences = {}
        for key in ['space_group_number', 'primitive_atoms', 'inequivalent_sites', 'site_environments']:
            if base[key] != summary[key]:
                differences[key] = {'selected': base[key], 'candidate': summary[key]}
        for key in ['density_g_cm3', 'volume_per_atom_A3', 'minimum_periodic_distance_A']:
            if base[key] is not None and summary[key] is not None and abs(base[key] - summary[key]) > 1e-6:
                differences[key] = {'selected': base[key], 'candidate': summary[key]}
        lattice = {key: {'selected': value, 'candidate': summary['lattice'].get(key)}
                   for key, value in base['lattice'].items()
                   if summary['lattice'].get(key) is None or abs(value - summary['lattice'][key]) > 1e-5}
        if lattice:
            differences['lattice'] = lattice
        result.append({'rank': candidate['rank'], 'cif': candidate['cif'], 'source': candidate['source'],
                       'differences': differences,
                       'unmet_constraints': [c for c in candidate['validation']['checks'] if not c['match']],
                       'selection_comparison': '按报告 selection_policy.ranking 顺序比较；数值 rank_key 越小越优先。'})
    return result


def selection_explanation(row, unknown, incomplete, pending):
    stage = source_stage(row); check = row['validation']
    if stage == 'user_reference_coordinates':
        if not check['accepted']:
            kind = 'reference_with_text_conflict'
            reason = '按用户指定参考 CIF 原样保留晶格和坐标；文字条件与参考几何存在差异，冲突逐项记录。'
        elif pending or incomplete:
            kind = 'user_reference_reconstruction'
            reason = '按用户指定参考 CIF 原样重建；未明确或待核验的文字条件不覆盖参考几何。'
        else:
            kind = 'user_reference_reconstruction'
            reason = '按用户指定参考 CIF 原样重建，并通过已解析条件核验。'
    elif stage == 'geometric_placeholder':
        kind = 'geometric_placeholder'
        if 'space_group' in row.get('initial_constraints', []):
            reason = '没有候选通过全部已解析条件，输出已核验组成和指定实际空间群的初始几何；配位、连接等未满足条件仍逐项保留，不算通过完整验收的结构模型。'
        else:
            reason = '没有候选通过全部已解析条件，输出仅保存组成的规则排列或混合占据起点；这不是通过验收的结构模型。'
    elif stage=='input_coordinates' and not check['accepted']:
        kind='constraint_conflict';reason='按原文明示晶格和坐标重建；正文条件与该几何存在差异，保留输入模型并逐项报告。'
    elif not check['accepted']:
        kind = 'constraint_conflict'; reason = '未满足已解析条件，仅保留为诊断候选，不作为通过验收的结构模型。'
    elif pending:
        kind = 'pending_verification'; reason = '已解析条件通过，但原文仍有待核验条件，采用优先来源补全并保留原句。'
    elif incomplete:
        kind = 'provisional_completion'; reason = '输入信息不足，采用优先来源补全；结果不是唯一结构的推断。'
    elif not check['complete_validation']:
        kind = 'pending_verification'; reason = '已解析条件通过，但仍有不支持的核验项，采用优先来源补全并在报告中保留。'
    else:
        kind = 'checked_candidate'; reason = '已解析且支持的条件通过；按来源、参考证据和简洁程度选择。'
    return {'kind': kind, 'source_stage': stage, 'reason': reason,
            'admission': candidate_admission(row),
            'is_provisional': kind != 'checked_candidate', 'unknown_fields': unknown,
            'pending_sentence_count': len(pending), 'parsed_constraints_passed': check['accepted'],
            'scope': POLICY['scope']}
