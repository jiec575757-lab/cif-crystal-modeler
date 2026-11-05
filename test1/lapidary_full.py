"""Fail-closed orchestration of the complete experimental Lapidary chain.

The ordinary CIF Modeler pipeline has several useful fallbacks.  This module
is deliberately different: an experimental comparison is only interpretable
when every stage runs, so a missing dependency or failed check aborts the job
without invoking retrieval, prototypes, MatterGen, or a composition-only
placeholder.  The old primary CIF is never overwritten on failure.

Stages:
    model_load -> initial_sampling -> robocrys -> llm_revision -> ranking
    -> continuation -> cif_roundtrip -> final_validation

Production callers use the real Chemeleon, Robocrystallographer, SMACT, LLM,
and Crystal CLIP implementations.  Keyword-only dependency objects exist for
tests and for a controlled deployment; they do not change the acceptance
contract.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
import shutil
from pathlib import Path
import tempfile
import time
from typing import Any, Callable

from pymatgen.core import Structure

import cif_modeler  # noqa: F401  (ensures the package's module search path)
import pipeline_config as cfg
from candidate_policy import candidate_admission, candidate_metadata
from lapidary_refiner import (build_revision_request, continuation_metadata,
                              continue_with_partial_noise, hard_facts, llm_revision)
from modeling_engine import evaluate, row_cif_text
from structure_database import formula_key
from symmetry_export import export_cif, inspect_cif_export


STAGES = (
    "model_load",
    "initial_sampling",
    "robocrys",
    "llm_revision",
    "ranking",
    "continuation",
    "cif_roundtrip",
    "final_validation",
)


def _json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n",
                         encoding="utf-8")
    os.replace(temporary, path)


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stage(stages: list[dict[str, Any]], name: str, status: str, **details: Any) -> dict[str, Any]:
    row = {"stage": name, "status": status, **details}
    stages.append(row)
    return row


def _default_llm_call(prompt: str, *, timeout: float = 60, config=None) -> str:
    """Use the project's configured OpenAI-compatible LLM endpoint.

    The converter exposes the environment/config handling already used by the
    application.  It returns raw text and raises on missing credentials, so a
    strict run cannot silently use a rule-based extractor in place of the LLM.
    """
    import llm_converter

    config = config or llm_converter.ConverterConfig.from_env()
    if isinstance(config, dict):
        config = llm_converter.ConverterConfig(**config)
    config = llm_converter.ConverterConfig(
        model=config.model, base_url=config.base_url, api_key_env=config.api_key_env,
        timeout_seconds=float(timeout), response_format='json_object',
        failure_policy='raise', max_input_chars=config.max_input_chars).checked()
    envelope = llm_converter.chat_transport(config, {
        'model': config.model,
        'messages': [{'role': 'user', 'content': prompt}],
        'response_format': {'type': 'json_object'},
    })
    choices = envelope.get('choices') if isinstance(envelope, dict) else None
    if not choices or not isinstance(choices, list):
        raise RuntimeError('LLM response has no choices')
    choice = choices[0]
    if choice.get('finish_reason') != 'stop':
        raise RuntimeError('LLM response did not finish normally: '
                           f"{choice.get('finish_reason')!r}")
    content = (choice.get('message') or {}).get('content')
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError('LLM response content is empty')
    return content


def _default_robocrys(structure: Structure) -> dict[str, Any]:
    import robocrys_adapter

    return robocrys_adapter.describe_structure(structure)


def _default_clip_loader(clip_checkpoint):
    import experimental_ranking

    return experimental_ranking.load_crystal_clip(clip_checkpoint)


def _model_loader(model_checkpoint, clip_checkpoint):
    import chemeleon_backend

    return chemeleon_backend.load_model(model=model_checkpoint, clip_model=clip_checkpoint,
                                        allow_download=False)


def _sampler(request: dict[str, Any], folder: Path, *, loaded_model, count: int, seed: int,
             prompt: str | None = None, model_checkpoint=None, clip_checkpoint=None,
             timeout_seconds: float | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import chemeleon_backend

    return chemeleon_backend.generate_candidates(
        request, folder, count=count, seed=seed, prompt_override=prompt,
        model=model_checkpoint, clip_model=clip_checkpoint, allow_download=False,
        timeout_seconds=timeout_seconds, loaded_model=loaded_model)


def _rank(structure_rows, text, *, loaded_clip_model, smact_checker):
    import experimental_ranking

    return experimental_ranking.rank_admitted(
        structure_rows, text, loaded_clip_model=loaded_clip_model,
        smact_checker=smact_checker)


def _failure(folder: Path, request: dict[str, Any], stages: list[dict[str, Any]],
             reason: str, *, started: float, primary_path: Path, transaction: dict | None = None) -> dict[str, Any]:
    result = {
        "status": "failed",
        "error": reason,
        "output": None,
        "primary_output_path": str(primary_path),
        "primary_output_written": False,
        "output_written_this_run": False,
        "accepted_model_found": False,
        "benefit_assessable": False,
        "experimental_full": True,
        "stages": stages,
        "request": deepcopy(request),
        "stages_expected": list(STAGES),
        "seconds": time.time() - started,
        "stage_counts": _stage_counts(stages),
        "primary_output_sha256": _sha256(primary_path),
        **(transaction or {}),
    }
    _json_write(folder / "report.json", result)
    return result


def _check_requested_symmetry(structure: Structure, request: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

    requested = request.get("space_group")
    analyzer = SpacegroupAnalyzer(structure, symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)
    actual = analyzer.get_space_group_number()
    return (requested is None or int(actual) == int(requested)), {
        "requested_space_group": requested,
        "coordinate_space_group": int(actual),
        "matches": requested is None or int(actual) == int(requested),
    }


def _checked_export(structure: Structure, request: dict[str, Any], *, exact: bool = False):
    # Both public helpers return (restored, measured report); export_cif returns
    # (content, report). Keep the unpacking explicit so a future API change
    # fails here instead of publishing a misread CIF.
    content, export_report = export_cif(structure, preserve_exact=exact)[:2]
    restored, inspection = inspect_cif_export(
        structure, content, symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)[:2]
    if not export_report.get('passed') or not inspection.get('passed'):
        raise RuntimeError('CIF export inspection did not pass')
    return content, restored, inspection


def _validate_output(path, source, request):
    """Read actual disk bytes and independently re-evaluate the saved geometry."""
    restored, export_check = inspect_cif_export(
        source, Path(path).read_text(encoding="utf-8"),
        symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)
    if not export_check.get("passed"):
        raise RuntimeError("CIF roundtrip geometry inspection failed")
    restored.remove_oxidation_states()
    if formula_key(restored.composition) != formula_key(request["formula"]):
        raise RuntimeError("CIF composition differs from requested composition")
    symmetry_ok, symmetry = _check_requested_symmetry(restored, request)
    if not symmetry_ok:
        raise RuntimeError("CIF coordinate space group differs from requested space group")
    final_row = evaluate({"structure": restored, "source": "Lapidary partial-noise continuation",
                          "source_stage": "constrained_generation"}, request)
    admission = candidate_admission(final_row)
    if not admission.get("eligible_model"):
        raise RuntimeError("Saved CIF failed hard admission")
    return final_row, {"passed": True, "formula": restored.composition.reduced_formula,
                       "cif_export": export_check, "symmetry": symmetry, "admission": admission}


def _stage_counts(stages: list[dict[str, Any]]) -> dict[str, int]:
    return dict(Counter(str(stage.get('stage')) for stage in stages))


def _closure_errors(stages: list[dict[str, Any]]) -> list[str]:
    counts = _stage_counts(stages)
    errors = []
    for name in STAGES:
        if counts.get(name, 0) != 1:
            errors.append(f'{name}: expected 1 execution, got {counts.get(name, 0)}')
    for stage in stages:
        if stage.get('status') != 'completed':
            errors.append(f"{stage.get('stage')}: status is {stage.get('status')!r}")
    return errors


def run(request: dict[str, Any], output_dir, *, progress: Callable[[str], None] | None = None,
        seed: int = 20261013, sample_count: int | None = None,
        model_checkpoint=None, clip_checkpoint=None, timeout_seconds: float | None = 1800,
        model_loader: Callable[..., dict[str, Any]] | None = None,
        sampler: Callable[..., tuple[list[dict[str, Any]], dict[str, Any]]] | None = None,
        robocrys: Callable[[Structure], dict[str, Any]] | None = None,
        llm_call: Callable[..., str] | None = None,
        ranker: Callable[..., dict[str, Any]] | None = None,
        continuation: Callable[..., dict[str, Any]] | None = None,
        smact_checker: Callable[[str], dict[str, Any]] | None = None,
        loaded_model: Any | None = None,
        loaded_clip_model: Any | None = None, llm_config=None) -> dict[str, Any]:
    """Run the strict chain once; return a report and atomically publish a CIF.

    ``loaded_model``/``loaded_clip_model`` are test/deployment injections.  All
    other dependency functions have production defaults.  A strict run never
    calls the ordinary retrieval or prototype pipeline.
    """
    progress = progress or (lambda _text: None)
    folder = Path(output_dir).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    primary_path = folder / "model.cif"
    previous_bytes = primary_path.read_bytes() if primary_path.is_file() else None
    primary_hash_before = _sha256(primary_path)
    transaction = {"primary_output_sha256_before_this_run": primary_hash_before,
                   "staging_written": False, "published": False,
                   "rollback_attempted": False, "rollback_succeeded": None,
                   "rollback_error": None, "output_validation": {"passed": False}}
    started = time.time()
    stages: list[dict[str, Any]] = []
    count = int(cfg.CHEMELEON_SAMPLE_COUNT if sample_count is None else sample_count)
    model_loader = model_loader or _model_loader
    sampler = sampler or _sampler
    robocrys = robocrys or _default_robocrys
    llm_call = llm_call or (lambda prompt, **kwargs: _default_llm_call(prompt, config=llm_config, **kwargs))
    ranker = ranker or _rank
    continuation = continuation or continue_with_partial_noise
    # None is intentional: experimental_ranking.smact_charge_check already
    # invokes the real SMACT backend when no checker was injected. Wrapping it
    # here would run a second SMACT call for every candidate.
    request = deepcopy(request)
    _json_write(folder / "input.json", request)
    (folder / "input.txt").write_text(request.get("original_text") or "\n", encoding="utf-8")

    # ---- model_load -----------------------------------------------------
    progress("严格链路：加载 Chemeleon 与 Crystal CLIP…")
    try:
        loaded = {"model": loaded_model, "clip_model": loaded_clip_model,
                  "model_loads": 1 if loaded_model is not None else 0,
                  "clip_model_loads": 1 if loaded_clip_model is not None else 0}
        if loaded_model is None:
            loaded = model_loader(model_checkpoint, clip_checkpoint)
            loaded_model = loaded.get("model")
            loaded_clip_model = loaded.get("clip_model")
        if loaded_model is None or loaded_clip_model is None:
            raise RuntimeError("Chemeleon 和 Crystal CLIP 都必须加载成功")
        _stage(stages, "model_load", "completed",
               model_loads=int(loaded.get("model_loads", 1)),
               clip_model_loads=int(loaded.get("clip_model_loads", 1)),
               checkpoint=loaded.get("checkpoint"), clip_checkpoint=loaded.get("clip_checkpoint"),
               checkpoint_sha256=_sha256(Path(loaded["checkpoint"])) if loaded.get("checkpoint") else None,
               clip_checkpoint_sha256=(_sha256(Path(loaded["clip_checkpoint"]))
                                       if loaded.get("clip_checkpoint") else None))
    except Exception as exc:
        _stage(stages, "model_load", "failed", error=f"{type(exc).__name__}: {exc}")
        return _failure(folder, request, stages, "strict model_load failed", started=started,
                        primary_path=primary_path, transaction=transaction)

    # ---- initial_sampling ----------------------------------------------
    progress("严格链路：初始采样…")
    try:
        rows, sampling_report = sampler(
            request, folder / "strict_sampling", loaded_model=loaded_model, count=count,
            seed=seed, model_checkpoint=model_checkpoint, clip_checkpoint=clip_checkpoint,
            timeout_seconds=timeout_seconds)
        if sampling_report.get("status") != "completed" or not rows:
            raise RuntimeError(sampling_report.get("reason") or "initial sampling returned no candidates")
        evaluated = []
        diagnostics = []
        for row in rows:
            try:
                evaluated.append(evaluate(row, request))
            except Exception as exc:
                diagnostics.append({"source": row.get("source"),
                                    "error": f"{type(exc).__name__}: {exc}"})
        admitted = [row for row in evaluated if candidate_admission(row).get("eligible_model")]
        if not admitted:
            raise RuntimeError("no hard-admitted initial candidate")
        _stage(stages, "initial_sampling", "completed", generated=len(rows),
               evaluated=len(evaluated), admitted=len(admitted), diagnostics=diagnostics,
               model_loads=sampling_report.get("model_loads"))
    except Exception as exc:
        _stage(stages, "initial_sampling", "failed", error=f"{type(exc).__name__}: {exc}")
        return _failure(folder, request, stages, "strict initial_sampling failed",
                        started=started, primary_path=primary_path, transaction=transaction)

    # The parent choice is deterministic: best hard-admitted candidate first.
    admitted.sort(key=lambda row: (candidate_admission(row).get("status") != "accepted",
                                   str(row.get("source", "")), int(row.get("sample", 0))))
    parent = admitted[0]

    # ---- robocrys -------------------------------------------------------
    progress("严格链路：Robocrystallographer 生成结构文字…")
    try:
        description = robocrys(parent["structure"])
        if description.get("status") != "completed" or not description.get("description"):
            raise RuntimeError(description.get("error") or "Robocrystallographer returned no description")
        _stage(stages, "robocrys", "completed", backend=description.get("backend"),
               version=description.get("version"), description=description["description"])
    except Exception as exc:
        _stage(stages, "robocrys", "failed", error=f"{type(exc).__name__}: {exc}")
        return _failure(folder, request, stages, "strict robocrys failed", started=started,
                        primary_path=primary_path, transaction=transaction)

    # ---- llm_revision ---------------------------------------------------
    progress("严格链路：LLM 严格 JSON 反馈改写…")
    try:
        revision_request = build_revision_request(request, admitted, description)
        revised = llm_revision(revision_request, llm_call=llm_call)
        if revised.get("status") != "completed":
            raise RuntimeError(revised.get("reason") or "LLM revision failed")
        _stage(stages, "llm_revision", "completed", revised_prompt=revised["revised_prompt"],
               changes=revised.get("changes", []), preserved_constraints=revised.get("preserved_constraints", []),
               unsupported_changes=revised.get("unsupported_changes", []))
    except Exception as exc:
        _stage(stages, "llm_revision", "failed", error=f"{type(exc).__name__}: {exc}")
        return _failure(folder, request, stages, "strict llm_revision failed", started=started,
                        primary_path=primary_path, transaction=transaction)

    # ---- ranking --------------------------------------------------------
    progress("严格链路：Crystal CLIP/SMACT 排序（只重排已通过硬验收的候选）…")
    try:
        ranking = ranker(admitted, revised["revised_prompt"], loaded_clip_model=loaded_clip_model,
                         smact_checker=smact_checker)
        if ranking.get("status") != "completed" or not ranking.get("admission_unchanged"):
            raise RuntimeError(ranking.get("reason") or "ranking was partial or changed admission")
        ranked_rows = ranking.get("rows") or []
        ranked_admitted = [row for row in ranked_rows if candidate_admission(row).get("eligible_model")]
        if not ranked_admitted:
            raise RuntimeError("ranking left no hard-admitted parent")
        parent = ranked_admitted[0]
        _stage(stages, "ranking", "completed", clip=ranking.get("clip"),
               smact=ranking.get("smact"), ranked_indices=ranking.get("ranked_indices"),
               parent_source=parent.get("source"), parent_sample=parent.get("sample"))
    except Exception as exc:
        _stage(stages, "ranking", "failed", error=f"{type(exc).__name__}: {exc}")
        return _failure(folder, request, stages, "strict ranking failed", started=started,
                        primary_path=primary_path, transaction=transaction)

    # ---- continuation ---------------------------------------------------
    progress("严格链路：半程加噪续生成…")
    try:
        continued = continuation(loaded_model, parent, prompt=revised["revised_prompt"], seed=seed,
                                 parent_index=parent.get("sample", 0), parent_source=parent.get("source"))
        if continued.get("status") != "completed" or continued.get("structure") is None:
            raise RuntimeError(continued.get("reason") or "continuation unavailable")
        child = {"structure": continued["structure"],
                 "source": "Lapidary partial-noise continuation",
                 "source_stage": "constrained_generation",
                 "continuation": continuation_metadata(continued),
                 "assumptions": ["由已通过硬验收的父结构进行部分加噪续生成；最终仍需独立 CIF 回读验收。"]}
        child = evaluate(child, request)
        if not candidate_admission(child).get("eligible_model"):
            raise RuntimeError("continued structure did not pass hard admission")
        metadata = continuation_metadata(continued)
        metadata.pop("status", None)
        metadata.setdefault("parent_source", parent.get("source"))
        _stage(stages, "continuation", "completed", **metadata)
    except Exception as exc:
        _stage(stages, "continuation", "failed", error=f"{type(exc).__name__}: {exc}")
        return _failure(folder, request, stages, "strict continuation failed", started=started,
                        primary_path=primary_path, transaction=transaction)

    # Write staging, validate, atomically publish, then validate disk bytes again.
    # Roll back any publication failure, including a failure after replacement.
    progress("严格链路：写入暂存 CIF，发布并回读验收…")
    staging = Path(tempfile.mkdtemp(prefix=".lapidary_staging_", dir=folder))
    staging_path = staging / "model.cif"
    active_stage = "cif_roundtrip"
    try:
        content = row_cif_text(child, request)
        staging_path.write_text(content, encoding="utf-8")
        transaction["staging_written"] = True
        _, staging_validation = _validate_output(staging_path, child["structure"], request)
        _stage(stages, "cif_roundtrip", "completed", **staging_validation)
        active_stage = "final_validation"
        os.replace(staging_path, primary_path)
        transaction["published"] = True
        final_row, output_validation = _validate_output(primary_path, child["structure"], request)
        transaction["output_validation"] = output_validation
        _stage(stages, "final_validation", "completed", **output_validation)
        closure_errors = _closure_errors(stages)
        if closure_errors:
            raise RuntimeError("strict stage closure failed: " + "; ".join(closure_errors))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if stages and stages[-1]["stage"] == active_stage:
            stages[-1].update(status="failed", error=error)
        else:
            _stage(stages, active_stage, "failed", error=error)
        transaction["output_validation"] = {"passed": False, "error": error}
        transaction["rollback_attempted"] = True
        try:
            if previous_bytes is None:
                primary_path.unlink(missing_ok=True)
            else:
                recovery_path = staging / "previous.cif"
                recovery_path.write_bytes(previous_bytes)
                os.replace(recovery_path, primary_path)
            transaction["rollback_succeeded"] = _sha256(primary_path) == primary_hash_before
            if not transaction["rollback_succeeded"]:
                raise RuntimeError("restored bytes do not match previous CIF hash")
        except Exception as rollback_exc:
            transaction["rollback_succeeded"] = False
            transaction["rollback_error"] = f"{type(rollback_exc).__name__}: {rollback_exc}"
        return _failure(folder, request, stages, f"strict {active_stage} failed",
                        started=started, primary_path=primary_path, transaction=transaction)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    symmetry = output_validation["symmetry"]
    final_admission = output_validation["admission"]
    export_check = output_validation["cif_export"]
    primary_written = _sha256(primary_path)
    result = {
        "status": "success",
        "output": str(primary_path),
        "primary_output_path": str(primary_path),
        "primary_output_written": True,
        "output_written_this_run": True,
        "accepted_model_found": True,
        "benefit_assessable": False,
        "benefit_assessment_reason": "A single run cannot measure benefit; use the paired benchmark comparator.",
        "experimental_full": True,
        "stages": stages,
        "stages_expected": list(STAGES),
        "request": deepcopy(request),
        "selected_source": child["source"],
        "selected": 1,
        "actual_space_group": symmetry["coordinate_space_group"],
        "assumptions": child.get("assumptions", []),
        "unknown_fields": [],
        "pending_sentences": [],
        "unmet_constraints": [check for check in final_row["validation"].get("checks", [])
                              if not check.get("match")],
        "candidate_differences": [],
        "cif_export": export_check,
        "symmetry_validation": symmetry,
        "selection": {"kind": "strict_experimental_candidate",
                      "reason": "八阶段严格链路完成，最终 CIF 回读通过组成和空间群检查。",
                      "source_stage": "constrained_generation",
                      "admission": final_admission},
        "primary_output_sha256": primary_written,
        "primary_output_sha256_before_this_run": primary_hash_before,
        "seconds": time.time() - started,
        "candidates": [candidate_metadata(child, 1, None)],
        "stage_counts": _stage_counts(stages),
        **transaction,
    }
    _json_write(folder / "report.json", result)
    try:
        from modeling_engine import write_model_summary
        write_model_summary(folder, result)
        result["summary_file"] = str(folder / "modeling_summary.md")
        _json_write(folder / "report.json", result)
    except Exception as exc:
        result["summary_error"] = f"{type(exc).__name__}: {exc}"
        _json_write(folder / "report.json", result)
    progress("严格链路完成，主 CIF 已原子发布。")
    return result
