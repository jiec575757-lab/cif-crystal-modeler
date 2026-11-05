#!/usr/bin/env python3
"""Fixed assistant-derived reference recipes, expanded by ASE, not the builder.

The current assistant has inspected the builder. These are transparent fixed
recipes and cross-implementation checks, not blind GPT-6-sol samples. Lattice
and internal parameters come from the same declared test input. Coordinates
below are crystallographic reference recipes, not copied from generated CIFs.
No code from cif_builder or prototype_library is imported or called.
"""
from __future__ import annotations

import argparse
import json
from io import BytesIO
from pathlib import Path

from ase.io import write
from ase.spacegroup import crystal
from describe import describe, extended_specs
from independent_reference import CASES, build_ase_structure


def recipes(spec):
    """Return independent asymmetric-site recipes in ASE origin choice 1."""
    p = spec.get("parameters", {})
    u, z, x = (p.get(key) for key in ("u", "z", "x"))
    name = spec["prototype"]
    fixed = {
        "simple_cubic": (["Po"], [(0, 0, 0)]),
        "bcc": (["Fe"], [(0, 0, 0)]),
        "fcc": (["Cu"], [(0, 0, 0)]),
        "hcp": (["Mg"], [(1/3, 2/3, 1/4)]),
        "diamond": (["Si"], [(0, 0, 0)]),
        "cscl": (["Cs", "Cl"], [(0, 0, 0), (1/2, 1/2, 1/2)]),
        "zincblende": (["Zn", "S"], [(0, 0, 0), (1/4, 1/4, 1/4)]),
        "antifluorite": (["Li", "O"], [(1/4, 1/4, 1/4), (0, 0, 0)]),
        "rutile": (["Ti", "O"], [(0, 0, 0), (u, u, 0)]),
        "anatase": (["Ti", "O"], [(0, 0, 0), (0, 0, z)]),
        "wurtzite": (["Zn", "O"], [(1/3, 2/3, 0), (1/3, 2/3, u)]),
        "nias": (["Ni", "As"], [(0, 0, 0), (1/3, 2/3, 1/4)]),
        "alb2": (["Mg", "B"], [(0, 0, 0), (1/3, 2/3, 1/2)]),
        "cdi2": (["Cd", "I"], [(0, 0, 0), (1/3, 2/3, z)]),
        "mos2_2h": (["Mo", "S"], [(1/3, 2/3, 1/4), (1/3, 2/3, z)]),
        "graphite": (["C", "C"], [(0, 0, 1/4), (1/3, 2/3, 1/4)]),
        "hexagonal_bn": (["B", "N"], [(1/3, 2/3, 1/4), (2/3, 1/3, 1/4)]),
        "reo3": (["Re", "O"], [(0, 0, 0), (1/2, 0, 0)]),
        "pyrite": (["Fe", "S"], [(0, 0, 0), (u, u, u)]),
        "cuprite": (["Cu", "O"], [(1/4, 1/4, 1/4), (0, 0, 0)]),
        "full_heusler": (["Co", "Mn", "Si"], [(1/4, 1/4, 1/4), (0, 0, 0), (1/2, 1/2, 1/2)]),
        "half_heusler": (["Ti", "Ni", "Sn"], [(0, 0, 0), (1/4, 1/4, 1/4), (1/2, 1/2, 1/2)]),
        "l10": (["Fe", "Pt"], [(0, 0, 0), (1/2, 1/2, 1/2)]),
        "l12": (["Au", "Cu"], [(0, 0, 0), (1/2, 1/2, 0)]),
        "corundum": (["Al", "O"], [(0, 0, z), (x, 0, 1/4)]),
        "calcite": (["Ca", "C", "O"], [(0, 0, 0), (0, 0, 1/4), (x, 0, 1/4)]),
        "delafossite": (["Cu", "Fe", "O"], [(0, 0, 0), (0, 0, 1/2), (0, 0, z)]),
    }
    if name == "spinel":
        # Standard origin-2 oxygen parameter is shifted by +1/8 into origin 1.
        return ["Mg", "Al", "O"], [(0, 0, 0), (5/8, 5/8, 5/8), (u+1/8,)*3]
    if name == "k2nif4":
        return ["La", "Ni", "O", "O"], [(0, 0, p["z_a"]), (0, 0, 0), (0, 1/2, 0), (0, 0, p["z_x"])]
    if name == "orthorhombic_perovskite":
        return ["Ca", "Ti", "O", "O"], [(p["x_a"], 1/4, p["z_a"]), (0, 0, 0),
                                            (p["x_x1"], 1/4, p["z_x1"]), (p["x_x2"], p["y_x2"], p["z_x2"])]
    return fixed[name]


def generate(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    originals = {case.name: case for case in CASES}
    records = []
    specs = extended_specs()
    for name, spec in specs.items():
        if name in originals:
            atoms = build_ase_structure(originals[name])
        else:
            cell = spec["lattice"]
            if isinstance(cell, (int, float)):
                cellpar = (cell, cell, cell, 90, 90, 90)
            else:
                a = cell["a"]
                cellpar = (a, cell.get("b", a), cell["c"], 90, 90,
                           120 if spec["space_group"] in {164, 166, 167, 186, 191, 194} else 90)
            symbols, basis = recipes(spec)
            atoms = crystal(symbols, basis=basis, spacegroup=spec["space_group"],
                            cellpar=cellpar, primitive_cell=False, symprec=1e-8, onduplicates="error")
        stream = BytesIO()
        write(stream, atoms, format="cif", wrap=True)
        path = output_dir / f"{name}.cif"
        header = ("# Fixed assistant-derived recipe; ASE symmetry expansion.\n"
                  "# Current assistant saw builder code; this is not a blind GPT-6-sol sample.\n"
                  "# Synthetic model/test input, not optimized or measured geometry.\n")
        path.write_text(header + stream.getvalue().decode("latin-1"), encoding="utf-8")
        records.append(dict(case=name, atom_count=len(atoms), path=str(path), spec=spec))
    (output_dir / "input_descriptions.json").write_text(json.dumps({name: describe(spec) for name, spec in specs.items()}, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    manifest = dict(source="current assistant fixed crystallographic recipes expanded independently with ASE",
                    blind_test=False, designated_gpt6sol_sampling=False, builder_imported=False,
                    builder_outputs_read=False, experimental_data=False, energy_relaxed=False,
                    reference_limit="Recipes were prepared after the current assistant inspected builder code. Tests cover declared geometries, not arbitrary free text or phase prediction.",
                    records=records)
    (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(f"Wrote {len(records)} fixed ASE reference CIFs to {output_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "reference" / "extended_ase")
    generate(parser.parse_args().output_dir)
