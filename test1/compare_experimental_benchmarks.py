#!/usr/bin/env python3
"""Compare paired strict MP runs with the full feedback chain off and on."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


MATCH_FIELDS = (
    "dataset_manifest_sha256", "partition", "case_ids", "source_code_sha256",
    "source_database_sha256", "masked_database_sha256", "timeout_seconds",
    "search", "core_generation_enabled", "mattergen", "export_visuals",
)
SCORES = (
    "high_quality_joint_passes", "high_quality_joint_pass_rate",
    "core_admitted_passes", "core_admitted_pass_rate",
    "structure_matcher_equivalent", "generator_admission_passes",
)


def _read(folder: Path) -> tuple[dict, dict, dict]:
    return tuple(json.loads((folder / name).read_text(encoding="utf-8")) for name in
                 ("run_metadata.json", "summary.json", "results.json"))


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(baseline: Path, experimental: Path) -> dict:
    base_meta, base_summary, base_results = _read(baseline)
    exp_meta, exp_summary, exp_results = _read(experimental)
    differences = [field for field in MATCH_FIELDS if base_meta.get(field) != exp_meta.get(field)]
    if differences:
        raise ValueError("Runs are not paired; differing settings: " + ", ".join(differences))
    base_backend = base_meta.get("experimental_backend") or {}
    exp_backend = exp_meta.get("experimental_backend") or {}
    if not base_backend.get("enabled") or not exp_backend.get("enabled"):
        raise ValueError("Both paired runs must enable Chemeleon.")
    if base_backend.get("lapidary_full") or not exp_backend.get("lapidary_full"):
        raise ValueError("Baseline must disable lapidary_full and experiment must enable it.")
    backend_fields = ("sample_count", "feedback_rounds", "checkpoint_path", "clip_checkpoint_path",
                      "checkpoint_sha256", "clip_checkpoint_sha256")
    differences = [field for field in backend_fields if base_backend.get(field) != exp_backend.get(field)]
    if differences:
        raise ValueError("Runs are not paired; differing backend settings: " + ", ".join(differences))
    if any(not base_backend.get(field) for field in (
            "checkpoint_path", "clip_checkpoint_path", "checkpoint_sha256", "clip_checkpoint_sha256")):
        raise ValueError("Paired comparison requires both local checkpoint paths and SHA256 hashes.")
    if base_backend.get("feedback_rounds") != 0:
        raise ValueError("Full-chain comparison requires feedback_rounds=0 in both runs.")
    base_rows = {row["material_id"]: row for row in base_results["rows"]}
    exp_rows = {row["material_id"]: row for row in exp_results["rows"]}
    if base_rows.keys() != exp_rows.keys():
        raise ValueError("Runs do not contain the same case IDs.")
    cases = []
    stages_seen = 0
    completed_stages = 0
    closure_failures = []
    for material_id in sorted(base_rows):
        base = base_rows[material_id]
        exp = exp_rows[material_id]
        base_pass = bool((base.get("comparison") or {}).get("strict_high_quality_pass"))
        exp_pass = bool((exp.get("comparison") or {}).get("strict_high_quality_pass"))
        errors = []
        base_report = base.get("generation_report") or {}
        if base_report.get("status") != "success":
            errors.append("baseline generation did not succeed")
        if not base_report.get("experimental_stages"):
            errors.append("baseline has no Chemeleon stage evidence")
        base_source = str(base_report.get("selected_source") or "")
        if not ("Chemeleon" in base_source or "chemeleon" in base_source):
            errors.append("baseline selected source is not Chemeleon")
        stages = (exp.get("generation_report") or {}).get("stages") or []
        expected = ("model_load", "initial_sampling", "robocrys", "llm_revision", "ranking",
                    "continuation", "cif_roundtrip", "final_validation")
        counts = Counter(stage.get("stage") for stage in stages)
        errors.extend(f"{name}: expected one completed execution" for name in expected
                      if counts[name] != 1 or not any(stage.get("stage") == name and
                                                      stage.get("status") == "completed" for stage in stages))
        if [stage.get("stage") for stage in stages] != list(expected):
            errors.append("stage order differs from the full chain")
        report = exp.get("generation_report") or {}
        if report.get("selected_source") != "Lapidary partial-noise continuation":
            errors.append("experimental selected source is not the partial-noise continuation")
        if not (report.get("output_validation") or {}).get("passed"):
            errors.append("final disk validation is missing or failed")
        if not report.get("output_written_this_run") or not report.get("primary_output_sha256"):
            errors.append("no verified current-run primary output")
        if report.get("status") != "success" or not report.get("experimental_full"):
            errors.append("full-chain success was not recorded")
        for label, run_folder, row, generation in (
                ("baseline", baseline, base, base_report), ("experimental", experimental, exp, report)):
            disk_hash = _sha256(run_folder / "cases" / material_id / "model.cif")
            if not disk_hash:
                errors.append(f"{label} model.cif is missing on disk")
            elif generation.get("primary_output_sha256") != disk_hash:
                errors.append(f"{label} primary_output_sha256 differs from disk model.cif")
        if errors:
            closure_failures.append({"material_id": material_id, "reasons": errors})
        stages_seen += len(stages)
        completed_stages += sum(stage.get("status") == "completed" for stage in stages)
        cases.append({"material_id": material_id, "baseline_pass": base_pass,
                      "experimental_pass": exp_pass,
                      "change": "improved" if exp_pass and not base_pass else
                                "regressed" if base_pass and not exp_pass else "unchanged",
                      "baseline_source": base_report.get("selected_source"),
                      "experimental_source": report.get("selected_source"),
                      "baseline_report_sha256": base_report.get("primary_output_sha256"),
                      "experimental_report_sha256": report.get("primary_output_sha256"),
                      "baseline_disk_sha256": _sha256(baseline / "cases" / material_id / "model.cif"),
                      "experimental_disk_sha256": _sha256(experimental / "cases" / material_id / "model.cif"),
                      "experimental_stages": stages})
    delta = {}
    for field in SCORES:
        before, after = base_summary.get(field), exp_summary.get(field)
        delta[field] = {"baseline": before, "experimental": after,
                        "difference": after - before if before is not None and after is not None else None}
    return {"paired": True, "case_count": len(cases),
            "experimental_stages_seen": stages_seen, "completed_generation_stages": completed_stages,
            "benefit_assessable": bool(cases) and not closure_failures,
            "closure_failures": closure_failures,
            "improved": sum(case["change"] == "improved" for case in cases),
            "regressed": sum(case["change"] == "regressed" for case in cases),
            "score_delta": delta, "cases": cases,
            "training_overlap_caveat": "Chemeleon training used MP-derived structures; exclude any checkpoint-training overlap before claiming out-of-distribution generalization."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--experimental", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.baseline, args.experimental)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "cases"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
