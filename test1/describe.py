#!/usr/bin/env python3
"""Create deterministic natural-language descriptions from JSON fixtures.

The generated text is intentionally plain and stable.  It is useful for
testing the natural-language input path against the same structured model.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def simple_specs() -> dict[str, dict]:
    """Small synthetic benchmark suite; parameters are illustrative inputs."""
    definitions = [
        ("Sr2MnSbO6", "Sr2MnSbO6", "double_perovskite", "Fm-3m", 8.0, {"Sr": 12, "Mn": 6, "Sb": 6}),
        ("NaCl", "NaCl", "rocksalt", "Fm-3m", 5.64, {"Na": 6, "Cl": 6}),
        ("MgO", "MgO", "rocksalt", "Fm-3m", 4.21, {"Mg": 6, "O": 6}),
        ("SrTiO3", "SrTiO3", "perovskite", "Pm-3m", 3.905, {"Sr": 12, "Ti": 6}),
        ("CeO2", "CeO2", "fluorite", "Fm-3m", 5.411, {"Ce": 8, "O": 4}),
        ("CaF2", "CaF2", "fluorite", "Fm-3m", 5.462, {"Ca": 8, "F": 4}),
        ("Sr2MnSbO6_x024", "Sr2MnSbO6", "double_perovskite", "Fm-3m", 8.0, {"Sr": 12, "Mn": 6, "Sb": 6}),
    ]
    suite = {}
    for name, formula, prototype, sg, a, coordination in definitions:
        spec = {"formula": formula, "prototype": prototype, "space_group": sg, "lattice": a, "constraints": {"coordination": coordination}}
        if prototype in {"perovskite", "double_perovskite"}:
            spec["constraints"].update(connectivity="corner-sharing", tilt="none")
        if prototype == "perovskite":
            spec["element_roles"] = {"Sr": "A", "Ti": "B", "O": "X"}
        if prototype == "double_perovskite":
            spec["oxygen_x"] = .24 if name.endswith("x024") else .25
            spec["element_roles"] = {"Sr": "A", "Mn": "B1", "Sb": "B2", "O": "X"}
            spec["constraints"]["ordering"] = "rock-salt ordered B-site"
        suite[name] = spec
    return suite


def extended_specs() -> dict[str, dict]:
    """One specified geometry per supported family, plus the original 7 cases.

    Values are modeling/test inputs, not a collection of measured structures.
    This generator never reads builder output or the prototype implementation.
    """
    suite = simple_specs()
    rows = [
        ("Po_sc", "Po", "simple_cubic", 221, 3.35, None),
        ("Fe_bcc", "Fe", "bcc", 229, 2.87, None),
        ("Cu_fcc", "Cu", "fcc", 225, 3.615, None),
        ("Mg_hcp", "Mg", "hcp", 194, {"a": 3.21, "c": 5.21}, None),
        ("Si_diamond", "Si", "diamond", 227, 5.431, None),
        ("CsCl", "CsCl", "cscl", 221, 4.123, None),
        ("ZnS_zincblende", "ZnS", "zincblende", 216, 5.409, None),
        ("Li2O", "Li2O", "antifluorite", 225, 4.62, None),
        ("TiO2_rutile", "TiO2", "rutile", 136, {"a": 4.594, "c": 2.959}, {"u": .305}),
        ("TiO2_anatase", "TiO2", "anatase", 141, {"a": 3.785, "c": 9.514}, {"z": .208}),
        ("ZnO_wurtzite", "ZnO", "wurtzite", 186, {"a": 3.2495, "c": 5.2069}, {"u": .382}),
        ("NiAs", "NiAs", "nias", 194, {"a": 3.62, "c": 5.03}, None),
        ("MgB2", "MgB2", "alb2", 191, {"a": 3.086, "c": 3.524}, None),
        ("CdI2", "CdI2", "cdi2", 164, {"a": 4.25, "c": 6.86}, {"z": .25}),
        ("MoS2_2H", "MoS2", "mos2_2h", 194, {"a": 3.16, "c": 12.30}, {"z": .621}),
        ("C_graphite", "C", "graphite", 194, {"a": 2.46, "c": 6.708}, None),
        ("BN_hexagonal", "BN", "hexagonal_bn", 194, {"a": 2.504, "c": 6.66}, None),
        ("ReO3", "ReO3", "reo3", 221, 3.748, None),
        ("FeS2_pyrite", "FeS2", "pyrite", 205, 5.417, {"u": .385}),
        ("Cu2O", "Cu2O", "cuprite", 224, 4.27, None),
        ("MgAl2O4", "MgAl2O4", "spinel", 227, 8.0832, {"u": .261}),
        ("Co2MnSi", "Co2MnSi", "full_heusler", 225, 5.65, None),
        ("TiNiSn", "TiNiSn", "half_heusler", 216, 6.11, None),
        ("FePt_L10", "FePt", "l10", 123, {"a": 2.80, "c": 3.67}, None),
        ("Cu3Au_L12", "Cu3Au", "l12", 221, 3.75, None),
        ("Al2O3_corundum", "Al2O3", "corundum", 167, {"a": 4.759, "c": 12.991}, {"z": .3522, "x": .306}),
        ("CaCO3_calcite", "CaCO3", "calcite", 167, {"a": 4.99, "c": 17.06}, {"x": .256}),
        ("CuFeO2", "CuFeO2", "delafossite", 166, {"a": 3.03, "c": 17.1}, {"z": .11}),
        ("La2NiO4", "La2NiO4", "k2nif4", 139, {"a": 3.85, "c": 12.6}, {"z_a": .36, "z_x": .18}),
        ("CaTiO3_Pnma", "CaTiO3", "orthorhombic_perovskite", 62,
         {"a": 5.4, "b": 7.6, "c": 5.45},
         {"x_a": .02, "z_a": .99, "x_x1": .49, "z_x1": .08, "x_x2": .28, "y_x2": .04, "z_x2": .72}),
    ]
    for name, formula, family, sg, lattice, parameters in rows:
        suite[name] = dict(formula=formula, prototype=family, space_group=sg, lattice=lattice)
        if parameters:
            suite[name]["parameters"] = parameters
    # Role assignments avoid ambiguities among equal-stoichiometry cations.
    for name, roles in {
        "CsCl": {"A": "Cs", "B": "Cl"}, "ZnS_zincblende": {"A": "Zn", "X": "S"},
        "ZnO_wurtzite": {"A": "Zn", "X": "O"}, "NiAs": {"A": "Ni", "X": "As"},
        "BN_hexagonal": {"A": "B", "X": "N"}, "Co2MnSi": {"A": "Co", "B": "Mn", "X": "Si"},
        "TiNiSn": {"A": "Ti", "B": "Ni", "X": "Sn"}, "FePt_L10": {"A": "Fe", "B": "Pt"},
        "Cu3Au_L12": {"A": "Au", "B": "Cu"}, "CaCO3_calcite": {"A": "Ca", "B": "C", "X": "O"},
        "CuFeO2": {"A": "Cu", "B": "Fe", "X": "O"},
        "CaTiO3_Pnma": {"A": "Ca", "B": "Ti", "X": "O"},
    }.items():
        suite[name]["role_elements"] = roles
    for name, center, ligand, cutoff, coordination, sharing in [
        ("TiO2_rutile", "Ti", "O", 2.2, 6, "corner-sharing+edge-sharing"),
        ("TiO2_anatase", "Ti", "O", 2.1, 6, "edge-sharing"),
        ("ZnO_wurtzite", "Zn", "O", 2.1, 4, None),
        ("NiAs", "Ni", "As", 2.6, 6, "face-sharing"),
        ("CdI2", "Cd", "I", 3.1, 6, "edge-sharing"),
        ("Al2O3_corundum", "Al", "O", 2.1, 6, "face-sharing"),
    ]:
        suite[name]["constraints"] = dict(coordination={center: coordination},
                                          coordination_cutoff={center: cutoff},
                                          coordination_neighbors={center: ligand})
        if sharing:
            suite[name]["constraints"]["connectivity"] = sharing
    return suite


def describe(spec: dict) -> str:
    formula = spec["formula"]
    sg = spec["space_group"]
    prototype = spec.get("prototype") or ""
    lattice = spec.get("lattice")
    structure_name = prototype.replace('_', ' ') if prototype else "specified-site"
    lines = [f"Chemical formula is {formula}. It has a {structure_name} structure in space group {sg}."]
    if lattice:
        if isinstance(lattice, (int, float)):
            lines.append(f"The cubic lattice parameter is a={float(lattice):.4f} Angstrom.")
        elif isinstance(lattice, dict):
            if "a" not in lattice:
                raise ValueError("lattice mapping must contain a")
            a = float(lattice["a"])
            if (all(abs(float(lattice.get(key, a)) - a) < 1e-10 for key in ("b", "c"))
                    and all(abs(float(lattice.get(key, 90)) - 90) < 1e-10 for key in ("alpha", "beta", "gamma"))):
                lines.append(f"The cubic lattice parameter is a={a:.4f} Angstrom.")
            else:
                lines.append("The lattice parameters are " + ", ".join(f"{key}={value}" for key, value in lattice.items()) + ".")
        else:
            raise ValueError("lattice must be a number or a mapping")
    if spec.get("oxygen_x") is not None:
        lines.append(f"The oxygen 24e internal parameter is oxygen_x={spec['oxygen_x']} (x,0,0).")
    if spec.get("element_roles"):
        lines.append("Element roles are " + ", ".join(f"{element} role {role}" for element, role in spec["element_roles"].items()) + ".")
    if spec.get("role_elements"):
        lines.append("role_elements: " + ", ".join(f"{role}={element}" for role, element in spec["role_elements"].items()) + ";")
    if spec.get("prototype_map"):
        lines.append("prototype_map: " + ", ".join(f"{source}={target}" for source, target in spec["prototype_map"].items()) + ";")
    if spec.get("parameters"):
        lines.append("parameters: " + ", ".join(f"{key}={value}" for key, value in spec["parameters"].items()) + ";")
    for site in spec.get("sites", []):
        coords = ", ".join(str(value) for value in site["frac_coords"])
        label = site.get("label", site["element"])
        statement = f"Site {label}: {site['element']} fractional coordinates ({coords})"
        if site.get("wyckoff"):
            statement += f" Wyckoff {site['wyckoff']}"
        lines.append(statement + ".")
    constraints = spec.get("constraints", {})
    cn = constraints.get("coordination", {})
    if cn:
        lines.append("Coordination numbers are " + ", ".join(f"{element}={value}" for element, value in sorted(cn.items())) + ".")
    cutoff = constraints.get("coordination_cutoff")
    if isinstance(cutoff, (int, float)):
        lines.append(f"The coordination_cutoff={cutoff} Angstrom.")
    elif isinstance(cutoff, dict):
        lines.append("coordination_cutoffs: " + ", ".join(f"{element}={value}" for element, value in cutoff.items()) + ";")
    if constraints.get("coordination_neighbors"):
        lines.append("coordination_neighbors: " + ", ".join(f"{element}={neighbor}" for element, neighbor in constraints["coordination_neighbors"].items()) + ";")
    if constraints.get("connectivity"):
        lines.append(f"The polyhedra are {constraints['connectivity']}.")
    if constraints.get("ordering"):
        lines.append(f"The ordering is {constraints['ordering']}.")
    if constraints.get("tilt") == "none":
        lines.append("There is no octahedral tilting.")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a stable structure description from a JSON spec")
    parser.add_argument("config", type=Path, nargs="?")
    parser.add_argument("--suite", action="store_true", help="生成七个简单合成测试案例的描述 JSON")
    parser.add_argument("--extended", action="store_true", help="生成覆盖 34 个参数化结构族的 37 个测试案例")
    parser.add_argument("--txt-dir", type=Path, help="逐个保存真实 txt 输入文件")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--specs-output", type=Path, help="同时保存 --suite 的结构化输入")
    args = parser.parse_args()
    if args.suite or args.extended:
        if args.config:
            parser.error("--suite 与单个配置路径不能同时使用")
        specs = extended_specs() if args.extended else simple_specs()
        if args.txt_dir:
            args.txt_dir.mkdir(parents=True, exist_ok=True)
            for name, spec in specs.items():
                (args.txt_dir / f"{name}.txt").write_text(describe(spec) + "\n", encoding="utf-8")
        text = json.dumps({name: describe(spec) for name, spec in specs.items()}, ensure_ascii=False, indent=2)
        if args.specs_output:
            args.specs_output.parent.mkdir(parents=True, exist_ok=True)
            args.specs_output.write_text(json.dumps(specs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        if not args.config:
            parser.error("请提供 JSON 配置或 --suite")
        text = describe(json.loads(args.config.read_text(encoding="utf-8")))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
