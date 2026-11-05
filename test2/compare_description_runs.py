#!/usr/bin/env python3
"""Compare saved description-only generations to the held-out target CIFs.

Read-only with respect to the program, descriptions, targets and generated CIFs.
No retrieval, generation, relaxation or network access is used by this script.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test1"))

import numpy as np
from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.io.cif import CifParser
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from structure_features import extract_features

SIMPLE = ROOT / "test2/outputs/description_only_20261014_003356"
DETAILED = ROOT / "test2/outputs/detailed_chinese_20261014_092436"
TARGETS = ROOT / "test2/structures"
MATCHERS = {
    "strict_unscaled": dict(ltol=.01, stol=.03, angle_tol=1., scale=False),
    "strict_scaled": dict(ltol=.01, stol=.03, angle_tol=1., scale=True),
    "tolerant_unscaled": dict(ltol=.2, stol=.3, angle_tol=5., scale=False),
    "tolerant_scaled": dict(ltol=.2, stol=.3, angle_tol=5., scale=True),
}


def read_json(path):
    return json.loads(Path(path).read_text())


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def json_ready(obj):
    if isinstance(obj, dict):
        return {str(k): json_ready(v) for k, v in obj.items()}
    if isinstance(obj, (tuple, list)):
        return [json_ready(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, Path):
        return str(obj)
    return obj


def load_structure(path):
    parser = CifParser(path, check_cif=True)
    structure = parser.parse_structures(primitive=False, on_error="raise")[0]
    structure.remove_oxidation_states()
    data = next(iter(parser.as_dict().values()))
    declared = {k: data[k] for k in ("_symmetry_space_group_name_H-M",
        "_symmetry_Int_Tables_number", "_space_group_IT_number", "_space_group_name_H-M_alt") if k in data}
    return structure, {"path": str(path), "sha256": sha256(path),
                       "declared_symmetry": declared, "parser_warnings": list(parser.warnings)}


def lattice(s):
    return dict(zip(("a", "b", "c", "alpha", "beta", "gamma"), map(float, s.lattice.parameters)))


def profiles(features):
    """Multiplicity-normalized local environments and shared-ligand counts."""
    environment = defaultdict(Counter)
    cn = defaultdict(Counter)
    atom_counts = Counter()
    bond_values = defaultdict(list)
    sharing = defaultdict(float)
    angle_histograms = defaultdict(lambda: np.zeros(36))
    by_label = {o["label"]: o for o in features["orbits"]}
    for o in features["orbits"]:
        e, m = o["element"], o["multiplicity"]
        atom_counts[e] += m
        env = json.dumps({"coordination": o["coordination"], "neighbors": o["neighbor_elements"]}, sort_keys=True)
        environment[e][env] += m
        cn[e][str(o["coordination"])] += m
        for ligand, ds in o["bond_distances"].items():
            bond_values[e + "->" + ligand].extend(ds * m)
        hist, _ = np.histogram(o["pair_angles_degrees"], bins=np.linspace(0, 180, 37))
        angle_histograms[e] += hist * m
    for s in features["sharing"]:
        e, m = s["center_element"], by_label[s["center_site"]]["multiplicity"]
        for mode, n in s["counts"].items():
            sharing["/".join((e, s["partner_element"], s["ligand"], mode))] += n * m / atom_counts[e]
    network = {"/".join((n["center_element"], n["ligand"], n["mode"])): n["dimensions"] for n in features["networks"]}
    return {
        "environment_frequencies": {e: {k: v / atom_counts[e] for k, v in sorted(cs.items())} for e, cs in environment.items()},
        "coordination_frequencies": {e: {k: v / atom_counts[e] for k, v in sorted(cs.items())} for e, cs in cn.items()},
        "atom_counts": dict(atom_counts),
        "bond_distances": {k: {"minimum_A": min(ds), "maximum_A": max(ds), "mean_A": float(np.mean(ds)), "median_A": float(np.median(ds))} for k, ds in bond_values.items()},
        "sharing_per_center": dict(sorted(sharing.items())),
        "sharing_network_dimensions": dict(sorted(network.items())),
        "whole_neighbor_graph_dimensions": sorted(set(c["dimension"] for c in features["periodic_graph_components"])),
        "angle_histograms_5degrees": {e: (h / h.sum()).tolist() if h.sum() else h.tolist() for e, h in angle_histograms.items()},
    }


def analyze(s, meta):
    symmetries = {}
    for tol in [.01, .1]:
        a = SpacegroupAnalyzer(s, symprec=tol, angle_tolerance=1.)
        symmetries[str(tol)] = {"number": a.get_space_group_number(), "symbol": a.get_space_group_symbol()}
    a = SpacegroupAnalyzer(s, symprec=.01, angle_tolerance=1.)
    standard = a.get_conventional_standard_structure(international_monoclinic=True)
    sa = SpacegroupAnalyzer(standard, symprec=.01, angle_tolerance=1.)
    sy = sa.get_symmetrized_structure()
    orbits = [{"element": standard[indices[0]].specie.symbol, "multiplicity": len(indices),
               "wyckoff": w} for indices, w in zip(sy.equivalent_indices, sy.wyckoff_symbols)]
    f = extract_features(s, symprec=.01, angle_tolerance=1.)
    source_symmetry = SpacegroupAnalyzer(s, symprec=.1, angle_tolerance=5.)
    # Include neighbours in adjacent cells, including self-image contacts.
    minimum = min((float(n.nn_distance) for i in range(len(s)) for n in s.get_neighbors(s[i], 4.)), default=None)
    meta.update(
        formula=s.composition.formula, reduced_formula=s.composition.reduced_formula,
        composition=s.composition.get_el_amt_dict(), atom_count=len(s),
        volume_A3=s.volume, volume_per_atom_A3=s.volume / len(s), density_g_cm3=float(s.density),
        raw_lattice=lattice(s), analyzed_symmetry=symmetries,
        symmetry_at_description_tolerance={"symprec_A": .1, "angle_tolerance_degrees": 5.,
            "number": source_symmetry.get_space_group_number(), "symbol": source_symmetry.get_space_group_symbol()},
        conventional_lattice=lattice(standard), conventional_atom_count=len(standard),
        conventional_orbits=orbits, n_inequivalent_sites=len(orbits),
        minimum_neighbor_distance_A=minimum, features=f, profiles=profiles(f))
    return meta


def pair_comparison(target, generated, ts, gs):
    match = {}
    for name, cfg in MATCHERS.items():
        matcher = StructureMatcher(**cfg, primitive_cell=True, attempt_supercell=True, supercell_size="num_sites")
        rms = matcher.get_rms_dist(ts, gs)
        match[name] = {"match": bool(matcher.fit(ts, gs)),
            "normalized_rms_displacement": float(rms[0]) if rms is not None else None,
            "normalized_max_displacement": float(rms[1]) if rms is not None else None}
    p, q = target["profiles"], generated["profiles"]
    env_similarity = {}
    cn_similarity = {}
    for e in p["atom_counts"]:
        for key, result in [("environment_frequencies", env_similarity), ("coordination_frequencies", cn_similarity)]:
            left, right = p[key].get(e, {}), q[key].get(e, {})
            result[e] = sum(min(left.get(k, 0.), right.get(k, 0.)) for k in left.keys() | right.keys())
    weighted_env = sum(env_similarity[e] * n for e, n in p["atom_counts"].items()) / sum(p["atom_counts"].values())
    sharing_deltas = {k: {"target": p["sharing_per_center"].get(k, 0.), "generated": q["sharing_per_center"].get(k, 0.)}
        for k in p["sharing_per_center"].keys() | q["sharing_per_center"].keys()
        if abs(p["sharing_per_center"].get(k, 0.) - q["sharing_per_center"].get(k, 0.)) > 1e-6}
    network_deltas = {k: {"target": p["sharing_network_dimensions"].get(k), "generated": q["sharing_network_dimensions"].get(k)}
        for k in p["sharing_network_dimensions"].keys() | q["sharing_network_dimensions"].keys()
        if p["sharing_network_dimensions"].get(k) != q["sharing_network_dimensions"].get(k)}
    angle_tv = {e: float(np.abs(np.array(p["angle_histograms_5degrees"].get(e, [0.] * 36)) -
                                 np.array(q["angle_histograms_5degrees"].get(e, [0.] * 36))).sum() / 2)
                for e in p["atom_counts"]}
    vratio = generated["volume_per_atom_A3"] / target["volume_per_atom_A3"]
    return {
        "formula_ratio_matches": ts.composition.fractional_composition.almost_equals(gs.composition.fractional_composition, rtol=1e-8, atol=1e-8),
        "space_group_match_0.01A": target["analyzed_symmetry"]["0.01"]["number"] == generated["analyzed_symmetry"]["0.01"]["number"],
        "space_group_match_0.1A": target["analyzed_symmetry"]["0.1"]["number"] == generated["analyzed_symmetry"]["0.1"]["number"],
        "space_group_match_description_tolerance": target["symmetry_at_description_tolerance"]["number"] == generated["symmetry_at_description_tolerance"]["number"],
        "volume_per_atom_relative_difference_percent": (vratio - 1.) * 100,
        "volume_per_atom_ratio": vratio, "structure_matcher": match,
        "local_environment_overlap_by_element": env_similarity,
        "coordination_only_overlap_by_element": cn_similarity,
        "local_environment_atom_weighted_overlap": weighted_env,
        "coordination_distributions_match": all(abs(v - 1.) < 1e-8 for v in cn_similarity.values()),
        "local_environment_distributions_match": all(abs(v - 1.) < 1e-8 for v in env_similarity.values()),
        "sharing_counts_match": not sharing_deltas, "sharing_count_differences": sharing_deltas,
        "sharing_network_dimension_match": not network_deltas, "sharing_network_differences": network_deltas,
        "whole_neighbor_graph_dimension_match": p["whole_neighbor_graph_dimensions"] == q["whole_neighbor_graph_dimensions"],
        "angle_distribution_total_variation_by_element": angle_tv,
    }


def metadata(run, record):
    case = run / "cases" / Path(record["description"]).stem
    reader = read_json(case / "reader_output.json") if (case / "reader_output.json").exists() else None
    report = read_json(case / "report.json") if (case / "report.json").exists() else {}
    snapshot = case / "description.md"
    request = None
    if reader:
        request = {k: reader.get(k) for k in ("formula", "space_group", "prototype", "lattice", "sites", "sharing", "networks", "length_constraints", "site_counts_complete", "warnings")}
    return {"case_directory": str(case), "description_snapshot": str(snapshot),
        "snapshot_sha256": sha256(snapshot) if snapshot.exists() else None,
        "run_record": record, "parsed_request": request,
        "pending_sentences": report.get("pending_sentences", []),
        "selection": report.get("selection"), "selected_source": record.get("selected_source"),
        "stages": report.get("stages", []), "unmet_constraints": report.get("unmet_constraints", []),
        "assumptions": report.get("assumptions", []), "output_validation": report.get("output_validation")}


def compare_case(args):
    stem, target_path, records = args
    warnings.filterwarnings("ignore")
    ts, meta = load_structure(target_path)
    target = analyze(ts, meta)
    result = {"material": stem, "target": target, "runs": {}}
    for variant, run, record in records:
        item = metadata(run, record)
        if record.get("model"):
            gs, gm = load_structure(Path(record["model"]))
            item["structure"] = analyze(gs, gm)
            item["comparison"] = pair_comparison(target, item["structure"], ts, gs)
        result["runs"][variant] = item
    return json_ready(result)


def brief_cn(profiles, element):
    d = profiles["coordination_frequencies"].get(element, {})
    return "/".join(k if abs(v - 1.) < 1e-8 else f"{k}({v:.0%})" for k, v in d.items()) or "无"


def summary(results):
    output = {}
    for variant in ["simple", "detailed"]:
        items = [r["runs"][variant] for r in results]
        pairs = [i["comparison"] for i in items if "comparison" in i]
        parsed = [i["parsed_request"] for i in items if i["parsed_request"]]
        volume_error = [abs(p["volume_per_atom_relative_difference_percent"]) for p in pairs]
        output[variant] = {
            "input_count": len(items), "generated_count": len(pairs), "readable_count": len(pairs),
            "formula_matches": sum(p["formula_ratio_matches"] for p in pairs),
            "space_group_matches_0.01A": sum(p["space_group_match_0.01A"] for p in pairs),
            "space_group_matches_0.1A": sum(p["space_group_match_0.1A"] for p in pairs),
            "space_group_matches_description_tolerance": sum(p["space_group_match_description_tolerance"] for p in pairs),
            **{name + "_matches": sum(p["structure_matcher"][name]["match"] for p in pairs) for name in MATCHERS},
            "coordination_distribution_matches": sum(p["coordination_distributions_match"] for p in pairs),
            "local_environment_distribution_matches": sum(p["local_environment_distributions_match"] for p in pairs),
            "sharing_counts_matches": sum(p["sharing_counts_match"] for p in pairs),
            "sharing_network_dimension_matches": sum(p["sharing_network_dimension_match"] for p in pairs),
            "whole_neighbor_graph_dimension_matches": sum(p["whole_neighbor_graph_dimension_match"] for p in pairs),
            "median_absolute_volume_error_percent": float(np.median(volume_error)),
            "maximum_absolute_volume_error_percent": max(volume_error),
            "volume_per_atom_within_1percent_count": sum(error < 1 for error in volume_error),
            "median_local_environment_overlap": float(np.median([p["local_environment_atom_weighted_overlap"] for p in pairs])),
            "parsed_request_count": len(parsed), "parsed_space_group_count": sum(r["space_group"] is not None for r in parsed),
            "parsed_nonempty_sharing_count": sum(bool(r["sharing"]) for r in parsed),
            "parsed_nonempty_network_count": sum(bool(r["networks"]) for r in parsed),
            "parsed_site_counts_complete_count": sum(bool(r["site_counts_complete"]) for r in parsed),
            "sources": dict(Counter(i["selected_source"] for i in items if "comparison" in i)),
            "failed_materials": [{"material": r["material"], "error": r["runs"][variant]["run_record"].get("error"),
                                   "case_directory": r["runs"][variant]["case_directory"]} for r in results if "comparison" not in r["runs"][variant]],
        }
    return output


def write_markdown(out, report):
    stats, rows = report["summary"], report["materials"]
    lines = ["# 两批描述生成结果与目标结构的比较", "", "## 比较范围", "",
        f"- 目标：`{TARGETS}`，25 个 CIF。",
        f"- 简单版：`{SIMPLE}` 中的 25 个 simple 输入。",
        f"- 详细版：`{DETAILED}`，CN/CIF 已替换为中文后的 25 个输入。",
        "- 直接读取已保存的 CIF、输入快照和报告；未重新生成、未使用数据库检索或能量计算。",
        "- 首次详细版及 `detailed_after_removal` 均无 CIF，不计入上述第二批。", "",
        "## 总体结果", "", "| 指标 | 简单版 | 详细版 |", "|---|---:|---:|"]
    for key, label in [("generated_count", "生成并可读取的 CIF / 25"), ("formula_matches", "组成比与目标一致"),
        ("space_group_matches_0.01A", "坐标识别的空间群一致（0.01 Å、1°）"), ("space_group_matches_0.1A", "坐标识别的空间群一致（0.1 Å、1°）"),
        ("space_group_matches_description_tolerance", "坐标识别的空间群一致（描述生成所用 0.1 Å、5°）"),
        ("strict_unscaled_matches", "严格结构匹配，保留尺寸"), ("strict_scaled_matches", "严格结构匹配，统一体积"),
        ("tolerant_unscaled_matches", "宽松结构匹配，保留尺寸"), ("tolerant_scaled_matches", "宽松结构匹配，统一体积"),
        ("coordination_distribution_matches", "各元素配位数分布全部一致"), ("local_environment_distribution_matches", "配位数及邻居元素分布全部一致"),
        ("sharing_counts_matches", "共享配体数量统计一致"), ("sharing_network_dimension_matches", "同元素多面体网络维度统计一致"),
        ("whole_neighbor_graph_dimension_matches", "完整几何邻居图的维度集合一致"), ("parsed_space_group_count", "输入中解析到空间群"),
        ("parsed_nonempty_sharing_count", "输入中解析到多面体连接约束"), ("parsed_nonempty_network_count", "输入中解析到网络约束")]:
        lines.append(f"| {label} | {stats['simple'][key]} | {stats['detailed'][key]} |")
    for key, label in [("median_absolute_volume_error_percent", "每原子体积绝对相对误差的中位数"), ("maximum_absolute_volume_error_percent", "每原子体积绝对相对误差的最大值")]:
        lines.append(f"| {label} | {stats['simple'][key]:.4f}% | {stats['detailed'][key]:.4f}% |")
    lines += ["", "所有生成记录均为 preliminary（初步候选），原程序没有把任何一份判为完整约束通过。", "",
        "## 逐材料结果", "", "晶胞原子数不同可能源于原胞、常规胞或超胞选择，单独不能判定结构不同；匹配算法已处理这些变换。", "",
        "局部吻合指按原子比例加权的‘配位数＋邻居元素种类与个数’分布重合度，不含键角，不是准确率或完整拓扑同构。", "",
        "| 材料 / MP | 目标空间群 | 原子数 目标/简/详 | 简单版：空间群；体积差；局部吻合 | 详细版：空间群；体积差；局部吻合 | 宽松统一体积匹配 简/详 |",
        "|---|---|---|---|---|---|"]
    for r in rows:
        t = r["target"]
        cells, ns, fits = [], [str(t["atom_count"])], []
        for v in ["simple", "detailed"]:
            i = r["runs"][v]
            if "comparison" not in i:
                cells.append("未生成"); ns.append("—"); fits.append("—"); continue
            c, s = i["comparison"], i["structure"]
            sg = s["analyzed_symmetry"]["0.01"]
            cells.append(f"{sg['symbol']}({sg['number']})；{c['volume_per_atom_relative_difference_percent']:+.1f}%；{c['local_environment_atom_weighted_overlap']:.0%}")
            ns.append(str(s["atom_count"])); fits.append("是" if c["structure_matcher"]["tolerant_scaled"]["match"] else "否")
        sg = t["analyzed_symmetry"]["0.01"]
        label = r["material"].split("_", 2)[-1] + " / " + r["material"].split("_")[1]
        lines.append(f"| {label} | {sg['symbol']}({sg['number']}) | {'/'.join(ns)} | {cells[0]} | {cells[1]} | {'/'.join(fits)} |")
    lines += ["", "## 未生成原因", ""]
    for v, name in [("simple", "简单版"), ("detailed", "详细版")]:
        for fail in stats[v]["failed_materials"]:
            lines.append(f"- {name} `{fail['material']}`：`{fail['error']}`。日志目录：`{fail['case_directory']}`。")
    lines += ["", "## 主要差异与成因", "",
        "1. **读取阶段丢失约束。** 两批 sharing/networks 都为空；解析的 sites 仅包含元素、标签和一个配位数，没有读取表格中的位点坐标、Wyckoff、多重度和逐位点邻居。详细版的 Markdown 空间群行多数未解析。正文更长没有转化为更完整的建模条件。",
        "2. **空间群相同不保证原子排列相同。** 同空间群、同组成可以有不同 Wyckoff 占位及自由坐标。有限对称性采样不能唯一恢复目标；实际结果需看结构匹配和局部环境。",
        "3. **晶格尺度与晶胞内容未配套。** 读入原始晶胞参数后，生成器可能使用不同 Z 或常规胞。每原子体积可以显著偏离，即使六个晶格参数看似接近。原胞参数与常规胞对称性混用，也会改变长度或角度。",
        "4. **候补只满足粗略要求。** 规则排列按化学式顺序分配元素；候选会为避免过近原子放大晶胞。该规则没有保证目标配位、连通拓扑或能量最低。",
        "5. **Mo 是读取错误。** 单元素 Mo16 在 Markdown 标题之后被全文化学式扫描排除，显式 `**化学式**：` 又未匹配。故未进入建模；不是 Mo 结构无法生成。",
        "6. **两个简单版是超时。** Li9Mn2Co5O16 和 Li6Mn3Sb(PO4)6 处于 P1、自由参数较多。搜索/优化在前，最终候补在后；1200 秒外部限时终止发生在写出之前。日志不足以定位某一次特征提取，不能把超时解释为不存在可行结构。", "",
        "7. **局部形状误判为全局原型。** LiMnIr2、YPaTc2 的‘8 配位立方体（体心立方型配位）’被读成 bcc 原型，与 Fm-3m 的有序原子排列不等价。指定原型阶段报告了 bcc/Im-3m 与输入 Fm-3m 不兼容。",
        "8. **章节编号误判为空间群编号。** 对上述两个详细版，已识别 Fm-3m 后又扫描到 Markdown 标题‘## 1’至‘## 6’，产生空间群编号冲突。INCONSISTENT 标记使后续对称性搜索直接返回；这不是目标材料的配位条件发生矛盾。", "",
        "## 特别需要区分的现象", "",
        "- 简单版 HgPd：宽松匹配并允许体积缩放时通过，严格匹配失败。原始每原子体积小了 75%，平均 Hg–Pd 邻居距离由 2.872 Å 变为约 1.800 Å；标准晶胞的轴比例也不同。宽松匹配只表明原子位点可在允许的晶格形变内映射，不能称为仅有一个整体缩放差异。",
        "- 简单版 Mn2SiO4：空间群、原子数、每原子体积均接近目标，但目标 Mn 的邻居是 6O，输出为 5O+1Si；目标 Si 为 4O，输出为 4O+2Mn。可见尺寸及空间群正确仍可能存在错误配位对象和多面体。",
        "- 两批中的 Li2FeO2：目标 20 原子，输出 5 原子却沿用了目标晶胞体积，故每原子体积约增大 300%。有效的原胞变换应同步减少晶胞体积并保持密度；这里不能用原胞/超胞选择解释。",
        "- 两批测试显式使用空参考结构库、关闭网络，故结果衡量本次文本解析和候选生成流程，不是程序在检索到可靠同组成参考后能够达到的表现。", "",
        "## 每种材料的配位与连接差异", ""]
    for r in rows:
        t = r["target"]
        lines += [f"### {r['material']}", "", f"目标文件：[CIF]({t['path']})", "",
            "| 元素 | 目标配位数分布 | 简单版 | 详细版 |", "|---|---|---|---|"]
        for e in t["profiles"]["atom_counts"]:
            vals = [brief_cn(t["profiles"], e)]
            for v in ["simple", "detailed"]:
                i = r["runs"][v]
                vals.append(brief_cn(i["structure"]["profiles"], e) if "structure" in i else "未生成")
            lines.append(f"| {e} | {' | '.join(vals)} |")
        lines.append("")
        for v, name in [("simple", "简单版"), ("detailed", "详细版")]:
            i = r["runs"][v]
            if "comparison" not in i: continue
            c, s = i["comparison"], i["structure"]
            lines.append(f"- {name}：每原子体积 {t['volume_per_atom_A3']:.4f} → {s['volume_per_atom_A3']:.4f} Å³；密度 {t['density_g_cm3']:.3f} → {s['density_g_cm3']:.3f} g/cm³；不等价位点 {t['n_inequivalent_sites']} → {s['n_inequivalent_sites']}。")
            lines.append(f"- {name}：共享配体统计有 {len(c['sharing_count_differences'])} 项不同；同元素多面体网络维度有 {len(c['sharing_network_differences'])} 项不同；来源 `{i['selected_source']}`。")
            bond_keys = sorted(t["profiles"]["bond_distances"].keys() & s["profiles"]["bond_distances"].keys())
            bonds = [f"{k}: {t['profiles']['bond_distances'][k]['mean_A']:.3f}→{s['profiles']['bond_distances'][k]['mean_A']:.3f}" for k in bond_keys]
            lines.append(f"- {name}算法邻居的平均距离（Å）：" + ("；".join(bonds) if bonds else "没有共同的元素邻居对。"))
        lines.append("")
    lines += ["## 比较方法与解释范围", "",
        "- CIF 回读保留原始几何；只在内存中移除氧化态标签以统一元素比较。",
        "- 对称性用 spglib/pymatgen，symprec=0.01 Å、angle_tolerance=1°；同时列出 symprec=0.1 Å。Li2FeO2 目标在两个容差分别为 P-1(2) 和 C2/m(12)，这是一项容差敏感性。",
        "- 描述生成采用 pymatgen 的 symprec=0.1 Å 与默认角度容差 5°；本次额外按这个条件复算。Li2FeO2 在此条件为 P-3m1(164)，与原文字一致，所以不能将其编号不同直接归为原文错误。",
        "- StructureMatcher：元素一致，primitive_cell=True、attempt_supercell=True；处理原点、轴顺序、整体旋转、原胞及超胞。严格：ltol=.01、stol=.03、angle_tol=1°；宽松：ltol=.2、stol=.3、angle_tol=5°。每种分别用 scale=False/True。统一体积匹配仍失败，说明差异不能由整体尺寸变化解释。",
        "- 匹配与否取 StructureMatcher.fit；get_rms_dist 返回按 (V/N)^(1/3) 归一化的平均晶格中位移；没有可匹配晶格时记录 null，不做未经对齐的逐行坐标相减。RMS 接近零仍不排除允许范围内的晶格形变，必须一起看晶格容差及严格匹配结果。",
        "- 配位由 CrystalNN 默认参数、未赋氧化态推断；异常时退回最近壳层 1.15 倍最短距离，逐结构记录诊断。金属、重元素、过疏候选和畸变环境的配位数可能对算法参数敏感。",
        "- 共角/共边/共面使用共享配体数 1/2/3，>=4 单列 overlap；这是几何共享统计，未额外验证共享配体确为凸包的边或面。网络维度来自周期图闭合平移的秩。仅比较统计，不宣称完整拓扑同构。",
        "- 每原子体积和按中心原子归一化的配位/共享统计避免超胞复制产生虚假差异。所有特征、键长、角度分布、共享网络差异和原报告摘录见 comparison.json 及 materials/。",
        "- 本次比较衡量恢复目标结构的能力；没有做弛豫或能量计算，不能据此断言候选物理稳定或几何全局最优。", ""]
    (out / "comparison.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    out = args.output_dir or ROOT / "test2/outputs" / ("comparison_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    (out / "materials").mkdir(parents=True, exist_ok=True)
    record_by_stem = {}
    for variant, run in [("simple", SIMPLE), ("detailed", DETAILED)]:
        for record in read_json(run / "summary.json")["results"]:
            stem = Path(record["description"]).stem
            if stem.endswith("_" + variant):
                record_by_stem.setdefault(stem[:-(len(variant) + 1)], []).append((variant, run, record))
    tasks = [(stem, TARGETS / (stem + ".cif"), records) for stem, records in sorted(record_by_stem.items())]
    assert len(tasks) == 25 and all(len(t[2]) == 2 for t in tasks)
    results = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(compare_case, t): t[0] for t in tasks}
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            (out / "materials" / (result["material"] + ".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2))
            print(f"{len(results)}/25 {result['material']} " + " ".join(f"{v}:match={i['comparison']['structure_matcher']['tolerant_scaled']['match']}" for v, i in result["runs"].items() if "comparison" in i), flush=True)
    results.sort(key=lambda r: r["material"])
    report = {"comparison_script": str(Path(__file__).resolve()), "output_dir": str(out),
        "methods": {"symprec_A": [.01, .1], "angle_tolerance_degrees": 1., "structure_matcher_parameters": MATCHERS,
                    "description_source_symprec_A": .1, "description_source_angle_tolerance_degrees": 5.,
                    "primitive_cell": True, "attempt_supercell": True,
                    "neighbours": "CrystalNN default without oxidation states; diagnostic fallback recorded",
                    "input_scope": "saved simple and latest detailed runs; no regeneration or network retrieval"},
        "summary": summary(results), "materials": results}
    (out / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    (out / "summary.json").write_text(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    write_markdown(out, report)
    print("OUTPUT " + str(out), flush=True)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
