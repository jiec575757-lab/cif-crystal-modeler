#!/usr/bin/env python3
"""Generate traceable text/constraint/reference pairs and MatterGen CSV inputs."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path

from pymatgen.core import Structure
from pymatgen.io.cif import CifWriter

from constraints import normalize_description
import pipeline_config as cfg
from structure_database import connect
from structure_features import feature_description


def split_for_family(family):
    number = int(hashlib.sha256(f"{cfg.DATASET_SEED}:{family}".encode()).hexdigest()[:12], 16) % 100
    return "train" if number < 80 else "val" if number < 90 else "test"


def build_corpus():
    db = connect(); root = cfg.ROOT / "datasets" / "mp_corpus"; root.mkdir(parents=True, exist_ok=True)
    model_root = root / "mattergen_csv"; model_root.mkdir(exist_ok=True)
    handles = {s: (root / (s + ".jsonl")).open("w") for s in ["train", "val", "test"]}
    csv_handles = {s: (model_root / (s + ".csv")).open("w", newline="") for s in handles}
    writers = {s: csv.DictWriter(h, fieldnames=["material_id", "cif", "space_group", "energy_above_hull", "dft_band_gap"]) for s,h in csv_handles.items()}
    for w in writers.values():
        w.writeheader()
    counts, model_counts, families = Counter(), Counter(), defaultdict(set)
    example_dir = root / "examples"; example_dir.mkdir(exist_ok=True)
    seen_shapes = set()
    for n, row in enumerate(db.execute("SELECT * FROM structures ORDER BY material_id"), 1):
        features = json.loads(row["feature_json"]); split = split_for_family(row["family_id"])
        text = feature_description(features)
        # Base parsing already has the lattice fields; explicit generated grammar
        # contains every orbit/constraint without coordinates or material id.
        base = {"formula": features["formula"], "space_group": features["space_group"], "lattice": features["lattice"], "constraints": {}}
        constraints = normalize_description(text, base)
        record = {"material_id": row["material_id"], "source": json.loads(row["provenance_json"]),
                  "family_id": row["family_id"], "prototype_id": row["prototype_id"], "split": split,
                  "description": text, "constraints": constraints,
                  "reference_cif": row["standard_cif"],
                  "coordinate_description": feature_description(features, include_coordinates=True),
                  "text_origin": "deterministic structure-derived labels; no LLM fabricated coordinates",
                  "label_scope": "symmetry labels and algorithmic CrystalNN/periodic-graph labels"}
        handles[split].write(json.dumps(record, ensure_ascii=False) + "\n")
        counts[split] += 1; families[split].add(row["family_id"])
        primitive = Structure.from_dict(json.loads(row["primitive_json"]))
        if len(primitive) <= 20 and max(site.specie.Z for site in primitive) <= 100 and not features["diagnostics"]:
            provenance = json.loads(row["provenance_json"])
            writers[split].writerow({"material_id": row["material_id"], "cif": str(CifWriter(primitive)),
                                    "space_group": features["space_group"],
                                    "energy_above_hull": row["energy_above_hull"],
                                    "dft_band_gap": provenance.get("band_gap")})
            model_counts[split] += 1
        if row["material_id"] in {"mp-aaaabpuo", "mp-aaabfewr"} or (row["space_group"] not in seen_shapes and len(seen_shapes) < 20):
            (example_dir / (row["material_id"] + ".txt")).write_text(text)
            seen_shapes.add(row["space_group"])
        if n % 1000 == 0:
            print(f"paired corpus {n}; model count {sum(model_counts.values())}", flush=True)
    for h in [*handles.values(), *csv_handles.values()]:
        h.close()
    db.close()
    overlaps = {a + "/" + b: len(families[a] & families[b]) for a,b in [("train","val"),("train","test"),("val","test")]}
    report = {"records": dict(counts), "mattergen_at_most_20": dict(model_counts),
              "families": {s: len(v) for s,v in families.items()}, "family_overlap": overlaps,
              "split_policy": "hash by coarse anonymous Wyckoff family; all family members stay together",
              "seed": cfg.DATASET_SEED,
              "pretraining_leakage_note": "Official pretrained MatterGen may already contain some local held-out structures; this split controls local fine-tuning only.",
              "coverage_note": "Stratified MP snapshot, not exhaustive or an unbiased sample; MP relaxed structures need not reproduce experiment.",
              "coordinate_description_use": "for exact reconstruction tests only; excluded from geometry prediction input",
              "model_csv": str(model_root)}
    (root / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    print(json.dumps(build_corpus(), ensure_ascii=False, indent=2))
