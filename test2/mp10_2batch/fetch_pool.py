"""抓取 Materials Project 候选池：单胞原子数 2 ~ 20 的非弃用条目。"""
import json
import os

from mp_api.client import MPRester

KEY = __import__("os").environ["MP_API_KEY"]
BASE = os.path.dirname(os.path.abspath(__file__))
POOL = os.path.join(BASE, "_pool.json")
MAX_NSITES = 20

with MPRester(KEY) as mpr:
    docs = mpr.materials.summary.search(
        num_sites=(2, MAX_NSITES),
        fields=["material_id", "formula_pretty", "nsites", "nelements", "symmetry",
                "energy_above_hull", "band_gap", "density", "volume"],
    )

pool = []
for d in docs:
    sg = getattr(d, "symmetry", None)
    pool.append({
        "material_id": str(d.material_id),
        "formula_pretty": d.formula_pretty,
        "nsites": d.nsites,
        "nelements": d.nelements,
        "sg_number": sg.number if sg else None,
        "sg_symbol": sg.symbol if sg else None,
        "crystal_system": str(sg.crystal_system) if sg else None,
        "energy_above_hull": d.energy_above_hull,
        "band_gap": d.band_gap,
    })

with open(POOL, "w", encoding="utf-8") as f:
    json.dump(pool, f, ensure_ascii=False)
print("已保存:", len(pool), "条 ->", POOL)
