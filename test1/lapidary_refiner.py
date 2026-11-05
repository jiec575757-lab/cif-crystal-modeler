"""Strict revision and partial-noise helpers for the experimental Lapidary path.

The strict path deliberately fails closed. It accepts only a strict JSON
revision that preserves every deterministic hard fact, and it continues a
selected parent with the public Chemeleon predictor/corrector equations.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
import math
from typing import Any, Callable

import numpy as np


HARD_FACT_KEYS = (
    "formula", "space_group", "crystal_system", "prototype", "lattice", "cell",
    "site_counts_complete", "sites", "coordination", "coordination_neighbors",
    "neighbor_elements", "neighbor_sites", "bond_ranges", "sharing", "periodic_sharing",
    "shared_vertex_counts", "connectivity", "graph_dimension", "polyhedron_shape",
    "wyckoff", "fractional_coordinates", "occupancy", "element_order",
    "length_constraints", "ordering", "networks", "tilt",
)
HARD_FACT_ALIASES = {
    "chemical_formula": "formula", "space_group_number": "space_group",
    "lattice_parameters": "lattice", "cell_angles": "lattice", "Z": "cell",
    "wyckoff_positions": "wyckoff", "site_labels": "sites", "coordination_number": "coordination",
}

SOURCE_KEYS = {
    "original_text", "warnings", "reading_report", "unverified_terms", "evidence",
    "quote", "offset", "start", "end", "source", "source_text", "source_span",
    "text_review", "pending_sentences", "effective_text", "provenance",
}


def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in sorted(value.items())
                if key not in SOURCE_KEYS and not str(key).startswith("source_")}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return round(value, 10)
    if isinstance(value, np.generic):
        return _canonical(value.item())
    return value


def hard_facts(request: dict[str, Any]) -> dict[str, Any]:
    """Return only explicitly present hard facts in a comparable representation."""
    facts = {}
    for key, value in request.items():
        canonical_key = HARD_FACT_ALIASES.get(key, key)
        if canonical_key in HARD_FACT_KEYS and value is not None:
            facts[canonical_key] = _canonical(value)
    return facts


def _protected_facts(request: dict[str, Any]) -> dict[str, Any]:
    """Return only hard facts that were explicit in the original request.

    ``finalize_request`` fills a few deterministic placeholders while parsing:
    a default ``cell`` envelope and an inferred prototype candidate.  Those
    values are useful downstream, but they are not promises made by the user
    and therefore must not make an unchanged LLM revision look like a fact
    change.  Real cell data (for example ``Z`` or ``atom_count``) and an
    explicitly named prototype remain protected.
    """
    facts = hard_facts(request)

    cell = facts.get("cell")
    if isinstance(cell, dict):
        cleaned_cell = {}
        for key, value in cell.items():
            if value is None or value == "":
                continue
            if key == "basis" and value == "unspecified":
                continue
            if key == "site_mode" and value == "unspecified":
                continue
            if key == "coordinate_basis" and value == "fractional":
                continue
            cleaned_cell[key] = value
        if cleaned_cell:
            facts["cell"] = cleaned_cell
        else:
            facts.pop("cell", None)

    if request.get("prototype_source") == "inferred_candidate":
        facts.pop("prototype", None)
    return facts


def _failed_evidence(rows: list[dict[str, Any]]) -> list[str]:
    evidence = []
    for row in rows:
        for check in (row.get("validation") or {}).get("checks", []):
            if check.get("match") is False:
                evidence.append(f"{check.get('constraint')}: expected {check.get('expected')}, got {check.get('actual')}")
        if row.get("admission", {}).get("status") and row["admission"]["status"] != "accepted":
            evidence.append(f"admission: {row['admission']['status']}")
    return list(dict.fromkeys(evidence))[:60]


def build_revision_request(request: dict[str, Any], rows: list[dict[str, Any]],
                           robocrys: dict[str, Any] | None = None) -> dict[str, Any]:
    hard = hard_facts(request)
    facts = {"formula": request.get("formula"), "space_group": request.get("space_group"),
             "hard_constraints": hard, "failures": _failed_evidence(rows)}
    return {"schema_version": 1,
            "original_description": request.get("original_text", ""),
            "instruction": ("Rewrite only a concise next-round text prompt. Never add, remove or weaken any fact "
                            "in hard_constraints. Return strict JSON with revised_prompt, changes, "
                            "preserved_constraints, unsupported_changes. Do not use Markdown fences."),
            "deterministic_constraints": facts,
            "robocrys": robocrys or {"status": "unavailable"},
            "_original_request": deepcopy(request)}


def _extract_json(text: str) -> dict[str, Any]:
    value = text.strip()
    if value.startswith("```") or value.endswith("```"):
        raise ValueError("Markdown code fences are not allowed in strict JSON mode")
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response must be a JSON object")
    return parsed


def _public_payload(value):
    """Private context stays local, including private keys nested in metadata."""
    if isinstance(value, dict):
        return {key: _public_payload(item) for key, item in value.items()
                if not str(key).startswith("_")}
    if isinstance(value, list):
        return [_public_payload(item) for item in value]
    return value


def _assert_facts_preserved(original, prompt, unsupported):
    from modeling_input import parse_text, finalize_request
    bad = []
    if unsupported:
        bad.append("unsupported_changes must be empty")
    expected = _protected_facts(finalize_request(deepcopy(original)))
    actual = _protected_facts(finalize_request(parse_text(prompt, use_learned=False)))
    # A revised prompt is allowed to preserve source prose that the deterministic
    # parser can turn into derived metadata even when the original keyword
    # request did not carry that metadata. Those values are omitted by
    # _protected_facts; every protected key present in the request must remain
    # byte-for-byte equivalent after canonicalization.
    missing_or_changed = sorted(key for key in expected if expected[key] != actual.get(key))
    extra = sorted(set(actual) - set(expected))
    if missing_or_changed:
        bad.append("changed or unparseable hard facts: " + ", ".join(missing_or_changed))
    if extra:
        bad.append("added hard facts absent from original: " + ", ".join(extra))
    # The deterministic parser does not support every negation or modal scope.
    # Fail closed on rewritten sentences with these markers, rather than letting
    # a matching number hide 'not six-coordinate' or 'possibly group 225'.
    markers = re.compile(r"\b(?:not|no(?!\.?(?:\s*\d|$))|never|without|ignore|may|might|could|perhaps|"
                         r"possibly|optional|preferably|approximately|unknown|unspecified|instead)\b"
                         r"|不(?:是|必|需|确定|要求)|未知|可能|或许|大约|忽略|无需", re.I)
    split = lambda text: [part.strip().lower() for part in re.split(r"[;。!\n]|(?<!No)\.(?=\s+[A-Z]|$)", text)
                          if part.strip()]
    original_sentences = set(split(original.get("original_text") or ""))
    for sentence in split(prompt):
        if markers.search(sentence) and sentence not in original_sentences:
            bad.append("new or rewritten negation/uncertainty scope")
            break
    return bad


def llm_revision(revision_request: dict[str, Any], *, llm_call: Callable[[str], str] | None = None,
                 timeout_seconds: float = 60) -> dict[str, Any]:
    """Call an injected strict-JSON LLM and validate protected hard facts."""
    if llm_call is None:
        return {"status": "failed", "reason": "no LLM callable configured",
                "revised_prompt": None, "changes": [], "preserved_constraints": [],
                "unsupported_changes": []}
    try:
        payload = json.dumps(_public_payload(revision_request), ensure_ascii=False)
        try:
            raw = llm_call(payload, timeout=timeout_seconds)
        except TypeError:
            raw = llm_call(payload)
        parsed = _extract_json(raw)
        required = {"revised_prompt", "changes", "preserved_constraints", "unsupported_changes"}
        if (set(parsed) != required or not isinstance(parsed.get("revised_prompt"), str)
                or any(not isinstance(parsed[key], list) for key in required - {"revised_prompt"})):
            raise ValueError("LLM JSON omitted required fields")
        prompt = parsed["revised_prompt"].strip()
        original = revision_request.get("_original_request")
        if not isinstance(original, dict) or not prompt:
            raise ValueError("original request and a nonempty prompt are required")
        bad = _assert_facts_preserved(original, prompt, parsed["unsupported_changes"])
        if bad:
            return {"status": "rejected", "reason": "LLM attempted to alter protected facts: " + ", ".join(bad),
                    "revised_prompt": None, "changes": parsed.get("changes", []),
                    "preserved_constraints": parsed.get("preserved_constraints", []),
                    "unsupported_changes": parsed.get("unsupported_changes", [])}
        return {"status": "completed", "revised_prompt": prompt,
                "changes": parsed.get("changes", []),
                "preserved_constraints": parsed.get("preserved_constraints", []),
                "unsupported_changes": parsed.get("unsupported_changes", []), "raw_response": raw}
    except Exception as exc:
        return {"status": "failed", "reason": f"{type(exc).__name__}: {exc}",
                "revised_prompt": None, "changes": [], "preserved_constraints": [], "unsupported_changes": []}


def _parent_structure(row):
    structure = row.get("structure")
    if structure is None:
        raise ValueError("parent candidate has no pymatgen Structure")
    return structure


def _tensor_from_structure(structure, loaded):
    import torch
    from pymatgen.core import Lattice, Structure
    if not structure.is_ordered:
        raise ValueError("Chemeleon continuation requires ordered atomic sites")
    # Match the official `MPDataset` canonicalization exactly: a Niggli
    # reduction followed by constructing a lattice from its six parameters.
    # Using the unreduced cell changes both the lattice tensor and the
    # fractional coordinates presented to the diffusion model.
    reduced = structure.get_reduced_structure()
    canonical = Structure(
        lattice=Lattice.from_parameters(*reduced.lattice.parameters),
        species=reduced.species,
        coords=reduced.frac_coords,
        coords_are_cartesian=False,
    )
    # Official Chemeleon uses atomic numbers, not composition-local indices.
    numbers = [int(site.specie.Z) for site in canonical]
    if any(z < 1 or z >= int(loaded.max_atoms) for z in numbers):
        raise ValueError("element is outside Chemeleon's atomic-number vocabulary")
    atom_types = torch.tensor(numbers, dtype=torch.long, device=loaded.device)
    frac = torch.tensor(canonical.frac_coords, dtype=torch.float32, device=loaded.device)
    lattice = torch.tensor(canonical.lattice.matrix, dtype=torch.float32,
                           device=loaded.device).unsqueeze(0)
    return atom_types, frac, lattice, canonical


def continue_with_partial_noise(loaded, parent_row: dict[str, Any], *, prompt: str, seed: int = 20261013,
                                start_timestep: int | None = None, parent_index: int = 0,
                                parent_source: str | None = None) -> dict[str, Any]:
    """Run one official Chemeleon predictor/corrector continuation."""
    try:
        structure = _parent_structure(parent_row)
        required = ("beta_scheduler", "sigma_scheduler", "d3pm", "model_predictions", "time_embed",
                    "text_encoder", "max_atoms", "device", "mask_lattice_matrix")
        missing = [name for name in required if not hasattr(loaded, name)]
        if missing:
            raise AttributeError("missing official Chemeleon sampling fields: " + ", ".join(missing))
        import torch
        from torch_geometric.data import Batch, Data
        from chemeleon.modules.schema import TrajectoryContainer, TrajectoryStep
        T = int(loaded.beta_scheduler.timesteps)
        t0 = int(start_timestep if start_timestep is not None else max(2, min(T, round(T * 0.5))))
        if not 2 <= t0 <= T:
            raise ValueError("start_timestep must lie in 2..T")
        atom_types, frac, lattice, canonical = _tensor_from_structure(structure, loaded)
        data = Data(x=torch.zeros(len(canonical), 1), natoms=len(canonical))
        batch = Batch.from_data_list([data]).to(loaded.device)
        batch_natoms = batch.natoms.to(loaded.device)
        num_nodes = batch.num_nodes
        batch_idx = batch.batch
        mask_lattice_matrix = loaded.mask_lattice_matrix.to(loaded.device)
        trajectory = TrajectoryContainer(total_steps=T)
        rng_devices = list(range(torch.cuda.device_count())) if torch.cuda.is_available() else []
        with torch.random.fork_rng(devices=rng_devices), torch.inference_mode():
            torch.manual_seed(int(seed))
            alpha = loaded.beta_scheduler.alphas_cumprod[t0]
            atom_noise = torch.rand(atom_types.shape[0], loaded.max_atoms, device=loaded.device)
            atom_t = loaded.d3pm.q_sample(atom_types, torch.full((len(canonical),), t0, dtype=torch.long, device=loaded.device),
                                          atom_noise)
            lattice_noise = torch.randn_like(lattice) * mask_lattice_matrix
            lattice_t = torch.sqrt(alpha) * lattice + torch.sqrt(1 - alpha) * lattice_noise
            coord_t = ((frac + loaded.sigma_scheduler.sigmas[t0] * torch.randn_like(frac)) % 1.0)
            trajectory[t0] = TrajectoryStep(num_atoms=batch_natoms, atom_types=atom_t,
                                             frac_coords=coord_t, lattices=lattice_t, batch_idx=batch_idx)
            texts = [prompt]
            text_embeds = loaded.text_encoder.get_text_embeds(texts, cond_drop_prob=0.0, device=loaded.device)
            null_text_embeds = loaded.text_encoder.get_text_embeds(texts, cond_drop_prob=1.0, device=loaded.device)
            cond_scale, step_lr = 2.0, 1e-5
            for t in range(t0, 0, -1):
                batched_t = torch.full((batch.num_graphs,), t, dtype=torch.long, device=loaded.device)
                time_emb = loaded.time_embed(batched_t)
                a_t = trajectory[t].atom_types
                x_t = trajectory[t].frac_coords
                l_t = trajectory[t].lattices
                pred_a, pred_l, pred_x = loaded.model_predictions(
                    time_emb=time_emb, atom_types=a_t, frac_coords=x_t, lattices=l_t,
                    batch_natoms=batch_natoms, batch_idx=batch_idx, cond_scale=cond_scale,
                    text_embeds=text_embeds, null_text_embeds=null_text_embeds)
                rand_a = torch.rand((num_nodes, loaded.max_atoms), device=loaded.device) if t > 1 else torch.zeros(
                    (num_nodes, loaded.max_atoms), device=loaded.device)
                a_t_minus_1 = loaded.d3pm.p_logits(pred_x_start_logits=pred_a, x_t_atom_types=a_t,
                                                    t_per_node=batched_t[batch_idx], noise=rand_a)
                alphas = loaded.beta_scheduler.alphas[t]
                alphas_cumprod = loaded.beta_scheduler.alphas_cumprod[t]
                sigmas = loaded.beta_scheduler.sigmas[t]
                c0 = 1.0 / torch.sqrt(alphas)
                c1 = (1 - alphas) / torch.sqrt(1 - alphas_cumprod)
                rand_l = torch.randn_like(lattice_t) if t > 1 else torch.zeros_like(lattice_t)
                rand_l = rand_l * mask_lattice_matrix
                l_t_minus_1 = c0 * (l_t - c1 * pred_l) + sigmas * rand_l
                l_t_minus_1 = l_t_minus_1 * mask_lattice_matrix
                if t == t0:
                    l_t_minus_1 = l_t_minus_1.clip(-6, 6)
                sigma_x = loaded.sigma_scheduler.sigmas[t]
                sigma_norm = loaded.sigma_scheduler.sigmas_norm[t]
                adjacent_sigma_x = loaded.sigma_scheduler.sigmas[t - 1]
                step_size = sigma_x ** 2 - adjacent_sigma_x ** 2
                std_x = torch.sqrt((adjacent_sigma_x ** 2 * (sigma_x ** 2 - adjacent_sigma_x ** 2)) / sigma_x ** 2)
                rand_x = torch.randn_like(frac) if t > 1 else torch.zeros_like(frac)
                pred_x = pred_x * torch.sqrt(sigma_norm)
                x_t_minus_05 = x_t - step_size * pred_x + std_x * rand_x
                _, _, pred_x = loaded.model_predictions(
                    time_emb=time_emb, atom_types=a_t_minus_1, frac_coords=x_t_minus_05,
                    lattices=l_t_minus_1, batch_natoms=batch_natoms, batch_idx=batch_idx,
                    cond_scale=cond_scale, text_embeds=text_embeds, null_text_embeds=null_text_embeds)
                step_size = step_lr * (sigma_x / loaded.sigma_scheduler.sigma_begin) ** 2
                std_x = torch.sqrt(2 * step_size)
                rand_x = torch.randn_like(frac) if t > 1 else torch.zeros_like(frac)
                pred_x = pred_x * torch.sqrt(sigma_norm)
                x_t_minus_1 = x_t_minus_05 - step_size * pred_x + std_x * rand_x
                trajectory[t - 1] = TrajectoryStep(num_atoms=batch_natoms, atom_types=a_t_minus_1,
                                                    frac_coords=x_t_minus_1 % 1.0, lattices=l_t_minus_1,
                                                    batch_idx=batch_idx)
            atoms = trajectory.get_atoms(t=0)
        from pymatgen.io.ase import AseAtomsAdaptor
        result_structure = AseAtomsAdaptor.get_structure(atoms[0])
        return {"status": "completed", "structure": result_structure, "parent_index": parent_index,
                "parent_source": parent_source, "start_timestep": t0, "seed": int(seed),
                "mode": "official_diffusion_partial_noise", "steps": t0,
                "trajectory_steps": t0 + 1}
    except Exception as exc:
        return {"status": "continuation_unavailable", "reason": f"{type(exc).__name__}: {exc}",
                "parent_index": parent_index, "parent_source": parent_source,
                "start_timestep": start_timestep, "seed": int(seed),
                "mode": "official_diffusion_partial_noise"}


def continuation_metadata(result: dict[str, Any]) -> dict[str, Any]:
    keys = ("status", "parent_index", "parent_source", "start_timestep", "seed", "mode", "reason", "steps")
    return {key: result.get(key) for key in keys if key in result}
