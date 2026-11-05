#!/usr/bin/env python3
"""Leakage-controlled end-to-end benchmark for MP structure descriptions."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import warnings

from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

import pipeline_config as cfg
from constraints import check_candidate
from modeling_input import parse_text
from structure_database import formula_key
from structure_features import extract_features, validation_features


ROOT = Path(__file__).resolve().parent
DEFAULT_DATASET = ROOT / "outputs" / "mp_text_to_cif_20261020"
HASHED_CODE = (
    "benchmark_mp_text_generation.py", "modeling_input.py", "hybrid_text.py",
    "text_normalization.py", "constraints.py", "structure_features.py",
    "modeling_engine.py", "candidate_policy.py", "structure_database.py",
    "generation_runtime.py", "symmetry_search.py", "pipeline_config.py",
    "missing_search.py", "hybrid_pipeline.py", "crystallographic_consistency.py",
    "cif_builder.py", "prototype_library.py", "prototype_candidates.py",
    "constraint_retrieval.py", "validated_mp_descriptions.py", "modeling_catalog.py",
    "chemeleon_backend.py", "lapidary_loop.py", "lapidary_full.py", "lapidary_refiner.py",
    "experimental_ranking.py", "robocrys_adapter.py",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _code_hashes() -> dict[str, str]:
    files = {name: _sha256(ROOT / name) for name in HASHED_CODE if (ROOT / name).is_file()}
    model = ROOT / "models" / "text_reader" / "field_reader.joblib"
    if model.is_file():
        files[str(model.relative_to(ROOT))] = _sha256(model)
    return files


def _experimental_options(args) -> tuple[dict, dict]:
    """Validate the opt-in model and record settings needed for a paired run."""
    enabled = bool(getattr(args, "chemeleon", False))
    full = bool(getattr(args, "lapidary_full", False))
    count = int(getattr(args, "chemeleon_count", 4))
    feedback_rounds = int(getattr(args, "lapidary_rounds", 0))
    model = getattr(args, "chemeleon_model", None)
    clip_model = getattr(args, "chemeleon_clip_model", None)
    if full and (not enabled or feedback_rounds):
        raise ValueError("--lapidary-full requires --chemeleon and --lapidary-rounds 0")
    if not enabled and (model or clip_model or feedback_rounds):
        raise ValueError("Chemeleon model paths and feedback rounds require --chemeleon.")
    if not 1 <= count <= 128 or not 0 <= feedback_rounds <= 19:
        raise ValueError("Chemeleon count must be 1–128 and feedback rounds 0–19.")
    metadata = {"enabled": enabled, "lapidary_full": full, "sample_count": count if enabled else None,
                "feedback_rounds": feedback_rounds if enabled else None,
                "checkpoint_sha256": None, "clip_checkpoint_sha256": None,
                "checkpoint_path": None, "clip_checkpoint_path": None,
                "availability": None}
    options = {"use_chemeleon": enabled, "lapidary_full": full}
    if enabled:
        from chemeleon_backend import availability
        model_path = Path(model).expanduser().resolve() if model else None
        clip_path = Path(clip_model).expanduser().resolve() if clip_model else None
        if not model_path or not clip_path:
            raise ValueError("--chemeleon requires both local --chemeleon-model and --chemeleon-clip-model.")
        for path in (model_path, clip_path):
            if not path.is_file():
                raise FileNotFoundError(f"Chemeleon checkpoint does not exist: {path}")
        status = availability(model=model_path, clip_model=clip_path, allow_download=False)
        if not status["available"]:
            raise RuntimeError("Chemeleon unavailable: " + str(status.get("import_error") or status.get("checkpoint_error")))
        metadata.update(checkpoint_path=str(model_path), clip_checkpoint_path=str(clip_path),
                        checkpoint_sha256=_sha256(model_path), clip_checkpoint_sha256=_sha256(clip_path),
                        availability={"import_module": status.get("import_module"),
                                      "source_checkout": status.get("source_checkout")})
        options.update(chemeleon_count=count, lapidary_feedback_rounds=feedback_rounds,
                       chemeleon_model=str(model_path), chemeleon_clip_model=str(clip_path),
                       chemeleon_allow_download=False)
    return options, metadata


def mask_reference_database(source_db: Path, destination_db: Path, cases: list[dict], manifest_hash: str):
    """SQLite-backup the index, then remove every target id and reduced formula."""
    destination_db.parent.mkdir(parents=True, exist_ok=True)
    if destination_db.exists():
        raise FileExistsError(f"Refusing to overwrite isolated database: {destination_db}")
    target_ids = {case["material_id"] for case in cases}
    target_formula_keys = {formula_key(case["formula"]) for case in cases}
    source_uri = f"file:{source_db.resolve()}?mode=ro"
    with sqlite3.connect(source_uri, uri=True) as source, sqlite3.connect(destination_db) as destination:
        source.backup(destination)
    with sqlite3.connect(destination_db) as database:
        database.row_factory = sqlite3.Row
        before = database.execute("SELECT count(*) FROM structures").fetchone()[0]
        rows = database.execute("SELECT material_id, formula_key FROM structures").fetchall()
        ids_present = sorted(row["material_id"] for row in rows if row["material_id"] in target_ids)
        formula_matches = sorted(row["material_id"] for row in rows
                                 if row["formula_key"] in target_formula_keys)
        keys = sorted(target_formula_keys)
        placeholders = ",".join("?" for _ in keys)
        database.execute(
            f"DELETE FROM structures WHERE material_id IN ({','.join('?' for _ in target_ids)}) "
            f"OR formula_key IN ({placeholders})",
            [*sorted(target_ids), *keys],
        )
        if "rejected" in {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            database.executemany("DELETE FROM rejected WHERE material_id=?", [(mid,) for mid in target_ids])
        database.commit()
        after = database.execute("SELECT count(*) FROM structures").fetchone()[0]
        remaining = database.execute(
            f"SELECT material_id, formula_key FROM structures WHERE formula_key IN ({placeholders})",
            keys,
        ).fetchall()
        remaining_ids = database.execute(
            f"SELECT material_id FROM structures WHERE material_id IN ({','.join('?' for _ in target_ids)})",
            sorted(target_ids),
        ).fetchall()
    if remaining or remaining_ids:
        raise RuntimeError("Target IDs or formulas remain in the isolated database.")
    report = {
        "source_database": str(source_db.resolve()),
        "source_database_sha256": _sha256(source_db),
        "destination_database": str(destination_db.resolve()),
        "sqlite_backup_api_used": True,
        "target_case_count": len(cases),
        "unique_target_formula_count": len(target_formula_keys),
        "target_ids_found_in_source": ids_present,
        "target_formula_matches_removed": formula_matches,
        "source_rows": before,
        "remaining_rows": after,
        "removed_rows": before - after,
        "remaining_target_ids": [],
        "remaining_target_formulas": [],
        "dataset_manifest_sha256": manifest_hash,
    }
    _write_json(destination_db.parent / "database_exclusion.json", report)
    return report


def _request_local_coverage(request: dict) -> dict:
    sites = request.get("sites", [])
    coordination = sum(any(key in site for key in ("coordination", "neighbor_elements", "neighbor_sites"))
                       for site in sites)
    # Geometry observations can be alternatives, comparisons, or explicitly
    # distorted environments; only a parsed hard shape is a shape constraint.
    shapes = sum(bool(site.get("shape")) for site in sites)
    sharing = sum(
        bool((relation.get("center_site") or relation.get("center_element"))
             and relation.get("partner_element")
             and relation.get("ligand")
             and any(mode in {"corner-sharing", "edge-sharing", "face-sharing"}
                     for mode in relation.get("counts", {})))
        for relation in request.get("sharing", [])
    )
    networks = len(request.get("networks", [])) + int(request.get("graph_dimension") is not None)
    return {"coordination_sites": coordination, "shape_sites": shapes,
            "polyhedron_sharing_constraints": sharing, "network_constraints": networks,
            "has_local_detail": bool(coordination or shapes or sharing or networks),
            "has_coordination_shape_and_sharing": bool(coordination and shapes and sharing)}


def _core_quality_gaps(source_quality: dict) -> list[str]:
    coverage = source_quality.get("coverage", {})
    gaps = []
    if not coverage.get("coordination_sites"):
        gaps.append("no_explicit_coordination")
    if not coverage.get("shape_sites"):
        gaps.append("no_explicit_polyhedron_shape")
    if not coverage.get("polyhedron_sharing_constraints"):
        gaps.append("no_grounded_polyhedron_sharing")
    if not source_quality.get("formula_matches_target"):
        gaps.append("formula_mismatch")
    if not source_quality.get("explicit_space_group_matches_target"):
        gaps.append("space_group_mismatch_or_missing")
    if not source_quality.get("parsed_constraints_match_target"):
        gaps.append("parsed_constraints_do_not_match_target")
    if not source_quality.get("parsed_constraints_internally_consistent"):
        gaps.append("internal_constraint_conflict")
    if not source_quality.get("all_relevant_text_read"):
        gaps.append("unread_or_unverified_text")
    target_validation = source_quality.get("target_validation", {})
    if not target_validation.get("complete_validation"):
        gaps.append("target_validation_incomplete")
    categories = target_validation.get("category_matches", {})
    for category in ("formula", "space_group", "coordination", "polyhedron_shape", "polyhedron_sharing"):
        if categories.get(category) is not True:
            gaps.append("target_" + category + "_not_verified")
    if target_validation.get("failed_checks"):
        gaps.append("target_has_failed_checks")
    return gaps


def _core_source_quality(assessment: dict) -> bool:
    """Require formula, symmetry, coordination, shape, and topology evidence."""
    quality = assessment["source_quality"]
    return not _core_quality_gaps(quality)


def _validation_summary(validation: dict) -> dict:
    checks = validation.get("checks", [])
    categories = {
        "formula": lambda name: name == "formula",
        "space_group": lambda name: name == "space_group",
        "coordination": lambda name: any(token in name for token in
            (".coordination", ".neighbor_elements", ".neighbor_sites")),
        "polyhedron_shape": lambda name: ".shape" in name,
        "polyhedron_sharing": lambda name: name.startswith("sharing."),
        "network": lambda name: name.startswith("network.") or name == "whole_graph_dimension",
        "other": lambda name: not any(test(name) for test in (
            lambda n: n == "formula", lambda n: n == "space_group",
            lambda n: any(token in n for token in (".coordination", ".neighbor_elements", ".neighbor_sites")),
            lambda n: ".shape" in n, lambda n: n.startswith("sharing."),
            lambda n: n.startswith("network.") or n == "whole_graph_dimension")),
    }
    category_matches = {}
    for category, predicate in categories.items():
        selected = [item for item in checks if predicate(item.get("constraint", ""))]
        category_matches[category] = None if not selected else all(item.get("match", False) for item in selected)
    failed = [item for item in checks if not item.get("match", False)]
    return {
        "accepted": bool(validation.get("accepted")),
        "complete_validation": bool(validation.get("complete_validation")),
        "check_count": len(checks),
        "passed_check_count": len(checks) - len(failed),
        "failed_checks": failed,
        "category_matches": category_matches,
        "unverified_terms": validation.get("unverified_terms", []),
        "advisory_checks": validation.get("advisory_checks", []),
    }


def _assess_case(case: dict, dataset: Path) -> dict:
    mid = case["material_id"]
    text_path = dataset / case["description"]
    target_path = dataset / case["reference"]
    expected_hashes = {
        "description": case.get("description_sha256"),
        "reference": case.get("reference_sha256"),
    }
    actual_hashes = {"description": _sha256(text_path), "reference": _sha256(target_path)}
    if expected_hashes != actual_hashes:
        raise ValueError("Dataset description/reference hash mismatch.")
    text = text_path.read_text(encoding="utf-8")
    request = parse_text(text)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        target = Structure.from_file(target_path)
        target_features, cell_convention = validation_features(target, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
        target_raw_features = extract_features(target, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
        target_validation = check_candidate(target_features, request, coordinate_features=target_raw_features)
    target_sg = SpacegroupAnalyzer(target, symprec=cfg.SYMPREC,
                                   angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()
    consistency = request.get("consistency_check", {})
    pending = request.get("text_review", {}).get("pending_sentences", [])
    coverage = _request_local_coverage(request)
    formula_match = formula_key(case["formula"]) == formula_key(request["formula"])
    space_group_match = request.get("space_group") is not None and request["space_group"] == target_sg
    no_internal_conflict = bool(consistency.get("consistent", True))
    complete_text_read = not request.get("unverified_terms") and not pending
    target_summary = _validation_summary(target_validation)
    source_quality = {
        "formula_matches_target": formula_match,
        "explicit_space_group_matches_target": space_group_match,
        "parsed_constraints_match_target": bool(target_validation.get("accepted", False)),
        "parsed_constraints_internally_consistent": no_internal_conflict,
        "all_relevant_text_read": complete_text_read,
        "coverage": coverage,
        "target_validation": target_summary,
    }
    core_gaps = _core_quality_gaps(source_quality)
    high_quality = not core_gaps
    return {
        "material_id": mid,
        "formula": case["formula"],
        "partition": case["partition"],
        "description_path": str(text_path.resolve()),
        "reference_path": str(target_path.resolve()),
        "description_sha256": actual_hashes["description"],
        "reference_sha256": actual_hashes["reference"],
        "request": request,
        "target": {
            "formula": target.composition.reduced_formula,
            "space_group_number": target_sg,
            "cell_convention": cell_convention,
            "site_count": len(target),
        },
        "source_quality": {
            "high_quality": high_quality,
            "formula_matches_target": formula_match,
            "explicit_space_group_matches_target": space_group_match,
            "parsed_constraints_match_target": bool(target_validation.get("accepted")),
            "target_validation_complete": bool(target_validation.get("complete_validation")),
            "parsed_constraints_internally_consistent": no_internal_conflict,
            "all_relevant_text_read": complete_text_read,
            "quality_gaps": core_gaps,
            "pending_sentences": pending,
            "unverified_terms": request.get("unverified_terms", []),
            "coverage": coverage,
            "target_validation": target_summary,
        },
    }


def _compare_generated(assessment: dict, generated_path: Path) -> dict:
    request = assessment["request"]
    target_path = Path(assessment["reference_path"])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        target = Structure.from_file(target_path)
        generated = Structure.from_file(generated_path)
        target_features, _ = validation_features(target, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
        target_raw = extract_features(target, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
        generated_features, generated_convention = validation_features(
            generated, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
        generated_raw = extract_features(generated, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
        target_validation = check_candidate(target_features, request, coordinate_features=target_raw)
        generated_validation = check_candidate(generated_features, request, coordinate_features=generated_raw)
        target_sg = SpacegroupAnalyzer(target, symprec=cfg.SYMPREC,
                                      angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()
        generated_sg = SpacegroupAnalyzer(generated, symprec=cfg.SYMPREC,
                                          angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()
        try:
            equivalent = bool(StructureMatcher(ltol=.2, stol=.3, angle_tol=5,
                                               primitive_cell=True, scale=True,
                                               attempt_supercell=True).fit(target, generated))
            equivalence_error = None
        except Exception as exc:
            equivalent, equivalence_error = False, f"{type(exc).__name__}: {exc}"
    formula_match = formula_key(assessment["formula"]) == formula_key(generated.composition)
    target_formula_match = formula_key(target.composition) == formula_key(generated.composition)
    quality_pass = bool(target_validation.get("accepted") and generated_validation.get("accepted"))
    generation_report = assessment.get("generation_report") or {}
    generator_admission_pass = bool(
        generation_report.get("accepted_model_found") is True
        and generation_report.get("status") == "success"
    )
    candidate_found = generation_report.get("accepted_model_found") is True
    structural_constraint_pass = bool(
        quality_pass
        and formula_match
        and target_formula_match
        and target_sg == generated_sg
        and request.get("space_group") == generated_sg
        and candidate_found
    )
    return {
        "generated_path": str(generated_path.resolve()),
        "generated_formula": generated.composition.reduced_formula,
        "target_formula_match": target_formula_match,
        "request_formula_match": formula_match,
        "target_space_group_number": target_sg,
        "generated_space_group_number": generated_sg,
        "request_space_group_match": request.get("space_group") in (None, generated_sg),
        "target_space_group_match": target_sg == generated_sg,
        "target_constraint_validation": _validation_summary(target_validation),
        "generated_constraint_validation": _validation_summary(generated_validation),
        "all_explicit_constraints_match_both_structures": quality_pass,
        "structural_constraint_pass": structural_constraint_pass,
        "generator_admission_pass": generator_admission_pass,
        "generator_report_status": generation_report.get("status"),
        "generator_accepted_model_found": generation_report.get("accepted_model_found"),
        "high_quality_constraint_pass": bool(
            assessment["source_quality"]["high_quality"] and structural_constraint_pass
        ),
        "strict_high_quality_pass": bool(
            assessment["source_quality"]["high_quality"]
            and structural_constraint_pass and generator_admission_pass
        ),
        "core_constraint_pass": structural_constraint_pass,
        "core_admitted_pass": bool(structural_constraint_pass and generator_admission_pass),
        "structure_matcher_equivalent": equivalent,
        "structure_matcher_error": equivalence_error,
        "generated_cell_convention": generated_convention,
        "exact_coordinate_or_lattice_equality_required": False,
        "equivalence_scope": "StructureMatcher equivalence is reported separately; primary pass compares the text constraints.",
    }


def _summarize(results: list[dict], partition: str, database_report: dict) -> dict:
    assessed = [row for row in results if row.get("preflight_status") == "ok"]
    attempted = [row for row in assessed if row.get("generation_attempted")]
    high_quality = [row for row in assessed if row["source_quality"]["high_quality"]]
    core_quality = [row for row in assessed if row.get("core_source_quality")]
    passes = [row for row in high_quality
              if (row.get("comparison") or {}).get("strict_high_quality_pass")
              and (row.get("generation_report") or {}).get("accepted_model_found") is True
              and (row.get("generation_report") or {}).get("status") == "success"]
    high_quality_constraint_passes = [row for row in high_quality
              if (row.get("comparison") or {}).get("high_quality_constraint_pass")]
    core_passes = [row for row in core_quality
                   if (row.get("comparison") or {}).get("core_constraint_pass")]
    core_admitted_passes = [row for row in core_quality
              if (row.get("comparison") or {}).get("core_admitted_pass")]
    summary = {
        "partition": partition,
        "cases_requested": len(results),
        "preflight_ok": len(assessed),
        "preflight_errors": sum(row.get("preflight_status") != "ok" for row in results),
        "high_quality_cases": len(high_quality),
        "generation_attempted": len(attempted),
        "generation_output_written": sum(bool(row.get("output_written")) for row in attempted),
        "generator_admission_passes": sum(
            (row.get("generation_report") or {}).get("accepted_model_found") is True
            and (row.get("generation_report") or {}).get("status") == "success"
            for row in attempted),
        "high_quality_joint_passes": len(passes),
        "high_quality_joint_pass_rate": len(passes) / len(high_quality) if high_quality else None,
        "high_quality_constraint_passes": len(high_quality_constraint_passes),
        "high_quality_constraint_pass_rate": (len(high_quality_constraint_passes) / len(high_quality)
                                               if high_quality else None),
        "high_quality_constraint_target_rate_reached": bool(
            high_quality and len(high_quality_constraint_passes) / len(high_quality) >= 0.70
        ),
        "core_quality_cases": len(core_quality),
        "core_generation_attempted": sum(bool(row.get("generation_attempted")) for row in core_quality),
        "core_joint_passes": len(core_passes),
        "core_joint_pass_rate": len(core_passes) / len(core_quality) if core_quality else None,
        "core_admitted_passes": len(core_admitted_passes),
        "core_admitted_pass_rate": (len(core_admitted_passes) / len(core_quality)
                                     if core_quality else None),
        "core_target_rate_reached": bool(
            core_quality and len(core_passes) / len(core_quality) >= 0.70
        ),
        "target_rate": 0.70,
        "target_rate_reached": bool(high_quality and len(passes) / len(high_quality) >= 0.70),
        "formula_matches": sum(bool((row.get("comparison") or {}).get("request_formula_match")) for row in attempted),
        "space_group_matches": sum(bool((row.get("comparison") or {}).get("request_space_group_match")) for row in attempted),
        "descriptor_constraints_match": sum(bool((row.get("comparison") or {}).get(
            "all_explicit_constraints_match_both_structures")) for row in attempted),
        "structure_matcher_equivalent": sum(bool((row.get("comparison") or {}).get(
            "structure_matcher_equivalent")) for row in attempted),
        "database_exclusion": database_report,
        "scope": "A counted pass requires a high-quality source description, generator admission (accepted_model_found=true and status=success), exact formula and parsed space group, and every extracted supported hard constraint passing on both target and generated CIF. StructureMatcher equivalence is reported separately; this does not prove physical stability or reconstruct omitted prose.",
        "core_scope": "Core constraint pass requires exact formula and requested space group, all extracted supported hard constraints to pass on both the paired MP target and generated CIF, and an accepted candidate. A preliminary candidate may pass this structural-constraint metric; core_admitted_pass_rate separately requires generator status success. Unverified prose remains unresolved and full-text success is counted only by high_quality_joint_pass_rate.",
    }
    categories = Counter()
    for row in attempted:
        comparison = row.get("comparison") or {}
        for category, value in (comparison.get("generated_constraint_validation") or {}).get("category_matches", {}).items():
            if value is not None:
                categories[category + ".checked"] += 1
                categories[category + ".passed"] += int(value)
    summary["constraint_category_counts"] = dict(categories)
    return summary


def run(args) -> dict:
    if args.allow_core_generation and args.partition != "development":
        raise ValueError("--allow-core-generation is restricted to the development partition.")
    experimental_options, experimental_metadata = _experimental_options(args)
    dataset = args.dataset.resolve()
    manifest_path = dataset / "manifest.json"
    manifest_hash = _sha256(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    all_cases = manifest["cases"]
    cases = all_cases if args.partition == "all" else [case for case in all_cases
             if case.get("partition") == args.partition]
    if args.case_id:
        requested = set(args.case_id)
        cases = [case for case in cases if case["material_id"] in requested]
    if args.limit:
        cases = cases[:args.limit]
    if not cases:
        raise ValueError("No matching benchmark cases.")

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source_db = args.source_database.resolve()
    masked_root = out / "masked_library"
    exclusion_path = masked_root / "database_exclusion.json"
    if exclusion_path.is_file():
        database_report = json.loads(exclusion_path.read_text(encoding="utf-8"))
        if database_report["dataset_manifest_sha256"] != manifest_hash:
            raise ValueError("Existing isolated database belongs to a different dataset manifest.")
    else:
        database_report = mask_reference_database(source_db, masked_root / "structures.sqlite",
                                                  all_cases, manifest_hash)
    if database_report.get("remaining_target_ids") or database_report.get("remaining_target_formulas"):
        raise RuntimeError("Isolated reference database failed target leakage check.")

    metadata_path = out / "run_metadata.json"
    metadata = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": str(dataset), "dataset_manifest_sha256": manifest_hash,
        "partition": args.partition, "case_ids": [case["material_id"] for case in cases],
        "source_code_sha256": _code_hashes(), "source_database_sha256": database_report["source_database_sha256"],
        "masked_database_sha256": _sha256(masked_root / "structures.sqlite"),
        "timeout_seconds": args.timeout_seconds, "search": not args.no_search,
        "mattergen": False, "export_visuals": False,
        "experimental_backend": experimental_metadata,
        "quality_rule": "strict text quality requires formula and explicit space group to match the target; target-validated coordination, explicit hard polyhedron shape, and grounded corner/edge/face sharing; no parser conflicts, unread prose, unverified terms, or failed/incomplete target checks.",
        "generation_rule": "strict full-text pass requires strict text quality, accepted_model_found=true, status=success, and the same explicit hard constraints plus exact formula and parsed space group on target and generated CIF. Structural-constraint pass is reported separately and permits an accepted preliminary candidate; it does not count as full-text success or generator admission.",
        "core_generation_enabled": args.allow_core_generation,
    }
    if metadata_path.exists():
        previous = json.loads(metadata_path.read_text(encoding="utf-8"))
        stable = ("dataset_manifest_sha256", "partition", "case_ids", "source_code_sha256",
                  "source_database_sha256", "masked_database_sha256", "timeout_seconds", "search",
                  "core_generation_enabled", "experimental_backend")
        if any(previous.get(key) != metadata.get(key) for key in stable):
            raise ValueError("Run directory metadata differs; use a new output folder after code or settings changes.")
    else:
        _write_json(metadata_path, metadata)

    results = []
    for index, case in enumerate(cases, 1):
        case_dir = out / "cases" / case["material_id"]
        record_path = case_dir / "benchmark.json"
        if record_path.is_file():
            previous = json.loads(record_path.read_text(encoding="utf-8"))
            generation_finished = previous.get("generation_attempted") or previous.get("generation_status") == "skipped_low_source_quality"
            preflight_finished = args.preflight_only and previous.get("run_stage") == "preflight_complete"
            if (previous.get("description_sha256") == case.get("description_sha256")
                    and (generation_finished or preflight_finished)):
                results.append(previous)
                print(f"[{index}/{len(cases)}] {case['material_id']}: resumed {previous['generation_status']}", flush=True)
                continue
        case_dir.mkdir(parents=True, exist_ok=True)
        try:
            assessment = _assess_case(case, dataset)
            row = {**assessment, "preflight_status": "ok", "generation_status": None,
                   "output_written": False, "comparison": None}
        except Exception as exc:
            row = {"material_id": case["material_id"], "formula": case.get("formula"),
                   "partition": case.get("partition"), "preflight_status": "error",
                   "error": f"{type(exc).__name__}: {exc}", "generation_status": None,
                   "output_written": False, "comparison": None}
            _write_json(record_path, row)
            results.append(row)
            print(f"[{index}/{len(cases)}] {case['material_id']}: PREFLIGHT ERROR {row['error']}", flush=True)
            continue
        if args.preflight_only:
            row["core_source_quality"] = _core_source_quality(row)
            row["run_stage"] = "preflight_complete"
            _write_json(record_path, row)
            results.append(row)
            print(f"[{index}/{len(cases)}] {case['material_id']}: "
                  f"quality={row['source_quality']['high_quality']} "
                  f"core={row['core_source_quality']}", flush=True)
            continue

        row["core_source_quality"] = _core_source_quality(row)
        allow_for_generation = row["source_quality"]["high_quality"] or (
            args.allow_core_generation and row["core_source_quality"]
        )
        if not allow_for_generation:
            row["generation_status"] = "skipped_low_source_quality"
            row["generation_attempted"] = False
            row["skip_reason"] = "Description does not pass the selected source-quality gate."
            _write_json(record_path, row)
            results.append(row)
            print(f"[{index}/{len(cases)}] {case['material_id']}: quality=False generation=skipped", flush=True)
            continue

        row["generation_attempted"] = True
        try:
            from generation_runtime import run_generation
            seed = int(hashlib.sha256(case["material_id"].encode()).hexdigest()[:8], 16)
            outcome = run_generation(
                row["request"], case_dir,
                timeout_seconds=args.timeout_seconds,
                database_root=masked_root,
                search=not args.no_search,
                use_mattergen=False,
                seed=seed,
                export_visuals=False,
                **experimental_options,
            )
            row["generation_status"] = outcome.get("status")
            row["generation_outcome"] = outcome
        except Exception as exc:
            row["generation_status"] = "error"
            row["generation_error"] = f"{type(exc).__name__}: {exc}"
        report_path = case_dir / "report.json"
        if report_path.is_file():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            row["generation_report"] = {
                "status": report.get("status"), "output_written_this_run": report.get("output_written_this_run"),
                "accepted_model_found": report.get("accepted_model_found"),
                "selected_source": report.get("selected_source"), "selected": report.get("selected"),
                "actual_space_group": report.get("actual_space_group"),
                "seconds": report.get("seconds"), "unknown_fields": report.get("unknown_fields"),
                "unmet_constraints": report.get("unmet_constraints"),
                "selected_reference": report.get("selected_reference"),
                "experimental_stages": [stage for stage in report.get("stages", [])
                                        if stage.get("backend") == "LapidaryEngine-compatible feedback loop"
                                        or stage.get("source") == "Chemeleon experimental"],
                **{key: report.get(key) for key in (
                    "stages", "stage_counts", "output_validation", "experimental_full",
                    "cif_export", "symmetry_validation", "primary_output_sha256",
                    "primary_output_sha256_before_this_run", "staging_written", "published",
                    "rollback_attempted", "rollback_succeeded", "rollback_error")},
                "candidate_sources": [candidate.get("source") for candidate in report.get("candidates", [])],
                "candidate_material_ids": [candidate.get("material_id") for candidate in report.get("candidates", [])
                                           if candidate.get("material_id")],
            }
        output_path = case_dir / "model.cif"
        row["output_written"] = output_path.is_file()
        if row["output_written"]:
            try:
                row["comparison"] = _compare_generated(row, output_path)
                target_id_leaked = case["material_id"] in json.dumps(row.get("generation_report", {}))
                row["target_material_id_leaked_into_candidates"] = target_id_leaked
                if target_id_leaked:
                    for key in ("strict_high_quality_pass", "high_quality_constraint_pass",
                                "core_constraint_pass", "core_admitted_pass"):
                        row["comparison"][key] = False
            except Exception as exc:
                row["comparison_error"] = f"{type(exc).__name__}: {exc}"
        _write_json(record_path, row)
        results.append(row)
        passed = bool((row.get("comparison") or {}).get("strict_high_quality_pass"))
        print(f"[{index}/{len(cases)}] {case['material_id']}: quality={row['source_quality']['high_quality']} "
              f"core={row['core_source_quality']} "
              f"generated={row['generation_status']} "
              f"constraint_pass={bool((row.get('comparison') or {}).get('core_constraint_pass'))} "
              f"strict_pass={passed}", flush=True)

    summary = _summarize(results, args.partition, database_report)
    summary["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
    _write_json(out / "summary.json", summary)
    _write_json(out / "results.json", {"summary": summary, "rows": results})
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--source-database", type=Path, default=ROOT / "database" / "structures.sqlite")
    parser.add_argument("--partition", choices=("development", "blind", "all"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--case-id", nargs="+")
    parser.add_argument("--timeout-seconds", type=float, default=cfg.GENERATION_TIMEOUT_SECONDS)
    parser.add_argument("--no-search", action="store_true")
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--allow-core-generation", action="store_true",
                        help="development only: generate cases whose parsed core facts match the paired MP CIF; strict score remains separate")
    parser.add_argument("--chemeleon", action="store_true",
                        help="enable the experimental Chemeleon backend; local checkpoints are required")
    parser.add_argument("--chemeleon-model", type=Path, help="local Chemeleon general-text checkpoint")
    parser.add_argument("--chemeleon-clip-model", type=Path, help="local Crystal CLIP checkpoint")
    parser.add_argument("--chemeleon-count", type=int, default=4, help="samples per generation round")
    parser.add_argument("--lapidary-full", action="store_true", help="run all eight strict experimental stages")
    parser.add_argument("--lapidary-rounds", type=int, default=0,
                        help="additional hard-validator feedback rounds after the first sampling")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
