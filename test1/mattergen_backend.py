"""Call the isolated official MatterGen runtime; never replace it with a mock."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import zipfile

from pymatgen.core import Composition, Element, Structure

import pipeline_config as cfg
from symmetry_planning import compatible_z_plan, explicit_wyckoff_z


def composition_plan(constraints, count, z_values=None):
    """Allocate a finite sampling budget to symmetry-compatible primitive counts.

Compatibility constrains atom counts, not the generator's output symmetry.
MatterGen training uses primitive cells; conventional Z is divided by the
centering factor before conditioning. Final symmetry is checked externally.
"""
    from pyxtal.symmetry import Group
    reduced, _ = Composition(constraints["formula"]).get_integer_formula_and_factor()
    unit = {e: int(n) for e, n in Composition(reduced).get_el_amt_dict().items()}
    sg = constraints.get("space_group")
    if z_values is None:
        z_values = compatible_z_plan(constraints["formula"], sg)["compatible_Z"] if sg else [1, 2, 4, 8]
    z_values = list(z_values)
    skipped, choices = [], []
    group = Group(sg) if sg else None
    center_factor = {"F": 4, "I": 2, "A": 2, "B": 2, "C": 2, "R": 3}.get(group.symbol[0], 1) if group else 1
    if constraints.get("site_counts_complete") and constraints["sites"] and all(s.get("wyckoff") for s in constraints["sites"]):
        try:
            z_values = [explicit_wyckoff_z(constraints["sites"], constraints["formula"], sg)]
        except ValueError:
            return [], [{"reason": "explicit Wyckoff composition incompatible"}]
    seen = set()
    for z in z_values:
        atoms = [n*z for n in unit.values()]
        if group and not group.check_compatible(atoms)[0]:
            skipped.append({"conventional_Z": z, "reason": "Wyckoff multiplicities incompatible"}); continue
        if z % center_factor:
            skipped.append({"conventional_Z": z, "reason": "no integer primitive formula units for conventional centering"}); continue
        primitive_z = z // center_factor
        composition = {e: n*primitive_z for e, n in unit.items()}
        if sum(composition.values()) > 20:
            skipped.append({"conventional_Z": z, "primitive_Z": primitive_z, "reason": "primitive atom count exceeds local CSP training limit of 20"}); continue
        key = tuple(sorted(composition.items()))
        if key in seen:
            continue
        seen.add(key)
        choices.append({"conventional_Z": z if sg else None, "primitive_Z": primitive_z,
                        "composition": composition, "centering_factor": center_factor,
                        "assumed_space_group": sg})
    selected = choices[:max(0, count)]
    for i, choice in enumerate(selected):
        choice["requested"] = count // len(selected) + int(i < count % len(selected))
    return selected, skipped


def _sample_composition(composition, output_dir, count, model, steps, seed, timeout_seconds=1800):
    model = Path(model or cfg.ROOT / "models" / "mattergen_csp_local")
    output_dir = Path(output_dir); output_dir.mkdir(parents=True, exist_ok=True)
    report = {"backend": "official MatterGen, local CSP fine-tuned checkpoint", "model": str(model),
              "requested": count, "timeout_seconds": timeout_seconds,
              "scope": "fixed atom species/count; other constraints checked externally"}
    if not (model / "training_report.json").exists() or not (model / "checkpoints" / "last.ckpt").exists():
        return [], {**report, "status": "unavailable", "reason": "local CSP fine-tuning has no completed checkpoint"}
    if sum(composition.values()) > 20:
        return [], {**report, "status": "skipped", "reason": "formula unit exceeds local CSP training limit of 20 atoms"}
    if any(Element(e).Z > 100 for e in composition):
        return [], {**report, "status": "skipped", "reason": "elements outside model support"}
    batch = min(count, cfg.MATTERGEN_BATCH_SIZE)
    batches = (count + batch - 1) // batch
    command = [str(cfg.MATTERGEN_PYTHON), "-u", str(cfg.ROOT / "mattergen_runtime.py"), "sample",
               "--model", str(model.resolve()), "--output", str(output_dir.resolve()),
               "--composition", json.dumps(composition), "--batch-size", str(batch),
               "--batches", str(batches), "--steps", str(steps), "--seed", str(seed)]
    log = output_dir / "runtime.log"
    try:
        with log.open("w") as handle:
            result = subprocess.run(command, cwd=cfg.ROOT, stdout=handle, stderr=subprocess.STDOUT,
                                    timeout=timeout_seconds)
        if result.returncode:
            return [], {**report, "status": "failed", "returncode": result.returncode, "log": str(log)}
        candidates, failures = [], []
        with zipfile.ZipFile(output_dir / "generated_crystals_cif.zip") as archive:
            for name in archive.namelist():
                if not name.endswith(".cif"):
                    continue
                try:
                    s = Structure.from_str(archive.read(name).decode(), fmt="cif")
                    candidates.append({"structure": s, "source": "MatterGen local CSP", "sample": name,
                                       "model": str(model), "composition_condition": composition})
                except Exception as exc:
                    failures.append({"sample": name, "reason": f"{type(exc).__name__}: {exc}"})
        return candidates[:count], {**report, "status": "completed", "generated": len(candidates),
                                   "composition_condition": composition, "log": str(log), "failures": failures}
    except (OSError, subprocess.TimeoutExpired, zipfile.BadZipFile) as exc:
        return [], {**report, "status": "failed", "reason": f"{type(exc).__name__}: {exc}", "log": str(log)}


def generate_candidates(constraints, output_dir, count=None, model=None, steps=1000, seed=cfg.DATASET_SEED,
                        *, timeout_seconds=1800):
    count = cfg.MATTERGEN_SAMPLE_COUNT if count is None else count
    output_dir = Path(output_dir)
    plan, skipped = composition_plan(constraints, count)
    report = {"backend": "official MatterGen, local CSP fine-tuned checkpoint", "requested": count,
              "composition_plan": plan, "skipped_compositions": skipped,
              "scope": "finite primitive atom-count search; space group, coordination and connections checked externally"}
    if not plan:
        return [], {**report, "status": "skipped", "reason": "no composition within symmetry/count/budget limits"}
    candidates, runs = [], []
    for i, item in enumerate(plan):
        folder = output_dir if len(plan) == 1 else output_dir / f"primitive_Z_{item['primitive_Z']}"
        rows, diag = _sample_composition(item["composition"], folder, item["requested"], model, steps,
                                         seed+1000*i, timeout_seconds=timeout_seconds)
        runs.append({**item, **diag})
        for row in rows:
            row.update(primitive_formula_units=item["primitive_Z"], count_search_assumption=item,
                       assumptions=["atom counts chosen from finite symmetry-compatible formula-unit search; output symmetry is not guaranteed"])
        candidates.extend(rows)
        if diag["status"] == "unavailable":
            break
    status = "completed" if candidates else runs[-1]["status"]
    return candidates, {**report, "status": status, "generated": len(candidates), "runs": runs}
