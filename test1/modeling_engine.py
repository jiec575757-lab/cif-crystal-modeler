"""GUI modeling service: checked retrieval, simple candidates, honest fallback.

A valid composition always gets a finite geometry within the stated resource
limit. That geometry may be preliminary; unsatisfied constraints are never
silently dropped or labeled a fully checked reconstruction.
"""
from copy import deepcopy
from fractions import Fraction
import hashlib
import itertools
import json
import math
from pathlib import Path
import time
import warnings

import numpy as np
from pymatgen.core import Composition, Element, Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from scipy.optimize import least_squares

import cif_builder
import pipeline_config as cfg
from constraints import check_candidate
from modeling_input import finalize_request, parse_text, request_summary
from input_reading import save_reading_files
from structure_database import retrieve, formula_key
from structure_features import extract_features, validation_features
from symmetry_export import export_cif, inspect_cif_export, EXACT_EXPORT_DISPLACEMENT_A
from coordinate_reconstruction import input_symprec, reconstruct
from candidate_policy import (POLICY, candidate_admission, candidate_differences, candidate_metadata,
                              completion_assumptions, geometry_sanity, missing_information,
                              rank_candidate, reference_metadata, selection_explanation,
                              source_stage, usable)


def write_json(path,obj):
    Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def prototype_build_spec(request):
    """Pass construction parameters to the legacy builder, not prose summaries.

    Site-resolved CN and scoped sharing are checked on each finished candidate
    by check_candidate. The legacy extractor's element-level summaries can
    combine inequivalent sites or negated sharing, so cannot gate generation.
    Explicit ordering, tilt, oxygen_x, roles and internal parameters remain.
    The public cif_builder API keeps its own strict validation unchanged.
    """
    base = deepcopy(request['base_spec'])
    base['prototype'] = request.get('crystallographic_consistency', {}).get('construction_prototype') or request.get('prototype')
    constraints = base.setdefault('constraints', {})
    for key in ('coordination', 'coordination_neighbors', 'connectivity',
                'polyhedron_centers', 'polyhedron_ligand'):
        constraints.pop(key, None)
    base['allow_defaults'] = True
    return base


def prototype_is_hard_constraint(request):
    """Only an explicitly named or user-selected prototype gates admission."""
    source = request.get('prototype_source')
    if source is not None:
        return source != 'inferred_candidate'
    return not any('was inferred as a candidate from formula/space group'
                   in warning for warning in request.get('base_spec', {}).get('warnings', []))


def cif_text(structure):
    """Export the measured symmetry, with bounded and checked geometry error."""
    return export_cif(structure)[0]


def row_cif_text(row, request):
    # Explicit user coordinates and reference CIFs require exact preservation;
    # a faithful full-cell representation is preferable to moving those sites.
    if row.get('input_coordinate_model'):
        return export_cif(row['structure'], symprec=input_symprec(request),
                          preserve_exact=True)[0]
    return cif_text(row['structure'])


def write_model_summary(folder,result):
    selection=result['selection']; lines=['# 结构建模与候补说明','',
        f"- 化学式: {result['request']['formula']}",f"- 状态: {result['status']} / {selection['kind']}",
        f"- 模型: {result.get('display_path') or result.get('output') or '未生成主模型'}",f"- 来源: {result['selected_source']}",
        f"- 实际空间群: {result['actual_space_group']}",f"- 选择理由: {selection['reason']}",
        f"- 通过结构候补验收: {'是' if result.get('accepted_model_found') else '否'}",
        '', '## 补全假设','']
    lines.extend('- '+note for note in result['assumptions'])
    lines.extend(['','## 未知信息','',', '.join(result['unknown_fields']) or '没有记录到未知字段。',
                  '', '## 待核验原句',''])
    for sentence in result['pending_sentences']:
        lines.extend(['- '+sentence['text'],'  - 原因: '+'; '.join(sentence['reasons'])])
    if not result['pending_sentences']:lines.append('没有记录到待核验原句；有限规则读取不保证识别任意措辞。')
    lines.extend(['','## 未满足条件',''])
    for check in result['unmet_constraints']:
        lines.append(f"- {check['constraint']}: 目标 {check.get('expected')}；实际 {check.get('actual')}")
    if not result['unmet_constraints']:lines.append('已解析条件中没有发现失败项。')
    lines.extend(['','## 候选差异',''])
    for candidate in result['candidate_differences']:
        fields=', '.join(candidate['differences']) or '摘要几何字段相同，完整坐标有差别'
        lines.append(f"- 候选 {candidate['rank']}: {candidate['source']}；差异字段: {fields}；详见 report.json。")
    if not result['candidate_differences']:lines.append('本次只有一个去重后的输出候选，无法给出多个结构之间的差异。')
    export = result.get('cif_export', {})
    lines.extend(['','## 验证范围','',POLICY['scope'],
        POLICY['admission_rule'], POLICY['placeholder_rule'],
        '元素对距离通过仅排除了粗略过近原子。数据库能量属于参考记录，未重新计算候选能量、力或声子。',
        'CIF 采用经回读检查的对称表示；无法保持几何时退回完整晶胞 P1 表示，原因与实际最大空间群另行记录。',
        f"CIF 声明空间群: {export.get('cif_header_space_group')}；回读坐标空间群: {export.get('cif_readback_space_group')}。",
        f"导出最大位点偏差: {export.get('geometry', {}).get('max_site_displacement_A')} Å；完整检查见 report.json 的 cif_export。",''])
    (folder/'modeling_summary.md').write_text('\n'.join(lines),encoding='utf-8')


def simplicity(structure):
    """Atom count, inequivalent sites, and metric anisotropy, in that order."""
    a=SpacegroupAnalyzer(structure,symprec=cfg.SYMPREC,angle_tolerance=cfg.ANGLE_TOLERANCE)
    p=a.find_primitive() or structure
    dataset=a.get_symmetry_dataset()
    return [len(p),len(set(map(int,dataset.equivalent_atoms))),float(max(p.lattice.abc)/min(p.lattice.abc))]


def integer_counts(formula, max_atoms=512):
    comp=Composition(formula)
    fractions=[Fraction(float(n)).limit_denominator(1000) for n in comp.values()]
    if any(abs(float(f)-float(n))>1e-8 for f,n in zip(fractions,comp.values())):
        raise ValueError('计量不能在允许的有序晶胞中精确表示；需要指定无序占据模型。')
    scale=math.lcm(*(f.denominator for f in fractions));counts=[int(f*scale) for f in fractions]
    divisor=math.gcd(*counts);counts=[n//divisor for n in counts]
    if sum(counts)>max_atoms:
        raise ValueError(f'精确计量至少需要 {sum(counts)} 个原子，超过当前 {max_atoms} 原子上限。')
    return [e.symbol for e in comp.elements],counts


def minimum_periodic_distance(structure):
    # Include translated copies of the same site, also in oblique cells.
    matrix=structure.distance_matrix.copy();np.fill_diagonal(matrix,np.inf)
    minimum=min(float(matrix.min()),min(structure.lattice.abc))
    reduced=structure.lattice.get_lll_reduced_lattice().matrix
    translations=np.asarray([v for v in itertools.product(range(-2,3),repeat=3) if any(v)])
    return min(minimum,float(np.linalg.norm(translations@reduced,axis=1).min()))


def simple_packing(formula, lattice=None):
    """Deterministic regular ordered packing, last resort, not a phase model."""
    elements,counts=integer_counts(formula);species=[e for e,n in zip(elements,counts) for _ in range(n)]
    n=len(species);grid=math.ceil(n**(1/3))
    # A compact orthogonal array with dimensions differing by at most one.
    sizes=min(((a,b,c) for a in range(1,grid+2) for b in range(a,grid+2) for c in range(b,grid+2)
              if a*b*c>=n and c-a<=1),key=lambda q:(math.prod(q),q[-1]/q[0]))
    radii=[float(Element(e).atomic_radius or 1.3) for e in elements]
    spacing=max(2.2,2.15*max(radii))
    metric=dict(a=sizes[0]*spacing,b=sizes[1]*spacing,c=sizes[2]*spacing,alpha=90.,beta=90.,gamma=90.)
    if lattice:metric.update(lattice if isinstance(lattice,dict) else {'a':lattice})
    cell=Lattice.from_parameters(**metric)
    if cell.volume<=0 or not np.isfinite(cell.volume):raise ValueError('晶格参数不能构成有效晶胞。')
    positions=np.asarray(list(itertools.product(*(range(k) for k in sizes)))[:n],float)/np.asarray(sizes)
    s=Structure(cell,species,positions)
    # An impossible tiny cell cannot be both respected and nonoverlapping.
    minimum=minimum_periodic_distance(s)
    assumptions=['没有检索到通过所有要求的结构，采用规则网格上的最小有序计量晶胞。',
                 '元素排列按化学式顺序；未计算能量，也未保证配位或连接拓扑。']
    if minimum<.65:
        s.scale_lattice(s.volume*(.8/minimum)**3)
        assumptions.append('输入长度尺度产生过近原子，初步模型放大晶胞以消除重叠；原始尺度在报告中保留为未满足条件。')
    return {'structure':s,'source':'regular ordered packing fallback','assumptions':assumptions,'fallback':True}


def occupancy_fallback(formula):
    comp=Composition(formula).fractional_composition
    radius=max(float(Element(e.symbol).atomic_radius or 1.3) for e in comp.elements)
    s=Structure(Lattice.cubic(max(3.,2.5*radius)),[comp.as_dict()],[[0,0,0]])
    return {'structure':s,'source':'explicit mixed-occupancy fallback','fallback':True,
            'assumptions':['精确有序计量超出资源上限，改为一个混合占据位点保存平均组成。',
                           '该无序占据是人为初步假设，不代表实际元素占位，也未验证配位或连接。']}


def _uniform_bond_scale(bonds):
    """Return the closest-to-one scale satisfying all bond intervals when possible."""
    if not bonds:
        return None, True

    intervals = [(low / distance, high / distance)
                 for distance, low, high in bonds if distance > 0 and low > 0 and high >= low]
    if not intervals:
        return None, False

    lower = max(interval[0] for interval in intervals)
    upper = min(interval[1] for interval in intervals)
    if lower <= upper:
        return min(max(1.0, lower), upper), True

    # A single isotropic scale cannot satisfy every range. Minimize total squared
    # distance outside the requested intervals over each piecewise-quadratic region.
    breakpoints = sorted({value for interval in intervals for value in interval})
    regions = [(0.0, breakpoints[0])]
    regions.extend(zip(breakpoints, breakpoints[1:]))
    regions.append((breakpoints[-1], float("inf")))
    candidates = set(breakpoints)
    for lo, hi in regions:
        probe = hi / 2 if lo == 0 else (lo + hi) / 2 if hi != float("inf") else lo * 2
        active = []
        for distance, low, high in bonds:
            if probe * distance < low:
                active.append((distance, low))
            elif probe * distance > high:
                active.append((distance, high))
        denominator = sum(distance * distance for distance, _ in active)
        if denominator:
            stationary = sum(distance * bound for distance, bound in active) / denominator
            candidates.add(max(lo, min(hi, stationary)))

    def loss(scale):
        return sum(max(0.0, low - scale * distance, scale * distance - high) ** 2
                   for distance, low, high in bonds)

    scale = min(candidates, key=lambda value: (loss(value), abs(np.log(value))))
    return scale, False


def fit_scale(structure,r, *, estimate_missing=False):
    s=structure.copy();notes=[]
    if r.get('lattice'):
        # Compare the user-facing metric in the conventional cell convention.
        s=SpacegroupAnalyzer(s,symprec=cfg.SYMPREC,angle_tolerance=cfg.ANGLE_TOLERANCE).get_conventional_standard_structure()
        metric=dict(zip(['a','b','c','alpha','beta','gamma'],s.lattice.parameters))
        raw=r['lattice'] if isinstance(r['lattice'],dict) else {'a':r['lattice']}
        metric.update(raw)
        sg=r.get('space_group')
        if sg and sg>=195:
            if 'a' in raw:
                metric.update(b=raw.get('b',raw['a']),c=raw.get('c',raw['a']))
        elif sg and 75<=sg<=194 and 'a' in raw:metric['b']=raw.get('b',raw['a'])
        s=Structure(Lattice.from_parameters(**metric),s.species,s.frac_coords)
        notes.append('显式晶格参数施加到常规胞；未给定的分量继承候选。')
    else:
        scale=r.get('length_constraints',{})
        if scale.get('density'):
            target=scale['density']['value'];s.scale_lattice(s.volume*float(s.density)/target)
            notes.append('按输入密度均匀缩放晶胞。')
        elif scale.get('volume'):
            s=SpacegroupAnalyzer(s,symprec=cfg.SYMPREC,angle_tolerance=cfg.ANGLE_TOLERANCE).get_conventional_standard_structure()
            s.scale_lattice(scale['volume']['value']);notes.append('按输入常规胞体积均匀缩放。')
        else:
            bonds=[]
            for site in r['sites']:
                expected_elements = dict(site.get('neighbor_elements', {}))
                for label, count in site.get('neighbor_sites', {}).items():
                    element = ''.join(ch for ch in label if ch.isalpha())
                    if element:
                        expected_elements[element] = expected_elements.get(element, 0) + int(count)
                center_indices=[i for i,a in enumerate(s) if a.specie.symbol==site['element']]
                if not center_indices:
                    continue
                radius=max(8.,min(s.lattice.abc)*1.1)
                neighbors=s.get_neighbors(s[center_indices[0]],radius)
                for e,bounds in site.get('bond_ranges',{}).items():
                    ds=sorted(n.nn_distance for n in neighbors if n.specie.symbol==e)
                    if not ds:
                        continue
                    count=int(expected_elements.get(e, 0))
                    if not count and len(site.get('bond_ranges',{}))==1:
                        count=int(site.get('coordination', 0))
                    selected=ds[:count] if count else ds[:1]
                    low,high=sorted(map(float,bounds))
                    bonds.extend((float(distance),low,high) for distance in selected)
            ratio,all_ranges_compatible=_uniform_bond_scale(bonds)
            if ratio is not None and not np.isclose(ratio,1.0,rtol=0,atol=1e-10):
                s.scale_lattice(s.volume*ratio**3)
                if all_ranges_compatible:
                    notes.append('按全部已描述邻居键长的共同可行区间均匀缩放晶胞。')
                else:
                    notes.append('键长区间无法由单一均匀缩放同时满足；已取总偏差最小的缩放比例，候选仍需约束验收。')
    if estimate_missing and 'length_scale' in missing_information(r)[0]:
        sanity = geometry_sanity(s)
        if not sanity['passed']:
            factor = max(q['minimum_A']/q['distance_A'] for q in sanity['violations']) * 1.05
            s.scale_lattice(s.volume*factor**3)
            notes.append('缺少长度尺度，均匀放大模板以避开明显过近原子；这不是平衡晶格预测。')
    return s,notes


def rhombohedral_tetrahedron(r):
    if r.get('prototype')!='zincblende' or r.get('space_group')!=160 or len(r['elements'])!=2:
        return None
    target_short=target_long=None
    for q in r['sites']:
        for targets in q.get('bond_distributions',{}).values():
            if sorted(v['count'] for v in targets)==[1,3]:
                target_short=next(v['distance'] for v in targets if v['count']==3)
                target_long=next(v['distance'] for v in targets if v['count']==1)
        if target_short is None and q.get('bond_ranges'):
            target_short,target_long=next(iter(q['bond_ranges'].values()))
    target_short=target_short or sum(float(Element(e).atomic_radius or 1.3) for e in r['elements'])*.85
    target_long=target_long or target_short*1.013
    # Fcc metric in rhombohedral axes, polar displacement along [111].
    # The single axial bond is sqrt(6)*a*u and the three others are
    # a*sqrt(6*u*u-4*u+1). No arbitrary P1 coordinate perturbation is used.
    def residual(x):
        a,u=x
        return [a*np.sqrt(6*u*u-4*u+1)-target_short,a*np.sqrt(6)*u-target_long]
    x=least_squares(residual,[target_short/np.sqrt(.375),.252],bounds=([1.,.15],[30.,.35])).x
    s=Structure(Lattice.rhombohedral(float(x[0]),60.),r['elements'],[[0,0,0],[float(x[1])]*3])
    s,extra=fit_scale(s,{**r,'sites':[]})
    return {'structure':s,'source':'symmetry-preserving rhombohedral zincblende construction',
            'assumptions':['采用面心立方度量的菱方原胞，沿三重轴调整相对位移。',
                           '仅由键长约束确定的几何候选；没有进行能量弛豫。',*extra]}


def evaluate(row,r):
    s=row['structure']; s.remove_oxidation_states()
    requested_space_group = r.get('space_group')
    if formula_key(s.composition)!=formula_key(r['formula']):
        raise ValueError('候选组成与输入不一致，不能作为候补。')
    minimum=minimum_periodic_distance(s)
    if minimum<.6:
        raise ValueError(f'周期最小距离 {minimum:.6g} Å 小于 0.6 Å，剔除重叠候选。')
    row['geometry_sanity']=geometry_sanity(s)
    if not row['geometry_sanity']['passed']:
        raise ValueError('元素对距离存在明显过近原子，剔除候选: '+
                         json.dumps(row['geometry_sanity']['violations'],ensure_ascii=False))
    if not s.is_ordered:
        actual_space_group=SpacegroupAnalyzer(s,symprec=cfg.SYMPREC,angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()
        row.update(validation={'accepted':False,'complete_validation':False,'penalty':999,
            'checks':[{'constraint':'formula','match':formula_key(s.composition)==formula_key(r['formula']),
                       'expected':r['formula'],'actual':s.composition.formula,'weight':100}],
            'unverified_terms':['混合占据初步模型：空间群、局部环境和连接尚未验证。']},
            features={'space_group_number':actual_space_group},
            requested_space_group=requested_space_group,actual_space_group=actual_space_group,
            simplicity=[len(s),len(s),1.],minimum_distance=minimum)
        return row
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        tolerance=input_symprec(r) if row.get('input_coordinate_model') else cfg.SYMPREC
        features,convention=validation_features(s,symprec=tolerance,angle_tolerance=cfg.ANGLE_TOLERANCE,cached_features=row.get('features'),
            require_angles=any(q.get('shape') or q.get('bond_distributions') for q in r['sites']))
        # Local environments are compared in a standard cell, while supplied
        # cell metrics/volume must be checked in the actual input basis.
        if r.get('explicit_coordinates',{}).get('usable'):
            features['input_cell']={'lattice':dict(zip(
                ['a','b','c','alpha','beta','gamma'],map(float,s.lattice.parameters))),
                'volume':float(s.volume),'nsites':len(s),'density':float(s.density)}
        local_fields = {"coordination", "neighbor_elements", "neighbor_sites"}
        has_local_requirements = (any(local_fields.intersection(site) for site in r["sites"])
            or any(key in r for key in ('periodic_neighbors', 'periodic_sharing', 'shared_vertex_counts'))
            or any(key in r.get('cell', {}) for key in ('Z', 'atom_count')))
        coordinate_features = (extract_features(s, symprec=tolerance,
            angle_tolerance=cfg.ANGLE_TOLERANCE) if has_local_requirements else None)
        check=check_candidate(features,r,coordinate_features=coordinate_features)
        actual_space_group=features.get('space_group_number')
        if requested_space_group is not None:
            space_group_matches=actual_space_group==requested_space_group
            if not any(q.get('constraint')=='space_group' for q in check['checks']):
                check['checks'].append({'constraint':'space_group','match':space_group_matches,
                    'expected':requested_space_group,'actual':actual_space_group,'weight':100})
            if not space_group_matches:
                failed=[q for q in check['checks'] if not q['match']]
                check.update(accepted=False,complete_validation=False,
                    penalty=check.get('penalty',0)+100*len(failed))
        # A named prototype is also a constraint. Match against the selected
        # template when possible, rather than accepting a different topology.
        reference=r.get('_prototype_structure')
        if reference is not None and prototype_is_hard_constraint(r):
            from pymatgen.analysis.structure_matcher import StructureMatcher
            match=StructureMatcher(ltol=.2,stol=.25,angle_tol=8.,scale=True).fit(s,reference)
            check['checks'].append({'constraint':'named_prototype','match':bool(match),'expected':r.get('prototype'),'weight':20})
            if not match:check.update(accepted=False,complete_validation=False,penalty=check['penalty']+20)
        elif r.get('prototype') and prototype_is_hard_constraint(r):
            check['unverified_terms']=list(check['unverified_terms'])+['指定原型未建立可核验的参考。']
            check['complete_validation']=False
        if row.get('fallback'):
            check['unverified_terms']=list(check['unverified_terms'])+['规则排列为初步模型，没有确认对应结构相。']
            check['accepted']=False
            check['complete_validation']=False
        row.update(validation=check,features=features,validation_cell=convention,
                   requested_space_group=requested_space_group,actual_space_group=actual_space_group,
                   simplicity=simplicity(s),minimum_distance=minimum)
    return row


def generate_request(request, output_dir, *, progress=None, search=True, use_mattergen=False,
                     database_root=None, reference_cif=None, seed=20261013, mattergen_timeout_seconds=1800,
                     export_visuals=True, search_time_budget_seconds=None, use_chemeleon=False,
                     lapidary_feedback_rounds=0, chemeleon_count=None, chemeleon_model=None,
                     chemeleon_clip_model=None, chemeleon_allow_download=False,
                     chemeleon_timeout_seconds=1800, lapidary_full=False, lapidary_llm_config=None):
    progress=progress or (lambda text:None);r=finalize_request(request)
    if lapidary_full:
        if not use_chemeleon or int(lapidary_feedback_rounds) != 0:
            raise ValueError('完整实验链路需要 use_chemeleon=True，且 lapidary_feedback_rounds=0。')
        if chemeleon_allow_download:
            raise ValueError('完整实验链路要求预先配置本地权重，不支持运行时下载。')
        import lapidary_full as full_pipeline
        report = full_pipeline.run(r, output_dir, progress=progress, seed=seed,
            sample_count=chemeleon_count, model_checkpoint=chemeleon_model,
            clip_checkpoint=chemeleon_clip_model, timeout_seconds=chemeleon_timeout_seconds,
            llm_config=lapidary_llm_config)
        if report.get('output') is None:
            raise RuntimeError(f"完整实验链路失败：{report.get('error')}；详见 {Path(output_dir) / 'report.json'}")
        return report
    folder=Path(output_dir).expanduser().resolve();folder.mkdir(parents=True,exist_ok=True)
    started=time.time();write_json(folder/'input.json',r)
    (folder/'input.txt').write_text(r.get('original_text') or request_summary(r),encoding='utf-8')
    save_reading_files(r, folder)
    result={'input':str(folder/'input.txt'),'request':deepcopy(r),'stages':[], 'candidates':[],
            'scope':'几何建模；不以 CIF 可解析或约束通过证明物理稳定性。',
            'selection_policy':deepcopy(POLICY),
            'simplicity_policy':'先比较已解析条件与来源证据，最后按原胞原子数、不等价位点数和晶格各向异性排序。'}
    candidates=[]
    unknown,incomplete=missing_information(r)
    pending=deepcopy(r.get('text_review',{}).get('pending_sentences',[]))
    def add(row):
        try:
            evaluated=evaluate(row,r);candidates.append(evaluated)
            return evaluated
        except Exception as exc:
            result['stages'].append({'source':row.get('source'),'error':f'{type(exc).__name__}: {exc}'})
            return None
    def fit_and_add(row):
        try:
            old=row['structure'].lattice.parameters
            row['structure'],notes=fit_scale(row['structure'],r,
                estimate_missing=source_stage(row)=='prototype_completion')
            if row.get('reference_evidence'):
                # Changing axes alone is harmless but conservatively withholds
                # reference energy attribution after any imposed metric.
                row['reference_modified']=bool(notes or not np.allclose(old,row['structure'].lattice.parameters,atol=1e-6))
            row.setdefault('assumptions',[]).extend(notes)
            return add(row)
        except Exception as exc:
            result['stages'].append({'source':row.get('source'),'error':f'{type(exc).__name__}: {exc}'})
            return None
    def matched():
        return any(usable(q) and not q.get('fallback') and
                   (source_stage(q) != 'same_composition_reference' or
                    q.get('reference_evidence', {}).get('evidence_rank', 4) <= 2) for q in candidates)

    # An explicitly supplied CIF is the strongest available geometric
    # evidence. Read it before retrieval and generation, then run the normal
    # checks so prose conflicts remain visible without replacing its geometry.
    reference_path = reference_cif or r.get('reference_cif')
    if reference_path:
        reference_path = str(Path(reference_path).expanduser().resolve())
        r['reference_cif'] = reference_path
        progress('读取用户指定参考 CIF，保留其晶格和位点坐标…')
        try:
            reference = Structure.from_file(reference_path)
            if formula_key(reference.composition) != formula_key(r['formula']):
                raise ValueError('参考 CIF 化学计量为 '+reference.composition.reduced_formula+
                                 '，与输入 '+r['formula']+' 不一致。')
            reference.remove_oxidation_states()
            add({'structure': reference, 'source': 'user-provided reference CIF reconstruction',
                 'source_stage': 'user_reference_coordinates', 'reference_cif': reference_path,
                 'user_reference_model': True, 'input_coordinate_model': True,
                 'reference_modified': False,
                 'assumptions': ['直接读取用户提供的参考 CIF；没有元素替换、晶格缩放或坐标弛豫。']})
            loaded = any(q.get('user_reference_model') for q in candidates)
            result['stages'].append({'source': 'user-provided reference CIF', 'reference_cif': reference_path,
                                     'loaded': loaded, 'geometry_preserved': loaded,
                                     'constraint_check': '文本条件仅核验，不覆盖参考晶格和坐标。'})
        except Exception as exc:
            result['stages'].append({'source': 'user-provided reference CIF', 'reference_cif': reference_path,
                                     'loaded': False, 'error': f'{type(exc).__name__}: {exc}'})

    # Grounded coordinates are stronger geometric evidence than estimated
    # templates. Descriptive disagreements remain in validation; they do not
    # justify replacing the supplied model with a random packing.
    progress('检查原文坐标与晶胞约定…')
    try:
        coordinate_rows,coordinate_diagnostics=reconstruct(r)
        result['stages'].append(coordinate_diagnostics)
        for row in coordinate_rows:add(row)
    except Exception as exc:
        result['stages'].append({'source':'explicit text coordinates','error':str(exc)})
    grounded_model=any(q.get('input_coordinate_model') for q in candidates)

    progress('准备指定原型条件，优先检索同组成参考…')
    prototype=r.get('prototype')
    prototype_rows=[]
    if prototype:
        try:
            base=prototype_build_spec(r)
            if not base.get('space_group'):
                construction=base['prototype']
                if construction.startswith('aflow:'):
                    from prototype_library import aflow_seed
                    base['space_group']=SpacegroupAnalyzer(aflow_seed(construction[6:])[0],symprec=cfg.SYMPREC,
                        angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()
                else:base['space_group']=cif_builder.PROTOTYPES[construction]['space_group']
            if base.get('lattice'):
                from missing_search import independent_keys
                from modeling_input import parse_space_group
                supplied=base['lattice'] if isinstance(base['lattice'],dict) else {'a':base['lattice']}
                if not all(k in supplied for k in independent_keys(parse_space_group(base['space_group']))):
                    base['lattice']=None
            built=cif_builder.build(base)
            s,notes=fit_scale(built.structure,r,estimate_missing=True);r['_prototype_structure']=built.structure
            variant=r.get('crystallographic_consistency',{}).get('supported_variant')
            if variant:notes.append(variant)
            prototype_rows.append({'structure':s,'source':'requested prototype',
                'source_stage':'prototype_completion','assumptions':[*built.warnings,*notes]})
        except Exception as exc:result['stages'].append({'source':'requested prototype','error':str(exc)})
    try:special=rhombohedral_tetrahedron(r)
    except Exception as exc:
        result['stages'].append({'source':'rhombohedral tetrahedron','error':str(exc)});special=None
    if special:
        r['_prototype_structure']=special['structure'];prototype_rows.append(special)

    # Retrieve every configured same-composition phase, not just the requested
    # SG, so conflicting phases remain traceable provisional alternatives.
    try:
        rows=retrieve(r['formula'],root=database_root,limit=cfg.BACKUP_REFERENCE_RETRIEVAL_LIMIT)
    except Exception as exc:
        rows=[];result['stages'].append({'source':'local reference retrieval','error':str(exc)})
    valid_rows=[]
    for row in rows:
        try:
            row['reference_evidence']=reference_metadata(row);valid_rows.append(row)
        except Exception as exc:
            result['stages'].append({'source':'reference metadata','material_id':row.get('material_id'),'error':str(exc)})
    rows=valid_rows
    rows.sort(key=lambda q:(bool(r.get('space_group') and q['space_group']!=r['space_group']),
        q['reference_evidence']['evidence_rank'],
        q['reference_evidence']['energy_above_hull_eV_per_atom'] if q['reference_evidence']['energy_above_hull_eV_per_atom'] is not None else 999.,
        q['primitive_nsites'],q['material_id']))
    meaningful=bool(r['sites'] or r['sharing'] or r['networks'] or r.get('graph_dimension') is not None or r.get('lattice')
                    or any(k in r.get('length_constraints',{}) for k in ['volume','density']))
    limit=cfg.BACKUP_REFERENCE_EVALUATION_LIMIT
    for row in rows[:limit]:
        try:
            fit_and_add({'structure':Structure.from_file(row['standard_cif']),'source':'local reference database','material_id':row['material_id'],
                         'reference_cif':row['standard_cif'],'features':json.loads(row['feature_json']),
                         'source_stage':'same_composition_reference','reference_evidence':row['reference_evidence'],
                         'assumptions':['输入中缺失的结构细节由该参考补充。']})
        except Exception as exc:result['stages'].append({'source':'local reference database','error':str(exc)})
    result['stages'].append({'source':'local reference database','retrieved':len(rows),'evaluated':min(limit,len(rows)),
        'matching_references':sum(usable(q) for q in candidates),
        'evaluation_limit':limit,'truncated':len(rows)>limit,
        'retrieval_may_be_truncated':len(rows)>=cfg.BACKUP_REFERENCE_RETRIEVAL_LIMIT})
    # Only traceable references with supporting evidence terminate retrieval.
    # User imports without reference evidence remain candidates; alternatives
    # from later stages can still be compared.
    reliable_reference=any(usable(q) and q.get('reference_evidence',{}).get('evidence_rank',4)<=2 for q in candidates)
    result['stages'][-1]['reliable_matching_reference_found']=reliable_reference
    if not reliable_reference and not grounded_model:
        progress('没有匹配的可靠参考，比较指定原型和同计量替换…')
        for row in prototype_rows:add(row)
    if not grounded_model and not reliable_reference and not matched() and not prototype:
        for name,definition in cif_builder.PROTOTYPES.items():
            sg=r.get('space_group') or definition['space_group']
            try:
                b=cif_builder.build({'formula':r['formula'],'prototype':name,'space_group':sg,'allow_defaults':True})
                fit_and_add({'structure':b.structure,'source':'simple named prototype','assumptions':[f'结构原型未知，枚举 {name}。',*b.warnings]})
                if matched() and not meaningful:break
            except (ValueError,KeyError):continue
    if not grounded_model and not reliable_reference and not matched():
        progress('比较同计量原型，调整缺失的长度尺度…')
        from prototype_candidates import substitute_candidates
        try:
            generated,diag=substitute_candidates(r,root=database_root,
                max_references=cfg.BACKUP_SUBSTITUTION_RETRIEVAL_LIMIT,
                max_candidates=cfg.BACKUP_SUBSTITUTION_EVALUATION_LIMIT)
            result['stages'].append(diag)
            for row in generated:fit_and_add(row)
        except Exception as exc:result['stages'].append({'source':'prototype substitution','error':str(exc)})
    if not grounded_model and not matched() and search:
        progress('按空间群和已知条件生成并优化有限候选…')
        try:
            from symmetry_search import generate_candidates
            generated,diag=generate_candidates(r,count=cfg.BACKUP_SEARCH_CANDIDATES,optimize=True,seed=seed,
                                               optimization_steps=cfg.BACKUP_OPTIMIZATION_STEPS,
                                               time_budget_seconds=search_time_budget_seconds)
            result['stages'].append({'source':'PyXtal finite search',**diag})
            for row in generated:fit_and_add(row)
        except Exception as exc:result['stages'].append({'source':'PyXtal','error':str(exc)})
    if use_chemeleon and not grounded_model:
        progress('运行 Chemeleon 实验后端，并用原有硬约束检查生成候选…')
        try:
            from chemeleon_backend import generate_candidates as chemeleon_generate, prompt_from_request
            from lapidary_loop import run_feedback_loop
            count=cfg.CHEMELEON_SAMPLE_COUNT if chemeleon_count is None else int(chemeleon_count)
            if count < 1 or count > 128:
                raise ValueError('Chemeleon 每轮候选数须为 1–128。')
            rounds=max(1,int(lapidary_feedback_rounds)+1)
            if rounds > 20:
                raise ValueError('Lapidary 反馈轮数最多为 19。')
            def generate_once(output_dir, *, prompt_feedback=None, **kwargs):
                return chemeleon_generate(r,output_dir,prompt_override=prompt_from_request(r,prompt_feedback),
                    model=chemeleon_model,clip_model=chemeleon_clip_model,
                    allow_download=chemeleon_allow_download,**kwargs)
            _,diag=run_feedback_loop(r,folder/'chemeleon',generate_once=generate_once,
                evaluate=fit_and_add,rounds=rounds,count=count,seed=seed,
                is_accepted=lambda row:candidate_admission(row)['eligible_model'],
                timeout_seconds=chemeleon_timeout_seconds)
            result['stages'].append(diag)
        except Exception as exc:
            result['stages'].append({'source':'Chemeleon experimental','error':f'{type(exc).__name__}: {exc}'})
    if not grounded_model and not matched() and use_mattergen:
        progress('运行 MatterGen，请等待生成完成…')
        try:
            from mattergen_backend import generate_candidates
            generated,diag=generate_candidates(r,folder/'mattergen',count=4,seed=seed,
                                              timeout_seconds=mattergen_timeout_seconds)
            result['stages'].append(diag)
            for row in generated:add(row)
        except Exception as exc:result['stages'].append({'source':'MatterGen','error':str(exc)})
    def add_placeholder():
        # Keep a correct known space group even when other supported conditions
        # fail. This remains a diagnostic starting point, never an accepted model.
        if r.get('space_group'):
            matching=[q for q in candidates if q.get('geometry_sanity',{}).get('passed')
                      and q.get('features',{}).get('space_group_number')==r['space_group']]
            if matching:
                original=min(matching,key=rank_candidate)
                fallback=deepcopy(original)
                fallback.update(source='space-group-preserving initial geometry from '+original['source'],
                                source_stage='geometric_placeholder',fallback=True,
                                initial_constraints=['formula','space_group','coarse_distance'])
                fallback.setdefault('assumptions',[]).append(
                    '保留已有候选的组成和指定空间群作为初始几何；其余未满足条件保留，不算验收通过的结构模型。')
                candidates.append(fallback)
                result['stages'].append({'source':'space-group-preserving initial geometry',
                    'reused_source':original['source'],'actual_space_group':r['space_group']})
                return fallback
            progress('没有候选通过完整验收，按组成与指定空间群生成初始几何…')
            from symmetry_search import generate_initial_candidate
            initial,diagnostic=generate_initial_candidate(r,seed=seed)
            result['stages'].append(diagnostic)
            if initial is not None:
                evaluated=add(initial)
                if evaluated is not None:return evaluated
        progress('未获得指定空间群的安全初始候选，保存组成占位并记录空间群失败…')
        try:fallback=simple_packing(r['formula'],r.get('lattice'))
        except (ValueError, OverflowError) as exc:
            result['stages'].append({'source':'ordered fallback','error':str(exc)})
            fallback=occupancy_fallback(r['formula'])
        try:
            fallback['structure'],notes=fit_scale(fallback['structure'],{**r,'lattice':None} if fallback['assumptions'][-1].startswith('输入长度') else r) if fallback['structure'].is_ordered else (fallback['structure'],[])
        except Exception as exc:
            notes=[f'长度约束无法施加，保留默认初步晶格: {exc}']
        minimum=minimum_periodic_distance(fallback['structure'])
        if minimum<.65:
            fallback['structure'].scale_lattice(fallback['structure'].volume*(.8/minimum)**3)
            notes.append('指定尺度导致过近原子，初步模型放大晶胞；原条件仍保留在约束报告中。')
        sanity=geometry_sanity(fallback['structure'])
        if not sanity['passed']:
            factor=max(q['minimum_A']/q['distance_A'] for q in sanity['violations'])*1.05
            fallback['structure'].scale_lattice(fallback['structure'].volume*factor**3)
            notes.append('为满足粗略元素对距离下限放大规则晶胞；输入尺度仍逐项检查。')
        fallback['assumptions'].extend(notes)
        if add(fallback) is None:
            # Neighbor analysis may itself be unavailable, but formula and
            # distance checks still make an explicitly unvalidated CIF useful.
            fallback.update(validation={'accepted':False,'complete_validation':False,'penalty':999,
                             'checks':[{'constraint':'formula','match':formula_key(fallback['structure'].composition)==formula_key(r['formula']),
                                        'expected':r['formula'],'actual':fallback['structure'].composition.formula,'weight':100}],
                             'unverified_terms':[*r['unverified_terms'],'几何特征提取失败，未验证配位与连接。']},
                            features={'space_group_number':SpacegroupAnalyzer(fallback['structure'],symprec=cfg.SYMPREC,
                                angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()},
                            geometry_sanity=geometry_sanity(fallback['structure']),minimum_distance=minimum_periodic_distance(fallback['structure']),
                            simplicity=[len(fallback['structure']),len(fallback['structure']),1.])
            candidates.append(fallback)
        return fallback

    # A nonempty pool can consist entirely of failed candidates. Those rows
    # are diagnostics, not admissible completions. Preserve an explicit user
    # coordinate model even if its prose is inconsistent with its geometry.
    if not any(candidate_admission(q)['can_select'] for q in candidates):
        add_placeholder()
    candidates.sort(key=rank_candidate)
    # Prefer a checked CIF. Recheck both the formula and all supported
    # constraints after writing; never use symmetry refinement to change it.
    progress('回读 CIF，检查实际写出的结构…')
    from pymatgen.analysis.structure_matcher import StructureMatcher
    matcher=StructureMatcher(ltol=.01,stol=.02,angle_tol=1.,scale=False)
    unique=[]
    for row in candidates:
        if not any(matcher.fit(row['structure'],old['structure']) for old in unique):unique.append(row)
        if len(unique)>=cfg.BACKUP_OUTPUT_CANDIDATES:break
    def complete_row(row):
        row['assumptions']=completion_assumptions(row,unknown)
        if incomplete:
            row['validation']['unverified_terms']=list(dict.fromkeys([*row['validation']['unverified_terms'],
                '输入信息不完整，采用候选补全；未知参数和结构类型未被唯一确定。']))
            row['validation']['complete_validation']=False

    for row in unique:complete_row(row)
    requested_group = r.get('space_group')
    attempted_readback=set()
    roundtrip_cache={}

    def export_checked(row):
        """Export once and retain the exact content used by final CIF readback."""
        key=id(row)
        if key in roundtrip_cache:
            cached=roundtrip_cache[key]
            if cached['error'] is not None:
                raise RuntimeError(cached['error'])
            return cached['content'],cached['restored'],cached['export_check']
        try:
            content=row_cif_text(row,r)
            restored,export_check=inspect_cif_export(row['structure'],content,
                symprec=input_symprec(r) if row.get('input_coordinate_model') else cfg.SYMPREC,
                displacement_tolerance=EXACT_EXPORT_DISPLACEMENT_A if row.get('input_coordinate_model') else None)
            if not export_check['passed']:
                raise ValueError('CIF 空间群、对称操作或坐标保持检查失败: '+json.dumps(export_check,ensure_ascii=False))
            if formula_key(restored.composition)!=formula_key(r['formula']):
                raise ValueError('CIF 回读计量不一致。')
            entry={'content':content,'restored':restored,'export_check':export_check,'error':None}
            roundtrip_cache[key]=entry
            return content,restored,export_check
        except Exception as exc:
            message=f'{type(exc).__name__}: {exc}'
            roundtrip_cache[key]={'content':None,'restored':None,'export_check':None,'error':message}
            raise

    def final_group_check(row,export_check):
        """Explicit requested symmetry must hold in both coordinates and CIF readback."""
        if requested_group is None:
            return True,None,None
        coordinate_group=(row.get('features') or {}).get('space_group_number')
        try:coordinate_group=int(coordinate_group)
        except (TypeError,ValueError):coordinate_group=None
        try:readback_group=int(export_check.get('cif_readback_space_group'))
        except (TypeError,ValueError):readback_group=None
        return (coordinate_group==requested_group and readback_group==requested_group,
                coordinate_group,readback_group)

    selected=None
    selected_content=None
    selected_export=None
    placeholder_attempted=False
    while True:
        selectable=[q for q in unique if id(q) not in attempted_readback and candidate_admission(q)['can_select']]
        if not selectable:
            if not placeholder_attempted:
                placeholder_attempted=True
                try:
                    placeholder=add_placeholder()
                except Exception as exc:
                    result['stages'].append({'source':'geometric placeholder','error':f'{type(exc).__name__}: {exc}'})
                    placeholder=None
                if placeholder is not None:
                    complete_row(placeholder)
                    if not any(q is placeholder for q in unique):unique.append(placeholder)
                    continue
            break
        candidate=min(selectable,key=rank_candidate)
        attempted_readback.add(id(candidate))
        try:
            content,restored,export_check=export_checked(candidate)
        except Exception as exc:
            candidate['cif_roundtrip']={'passed':False,'error':f'{type(exc).__name__}: {exc}'}
            candidate['validation'].update(accepted=False,complete_validation=False)
            result['stages'].append({'source':'CIF round-trip',**candidate['cif_roundtrip']})
            continue
        candidate['cif_roundtrip']={'passed':True,'composition_preserved':True,
                                    'symmetry_export':export_check}
        candidate['cif_export']=export_check
        try:
            written=evaluate({**candidate,'structure':restored,'features':None},r)
            candidate.update(written)
        except Exception as exc:
            candidate.update(structure=restored,validation={'accepted':False,'complete_validation':False,
                'penalty':999,'checks':[{'constraint':'formula','match':True,'expected':r['formula'],
                                        'actual':restored.composition.formula,'weight':100}],
                'unverified_terms':[f'CIF 回读的完整几何检查失败: {exc}']},
                geometry_sanity=geometry_sanity(restored),
                features={'space_group_number':SpacegroupAnalyzer(restored,
                    symprec=input_symprec(r) if candidate.get('input_coordinate_model') else cfg.SYMPREC,
                    angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()})
        complete_row(candidate)
        group_ok,coordinate_group,readback_group=final_group_check(candidate,export_check)
        if not group_ok:
            checks=candidate['validation'].get('checks',[])
            if not any(q.get('constraint')=='space_group' and not q.get('match') for q in checks):
                checks.append({'constraint':'space_group','match':False,'expected':requested_group,
                               'actual':readback_group if readback_group is not None else coordinate_group,
                               'weight':100})
            candidate['validation'].update(accepted=False,complete_validation=False,checks=checks)
            result['stages'].append({'source':'final space-group gate',
                'material_id':candidate.get('material_id'),'requested_space_group':requested_group,
                'coordinate_space_group':coordinate_group,'cif_readback_space_group':readback_group,
                'accepted':False,'reason':'显式空间群必须同时与回读坐标和 CIF 声明一致。'})
            continue
        policy=candidate_admission(candidate)
        if policy['can_select']:
            selected=candidate;selected_content=content;selected_export=export_check
            break
        result['stages'].append({'source':'CIF round-trip','error':'回读后未通过候补验收，尝试下一候选。',
                                 'admission':policy})

    primary_path=folder/'model.cif'
    fallback_path=folder/'fallback_composition_only.cif'
    primary_hash_before=(hashlib.sha256(primary_path.read_bytes()).hexdigest()
                         if primary_path.is_file() else None)
    fallback_reason=None
    if selected is None:
        fallback_reason=(f'请求空间群 {requested_group} 未得到同时通过坐标和 CIF 回读核验的主模型；'
                         '未写入或覆盖 model.cif。' if requested_group is not None else
                         '没有候选通过 CIF 回读和最终组成检查；未写入或覆盖 model.cif。')
        fallback_source=None
        for candidate in sorted(candidates,key=rank_candidate):
            try:
                content,restored,export_check=export_checked(candidate)
            except Exception:
                continue
            fallback_source=(candidate,content,restored,export_check)
            break
        if fallback_source is None:
            result.update(status='error',error=fallback_reason,output=None,display_path=None,
                          primary_output_path=str(primary_path),primary_output_written=False,
                          fallback_written=False,fallback_path=str(fallback_path),
                          fallback_reason=fallback_reason,seconds=time.time()-started)
            write_json(folder/'report.json',result)
            raise RuntimeError(fallback_reason)
        source,selected_content,restored,selected_export=fallback_source
        selected=deepcopy(source)
        selected['structure']=restored
        selected['cif_export']=selected_export
        selected['cif_roundtrip']={'passed':True,'composition_preserved':True,
                                   'symmetry_export':selected_export}
        selected.update(source='composition-only fallback from '+source['source'],
                        source_stage='geometric_placeholder',fallback=True,
                        _composition_fallback=True,
                        assumptions=list(dict.fromkeys([*selected.get('assumptions',[]),
                            fallback_reason,'该文件只保存平均组成与初步几何；不能替代指定空间群的结构模型。'])))
        complete_row(selected)
        unique=[selected]+[q for q in unique if q is not source]
        result['stages'].append({'source':'composition-only fallback',
            'written_primary':False,'fallback_path':str(fallback_path),
            'requested_space_group':requested_group,
            'cif_readback_space_group':selected_export.get('cif_readback_space_group'),
            'reason':fallback_reason})

    unique.sort(key=rank_candidate)
    unique=[selected]+[q for q in unique if q is not selected]
    unique=unique[:cfg.BACKUP_OUTPUT_CANDIDATES]
    validation=selected['validation'];actual_sg=selected['features']['space_group_number']
    admission=candidate_admission(selected)
    checked=admission['eligible_model'] and validation['complete_validation'] and not incomplete and not pending
    group_ok,coordinate_group,readback_group=final_group_check(selected,selected_export)
    primary_allowed=(group_ok and not selected.get('_composition_fallback'))
    if selected.get('_composition_fallback') and requested_group is None:
        primary_allowed=True
    if source_stage(selected)=='geometric_placeholder':
        status_line=('composition and space-group initial geometry; no accepted structure model.'
                     if actual_sg==requested_group else
                     'composition-only geometric placeholder; requested symmetry may be unmet; no accepted structure model.')
    elif checked:status_line='checked geometric candidate'
    else:status_line='preliminary geometry; constraints may be unmet.'
    header='# Status: '+status_line+'\n# See report.json for assumptions, unknowns, and validation.\n'
    for note in selected.get('assumptions',[]):header+='# Assumption: '+note.replace('\n',' ')+'\n'
    content=header+selected_content
    if primary_allowed:
        primary_path.write_text(content,encoding='utf-8')
        output=primary_path
        display_path=primary_path
        primary_output_written=True
        fallback_written=False
    else:
        if fallback_reason is None:
            fallback_reason=(f'请求空间群 {requested_group} 与实际回读空间群 {readback_group} 不一致；'
                             '未写入或覆盖 model.cif。')
        fallback_path.write_text(content,encoding='utf-8')
        output=fallback_path
        display_path=fallback_path
        primary_output_written=False
        fallback_written=True
    for i,row in enumerate(unique,1):
        path=folder/f'candidate_{i:02d}.cif'
        policy=candidate_admission(row)
        label=('nonaccepted initial geometry; see actual symmetry and unmet conditions in report.json' if row.get('fallback') else
               'rejected candidate; diagnostic only' if not policy['can_select'] else
               'checked geometric candidate' if row['validation']['complete_validation'] and not incomplete else
               'preliminary candidate; see report.json')
        try:
            if row is selected:
                candidate_content=selected_content
            else:
                candidate_content=export_checked(row)[0]
            path.write_text('# Status: '+label+'\n'+candidate_content,encoding='utf-8')
        except Exception as exc:
            row['cif_roundtrip']={'passed':False,'error':f'{type(exc).__name__}: {exc}'}
            result['stages'].append({'source':'diagnostic CIF export',**row['cif_roundtrip']})
            path=None
        result['candidates'].append(candidate_metadata(row,i,path))
    selected_for_report={**selected,'validation':validation}
    selection=selection_explanation(selected_for_report,unknown,incomplete,pending)
    output_hash=hashlib.sha256(output.read_bytes()).hexdigest()
    primary_hash_current=(hashlib.sha256(primary_path.read_bytes()).hexdigest()
                          if primary_path.is_file() else None)
    requested_matches_coordinate=(requested_group is None or coordinate_group==requested_group)
    requested_matches_cif=(requested_group is None or readback_group==requested_group)
    selected_reference=(result['candidates'][0].get('reference_evidence')
                        if result.get('candidates') else selected.get('reference_evidence'))
    result.update(status='success' if checked else 'preliminary',
        output=str(output),display_path=str(display_path),output_kind=('model' if primary_output_written else 'fallback_composition_only'),
        output_written_this_run=True,output_validation=validation,actual_space_group=actual_sg,
        primary_output_path=str(primary_path),primary_output_written=primary_output_written,
        primary_output_sha256=primary_hash_current,primary_output_sha256_before_this_run=primary_hash_before,
        fallback_path=str(fallback_path),fallback_written=fallback_written,fallback_reason=fallback_reason,
        cif_export=selected_export,
        symmetry_validation={'request_space_group':requested_group,
            'text_space_group_declarations':r.get('space_group_declarations',[]),
            'coordinate_space_group':coordinate_group,
            'cif_header_space_group':selected_export['cif_header_space_group'],
            'cif_readback_space_group':readback_group,
            'requested_group_matches_coordinates':requested_matches_coordinate,
            'requested_group_matches_cif':requested_matches_cif,
            'requested_group_matches_final_geometry':group_ok,
            'representation':selected_export['representation'],
            'export_passed':selected_export['passed']},
        selected_source=selected['source'],selected=1,assumptions=selected.get('assumptions',[]),
        accepted_model_found=admission['eligible_model'],
        selected_reference=selected_reference,
        prototype_assessment={
            'prototype':r.get('prototype'),
            'source':r.get('prototype_source') or ('explicit' if prototype_is_hard_constraint(r) else 'inferred_candidate'),
            'hard_constraint':prototype_is_hard_constraint(r),
            'note':'推测原型仅作为候选构造起点；只有原文明示或用户选择的原型参与验收。',
        },
        selection=selection,backup_used=selection['is_provisional'],
        pending_sentences=pending,text_review=deepcopy(r.get('text_review',{})),reading_report=deepcopy(r['reading_report']),
        input_information_incomplete=incomplete,
        unmet_constraints=[q for q in validation['checks'] if not q['match']],
        seconds=time.time()-started,unique_candidates=len(unique),output_sha256=output_hash)
    result['unknown_fields']=unknown
    result['candidate_admission_summary']={
        'evaluated':len(candidates),
        'eligible_models':sum(candidate_admission(q)['eligible_model'] for q in candidates),
        'diagnostic_only':sum(not candidate_admission(q)['can_select'] for q in candidates),
        'placeholders':sum(source_stage(q)=='geometric_placeholder' for q in candidates),
        'rejected_candidates':[{'source':q['source'],'material_id':q.get('material_id'),
                               **candidate_admission(q)} for q in candidates if not candidate_admission(q)['can_select']]}
    result['candidate_differences']=candidate_differences(result['candidates'])
    result['uncertainty']={'unknown_fields':unknown,'pending_sentences':pending,
        'unverified_terms':validation['unverified_terms'],
        'candidate_count':len(unique),'unique_reconstruction_proven':False,
        'energy_or_phonons_recomputed':False,
        'search_limits':{'reference_retrieval':cfg.BACKUP_REFERENCE_RETRIEVAL_LIMIT,
                         'reference_evaluation':cfg.BACKUP_REFERENCE_EVALUATION_LIMIT,
                         'search_candidates':cfg.BACKUP_SEARCH_CANDIDATES if search else 0,
                         'candidate_exports':cfg.BACKUP_OUTPUT_CANDIDATES}}
    result['summary_file']=str(folder/'modeling_summary.md')
    if export_visuals:
        progress('从最终 CIF 回读参数，导出晶体结构示意图…')
        try:
            from structure_display import export_display
            result['display']=export_display(output,status=result['status'],
                symprec=input_symprec(r) if selected.get('input_coordinate_model') else cfg.SYMPREC,
                angle_tolerance=cfg.ANGLE_TOLERANCE)
        except Exception as exc:
            # A rendering error must not invalidate a saved modeling result.
            result['display']={'status':'error','files':{},'errors':[f'{type(exc).__name__}: {exc}']}
    else:
        result['display']={'status':'disabled','files':{},'errors':[]}
    result['seconds']=time.time()-started
    write_json(folder/'report.json',result)
    write_model_summary(folder,result)
    progress('已保存结构与报告。')
    return result


def generate_text(text,output_dir,**kwargs):
    return generate_request(parse_text(text),output_dir,**kwargs)
