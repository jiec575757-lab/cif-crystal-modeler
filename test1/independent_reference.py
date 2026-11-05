#!/usr/bin/env python3
"""Generate independent full-cell CIF references with ASE.

This module is deliberately separate from :mod:`cif_builder`.  The reference
structures are expanded by ASE from crystallographic representative sites and
written as full conventional-cell atom lists.  No builder template or builder
output is read while making a reference.  The CIFs use a ``P 1`` metadata
header because every atom is written explicitly; the symmetry is recovered
from the coordinates by the comparison quality gate.

The command is deterministic and can be rerun to refresh
``test1/reference/independent``::

    python3 test1/independent_reference.py generate

The double-perovskite ``x=0.24`` case is an ideal synthetic coordinate test,
not an experimental structure.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

try:
    from ase import Atoms
    from ase.io import write
    from ase.spacegroup import crystal
except ImportError as exc:  # pragma: no cover - CLI environment guard
    raise SystemExit("ASE is required. Install it with: python -m pip install ase") from exc


ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "reference" / "independent"


@dataclass(frozen=True)
class ReferenceCase:
    """Description and independent crystallographic inputs for one case."""

    name: str
    formula: str
    description: str
    space_group_number: int
    space_group_symbol: str
    lattice_a: float
    symbols: tuple[str, ...]
    basis: tuple[tuple[float, float, float], ...]
    provenance: str = "ASE spacegroup.crystal full conventional cell"
    notes: str = ""

    @property
    def cellpar(self) -> tuple[float, float, float, float, float, float]:
        return (self.lattice_a, self.lattice_a, self.lattice_a, 90.0, 90.0, 90.0)


# Keep the representative positions explicit here.  They are independent
# input data, rather than copied from cif_builder.PROTOTYPES.
CASES: tuple[ReferenceCase, ...] = (
    ReferenceCase(
        name="Sr2MnSbO6",
        formula="Sr2MnSbO6",
        description=(
            "Sr2MnSbO6 is a cubic double perovskite in space group Fm-3m "
            "with a=8.0 Angstrom. Coordination numbers are Mn=6, Sb=6, "
            "Sr=12. The polyhedra are corner-sharing. The ordering is "
            "rock-salt ordered B-site. There is no octahedral tilting."
        ),
        space_group_number=225,
        space_group_symbol="Fm-3m",
        lattice_a=8.0,
        symbols=("Sr", "Mn", "Sb", "O"),
        basis=((0.25, 0.25, 0.25), (0.0, 0.0, 0.0), (0.5, 0.5, 0.5), (0.25, 0.0, 0.0)),
        notes="Ideal ordered double perovskite; a is a synthetic example value.",
    ),
    ReferenceCase(
        name="NaCl",
        formula="NaCl",
        description=(
            "NaCl crystallizes in space group Fm-3m with a=5.64 Angstrom. "
            "Na and Cl are six-coordinate."
        ),
        space_group_number=225,
        space_group_symbol="Fm-3m",
        lattice_a=5.64,
        symbols=("Na", "Cl"),
        basis=((0.0, 0.0, 0.0), (0.5, 0.5, 0.5)),
    ),
    ReferenceCase(
        name="MgO",
        formula="MgO",
        description=(
            "MgO crystallizes in space group Fm-3m with a=4.21 Angstrom. "
            "Mg and O are six-coordinate."
        ),
        space_group_number=225,
        space_group_symbol="Fm-3m",
        lattice_a=4.21,
        symbols=("Mg", "O"),
        basis=((0.0, 0.0, 0.0), (0.5, 0.5, 0.5)),
    ),
    ReferenceCase(
        name="SrTiO3",
        formula="SrTiO3",
        description=(
            "SrTiO3 is a cubic perovskite in space group Pm-3m with "
            "a=3.905 Angstrom. Sr is 12-coordinate; Ti is 6-coordinate; "
            "the octahedra are corner-sharing."
        ),
        space_group_number=221,
        space_group_symbol="Pm-3m",
        lattice_a=3.905,
        symbols=("Sr", "Ti", "O"),
        basis=((0.0, 0.0, 0.0), (0.5, 0.5, 0.5), (0.5, 0.5, 0.0)),
    ),
    ReferenceCase(
        name="CeO2",
        formula="CeO2",
        description=(
            "CeO2 is a fluorite structure in space group Fm-3m with "
            "a=5.411 Angstrom. Ce is 8-coordinate and O is 4-coordinate."
        ),
        space_group_number=225,
        space_group_symbol="Fm-3m",
        lattice_a=5.411,
        symbols=("Ce", "O"),
        basis=((0.0, 0.0, 0.0), (0.25, 0.25, 0.25)),
    ),
    ReferenceCase(
        name="CaF2",
        formula="CaF2",
        description=(
            "CaF2 is a fluorite structure in space group Fm-3m with "
            "a=5.462 Angstrom. Ca is 8-coordinate and F is 4-coordinate."
        ),
        space_group_number=225,
        space_group_symbol="Fm-3m",
        lattice_a=5.462,
        symbols=("Ca", "F"),
        basis=((0.0, 0.0, 0.0), (0.25, 0.25, 0.25)),
    ),
    ReferenceCase(
        name="Sr2MnSbO6_x024",
        formula="Sr2MnSbO6",
        description=(
            "Sr2MnSbO6 is a cubic double perovskite in space group Fm-3m "
            "with a=8.0 Angstrom and oxygen internal coordinate x=0.24. "
            "Sr is 12-coordinate; Mn and Sb are 6-coordinate and the "
            "octahedra are corner-sharing."
        ),
        space_group_number=225,
        space_group_symbol="Fm-3m",
        lattice_a=8.0,
        symbols=("Sr", "Mn", "Sb", "O"),
        basis=((0.25, 0.25, 0.25), (0.0, 0.0, 0.0), (0.5, 0.5, 0.5), (0.24, 0.0, 0.0)),
        notes="Synthetic free-oxygen-coordinate test (x=0.24), not experimental data.",
    ),
)


def case_map() -> dict[str, ReferenceCase]:
    return {case.name: case for case in CASES}


def build_ase_structure(case: ReferenceCase) -> Atoms:
    """Expand a case with ASE and assert basic independent input integrity."""

    if len(case.symbols) != len(case.basis):
        raise ValueError(f"{case.name}: symbols and basis lengths differ")
    atoms = crystal(
        symbols=list(case.symbols),
        basis=[tuple(coords) for coords in case.basis],
        spacegroup=case.space_group_number,
        cellpar=case.cellpar,
        primitive_cell=False,
        symprec=1.0e-8,
    )
    if atoms.cell.rank != 3:
        raise ValueError(f"{case.name}: ASE returned a non-periodic cell")
    return atoms


def _provenance_header(case: ReferenceCase, atom_count: int) -> str:
    notes = f"\n# Notes: {case.notes}" if case.notes else ""
    return (
        "# Independent reference generated by independent_reference.py\n"
        f"# Provenance: {case.provenance}\n"
        f"# Formula input: {case.formula}\n"
        f"# Requested space group: {case.space_group_symbol} (No. {case.space_group_number})\n"
        f"# Full conventional-cell atom count from ASE: {atom_count}"
        f"{notes}\n"
    )


def write_reference(case: ReferenceCase, output: Path) -> dict[str, Any]:
    """Write one ASE full-cell CIF and return a reproducibility record."""

    atoms = build_ase_structure(case)
    output.parent.mkdir(parents=True, exist_ok=True)
    # ASE's writer emits every expanded atom and a single P1 operation.  The
    # coordinates, cell and composition are the independent reference data;
    # the semantic comparator independently rediscovers the actual symmetry.
    temporary = output.with_suffix(output.suffix + ".tmp")
    write(str(temporary), atoms, format="cif", wrap=True)
    body = temporary.read_text(encoding="latin-1")
    temporary.unlink()
    output.write_text(_provenance_header(case, len(atoms)) + body, encoding="utf-8")
    return {
        "name": case.name,
        "path": str(output),
        "formula": case.formula,
        "requested_space_group": {
            "symbol": case.space_group_symbol,
            "number": case.space_group_number,
        },
        "lattice_a": case.lattice_a,
        "atom_count": len(atoms),
        "provenance": case.provenance,
        "notes": case.notes,
    }


def write_manifest(output_dir: Path, records: list[dict[str, Any]]) -> Path:
    manifest = output_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "generator": "test1/independent_reference.py",
                "method": "ASE spacegroup.crystal + full conventional-cell coordinates",
                "builder_used": False,
                "records": records,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest


def generate(output_dir: Path, names: Iterable[str] | None = None) -> list[dict[str, Any]]:
    selected = list(CASES if names is None else [case_map()[name] for name in names])
    records = [write_reference(case, output_dir / f"{case.name}.cif") for case in selected]
    write_manifest(output_dir, records)
    return records


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate independent ASE full-cell CIF references")
    sub = parser.add_subparsers(dest="command")
    generate_parser = sub.add_parser("generate", help="write independent reference CIFs")
    generate_parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    generate_parser.add_argument("--case", action="append", dest="cases", help="case name; repeatable")
    sub.add_parser("list", help="list available cases")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "list":
        for case in CASES:
            print(f"{case.name}\t{case.formula}\t{case.space_group_symbol}\ta={case.lattice_a:g}")
        return 0
    if args.command != "generate":
        parser.print_help()
        return 2
    try:
        records = generate(args.output_dir, args.cases)
    except (KeyError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"output_dir": str(args.output_dir), "records": records}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
