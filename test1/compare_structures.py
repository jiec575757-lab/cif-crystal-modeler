#!/usr/bin/env python3
"""Compare two CIF structures by chemistry, symmetry, geometry and connectivity.

The report deliberately separates exact conventional-cell agreement from
StructureMatcher's more permissive crystal-equivalence test. CIF text order,
atom labels and symmetry-loop formatting are not used as comparison criteria.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

try:
    from pymatgen.analysis.structure_matcher import StructureMatcher
    from pymatgen.core import Structure
    from pymatgen.io.cif import CifParser
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    from pymatgen.symmetry.groups import SpaceGroup
except ImportError as exc:  # pragma: no cover - CLI environment guard
    raise SystemExit(
        "pymatgen is required. Install it with: python -m pip install pymatgen"
    ) from exc


class CompareError(ValueError):
    """Raised when either CIF cannot be parsed into a comparable structure."""


def _canonical_space_group_symbol(symbol: str) -> str:
    """Normalize short/full Hermann-Mauguin spellings before comparison."""

    try:
        return SpaceGroup(symbol).symbol
    except Exception:
        return symbol


def _load_structure(path: Path) -> tuple[Structure, list[str]]:
    if not path.is_file():
        raise CompareError(f"CIF file does not exist: {path}")
    try:
        parser = CifParser(path, occupancy_tolerance=1.0, check_cif=True)
        structures = parser.parse_structures(primitive=False, on_error="raise")
    except Exception as exc:
        raise CompareError(f"could not parse {path}: {exc}") from exc
    if not structures:
        raise CompareError(f"no structure found in {path}")
    warnings = list(getattr(parser, "warnings", []))
    if len(structures) > 1:
        warnings.append(
            f"{len(structures)} CIF data blocks contain structures; compared the first block"
        )
    return structures[0], warnings


def _species_signature(site: Any) -> tuple[tuple[str, float], ...]:
    """Return a stable element/occupancy label for ordered or mixed sites."""

    amounts = site.species.get_el_amt_dict()
    return tuple(sorted((str(element), round(float(amount), 6)) for element, amount in amounts.items()))


def _composition_summary(structure: Structure) -> dict[str, Any]:
    composition = structure.composition
    amounts = {str(el): float(amount) for el, amount in composition.get_el_amt_dict().items()}
    reduced_formula, factor = composition.get_reduced_formula_and_factor()
    return {
        "reduced_formula": reduced_formula,
        "element_amounts": dict(sorted((el, round(amount, 8)) for el, amount in amounts.items())),
        "site_count": len(structure),
        "atom_count": round(float(composition.num_atoms), 8),
        "formula_units_z": round(float(factor), 8),
    }


def _analyze(structure: Structure, symprec: float, angle_tolerance: float) -> dict[str, Any]:
    analyzer = SpacegroupAnalyzer(
        structure, symprec=symprec, angle_tolerance=angle_tolerance
    )
    symbol = _canonical_space_group_symbol(analyzer.get_space_group_symbol())
    number = int(analyzer.get_space_group_number())
    # Standardizing before extracting Wyckoff representatives avoids CIF atom
    # order and origin/axis conventions leaking into the orbit signature.
    standard = analyzer.get_conventional_standard_structure(
        international_monoclinic=True
    )
    standard_analyzer = SpacegroupAnalyzer(
        standard, symprec=symprec, angle_tolerance=angle_tolerance
    )
    symmetrized = standard_analyzer.get_symmetrized_structure()

    # Sort orbits by a stable semantic key, then use that order to label their
    # periodic connectivity. The lexicographically smallest orbit coordinate
    # is used as representative because CIF writers may choose any equivalent
    # atom as the asymmetric-unit representative.
    orbit_rows: list[dict[str, Any]] = []
    raw_groups = []
    for orbit_index, (indices, wyckoff) in enumerate(
        zip(symmetrized.equivalent_indices, symmetrized.wyckoff_symbols)
    ):
        indices = [int(index) for index in indices]
        first = standard[indices[0]]
        # Round before selecting the lexicographic representative. Otherwise
        # tiny ASE/CIF floating-point differences in x can select a different
        # symmetry-equivalent y/z, creating an artificial 0.27 discrepancy.
        coordinates = [
            tuple(round(float(x % 1.0), 8) % 1.0 for x in standard[index].frac_coords)
            for index in indices
        ]
        representative = min(coordinates)
        row = {
            "species": _species_signature(first),
            "multiplicity": len(indices),
            "wyckoff": str(wyckoff),
            "frac_coords": [round(value, 8) for value in representative],
        }
        raw_groups.append((indices, row))
        orbit_rows.append(row)

    orbit_rows.sort(
        key=lambda row: (
            row["species"], row["multiplicity"], row["wyckoff"], row["frac_coords"]
        )
    )
    # Give repeated sites of the same Wyckoff type stable labels. Coordinates
    # choose the ordinal, but are intentionally omitted from topology keys.
    bucket_counts: Counter[tuple[Any, ...]] = Counter()
    label_for_signature: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for row in orbit_rows:
        bucket = (row["species"], row["multiplicity"], row["wyckoff"])
        ordinal = bucket_counts[bucket]
        bucket_counts[bucket] += 1
        label = (*bucket, ordinal)
        label_for_signature[(bucket, tuple(row["frac_coords"]))] = label

    # Recover sorted orbit ids for the original symmetrized groups.
    sorted_orbit_id = {
        (row["species"], row["multiplicity"], row["wyckoff"], tuple(row["frac_coords"])): i
        for i, row in enumerate(orbit_rows)
    }
    index_to_orbit: dict[int, int] = {}
    orbit_representatives: list[tuple[int, dict[str, Any]]] = []
    for indices, row in raw_groups:
        coordinate_key = (
            row["species"], row["multiplicity"], row["wyckoff"], tuple(row["frac_coords"])
        )
        orbit_id = sorted_orbit_id[coordinate_key]
        for index in indices:
            index_to_orbit[index] = orbit_id
        orbit_representatives.append((orbit_id, row))

    # For each crystallographic orbit, record the first-shell counts by target
    # orbit. This is a compact periodic connectivity signature; distances are
    # reported separately and do not enter the topology equality test.
    topology: list[dict[str, Any]] = []
    for orbit_id, row in sorted(orbit_representatives):
        central_index = next(
            indices[0]
            for indices, candidate in raw_groups
            if candidate is row
        )
        central_site = standard[central_index]
        # The first shell is selected by its minimum distance below, so use a
        # generous adaptive cutoff rather than assuming every cell is a small
        # cubic prototype. This keeps comparison usable for large explicit
        # cells while retaining the same topology signature.
        cutoff = 8.0
        neighbors = standard.get_neighbors(central_site, cutoff)
        if not neighbors:
            for _ in range(8):
                cutoff *= 2.0
                neighbors = standard.get_neighbors(central_site, cutoff)
                if neighbors:
                    break
        if not neighbors:
            raise CompareError(
                f"could not determine a neighbor shell for orbit {row['species']} {row['wyckoff']}"
            )
        dmin = min(float(neighbor.nn_distance) for neighbor in neighbors)
        shell_tolerance = max(0.12, dmin * 0.08)
        first_shell = [
            neighbor
            for neighbor in neighbors
            if float(neighbor.nn_distance) <= dmin + shell_tolerance
        ]
        target_counts: Counter[int] = Counter(
            index_to_orbit[int(neighbor.index)] for neighbor in first_shell
        )
        topology.append(
            {
                "central_orbit": orbit_id,
                "species": row["species"],
                "multiplicity": row["multiplicity"],
                "wyckoff": row["wyckoff"],
                "first_shell_distance": round(dmin, 6),
                "neighbor_orbit_counts": [
                    {"orbit": int(target), "count": int(count)}
                    for target, count in sorted(target_counts.items())
                ],
            }
        )

    cell = structure.lattice
    return {
        "space_group": {"symbol": symbol, "number": number},
        "composition": _composition_summary(structure),
        "lattice": {
            "a": float(cell.a),
            "b": float(cell.b),
            "c": float(cell.c),
            "alpha": float(cell.alpha),
            "beta": float(cell.beta),
            "gamma": float(cell.gamma),
            "volume": float(cell.volume),
        },
        "wyckoff_orbits": orbit_rows,
        "topology": topology,
        "standard_structure": standard,
    }


def _fractional_distance(first: Iterable[float], second: Iterable[float]) -> float:
    deltas = []
    for left, right in zip(first, second):
        delta = float(left) - float(right)
        delta -= round(delta)
        deltas.append(abs(delta))
    return max(deltas)


def _compare_orbits(
    first: list[dict[str, Any]], second: list[dict[str, Any]], coordinate_tolerance: float
) -> dict[str, Any]:
    key_fields = ("species", "multiplicity", "wyckoff")

    def bucket(rows: list[dict[str, Any]]) -> dict[tuple[Any, ...], list[dict[str, Any]]]:
        result: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            key = tuple(
                tuple(tuple(pair) for pair in row[field]) if field == "species" else row[field]
                for field in key_fields
            )
            result[key].append(row)
        return result

    left_groups = bucket(first)
    right_groups = bucket(second)
    differences = []
    coordinate_deltas: list[float] = []
    all_keys = sorted(set(left_groups) | set(right_groups), key=repr)
    for key in all_keys:
        left_rows = list(left_groups.get(key, []))
        right_rows = list(right_groups.get(key, []))
        while left_rows and right_rows:
            left_row = left_rows.pop(0)
            closest_index = min(
                range(len(right_rows)),
                key=lambda i: _fractional_distance(
                    left_row["frac_coords"], right_rows[i]["frac_coords"]
                ),
            )
            right_row = right_rows.pop(closest_index)
            delta = _fractional_distance(left_row["frac_coords"], right_row["frac_coords"])
            coordinate_deltas.append(delta)
            if delta > coordinate_tolerance:
                differences.append(
                    {
                        "key": repr(key),
                        "left_coords": left_row["frac_coords"],
                        "right_coords": right_row["frac_coords"],
                        "max_fractional_delta": round(delta, 8),
                    }
                )
        for row in left_rows:
            differences.append({"key": repr(key), "only": "left", "orbit": row})
        for row in right_rows:
            differences.append({"key": repr(key), "only": "right", "orbit": row})
    return {
        "match": not differences,
        "coordinate_tolerance_fractional": coordinate_tolerance,
        "max_fractional_delta": round(max(coordinate_deltas, default=0.0), 8),
        "differences": differences,
    }


def _topology_signature(topology: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (
            tuple(tuple(item) for item in row["species"]),
            row["multiplicity"],
            row["wyckoff"],
            tuple(
                (item["orbit"], item["count"])
                for item in row["neighbor_orbit_counts"]
            ),
        )
        for row in topology
    ]


def compare_structures(
    left: Structure,
    right: Structure,
    *,
    symprec: float = 0.01,
    angle_tolerance: float = 5.0,
    length_tolerance: float = 0.001,
    angle_delta_tolerance: float = 0.01,
    coordinate_tolerance: float = 0.001,
    matcher_ltol: float = 0.2,
    matcher_stol: float = 0.3,
) -> dict[str, Any]:
    first = _analyze(left, symprec, angle_tolerance)
    second = _analyze(right, symprec, angle_tolerance)

    formula_match = (
        first["composition"]["reduced_formula"]
        == second["composition"]["reduced_formula"]
    )
    space_group_number_match = (
        first["space_group"]["number"] == second["space_group"]["number"]
    )
    space_group_symbol_match = (
        first["space_group"]["symbol"] == second["space_group"]["symbol"]
    )
    # Keep both checks visible: settings sharing an international number can
    # still use different axis/origin choices. The strict semantic result
    # requires the analyzed symbol as well as the number.
    space_group_match = space_group_number_match and space_group_symbol_match

    lattice_deltas = {}
    lattice_match = True
    for parameter in ("a", "b", "c"):
        delta = abs(first["lattice"][parameter] - second["lattice"][parameter])
        lattice_deltas[parameter] = round(delta, 8)
        lattice_match &= delta <= length_tolerance
    for parameter in ("alpha", "beta", "gamma"):
        delta = abs(first["lattice"][parameter] - second["lattice"][parameter])
        lattice_deltas[parameter] = round(delta, 8)
        lattice_match &= delta <= angle_delta_tolerance

    first_content = first["composition"]
    second_content = second["composition"]
    site_count_match = first_content["site_count"] == second_content["site_count"]
    atom_count_match = math.isclose(
        first_content["atom_count"], second_content["atom_count"], abs_tol=1e-8
    )
    z_match = math.isclose(
        first_content["formula_units_z"],
        second_content["formula_units_z"],
        abs_tol=1e-8,
    )

    orbit_comparison = _compare_orbits(
        first["wyckoff_orbits"], second["wyckoff_orbits"], coordinate_tolerance
    )
    topology_match = _topology_signature(first["topology"]) == _topology_signature(
        second["topology"]
    )

    semantic_match = all(
        (
            formula_match,
            space_group_match,
            lattice_match,
            site_count_match,
            atom_count_match,
            z_match,
            orbit_comparison["match"],
        )
    )

    try:
        matcher = StructureMatcher(
            ltol=matcher_ltol,
            stol=matcher_stol,
            angle_tol=angle_tolerance,
            primitive_cell=True,
            scale=True,
            attempt_supercell=True,
        )
        matcher_match = bool(matcher.fit(left, right))
    except Exception as exc:
        matcher_match = False
        matcher_error = str(exc)
    else:
        matcher_error = None

    strict_equal = all((semantic_match, topology_match, matcher_match))
    crystal_equivalent = all(
        (formula_match, space_group_number_match, topology_match, matcher_match)
    )

    def round_lattice(values: dict[str, float]) -> dict[str, float]:
        return {key: round(float(value), 8) for key, value in values.items()}

    return {
        "comparison": {
            "strict_equal": bool(strict_equal),
            "crystal_equivalent": bool(crystal_equivalent),
            "semantic_match": bool(semantic_match),
            "structure_matcher_equivalent": matcher_match,
            "formula_match": formula_match,
            "space_group_match": space_group_match,
            "space_group_number_match": space_group_number_match,
            "space_group_symbol_match": space_group_symbol_match,
            "lattice_match": bool(lattice_match),
            "site_count_match": site_count_match,
            "atom_count_match": atom_count_match,
            "z_match": z_match,
            "wyckoff_and_coordinates_match": orbit_comparison["match"],
            "topology_match": topology_match,
        },
        "left": {
            "space_group": first["space_group"],
            "composition": first_content,
            "lattice": round_lattice(first["lattice"]),
            "wyckoff_orbits": first["wyckoff_orbits"],
            "topology": first["topology"],
        },
        "right": {
            "space_group": second["space_group"],
            "composition": second_content,
            "lattice": round_lattice(second["lattice"]),
            "wyckoff_orbits": second["wyckoff_orbits"],
            "topology": second["topology"],
        },
        "differences": {
            "lattice_absolute_deltas": lattice_deltas,
            "wyckoff_orbit_comparison": orbit_comparison,
            "structure_matcher_error": matcher_error,
        },
        "tolerances": {
            "symprec_angstrom": symprec,
            "angle_tolerance_degrees_for_symmetry": angle_tolerance,
            "length_angstrom": length_tolerance,
            "angle_degrees": angle_delta_tolerance,
            "fractional_coordinate": coordinate_tolerance,
            "structure_matcher_ltol": matcher_ltol,
            "structure_matcher_stol": matcher_stol,
        },
    }


def human_report(result: dict[str, Any], left_name: str, right_name: str) -> str:
    checks = result["comparison"]
    left = result["left"]
    right = result["right"]
    deltas = result["differences"]["lattice_absolute_deltas"]

    def mark(value: bool) -> str:
        return "PASS" if value else "DIFF"

    lines = [
        f"CIF comparison: {left_name}  <->  {right_name}",
        f"Strict conventional-cell equality: {mark(checks['strict_equal'])}",
        f"Crystal equivalence (StructureMatcher + chemistry/symmetry/topology): {mark(checks['crystal_equivalent'])}",
        f"Semantic metadata/geometry equality: {mark(checks['semantic_match'])}",
        "",
        "Checks:",
        f"  Reduced formula: {left['composition']['reduced_formula']} / {right['composition']['reduced_formula']} [{mark(checks['formula_match'])}]",
        f"  Space group: {left['space_group']['symbol']} ({left['space_group']['number']}) / {right['space_group']['symbol']} ({right['space_group']['number']}) [{mark(checks['space_group_match'])}]",
        f"  Lattice: [{mark(checks['lattice_match'])}], absolute deltas = {deltas}",
        f"  Site count: {left['composition']['site_count']} / {right['composition']['site_count']} [{mark(checks['site_count_match'])}]",
        f"  Atom count: {left['composition']['atom_count']} / {right['composition']['atom_count']} [{mark(checks['atom_count_match'])}]",
        f"  Z: {left['composition']['formula_units_z']} / {right['composition']['formula_units_z']} [{mark(checks['z_match'])}]",
        f"  Wyckoff orbits and standard coordinates: [{mark(checks['wyckoff_and_coordinates_match'])}]",
        f"  First-shell periodic connectivity: [{mark(checks['topology_match'])}]",
        f"  pymatgen StructureMatcher: [{mark(checks['structure_matcher_equivalent'])}]",
        "",
        "Wyckoff orbit summaries:",
    ]
    for side, info in (("left", left), ("right", right)):
        orbit_text = ", ".join(
            f"{row['species']} {row['wyckoff']} (multiplicity {row['multiplicity']}) @ {tuple(row['frac_coords'])}"
            for row in info["wyckoff_orbits"]
        )
        lines.append(f"  {side}: {orbit_text}")
    if not checks["wyckoff_and_coordinates_match"]:
        lines.extend(["", "Wyckoff/coordinate differences:"])
        for difference in result["differences"]["wyckoff_orbit_comparison"]["differences"]:
            lines.append(f"  {difference}")
    if result["differences"].get("structure_matcher_error"):
        lines.extend(["", "StructureMatcher error:", f"  {result['differences']['structure_matcher_error']}"])
    return "\n".join(lines)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare two CIFs by formula, symmetry, lattice, Wyckoff sites and periodic topology"
    )
    parser.add_argument("left", type=Path, help="reference/first CIF")
    parser.add_argument("right", type=Path, help="candidate/second CIF")
    parser.add_argument("--json", type=Path, help="write detailed JSON comparison")
    parser.add_argument("--report", type=Path, help="write the human-readable report")
    parser.add_argument("--symprec", type=float, default=0.01)
    parser.add_argument("--angle-tolerance", type=float, default=5.0)
    parser.add_argument("--length-tol", type=float, default=0.001, help="lattice length tolerance in Angstrom")
    parser.add_argument("--angle-delta-tol", type=float, default=0.01, help="lattice angle tolerance in degrees")
    parser.add_argument("--coordinate-tol", type=float, default=0.001, help="standard fractional-coordinate tolerance")
    parser.add_argument("--matcher-ltol", type=float, default=0.2)
    parser.add_argument("--matcher-stol", type=float, default=0.3)
    parser.add_argument("--fail-on-difference", action="store_true", help="return status 1 unless strict_equal is true")
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        left, left_warnings = _load_structure(args.left)
        right, right_warnings = _load_structure(args.right)
        result = compare_structures(
            left,
            right,
            symprec=args.symprec,
            angle_tolerance=args.angle_tolerance,
            length_tolerance=args.length_tol,
            angle_delta_tolerance=args.angle_delta_tol,
            coordinate_tolerance=args.coordinate_tol,
            matcher_ltol=args.matcher_ltol,
            matcher_stol=args.matcher_stol,
        )
    except (OSError, ValueError, CompareError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    result["input_warnings"] = {"left": left_warnings, "right": right_warnings}
    report_text = human_report(result, str(args.left), str(args.right))
    print(report_text)
    for side, warnings in result["input_warnings"].items():
        for warning in warnings:
            print(f"Warning ({side}): {warning}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report_text + "\n", encoding="utf-8")
    return 1 if args.fail_on_difference and not result["comparison"]["strict_equal"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
