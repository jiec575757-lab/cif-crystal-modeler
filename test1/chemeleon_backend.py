"""Optional Chemeleon text-guided candidate source.

Chemeleon is a soft text-conditioned diffusion model.  This adapter deliberately
does not promote its output to a model: callers must run the normal candidate
policy and CIF round-trip checks. The dependency and checkpoints are external,
so installing CIF Modeler remains lightweight and deterministic.
"""
from __future__ import annotations

import importlib
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
from typing import Any

import pipeline_config as cfg
from symmetry_planning import compatible_z_plan, explicit_wyckoff_z, integer_formula_units


def _source_path() -> Path | None:
    value = os.environ.get("CIFBUILDER_CHEMELEON_SOURCE")
    path = Path(value).expanduser() if value else Path(cfg.CHEMELEON_SOURCE)
    return path if (path / 'chemeleon' / '__init__.py').is_file() else None


def _load_module():
    """Import the installed package or add an explicit source checkout to sys.path."""
    try:
        return importlib.import_module("chemeleon")
    except (ImportError, ModuleNotFoundError):
        source = _source_path()
        if source is None:
            return None
        source_text = str(source)
        if source_text not in sys.path:
            sys.path.insert(0, source_text)
        try:
            return importlib.import_module("chemeleon")
        except (ImportError, ModuleNotFoundError):
            raise


def _checkpoints(model=None, clip_model=None, allow_download=False):
    model_value = model or os.environ.get('CIFBUILDER_CHEMELEON_MODEL') or cfg.CHEMELEON_MODEL
    clip_value = clip_model or os.environ.get('CIFBUILDER_CHEMELEON_CLIP_MODEL') or cfg.CHEMELEON_CLIP_MODEL
    if not allow_download:
        if not model_value or not clip_value:
            return None, None, '需要同时配置 Chemeleon 与 Crystal CLIP 本地 checkpoint；未进行自动下载。'
        for name, value in [('Chemeleon', model_value), ('Crystal CLIP', clip_value)]:
            if not Path(value).expanduser().is_file():
                return None, None, f'{name} checkpoint 不存在: {value}'
    return model_value, clip_value, None


def availability(*, model=None, clip_model=None, allow_download: bool | None = None) -> dict[str, Any]:
    """Check local dependencies and weights without downloading model files."""
    allow = cfg.CHEMELEON_ALLOW_DOWNLOAD if allow_download is None else bool(allow_download)
    model, clip_model, checkpoint_error = _checkpoints(model, clip_model, allow_download=allow)
    source = _source_path()
    try:
        module = _load_module()
        import_error = None
    except Exception as exc:
        module = None
        import_error = f'{type(exc).__name__}: {exc}'
    return {
        "backend": "Chemeleon experimental text-guided diffusion",
        "available": module is not None and checkpoint_error is None,
        "import_module": getattr(module, "__file__", None) if module else None,
        "source_checkout": str(source) if source else None,
        "model_configured": bool(model and clip_model),
        "checkpoint_error": checkpoint_error,
        "import_error": import_error,
        "allow_download": allow,
        "soft_condition_warning": "文本、空间群和配位是软条件；最终结构必须经过 CIF Modeler 硬验收。",
    }


def prompt_from_request(constraints: dict[str, Any], feedback: str | None = None) -> str:
    """Create a compact prompt in the format used by the public model.

    The detailed Chinese/evidence fields remain in the report; the prompt is
    intentionally conservative because Chemeleon was trained mainly on
    composition plus crystal-system text.
    """
    formula = constraints.get("formula") or "unknown composition"
    system = constraints.get("crystal_system")
    group = constraints.get("space_group")
    symmetry = (f"{system} crystal system, space group No. {group}" if system and group else
                f"space group No. {group}" if group else
                f"{system} crystal system" if system else "unknown symmetry")
    parts = [f"A crystal structure of {formula} with {symmetry}."]
    prototype = constraints.get("prototype")
    if prototype:
        parts.append(f"The structure is {str(prototype).replace('_', ' ')} type.")
    for site in constraints.get("sites", []):
        element = site.get("element")
        label = site.get("label") or element
        cn = site.get("coordination")
        neighbors = site.get("neighbor_elements") or {}
        if element and cn is not None:
            detail = ", ".join(f"{int(v)} {n}" for n, v in neighbors.items() if v is not None)
            relation = ' including ' if site.get('neighbor_elements_partial', True) else ' to '
            parts.append(f"{label} is {int(cn)}-coordinate" + (f"{relation}{detail} atoms." if detail else "."))
        elif neighbors:
            detail = ", ".join(f"{int(v)} {n}" for n, v in neighbors.items() if v is not None)
            parts.append(f"Known neighbors of {label}: {detail}; total coordination unknown.")
        indexed = site.get('neighbor_sites') or {}
        if indexed:
            detail = ', '.join(f'{int(v)} {n}' for n,v in indexed.items() if v is not None)
            parts.append(f"Site-resolved neighbors of {label}: {detail}.")
        if site.get("shape"):
            parts.append(f"The {label} coordination polyhedron is {site['shape']}.")
    if constraints.get("sharing"):
        for item in constraints["sharing"]:
            center = item.get("center_site") or item.get("center_element") or item.get("center")
            partner = item.get("partner_element") or item.get("partner")
            ligand = item.get("ligand")
            for mode, count in (item.get("counts") or {item.get("mode", "corner-sharing"): None}).items():
                if not center or not partner:
                    continue
                quantity = f"{int(count)} " if count is not None else ""
                bridge = f" through {ligand}" if ligand else ""
                parts.append(f"{center}-centered polyhedra share {quantity}{mode} contacts with {partner}-centered polyhedra{bridge}.")
    dimension = constraints.get("graph_dimension")
    if dimension in (0, 1, 2, 3):
        description = {0: "isolated clusters", 1: "chains", 2: "layers", 3: "a three-dimensional network"}[dimension]
        parts.append(f"The structure forms {description}.")
    lattice = constraints.get("lattice")
    if isinstance(lattice, dict) and lattice:
        metric = ", ".join(f"{key}={value}" for key, value in lattice.items()
                           if key in {"a", "b", "c", "alpha", "beta", "gamma"} and value is not None)
        if metric:
            basis = (constraints.get('cell') or {}).get('basis', 'unspecified')
            cell_label = {'conventional':'Conventional cell','primitive':'Primitive cell'}.get(basis, 'Input cell')
            parts.append(f"{cell_label} parameters: {metric}; lengths in angstrom and angles in degrees.")
    if feedback:
        parts.append("Previous candidate feedback: " + feedback)
    return " ".join(parts)


def _model_from_local(chemeleon_module, model=None, clip_model=None, allow_download=False):
    """Load a local checkpoint when possible, without implicit network access."""
    model_value = model or os.environ.get("CIFBUILDER_CHEMELEON_MODEL") or cfg.CHEMELEON_MODEL
    clip_value = clip_model or os.environ.get("CIFBUILDER_CHEMELEON_CLIP_MODEL") or cfg.CHEMELEON_CLIP_MODEL
    klass = getattr(chemeleon_module, "Chemeleon", None)
    if klass is None:
        raise RuntimeError("Chemeleon 包没有暴露 Chemeleon 类。")
    if model_value:
        checkpoint = Path(model_value).expanduser()
        if not checkpoint.exists():
            raise FileNotFoundError(f"Chemeleon checkpoint 不存在: {checkpoint}")
        if not clip_value or not Path(clip_value).expanduser().is_file():
            raise FileNotFoundError('需要存在的 Crystal CLIP checkpoint。')
        kwargs = {"path_ckpt_clip": str(Path(clip_value).expanduser())}
        return klass.load_from_checkpoint(str(checkpoint), **kwargs)
    if not allow_download:
        raise RuntimeError("未配置 Chemeleon 本地 checkpoint；为避免隐式下载，本次未启动模型。")
    return klass.load_general_text_model()


def load_model(chemeleon_module=None, *, model=None, clip_model=None, allow_download: bool | None = None,
               model_object=None, clip_object=None):
    """Load Chemeleon and Crystal CLIP once for a strict job.

    The returned mapping is intentionally simple so the orchestrator can pass
    both objects to sampling, ranking, and partial-noise continuation without
    reloading either checkpoint.  Existing callers that need the raw model can
    use ``result['model']``.
    """
    if model_object is not None and clip_object is not None:
        return {"status": "completed", "model": model_object, "clip_model": clip_object,
                "model_loads": 0, "clip_model_loads": 0,
                "checkpoint": None, "clip_checkpoint": None}
    allow = cfg.CHEMELEON_ALLOW_DOWNLOAD if allow_download is None else bool(allow_download)
    module = chemeleon_module or _load_module()
    if module is None:
        raise RuntimeError("未安装 Chemeleon；严格模式没有可用的模型模块。")
    model_value, clip_value, checkpoint_error = _checkpoints(model, clip_model, allow)
    if checkpoint_error:
        raise FileNotFoundError(checkpoint_error)
    previous = os.environ.get("HF_HUB_OFFLINE")
    if not allow:
        os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        loaded_model = model_object if model_object is not None else _model_from_local(
            module, model=model_value, clip_model=clip_value, allow_download=allow)
        loaded_clip = clip_object
        if loaded_clip is None and clip_value:
            from experimental_ranking import load_crystal_clip
            loaded_clip, _ = load_crystal_clip(clip_value)
        if hasattr(loaded_model, "eval"):
            loaded_model.eval()
        if hasattr(loaded_clip, "eval"):
            loaded_clip.eval()
        return {"status": "completed", "model": loaded_model, "clip_model": loaded_clip,
                "model_loads": 1, "clip_model_loads": 1 if loaded_clip is not None else 0,
                "checkpoint": str(model_value) if model_value else None,
                "clip_checkpoint": str(clip_value) if clip_value else None}
    finally:
        if not allow:
            if previous is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = previous


def _atom_count_plan(constraints: dict[str, Any], *, max_cell_atoms: int = 50) -> list[dict[str, int | None]]:
    """Choose conventional-cell sizes compatible with the requested symmetry.

    The public general-text model was trained with an mp-40 configuration whose
    data limit is 50 atoms. This is a conservative applicability boundary, not
    a guarantee that a particular checkpoint will sample all sizes well.
    """
    formula = constraints.get("formula")
    if not formula:
        return []
    unit_counts, _ = integer_formula_units(formula)
    formula_atoms = sum(unit_counts)
    group = constraints.get("space_group")
    if not group:
        return ([{"formula_units_z": 1, "n_atoms": formula_atoms}]
                if formula_atoms <= max_cell_atoms else [])
    sites = constraints.get("sites") or []
    explicit_z = None
    # A prose description often names only some inequivalent sites.  Their
    # multiplicities cannot determine the cell's Z until the site inventory is
    # explicitly complete; partial positions remain validation constraints.
    if constraints.get("site_counts_complete") and sites and all(site.get("wyckoff") for site in sites):
        explicit_z = explicit_wyckoff_z(sites, formula, group)
    plan = compatible_z_plan(formula, group, z_values=[explicit_z] if explicit_z is not None else None)
    return [{"formula_units_z": int(z), "n_atoms": formula_atoms * int(z)}
            for z in plan["compatible_Z"] if (explicit_z is None or z == explicit_z)
            and formula_atoms * int(z) <= max_cell_atoms]


def _structure_rows(atoms_list, *, source, prompt, model, round_index=0,
                    sample_offset=0, formula_units_z=None, n_atoms=None):
    try:
        from pymatgen.io.ase import AseAtomsAdaptor
    except ImportError as exc:
        raise RuntimeError("Chemeleon 输出需要 pymatgen 的 ASE 适配器。") from exc
    rows = []
    for index, atoms in enumerate(atoms_list or []):
        try:
            structure = AseAtomsAdaptor.get_structure(atoms)
            rows.append({"structure": structure, "source": source, "sample": sample_offset + index,
                         "prompt": prompt, "experimental_backend": "chemeleon",
                         "feedback_round": round_index, "formula_units_z": formula_units_z,
                         "sample_atom_count": n_atoms,
                         "assumptions": ["Chemeleon 文本条件是软条件；最终空间群、配位和连接由外部验收器检查。"]})
        except Exception as exc:
            rows.append({"source": source, "sample": index, "conversion_error": f"{type(exc).__name__}: {exc}"})
    return [row for row in rows if row.get("structure") is not None]


def generate_candidates(constraints: dict[str, Any], output_dir, *, count: int | None = None,
                        seed: int = 20261012, prompt_override: str | None = None,
                        model=None, clip_model=None, allow_download: bool | None = None,
                        timeout_seconds: float | None = None, round_index: int = 0,
                        loaded_model=None):
    """Generate candidates, returning ``([], diagnostic)`` when unavailable.

    ``timeout_seconds`` is recorded for the parent job; an in-process Python
    model cannot be force-killed here. The normal generation worker owns the
    hard deadline and terminates the whole process when needed.
    """
    requested = int(count if count is not None else cfg.CHEMELEON_SAMPLE_COUNT)
    allow = cfg.CHEMELEON_ALLOW_DOWNLOAD if allow_download is None else bool(allow_download)
    prompt = prompt_override or prompt_from_request(constraints)
    report = {"backend": "Chemeleon experimental text-guided diffusion", "requested": requested,
              "prompt": prompt, "round": round_index, "seed": seed,
              "timeout_seconds": timeout_seconds, "scope": "soft text condition; external hard validation"}
    if requested < 1:
        return [], {**report, "status": "skipped", "reason": "每轮候选数必须为正。"}
    model_value = clip_value = module = None
    if loaded_model is None:
        model_value, clip_value, checkpoint_error = _checkpoints(model, clip_model, allow)
        if checkpoint_error:
            return [], {**report, "status": "unavailable", "reason": checkpoint_error}
        try:
            module = _load_module()
        except Exception as exc:
            return [], {**report, "status": "unavailable", "reason": f'Chemeleon 导入失败: {type(exc).__name__}: {exc}'}
        if module is None:
            return [], {**report, "status": "unavailable",
                        "reason": "未安装 Chemeleon；可安装公开仓库或配置 CIFBUILDER_CHEMELEON_SOURCE。"}
    if not constraints.get("formula"):
        return [], {**report, "status": "skipped", "reason": "缺少化学式，无法为 Chemeleon 确定原子数。"}
    try:
        sizes = _atom_count_plan(constraints)
        report["atom_count_plan"] = sizes
        if not sizes:
            return [], {**report, "status": "skipped",
                        "reason": "50 原子训练范围内没有与指定空间群、化学计量和 Wyckoff 信息兼容的常规胞。"}
        loaded = loaded_model if loaded_model is not None else _model_from_local(module, model=model_value, clip_model=clip_value, allow_download=allow)
        if hasattr(loaded, "eval"):
            loaded.eval()
        # Public Chemeleon uses global torch randomness. Set it only while the
        # optional backend is called, and restore no application state.
        try:
            import torch
            rng_context = torch.random.fork_rng(
                devices=list(range(torch.cuda.device_count())) if torch.cuda.is_available() else [])
            inference_context = torch.inference_mode()
        except ImportError:
            torch = None
            rng_context = inference_context = nullcontext()
        rows, failures = [], []
        with rng_context, inference_context:
            if torch is not None:
                torch.manual_seed(int(seed))
            for size_index, size in enumerate(sizes):
                remaining = requested - len(rows)
                if remaining < 1:
                    break
                remaining_sizes = len(sizes) - size_index
                samples = remaining // remaining_sizes + int((remaining % remaining_sizes) > 0)
                if not samples:
                    continue
                local_prompt = (prompt + f" The conventional unit cell contains "
                                f"{size['formula_units_z']} formula units and {size['n_atoms']} atoms.")
                try:
                    atoms_list = loaded.sample(text_input=local_prompt, n_atoms=size["n_atoms"], n_samples=samples)
                    rows.extend(_structure_rows(atoms_list, source="Chemeleon text-guided experimental",
                                                prompt=local_prompt, model=model, round_index=round_index,
                                                sample_offset=len(rows), formula_units_z=size["formula_units_z"],
                                                n_atoms=size["n_atoms"]))
                except Exception as exc:
                    failures.append({"formula_units_z": size["formula_units_z"],
                                     "n_atoms": size["n_atoms"],
                                     "reason": f"{type(exc).__name__}: {exc}"})
        # Persist only small provenance metadata; model weights stay external.
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        (Path(output_dir) / f"round_{round_index}_prompt.json").write_text(
            json.dumps({"prompt": prompt, "requested": requested, "seed": seed,
                        "atom_count_plan": sizes, "sampling_failures": failures},
                       ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return rows[:requested], {**report, "status": "completed" if rows else "failed",
                                 "generated": len(rows), "sampling_failures": failures,
                                 "model_loads": 0 if loaded_model is not None else 1,
                                 "model": str(model or cfg.CHEMELEON_MODEL or "general_text_model")}
    except Exception as exc:
        return [], {**report, "status": "failed", "reason": f"{type(exc).__name__}: {exc}",
                    "availability": availability(allow_download=allow) if loaded_model is None else {"injected_model": True}}
