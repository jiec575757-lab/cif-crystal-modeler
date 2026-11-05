"""从 Materials Project 抓取全部条目的轻量字段，作为随机采样候选池。"""
import json
import time

from mp_api.client import MPRester

KEY = __import__("os").environ["MP_API_KEY"]
OUT = "/home/zcy/Documents/ChatGPT/cif生成/test2/_pool.json"

FIELDS = ["material_id", "formula_pretty", "nsites", "nelements", "energy_above_hull"]

t0 = time.time()
pool = []
with MPRester(KEY) as mpr:
    # 逐块拉取，避免一次性请求过大
    for chunk in mpr.materials.summary.search(
        deprecated=False,
        fields=FIELDS,
        chunk_size=1000,
        num_chunks=200,
    ):
        pool.append(chunk)
    # chunk_size=1000 时每块是列表；若返回单文档则包装
docs = []
for c in pool:
    if isinstance(c, list):
        docs.extend(c)
    else:
        docs.append(c)

data = [
    {
        "material_id": str(d.material_id),
        "formula_pretty": d.formula_pretty,
        "nsites": d.nsites,
        "nelements": d.nelements,
        "e_above_hull": d.energy_above_hull,
    }
    for d in docs
]

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False)

print(f"total docs: {len(data)}  time: {time.time()-t0:.1f}s")
ns = sorted(x["nsites"] for x in data)
print("nsites 分布:", ns[0], ns[len(ns)//4], ns[len(ns)//2], ns[3*len(ns)//4], ns[-1])
