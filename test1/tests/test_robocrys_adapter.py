"""Robocrystallographer adapter regressions for real and simulated backends."""
import types

import pytest
from pymatgen.core import Lattice, Structure

import robocrys_adapter


def _nacl():
    return Structure.from_spacegroup(225, Lattice.cubic(5.64), ["Na", "Cl"],
                                     [[0, 0, 0], [.5, 0, 0]])


def test_description_errors_rejects_empty_neighbours_and_geometry():
    assert robocrys_adapter.description_errors(
        "Na(1) is bonded to six Cl(1) atoms in an octahedron.") == []
    assert "empty neighbour species" in robocrys_adapter.description_errors(
        "Cl(1) is bonded in a 1-coordinate geometry to  atoms.")
    assert "empty coordination geometry" in robocrys_adapter.description_errors(
        "Cl(1) is bonded in a 1-coordinate geometry to .")
    assert robocrys_adapter.description_errors("   ") == ["empty description"]


@pytest.mark.parametrize("factory", [
    lambda: _nacl(),
    lambda: Structure(Lattice.cubic(2.88), ["Cs"], [[0, 0, 0]]),
])
def test_real_robocrys_smoke_produces_ordered_structure_text(factory):
    result = robocrys_adapter.describe_structure(factory())
    assert result["status"] == "completed", result
    assert result["description"] and "bonded" in result["description"].lower()
    assert not robocrys_adapter.description_errors(result["description"])
    assert result["representations_tried"]
    assert result["final_representation"] in {"input", "reduced_niggli", "refined",
                                              "conventional", "supercell"}


def test_nacl_description_reports_halite_and_six_coordinate(monkeypatch):
    text = ("NaCl is Halite, Rock Salt structured and crystallizes in the cubic Fm-3m "
            "space group. Na(1) is bonded to six equivalent Cl(1) atoms to form a "
            "mixture of corner and edge-sharing NaCl6 octahedra.")
    fake_condenser = type("C", (), {
        "__init__": lambda self, **kwargs: None,
        "condense_structure": lambda self, structure: structure,
    })
    fake_describer = type("D", (), {"describe": lambda self, condensed: text})
    fake = types.SimpleNamespace(StructureCondenser=fake_condenser,
                                 StructureDescriber=fake_describer, __version__="test")
    monkeypatch.setitem(__import__("sys").modules, "robocrys", fake)
    result = robocrys_adapter.describe_structure(_nacl())
    assert result["status"] == "completed", result
    assert "Halite" in result["description"] and "six equivalent" in result["description"]


def test_all_bad_representations_fail_closed(monkeypatch):
    bad = "Cl(1) is bonded in a 1-coordinate geometry to  atoms."
    fake_condenser = type("C", (), {
        "__init__": lambda self, **kwargs: None,
        "condense_structure": lambda self, structure: structure,
    })
    fake_describer = type("D", (), {"describe": lambda self, condensed: bad})
    fake = types.SimpleNamespace(StructureCondenser=fake_condenser,
                                 StructureDescriber=fake_describer, __version__="test")
    monkeypatch.setitem(__import__("sys").modules, "robocrys", fake)
    result = robocrys_adapter.describe_structure(_nacl())
    assert result["status"] == "failed"
    assert "no acceptable Robocrys representation" in result["error"]
    assert len(result["representations_tried"]) >= 2


def test_cscl_octahedral_geometry_can_be_described():
    structure = Structure.from_spacegroup(221, Lattice.cubic(4.12), ["Cs", "Cl"],
                                         [[0, 0, 0], [.5, .5, .5]])
    result = robocrys_adapter.describe_structure(structure)
    assert result["status"] == "completed", result
    assert "Cs" in result["description"] and "Cl" in result["description"]
