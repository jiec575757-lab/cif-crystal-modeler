"""从 Materials Project 随机抽取 25 个结构，按复杂度分 5 批下载 CIF 并生成中文描述。

复杂度指标：晶胞原子数 nsites（主）、元素种类数 nelements（辅）。
批次 1 → 5 复杂度依次递增。
"""
import json
import math
import os
import random
import itertools
import statistics
import warnings
from collections import Counter, defaultdict

import numpy as np

warnings.filterwarnings("ignore")

# 用于连接性统计的周期平移集合（±1 个晶胞）
TRANS = [np.array(t, dtype=float) for t in itertools.product((-1, 0, 1), repeat=3)]

from mp_api.client import MPRester
from pymatgen.core import Element, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pymatgen.analysis.local_env import CrystalNN

KEY = __import__("os").environ["MP_API_KEY"]
BASE = "/home/zcy/Documents/ChatGPT/cif生成/test2"
POOL = os.path.join(BASE, "_pool.json")
STRUCT_DIR = os.path.join(BASE, "structures")
DESC_DIR = os.path.join(BASE, "descriptions")
SEED = 20261013
MAX_NSITES = 100          # 控制单胞规模，保证配位/多面体分析可算
PER_BATCH = 5
N_BATCH = 5

random.seed(SEED)

# ---------------------------------------------------------------- 配位几何名称
GEOM_CN = {
    "L-shaped": "L 形",
    "water-like": "V 形（水分子型）",
    "bent 120 degrees": "弯曲形（~120°）",
    "bent 150 degrees": "弯曲形（~150°）",
    "linear": "直线形",
    "trigonal planar": "平面三角形",
    "trigonal non-coplanar": "非共面三角形",
    "T-shaped": "T 形",
    "square co-planar": "平面四方形",
    "tetrahedral": "四面体",
    "rectangular see-saw-like": "矩形跷跷板形",
    "see-saw-like": "跷跷板形",
    "trigonal pyramidal": "三角锥形",
    "pentagonal planar": "平面五边形",
    "square pyramidal": "四方锥形",
    "trigonal bipyramidal": "三角双锥形",
    "hexagonal planar": "平面六边形",
    "octahedral": "八面体",
    "pentagonal pyramidal": "五角锥形",
    "hexagonal pyramidal": "六方锥形",
    "pentagonal bipyramidal": "五角双锥形",
    "body-centered cubic": "立方体（体心立方型配位）",
    "hexagonal bipyramidal": "六方双锥形",
    "cuboctahedral": "立方八面体",
}
CN_FALLBACK = {
    2: "直线形/角形", 3: "三角形", 4: "四面体（或平面四方形）",
    5: "三角双锥/四方锥", 6: "八面体/三棱柱", 7: "五角双锥/单帽三棱柱",
    8: "立方体/四方反棱柱", 9: "三帽三棱柱", 10: "双帽四方反棱柱",
    11: "畸变二十面体", 12: "二十面体/立方八面体",
}
CRYSTAL_SYSTEM_CN = {
    "cubic": "立方", "hexagonal": "六方", "trigonal": "三方", "tetragonal": "四方",
    "orthorhomic": "正交", "orthorhombic": "正交", "monoclinic": "单斜", "triclinic": "三斜",
}


def sanitize(name: str) -> str:
    keep = []
    for ch in name:
        if ch.isalnum() or ch in "-_().":
            keep.append(ch)
        elif ch in " /":
            keep.append("_")
    return "".join(keep).strip("_")


def pick_anion(structure: Structure):
    """按电负性判定阴离子物种；金属间化合物等返回 None。"""
    syms = [el.symbol for el in structure.composition.elements]
    if len(syms) < 2:
        return None
    xs = {s: Element(s).X for s in syms}
    top = max(xs, key=lambda s: xs[s])
    # 只有电负性最高且为非金属/半金属时才当作阴离子；否则按金属间化合物骨架处理
    if xs[top] >= 2.0 and not Element(top).is_metal:
        return top
    return None


def geom_label(cn: int, op: dict):
    """给出配位多面体名称、置信度与畸变判断。"""
    if op:
        best = max(op.items(), key=lambda kv: kv[1])
        name = GEOM_CN.get(best[0], best[0])
        confident = best[1] >= 0.5
        return name, best[1], confident
    return CN_FALLBACK.get(cn, f"{cn} 配位"), None, False


def analyze_structure(structure: Structure):
    s = structure
    spa = SpacegroupAnalyzer(s, symprec=0.1, angle_tolerance=5.0)
    sg_num = spa.get_space_group_number()
    sg_sym = spa.get_space_group_symbol()
    crystal_system = spa.get_crystal_system()

    try:
        ds = spa.get_symmetry_dataset()
        wyckoffs = list(ds.wyckoffs)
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
    volume = s.volume
    density = float(comp.weight) / (volume * 0.602214)  # g/cm^3

    anion = pick_anion(s)

    # 近邻分析：优先使用带氧化态的副本（半径更准），失败则退回原结构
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

    def nn_key(entry):
        """用未折叠的分数坐标标识邻居原子：CrystalNN 返回的 frac_coords 已含周期平移，
        因此同一物理原子对不同中心给出同一个键，而不同周期图像给出不同的键。"""
        site_index = int(entry["site_index"])
        frac = np.round(np.array(entry["site"].frac_coords, dtype=float), 3)
        return (site_index, tuple(frac))

    def el_of(entry):
        return s[int(entry["site_index"])].species_string

    def is_anion_entry(entry):
        return anion is None or el_of(entry) == anion

    # ---- 不等价位点的配位环境
    site_info = []
    for g_i, group in enumerate(equiv_groups):
        i = group[0]
        el = s[i].species_string
        nns = nn_all[i]
        shell = [n for n in nns if is_anion_entry(n)] if anion else list(nns)
        if anion and not shell:
            shell = list(nns)
        dists = [float(s[i].distance(n["site"])) for n in shell]
        try:
            op = cnn.get_local_order_parameters(target, i)
        except Exception:
            op = {}
        cn = len(shell)
        name, opval, confident = geom_label(cn, op)
        disp = (statistics.pstdev(dists) / statistics.mean(dists)) if len(dists) > 1 else 0.0
        site_info.append({
            "group": g_i,
            "element": el,
            "multiplicity": len(group),
            "wyckoff": wyckoffs[i] if wyckoffs and i < len(wyckoffs) else "-",
            "frac": [round(float(x), 4) for x in s[i].frac_coords],
            "cn": cn,
            "cn_weighted": round(sum(float(n["weight"]) for n in shell), 2),
            "neighbors": [el_of(n) for n in shell],
            "bond_min": round(min(dists), 3) if dists else None,
            "bond_max": round(max(dists), 3) if dists else None,
            "bond_mean": round(statistics.mean(dists), 3) if dists else None,
            "polyhedron": name,
            "op_value": None if opval is None else round(float(opval), 3),
            "ideal_polyhedron": bool(confident),
            "bond_dispersion": round(disp, 4),
        })

    # ---- 多面体与连接方式
    # 多面体顶点用「未折叠的绝对分数坐标」标识（CrystalNN 返回的 frac_coords 已含周期平移），
    # 并对阳离子取 ±1 个晶胞的周期图像，保证小原胞也能统计到完整的跨胞连接。
    polyhedra = {}
    cation_idx = [i for i in range(len(s)) if anion is None or s[i].species_string != anion]
    for i in cation_idx:
        shell = [n for n in nn_all[i] if is_anion_entry(n)]
        if anion and not shell:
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
    # 每对连接被统计两次（(i,j,T) 与 (j,i,-T)），故除以 2
    corner = kind_counts["corner"] // 2
    edge = kind_counts["edge"] // 2
    face = kind_counts["face"] // 2

    conn_per_center = {}
    for i in cation_idx:
        st = neighbor_stat.get(i, {})
        conn_per_center[i] = {
            "corner": st.get("corner", 0),
            "edge": st.get("edge", 0),
            "face": st.get("face", 0),
            "total": sum(st.values()),
        }

    # 按元素汇总多面体连接情况
    conn_by_element = defaultdict(lambda: {"corner": [], "edge": [], "face": [], "total": [], "cn": []})
    for i in cation_idx:
        c = conn_per_center[i]
        el = s[i].species_string
        for key in ("corner", "edge", "face", "total"):
            conn_by_element[el][key].append(c[key])
        conn_by_element[el]["cn"].append(len(polyhedra[i]))

    conn_summary = {}
    for el, v in conn_by_element.items():
        def avg(x):
            return round(statistics.mean(x), 2) if x else 0
        conn_summary[el] = {
            "n_centers": len(v["total"]),
            "cn_avg": avg(v["cn"]),
            "corner_avg": avg(v["corner"]),
            "edge_avg": avg(v["edge"]),
            "face_avg": avg(v["face"]),
            "neighbors_avg": avg(v["total"]),
        }

    # 阴离子被几个阳离子配位（直接取阴离子位点自身的第一配位壳层，按不等价位点统计）
    if anion:
        anion_sites = [st for st in site_info if st["element"] == anion]
        counts = [st["cn"] for st in anion_sites]
        anion_cn_stat = {
            "min": min(counts) if counts else None,
            "max": max(counts) if counts else None,
            "mean": round(statistics.mean(counts), 2) if counts else None,
            "detail": [
                {"wyckoff": st["wyckoff"], "n_cations": st["cn"],
                 "cations": dict(Counter(st["neighbors"]))}
                for st in anion_sites
            ],
        }
    else:
        anion_cn_stat = None

    # 连通性维度（是否形成连续的配位网络）
    try:
        from pymatgen.analysis.dimensionality import get_dimensionality_cheon
        dim = get_dimensionality_cheon(s)
    except Exception:
        dim = None

    # 单胞化学式（去掉 "Sb1" 这类多余的 1）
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
        "point_group": spa.get_point_group_symbol(),
        "lattice": {
            "a": round(lattice.a, 4), "b": round(lattice.b, 4), "c": round(lattice.c, 4),
            "alpha": round(lattice.alpha, 3), "beta": round(lattice.beta, 3),
            "gamma": round(lattice.gamma, 3), "volume": round(volume, 3),
        },
        "density": round(density, 3),
        "volume_per_atom": round(volume / len(s), 3),
        "anion": anion,
        "n_inequivalent_sites": len(equiv_groups),
        "sites": site_info,
        "connectivity": {
            "corner_pairs": corner, "edge_pairs": edge, "face_pairs": face,
            "by_element": conn_summary,
            "anion_coordination": anion_cn_stat,
            "dimensionality": dim,
        },
    }


# ------------------------------------------------------------ 描述文本生成
def render_simple(a: dict, doc: dict) -> str:
    lat = a["lattice"]
    cs = CRYSTAL_SYSTEM_CN.get(a["crystal_system"], a["crystal_system"])
    poly_list = []
    seen = set()
    for st in a["sites"]:
        key = (st["element"], st["polyhedron"])
        if key in seen:
            continue
        seen.add(key)
        if a["anion"] and st["element"] == a["anion"]:
            continue
        poly_list.append(f"{st['element']} 为 {st['cn']} 配位{st['polyhedron']}")
    coord_txt = "；".join(poly_list[:6]) if poly_list else "（未检出阳离子配位多面体）"

    conn = a["connectivity"]["by_element"]
    conn_txt = "；".join(
        f"{el} 多面体平均与 {v['neighbors_avg']} 个相邻多面体相连"
        f"（共顶点 {v['corner_avg']}、共棱 {v['edge_avg']}、共面 {v['face_avg']}）"
        for el, v in list(conn.items())[:4]
    ) or "（多面体间无明显共用阴离子）"

    return f"""# {a['formula_pretty']}（{doc['material_id']}）— 简单描述

- **化学式**：{a['formula_pretty']}（约化式 {a['reduced_formula']}），单胞含 {a['nsites']} 个原子、{a['n_elements']} 种元素，Z = {a['z']}
- **空间群编号**：No. {a['space_group_number']}（{a['space_group_symbol']}），{cs}晶系，点群 {a['point_group']}
- **晶胞参数**：a = {lat['a']} Å，b = {lat['b']} Å，c = {lat['c']} Å，α = {lat['alpha']}°，β = {lat['beta']}°，γ = {lat['gamma']}°，V = {lat['volume']} Å³
- **密度**：{a['density']} g/cm³（每原子体积 {a['volume_per_atom']} Å³）

**结构概述**：该化合物属于{cs}晶系、空间群 No. {a['space_group_number']}，晶体学上共有 {a['n_inequivalent_sites']} 个不等价位点。
骨架由 {coord_txt} 构成。

**配位与连接**：{conn_txt}。
"""


def render_detailed(a: dict, doc: dict) -> str:
    lat = a["lattice"]
    cs = CRYSTAL_SYSTEM_CN.get(a["crystal_system"], a["crystal_system"])
    anion = a["anion"]
    conn = a["connectivity"]

    lines = []
    lines.append(f"# {a['formula_pretty']}（{doc['material_id']}）— 详细描述\n")

    lines.append("## 1. 基本晶体学信息\n")
    lines.append(f"- **化学式**：{a['formula_pretty']}（约化式 {a['reduced_formula']}）")
    lines.append(f"- **组成**：" + "、".join(f"{k} {v:.3g}" for k, v in a["composition_dict"].items()))
    lines.append(f"- **空间群编号**：No. {a['space_group_number']}，符号 {a['space_group_symbol']}")
    lines.append(f"- **晶系 / 点群**：{cs}晶系 / {a['point_group']}")
    lines.append(f"- **晶胞参数**：a = {lat['a']} Å，b = {lat['b']} Å，c = {lat['c']} Å，"
                 f"α = {lat['alpha']}°，β = {lat['beta']}°，γ = {lat['gamma']}°")
    lines.append(f"- **晶胞体积**：V = {lat['volume']} Å³；单胞原子数 {a['nsites']}；Z = {a['z']}")
    lines.append(f"- **理论密度**：{a['density']} g/cm³；每原子体积 {a['volume_per_atom']} Å³")
    if doc.get("energy_above_hull") is not None:
        lines.append(f"- **热力学稳定性**：凸包上方能量 E_hull = {doc['energy_above_hull']:.4f} eV/atom"
                     + ("（位于凸包上，热力学稳定）" if doc["energy_above_hull"] <= 1e-3 else "（亚稳/不稳定）"))
    if doc.get("band_gap") is not None:
        lines.append(f"- **带隙**：{doc['band_gap']:.3f} eV")

    lines.append("\n## 2. 原子位点与对称性\n")
    lines.append("| 元素 | Wyckoff | 多重度 | 分数坐标 | 配位数 CN | 配位壳层 | 键长范围 (Å) | 平均键长 (Å) |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for st in a["sites"]:
        fc = ", ".join(f"{x:.3f}" for x in st["frac"])
        shell = "、".join(f"{k}×{v}" for k, v in sorted(Counter(st["neighbors"]).items())) \
            if st["neighbors"] else "-"
        rng = f"{st['bond_min']}–{st['bond_max']}" if st["bond_min"] else "-"
        lines.append(f"| {st['element']} | {st['wyckoff']} | {st['multiplicity']} | ({fc}) | "
                     f"{st['cn']}（加权 {st['cn_weighted']}） | {shell} | {rng} | {st['bond_mean']} |")
    lines.append(f"\n共 {a['n_inequivalent_sites']} 个晶体学不等价位点"
                 + (f"；阴离子物种判定为 {anion}。" if anion else "；未检出明确阴离子物种（按金属/共价骨架处理）。"))

    lines.append("\n## 3. 配位关系\n")
    for st in a["sites"]:
        shell_cnt = {}
        for nb in st["neighbors"]:
            shell_cnt[nb] = shell_cnt.get(nb, 0) + 1
        shell_txt = "、".join(f"{k}×{v}" for k, v in sorted(shell_cnt.items())) or "-"
        tag = "阴离子" if (anion and st["element"] == anion) else "阳离子/骨架原子"
        lines.append(f"- **{st['element']}（Wyckoff {st['wyckoff']}，{tag}）**："
                     f"配位数 CN = {st['cn']}（加权 CN = {st['cn_weighted']}），"
                     f"第一配位壳层为 {shell_txt}；"
                     f"键长 {st['bond_min']}–{st['bond_max']} Å，平均 {st['bond_mean']} Å。")
    if anion and conn["anion_coordination"]:
        ac = conn["anion_coordination"]
        lines.append(f"- **阴离子 {anion} 的反向配位**：{len(ac['detail'])} 个不等价 {anion} 位点"
                     f"平均被 {ac['mean']} 个阳离子配位（范围 {ac['min']}–{ac['max']}），"
                     f"即每个 {anion} 同时充当 {ac['min']}–{ac['max']} 个配位多面体的公共顶点。")
        for st in ac["detail"]:
            cat = "、".join(f"{k}×{v}" for k, v in sorted(st["cations"].items()))
            lines.append(f"  - {anion}（Wyckoff {st['wyckoff']}）被 {st['n_cations']} 个阳离子配位：{cat}。")

    lines.append("\n## 4. 配位多面体\n")
    for st in a["sites"]:
        if anion and st["element"] == anion:
            lines.append(f"- **{st['element']}（Wyckoff {st['wyckoff']}）**：作为阴离子，"
                         f"同时属于 {st['cn']} 个阳离子配位多面体的顶点集合"
                         f"（周围阳离子：{'、'.join(sorted(set(st['neighbors'])))}），"
                         f"是这些多面体相互连接的公共顶点。")
            continue
        ideal = "接近理想" if st["ideal_polyhedron"] else "存在明显畸变"
        opv = f"，序参量 {st['op_value']}" if st["op_value"] is not None else ""
        lines.append(f"- **{st['element']}–{anion if anion else st['neighbors'][0] if st['neighbors'] else '?'} "
                     f"{st['cn']} 配位多面体**：几何为 {st['polyhedron']}{opv}，{ideal}；"
                     f"键长离散度 σ/⟨d⟩ = {st['bond_dispersion']}"
                     f"（键长 {st['bond_min']}–{st['bond_max']} Å）。")

    lines.append("\n## 5. 多面体连接方式\n")
    lines.append(f"- 统计得到：**共顶点 {conn['corner_pairs']} 对、共棱 {conn['edge_pairs']} 对、"
                 f"共面 {conn['face_pairs']} 对**（按共享阴离子数 1/2/≥3 判定）。")
    for el, v in conn["by_element"].items():
        lines.append(f"- **{el} 中心多面体**（共 {v['n_centers']} 个，平均 CN = {v['cn_avg']}）："
                     f"每个多面体平均与 {v['neighbors_avg']} 个相邻多面体相连，"
                     f"其中共顶点 {v['corner_avg']}、共棱 {v['edge_avg']}、共面 {v['face_avg']}。")
    if conn["dimensionality"] is not None:
        dim_raw = str(conn["dimensionality"])
        dim_txt = {
            "0D": "零维（孤立团簇/分子）", "1D": "一维（链状）", "2D": "二维（层状）",
            "3D": "三维（网络骨架）", "intercalated ion": "三维骨架 + 可迁移离子（类嵌入/离子导体骨架）",
        }.get(dim_raw, dim_raw)
        lines.append(f"- **化学键连通维度**：{dim_raw} — {dim_txt}。")

    lines.append("\n## 6. 其他结构信息\n")
    lines.append(f"- 数据来源：Materials Project，条目 {doc['material_id']}"
                 f"（https://next-gen.materialsproject.org/materials/{doc['material_id']}）。")
    lines.append(f"- CIF 文件对应 MP 标准原胞（{a['nsites']} 个原子），空间群由 pymatgen "
                 f"以 symprec = 0.1 Å 对称性分析给出。")
    lines.append(f"- 配位数由 CrystalNN（Voronoi 加权）算法给出；多面体几何由局域结构序参量判定，"
                 f"理想构型对应序参量 = 1。")

    return "\n".join(lines) + "\n"


# -------------------------------------------------------------------- 主流程
def main():
    os.makedirs(STRUCT_DIR, exist_ok=True)
    os.makedirs(DESC_DIR, exist_ok=True)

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
            fields=["material_id", "formula_pretty", "structure", "symmetry", "nsites",
                    "nelements", "density", "volume", "energy_above_hull", "band_gap"],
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
            safe_f = sanitize(d.formula_pretty)
            base = f"batch{b_idx}_{mid}_{safe_f}"
            cif_path = os.path.join(STRUCT_DIR, base + ".cif")
            s.to(filename=cif_path, fmt="cif")

            try:
                a = analyze_structure(s)
            except Exception as e:
                print(f"  !! 分析失败 {mid}: {type(e).__name__}: {e}")
                a = {
                    "formula_pretty": d.formula_pretty, "reduced_formula": s.composition.reduced_formula,
                    "composition_dict": {str(e_): s.composition[e_] for e_ in s.composition.elements},
                    "n_elements": d.nelements, "nsites": len(s), "z": None,
                    "space_group_number": d.symmetry.number, "space_group_symbol": d.symmetry.symbol,
                    "crystal_system": d.symmetry.crystal_system, "point_group": "-",
                    "lattice": {"a": s.lattice.a, "b": s.lattice.b, "c": s.lattice.c,
                                "alpha": s.lattice.alpha, "beta": s.lattice.beta,
                                "gamma": s.lattice.gamma, "volume": s.volume},
                    "density": d.density, "volume_per_atom": s.volume / len(s),
                    "anion": None, "n_inequivalent_sites": None, "sites": [],
                    "connectivity": {"corner_pairs": 0, "edge_pairs": 0, "face_pairs": 0,
                                     "by_element": {}, "anion_coordination": None,
                                     "dimensionality": None},
                }
            doc = {
                "material_id": mid,
                "energy_above_hull": getattr(d, "energy_above_hull", None),
                "band_gap": getattr(d, "band_gap", None),
            }

            simple = render_simple(a, doc)
            detailed = render_detailed(a, doc)
            with open(os.path.join(DESC_DIR, base + "_simple.md"), "w", encoding="utf-8") as f:
                f.write(simple)
            with open(os.path.join(DESC_DIR, base + "_detailed.md"), "w", encoding="utf-8") as f:
                f.write(detailed)

            batch["structures"].append({
                "material_id": mid, "formula": d.formula_pretty, "nsites": len(s),
                "nelements": d.nelements, "space_group_number": a["space_group_number"],
                "space_group_symbol": a["space_group_symbol"], "cif": base + ".cif",
            })
            print(f"  batch{b_idx} {mid} {d.formula_pretty:20s} nsites={len(s):3d} "
                  f"SG={a['space_group_number']}")
        manifest["batches"].append(batch)

    with open(os.path.join(BASE, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # 汇总用的 README
    lines = [
        "# MP 随机结构数据集（25 个，5 个复杂度批次）\n",
        "## 数据来源与抽样方式\n",
        f"- 数据源：Materials Project（非弃用条目共 154,377 条），过滤 `2 ≤ nsites ≤ {MAX_NSITES}` 后得到候选池 {n} 条。",
        "- **随机抽样**：候选池按复杂度排序后均分为 5 档（每档约 "
        f"{n // N_BATCH} 条），每档内部随机抽取 {PER_BATCH} 个（随机种子 SEED = {SEED}，可复现）。",
        "- **复杂度指标**：晶胞原子数 nsites 为主、元素种类数 nelements 为辅；批次 1 → 5 复杂度递增。\n",
        "## 目录结构\n",
        "```",
        "test2/",
        "├── structures/     25 个 CIF 结构文件",
        "├── descriptions/   每个结构两个描述：*_simple.md（简单）、*_detailed.md（详细）",
        "├── manifest.json   批次与条目清单",
        "├── build_dataset.py 生成脚本",
        "└── fetch_pool.py    候选池抓取脚本",
        "```\n",
        "文件命名：`batch{批次}_{mp-id}_{化学式}.cif` / `.md`\n",
        "## 批次概览\n",
        "| 批次 | 复杂度（单胞原子数） | 结构 |",
        "|---|---|---|",
    ]
    for b in manifest["batches"]:
        ns = [x["nsites"] for x in b["structures"]]
        items = "；".join(f"{x['formula']}（{x['material_id']}，{x['nsites']} 原子，SG {x['space_group_number']}）"
                         for x in b["structures"])
        lines.append(f"| {b['batch']} | {min(ns)}–{max(ns)} 原子 | {items} |")
    lines += [
        "\n## 描述内容说明\n",
        "- **必须项**：化学式（单胞式 + 约化式）、空间群编号（No. X）与符号、晶系、点群。",
        "- **简单描述**：化学式、空间群、晶胞参数、密度，加一句结构概述与配位/连接概述。",
        "- **详细描述**：①基本晶体学信息 ②原子位点与对称性（Wyckoff、多重度、配位壳层、键长）"
        " ③配位关系（CN、壳层组成、阴离子的反向配位） ④配位多面体（几何类型、序参量、畸变度）"
        " ⑤多面体连接方式（共顶点/共棱/共面统计、每种中心的连接数、键连通维度） ⑥其他信息。\n",
        "## 算法口径\n",
        "- 配位数：CrystalNN（Voronoi 加权）算法，第一配位壳层。",
        "- 多面体几何：pymatgen 局域结构序参量（理想构型 = 1，< 0.5 视为明显畸变）。",
        "- 阴离子判定：电负性最高且为非金属/半金属的元素；其余按金属/共价骨架处理。",
        "- 连接方式：统计两个中心多面体共享的阴离子数，1 = 共顶点、2 = 共棱、≥3 = 共面；"
        "并对中心原子取 ±1 个晶胞的周期图像，保证小原胞也能统计到跨胞连接。",
        "- 连通维度：pymatgen `get_dimensionality_cheon`。",
    ]
    with open(os.path.join(BASE, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("完成，输出目录:", BASE)


if __name__ == "__main__":
    main()
