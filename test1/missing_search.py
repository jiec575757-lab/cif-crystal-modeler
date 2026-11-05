"""Bounded searches for unspecified geometry and auditable uncertainty reports.

No probability model is used here. Ranges describe this finite search, not
confidence intervals or physical stability. Explicit input stays constrained.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import itertools
import json
import math
import warnings

import numpy as np
from pymatgen.core import Composition, Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pymatgen.symmetry.groups import SpaceGroup

import cif_builder
import pipeline_config as cfg


INDEPENDENT = {
    "cubic": ("a",), "tetragonal": ("a", "c"), "hexagonal": ("a", "c"),
    "trigonal": ("a", "c"), "orthorhombic": ("a", "b", "c"),
    "monoclinic": ("a", "b", "c", "beta"),
    "triclinic": ("a", "b", "c", "alpha", "beta", "gamma"),
}


def independent_keys(space_group):
    if not space_group:
        return INDEPENDENT["triclinic"]
    return INDEPENDENT[SpaceGroup.from_int_number(int(space_group)).crystal_system]


def lattice_values(value):
    return dict(value) if isinstance(value, dict) else ({"a": float(value)} if value is not None else {})


def complete_metric(values, space_group):
    """Supply symmetry-dependent values; never overwrite an explicit value."""
    values = dict(values)
    system = SpaceGroup.from_int_number(int(space_group)).crystal_system
    if system == "cubic":
        for k in ("b", "c"):
            values.setdefault(k, values["a"])
    elif system in {"tetragonal", "hexagonal", "trigonal"}:
        values.setdefault("b", values["a"])
    if system in {"cubic", "tetragonal", "orthorhombic", "hexagonal", "trigonal"}:
        for k in ("alpha", "beta", "gamma"):
            values.setdefault(k, 120. if k == "gamma" and system in {"hexagonal", "trigonal"} else 90.)
    elif system == "monoclinic":
        values.setdefault("alpha", 90.); values.setdefault("gamma", 90.)
    return values


def impose_lattice(structure, supplied):
    """Project supplied metric onto the same conventional-cell convention as checks.

PyXtal can permute axes on seed import. Projection after conventionalization
prevents fixing the wrong axis, particularly for partial orthorhombic inputs.
"""
    if not supplied:
        return structure
    analyzer = SpacegroupAnalyzer(structure, symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)
    standard = analyzer.get_conventional_standard_structure(international_monoclinic=True)
    sg = analyzer.get_space_group_number()
    values = dict(zip(("a", "b", "c", "alpha", "beta", "gamma"), standard.lattice.parameters))
    explicit = lattice_values(supplied)
    keys = independent_keys(sg)
    # Reset dependent parameters so a changed independent axis propagates.
    values = {k: values[k] for k in keys}
    values.update(explicit)
    values = complete_metric(values, sg)
    return Structure(Lattice.from_parameters(**values), standard.species, standard.frac_coords)


def analyze_missing(c):
    base = c["base_spec"]; sg = c.get("space_group"); provided = lattice_values(c.get("lattice"))
    missing = []
    def add(field, label, strategy, required_for_unique=True):
        missing.append({"field": field, "description": label, "strategy": strategy,
                        "required_for_unique_reconstruction": required_for_unique})
    if not sg:
        add("space_group", "空间群未指定", "检索不同晶相；PyXtal 在配置的有限空间群列表中采样")
    for key in independent_keys(sg):
        if key not in provided:
            add("lattice." + key, "独立晶格参数 " + key + " 未指定", "参考/模板附近有界扫描，以及对称性采样")
    definition = cif_builder.PROTOTYPES.get(base.get("prototype"), {})
    if base.get("sites"):
        pass
    elif definition and (not sg or int(cif_builder.SpaceGroup(definition["space_group"]).int_number) == sg):
        if base.get("prototype") == "double_perovskite" and base.get("oxygen_x", (base.get("constraints") or {}).get("oxygen_x")) is None:
            add("oxygen_x", "氧 Wyckoff 24e 内部参数未指定", "有界扫描模板参数")
        for key in definition.get("parameters", {}):
            if key not in (base.get("parameters") or {}):
                add("parameters." + key, "内部坐标参数 " + key + " 未指定", "有界扫描模板参数")
    else:
        add("wyckoff_coordinates", "不等价位点及自由坐标未完全指定", "参考结构自由 Wyckoff 坐标扰动及 PyXtal 位点组合采样")
    if not base.get("sites") and not (c["sites"] and c.get("site_counts_complete") and all(q.get("wyckoff") for q in c["sites"])):
        add("formula_units_Z", "常规胞内化学式单元数 Z 未指定", "先按 Wyckoff 乘数筛选配置的 Z 值")
    amounts = Composition(c["formula"]).get_el_amt_dict()
    ambiguous = len(set(amounts.values())) < len(amounts)
    role_info = base.get("element_roles") or base.get("role_elements") or base.get("sites")
    if ambiguous and not role_info:
        add("site_occupations", "元素占据位点的方式未完全指定", "等乘数 Wyckoff 轨道置换；双钙钛矿额外比较岩盐/层状/柱状 B 位排列")
    elements_with_cn = {q["element"] for q in c["sites"] if "coordination" in q}
    elements_with_cn.update((base.get("constraints") or {}).get("coordination", {}))
    unspecified = sorted(set(amounts) - elements_with_cn)
    if unspecified:
        add("coordination", "未指定配位数的元素：" + ", ".join(unspecified), "报告候选的算法配位；没有给定目标的项目不能据此筛选", False)
    if not c["sharing"] and not (base.get("constraints") or {}).get("connectivity"):
        add("connectivity", "未指定明确的多面体连接要求", "报告候选连接及网络维数；未给定目标时允许多个拓扑", False)
    return {"missing_fields": missing, "unverified_input_terms": list(c["unverified_terms"]),
            "distinction": "缺失参数可作为搜索变量；未验证的输入条目仍受 REQUIRE_COMPLETE_VALIDATION 控制。",
            "inference_assumptions": list(base.get("warnings", [])),
            "physical_information": "当前未计算统一候选能量；温压、磁性和实验条件未作为通用约束。"}


def search_plan(c, *, explore, seed_count, search_count, coordinate_radius, lattice_fraction,
                parameter_ranges=None, search_orderings=True, seed=cfg.DATASET_SEED):
    ranges = dict(parameter_ranges or {})
    for key, bounds in ranges.items():
        if len(bounds) != 2 or not all(math.isfinite(float(v)) for v in bounds) or float(bounds[0]) >= float(bounds[1]):
            raise ValueError(f"invalid search range for {key}: expected two increasing finite numbers")
    if not 0 <= coordinate_radius < .5 or not 0 <= lattice_fraction < 1:
        raise ValueError("coordinate_radius must be in [0,.5), lattice_fraction in [0,1)")
    if seed_count < 0 or search_count < 0:
        raise ValueError("candidate budgets must be nonnegative")
    fields = [q["field"] for q in analyze_missing(c)["missing_fields"]]
    from symmetry_planning import compatible_z_plan
    sg = c.get("space_group")
    zplan = compatible_z_plan(c["formula"], sg) if sg else {
        "mode": "space group unknown; configured groups sampled separately",
        "compatible_Z": [], "all_compatible_Z": [], "skipped_incompatible_Z": []}
    return {"explore_missing": bool(explore), "seed_candidate_budget": int(seed_count),
            "pyxtal_attempt_budget": int(search_count), "random_seed": int(seed),
            "searched_fields": fields, "configured_absolute_ranges": ranges,
            "default_length_range": f"seed/reference value +/- {100*lattice_fraction:g}%",
            "default_angle_range_degrees": "+/- 5 around seed, restricted to [40,140]",
            "default_free_fractional_coordinate_radius": float(coordinate_radius),
            "Z_values_before_compatibility_filter": (list(cfg.SEARCH_Z_VALUES)
                                                     if cfg.SEARCH_Z_VALUES is not None else "automatic"),
            "space_group_Z_plan": zplan,
            "space_groups": [c["space_group"]] if c.get("space_group") else list(cfg.SEARCH_SPACE_GROUPS),
            "occupation_search_enabled": bool(search_orderings),
            "occupation_scope": "permutations of equal-multiplicity seed orbits; for double perovskite, three ideal B-site orderings in the existing cell",
            "limits": ["有限预算，未穷举任意超胞、全部 Wyckoff 组合或全部坐标。", "输入明确给出的要求保留；无目标配位或连接不被视为已验证物理事实。", "搜索范围和候选离散度不是统计置信区间。"]}


def _sample(value, key, rng, ranges, lattice_fraction, coordinate_radius, index):
    if key in ranges:
        lo, hi = map(float, ranges[key])
    elif key.startswith("lattice."):
        lo, hi = (max(40., value-5.), min(140., value+5.)) if key.rsplit(".", 1)[1] in {"alpha", "beta", "gamma"} else (value*(1-lattice_fraction), value*(1+lattice_fraction))
    else:
        lo, hi = value-coordinate_radius, value+coordinate_radius
    # End points establish coverage; subsequent samples use the recorded seed.
    return float(lo if index == 0 else hi if index == 1 else rng.uniform(lo, hi))


def _template_variants(c, row, count, rng, ranges, lattice_fraction, coordinate_radius):
    base = c["base_spec"]; spec = row["template_spec"]; fixed = lattice_values(base.get("lattice"))
    sg = c["space_group"]
    free_parameters = {k: v for k, v in (spec.get("parameters") or {}).items() if k not in (base.get("parameters") or {})}
    oxygen_free = (spec.get("prototype") == "double_perovskite" and base.get("oxygen_x", (base.get("constraints") or {}).get("oxygen_x")) is None)
    free_lattice = [k for k in independent_keys(sg) if k not in fixed]
    generated, failures = [], []
    if not free_parameters and not oxygen_free and not free_lattice:
        return generated, failures
    for n in range(count):
        raw = deepcopy(base); raw["allow_defaults"] = True
        metric = {k: spec["lattice"][k] for k in independent_keys(sg)}
        values = {}
        for k in free_lattice:
            key = "lattice." + k
            metric[k] = values[key] = _sample(metric[k], key, rng, ranges, lattice_fraction, coordinate_radius, n)
        metric.update(fixed); raw["lattice"] = complete_metric(metric, sg)
        raw["parameters"] = dict(spec.get("parameters") or {})
        for k, v in free_parameters.items():
            key = "parameters." + k
            raw["parameters"][k] = values[key] = _sample(v, key, rng, ranges, lattice_fraction, coordinate_radius, n)
        if oxygen_free:
            raw["oxygen_x"] = values["oxygen_x"] = _sample(spec["oxygen_x"], "oxygen_x", rng, ranges, lattice_fraction, coordinate_radius, n)
        try:
            built = cif_builder.build(raw)
            generated.append({"source": "bounded template parameter search", "structure": built.structure,
                              "template_spec": built.spec, "search_parameters": values,
                              "parent_source": row["source"], "sample": n,
                              "assumptions": ["unspecified template parameters sampled within the recorded search bounds; no energy optimization"],
                              "supplied_template_parameters_preserved": True})
        except (ValueError, KeyError) as exc:
            failures.append({"sample": n, "source": row["source"], "reason": str(exc)})
    return generated, failures


def _geometry_variants(c, row, count, rng, ranges, lattice_fraction, coordinate_radius):
    from pyxtal import pyxtal
    from pyxtal.representation import representation_atom
    base = c["base_spec"]; fixed = lattice_values(c.get("lattice")); generated, failures = [], []
    p = pyxtal()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p.from_seed(row["structure"], tol=cfg.SYMPREC)
    rep = p.get_1D_representation().x
    analyzer = SpacegroupAnalyzer(row["structure"], symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)
    conventional = analyzer.get_conventional_standard_structure(international_monoclinic=True)
    sg = analyzer.get_space_group_number(); keys = independent_keys(sg)
    free_metric = [k for k in keys if k not in fixed]
    # Generic seeds cannot independently interpret arbitrary template parameter
    # names. With explicit coordinates/parameters, conservatively freeze them.
    freeze_coordinates = bool(base.get("sites") or base.get("parameters") or base.get("internal_parameters") or
                              base.get("oxygen_x") is not None or (base.get("constraints") or {}).get("oxygen_x") is not None)
    free_coords = [] if freeze_coordinates else [(i, j) for i, a in enumerate(rep) if i > 0 for j in range(2, len(a))]
    if not free_metric and not free_coords:
        return generated, failures
    original_metric = dict(zip(("a", "b", "c", "alpha", "beta", "gamma"), conventional.lattice.parameters))
    for n in range(count):
        x = deepcopy(rep); parameters = {}
        for i, j in free_coords:
            key = f"wyckoff.{i}.{j-2}"
            x[i][j] = _sample(float(x[i][j]), key, rng, ranges, lattice_fraction, coordinate_radius, n) % 1.
            parameters[key] = x[i][j]
        try:
            structure = representation_atom(x).to_pyxtal().to_pymatgen()
            metric = {k: original_metric[k] for k in keys}
            for k in free_metric:
                key = "lattice." + k
                metric[k] = parameters[key] = _sample(metric[k], key, rng, ranges, lattice_fraction, coordinate_radius, n)
            metric.update(fixed)
            structure = impose_lattice(structure, complete_metric(metric, sg))
            generated.append({"source": "bounded reference Wyckoff/lattice search", "structure": structure,
                              "reference_material_id": row.get("material_id", row.get("reference_material_id")),
                              "parent_source": row["source"], "sample": n, "search_parameters": parameters,
                              "assumptions": ["seed topology and Wyckoff orbits retained; only unspecified continuous geometry sampled", "generic seed coordinates frozen when explicit coordinates/internal parameters are supplied"],
                              "provenance": row.get("provenance")})
        except (ValueError, KeyError) as exc:
            failures.append({"sample": n, "source": row["source"], "reason": str(exc)})
    return generated, failures


def occupation_candidates(c, rows, budget=16):
    """Finite orbit permutations, plus three ideal double-perovskite orderings.

Candidates that lower an explicitly requested space group will fail normal
validation. No space-group constraint is silently changed.
"""
    base = c["base_spec"]; out = []
    if base.get("sites") or base.get("element_roles") or base.get("role_elements"):
        return out, {"status": "fixed", "reason": "explicit site/element-role assignment"}
    if (base.get("constraints") or {}).get("ordering"):
        return out, {"status": "fixed", "reason": "explicit ordering constraint"}
    for row in rows[:3]:
        s = row["structure"]; analyzer = SpacegroupAnalyzer(s, symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)
        groups = analyzer.get_symmetrized_structure().equivalent_indices
        by_size = {}
        for indices in groups:
            by_size.setdefault(len(indices), []).append(indices)
        for size, orbits in sorted(by_size.items()):
            symbols = [s[q[0]].specie.symbol for q in orbits]
            if len(set(symbols)) < 2 or len(orbits) > 8:
                continue
            seen = set()
            for permutation in itertools.islice(itertools.permutations(symbols), 4096):
                if permutation == tuple(symbols) or permutation in seen:
                    continue
                seen.add(permutation); candidate = s.copy()
                for orbit, element in zip(orbits, permutation):
                    for i in orbit:
                        candidate.replace(i, element)
                out.append({"source": "equal-multiplicity orbit occupation search", "structure": candidate,
                            "parent_source": row["source"], "occupation": {"orbit_size": size, "before": symbols, "after": list(permutation)},
                            "assumptions": ["bounded permutation of equal-multiplicity whole Wyckoff orbits; does not enumerate arbitrary supercells"]})
                if len(out) >= budget:
                    return out, {"status": "completed", "generated": len(out), "truncated": True}
        if base.get("prototype") == "double_perovskite" and row.get("template_spec"):
            role_elements = row["template_spec"].get("role_elements", {})
            b1, b2 = role_elements.get("B1"), role_elements.get("B2")
            if not b1 or not b2:
                continue
            indices = [i for i, a in enumerate(s) if a.specie.symbol in {b1, b2}]
            if len(indices) != 8:
                continue
            # Existing 2x2x2 parent B sublattice, expressed in the conventional
            # double-perovskite cell. Preserve all positions and total counts.
            parity = np.rint((s.frac_coords[indices] % 1.) * 2).astype(int) % 2
            for name, axes in [("rocksalt", (0, 1, 2)), ("layered", (2,)), ("columnar", (0, 1))]:
                bits = parity[:, axes].sum(axis=1) % 2
                if bits.sum() != 4:
                    continue
                candidate = s.copy()
                for i, bit in zip(indices, bits):
                    candidate.replace(i, b2 if bit else b1)
                out.append({"source": "double-perovskite B-ordering search", "structure": candidate,
                            "parent_source": row["source"], "occupation": {"B_ordering": name, "B1": b1, "B2": b2},
                            "assumptions": ["ideal B-site ordering in the existing conventional cell; requested symmetry and coordination still checked"]})
                if len(out) >= budget:
                    return out, {"status": "completed", "generated": len(out), "truncated": True}
    return out, {"status": "completed", "generated": len(out), "truncated": False}


def seeded_search(c, rows, count=24, lattice_fraction=.08, coordinate_radius=.025,
                  parameter_ranges=None, search_orderings=True, seed=cfg.DATASET_SEED):
    candidates, failures = [], []; ranges = parameter_ranges or {}; rng = np.random.default_rng(seed)
    # Prefer distinct seed topologies; do not spend the whole budget on replicas.
    selected = []
    for row in sorted(rows, key=lambda r: (not r.get("eligible", False), r.get("constraints", {}).get("penalty", 0))):
        signature = (row.get("features", {}).get("family_id"), row.get("material_id"), row["source"])
        if any(signature == sig for sig, _ in selected):
            continue
        selected.append((signature, row))
        if len(selected) == 3:
            break
    for i, (_, row) in enumerate(selected):
        local_count = count // len(selected) + int(i < count % len(selected))
        try:
            if row.get("template_spec") and not c["base_spec"].get("sites") and row["template_spec"].get("prototype") in cif_builder.PROTOTYPES:
                out, failed = _template_variants(c, row, local_count, rng, ranges, lattice_fraction, coordinate_radius)
            else:
                out, failed = _geometry_variants(c, row, local_count, rng, ranges, lattice_fraction, coordinate_radius)
            candidates.extend(out); failures.extend(failed)
        except Exception as exc:
            failures.append({"source": row["source"], "reason": f"{type(exc).__name__}: {exc}"})
    occupations, diag = occupation_candidates(c, [r for _, r in selected]) if search_orderings else ([], {"status": "disabled"})
    candidates.extend(occupations)
    return candidates, {"backend": "bounded missing-parameter and occupation search", "status": "completed",
                        "seed_sources": [r["source"] for _, r in selected], "continuous_budget": count,
                        "continuous_generated": len(candidates)-len(occupations), "occupation_search": diag,
                        "generated": len(candidates), "failures": failures,
                        "scope": "finite perturbations around selected seed geometries; no energy or exhaustive supercell search"}


def feature_summary(row):
    f = row["features"]
    return {"lattice": f["lattice"], "volume_per_atom_angstrom3": float(row["structure"].volume / len(row["structure"])),
            "orbits": [{k: q.get(k) for k in ("label", "element", "multiplicity", "wyckoff", "frac_coords", "coordination", "neighbor_elements", "bond_ranges")} for q in f["orbits"]],
            "sharing": [{k: q.get(k) for k in ("center_site", "center_element", "partner_element", "ligand", "counts")} for q in f["sharing"]],
            "networks": f["networks"], "periodic_graph_components": f["periodic_graph_components"],
            "neighbor_method": f["neighbor_method"], "feature_version": f.get("feature_version")}


def summarize_candidates(candidates):
    eligible = [r for r in candidates if r["eligible"]]
    compared = eligible or candidates
    lattice_ranges = {}
    for k in ("a", "b", "c", "alpha", "beta", "gamma"):
        values = [r["geometry"]["lattice"][k] for r in compared]
        if values:
            lattice_ranges[k] = {"min": min(values), "max": max(values), "span": max(values)-min(values)}
    volumes = [r["geometry"]["volume_per_atom_angstrom3"] for r in compared]
    parameter_values = {}
    for row in compared:
        for key, value in row.get("search_parameters", {}).items():
            parameter_values.setdefault(key, []).append(float(value))
    signatures = {"wyckoff": set(), "coordination": set(), "connectivity": set()}
    for row in compared:
        g = row["geometry"]
        signatures["wyckoff"].add(json.dumps(sorted((q["element"], q["wyckoff"]) for q in g["orbits"])))
        signatures["coordination"].add(json.dumps(sorted((q["element"], q["coordination"]) for q in g["orbits"])))
        signatures["connectivity"].add(json.dumps(sorted((q["center_element"], q["partner_element"], q["ligand"], sorted(q["counts"].items())) for q in g["sharing"])))
    issues = Counter(); unverified = Counter()
    for row in candidates:
        issues.update(q["constraint"] for q in row["constraints"]["checks"] if not q["match"])
        unverified.update(row["constraints"]["unverified_terms"])
    summary = {"compared_set": "eligible candidates" if eligible else "rejected candidates only",
               "compared_count": len(compared), "eligible_count": len(eligible),
               "space_groups": sorted({r["space_group"] for r in compared}),
               "site_counts": sorted({r["nsites"] for r in compared}),
               "lattice_ranges": lattice_ranges,
               "sampled_parameter_ranges": {k: {"min": min(v), "max": max(v), "sample_count": len(v)} for k, v in parameter_values.items()},
               "volume_per_atom_range_angstrom3": [min(volumes), max(volumes)] if volumes else None,
               "distinct_signatures": {k: len(v) for k, v in signatures.items()},
               "common_failed_checks": [{"constraint": k, "candidate_count": n} for k, n in issues.most_common(12)],
               "unverified_terms": [{"term": k, "candidate_count": n} for k, n in unverified.most_common()]}
    summary["uncertainty"] = {"unique_reconstruction_established": False,
                              "statistical_confidence": None,
                              "interpretation": "仅描述本次有限搜索中的候选差异；不是置信区间。单个通过候选也不证明唯一性或真实晶相。",
                              "energy_ranking_available": False,
                              "ranking_basis": "约束通过、校验完整性、几何罚分和参考来源；不是统一能量排名。"}
    return summary


def diagnosis(result):
    summary = result.get("candidate_summary", {}); reasons = []
    if result.get("status") == "success":
        return {"applicable": False, "reasons": [], "missing_parameters_are_not_automatic_failure": True}
    if result.get("constraints", {}).get("unverified_terms"):
        reasons.append("存在未验证的输入条目：" + "; ".join(result["constraints"]["unverified_terms"]))
    if summary.get("common_failed_checks"):
        reasons.append("候选常见未通过要求：" + ", ".join(q["constraint"] + f" ({q['candidate_count']})" for q in summary["common_failed_checks"][:5]))
    if not result.get("candidates"):
        reasons.append("启用的后端未产生可保存的候选")
    if result.get("status") == "no_accepted_candidate" and not reasons:
        reasons.append("候选未通过完整验证；查看每个候选的 constraints 字段")
    return {"applicable": True, "reasons": reasons, "missing_parameters_are_not_automatic_failure": True,
            "conclusion": "失败表示当前后端、范围和预算未找到通过候选；不证明结构不存在。"}
