"""Regression and quality tests for the deterministic CIF builder.

The tests intentionally validate the expanded structure independently of the
builder's own report.  A syntactically readable CIF can still have incomplete
symmetry operations, a wrong atom count, or a wrong space group.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Structure
from pymatgen.io.cif import CifParser
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer


TEST_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))

import cif_builder  # noqa: E402
import describe as description_helper  # noqa: E402


FIXTURE_DIR = TEST_DIR / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def independent_nearest_shell(structure: Structure, element: str) -> dict[str, object]:
    """Return the first periodic shell by distance, independent of builder logic."""

    index = next(i for i, site in enumerate(structure) if str(site.specie) == element)
    neighbors = structure.get_neighbors(structure[index], 6.0)
    minimum = min(float(neighbor.nn_distance) for neighbor in neighbors)
    shell = [neighbor for neighbor in neighbors if abs(float(neighbor.nn_distance) - minimum) < 1e-5]
    counts: dict[str, int] = {}
    for neighbor in shell:
        species = str(neighbor.specie)
        counts[species] = counts.get(species, 0) + 1
    return {"count": len(shell), "distance": minimum, "neighbors": counts}


@pytest.mark.parametrize(
    ("fixture", "site_count", "space_group"),
    [
        ("sr2mnsbo6.json", 40, "Fm-3m"),
        ("nacl.json", 8, "Fm-3m"),
        ("srtio3.json", 5, "Pm-3m"),
        ("ceo2.json", 12, "Fm-3m"),
        ("caf2.json", 12, "Fm-3m"),
    ],
)
def test_structured_templates_expand_and_round_trip(fixture: str, site_count: int, space_group: str) -> None:
    spec = load_fixture(fixture)
    result = cif_builder.build(spec)

    assert len(result.structure) == site_count
    assert result.checks["formula_match"] is True
    assert result.checks["space_group_match"] is True
    assert result.checks["space_group_detected"] == space_group
    assert result.checks["round_trip"] == {
        "formula_match": True,
        "space_group_match": True,
        "site_count": site_count,
    }

    parsed = CifParser.from_str(result.cif_text).parse_structures(primitive=False)[0]
    assert len(parsed) == site_count
    analyzer = SpacegroupAnalyzer(parsed, symprec=1e-3, angle_tolerance=0.1)
    assert analyzer.get_space_group_symbol() == space_group
    assert StructureMatcher(primitive_cell=False, scale=False, ltol=1e-3, stol=1e-3, angle_tol=0.1).fit(
        result.structure, parsed
    )


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("sr2mnsbo6.json", {"Sr": (12, "O"), "Mn": (6, "O"), "Sb": (6, "O")}),
        ("nacl.json", {"Na": (6, "Cl"), "Cl": (6, "Na")}),
        ("srtio3.json", {"Sr": (12, "O"), "Ti": (6, "O")}),
        ("ceo2.json", {"Ce": (8, "O"), "O": (4, "Ce")}),
        ("caf2.json", {"Ca": (8, "F"), "F": (4, "Ca")}),
    ],
)
def test_first_shell_matches_requested_coordination(fixture: str, expected: dict[str, tuple[int, str]]) -> None:
    result = cif_builder.build(load_fixture(fixture))
    for element, (coordination, neighbor_element) in expected.items():
        shell = independent_nearest_shell(result.structure, element)
        assert shell["count"] == coordination
        assert shell["neighbors"] == {neighbor_element: coordination}


def test_sr2mnsbo6_description_extracts_constraints_and_builds() -> None:
    description = (WORKSPACE / "txt" / "Sr2MnSbO6").read_text(encoding="utf-8")
    spec = cif_builder.extract_description(description)

    assert spec["formula"] == "Sr2MnSbO6"
    assert spec["space_group"] == "Fm-3m"
    assert spec["prototype"] == "double_perovskite"
    assert spec["constraints"]["coordination"] == {"Sr": 12, "Mn": 6, "Sb": 6}
    assert spec["constraints"]["connectivity"] == "corner-sharing"
    assert spec["constraints"]["ordering"] == "rock-salt ordered B-site"
    assert spec["constraints"]["tilt"] == "none"

    result = cif_builder.build_from_description(description)
    assert len(result.structure) == 40
    assert result.checks["space_group_number_detected"] == 225
    assert any("lattice was not supplied" in warning for warning in result.warnings)


def test_description_with_explicit_lattice_has_no_lattice_default_warning() -> None:
    text = (
        "Sr2MnSbO6 is a cubic double perovskite in space group Fm-3m "
        "(No. 225), a=8.0 Angstrom. Sr is 12-coordinate; Mn and Sb are "
        "6-coordinate octahedral sites with corner-sharing Mn-O-Sb linkages."
    )
    result = cif_builder.build_from_description(text)
    assert result.spec["lattice"]["a"] == 8.0
    assert not any("lattice was not supplied" in warning for warning in result.warnings)
    assert result.checks["space_group_number_detected"] == 225


def test_description_extracts_low_symmetry_symbol_and_full_lattice() -> None:
    spec = cif_builder.extract_description(
        "La2NiO4 in space group P21/c, a=5.1, b=5.3, c=7.2, "
        "alpha=90, beta=108, gamma=90."
    )
    assert spec["space_group"] == "P12_1/c1"
    assert spec["lattice"] == {
        "a": 5.1,
        "b": 5.3,
        "c": 7.2,
        "alpha": 90.0,
        "beta": 108.0,
        "gamma": 90.0,
    }
    assert spec["prototype"] is None


def test_binary_oxide_natural_language_infers_rocksalt() -> None:
    result = cif_builder.build_from_description(
        "MgO crystallizes in space group Fm-3m with a=4.21 Angstrom."
    )
    assert len(result.structure) == 8
    assert result.spec["prototype"] == "rocksalt"
    assert result.checks["formula_match"] is True


def test_missing_information_is_rejected_for_unknown_prototype() -> None:
    with pytest.raises(cif_builder.ModelError, match="lattice parameters|underdetermined"):
        cif_builder.build({"formula": "Na3Ti2O8", "space_group": "I4/mmm"})


def test_inconsistent_coordination_is_rejected() -> None:
    spec = load_fixture("sr2mnsbo6.json")
    spec["constraints"]["coordination"]["Mn"] = 4
    with pytest.raises(cif_builder.ModelError, match="coordination"):
        cif_builder.build(spec)


@pytest.mark.parametrize("connectivity", ["edge-sharing", "face-sharing"])
def test_unimplemented_connectivity_is_rejected(connectivity: str) -> None:
    spec = load_fixture("sr2mnsbo6.json")
    spec["constraints"]["connectivity"] = connectivity
    with pytest.raises(cif_builder.ModelError, match="not implemented"):
        cif_builder.build(spec)


def test_invalid_space_group_is_rejected() -> None:
    with pytest.raises(cif_builder.ModelError, match="space group"):
        cif_builder.build({"formula": "NaCl", "space_group": "not-a-space-group", "prototype": "rocksalt", "lattice": 5.64})


def test_short_monoclinic_space_group_and_carbon_only_formula() -> None:
    result = cif_builder.build(
        {
            "formula": "C",
            "space_group": "P21/c",
            "lattice": {"a": 5.1, "b": 5.3, "c": 7.2, "alpha": 90, "beta": 108, "gamma": 90},
            "sites": [{"element": "C", "frac_coords": [0.123, 0.234, 0.345]}],
        }
    )
    assert len(result.structure) == 4
    assert result.spec["space_group"] == "P12_1/c1"
    assert result.checks["space_group_detected"] == "P12_1/c1"
    assert result.checks["space_group_number_detected"] == 14
    assert result.checks["formula_match"] is True


def test_malformed_coordination_constraint_is_rejected_cleanly() -> None:
    spec = load_fixture("nacl.json")
    spec["constraints"]["coordination"] = []
    with pytest.raises(cif_builder.ModelError, match="constraints.coordination"):
        cif_builder.build(spec)


def test_disordered_template_is_rejected_instead_of_silently_ordered() -> None:
    spec = load_fixture("sr2mnsbo6.json")
    spec["constraints"]["ordering"] = "disordered"
    with pytest.raises(cif_builder.ModelError, match="disordered|partially occupied"):
        cif_builder.build(spec)


def test_nonzero_tilt_template_is_rejected() -> None:
    spec = load_fixture("sr2mnsbo6.json")
    spec["constraints"]["tilt"] = "15 degrees"
    with pytest.raises(cif_builder.ModelError, match="tilting|low-symmetry"):
        cif_builder.build(spec)


def test_partial_occupancy_is_not_silently_ignored() -> None:
    spec = load_fixture("nacl.json")
    spec["sites"] = [
        {"element": "Na", "frac_coords": [0, 0, 0], "occupancy": 0.5},
        {"element": "Cl", "frac_coords": [0.5, 0.5, 0.5]},
    ]
    with pytest.raises(cif_builder.ModelError, match="partial occupancies"):
        cif_builder.build(spec)


def test_unicode_subscript_is_normalized_without_changing_formula() -> None:
    text = "Sr₂MnSbO₆ 立方双钙钛矿，空间群 Fm-3m，a=8.0 Å。"
    spec = cif_builder.extract_description(text)
    assert spec["formula"] == "Sr2MnSbO6"
    result = cif_builder.build_from_description(text)
    assert result.checks["formula_match"] is True
    assert result.checks["space_group_number_detected"] == 225


def test_generated_description_round_trips_explicit_constraints() -> None:
    source = load_fixture("sr2mnsbo6.json")
    description = description_helper.describe(source)
    spec = cif_builder.extract_description(description)
    assert spec["formula"] == "Sr2MnSbO6"
    assert spec["constraints"]["coordination"] == {"Mn": 6, "Sb": 6, "Sr": 12}
    assert spec["constraints"]["connectivity"] == "corner-sharing"
    assert spec["constraints"]["ordering"] == "rock-salt ordered B-site"
    assert spec["constraints"]["tilt"] == "none"


def test_raw_reference_cif_is_caught_by_independent_quality_gate() -> None:
    raw = WORKSPACE / "Sr2MnSbO6_ideal_Fm-3m.cif"
    if not raw.exists():
        pytest.skip("raw reference CIF is not present")
    structure = Structure.from_file(raw)
    analyzer = SpacegroupAnalyzer(structure, symprec=1e-3, angle_tolerance=0.1)
    # The original hand-written file is intentionally retained as a regression
    # fixture: it declares Fm-3m/Z=4 but omits two F-centering translations.
    assert len(structure) != 40 or analyzer.get_space_group_number() != 225
