"""Strict benchmark admission and prototype-evidence regression tests."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modeling_engine import prototype_is_hard_constraint
from modeling_input import parse_text
from benchmark_mp_text_generation import (
    _core_source_quality,
    _request_local_coverage,
    _summarize,
    run,
)


def test_inferred_prototype_is_a_candidate_not_a_hard_constraint():
    request = parse_text("NaCl crystallizes in cubic Fm-3m.")

    assert request["prototype"] == "rocksalt"
    assert request["prototype_source"] == "inferred_candidate"
    assert not prototype_is_hard_constraint(request)
    assert request["crystallographic_consistency"]["passed"]
    assert not any(q["constraint"] == "prototype_space_group"
                   for q in request["crystallographic_consistency"]["checks"])


def test_explicit_prototype_conflicting_with_space_group_fails_consistency():
    request = parse_text("NaCl is rock-salt structured and crystallizes in cubic Pm-3m.")

    assert request["prototype"] == "rocksalt"
    assert request["prototype_source"] == "explicit"
    assert prototype_is_hard_constraint(request)
    assert not request["crystallographic_consistency"]["passed"]
    assert any(q["constraint"] == "prototype_space_group" and not q["match"]
               for q in request["crystallographic_consistency"]["checks"])


def test_written_but_unaccepted_or_preliminary_models_do_not_count_as_passes():
    def row(accepted, status):
        return {
            "preflight_status": "ok",
            "generation_attempted": True,
            "output_written": True,
            "source_quality": {"high_quality": True},
            "comparison": {
                "strict_high_quality_pass": True,
                "high_quality_constraint_pass": True,
            },
            "generation_report": {
                "accepted_model_found": accepted,
                "status": status,
            },
        }

    report = _summarize(
        [row(False, "preliminary"), row(True, "preliminary"), row(True, "success")],
        "development",
        {},
    )

    assert report["high_quality_cases"] == 3
    assert report["generation_output_written"] == 3
    assert report["high_quality_constraint_passes"] == 3
    assert report["high_quality_constraint_pass_rate"] == 1.0
    assert report["high_quality_joint_passes"] == 1
    assert report["high_quality_joint_pass_rate"] == 1 / 3
    assert report["target_rate_reached"] is False


def test_core_constraint_rate_stays_separate_from_strict_text_rate():
    row = {
        "preflight_status": "ok",
        "generation_attempted": True,
        "output_written": True,
        "source_quality": {"high_quality": False},
        "core_source_quality": True,
        "comparison": {"core_constraint_pass": True, "strict_high_quality_pass": False},
        "generation_report": {"accepted_model_found": True, "status": "success"},
    }

    report = _summarize([row], "development", {})

    assert report["high_quality_cases"] == 0
    assert report["high_quality_joint_passes"] == 0
    assert report["core_quality_cases"] == 1
    assert report["core_joint_passes"] == 1
    assert report["core_joint_pass_rate"] == 1.0


def test_preliminary_candidate_counts_for_constraint_match_but_not_admission():
    row = {
        "preflight_status": "ok",
        "generation_attempted": True,
        "output_written": True,
        "source_quality": {"high_quality": True},
        "core_source_quality": True,
        "comparison": {
            "high_quality_constraint_pass": True,
            "strict_high_quality_pass": False,
            "core_constraint_pass": True,
            "core_admitted_pass": False,
        },
        "generation_report": {"accepted_model_found": True, "status": "preliminary"},
    }

    report = _summarize([row], "development", {})

    assert report["high_quality_constraint_passes"] == 1
    assert report["high_quality_constraint_pass_rate"] == 1.0
    assert report["high_quality_joint_passes"] == 0
    assert report["high_quality_joint_pass_rate"] == 0.0
    assert report["core_joint_passes"] == 1
    assert report["core_admitted_passes"] == 0


def test_core_generation_is_rejected_for_blind_partition():
    class Args:
        allow_core_generation = True
        partition = "blind"

    try:
        run(Args())
    except ValueError as exc:
        assert "development partition" in str(exc)
    else:
        raise AssertionError("Core development mode must not run on the blind partition.")


def test_core_source_gate_requires_target_checked_consistent_local_facts():
    assessment = {"source_quality": {
        "formula_matches_target": True,
        "explicit_space_group_matches_target": True,
        "parsed_constraints_match_target": True,
        "parsed_constraints_internally_consistent": True,
        "all_relevant_text_read": True,
        "coverage": {
            "coordination_sites": 2,
            "shape_sites": 1,
            "polyhedron_sharing_constraints": 1,
        },
        "target_validation": {
            "complete_validation": True,
            "failed_checks": [],
            "category_matches": {
                "formula": True,
                "space_group": True,
                "coordination": True,
                "polyhedron_shape": True,
                "polyhedron_sharing": True,
            },
        },
    }}

    assert _core_source_quality(assessment)
    assessment["source_quality"]["coverage"]["shape_sites"] = 0
    assert not _core_source_quality(assessment)
    assessment["source_quality"]["coverage"]["shape_sites"] = 1
    assessment["source_quality"]["coverage"]["polyhedron_sharing_constraints"] = 0
    assert not _core_source_quality(assessment)
    assessment["source_quality"]["coverage"]["polyhedron_sharing_constraints"] = 1
    assessment["source_quality"]["target_validation"]["category_matches"]["polyhedron_shape"] = None
    assert not _core_source_quality(assessment)
    assessment["source_quality"]["target_validation"]["category_matches"]["polyhedron_shape"] = True
    assessment["source_quality"]["all_relevant_text_read"] = False
    assert not _core_source_quality(assessment)
    assessment["source_quality"]["all_relevant_text_read"] = True
    assessment["source_quality"]["target_validation"]["failed_checks"] = [{"match": False}]
    assert not _core_source_quality(assessment)


def test_geometry_observations_do_not_count_as_explicit_shape_constraints():
    request = {
        "sites": [{"label": "Mg", "geometry_observations": [{
            "candidates": ["trigonal_pyramid"], "hard_shape": False,
        }]}],
        "sharing": [],
        "networks": [],
    }

    coverage = _request_local_coverage(request)

    assert coverage["shape_sites"] == 0
    assert not coverage["has_coordination_shape_and_sharing"]


def test_only_grounded_polyhedron_sharing_counts_toward_core_coverage():
    request = {
        "sites": [{"label": "P", "coordination": 4, "shape": "tetrahedron"}],
        "sharing": [
            {"partner_element": "P", "ligand": "O", "counts": {"corner-sharing": None}},
            {"center_element": "P", "ligand": "O", "counts": {"corner-sharing": None}},
            {"center_element": "P", "partner_element": "P", "ligand": "O",
             "counts": {"corner-sharing": None}},
        ],
        "networks": [],
    }

    coverage = _request_local_coverage(request)

    assert coverage["coordination_sites"] == 1
    assert coverage["shape_sites"] == 1
    assert coverage["polyhedron_sharing_constraints"] == 1
    assert coverage["has_coordination_shape_and_sharing"]
