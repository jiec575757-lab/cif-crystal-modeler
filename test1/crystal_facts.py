"""Versioned, coordinate-derived facts and loss-audited text rendering.

Neighbour and shape labels are algorithmic geometric facts under the recorded
settings. They are not measured chemical bonds or evidence of phase stability.
The renderer takes JSON facts only; it never looks up a CIF or a material ID.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import re
import warnings

import numpy as np
from pymatgen.core import Composition, Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from structure_features import extract_features
from validated_mp_descriptions import classify_shape, SHAPE_NOUN

FACT_SCHEMA = "cif-structured-facts-v1"
RENDER_VERSION = "facts-prose-with-numeric-appendix-v1"
MODES = ("reconstruction", "modeling")
METRIC_KEYS = ("a", "b", "c", "alpha", "beta", "gamma")


def _software_versions():
    result = {}
    for name in ("pymatgen", "spglib", "numpy"):
        try:
            result[name] = version(name)
        except PackageNotFoundError:
            result[name] = "unknown"
    return result


def bond_splitting(distances, tolerance=1.e-5):
    """Cluster equal distances; preserve multiplicities, not just extrema."""
    clusters = []
    for value in sorted(distances):
        if clusters and abs(value - clusters[-1][0]) <= tolerance:
            clusters[-1].append(float(value))
        else:
            clusters.append([float(value)])
    return [{"distance": float(np.mean(values)), "count": len(values)} for values in clusters]


def extract_cif_facts(path, *, symprec=.01, angle_tolerance=1., conventional=True):
    """Read a reference once, preserving its hash and explicit cell convention.

    The original file is never written. Disordered input is explicitly rejected
    until a weighted/occupancy-aware neighbour model is implemented.
    """
    path = Path(path).expanduser().resolve()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        original = Structure.from_file(path)
        if not original.is_ordered:
            raise ValueError("partial/mixed occupancy is not supported by the geometric fact extractor; input was not converted to an ordered structure")
        analyzer = SpacegroupAnalyzer(original, symprec=symprec, angle_tolerance=angle_tolerance)
        cell = (analyzer.get_conventional_standard_structure(international_monoclinic=True)
                if conventional else original.copy())
        if len(cell) > 320:
            raise ValueError("fact extraction comparison cell exceeds 320 atoms")
        volume_change = (cell.volume / len(cell)) / (original.volume / len(original)) - 1.
        if abs(volume_change) > .02:
            raise ValueError("standardization changed volume per atom by more than 2 percent")
        cell.translate_sites(list(range(len(cell))), [0., 0., 0.], to_unit_cell=True)
        features = extract_features(cell, symprec, angle_tolerance)
        cell_analyzer = SpacegroupAnalyzer(cell, symprec=symprec, angle_tolerance=angle_tolerance)
    for site in features["orbits"]:
        site["shape_evidence"] = classify_shape(site)
        site["bond_splitting"] = {e: bond_splitting(ds) for e, ds in site["bond_distances"].items()}
    formula = features["formula"]
    by_element = Counter(s["element"] for s in features["orbits"])
    warnings_list = []
    if analyzer.get_space_group_number() != features["space_group_number"]:
        warnings_list.append("standardized cell has a different inferred symmetry from the input; reconstruction is of the explicitly recorded comparison cell")
    if features["diagnostics"]:
        warnings_list.append("neighbour fallback used: this case is not a strict CrystalNN reference")
    unstable = [o["label"] for o in features["orbits"] if not all(o[k] for k in (
        "coordination_consistent_across_orbit", "neighbor_elements_consistent_across_orbit",
        "neighbor_sites_consistent_across_orbit", "neighbor_methods_consistent_across_orbit"))]
    if unstable:
        warnings_list.append("neighbour labels vary within symmetry orbits: " + ", ".join(unstable))
    return {
        "schema": FACT_SCHEMA,
        "source": {"path": str(path), "sha256": digest, "software": _software_versions(),
                   "input_nsites": len(original), "input_lattice": list(map(float, original.lattice.parameters)),
                   "input_space_group_number": analyzer.get_space_group_number()},
        "cell": {"basis": "conventional" if conventional else "input",
                 "convention": "pymatgen conventional standard, international_monoclinic=True" if conventional else "original CIF cell",
                 "lattice": features["lattice"], "atom_count": len(cell),
                 "Z": float(cell.composition.num_atoms / Composition(formula).num_atoms),
                 "volume_A3": float(cell.volume), "ordered": True,
                 "inequivalent_site_count": len(features["orbits"]),
                 "inequivalent_site_counts": dict(sorted(by_element.items())),
                 "volume_per_atom_relative_change": float(volume_change)},
        "symmetry": {"symbol": features["space_group"], "number": features["space_group_number"],
                     "crystal_system": cell_analyzer.get_crystal_system(), "symprec_A": symprec,
                     "angle_tolerance_degrees": angle_tolerance},
        "formula": formula,
        "features": features,
        "quality": {"strict_neighbor_reference": not features["diagnostics"] and not unstable,
                    "unstable_orbits": unstable, "warnings": warnings_list},
        "scope": {"coordinate_basis": "fractional in the recorded comparison cell",
                  "periodic_vertices": "(base atom index, integer cell translation); coordinates are wrapped into [0,1)",
                  "sharing": "common periodic ligand vertices; three vertices alone do not prove a polyhedral face",
                  "shape": "angle-fingerprint classification with confidence thresholds; ambiguous shapes omitted",
                  "occupancy": "ordered, fully occupied sites only; mixed and partial occupancy explicitly unsupported",
                  "physical_scope": "geometric reconstruction and consistency, not energy relaxation or a stability prediction"},
    }


def shared_vertex_counts(features):
    groups = Counter((r["center_site"], r["partner_site"], r["ligand"], r["common_vertex_count"])
                     for r in features.get("periodic_sharing", []))
    return [{"center_site": c, "partner_site": p, "ligand": e, "common_vertex_count": n, "count": count}
            for (c, p, e, n), count in sorted(groups.items())]


def _point(atom):
    return {"site": atom["site"], "frac_coords": deepcopy(atom["frac_coords"])}


def _periodic_records(f):
    atoms = {a["index"]: a for a in f["atoms"]}
    representatives = {o["indices"][0] for o in f["orbits"]}
    neighbors = []
    for n in f["periodic_neighbors"]:
        if n["center_index"] in representatives:
            neighbors.append({"center_site": n["center_site"],
                              "neighbor": {**_point(atoms[n["neighbor_index"]]), "image": n["image"]},
                              "distance": round(n["distance"], 6)})
    sharing = []
    for s in f["periodic_sharing"]:
        sharing.append({"center_site": s["center_site"], "ligand": s["ligand"],
                        "partner": {**_point(atoms[s["partner_index"]]), "image": s["partner_image"]},
                        "vertices": [{**_point(atoms[v["index"]]), "image": v["image"]} for v in s["vertices"]]})
    return neighbors, sharing


def facts_request(facts, mode="reconstruction"):
    """Independent projection of what a description is supposed to express."""
    from modeling_input import empty_request
    if mode not in MODES:
        raise ValueError("mode must be reconstruction or modeling")
    f = facts["features"]
    r = empty_request(facts["formula"])
    r.update(space_group=facts["symmetry"]["number"], crystal_system=facts["symmetry"]["crystal_system"],
             lattice=deepcopy(facts["cell"]["lattice"]), site_counts_complete=True,
             cell={"basis": facts["cell"]["basis"], "site_mode": "asymmetric", "coordinate_basis": "fractional",
                   "Z": facts["cell"]["Z"], "atom_count": facts["cell"]["atom_count"],
                   "symprec": facts["symmetry"]["symprec_A"]},
             inequivalent_site_counts=deepcopy(facts["cell"]["inequivalent_site_counts"]),
             ordering="fully_ordered", shared_vertex_counts=shared_vertex_counts(f),
             shared_vertex_counts_complete=True)
    for o in f["orbits"]:
        row = {k: deepcopy(o[k]) for k in ("label", "element", "multiplicity", "occupancy",
                                                "wyckoff", "coordination", "neighbor_elements", "neighbor_sites", "bond_ranges")}
        row.update(wyckoff_input=o["wyckoff"], wyckoff_letter=o["wyckoff"][-1],
                   bond_distributions=deepcopy(o["bond_splitting"]))
        if o["shape_evidence"]["shape"]:
            row["shape"] = o["shape_evidence"]["shape"]
        if mode == "reconstruction":
            row.update(frac_coords=deepcopy(o["frac_coords"]), coordinate_basis="fractional")
        r["sites"].append(row)
    if mode == "reconstruction":
        r["periodic_neighbors"], r["periodic_sharing"] = _periodic_records(f)
    return r


def _triple(values, *, integer=False):
    return "(" + ", ".join(str(int(x)) if integer else f"{x:.10f}" for x in values) + ")"


def _vertex_text(v):
    return f"{v['site']} at {_triple(v['frac_coords'])} translated by {_triple(v['image'], integer=True)}"


def render_description(facts, mode="reconstruction"):
    """Readable prose plus explicit numeric site/incidence records.

    Returns a coverage manifest distinguishing intentionally absent facts from
    transcription errors. No embedded JSON, CIF block or reference path is
    passed to the parser or the generation engine.
    """
    if facts.get("schema") != FACT_SCHEMA:
        raise ValueError("unsupported crystal fact schema")
    r = facts_request(facts, mode)
    f = facts["features"]
    sg = facts["symmetry"]
    lines = [f"{r['formula']} crystallizes in the {sg['crystal_system']} {sg['symbol']} space group (No. {sg['number']}).",
             "The conventional cell is used; the listed sites are inequivalent sites in the asymmetric unit."
             if r["cell"]["basis"] == "conventional" else
             "The original input cell is used; the listed sites are inequivalent sites in the asymmetric unit.",
             "Lattice: " + ", ".join(f"{k}={r['lattice'][k]:.10f}" for k in METRIC_KEYS) + "; lengths in Angstrom, angles in degrees.",
             f"Z = {r['cell']['Z']:.10g}; cell atoms = {r['cell']['atom_count']}; symprec = {r['cell']['symprec']:.10g} Angstrom.",
             "Inequivalent site counts: " + ", ".join(f"{e}={n}" for e, n in r["inequivalent_site_counts"].items()) + ".",
             "Site ordering: fully ordered.", ""]
    headers = ["Site", "Element", "Multiplicity", "Wyckoff", "Occupancy", "Coordination number", "Neighbors"]
    if mode == "reconstruction":
        headers += ["x", "y", "z"]
    lines += ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for s in r["sites"]:
        neighbors = ", ".join(f"{n} {label}" for label, n in sorted(s["neighbor_sites"].items())) or "none"
        values = [s["label"], s["element"], str(s["multiplicity"]), s["wyckoff"],
                  f"{s['occupancy']:.8f}", str(s["coordination"]), neighbors]
        if mode == "reconstruction":
            values += [f"{x:.10f}" for x in s["frac_coords"]]
        lines.append("| " + " | ".join(values) + " |")
    lines.append("")
    for s in r["sites"]:
        display = re.sub(r"(\d+)$", r"(\1)", s["label"])
        inventory = ", ".join(f"{n} {e} atoms" for e, n in sorted(s["neighbor_elements"].items()))
        line = f"{display} is {s['coordination']}-coordinate"
        if inventory:
            line += " and is surrounded by " + inventory
        if s.get("shape"):
            noun = SHAPE_NOUN[s["shape"]]
            line += " in " + ("an " if noun[0] in "aeiou" else "a ") + noun
        lines.append(line + ".")
        for e, bounds in s["bond_ranges"].items():
            lines.append(f"Bond range for {s['label']} to {e}: {bounds[0]:.6f} - {bounds[1]:.6f} Angstrom.")
            distances = [v["distance"] for v in s["bond_distributions"][e] for _ in range(v["count"])]
            lines.append(f"Bond distances for {s['label']} to {e}: " + ", ".join(f"{d:.6f}" for d in distances) + " Angstrom.")
        lines.append("")
    lines.append("Shared-vertex inventory: complete.")
    for s in r["shared_vertex_counts"]:
        lines.append(f"Shared-vertex count for {s['center_site']}: partner {s['partner_site']}; ligand {s['ligand']}; common vertices {s['common_vertex_count']}; neighboring environments {s['count']}.")
    if mode == "reconstruction":
        lines.append("")
        for n in r["periodic_neighbors"]:
            lines.append(f"Periodic neighbor of {n['center_site']}: {_vertex_text(n['neighbor'])}; distance {n['distance']:.6f} Angstrom.")
        for s in r["periodic_sharing"]:
            lines.append(f"Periodic sharing for {s['center_site']}: partner {_vertex_text(s['partner'])}; ligand {s['ligand']}; shared vertices: " + " ; ".join(_vertex_text(v) for v in s["vertices"]) + ".")
    included = ["formula", "space_group", "lattice", "cell_angles", "Z", "inequivalent_site_counts", "Wyckoff",
                "multiplicity", "site_neighbors", "coordination", "unambiguous_shapes", "bond_ranges", "bond_splitting",
                "occupancy", "ordering", "shared_vertex_counts"]
    omitted = []
    if mode == "reconstruction":
        included += ["fractional_coordinates", "periodic_neighbors", "periodic_shared_vertices"]
    else:
        omitted = [{"field": k, "reason": "intentionally omitted for coordinate-free modeling"}
                   for k in ("fractional_coordinates", "periodic_neighbors", "periodic_shared_vertices")]
    omitted += [{"field": "shape." + o["label"], "reason": "angular classification ambiguous or beyond confidence thresholds"}
                for o in f["orbits"] if not o["shape_evidence"]["shape"]]
    return "\n".join(lines).rstrip() + "\n", {
        "renderer": RENDER_VERSION, "mode": mode, "included": included, "omitted": omitted,
        "source": "structured JSON facts only", "reference_paths_in_description": False,
        "reconstruction_is_prediction": False,
        "sharing_definition": facts["scope"]["sharing"],
    }


def _equal(a, b):
    if isinstance(a, dict):
        return isinstance(b, dict) and set(a) == set(b) and all(_equal(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, (float, int)) and not isinstance(a, bool):
        return isinstance(b, (float, int)) and abs(a - b) <= 2.e-6
    return a == b


def audit_readback(facts, request, mode="reconstruction"):
    """Compare the actual executable parser output with independently held facts."""
    expected = facts_request(facts, mode)
    checks = []

    def add(field, a, b):
        checks.append({"field": field, "match": _equal(a, b), "expected": a, "actual": b})

    for key in ("formula", "space_group", "crystal_system", "lattice", "site_counts_complete", "ordering",
                "inequivalent_site_counts", "shared_vertex_counts_complete", "shared_vertex_counts"):
        add(key, expected[key], request.get(key))
    for key, value in expected["cell"].items():
        add("cell." + key, value, request.get("cell", {}).get(key))
    actual_sites = {s["label"]: s for s in request["sites"]}
    add("site_labels", sorted(s["label"] for s in expected["sites"]), sorted(actual_sites))
    for site in expected["sites"]:
        actual = actual_sites.get(site["label"], {})
        for key, value in site.items():
            if key not in ("label", "coordinate_basis", "wyckoff_input", "wyckoff_letter"):
                add("sites." + site["label"] + "." + key, value, actual.get(key))
    for key in ("periodic_neighbors", "periodic_sharing"):
        if key in expected:
            add(key, expected[key], request.get(key))
        else:
            add(key + ".absent", True, not bool(request.get(key)))
    if mode == "modeling":
        add("coordinates.absent", True, not any("frac_coords" in s for s in request["sites"]))
        add("coordinate_reconstruction.absent", True, not request.get("explicit_coordinates", {}).get("usable", False))
    conflicts = request.get("extraction_conflicts", [])
    add("extraction_conflicts", [], conflicts)
    unread = [term for term in request.get('unverified_terms', [])
              if term.startswith('数值事实未读取:')]
    add('unread_numeric_facts', [], unread)
    return {"passed": all(x["match"] for x in checks), "check_count": len(checks),
            "failed_fields": [x["field"] for x in checks if not x["match"]], "checks": checks}


def audit_expression(facts, text, mode="reconstruction"):
    """Audit rendered values with the numeric reader alone, without semantics.

    This is a consistency audit, not an independent human language judgement.
    Its parser shares numeric grammar with the application. Stage 2 separately
    invokes the whole application and can expose semantic overwrites/conflicts.
    """
    from hybrid_text import SourceDocument, Claims, read_tables, read_cell
    from fact_text import read_fact_lines
    from modeling_input import empty_request
    doc = SourceDocument(text)
    claims = Claims(doc)
    r = empty_request(facts["formula"])
    r["sites"], _ = read_tables(doc, claims, r)
    r["site_counts_complete"] = bool(r["sites"])
    read_cell(doc, claims, r)
    # Header syntax is deliberate: do not use the legacy semantic parser to
    # validate a sentence generated by that same parser's normalizations.
    first = doc.lines[0]["text"] if doc.lines else ""
    sg = re.search(r"^(\S+) crystallizes in the (\w+) (\S+) space group \(No\. (\d+)\)", first)
    if sg:
        r.update(formula=sg[1], crystal_system=sg[2], space_group=int(sg[4]))
    metric = {}
    for line in doc.lines:
        if line["text"].startswith("Lattice:"):
            for key in METRIC_KEYS:
                m = re.search(rf"\b{key}\s*=\s*([-+\deE.]+)", line["text"])
                if m:
                    metric[key] = float(m[1])
    r["lattice"] = metric or None
    read_fact_lines(doc, claims, r)
    # Shapes are explicit words; validate their rendered noun independently
    # of the geometry classifier used by the main parser.
    for site in r["sites"]:
        display = re.sub(r"(\d+)$", r"(\1)", site["label"])
        sentence = next((ln["text"] for ln in doc.lines if ln["text"].startswith(display + " is ")), "")
        for key, noun in SHAPE_NOUN.items():
            if sentence.endswith(" " + noun + "."):
                site["shape"] = key
    result = audit_readback(facts, r, mode)
    result["scope"] = "deterministic numeric transcription and explicit shape words; shared numeric grammar, not an independent semantic oracle"
    return result


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
