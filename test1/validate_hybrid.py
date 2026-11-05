#!/usr/bin/env python3
"""Replay hybrid cases and recheck saved GPU samples without downloading/training.

An expected rejection is a validation success, not a successful crystal model.
The user's run_cif.py paths and the original source descriptions are preserved.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
import warnings
import zipfile

from pymatgen.core import Structure

from compare_structures import compare_structures, human_report
from build_corpus import split_for_family
from constraints import check_candidate, normalize_description
from hybrid_pipeline import model_file
import pipeline_config as cfg
from structure_database import connect
from structure_features import validation_features

ROOT = Path(__file__).resolve().parent


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sha256(path):
    path = Path(path)
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(2**20), b""):
            digest.update(block)
    return digest.hexdigest()


def recheck_archive(path, name, constraints):
    records = []
    with zipfile.ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            if not member.endswith(".cif"):
                continue
            row = {"model": name, "sample": member, "archive": str(path)}
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    structure = Structure.from_str(archive.read(member).decode("utf-8"), fmt="cif")
                    features, cell = validation_features(structure, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
                    validation = check_candidate(features, constraints)
                row.update(formula=features["formula"], space_group=features["space_group_number"],
                           nsites=len(structure), validation_cell=cell, validation=validation,
                           accepted=validation["accepted"], complete_validation=validation["complete_validation"],
                           composition_match=next(c["match"] for c in validation["checks"]
                                                  if c["constraint"] == "formula"),
                           failures=[c for c in validation["checks"] if not c["match"]])
            except Exception as exc:
                row.update(accepted=False, complete_validation=False, composition_match=False,
                           error=f"{type(exc).__name__}: {exc}")
            records.append(row)
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs" / "hybrid_tests")
    args = parser.parse_args(argv)
    output = args.output_dir.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "execution_scope": "No MP requests, model training, new GPU sampling or relaxation; replay inputs and inspect saved evidence.",
              "modeling_scope": "Rule-based text constraints, reference/prototype retrieval, PyXtal and MatterGen CSP with external checks; no trained free-text conditional model.",
              "gates": {}, "cases": [], "errors": []}
    gates = report["gates"]

    def inspect(name, function):
        try:
            return function()
        except Exception as exc:
            report["errors"].append({"stage": name, "error": f"{type(exc).__name__}: {exc}"})
            gates[name] = False
            return None

    def inspect_database():
        db = connect()
        try:
            rows = [dict(r) for r in db.execute("SELECT material_id,standard_cif,feature_json FROM structures")]
            live = dict(db.execute("SELECT count(*) AS structures,count(DISTINCT space_group) AS space_groups,"
                                   "count(DISTINCT family_id) AS coarse_families,"
                                   "count(DISTINCT prototype_id) AS refined_prototypes FROM structures").fetchone())
        finally:
            db.close()
        missing = [r["material_id"] for r in rows if not Path(r["standard_cif"]).is_file()]
        live.update(summary=read_json(cfg.DATABASE_DIR / "summary.json"), missing_cif=missing,
                    raw_json_files=len(list((cfg.DATABASE_DIR / "raw").glob("*.json"))),
                    raw_cif_files=len(list((cfg.DATABASE_DIR / "cif_raw").glob("*.cif"))),
                    standard_cif_files=len(list((cfg.DATABASE_DIR / "cif_standard").glob("*.cif"))),
                    feature_files=len(list((cfg.DATABASE_DIR / "features").glob("*.json"))),
                    path=str(cfg.DATABASE_DIR / "structures.sqlite"))
        gates["database_budget_and_files"] = (live["structures"] >= cfg.DOWNLOAD_TARGET and not missing
            and live["summary"]["imported"] == live["structures"]
            and live["summary"]["refined_prototypes"] == live["refined_prototypes"]
            and all(live[key] == live["structures"] for key in
                    ("raw_json_files", "raw_cif_files", "standard_cif_files", "feature_files")))
        return live

    report["database"] = inspect("database", inspect_database)
    report["corpus"] = inspect("corpus", lambda: read_json(ROOT / "datasets/mp_corpus/manifest.json"))
    report["canonical_audit"] = inspect("canonical_audit", lambda: read_json(ROOT / "outputs/hybrid_tests/corpus_audit.json"))
    report["natural_text"] = inspect("natural_text", lambda: read_json(ROOT / "datasets/robocrys/manifest.json"))
    def inspect_natural_pairs():
        root = ROOT / "datasets/robocrys/audited_pairs"
        manifest = read_json(root / "manifest.json")
        counts, families, identifiers = {}, {}, []
        valid = True
        for split in ("train", "val", "test"):
            rows = [json.loads(line) for line in (root / (split + ".jsonl")).read_text().splitlines() if line]
            counts[split] = len(rows)
            families[split] = {row["family_id"] for row in rows}
            identifiers.extend(row["material_id"] for row in rows)
            valid &= all(row["split"] == split == split_for_family(row["family_id"])
                         and row["parser_validation"]["complete_validation"]
                         and row["review_state"] == "algorithm_checked_not_human_reviewed"
                         and Path(row["reference_cif"]).is_file() for row in rows)
        overlaps = {a + "/" + b: len(families[a] & families[b]) for a, b in
                    (("train", "val"), ("train", "test"), ("val", "test"))}
        gates["audited_natural_pairs_files_and_split"] = (
            valid and not any(overlaps.values()) and counts == manifest["records"]
            and sum(counts.values()) == manifest["total"]
            and manifest["total"] == report["natural_text"]["parser_fully_checked"]
            and len(identifiers) == len(set(identifiers)))
        return {"manifest": manifest, "live_counts": counts, "family_overlap": overlaps,
                "path": str(root), "used_in_current_csp_training": False}

    report["natural_text_pairs"] = inspect("natural_text_pairs", inspect_natural_pairs)
    if report["corpus"] and report["canonical_audit"]:
        counts = report["corpus"]["records"]
        gates["family_split_and_canonical_roundtrip"] = (
            not any(report["corpus"]["family_overlap"].values())
            and report["canonical_audit"]["roundtrip_failures"] == 0
            and report["canonical_audit"]["counts"] == counts)

    cases = [
        ("original", ROOT.parent / "txt/Li2MnBr4", None, "inconsistent_description"),
        ("corrected", ROOT / "examples/Li2MnBr4_corrected.txt", ROOT / "database/cif_standard/mp-aaaabpuo.cif", "success"),
        ("corrected_prose", ROOT / "examples/Li2MnBr4_corrected_prose.txt", ROOT / "database/cif_standard/mp-aaaabpuo.cif", "success"),
        ("Sr2MnSbO6", ROOT / "examples/Sr2MnSbO6_original.txt", ROOT / "reference/llm_gpt6sol/Sr2MnSbO6.cif", "success"),
    ]
    for name, text, reference, expected in cases:
        print(f"Replay {name} ...", flush=True)
        cif = output / (name + ".cif")
        before = sha256(cif)
        result = model_file(text, cif, output / (name + ".report.json"),
                            output / (name + ".constraints.json"), use_pyxtal=False, use_mattergen=False)
        row = {"name": name, "input": str(text), "status": result["status"],
               "expected_status": expected, "output_written_this_run": result["output_written_this_run"],
               "source": result.get("selected_source"), "accepted_candidates": result.get("accepted_candidates", 0),
               "report": str(output / (name + ".report.json")), "pass": result["status"] == expected}
        if expected == "inconsistent_description":
            row["existing_cif_preserved"] = before == sha256(cif)
            row["pass"] &= not result["output_written_this_run"] and row["existing_cif_preserved"]
            row["rejection"] = result.get("error")
        elif result["status"] == "success":
            comparison = compare_structures(Structure.from_file(reference), Structure.from_file(cif))
            suffix = {"corrected": "Li2MnBr4_vs_mp", "corrected_prose": "Li2MnBr4_prose_vs_mp",
                      "Sr2MnSbO6": "Sr2MnSbO6_vs_gpt6sol"}[name]
            write_json(output / (suffix + ".json"), comparison)
            (output / (suffix + ".md")).write_text(human_report(comparison, str(reference), str(cif)), encoding="utf-8")
            row.update(cif=str(cif), comparison=str(output / (suffix + ".json")),
                       strict_equal=comparison["comparison"]["strict_equal"],
                       nsites=comparison["right"]["composition"]["site_count"],
                       space_group=comparison["right"]["space_group"]["number"])
            row["pass"] &= row["strict_equal"]
        else:
            row["error"] = result.get("error")
        report["cases"].append(row)
        gates["case_" + name] = bool(row["pass"])

    def inspect_training():
        training = read_json(ROOT / "models/mattergen_csp_local/training_report.json")
        initial = read_json(ROOT / "outputs/hybrid_tests/csp_initial_test_loss.json")
        final = read_json(ROOT / "outputs/hybrid_tests/csp_finetuned_test_loss.json")
        first, last = initial["metrics"]["loss_val"], final["metrics"]["loss_val"]
        comparable = all(initial[k] == final[k] for k in ("records", "batch_limit", "batch_size", "seed"))
        training.update(initial_test=initial, finetuned_test=final,
                        relative_loss_reduction=(first-last)/first, evaluation_comparable=comparable,
                        checkpoint=str(ROOT / "models/mattergen_csp_local/checkpoints/last.ckpt"))
        gates["actual_training_and_comparable_loss"] = (
            training["global_step"] > 0 and Path(training["checkpoint"]).is_file() and comparable
            and math.isfinite(first) and math.isfinite(last)
            and training["train_records"] == report["corpus"]["mattergen_at_most_20"]["train"])
        return training

    report["training"] = inspect("training", inspect_training)

    def inspect_samples():
        constraints = normalize_description((ROOT / "examples/Li2MnBr4_corrected.txt").read_text())
        records, groups = [], {}
        for name, folder, expected in (
            ("mattergen_base_smoke", "outputs/mattergen_base_smoke", 2),
            ("mattergen_csp_Li2MnBr4", "outputs/mattergen_csp_Li2MnBr4", 8),
            ("mattergen_backend", "outputs/hybrid_tests/mattergen_backend", 2),
        ):
            archive = ROOT / folder / "generated_crystals_cif.zip"
            samples = recheck_archive(archive, name, constraints)
            records.extend(samples)
            groups[name] = {"count": len(samples), "parsed": sum("error" not in r for r in samples),
                            "composition_correct": sum(r["composition_match"] for r in samples),
                            "complete_accepted": sum(r["complete_validation"] for r in samples),
                            "space_groups": [r.get("space_group") for r in samples],
                            "archive": str(archive), "archive_sha256": sha256(archive)}
            gates["saved_samples_parse_" + name] = len(samples) == expected and all("error" not in r for r in samples)
            if name != "mattergen_base_smoke":
                gates["saved_csp_composition_" + name] = all(r["composition_match"] for r in samples)
        write_json(output / "mattergen_samples.validation.json", records)
        return {"groups": groups, "validation": str(output / "mattergen_samples.validation.json"),
                "comparison": "All samples rechecked against the canonical corrected Li2MnBr4 description.",
                "independence_note": "The 2 wrapper samples partially reuse seeds from the 8-sample run; these are not 10 independent blind samples.",
                "base_note": "Unconditional base smoke samples only check execution; they were not conditioned on Li2MnBr4."}

    print("Recheck saved MatterGen candidates ...", flush=True)
    report["mattergen_samples"] = inspect("mattergen_samples", inspect_samples)
    report["backend_evidence"] = {}
    for key, file in {"pyxtal": "pyxtal_smoke.json", "optimization": "zno_optimization.json",
                      "prototype": "prototype_backend.json", "import": "import_database/smoke.json",
                      "relaxation": "mattersim_relax.json"}.items():
        data = inspect(key, lambda file=file: read_json(ROOT / "outputs/hybrid_tests" / file))
        report["backend_evidence"][key] = {"path": str(ROOT / "outputs/hybrid_tests" / file), "sha256": sha256(ROOT / "outputs/hybrid_tests" / file), "evidence": data}
        if data is not None:
            if key == "pyxtal":
                gates["actual_pyxtal_search"] = data["attempts"] > 0 and data["unique"] > 0
            elif key == "optimization":
                gates["actual_constraint_optimization"] = (data["before"]["penalty"] > 0
                    and data["after"]["complete_validation"] and data["optimization"]["evaluations"] > 0)
            elif key == "prototype":
                gates["actual_prototype_substitution"] = data["generated"] > 0 and all(c["validation"]["complete_validation"] for c in data["candidates"])
            elif key == "import":
                gates["actual_cif_import_and_retrieval"] = data["imported"] > 0 and data["classification"]["refined_prototypes"] > 0 and bool(data["retrieved"])
            elif key == "relaxation":
                gates["actual_relaxation_rechecked"] = data["status"] == "completed" and data["converged"] and data["validation"]["complete_validation"]

    report["finite_prototype_tests"] = inspect("finite_prototype_tests", lambda: read_json(ROOT / "test_results.json"))
    if report["finite_prototype_tests"]:
        gates["finite_prototype_validation"] = report["finite_prototype_tests"]["all_pass"]
    report["maintenance_tests"] = inspect("maintenance_tests", lambda: read_json(output / "maintenance_tests.json"))
    if report["maintenance_tests"]:
        gates["incremental_import_preserves_prototype_cache"] = (
            report["maintenance_tests"]["exit_code"] == 0 and report["maintenance_tests"]["passed"] == 2)
    report["all_expected_checks_pass"] = bool(gates) and all(gates.values()) and not report["errors"]
    report["seconds"] = round(time.monotonic()-started, 3)
    write_json(ROOT / "HYBRID_RESULTS.json", report)
    write_json(output / "summary.json", report)
    print(json.dumps({"all_expected_checks_pass": report["all_expected_checks_pass"],
                      "cases": [{k:r.get(k) for k in ("name", "status", "strict_equal", "pass")} for r in report["cases"]],
                      "saved_mattergen": (report.get("mattergen_samples") or {}).get("groups"),
                      "errors": report["errors"], "report": str(ROOT / "HYBRID_RESULTS.json")}, ensure_ascii=False, indent=2))
    return 0 if report["all_expected_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
