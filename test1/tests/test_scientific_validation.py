"""Focused regression tests for crystallographic quality gates.

These tests exercise checks that are easy to miss when a CIF is merely
syntactically readable: the double-perovskite internal coordinate, role
directed connectivity, all symmetry-expanded environments, Wyckoff labels,
and periodic overlaps.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


TEST_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEST_DIR))

import cif_builder  # noqa: E402


FIXTURE = TEST_DIR / "fixtures" / "sr2mnsbo6.json"


def load_spec() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_double_perovskite_default_internal_coordinate_is_explicit() -> None:
    result = cif_builder.build(load_spec())

    assert result.spec["oxygen_x"] == pytest.approx(0.25)
    assert any("oxygen_x" in warning for warning in result.warnings)
    assert result.checks["space_group_number_detected"] == 225
    assert result.checks["constraint_checks"]["connectivity"]["corner_bridge_match"]


def test_distorted_24e_coordinate_preserves_symmetry_and_connectivity() -> None:
    spec = load_spec()
    spec["oxygen_x"] = 0.24
    result = cif_builder.build(spec)

    assert len(result.structure) == 40
    assert result.checks["space_group_detected"] == "Fm-3m"
    assert result.checks["space_group_number_detected"] == 225
    assert result.checks["constraint_checks"]["connectivity"]["corner_bridge_match"]
    assert {item["actual"] for item in result.checks["wyckoff_checks"]} == {"8c", "4a", "4b", "24e"}

    # The two B-X distances split when x != 1/4; role-directed connectivity
    # must still find both B neighbours instead of using the global shell.
    bridge = result.checks["constraint_checks"]["connectivity"]["bridge_checks"][0]
    distances = {item["distance"] for item in bridge["neighbors"]}
    assert len(distances) == 2


def test_explicit_element_roles_allow_a_site_substitution() -> None:
    spec = load_spec()
    spec["formula"] = "Ba2MnSbO6"
    spec["element_roles"] = {"Ba": "A", "Mn": "B1", "Sb": "B2", "O": "X"}
    spec["constraints"]["coordination"]["Ba"] = spec["constraints"]["coordination"].pop("Sr")
    result = cif_builder.build(spec)

    assert result.checks["formula_match"]
    connectivity = result.checks["constraint_checks"]["connectivity"]
    assert connectivity["bridge_element"] == "O"
    assert connectivity["b_elements"] == ["Mn", "Sb"]


def test_explicit_coordination_cutoff_is_reported_and_used() -> None:
    spec = load_spec()
    spec["oxygen_x"] = 0.24
    spec["constraints"]["coordination_cutoff"] = {"Mn": 2.0, "Sb": 2.2}
    result = cif_builder.build(spec)

    checks = result.checks["coordination_constraints"]
    assert checks["Mn"]["cutoff"] == pytest.approx(2.0)
    assert checks["Sb"]["cutoff"] == pytest.approx(2.2)
    assert checks["Mn"]["method"] == "explicit-cutoff"
    assert checks["Sb"]["method"] == "explicit-cutoff"


def test_coordination_report_checks_every_expanded_site() -> None:
    spec = load_spec()
    result = cif_builder.build(spec)

    for element, expected_site_count in (("Sr", 8), ("Mn", 4), ("Sb", 4)):
        check = result.checks["coordination_constraints"][element]
        assert check["site_count"] == expected_site_count
        assert len(check["environments"]) == expected_site_count
        assert len(check["coordination_values"]) == expected_site_count
        assert check["uniform"] is True


def test_correct_wyckoff_declarations_pass() -> None:
    spec = load_spec()
    spec["sites"] = [
        {"label": "Sr", "element": "Sr", "role": "A", "frac_coords": [0.25, 0.25, 0.25], "wyckoff": "8c"},
        {"label": "Mn", "element": "Mn", "role": "B1", "frac_coords": [0, 0, 0], "wyckoff": "4a"},
        {"label": "Sb", "element": "Sb", "role": "B2", "frac_coords": [0.5, 0.5, 0.5], "wyckoff": "4b"},
        {"label": "O", "element": "O", "role": "X", "frac_coords": [0.25, 0, 0], "wyckoff": "24e"},
    ]
    # An explicit site list is authoritative, so retain the intended internal
    # coordinate while requesting the same canonical value for validation.
    spec["oxygen_x"] = 0.25
    result = cif_builder.build(spec)

    assert {item["actual"] for item in result.checks["wyckoff_checks"]} == {"8c", "4a", "4b", "24e"}


def test_wrong_wyckoff_declaration_is_rejected() -> None:
    spec = load_spec()
    spec["sites"] = [
        {"element": "Sr", "frac_coords": [0.25, 0.25, 0.25], "wyckoff": "8c"},
        {"element": "Mn", "frac_coords": [0, 0, 0], "wyckoff": "4b"},
        {"element": "Sb", "frac_coords": [0.5, 0.5, 0.5], "wyckoff": "4b"},
        {"element": "O", "frac_coords": [0.25, 0, 0], "wyckoff": "24e"},
    ]
    with pytest.raises(cif_builder.ModelError, match="Wyckoff|wyckoff"):
        cif_builder.build(spec)


def test_explicit_bridge_coordinate_must_match_oxygen_x() -> None:
    spec = load_spec()
    spec["oxygen_x"] = 0.24
    spec["sites"] = [
        {"element": "Sr", "role": "A", "frac_coords": [0.25, 0.25, 0.25]},
        {"element": "Mn", "role": "B1", "frac_coords": [0, 0, 0]},
        {"element": "Sb", "role": "B2", "frac_coords": [0.5, 0.5, 0.5]},
        {"element": "O", "role": "X", "frac_coords": [0.25, 0, 0]},
    ]
    with pytest.raises(cif_builder.ModelError, match="oxygen_x"):
        cif_builder.build(spec)


def test_periodic_overlapping_expanded_sites_are_rejected() -> None:
    # Two distinct representative sites at the same fractional coordinate
    # expand to coincident periodic sites under Fm-3m.
    spec = {
        "formula": "NaCl",
        "space_group": "Fm-3m",
        "lattice": 5.64,
        "sites": [
            {"element": "Na", "frac_coords": [0, 0, 0]},
            {"element": "Cl", "frac_coords": [0, 0, 0]},
        ],
    }
    with pytest.raises(cif_builder.ModelError, match="overlapping"):
        cif_builder.build(spec)


def test_explicit_sites_do_not_get_an_implicit_oxygen_coordinate() -> None:
    spec = load_spec()
    spec["sites"] = [
        {"element": "Sr", "role": "A", "frac_coords": [0.25, 0.25, 0.25]},
        {"element": "Mn", "role": "B1", "frac_coords": [0, 0, 0]},
        {"element": "Sb", "role": "B2", "frac_coords": [0.5, 0.5, 0.5]},
        {"element": "O", "role": "X", "frac_coords": [0.24, 0, 0]},
    ]
    spec.pop("oxygen_x", None)
    result = cif_builder.build(spec)

    assert "oxygen_x" not in result.spec
    assert result.checks["space_group_detected"] == "Fm-3m"
