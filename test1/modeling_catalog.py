"""Shared structure and local geometry choices for the GUI and text reader."""
from functools import lru_cache
import itertools

# Only these supported shapes have exclusively triangular faces. Counting
# three shared vertices alone cannot identify a face of a prism or a cube.
TRIANGULAR_FACE_SHAPES = frozenset({
    'tetrahedron', 'octahedron', 'trigonal_bipyramid',
    'pentagonal_bipyramid', 'icosahedron',
})

# Coordination geometry includes planar environments; not every choice is a
# three-dimensional polyhedron. Low CN is handled separately in the wizard.
GEOMETRIES = {
    "linear": ("线形", 2, ["linear", "线性", "直线形"]),
    "bent": ("折线形", 2, ["bent", "angular", "弯曲形", "V形"]),
    "trigonal_planar": ("平面三角形", 3, ["trigonal planar", "三角平面"]),
    "trigonal_pyramid": ("三角锥形", 3, ["trigonal pyramidal", "三角锥"]),
    "tetrahedron": ("四面体", 4, ["tetrahedron", "tetrahedra", "tetrahedral"]),
    "square_planar": ("平面正方形", 4, ["square planar", "square-planar", "平面四配位", "平面四方形"]),
    "rectangular_seesaw": ("跷跷板形", 4, ["seesaw", "see-saw", "rectangular see-saw"]),
    "square_pyramid": ("四方锥", 5, ["square pyramid", "square pyramids", "square-pyramidal", "square pyramidal", "四方锥形"]),
    "trigonal_bipyramid": ("三角双锥", 5, ["trigonal bipyramid", "trigonal bipyramids", "trigonal bipyramidal", "三角双锥形"]),
    "octahedron": ("八面体", 6, ["octahedron", "octahedra", "octahedral"]),
    "trigonal_prism": ("三棱柱", 6, ["trigonal prism", "trigonal prisms", "trigonal prismatic", "三角棱柱"]),
    "pentagonal_bipyramid": ("五角双锥", 7, ["pentagonal bipyramid", "pentagonal bipyramids", "五角双锥形"]),
    "capped_octahedron": ("单帽八面体", 7, ["capped octahedron", "capped octahedra"]),
    "cube": ("立方体", 8, ["cubic coordination", "cube", "立方配位"]),
    "square_antiprism": ("四方反棱柱", 8, ["square antiprism", "square antiprisms", "square antiprismatic"]),
    "bicapped_trigonal_prism": ("双帽三棱柱", 8, ["bicapped trigonal prism", "bicapped trigonal prisms", "bicapped trigonal prismatic"]),
    "tricapped_trigonal_prism": ("三帽三棱柱", 9, ["tricapped trigonal prism", "tricapped trigonal prisms", "tricapped trigonal prismatic"]),
    "pentagonal_prism": ("五棱柱", 10, ["pentagonal prism", "pentagonal prisms"]),
    "cuboctahedron": ("立方八面体", 12, ["cuboctahedron", "cuboctahedra", "cuboctahedral"]),
    "icosahedron": ("二十面体", 12, ["icosahedron", "icosahedra", "icosahedral"]),
}


def identify_geometry(text):
    text = text.lower()
    hits = []
    for key, (zh, _, aliases) in GEOMETRIES.items():
        for alias in [zh, *aliases]:
            if alias.lower() in text:
                hits.append((len(alias), key))
    return max(hits)[1] if hits else None


def geometry_vertices(shape):
    import numpy as np
    ring = lambda n, z=0., offset=0.: [[np.cos(2*np.pi*i/n+offset), np.sin(2*np.pi*i/n+offset), z] for i in range(n)]
    axes = [[1,0,0],[-1,0,0],[0,1,0],[0,-1,0],[0,0,1],[0,0,-1]]
    prism = ring(3, np.sqrt(3)/2) + ring(3, -np.sqrt(3)/2)
    caps = [[np.cos(2*np.pi*i/3+np.pi/3), np.sin(2*np.pi*i/3+np.pi/3), 0] for i in range(3)]
    phi = (1+np.sqrt(5))/2
    vertices = {
        "linear": [[1,0,0],[-1,0,0]],
        "bent": [[1,0,0],[np.cos(np.deg2rad(104.5)),np.sin(np.deg2rad(104.5)),0]],
        "trigonal_planar": ring(3), "trigonal_pyramid": ring(3,.5),
        "tetrahedron": [[1,1,1],[1,-1,-1],[-1,1,-1],[-1,-1,1]],
        "square_planar": ring(4), "rectangular_seesaw": ring(3)[:2]+[[0,0,1],[0,0,-1]],
        "square_pyramid": ring(4)+[[0,0,1]],
        "trigonal_bipyramid": ring(3)+[[0,0,1],[0,0,-1]],
        "octahedron": axes, "trigonal_prism": prism,
        "pentagonal_bipyramid": ring(5)+[[0,0,1],[0,0,-1]],
        "capped_octahedron": axes+[[1,1,1]],
        "cube": list(itertools.product([-1,1],repeat=3)),
        "square_antiprism": ring(4,np.sqrt(np.sqrt(2)/4))+ring(4,-np.sqrt(np.sqrt(2)/4),np.pi/4),
        "bicapped_trigonal_prism": prism+caps[:2], "tricapped_trigonal_prism": prism+caps,
        "pentagonal_prism": ring(5,np.sin(np.pi/5))+ring(5,-np.sin(np.pi/5)),
        "cuboctahedron": [[a,b,0] for a in [-1,1] for b in [-1,1]]+[[a,0,b] for a in [-1,1] for b in [-1,1]]+[[0,a,b] for a in [-1,1] for b in [-1,1]],
        "icosahedron": [[0,a,b*phi] for a in [-1,1] for b in [-1,1]]+[[a,b*phi,0] for a in [-1,1] for b in [-1,1]]+[[b*phi,0,a] for a in [-1,1] for b in [-1,1]],
    }
    return vertices.get(shape)


def ideal_angles(shape):
    import numpy as np
    v = geometry_vertices(shape)
    if v is None:
        return None
    v = np.asarray(v, dtype=float); v /= np.linalg.norm(v,axis=1)[:,None]
    return sorted(float(np.degrees(np.arccos(np.clip(a @ b, -1., 1.))))
                  for i,a in enumerate(v) for b in v[i+1:])


PROTOTYPE_NAMES = {
    "rocksalt":"岩盐", "zincblende":"闪锌矿", "wurtzite":"纤锌矿",
    "double_perovskite":"双钙钛矿", "perovskite":"立方钙钛矿", "orthorhombic_perovskite":"正交钙钛矿",
    "simple_cubic":"简单立方", "bcc":"体心立方", "fcc":"面心立方", "hcp":"六方密堆积",
    "diamond":"金刚石", "cscl":"氯化铯型", "fluorite":"萤石", "antifluorite":"反萤石",
    "rutile":"金红石", "anatase":"锐钛矿", "nias":"砷化镍型", "alb2":"二硼化铝型",
    "cdi2":"碘化镉型", "mos2_2h":"二硫化钼 2H", "graphite":"石墨", "hexagonal_bn":"六方氮化硼",
    "reo3":"三氧化铼型", "pyrite":"黄铁矿", "cuprite":"赤铜矿", "spinel":"尖晶石",
    "full_heusler":"全赫斯勒", "half_heusler":"半赫斯勒", "l10":"CuAu / L1₀",
    "l12":"Cu3Au / L1₂", "corundum":"刚玉", "calcite":"方解石", "delafossite":"铜铁矿",
    "k2nif4":"层状钙钛矿 K2NiF4",
}


@lru_cache(maxsize=1)
def prototype_choices():
    import cif_builder
    from prototype_library import aflow_records
    records = [{"key":None,"label":"未知 / 由程序选择","space_group":None}]
    records += [{"key":k,"label":f"{PROTOTYPE_NAMES.get(k,k)} · {k} · {v['space_group']}",
                 "space_group":v['space_group']} for k,v in cif_builder.PROTOTYPES.items()]
    seen = set()
    for r in aflow_records():
        if r["id"] in seen: continue
        seen.add(r["id"])
        records.append({"key":"aflow:"+r["id"], "label":f"AFLOW {r['id']} · 参考 {r['source_formula']} · SG {r['space_group_number']}",
                        "space_group":r["space_group_number"]})
    return records
