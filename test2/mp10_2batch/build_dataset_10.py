"""从 Materials Project 随机抽取 10 个结构（单胞原子数 ≤ 20），按复杂度分 2 批下载 CIF，
并为每个结构生成一份中文描述与一份英文描述。

复杂度指标：晶胞原子数 nsites（主）、元素种类数 nelements（辅）；批次 1 → 2 复杂度递增。
与上层 build_dataset.py 的算法口径一致（CrystalNN 配位、局域序参量多面体、共享阴离子连接），
键长改用所选邻居周期图像的笛卡尔距离，避免最小镜像折叠导致的低估。
"""
import itertools
import json
import os
import random
import statistics
import warnings
from collections import Counter, defaultdict

import numpy as np

warnings.filterwarnings("ignore")

from mp_api.client import MPRester
from pymatgen.core import Element, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pymatgen.analysis.local_env import CrystalNN

KEY = __import__("os").environ["MP_API_KEY"]
BASE = os.path.dirname(os.path.abspath(__file__))
POOL = os.path.join(BASE, "_pool.json")
STRUCT_DIR = os.path.join(BASE, "structures")
DESC_DIR = os.path.join(BASE, "descriptions")
SEED = 20261014
MAX_NSITES = 20
PER_BATCH = 5
N_BATCH = 2

TRANS = [np.array(t, dtype=float) for t in itertools.product((-1, 0, 1), repeat=3)]

GEOM_CN = {
    "L-shaped": "L 形", "water-like": "V 形（水分子型）", "bent 120 degrees": "弯曲形（~120°）",
    "bent 150 degrees": "弯曲形（~150°）", "linear": "直线形", "trigonal planar": "平面三角形",
    "trigonal non-coplanar": "非共面三角形", "T-shaped": "T 形", "square co-planar": "平面四方形",
    "tetrahedral": "四面体", "rectangular see-saw-like": "矩形跷跷板形", "see-saw-like": "跷跷板形",
    "trigonal pyramidal": "三角锥形", "pentagonal planar": "平面五边形", "square pyramidal": "四方锥形",
    "trigonal bipyramidal": "三角双锥形", "hexagonal planar": "平面六边形", "octahedral": "八面体",
    "pentagonal pyramidal": "五角锥形", "hexagonal pyramidal": "六方锥形",
    "pentagonal bipyramidal": "五角双锥形", "body-centered cubic": "立方体（体心立方型配位）",
    "hexagonal bipyramidal": "六方双锥形", "cuboctahedral": "立方八面体",
}
CN_FALLBACK = {
    1: "单配位（端基）", 2: "直线形/角形", 3: "三角形", 4: "四面体（或平面四方形）",
    5: "三角双锥/四方锥", 6: "八面体/三棱柱", 7: "五角双锥/单帽三棱柱", 8: "立方体/四方反棱柱",
    9: "三帽三棱柱", 10: "双帽四方反棱柱", 11: "畸变二十面体", 12: "二十面体/立方八面体",
}
CN_FALLBACK_EN = {
    1: "single coordination (terminal)", 2: "linear / bent", 3: "trigonal planar",
    4: "tetrahedral (or square planar)", 5: "trigonal bipyramidal / square pyramidal",
    6: "octahedral / trigonal prismatic", 7: "pentagonal bipyramidal / monocapped trigonal prismatic",
    8: "cubic / square antiprismatic", 9: "tricapped trigonal prismatic",
    10: "bicapped square antiprismatic", 11: "distorted icosahedral",
    12: "icosahedral / cuboctahedral",
}
CRYSTAL_SYSTEM_CN = {
    "cubic": "立方", "hexagonal": "六方", "trigonal": "三方", "tetragonal": "四方",
    "orthorhomic": "正交", "orthorhombic": "正交", "monoclinic": "单斜", "triclinic": "三斜",
}
DIM_CN = {
    "0D": "零维（孤立团簇/分子）", "1D": "一维（链状）", "2D": "二维（层状）",
    "3D": "三维（网络骨架）",
    "intercalated ion": "三维骨架 + 可迁移离子（类嵌入/离子导体骨架）",
}
DIM_EN = {
    "0D": "0D (isolated clusters / molecules)", "1D": "1D (chains)", "2D": "2D (layers)",
    "3D": "3D (framework)",
    "intercalated ion": "3D framework with mobile (intercalated) ions",
}


def sanitize(name: str) -> str:
    keep = []
    for ch in name:
        if ch.isalnum() or ch in "-_().":
            keep.append(ch)
        elif ch in " /":
            keep.append("_")
    return "".join(keep).strip("_")


def pick_anions(structure: Structure):
    """判定阴离子物种：电负性最高且为非金属/半金属的元素，
    并纳入电负性与之接近（ΔX ≤ 0.25）的其他非金属/半金属（如 Se/S 这类混合阴离子）。
    金属间化合物等返回空列表。"""
    syms = [el.symbol for el in structure.composition.elements]
    if len(syms) < 2:
        return []
    xs = {s: Element(s).X for s in syms}
    top = max(xs, key=lambda s: xs[s])
    if xs[top] < 2.0 or Element(top).is_metal:
        return []
    out = [s for s in syms
           if (not Element(s).is_metal) and Element(s).X >= xs[top] - 0.25]
    return sorted(out, key=lambda s: -xs[s])


def geom_label(cn: int, op: dict):
    """返回 (中文名, 英文名, 最佳序参量, 是否接近理想, 最匹配的中文名, 最匹配的英文名)。
    序参量 < 0.5 时不直接采用该构型名，而按配位数给出通用描述并注明畸变。"""
    if op:
        key, val = max(op.items(), key=lambda kv: kv[1])
        zh, en, val = GEOM_CN.get(key, key), key, float(val)
        if val >= 0.5:
            return zh, en, val, True, None, None
        return (CN_FALLBACK.get(cn, f"{cn} 配位"), CN_FALLBACK_EN.get(cn, f"{cn}-coordinate"),
                val, False, zh, en)
    return (CN_FALLBACK.get(cn, f"{cn} 配位"), CN_FALLBACK_EN.get(cn, f"{cn}-coordinate"),
            None, False, None, None)


def analyze_structure(structure: Structure):
    s = structure
    spa = SpacegroupAnalyzer(s, symprec=0.1, angle_tolerance=5.0)
    sg_num = spa.get_space_group_number()
    sg_sym = spa.get_space_group_symbol()
    crystal_system = spa.get_crystal_system()

    try:
        wyckoffs = list(spa.get_symmetry_dataset().wyckoffs)
    except Exception:
        wyckoffs = None

    sym_s = spa.get_symmetrized_structure()
    try:
        equiv_groups = sym_s.equivalent_indices
    except Exception:
        equiv_groups = [[i] for i in range(len(s))]

    comp = s.composition
    reduced = comp.reduced_formula
    z = round(len(s) / comp.reduced_composition.num_atoms, 2)
    lattice = s.lattice
    density = float(comp.weight) / (s.volume * 0.602214)
    anions = pick_anions(s)
    anion = anions[0] if anions else None
    anion_label = "、".join(anions) if anions else None

    cnn = CrystalNN(search_cutoff=7.0)
    target = s
    try:
        s_oxi = s.copy()
        s_oxi.add_oxidation_state_by_guess()
        target = s_oxi
    except Exception:
        pass
    try:
        nn_all = cnn.get_all_nn_info(target)
    except Exception:
        target = s
        nn_all = cnn.get_all_nn_info(s)

    def el_of(entry):
        return s[int(entry["site_index"])].species_string

    def is_anion_entry(entry):
        return not anions or el_of(entry) in anions

    def dist(i, entry):
        # 使用邻居未折叠的笛卡尔坐标，得到该周期图像下的真实键长
        return float(np.linalg.norm(np.array(entry["site"].coords) - s[i].coords))

    site_info = []
    for g_i, group in enumerate(equiv_groups):
        i = group[0]
        nns = nn_all[i]
        shell = [n for n in nns if is_anion_entry(n)] if anions else list(nns)
        if anions and not shell:
            shell = list(nns)
        dists = [dist(i, n) for n in shell]
        cn = len(shell)
        # 序参量只对「全部近邻数 = 配位壳层数」的位点才与壳层几何一致，否则退回按 CN 推定
        op = {}
        try:
            if int(cnn.get_cn(target, i)) == cn:
                op = cnn.get_local_order_parameters(target, i) or {}
        except Exception:
            op = {}
        zh, en, opval, confident, closest_zh, closest_en = geom_label(cn, op)
        disp = (statistics.pstdev(dists) / statistics.mean(dists)) if len(dists) > 1 else 0.0
        site_info.append({
            "group": g_i,
            "element": s[i].species_string,
            "multiplicity": len(group),
            "wyckoff": wyckoffs[i] if wyckoffs and i < len(wyckoffs) else "-",
            "frac": [round(float(x), 4) for x in s[i].frac_coords],
            "cn": cn,
            "cn_weighted": round(sum(float(n["weight"]) for n in shell), 2),
            "neighbor_counts": dict(Counter(el_of(n) for n in shell)),
            "bond_min": round(min(dists), 3) if dists else None,
            "bond_max": round(max(dists), 3) if dists else None,
            "bond_mean": round(statistics.mean(dists), 3) if dists else None,
            "poly_zh": zh,
            "poly_en": en,
            "op_value": None if opval is None else round(opval, 3),
            "ideal_polyhedron": bool(confident),
            "closest_zh": closest_zh,
            "closest_en": closest_en,
            "bond_dispersion": round(disp, 4),
        })

    def nn_key(entry):
        idx = int(entry["site_index"])
        frac = np.round(np.array(entry["site"].frac_coords, dtype=float), 3)
        return (idx, tuple(frac))

    polyhedra = {}
    cation_idx = [i for i in range(len(s)) if not anions or s[i].species_string not in anions]
    for i in cation_idx:
        shell = [n for n in nn_all[i] if is_anion_entry(n)]
        if anions and not shell:
            shell = list(nn_all[i])
        polyhedra[i] = {nn_key(n) for n in shell}

    def shifted(poly, T):
        return {(idx, tuple(np.round(np.array(f) + T, 3))) for idx, f in poly}

    neighbor_stat = defaultdict(lambda: defaultdict(int))
    kind_counts = Counter()
    for i in cation_idx:
        Pi = polyhedra[i]
        for j in cation_idx:
            Pj = polyhedra[j]
            for T in TRANS:
                if i == j and not T.any():
                    continue
                k = len(Pi & shifted(Pj, T))
                if k == 0:
                    continue
                kind = {1: "corner", 2: "edge"}.get(k, "face")
                neighbor_stat[i][kind] += 1
                kind_counts[kind] += 1
    corner = kind_counts["corner"] // 2
    edge = kind_counts["edge"] // 2
    face = kind_counts["face"] // 2

    conn_by_center = {}
    for i in cation_idx:
        st = neighbor_stat.get(i, {})
        conn_by_center[i] = {
            "corner": st.get("corner", 0), "edge": st.get("edge", 0),
            "face": st.get("face", 0), "total": sum(st.values()),
        }

    by_element = defaultdict(lambda: {"corner": [], "edge": [], "face": [], "total": [], "cn": []})
    for i in cation_idx:
        c = conn_by_center[i]
        el = s[i].species_string
        for key in ("corner", "edge", "face", "total"):
            by_element[el][key].append(c[key])
        by_element[el]["cn"].append(len(polyhedra[i]))

    def avg(x):
        return round(statistics.mean(x), 2) if x else 0

    conn_summary = {
        el: {
            "n_centers": len(v["total"]), "cn_avg": avg(v["cn"]),
            "corner_avg": avg(v["corner"]), "edge_avg": avg(v["edge"]),
            "face_avg": avg(v["face"]), "neighbors_avg": avg(v["total"]),
        }
        for el, v in by_element.items()
    }

    if anions:
        anion_sites = [st for st in site_info if st["element"] in anions]
        counts = [st["cn"] for st in anion_sites]
        anion_cn_stat = {
            "min": min(counts) if counts else None,
            "max": max(counts) if counts else None,
            "mean": round(statistics.mean(counts), 2) if counts else None,
            "detail": [
                {"element": st["element"], "wyckoff": st["wyckoff"], "n_cations": st["cn"],
                 "cations": dict(Counter(st["neighbor_counts"]))}
                for st in anion_sites
            ],
        }
    else:
        anion_cn_stat = None

    try:
        from pymatgen.analysis.dimensionality import get_dimensionality_cheon
        dim = get_dimensionality_cheon(s)
        dim = str(dim)
    except Exception:
        dim = None

    parts = []
    for el, amt in comp.get_el_amt_dict().items():
        n = round(float(amt), 3)
        ni = int(round(n))
        parts.append(f"{el}{ni}" if abs(n - ni) < 1e-6 and ni > 1 else (f"{el}" if abs(n - ni) < 1e-6 else f"{el}{n}"))
    formula_cell = "".join(parts)

    return {
        "formula_pretty": formula_cell,
        "reduced_formula": reduced,
        "composition_dict": {str(e): comp[e] for e in comp.elements},
        "n_elements": len(comp.elements),
        "nsites": len(s),
        "z": z,
        "space_group_number": sg_num,
        "space_group_symbol": sg_sym,
        "crystal_system": crystal_system,
        "crystal_system_zh": CRYSTAL_SYSTEM_CN.get(crystal_system, crystal_system),
        "point_group": spa.get_point_group_symbol(),
        "lattice": {
            "a": round(lattice.a, 4), "b": round(lattice.b, 4), "c": round(lattice.c, 4),
            "alpha": round(lattice.alpha, 3), "beta": round(lattice.beta, 3),
            "gamma": round(lattice.gamma, 3), "volume": round(s.volume, 3),
        },
        "density": round(density, 3),
        "volume_per_atom": round(s.volume / len(s), 3),
        "anion": anion,
        "anions": anions,
        "anion_label": anion_label,
        "n_inequivalent_sites": len(equiv_groups),
        "sites": site_info,
        "connectivity": {
            "corner_pairs": corner, "edge_pairs": edge, "face_pairs": face,
            "by_element": conn_summary,
            "by_center": {int(i): conn_by_center[i] for i in conn_by_center},
            "anion_coordination": anion_cn_stat,
            "dimensionality": dim,
        },
    }


def primitive_note(a: dict) -> tuple:
    """MP 返回的是原胞；若晶轴夹角不等于 90°，说明不是惯用晶胞（如 F 心立方的菱形设置）。"""
    lat = a["lattice"]
    non90 = any(abs(lat[k] - 90.0) > 0.05 for k in ("alpha", "beta", "gamma"))
    return ("（MP 标准原胞设置，非惯用晶胞）" if non90 else "",
            " (MP standard primitive setting, not the conventional cell)" if non90 else "")


def shell_text(counts: dict, sep: str = "、") -> str:
    return sep.join(f"{k}×{v}" for k, v in sorted(counts.items())) if counts else "-"


def bond_range(st: dict) -> str:
    return f"{st['bond_min']}–{st['bond_max']}" if st["bond_min"] else "-"


# --------------------------------------------------------------- 中文描述
def render_zh(a: dict, doc: dict) -> str:
    lat = a["lattice"]
    cs = a["crystal_system_zh"]
    anions = a["anions"]
    anion_label = a["anion_label"]
    conn = a["connectivity"]
    L = []

    L.append(f"# {a['formula_pretty']}（{doc['material_id']}）结构描述\n")
    L.append("## 1. 基本晶体学信息\n")
    L.append(f"- **化学式**：{a['formula_pretty']}（约化式 {a['reduced_formula']}）")
    L.append(f"- **组成**：" + "、".join(f"{k} {v:.3g}" for k, v in a["composition_dict"].items()))
    L.append(f"- **空间群编号**：No. {a['space_group_number']}，符号 {a['space_group_symbol']}")
    L.append(f"- **晶系 / 点群**：{cs}晶系 / {a['point_group']}")
    L.append(f"- **晶胞参数**：a = {lat['a']} Å，b = {lat['b']} Å，c = {lat['c']} Å，"
             f"α = {lat['alpha']}°，β = {lat['beta']}°，γ = {lat['gamma']}°{primitive_note(a)[0]}")
    L.append(f"- **晶胞体积**：V = {lat['volume']} Å³；单胞原子数 {a['nsites']}；Z = {a['z']}")
    L.append(f"- **理论密度**：{a['density']} g/cm³；每原子体积 {a['volume_per_atom']} Å³")
    if doc.get("energy_above_hull") is not None:
        e = doc["energy_above_hull"]
        L.append(f"- **热力学稳定性**：凸包上方能量 E_hull = {e:.4f} eV/atom"
                 + ("（位于凸包上，热力学稳定）" if e <= 1e-3 else "（亚稳/不稳定）"))
    if doc.get("band_gap") is not None:
        L.append(f"- **带隙**：{doc['band_gap']:.3f} eV")

    L.append("\n## 2. 原子位点与对称性\n")
    L.append("| 元素 | Wyckoff | 多重度 | 分数坐标 | 配位数 CN | 配位壳层 | 键长范围 (Å) | 平均键长 (Å) |")
    L.append("|---|---|---|---|---|---|---|---|")
    for st in a["sites"]:
        fc = ", ".join(f"{x:.3f}" for x in st["frac"])
        L.append(f"| {st['element']} | {st['wyckoff']} | {st['multiplicity']} | {fc} | "
                 f"{st['cn']} | {shell_text(st['neighbor_counts'])} | {bond_range(st)} | {st['bond_mean']} |")

    L.append("\n## 3. 配位关系\n")
    for st in a["sites"]:
        L.append(f"- **{st['element']}（Wyckoff {st['wyckoff']}，{st['multiplicity']} 个等效位点）**："
                 f"配位数 CN = {st['cn']}（Voronoi 加权值 {st['cn_weighted']}），"
                 f"第一配位壳层为 {shell_text(st['neighbor_counts'])}，"
                 f"键长 {bond_range(st)} Å，平均 {st['bond_mean']} Å。")
    if anions and conn["anion_coordination"]:
        ac = conn["anion_coordination"]
        L.append(f"- **阴离子的反向配位**：阴离子（{anion_label}）每个原子同时被 "
                 f"{ac['min']}–{ac['max']} 个阳离子配位（平均 {ac['mean']}），"
                 f"即充当这么多个配位多面体的公共顶点。")
        for st in ac["detail"]:
            L.append(f"  - {st['element']}（Wyckoff {st['wyckoff']}）被 {st['n_cations']} 个阳离子配位："
                     f"{shell_text(st['cations'])}。")

    L.append("\n## 4. 配位多面体\n")
    for st in a["sites"]:
        if st["element"] in anions:
            L.append(f"- **{st['element']}（Wyckoff {st['wyckoff']}）**：作为阴离子，"
                     f"同时属于 {st['cn']} 个阳离子配位多面体的顶点集合"
                     f"（周围阳离子：{'、'.join(sorted(st['neighbor_counts']))}），"
                     f"是这些多面体相互连接的公共顶点。")
            continue
        partner = anion_label if anions else (sorted(st["neighbor_counts"])[0] if st["neighbor_counts"] else "?")
        if st["ideal_polyhedron"]:
            geom_txt = f"几何为{st['poly_zh']}，序参量 {st['op_value']}，接近理想构型"
        elif st["op_value"] is not None:
            geom_txt = (f"几何为{st['poly_zh']}（相对理想构型明显畸变："
                        f"与最接近的{st['closest_zh']}序参量仅 {st['op_value']}）")
        else:
            geom_txt = f"几何按配位数推定为{st['poly_zh']}"
        lig = "配体" if anions else "近邻"
        L.append(f"- **{st['element']} 中心 {st['cn']} 配位多面体（{lig} {partner}）**：{geom_txt}；"
                 f"键长离散度 σ/⟨d⟩ = {st['bond_dispersion']}（键长 {bond_range(st)} Å）。")

    L.append("\n## 5. 多面体连接方式\n")
    if anions:
        L.append(f"- 统计得到：**共顶点 {conn['corner_pairs']} 对、共棱 {conn['edge_pairs']} 对、"
                 f"共面 {conn['face_pairs']} 对**（按两个中心共享的阴离子数 1 / 2 / ≥3 判定）。")
    else:
        L.append(f"- 该结构为金属/共价骨架，未划分阴离子亚晶格；下列统计按两个中心多面体共享的近邻原子数给出"
                 f"（1 = 共顶点、2 = 共棱、≥3 = 共面）：**共顶点 {conn['corner_pairs']} 对、"
                 f"共棱 {conn['edge_pairs']} 对、共面 {conn['face_pairs']} 对**。")
    for el, v in conn["by_element"].items():
        L.append(f"- **{el} 中心多面体**（共 {v['n_centers']} 个，平均 CN = {v['cn_avg']}）："
                 f"每个多面体平均与 {v['neighbors_avg']} 个相邻多面体相连，"
                 f"其中共顶点 {v['corner_avg']}、共棱 {v['edge_avg']}、共面 {v['face_avg']}。")
    if conn["dimensionality"] is not None:
        d = conn["dimensionality"]
        L.append(f"- **化学键连通维度**：{d} — {DIM_CN.get(d, d)}。")

    L.append("\n## 6. 其他结构信息\n")
    L.append(f"- 数据来源：Materials Project，条目 {doc['material_id']}"
             f"（https://next-gen.materialsproject.org/materials/{doc['material_id']}）。")
    L.append(f"- CIF 文件为 MP 标准原胞（{a['nsites']} 个原子）；空间群由 pymatgen 以 "
             f"symprec = 0.1 Å 做对称性分析得到，晶体学不等价位点共 {a['n_inequivalent_sites']} 个。")
    L.append("- 配位数由 CrystalNN（Voronoi 加权）算法给出；多面体几何由局域结构序参量判定"
             "（理想构型对应序参量 = 1，< 0.5 视为明显畸变）；键长为所选邻居周期图像下的实际距离。")
    return "\n".join(L) + "\n"


# --------------------------------------------------------------- 英文描述
def render_en(a: dict, doc: dict) -> str:
    lat = a["lattice"]
    cs = a["crystal_system"]
    anions = a["anions"]
    anion_label = a["anion_label"].replace("、", "/") if a["anion_label"] else None
    conn = a["connectivity"]
    L = []

    L.append(f"# {a['formula_pretty']} ({doc['material_id']}) — Structure Description\n")
    L.append("## 1. Basic Crystallographic Information\n")
    L.append(f"- **Chemical formula**: {a['formula_pretty']} (reduced formula {a['reduced_formula']})")
    L.append(f"- **Composition**: " + ", ".join(f"{k} {v:.3g}" for k, v in a["composition_dict"].items()))
    L.append(f"- **Space group number**: No. {a['space_group_number']}, symbol {a['space_group_symbol']}")
    L.append(f"- **Crystal system / point group**: {cs} / {a['point_group']}")
    L.append(f"- **Lattice parameters**: a = {lat['a']} Å, b = {lat['b']} Å, c = {lat['c']} Å, "
             f"α = {lat['alpha']}°, β = {lat['beta']}°, γ = {lat['gamma']}°{primitive_note(a)[1]}")
    L.append(f"- **Cell volume**: V = {lat['volume']} Å³; {a['nsites']} atoms per unit cell; Z = {a['z']}")
    L.append(f"- **Theoretical density**: {a['density']} g/cm³; volume per atom {a['volume_per_atom']} Å³")
    if doc.get("energy_above_hull") is not None:
        e = doc["energy_above_hull"]
        L.append(f"- **Thermodynamic stability**: energy above hull E_hull = {e:.4f} eV/atom"
                 + (" (on the convex hull, thermodynamically stable)" if e <= 1e-3 else " (metastable/unstable)"))
    if doc.get("band_gap") is not None:
        L.append(f"- **Band gap**: {doc['band_gap']:.3f} eV")

    L.append("\n## 2. Atomic Sites and Symmetry\n")
    L.append("| Element | Wyckoff | Multiplicity | Fractional coordinates | CN | Coordination shell | Bond length range (Å) | Mean bond length (Å) |")
    L.append("|---|---|---|---|---|---|---|---|")
    for st in a["sites"]:
        fc = ", ".join(f"{x:.3f}" for x in st["frac"])
        L.append(f"| {st['element']} | {st['wyckoff']} | {st['multiplicity']} | {fc} | {st['cn']} | "
                 f"{shell_text(st['neighbor_counts'], ', ')} | {bond_range(st)} | {st['bond_mean']} |")

    L.append("\n## 3. Coordination\n")
    for st in a["sites"]:
        L.append(f"- **{st['element']} (Wyckoff {st['wyckoff']}, {st['multiplicity']} equivalent site(s))**: "
                 f"coordination number CN = {st['cn']} (Voronoi-weighted value {st['cn_weighted']}), "
                 f"first coordination shell {shell_text(st['neighbor_counts'], ', ')}, "
                 f"bond lengths {bond_range(st)} Å, mean {st['bond_mean']} Å.")
    if anions and conn["anion_coordination"]:
        ac = conn["anion_coordination"]
        L.append(f"- **Reverse coordination of the anions**: each anion atom ({anion_label}) is bonded to "
                 f"{ac['min']}–{ac['max']} cations (average {ac['mean']}), i.e. it serves as a common "
                 f"vertex of that many coordination polyhedra.")
        for st in ac["detail"]:
            L.append(f"  - {st['element']} (Wyckoff {st['wyckoff']}) is coordinated by {st['n_cations']} "
                     f"cations: {shell_text(st['cations'], ', ')}.")

    L.append("\n## 4. Coordination Polyhedra\n")
    for st in a["sites"]:
        if st["element"] in anions:
            L.append(f"- **{st['element']} (Wyckoff {st['wyckoff']})**: as the anion it belongs to the "
                     f"vertex set of {st['cn']} cation-centred polyhedra "
                     f"(surrounding cations: {', '.join(sorted(st['neighbor_counts']))}); "
                     f"it is the common vertex through which these polyhedra link to each other.")
            continue
        partner = anion_label if anions else (sorted(st["neighbor_counts"])[0] if st["neighbor_counts"] else "?")
        if st["ideal_polyhedron"]:
            geom_txt = (f"geometry {st['poly_en']} with order parameter {st['op_value']}, "
                        f"close to the ideal geometry")
        elif st["op_value"] is not None:
            geom_txt = (f"geometry {st['poly_en']} (strongly distorted: order parameter only "
                        f"{st['op_value']} with respect to the closest reference motif "
                        f"{st['closest_en']})")
        else:
            geom_txt = f"geometry {st['poly_en']} (assigned from the coordination number)"
        lig = "ligands" if anions else "neighbours"
        L.append(f"- **{st['element']}-centred {st['cn']}-coordinate polyhedron ({lig} {partner})**: "
                 f"{geom_txt}; bond-length dispersion σ/⟨d⟩ = {st['bond_dispersion']} "
                 f"(bond lengths {bond_range(st)} Å).")

    L.append("\n## 5. Polyhedral Connectivity\n")
    if anions:
        L.append(f"- Statistics: **{conn['corner_pairs']} corner-sharing, {conn['edge_pairs']} edge-sharing "
                 f"and {conn['face_pairs']} face-sharing pairs** (classified by the number of shared "
                 f"anions: 1 = corner, 2 = edge, ≥3 = face).")
    else:
        L.append(f"- This is a metallic/covalent framework with no anion sublattice; the statistics below "
                 f"count the neighbour atoms shared by two central polyhedra (1 = corner, 2 = edge, "
                 f"≥3 = face): **{conn['corner_pairs']} corner-sharing, {conn['edge_pairs']} edge-sharing "
                 f"and {conn['face_pairs']} face-sharing pairs**.")
    for el, v in conn["by_element"].items():
        L.append(f"- **{el}-centred polyhedra** ({v['n_centers']} centres, average CN = {v['cn_avg']}): each "
                 f"polyhedron links to {v['neighbors_avg']} neighbouring polyhedra on average, of which "
                 f"{v['corner_avg']} by corner-sharing, {v['edge_avg']} by edge-sharing and "
                 f"{v['face_avg']} by face-sharing.")
    if conn["dimensionality"] is not None:
        d = conn["dimensionality"]
        L.append(f"- **Bonding dimensionality**: {d} — {DIM_EN.get(d, d)}.")

    L.append("\n## 6. Additional Structural Information\n")
    L.append(f"- Data source: Materials Project, entry {doc['material_id']} "
             f"(https://next-gen.materialsproject.org/materials/{doc['material_id']}).")
    L.append(f"- The CIF file is the MP standard primitive cell ({a['nsites']} atoms); the space group was "
             f"determined with pymatgen using symprec = 0.1 Å, giving {a['n_inequivalent_sites']} "
             f"crystallographically inequivalent site(s).")
    L.append("- Coordination numbers come from the CrystalNN (Voronoi-weighted) algorithm; polyhedron "
             "geometry is assigned from local structure order parameters (order parameter = 1 for the "
             "ideal geometry, < 0.5 means strong distortion); bond lengths are the real distances to the "
             "selected periodic images of the neighbours.")
    return "\n".join(L) + "\n"


# -------------------------------------------------------------------- 主流程
def main():
    os.makedirs(STRUCT_DIR, exist_ok=True)
    os.makedirs(DESC_DIR, exist_ok=True)
    random.seed(SEED)

    pool = json.load(open(POOL, encoding="utf-8"))
    pool = [d for d in pool if d["nsites"] and 2 <= d["nsites"] <= MAX_NSITES]
    pool.sort(key=lambda d: (d["nsites"], d["nelements"], d["material_id"]))
    n = len(pool)
    strata = [[] for _ in range(N_BATCH)]
    for i, d in enumerate(pool):
        strata[min(N_BATCH - 1, i * N_BATCH // n)].append(d)
    print("候选池:", n, "各档规模:", [len(x) for x in strata])

    picks = [random.sample(st, PER_BATCH + 3) for st in strata]
    all_ids = [d["material_id"] for p in picks for d in p]

    with MPRester(KEY) as mpr:
        docs = mpr.materials.summary.search(
            material_ids=all_ids,
            fields=["material_id", "formula_pretty", "structure", "symmetry", "nsites", "nelements",
                    "density", "volume", "energy_above_hull", "band_gap"],
        )
    by_id = {str(d.material_id): d for d in docs}
    print("取回结构:", len(by_id))

    manifest = {"seed": SEED, "max_nsites": MAX_NSITES, "batches": []}
    for b_idx, pick in enumerate(picks, start=1):
        got = [by_id[d["material_id"]] for d in pick if d["material_id"] in by_id]
        got.sort(key=lambda d: (d.nsites, d.nelements))
        got = got[:PER_BATCH]
        batch = {"batch": b_idx, "structures": []}
        for d in got:
            mid = str(d.material_id)
            s = d.structure
            base = f"batch{b_idx}_{mid}_{sanitize(d.formula_pretty)}"
            s.to(filename=os.path.join(STRUCT_DIR, base + ".cif"), fmt="cif")

            try:
                a = analyze_structure(s)
            except Exception as e:
                print(f"  !! 分析失败 {mid}: {type(e).__name__}: {e}")
                continue

            doc = {"material_id": mid,
                   "energy_above_hull": getattr(d, "energy_above_hull", None),
                   "band_gap": getattr(d, "band_gap", None)}
            with open(os.path.join(DESC_DIR, base + "_zh.md"), "w", encoding="utf-8") as f:
                f.write(render_zh(a, doc))
            with open(os.path.join(DESC_DIR, base + "_en.md"), "w", encoding="utf-8") as f:
                f.write(render_en(a, doc))

            batch["structures"].append({
                "material_id": mid, "formula": d.formula_pretty, "nsites": len(s),
                "nelements": d.nelements,
                "space_group_number": a["space_group_number"],
                "space_group_symbol": a["space_group_symbol"],
                "cif": base + ".cif",
                "desc_zh": base + "_zh.md", "desc_en": base + "_en.md",
            })
            print(f"  batch{b_idx} {mid} {d.formula_pretty:20s} nsites={len(s):3d} "
                  f"SG={a['space_group_number']}")
        manifest["batches"].append(batch)

    with open(os.path.join(BASE, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    lines = [
        "# MP 随机结构数据集（10 个，2 个复杂度批次）\n",
        "## 数据来源与抽样方式\n",
        f"- 数据源：Materials Project 非弃用条目，过滤 `2 ≤ nsites ≤ {MAX_NSITES}` 后候选池 {n} 条。",
        f"- **随机抽样**：候选池按复杂度排序后均分为 {N_BATCH} 档（每档约 {n // N_BATCH} 条），"
        f"每档内部随机抽取 {PER_BATCH} 个（随机种子 SEED = {SEED}，可复现）。",
        "- **复杂度指标**：晶胞原子数 nsites 为主、元素种类数 nelements 为辅；批次 1 → 2 复杂度递增。\n",
        "## 目录结构\n",
        "```\n",
        "mp10_2batch/\n",
        "├── structures/     10 个 CIF 结构文件\n",
        "├── descriptions/   每个结构两份描述：*_zh.md（中文）、*_en.md（英文）\n",
        "├── manifest.json   批次与条目清单\n",
        "├── build_dataset_10.py 抽样 + 分析 + 描述生成脚本\n",
        "└── fetch_pool.py   候选池抓取脚本\n",
        "```\n",
        "## 批次概览\n",
    ]
    for b in manifest["batches"]:
        ns = [s["nsites"] for s in b["structures"]]
        items = "；".join(
            f"{s['formula']}（{s['material_id']}，{s['nsites']} 原子，SG {s['space_group_number']}）"
            for s in b["structures"])
        lines.append(f"- **批次 {b['batch']}**（{min(ns)}–{max(ns)} 原子）：{items}")
    lines += [
        "\n## 描述内容\n",
        "- 必须项：化学式（单胞式与约化式）、空间群编号 No. X 与符号、晶系与点群、"
        "配位关系（CN、壳层组成、键长、阴离子反向配位）、配位多面体（几何类型、序参量、畸变度）、"
        "多面体连接方式（共顶点/共棱/共面统计、各元素中心连接数、键连通维度）。",
        "- 其他项：晶胞参数、密度、每原子体积、凸包上方能量、带隙、Wyckoff 位置与多重度、数据来源。\n",
        "## 算法口径\n",
        "- 配位数：CrystalNN（Voronoi 加权）第一配位壳层。",
        "- 多面体几何：pymatgen 局域结构序参量（理想构型 = 1，< 0.5 视为明显畸变）。",
        "- 阴离子判定：电负性最高且为非金属/半金属的元素，并纳入电负性与之接近（ΔX ≤ 0.25）的"
        "其他非金属/半金属（如 Se/S 混合阴离子）；判不出阴离子时按金属/共价骨架统计全部近邻。",
        "- 连接方式：统计两个中心多面体共享的阴离子数，1 = 共顶点、2 = 共棱、≥3 = 共面；"
        "中心原子取 ±1 个晶胞的周期图像，保证小原胞也能统计到跨胞连接。",
        "- 键长：取所选邻居周期图像的笛卡尔距离（不做最小镜像折叠）。",
        "- 连通维度：pymatgen `get_dimensionality_cheon`。",
    ]
    with open(os.path.join(BASE, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(x.rstrip("\n") for x in lines) + "\n")
    print("完成：", STRUCT_DIR, DESC_DIR)


if __name__ == "__main__":
    main()
