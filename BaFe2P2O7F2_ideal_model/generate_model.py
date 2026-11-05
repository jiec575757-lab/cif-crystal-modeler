#!/usr/bin/env python3
"""Generate a topology-constrained, idealized Pmmn BaFe2P2O7F2 model."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import spglib
from scipy.optimize import least_squares


OUT = Path(__file__).resolve().parent
HALL = 278  # Pmmn (No. 59), origin choice used by spglib.
OPS = spglib.get_symmetry_from_database(HALL)
ROT, TRANS = OPS["rotations"], OPS["translations"]
RNG = np.random.default_rng(20261013)

# Each seed is restricted to a Wyckoff-compatible subspace.  Multiplicities
# are 2 (Ba/O1), 4 (Fe/P/O2/F), and 8 (O3), giving Z=2.
SITE_SPECS = [
    ("Ba", "Ba", (0, 0, None)),
    ("Fe", "Fe", (0, None, None)),
    ("P", "P", (0, None, None)),
    ("O1", "O", (0, 0, None)),
    ("O2", "O", (None, 0, None)),
    ("O3", "O", (None, None, None)),
    ("F", "F", (None, 0, None)),
]
SITE_SEED_INDEX = {name: i for i, (name, _, _) in enumerate(SITE_SPECS)}

# Expected coordination and target bond lengths (Angstrom).  These are
# chemically reasonable modeling targets, not measurements for this phase.
ENV = {
    "Ba": {"O3": (4, 2.78), "F": (4, 2.72)},
    "Fe": {"O2": (2, 2.02), "O3": (2, 2.04), "F": (2, 2.06)},
    "P": {"O1": (1, 1.58), "O2": (1, 1.55), "O3": (2, 1.55)},
    "O1": {"P": (2, 1.58)},
    "O2": {"P": (1, 1.55), "Fe": (2, 2.02)},
    "O3": {"P": (1, 1.55), "Fe": (1, 2.04), "Ba": (1, 2.78)},
    "F": {"Fe": (2, 2.06), "Ba": (2, 2.72)},
}
MIN_SEPARATION = {
    ("Ba", "O"): 2.25,
    ("Ba", "F"): 2.25,
    ("Fe", "O"): 1.72,
    ("Fe", "F"): 1.72,
    ("P", "O"): 1.32,
    ("O", "O"): 1.85,
    ("O", "F"): 1.75,
    ("F", "F"): 1.85,
    ("Ba", "Ba"): 3.0,
    ("Fe", "Fe"): 2.8,
    ("P", "P"): 2.8,
    ("Ba", "Fe"): 2.6,
    ("Ba", "P"): 2.6,
    ("Fe", "P"): 2.5,
}


def orbit(seed: np.ndarray) -> np.ndarray:
    points = []
    for r, t in zip(ROT, TRANS):
        p = (r @ seed + t) % 1.0
        if not any(np.linalg.norm(((p - q + 0.5) % 1.0) - 0.5) < 1e-7 for q in points):
            points.append(p)
    return np.array(points)


def decode(x: np.ndarray):
    a, b, c = x[:3]
    lattice = np.diag([a, b, c])
    seeds = []
    k = 3
    for _, _, fixed in SITE_SPECS:
        seed = np.zeros(3)
        for axis, value in enumerate(fixed):
            if value is None:
                seed[axis] = x[k]
                k += 1
            else:
                seed[axis] = value
        seeds.append(seed)
    labels, elements, fractional = [], [], []
    for (name, element, _), seed in zip(SITE_SPECS, seeds):
        pts = orbit(seed)
        labels.extend([name] * len(pts))
        elements.extend([element] * len(pts))
        fractional.extend(pts)
    return lattice, seeds, np.array(labels), np.array(elements), np.array(fractional)


def pbc_distances(frac: np.ndarray, lattice: np.ndarray, i: int, js: np.ndarray) -> np.ndarray:
    df = frac[js] - frac[i]
    df -= np.round(df)
    return np.linalg.norm(df @ lattice, axis=1)


def residual(x: np.ndarray) -> np.ndarray:
    lattice, _, labels, elements, frac = decode(x)
    res = []
    for i, name in enumerate(labels):
        for other, (count, target) in ENV[name].items():
            js = np.flatnonzero(labels == other)
            d = np.sort(pbc_distances(frac, lattice, i, js))[:count]
            res.extend((d - target) * 2.5)

    # Keep all atom pairs from collapsing while allowing the specified bonds.
    mins = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            pair = tuple(sorted((elements[i], elements[j])))
            cutoff = MIN_SEPARATION.get(pair)
            if cutoff is not None:
                mins.append(max(0.0, cutoff - pbc_distances(frac, lattice, i, np.array([j]))[0]) * 2.0)
    res.extend(mins)

    # A weak cell-shape prior prevents unphysical collapse/elongation; no
    # experimental lattice constants were supplied.
    res.extend((np.array(lattice.diagonal()) - np.array([7.2, 7.0, 5.4])) * 0.18)
    return np.asarray(res)


def nearest_count_matrix(labels, frac, lattice):
    counts = {}
    for i, name in enumerate(labels):
        got = {}
        for other, (count, _) in ENV[name].items():
            js = np.flatnonzero(labels == other)
            ds = pbc_distances(frac, lattice, i, js)
            got[other] = (np.sort(ds)[:count], np.sort(ds)[count:count + 1])
        counts[name] = got
    return counts


def write_cif(lattice, seeds, path):
    a, b, c = lattice.diagonal()
    lines = [
        "data_BaFe2P2O7F2_idealized_model",
        "# Idealized topology-constrained model generated from a text description.",
        "# Not an experimentally refined structure and not DFT-relaxed.",
        "# Lattice parameters and coordinates are modeled; see model_notes.txt.",
        "_audit_creation_method 'Python symmetry-orbit and bond-length optimization'",
        "_chemical_formula_sum 'Ba2 Fe4 P4 O14 F4'",
        "_cell_length_a %.6f" % a,
        "_cell_length_b %.6f" % b,
        "_cell_length_c %.6f" % c,
        "_cell_angle_alpha 90",
        "_cell_angle_beta 90",
        "_cell_angle_gamma 90",
        "_space_group_name_H-M_alt 'P m m n'",
        "_space_group_IT_number 59",
        "_cell_formula_units_Z 2",
        "loop_",
        "_space_group_symop_id",
        "_space_group_symop_operation_xyz",
        "1 x,y,z",
        "2 -x,-y,z",
        "3 x+1/2,-y+1/2,-z",
        "4 -x+1/2,y+1/2,-z",
        "5 -x+1/2,-y+1/2,-z",
        "6 x+1/2,y+1/2,-z",
        "7 -x,y,z",
        "8 x,-y,z",
        "loop_",
        "_atom_site_label",
        "_atom_site_type_symbol",
        "_atom_site_fract_x",
        "_atom_site_fract_y",
        "_atom_site_fract_z",
        "_atom_site_occupancy",
    ]
    for (name, element, _), f in zip(SITE_SPECS, seeds):
        lines.append(f"{name} {element} {f[0]:.8f} {f[1]:.8f} {f[2]:.8f} 1")
    path.write_text("\n".join(lines) + "\n")


def write_figure(lattice, frac, elements, labels, path):
    # A 2x1x1 repeat makes the FeO4F2 chains along a visible. Draw bonds by
    # target chemical pair and distance ranges in a compact crystal overview.
    bonds = {("P", "O"): (1.40, 1.78), ("Fe", "O"): (1.78, 2.25),
             ("Fe", "F"): (1.78, 2.25), ("Ba", "O"): (2.45, 3.05),
             ("Ba", "F"): (2.40, 3.0)}
    colors = {"Ba": "#3C78D8", "Fe": "#D9534F", "P": "#E6A23C", "O": "#D94A4A", "F": "#42A66C"}
    sizes = {"Ba": 115, "Fe": 85, "P": 75, "O": 34, "F": 38}
    fig = plt.figure(figsize=(11, 8), facecolor="white")
    ax = fig.add_subplot(111, projection="3d")
    xyz, el, lab = [], [], []
    for shift in (0, 1):
        for e, l, f in zip(elements, labels, frac):
            p = (f + np.array([shift, 0, 0])) @ lattice
            xyz.append(p); el.append(e); lab.append(l)
    xyz, el, lab = np.array(xyz), np.array(el), np.array(lab)
    # Draw the nearest-image coordination bonds, including those crossing the
    # repeated-cell boundary, but only once per pair.
    for i in range(len(xyz)):
        for j in range(i + 1, len(xyz)):
            pair = tuple(sorted((el[i], el[j])))
            if pair not in bonds:
                continue
            cutoff_lo, cutoff_hi = bonds[pair]
            d = np.linalg.norm(xyz[j] - xyz[i])
            if cutoff_lo <= d <= cutoff_hi:
                ax.plot(*zip(xyz[i], xyz[j]), color="#7B8288", lw=0.65, alpha=0.5, zorder=1)
    for element in ["Ba", "Fe", "P", "O", "F"]:
        mask = el == element
        ax.scatter(xyz[mask, 0], xyz[mask, 1], xyz[mask, 2], s=sizes[element], c=colors[element],
                   edgecolors="white", linewidths=0.35, label=element, depthshade=True, zorder=3)
    ax.set_xlabel("a (Angstrom)"); ax.set_ylabel("b (Angstrom)"); ax.set_zlabel("c (Angstrom)")
    ax.set_title("BaFe2P2O7F2 | idealized Pmmn topology model (2 x 1 x 1)", pad=18)
    ax.legend(title="Atoms", loc="upper left", bbox_to_anchor=(0.02, 0.98), frameon=False)
    ax.view_init(elev=23, azim=-58)
    ax.set_box_aspect((2 * lattice[0, 0], lattice[1, 1], lattice[2, 2]))
    fig.text(0.5, 0.025, "Gray bonds: P-O, Fe-O/F, and Ba-O/F coordination; schematic, not experimental.",
             ha="center", fontsize=9, color="#444444")
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(path, dpi=220, bbox_inches="tight")
    plt.close(fig)


def main():
    # Parameters: a,b,c followed by free coordinates in SITE_SPECS order.
    x0 = [7.2, 7.0, 5.4,
          0.21,  # Ba z
          0.30, 0.11,  # Fe y,z
          0.18, 0.38,  # P y,z
          0.24,  # O1 z
          0.22, 0.29,  # O2 x,z
          0.34, 0.16, 0.26,  # O3 x,y,z
          0.39, 0.42]  # F x,z
    lower = [5.5, 5.5, 4.5] + [0.04] * (len(x0) - 3)
    upper = [9.5, 9.5, 8.0] + [0.46] * (len(x0) - 3)
    fit = least_squares(residual, x0, bounds=(lower, upper), max_nfev=650,
                        diff_step=2e-5, xtol=1e-9, ftol=1e-9, gtol=1e-8, verbose=0)
    lattice, seeds, labels, elements, frac = decode(fit.x)
    cell = (lattice, frac, np.array([{"Ba": 56, "Fe": 26, "P": 15, "O": 8, "F": 9}[e] for e in elements]))
    dataset = spglib.get_symmetry_dataset(cell, symprec=1e-4)
    write_cif(lattice, seeds, OUT / "BaFe2P2O7F2_idealized_Pmmn.cif")
    write_figure(lattice, frac, elements, labels, OUT / "BaFe2P2O7F2_structure.png")

    notes = [
        "BaFe2P2O7F2 idealized model notes",
        "==================================",
        "Model status: language-model-assisted, topology-constrained idealized structure.",
        "It is NOT an experimental refinement, database structure, or DFT-relaxed result.",
        "The model matches composition, Pmmn symmetry, Wyckoff multiplicities, and approximate nearest-neighbor counts only.",
        "The detailed edge-sharing requirement (each shared Fe-Fe edge contains exactly one O2 and one F) did NOT pass geometric validation.",
        "Some fitted bond distances also deviate from their generic target values; do not use for quantitative science.",
        "",
        f"Space group recognized by spglib: {dataset.international} (No. {dataset.number})",
        f"Cell: a={lattice[0,0]:.4f}, b={lattice[1,1]:.4f}, c={lattice[2,2]:.4f} Angstrom; alpha=beta=gamma=90 deg",
        f"Conventional cell contains {len(elements)} atoms (Z=2): " + ", ".join(f"{e}={sum(elements == e)}" for e in ["Ba", "Fe", "P", "O", "F"]),
        f"Symmetry-orbit multiplicities: " + ", ".join(f"{n}={sum(labels == n)}" for n in ["Ba", "Fe", "P", "O1", "O2", "O3", "F"]),
        "",
        "Text-derived coordination targets used (A): Fe-O2/O3/F 2.02/2.04/2.06; P-O1/O2/O3 1.58/1.55/1.55; Ba-O3/F 2.78/2.72.",
        "These are generic bond-length priors, not reported measurements for this compound.",
        "No experimental lattice constants, fractional coordinates, or CIF reference were supplied.",
        "Use this structure only as a visualization placeholder; it is not a validated realization of the full described topology.",
        f"Geometry-fit optimizer status: {fit.message}; cost={fit.cost:.6f}.",
    ]
    (OUT / "model_notes.txt").write_text("\n".join(notes) + "\n")
    print("output", OUT)
    print("cell", lattice.diagonal())
    print("atoms", len(elements), dict(zip(*np.unique(elements, return_counts=True))))
    print("space_group", dataset.international, dataset.number, "fit_cost", fit.cost)
    print("fit", fit.message)
    print("fractional coordinates by site label:")
    for name, _, _ in SITE_SPECS:
        i = np.flatnonzero(labels == name)[0]
        print(name, frac[i])
    print("nearest coordination ranges (A):")
    for name in ENV:
        ids = np.flatnonzero(labels == name)
        row = []
        for other, (count, target) in ENV[name].items():
            dist = []
            for i in ids:
                js = np.flatnonzero(labels == other)
                dist.extend(np.sort(pbc_distances(frac, lattice, i, js))[:count])
            row.append(f"{other}: {min(dist):.3f}-{max(dist):.3f} target {target:.2f}")
        print(name, "; ".join(row))


if __name__ == "__main__":
    main()
