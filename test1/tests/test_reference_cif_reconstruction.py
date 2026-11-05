"""Regression tests for user supplied reference CIF reconstruction.

The reference path is deliberately tested separately from the database
reference policy: a user supplied, same-composition CIF is the authoritative
geometry for that run, while the description remains a set of checks.
"""

from pathlib import Path

import numpy as np
import pytest
from pymatgen.core import Lattice, Structure

from cif_modeler import generate
from candidate_policy import geometry_sanity
from symmetry_export import geometry_difference


ROOT = Path(__file__).resolve().parents[1]
UNSAFE_REFERENCE = ROOT / "reference" / "extended_ase" / "CaTiO3_Pnma.cif"
WRONG_FORMULA_REFERENCE = ROOT / "reference" / "extended_ase" / "NaCl.cif"


@pytest.fixture
def reference_cif(tmp_path):
    # The old synthetic catalogue entry places Ti on 4a instead of 4b,
    # producing a 1.90 Å Ca--Ti separation. Coordinate preservation must be
    # tested with a plausible input, without relaxing the admission floor.
    structure = Structure.from_spacegroup(
        "Pnma", Lattice.orthorhombic(5.4, 7.6, 5.45),
        ["Ca", "Ti", "O", "O"],
        [[.02, .25, .99], [0, 0, .5], [.49, .25, .08], [.28, .04, .72]],
    )
    assert geometry_sanity(structure)["passed"]
    path = tmp_path / "plausible_CaTiO3_reference.cif"
    structure.to(filename=path)
    return path


def run_with_reference(tmp_path, text, reference):
    return generate(
        text,
        output_dir=tmp_path / "output",
        reference_cif=reference,
        database_dir=tmp_path / "empty_database",
        search=False,
        execution="inprocess",
    )


def test_same_composition_reference_preserves_lattice_sites_and_coordinates(tmp_path, reference_cif):
    expected = Structure.from_file(reference_cif)
    result = run_with_reference(
        tmp_path,
        "CaTiO3 crystallizes in the orthorhombic Pnma space group (No. 62).",
        reference_cif,
    )
    actual = Structure.from_file(result.cif_path)

    assert result.report["selected_source"] == "user-provided reference CIF reconstruction"
    assert result.report["selection"]["source_stage"] == "user_reference_coordinates"
    assert len(actual) == len(expected)
    assert actual.composition.almost_equals(expected.composition)
    assert np.allclose(actual.lattice.matrix, expected.lattice.matrix, atol=1e-10, rtol=0)
    # An asymmetric-unit CIF expands atoms in symmetry-operation order.
    # Compare a bijective periodic mapping, preserving species and occupancy.
    difference = geometry_difference(expected, actual)
    assert difference['site_count_preserved']
    assert difference['max_site_displacement_A'] < 1e-8
    assert result.report["stages"][0]["geometry_preserved"] is True


def test_text_conflicts_are_reported_without_overwriting_reference_geometry(tmp_path, reference_cif):
    expected = Structure.from_file(reference_cif)
    result = run_with_reference(
        tmp_path,
        "CaTiO3 crystallizes in the triclinic P1 space group (No. 1), a=100 Å.",
        reference_cif,
    )
    actual = Structure.from_file(result.cif_path)

    assert result.report["selected_source"] == "user-provided reference CIF reconstruction"
    assert result.report["selection"]["kind"] == "reference_with_text_conflict"
    assert {item["constraint"] for item in result.report["unmet_constraints"]} >= {
        "space_group",
        "lattice.a",
    }
    assert np.allclose(actual.lattice.matrix, expected.lattice.matrix, atol=1e-10, rtol=0)
    assert geometry_difference(expected, actual)['max_site_displacement_A'] < 1e-8


def test_mismatched_reference_formula_is_rejected_and_fallback_is_used(tmp_path):
    result = run_with_reference(
        tmp_path,
        "CaTiO3 crystallizes in the orthorhombic Pnma space group (No. 62).",
        WRONG_FORMULA_REFERENCE,
    )

    assert result.report["selected_source"] != "user-provided reference CIF reconstruction"
    assert result.report["stages"][0]["loaded"] is False
    assert "化学计量" in result.report["stages"][0]["error"]
    assert Structure.from_file(result.cif_path).composition.reduced_formula == "CaTiO3"


def test_unsafe_user_reference_cannot_bypass_distance_admission(tmp_path):
    assert not geometry_sanity(Structure.from_file(UNSAFE_REFERENCE))["passed"]
    result = run_with_reference(
        tmp_path,
        "CaTiO3 crystallizes in the orthorhombic Pnma space group (No. 62).",
        UNSAFE_REFERENCE,
    )
    assert result.report["selected_source"] != "user-provided reference CIF reconstruction"
    assert any("过近原子" in q.get("error", "") for q in result.report["stages"])
    assert geometry_sanity(Structure.from_file(result.cif_path))["passed"]
