"""Reproducible geometric labels from ordered periodic structures.

CrystalNN labels are inferred neighbours, not experimental bond measurements.
All periodic vertices are (atom index, integer cell image). Network dimension
is the rank of cycle translations, not a guess from the unit-cell drawing.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import hashlib
import json
import warnings

import numpy as np
from pymatgen.analysis.local_env import CrystalNN
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

FEATURE_VERSION = "crystalnn-periodic-v4-explicit-incidence"


def validation_features(structure, symprec=0.01, angle_tolerance=1.0,
                        cached_features=None, require_angles=False):
    """Compare metrics and Wyckoff populations in the database's cell convention.

    The generated structure is retained unchanged by callers. Symmetry refinement
    in this comparison cell uses the stated tolerance; it is not relaxation.
    """
    analyzer = SpacegroupAnalyzer(structure, symprec=symprec, angle_tolerance=angle_tolerance)
    standard = analyzer.get_conventional_standard_structure(international_monoclinic=True)
    ratio = (standard.volume / len(standard)) / (structure.volume / len(structure))
    if abs(ratio - 1.) > .02:
        raise ValueError("candidate standardization changed volume per atom by more than 2 percent")
    if len(standard) > 320:
        raise ValueError("candidate conventional cell exceeds the 320-atom resource limit")
    usable_cache = (cached_features is not None and not require_angles
                    and cached_features.get("feature_version") == FEATURE_VERSION
                    and cached_features.get("nsites") == len(standard)
                    and cached_features.get("space_group_number") == analyzer.get_space_group_number()
                    and all(abs(cached_features["lattice"][k] - value) < 1e-5
                            for k, value in zip(["a", "b", "c", "alpha", "beta", "gamma"], standard.lattice.parameters)))
    features = dict(cached_features) if usable_cache else extract_features(standard, symprec, angle_tolerance)
    comparison_group = features['space_group_number']
    # Standardization can idealize the comparison geometry. Admission must
    # use the symmetry of the original coordinates that will be exported.
    features['space_group_number'] = analyzer.get_space_group_number()
    features['space_group'] = analyzer.get_space_group_symbol()
    convention = {"method": "pymatgen conventional standard, international_monoclinic=True",
                  "symprec_angstrom": symprec, "angle_tolerance_degrees": angle_tolerance,
                  "input_nsites": len(structure), "validation_nsites": len(standard),
                  "input_lattice": list(map(float, structure.lattice.parameters)),
                  "validation_lattice": list(map(float, standard.lattice.parameters)),
                  "volume_per_atom_relative_change": float(ratio - 1.),
                  "cached_features_used": bool(usable_cache),
                  "coordinate_space_group": analyzer.get_space_group_number(),
                  "comparison_cell_space_group": comparison_group,
                  "feature_version": features["feature_version"],
                  "scope": "Comparison cell only; original candidate coordinates are retained."}
    return features, convention


def periodic_components(nsites, edges):
    adjacency = defaultdict(list)
    for i, j, image in edges:
        n = np.asarray(image, dtype=int)
        adjacency[i].append((j, n))
        adjacency[j].append((i, -n))
    seen, results = set(), []
    for root in range(nsites):
        if root in seen:
            continue
        offsets = {root: np.zeros(3, dtype=int)}
        todo = deque([root]); cycles = []
        while todo:
            i = todo.popleft(); seen.add(i)
            for j, n in adjacency[i]:
                proposed = offsets[i] + n
                if j not in offsets:
                    offsets[j] = proposed; todo.append(j)
                else:
                    cycle = proposed - offsets[j]
                    if np.any(cycle):
                        cycles.append(cycle)
        rank = int(np.linalg.matrix_rank(np.asarray(cycles, dtype=float))) if cycles else 0
        results.append({"indices": sorted(offsets), "dimension": rank,
                        "interpretation": ["isolated", "chain", "layer", "3D network"][rank]})
    return results


def extract_features(structure, symprec=0.01, angle_tolerance=1.0):
    if not structure.is_ordered:
        raise ValueError("disordered or partially occupied structures need a separate occupancy model")
    # Integer images below refer to these wrapped base positions. Never mix
    # wrapped JSON coordinates with images measured from unwrapped input sites.
    structure = structure.copy()
    structure.translate_sites(list(range(len(structure))), [0., 0., 0.], to_unit_cell=True)
    analyzer = SpacegroupAnalyzer(structure, symprec=symprec, angle_tolerance=angle_tolerance)
    sym = analyzer.get_symmetrized_structure()
    groups = sorted(zip(sym.equivalent_indices, sym.wyckoff_symbols), key=lambda r: (
        structure[r[0][0]].specie.symbol, r[1],
        min(tuple(np.round(structure[i].frac_coords % 1, 7)) for i in r[0])))
    orbits, index_to_label, counts = [], {}, Counter()
    for indices, wyckoff in groups:
        element = structure[indices[0]].specie.symbol; counts[element] += 1
        label = f"{element}{counts[element]}"
        for i in indices:
            index_to_label[int(i)] = label
        orbits.append({"label": label, "element": element, "indices": list(map(int, indices)),
                       "multiplicity": len(indices), "wyckoff": str(wyckoff),
                       "occupancy": 1.0,
                       "frac_coords": list(map(float, structure[indices[0]].frac_coords % 1))})
    nn = CrystalNN()
    neighbor_lists, diagnostic, methods = [], [], []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for i in range(len(structure)):
            try:
                info = nn.get_nn_info(structure, i)
                method = "CrystalNN default, no assigned oxidation states"
            except Exception as exc:
                # Preserve the fallback provenance; never call it a CrystalNN result.
                all_nb = sorted(structure.get_neighbors(structure[i], 8), key=lambda n: n.nn_distance)
                if not all_nb:
                    info = []
                else:
                    cutoff = all_nb[0].nn_distance * 1.15
                    info = [{"site_index": n.index, "image": n.image} for n in all_nb if n.nn_distance <= cutoff]
                method = "fallback nearest shell within 1.15*shortest distance"
                diagnostic.append({"site": i, "issue": type(exc).__name__, "fallback": method})
            selected = []
            for n in info:
                j = int(n["site_index"]); image = tuple(map(int, np.rint(n["image"])))
                d = float(np.linalg.norm(structure.lattice.get_cartesian_coords(
                    structure[j].frac_coords + np.asarray(image) - structure[i].frac_coords)))
                selected.append((j, image, d))
            neighbor_lists.append(selected)
            methods.append(method)
    for orbit in orbits:
        i = orbit["indices"][0]; nb = neighbor_lists[i]
        distances = defaultdict(list)
        for j, _, d in nb:
            distances[structure[j].specie.symbol].append(d)
        atom_environments = []
        for atom_index in orbit["indices"]:
            atom_nb = neighbor_lists[atom_index]
            atom_environments.append({
                "site_index": atom_index,
                "coordination": len(atom_nb),
                "neighbor_elements": dict(Counter(structure[j].specie.symbol for j, _, _ in atom_nb)),
                "neighbor_sites": dict(Counter(index_to_label[j] for j, _, _ in atom_nb)),
                "neighbor_method": methods[atom_index],
            })
        element_signatures = {tuple(sorted(env["neighbor_elements"].items())) for env in atom_environments}
        site_signatures = {tuple(sorted(env["neighbor_sites"].items())) for env in atom_environments}
        orbit.update(coordination=len(nb),
                     neighbor_elements=dict(Counter(structure[j].specie.symbol for j, _, _ in nb)),
                     neighbor_sites=dict(Counter(index_to_label[j] for j, _, _ in nb)),
                     bond_ranges={e: [round(min(ds), 6), round(max(ds), 6)] for e, ds in distances.items()},
                     bond_distances={e: sorted(round(d, 6) for d in ds) for e, ds in distances.items()},
                     coordination_consistent_across_orbit=len({env["coordination"] for env in atom_environments}) == 1,
                     neighbor_elements_consistent_across_orbit=len(element_signatures) == 1,
                     neighbor_sites_consistent_across_orbit=len(site_signatures) == 1,
                     neighbor_methods_consistent_across_orbit=len({env["neighbor_method"] for env in atom_environments}) == 1,
                     neighbor_methods=sorted({methods[j] for j in orbit["indices"]}),
                     per_atom_environments=atom_environments)
        vectors = [structure.lattice.get_cartesian_coords(
            structure[j].frac_coords + np.asarray(image) - structure[i].frac_coords) / d
                   for j, image, d in nb if d > 1e-8]
        orbit["pair_angles_degrees"] = sorted(float(np.degrees(np.arccos(np.clip(np.dot(a, b), -1., 1.))))
                                              for k, a in enumerate(vectors) for b in vectors[k+1:])

    # Reverse neighbour incidence aligns ligand images before counting sharing.
    reverse = defaultdict(list)
    for i, nb in enumerate(neighbor_lists):
        for j, image, _ in nb:
            reverse[j].append((i, image))
    sharing, sharing_edges = [], defaultdict(list)
    periodic_sharing = []
    for orbit in orbits:
        i = orbit["indices"][0]
        by_ligand = defaultdict(list)
        for j, image, _ in neighbor_lists[i]:
            by_ligand[structure[j].specie.symbol].append((j, image))
        for ligand, vertices in by_ligand.items():
            common = Counter()
            common_vertices = defaultdict(list)
            for j, image in vertices:
                for k, k_image in reverse[j]:
                    relative = tuple(np.asarray(image) - np.asarray(k_image))
                    if k == i and relative == (0, 0, 0):
                        continue
                    common[(k, relative)] += 1
                    common_vertices[(k, relative)].append((j, image))
            typed = defaultdict(Counter)
            sharing_directions = defaultdict(list)
            for (k, image), number in common.items():
                mode = {1: "corner-sharing", 2: "edge-sharing", 3: "face-sharing"}.get(number, "overlap>=4")
                periodic_sharing.append({
                    "center_index": int(i), "center_site": orbit["label"],
                    "partner_index": int(k), "partner_site": index_to_label[k],
                    "partner_image": list(map(int, image)), "ligand": ligand,
                    "common_vertex_count": int(number), "incidence_type": mode,
                    "vertices": [{"index": int(j), "site": index_to_label[j],
                                  "image": list(map(int, image_j))}
                                 for j, image_j in sorted(common_vertices[(k, image)])],
                    "interpretation": "common periodic ligand vertices; a geometric face is not proven by vertex count alone",
                })
                partner = structure[k].specie.symbol
                typed[partner][mode] += 1
                midpoint = np.mean([structure.lattice.get_cartesian_coords(
                    structure[j].frac_coords + np.asarray(image_j) - structure[i].frac_coords)
                    for j, image_j in common_vertices[(k, image)]], axis=0)
                norm = np.linalg.norm(midpoint)
                if norm > 1e-8:
                    sharing_directions[(partner, mode)].append(midpoint / norm)
                sharing_edges[(orbit["element"], partner, ligand, mode)].append((i, k, image))
            for partner, modes in typed.items():
                angles = {}
                for mode in modes:
                    directions = sharing_directions[(partner, mode)]
                    angles[mode] = sorted(float(np.degrees(np.arccos(np.clip(np.dot(a, b), -1., 1.))))
                        for n, a in enumerate(directions) for b in directions[n+1:])
                sharing.append({"center_site": orbit["label"], "center_element": orbit["element"],
                                "partner_element": partner, "ligand": ligand, "counts": dict(modes),
                                "sharing_midpoint_pair_angles_degrees": angles})
    # Build complete center graph, including symmetry equivalent centers.
    networks = []
    keys = sorted(sharing_edges)
    for ce, pe, ligand, mode in keys:
        if ce != pe:
            continue
        ids = [i for i, s in enumerate(structure) if s.specie.symbol == ce]
        mapping = {i: k for k, i in enumerate(ids)}; edges = []
        for i in ids:
            common = Counter()
            for j, image, _ in neighbor_lists[i]:
                if structure[j].specie.symbol != ligand:
                    continue
                for k, k_image in reverse[j]:
                    relative = tuple(np.asarray(image) - np.asarray(k_image))
                    if k in mapping and (k != i or relative != (0, 0, 0)):
                        common[(k, relative)] += 1
            wanted = {"corner-sharing": 1, "edge-sharing": 2, "face-sharing": 3}.get(mode)
            if wanted is None:
                continue
            edges.extend((mapping[i], mapping[k], image) for (k, image), n in common.items() if n == wanted)
        components = periodic_components(len(ids), edges)
        networks.append({"center_element": ce, "ligand": ligand, "mode": mode,
                         "dimensions": sorted(set(c["dimension"] for c in components))})
    edges = [(i, j, image) for i, nb in enumerate(neighbor_lists) for j, image, _ in nb]
    components = periodic_components(len(structure), edges)

    # Anonymous orbit signatures are coarse families. They are NOT definitive
    # topological equivalence; exact prototype refinement uses StructureMatcher.
    by_element = defaultdict(list)
    for o in orbits:
        by_element[o["element"]].append((o["multiplicity"], o["wyckoff"]))
    anon = sorted(sorted(v) for v in by_element.values())
    family_signature = {"sg": analyzer.get_space_group_number(), "anonymous_orbits": anon}
    fingerprint = hashlib.sha256(json.dumps(family_signature, sort_keys=True).encode()).hexdigest()[:20]
    return {"feature_version": FEATURE_VERSION,
            "neighbor_method": "CrystalNN default, no assigned oxidation states" + ("; fallback used, see diagnostics" if diagnostic else ""),
            "neighbor_interpretation": "algorithm-derived geometric neighbours; not measured bond order",
            "symprec": symprec, "angle_tolerance": angle_tolerance,
            "formula": structure.composition.reduced_formula,
            "space_group": analyzer.get_space_group_symbol(), "space_group_number": analyzer.get_space_group_number(),
            "nsites": len(structure), "lattice": dict(zip(["a", "b", "c", "alpha", "beta", "gamma"],
                                                          map(float, structure.lattice.parameters))),
            "orbits": orbits, "sharing": sharing, "networks": networks,
            "atoms": [{"index": i, "element": site.specie.symbol,
                       "site": index_to_label[i], "occupancy": 1.0,
                       "frac_coords": list(map(float, site.frac_coords % 1))}
                      for i, site in enumerate(structure)],
            "periodic_neighbors": [{"center_index": i, "center_site": index_to_label[i],
                                    "neighbor_index": int(j), "neighbor_site": index_to_label[j],
                                    "image": list(map(int, image)), "distance": float(d),
                                    "method": methods[i]}
                                   for i, nb in enumerate(neighbor_lists) for j, image, d in nb],
            "periodic_sharing": periodic_sharing,
            "periodic_graph_components": components,
            "family_signature": family_signature, "family_id": fingerprint,
            "diagnostics": diagnostic}


def feature_description(features, include_coordinates=False):
    f = features
    lines = [f"Formula: {f['formula']}", f"Space group: {f['space_group']} (No. {f['space_group_number']})",
             "Lattice: " + ", ".join(f"{k}={v:.8f}" for k, v in f["lattice"].items()) + "; lengths in Angstrom."]
    for o in f["orbits"]:
        neighbors = ",".join(f"{e}:{v}" for e, v in sorted(o["neighbor_elements"].items()))
        bonds = ",".join(f"{e}:{ds[0]:.5f}-{ds[1]:.5f}" for e, ds in sorted(o["bond_ranges"].items()))
        lines.append(f"Site constraint: {o['label']} element={o['element']} Wyckoff={o['wyckoff']} CN={o['coordination']} neighbors={neighbors} bonds={bonds};")
        if include_coordinates:
            xyz = ", ".join(f"{x:.9f}" for x in o["frac_coords"])
            lines.append(f"Site {o['label']}: {o['element']} fractional coordinates ({xyz}) Wyckoff {o['wyckoff']}")
    for s in f["sharing"]:
        counts = ",".join(f"{mode}:{n}" for mode, n in sorted(s["counts"].items()) if mode != "overlap>=4")
        if counts:
            lines.append(f"Sharing constraint: {s['center_site']} partner={s['partner_element']} ligand={s['ligand']} counts={counts};")
    for n in f["networks"]:
        if len(n["dimensions"]) == 1:
            lines.append(f"Network constraint: {n['center_element']} ligand={n['ligand']} mode={n['mode']} dimension={n['dimensions'][0]};")
    return "\n".join(lines) + "\n"
