"""Regression tests for the semantic CIF comparator."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pymatgen.core import Lattice, Structure
from pymatgen.io.cif import CifParser

TEST_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEST_DIR))

import cif_builder  # noqa: E402
import compare_structures  # noqa: E402


def _built_structure() -> Structure:
    spec = json.loads(
        (TEST_DIR / "fixtures" / "sr2mnsbo6.json").read_text(encoding="utf-8")
    )
    result = cif_builder.build(spec)
    return CifParser.from_str(result.cif_text).parse_structures(primitive=False)[0]


def test_identical_cifs_are_strictly_equal() -> None:
    structure = _built_structure()
    comparison = compare_structures.compare_structures(structure, structure)
    assert comparison["comparison"]["strict_equal"] is True
    assert comparison["comparison"]["semantic_match"] is True
    assert comparison["comparison"]["crystal_equivalent"] is True


def test_atom_order_does_not_change_semantic_result() -> None:
    structure = _built_structure()
    reordered = Structure.from_sites(list(reversed(structure.sites)))
    comparison = compare_structures.compare_structures(structure, reordered)
    assert comparison["comparison"]["strict_equal"] is True


def test_small_uniform_lattice_change_is_equivalent_but_not_strict() -> None:
    structure = _built_structure()
    expanded = structure.copy()
    expanded.scale_lattice(structure.lattice.volume * (8.01 / 8.0) ** 3)
    comparison = compare_structures.compare_structures(structure, expanded)
    assert comparison["comparison"]["strict_equal"] is False
    assert comparison["comparison"]["crystal_equivalent"] is True
    assert comparison["comparison"]["lattice_match"] is False


def test_large_cell_neighbor_search_remains_comparable() -> None:
    structure = _built_structure()
    enlarged = structure.copy()
    enlarged.scale_lattice(structure.lattice.volume * (20.0 / 8.0) ** 3)
    comparison = compare_structures.compare_structures(left=enlarged, right=enlarged)
    assert comparison["comparison"]["strict_equal"] is True
    assert comparison["comparison"]["topology_match"] is True


def test_different_space_group_is_not_crystal_equivalent() -> None:
    structure = _built_structure()
    # A formula-compatible but lower-symmetry structure should not be accepted
    # as the same crystal merely because a StructureMatcher can align atoms.
    altered = Structure.from_spacegroup(
        "P-1",
        structure.lattice,
        ["Sr", "Mn", "Sb", "O"],
        [[0.25, 0.25, 0.25], [0, 0, 0], [0.5, 0.5, 0.5], [0.25, 0, 0]],
    )
    comparison = compare_structures.compare_structures(structure, altered)
    assert comparison["comparison"]["space_group_match"] is False
    assert comparison["comparison"]["crystal_equivalent"] is False


def test_equivalent_orbit_representatives_are_stable_under_roundoff() -> None:
    base = Structure.from_spacegroup("Fd-3m", Lattice.cubic(8.0832), ["Mg", "Al", "O"],
                                    [[0, 0, 0], [.625]*3, [.386]*3])
    noisy = Structure(base.lattice, base.species,
                      [[float(x) + (-1 if i % 2 else 1)*1e-11 for x in site.frac_coords]
                       for i, site in enumerate(base)])
    result = compare_structures.compare_structures(base, noisy)
    assert result["comparison"]["strict_equal"]


def test_real_internal_coordinate_change_is_still_rejected() -> None:
    first = Structure.from_spacegroup("P6_3/mmc", Lattice.hexagonal(3.16, 12.3), ["Mo", "S"],
                                     [[1/3, 2/3, .25], [1/3, 2/3, .621]])
    changed = Structure.from_spacegroup("P6_3/mmc", first.lattice, ["Mo", "S"],
                                       [[1/3, 2/3, .25], [1/3, 2/3, .631]])
    result = compare_structures.compare_structures(first, changed)
    assert not result["comparison"]["strict_equal"]
    assert not result["comparison"]["wyckoff_and_coordinates_match"]
