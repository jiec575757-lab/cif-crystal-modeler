"""Ranking signals for Lapidary experiments, separate from hard admission.

Crystal CLIP and SMACT are auxiliary evidence. They are permitted to order
rows that already passed the application's deterministic hard checks; neither
signal can mutate accepted, eligible_model, or can_select.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib
import math
import os
from pathlib import Path
from typing import Any

import pipeline_config as cfg


def _atoms_to_pyg_data():
    """Load the public graph converter even when optional package deps are absent.

    The Crystal CLIP checkpoint itself needs the full Chemeleon runtime, but
    the graph adapter only needs torch, torch-geometric and ASE.  Keeping this
    small fallback makes the ranking interface testable in a lightweight
    environment without claiming that a real checkpoint is available.
    """
    try:
        from chemeleon.datasets.dataset_utils import atoms_to_pyg_data
        return atoms_to_pyg_data
    except Exception:
        import importlib.util
        source = Path(__file__).resolve().parent / 'vendor' / 'chemeleon_src' / 'chemeleon' / 'datasets' / 'dataset_utils.py'
        if not source.is_file():
            raise
        spec = importlib.util.spec_from_file_location('cif_modeler_dataset_utils', source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.atoms_to_pyg_data


def _sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _smact_result(result):
    """Normalize the public SMACT return value across releases."""
    candidates = None
    valid = result
    if isinstance(result, tuple):
        if len(result) >= 2:
            valid, candidates = result[0], result[1]
        elif len(result) == 1:
            valid = result[0]
    if valid is None:
        values = []
    elif isinstance(valid, (bool, int)):
        values = [valid]
    else:
        try:
            values = list(valid)
        except TypeError:
            values = [valid]
    candidate_count = None
    if candidates is not None:
        try:
            candidate_count = len(candidates)
        except TypeError:
            candidate_count = None
    return values, candidate_count


def smact_charge_check(formula: str, *, checker=None) -> dict[str, Any]:
    """Check composition-level charge neutrality with SMACT."""
    try:
        if checker is None:
            from smact.screening import smact_validity
            from pymatgen.core import Composition
            result = smact_validity(Composition(formula))
        else:
            result = checker(formula)
        values, candidate_count = _smact_result(result)
        passed = bool(values) and all(bool(value) for value in values)
        return {"status": "pass" if passed else "fail", "backend": "SMACT",
                "reason": None, "candidate_count": candidate_count if candidate_count is not None else len(values),
                "values": [bool(value) for value in values]}
    except Exception as exc:
        return {"status": "unverified", "backend": "SMACT",
                "reason": f"{type(exc).__name__}: {exc}"}


def _clip_checkpoint() -> str | None:
    return os.environ.get("CIFBUILDER_CRYSTAL_CLIP_MODEL") or getattr(cfg, "CHEMELEON_CLIP_MODEL", None)


def load_crystal_clip(checkpoint: str | Path | None = None):
    """Load a local Crystal CLIP checkpoint through the vendored public class."""
    value = checkpoint or _clip_checkpoint()
    if not value:
        raise FileNotFoundError("Crystal CLIP checkpoint is not configured")
    path = Path(value).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Crystal CLIP checkpoint does not exist: {path}")
    module = importlib.import_module("chemeleon.text_encoder.crystal_clip")
    klass = getattr(module, "CrystalClip")
    loaded = klass.load_from_checkpoint(str(path), map_location="cpu")
    loaded.eval()
    return loaded, path


def _checked_scores(values, eligible):
    """A complete bijection is required: one finite score per admitted row."""
    if isinstance(values, dict):
        values = values.get("scores", values.get("cosine"))
    if values is None:
        raise ValueError("CLIP score payload has neither 'scores' nor 'cosine'")
    try:
        values = list(values)
    except TypeError as exc:
        raise ValueError("CLIP score payload is not a sequence") from exc
    indices = [index for index, _ in eligible]
    if len(values) != len(indices):
        raise ValueError("CLIP score count differs from eligible candidate count")
    records = []
    for position, value in enumerate(values):
        if isinstance(value, dict):
            if "eligible_index" not in value or "cosine" not in value:
                raise ValueError("CLIP score record must contain eligible_index and cosine")
            index = value["eligible_index"]
            try:
                score = float(value["cosine"])
            except (TypeError, ValueError) as exc:
                raise ValueError("CLIP cosine is not a finite number") from exc
        else:
            index = indices[position]
            try:
                score = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("CLIP cosine is not a finite number") from exc
        if not isinstance(index, int) or isinstance(index, bool) or not math.isfinite(score):
            raise ValueError("invalid CLIP candidate index or non-finite score")
        records.append({"eligible_index": index, "cosine": score})
    if sorted(record["eligible_index"] for record in records) != sorted(indices):
        raise ValueError("CLIP score indices are duplicate, missing or extra")
    return records


def crystal_clip_scores(structure_rows: list[dict[str, Any]], text: str, *, checkpoint=None,
                        clip_scorer=None, loaded_clip_model=None) -> dict[str, Any]:
    """Cosine similarity for rows already admitted by the hard validator."""
    from candidate_policy import candidate_admission
    eligible = [(index, row) for index, row in enumerate(structure_rows)
                if row.get("structure") is not None and candidate_admission(row).get("eligible_model")]
    if not eligible:
        return {"status": "skipped", "reason": "no hard-admitted candidates", "scores": []}
    try:
        if clip_scorer is not None:
            values = clip_scorer([row["structure"] for _, row in eligible], text)
            scores = _checked_scores(values, eligible)
            return {"status": "completed", "backend": "Crystal CLIP", "text": text, "scores": scores}
        import torch
        from pymatgen.io.ase import AseAtomsAdaptor
        atoms_to_pyg_data = _atoms_to_pyg_data()
        if loaded_clip_model is None:
            loaded, path = load_crystal_clip(checkpoint)
            checkpoint_hash = _sha256(path)
        else:
            loaded, checkpoint_hash = loaded_clip_model, None
            # Accept both a model object and a (model, checkpoint_path)
            # tuple.  Unit tests pass the tuple; production passes the object.
            if isinstance(loaded, tuple):
                loaded = loaded[0]
        texts = [text] * len(eligible)
        with torch.inference_mode():
            # Public CrystalClip.get_text_embeds(texts) obtains the device
            # from the loaded module itself.
            text_embed = loaded.get_text_embeds(texts)
            graphs = [atoms_to_pyg_data(AseAtomsAdaptor.get_atoms(row["structure"])) for _, row in eligible]
            batch = __import__("torch_geometric.data", fromlist=["Batch"]).Batch.from_data_list(graphs).to(loaded.device)
            graph_embed = loaded.get_graph_embeds(batch)
            if (text_embed.ndim != 2 or graph_embed.ndim != 2
                    or text_embed.shape != graph_embed.shape
                    or text_embed.shape[0] != len(eligible)):
                raise ValueError("CLIP embedding batches must have matching [candidate, feature] dimensions")
            if (not torch.isfinite(text_embed).all() or not torch.isfinite(graph_embed).all()
                    or (text_embed.norm(dim=-1) == 0).any() or (graph_embed.norm(dim=-1) == 0).any()):
                raise ValueError("CLIP embeddings must be finite and nonzero")
            text_norm = torch.nn.functional.normalize(text_embed.float(), dim=-1)
            graph_norm = torch.nn.functional.normalize(graph_embed.float(), dim=-1)
            cosine = (text_norm * graph_norm).sum(dim=-1).cpu().tolist()
        scores = _checked_scores(cosine, eligible)
        if checkpoint_hash:
            for item in scores:
                item["checkpoint_sha256"] = checkpoint_hash
        return {"status": "completed", "backend": "Crystal CLIP", "text": text,
                **({"checkpoint_sha256": checkpoint_hash} if checkpoint_hash else {}), "scores": scores}
    except ValueError as exc:
        return {"status": "failed", "backend": "Crystal CLIP",
                "reason": str(exc), "scores": []}
    except Exception as exc:
        return {"status": "unavailable", "backend": "Crystal CLIP",
                "reason": f"{type(exc).__name__}: {exc}", "scores": []}


def _admission_snapshot(rows):
    from candidate_policy import candidate_admission
    return [{"accepted": deepcopy((row.get("validation") or {}).get("accepted")),
             "admission": deepcopy(candidate_admission(row))} for row in rows]


def rank_admitted(structure_rows: list[dict[str, Any]], text: str, *, clip_checkpoint=None,
                  clip_scorer=None, smact_checker=None, loaded_clip_model=None) -> dict[str, Any]:
    """Compute CLIP/SMACT evidence and return admitted rows in ranked order."""
    from candidate_policy import candidate_admission
    before = _admission_snapshot(structure_rows)
    clip = crystal_clip_scores(structure_rows, text, checkpoint=clip_checkpoint,
                               clip_scorer=clip_scorer, loaded_clip_model=loaded_clip_model)
    eligible_indices = [index for index, row in enumerate(structure_rows)
                        if row.get("structure") is not None and candidate_admission(row).get("eligible_model")]
    if not eligible_indices:
        return {"status": "skipped", "ranking_applied": False, "reason": "no hard-admitted candidates",
                "clip": clip, "smact": {}, "ranked_indices": [], "rows": structure_rows,
                "admission_unchanged": True}
    if clip.get("status") != "completed":
        return {"status": "failed", "ranking_applied": False, "clip": clip, "smact": {},
                "reason": clip.get("reason") or "incomplete CLIP scores", "ranked_indices": [],
                "rows": structure_rows, "admission_unchanged": before == _admission_snapshot(structure_rows)}
    clip_map = {item["eligible_index"]: item["cosine"] for item in clip.get("scores", [])}
    smact = {}
    for index in eligible_indices:
        formula = getattr(structure_rows[index].get("structure"), "composition", None)
        smact[str(index)] = smact_charge_check(formula.formula if formula is not None else "",
                                                checker=smact_checker) if formula is not None else {
            "status": "unverified", "reason": "missing structure composition"}
    ranked = sorted(eligible_indices, key=lambda index: (
        0 if smact.get(str(index), {}).get("status") == "pass" else 1,
        -clip_map[index], index))
    rejected = [index for index, row in enumerate(structure_rows)
                if not (row.get("structure") is not None and candidate_admission(row).get("eligible_model"))]
    rows = [structure_rows[index] for index in ranked] + [structure_rows[index] for index in rejected]
    after = _admission_snapshot(rows)
    by_identity = {id(structure_rows[index]): after[position]
                   for position, index in enumerate(ranked + rejected)}
    admission_unchanged = all(by_identity[id(row)] == before[index]
                              for index, row in enumerate(structure_rows))
    complete_signals = (clip.get("status") == "completed" and
                        all(smact[str(index)].get("status") in {"pass", "fail"} for index in eligible_indices))
    status = "completed" if complete_signals and admission_unchanged else "partial"
    return {"status": status, "ranking_applied": True, "clip": clip, "smact": smact,
            "ranked_indices": ranked, "rows": rows, "admission_unchanged": admission_unchanged,
            "admission_before": before,
            "admission_after": [by_identity[id(row)] for row in rows],
            "ranking_policy": "SMACT pass first, then descending Crystal CLIP cosine; no hard-admission changes",
            "warning": "CLIP and SMACT only order hard-admitted candidates; they do not prove a structure is correct."}
