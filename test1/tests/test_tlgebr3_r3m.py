"""Regression coverage for the TlGeBr3 / R-3m space-group failure."""

import hashlib

from pymatgen.core import Composition, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

import modeling_engine
from modeling_input import parse_text
from symmetry_planning import compatible_z_plan


DESCRIPTION = (
    "TlGeBr3 is hypothetical molecular salt with trigonal pyramidal [GeBr3]^- "
    "anions structured and crystallizes in the trigonal R-3m space group "
    "(No. 166). The proposed structure consists of isolated trigonal pyramidal "
    "[GeBr3]^- anions, with Ge three-coordinate by Br (Ge-Br single bonds). "
    "Tl+ cations occupy octahedral sites formed by six Br atoms from neighboring "
    "anions. Each Br atom is covalently bonded to one Ge and also interacts with "
    "two Tl+ ions in a bent geometry. The Ge-Br covalent framework is "
    "zero-dimensional, while Tl-Br ionic contacts extend in three dimensions, "
    "resulting in a three-dimensional ionic network."
)


def test_tlgebr3_r3m_formula_group_and_dynamic_z():
    request = parse_text(DESCRIPTION, use_learned=False)
    assert request["formula"] == "TlGeBr3"
    assert request["space_group"] == 166
    assert compatible_z_plan("TlGeBr3", 166)["compatible_Z"] == [3, 6]


def test_tlgebr3_r3m_primary_cif_is_group_checked(tmp_path):
    result = modeling_engine.generate_text(
        DESCRIPTION,
        tmp_path / "out",
        database_root=tmp_path / "empty-database",
        search=False,
        export_visuals=False,
    )

    assert result["request"]["formula"] == "TlGeBr3"
    assert result["request"]["space_group"] == 166
    assert result["primary_output_written"] is True
    assert result["output_kind"] == "model"
    assert result["fallback_written"] is False
    assert result["actual_space_group"] == result["symmetry_validation"][
        "cif_readback_space_group"
    ] == 166
    assert result["symmetry_validation"]["requested_group_matches_final_geometry"]

    structure = Structure.from_file(result["primary_output_path"])
    assert structure.composition.reduced_composition == Composition("TlGeBr3")
    assert SpacegroupAnalyzer(
        structure, symprec=0.01, angle_tolerance=1.0
    ).get_space_group_number() == 166


def test_space_group_failure_preserves_existing_primary_and_writes_fallback(
    tmp_path, monkeypatch
):
    out = tmp_path / "out"
    out.mkdir()
    primary = out / "model.cif"
    original = b"data_existing\\n# must remain byte-for-byte unchanged\\n"
    primary.write_bytes(original)
    before = hashlib.sha256(original).hexdigest()

    original_candidate_admission = modeling_engine.candidate_admission

    def reject_primary(row):
        policy = original_candidate_admission(row).copy()
        policy["can_select"] = False
        return policy

    monkeypatch.setattr(
        modeling_engine,
        "candidate_admission",
        reject_primary,
    )
    result = modeling_engine.generate_text(
        DESCRIPTION,
        out,
        database_root=tmp_path / "empty-database",
        search=False,
        export_visuals=False,
    )

    assert result["primary_output_written"] is False
    assert result["output_kind"] == "fallback_composition_only"
    assert result["output"] == result["fallback_path"]
    assert result["primary_output_sha256_before_this_run"] == before
    assert result["primary_output_sha256"] == before
    assert primary.read_bytes() == original

    fallback = Structure.from_file(result["fallback_path"])
    assert fallback.composition.reduced_composition == Composition("TlGeBr3")
    assert result["fallback_written"] is True
    assert result["fallback_reason"]
