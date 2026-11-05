"""Paired experimental comparison must reject mismatched run conditions."""
import hashlib
import json

import pytest

from compare_experimental_benchmarks import compare


def _run(folder, *, enabled=True, passed, stage_status="completed", timeout=120,
         lapidary_full=False, selected_source="Chemeleon text-guided experimental"):
    folder.mkdir()
    metadata = {"dataset_manifest_sha256": "dataset", "partition": "development",
                "case_ids": ["mp-example"], "source_code_sha256": {"engine": "hash"},
                "source_database_sha256": "database", "masked_database_sha256": "mask",
                "timeout_seconds": timeout, "search": False, "core_generation_enabled": False,
                "mattergen": False, "export_visuals": False,
                "experimental_backend": {"enabled": enabled, "lapidary_full": lapidary_full,
                                         "sample_count": 4, "feedback_rounds": 0,
                                         "checkpoint_path": "/models/chemeleon.ckpt",
                                         "clip_checkpoint_path": "/models/clip.ckpt",
                                         "checkpoint_sha256": "a" * 64,
                                         "clip_checkpoint_sha256": "b" * 64}}
    summary = {"high_quality_joint_passes": int(passed),
               "high_quality_joint_pass_rate": float(passed),
               "core_admitted_passes": int(passed), "core_admitted_pass_rate": float(passed),
               "structure_matcher_equivalent": int(passed),
               "generator_admission_passes": int(passed)}
    if lapidary_full:
        stages = [{"stage": name, "status": "completed"} for name in
                  ("model_load", "initial_sampling", "robocrys", "llm_revision", "ranking",
                   "continuation", "cif_roundtrip", "final_validation")]
        if stage_status != "completed":
            stages[1]["status"] = stage_status
    else:
        stage = {"runs": [{"status": stage_status}]}
        stages = [{"stage": "initial_sampling", "status": "completed",
                   "backend": "Chemeleon text-guided experimental", "runs": stage["runs"]}]
    case = folder / "cases" / "mp-example"
    case.mkdir(parents=True)
    cif = ("data_test\n_cell_length_a 4\n_cell_length_b 4\n_cell_length_c 4\n"
           "loop_\n_atom_site_type_symbol\nNa\nCl\n")
    (case / "model.cif").write_text(cif, encoding="utf-8")
    digest = hashlib.sha256(cif.encode()).hexdigest()
    generation_report = {"status": "success" if stage_status == "completed" else "failed",
                         "selected_source": selected_source,
                         "experimental_stages": stages if not lapidary_full else [],
                         "stages": stages if lapidary_full else [],
                         "output_validation": {"passed": stage_status == "completed"},
                         "output_written_this_run": True, "primary_output_sha256": digest,
                         "experimental_full": lapidary_full}
    results = {"rows": [{"material_id": "mp-example",
                         "comparison": {"strict_high_quality_pass": passed},
                         "generation_report": generation_report}]}
    for name, value in (("run_metadata.json", metadata), ("summary.json", summary),
                        ("results.json", results)):
        (folder / name).write_text(json.dumps(value), encoding="utf-8")


def test_comparison_reports_improvement_only_for_paired_runs(tmp_path):
    base, exp = tmp_path / "base", tmp_path / "exp"
    _run(base, passed=False)
    _run(exp, passed=True, lapidary_full=True, selected_source="Lapidary partial-noise continuation")
    report = compare(base, exp)
    assert report["paired"] and report["benefit_assessable"]
    assert report["improved"] == 1 and report["regressed"] == 0
    assert report["score_delta"]["high_quality_joint_passes"]["difference"] == 1


def test_comparison_rejects_changed_deadline(tmp_path):
    base, exp = tmp_path / "base", tmp_path / "exp"
    _run(base, passed=False)
    _run(exp, passed=True, timeout=240, lapidary_full=True,
         selected_source="Lapidary partial-noise continuation")
    with pytest.raises(ValueError, match="timeout_seconds"):
        compare(base, exp)


def test_unavailable_model_cannot_support_a_benefit_claim(tmp_path):
    base, exp = tmp_path / "base", tmp_path / "exp"
    _run(base, passed=False)
    _run(exp, passed=False, stage_status="unavailable", lapidary_full=True,
         selected_source="Lapidary partial-noise continuation")
    assert not compare(base, exp)["benefit_assessable"]


def test_comparison_rejects_disk_hash_mismatch(tmp_path):
    base, exp = tmp_path / "base", tmp_path / "exp"
    _run(base, passed=False)
    _run(exp, passed=True, lapidary_full=True, selected_source="Lapidary partial-noise continuation")
    (exp / "cases" / "mp-example" / "model.cif").write_text("tampered\n", encoding="utf-8")
    report = compare(base, exp)
    assert not report["benefit_assessable"]
    assert any("differs from disk" in reason for item in report["closure_failures"]
               for reason in item["reasons"])


def test_comparison_rejects_non_continuation_experimental_source(tmp_path):
    base, exp = tmp_path / "base", tmp_path / "exp"
    _run(base, passed=False)
    _run(exp, passed=True, lapidary_full=True, selected_source="Reference retrieval")
    assert not compare(base, exp)["benefit_assessable"]


def test_comparison_rejects_non_chemeleon_baseline(tmp_path):
    base, exp = tmp_path / "base", tmp_path / "exp"
    _run(base, passed=False, selected_source="Reference retrieval")
    _run(exp, passed=True, lapidary_full=True, selected_source="Lapidary partial-noise continuation")
    assert not compare(base, exp)["benefit_assessable"]
